"""Small, read-only decision briefs. Never synthesize a rating or rewrite a dated report."""
import re
from collections import defaultdict
from datetime import datetime
from math import isfinite

from sqlalchemy import func, select

from app.assessments.differences import differences
from app.assessments.history import NY
from app.assessments.recommendations import attach, members
from app.assessments.investigation import analyst_reason, investigations
from app.assessments.performance import after, distribution_review
from app.valuation_model.flex_package import flex_guard
from app.decision.current import current_view, latest_price_target
from app.decision.presentation import house_view
from app.kill_signals.baseline import assessment, status_expression
from app.models.accountability import ResearchEvidence
from app.models.assessment import AssessmentReport as Report, AssessmentRun as Run
from app.models.financial import Financial
from app.models.kill_signal import KillSignalEvaluation as Eval, TickerKillSignal as Signal
from app.models.portfolio import PortfolioAccount, PortfolioPosition
from app.models.price import DailyPrice
from app.models.stock import Stock
from app.reconciliation.audit import iso, numeric

PRIORITY = ("attention", "investigate", "system", "quiet")
CASH_CLAIM = re.compile(r"(?:latest reading|currently|actual|current reading)\s+(?:of\s+)?(\d+(?:\.\d+)?)%", re.I)


def concise(value, size=225):
    if not isinstance(value, str):
        return None
    value = " ".join(value.split())
    if len(value) <= size:
        return value or None
    sentence = re.split(r"(?<=[.!?])\s", value)[0]
    if 55 <= len(sentence) <= size:
        return sentence
    for separator in (" — ", ", but ", " while ", " and "):
        clause = value[:size].rsplit(separator, 1)
        if len(clause) > 1 and len(clause[0]) >= size * .55:
            return clause[0].rstrip(",") + "…"
    return value[:size].rsplit(" ", 1)[0].rstrip(" ,·:") + "…"


def conversion(rows):
    """Only calculate trailing FCF / net income on four consecutive reported quarters."""
    if len(rows) < 4:
        return None
    rows = rows[:4]
    dates = [iso(str(r.get("period_end_date"))) for r in rows]
    if (not all(dates) or any(not 77 <= (a - b).days <= 119 for a, b in zip(dates, dates[1:]))
            or any(not numeric(r.get(k)) for r in rows for k in ("net_income", "free_cash_flow"))):
        return None
    profit = sum(r["net_income"] for r in rows)
    return sum(r["free_cash_flow"] for r in rows) / profit if profit > 0 else None


def change_in_inputs(facts, current, risks):
    old = (facts.get("financials") or [])[:4]
    if not current:
        return "No current filed financials to compare."
    if not old:
        return "No filing snapshot for this assessment."
    end = str(current[0]["period_end_date"])
    if str(old[0].get("period_end_date")) < end:
        return f"New financials through {end} arrived after this report."
    value = conversion(current)
    if value is not None:
        earlier = conversion(old)
        for r in risks:
            wording = r["signal"]
            claim = CASH_CLAIM.search(wording)
            if (claim and (r.get("evaluation") or {}).get("period_end_date") == end
                    and re.search(r"(?:free cash flow|FCF).{0,40}net income", wording, re.I)
                    and re.search(r"TTM|trailing.twelve", wording, re.I)):
                cited = float(claim[1]) / 100
                if abs(value - cited) > .01:
                    return (f"Trailing free cash flow / net income is {value:.1%} through {end}. "
                            f"The saved risk test cites {cited:.1%}. Recheck the thesis on updated data.")
        if earlier is not None and str(old[0].get("period_end_date")) == end and abs(value - earlier) > .01:
            return f"Trailing cash conversion changed from {earlier:.1%} to {value:.1%} for the same period."
    return None


def signal_read(signal):
    latest = signal.get("evaluation") or {}
    quote = latest.get("evidence_quote")
    text = signal["signal"]
    # Warnings about guidance remain watch items. Never silently call them realized breaches.
    from app.kill_signals.observations import guidance_only
    forecast = guidance_only(text, latest)
    if signal["status"] == "tripped":
        kind = "breach" if quote and latest.get("verdict") == "tripped" and not forecast else "check"
    elif latest.get("verdict") == "approaching":
        kind = "guidance" if forecast else "near"
    else:
        kind = "monitor"
    return dict(kind=kind, day=latest.get("period_end_date"), severity=signal["severity"],
                text=concise(text, 230), note=concise(latest.get("reasoning"), 300))


