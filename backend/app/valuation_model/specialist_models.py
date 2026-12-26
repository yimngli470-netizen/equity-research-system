"""Dated, unweighted sensitivities. A separate checked review is required to price a target."""
from __future__ import annotations

from datetime import date
import hashlib
import math
import re
from statistics import median
from typing import Annotated, Literal

from pydantic import Field, HttpUrl, PositiveFloat

from app.forecast.model import _add_months
from .specialist import Input

CASES = ("bear", "base", "bull")
Rate = Annotated[float, Field(gt=0, le=.5)]
Shock = Annotated[float, Field(gt=-1, le=2)]
Fraction = Annotated[float, Field(ge=0, le=1)]


class Plan(Input):
    ticker: str
    captured: date
    period: date
    review_by: date
    rationale: str = Field(min_length=40)


class Credit(Input):
    profit_growth: Shock
    extra_loss_rate: Fraction
    rwa_growth: Fraction
    mature_roe: Rate
    discount: Rate


class BankPlan(Plan):
    kind: Literal["bank"]
    source: HttpUrl
    loans_avg: PositiveFloat
    provision: PositiveFloat
    cet1: PositiveFloat
    rwa: PositiveFloat
    minimum: Rate
    buffer: Rate
    growth: Rate
    scenarios: dict[str, Credit]


def bank_cases(plan, result, doc, rows, *, receipt=None):
    """Project common book per share. Reproduce the price independently with dividends."""
    if (len(rows) != 4 or rows[0].period_end_date != plan.period
            or not plan.period <= doc.date <= plan.captured or doc.source_url != str(plan.source)
            or any(not 75 <= (a.period_end_date - b.period_end_date).days <= 100
                   for a, b in zip(rows, rows[1:]))
            or any(r.net_income is None or not r.period_end_date <= r.filed_date <= plan.captured for r in rows)):
        raise ValueError("Match four consecutive filed GAAP periods and the capital table.")
    # Check the consolidated table labels as well as the figures. Unit is thousands.
    text = " ".join(doc.content.split())
    def thousands(n):
        if n % 1000:
            raise ValueError("Reconcile the capital table units.")
        return f"{int(n / 1000):,}"
    required = [r"\bLoans " + thousands(plan.loans_avg) + " ",
                "Provision for credit losses " + thousands(plan.provision) + " ",
                "Risk-weighted assets " + thousands(plan.rwa) + " ",
                r"CET1 risk-based capital \$ " + thousands(plan.cet1) + " "
                + re.escape(f"{100 * plan.cet1 / plan.rwa:.1f}") + r" % \$ [\d,]+ [\d.]+ % "
                + re.escape(f"{plan.minimum * 100:.1f}") + " %"]
    matches = [re.search(pattern, text, re.I) for pattern in required]
    if not all(matches):
        raise ValueError("Reconcile consolidated provisions, loan exposure and capital to the release.")
    if receipt is not None:
        receipt["capital"] = " ".join(m.group() for m in matches)
    equity = rows[0].total_equity
    book = result["book_per_share"]
    shares = equity / book
    floor = plan.minimum + plan.buffer
    ttm = sum(r.net_income for r in rows)
    if min(ttm, equity) <= 0 or plan.cet1 < floor * plan.rwa:
        raise ValueError("Insufficient starting earnings or regulatory capital.")
    output = {}
    for name, s in plan.scenarios.items():
        # Reported income already includes the booked provision. This is an
        # incremental after-tax stress against average loans, charged once.
        shock = plan.loans_avg * s.extra_loss_rate
        income = ttm * (1 + s.profit_growth) - shock
        year_one = income / equity
        k, g = s.discount, plan.growth
        if income <= 0 or g >= min(s.mature_roe, k):
            raise ValueError("Check profit, terminal retention and discount assumptions.")
        capital, rwa, b = plan.cet1, plan.rwa, book
        residual = dividends = 0.
        ledger = []
        for i in range(5):
            fraction = i / 4
            roe = year_one + (s.mature_roe - year_one) * fraction
            rwa *= 1 + s.rwa_growth + (g - s.rwa_growth) * fraction
            earnings = b * roe
            capacity = (capital + earnings * shares - floor * rwa) / shares
            if capacity < 0:
                raise ValueError("The capital stress needs unmodeled external financing.")
            payout = min(capacity, earnings * max(0., 1 - g / roe) * fraction)
            if i:
                residual += (earnings - k * b) / (1 + k) ** i
                dividends += payout / (1 + k) ** i
            capital += (earnings - payout) * shares
            b += earnings - payout
            ledger.append(dict(year=i + 1, roe=roe, book=b, payout=payout, cet1_ratio=capital / rwa))
        # Book and RWA grow at g in perpetuity. The dollar difference
        # between book and capital stays fixed, so CET1 / RWA
        # converges monotonically to terminal book / RWA.
        long_run = b * shares / rwa
        minimum = min(plan.cet1 / plan.rwa, long_run, *(x["cet1_ratio"] for x in ledger))
        if minimum + 1e-10 < floor:
            raise ValueError("Terminal dividends would require additional regulatory capital.")
        price = ledger[0]["book"] + residual + b * (s.mature_roe - k) / (k - g) / (1 + k) ** 4
        check = dividends + b * (s.mature_roe - g) / (k - g) / (1 + k) ** 4
        if not math.isclose(price, check, abs_tol=.00001):
            raise ValueError("Dividend and residual-income estimates disagree.")
        output[name] = dict(price=price, ledger=ledger, shock=shock, earnings=income, cross_check=check,
            terminal_cet1_ratio=long_run, minimum_headroom=minimum-floor,
            driver=f"{year_one:.1%} first-year ROE → {s.mature_roe:.1%} mature · {k:.1%} required return",
            detail=f"Extra losses {s.extra_loss_rate*10000:.0f} bp. First-year book " + "$" +
                   f"{ledger[0]['book']:.2f} per share. Minimum CET1 {minimum:.1%} including the terminal path, "
                   f"{(minimum-floor)*10000:.0f} bp above the modeled floor.")
    return ("Residual income", output, [],
            f"Filed book at {plan.period} held flat to the start. Four quarters of GAAP income include booked losses. "
            f"Only additional losses are deducted. Fixed shares, {floor:.1%} CET1 test and {plan.growth:.1%} perpetual growth. "
            "Retained profit adds to common capital. Each price also matches discounted dividends.")


