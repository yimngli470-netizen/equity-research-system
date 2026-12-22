"""Issue the independent NOW receipt before reading any private comparison data."""
from decimal import Decimal as D, localcontext
from pathlib import Path

from . import receipts
from .issuers.now_independent import AS_OF
from .ledger import amount
from .now_analysts import reconstruct
from .now_benchmark import benchmark
from .now_fundamental import calculate
from .study import json_safe

# Pin the two historical benchmarks to the frozen, versioned projection.
_FORECAST = "429741615a4fefbd27a9eb73fc09bc4e430eaf76998f6df5fd3bde83f253410b"


def bridge(author, report, base, quote):
    """Sequential substitution. The order matters. Keep the published residual."""
    v = base["values"]["month_36"]
    year = base["years"][-1]
    central, target = report["base"], report["month_36"]
    terms = central["inputs"]
    if v["as_of"] != central["date"] or v["as_of"] != target["date"]:
        raise ValueError("Different target dates")
    shares, multiple = terms["shares"], terms["multiple"]
    exit_price = quote*(1+report["hurdle"])**3
    steps = [dict(label="Independent remaining DCF", price=v["per_share"], change=D(0))]

    def step(label, price):
        steps.append(dict(label=label, price=price, change=price-steps[-1]["price"]))

    if author == "astra":
        implicit = v["operating_pv"]/year["pre_deal"]
        net = terms["net_cash"]
        step("Replace financial claims and shares", (v["operating_pv"]+net)/shares)
        step("Replace sales", (terms["sales"]*year["pre_margin"]*implicit+net)/shares)
        step("Replace cash margin", (central["cash"]*implicit+net)/shares)
        step("Apply exit multiple", (central["cash"]*multiple+net)/shares)
        required = ((exit_price*shares-net)/multiple)/terms["sales"]
        same_cash = (year["pre_deal"]*multiple+net)/shares
    elif author == "opus":
        implicit = v["equity"]/year["proxy"]
        step("Apply multiple to independent cash per share", year["proxy"]/v["shares"]*multiple)
        same_cash = steps[-1]["price"]
        step("Replace diluted share count", year["proxy"]/shares*multiple)
        step("Replace implied total cash", central["cash"]/shares*multiple)
        required = exit_price/multiple
    else:
        raise ValueError("Unknown assessment")
    if abs(steps[-1]["price"]-central["rebuilt"]) > D(".00001"):
        raise ArithmeticError("Scenario formula and comparison differ")
    step("Published central price including residual", central["published"])
    step("Apply published scenario mix", target["published"])
    if abs(sum(x["change"] for x in steps)-target["published"]+v["per_share"]) > D(".00001"):
        raise ArithmeticError("Unexplained price difference")
    return dict(steps=steps, implicit_multiple=implicit, same_cash=same_cash,
                required_exit=exit_price, required_driver=required,
                central_gap=central["published"]-v["per_share"],
                weighted_gap=target["published"]-v["per_share"],
                discounted_gap=target["present"]-base["values"]["today"]["per_share"])


def compare(result, baseline):
    """Comparison failure cannot withhold or change the independent receipt."""
    if (baseline.get("as_of") != str(AS_OF) or baseline.get("mode") != "reconstructed"
            or result["as_of"] != baseline["as_of"]):
        raise ValueError("Use the December 21, 2026 baseline")
    n = baseline["issuers"]["NOW"]
    if n.get("ticker") != "NOW":
        raise ValueError("Wrong security")
    reports = reconstruct(n.get("reports"))
    q = n["quote"]
    if q["date"] != str(AS_OF) or q["ticker"] != "NOW" or q["currency"] != "USD":
        raise ValueError("Need the matching NOW close")
    quote = amount("quote", q["close"]).quantize(D(".01"))
    if not quote:
        raise ValueError("Missing comparison price")
    f = n["forecast"]
    if not f or f["id"] != 112 or f["content_sha256"] != _FORECAST:
        raise ValueError("Historical comparison requires the frozen House forecast")
    replay = benchmark(f, AS_OF)
    saved = n["house"]
    valuation = saved["valuation"]
    method = valuation["method"]
    if (valuation["as_of"] != str(AS_OF) or valuation["horizon_months"] != 12
            or saved["body"]["forecast_id"] != f["id"] or method["status"] != "ready"
            or method["market_model"]["forecast"] != f["content_sha256"]
            or saved["body"]["targets"][0]["date"] != result["cases"]["base"]["values"]["month_12"]["as_of"]):
        raise ValueError("Mismatched historical House target")
    original = valuation["scenarios"]["base"]
    house = dict(report_id=saved["report_id"], dcf=amount("dcf_today", original["dcf_today"]),
                 dcf_12=amount("dcf", original["dcf"]), target=amount("target", valuation["price_target"]),
                 fair=amount("fair", valuation["fair_value"]), weights=valuation["probabilities"])
    with localcontext() as ctx:
        ctx.prec = 36
        gaps = {k: bridge(k, r, result["cases"]["base"], quote) for k, r in reports.items()}
    matched = result["cases"]["base"]["quarters"][8:12]
    if matched[-1]["end"] != replay["revised"]["year_3"]["period_end"]:
        raise ValueError("Mismatched rolling comparison")
    rolling = dict(sales=sum(q["revenue"] for q in matched), pre_deal=sum(q["pre_deal"] for q in matched),
                   cash=sum(q["fcff"] for q in matched), proxy=sum(q["proxy"] for q in matched))
    return dict(reports=reports, gaps=gaps, house=house, historical=replay, close=quote, rolling=rolling)


def run(directory, baseline_id=None, *, report=False):
    result = calculate()
    key = receipts.seal(directory, "now-independent", json_safe(result))
    ids = dict(independent=key)
    comparison = None
    if baseline_id is not None:
        baseline = receipts.read(directory, baseline_id, kind="baseline")
        comparison = compare(result, baseline)
        ids.update(baseline=baseline_id, comparison=receipts.seal(
            directory, "now-reconciliation",
            json_safe(dict(comparison, independent_id=key, baseline_id=baseline_id))))
    if report:
        from .now_review import write
        ids["review"] = str(write(Path(directory), ids, result, comparison))
    return ids, result, comparison
