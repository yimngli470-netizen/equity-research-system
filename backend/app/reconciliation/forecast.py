"""Rebuild the arithmetic from the archived driver base and approved paths."""
from datetime import date
from app.forecast.model import HORIZON, ScenarioPath, _add_months
from app.fiscal_periods import long_fourths
from .audit import CASES, iso, numeric
from app.forecast.near_term import VERSION as BRIDGE_VERSION, quarter_bridge
from .guidance import compare_guidance


def anchors(audit, history, statements, cutoff, supplement=None):
    recent = history[-4:]
    if len(recent) < 4:
        audit.add("gap", "anchors_missing", "Four filed quarters are required to replay year-over-year growth.")
        return
    rows = {str(r["period_end_date"]): r for r in statements}
    if supplement:
        end = iso(supplement.get("period"))
        released, filed = iso(supplement.get("released")), iso(supplement.get("filed"))
        if (not end or not released or not filed or str(recent[-1]["end"]) != str(end)
                or not end <= released <= cutoff or not end <= filed <= cutoff):
            audit.add("block", "dilution_date", "Quarterly diluted share evidence has a different date.")
        quantities = ("original_shares", "diluted", "shares", "eps", "revenue", "net_income")
        if any(not numeric(supplement.get(k)) or supplement[k] <= 0 for k in quantities):
            audit.add("block", "dilution_source", "Missing or invalid amounts in the issuer supplement.")
        elif end and str(end) in rows:
            r = rows[str(end)]
            shares = supplement["diluted"]
            audit.compare("dilution_source", "Original shares", supplement["original_shares"],
                          r.get("shares_outstanding"), 1.)
            audit.compare("dilution_source", "Share floor", supplement["shares"],
                          max(supplement["original_shares"], shares), 1.)
            for field in ("revenue", "net_income"):
                audit.compare("dilution_source", field, r.get(field), supplement[field], 1.)
            audit.compare("dilution_source", "Diluted EPS", supplement["eps"] * shares,
                          supplement["net_income"], .005 * shares + .5e6 * (1 + supplement["eps"]))
            audit.compare("dilution_source", "Projection shares", recent[-1]["shares"],
                          max(supplement["original_shares"], shares), 1.)
            audit.compare("dilution_source", "Quarter EPS", recent[-1]["eps"], supplement["eps"], .0001)
            audit.measures["filed_quarter"] = supplement
            rows[str(end)] = dict(r, shares_outstanding=supplement["shares"])
    allowed = long_fourths([(q.get("period"), iso(q.get("end"))) for q in recent])
    last = None
    for driver in recent:
        end = iso(driver.get("end"))
        if not end or end > cutoff or (last and not 75 <= (end - last).days <= 105 and end not in allowed):
            audit.add("block", "anchor_period", f"Check the quarterly revenue anchors ending {end} against {cutoff}.")
        last = end
        if not numeric(driver.get("revenue")):
            audit.add("block", "anchor_missing", f"Missing revenue anchor for {end}.")
        # The house can legitimately refresh data after the starting packet.
        if str(end) in rows:
            row = rows[str(end)]
            for field, key, tol in (("revenue", "revenue", 1), ("eps", "eps", .005),
                                    ("shares", "shares_outstanding", 1)):
                if row.get(key) is not None and driver.get(field) is not None:
                    audit.compare("different_inputs", f"{end} starting versus forecast {field}",
                                  row[key], driver[field], tol, "review")
    if last:
        audit.measures["driver_end"] = str(last)
        if rows and str(last) < max(rows):
            audit.add("review", "stale_anchors", f"The forecast starts after {last} but statements cover {max(rows)}.")


