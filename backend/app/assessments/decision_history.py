"""Prospective accountability receipts, isolated from analyst inputs and paper ledgers.

The research_evidence table is append-only. The run is the unique registration
key, and the one publication per run and author is the unique decision key. Both
writes share their parent's transaction. Reading history never registers a call.
"""
from datetime import timezone
from zoneinfo import ZoneInfo

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select

from app.accountability.contracts import digest
from app.accountability.store import lock, save_evidence, utcnow
from app.decision.presentation import house_view
from app.models.accountability import ResearchEvidence as Evidence
from app.models.assessment import AssessmentRun
from app.models.forecast import Forecast
from app.models.portfolio import PortfolioPosition
from app.reconciliation.audit import iso, numeric

NY = ZoneInfo("America/New_York")
REQUEST = "decision-coverage-v1"
DECISION = "decision-publication-v1"
POLICY = {
    "version": "prospective-1",
    "months": [3, 6, 12, 36],
    "one_way_cost": .001,
    "cash_rate": 0,
    "benchmark": "SPY",
    "band": .05,
    "target_tolerance": .10,
    "price_basis": "next regular close, adjusted returns, nominal dated targets",
    "sampling": "first distinct opinion per issuer and analyst, no overlapping windows",
}
DIRECTION = {"STRONG BUY": 1, "BUY": 1, "HOLD": 0, "REDUCE": -1, "SELL": -1, "STRONG SELL": -1}


async def _membership(db, ticker):
    from app.assessments.position_review import position_context
    from app.assessments.recommendations import completed, members

    positions = {p.ticker: p for p in await db.scalars(select(PortfolioPosition))}
    covered = await members(db)
    now = utcnow()
    book = await position_context(db, positions, completed(now), now)
    confirmed = ticker in positions and book["confirmed"]
    # Never pass portfolio details to either independent analyst.
    return dict(held=ticker in positions, size_confirmed=confirmed, covered=ticker in covered,
                position_basis=book["basis"].get(ticker, "unheld"),
                book=sorted(positions), universe=sorted(covered.union(positions)))


async def register_request(db, run):
    await save_evidence(db, dict(
        kind=REQUEST, run_id=run.id, ticker=run.ticker, evidence_id=run.evidence_id,
        at=run.event_at.isoformat(), policy=POLICY, **await _membership(db, run.ticker)))


def _opinion(report, annual=False):
    body = report.body
    house = report.author == "house"
    near = body.get("outlook_12m") if annual else None
    signal = near.get("stance") if near else report.verdict
    stance = (signal or "").upper().replace("_", " ")
    view = (house_view(signal, body.get("judge_leaning"), body.get("report_markdown")) or {}) if house else {}
    findings = (body.get("reconciliation") or {}).get("findings") or []
    review = view.get("review")
    if house and any(f.get("level") == "block" for f in findings):
        review = "financial_reconciliation"
    unavailable = house and (body.get("status") != "ready" or body.get("method_disagreement"))
    if stance not in DIRECTION:
        review = review or "no_direction"
    elif unavailable and DIRECTION[stance] > 0:
        review = review or "valuation"
    # A true Hold or negative risk view may stand even without an entry price.
    entry = ("Deferred" if review or unavailable else
             view.get("entry") or {1: "Eligible", -1: "Avoid", 0: "Wait"}[DIRECTION[stance]])
    target = (body.get("targets") or [{}])[0]
    return dict(original=signal, action=None if review else stance, abstention=review,
                entry=entry, ownership=view.get("ownership"),
                target=near.get("target_usd") if near else target.get("usd"),
                target_date=near.get("date") if near else target.get("date"))


async def _forecast(db, run, body, now):
    key = body.get("forecast_id")
    if type(key) is not int:
        return None
    f = await db.get(Forecast, key)
    if (not f or f.ticker != run.ticker or f.as_of > run.as_of or f.created_at > now
            or not f.content_sha256 or not f.evidence_id):
        return None
    base = ((f.projections or {}).get("base") or {}).get("quarters") or []
    if not base or not iso(base[0].get("end_approx")):
        return None
    q = base[0]
    values = {k: q[k] for k in ("revenue", "operating_margin", "operating_income", "net_income")
              if numeric(q.get(k))}
    funded = (((body.get("scenarios") or {}).get("base") or {}).get("funded_quarters") or [])
    if (funded and funded[0].get("end_approx") == q["end_approx"]
            and funded[0].get("revenue") == q.get("revenue") and numeric(q.get("revenue"))):
        for key, field in (("operating_cash_flow", "operating_cash_margin"), ("capex", "capex_margin")):
            if numeric(funded[0].get(field)):
                values[key] = q["revenue"] * funded[0][field]
    return dict(id=f.id, evidence_id=f.evidence_id, fingerprint=f.content_sha256, version=f.writer_version,
                next_end=q["end_approx"], base=values)


