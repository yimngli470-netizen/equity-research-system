"""December Amazon analyst formula replay, downstream of report identity checks.

Read displayed inputs only. Published scenario prices and probabilities come
from the archived calculation. They never fill gaps in the operating terms.
"""
from decimal import Decimal as D
import re


def _numbers(text, pattern):
    hits = re.findall(pattern.replace("#", r"(\d+(?:\.\d+)?)"), text, flags=re.MULTILINE)
    if len(hits) != 1:
        raise ValueError("Ambiguous or missing Amazon valuation terms")
    matched = hits[0] if isinstance(hits[0], tuple) else (hits[0],)
    return tuple(D(x) for x in matched)


def _row(source, weight, published, rebuilt, formula):
    if (D(str(source["probability_pct"])) != weight or D(str(source["price_usd"])) != published
            or not 0 <= weight <= 100):
        raise ValueError("Amazon scenario and narrative disagree")
    return dict(name=source["name"], weight=D(str(source["probability_pct"]))/100,
                published=D(str(source["price_usd"])), rebuilt=rebuilt, formula=formula)


def _astra(text, driver, cases):
    shares, = _numbers(text, r"All scenarios use # billion diluted shares")
    op, multiple, assets, debt, count = _numbers(
        driver, r"value \$# billion of operating income at #×, add \$# billion of investments, "
                r"subtract \$# billion of net debt and divide by # billion shares")
    if min(count, shares) <= 0:
        raise ValueError("Invalid Amazon share units")
    near = (op*multiple+assets-debt)/count
    # The table nets investments against financial claims before division.
    matches = re.findall(
        r"^\| [^|\n]+ \| ([\d.]+)% \| \$([\d.]+)B / ([\d.]+)% \| \$([\d.]+)B / ([\d.]+)% "
        r"\| ([\d.]+)× \| ([+-]?)\$([\d.]+)B \| \$([\d.]+) \|$", text, re.MULTILINE)
    rows, inputs = [], []
    for raw, source in zip(matches, cases, strict=True):
        w, cloud, cm, stores, sm, mult = map(D, raw[:6])
        net = D(raw[6]+raw[7])
        aws_profit, other_profit = cloud*cm/100, stores*sm/100
        rebuilt = ((aws_profit+other_profit)*mult+net)/shares
        formula = (f"(({cloud} × {cm}% + {stores} × {sm}%) × {mult} {net:+}) / {shares} "
                   "(USD billions and billion shares)")
        rows.append(_row(source, w, D(raw[8]), rebuilt, formula))
        inputs.append(dict(aws_sales=cloud*1000, aws_ebit=aws_profit*1000,
                           other_sales=stores*1000, other_ebit=other_profit*1000,
                           multiple=mult, net=net*1000, shares=shares*1000))
    return dict(rows=rows, central=1, near=near, inputs=inputs[1], notes=[
        f"One year uses (${op}B × {multiple} + ${assets}B − ${debt}B) / {count}B shares "
        f"for ${near:.2f}. The numerator is enterprise value plus investments less net debt.",
        "Astra chooses the middle scenario for its three-year target. The weighted mean is a separate "
        "diagnostic. Exit multiples capitalize operating profit, leaving subsequent reinvestment implicit.",
    ])


def _opus(text, driver, cases, near_published):
    near_x, near_eps, near_stake = _numbers(
        driver, r"~#x my FY\d+ core EPS of ~\$# \([^()\n]*\) plus ~\$#/share")
    near = near_eps*near_x+near_stake
    income, eps, shares, multiple, stake = _numbers(
        text, r"net income ≈ \$#bn, \*\*core EPS ≈ \$#\*\* on ~#bn shares\. At #x "
              r"\([^()\n]*\) that is ~\$[\d.]+, plus ~\$# of after-tax Anthropic value")
    if shares <= 0:
        raise ValueError("Invalid Amazon share units")
    implied_eps = income/shares
    matches = re.findall(r"^- \*\*(Bull|Base|Digestion|Bust) \(([\d.]+)%, \$([\d.]+)\):\*\* (.*)$",
                         text, re.MULTILINE)
    if [m[0] for m in matches] != ["Bull", "Base", "Digestion", "Bust"]:
        raise ValueError("Missing or reordered Amazon scenarios")
    rows = []
    for (name, weight, price, line), source in zip(matches, cases, strict=True):
        if source["name"].split(" — ")[0] != name:
            raise ValueError("Amazon scenario label mismatch")
        if name == "Base":
            earnings, mult, add = eps, multiple, stake
        else:
            earnings, mult = _numbers(line, r"EPS ~\$# at #x")
            add = _numbers(line, r"\(~\$#/sh after tax\)")[0] if name == "Bull" else None
        formula = f"${earnings} EPS × {mult}"
        if add is None:
            ant, = _numbers(line, r"ANT (?:back to )?~\$#")
            formula += f" = ${earnings*mult:.2f} core. ANT at ${ant} lacks an AMZN per-share adjustment"
            rebuilt = None
        else:
            formula += f" + ${add} after-tax stake"
            rebuilt = earnings*mult+add
        rows.append(_row(source, D(weight), D(price), rebuilt, formula))
    return dict(rows=rows, central=1, near=near,
                inputs=dict(eps=eps, multiple=multiple, stake=stake, net_income=income*1000,
                            shares=shares*1000), notes=[
        f"One year gives ${near_eps} × {near_x} + ${near_stake} = ${near:.2f} versus the published "
        f"${near_published:.2f}. The displayed inputs leave a ${abs(near-near_published):.2f} difference.",
        f"Core income of ${income}B divided by {shares}B shares implies ${implied_eps:.2f} EPS "
        f"versus the cited ${eps}. Using that income at {multiple}× plus ${stake} gives "
        f"${implied_eps*multiple+stake:.2f} per share. The main reconstruction preserves the stated EPS.",
        "The two lower cases give Anthropic quotes without a scenario-specific reconciliation of "
        "ownership caps, tax and diluted Amazon shares. Only their core components can be recovered. "
        "The published weighted result still uses all original scenario prices.",
    ])


def replay(author, body):
    """Require the two reviewed report layouts. Money and shares in inputs use millions."""
    calculation = body["scenario_calculation"]
    cases = calculation["cases"]
    expected = {"astra": ("discretionary", 3), "opus": ("weighted", 4)}
    if expected.get(author) != (calculation["basis"], len(cases)):
        raise ValueError("Unrecognized Amazon valuation basis")
    near = body["outlook_12m"]
    args = body["report_markdown"], near["driver"], cases
    result = (_astra(*args) if author == "astra"
              else _opus(*args, D(str(near["target_usd"]))))
    if sum(r["weight"] for r in result["rows"]) != 1:
        raise ValueError("Invalid Amazon scenario probabilities")
    return result