def _case(audit, name, case, raw, inputs, initial_shares, guidance):
    drivers = inputs["drivers"][-4:]
    end = date.fromisoformat(drivers[-1]["end"])
    rev = [q["revenue"] for q in drivers]
    path = ScenarioPath.from_llm(raw, inputs["medians"], actual_revenue=rev,
                                 recent_growth=[q.get("revenue_yoy") for q in drivers])
    next_factor = path.net_factor
    if (inputs.get("fingerprint") or {}).get("quarter_policy") == BRIDGE_VERSION:
        bridge = quarter_bridge(name, path, raw, rev[0], initial_shares, guidance)
        if case.get("quarter_bridge") != bridge:
            audit.add("block", "quarter_bridge", f"{name} first-quarter earnings bridge differs from its inputs.")
        next_factor = bridge["factor"]
        if name == "base":
            audit.measures["quarter_bridge"] = bridge
        if bridge["unresolved"]:
            audit.add("review", "guidance_unresolved", "Unexplained divergence from issuer guidance for "
                      + ", ".join(bridge["unresolved"]) + ".")
    rows = case["quarters"]
    if len(rows) != HORIZON:
        audit.add("block", "projection_length", f"{name} needs {HORIZON} quarterly projections.")
        return
    for key in ("share_change_qoq", "net_factor"):
        audit.compare("assumption", f"{name} {key}", case.get(key), getattr(path, key), 1e-9)
    for i, row in enumerate(rows):
        key = f"{name} Q{i+1}"
        if row.get("q") != i+1 or iso(row.get("end_approx")) != _add_months(end, 3*(i+1)):
            audit.add("block", "projection_period", f"{key} has the wrong sequence or fiscal date.")
        growth, margin = path.revenue_yoy[i], path.operating_margin[i]
        sales = rev[i] * (1 + growth)
        rev.append(sales)
        operating = sales * margin
        net = operating * (next_factor if i == 0 else path.net_factor)
        shares = initial_shares * (1 + path.share_change_qoq) ** (i+1)
        for field, value, places in (
            ("revenue_yoy", growth, 4), ("operating_margin", margin, 4),
            ("revenue", sales, 0), ("operating_income", operating, 0),
            ("net_income", net, 0), ("shares", shares, 0), ("eps", net / shares, 3)
        ):
            audit.compare("projection_math", f"{key} {field}", row.get(field), round(value, places), 1e-7)
        amount = raw.get("revenue_usd_path") or []
        if i < len(amount) and numeric(amount[i]):
            audit.compare("growth_amount", f"{key} analyst USD amount versus growth path",
                          amount[i], round(sales), max(1, abs(sales) * .015), "review")
    for offset, period in ((0, "ntm"), (4, "next_year")):
        for measure in ("eps", "revenue"):
            field = f"{period}_{measure}"
            total = round(sum(q[measure] for q in rows[offset:offset+4]), 3)
            audit.compare("aggregate", f"{name} {field}", case.get(field), total, .0001)


def compiled(audit, forecast, inputs, statements=()):
    if not inputs or not inputs.get("drivers"):
        audit.add("gap", "drivers", "Original driver inputs unavailable. Cannot replay the forecast.")
        return
    history = inputs["drivers"]
    anchors(audit, history, statements, forecast.as_of, (inputs.get("fingerprint") or {}).get("filed_quarter"))
    shares = next((q["shares"] for q in reversed(history) if q.get("shares")), None)
    if not numeric(shares) or shares <= 0:
        audit.add("block", "share_count", "The forecast needs a positive initial share count.")
        return
    try:
        for name in CASES:
            _case(audit, name, forecast.projections[name], forecast.assumptions["scenarios"][name],
                  inputs, shares, forecast.assumptions.get("quarter_guidance") or {})
        base = forecast.projections["base"]
        first = base["quarters"][0]
        for key, expected in (("base_next_q_eps", first["eps"]), ("base_ntm_eps", base["ntm_eps"]),
                              ("base_ntm_revenue", base["ntm_revenue"])):
            audit.compare("headline", key, getattr(forecast, key), expected, .0001)
        audit.measures["projection_rows"] = HORIZON * len(CASES)
        audit.measures["next_quarter"] = {k: first[k] for k in (
            "end_approx", "revenue", "operating_income", "net_income", "shares", "eps")}
        compare_guidance(audit, history[-1]["period"], forecast.assumptions.get("guidance_review") or [], first)
    except (ValueError, KeyError, TypeError, IndexError, ArithmeticError, AttributeError) as exc:
        audit.add("block", "invalid_projection", f"Cannot reproduce the forecast from its saved inputs ({exc}).")
