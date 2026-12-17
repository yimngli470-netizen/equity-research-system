"""Dated, read-only diagnostics for incomplete valuations.

Inputs are reviewed local snapshots. They belong to neither a live target nor
the historical assessment ledger. No calls to a provider, LLM or decision engine.
"""
from datetime import date, datetime
from math import isclose, isfinite
from pathlib import Path
import re
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import Field, PositiveFloat, PositiveInt, TypeAdapter

from .specialist import Input, ROOT

Fraction = Annotated[float, Field(gt=0, lt=1)]


class Snapshot(Input):
    ticker: str
    observed: date
    period: date
    price_day: date
    close: PositiveFloat
    sources: list[Annotated[str, Field(pattern=r"^https://www\.sec\.gov/Archives/edgar/data/[0-9]+/[0-9]{18}/[\w.-]+\.htm$")]] = Field(min_length=1)


class Bank(Snapshot):
    kind: Literal["bank"]
    total_equity: PositiveFloat
    preferred: float = Field(ge=0)
    common_equity: PositiveFloat
    common_shares: PositiveInt
    reported_book: PositiveFloat
    quarterly_roe_annualized: Fraction
    growth: Fraction

    def calculate(self):
        book = self.common_equity / self.common_shares
        if (not isclose(self.total_equity - self.preferred, self.common_equity, abs_tol=.01, rel_tol=0)
                or abs(book - self.reported_book) > .005 or self.growth >= .09):
            raise ValueError("Check common capital, preferred stock, book value and growth.")
        # Clean surplus with constant ROE and growth, payout = 1 - g/ROE.
        pb = self.close / book
        rates = (.09, .10, .11)
        needed = [self.growth + pb * (r - self.growth) for r in rates]
        return dict(title="Bank equity · required return on equity",
                    summary=f"At {pb:.2f}× common book and {self.growth:.0%} annual book growth, a 10% cost of equity requires {needed[1]:.1%} sustained ROE.",
                    detail=f"At 9% and 11% equity costs the thresholds are {needed[0]:.1%} and {needed[2]:.1%}. "
                           f"Common book is ${book:.2f} per share. The quarter’s annualized ROE was {self.quarterly_roe_annualized:.0%}.",
                    limit="One quarter cannot establish normal credit losses, regulatory capital needs or sustainable payouts.",
                    metrics=dict(book=book, price_book=pb, required_roe=needed))


class Property(Snapshot):
    kind: Literal["property"]
    # Trailing twelve months on the same common shareholder AND unitholder basis.
    affo: PositiveFloat
    dispositions_net_of_tax: float = Field(ge=0)
    compensation_addback: float = Field(ge=0)
    common_shares_and_units: PositiveInt

    def calculate(self):
        cash = (self.affo - self.dispositions_net_of_tax - self.compensation_addback) / self.common_shares_and_units
        if cash <= 0:
            raise ValueError("Positive recurring funds are required.")
        # P = C0 (1+g)/(r-g). Assume full distribution of this recurring proxy.
        y = cash / self.close
        g = [(r-y) / (1+y) for r in (.08, .09, .10)]
        return dict(title="Property cash flow · required growth",
                    summary=f"A {y:.2%} recurring cash yield requires {g[1]:.1%} annual growth indefinitely at a 9% equity cost.",
                    detail=f"Trailing adjusted funds from operations (AFFO) of ${self.affo/self.common_shares_and_units:.2f} per period-end share or unit "
                           f"fall to ${cash:.2f} after removing net development sale gains and expensing stock compensation. "
                           f"At 8% and 10% equity costs the growth thresholds are {g[0]:.1%} and {g[2]:.1%}.",
                    limit="This assumes the remaining cash can be distributed while growth is funded. Check recurring leasing costs, development economics, leverage and property NAV.",
                    metrics=dict(cash_per_unit=cash, cash_yield=y, required_growth=g))


class Utility(Snapshot):
    kind: Literal["utility"]
    regulated_eps: PositiveFloat
    other_eps: float
    adjusted_eps: PositiveFloat
    allowed_roe: Fraction
    regulatory_growth: Fraction

    def calculate(self):
        if (not isclose(self.regulated_eps + self.other_eps, self.adjusted_eps, abs_tol=.005, rel_tol=0)
                or self.other_eps <= 0 or self.allowed_roe <= .03):
            raise ValueError("Check segment earnings, corporate expense and regulated economics.")
        # Infer an opening equity base at normalized allowed ROE. This is a proxy
        # for regulated common equity, not the accounting book or gross rate base.
        # New equity support is a deduction from common cash, not free growth.
        k, stable = .09, .03
        opening = self.regulated_eps / self.allowed_roe
        equity, value = opening, 0.
        for year in range(1, 6):
            value += equity * (self.allowed_roe - self.regulatory_growth) / (1+k)**year
            equity *= 1 + self.regulatory_growth
        value += equity * (self.allowed_roe - stable) / (k-stable) / (1+k)**5
        remaining = self.close - value
        return dict(title="Utility · value required from other operations",
                    summary=f"The regulated business accounts for ${value:.2f} per share in this test. "
                            + (f"The remaining ${remaining:.2f} implies {remaining/self.other_eps:.1f}× other earnings."
                               if remaining > 0 else "This alone covers the reference price."),
                    detail=f"Trailing adjusted EPS splits into ${self.regulated_eps:.2f} regulated and ${self.other_eps:.2f} elsewhere after corporate costs. "
                           f"Assume the regulated business earns its {self.allowed_roe:.2%} allowed ROE, funds {self.regulatory_growth:.0%} annual equity growth for five years, "
                           "then grows 3% a year at a 9% cost of equity.",
                    limit="Standalone sensitivity. Verify actual rate base, achieved returns, financing and project cash flows. Pending combinations are excluded.",
                    metrics=dict(regulated_value=value, residual=remaining, opening_equity_proxy=opening))


