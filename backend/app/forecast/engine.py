"""Forecast engine (roadmap 4.2) — fingerprint check → drivers → LLM assumptions → compile → persist.

`ensure_forecast` is the single entry point, called as a pipeline step before the analytical agents
(the valuation agent reads its output). Smart-cached exactly like the agents: the LLM call only
fires when the inputs changed (new filing / transcript / estimates / prompt edit) — in practice
roughly once per quarter per ticker.
"""

import hashlib
import logging
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accountability.store import append_revision
from app.config import settings
from app.forecast.issuer_guidance import guidance_marker, check_forecast_period
from app.forecast.near_term import VERSION as BRIDGE_VERSION, quarter_bridge
from app.forecast import assumptions as assumptions_mod
from app.forecast.drivers import build_driver_history
from app.forecast.model import COMPILER_VERSION, HORIZON, ScenarioPath, aggregate, compile_scenario
from app.models.estimate import AnalystEstimate
from app.models.forecast import Forecast
from app.models.stock import Stock

logger = logging.getLogger(__name__)

SMART_MAX_AGE_DAYS = 100  # a forecast on unchanged inputs is still stale after ~a quarter


async def _fingerprint(db: AsyncSession, ticker: str) -> dict:
    from app.agents import fingerprints as fp
    stock = await db.get(Stock, ticker)
    from app.measurement.adjusted_eps import latest_issuer_eps
    from app.valuation_model.routes import forecast_directions, route_for
    markers = {
        "adjusted_eps": (await latest_issuer_eps(db, ticker)).marker(),
        "archetype": stock.archetype if stock else None,
        "financials": await fp.financial_marker(db, ticker),
        "statement_values": await fp.statement_values(db, ticker),
        "transcript": await fp.transcript_marker(db, ticker),
        "estimates": await fp.estimates_marker(db, ticker),
        "prompt": hashlib.sha256(assumptions_mod.system_prompt(ticker).encode()).hexdigest()[:12],
        "compiler": COMPILER_VERSION,
        "quarter_policy": BRIDGE_VERSION,
    }
    if model := settings.claude_cache_key("opus"):
        markers["claude_model"] = model
    from app.forecast.filed_quarter import filed_quarter
    supplement = await filed_quarter(db, ticker)
    if supplement:
        markers["filed_quarter"] = supplement
    instruction = forecast_directions(ticker, route_for(ticker), markers['financials'], date.today())
    if instruction:
        markers["house_method"] = instruction
    guidance = await guidance_marker(db, ticker)
    if guidance:
        markers["release_guidance"] = guidance
    return markers


async def _latest_forecast(db: AsyncSession, ticker: str) -> Forecast | None:
    return (
        await db.execute(
            select(Forecast).where(Forecast.ticker == ticker)
            .order_by(Forecast.as_of.desc(), Forecast.id.desc()).limit(1)
        )
    ).scalar_one_or_none()


async def _street_eps_near(db: AsyncSession, ticker: str, target_end: date,
                           window_days: int = 7) -> float | None:
    """Consensus EPS for the period nearest OUR q1's end date (±window). Comparing our May
    quarter to the street's August quarter is not a delta, it's a category error — when no
    consensus period aligns, return None and report 'street n/a' honestly."""
    rows = (
        await db.execute(
            select(AnalystEstimate.period_end_date, AnalystEstimate.eps_consensus)
            .where(AnalystEstimate.ticker == ticker, AnalystEstimate.eps_consensus.is_not(None),
                   AnalystEstimate.period_type == "quarter", AnalystEstimate.accounting_basis == "gaap",
                   AnalystEstimate.date_precision == "provider", AnalystEstimate.as_of >= date.today() - timedelta(days=90))
        )
    ).all()
    best: tuple[int, float] | None = None
    for end, eps in rows:
        delta = abs((end - target_end).days)
        if delta <= window_days and (best is None or delta < best[0]):
            best = (delta, float(eps))
    return best[1] if best else None


