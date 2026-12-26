"""Read-only scorecard. Never rewrite a forecast when the market or a later opinion changes."""
import re
from bisect import bisect_left, bisect_right
from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from math import isfinite
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.assessments.decision_history import DIRECTION, POLICY, for_row, receipts
from app.assessments.decision_grades import (frozen_grade, next_close, publication_day, return_receipts,
                                            scorecard, select_primary)
from app.assessments.decision_actuals import component_summary
from app.assessments.history import LINKED_HOUSE_SINCE, requested_authors
from app.decision.presentation import house_view
from app.models.accountability import ResearchEvidence
from app.models.assessment import AssessmentRun, AssessmentReport
from app.models.decision import StockDecision
from app.models.financial import Financial
from app.models.portfolio import PortfolioPosition
from app.models.price import DailyPrice
from app.models.price_target import PriceTarget

NY = ZoneInfo("America/New_York")
AUTHORS = ("house", "opus", "astra")
BAND = POLICY["band"]
TOLERANCE = POLICY["target_tolerance"]


def after(day, months):
    year, offset = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, offset + 1, min(day.day, monthrange(year, offset + 1)[1]))


def day_of(s):
    try:
        return date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def positive(v):
    return type(v) in (float, int) and isfinite(v) and v > 0


def issued_forecast(report):
    """Only the original House publication may supply this unscored display field."""
    if not report or report.author != "house" or report.status != "published":
        return None
    forecast = report.body.get("conditional_forecast")
    if not isinstance(forecast, dict) or forecast.get("source") != "issued":
        return None
    if (forecast.get("confidence") in ("low", "moderate") and forecast.get("kind") in ("market", "valuation")
            and all(positive(forecast.get(k)) for k in ("low", "usd", "high"))
            and forecast["low"] <= forecast["usd"] <= forecast["high"]
            and forecast.get("date") and forecast["date"] == report.body.get("target_date")):
        return forecast
    return None


def distribution_review(reports):
    """A package including a planned distribution cannot be scored as one ticker."""
    for report in reports.values():
        if report.status != "published":
            continue
        text = report.body.get("report_markdown") or ""
        # Require a local entitlement to securities. A share class, a conversion
        # ratio for another investment and a distribution agreement can coexist.
        normalized = re.sub(r"\s+", " ", text.translate(str.maketrans("", "", "*_\x60")))
        event = (r"\b(?:share dividend|dividend of (?:one|a|\d+) (?:class [a-z] )?shares?|"
                 r"distribution (?:of |in )?(?=[^.!?]{0,50}\b(?:class [a-z]|shares?|stock)\b)|"
                 r"(?:stock|share|one.for.one|class [a-z]) distribution)\b")
        for notice in re.finditer(event, normalized, re.I):
            context = normalized[max(0, notice.start()-200):notice.end()+210]
            if (re.search(r"\bclass [a-z] (?:common )?(?:shares?|stock)\b", context, re.I)
                    and re.search(r"\b(?:for (?:each|every)|per listed share|one.for.one|1.for.1|"
                                  r"per (?:existing |original )?share held(?: today)?)\b", context, re.I)):
                return True
        if (re.search(r"\bspin[- ]?off\b|\bpost[- ]?spin\b", text, re.I)
                and re.search(r"\b(?:combined value per (?:current|original) share|distribution date|"
                              r"shares? for (?:each|every)|one[- ]for[- ]one distribution)\b", text, re.I)):
            return True
    return False