class Liquidity(Snapshot):
    kind: Literal["liquidity"]
    forecast_day: date
    cash_budget: PositiveFloat
    securities: PositiveFloat
    net_proceeds: PositiveFloat
    proceeds_cost: float = Field(ge=0)
    cashflows: list[float] = Field(min_length=12, max_length=12)

    def calculate(self):
        if self.net_proceeds < self.proceeds_cost or not self.period <= self.forecast_day <= self.observed:
            raise ValueError("Check the financing and forecast dates.")
        # Same draw convention as funded_share_path. Surpluses restore the
        # drawn balance to zero, never create a new buyback or reserve balance.
        draw = peak = 0.
        for fcf in self.cashflows:
            draw = max(0., draw - fcf)
            peak = max(peak, draw)
        note = self.net_proceeds - self.proceeds_cost
        short = [max(0., peak - self.cash_budget - usable*self.securities - note) for usable in (1., .8, 0.)]
        return dict(title="Funding · cash required by the forecast",
                    summary=f"Peak base cash use is ${peak/1e9:.2f}B against a ${self.cash_budget/1e9:.2f}B cash budget in the {self.forecast_day} forecast.",
                    detail=f"Allowing ${note/1e9:.2f}B of financing after the planned hedge and 100% or 80% of ${self.securities/1e9:.2f}B in marketable securities "
                           f"leaves gaps of ${short[0]/1e9:.2f}B or ${short[1]/1e9:.2f}B. At year three the operating draw is still ${draw/1e9:.2f}B.",
                    limit="This tests funding capacity before interest, principal, leases, competing cash uses and dilution. It cannot establish actual liquidity or fair value.",
                    metrics=dict(peak=peak, ending_draw=draw, funding_gaps=short))


class Treasury(Snapshot):
    kind: Literal["treasury"]
    issued_start: PositiveInt
    issued_end: PositiveInt
    treasury_start: PositiveInt
    treasury_end: PositiveInt
    purchases: PositiveInt

    def calculate(self):
        # Valid only with a confirmed constant issued count and one share basis.
        if self.issued_start != self.issued_end or max(self.treasury_start, self.treasury_end) >= self.issued_start:
            raise ValueError("An issuance, split or change in share basis needs its own bridge.")
        net = self.treasury_end - self.treasury_start
        releases = self.purchases - net
        if releases < 0:
            raise ValueError("Unexplained treasury shares.")
        return dict(title="Dilution · treasury share reconciliation",
                    summary=f"{self.purchases/1e6:.2f}M shares purchased, offset by {releases/1e6:.2f}M implied releases from treasury.",
                    detail=f"Treasury shares changed by {net/1e6:+.2f}M over the quarter with issued shares unchanged. "
                           "Purchases include employee tax withholding.",
                    limit="This measures a historical share movement. Cash awards and future equity compensation still need separate treatment before valuing buybacks.",
                    metrics=dict(releases=releases, net_treasury=net))


CHECK = TypeAdapter(Annotated[Bank | Property | Utility | Liquidity | Treasury, Field(discriminator="kind")])


def read_check(ticker: str, today: date | None = None, root: Path = ROOT):
    """Read a fixed, clearly dated research example, even when no decision exists."""
    if not re.fullmatch(r"[A-Z0-9.-]{1,10}", ticker):
        return
    today = today or datetime.now(ZoneInfo("America/New_York")).date()
    try:
        check = CHECK.validate_json((root / f"{ticker}.check.json").read_bytes())
        if (ticker != check.ticker or not check.period <= check.price_day <= check.observed <= today
                or (check.observed - check.price_day).days > 7 or (check.observed - check.period).days > 150):
            return
        result = check.calculate()
        if not all(isfinite(x) for v in result["metrics"].values() for x in (v if isinstance(v, list) else [v])):
            return
        return dict(**result, role="sensitivity_only", observed=str(check.observed),
                    through=str(check.period), price_date=str(check.price_day), price=check.close,
                    sources=check.sources)
    except (OSError, ValueError, ArithmeticError):
        return