def prioritize(*, risk, issue, changed, disputes, stale=False):
    """Order related reviews by evidence first, then by exposure. No numerical return score."""
    if risk and risk["kind"] == "breach" and not issue:
        return "attention", "Thesis condition triggered", risk["text"], 0
    if (issue and "cash" in issue.lower()) or (risk and risk["kind"] == "check"):
        return "system", "Check the underlying evidence", issue or "The flagged condition needs a source check.", 0
    if risk and risk["kind"] in ("guidance", "near"):
        if risk["kind"] == "guidance":
            return "investigate", "Guidance watch · awaiting actuals", concise(risk.get("note"), 230) or risk["text"], 0
        return "investigate", "Near a thesis threshold", risk["text"], 0
    if issue:
        return "system", "Check the underlying evidence", issue, 0
    if changed:
        return "investigate", "House assessment changed", changed, 1
    if disputes:
        return "investigate", "Compare assumptions", disputes[0]["title"], 2
    if stale:
        return "system", "Review unavailable", "No current, comparable house assessment.", 1
    return "quiet", "No material change flagged", "No new threshold, thesis change or material spread flagged.", 0


def metric_rows(rows):
    if not rows:
        return []
    now = rows[0]
    sales, op = now.get("revenue"), now.get("operating_income")
    items = []
    if numeric(sales) and sales > 0:
        if (len(rows) >= 5 and numeric(rows[4]["revenue"]) and rows[4]["revenue"] > 0
                and 350 <= (now["period_end_date"] - rows[4]["period_end_date"]).days <= 380):
            items.append(["Sales growth · YoY", f"{sales / rows[4]['revenue'] - 1:+.1%}"])
        if numeric(op):
            items.append(["Operating margin", f"{op / sales:.1%}"])
        if numeric(now.get("free_cash_flow")):
            items.append(["FCF margin", f"{now['free_cash_flow'] / sales:.1%}"])
    cash = conversion(rows)
    if cash is not None:
        items.append(["FCF / profit · TTM", f"{cash:.1%}"])
    return items


def matching_hold(report, judge, decision, target):
    """A later EPS recheck can confirm a Hold on identical terms, never authorize entry."""
    body = report.body
    method = (target or {}).get("method") or {}
    packet = judge.get("reviewed_scenarios")
    if (not decision or decision.created_at <= report.event_at
            or decision.final_signal != "HOLD" or report.verdict != "HOLD"
            or decision.judge_leaning != body.get("judge_leaning")
            or str(decision.date) != body.get("valuation_day") or str(decision.date) != (target or {}).get("as_of")
            or not packet or packet != method.get("scenario_packet")
            or not judge.get("adjusted_eps_review_required") or method.get("disagreement")
            or method.get("status") != "ready" or body.get("status") != "ready"
            or body.get("probabilities") != target.get("probabilities")
            or body.get("targets") != [{"date": method.get("target_date"), "usd": target.get("price_target")}]
            or not numeric(target.get("price_target"))):
        return
    view = house_view(decision.final_signal, decision.judge_leaning, decision.reasoning)
    if view and not view["review"] and view["entry"] == "Wait":
        return view


def dated_view(report):
    if not report or report.status != "published":
        return None
    b = report.body
    return house_view(report.verdict, b.get("judge_leaning"), b.get("report_markdown"))


