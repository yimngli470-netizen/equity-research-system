"""Join seven reviewed reports only after the four standalone price paths are sealed."""
from decimal import Decimal as D, localcontext, Context
from importlib import import_module

from app.accountability.contracts import digest
from .extension import day, number
from .portfolio_fundamental import AS_OF, price
from .value import _discount

PINNED = {
    "AMZN": {"astra": "a14ae6a03cf9a5a0b3b33b4c885e3e442092e380a87710107b51e48ea9c46477",
             "opus": "1a4f55805f5d31efeeaae5508d4483c501adaed8674947a181ecfb94c76ea834"},
    "MU": {"astra": "811970f44a3cade6edc07a28aac19981d26280d735795e6595ec9e7f84b1631e",
           "opus": "a2e026879938c37d25be9ccdad73b2eccff640b468c18280f1798d27936accab"},
    "TSLA": {"astra": "02bd493c9a6b393c0034c72ad29e0b549dfc36c89ccccab84da957deccb66f9d"},
    "FLEX": {"astra": "74fe76a3bf17b78d683b2d28a454338d92b61333eea5f083d814050354155dfa",
             "opus": "71c43d88e74f7e7a0b40d90fae750a5048133cdac02dfe7cdaedead037a33849"},
}


def _bridge(ticker, author, result, archive, when):
    """One possible sequence, dollar deltas depend on ordering and on definitions."""
    base = result["cases"]["base"]
    now = price(base, when)
    dcf = now["parts"][0]
    year = base["legs"][0]["reference"]
    terms = base["legs"][0]["terms"]
    inputs = archive["inputs"]
    central = archive["rows"][archive["central"]]
    trail = []

    def add(label, p):
        change = p-trail[-1]["price"] if trail else D(0)
        trail.append(dict(label=label, price=p, change=change))

    add("Independent cash flows at analyst date", now["price"])
    if ticker == "AMZN" and author == "astra":
        count, net = inputs["shares"], inputs["net"]
        m = dcf["operating"]/year["ebit"]
        add("Change investments, net debt and shares", (dcf["operating"]+net)/count)
        aws = year["metrics"]["AWS EBIT $m"]
        add("Change AWS profit", ((year["ebit"]-aws+inputs["aws_ebit"])*m+net)/count)
        op = inputs["aws_ebit"]+inputs["other_ebit"]
        add("Change other profit", (op*m+net)/count)
        add(f"Change implicit {m:.1f}× to stated EV / EBIT", (op*inputs["multiple"]+net)/count)
    elif ticker == "AMZN":
        eps = (year["ebit"]-year["tax"]-terms["annual_service"])/terms["shares"]
        add("Use P/E on core earnings proxy plus analyst stake", eps*inputs["multiple"]+inputs["stake"])
        add("Use stated core EPS", inputs["eps"]*inputs["multiple"]+inputs["stake"])
        archive["notes"].append(f"Independent proxy EPS of ${eps:.2f} subtracts modeled after-tax service "
                                "from after-tax operating earnings and excludes investment marks. "
                                "The multiple step changes the accounting basis as well as duration.")
    elif ticker == "MU" and author == "astra":
        count, net = inputs["shares"], inputs["net"]
        add("Adopt available net cash and projected shares", (dcf["operating"]+net)/count)
        spread = inputs["rate"]-inputs["growth"]
        forward = next(y for y in base["legs"][0]["annual"] if day(y["end"]).year == 2030)
        add("Capitalize next fiscal window as a perpetuity", (forward["fcff"]/spread+net)/count)
        add("Use analyst normalized annual cash", (inputs["cash_flow"]/spread+net)/count)
        archive["notes"].append(
            f'The independent rolling year ending {forward["end"]} produces ${forward["fcff"]/1000:.1f}B '
            'after reinvestment. Using the prior year would capitalize a different point in the cycle.')
    elif ticker == "MU":
        forward = next(y for y in base["legs"][0]["annual"] if day(y["end"]).year == 2030)
        eps = (forward["ebit"]-forward["tax"]-terms["debt"]*D(".045")*(1-terms["tax"]))/terms["shares"]
        archive["notes"].append(
            f'An independent forward earnings proxy is ${eps:.2f} for the year ending {forward["end"]}, '
            'after estimated interest of 4.5% net of tax, excluding cash interest income and dividends. '
            'Different dates, earnings definitions and buyback assumptions prevent a precise EPS attribution.')
    elif ticker == "FLEX":
        add("Change ex-parent including retained value", inputs["parent"]+now["distributed"])
        add("Change distributed AXM share", inputs["parent"]+inputs["child"])
    elif ticker == "TSLA":
        proxy = year["ebit"]-year["tax"]-terms["annual_service"]
        add("Apply Tesla analyst P/E to independent earnings proxy", proxy*inputs["multiple"]/terms["shares"])
        add("Adopt analyst share count", proxy*inputs["multiple"]/inputs["shares"])
        add("Adopt analyst core and new business profit",
            (inputs["core"]+inputs["optional"])*inputs["multiple"]/inputs["shares"])
    if central["rebuilt"] is not None and abs(trail[-1]["price"]-central["rebuilt"]) > D(".0001"):
        add("Formula using displayed inputs", central["rebuilt"])
    add("Published central case", central["published"])
    add("Probability mix of displayed prices", archive["weighted"])
    if ticker == "TSLA":
        add("Archived transaction branch included", inputs["combined"])
    add("Issued target with rounding or judgment", archive["target"])
    if abs(sum(x["change"] for x in trail)+now["price"]-archive["target"]) > D(".0001"):
        raise ArithmeticError("Unexplained price gap")
    return trail


