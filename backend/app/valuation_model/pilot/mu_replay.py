"""Micron's two historical report formats. Source identity is checked by the caller."""
from decimal import Decimal as D
import re


_NUM = r"([0-9]+(?:\.[0-9]+)?)"


def _terms(source, template):
    hits = list(re.finditer(template.replace("#", _NUM), source))
    if len(hits) != 1:
        raise ValueError("Ambiguous or missing MU pricing terms")
    return tuple(D(x) for x in hits[0].groups())


def _line(markdown, key, units):
    rows = [line.strip("|").split("|")[1:] for line in markdown.splitlines()
            if line.startswith("|") and line.split("|")[1].strip("* ") == key]
    if len(rows) != 1 or len(rows[0]) != 3:
        raise ValueError("Check MU scenario columns")
    result = []
    for field in rows[0]:
        match = re.fullmatch(units.replace("#", _NUM), field.strip("* ").replace(",", ""))
        if not match:
            raise ValueError("Unrecognized MU scenario unit")
        result.append(D(match[1]))
    return result


def _astra(body, rows):
    md = body["report_markdown"]
    rate, growth = _terms(md, r"between a #% required return and #% perpetual")
    rate, growth = rate/100, growth/100
    if not 0 <= growth < rate < 1 or D(str(body["required_return_pct"])) != rate*100:
        raise ValueError("Inconsistent MU perpetual growth or required return")
    start, buybacks, purchase, shares = _terms(
        md, r"approximately # billion diluted shares[^\n]+another \$# billion of repurchases "
            r"at an average \$#[^\n]+leaving # billion diluted shares")
    dividend, = _terms(md, r"\$# billion for dividends")
    net_start, = _terms(md, r"\$# billion of conservatively estimated available net cash")
    if shares <= 0 or purchase <= 0 or abs(start-buybacks/purchase-shares) > D(".005"):
        raise ValueError("Check MU repurchases and diluted share count")
    weights = _line(md, "Probability", "#%")
    sales = _line(md, "Normalized forward sales", r"\$#B")
    flow = _line(md, "Annual operating free cash flow", r"\$#B")
    cumulative = _line(md, "Cumulative 2027–29 operating free cash flow", r"\$#B")
    net = _line(md, "Ending available net cash", r"\$#B")
    targets = _line(md, "December 2029 price", r"\$#")
    names = ("Downturn", "Normalization", "Sustained scarcity")
    if md.splitlines().count("| Model assumption | " + " | ".join(names) + " |") != 1:
        raise ValueError("Check MU table header")
    for i, row in enumerate(rows):
        if (row["name"] != names[i] or row["weight"] != weights[i]/100
                or row["published"] != targets[i] or net_start+cumulative[i]-buybacks-dividend != net[i]):
            raise ValueError("MU table differs from scenario weights, targets or cash roll")
        row.update(rebuilt=(flow[i]/(rate-growth)+net[i])/shares,
                   formula=(f"(${flow[i]}B / ({rate:g} − {growth:g}) + ${net[i]}B) / {shares}B shares"))
    costs, opex, tax, reinvest = _terms(
        md, r"\$# billion of manufacturing costs, \$# billion of operating expenses, "
            r"a #% tax rate and \$# billion of net reinvestment")
    implied = (sales[1]-costs-opex)*(1-tax/100)-reinvest
    if abs(implied-flow[1]) > D(".5"):
        raise ValueError("Check MU normalized cash calculation")
    a, multiple, cash, count = _terms(
        body["outlook_12m"]["driver"], r"\$# billion of forward operating free cash flow at #× "
        r"plus \$# billion of available net cash across # billion shares")
    if count <= 0:
        raise ValueError("Check MU one-year shares")
    return dict(rows=rows, central=1, near=(a*multiple+cash)/count,
                inputs=dict(cash_flow=flow[1]*1000, rate=rate, growth=growth,
                            net=net[1]*1000, shares=shares*1000),
                notes=[
                    "Astra incorporates the Q1 FY27 release. Each forward cash amount is divided by "
                    "the spread between required return and perpetual growth.",
                    f"Central cash equals (${sales[1]}B − ${costs}B − ${opex}B) × (1 − {tax}%) "
                    f"− ${reinvest}B = ${implied}B. Pricing uses the displayed ${flow[1]}B.",
                    f"Ending cash starts at ${net_start}B plus ${cumulative[1]}B generated less "
                    f"${buybacks}B repurchases and ${dividend}B dividends. Buying at ${purchase} "
                    f"cuts shares from {start}B to {shares}B. No additional dilution is assumed.",
                    f"One year uses (${a}B × {multiple} + ${cash}B) / {count}B shares.",
                ])


