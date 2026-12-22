"""Offline as-of inventory of the five pilot companies. No live refresh or model calls."""
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
from pathlib import Path

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select, text

from app.accountability.contracts import digest
from app.forecast.issuer_guidance import excerpt
from app.forecast.model import _add_months
from app.models.accountability import ResearchEvidence
from app.models.assessment import AssessmentReport, AssessmentRun
from app.models.document import Document
from app.models.financial import Financial
from app.models.forecast import Forecast
from app.models.price import DailyPrice
from app.valuation_model import compensation, fundamental

from .claims import flex_check, flex_terms
from .receipts import NY, rules

TICKERS = ("AMZN", "NOW", "MU", "TSLA", "FLEX")
VERSION = "pilot-baseline-1"

# Q3 or latest available 10-Q EPS tables. Raw reported counts and scale,
# independent of period-end share floors applied during ingestion.
_EPS_SHARES = {
    "AMZN": ("2026-09-30", "2026-10-30", 10_797, 10_929, 10**6,
             "1018724/000101872426000040/amzn-20260930.htm"),
    "NOW": ("2026-09-30", "2026-10-28", 1_034_942, 1_043_011, 10**3,
            "1373715/000137371526000096/now-20260930.htm"),
    "MU": ("2026-12-03", "2026-12-18", 1_134, 1_146, 10**6,
           "723125/000072312526000044/mu-20261203.htm"),
    "TSLA": ("2026-09-30", "2026-10-22", 3_240, 3_541, 10**6,
             "1318605/000162828026066775/tsla-20260930.htm"),
    "FLEX": ("2026-09-25", "2026-10-30", 369, 374, 10**6,
             "866374/000086637426000042/flex-20260925.htm"),
}


def _eps_shares(ticker, statements, issues):
    period, filed, basic, diluted, scale, source = _EPS_SHARES[ticker]
    if (not statements or str(statements[0].period_end_date) != period
            or str(statements[0].filed_date) != filed):
        issues.append("Refresh basic and diluted share evidence for this filing")
        return None
    used = statements[0].shares_outstanding
    if used and abs(used - diluted * scale) > scale / 2:
        issues.append("Stored share basis differs from diluted EPS shares. Review claims separately.")
    return dict(period=period, filed=filed, basis="Three-month weighted-average shares for EPS",
                source="https://www.sec.gov/Archives/edgar/data/" + source, scale=scale,
                raw_basic=basic, raw_diluted=diluted, basic=basic * scale, diluted=diluted * scale)


def _fields(row, *keys):
    return jsonable_encoder({k: getattr(row, k) for k in keys})


async def _evidence(db, key, cutoff, issues):
    evidence = await db.get(ResearchEvidence, key) if key else None
    if not evidence or evidence.created_at > cutoff or digest(evidence.payload) != key:
        issues.append(f"Missing, later or inconsistent sealed evidence {key or '(legacy)'}")
        return {}
    return evidence.payload


async def _forecast(db, ticker, day, cutoff, issues):
    row = await db.scalar(select(Forecast).where(
        Forecast.ticker == ticker, Forecast.as_of <= day, Forecast.created_at <= cutoff
    ).order_by(Forecast.as_of.desc(), Forecast.created_at.desc(), Forecast.id.desc()).limit(1))
    if row is None:
        issues.append("No operating forecast available by cutoff")
        return None, None
    packet = _fields(row, "id", "ticker", "as_of", "created_at", "revision_of", "evidence_id",
                     "writer_version", "content_sha256", "horizon_quarters", "input_fingerprint",
                     "assumptions", "projections")
    evidence = await _evidence(db, row.evidence_id, cutoff, issues)
    packet["inputs"] = evidence.get("inputs") or {}
    if (row.horizon_quarters != 12 or any(
            len((row.projections.get(case) or {}).get("quarters") or []) != 12
            for case in ("bear", "base", "bull"))):
        issues.append("Incomplete three-case quarterly forecast")
    if not row.content_sha256:
        issues.append("Unversioned forecast")
    else:
        # Match append_revision's complete forecast identity. Do not publish a
        # price or forward registration from a partially recovered forecast.
        values = _fields(row, "archetype", "horizon_quarters", "assumptions", "projections",
                         "base_next_q_eps", "base_ntm_eps", "base_ntm_revenue", "street_next_q_eps",
                         "eps_vs_street_next_q", "input_fingerprint")
        if digest({"values": values, "inputs": packet["inputs"]}) != row.content_sha256:
            issues.append("Forecast content does not match its sealed inputs")
            return None, None
    if (day - row.as_of).days > 100:
        issues.append("Forecast older than 100 days")
    return row, packet