async def ensure_forecast(db: AsyncSession, ticker: str, mode: str = "smart") -> tuple[Forecast | None, bool]:
    """Build (or reuse) the ticker's forecast. Returns (forecast_row | None, cached).

    None ⇒ not forecastable (thin history) — callers degrade gracefully."""
    ticker = ticker.upper()

    from types import SimpleNamespace
    from app.reconciliation.audit import Audit
    from app.reconciliation.forecast import anchors, compiled
    from app.reconciliation.service import forecast_check, live_inputs

    await check_forecast_period(db, ticker)
    actuals = await live_inputs(db, ticker)
    fingerprint = await _fingerprint(db, ticker)
    latest = await _latest_forecast(db, ticker)
    previous_fingerprint = dict(latest.input_fingerprint or {}) if latest is not None else {}
    if latest is not None:
        # Older rows already preserve the archetype used to build them. Promote that recorded
        # label into the fingerprint without paying for an identical assumptions call.
        previous_fingerprint.setdefault("archetype", latest.archetype)
    if mode == "smart":
        if (latest is not None
                and previous_fingerprint == fingerprint
                and latest.as_of >= date.today() - timedelta(days=SMART_MAX_AGE_DAYS)):
            audit = Audit()
            await forecast_check(db, audit, ticker, latest.id, actuals)
            audit.require_consistent()
            logger.info("[forecast] %s: inputs unchanged since %s — reusing (no LLM)",
                        ticker, latest.as_of)
            return latest, True

    drivers = await build_driver_history(db, ticker)
    if drivers is None:
        logger.info("[forecast] %s: history too thin to model — skipping", ticker)
        return None, False

    supplement = fingerprint.get("filed_quarter")
    if supplement:
        if supplement["period"] != str(drivers.latest.end):
            raise ValueError("Quarterly diluted-share basis changed while preparing the forecast.")
        drivers.latest.eps = supplement["eps"]
        drivers.latest.shares = supplement["shares"]
    from dataclasses import asdict
    history = [{**asdict(q), "end": q.end.isoformat()} for q in drivers.quarters]
    audit = Audit()
    anchors(audit, history, actuals, date.today(), supplement)
    audit.require_consistent()
    previous = dict(previous_fingerprint)
    previous.pop("compiler", None)
    unchanged = {k: v for k, v in fingerprint.items() if k != "compiler"}
    if (mode == "smart" and latest is not None and previous == unchanged
            and latest.as_of >= date.today() - timedelta(days=SMART_MAX_AGE_DAYS)):
        raw = latest.assumptions or {}  # compiler-only fix: reuse cited paths without an LLM call
    else:
        raw = await assumptions_mod.generate_assumptions(db, ticker, drivers)
    scenarios_raw = raw.get("scenarios") or {}
    from app.valuation_model.routes import route_for, validate_inputs
    from app.valuation_model.market import pricing_route
    route = pricing_route(ticker, route_for(ticker))
    validate_inputs(route, scenarios_raw)
    for name in ("base", "bull", "bear"):
        scenario = scenarios_raw.get(name) or {}
        if (route or {}).get("explicit_cash"):
            margins = scenario.get("gross_margin_path")
            if (not isinstance(margins, list) or len(margins) != HORIZON
                    or not all(type(x) in (float, int) and 0 < x <= 1 for x in margins)):
                raise ValueError(f"{name} requires {HORIZON} explicit gross margins.")
            if "operating_cash_margin" not in (scenario.get("valuation_inputs") or {}):
                raise ValueError(f"{name} requires three years of operating cash and cash capex margins.")
        if not all(isinstance(scenario.get(k), list) and len(scenario[k]) == HORIZON
                   for k in ("revenue_yoy_path", "operating_margin_path")):
            raise ValueError(f"{name} requires {HORIZON} explicit revenue and operating-margin assumptions")

    latest_end = drivers.latest.end
    actual_rev_last4 = [q.revenue for q in drivers.last_n(4)]
    shares_0 = drivers.latest.shares or next(
        (q.shares for q in reversed(drivers.quarters) if q.shares), None)
    if len(actual_rev_last4) < 4 or any(r is None for r in actual_rev_last4) or not shares_0:
        logger.warning("[forecast] %s: missing revenue/share base — skipping", ticker)
        return None, False

    projections: dict = {}
    aggregates: dict = {}
    for name in ("base", "bull", "bear"):
        path = ScenarioPath.from_llm(scenarios_raw.get(name) or {}, drivers.medians,
                                     recent_growth=[q.revenue_yoy for q in drivers.last_n(4)],
                                     actual_revenue=actual_rev_last4)
        bridge = quarter_bridge(name, path, scenarios_raw[name], actual_rev_last4[0], shares_0,
                                raw.get("quarter_guidance") or {})
        rows = compile_scenario(path, actual_rev_last4, latest_end, shares_0,
                                next_quarter_factor=bridge["factor"])
        projections[name] = {"quarters": rows, **aggregate(rows),
                             "rationale": path.rationale,
                             "adjustments": path.adjustments,
                             "net_factor": path.net_factor, "quarter_bridge": bridge,
                             "share_change_qoq": path.share_change_qoq}
        aggregates[name] = projections[name]["ntm_eps"]

    base = projections["base"]
    next_q_eps = base["quarters"][0]["eps"] if base["quarters"] else None
    q1_end = date.fromisoformat(base["quarters"][0]["end_approx"]) if base["quarters"] else date.today()
    street = await _street_eps_near(db, ticker, q1_end)
    vs_street = (round((next_q_eps - street) / abs(street), 4)
                 if (next_q_eps is not None and street) else None)

    stock = await db.get(Stock, ticker)
    values = dict(
        archetype=stock.archetype if stock else None,
        horizon_quarters=HORIZON,
        assumptions={k: raw.get(k) for k in ("scenarios", "assumption_bases", "key_swing_factors", "guidance_review", "quarter_guidance")},
        projections=projections,
        base_next_q_eps=next_q_eps,
        base_ntm_eps=base["ntm_eps"],
        base_ntm_revenue=base["ntm_revenue"],
        street_next_q_eps=street,
        eps_vs_street_next_q=vs_street,
        input_fingerprint=fingerprint,
    )
    inputs = {"fingerprint": fingerprint, "drivers": history,
              "medians": drivers.medians, "street_eps": street}
    if raw.get("uncited_context"):
        inputs["uncited_context"] = raw["uncited_context"]
    compiled(audit, SimpleNamespace(as_of=date.today(), **values), inputs, actuals)
    audit.require_consistent()
    inputs["reconciliation"] = audit.snapshot()
    if await guidance_marker(db, ticker) != fingerprint.get("release_guidance"):
        raise ValueError("Issuer guidance changed while generating the forecast. Refresh with the new filing.")
    from app.forecast.filed_quarter import filed_quarter
    if await filed_quarter(db, ticker) != supplement:
        raise ValueError("Diluted share evidence changed while generating the forecast.")
    row = await append_revision(db, Forecast, ticker, values, inputs)
    await db.commit()

    logger.info("[forecast] %s: base NTM EPS %s (bull %s / bear %s), next-q vs street %s",
                ticker, base["ntm_eps"], aggregates.get("bull"), aggregates.get("bear"),
                f"{vs_street:+.1%}" if vs_street is not None else "n/a")
    return row, False