def _range(row, low, high, a, b, basis):
    if high < low or b < a:
        raise ValueError("Inverted MU valuation range")
    values = f"${low}" if low == high else f"${low}–${high}"
    row.update(rebuilt=None, formula=f"{basis} {values} × {a}–{b} = ${low*a:g}–${high*b:g}",
               low=low*a, high=high*b)


def _opus(body, rows):
    # Opus places the valuation ranges in the structured scenario descriptions.
    ranges = []
    for row in rows[:2]:
        low, high, a, b = _terms(row["name"], r"FY30 EPS ~?\$#[–-]#[^\n]*?~?#[–-]#x")
        _range(row, low, high, a, b, "EPS")
        ranges.append((low, high, a, b))
    low, high, a, b = ranges[1]
    eps1, eps2 = _terms(body["report_markdown"], r"giving ~?\$#[–-]# of EPS")
    if (low, high) != (eps1, eps2):
        raise ValueError("MU narrative and scenario EPS differ")
    ml, mh, book = _terms(rows[2]["name"], r"valued ~?#[–-]#x a ~?\$#/sh book")
    _range(rows[2], book, book, ml, mh, "Book")
    a0, b0 = _terms(rows[3]["name"], r"#[–-]#x a written-down book")
    if b0 < a0:
        raise ValueError("Inverted MU book range")
    rows[3].update(rebuilt=None, formula=f"{a0}–{b0}× written-down book, amount undisclosed")
    for row, label in zip(rows, ("Scarcity", "Normalization", "Downturn", "Severe oversupply"), strict=True):
        row["name"] = label
    multiple, = _terms(body["outlook_12m"]["driver"], r"multiple around #x")
    _, sales2, gm = _terms(body["report_markdown"],
                               r"revenue normalises to ~?\$#[–-]#bn at a ~?#% gross margin")
    shares, reported_x = _terms(body["report_markdown"], r"of EPS on ~?#m shares, capitalised at ~?#x")
    return dict(rows=rows, central=1, near=None,
                inputs=dict(eps_low=low, eps_high=high, multiple_low=a, multiple_high=b),
                notes=[
                    "Opus predates the Q1 FY27 earnings release and uses FY26 actuals and guidance. "
                    "It embeds buybacks in per-share earnings or book value.",
                    f"The prose uses about {reported_x}×. The scenario itself uses {a}–{b}×. At "
                    f"${sales2}B of sales and {gm}% gross margin, ${high} EPS on {shares}M shares "
                    f"leaves ${sales2*gm/100-high*shares/1000:g}B between gross profit and net income. "
                    "Operating costs, taxes and nonoperating income need a separate bridge.",
                    "Products of paired low and high terms show the ranges. The report selects "
                    "scenario prices without an exact point rule. The severe case omits written-down "
                    "book value. Only the published scenario-weighted target can be replicated exactly.",
                    f"The one-year driver supplies about {multiple}× without a specific matching EPS. "
                    "No EPS is inferred from the issued price.",
                ])


def replay(author, body):
    """Present issued prices alongside the identified formula or disclosed interval."""
    if author not in ("astra", "opus"):
        raise ValueError("Unknown MU author")
    distribution = body["scenario_calculation"]
    rows = [dict(name=r["name"], weight=D(str(r["probability_pct"]))/100,
                 published=D(str(r["price_usd"]))) for r in distribution["cases"]]
    if (distribution["basis"] != "weighted" or len(rows) != (3 if author == "astra" else 4)
            or sum(r["weight"] for r in rows) != 1
            or any(r["weight"] < 0 or r["published"] < 0 for r in rows)):
        raise ValueError("Unrecognized MU distribution")
    return _astra(body, rows) if author == "astra" else _opus(body, rows)