def grade(row, bars, benchmark, sessions, months):
    """Both legs must have the exact same entry/exit sessions. bars[date] = (close, adjusted)."""
    day = row["day"]
    i = bisect_right(sessions, day)
    due = after(day, months)
    j = bisect_left(sessions, due)
    target = row.get("target")
    maturity = row.get("target_day")
    out = {"due": due, "correct": None, "target_hit": None, "direction_hit": None,
           "entry": None, "mark": None, "excess": None, "reason": "Waiting for next close"}
    if row.get("distribution_review"):
        return {**out, "reason": "Verify distribution",
                "target_issue": "Check the original share and all distributed securities before grading."}
    if i == len(sessions):
        return out
    start = sessions[i]
    if start - day > timedelta(days=7) or start not in bars:
        return {**out, "reason": "Missing entry close"}
    out.update(entry=start, entry_price=bars[start][0])
    stance = DIRECTION.get((row.get("rating") or "").upper().replace("_", " "))
    out["reason"] = "Checkpoint pending" if stance is not None else "No directional call"
    end = sessions[min(j, len(sessions) - 1)]
    if end in bars and end > start and end <= due + timedelta(days=7):
        stock = bars[end][1] / bars[start][1] - 1
        spy = benchmark[end][1] / benchmark[start][1] - 1
        excess = stock - spy
        out.update(mark=end, mark_price=bars[end][0], stock=stock, spy=spy, excess=excess)
        if end >= due and stance is not None:
            actual = 1 if excess > BAND + 1e-10 else -1 if excess < -BAND - 1e-10 else 0
            out.update(correct=actual == stance, reason="Checkpoint complete",
                       outcome={-1: "lagged SPY", 0: "finished within the SPY band", 1: "beat SPY"}[actual],
                       expected={-1: "underperformance", 0: "a result near SPY", 1: "outperformance"}[stance])
    elif end > start:
        out["reason"] = "Missing matching close"
    ref = row.get("reference")
    prior = row.get("reference_day")
    # Historical nominal targets cannot simply be compared to split-restated closes.
    if target and maturity and maturity > day:
        k = bisect_left(sessions, maturity)
        if k < len(sessions):
            when = sessions[k]
            if when - maturity > timedelta(days=7) or when not in bars:
                out["target_issue"] = "Missing price on the target date"
            elif not positive(ref) or prior not in bars or abs(bars[prior][0] / ref - 1) > 0.005:
                out["target_issue"] = "Check share basis or original reference close"
            else:
                close = bars[when][0]
                error = (target - close) / close
                out.update(target_mark=when, actual_price=close, target_error=error,
                           target_hit=abs(error) <= TOLERANCE + 1e-10)
                if target != ref:
                    out["direction_hit"] = (target - ref) * (close - ref) > 0
    return out


def nonoverlapping(graded):
    """First eligible call, then the next one after that ticker's return window closes."""
    through = {}
    for item in sorted(graded, key=lambda r: (r["entry"], str(r.get("issued", "")), r["key"])):
        name = item["ticker"]
        if name in through and item["entry"] <= through[name]:
            continue
        through[name] = item["mark"]
        yield item


def summarize(rows):
    summary = {}
    matched = defaultdict(set)
    for row in rows:
        if row.get("correct") is not None and not row["legacy"]:
            matched[(row["key"], row["entry"], row["mark"])].add(row["author"])
    for author in AUTHORS:
        all_rows = [r for r in rows if r["author"] == author]
        selected = [r for r in all_rows if r["status"] == "published"]
        graded = [r for r in selected if r.get("correct") is not None]
        opinions = [r for r in graded if not r.get("deferred")]
        spaced = list(nonoverlapping(graded))
        for r in spaced:
            r["spaced"] = True
        pairs = [r for r in graded if len(matched[(r["key"], r["entry"], r["mark"])]) == len(AUTHORS)]
        priced = [r for r in selected if r.get("target_hit") is not None]
        directions = [r for r in priced if r["direction_hit"] is not None]
        summary[author] = dict(published=len(selected), total=len(all_rows), graded=len(graded),
            deferred=sum(bool(r.get("deferred")) for r in selected),
            opinions=len(opinions), opinion_hits=sum(r["correct"] for r in opinions),
            spaced=len(spaced), spaced_hits=sum(r["correct"] for r in spaced),
            hits=sum(r["correct"] for r in graded), paired=len(pairs), paired_hits=sum(r["correct"] for r in pairs),
            priced=len(priced), target_hits=sum(r["target_hit"] for r in priced),
            direction_count=len(directions), direction_hits=sum(r["direction_hit"] for r in directions),
            tickers=len({r["ticker"] for r in graded}),
            hold_hits=sum(abs(r["excess"]) <= BAND + 1e-10 for r in graded),
            reduce_hits=sum(r["excess"] < -BAND - 1e-10 for r in graded),
            buy_hits=sum(r["excess"] > BAND + 1e-10 for r in graded),
            mean_error=sum(abs(r["target_error"]) for r in priced) / len(priced) if priced else None)
    return summary