class Exporter(Input):
    sales_growth: Shock
    earnings_growth: Fraction
    reinvestment_return: Rate
    discount: Rate
    fx_change: Shock


class ForeignPlan(Plan):
    kind: Literal["foreign"]
    currency: str
    sales_m: list[PositiveFloat] = Field(min_length=4, max_length=4)
    profit_m: list[PositiveFloat] = Field(min_length=4, max_length=4)
    annual_range_m: tuple[PositiveFloat, PositiveFloat]
    final_quarter_range_m: tuple[PositiveFloat, PositiveFloat]
    historical_margins: list[Rate] = Field(min_length=5, max_length=5)
    history_source: HttpUrl
    growth: Rate
    terminal_return: Rate
    years: int = Field(ge=1, le=15)
    scenarios: dict[str, Exporter]


def foreign_cases(plan, item):
    """FY3Q bridge to FY+1 normalized EPS, then value reinvested growth in issuer currency."""
    if (item.quarters[-1].end != plan.period or plan.period.month != 9
            or item.currency != plan.currency or any(q.eps <= 0 for q in item.quarters)
            or any(profit > sales for profit, sales in zip(plan.profit_m, plan.sales_m))):
        raise ValueError("Verify local reporting period, profit, sales and per-share basis.")
    estimates = [p / q.eps for p, q in zip(plan.profit_m, item.quarters)]
    if max(estimates) / min(estimates) > 1.05:
        raise ValueError("Verify the share count implied by profit and EPS.")
    ytd = sum(plan.sales_m[1:])
    lo = max(plan.annual_range_m[0], ytd + plan.final_quarter_range_m[0])
    hi = min(plan.annual_range_m[1], ytd + plan.final_quarter_range_m[1])
    if lo > hi:
        raise ValueError("Annual guidance and year-to-date plus final-quarter sales do not intersect.")
    margins = sorted(plan.historical_margins)
    output = {}
    for name, sales, margin in zip(CASES, [lo, (lo + hi) / 2, hi],
                                   [min(margins), median(margins), max(margins)]):
        s = plan.scenarios[name]
        k, g, h = s.discount, plan.growth, s.earnings_growth
        if h >= s.reinvestment_return or g >= min(k, plan.terminal_return):
            raise ValueError("Growth must be funded by earnings and remain sustainable.")
        # Value at the forecast horizon, per unit of estimated fiscal-year earnings.
        ratio = (1 + h) / (1 + k)
        pe = sum(ratio ** t * (1 - h / s.reinvestment_return) for t in range(1, plan.years + 1))
        pe += ratio ** plan.years * (1 + g) * (1 - g / plan.terminal_return) / (k - g)
        sales *= 1 + s.sales_growth
        eps = sales * margin / estimates[-1]
        fx = item.usd_per_local * (1 + s.fx_change)
        # Discount total distributable profit in local currency before
        # converting to one listed share. Cross-check the per-share formula.
        profit = sales * margin
        distributions = 0.
        for year in range(1, plan.years + 1):
            profit *= 1 + h
            retained = profit * h / s.reinvestment_return
            distributions += (profit - retained) / (1 + k) ** year
        terminal = profit * (1 + g) * (1 - g / plan.terminal_return) / (k - g) / (1 + k) ** plan.years
        check = (distributions + terminal) / (estimates[-1] / item.ordinary_per_listing) * fx
        price = eps * pe * item.ordinary_per_listing * fx
        if not math.isclose(price, check, abs_tol=.00001):
            raise ValueError("Local distributions and listing valuation differ.")
        output[name] = dict(price=price, sales_m=sales, local_eps=eps, cross_check=check,
            terminal_fraction=terminal / (distributions + terminal),
            margin=margin, implied_pe=pe, usd_per_local=fx, shares_m=estimates[-1],
            driver=f"{margin:.1%} normalized net margin · {pe:.1f}× earnings · {fx:.3f} USD/{item.currency}",
            detail=f"Next fiscal sales {s.sales_growth:+.0%}. {eps:.2f} {item.currency} per ordinary share. "
                   f"Growth {h:.0%} at a {s.reinvestment_return:.0%} reinvestment return, discounted at {k:.1%}. "
                   f"Value after year {plan.years} accounts for {terminal / (distributions + terminal):.0%} of the estimate.")
    return ("Normalized local earnings", output, [str(plan.history_source)],
            f"Annual and quarterly sales guidance overlap at {lo/1000:.3f}–{hi/1000:.3f} billion {item.currency}. "
            f"Five historical margins set the range. Fixed shares inferred from the latest profit and {item.eps_basis} EPS. "
            f"The multiple funds {plan.years} years of growth, then {plan.growth:.1%} growth at a "
            f"{plan.terminal_return:.0%} return. FX and listing conversion apply once.")


