"""Replay FLEX's archived package calculations after the caller verifies identity.

Inputs come from the analyst's displayed terms. Dollar totals and share counts
are converted to millions. A stated leg in the Opus sum remains an assumption.
"""
from decimal import Context, Decimal as D, localcontext
import re

_NUM = r"(\d+(?:\.\d+)?)"
_SCHEDULE = r"([−-]?)\$" + _NUM + "/" + _NUM + "/" + _NUM + r" billion"


def _unique(text, pattern):
    hits = re.findall(pattern, text)
    if len(hits) != 1:
        raise ValueError("Missing or ambiguous FLEX valuation terms")
    return hits[0]


def _table(text, header):
    lines = text.splitlines()
    if lines.count(header) != 1:
        raise ValueError("Missing or ambiguous FLEX scenario table")
    rows = []
    for line in lines[lines.index(header)+2:]:
        if not line.startswith("|"):
            break
        rows.append([cell.strip().replace("**", "") for cell in line.strip("|").split("|")])
    return rows


def _n(cell, suffix="", prefix=""):
    m = re.fullmatch(re.escape(prefix)+_NUM+re.escape(suffix), cell)
    if not m:
        raise ValueError("Unexpected FLEX scenario units")
    return D(m[1])


def _price(cell):
    return _n(cell, prefix="$")


def _series(text, label):
    sign, first, second, third = _unique(text, label+_SCHEDULE)
    return [(D(first)*(-1 if sign else 1))*1000, D(second)*1000, D(third)*1000]


def _astra(text):
    fields = {}
    for name, low, mid, high in _table(text, "| Assumption | Bear | Base | Bull |"):
        if name in fields:
            raise ValueError("Repeated FLEX assumption")
        fields[name] = (low, mid, high)
    p_debt, fraction, p_shares = map(D, _unique(
        text, r"\$"+_NUM+r" billion opening net debt, [^\n]*?monetizing the "+_NUM+
        r"% stake [^\n]*? across "+_NUM+r" million shares"))
    a_debt, initial, distributed, conversion = map(D, _unique(
        text, r"\$"+_NUM+r" billion opening net debt and [^\n]*?Approximately "+_NUM+
        r" million initial common shares follow from the "+_NUM+r"% distribution. "
        r"I model an additional "+_NUM+r" million shares on preferred conversion"))
    pref = D(_unique(text, r"\$"+_NUM+r" billion of convertible preferred stock"))*1000
    if fraction+distributed != 100 or min(initial, p_shares, conversion, pref) <= 0:
        raise ValueError("Check FLEX ownership and preferred terms")
    p_cash = _series(text, "continuing Flex retains ")
    stake = _series(text, "monetizes its stake against ")
    a_cash = _series(text, "Axiom's cumulative cash retention is ")
    rows = []
    for i, name in enumerate(("Bear", "Base", "Bull")):
        p_sales = _n(fields["Continuing Flex revenue"][i], "B", "$")*1000
        p_margin = _n(fields["Normalized EBIT margin"][i], "%")/100
        p_multiple = _n(fields["EV / EBIT"][i], "x")
        a_sales = _n(fields["Axiom revenue"][i], "B", "$")*1000
        a_margin = _n(fields["Normalized EBITDA margin"][i], "%")/100
        a_multiple = _n(fields["EV / EBITDA"][i], "x")
        parent_ebit, child_ebitda = p_sales*p_margin, a_sales*a_margin
        proceeds = stake[i]*fraction/100
        parent = (parent_ebit*p_multiple-p_debt*1000+p_cash[i]+proceeds)/p_shares
        common_pool = child_ebitda*a_multiple-a_debt*1000+a_cash[i]
        # Model the more valuable claim for preferred holders. The exact
        # conversion price reset and VWAP are unavailable as of the note.
        straight, converted = (common_pool-pref)/initial, common_pool/(initial+conversion)
        child = min(straight, converted)
        claim = (f"converted, {initial+conversion}m shares" if converted < straight
                 else f"deduct ${pref}m, {initial}m shares")
        formula = (f"FLEX (${parent_ebit:,.1f}m EBIT × {p_multiple} − ${p_debt*1000}m "
                   f"+ ${p_cash[i]}m + ${proceeds}m) / {p_shares}m = ${parent:.2f}. "
                   f"AXM ${child_ebitda:,.1f}m EBITDA × {a_multiple} − ${a_debt*1000}m "
                   f"{a_cash[i]:+}m, {claim} → ${child:.2f}")
        values = dict(parent=_price(fields["FLEX share price"][i]), child=_price(fields["AXM share price"][i]),
                      parent_ebit=parent_ebit, child_ebitda=child_ebitda,
                      parent_multiple=p_multiple, child_multiple=a_multiple,
                      parent_sales=p_sales, child_sales=a_sales, parent_debt=p_debt*1000, child_debt=a_debt*1000,
                      parent_cash=p_cash[i], child_cash=a_cash[i], retained_proceeds=proceeds,
                      parent_shares=p_shares, child_shares=initial, extra_shares=conversion, preferred=pref,
                      conversion=converted < straight, parent_rebuilt=parent, child_rebuilt=child)
        rows.append(dict(name=name, weight=_n(fields["Probability"][i], "%")/100, formula=formula,
                         published=_price(fields["Combined value per current share"][i]),
                         rebuilt=parent+child, inputs=values))
    notes = [
        f"Retained stake proceeds equal {fraction}% of scenario Axiom equity in the parent. "
        "The holder also receives one distributed AXM. No further stake value is added.",
        f"Use the analyst’s rounded {initial}m initial AXM shares and {conversion}m conversion shares. "
        f"Compare conversion with deducting ${pref}m preferred principal, applying the lower value "
        "to common. The preferred enterprise-value floor cannot guarantee a common stock value. "
        "Actual dilution depends on subsequent trading prices and reset terms.",
        "Both analyst reports predate the December 15 preferred funding. No separate one-year target is available.",
    ]
    return dict(rows=rows, central=1, near=None, notes=notes, inputs=rows[1]["inputs"])


