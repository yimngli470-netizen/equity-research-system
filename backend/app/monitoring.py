"""Append-only, data-only monitoring. The API side of this module is read-only.

A check receipt points to a content-addressed observation. Changes to collection
time or market price do not create new thesis observations. Failed collections
keep links to the last good packet and previous warnings.
"""
from datetime import date, datetime, timedelta, timezone
from statistics import median
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.accountability.store import lock, save_evidence, utcnow
from app.assessments.history import LINKED_HOUSE_SINCE, requested_authors, starting_evidence
from app.assessments.recommendations import completed
from app.config import settings
from app.earnings_watch import earnings_alerts
from app.ingestion.earnings_disclosures import house_disclosures
from app.kill_signals.observations import observed_conditions
from app.llm.client import _is_usage_limit
from app.models.accountability import ResearchEvidence as Evidence
from app.models.assessment import AssessmentReport, AssessmentRun
from app.models.portfolio import PortfolioPosition
from app.models.price import DailyPrice
from app.models.stock import Stock
from app.timing.calendar import NY

SWEEP = "daily-refresh-v1"
CHECK = "monitor-check-v1"
OBSERVATION = "monitor-observation-v1"
GRACE = timedelta(hours=1)
_REQUIRED = ("prices", "financials")
_CHECKS = ("edgar", "disclosures", "benchmark")
_OPTIONAL = ("valuation", "estimates", "news", "earnings_surprises")
_SEVERITY = {"current": 0, "degraded": 1, "unknown": 2, "blocked": 3}


def schedule(now):
    """Most recent and next local trigger. Use wall time across DST boundaries."""
    local = now.astimezone(ZoneInfo(settings.daily_data_job_timezone))
    due = local.replace(hour=settings.daily_data_job_hour, minute=0, second=0, microsecond=0)
    if due > local:
        due -= timedelta(days=1)
    return due, due + timedelta(days=1)


def _error_code(message):
    # Provider errors can contain request URLs or credentials. Store categories only.
    low = message.lower()
    if "402" in low or "subscription" in low:
        return "subscription"
    if "currency" in low or "exchange rate" in low:
        return "currency"
    if "conflict" in low:
        return "conflicting_data"
    if _is_usage_limit(message):
        return "quota"
    return "unavailable"


