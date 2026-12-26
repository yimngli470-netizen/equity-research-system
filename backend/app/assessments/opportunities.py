"""Research candidates from active coverage. No write or enrollment on a page visit."""
from datetime import datetime, timedelta
from statistics import fmean

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select

from app.accountability.store import lock, save_evidence, utcnow
from app.assessments.decision_grades import capture_windows, next_close, return_key, return_receipts
from app.assessments.decision_history import DECISION, POLICY
from app.assessments.performance import after, day_of, positive
from app.database import async_session
from app.models.accountability import ResearchEvidence as Evidence
from app.models.financial import Financial
from app.reconciliation.audit import numeric
from app.timing.calendar import NY, session
from app.valuation_model.routes import CYCLE, route_for

LIST = "coverage-shortlist-v1"
COUNT = 3


def dates(item, months):
    day = datetime.fromisoformat(item["at"]).astimezone(NY).date()
    return next_close(day + timedelta(days=1)), next_close(after(day, months))


async def shortlist_windows(db, symbol, valid, through, pairs):
    p = Evidence.payload
    stmt = select(p).where(p["kind"].astext == LIST,
                           p["at"].astext < (through - timedelta(days=70)).isoformat())
    for item in await db.scalars(stmt):
        if not item["selected"] or (symbol != "SPY" and symbol not in item["eligible"]):
            continue
        day = datetime.fromisoformat(item["at"]).astimezone(NY).date()
        for months in item["months"]:
            for start, end in capture_windows(day, after(day, months), through):
                if start in valid and end in valid:
                    pairs[start, end].add(day_of(item["day"]))


def screen(row, quarters, profile):
    c = row["current"]
    base = dict(ticker=row["ticker"], held=row["held"], profile=profile, eligible=False,
                report=c["report_id"], run=c["run_id"], evidence=c["evidence_id"],
                check=row["monitoring"].get("check_id"), day=c["quote_day"], close=c["quote"],
                period=row["period"], house=c["label"], entry=c["entry"])
    if row["held"]:
        return dict(base, reason="Already held. Review in Portfolio.")
    if c.get("rating_basis") or c.get("recheck"):
        return dict(base, reason="A research-only opinion cannot qualify this name for the shortlist.")
    if row.get("distribution"):
        return dict(base, reason="Distribution needs a verified share basis.")
    if row["monitoring"]["status"] not in ("current", "degraded"):
        return dict(base, reason="Awaiting a completed data check.")
    if not c["label"] or c["quote_day"] != c["expected_close"] or not positive(c["quote"]):
        return dict(base, reason=c["reason"] or "Incomplete evidence.")
    if profile in {"bank", "utility", "reit", "fund", None}:
        return dict(base, reason="The operating-company screen does not cover this business.")
    # One quarter is particularly misleading for cyclical issuers. Compare two
    # separate full years and require a five-year positive cash record for them.
    n = 20 if profile in CYCLE else 8
    q = quarters[:n]
    if (len(q) < n or q[0].period_end_date != row["period"] or
            any(not 70 <= (a.period_end_date-b.period_end_date).days <= 112 for a, b in zip(q, q[1:]))
            or any(not 350 <= (a.period_end_date-b.period_end_date).days <= 380 for a, b in zip(q, q[4:]))
            or any(r.source != "edgar" or not r.filed_date or r.filed_date < r.period_end_date for r in q)
            or any(not positive(r.revenue) or not numeric(r.operating_income)
                   or not numeric(r.free_cash_flow) for r in q)):
        return dict(base, reason=f"Need {n} consecutive comparable quarters.")
    years = []
    for offset in range(0, n, 4):
        group = q[offset:offset+4]
        sales = sum(r.revenue for r in group)
        years.append(dict(end=group[0].period_end_date, revenue=sales,
                          margin=sum(r.operating_income for r in group)/sales,
                          cash=sum(r.free_cash_flow for r in group)))
    a, b = years[:2]
    growth = a["revenue"]/b["revenue"] - 1
    step = a["margin"] - b["margin"]
    result = dict(base, years=years, growth=growth, margin_change=step, eligible=True)
    if profile in CYCLE and sum(y["cash"] for y in years) <= 0:
        return dict(result, reason="Five-year cash generation is nonpositive.")
    if growth <= 0 or step < 0 or a["margin"] <= 0 or a["cash"] <= 0:
        return dict(result, reason="Needs rising sales, positive cash flow and a positive, stable or rising margin.")
    if c["label"] not in ("Buy", "Strong Buy", "Hold"):
        return dict(result, reason="The current House view flags downside.")
    return dict(result, candidate=True, reason=f"Sales {growth:+.1%} · margin {step*100:+.1f} pp · positive FCF.")