def _opus(text):
    table = _table(text, "| Scenario | P | Axiom CY29 rev / EBITDA margin / multiple | AXM | FLEX stub | Package |")
    rows = []
    for label, probability, outlook, axm, flex, package in table:
        name = label.split(" — ")[0]
        rev, margin, multiple = outlook.split(" / ")
        sales = _n(rev, "B", "$")*1000
        ebitda = sales*_n(margin, "%")/100
        exit_x = _n(multiple, "x")
        child = _price(axm)
        stub = flex.split(" ", 1)
        parent = _price(stub[0])
        values = dict(parent=parent, child=child, child_sales=sales,
                      child_ebitda=ebitda, child_multiple=exit_x)
        parent_term = f"stated FLEX ${parent}"
        estimate = parent
        if len(stub) == 2:
            pe, eps = map(D, _unique(stub[1], r"^\("+_NUM+r"x \$"+_NUM+r"\)$"))
            estimate = pe*eps
            values.update(parent_multiple=pe, parent_eps=eps)
            parent_term = f"FLEX ${eps} EPS × {pe}"
        formula = (f"{parent_term} + stated AXM ${child}. AXM ${ebitda:,.1f}m EBITDA "
                   f"× {exit_x} = ${ebitda*exit_x:,.1f}m EV only")
        rows.append(dict(name=name, weight=_n(probability, "%")/100, formula=formula,
                         published=_price(package), rebuilt=estimate+child, inputs=values))
    if [r["name"] for r in rows] != ["Bust", "Bear", "Base", "Bull"]:
        raise ValueError("Review Opus case layout")
    discretionary, p, a = map(D, _unique(
        text, r"Decomposition of the \$"+_NUM+r": ~\$"+_NUM+r" for the FLEX stub itself, ~\$"+_NUM+
        r" for the one AXM share received"))
    if p+a != discretionary:
        raise ValueError("Review discretionary FLEX package")
    weighted = sum(row["published"]*row["weight"] for row in rows)
    notes = [
        f"The published packages and probabilities yield ${weighted:.2f}. Opus used a discretionary "
        f"${discretionary} target (${p} parent plus ${a} AXM) after a ${weighted-discretionary:.2f} risk reduction.",
        "Partial replay only. FY30 adjusted EPS times P/E recovers the parent where given. "
        "Bull supplies only a parent price. CY29 AXM EBITDA times the multiple gives enterprise "
        "value. Per-case financing and preferred dilution are missing, so use the stated AXM leg.",
        "The parent already assumes stake monetization and buybacks. Opus predates preferred funding, "
        "flags uncertainty about acquisition debt and provides no separate one-year target.",
    ]
    return dict(rows=rows, central=2, near=None, notes=notes, inputs=rows[2]["inputs"])


def replay(author, body):
    if author not in ("astra", "opus"):
        raise ValueError("Unsupported FLEX analyst")
    with localcontext(Context(prec=36)):
        try:
            output = (_astra if author == "astra" else _opus)(body["report_markdown"])
        except (KeyError, IndexError, TypeError) as exc:
            raise ValueError("Incomplete FLEX assessment") from exc
        weights = [row["weight"] for row in output["rows"]]
        if min(weights) < 0 or sum(weights) != 1:
            raise ValueError("Invalid FLEX scenario weights")
        return output
