"""Explain dated model and analyst splits after publication. No inference or price edits."""
from datetime import date
import re

from sqlalchemy import select, tuple_

from app.models.accountability import ResearchEvidence
from app.models.price_target import PriceTarget
from app.valuation_model.bridge import explain_gap
from app.valuation_model.economics import number
from app.valuation_model.hurdle import reverse_dcf
from app.valuation_model.target import scenario_summary
from app.valuation_model.review import review_packet


def _money(n):
    return f"${n/1e9:,.2f}B" if abs(n) >= 1e9 else f"${n/1e6:,.1f}M"


def _short(value, limit=400):
    if not isinstance(value, str):
        return ""
    line = " ".join(value.split())
    if len(line) > limit:
        return line[:limit].rsplit(" ",1)[0] + "…"
    return line


def _excerpt(text, target, *, distribution=False):
    """Retrieve one analyst passage, never invent a shared earnings definition."""
    if not isinstance(text, str):
        return
    options = []
    for line in text.splitlines():
        line = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", line).replace("**", "").strip(" #|")
        if len(line) < 32 or "http" in line:
            continue
        if distribution:
            score = 4*bool(re.search(r"per share held today|per (?:current|original) share|one .{0,20}share bought|"
                                     r"per listed share|today.s share basis",line,re.I))
            score += 2*bool(re.search(r"class [ac]|distribution|entitlement",line,re.I))
            if "$" not in line or score < 4:
                continue
        else:
            score = 3*bool(re.search(r"\d(?:\.\d+)?[×x]\b|\d×", line))
            score += 3*bool(re.search(r"cash flow|per share|earnings|eps\b|operating profit|valuation:",line,re.I))
            score += 2*bool(re.search(r"discount|terminal|multiple|margin",line,re.I))
            score += 4*bool(re.search(r"discounting .*cash flows|terminal period|my .*price target|my .*value per share",line,re.I))
            if score < 3 or not re.search(r"\d",line):
                continue
        if number(target) and f"${target:g}" in line:
            score += 4
        options.append((score,line))
    return _short(max(options,key=lambda x:x[0])[1],480) if options else None


def _reported_line(body, heading):
    # Voluntary narrative in the independent report, never parsed into an order or target.
    for line in (body.get("report_markdown") or "").splitlines():
        match = re.match(re.escape(heading) + r"\s*(?:[—–:-])\s*(.+)",
                         line.replace("**", "").strip(" #-\t"), re.I)
        if match:
            return _short(match[1])


def analyst_reason(author, item, months, distribution):
    b = item["body"]
    if author == "house":
        return _short((b.get("gap_review") or {}).get("gap_driver") or b.get("report_markdown")
                      or b.get("selected_method"))
    if months == 12:
        return _short((b.get("outlook_12m") or {}).get("driver"))
    assumption = _reported_line(b, "Key assumption")
    if assumption and not distribution:
        return assumption
    calc = b.get("scenario_calculation") or {}
    if not distribution and calc.get("status") == "calculated" and calc.get("basis") == "weighted" and calc.get("cases"):
        cases = calc["cases"]
        largest = max(cases,key=lambda x:x["probability_pct"])
        return (f"Highest weight · {largest['probability_pct']:g}% at ${largest['price_usd']:,.2f}. "
                + _short(largest["name"],250))
    return _excerpt(b.get("report_markdown"), item["value"], distribution=distribution)


def _weighted_bridge(offered):
    """Compare matching USD quotes without forcing different scenario narratives into common cases."""
    from .scenario_math import calculate

    if set(offered) != {"opus", "astra"}:
        return []
    totals, prices = [], []
    for author in ("opus", "astra"):
        item = offered[author]
        body = item["body"]
        calc = body.get("scenario_calculation") or {}
        quote = number(body.get("quote_usd"))
        if (not quote or quote <= 0 or not body.get("quote_date")
                or calc.get("status") != "calculated" or calc.get("basis") != "weighted"):
            return []
        cases = calc.get("cases")
        expected, _ = calculate({"basis": "weighted", "cases": cases}, None)
        if expected is None or expected != item.get("value") or expected != calc.get("weighted_usd"):
            return []
        prices.append((quote, body["quote_date"]))
        up = sum(c["probability_pct"] * max(c["price_usd"] - quote, 0) / 100 for c in cases)
        down = sum(c["probability_pct"] * max(quote - c["price_usd"], 0) / 100 for c in cases)
        totals.append((author.capitalize(), up, down))
    if prices[0] != prices[1]:
        return []
    up_delta = totals[0][1] - totals[1][1]
    down_delta = totals[1][2] - totals[0][2]
    def effect(delta):
        return ("+" if delta >= 0 else "−") + f"${abs(delta):,.2f}"
    return [
        f"At the same ${prices[0][0]:,.2f} close, the Opus minus Astra gap breaks down into "
        f"{effect(up_delta)} from gains above that price and {effect(down_delta)} from losses below it.",
        " · ".join(f"{label} +${up:,.2f} upside − ${down:,.2f} downside" for label, up, down in totals) +
        ". These are probability-weighted dollars per share across each analyst’s own scenarios, rounded."
    ]


