"""Dated, company-conditioned scenario valuation. All prices come from deterministic math.

Present DCF and future targets have separate dates. A selected method prices all three
scenarios. Legacy "blended" stores the selected price for compatibility with dated reports.
"""
from dataclasses import replace
from datetime import date, timedelta
import logging

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.fiscal_periods import consecutive
from app.forecast.model import COMPILER_VERSION, _add_months
from app.measurement.normalized_earnings import compute_normalized_earnings
from app.models.financial import Financial
from app.models.forecast import Forecast
from app.models.peer import PeerWeight
from app.models.price import DailyPrice
from app.models.price_target import PriceTarget
from app.models.stock import Stock
from app.models.valuation import Valuation
from app.valuation_model.economics import (MODEL_VERSION, adjusted_multiple, comparable_weight,
    forecast_economics, number, select_policy, peer_basket, window_total)
from app.valuation_model.equity import TailFundingGap, equity_dcf
from app.valuation_model.funding import funded_share_path
from app.valuation_model.wacc import build_wacc
from app.valuation_model.review import scenario_packet, check_review
from app.valuation_model.routes import CYCLE, SCALE_PROFILES, forecast_directions, route_for, validate_inputs, duration
from app.valuation_model.scale import scale_inputs
from app.valuation_model.history import historical_anchor
from app.assessments.differences import disagreement
from . import amazon_house, alphabet_market, alphabet_cash, ceg_cash, nvidia, nvidia_market, software_market, software_cash
from .market import pricing_route

logger = logging.getLogger(__name__)
HORIZON_MONTHS = 12
NORMALIZED_TAX_RATE = .21


def scenario_summary(scenarios: dict | None) -> dict:
    return {name: {
        "dcf": (s.get("dcf") or {}).get("price_at_horizon"),
        **({"annual_sbc_ratio": (s.get("dcf") or {}).get("stock_comp_ratio")} if s.get("annual_compensation") else {}),
        **({"check_price": s["check_price"]} if "check_price" in s else {}),
        **({"retention": s["retention"]} if s.get("retention") else {}),
        **({"cycle_earnings": s["cycle_earnings"]} if s.get("cycle_earnings") else {}),
        "dcf_today": (s.get("dcf") or {}).get("fair_value_per_share"),
        "implied_forward_pe": round(s["blended"] / s["eps_at_horizon"], 2)
        if number(s.get("blended")) is not None and (number(s.get("eps_at_horizon")) or 0) > 0 else None,
        "multiple": s.get("multiple_value"), "blended": s.get("blended"),
        "dcf_operating": (s.get("dcf_operating") or {}).get("price_at_horizon"),
        "multiple_operating": None, "blended_operating": s.get("blended_operating"),
        "eps_at_horizon": s.get("eps_at_horizon"), "multiple_pe": s.get("multiple_pe"),
        **({"multiple_ps": s.get("multiple_ps")} if s.get("multiple_type") == "P/S" else {}),
        "w_dcf": s.get("w_dcf"), "revenue_growth": s.get("revenue_growth"),
        "operating_margin": s.get("operating_margin"),
    } for name, s in (scenarios or {}).items() if isinstance(s, dict)}


def scenario_probabilities(judge_report: dict | None) -> tuple[dict[str, float], str]:
    raw = (judge_report or {}).get("scenario_probabilities")
    if isinstance(raw, dict):
        vals = {k: number(raw.get(k)) for k in ("bull", "base", "bear")}
        if all(v is not None and v >= 0 for v in vals.values()) and sum(vals.values()) > 0:
            total = sum(vals.values())
            return {k: v / total for k, v in vals.items()}, "judge"
    if judge_report is None:
        return {"bull": .25, "base": .5, "bear": .25}, "declared neutral prior (no current judge)"
    leaning = str((judge_report or {}).get("leaning") or "neutral").lower()
    conviction = number((judge_report or {}).get("conviction"))
    sign = {"strong_bull": 1., "bull": .6, "neutral": 0., "bear": -.6, "strong_bear": -1.}.get(leaning, 0.)
    tilt = .20 * sign * max(0., min(1., conviction if conviction is not None else .5))
    return {"bull": .25 + tilt, "base": .5, "bear": .25 - tilt}, "fallback(leaning/conviction)"


def forecast_issue(forecast: Forecast, latest_end: date | None, at: date) -> str | None:
    if (forecast.input_fingerprint or {}).get("compiler") != COMPILER_VERSION:
        return "Forecast uses the previous compiler; refresh analysis to rebuild the scenario paths."
    if not 0 <= (at - forecast.as_of).days <= 100:
        return "Forecast is more than 100 days old or future-dated."
    qs = ((forecast.projections or {}).get("base") or {}).get("quarters") or []
    if not qs:
        return "Forecast has no quarterly earnings path."
    modeled_actual = _add_months(date.fromisoformat(qs[0]["end_approx"]), -3)
    if latest_end and latest_end > modeled_actual + timedelta(days=7):
        return "A newer financial quarter is available; refresh the forecast before using a target."
    return None


def cash_conversion(financials: list[Financial], operating=False) -> tuple[float | None, dict]:
    # Aggregate a consecutive block, including negative quarters; never cherry-pick positive NI.
    rows = financials[:8]
    key = "operating_income" if operating else "net_income"
    meta = {"basis": "FCF / after-tax operating income" if operating else "FCF / GAAP net income",
            "quarters": len(rows), "source": "filed OCF less capex; aggregate latest eight quarters"}
    if len(rows) < 4 or any(number(r.free_cash_flow) is None or number(getattr(r, key)) is None for r in rows):
        return None, {**meta, "reason": "At least four consecutive quarters of earnings and FCF required"}
    if not consecutive(rows):
        return None, {**meta, "reason": "Cash-flow history has missing quarters"}
    income = sum(getattr(r, key) for r in rows) * (1 - NORMALIZED_TAX_RATE if operating else 1)
    fcf = sum(r.free_cash_flow for r in rows)
    value = fcf / income if income > 0 else None
    meta.update(start=rows[-1].period_end_date.isoformat(), end=rows[0].period_end_date.isoformat(),
                income=income, free_cash_flow=fcf, observed_conversion=value)
    if value is None or not 0 < value <= 3:
        return None, {**meta, "reason": "Unstable earnings-to-cash bridge; requires an explicit reinvestment model"}
    return value, meta


