"""Price only current, reconcilable bank and foreign cases for a fresh House review.

The original sensitivities remain unweighted. Each challenger changes an economic
assumption. The dividend/distribution identities check arithmetic only. Only a
judge reviewing this exact packet can supply weights for publication.
"""
from datetime import date, datetime
import hashlib
import json
import math
import re
from types import SimpleNamespace

from app.forecast.model import _add_months
from app.ingestion import reference_fx
from .economics import number
from .specialist import Foreign, bank, foreign, instrument_basis, specialist_check
from .specialist_models import CASES, attach


ASML_V1 = ("asml-eur-1", "Normalized EUR earnings", "Trailing margin sensitivity")
ASML_V2 = ("asml-eur-2", "Pre-Q3 normalized EUR earnings", "Five-year margin stress")
ASML_V3 = ("asml-eur-3", "After-tax operating earnings in EUR", "Five-year net margin stress")
MODELS = {
    "SOFI": ("sofi-credit-1", "Residual income", "Steady-state P/B"),
    "ASML": ASML_V3,
}
SUPPORTED = frozenset(MODELS)


def _route(ticker):
    if ticker == "SOFI":
        return {"profile": "bank"}
    if ticker == "ASML":
        return {"profile": "equipment", "reporting_currency": "EUR"}
    raise ValueError("No specialist price model for this listing.")


def applies(ticker, assignment):
    if ticker not in SUPPORTED or not assignment:
        return False
    route = _route(ticker)
    return all(assignment.get(k) == route.get(k) for k in ("profile", "reporting_currency"))


def _spec(ticker, version):
    if ticker == "ASML" and version == ASML_V1[0]:
        return ASML_V1
    if ticker == "ASML" and version == ASML_V2[0]:
        return ASML_V2
    if version is not None and version != MODELS[ticker][0]:
        raise ValueError("Unsupported specialist version.")
    return MODELS[ticker]


def pricing_route(ticker, assignment, *, version=None):
    if not applies(ticker, assignment):
        return assignment
    version, primary, check = _spec(ticker, version)
    return dict(assignment, price_model=version, primary=primary, check=check)


