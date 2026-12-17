"""Keep sales scale and profitability distinct when a cyclical margin normalizes."""
from .economics import number


def scale_inputs(quarters, terms, profile, historical_margin):
    if len(quarters) != 12:
        raise ValueError("Sales normalization requires twelve forecast quarters")
    annual = [sum(q["revenue"] for q in quarters[i:i+4]) for i in (0, 4, 8)]
    if any((number(v) or 0) <= 0 for v in annual):
        raise ValueError("Nonpositive annual sales in the forecast")
    structural = profile == "structural"
    growth = terms.get("post_forecast_sales_growth") if structural else None
    margin = terms.get("sustainable_net_margin", historical_margin)
    if structural and (number(growth) is None or not -1 < growth <= 1 or "sustainable_net_margin" not in terms):
        raise ValueError("Structural growth needs justified sales growth after year three and a mature net margin.")
    if not 0 < (number(margin) or 0) <= 1:
        raise ValueError("Missing mature net margin")
    return dict(annual_sales=annual, net_margin=margin, post_forecast_sales_growth=growth,
                margin_source="forecast" if "sustainable_net_margin" in terms else "history",
                basis="year_three" if structural else "through_cycle")


def maturity(inputs, years, stable):
    """Compare all sales on the maturity date. No second growth factor on mature profits."""
    annual = inputs["annual_sales"]
    growth = inputs["post_forecast_sales_growth"]
    if growth is not None:
        sales = annual[-1] * (1 + growth) ** (years - 3)
    else:
        sales = sum(v * (1 + stable) ** (years - i) for i, v in enumerate(annual, 1)) / 3
    return {**inputs, "sales": sales, "income": sales * inputs["net_margin"], "year": years}