def feed_health(result, checked, price_day, quarter, previous, *, fund_basis=None, foreign_basis=None):
    """A cached row, zero required rows or an optional 402 is never a successful sweep."""
    at = checked.astimezone(NY)
    day = completed(checked)
    failures = {}
    counts = {}
    if result is None:
        failures = dict.fromkeys((*_REQUIRED, *_OPTIONAL, *_CHECKS), "unavailable")
    else:
        counts = {name: int(getattr(result, "analyst_estimates" if name == "estimates" else name, 0))
                  for name in (*_REQUIRED, *_OPTIONAL)}
        for msg in [*result.errors, *result.warnings]:
            key = msg.partition(":")[0].strip()
            if key.startswith("Exchange rate"):
                key = "fx"
            elif key.startswith("SEC earnings release"):
                key = "disclosures"
            elif key not in (*_REQUIRED, *_OPTIONAL, "segments", "benchmark", "edgar"):
                key = "other"
            failures[key] = _error_code(msg)
        if not counts["prices"] or not price_day:
            failures.setdefault("prices", "empty")
        elif not day or price_day != day:
            failures.setdefault("prices", "stale" if day else "calendar_unverified")
        if not counts["financials"] or not quarter:
            failures.setdefault("financials", "empty")
        elif (at.date() - date.fromisoformat(quarter)).days > 150:
            failures.setdefault("financials", "stale")
        if not counts["valuation"]:
            failures.setdefault("valuation", "empty")

    feeds = {}
    for key in dict.fromkeys((*_REQUIRED, *_OPTIONAL, *_CHECKS, *failures)):
        required = key in _REQUIRED or key in ("fx", "disclosures")
        if key == "earnings_surprises" and not settings.fmp_api_key and key not in failures:
            state = "disabled"
        elif key in failures:
            state = failures[key]
        elif key == "edgar" and not counts.get("financials"):
            state = "no_rows"
        elif key in _CHECKS:
            state = "ok"
        else:
            state = "ok" if counts.get(key) else "no_rows"
        success = checked.isoformat() if state == "ok" else previous.get(key, {}).get("last_success_at")
        feeds[key] = dict(required=required, state=state, rows=counts.get(key), last_success_at=success)
        if key in failures:
            feeds[key]["reason"] = (f"Last verified {success[:10]}." if success else "No verified check yet.")
    if fund_basis is not None:
        # Validate the fund snapshot independently on every sweep. No issuer
        # earnings feed is a substitute for holdings, sponsor NAV or fees.
        ok = bool(result is not None and fund_basis.get("valid")
                  and fund_basis.get("kind") == "fund" and day
                  and fund_basis.get("latest_close") == day.isoformat())
        key = "fund_holdings"
        feeds[key] = dict(required=True, state="ok" if ok else "unverified", rows=int(ok),
                          last_success_at=checked.isoformat() if ok else previous.get(key, {}).get("last_success_at"),
                          as_of=fund_basis.get("period"), nav_date=fund_basis.get("through"))
        if ok:
            # Keep a missing earnings feed visible as degraded. Price, FX and
            # disclosure failures remain binding even on a non-operating fund.
            feeds["financials"]["required"] = False
        else:
            failures[key] = "unverified"
    if foreign_basis is not None:
        # Only a verified EUR statement package can replace an unavailable generic
        # USD feed. Keep the refusal visible. Never mask an outage or conflict.
        key = "eur_statements"
        basis = foreign_basis
        ok = bool(result and result.ticker == basis.get("ticker") == "ASML" and basis.get("valid")
                  and basis.get("kind") == "foreign" and basis.get("historical") is False
                  and basis.get("source") and basis.get("plan") and basis.get("period")
                  and (not quarter or quarter <= basis["period"]) and price_day and price_day == day
                  and basis.get("through") == basis.get("latest_close") == basis.get("fx_date") == str(day)
                  and basis.get("fx_hash") and "fx" not in failures and "prices" not in failures)
        feeds[key] = dict(required=True, state="ok" if ok else "unverified", rows=4 if ok else 0,
                          last_success_at=checked.isoformat() if ok else previous.get(key, {}).get("last_success_at"),
                          as_of=basis.get("period"), fx_date=basis.get("fx_date"), fx_hash=basis.get("fx_hash"))
        if not ok:
            failures[key] = "unverified"
        elif (failures.get("financials") in ("currency", "empty") and not counts.get("financials")
              and all(msg == "financials: Quarterly statement currency EUR requires a verified USD basis."
                      for msg in [*result.errors, *result.warnings] if msg.startswith("financials:"))):
            feeds["financials"]["required"] = False
    required_errors = [k for k in failures if feeds[k]["required"]]
    status = "blocked" if required_errors else "degraded" if failures else "current"
    errors = required_errors or list(failures)
    reason = ", ".join(f"{k.replace('_', ' ')} ({failures[k].replace('_', ' ')})" for k in errors)
    return status, reason or None, feeds


def _conditions(snapshot):
    return {x["condition"]["id"]: x for x in snapshot.get("conditions", [])}


def _quarters(snapshot):
    return {q["period_end_date"]: q for q in snapshot.get("financials", [])}


def evidence_changes(old, new):
    """Report the first changed disclosure. Do not promote baseline readings into wins."""
    if old is None:
        return []
    items = []
    if new.get("fund_inputs") and old.get("fund_inputs") != new["fund_inputs"]:
        items.append(dict(kind="fund_inputs", period=new["fund_inputs"]["period"],
                          message="Fund holdings, NAV reference or scenario inputs changed. Recheck the fund thesis."))
    if new.get("foreign_inputs") and new["foreign_inputs"] != old.get("foreign_inputs"):
        items.append(dict(kind="foreign_inputs", period=new["foreign_inputs"]["period"],
                          inputs=new["foreign_inputs"], message="EUR statements or valuation assumptions changed."))
    earlier, current = _quarters(old), _quarters(new)
    if earlier and current and max(current) < max(earlier):
        items.append(dict(kind="correction", period=max(earlier),
                          message=f"The latest saved period moved back from {max(earlier)} to {max(current)}."))
    for period, q in current.items():
        if period > max(earlier, default=""):
            items.append(dict(kind="results", period=period, filed_date=q.get("filed_date"),
                              message=f"New financial results through {period}."))
        elif period in earlier and q != earlier[period]:
            fields = [k for k in q if earlier[period].get(k) != q[k]]
            items.append(dict(kind="correction", period=period, fields=fields,
                              message=f"The saved {period} statement changed. Recheck {', '.join(fields[:3])}."))
    for doc in new.get("issuer_disclosures", []):
        if doc not in old.get("issuer_disclosures", []):
            items.append(dict(kind="disclosure", filed_date=doc["date"], period=doc.get("period_end"),
                              message=f"New or revised issuer {doc['kind'].replace('_', ' ')} dated {doc['date']}."))
    prior = _conditions(old)
    for key, condition in _conditions(new).items():
        before = prior.get(key)
        if before == condition:
            continue
        if before and before["version"] != condition["version"]:
            items.append(dict(kind="condition_changed", version=condition["version"],
                              message="The thesis test changed. Earlier evidence needs a separate review."))
        elif condition["state"] in ("breach", "guidance", "near", "check"):
            message = {"breach": "Reported breach", "guidance": "Guidance watch, awaiting results",
                       "near": "Approaching a threshold", "check": "Evidence needs a check"}[condition["state"]]
            items.append(dict(kind=condition["state"], version=condition["version"],
                              message=message + " · " + condition["condition"]["signal"][:180]))
    return items


