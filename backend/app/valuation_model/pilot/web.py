"""Read-only views of the dated pilot. No quote or analyst data enter the pricing pass."""
from functools import lru_cache
import logging
from pathlib import Path

from . import now_fundamental, portfolio_fundamental, portfolio_comparison, receipts, web_now

logger = logging.getLogger(__name__)
TICKERS = ("NOW", *portfolio_fundamental.TICKERS)


def _period(row):
    return {k: row[k] for k in ("end", "revenue", "ebit", "capex", "fcff")}


def _leg(leg, pv):
    terms = {k: leg["terms"][k] for k in ("rate", "margin", "roic", "growth", "shares")}
    return dict(**terms, name=leg["name"], gap=leg["funding_gap"], first_gap=leg["first_gap"],
                explicit=pv["explicit"], terminal=pv["terminal"], claims=pv["claims"],
                quarters=[_period(r) for r in leg["rows"][:leg["quarter_count"]]],
                annual=[_period(r) for r in leg["annual"]])


def _case(c):
    values = c["values"]
    start = values["today"]
    out = {k: values[k]["price"] for k in ("today", "month_12", "month_36")}
    out.update(legs=[_leg(l, p) for l, p in zip(c["legs"], start["parts"], strict=True)],
               assumptions=[dict(label=k, value=str(v)) for k, v in c["assumptions"].items()],
               checks=[dict(label=k, value=str(v)) for k, v in c["details"].items()])
    if len(c["legs"]) == 2:
        out["package"] = {k: start[k] for k in ("ex_parent", "distributed", "retained_value")}
    return out


def _study(s):
    terms = s["cases"]["base"]["legs"][0]["terms"]
    return dict(cases={k: _case(c) for k, c in s["cases"].items()},
                stresses=[dict(label=k, today=v["today"], month_36=v["month_36"], funded=v["funded"])
                          for k, v in s["stresses"].items()],
                grid=[dict(rate=terms["rate"]+r["rate_shift"], margin=terms["margin"]+r["margin_shift"],
                           price=r["price"]) for r in s["grid"]],
                notes=s["notes"], sources=[dict(label=k, url=url) for k, url in s["sources"].items()
                                           if url.startswith("https://")])


def _report(r):
    out = {k: r[k] for k in ("author", "issued", "target_date", "target", "weighted", "notes")}
    return dict(**out, near_date=r.get("near_date"), near=r["near_published"],
                near_rebuilt=r["near"], near_independent=r.get("near_independent"),
                central=r["rows"][r["central"]]["published"], steps=r["bridge"])


def _archive(s, baseline):
    c = portfolio_comparison.compare(s, baseline)
    h, rev = c["house"], c["reverse"]
    house = {k: h.get(k) for k in ("date", "fair", "target", "target_date", "status")}
    subject = "continuing Flex alone" if s["ticker"] == "FLEX" else s["ticker"]
    reverse = [f'If only the mature operating margin for {subject} changes, matching the closing '
               f'price requires {rev["required"]:.1%} versus {rev["margin"]:.1%} in the base case. '
               'This holds all explicit cash flows and other claims fixed.']
    if rev["required"] > 1:
        reverse.append("The required margin exceeds 100%. Margin alone cannot explain this price.")
    if "implied_odds" in rev:
        reverse.append(f'Between core operations at ${rev["core"]:.2f} and a scaled fleet at '
                       f'${rev["success"]:.2f}, matching the close would take {rev["implied_odds"]:.0%} '
                       'weight on success. Even the scaled fleet falls short.')
    return dict(close=c["close"], house=house, reports=[_report(v) for v in c["reports"].values()],
                reverse=reverse, benchmarks=[])


@lru_cache(maxsize=len(TICKERS))
def _operating(ticker):
    # Cache only the model. Read the optional archive separately, including on retry.
    if ticker == "NOW":
        result = now_fundamental.calculate()
        study = web_now.study(result)
    else:
        result = portfolio_fundamental.calculate(ticker)
        study = _study(result)
    return result, study


def review(ticker: str, path: Path | None):
    if ticker not in TICKERS:
        raise ValueError("Outside the pilot")
    result, study = _operating(ticker)
    archive = None
    status = "unconfigured"
    if path is not None:
        try:
            if path.suffix != ".json":
                raise ValueError("Expected a sealed receipt")
            baseline = receipts.read(path.parent, path.stem, kind="baseline")
            archive = (web_now.archive if ticker == "NOW" else _archive)(result, baseline)
            status = "ready"
        except (OSError, LookupError, TypeError, ValueError, ArithmeticError, AttributeError) as exc:
            # Do not return paths, raw report content or exception details to the browser.
            logger.warning("Pilot archive unavailable for %s (%s)", ticker, type(exc).__name__)
            status = "unavailable"
    return dict(ticker=ticker, as_of=result["as_of"], version=result["version"], **study,
                archive=archive, archive_status=status)