def _gaap_peer_baseline(rows: list[Financial]) -> dict | None:
    """A forecast P/E needs a reported GAAP bridge, not only a guessed net factor.

    Require a complete profitable trailing year. Individual loss quarters are retained;
    an unprofitable trailing year is a transition case, not an earnings-multiple anchor.
    """
    recent = sorted(rows, key=lambda r: r.period_end_date, reverse=True)[:4]
    if len(recent) < 4 or any(
        number(r.net_income) is None or number(r.operating_income) is None
        or number(r.revenue) is None or r.revenue <= 0
        or number(r.shares_outstanding) is None or r.shares_outstanding <= 0
        for r in recent
    ):
        return None
    if not consecutive(recent):
        return None
    ni, oi = sum(r.net_income for r in recent), sum(r.operating_income for r in recent)
    if ni <= 0 or oi <= 0:
        return None
    return {"quarters": 4, "net_income": ni, "operating_income": oi,
            "net_factor": ni / oi, "start": _add_months(recent[-1].period_end_date, -3).isoformat(),
            "end": recent[0].period_end_date.isoformat(),
            "source": "reported GAAP income and diluted shares; complete latest four quarters"}


def _stock_comp_ratio(rows: list[Financial]) -> float:
    rows = rows[:8]
    if len(rows) < 4 or any(number(r.stock_based_comp) is None or number(r.revenue) is None
                            or r.revenue <= 0 or r.stock_based_comp < 0 for r in rows):
        raise ValueError("At least four quarters of stock-compensation and revenue data are required to model dilution and repurchase funding.")
    return sum(r.stock_based_comp for r in rows) / sum(r.revenue for r in rows)


async def _comparable_anchor(db, subject, at):
    """Bulk reads, followed by economic eligibility, freshness, and matching GAAP EPS windows."""
    if (subject.industry or "").strip().casefold() in {"software - application", "software - infrastructure"}:
        return None, {"constituents": [], "minimum_peers": 2,
            "excluded_industry": subject.industry,
            "earnings_basis": "our GAAP forecast", "earnings_start": at.isoformat(),
            "earnings_end": _add_months(at, 12).isoformat(),
            "source": "provider industry classification is insufficient for a business-model match",
            "reason": "DCF only: the provider software bucket does not establish comparable business models; "
                      "narrower business-model coverage is required. Return and financial similarity alone are insufficient."}
    weights = {r.peer: r.weight for r in (await db.execute(select(PeerWeight).where(PeerWeight.ticker == subject.ticker))).scalars()}
    stocks = list((await db.execute(select(Stock).where(Stock.ticker.in_(list(weights))))).scalars()) if weights else []
    # Other researched companies may be comparable even before the similarity job has run.
    if not stocks:
        stocks = list((await db.execute(select(Stock).where(Stock.sector == subject.sector))).scalars())
    tickers = [s.ticker for s in stocks if s.ticker != subject.ticker]
    def latest_query(model, date_col):
        return select(model).where(model.ticker.in_(tickers), date_col <= at).distinct(model.ticker).order_by(model.ticker, date_col.desc())
    forecasts = {r.ticker: r for r in (await db.execute(latest_query(Forecast, Forecast.as_of).order_by(Forecast.id.desc()))).scalars()}
    prices = {r.ticker: r for r in (await db.execute(latest_query(DailyPrice, DailyPrice.date))).scalars()}
    vals = {r.ticker: r for r in (await db.execute(latest_query(Valuation, Valuation.date))).scalars()}
    # Only forecast-covered peers can qualify. Load their actual history in one query so a
    # numeric forecast cannot bypass a missing GAAP earnings baseline (e.g. a default NI/OI).
    histories = {t: [] for t in forecasts}
    financial_rows = (await db.execute(select(Financial).where(
        Financial.ticker.in_(list(forecasts)), Financial.period_end_date <= at
    ).order_by(Financial.ticker, Financial.period_end_date.desc()))).scalars()
    for row in financial_rows:
        if len(histories[row.ticker]) < 8:
            histories[row.ticker].append(row)
    fins = {t: rows[0] for t, rows in histories.items() if rows}
    constituents = []
    exclusions = {"missing_or_stale_inputs": 0, "economically_unrelated": 0,
                  "invalid_earnings": 0, "unsupported_gaap_history": 0}
    excluded_gaap_peers, excluded_funding_peers = [], []
    for stock in stocks:
        if stock.ticker == subject.ticker:
            continue
        f, px, val, fin = forecasts.get(stock.ticker), prices.get(stock.ticker), vals.get(stock.ticker), fins.get(stock.ticker)
        if not f or not px or (at - px.date).days > 7 or forecast_issue(f, fin.period_end_date if fin else None, at):
            exclusions["missing_or_stale_inputs"] += 1
            continue
        baseline = _gaap_peer_baseline(histories.get(stock.ticker, []))
        if baseline is None:
            exclusions["unsupported_gaap_history"] += 1
            excluded_gaap_peers.append(stock.ticker)
            continue
        cap = val.market_cap if val and (at - val.date).days <= 30 else None
        econ = forecast_economics(stock, f.projections.get("base") or {}, at, cap, fin.total_debt or 0 if fin else 0)
        try:
            conversion, conversion_meta = cash_conversion(histories[stock.ticker])
            if conversion is None:
                raise ValueError(conversion_meta["reason"])
            funded, funding_adjustments = funded_share_path(
                (f.projections.get("base") or {}).get("quarters") or [], fin.shares_outstanding,
                conversion=conversion, reference_price=px.close,
                stock_comp_ratio=_stock_comp_ratio(histories[stock.ticker]))
        except (ValueError, KeyError, TypeError):
            excluded_funding_peers.append(stock.ticker)
            continue
        eps = window_total(funded, at, _add_months(at, 12), "eps")
        if econ is None or eps is None or eps <= 0 or not px.close or px.close <= 0:
            exclusions["invalid_earnings"] += 1
            continue
        weight = comparable_weight(subject, econ, weights.get(stock.ticker, 0))
        if weight <= 0:
            exclusions["economically_unrelated"] += 1
            continue
        constituents.append({"ticker": stock.ticker, "pe": px.close / eps, "weight": weight,
            "revenue_growth": econ.revenue_growth, "operating_margin": econ.operating_margin,
            "market_cap": cap, "price": px.close, "price_date": px.date.isoformat(),
            "forecast_as_of": f.as_of.isoformat(), "eps": eps, "gaap_history": baseline,
            "funding_adjustments": funding_adjustments})
    meta = {"constituents": constituents, "exclusions": exclusions, "minimum_peers": 2,
        "excluded_gaap_peers": excluded_gaap_peers,
        "excluded_funding_peers": excluded_funding_peers,
        "gaap_history_requirement": "Complete latest four quarters of reported NI/OI/revenue/shares with positive aggregate NI and OI",
        "earnings_basis": "our GAAP forecast", "earnings_start": at.isoformat(),
        "earnings_end": _add_months(at, 12).isoformat(),
        "source": "peer market price / same-period modeled GAAP EPS; P/E of a basket weighted by economic similarity"}
    if len(constituents) < 2:
        return None, {**meta, "reason": "Fewer than two fresh, economically eligible GAAP forecast peers; DCF only"}
    meta.update(peer_basket(constituents))
    return meta["pe"], meta