def comparison(months, offered, distribution):
    participants = []
    for author, item in offered.items():
        value,b = item["value"],item["body"]
        ref, hurdle = (b.get("price_at"), None) if author == "house" else (b.get("quote_usd"),b.get("required_return_pct"))
        summary = dict(author=author, driver=analyst_reason(author,item,months,distribution), target=value)
        if not distribution and months == 36:
            summary["test"] = _reported_line(b, "What would change my view")
        if not distribution and (number(ref) or 0)>0 and number(value) is not None and value>=0:
            annual = (value/ref)**(12/months)-1
            summary.update(quote=ref, annual=annual, hurdle=hurdle if months==36 else None)
        participants.append(summary)
    if distribution:
        lead = "Check the share unit first. A distribution may separate one original holding into multiple securities."
        test = "Compare the value of the full holding under the same distribution assumption. Scoring is paused."
    else:
        prices = [p["target"] for p in participants if number(p["target"]) is not None]
        lead = (f"The {months}-month targets differ by ${max(prices)-min(prices):,.2f}." if len(prices)>1
                else "The ratings diverge. A directly comparable pair of prices is missing.")
        test = "Compare the business assumptions in the original reports before relying on the price gap."
        if len(participants)==2 and all("annual" in p for p in participants):
            a,b = participants
            same = a["quote"]==b["quote"] and a["hurdle"]==b["hurdle"] and number(a["hurdle"]) is not None
            if same:
                threshold = a["hurdle"]/100
                lead += (f" Both used ${a['quote']:,.2f} and a {threshold:.1%} annual hurdle.")
                test = (f"With no dividends, ${a['quote']*(1+threshold)**(months/12):,.2f} at the horizon "
                        "would meet that hurdle. Compare the earnings and multiple each analyst needs.")
            elif a["quote"]!=b["quote"]:
                lead += " The analysts used different starting prices."
    details = _weighted_bridge(offered) if months == 36 and not distribution else []
    return dict(title=f"{months}-month analyst views", lead=lead, analysts=participants, test=test,
                detail=details)


def _peer_bridge(method, case, multiple):
    """Vary only the peer P/E. Keep the original subject adjustment and EPS."""
    from math import isclose

    anchor = method.get("comparable_anchor") or {}
    members = anchor.get("constituents") or []
    pe, eps, applied = anchor.get("pe"),case.get("eps_at_horizon"),case.get("multiple_pe")
    if (len(members) < 2 or not all((number(x) or 0) > 0 for x in (pe,eps,applied)) or
            not isclose(eps*applied, multiple, abs_tol=.00501)):
        return
    if any(not all((number(m.get(k)) or 0)>0 for k in ("pe","price","eps","weight"))
           or not isclose(m["price"]/m["eps"], m["pe"], abs_tol=1e-7) for m in members):
        return
    total = sum(m["weight"] for m in members)
    ordered = sorted(members,key=lambda p:p["pe"])
    if anchor.get("aggregation") == "earnings_yield_v1":
        expected = total / sum(m["weight"]/m["pe"] for m in members)
        basis = "The weighted earnings yield gives"
    elif "weighted median" in str(anchor.get("source")):
        running = 0
        for m in ordered:
            running += m["weight"]
            if running >= total/2:
                expected = m["pe"]
                break
        basis = "The old weighted median selected"
    else:
        return
    if not isclose(expected,pe,abs_tol=1e-7):
        return
    low, high = ordered[0],ordered[-1]
    extremes = " and ".join(f"{m['ticker']} {m['pe']:.1f}× ({m['weight']/total:.1%} weight)" for m in (low,high))
    lead = f"Peer multiples span {extremes}. {basis} {pe:.1f}× before the company adjustment."
    scale = eps * applied / pe
    detail = (f"Holding the earnings forecast and growth and margin adjustment fixed, using only "
              f"{low['ticker']}’s multiple gives ${scale*low['pe']:,.2f}. Using only "
              f"{high['ticker']}’s gives ${scale*high['pe']:,.2f}.")
    return lead, detail