def challenged_prices(body, judge, view):
    """Expose conditional market cases only. Never create a target, rating or new eligibility."""
    from app.valuation_model.alphabet_market import MODEL
    packet = judge.get("reviewed_scenarios") or {}
    market = packet.get("market_model") or {}
    audit = body.get("reconciliation") or {}
    if (body.get("status") != "review_required" or body.get("targets") or body.get("method_disagreement")
            or not view or view.get("review") or view.get("label") != "Hold" or view.get("entry") != "Wait"
            or (judge.get("scenario_review") or {}).get("status") != "challenged"
            or not str(next(iter(body.get("issues") or []), "")).startswith("Judge challenged the scenario range.")
            or (body.get("assignment") or {}).get("price_model") != MODEL or market.get("version") != MODEL
            or not body.get("forecast_id") or packet.get("forecast_id") != body["forecast_id"]
            or not numeric(body.get("price_at")) or body["price_at"] != market.get("spot")
            or not body.get("price_date") or body["price_date"] != market.get("quote_date")
            or (audit.get("measures") or {}).get("market_cases") != 3
            or any(f.get("level") != "existing" or f.get("code") != "withheld"
                   for f in audit.get("findings", []))):
        return None
    cases = market.get("cases") or {}
    saved = body.get("scenarios") or {}
    values = []
    for name in ("bear", "base", "bull"):
        row, leg = cases.get(name) or {}, saved.get(name) or {}
        price = row.get("primary")
        if (not numeric(price) or price <= 0 or leg.get("blended") != price
                or not numeric(row.get("check")) or row["check"] <= 0 or leg.get("check_price") != row["check"]
                or not numeric(row.get("fy2027_capex")) or row["fy2027_capex"] <= 0
                or not numeric(leg.get("dcf")) or leg["dcf"] <= 0):
            return None
        values.append(price)
    if values != sorted(values):
        return None
    funding = {}
    if market.get("external_equity"):
        base = cases["base"]
        if (market.get("window") != "to_target"
                or not all(numeric(base.get(k)) for k in ("after_capex", "new_capital", "new_shares"))
                or min(base["new_capital"], base["new_shares"]) < 0):
            return None
        if base["new_capital"] and base["after_capex"] < 0:
            funding = dict(funding=dict(shortfall=-base["after_capex"]/1000,
                                         equity=base["new_capital"]/1000, shares=base["new_shares"]))
    return dict(**funding, low=values[0], base=values[1], high=values[2], check=cases["base"]["check"],
                dcf=saved["base"]["dcf"], spending=cases["base"]["fy2027_capex"]/1000,
                conflict=market.get("capital_conflict") is True)


def compare_views(old, view):
    if not old or not view:
        return None
    edits = [f"{label} {old[k]} → {view[k]}" for label, k in
             (("Ownership", "ownership"), ("Entry", "entry"), ("Rating", "label"))
             if old.get(k) and view.get(k) and old[k] != view[k]]
    return " · ".join(edits) or None


def house_publication(report):
    """Give readers the latest run's linkage fields, including failed and pending runs."""
    body = report.body if report and report.status == "published" else {}
    findings = (body.get("reconciliation") or {}).get("findings") or []
    return dict(status=report.status if report else "pending", valuation_day=body.get("valuation_day"),
                **({"specialist_id": body["specialist_id"]} if body.get("specialist_id") else {}),
                forecast_id=body.get("forecast_id"), blocked=any(f.get("level") == "block" for f in findings))


def delta_summary(reports, distribution):
    """Use only contemporaneous published reports. Keep each original investment horizon."""
    cards = []
    for author in ("opus", "astra"):
        r = reports.get(author)
        if not r or r.status != "published":
            continue
        body = r.body
        flags = (body.get("reconciliation") or {}).get("findings", [])
        blocked = any(f.get("level") == "block" for f in flags) or distribution
        target = next(iter(body.get("targets") or []), {})
        outlook = body.get("outlook_12m") or {}
        reason = analyst_reason(author, dict(body=body, value=target.get("usd")), 36, distribution) if target.get("usd") and not blocked else None
        cards.append(dict(author=author, verdict=r.verdict, blocked=blocked, driver=concise(reason, 155),
                          due=target.get("date"), price=target.get("usd") if not blocked else None,
                          near_due=outlook.get("date") if not blocked else None,
                          near=outlook.get("target_usd") if not blocked else None))
    return cards


async def risk_rows(db, names):
    # Use the same five standing AI conditions and enrollment exclusions as the stock page.
    rank = func.row_number().over(partition_by=Signal.ticker, order_by=(
        (status_expression() == "tripped").desc(), (Signal.severity == "critical").desc(),
        (Signal.severity == "high").desc(), Signal.id)).label("rank")
    top = select(Signal.id, rank).where(Signal.ticker.in_(names), Signal.source.in_(("judge", "llm")),
        Signal.status.in_(("active", "tripped"))).subquery()
    rows = (await db.execute(select(Signal, status_expression()).join(top, Signal.id == top.c.id)
                             .where(top.c.rank <= 5).order_by(top.c.rank))).all()
    latest = {r.signal_id: r for r in await db.scalars(select(Eval).where(Eval.signal_id.in_(
        [s.id for s, _ in rows])).distinct(Eval.signal_id)
        .order_by(Eval.signal_id, Eval.period_end_date.desc(), Eval.id.desc()))}
    result = defaultdict(list)
    for s, status in rows:
        e = latest.get(s.id)
        record = dict(verdict=e.verdict, evidence_quote=e.evidence_quote, period_end_date=str(e.period_end_date),
                      reasoning=e.reasoning) if e and e.ticker == s.ticker else None
        result[s.ticker].append(assessment(s, dict(signal=s.signal, severity=s.severity), record, status))
    return result


