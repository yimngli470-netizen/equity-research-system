"""Replay the two December 2026 NOW assessments from their sealed private texts.

These are version-specific extractors. Missing or changed reports need fresh
review. No assumptions, overrides or output values flow into the forecast.
All amounts are USD, USD per current listed share, or whole shares. Rates
and probabilities are fractions. Keep full precision through aggregation.
"""
from decimal import Context, Decimal as D, localcontext
import re

from app.accountability.contracts import digest
from app.assessments.scenario_math import calculate

from .ledger import amount

# Entire receipt rows including IDs, narrative, structured inputs and targets.
# Keep private reports out of Git and reject revisions before interpretation.
_REPORTS = {
    "opus": "77abde423b7bec696d5cddac257cb8621a4dbc1aa1ee918d4e3d81675f61763e",
    "astra": "447a7c34e94f116ef9ece17238f5965c2accf968473251f96476ba9317343e00",
}
_BN = D(1_000_000_000)
_ASTRA_FORMULA = "(sales × margin × multiple + net_cash) / shares"
_OPUS_FORMULA = "cash_per_share × multiple"


def _numbers(text, pattern):
    """Require exactly one occurrence of an identified set of numeric fields."""
    hits = list(re.finditer(pattern, text))
    if len(hits) != 1:
        raise ValueError("Missing or ambiguous terms in the saved assessment")
    return [amount("reported term", n) for n in hits[0].groups()]


def _cell(text, prefix="", suffix=""):
    match = re.fullmatch(re.escape(prefix) + r"(\d+(?:\.\d+)?)" + re.escape(suffix), text)
    if not match:
        raise ValueError("Unexpected amount or unit in the saved scenario table")
    return D(match[1])


def _table(markdown, header):
    # Read only the identified valuation table, never the historical financials.
    lines = markdown.splitlines()
    start = lines.index(header) + 2
    rows = []
    for line in lines[start:]:
        if not line.startswith("|"):
            break
        rows.append([s.strip() for s in line.strip("|").split("|")])
    return rows


def _price(date, published, rebuilt, discount, **details):
    """Hurdle equivalents exclude interim dividends. Only the analyst prices are published."""
    return dict(date=date, published=published, rebuilt=rebuilt, residual=published-rebuilt,
                present=published/discount, rebuilt_present=rebuilt/discount, **details)


def _astra(sales_bn, margin_pct, multiple, net_cash_bn, shares):
    inputs = dict(sales=sales_bn*_BN, margin=margin_pct/100, multiple=multiple,
                  net_cash=net_cash_bn*_BN, shares=shares)
    cash = inputs["sales"]*inputs["margin"]
    return dict(inputs=inputs, formula=_ASTRA_FORMULA, cash=cash,
                rebuilt=(cash*multiple+inputs["net_cash"])/shares)


def _astra_terms(markdown, driver, hurdle):
    sales, margin, multiple, net, shares = _numbers(
        driver, r"\$([\d.]+) billion of revenue, a ([\d.]+)% cash margin after stock compensation, "
                r"a ([\d.]+)× multiple and \$([\d.]+) billion of net cash across ([\d.]+) billion shares")
    near = _astra(sales, margin, multiple, net, shares*_BN)
    shares_bn, = _numbers(markdown, r"divide by ([\d.]+) billion diluted shares")
    *growth, terminal = _numbers(
        markdown, r"seven more years of approximately ([\d.]+)%, ([\d.]+)% or ([\d.]+)% cash growth "
                  r"followed by ([\d.]+)% perpetual nominal growth")
    terminal /= 100
    if terminal >= hurdle:
        raise ValueError("Invalid Astra perpetual growth")
    rows = _table(markdown, "| Outcome | Probability | FY2029 revenue | Economic cash margin "
                            "| Exit multiple | Net cash | USD/share |")
    cases = []
    for cells, g in zip(rows, growth, strict=True):
        name, probability, revenue, pct, exit_x, net_cash, price = cells
        case = _astra(_cell(revenue, "$", "bn"), _cell(pct, suffix="%"), _cell(exit_x, suffix="×"),
                      _cell(net_cash, "$", "bn"), shares_bn*_BN)
        # Separate check on the analyst's rounded multiple, with annual year-end cash.
        g /= 100
        factor = (1+g)/(1+hurdle)
        dcf = sum(factor**i for i in range(1, 8)) + factor**7*(1+terminal)/(hurdle-terminal)
        case["inputs"].update(growth=g, years=7, perpetual_growth=terminal)
        cases.append(dict(case, name=name, published=_cell(price, "$"),
                          probability=_cell(probability, suffix="%")/100, dcf_multiple=dcf))
    return near, cases, [
        "Normalized cash excludes net financing income and charges stock compensation.",
        "The forecast net cash includes estimated purchases and financing. No annual acquisition "
        "or funding schedule is given. The multiple check uses year-end cash.",
    ]