def _readings(snapshot):
    return {c["version"]: dict(state=c["state"], period=c["evaluation"].get("period_end_date"))
            for c in snapshot.get("conditions", [])}


async def _latest_checks(db, names):
    ticker = Evidence.payload["ticker"].astext
    rows = await db.execute(select(Evidence.id, Evidence.payload).where(
        Evidence.payload["kind"].astext == CHECK, ticker.in_(names))
        .distinct(ticker).order_by(ticker, Evidence.payload["checked_at"].astext.desc(), Evidence.id))
    return {p["ticker"]: (key, p) for key, p in rows}


async def _eur_basis(db, ticker, route, packet, checked):
    """Reuse the same dated specialist checks as publication, with no network calls."""
    from app.valuation_model.specialist_pricing import build
    quote = packet.get("prior_daily_close") or {}
    try:
        model = await build(db, ticker, route, at=checked.astimezone(NY).date(),
                            quote_day=quote["date"], close=quote["price"])
        fx = model["evidence"]["matched_fx"]
        if (datetime.fromisoformat(fx["observed_at"]) > checked
                or any((r.get("period_end") or "") > model["period"]
                       for r in packet.get("issuer_disclosures", []) if r.get("kind") == "earnings_release")):
            return {}
        return dict(model["basis"], fx_date=fx["date"], fx_hash=fx["sha256"])
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return {}