def choose(rows):
    ordered = sorted((x for x in rows if x["eligible"]), key=lambda x: (-x["growth"], x["ticker"]))
    picks = [x["ticker"] for x in ordered if x.get("candidate")][:COUNT]
    for x in ordered:
        if x.get("candidate") and x["ticker"] not in picks:
            x.update(reason="Passed the checks. Outside the first three by annual sales growth.")
    return dict(eligible=[x["ticker"] for x in ordered], selected=picks,
                simple=[x["ticker"] for x in ordered[:COUNT]], rows=sorted(rows, key=lambda x:x["ticker"]))


async def preview(db, now, rows):
    from app.assessments.recommendations import completed
    day = completed(now)
    names = {r["ticker"]: [] for r in rows}
    for q in await db.scalars(select(Financial).where(Financial.ticker.in_(names.keys()),
            Financial.filed_date <= now.date(), Financial.period_end_date <= now.date(),
            Financial.as_of.is_(None) | (Financial.as_of <= now.date())).order_by(Financial.period_end_date.desc())):
        if len(names[q.ticker]) < 20:
            names[q.ticker].append(q)
    return dict(day=day, **choose([screen(r, names[r["ticker"]], (route_for(r["ticker"]) or {}).get("profile"))
                                  for r in rows]))


async def freeze(db, now, rows):
    monday = now.date() - timedelta(days=now.weekday())
    await lock(db, LIST + str(monday))
    p = Evidence.payload
    existing = await db.scalar(select(Evidence).where(p["kind"].astext == LIST, p["week"].astext == str(monday)))
    if existing:
        return existing
    data = await preview(db, now, rows)
    return await save_evidence(db, jsonable_encoder(dict(kind=LIST, week=monday, at=now,
        months=POLICY["months"], benchmark="SPY", cost=POLICY["one_way_cost"], **data)))


async def capture_close():
    from app.assessments.briefing import briefing
    from app.config import settings
    now = utcnow().astimezone(NY)
    if not settings.discovery_enabled or not session(now.date()):
        return
    async with async_session.begin() as db:
        packet = await briefing(db, coverage=True)
        return await freeze(db, utcnow().astimezone(NY), packet["rows"])


def score(item, months, prices, today, unresolved):
    start, end = dates(item, months)
    base = dict(months=months, start=start, end=end, selected=None, eligible=None, simple=None, spy=None)
    if not item["selected"]:
        return dict(base, status="empty")
    if not start or not end:
        return dict(base, status="calendar pending")
    if end > today:
        return dict(base, status="pending")
    returns, missing = {}, []
    for ticker in [*item["eligible"], "SPY"]:
        bar = prices.get(return_key(ticker, start, end))
        if (not bar or ticker in unresolved or not positive(bar["entry"][1]) or not positive(bar["exit"][1])):
            missing.append(ticker)
        else:
            returns[ticker] = bar["exit"][1]/bar["entry"][1]*(1-item["cost"])/(1+item["cost"])-1
    if missing:
        return dict(base, status="unresolved", missing=missing)
    return dict(base, status="complete", spy=returns["SPY"],
                **{key: fmean(returns[t] for t in item[key]) for key in ("selected","eligible","simple")})


async def read_shortlists(db, packet=None):
    from app.assessments.briefing import briefing
    from app.config import settings
    if packet is None:
        packet = await briefing(db, coverage=True)
    now = utcnow().astimezone(NY)
    current = await preview(db, now, packet["rows"])
    p = Evidence.payload
    archive = list(await db.scalars(select(Evidence).where(p["kind"].astext == LIST)
                                    .order_by(p["week"].astext)))
    names = {t for e in archive for t in e.payload["eligible"]}
    prices = await return_receipts(db, names)
    calls = list(await db.scalars(select(p).where(p["kind"].astext == DECISION,
        p["ticker"].astext.in_(names), p["author"].astext == "house", p["late"].astext == "false")
        .order_by(p["registered"].astext)))
    unresolved = {r["ticker"] for r in packet["rows"] if r.get("distribution")}
    history, last = [], {}
    for e in archive:
        item = e.payload
        grades = []
        for m in item["months"]:
            g = score(item, m, prices, now.date(), unresolved)
            primary = bool(g["start"] and g["end"] and item["selected"] and
                           (m not in last or g["start"] > last[m]))
            if primary:
                last[m] = g["end"]
            grades.append(dict(g, primary=primary))
        subsequent = {}
        for call in calls:
            if (call["ticker"] in item["selected"] and call["views"]["main"]["entry"] == "Eligible"
                    and call["views"]["main"]["revision"] != "unchanged"
                    and datetime.fromisoformat(call["registered"]) > datetime.fromisoformat(item["at"])):
                subsequent.setdefault(call["ticker"], call["registered"])
        history.append(dict(item, id=e.id, outcomes=grades, later_entries=subsequent))
    return dict(preview=current, history=history[::-1], enabled=settings.discovery_enabled,
                scheduled=settings.daily_data_job, fee=POLICY["one_way_cost"])