async def _reports(db, ticker, day, cutoff, issues):
    # Keep the latest eligible publication per author. Independent reports may
    # have a different run and date from House. Do not fabricate a matched set.
    rows = await db.execute(select(AssessmentRun, AssessmentReport).join(
        AssessmentReport, AssessmentReport.run_id == AssessmentRun.id).where(
        AssessmentRun.ticker == ticker, AssessmentRun.as_of <= day,
        AssessmentRun.event_at <= cutoff, AssessmentRun.recorded_at <= cutoff,
        AssessmentReport.event_at <= cutoff, AssessmentReport.recorded_at <= cutoff,
        AssessmentReport.status == "published",
    ).distinct(AssessmentReport.author).order_by(
        AssessmentReport.author, AssessmentReport.event_at.desc(),
        AssessmentReport.recorded_at.desc(), AssessmentReport.id.desc()))
    reports = {}
    for run, report in rows:
        info = _fields(report, "author", "event_at", "recorded_at", "evidence_id",
                       "model", "verdict", "body")
        info.update(run_id=run.id, report_id=report.id, as_of=str(run.as_of),
                    origin=run.origin, starting_evidence_id=run.evidence_id)
        if report.author == "house":
            saved = await _evidence(db, report.evidence_id, cutoff, issues)
            info["valuation"] = saved.get("valuation")
            if not info["valuation"]:
                issues.append("Original House calculation unavailable")
            if not report.body.get("targets"):
                issues.append(f"No published House target ({report.body.get('status')})."
                              " See the original report issues for details.")
        reports[report.author] = info
    for author in ("house", "opus", "astra"):
        if author not in reports:
            issues.append(f"No eligible {author} report")
    return reports


async def _quote(db, ticker, through):
    row = await db.scalar(select(DailyPrice).where(
        DailyPrice.ticker == ticker, DailyPrice.date <= through,
        DailyPrice.close > 0, DailyPrice.volume > 0
    ).order_by(DailyPrice.date.desc()).limit(1))
    if row is None:
        return None
    return dict(_fields(row, "id", "ticker", "date", "close", "adj_close", "volume"),
                currency="USD", basis="Vendor daily history, mutable. Verify corporate actions before grading.")


async def _guidance(db, ticker, day, cutoff):
    docs = await db.scalars(select(Document).where(
        Document.ticker == ticker, Document.date.between(day - timedelta(days=140), day),
        Document.created_at <= cutoff, Document.source_url.is_not(None),
        Document.doc_type.in_(("earnings_release", "current_report", "current_exhibit"))
    ).order_by(Document.date.desc(), Document.id.desc()))
    return [dict(_fields(doc, "id", "date", "created_at", "source_url"), excerpt=snippet)
            for doc in docs if (snippet := excerpt(doc.content))]


def _comparison(ticker, house, forecast, statements):
    if not house or not house.get("valuation"):
        return {"status": "unavailable", "reason": "No sealed House valuation"}
    published = house["body"].get("fundamental_value")
    if published:
        return published
    target = house["valuation"]
    if ticker not in fundamental.POLICIES or (target.get("method") or {}).get("status") != "ready":
        return {"status": "unavailable", "reason": "No eligible House comparison"}
    if not forecast or forecast.id != house["body"].get("forecast_id"):
        return {"status": "unavailable", "reason": "House and latest forecast differ"}
    # The display helper can query mutable rows outside the cutoff. Use the same
    # calculation with only the inventory rows and verify the original reference.
    day = date.fromisoformat(house["as_of"])
    estimate = dict(fundamental.build(ticker, day, forecast, statements), reconstructed=True)
    if estimate.get("status") == "ready" and not fundamental.matches(ticker, target, estimate):
        return {"status": "unavailable", "reason": "Preview does not match the sealed House inputs"}
    return estimate