def digest(model):
    """Bind the judge and reconciliation to the same calculations, observations and dates."""
    return hashlib.sha256(json.dumps(model, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _credit(inputs, at, day, price):
    rows = [SimpleNamespace(period_end_date=date.fromisoformat(q["end"]), filed_date=date.fromisoformat(q["filed"]),
                            net_income=q["income"], total_equity=q["equity"]) for q in inputs["quarters"]]
    doc = SimpleNamespace(date=date.fromisoformat(inputs["release_date"]), source_url=inputs["release_url"],
                          content=inputs["book"] + " " + inputs["capital"])
    if (len(rows) != 4 or not doc.source_url.startswith("https://www.sec.gov/Archives/edgar/data/1818874/")
            or not re.fullmatch(r"[0-9a-f]{64}", inputs["source_hash"])
            or any(q.filed_date > day or number(q.net_income) is None for q in rows) or doc.date > day):
        raise ValueError("Verify the SOFI filings at the selected close.")
    first = rows[0]
    ref = bank(doc.content, first.period_end_date, first.total_equity, day, price)
    ref.update(sources=[doc.source_url], filing_date=str(first.filed_date), source_hash=inputs["source_hash"])
    attach(ref, inputs["plan"].encode(), "bank", "SOFI", at, day, doc=doc, rows=rows)
    return ref


def _exporter(inputs, at, day, price):
    raw = inputs["snapshot"].encode()
    item = Foreign.model_validate_json(raw)
    fx = inputs.get("matched_fx")
    if (not fx or fx["date"] != str(day) or fx["source"] != reference_fx.URL
            or not re.fullmatch(r"[0-9a-f]{64}", fx["sha256"]) or (number(fx["usd_per_local"]) or 0) <= 0):
        raise ValueError("A verified ECB rate for the same trading day as the listing is required.")
    seen = datetime.fromisoformat(fx["observed_at"])
    if (seen.tzinfo is None or not day <= seen.astimezone(reference_fx.NY).date() <= at
            or item.ticker != "ASML" or item.currency != "EUR" or item.ordinary_per_listing != 1
            or item.eps_basis != "basic" or not item.price_date == item.fx_date <= item.captured <= at
            or any(q.reported > item.captured for q in item.quarters)):
        raise ValueError("Verify ASML statement dates, EUR conversion and the one-for-one listing ratio.")
    observed = item.model_copy(update=dict(fx_date=day, price_date=day,
                               usd_per_local=fx["usd_per_local"], fx_source=fx["source"]))
    ref = foreign(observed, price)
    ref.update(captured=str(item.captured), source_hash=hashlib.sha256(raw).hexdigest(), matched_fx=fx)
    attach(ref, inputs["plan"].encode(), "foreign", "ASML", at, day, item=item)
    return ref


def _margin_bridge(plan, snapshot):
    """This temporary normalization applies only to the Q3 2026 release window."""
    quarters = Foreign.model_validate_json(snapshot).quarters
    if ([str(q.end) for q in quarters] != ["2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]
            or any(a.reported > b.reported for a, b in zip(quarters, quarters[1:]))):
        raise ValueError("Review the ASML margin policy against the latest seasonal window.")
    sales, net = plan["sales_m"], plan["profit_m"]
    margins = [n / s for n, s in zip(net, sales)]
    if margins[-1] < max(margins[:3]):
        raise ValueError("Review the Q3 margin exclusion after the source change.")
    prior = dict(bear=min(margins[:3]), base=sum(net[:3]) / sum(sales[:3]), bull=max(margins[:3]))
    return dict(quarter_net_margins={str(q.end): m for q, m in zip(quarters, margins)},
                primary_net_margins=prior, h1_margin=sum(net[1:3]) / sum(sales[1:3]),
                policy="Use the low, pooled net income over sales, and high for Q4 2025 through Q2 2026. "
                       "This short window mixes seasons. Q3 2026 profit is unusually high and its persistence "
                       "is unresolved. Keep Q3 sales in guidance and use its share count. "
                       "The original five-year margin assumption is now a stress only.")


def _distributions(*, sales_m, margin, shares_m, fx, years, earnings_growth, reinvestment_return,
                   discount, terminal_growth, terminal_return):
    """Aggregate EUR distributions, then convert once. Changes in growth also change retention."""
    if not (0 <= earnings_growth < reinvestment_return and 0 <= terminal_growth < min(discount, terminal_return)
            and years > 0 and min(fx, margin, sales_m, shares_m) > 0):
        raise ValueError("ASML sensitivity needs funded growth and a positive discount spread.")
    profit = sales_m * margin
    pv = 0.
    for year in range(1, years + 1):
        profit *= 1 + earnings_growth
        pv += profit * (1 - earnings_growth / reinvestment_return) / (1 + discount)**year
    tail = profit * (1 + terminal_growth) * (1 - terminal_growth / terminal_return)
    tail /= (discount - terminal_growth) * (1 + discount)**years
    return (pv + tail) * fx / shares_m


def _margin_paths(plan, prior, bridge, trailing):
    """Reprice the matched sales range, without passing a share price to either calculation."""
    paths, scenarios = {}, plan["scenarios"]
    for name in CASES:
        old, s = prior[name], scenarios[name]
        margin = bridge["primary_net_margins"][name]
        eps = old["sales_m"] * margin / old["shares_m"]
        target = eps * old["implied_pe"] * old["usd_per_local"]
        terms = dict(sales_m=old["sales_m"], margin=margin, shares_m=old["shares_m"], fx=old["usd_per_local"],
                     years=plan["years"], earnings_growth=s["earnings_growth"],
                     reinvestment_return=s["reinvestment_return"], discount=bridge.get("common_discount", s["discount"]),
                     terminal_growth=plan["growth"], terminal_return=plan["terminal_return"])
        check = _distributions(**terms)
        if not math.isclose(target, check, abs_tol=1e-6):
            raise ValueError("ASML earnings do not reproduce aggregate distributions.")
        paths[name] = dict(old, margin=margin, local_eps=eps, price=round(target, 2), cross_check=check,
            driver=f"{margin:.1%} normalized net margin · {old['implied_pe']:.1f}× earnings · "
                   f"{terms['fx']:.3f} USD/EUR",
            detail=f"€{terms['sales_m']/1000:.2f}B sales and €{eps:.2f} per ordinary share. Retain "
                   f"{s['earnings_growth']/s['reinvestment_return']:.1%} of earnings. "
                   f"{old['terminal_fraction']:.1%} of value follows year {terms['years']}.")
        if name == "base":
            bridge["base_sensitivities"] = _sensitivities(terms, scenarios, bridge, trailing)
    return paths


def _sensitivities(base, scenarios, bridge, trailing):
    """Controlled comparisons, never weights or estimates calibrated to the spot price."""
    current = round(_distributions(**base), 2)
    variants = dict(margin=(bridge["h1_margin"], trailing),
                    years=(base["years"] - 2, base["years"] + 2),
                    terminal_growth=(base["terminal_growth"] - .01, base["terminal_growth"] + .01),
                    terminal_return=(base["terminal_return"] - .05, base["terminal_return"] + .05))
    for key in ("earnings_growth", "reinvestment_return", "discount", "sales_growth", "fx_change"):
        variants[key] = (scenarios["bear"][key], scenarios["bull"][key])
    tests = {}
    for key, pair in variants.items():
        tests[key] = []
        for shock in pair:
            changed = {key: shock}
            if key in ("sales_growth", "fx_change"):
                field = "sales_m" if key == "sales_growth" else "fx"
                changed = {field: base[field] * (1 + shock) / (1 + scenarios["base"][key])}
            price = round(_distributions(**{**base, **changed}), 2)
            tests[key].append(dict(value=round(shock, 8), target=price, delta_usd=round(price-current, 2)))
    return dict(base_target=current, changes=tests,
                basis="One change at a time against the base. Margins test H1 only and the full trailing year. "
                      "Vary explicit duration by two years, terminal growth by one point and terminal return "
                      "by five points. Other inputs use the bear and bull assumptions separately. "
                      "Retention funds modeled growth. Do not sum changes or treat these tests as probabilities.")


def _calculate(ticker, at, inputs, *, version=None):
    route = _route(ticker)
    version, selected, challenge = _spec(ticker, version)
    day, price = date.fromisoformat(inputs["price_date"]), inputs["price"]
    if (number(price) or 0) <= 0 or not 1 <= (at - day).days <= 7:
        raise ValueError("A recent completed trading day is required.")
    credit = ticker == "SOFI"
    ref = (_credit if credit else _exporter)(inputs, at, day, price)
    basis = instrument_basis(ref, ticker, route, at)
    if not basis or not basis["valid"] or basis["historical"]:
        raise ValueError("The specialist inputs are historical or incomplete.")
    outlook = ref["outlook"]
    plan = outlook["assumptions"]
    if credit:
        earnings = "Year-two modeled net income per fixed period-end common share, after credit losses."
        check = ("Assume mature ROE immediately after year one. Book and risk-weighted assets grow "
                 "at the terminal rate. The primary model instead phases in mature ROE through year five.")
        evidence = dict(quarters=inputs["quarters"], book_per_share=ref["book_per_share"],
                        release_date=inputs["release_date"], floor=plan["minimum"] + plan["buffer"])
    else:
        earnings = ("Normalized next fiscal year basic EPS grown one more year at the explicit rate. "
                    "USD per listed share at scenario FX, a proxy for the year after target.")
        check = ("Use the trailing four-quarter net margin instead of the five-year historical range. "
                 "This sensitivity can include nonrecurring earnings.")
        evidence = dict(trailing_margin=sum(plan["profit_m"]) / sum(plan["sales_m"]),
                        ordinary_per_listing=1, matched_fx=ref["matched_fx"], trailing_usd=ref["trailing_usd"])
    paths = outlook["cases"]
    if version in (ASML_V2[0], ASML_V3[0]):
        bridge = _margin_bridge(plan, inputs["snapshot"])
        if version == ASML_V3[0]:
            from .asml_operations import operating_cases
            paths = operating_cases(plan, paths, bridge, ref["matched_fx"]["usd_per_local"], at)
            earnings = ("FY27 after-tax operating income per basic share grown by the explicit rate. "
                        "Use constant USD/EUR for all cases. This proxy excludes non-operating items.")
        paths = _margin_paths(plan, paths, bridge, evidence["trailing_margin"])
        evidence["margin_bridge"] = bridge
        check = ("Reprice each case using the corresponding historical five-year low, median or high net margin. "
                 "Growth, reinvestment, discount rate and listing conversion are unchanged.")
    cases = {}
    for name in CASES:
        path, s = paths[name], plan["scenarios"][name]
        target = path["price"]
        if credit:
            opening, forward = path["ledger"][:2]
            eps = opening["book"] * forward["roe"]
            # Retention of g*book funds growth. CET1/RWA converges monotonically
            # from the year-one ratio to book/RWA on this alternative path.
            terminal_capital = (opening["book"] / ref["book_per_share"] * inputs["quarters"][0]["equity"]
                                / (plan["rwa"] * (1 + s["rwa_growth"])))
            if min(opening["cet1_ratio"], terminal_capital) < evidence["floor"]:
                raise ValueError("The steady-state P/B path needs additional capital.")
            other = opening["book"] * (s["mature_roe"] - plan["growth"]) / (s["discount"] - plan["growth"])
        else:
            eps = path["local_eps"] * (1 + s["earnings_growth"]) * path["usd_per_local"]
            if version == ASML_V3[0]:
                margin = outlook["cases"][name]["margin"]
                other = path["sales_m"] * margin / path["shares_m"] * path["implied_pe"] * path["usd_per_local"]
            else:
                other = (outlook["cases"][name]["price"] if version == ASML_V2[0] else
                         path["sales_m"] * evidence["trailing_margin"] / path["shares_m"]
                         * path["implied_pe"] * path["usd_per_local"])
        if (not all(math.isfinite(n) and n > 0 for n in (eps, target, other))
                or round(path["cross_check"], 2) != target):
            raise ValueError("Reconcile specialist per-share values with aggregate distributions.")
        cases[name] = dict(target=target, check_price=round(other, 2), forward_eps_proxy=eps,
                           implied_forward_pe=round(target / eps, 2), upside_pct=round(100 * (target / price - 1), 2),
                           valuation_method=selected, driver=path["driver"], detail=path["detail"])
    if not cases["bear"]["target"] < cases["base"]["target"] < cases["bull"]["target"]:
        raise ValueError("Rounded scenarios must have distinct ordered targets.")
    return dict(version=version, ticker=ticker, kind=basis["kind"], period=basis["period"], basis=basis,
                valuation_date=str(at), price_date=str(day), price=price, target_date=str(_add_months(at, 12)),
                selected=selected, challenge=challenge, check_basis=check, earnings_basis=earnings,
                inputs=inputs, reference=ref, evidence=evidence, cases=cases)


async def build(db, ticker, route, *, at, quote_day, close, horizon_months=12):
    assignment = pricing_route(ticker, route)
    if not applies(ticker, assignment) or horizon_months != 12:
        raise ValueError("Require a supported 12-month specialist assignment.")
    receipt = {}
    ref = await specialist_check(db, ticker, assignment, today=at, receipt=receipt)
    if not ref or ref.get("unavailable") or not ref.get("outlook"):
        raise ValueError((ref or {}).get("outlook_issue") or (ref or {}).get("summary")
                         or "A dated specialist plan is required.")
    if (receipt.get("price_date") != str(quote_day) or (number(close) or 0) <= 0
            or receipt.get("price") != close or ref["outlook"]["historical"]):
        raise ValueError("Use the latest qualified close with current statements and matching currency evidence.")
    model = _calculate(ticker, at, receipt)
    if model["reference"] != ref:
        raise ValueError("Specialist inputs do not reproduce the original source check.")
    return model


def replay(model):
    """Recompute all targets and evidence from the saved inputs, without today's files or prices."""
    try:
        rebuilt = _calculate(model["ticker"], date.fromisoformat(model["valuation_date"]), model["inputs"],
                             version=model["version"])
        if digest(rebuilt) == digest(model):
            return rebuilt
    except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError) as exc:
        raise ValueError("Invalid specialist model or input receipt.") from exc
    raise ValueError("Specialist valuation does not reconcile with its recorded inputs.")


def apply(model, method, values, probs):
    method.update(status="ready", specialist_model=model, reference_check=model["reference"],
                  assignment=pricing_route(model["ticker"], method.get("assignment")),
                  financial_end=model["period"], selected=model["selected"], target_basis=model["selected"],
                  fair_value_basis=None, operating_basis=None, earnings_basis=model["earnings_basis"],
                  period_note="A one-year approximation from the dated specialist inputs. " + model["check_basis"])
    values.update(forecast_as_of=None, fair_value=None, modes={}, price_target=None, upside=None,
                  scenarios={k: dict(blended=v["target"], eps_at_horizon=v["forward_eps_proxy"],
                                     check_price=v["check_price"]) for k, v in model["cases"].items()})
    if values["probabilities"].get("source") != "judge":
        values["probabilities"] = {"source": "awaiting reconciled scenario review"}
        return
    if (set(probs) != set(CASES) or any(number(v) is None or not 0 <= v <= 1 for v in probs.values())
            or not math.isclose(sum(probs.values()), 1, abs_tol=1e-9)):
        raise ValueError("Review the three specialist weights.")
    target = sum(probs[k] * model["cases"][k]["target"] for k in CASES)
    values.update(price_target=round(target, 2), upside=round(target / model["price"] - 1, 4))


def packet(method, model, forecast_id=None):
    """Never send the generic industrial forecast in lieu of the reviewed specialist inputs."""
    description = model["reference"]["detail"]
    if model["version"] == ASML_V2[0]:
        description = ("ASML v2. Use the margin_bridge policy for primary prices. It supersedes the old "
                       "margin rationale in the unchanged plan. The EUR sales range intersects full-year "
                       "guidance and nine-month sales plus Q4 guidance. Fixed shares from Q3 net income "
                       "divided by basic EPS. Apply scenario FX once.")
    if model["version"] == ASML_V3[0]:
        description = ("Use the margin_bridge operating cases and common discount and FX. "
                       "They replace the historical margin rationale and per-case discount and FX from "
                       "the source plan. Sales guidance intersects annual and nine-month plus Q4 figures.")
    return dict(specialist_id=digest(model), forecast_id=forecast_id, assignment=method.get("assignment"),
                selected=model["selected"], price=model["price"], price_date=model["price_date"],
                target_date=model["target_date"], earnings_end=method.get("earnings_end"),
                pe_definition="Implied forward P/E uses the scenario target divided by an EPS proxy. " + model["earnings_basis"],
                specialist=dict(assumptions=model["reference"]["outlook"]["assumptions"],
                                evidence=model["evidence"], model=description,
                                challenge=model["challenge"], check_basis=model["check_basis"],
                                instruction="Review the primary prices only for weighting. Never average in the sensitivity."),
                warnings=method.get("warnings") or [], issues=[], cases=model["cases"])
