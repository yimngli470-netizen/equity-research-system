"""One read model for coverage, holdings and company detail. Never dispatch jobs here."""
from datetime import timedelta
from collections import defaultdict
from math import isclose

from sqlalchemy import select

from app.assessments.opinion import opinion_basis, target_problem
from app.assessments.specialist_review import specialist_review
from app.assessments.history import LINKED_HOUSE_SINCE, requested_authors
from app.assessments.performance import after, day_of, distribution_review, positive
from app.decision.presentation import house_view
from app.models.assessment import AssessmentReport as Report, AssessmentRun as Run
from app.models.portfolio import PortfolioPosition
from app.models.price import DailyPrice
from app.models.price_target import PriceTarget
from app.models.stock import Stock
from app.timing.calendar import NY, session
from app.valuation_model.presentation import _current_method

AUTHORS = ("house", "opus", "astra")
MAX_AGE = 35


def completed(now):
    local = now.astimezone(NY)
    day = local.date() - timedelta(days=int(local.hour < 16))
    try:
        while not session(day):
            day -= timedelta(days=1)
        return day
    except ValueError:
        return None


async def members(db):
    # Active is the operating coverage list. An older index import may still
    # carry the universe tier after the user started following the company.
    return set(await db.scalars(select(Stock.ticker).where(Stock.active.is_(True))))


def attempt(run, report, author, facts):
    if not run:
        return "no_request"
    if author not in requested_authors(facts) or (author == "house" and run.as_of < LINKED_HOUSE_SINCE and not report):
        return "not_requested"
    return report.status if report else "pending"


def _same_model(body, price):
    method = price.method or {}
    packet = method.get("scenario_packet") or {}
    model = method.get("specialist_model")
    if not (model or body.get("specialist_id") or packet.get("specialist_id")):
        return bool(body.get("forecast_id") and body["forecast_id"] == packet.get("forecast_id"))
    from app.valuation_model import specialist_pricing as sp
    from app.valuation_model.target import scenario_summary
    try:
        model = sp.replay(model)
        return (body.get("forecast_id") is None and price.forecast_as_of is None
                and price.ticker == model["ticker"] and str(price.as_of) == model["valuation_date"]
                and method["price_date"] == model["price_date"] and price.price_at == model["price"]
                and method["target_date"] == model["target_date"] and body.get("specialist_basis") == model["basis"]
                and packet == sp.packet(method, model) and packet["specialist_id"] == body.get("specialist_id")
                and body.get("scenarios") == scenario_summary(price.scenarios))
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        return False


def linked(body, day, price):
    """The mutable price_targets table must match the publication even across same-day reruns."""
    if not price or price.as_of != day or price.horizon_months != 12 or body.get("valuation_day") != str(day):
        return False
    method = price.method or {}
    due = day_of(method.get("target_date"))
    issued = day_of(body.get("price_date"))
    return bool(issued and issued <= day and (day-issued).days <= 7 and positive(price.price_at)
        and body.get("price_at") == price.price_at and body.get("price_date") == method.get("price_date")
        and _same_model(body, price)
        and body.get("probabilities") == price.probabilities and method.get("status") == "ready"
        and due == after(day, 12) and positive(price.price_target)
        and body.get("targets") == [{"date": str(due), "usd": price.price_target}])


def _revision(facts, periods):
    saved = {x.get("period_end_date"): x for x in (facts.get("financials") or [])[:4]}
    for period in periods[:4]:
        old = saved.get(str(period["period_end_date"]))
        if not old:
            continue
        for k in ("revenue", "operating_income", "net_income", "free_cash_flow", "operating_cash_flow", "eps"):
            if k in old and k in period and old[k] != period[k]:
                return "The reported " + k.replace("_", " ") + " changed for " + str(period["period_end_date"]) + "."
    return None


def _prior(report, day):
    b = report.body
    return dict(run=report.run_id, report=report.id, day=day, issued=report.event_at, verdict=report.verdict,
                status=b.get("status"), quote=b.get("price_at"), quote_day=b.get("price_date"),
                target=(b.get("targets") or [{}])[0].get("usd"), evidence=report.evidence_id)


