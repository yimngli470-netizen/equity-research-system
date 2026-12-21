"""Reconstruct the NVIDIA sensitivity from funded shares and filed cash before publication."""
from app.forecast.model import _add_months
from app.valuation_model.economics import window_total
from app.valuation_model.nvidia import VERSION


def check(audit, rows, value, at):
    method = value["method"]
    cases = value["scenarios"]
    try:
        evidence = method["operating_check"]
        packet = method["scenario_packet"]
        if (evidence != packet["operating_check"] or evidence["version"] != VERSION
                or evidence["normalized_tax"] != .17 or len(rows) < 8
                or method["assignment"]["check_policy"] != VERSION
                or method["selected"] != method["assignment"]["primary"]):
            raise ValueError("changed model, check or cash history")
        cash = sum(r["free_cash_flow"] for r in rows[:8])
        recurring = .83 * sum(r["operating_income"] for r in rows[:8])
        audit.compare("operating_cash", "Eight-quarter free cash flow", method["cash_conversion"]["free_cash_flow"], cash, .01)
        audit.compare("operating_cash", "After-tax operating earnings", method["cash_conversion"]["income"], recurring, .01)
        due = _add_months(at, 12)

        def per_share(k, start):
            items = [dict(end_approx=q["end_approx"], operating=q["operating_income"] / q["shares"])
                     for q in cases[k]["funded_quarters"]]
            return .83 * window_total(items, start, _add_months(start, 12), "operating")

        first = per_share("base", at)
        pe = value["price_at"] / first
        audit.compare("operating_pe", "Opening price", evidence["price"], value["price_at"], 1e-7)
        audit.compare("operating_pe", "Base next year", evidence["first_eps"], first, 1e-7)
        audit.compare("operating_pe", "Opening P/E", evidence["pe"], pe, 1e-7)
        for name, case in cases.items():
            following = per_share(name, due)
            if case["w_dcf"] != 1 or case["blended"] != case["dcf"]["price_at_horizon"]:
                raise ValueError("only DCF may set the case price")
            audit.compare("operating_cash", name, case["dcf"]["fcf_conversion"], cash / recurring, 1e-8)
            audit.compare("operating_pe", name+" P/E", case["multiple_pe"], pe, 1e-7)
            audit.compare("operating_pe", name+" earnings", case["multiple_eps"], following, 1e-7)
            audit.compare("operating_pe", name+" reviewed earnings", evidence["second_eps"][name], following, 1e-7)
            audit.compare("operating_pe", name+" price", case["multiple_value"], pe*following, .00501)
        audit.measures["operating_pe"] = pe
    except (KeyError, ValueError, ArithmeticError, TypeError, AttributeError) as exc:
        audit.add("block", "operating_pe", f"Cannot verify NVIDIA's forward operating P/E ({exc}).")