async def record_check(db, run_id, ticker, result, *, checked=None, scheduled=False):
    await lock(db, "monitor-check:" + ticker)
    checked = (checked or utcnow()).astimezone(timezone.utc)
    replay = await db.scalar(select(Evidence.payload).where(
        Evidence.payload["kind"].astext == CHECK, Evidence.payload["run_id"].astext == run_id,
        Evidence.payload["ticker"].astext == ticker))
    if replay:
        return replay
    previous_id, previous = (await _latest_checks(db, [ticker])).get(ticker, (None, {}))
    if previous and checked <= datetime.fromisoformat(previous["checked_at"]):
        raise ValueError("Out-of-order monitoring check")
    price_day = await db.scalar(select(DailyPrice.date).where(
        DailyPrice.ticker == ticker, DailyPrice.close > 0, DailyPrice.volume > 0,
        DailyPrice.date <= checked.astimezone(NY).date()).order_by(DailyPrice.date.desc()).limit(1))
    prior_id = observation_id = previous.get("observation_id")
    old = (await db.get(Evidence, prior_id)).payload if prior_id else None
    packet = {}
    if result is not None:
        stock = await db.get(Stock, ticker)
        packet = await starting_evidence(db, stock, checked.astimezone(NY).date())
    financials = [{k: v for k, v in q.items() if k != "as_of"} for q in packet.get("financials", [])]
    period = financials[0]["period_end_date"] if financials else None
    from app.valuation_model.routes import route_for
    route = route_for(ticker) or {}
    fund_basis = foreign_basis = None
    if route.get("profile") == "fund":
        from app.valuation_model.specialist import instrument_basis, specialist_check
        today = checked.astimezone(NY).date()
        ref = await specialist_check(db, ticker, route, today) if result is not None else None
        fund_basis = instrument_basis(ref, ticker, route, today) or {}
    elif ticker == "ASML" and route.get("reporting_currency") == "EUR":
        foreign_basis = await _eur_basis(db, ticker, route, packet, checked)
    status, reason, feeds = feed_health(result, checked, price_day, period, previous.get("feeds", {}),
                                        fund_basis=fund_basis, foreign_basis=foreign_basis)
    if foreign_basis is not None:
        verified = (feeds["eur_statements"]["state"] == "ok" and status != "blocked")
        if verified:
            # Do not store unsupported vendor dollars as verified EUR financials.
            financials, period = [], foreign_basis["period"]
    else:
        verified = feeds["fund_holdings" if fund_basis is not None else "financials"]["state"] == "ok"
    new_changes, readings = [], {}
    pending = previous.get("pending", [])
    # Financial observations remain useful during a quote outage. A failed financial
    # refresh must never replace the last complete financial observation.
    if verified:
        snapshot = dict(kind=OBSERVATION, ticker=ticker, financials=financials,
                        issuer_disclosures=await house_disclosures(db, ticker, checked.astimezone(NY).date()),
                        conditions=await observed_conditions(db, ticker))
        if fund_basis is not None:
            snapshot["fund_inputs"] = {k: fund_basis[k] for k in ("period", "source", "plan", "through")}
        if foreign_basis is not None:
            # Daily FX and quote changes belong on the check, not the thesis observation.
            snapshot["foreign_inputs"] = {k: foreign_basis[k] for k in ("period", "source", "plan")}
        observation_id = (await save_evidence(db, snapshot)).id
        readings = _readings(snapshot)
        if observation_id != prior_id:
            new_changes = [dict(item, observed_at=checked.isoformat()) for item in evidence_changes(old, snapshot)]
        pending = new_changes + pending
    if pending and verified:
        latest = (await _published(db, [ticker], checked)).get(ticker)
        pending = _unresolved(pending, latest, financials)
    held = await db.scalar(select(PortfolioPosition.id).where(PortfolioPosition.ticker == ticker)) is not None
    due, _ = schedule(checked)
    receipt = dict(kind=CHECK, run_id=run_id, ticker=ticker, previous_id=previous_id,
        checked_at=checked.isoformat(), status=status, reason=reason, feeds=feeds, held=held,
        scheduled=scheduled, due_at=due.isoformat() if scheduled else None,
        on_time=scheduled and checked <= due + GRACE, price_date=str(price_day) if price_day else None,
        period=period, observation_id=observation_id, prior_observation_id=prior_id,
        changes=new_changes, pending=pending, readings=readings)
    await save_evidence(db, receipt)
    return receipt


async def _published(db, names, now):
    # A saved, current publication needs to include the actual changed input. An
    # in-flight or failed rerun cannot clear a correction by its timestamp alone.
    rows = await db.execute(select(
        AssessmentRun.ticker, AssessmentRun.event_at, Evidence.payload["financials"].label("quarters"),
        AssessmentReport.body["specialist_basis"].label("specialist_basis"),
        AssessmentReport.body["status"].astext.label("status"))
        .join(AssessmentReport, AssessmentRun.id == AssessmentReport.run_id)
        .join(Evidence, Evidence.id == AssessmentRun.evidence_id)
        .where(AssessmentRun.ticker.in_(names), AssessmentRun.origin != "archived_vintage",
               AssessmentRun.event_at <= now, AssessmentReport.event_at <= now,
               AssessmentReport.author == "house", AssessmentReport.status == "published")
        .distinct(AssessmentRun.ticker)
        .order_by(AssessmentRun.ticker, AssessmentRun.event_at.desc(), AssessmentRun.id.desc()))
    return {r.ticker: r for r in rows}


def _unresolved(changes, latest, financials):
    if not latest:
        return changes
    recorded = _quarters(dict(financials=latest.quarters or []))
    current = _quarters(dict(financials=financials))
    pending = []
    for change in changes:
        period = change.get("period")
        if change["kind"] == "foreign_inputs":
            basis = latest.specialist_basis or {}
            if (latest.status != "ready" or not basis.get("valid")
                    or any(basis.get(k) != v for k, v in change["inputs"].items())):
                pending.append(change)
        elif change["kind"] in ("correction", "results") and period and period in current:
            actual = current[period]
            if not all(recorded.get(period, {}).get(k) == v for k, v in actual.items() if k != "as_of"):
                pending.append(change)
        elif latest.event_at <= datetime.fromisoformat(change["observed_at"]):
            pending.append(change)
    return pending