async def publications(db, names, now):
    # Request order wins over completion order. A retry on a superseded request is history.
    result = {t: {} for t in names}
    last_valid = {}
    history = (await db.execute(select(Run.ticker, Run.as_of, Report)
            .join(Report, Report.run_id == Run.id)
            .where(Run.ticker.in_(names), Run.origin != "archived_vintage",
                   Run.recorded_at <= now, Run.event_at <= now, Report.author.in_(AUTHORS),
                   Report.status == "published", Report.event_at <= now, Report.recorded_at <= now)
            .order_by(Run.event_at.desc(), Run.recorded_at.desc(), Run.id.desc(), Report.attempt.desc()))).all()
    affected = {r.run_id for _, _, r in history if distribution_review({r.author:r})}
    for t, day, report in history:
        result[t].setdefault(report.author, _prior(report, day))
        if report.run_id in affected:
            if result[t][report.author]["run"] == report.run_id:
                result[t][report.author]["target"] = None
            continue
        if report.author != "house" or t in last_valid:
            continue
        b = report.body
        view = house_view(report.verdict, b.get("judge_leaning"), b.get("report_markdown"))
        if (view and view.get("ownership") and not view["review"] and b.get("valuation_day") == str(day)
                and b.get("status") == "ready" and not b.get("method_disagreement")
                and not any(f["level"] == "block" for f in (b.get("reconciliation") or {}).get("findings", []))
                and positive((b.get("targets") or [{}])[0].get("usd"))
                and day_of(b["targets"][0].get("date")) == after(day, 12)):
            last_valid[t] = _prior(report, day)
    return result, last_valid