def _opus_terms(markdown, driver):
    multiple, eps = _numbers(driver, r"~([\d.]+)x multiple on a rolled-forward FY2028 EPS near \$([\d.]+)")
    near = dict(inputs=dict(eps=eps, multiple=multiple), formula="FY2028 EPS × multiple", rebuilt=eps*multiple)
    shares_bn, = _numbers(markdown, r"share count roughly flat at ~([\d.]+)bn")
    rows = _table(markdown, "| Case | 2029 subscription rev | FCF margin | After-SBC FCF/sh "
                            "| Exit multiple | Price |")
    cases = []
    for label, revenue, pct, cash, exit_x, price in rows:
        subscriptions = _cell(revenue.split()[0], "~$", "bn")
        inputs = dict(subscriptions=subscriptions*_BN, fcf_margin=_cell(pct, suffix="%")/100,
                      cash_per_share=_cell(cash, "~$"), multiple=_cell(exit_x, suffix="x"), shares=shares_bn*_BN)
        # Opus directly values equity. Never add net cash or treat subscription
        # sales as the undisclosed denominator for the total business's FCF margin.
        cases.append(dict(name=label.split(" — ")[0], published=_cell(price, "**$", "**"),
                          rebuilt=inputs["cash_per_share"]*inputs["multiple"], inputs=inputs,
                          formula=_OPUS_FORMULA, cash=inputs["cash_per_share"]*inputs["shares"]))
    return near, cases, [
        "The 12-month FY2028 EPS and multiple are approximate.",
        "The 36-month after-stock-pay cash per share is supplied. Total cash is inferred "
        "using approximate shares. Subscription revenue and the pre-stock-pay FCF margin "
        "cannot recover it without total sales, adjustments, stock pay and financing.",
        "No complete schedule supports acquisition cash or the buybacks needed for flat shares.",
    ]


def _replay(author, report):
    body = report["body"]
    view, distribution = body["outlook_12m"], body["scenario_calculation"]
    target, = body["targets"]
    if (report["author"] != author or report["as_of"] != "2026-12-21"
            or view["date"] != "2027-12-21" or target["date"] != "2029-12-21"
            or distribution["basis"] != "weighted" or distribution["status"] != "calculated"):
        raise ValueError("Unmatched NOW assessment or target horizon")
    # Reuse the live scenario contract and independently rebuild the underlying prices.
    checked, _ = calculate(dict(basis="weighted", cases=distribution["cases"]), None)
    if checked is None or checked != target["usd"] or checked != distribution["weighted_usd"]:
        raise ValueError("Invalid scenario weights or issued price")
    hurdle = amount("hurdle", body["required_return_pct"])/100
    markdown, driver = body["report_markdown"], view["driver"]
    if author == "astra":
        near, terms, limits = _astra_terms(markdown, driver, hurdle)
    else:
        near, terms, limits = _opus_terms(markdown, driver)
    cases = []
    factor = (1+hurdle)**3
    for term, saved in zip(terms, distribution["cases"], strict=True):
        probability = amount("probability", saved["probability_pct"])/100
        if (term["name"] != saved["name"].split(" — ")[0]
                or term["published"] != amount("price", saved["price_usd"])
                or term.get("probability", probability) != probability):
            raise ValueError("Scenario terms disagree with the saved analyst table")
        term["probability"] = probability
        cases.append(_price(target["date"], discount=factor, **term))
    weighted = sum(c["published"]*c["probability"] for c in cases)
    rebuilt = sum(c["rebuilt"]*c["probability"] for c in cases)
    if weighted != amount("weighted target", target["usd"]):
        raise ValueError("Published prices do not reproduce the issued target")
    base, = [c for c in cases if c["name"] == ("Base" if author == "opus" else "Durable expansion")]
    return dict(report_id=report["report_id"], model=report["model"], as_of=report["as_of"],
                source_sha256=_REPORTS[author], quote_date=body["quote_date"],
                quote_usd=amount("quote", body["quote_usd"]), hurdle=hurdle,
                month_12=_price(view["date"], amount("one-year target", view["target_usd"]),
                                discount=1+hurdle, stance=view["stance"], **near),
                month_36=_price(target["date"], weighted, rebuilt, factor, stance=report["verdict"],
                                formula="sum(probability × scenario price)"),
                cases=cases, base=base, limitations=limits)


def reconstruct(reports):
    """Use the reports dictionary under the NOW issuer in the sealed baseline.

    Pass the returned decimals through study.json_safe when sealing the comparison.
    Residuals are published less rebuilt. Never fit missing terms to close them.
    """
    with localcontext(Context(prec=36)):
        for author, expected in _REPORTS.items():
            if not isinstance(reports, dict) or digest(reports.get(author)) != expected:
                raise ValueError(f"Missing or changed frozen NOW {author} report")
        return {author: _replay(author, reports[author]) for author in _REPORTS}