def house_gap(body, evidence, pt=None):
    """Use only that run's saved evidence. A current target cannot fill a missing historical case."""
    gap = body.get("method_disagreement") or {}
    case = (body.get("scenarios") or {}).get("base") or {}
    dcf, multiple = gap.get("dcf"),gap.get("multiple")
    if not all((number(x) or 0)>0 for x in (dcf,multiple)) or case.get("dcf") != dcf or case.get("multiple") != multiple:
        return
    label = "P/S" if case.get("multiple_ps") is not None else "P/E"
    review = body.get("gap_review") or {}
    driver = _short(review.get("gap_driver"))
    test = _short(review.get("resolution_test"))
    val = evidence.get("valuation") or {}
    method = val.get("method") or {}
    packet = review_packet(method.get("scenario_packet") or {})
    saved = evidence.get("judge") or {}
    if packet and packet == saved.get("reviewed_scenarios"):
        assessment = saved.get("scenario_review")
        if isinstance(assessment, dict):
            driver = driver or _short(assessment.get("gap_driver"))
            test = test or _short(assessment.get("resolution_test"))
        test = test or _short((saved.get("investment_action") or {}).get("review_trigger"))
    lines = []
    hurdle = body.get("reverse_dcf") or packet.get("reverse_dcf")
    bridge = gap.get("check") or packet.get("multiple_check") or {}
    if (pt and packet and pt.as_of.isoformat() == body.get("valuation_day")
            and pt.price_at == body.get("price_at") and packet == pt.method.get("scenario_packet")
            and packet.get("forecast_id") == body.get("forecast_id")
            and scenario_summary(pt.scenarios) == body.get("scenarios")):
        hurdle = hurdle or reverse_dcf(pt.scenarios["base"],pt.as_of,pt.price_at)
        rebuilt = explain_gap(pt.method,pt.scenarios,pt.price_at,as_of=pt.as_of) or {}
        if not bridge or rebuilt.get("sales_test"):
            bridge = rebuilt
    if hurdle:
        n, end = hurdle["year_three_income"],hurdle["mature_income"]
        lines.append(f"Annual net income moves from {_money(n)} in year three to {_money(end)} "
                     f"in year {3+hurdle['years']} ({end/n-1:+.0%}). "
                     f"Keeping it flat after year three gives a present value of ${hurdle['flat_value']:,.2f} "
                     f"versus ${hurdle['present_value']:,.2f} modeled today in that run.")
    if bridge.get("same_margin_value") is not None:
        lines.append(f"The historical P/E assumes {bridge['historical_margin']:.2%} net margins. "
                     f"The model applies it at {bridge['scenario_margin']:.2%}. "
                     f"Using the same margin gives ${bridge['same_margin_value']:,.2f} on that sales base.")
    scale = bridge.get("sales_test")
    if scale:
        lines.append(f"At the same share count and sales multiple, {_money(scale['flat_price_sales'])} "
                     "of annual revenue would leave the share price flat over 12 months.")
        if scale.get("flat_sales_value") is not None:
            lines.append(f"Keeping sales at the trailing {_money(scale['last_sales'])} gives "
                         f"${scale['flat_sales_value']:,.2f} instead of ${multiple:,.2f} at the same multiple.")
    cash = bridge.get("cash_after_capex_margins")
    if cash:
        lines.append("Cash after capital spending as a share of sales in years one to three · " +
                     " → ".join(f"{v:.1%}" for v in cash) + ".")
    if bridge.get("median_pe"):
        lines.append(f"{bridge['observations']} post-filing prices give {bridge['median_pe']:.1f}× "
                     f"on ${bridge['eps']:.2f} {bridge['unit']}. Using the latest four observations gives "
                     f"${bridge['recent_value']:,.2f}, excluding them gives ${bridge['excluding_recent_value']:,.2f}.")
    eps = case.get("eps_at_horizon")
    if (number(eps) or 0)>0:
        lines.append(f"On the same ${eps:.2f} forward GAAP EPS at the target date, the two prices imply "
                     f"{dcf/eps:.1f}× and {multiple/eps:.1f}×. These are outputs of the models.")
    stress = method.get("cash_stress") or {}
    if stress.get("tests"):
        tests = [t for t in stress["tests"] if t.get("test")!="base" and number(t.get("target"))]
        if tests:
            change = max(tests,key=lambda t:abs(t["target"]-dcf))
            lines.append(f"Largest tested cash or rate change · {change['test']} shifts DCF to "
                         f"${change['target']:,.2f}, a ${abs(change['target']-dcf):,.2f} move "
                         f"against a ${abs(multiple-dcf):,.2f} gap.")
    peers = _peer_bridge(method, case, multiple) if label == "P/E" else None
    if peers:
        lead, detail = peers
        lines.insert(0, detail)
    elif scale:
        lead = (f"The same margin on both sides cancels out. The P/E estimate is equivalent to "
                f"{scale['equivalent_ps']:.2f}× sales on {_money(scale['target_sales'])} of forecast annual revenue.")
    elif bridge.get("same_margin_value") is not None:
        lead = (f"The multiple came from a {bridge['historical_margin']:.1%} margin but was applied "
                f"at {bridge['scenario_margin']:.1%}. Matching the margins gives "
                f"${bridge['same_margin_value']:,.2f} in that model.")
    elif cash:
        lead = (f"After capital spending, the model keeps {cash[0]:.1%} of sales in year one and "
                f"{cash[-1]:.1%} in year three. P/E values earnings before that cash outlay.")
    elif bridge.get("median_pe"):
        lead = (f"P/E assumes the historical median of {bridge['median_pe']:.1f}× holds. "
                f"The latest four observations alone give ${bridge['recent_value']:,.2f}.")
    elif label == "P/E" and (number(eps) or 0) > 0:
        lead = (f"On the same ${eps:.2f} of forward GAAP earnings, DCF implies {dcf/eps:.1f}× "
                f"and the comparison implies {multiple/eps:.1f}×. Check growth duration and the discount rate.")
    elif label=="P/S":
        lead = "The sales multiple prices revenue. DCF depends on the share of those sales left as cash after dilution."
    else:
        lead = "The multiple prices forecast earnings. DCF also depends on cash conversion, growth duration and risk."
    return dict(title=f"12-month base case · DCF ${dcf:,.2f} vs {label} ${multiple:,.2f}",
                lead=lead, detail=lines, driver=driver, hurdle=hurdle,
                test=test or _short((body.get("assignment") or {}).get("driver")))