def recommendation(row, *, run, facts, reports, periods, price, quote, expected, now, health, scope,
                   basis=None, specialist=None, reviewed_packet=None):
    view = row.get("view") or {}
    h = reports.get("house")
    body = h.body if h and h.status == "published" else {}
    status = {a: attempt(run, reports.get(a), a, facts) for a in AUTHORS}
    day = row["day"]
    reasons = []
    target_error = None
    risk = next((r for r in row["risks"] if r["kind"] in ("breach", "check")), None)
    if status["house"] != "published":
        reasons.append({"no_request": "No company research request on file.",
                        "not_requested": "This request covered independent analysts only.",
                        "failed": "The latest House request failed.",
                        "pending": "The latest request has no House publication yet."}[status["house"]])
    else:
        if day > now.date() or body.get("valuation_day") != str(day):
            reasons.append("The House decision and the request have different dates.")
        if (now.date() - day).days > MAX_AGE:
            reasons.append("House research is over 35 days old.")
        if row["house_publication"]["blocked"]:
            reasons.append("The published inputs did not reconcile.")
        if not view.get("ownership"):
            reasons.append("The report has no supported ownership thesis.")
        fund_basis = bool(basis and specialist and specialist["kind"] == "fund" and specialist["current_basis"])
        # Use a separately checked current listing basis only in place of missing domestic rows.
        approved = body.get("specialist_basis") or {}
        instrument = (row.get("investigation") or {}).get("instrument") or {}
        foreign_basis = bool(approved.get("kind") == "foreign" and approved.get("valid")
                             and instrument.get("same_inputs") and instrument.get("valid")
                             and instrument.get("latest_close") == str(expected) and (basis or linked(body, day, price))
                             and price
                             and reviewed_packet == price.method["scenario_packet"])
        if foreign_basis:
            row["period"] = day_of(approved["period"])
        if approved and (not instrument.get("same_inputs") or not instrument.get("valid")
                         or instrument.get("latest_close") != str(expected)
                         or not price or reviewed_packet != (price.method or {}).get("scenario_packet")):
            reasons.append("Specialist inputs or the reviewed valuation changed. Recheck the latest statement and plan.")
        evidence_issue = row.get("evidence_issue", row.get("issue"))
        if row.get("distribution") and evidence_issue == "A distribution affects the price comparison. Check the share basis.":
            evidence_issue = None  # The distribution-specific explanation below includes the affected claims.
        if evidence_issue and not ((fund_basis or foreign_basis) and evidence_issue == "No current filed financials to compare."):
            if specialist and evidence_issue == "No current filed financials to compare.":
                reasons.append(specialist["reason"])
            else:
                reasons.append(evidence_issue)
        package_hold = (basis and row.get("ticker") == "FLEX" and specialist
                        and specialist["kind"] == "distribution" and view.get("label") == "Hold"
                        and body.get("status") == "unavailable" and view.get("entry") == "Wait")
        if row.get("distribution") and not package_hold:
            reasons.append(specialist["reason"] if specialist and specialist["kind"] == "distribution" else
                           "A distribution affects the price comparison. Check the share basis.")
        if revised := _revision(facts, periods):
            reasons.append(revised)
        if not (fund_basis or foreign_basis) and (not periods or (now.date() - periods[0]["period_end_date"]).days > 150):
            reasons.append("Recent quarterly evidence is missing.")
        if foreign_basis and row.get("issue") == "No current filed financials to compare.":
            row["issue"] = None
            if row.get("level") == "system" and not reasons:
                row.update(level="investigate", title="Listing reviewed", reason="Review the EUR assumptions and dollar sensitivity.")
        if body.get("status") != "ready" or body.get("method_disagreement"):
            target_error = specialist["reason"] if specialist else target_problem(body)
        elif not linked(body, day, price):
            target_error = "The 12-month target does not match this report's date, quote or forecast."
        else:
            method = _current_method(price.method, as_of=price.as_of, forecast_as_of=price.forecast_as_of,
                                     today=now.date(), latest_financial_end=row.get("period"))
            if method["status"] != "ready":
                target_error = "The valuation needs a refresh for its age, inputs or model version."
            elif method.get("disagreement") or any(f.get("level") == "block"
                    for f in (method.get("reconciliation") or {}).get("findings", [])):
                target_error = "The current model checks block this comparison."
        if view.get("review"):
            review = {"adjusted_eps": "Adjusted EPS needs comparable issuer figures.",
                      "method_disagreement": "The valuation methods disagree.",
                      "financial_reconciliation": "The forecast did not reconcile.",
                      "valuation": "The positive thesis lacks a reviewed price for entry."}
            note = view.get("eps_diagnostic") or {}
            if view["review"] == "adjusted_eps" and body.get("method_disagreement"):
                reasons.append(target_problem(body))
            if not note.get("resolved") or not body.get("method_disagreement"):
                reasons.append(note.get("detail") or review.get(view["review"], "The House deferred this decision for review."))
        if target_error and not basis:
            reasons.append(target_error)
        if view.get("eps_explanation") and body.get("status") == "ready" and (
                not price or (price.method or {}).get("scenario_packet") != reviewed_packet):
            reasons.append("The calculation changed since the EPS review.")
    if not scope:
        reasons.append("Outside active coverage and holdings.")
    if not quote or quote.date != expected or not positive(quote.close):
        reasons.append("The last completed close is missing.")
    if health["status"] == "blocked":
        reasons.append(health.get("reason") or "Required monitoring evidence is missing.")
    pending = health.get("changes") or []
    if pending:
        reasons.append(pending[0]["message"])
    if risk:
        reasons.append("Review the triggered thesis condition." if risk["kind"] == "breach"
                       else "A flagged condition needs evidence.")
    reasons = list(dict.fromkeys(reasons))
    # A dated, published rating may remain useful while a live entry is unsafe.
    opinion = view.get("label") if not reasons else None
    entry = view.get("entry") if opinion else "Deferred"
    gate = None
    if entry == "Eligible":
        if health["status"] not in {"current", "degraded"}:
            gate = "Monitoring has not confirmed the current evidence."
        elif quote.close >= row["target"]:
            gate = "The close reached the original target."
        elif quote.close > body["price_at"] and not isclose(quote.close, body["price_at"], abs_tol=.005):
            gate = "The price has risen above the reviewed entry quote."
        if gate:
            entry = "Deferred"
    reason = next(iter(reasons), None) or gate
    if opinion and basis:
        entry = "Deferred" if opinion == "Hold" else "Avoid"
    return dict(policy="covered-v2", status="current" if opinion else "withheld", label=opinion,
                rating_basis=basis if opinion else None, recheck=view.get("eps_explanation") if opinion else None,
                pricing="rated_only" if basis and opinion else "priced" if opinion else "withheld",
                ownership=view.get("ownership"), entry=entry, blocked=reasons, reason=reason,
                guard=gate, quote=quote.close if quote and positive(quote.close) else None,
                quote_day=quote.date if quote else None, expected_close=expected,
                original_quote=body.get("price_at"), original_day=body.get("price_date"),
                target=row["target"] if opinion and not target_error and not row.get("distribution") else None,
                target_day=row["target_day"] if opinion and not target_error and not row.get("distribution") else None,
                target_reason=target_error, eps_diagnostic=(view.get("eps_diagnostic") or {}).get("detail"),
                run_id=row["key"], requested=run.event_at if run else None,
                evidence_id=run.evidence_id if run else None, issued=h.event_at if body else None,
                report_id=h.id if body else None, attempts=status, as_of=day,
                change=row["changed"], next_test=row["next_test"], financials_through=row["period"],
                risk_review=bool(risk), portfolio_action=None)