async def compute_price_target(db: AsyncSession, ticker: str, judge_report: dict | None,
                               *, persist=True, as_of: date | None = None, horizon_months=12) -> PriceTarget:
    if horizon_months not in (12, 18):
        raise ValueError("Supported target horizons are 12 and 18 months")
    if as_of is not None and as_of != date.today():
        raise ValueError("This live calculator does not support historical dates; use stored dated artifacts for historical review")
    at, ticker = as_of or date.today(), ticker.upper()
    target_date = _add_months(at, horizon_months)
    end = _add_months(target_date, 12)
    stock = await db.get(Stock, ticker)
    f = (await db.execute(select(Forecast).where(Forecast.ticker == ticker, Forecast.as_of <= at)
                         .order_by(Forecast.as_of.desc(), Forecast.id.desc()).limit(1))).scalar_one_or_none()
    fins = list((await db.execute(select(Financial).where(Financial.ticker == ticker, Financial.period_end_date <= at)
                                 .order_by(Financial.period_end_date.desc()).limit(24))).scalars())
    # Lock in this research-only base estimate before reading any market or Street price.
    from . import fundamental
    independent = (fundamental.build(ticker, at, f, fins)
                   if persist and ticker in fundamental.POLICIES and horizon_months == 12 else None)
    px = (await db.execute(select(DailyPrice).where(DailyPrice.ticker == ticker, DailyPrice.date <= at)
                          .order_by(DailyPrice.date.desc()).limit(1))).scalar_one_or_none()
    val = (await db.execute(select(Valuation).where(Valuation.ticker == ticker, Valuation.date <= at)
                           .order_by(Valuation.date.desc()).limit(1))).scalar_one_or_none()
    instructions = route_for(ticker)
    assignment = pricing_route(ticker, instructions)
    from . import eaton_market, amat_market, amat_cash
    pricing = {eaton_market.MODEL: eaton_market, amat_market.MODEL: amat_market,
               amazon_house.MODEL: amazon_house, alphabet_market.MODEL: alphabet_market,
               nvidia_market.MODEL: nvidia_market,
               **{values[0]: software_market for values in software_market.MODELS.values()}}.get(
        (assignment or {}).get("price_model"))
    # Unassigned commodity businesses use the same margin on both sides too.
    # No company-specific assumptions are inserted into the forecast.
    profile = assignment["profile"] if assignment else (
        "cycle" if stock and stock.archetype == "cyclical-commodity" else None)
    probs, prob_source = scenario_probabilities(judge_report)
    method = {"version": MODEL_VERSION, "assignment": assignment, "status": "unavailable", "issues": [], "warnings": [],
        "valuation_date": at.isoformat(), "target_date": target_date.isoformat(),
        "earnings_start": target_date.isoformat(), "earnings_end": end.isoformat(),
        "earnings_basis": "GAAP", "price_date": px.date.isoformat() if px else None,
        "street_as_of": val.date.isoformat() if val else None,
        "financial_end": fins[0].period_end_date.isoformat() if fins else None,
        "period_note": "Modeled quarter ends and partial-quarter accrual are approximate; earnings windows are calendar aligned.",
        "fair_value_basis": "probability-weighted present equity DCF", "target_basis": "future equity DCF and forward earnings at the target date",
        "operating_basis": "Operating cash-conversion sensitivity, fixed 21% normalization tax; not company-reconciled non-GAAP EPS",
        "policy_source": "Declared model priors; not empirically calibrated. A low price alone does not validate a buy thesis."}
    values = dict(archetype=stock.archetype if stock else None, horizon_months=horizon_months,
        fair_value=None, price_target=None, price_at=px.close if px else None, upside=None,
        probabilities={**probs, "source": prob_source}, scenarios={}, modes={}, method=method,
        wacc={}, sensitivity={}, forecast_as_of=f.as_of if f else None,
        street_target_mean=val.target_mean_price if val else None)
    from . import specialist_pricing
    if stock and ticker in specialist_pricing.SUPPORTED:
        # Never let a previous industrial forecast supply the dated bank or EUR receipt.
        values["forecast_as_of"] = None
        try:
            model = await specialist_pricing.build(db, ticker, assignment, at=at, quote_day=px.date if px else None,
                                                   close=values["price_at"], horizon_months=horizon_months)
            specialist_pricing.apply(model, method, values, probs)
            packet = specialist_pricing.packet(method, model)
        except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
            method.update(status="unavailable", issues=[str(exc)])
            values.update(price_target=None, upside=None, scenarios={})
            packet = scenario_packet(method, {}, values["price_at"], None)
        return await _finish(db, ticker, at, values, packet, judge_report, persist)
    try:
        from app.forecast.issuer_guidance import guidance_marker, check_forecast_period
        if not stock:
            raise ValueError("No company record available for this ticker.")
        if profile in ("bank", "fund") or (assignment or {}).get("reporting_currency"):
            from app.valuation_model.specialist import specialist_check
            method["reference_check"] = await specialist_check(db, ticker, assignment)
            reference = method["reference_check"] or {}
            if reference.get("outlook"):
                raise ValueError("Specialist scenarios are unweighted research. Model validation is pending.")
            if reference.get("outlook_issue"):
                raise ValueError(reference["outlook_issue"])
        if (assignment or {}).get("reporting_currency"):
            raise ValueError("A forward valuation requires verified statements, a currency path and a listing share basis.")
        if profile == "reit":
            raise ValueError("A REIT needs comparable AFFO, recurring maintenance and NAV. Industrial FCF disabled.")
        if profile == "utility":
            raise ValueError("A regulated utility needs verified rate-base growth, allowed returns and financing. Industrial FCF disabled.")
        if profile == "fund":
            raise ValueError("Fund look-through requires dated holdings, NAV, FX and distributions. Company valuation disabled.")
        if profile == "bank":
            raise ValueError("Residual income requires verified common book value, capital distributions and loss provisions. Company FCF disabled.")
        from .flex_package import flex_guard
        if issue := flex_guard(ticker, at, target_date):
            raise ValueError(issue)
        await check_forecast_period(db, ticker)
        if not f:
            # The forecast step can correctly skip an issuer. Explain why before suggesting a rerun.
            from app.forecast.drivers import MIN_QUARTERS
            quarters = await db.scalar(select(func.count(Financial.revenue)).where(
                Financial.ticker == ticker, Financial.period_end_date <= at))
            if quarters < MIN_QUARTERS:
                raise ValueError(f"The company model needs {MIN_QUARTERS} quarters with revenue. "
                                 f"Found {quarters}. Verify instrument type and statement coverage.")
            raise ValueError("No company forecast available. Check the forecast step in the run history.")
        if stock.archetype not in {"financial", "cyclical-commodity", "deep-value-turnaround", "platform", "secular-grower", "mature-compounder"}:
            raise ValueError("Business-model classification is missing; classify the company before selecting a valuation method.")
        method["next_quarter"] = ((f.projections or {}).get("base") or {}).get("quarter_bridge")
        issue = forecast_issue(f, fins[0].period_end_date if fins else None, at)
        if issue:
            raise ValueError(issue)
        if (f.input_fingerprint or {}).get("release_guidance") != await guidance_marker(db, ticker):
            raise ValueError("The issuer guidance has changed since this forecast. Refresh the forecast before valuation.")
        if not px or not px.close or px.close <= 0 or (at - px.date).days > 7:
            raise ValueError("A market price from the last seven days is required.")
        from app.forecast.filed_quarter import filed_quarter
        supplement = await filed_quarter(db, ticker)
        if (f.input_fingerprint or {}).get("filed_quarter") != supplement:
            raise ValueError("The filed diluted share evidence changed. Refresh the forecast before valuation.")
        shares = next((r.shares_outstanding for r in fins if r.shares_outstanding and r.shares_outstanding > 0), None)
        if supplement:
            method["filed_quarter"] = supplement
            shares = supplement["shares"]
        shares = shares or (val.shares_outstanding if val else None)
        if not shares or not fins:
            raise ValueError("Missing filed share count or financial history.")
        debt = next((r.total_debt for r in fins if r.total_debt is not None), 0)
        cap = px.close * shares
        prior_method = (f.input_fingerprint or {}).get("house_method")
        if prior_method and prior_method != forecast_directions(ticker, instructions, fins[0].period_end_date, at):
            raise ValueError("Company valuation instructions changed. Refresh the forecast and review first.")
        raw = (f.assumptions or {}).get("scenarios") or {}
        validate_inputs(assignment, raw)
        inputs = {n: (raw.get(n) or {}).get("valuation_inputs") or {} for n in ("base", "bear", "bull")} if assignment else {}
        software = pricing is software_market
        microsoft = software and ticker == "MSFT"
        reinvest = (profile == "reinvestment" or software) and all("operating_cash_margin" in x for x in inputs.values())
        if (pricing is alphabet_market and str(fins[0].period_end_date) == alphabet_cash.PERIOD
                and any("fy2027_capex_usd" not in terms for terms in inputs.values())):
            raise ValueError("The forecast omitted a 2027 capex estimate. Check calendar spending in all three cases.")
        if pricing is nvidia_market and horizon_months != 12:
            raise ValueError("NVIDIA prices require a 12-month horizon.")
        if pricing is amat_market and (horizon_months != 12 or not amat_cash.applies(ticker, profile, fins[0].period_end_date)):
            raise ValueError("Review the equipment cash budget for this period and 12-month horizon.")
        if pricing in (amazon_house, alphabet_market, software_market, eaton_market) and (not reinvest or horizon_months != 12):
            raise ValueError(f"{ticker} needs a 12-month horizon and three funded reinvestment cases.")
        if profile == "reinvestment" and not reinvest:
            method["warnings"].append("Incomplete three-case reinvestment budget. Historical cash conversion fallback.")
        method["explicit_reinvestment"] = reinvest
        conv, conv_meta = cash_conversion(fins)
        if pricing is nvidia_market:
            conv, conv_meta = nvidia.conversion(fins, at)
        opconv, op_meta = cash_conversion(fins, operating=True)
        method.update(fcf_conversion=conv, cash_conversion=conv_meta, operating_cash_conversion=op_meta)
        if reinvest:
            opconv = None
        elif conv is None:
            raise ValueError(conv_meta["reason"])
        compensation_rows = fins[:8]
        from .compensation import annual_basis, supplement as compensation_supplement
        calculation_rows, compensation_proof = compensation_supplement(ticker, compensation_rows, at)
        from .issuer_claims import ceg_issuance
        annual = None if compensation_proof else (annual_basis(ticker, fins, at) or ceg_issuance(ticker, fins, px, at))
        if annual:
            compensation_proof, sbc_ratio = annual, annual["ratio"]
        else:
            sbc_ratio = _stock_comp_ratio(calculation_rows)
        if compensation_proof:
            method["compensation_evidence"] = compensation_proof
        method["share_funding"] = {"opening_shares": shares, "stock_comp_ratio": sbc_ratio, "reference_price": px.close,
            "source": ("Reconciled allocated stock compensation / revenue, eight quarters" if compensation_proof else
                       "aggregate filed stock compensation / revenue, latest eight quarters"),
            "start": compensation_rows[-1].period_end_date.isoformat(), "end": compensation_rows[0].period_end_date.isoformat(),
            "assumption": "Repurchases are capped at modeled quarterly FCF, with unmet share retirements carried as additional dilution in EPS and DCF. Funding uses a constant reference price. Cash reserves and financing proceeds cannot fund repurchases.",
            "adjustments_by_scenario": {}}
        if annual:
            if "annual" in annual["filing"]:
                first_year, last_year = sorted(annual["filing"]["annual"])
                start, finish = f"{first_year}-01-01", f"{last_year}-12-31"
            else:
                start, finish = annual["start"], annual["end"]
            method["share_funding"].update(start=start, end=finish, source=annual["basis"])
            method["warnings"].append(annual["basis"])
        equipment_cash = amat_cash.applies(ticker, profile, fins[0].period_end_date)
        if equipment_cash:
            if not prior_method:
                raise ValueError("Refresh AMAT's operating forecast using the filed equipment cash assumptions.")
            inputs, method["equipment_cash"] = amat_cash.budget(fins, px.date, at, f.projections, inputs, sbc_ratio)
            method["explicit_reinvestment"] = True
            method["cash_conversion"]["role"] = "Historical sensitivity only. DCF uses the annual equipment cash budget."
            opconv = None
        e = forecast_economics(stock, f.projections.get("base") or {}, at, cap, debt)
        if e is None:
            raise ValueError("Forecast must cover the next 24 months with complete revenue and earnings data.")
        if profile in CYCLE:
            e = replace(e, archetype="cyclical-commodity")
        elif profile == "structural":
            e = replace(e, archetype="secular-grower")
        policy = duration(select_policy(e), inputs.get("base"))
        method.update(policy=policy.to_dict(), terminal_growth=policy.terminal_growth,
                      w_dcf=policy.dcf_weight, growth=e.revenue_growth, operating_margin=e.operating_margin)
        cyclical = profile in CYCLE
        ne = await compute_normalized_earnings(db, ticker, archetype="cyclical-commodity" if cyclical else stock.archetype)
        normalized_income = ne.normalized_net_income if cyclical and ne else None
        if cyclical and (not normalized_income or normalized_income <= 0):
            raise ValueError("Cyclical valuation requires positive normalized earning power.")
        own = profile in ("subscription", "franchise", "reinvestment")
        sales = profile == "subscription"
        matched_cycle = (assignment or {}).get("cycle_model")
        if pricing:
            pe, anchor = None, {}
        elif matched_cycle:
            from . import micron_cycle
            if matched_cycle != micron_cycle.MODEL or ticker != "MU" or profile != "cycle":
                raise ValueError("Unsupported memory-cycle valuation assignment.")
            anchor = await micron_cycle.load_history(db, px.date)
            pe = anchor["multiple"]
            method.update(earnings_basis="through-cycle EPS", multiple_basis=anchor["source"])
        elif own or profile in CYCLE:
            anchor = await historical_anchor(db, ticker, fins, at, supplement=supplement, sales=sales, cycle=cyclical,
                margin=ne.midcycle_net_margin if cyclical else e.operating_margin)
            pe = anchor["multiple"]
            method["multiple_basis"] = anchor["source"]
            if cyclical:
                method.update(earnings_basis="normalized mid-cycle", normalized_net_income=normalized_income)
        else:
            pe, anchor = await _comparable_anchor(db, e, at)
            method["multiple_basis"] = "GAAP EPS for 12 months after target date × economically matched peer P/E"
            if pe is None and profile == "structural":
                method["warnings"].append("Insufficient comparable forward P/E evidence. Checking own trailing P/E instead.")
                method["peer_exclusions"] = anchor
                own = True
                anchor = await historical_anchor(db, ticker, fins, at, supplement=supplement)
                pe = anchor["multiple"]
                method["multiple_basis"] = anchor["source"]
        method["comparable_anchor"] = anchor
        if transition := anchor.get("transition"):
            method["scope_change"] = dict(transition)
            method["warnings"].append(transition["reason"])
        financing = budget = None
        if reinvest:
            from app.forecast.issuer_guidance import guidance_sources
            from .cash_budget import allocate, cash_inputs, earnings_reference
            from .financing import financing_inputs, summary
            # An earnings cross-check must survive a failed cash or capital test.
            reference = earnings_reference(f.projections, shares, px.close, sbc_ratio, pe, target_date)
            if reference:
                method["earnings_reference"] = reference
            budget = cash_inputs(fins, await guidance_sources(db, ticker), at)
            if software:
                software_cash.prepare(ticker, budget, fins[0], px.date, at)
            if pricing is alphabet_market:
                alphabet_cash.qualify(budget, fins[0], px.date, at)
            elif pricing is eaton_market:
                eaton_market.qualify(budget, fins[0], px.date, at)
            method["cash_budget"] = budget
            method["cash_plan"] = dict(
                basis=budget["basis"], quarters_filed=len(budget["history"]),
                seasonal=list(budget["weights"]), guidance=budget["guidance"], first_quarters={})
            financing = None if software else await financing_inputs(db, f, fins[0], at)
            if pricing is amazon_house and not financing:
                raise ValueError("Amazon pricing requires a verified financing bridge for this quarter.")
            if financing:
                method["financing"] = dict(
                    policy=financing["policy"], observed=financing["terms"]["observed"],
                    basis="Hold all explicit cash. Apply the reviewed cash allowance and a fraction of securities. "
                          "Finance eligible equipment to preserve cash for forecast shortfalls, including note principal and interest. "
                          "Existing debt rolls over. New debt service is incremental to forecast cash flow. "
                          "Facility access is assumed, not guaranteed. Use unchanged forecast earnings for P/E. "
                          "No distributions from borrowing. Restore the opening pool before paying shareholders.",
                    cases={})
                method["share_funding"]["assumption"] = (
                    "No buybacks during the explicit forecast. Retain operating cash for dated obligations. "
                    "Recognize SBC dilution and any net conversion shares above the hedge cap at maturity.")
        if anchor.get("aggregation"):
            method["peer_aggregation"] = anchor["aggregation"]
            method["multiple_basis"] += " using the weighted basket earnings yield"
        if pe is None and not pricing:
            method["warnings"].append(anchor.get("reason") or "Insufficient through-cycle multiple history. DCF only.")
        cycle_paths = profile in CYCLE and len(inputs) == 3 and all("sustainable_net_margin" in x for x in inputs.values())
        if profile in CYCLE and not cycle_paths:
            method["warnings"].append("Using historical cycle margins. Incomplete evidence for a structural shift.")
        if profile in CYCLE:
            method["scale_version"] = 2
            if not matched_cycle and not pricing:
                method["multiple_basis"] += ". Same historical margin on target-year sales (equivalent to historical P/S)."
        if matched_cycle:
            method["multiple_window"] = "Forecast quarters 1–12 around fiscal year one, annualized."
            method["warnings"].append(
                f"DCF uses {conv:.1%} historical cash conversion after capex during the explicit forecast. "
                "This can overstate future cash if memory prices fall while fab spending stays high.")
            if not cycle_paths or horizon_months != 12:
                pe = None
                method["warnings"].append("Matched P/E needs three justified margins and a 12-month horizon. DCF only.")
            elif pe is not None:
                method["multiple_basis"] += (
                    f" {len(anchor['samples'])} overlapping windows, {anchor['nonpositive_windows']} "
                    "nonpositive P/E windows omitted. Compare to 12 funded quarters of GAAP EPS, annualized. "
                    "The historical margin range determines whether the P/E is applicable.")
        elif own or profile in CYCLE:
            method["multiple_window"] = f"{_add_months(target_date, -12)} to {target_date}"
        if assignment and not all(inputs.values()):
            method["warnings"].append("Growth duration falls back to the forecast growth policy where missing.")
        if val and (at - val.date).days > 30:
            method["warnings"].append("Street target snapshot is more than 30 days old; compare its date before drawing conclusions.")
        # JudgeAgent writes reviewed_scenarios from the calculator, overriding
        # any model-supplied copy. Reuse just that dated rate for this exact
        # review. Recompute beta and every other input and compare the packet.
        reviewed = (judge_report or {}).get("reviewed_scenarios") or {}
        same_basis = (isinstance(reviewed, dict) and reviewed.get("forecast_id") == f.id and reviewed.get("price") == px.close
                      and reviewed.get("price_date") == str(px.date)
                      and reviewed.get("target_date") == str(target_date))
        discount = await build_wacc(db, ticker, cap, debt, close_day=px.date,
                                    reviewed_rate=reviewed.get("treasury") if same_basis else None)
        method["treasury"] = dict(rate=discount.risk_free, source=discount.risk_free_source,
                                  day=discount.risk_free_date)
        values["wacc"] = {**discount.to_dict(), "applied_discount_rate": "cost_of_equity"}
        scenarios, funded_projections, funding_notes = {}, {}, []
        for name in ("base", "bull", "bear"):
            proj = f.projections.get(name) or {}
            terms = inputs.get(name) or {}
            quarters = proj.get("quarters") or []
            case_conv = conv
            if reinvest:
                quarters = allocate(quarters, terms, budget, name=name)
                first = quarters[0]
                method["cash_plan"]["first_quarters"][name] = dict(
                    end=first["end_approx"], operating=first["revenue"]*first["operating_cash_margin"],
                    capex=first["revenue"]*first["capex_margin"])
            if equipment_cash:
                from .routes import cash_path
                quarters = cash_path(quarters, terms)
            if reinvest or equipment_cash:
                year_income = sum(q["net_income"] for q in quarters[-4:])
                year_cash = sum(q["revenue"] * (q["operating_cash_margin"] - q["capex_margin"]) for q in quarters[-4:])
                if year_income <= 0 or year_cash <= 0:
                    raise ValueError("Reinvestment requires a positive final-year cash and earnings base.")
                case_conv = year_cash / year_income
            # Trailing earnings are retained for comparison only on assigned cycle routes.
            case_income = ne.ttm_revenue * terms["sustainable_net_margin"] if cycle_paths else normalized_income
            scale = None
            if profile in SCALE_PROFILES:
                scale = scale_inputs(quarters, terms if cycle_paths or profile == "structural" else {},
                                     profile, ne.midcycle_net_margin if cyclical else None)
            income_anchor = None if scale else case_income
            # Liquidity stress budget, never an assertion about unrestricted cash.
            # A draw is research-only until reviewed against actual commitments.
            reserves = None
            if reinvest and not financing and (pricing is alphabet_market or microsoft or any(
                    q["capex_margin"] > q["operating_cash_margin"] for q in quarters)):
                row = fins[0]
                if (row.source == "edgar" and row.filed_date and row.period_end_date <= row.filed_date <= px.date
                        and (at - row.period_end_date).days <= 150 and number(row.cash_and_equivalents)
                        and row.cash_and_equivalents > 0):
                    reserves = dict(period=str(row.period_end_date), filed=str(row.filed_date),
                                    cash=row.cash_and_equivalents, limit=.10 * row.cash_and_equivalents)
            issue_price = None
            if reserves and pricing is alphabet_market:
                reserves = alphabet_cash.available_assets()
                issue_price = alphabet_cash.conditional_price(quarters, px.close, reserves)
            if microsoft:
                reserves = software_cash.liquidity()
            qs, funding_adjustments = funded_share_path(quarters, shares, retain_cash=bool(financing),
                prefund=pricing is alphabet_market or microsoft,
                reserve_limit=reserves["limit"] if reserves and not issue_price else 0., issue_price=issue_price,
                conversion=case_conv, reference_price=px.close, stock_comp_ratio=sbc_ratio)
            if reserves:
                reserves["peak"] = max(q.get("reserve_drawn", 0.) for q in qs)
                method.setdefault("reserve_tests", {})[name] = reserves
                bridge = (ceg_cash.certify(reserves, qs, fins[0], px.date, at, compensation_proof)
                          if ticker == "CEG" else None)
                if bridge:
                    method["warnings"].append(f"{name.capitalize()} case. {bridge}")
                elif pricing is not alphabet_market and not microsoft:
                    method["warnings"].append(f"{name.capitalize()} requires a temporary draw of "
                        f"{reserves['peak'] / reserves['cash']:.1%} of filed cash. Verify available liquidity before publication.")
            funded_projections[name] = qs
            method["share_funding"]["adjustments_by_scenario"][name] = funding_adjustments
            if funding_adjustments:
                extra = qs[-1]["shares"] / proj["quarters"][-1]["shares"] - 1
                funding_notes.append(f"{name} +{extra:.1%}" if extra >= .0005 else f"{name} under +0.05%")
            eps = window_total(qs, target_date, end, "eps")
            economics = forecast_economics(stock, proj, at, cap, debt)
            if eps is None or economics is None:
                raise ValueError(f"{name} forecast does not cover the target-date earnings window through {end}.")
            if profile in CYCLE:
                economics = replace(economics, archetype="cyclical-commodity")
            elif profile == "structural":
                economics = replace(economics, archetype="secular-grower")
            sp = duration(select_policy(economics), terms)
            try:
                dcf = equity_dcf(qs, case_conv, discount.cost_of_equity, sp, at, target_date, shares,
                                 normalized_income=income_anchor, sales_path=scale, reference_price=px.close,
                                 stock_comp_ratio=sbc_ratio, financing=financing, issue_price=issue_price)
                if financing:
                    method["financing"]["cases"][name] = summary(dcf["financing"])
            except TailFundingGap as exc:
                details = dict(exc.details, scenario=name)
                # Scale only. Gross cash is not verified unencumbered liquidity.
                row = fins[0]
                if (row.source == "edgar" and row.filed_date and row.period_end_date <= row.filed_date <= at
                        and (at-row.period_end_date).days <= 150 and (number(row.cash_and_equivalents) or 0) > 0):
                    details.update(cash_period=str(row.period_end_date), filed_cash=row.cash_and_equivalents,
                                   fraction_of_filed_cash=details["shortfall"] / row.cash_and_equivalents)
                method["tail_funding_gap"] = details
                raise
            if name == "base":
                from app.valuation_model.stress import conversion_history, stress_cash
                stress = stress_cash(quarters, case_conv, discount.cost_of_equity, sp, at, target_date,
                                     shares, px.close, sbc_ratio, income_anchor, reserves["limit"] if reserves else 0.,
                                     dcf, conversion_history(fins, operating_tax=nvidia.TAX if pricing is nvidia_market else None),
                                     sales_path=scale, financing=financing, issue_price=issue_price,
                                     prefund=pricing is alphabet_market or microsoft)
                if equipment_cash:
                    method["equipment_cash"]["flat_conversion_tests"] = amat_cash.sensitivities(
                        method["equipment_cash"], proj["quarters"], conv, discount.cost_of_equity,
                        sp, at, target_date, shares, px.close, sbc_ratio, scale)
                method["cash_stress"] = stress
                if stress["crosses_price"]:
                    method["warnings"].append("Base DCF sensitivities fall on both sides of the reference price.")
                if stress["blocked"]:
                    method["warnings"].append("Some DCF stresses lack funding or valid economic inputs. Inspect the rejected paths.")
            mult_pe, factor = None, None
            norm_pe = cycle_earnings = None
            if matched_cycle:
                mult_eps = None
                if pe is not None:
                    cycle_earnings = micron_cycle.earning_power(qs)
                    case_income = sum(cycle_earnings["annual_net_income"]) / 3
                    mult_eps = cycle_earnings["eps"]
            elif profile in CYCLE and not pricing:
                # Both sides use the same margin. An assumed structural margin gain
                # belongs to the DCF and never re-rates the historical multiple.
                sales_at_due = window_total(qs, _add_months(target_date, -12), target_date, "revenue")
                if not sales_at_due or sales_at_due <= 0:
                    raise ValueError("Missing target-year sales for normalized earnings")
                norm_pe = dict(sales=sales_at_due, historical_margin=ne.midcycle_net_margin,
                               applied_margin=ne.midcycle_net_margin)
                mult_eps = sales_at_due * ne.midcycle_net_margin / dcf["target_shares"]
            elif own:
                total = window_total(qs, _add_months(target_date, -12), target_date, "revenue" if sales else "net_income")
                mult_eps = total / dcf["target_shares"] if total is not None else None
            else:
                mult_eps = eps
            if pe is not None and mult_eps is not None and mult_eps > 0 and (sp.dcf_weight < 1 or reinvest):
                mult_pe, factor = (pe, 1.) if (cyclical or own) else adjusted_multiple(
                    pe, economics, anchor["revenue_growth"], anchor["operating_margin"])
            multiple = mult_eps * mult_pe if mult_pe is not None else None
            op = None
            if opconv is not None:
                try:
                    op = equity_dcf(qs, opconv, discount.cost_of_equity, sp, at, target_date, shares,
                                    operating=True, normalized_income=income_anchor, sales_path=scale,
                                    reference_price=px.close, stock_comp_ratio=sbc_ratio)
                except ValueError as exc:
                    method["warnings"].append(f"{name.capitalize()} operating sensitivity unavailable: {exc}")
            scenarios[name] = {"dcf": dcf, "dcf_operating": op, "normalized_pe": norm_pe,
                "multiple_value": round(multiple, 2) if multiple is not None else None,
                "multiple_pe": None if sales else mult_pe, "multiple_ps": mult_pe if sales else None,
                "multiple_type": "P/S" if sales else "P/E", "multiple_adjustment": factor, "eps_at_horizon": eps, "multiple_eps": None if sales else mult_eps, "sales_per_share": mult_eps if sales else None,
                **({"cash_budget": budget} if budget else {}),
                **({"cycle_earnings": cycle_earnings} if cycle_earnings else {}),
                "valuation_inputs": terms, "cycle_income": case_income, "operating_reserve": reserves,
                "blended_operating": op["price_at_horizon"] if op else None,
                "revenue_growth": economics.revenue_growth, "operating_margin": economics.operating_margin,
                "policy": sp.to_dict(), "forecast_adjustments": proj.get("adjustments", []),
                "funding_adjustments": funding_adjustments, "funded_quarters": qs}
            if annual:
                scenarios[name]["annual_compensation"] = True
        if matched_cycle and pe is not None:
            micron_cycle.assign_role(method, scenarios, anchor)
        if transition and transition.get("prior_multiple"):
            # Route selection above never reads the sign or size of this spread.
            method["scope_change"]["sensitivity"] = {
                name: round(s["multiple_eps"] * transition["prior_multiple"], 2)
                for name, s in scenarios.items() if (s.get("multiple_eps") or 0) > 0}
        if funding_notes:
            method["warnings"].append("Cash-limited buybacks increase ending shares versus the requested path ("
                + ", ".join(funding_notes) + "). EPS and both valuation legs include this additional dilution.")
        if pricing:
            market = await pricing.load_market(db, f, scenarios, px.close, px.date, at, fins[0].period_end_date)
            pricing.apply_prices(method, scenarios, market)
            if microsoft:
                peak = max(r["reserve_peak"] for r in market["cases"].values())
                limit = software_cash.liquidity()["limit"]
                if peak:
                    method["warnings"].append(f"Peak temporary funding need ${peak/1e9:.1f}B of a modeled "
                                              f"${limit/1e9:.1f}B. This assumes access to US government securities.")
            if pricing is alphabet_market:
                peak = max(r["reserve_peak"] + r["purchase_buffer"] for r in market["cases"].values())
                assets = alphabet_cash.available_assets()
                limit = assets["limit"]/1e9
                strict = assets["government_only"]/1e9
                if market.get("external_equity"):
                    method["warnings"].append("Conditional price only. Uncommitted new shares fund deficits at "
                        "70% of the reference close, including costs. No credit for the existing ATM, "
                        "additional borrowings or investment sales. Defer entry pending a financing plan.")
                method["warnings"].append(f"Peak reserve draw including the purchase buffer is ${peak/1000:.1f}B. "
                    f"Cash plus discounted government securities allow ${strict:.1f}B after reserves. "
                    f"Adding half of marketable corporate debt raises conditional capacity to ${limit:.1f}B. "
                    "No extra financing or share value from these assets.")
        complete = all(s["multiple_value"] is not None for s in scenarios.values())
        prefer_multiple = pricing is not None or (cyclical and profile != "equipment") or profile == "earnings"
        use_multiple = prefer_multiple and complete
        if use_multiple:
            selected = (assignment or {}).get("primary", "Mid-cycle P/E")
        elif cyclical and profile != "equipment":
            selected = "Cycle DCF"
        elif profile == "reinvestment" and not reinvest:
            selected = "Historical conversion DCF"
        elif assignment and not prefer_multiple:
            selected = assignment["primary"]
        else:
            selected = "Equity DCF"
        method["selected"] = selected
        if prefer_multiple and not complete:
            method["warnings"].append("The primary multiple could not price all three cases. Using DCF for all three.")
        method["target_basis"] = selected
        for case in scenarios.values():
            case["w_dcf"] = 0. if use_multiple else 1.
            case["policy"]["dcf_weight"] = case["w_dcf"]
            case["blended"] = case["multiple_value"] if use_multiple else case["dcf"]["price_at_horizon"]
        if matched_cycle and (method.get("cycle_diagnostic") or {}).get("eligible") is False:
            from . import memory_cash
            await memory_cash.apply(db, at, target_date, method, scenarios)
        method["policy"]["dcf_weight"] = scenarios["base"]["w_dcf"]
        def weighted(key, mode=None):
            return sum(probs[n] * (s[mode][key] if mode else s[key]) for n, s in scenarios.items())
        fv, pt = weighted("fair_value_per_share", "dcf"), weighted("blended")
        modes = {"gaap": {"fair_value": round(fv, 2), "price_target": round(pt, 2), "upside": round(pt / px.close - 1, 4)}}
        if all(s["dcf_operating"] for s in scenarios.values()):
            opfv, oppt = weighted("fair_value_per_share", "dcf_operating"), weighted("price_at_horizon", "dcf_operating")
            modes["operating"] = {"fair_value": round(opfv, 2), "price_target": round(oppt, 2), "upside": round(oppt / px.close - 1, 4)}
        method["status"] = "ready"
        method["w_dcf"] = scenarios["base"]["w_dcf"]
        base_dcf = scenarios["base"]["dcf"]["price_at_horizon"]
        base_multiple = scenarios["base"]["multiple_value"]
        if pricing:
            check = scenarios["base"]["check_price"]
            if disagreement(check, base_multiple, px.close):
                prices = [s[k] for s in scenarios.values() for k in ("multiple_value", "check_price")]
                if pricing in (eaton_market, amat_market):
                    message = (f"{assignment['primary']} ${base_multiple:,.2f} vs {assignment['check']} ${check:,.2f}. "
                               f"{assignment['driver']} Entry deferred.")
                elif software:
                    message = (f"{assignment['primary']} ${base_multiple:,.2f} vs {assignment['check']} ${check:,.2f}. "
                               "Review gross margins, operating leverage and cash conversion before entering.")
                elif pricing is nvidia_market:
                    message = (f"Forward operating P/E ${base_multiple:,.2f} vs EV/gross profit ${check:,.2f}. "
                               "Review projected spending, margins and share dilution before entering.")
                elif pricing is alphabet_market:
                    message = (f"Operating cash flow ${base_multiple:,.2f} vs EV/EBITDA ${check:,.2f}. "
                               "Check cash conversion, depreciation and operating margins before entering.")
                else:
                    message = (f"Segment sales ${base_multiple:,.2f} vs forward EV/EBITDA ${check:,.2f}. "
                               "Check AWS mix and incremental operating margins before entering.")
                method["disagreement"] = dict(message=message, low=min(prices), high=max(prices),
                                              reference=base_multiple, challenger=check)
        elif disagreement(base_dcf, base_multiple, px.close):
            prices = [value for s in scenarios.values() for value in
                      (s["multiple_value"], s["dcf"]["price_at_horizon"]) if value is not None]
            driver = (assignment or {}).get("driver", "Check growth duration, capital spending and the multiple.")
            label = "P/S" if sales else "P/E"
            message = (f"Base DCF ${base_dcf:,.2f} vs {label} ${base_multiple:,.2f}. "
                       f"Entry deferred. {driver}")
            method["disagreement"] = dict(message=message, low=min(prices), high=max(prices),
                reference=scenarios["base"]["blended"], dcf=base_dcf, multiple=base_multiple)
        if scenarios["bear"]["blended"] > scenarios["base"]["blended"] or scenarios["bull"]["blended"] < scenarios["base"]["blended"]:
            method["warnings"].append("Scenario prices cross: review the growth, cash conversion, and dilution assumptions before relying on the range.")
        rates = [discount.cost_of_equity + d for d in (-.01, 0, .01)]
        growths = [policy.terminal_growth + d for d in (-.005, 0, .005)]
        grid = [[equity_dcf(funded_projections["base"], scenarios["base"]["dcf"]["fcf_conversion"], r, replace(policy, terminal_growth=g),
                at, target_date, shares, normalized_income=None if profile in SCALE_PROFILES else scenarios["base"]["cycle_income"],
                sales_path=scenarios["base"]["dcf"].get("sales_path"), financing=financing,
                issue_price=funded_projections["base"][0].get("issue_price"),
                reference_price=px.close, stock_comp_ratio=sbc_ratio)["fair_value_per_share"]
                if r > g else None for g in growths] for r in rates]
        values.update(fair_value=round(fv, 2), price_target=round(pt, 2), upside=round(pt / px.close - 1, 4),
                      scenarios=scenarios, modes=modes, sensitivity={"discount_basis": "cost_of_equity", "rates": rates, "terminal_growths": growths, "grid": grid})
    except (ValueError, KeyError, TypeError, OverflowError) as exc:
        method["status"] = "unavailable"
        method["issues"].append(str(exc))
        logger.info("[pt] %s unavailable: %s", ticker, exc)
    packet = scenario_packet(method, values["scenarios"], values["price_at"], f.id if f else None)
    return await _finish(db, ticker, at, values, packet, judge_report, persist,
                         independent=independent if pricing else None)