def summarize_forecast(f: Forecast) -> str:
    """Compact text block for downstream agent contexts (valuation/debate)."""
    p = f.projections or {}
    base, bull, bear = p.get("base") or {}, p.get("bull") or {}, p.get("bear") or {}
    lines = [f"OUR MODEL (driver-based forecast, as of {f.as_of}):",
             f"  next-quarter EPS: {f.base_next_q_eps} "
             + (f"vs street {f.street_next_q_eps} ({f.eps_vs_street_next_q:+.1%})"
                if f.eps_vs_street_next_q is not None else "(street n/a)"),
             f"  NTM EPS — base {base.get('ntm_eps')} | bull {bull.get('ntm_eps')} | bear {bear.get('ntm_eps')}",
             f"  NTM revenue (base): "
             + (f"${base['ntm_revenue']/1e9:.2f}B" if base.get("ntm_revenue") else "n/a"),
             f"  base rationale: {base.get('rationale') or 'n/a'}"]
    bridge = base.get("quarter_bridge")
    if bridge:
        lines.append(f"  net income / operating income: next quarter {bridge['factor']:.2%} "
                     f"({bridge['basis']}), normalized {bridge['normalized_factor']:.2%}. "
                     f"Initial EPS {bridge['original_eps']}, applied EPS {bridge['eps']}.")
        if bridge["departures"] or bridge["unresolved"]:
            lines.append(f"  Issuer differences: {bridge['departures']}, unresolved {bridge['unresolved']}.")
    swing = (f.assumptions or {}).get("key_swing_factors") or []
    if swing:
        lines.append("  key swing factors: " + "; ".join(str(s) for s in swing[:4]))
    return "\n".join(lines)