def _author(result, author, report):
    t = result["ticker"]
    if digest(report) != PINNED[t][author]:
        raise ValueError(f"Missing or changed frozen {t} {author} assessment")
    body = report["body"]
    target, = body["targets"]
    when, issued = day(target["date"]), number(target["usd"])
    if not day(report["as_of"]) <= AS_OF < when:
        raise ValueError("Wrong report vintage")
    result_case = result["cases"]["base"]
    a = import_module(f".{t.lower()}_replay", __package__).replay(author, body)
    rows = a["rows"]
    if (sum(r["weight"] for r in rows) != 1 or any(r["weight"] < 0 or r["published"] < 0 for r in rows)
            or not 0 <= a["central"] < len(rows)):
        raise ValueError("Invalid analyst cases")
    weighted = sum(r["weight"]*r["published"] for r in rows)
    rebuilt = (sum(r["weight"]*r["rebuilt"] for r in rows)
               if all(r["rebuilt"] is not None for r in rows) else None)
    distribution = body.get("scenario_calculation")
    if distribution and abs(weighted-number(distribution["weighted_usd"])) > D(".005"):
        raise ValueError("Reported probability mix differs")
    if distribution and distribution["basis"] == "weighted" and abs(weighted-issued) > D(".005"):
        raise ValueError("Issued target disagrees with elected mix")
    near = body.get("outlook_12m")
    required = body.get("required_return_pct")
    rate = number(required)/100 if required is not None else None
    a.update(author=author, model=report["model"], report_id=report["report_id"],
             source_sha256=PINNED[t][author], issued=report["as_of"], target_date=str(when),
             quote_date=body.get("quote_date"), quote=body.get("quote_usd"),
             target=issued, weighted=weighted, rebuilt_mix=rebuilt, hurdle=rate,
             purchase_threshold=issued*_discount(AS_OF, when, rate) if rate is not None else None,
             independent=price(result_case, when)["price"], near_published=None)
    if near:
        a.update(near_date=near["date"], near_published=number(near["target_usd"]),
                 near_independent=price(result_case, near["date"])["price"])
    a["bridge"] = _bridge(t, author, result, a, when)
    return a


def _reverse(result, quote):
    """Solve a terminal-margin-only stress with the explicit forecast frozen."""
    b = result["cases"]["base"]
    current = b["values"]["today"]
    part = current["parts"][0]
    m = b["legs"][0]["terms"]["margin"]
    delta = (quote-current["price"])*part["shares"]*m/part["terminal"]
    check = current["price"]+delta*part["terminal"]/m/part["shares"]
    if abs(check-quote) > D(".0001"):
        raise ArithmeticError("Reverse margin failed")
    extra = {}
    if result["ticker"] == "TSLA":
        core = result["stresses"]["Core only, retain development"]["today"]
        success = result["stresses"]["Scaled network on base core"]["today"]
        extra.update(core=core, success=success, implied_odds=(quote-core)/(success-core))
    return dict(margin=m, required=m+delta, **extra)


def compare(result, baseline):
    with localcontext(Context(prec=36)):
        t = result["ticker"]
        n = baseline["issuers"][t]
        q = n["quote"]
        if (baseline.get("mode") != "reconstructed" or baseline["as_of"] != result["as_of"]
                or result["as_of"] != str(AS_OF) or q["date"] != str(AS_OF) or q["ticker"] != t
                or n["ticker"] != t or q["currency"] != "USD"):
            raise ValueError("Require matching December 21, 2026 USD observation")
        close = number(q["close"]).quantize(D(".01"))
        if close <= 0:
            raise ValueError("Invalid price")
        reports = {a: _author(result, a, n["reports"].get(a)) for a in PINNED[t]}
        if set(n["reports"]) != set(reports):
            raise ValueError("Unreviewed assessment in baseline")
        h = n.get("house") or {}
        house = dict(status=(h.get("body") or {}).get("status", "absent"))
        if (h.get("body") or {}).get("targets"):
            hv = h["valuation"]
            if hv["horizon_months"] != 12 or hv["as_of"] != h["as_of"]:
                raise ValueError("House horizon mismatch")
            target, = h["body"]["targets"]
            house.update(status="published", date=h["as_of"], fair=number(hv["fair_value"]),
                         target=number(target["usd"]), target_date=target["date"])
        return dict(ticker=t, close=close, house=house, reports=reports, reverse=_reverse(result, close))