class Basket(Input):
    price_moves: dict[str, Shock]
    rest_move: Shock
    fx_change: Shock
    cash_distribution_yield: Fraction


class FundPlan(Plan):
    kind: Literal["fund"]
    expense: Fraction
    cash_weight: Fraction
    scenarios: dict[str, Basket]


def fund_cases(plan, item, close):
    weights = {k: v / 100 for k, v in item.top_issuers_pct.items()}
    rest = 1 - sum(weights.values()) - plan.cash_weight
    if (plan.period != item.weights_date or rest < 0 or plan.expense >= 1 or not close
            or not math.isfinite(close) or close <= 0):
        raise ValueError("Verify portfolio weights and expenses against the same fund report.")
    output = {}
    for name, s in plan.scenarios.items():
        if set(s.price_moves) != set(weights):
            raise ValueError("Map every named issuer to exactly one local price change.")
        local = rest * (1 + s.rest_move) + sum(w * (1 + s.price_moves[k]) for k, w in weights.items())
        price = item.nav_usd * (local * (1 + s.fx_change) + plan.cash_weight) * (1 - plan.expense)
        income = item.nav_usd * s.cash_distribution_yield
        # Include the starting NAV spread in changes from the market price.
        moves = dict(nav_spread=item.nav_usd - close, equities=item.nav_usd * (local + plan.cash_weight - 1),
                     currency=item.nav_usd * local * s.fx_change,
                     expenses=-price * plan.expense / (1 - plan.expense), distributions=income)
        if not math.isclose(sum(moves.values()), price + income - close, abs_tol=.00001):
            raise ValueError("Fund price and total return do not reconcile.")
        output[name] = dict(price=price, distribution=income, total_return=(price + income) / close - 1,
            change_per_share=moves,
            driver=f"Currency {s.fx_change:+.0%} · cash income " + "$" + f"{income:.2f} · total return {(price + income)/close-1:+.1%}",
            detail=", ".join(f"{k} {v:+.0%}" for k, v in s.price_moves.items()) + f", other stocks {s.rest_move:+.0%}.")
    return ("Fund holdings and NAV", output, [],
            f"Holdings at {plan.period}. Local price changes exclude income. FX applies to equity, "
            f"{plan.cash_weight:.2%} cash stays in dollars and the {plan.expense:.2%} expense applies once. "
            "End price assumes no premium to NAV. Illustrative cash distributions enter total return only.")