def row_for(run, p, author, facts, now, *, annual=False):
    body = p.body if p else {}
    quote = facts.get("prior_daily_close") or {}
    target = next(iter(body.get("targets") or []), {})
    event = p.event_at if p else run.event_at
    published = event.astimezone(NY).date()
    status = p.status if p else ("incomplete" if now - event > timedelta(hours=2) else "pending")
    first = next(iter(facts.get("financials") or []), {})
    issues = list(body.get("issues") or [])
    issues.extend(f["detail"] for f in (body.get("reconciliation") or {}).get("findings", [])
                  if f["level"] in ("block", "review", "gap") and f["detail"] not in issues)
    if author != "house" and not first and not facts.get("independent_inputs") and not body.get("input_policy"):
        issues.append("The independent starting packet contained no quarterly statements. Check the analyst’s own sources.")
    view = (house_view(p.verdict, body.get("judge_leaning"), body.get("report_markdown"))
            if author == "house" and status == "published" else None)
    use_house = author == "house" and body.get("price_date") and body.get("price_at")
    near = body.get("outlook_12m") if author != "house" else None
    rating = p.verdict if p else None
    if annual and author != "house":
        if not near and status == "published":
            status = "no 12m outlook"
        rating = (near or {}).get("stance")
        target = {"usd": (near or {}).get("target_usd"), "date": (near or {}).get("date")}
    return dict(key=run.id, ticker=run.ticker, legacy=False, author=author, day=published,
        issued=event, status=status, rating=rating, outlook_12m=near, model=p.model if p else None,
        target=target.get("usd") if positive(target.get("usd")) else None, target_day=day_of(target.get("date")),
        reference=body["price_at"] if use_house else quote.get("price"),
        analyst_quote=body.get("quote_usd"), analyst_quote_day=day_of(body.get("quote_date")),
        hurdle=body.get("required_return_pct"),
        reference_day=day_of(body["price_date"] if use_house else quote.get("date")),
        house_view=view, deferred=bool(view and view["review"]), risk_flags=body.get("risk_flags", []), judge_leaning=body.get("judge_leaning"),
        rationale=body.get("report_markdown") or body.get("error") or "", issues=issues,
        attempts=p.attempt if p else 0, original_quarter=first.get("period_end_date"),
        original_revenue=first.get("revenue"), original_eps=first.get("eps"))


async def _show_eps_rechecks(db, rows, groups, now):
    """Attach evidence of a later same-day confirmation without regrading the issued call."""
    from app.assessments.briefing import matching_hold
    candidates = {}
    for row in rows:
        if (row.get("house_view") or {}).get("review") != "adjusted_eps" or not row.get("target"):
            continue
        report = groups[row["key"]][2]["house"]
        candidates[report.id] = row, report
    if not candidates:
        return
    query = (select(AssessmentReport.id, ResearchEvidence.payload["judge"], StockDecision, PriceTarget)
             .select_from(AssessmentReport)
             .join(ResearchEvidence, ResearchEvidence.id == AssessmentReport.evidence_id)
             .join(AssessmentRun, AssessmentRun.id == AssessmentReport.run_id)
             .join(StockDecision, (StockDecision.ticker == AssessmentRun.ticker)
                   & (StockDecision.date == AssessmentRun.as_of))
             .join(PriceTarget, (PriceTarget.ticker == StockDecision.ticker)
                   & (PriceTarget.as_of == StockDecision.date))
             .where(AssessmentReport.id.in_(list(candidates)), StockDecision.created_at <= now))
    for key, judge, decision, pt in await db.execute(query):
        row, report = candidates[key]
        target = dict(as_of=str(pt.as_of), price_target=pt.price_target,
                      probabilities=pt.probabilities, method=pt.method)
        if matching_hold(report, judge or {}, decision, target):
            row["eps_hold_confirmed"] = True