def _identity(opinion, facts, forecast, membership):
    # A new quote, moved due date, rerendered rationale or transport retry
    # cannot generate a fresh opinion. Preserve the complete report separately.
    numbers = [{k: v for k, v in item.items() if k not in {"as_of", "source_url"}}
               for item in (facts.get("financials") or [])[:4]]
    return digest({
        "stance": {k: opinion[k] for k in ("original", "abstention", "entry", "ownership")},
        "financials": numbers, "forecast": (forecast or {}).get("base"), "held": membership["held"],
    })


async def register_publication(db, report):
    if report.status != "published" or report.author not in ("house", "opus", "astra"):
        return
    run = await db.get(AssessmentRun, report.run_id)
    if not run or run.origin == "archived_vintage":
        return
    await lock(db, f"{DECISION}:{run.ticker}:{report.author}")
    payload = Evidence.payload
    request = await db.scalar(select(Evidence).where(
        payload["kind"].astext == REQUEST, payload["run_id"].astext == run.id))
    if not request:
        return  # Already running at launch. No invented membership or backfill.
    prior = await db.scalar(select(Evidence).where(
        payload["kind"].astext == DECISION, payload["ticker"].astext == run.ticker,
        payload["author"].astext == report.author, payload["late"].astext == "false"
    ).order_by(payload["sequence"].as_integer().desc()).limit(1))
    last = prior.payload if prior else {}
    facts = (await db.get(Evidence, run.evidence_id)).payload
    body = report.body
    now = utcnow()
    stamp = run.event_at.astimezone(timezone.utc).isoformat(timespec="microseconds")
    late = bool(last and (stamp, run.id) < (last["started"], last["run_id"]))
    membership = await _membership(db, run.ticker)
    forecast = await _forecast(db, run, body, now) if report.author == "house" else None
    views = {"main": _opinion(report)}
    if report.author != "house" and body.get("outlook_12m"):
        views["annual"] = _opinion(report, True)
    for horizon, view in views.items():
        prev = last.get("views", {}).get(horizon, {})
        identity = _identity(view, facts, forecast, membership)
        same = prev.get("fingerprint") == identity
        view.update(fingerprint=identity,
                    revision="late" if late else "unchanged" if same else "changed" if prev else "first",
                    original_report=prev["original_report"] if same else report.id)
    quote = facts.get("prior_daily_close") or {}
    if report.author == "house" and body.get("price_at") and body.get("price_date"):
        quote = dict(price=body["price_at"], date=body["price_date"])
    from app.assessments.investigation import _reported_line
    policy = request.payload["policy"]
    await save_evidence(db, jsonable_encoder(dict(
        kind=DECISION, run_id=run.id, request=request.id, ticker=run.ticker, started=stamp,
        author=report.author, report_id=report.id, model=report.model, evidence_id=report.evidence_id,
        issued=report.event_at, registered=now, policy=policy, valuation_version=body.get("valuation_version"),
        assignment=body.get("assignment"), policy_input=body.get("input_policy"),
        previous=prior.id if prior else None, sequence=last.get("sequence", 0) + 1, late=late,
        reference=quote, analyst_quote=body.get("quote_usd"), analyst_quote_day=body.get("quote_date"),
        views=views, reason=(body.get("report_markdown") or "")[:500], forecast=forecast,
        next_test=(body.get("gap_review") or {}).get("resolution_test")
                  or _reported_line(body, "What would change my view")
                  or (body.get("outlook_12m") or {}).get("driver"),
        **membership)))


async def receipts(db, keys):
    requests, publications = {}, {}
    if keys:
        payload = Evidence.payload
        for record in await db.scalars(select(Evidence).where(
                payload["kind"].astext.in_((REQUEST, DECISION)), payload["run_id"].astext.in_(keys))):
            data = record.payload
            if data["kind"] == REQUEST:
                requests[data["run_id"]] = data
            else:
                publications[data["report_id"]] = dict(data, id=record.id)
    return requests, publications


def for_row(record, *, annual=False):
    if not record:
        return None
    view = record["views"].get("annual" if annual and record["author"] != "house" else "main")
    if not view:
        return None
    fields = ("id", "report_id", "previous", "registered", "held", "covered", "size_confirmed",
              "valuation_version", "next_test", "forecast", "reference", "position_basis")
    return dict(**{key: record[key] for key in fields}, **view, version=record["policy"]["version"])