def attach(result, raw, kind, ticker, today, latest_day, *, item=None, close=None, doc=None, rows=None, receipt=None):
    """Keep a valid historical check even if the forward inputs are incomplete."""
    plan = {"bank": BankPlan, "fund": FundPlan, "foreign": ForeignPlan}[kind].model_validate_json(raw)
    start = date.fromisoformat(result["through"])
    if (plan.ticker != ticker or set(plan.scenarios) != set(CASES)
            or not plan.period <= start <= latest_day <= today
            or not plan.period <= plan.captured <= today <= plan.review_by
            or not 0 < (plan.review_by - plan.captured).days <= 120
            or (item is not None and item.captured > plan.captured)):
        raise ValueError("Recheck the listing, dates and all three scenarios.")
    if kind == "bank":
        title, cases, extra, detail = bank_cases(plan, result, doc, rows, receipt=receipt)
    elif kind == "foreign":
        if quote := result.get("matched_fx"):
            if item.currency != "EUR" or quote["date"] != str(start):
                raise ValueError("The listing and exchange rate dates must match.")
            item = item.model_copy(update=dict(usd_per_local=quote["usd_per_local"]))
        title, cases, extra, detail = foreign_cases(plan, item)
    else:
        title, cases, extra, detail = fund_cases(plan, item, close)
    prices = [cases[k]["price"] for k in CASES]
    if not all(math.isfinite(n) and n > 0 for n in prices) or not prices[0] < prices[1] < prices[2]:
        raise ValueError("Review nonpositive or overlapping scenario prices.")
    for case in cases.values():
        case["price"] = round(case["price"], 2)
    stale = latest_day > start or (today - start).days > 7
    result.update(detail=detail, sources=result["sources"] + extra,
        outlook=dict(model=title, as_of=str(start), through=str(_add_months(start, 12)),
                     latest_close=str(latest_day), historical=stale, role="sensitivity_only",
                     rationale=plan.rationale, assumptions=plan.model_dump(mode="json"),
                     inputs_hash=hashlib.sha256(raw).hexdigest(), cases=cases))