def job_status(run, report, now):
    """Pending may mean a busy worker. Elapsed time alone never authorizes a retry."""
    if not report:
        status = "overdue" if now - run.event_at > GRACE else "pending"
        return dict(run_id=run.id, status=status, at=run.event_at.isoformat())
    state = report.status
    if state == "failed":
        error = (report.error or "").lower()
        if report.limited == "true" or _is_usage_limit(error) or "quota" in error:
            state = "quota"
        elif "interrupted" in error or "outcome is unknown" in error:
            state = "interrupted"
        elif "busy" in error or "already running" in error:
            state = "busy"
    return dict(run_id=run.id, status=state, at=report.event_at.isoformat(), attempt=report.attempt)


async def _jobs(db, names, now):
    run, report = AssessmentRun, AssessmentReport
    latest = (await db.execute(select(
        run.id, run.ticker, run.event_at, run.as_of, Evidence.payload["coverage_mode"].astext.label("scope"))
        .join(Evidence, run.evidence_id == Evidence.id)
        .where(run.ticker.in_(names), run.origin != "archived_vintage", run.event_at <= now)
        .distinct(run.ticker).order_by(run.ticker, run.event_at.desc(), run.recorded_at.desc(), run.id.desc()))).all()
    reports = await db.execute(select(
        report.run_id, report.author, report.event_at, report.attempt, report.status,
        report.body["error"].astext.label("error"), report.body["usage_limited"].astext.label("limited"))
        .where(report.run_id.in_([r.id for r in latest]), report.event_at <= now)
        .distinct(report.run_id, report.author)
        .order_by(report.run_id, report.author, report.attempt.desc()))
    attempts = {(r.run_id, r.author): r for r in reports}
    out = {}
    for row in latest:
        out[row.ticker] = {a: job_status(row, attempts.get((row.id, a)), now)
                           for a in requested_authors({"coverage_mode": row.scope})
                           if a != "house" or row.as_of >= LINKED_HOUSE_SINCE}
    return out


async def last_refresh(db, now=None):
    """Most recent durable sweep, including interrupted runs with no completion receipt."""
    now = now or utcnow()
    row = await db.scalar(select(Evidence.payload).where(Evidence.payload["kind"].astext == SWEEP)
        .order_by(Evidence.payload["started_at"].astext.desc(),
                  Evidence.payload["finished_at"].astext.desc().nulls_last()).limit(1))
    if row and not row.get("finished_at") and now - datetime.fromisoformat(row["started_at"]) > GRACE:
        return dict(row, status="overdue")
    return row


async def monitoring_names(db):
    """Keep checking holdings even if a watchlist flag changes. Never enroll a symbol."""
    active = select(Stock.ticker).where(Stock.active.is_(True))
    return sorted(await db.scalars(active.union(select(PortfolioPosition.ticker))))


async def monitoring_summary(db, tickers=None, *, now=None):
    """Batch, read-only health for the briefing. No bootstrapping or implicit checks."""
    now = now or utcnow()
    names = await monitoring_names(db) if tickers is None else tickers
    names = sorted({t.upper() for t in names})
    due, next_due = schedule(now)
    last = await last_refresh(db, now)
    checks = await _latest_checks(db, names)
    jobs = await _jobs(db, names, now)
    earnings = {a["ticker"]: a for a in await earnings_alerts(db, names)}
    published = await _published(db, names, now)
    # A successful full review after a warning may clear it before the next
    # scheduled sweep. Verify the stored input without modifying the old receipt.
    changed = {r["observation_id"] for _, r in checks.values()
               if r["pending"] and r["observation_id"] and r["ticker"] in published}
    snapshots = {key: values for key, values in await db.execute(select(
        Evidence.id, Evidence.payload["financials"]).where(Evidence.id.in_(changed)))} if changed else {}
    details = {}
    for ticker in names:
        key, check = checks.get(ticker, (None, {}))
        status = check.get("status", "unknown")
        reason = check.get("reason") if check else "No recorded data check."
        at = check.get("checked_at")
        if at and now - datetime.fromisoformat(at) > timedelta(hours=25):
            status, reason = "blocked", "The last verified data check is over 25 hours old."
        elif at and settings.daily_data_job and now > due + GRACE and datetime.fromisoformat(at) < due:
            status, reason = "blocked", "The scheduled data check is overdue."
        elif (last and last["status"] == "overdue" and ticker in last.get("symbols", [])
              and (not at or at < last["started_at"])):
            status, reason = "blocked", "The interrupted data check needs verification."
        changes = list(check.get("pending", []))
        alert, house = earnings[ticker], published.get(ticker)
        observation = check.get("observation_id")
        if observation in snapshots and status != "blocked":
            changes = _unresolved(changes, house, snapshots[observation])
        if alert["stale"] and not any(c["kind"] == "results" for c in changes):
            covered = house and alert["latest_period"] in _quarters(dict(financials=house.quarters or []))
            if alert["severity"] == "transcript" or not covered:
                changes.append(dict(kind=alert["severity"], observed_at=None, message=alert["reason"]))
        details[ticker] = dict(status=status, earnings=alert, reason=reason, checked_at=at, feeds=check.get("feeds", {}),
            changes=changes, jobs=jobs.get(ticker, {}), check_id=key, observation_id=check.get("observation_id"),
            price_date=check.get("price_date"), period=check.get("period"))
    state = max((r["status"] for r in details.values()), key=_SEVERITY.get, default="unknown")
    return dict(status=state, last_run=last, enabled=settings.daily_data_job,
                next_due=next_due.isoformat() if settings.daily_data_job else None, tickers=details)