def resolution(row, current, periods):
    """What has to change before the next review can clear this particular block?"""
    state = current["attempts"]["house"]
    if state in ("no_request", "not_requested"):
        return "A full company review must publish a linked House decision before it can be evaluated."
    if state != "published":
        return None
    if current.get("instrument"):
        return current["next_test"]
    if (row.get("evidence_issue") or "").startswith("New financials through") and periods:
        msg = f"Rebuild the forecast and judge review from the {periods[0]['period_end_date']} statements."
        if all(p.get("stock_based_comp") is None for p in periods):
            msg += " Separate cash-settled awards from share issuance before estimating dilution."
        return msg
    card = row.get("investigation") or {}
    if current["target_reason"] and not current["target"]:
        return card.get("test") or row.get("next_test")
    return None


async def attach(db, results, runs, reports, evidence, periods, now, packets):
    from app.assessments.conditional import current_forecast
    from app.monitoring import monitoring_summary
    from app.valuation_model.investigation import investigate
    from app.assessments.position_review import position_context

    names = [r["ticker"] for r in results]
    expected = completed(now)
    histories = defaultdict(list)
    if expected:
        for p in await db.execute(select(DailyPrice.ticker, DailyPrice.date, DailyPrice.close, DailyPrice.adj_close)
                .where(DailyPrice.ticker.in_(names), DailyPrice.date > expected-timedelta(days=90),
                       DailyPrice.date <= expected, DailyPrice.volume > 0)
                .order_by(DailyPrice.date)):
            if positive(p.close) and positive(p.adj_close):
                histories[p.ticker].append(p)
    quotes = {t: rows[-1] for t, rows in histories.items()}
    prices = {p.ticker: p for p in await db.scalars(select(PriceTarget).where(
        PriceTarget.ticker.in_(names), PriceTarget.as_of <= now.date())
        .distinct(PriceTarget.ticker).order_by(PriceTarget.ticker, PriceTarget.as_of.desc()))}
    positions = {p.ticker: p for p in await db.scalars(select(PortfolioPosition))}
    covered = await members(db)
    previous, valid = await publications(db, names, now)
    health = await monitoring_summary(db, names, now=now)
    book = await position_context(db, positions, expected, now)
    checks = await investigate(db, {r["ticker"]: r["key"] for r in results
                                   if r["key"] and r["house_publication"]["status"] == "published"}, today=now.date())
    for r in results:
        t, key = r["ticker"], r["key"]
        m = health["tickers"].get(t) or dict(status="unknown", changes=[], jobs={})
        history = histories[t]
        current_body = (reports[key]["house"].body or {}) if reports[key].get("house") else {}
        original = day_of(current_body.get("price_date"))
        if original and positive(current_body.get("price_at")):
            prior = next((p.close for p in history if p.date == original), None)
            if not prior or abs(prior/current_body["price_at"]-1) > .005:
                r["evidence_issue"] = "Verify the original close and share basis against the saved quote."
                r["issue"] = r["issue"] or r["evidence_issue"]
        run = runs[t][0] if runs[t] else None
        h = reports[key].get("house")
        saved = packets.get(h.evidence_id) if h else None
        facts = evidence.get(key, {})
        r["investigation"] = checks.get(t)
        special = specialist_review(t, r, facts, current_body, expected, as_of=now.date(), quote=quotes.get(t))
        basis = await opinion_basis(db, r, run, h, saved, prices.get(t), facts, special, now.date())
        if special:
            r["next_test"] = special["next_test"]
            if special["kind"] == "distribution" and special["checks"] and t == "FLEX":
                from app.valuation_model.investigation import _card
                r["investigation"] = _card("distribution", "FLEX and Axiom",
                    "What would a holder of one regular-way share receive?", special["reason"],
                    special["next_test"], special["checks"], f"Separation terms reviewed {special['as_of']}",
                    limited=True)
                r["investigation"]["sources"] = special["sources"]
                r["issue"] = r["reason"] = special["reason"]
                r["title"] = "Pending separation"
            elif r["investigation"]:
                r["investigation"]["checks"].extend(special["checks"])
        c = recommendation(r, run=run, facts=facts, basis=basis, specialist=special,
            reviewed_packet=((saved or {}).get("judge") or {}).get("reviewed_scenarios"),
            reports=reports[key], periods=periods[t], price=prices.get(t), quote=quotes.get(t),
            expected=expected, now=now, health=m, scope=t in covered or t in positions)
        if special:
            c["instrument"] = special["kind"]
        if c.get("rating_basis") and (r.get("investigation") or {}).get("compensation_ready"):
            c["target_reason"] = "The original forecast lacked dilution inputs. A filing estimate is now available."
        c["resolution"] = resolution(r, c, periods[t])
        if c["rating_basis"] and not c["target"] and not r.get("distribution"):
            # A linked Hold is a decision. Give the investor the concrete assumption
            # under dispute and the next issuer check from that exact review.
            reviewed = (saved or {}).get("judge") or {}
            gap = current_body.get("gap_review") or {}
            driver = gap.get("gap_driver") if isinstance(gap, dict) else None
            trigger = (reviewed.get("investment_action") or {}).get("review_trigger")
            if (current_body.get("status") == "review_required" and isinstance(driver, str)
                    and 0 < len(driver.strip()) <= 350):
                c["target_reason"] = driver.strip()
                if isinstance(trigger, str) and 0 < len(trigger.strip()) <= 350:
                    c["resolution"] = trigger.strip()
        c["conditional_forecast"] = current_forecast(r, c, run, h, saved, prices.get(t), now.date())
        r.pop("evidence_issue", None)
        if c["rating_basis"]:
            r["issue"] = None
            if r["level"] == "system":
                r.update(level="investigate", reason=c["target_reason"], title="House rating only")
        elif special and not c["label"] and r["level"] == "system":
            r.update(issue=special["reason"], reason=special["reason"], title="Evidence needed")
        trend = [p.adj_close for p in history] if len(history) >= 2 and history[-1].date == expected else []
        change = None
        if trend:
            from app.timing.calendar import shift
            try:
                if str(history[-2].date) == shift(str(expected), -1):
                    change = trend[-1]/trend[-2]-1
            except ValueError:
                pass
        c.update(trend=trend, change_pct=change, specialist_id=current_body.get("specialist_id"), forecast_id=(reports[key]["house"].body.get("forecast_id")
                 if reports[key].get("house") else None), last_published=previous[t], last_valid=valid.get(t), covered=t in covered,
                 held=r["held"], position=book["basis"].get(t, "unheld"), portfolio_guard=book["reason"])
        r.update(current=c, monitoring=m)
        if c["attempts"]["house"] == "not_requested":
            r["house_publication"]["status"] = "not_requested"
        if c["reason"] and r["level"] in ("quiet", "system"):
            title = "Pending separation" if (r.get("investigation") or {}).get("kind") == "distribution" else "Review deferred"
            r.update(level="system", reason=c["reason"], title=title)
        if c["blocked"]:
            r["reference_only"] = True
        if c["risk_review"] and r["risks"][0]["kind"] == "breach":
            r.update(level="attention", title="Review the triggered condition", reason=r["risks"][0]["text"])
        elif m.get("changes") and r["level"] != "attention":
            r.update(level="investigate", title="Evidence changed", reason=m["changes"][0]["message"])
        elif r["level"] == "quiet" and m["status"] != "current":
            r.update(level="system", title="Monitoring incomplete", reason=m.get("reason") or "No current check.")
        if c["attempts"]["house"] != "published" and r["level"] != "attention":
            r.update(level="system", title="No linked House view", reason=c["reason"])
        price = prices.get(t)
        c["street"] = (price.street_target_mean if price and c["target"] is not None
                       and positive(price.street_target_mean) and not r.get("distribution") else None)
        for item in r["independent"]:
            report = reports[key][item["author"]]
            near = report.body.get("outlook_12m") or {}
            item.update(issued=report.event_at, report_id=report.id, near_stance=near.get("stance"),
                        quote=report.body.get("quote_usd"), quote_day=report.body.get("quote_date"))
            for field, due, months in (("near", "near_due", 12), ("price", "due", 36)):
                if (not positive(item[field]) or day_of(item.get(due)) != after(r["day"], months)):
                    item[field] = None
        if r.get("distribution"):
            r.update(implied=None, disputes=[], conditional=None)
            if (r.get("investigation") or {}).get("kind") not in ("compensation", "distribution"):
                r["investigation"] = None
    return dict(monitoring={k: v for k, v in health.items() if k != "tickers"}, book=book)