async def _issuer(db, ticker, day, cutoff, through, flex_compensation):
    issues = []
    row, forecast = await _forecast(db, ticker, day, cutoff, issues)
    reports = await _reports(db, ticker, day, cutoff, issues)
    house = reports.get("house")
    if house and row and house["body"].get("forecast_id") != row.id:
        issues.append("Latest forecast differs from the published House input")
    guidance = await _guidance(db, ticker, day, cutoff)
    if not guidance:
        issues.append("No captured issuer guidance excerpt")
    statements = (await db.scalars(select(Financial).where(
        Financial.ticker == ticker, Financial.period_end_date <= day, Financial.filed_date <= day,
        Financial.as_of <= day
    ).order_by(Financial.period_end_date.desc()).limit(24))).all()
    if not statements:
        issues.append("No dated filing available")
    elif any(getattr(statements[0], k) is None for k in (
            "cash_and_equivalents", "operating_cash_flow", "free_cash_flow", "shares_outstanding")):
        issues.append("Missing latest reported cash or share input")
    drivers = forecast["inputs"].get("drivers") if forecast else None
    anchor = drivers[-1] if drivers else {}
    if statements and anchor.get("end") != str(statements[0].period_end_date):
        issues.append("Stale or unverified forecast filing anchor")
    supplement = None
    try:
        if ticker == "FLEX" and flex_compensation and any(
                f.stock_based_comp is None for f in statements[:8]):
            raw = Path(flex_compensation).read_bytes()
            adjusted, supplement = compensation.reconcile(statements[:8], json.loads(raw), day)
            supplement["sha256"] = hashlib.sha256(raw).hexdigest()
        else:
            adjusted, supplement = compensation.supplement(ticker, statements[:8], day)
        if len(adjusted) < 8 or any(s.stock_based_comp is None for s in adjusted):
            issues.append("Incomplete compensation evidence after available supplements")
    except (ValueError, OSError, KeyError, TypeError, AttributeError):
        issues.append("Refresh and reconcile the dated stock-compensation evidence")
    quote = await _quote(db, ticker, through)
    if not quote:
        issues.append("No eligible reference close")
    if ticker == "FLEX":
        check = flex_check(day, day, _add_months(day, 12))
        if check["status"] != "ready":
            issues.append(check["reason"])
    return dict(ticker=ticker, forecast=forecast, quote=quote, house=house,
                reports={k: v for k, v in reports.items() if k != "house"},
                fundamental=_comparison(ticker, house, row, statements),
                financials=[_fields(s, *Financial.__table__.columns.keys()) for s in statements],
                guidance=guidance, compensation_supplement=supplement,
                shares={"weighted_average": _eps_shares(ticker, statements, issues),
                        "forecast_anchor": anchor.get("shares"),
                        "filed_quarter": (row.input_fingerprint or {}).get("filed_quarter") if row else None,
                        "basis": "Forecast anchor may include a period-end floor. Verify basic and"
                                 " diluted shares separately before using per-share results."},
                issues=issues)


async def capture_baseline(db, cutoff: datetime, *, flex_compensation: Path | None = None) -> dict:
    """Use a dedicated PostgreSQL session. No session writes, API calls or legacy reruns."""
    if cutoff.utcoffset() is None:
        raise ValueError("A timezone-aware cutoff is required")
    if db.new or db.dirty or db.deleted or db.identity_map:
        raise ValueError("Capture requires a fresh, dedicated session")
    await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
    local = cutoff.astimezone(NY)
    day = local.date()
    through = day if local.time() >= time(16) else day - timedelta(days=1)
    quotes = await _quote(db, "SPY", through)
    return {
        "version": VERSION, "cutoff": cutoff.astimezone(timezone.utc).isoformat(),
        "as_of": str(day), "mode": "reconstructed", "rules": rules(),
        "limitations": ["Financials and closes are date-filtered snapshots of mutable tables."
                        " Neither proves an original release vintage or intraday availability."],
        "benchmark": quotes, "benchmark_issue": None if quotes else "No eligible SPY close",
        "flex": dict(flex_terms(day), comparison=flex_check(day, day, _add_months(day, 12))),
        "issuers": {t: await _issuer(db, t, day, cutoff, through, flex_compensation) for t in TICKERS},
    }