def _verified_display_gap(body, evidence):
    """Allow historical explanation only when the duplicate was the sole mismatch.

    Never rewrite the recorded reconciliation, eligibility, verdict or method scores.
    """
    from app.reconciliation.audit import Audit
    from app.reconciliation.valuation import pricing

    value = evidence["valuation"]
    method = value["method"]
    packet = review_packet(method["scenario_packet"])
    judge = evidence["judge"]
    gap = body["method_disagreement"]
    if (not gap.get("message") or not gap.get("check") or gap["check"] != packet.get("multiple_check")
            or body != evidence["decision"] or value["scenarios"] != body["scenarios"]
            or body["price_at"] != value["price_at"] or body["forecast_id"] != packet["forecast_id"]
            or gap != method["disagreement"] or judge.get("reviewed_scenarios") != packet):
        return False
    audit = Audit()
    pricing(audit,value,judge)
    return not audit.findings and audit.measures.get("priced_cases") == 3


async def investigations(db, runs):
    """Batch-load only vintages which have visible disagreements."""
    ids, keys = set(),set()
    for ticker,reports,_,_ in runs.values():
        h = reports.get("house")
        if (h and h.status == "published" and h.body.get("method_disagreement")
                and not any(f["level"] == "block" and f.get("code") != "method_review"
                            for f in (h.body.get("reconciliation") or {}).get("findings", []))):
            ids.add(h.evidence_id)
            try:
                keys.add((ticker, date.fromisoformat(h.body["valuation_day"])))
            except (KeyError, TypeError, ValueError):
                continue
    evidence, prices = {},{}
    if ids:
        evidence = dict((await db.execute(select(ResearchEvidence.id,ResearchEvidence.payload)
                                          .where(ResearchEvidence.id.in_(ids)))).all())
        prices = {(p.ticker,p.as_of):p for p in await db.scalars(select(PriceTarget).where(
            tuple_(PriceTarget.ticker,PriceTarget.as_of).in_(keys)))}
    out = {}
    for key,(ticker,reports,splits,distribution) in runs.items():
        results = []
        h = reports.get("house")
        if h and h.evidence_id in ids:
            try:
                pt = prices.get((ticker,date.fromisoformat(h.body["valuation_day"])))
                sealed = evidence.get(h.evidence_id,{})
                blocked = any(f["level"]=="block" for f in (h.body.get("reconciliation") or {}).get("findings",[]))
                insight = house_gap(h.body,sealed,pt) if not blocked or _verified_display_gap(h.body,sealed) else None
            except (KeyError, TypeError, AttributeError, ValueError, ArithmeticError):
                # Incomplete archives should leave the original notice visible.
                insight = None
            if insight:
                if blocked:
                    insight["restored_notice"] = h.body["method_disagreement"]["message"]
                    insight["lead"] = "Calculation rechecked. The original entry decision stays deferred. " + insight["lead"]
                results.append(insight)
        for months, participants in splits.items():
            results.append(comparison(months,participants,distribution))
        if results:
            out[key]=results
    return out