async def _finish(db, ticker, at, values, packet, judge_report, persist, *, independent=None):
    method = values["method"]
    method["scenario_packet"] = packet
    unverified = method.get("reserve_tests") and not (alphabet_cash.reviewed_liquidity(packet)
                                                     or software_cash.reviewed_liquidity(packet)
                                                     or ceg_cash.reviewed_liquidity(packet))
    if (persist or judge_report is not None or unverified) and method["status"] == "ready":
        report = judge_report or {}
        issue = check_review(report, packet)
        if not issue and report.get("reviewed_scenarios") != packet:
            issue = "The valuation inputs changed since the judge reviewed them."
        if issue:
            method["status"] = "review_required"
            method["issues"].append(issue)
            values.update(price_target=None, fair_value=None, upside=None, modes={},
                          probabilities={"source": "awaiting reconciled scenario review"})
    if persist:
        if judge_report and judge_report.get("reviewed_scenarios") == packet:
            trigger = (judge_report.get("investment_action") or {}).get("review_trigger")
            if isinstance(trigger, str) and trigger.strip():
                method["review_trigger"] = trigger.strip()
        from app.reconciliation.service import before_target
        await before_target(db, ticker, packet.get("forecast_id"), values, judge_report, at)
    if method["status"] == "unavailable" and persist:
        values["probabilities"] = {"source": "scenarios unavailable"}
    if independent and method["status"] == "ready":
        method["fundamental_value"] = independent
    row = None
    if persist:
        row = (await db.execute(select(PriceTarget).where(PriceTarget.ticker == ticker, PriceTarget.as_of == at))).scalar_one_or_none()
    if row is None:
        row = PriceTarget(ticker=ticker, as_of=at, **values)
        if persist:
            db.add(row)
    else:
        for key, value in values.items():
            setattr(row, key, value)
    if persist:
        await db.commit()
    return row