def _warning_counts(rows):
    """Match the first comparable later quarter under the *same* condition.

    This measures agreement with recorded actuals, not independent audit truth.
    Skip unknown, incomparable, superseded and repeated observations.
    """
    history, seen = {}, set()
    counts = dict(confirmed=0, false_alarms=0, missed=0, unresolved=0)
    comparable = 0
    for row in rows:
        if not row.get("observation_id") or row["observation_id"] in seen:
            continue
        seen.add(row["observation_id"])
        for version, reading in row["readings"].items():
            period = reading["period"]
            if not period or (row.get("period") and period < row["period"]):
                # An old signal first encountered after the next results arrived
                # would be a retrospective warning.
                continue
            day = date.fromisoformat(period)
            state = reading["state"]
            previous = history.get(version)
            if previous:
                prior, then = previous
                if day <= then:
                    continue  # Preserve the first disclosed observation, including guidance.
                if (70 <= (day - then).days <= 110 and state in ("breach", "clear")
                        and prior in ("guidance", "near", "clear")):
                    comparable += 1
                    if prior in ("guidance", "near"):
                        counts["confirmed" if state == "breach" else "false_alarms"] += 1
                        counts["unresolved"] -= 1
                    elif prior == "clear" and state == "breach":
                        counts["missed"] += 1
            if state in ("guidance", "near"):
                counts["unresolved"] += 1
            history[version] = state, day
    return {k: v if comparable or k == "unresolved" else None for k, v in counts.items()}


async def monitoring_metrics(db, tickers=None):
    """Count scheduled coverage separately from explicit checks and price-only updates."""
    stmt = select(Evidence.payload).where(Evidence.payload["kind"].astext == CHECK)
    if tickers is not None:
        stmt = stmt.where(Evidence.payload["ticker"].astext.in_(tickers))
    rows = list(await db.scalars(stmt.order_by(Evidence.payload["checked_at"].astext)))
    scheduled = {(r["ticker"], r["due_at"]): r for r in rows if r["scheduled"]}
    latest = {r["ticker"]: r for r in rows}
    quiet = [t for t, r in sorted(latest.items()) if r["held"] and not r["pending"] and
             r["status"] == "current" and r["readings"] and all(
                 c["state"] == "clear" for c in r["readings"].values())]
    lags = []
    seen = set()
    for row in rows:
        for event in row["changes"]:
            key = row["ticker"], event.get("period")
            if event["kind"] not in ("results", "disclosure") or key in seen or not all(key):
                continue
            seen.add(key)
            if event.get("filed_date"):
                observed = datetime.fromisoformat(event["observed_at"]).astimezone(NY).date()
                lags.append((observed - date.fromisoformat(event["filed_date"])).days)
    # Count interrupted sweeps even when no ticker reached its check. Do not
    # infer past membership or a denominator for times the app was offline.
    starts = await db.scalars(select(Evidence.payload).where(Evidence.payload["kind"].astext == SWEEP,
        Evidence.payload["scheduled"].astext == "true", Evidence.payload["status"].astext == "running"))
    expected = {(t, schedule(datetime.fromisoformat(start["started_at"]))[0].isoformat())
                for start in starts for t in start["symbols"] if tickers is None or t in tickers}
    return dict(checked=len(scheduled), expected=len(expected.union(scheduled)),
                missing=len(expected.difference(scheduled)),
                on_time=sum(r["on_time"] and r["status"] != "blocked" for r in scheduled.values()),
                failed=sum(r["status"] == "blocked" for r in scheduled.values()),
                median_days_to_warning=median(lags) if lags else None, quiet_sample=quiet[:5],
                **_warning_counts(rows))