async def performance(db, months=3, scope="all", ticker="", vintage="all", *, annual=False):
    now = datetime.now(timezone.utc)
    local = now.astimezone(NY)
    cutoff = local.date() if local.hour >= 16 else local.date() - timedelta(days=1)
    held = set(await db.scalars(select(PortfolioPosition.ticker)))
    def include(name):
        return not ticker or name == ticker.upper()
    rows, captured = [], set()
    results = await db.execute(select(AssessmentRun, ResearchEvidence.payload, AssessmentReport)
        .join(ResearchEvidence, ResearchEvidence.id == AssessmentRun.evidence_id)
        .outerjoin(AssessmentReport, AssessmentRun.id == AssessmentReport.run_id)
        .where(AssessmentRun.origin != "archived_vintage", AssessmentRun.event_at <= now)
        .order_by(AssessmentReport.attempt))
    groups = {}
    for run, facts, p in results:
        if not include(run.ticker):
            continue
        reports = groups.setdefault(run.id, (run, facts, {}))[2]
        if p and p.event_at <= now:
            reports[p.author] = p
            if p.author == "house" and p.status == "published":
                captured.add((run.ticker, day_of(p.body.get("valuation_day")) or p.event_at.astimezone(timezone.utc).date()))
    # The original question had no annual field. A failed request counts once
    # the saved question asks for an outlook, even if neither analyst succeeded.
    annual_runs = set()
    if annual and groups:
        annual_runs = set(await db.scalars(select(AssessmentReport.run_id)
            .join(ResearchEvidence, ResearchEvidence.id == AssessmentReport.evidence_id)
            .where(AssessmentReport.run_id.in_(groups.keys()), AssessmentReport.author.in_(("opus", "astra")),
                   AssessmentReport.event_at <= now,
                   ResearchEvidence.payload["request"]["prompt"]["outlook_date"].as_string().is_not(None))))
    from app.assessments.differences import differences
    requests, publications = await receipts(db, groups.keys())
    reviews = {}
    for run, facts, reports in groups.values():
        if annual and run.id not in annual_runs and not any(
                r.body.get("outlook_12m") for r in reports.values()):
            continue
        splits = {}
        notices = differences([{"attempt": r.attempt, "author": r.author, "status": r.status,
            "verdict": r.verdict, "body": r.body, "house_view": house_view(r.verdict, r.body.get("judge_leaning"),
                r.body.get("report_markdown")) if r.author == "house" else None}
            for r in reports.values()], (facts.get("prior_daily_close") or {}).get("price"), splits=splits)
        needs_review = distribution_review(reports)
        house = reports.get("house")
        if notices or (house and house.body.get("method_disagreement")):
            if annual:
                splits.pop(36, None)
            reviews[run.id] = run.ticker, reports, splits, needs_review
        for author in requested_authors(facts):
            p = reports.get(author)
            # Old independent-only releases never requested a linked house publication.
            if not p and author == "house" and run.as_of < LINKED_HOUSE_SINCE and run.id not in requests:
                continue
            row = row_for(run, p, author, facts, now, annual=annual)
            request = requests.get(run.id)
            decision = for_row(publications.get(p.id), annual=annual) if p else None
            if request:
                row.update(registered_request=True, held_at_issue=request["held"], decision=decision)
            if decision:
                row.update(held_at_issue=decision["held"], day=publication_day(decision),
                           deferred=bool(decision["abstention"]), rating=decision["original"])
                if row.get("house_view"):
                    row["house_view"]["entry"] = decision["entry"]
            row["differences"] = [d for d in notices if not annual or not d.startswith("36-month")]
            if needs_review:
                row["distribution_review"] = True
            elif author == "house" and (forecast := issued_forecast(p)):
                row["conditional_forecast"] = forecast
            rows.append(row)
    await _show_eps_rechecks(db, rows, groups, now)
    if vintage == "all" and not annual and scope == "all":
        old = await db.execute(select(StockDecision, PriceTarget).outerjoin(PriceTarget,
            (StockDecision.ticker == PriceTarget.ticker) & (StockDecision.date == PriceTarget.as_of))
            .where(StockDecision.created_at <= now))
        for d, pt in old:
            if not include(d.ticker) or (d.ticker, d.date) in captured:
                continue
            method = (pt.method or {}) if pt else {}
            usable = pt and method.get("status") in (None, "ready") and positive(pt.price_target)
            view = house_view(d.final_signal, d.judge_leaning, d.reasoning)
            rows.append(dict(key=f"daily-{d.id}", house_view=view, deferred=bool(view and view["review"]), ticker=d.ticker, legacy=True, author="house",
                status="published", issued=d.created_at, day=d.created_at.astimezone(NY).date(),
                rating=d.final_signal, model="House · daily archive", rationale=d.reasoning,
                risk_flags=d.risk_flags or [], judge_leaning=d.judge_leaning,
                target=pt.price_target if usable else None, target_day=day_of(method.get("target_date")),
                reference=pt.price_at if pt else None, reference_day=day_of(method.get("price_date")),
                attempts=1, issues=method.get("issues") or []))
    # Select before presentation filters. A change in membership, model or data
    # availability cannot promote an overlapping or previously ungraded call.
    for row in rows:
        if row.get("decision"):
            row.update(due=after(row["day"], months),
                       scheduled_entry=next_close(row["day"] + timedelta(days=1)),
                       scheduled_exit=next_close(after(row["day"], months)))
    select_primary(rows)
    if scope == "book":
        rows = [r for r in rows if r.get("held_at_issue")]
    if vintage == "current":
        keys = {r["key"] for r in rows if r["author"] == "astra" and (
            r["model"] == "gpt-6.3-astra" or not r["model"] and r["day"] >= date(2026, 12, 11))}
        rows = [r for r in rows if r["key"] in keys]
    names = {r["ticker"] for r in rows}
    frozen = await return_receipts(db, names) if any(r.get("decision") for r in rows) else {}
    bars = defaultdict(dict)
    prices = await db.execute(select(DailyPrice.ticker, DailyPrice.date, DailyPrice.close, DailyPrice.adj_close)
        .where(DailyPrice.ticker.in_(names | {"SPY"}), DailyPrice.date <= cutoff,
               DailyPrice.volume > 0, DailyPrice.date >= min((r["day"] for r in rows), default=cutoff) - timedelta(days=45)))
    for name, day, close, adjusted in prices:
        if positive(close) and positive(adjusted):
            bars[name][day] = (close, adjusted)
    sessions = sorted(bars["SPY"])
    quarters = defaultdict(list)
    for f in await db.scalars(select(Financial).where(
            Financial.ticker.in_(names), Financial.filed_date <= local.date(), Financial.period_end_date <= local.date())
            .order_by(Financial.period_end_date.desc())):
        quarters[f.ticker].append(dict(day=f.period_end_date, filed=f.filed_date, revenue=f.revenue,
                                        eps=f.eps, operating=f.operating_income))
    latest = {}
    rows.sort(key=lambda r: r["issued"], reverse=True)
    for r in rows:
        if r["status"] != "published":
            continue
        bars_for = bars[r["ticker"]]
        r.update(grade(r, bars_for, bars["SPY"], sessions, months))
        if r.get("decision"):
            frozen_grade(r, frozen, cutoff, months)
        financials = quarters[r["ticker"]]
        r["latest_quarter"] = next(iter(financials), None)
        original = day_of(r.get("original_quarter"))
        updated = next((q for q in financials if original and q["day"] == original), None)
        if (updated and positive(updated["revenue"]) and positive(r.get("original_revenue"))
                and abs(updated["revenue"] / r["original_revenue"] - 1) > 0.01):
            r["issues"].append(f"Revenue for {original} has changed since registration "
                               f"({r['original_revenue']:,.0f} to {updated['revenue']:,.0f}). "
                               "Check the accounting basis before using this report.")
            r["basis_changed"] = True
        # Mutable financial rows are a reconstruction. Never use them to grade forecasts.
        r["before"] = next((f for f in financials if f["filed"] < r["day"]), None)
        r["during"] = next((f for f in financials if r["mark"] and r["day"] < f["filed"] <= r["mark"]), None)
        if sessions and sessions[-1] in bars_for:
            r["latest_close"] = bars_for[sessions[-1]][0]
        key = r["ticker"], r["author"]
        if key in latest:
            r["revision"] = latest[key]
        else:
            latest[key] = {k: r.get(k) for k in ("rating", "target", "day", "model", "target_day", "deferred")}
        ref, target = r.get("reference"), r.get("target")
        if positive(ref) and target:
            move = target / ref - 1
            r["implied"] = move
            if positive(r.get("analyst_quote")):
                r["analyst_move"] = target / r["analyst_quote"] - 1
            side = DIRECTION.get((r["rating"] or "").upper().replace("_", " "))
            move = r.get("analyst_move", move)
            # A verification fallback expresses no opinion about the implied return.
            if not r.get("deferred") and ((side and move * side < -BAND) or (side == 0 and abs(move) > 0.30)):
                r["tension"] = True
    from .investigation import investigations
    visible = {r["key"] for r in rows}
    research = await investigations(db, {k:r for k,r in reviews.items() if k in visible})
    # Recovered calculation details are display-only. Keep scoring and analyst
    # comparisons tied to the original published gates, including failures.
    for row in rows:
        for result in research.get(row["key"], []):
            if result.get("restored_notice"):
                row["differences"].insert(0, result["restored_notice"])
    from .method_scores import score_methods
    from app.monitoring import monitoring_metrics
    prospective = scorecard(rows, AUTHORS, cutoff)
    prospective["components"] = await component_summary(db, rows, cutoff)
    prospective["monitoring"] = await monitoring_metrics(db, [ticker.upper()] if ticker else None)
    historical = summarize([r for r in rows if not r.get("registered_request")])
    return dict(rows=rows, prospective=prospective, historical_summary=historical, investigations=research, method_scores=score_methods(rows,groups,bars,sessions),
                summary=summarize(rows), months=months, as_of=sessions[-1] if sessions else None,
                built_at=now, portfolio=sorted(held), band=BAND, tolerance=TOLERANCE)