async def portfolio_weights(db, today):
    """Prefer the stated estimates. Price a share-count book only when all positions have marks."""
    positions = list(await db.scalars(select(PortfolioPosition)))
    stated = {p.ticker: getattr(p, "estimated_weight", None) for p in positions}
    if (not positions or any(w is not None for w in stated.values())
            or not all(numeric(p.shares) and p.shares > 0 for p in positions)):
        return stated
    prices = dict((await db.execute(select(DailyPrice.ticker, DailyPrice.close)
        .where(DailyPrice.ticker.in_(list(stated)), DailyPrice.date <= today)
        .distinct(DailyPrice.ticker).order_by(DailyPrice.ticker, DailyPrice.date.desc()))).all())
    cash = await db.scalar(select(PortfolioAccount.cash).order_by(PortfolioAccount.id).limit(1)) or 0
    if not numeric(cash) or cash < 0 or any(not numeric(prices.get(t)) or prices[t] <= 0 for t in stated):
        return stated
    values = {p.ticker: p.shares * prices[p.ticker] for p in positions}
    total = cash + sum(values.values())
    return {t: value / total for t, value in values.items()} if isfinite(total) and total > 0 else stated


async def briefing(db, ticker=None, *, coverage=False):
    """One batch of reads for a portfolio or a single issuer, including failed latest runs."""
    now = datetime.now(NY)
    held = await portfolio_weights(db, now.date())
    names = [ticker] if ticker else sorted(set(held) | (await members(db) if coverage else set()))
    labels = dict((await db.execute(select(Stock.ticker, Stock.name).where(Stock.ticker.in_(names)))).all())
    ranked = select(Run.id, func.row_number().over(partition_by=Run.ticker,
        order_by=(Run.event_at.desc(), Run.recorded_at.desc(), Run.id.desc())).label("n")).where(
        Run.ticker.in_(names), Run.origin != "archived_vintage", Run.event_at <= now, Run.recorded_at <= now).subquery()
    runs, reports, evidence = defaultdict(list), defaultdict(dict), {}
    for run, facts in await db.execute(select(Run, ResearchEvidence.payload)
            .join(ranked, ranked.c.id == Run.id).join(ResearchEvidence, ResearchEvidence.id == Run.evidence_id)
            .where(ranked.c.n <= 2).order_by(ranked.c.n)):
        runs[run.ticker].append(run)
        evidence[run.id] = facts
    for p in await db.scalars(select(Report).where(Report.run_id.in_(evidence.keys()),
            Report.author.in_(("house", "astra", "opus")), Report.event_at <= now, Report.recorded_at <= now)
            .order_by(Report.attempt)):
        old = reports[p.run_id].get(p.author)
        if not old or old.status != "published":
            reports[p.run_id][p.author] = p
    requests = {}
    for t, rr in runs.items():
        row = rr[0]
        items = reports[row.id]
        splits = {}
        differences([dict(author=p.author, attempt=p.attempt, body=p.body, status=p.status, verdict=p.verdict,
                          house_view=dated_view(p) if p.author == "house" else None) for p in items.values()],
                    (evidence[row.id].get("prior_daily_close") or {}).get("price"), splits=splits)
        requests[row.id] = t, items, splits, distribution_review(items) or bool(flex_guard(t, now.date(), after(now.date(), 12)))
    gaps = await investigations(db, requests)
    judge_ids = [r["house"].evidence_id for _, r, _, _ in requests.values()
                 if "house" in r and r["house"].status == "published"]
    packets = dict((await db.execute(select(ResearchEvidence.id, ResearchEvidence.payload)
                                    .where(ResearchEvidence.id.in_(judge_ids)))).all())
    risks = await risk_rows(db, names)
    periods = defaultdict(list)
    for row in (await db.execute(select(Financial.ticker, Financial.period_end_date, Financial.revenue,
            Financial.operating_income, Financial.free_cash_flow, Financial.net_income, Financial.eps,
            Financial.operating_cash_flow, Financial.stock_based_comp)
            .where(Financial.ticker.in_(names), Financial.filed_date <= now.date(), Financial.period_end_date <= now.date(),
                   Financial.as_of.is_(None) | (Financial.as_of <= now.date()))
            .order_by(Financial.period_end_date.desc()))).mappings():
        if len(periods[row.ticker]) < 5:
            periods[row.ticker].append(row)

    results = []
    for t in names:
        history = runs[t]
        run = history[0] if history else None
        key = run.id if run else None
        day = run.as_of if run else None
        h = reports[key].get("house")
        view = dated_view(h)
        if view and view["entry"] == "Eligible":
            view = current_view(h.verdict, h.body.get("judge_leaning"), h.body.get("report_markdown"),
                                day, await latest_price_target(db, t))
        body = h.body if h and h.status == "published" else {}
        saved = packets.get(h.evidence_id) if h else None
        judge = (saved or {}).get("judge") or {}
        if view and view["review"] == "adjusted_eps" and body.get("status") == "ready":
            from app.models.decision import StockDecision
            current = await db.scalar(select(StockDecision).where(
                StockDecision.ticker == t, StockDecision.date == day))
            view = matching_hold(h, judge, current, await latest_price_target(db, t)) or view
        if view and view["review"] == "adjusted_eps" and (saved or {}).get("starting_evidence") == run.evidence_id:
            from app.assessments.eps_recheck import review_hold
            view = await review_hold(db, t, h, judge, day, diagnose=True) or view
        previous = history[1] if len(history) > 1 else None
        previous_view = dated_view(reports[previous.id].get("house")) if previous else None
        change = compare_views(previous_view, view)
        signals = sorted((signal_read(r) for r in risks[t]), key=lambda s:
            ("breach", "check", "near", "guidance", "monitor").index(s["kind"]))
        risk = next(iter(signals), None)
        issue = change_in_inputs(evidence.get(key, {}), periods[t], risks[t]) if body else None
        if not body:
            issue = ("Latest house run failed." if h else "Waiting for a linked house assessment.")
        distribution = requests[key][3] if key else False
        raw = gaps.get(key, [])
        checks = [dict(title=item["title"], driver=concise(item.get("driver") or item["lead"], 235),
                       test=concise(item.get("test"), 245)) for item in raw[:2]]
        gap = body.get("method_disagreement")
        if gap and not any(x.get("hurdle") or "base case" in x["title"] for x in raw):
            checks.insert(0, dict(title="House valuation methods disagree",
                driver=concise((body.get("gap_review") or {}).get("gap_driver") or gap.get("message")),
                test=concise((body.get("gap_review") or {}).get("resolution_test"))))
        if distribution:
            issue = "A distribution affects the price comparison. Check the share basis."
        if not issue and day and (now.date() - day).days > 35:
            issue = "House research is over 35 days old."
        evidence_issue = issue
        conditional = challenged_prices(body, judge, view) if t == "GOOGL" and not issue else None
        if conditional:
            checks.insert(0, dict(title="Cash after capital spending",
                driver=(f"The base operating cash estimate implies ${conditional['base']:.2f} per share. "
                        f"EV/EBITDA implies ${conditional['check']:.2f}. Both precede capex. "
                        f"The 12-month DCF after investment is ${conditional['dcf']:.2f}."),
                test=(f"The model assumes ${conditional['spending']:.1f}B of 2027 capex. Alphabet expects significant "
                      "growth from roughly $200B. Check the next spending outlook and cash left after capex."
                      if conditional["conflict"] else
                      "Check cash after capital spending against the next issuer outlook.")))
        code = (view or {}).get("review")
        pending = not view or not view.get("ownership") or bool(code) or body.get("status") != "ready"
        if not issue and pending and not gap and not checks and not (risk and risk["kind"] != "monitor"):
            detail = str(next(iter(body.get("issues") or []), ""))
            if detail.startswith("Operating funding gap"):
                issue = "Funding capacity is unresolved in the operating forecast."
            elif "stock-compensation" in detail:
                issue = "Stock compensation is missing from the dilution model."
            elif detail.startswith("Judge challenged"):
                issue = "The judge challenged the modeled scenario range."
            else:
                issue = {"adjusted_eps": "Adjusted EPS needs comparable issuer figures.",
                     "financial_reconciliation": "The forecast did not reconcile."}.get(
                         code, concise(next(iter(body.get("issues") or []), None), 150) or "No supported valuation.")
        weight = held.get(t)
        level, title, reason, urgency = prioritize(risk=risk, issue=issue, changed=change, disputes=checks,
                                                   stale=pending)
        when = (judge.get("kill_criteria") or [{}])[0]
        checkpoint = (when.get("prediction") if isinstance(when, dict) else None)
        test = next((x["test"] for x in checks if x.get("test")), None)
        due = when.get("by_date") if isinstance(when, dict) else None
        hurdle = next((x["hurdle"] for x in raw if x.get("hurdle")), None) or body.get("reverse_dcf")
        implied = None
        if (hurdle and numeric(hurdle.get("required_growth")) and numeric(hurdle.get("years"))
                and hurdle["years"] > 0 and numeric(hurdle.get("year_three_income"))
                and hurdle["year_three_income"] > 0 and numeric(hurdle.get("mature_income"))
                and hurdle["mature_income"] > 0 and hurdle.get("price") == body.get("price_at")):
            modeled = (hurdle["mature_income"] / hurdle["year_three_income"]) ** (1 / hurdle["years"]) - 1
            if isfinite(modeled):
                implied = dict(required=hurdle["required_growth"], modeled=modeled, years=hurdle["years"],
                               price=hurdle["price"], date=body.get("price_date"))
        dates = [r["period_end_date"] for r in periods[t]]
        target = next(iter(body.get("targets") or []), {})
        reasons = judge.get("decisive_factors") or []
        thesis = concise(judge.get("verdict_summary") or (reasons[0] if reasons else None), 235)
        if conditional and conditional["conflict"]:
            thesis = ("The business can grow while cash available to shareholders shrinks. The judge withheld "
                      "a price target because both market estimates leave out capital spending and the base "
                      "case assumes it falls next year.")
        if issue and "cash" in issue.lower():
            thesis = None  # The preserved text can repeat the superseded figure.
        review_test = None
        assignment = body.get("assignment") or {}
        if (not evidence_issue and not code and view and (assignment.get("price_model") in ("etn-cycle-2", "amat-equipment-1")
                or assignment.get("cash_policy") == "2026q3-calendar-v2")):
            review_test = concise((judge.get("investment_action") or {}).get("review_trigger"), 300)
        results.append(dict(ticker=t, review_test=review_test, name=labels.get(t), weight=weight, held=t in held, level=level, title=title,
            reason=reason, urgency=urgency, day=day, key=key, thesis=thesis, view=view, issue=issue,
            changed=change, previous=previous.as_of if previous else None, metrics=metric_rows(periods[t]),
            period=dates[0] if dates else None, risks=signals, implied=implied, disputes=checks[:2],
            evidence_issue=evidence_issue, next_test=test or concise(checkpoint, 220), next_event=None if test else concise(due, 75),
            distribution=distribution, independent=delta_summary(reports[key], distribution), house_publication=house_publication(h),
            target=target.get("usd") if body.get("status") == "ready" else None,
            target_day=target.get("date"), reference_only=bool(pending or issue), conditional=conditional,
            driver=concise((body.get("assignment") or {}).get("driver"), 180)))
    context = await attach(db, results, runs, reports, evidence, periods, now, packets)
    # Within a tier, give a twofold increase in estimated exposure enough weight
    # to outrank a lower-exposure item one urgency step up.
    def order(r):
        weight = r["weight"] or 0
        severity = 1.5 if r["risks"] and r["risks"][0]["severity"] == "critical" and r["urgency"] == 0 else 1
        return PRIORITY.index(r["level"]), -(weight * severity / (1 + r["urgency"])), r["urgency"], r["ticker"]
    results.sort(key=order)
    rotation = await db.scalar(select(ResearchEvidence.payload).where(
        ResearchEvidence.payload["kind"].astext == "weekly_portfolio_review",
        ResearchEvidence.payload["week"].astext <= str(now.date()))
        .order_by(ResearchEvidence.payload["week"].astext.desc()).limit(1))
    return dict(**context, rows=results, as_of=now.date(), rotation=(rotation or {}).get("week"),
                focus=[t for t in (rotation or {}).get("symbols", []) if t in held])
