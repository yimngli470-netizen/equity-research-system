"""Optional private report of an isolated calculator trial. Display only, never fed to a model."""
from datetime import date, datetime
import hashlib
import json
import math
from pathlib import Path
import re
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, PositiveFloat

from app.forecast.model import _add_months
from .specialist import Input, ROOT

CASES = ("bear", "base", "bull")


class Pair(Input):
    dcf: PositiveFloat
    pe: PositiveFloat
    eps: PositiveFloat
    multiple: PositiveFloat
    duration: int = Field(ge=3, le=30)
    margins: list[float] = Field(max_length=3)


class Trial(Input):
    ticker: str
    profile: Literal["reinvestment", "cycle", "equipment"]
    calculated: date
    statement: date
    close_day: date
    close: PositiveFloat
    due: date
    cases: dict[str, Pair]
    reserve_peak: float = Field(ge=0)
    audit_digest: str = Field(pattern=r"^[a-f0-9]{64}$")


def trial_view(trial, today, last_run, latest_end):
    if (not trial.statement <= trial.close_day <= trial.calculated <= today
            or (trial.calculated - trial.close_day).days > 7 or (today - trial.calculated).days > 30
            or trial.statement != latest_end or last_run >= trial.calculated
            or _add_months(trial.calculated, 12) != trial.due or set(trial.cases) != set(CASES)):
        return None
    cycle = trial.profile != "reinvestment"
    cases = {}
    for name in CASES:
        c = trial.cases[name]
        if len(c.margins) != (1 if cycle else 3) or not math.isclose(c.eps*c.multiple, c.pe, abs_tol=.00501):
            return None
        margins = " → ".join(f"{v:.1%}" for v in c.margins)
        driver = ("Sustainable net margin " if cycle else "Cash margin after capex ") + margins
        cases[name] = dict(price=c.pe if cycle else c.dcf, driver=driver,
            detail=f"DCF ${c.dcf:,.2f} with maturity in year {c.duration}. "
                   + f"{c.multiple:.1f}× " + ("mid-cycle" if cycle else "trailing")
                   + " earnings of $" + f"{c.eps:,.2f} gives " + "$" + f"{c.pe:,.2f}.")
    if not cases["bear"]["price"] <= cases["base"]["price"] <= cases["bull"]["price"]:
        return None
    note = ("Calculator test on " + str(trial.calculated) + " using statements through " + str(trial.statement)
            + " and the " + str(trial.close_day) + " close of $" + f"{trial.close:,.2f}. "
            + "The methods are shown separately. No judge assigned case probabilities.")
    if trial.reserve_peak:
        note += " Peak assumed cash draw of $" + f"{trial.reserve_peak/1e9:.2f}B needs a liquidity check."
    return dict(model="Mid-cycle P/E" if cycle else "Reinvestment DCF", cases=cases, role="sensitivity_only",
                as_of=str(trial.calculated), through=str(trial.due), historical=False, rationale=note)


def backed_by_calculation(trial: Trial, raw: bytes) -> bool:
    """Match both the calculator receipt and all fields displayed in the condensed file."""
    if hashlib.sha256(raw).hexdigest() != trial.audit_digest:
        return False
    try:
        v = json.loads(raw)
        method = v["method"]
        audit = method["reconciliation"]
        if (v["price_target"] is not None or method["status"] != "review_required"
                or v["price_at"] != trial.close or method["price_date"] != str(trial.close_day)
                or method["financial_end"] != str(trial.statement) or method["target_date"] != str(trial.due)
                or method["assignment"]["profile"] != trial.profile
                or set(v["scenarios"]) != set(CASES) or audit["measures"]["dcf_paths"] < 3
                or any(f["level"] == "block" for f in audit["findings"])
                or max((x["peak"] for x in method.get("reserve_tests", {}).values()), default=0)
                != trial.reserve_peak):
            return False
        for name, case in v["scenarios"].items():
            inp, dcf = case["valuation_inputs"], case["dcf"]
            margins = ([inp["sustainable_net_margin"]] if trial.profile != "reinvestment" else
                       [a - b for a, b in zip(inp["operating_cash_margin"], inp["capex_margin"], strict=True)])
            if trial.cases[name] != Pair(dcf=dcf["price_at_horizon"], pe=case["multiple_value"],
                    eps=case["multiple_eps"], multiple=case["multiple_pe"],
                    duration=dcf["maturity_year"], margins=margins):
                return False
        return True
    except (TypeError, ValueError, KeyError, AttributeError, ArithmeticError):
        return False


def current_trial(ticker, last_run, latest_end):
    if not re.fullmatch(r"[A-Z0-9.-]{1,10}", ticker):
        return None
    try:
        path: Path = ROOT / (ticker + ".trial.json")
        trial = Trial.model_validate_json(path.read_bytes())
        if trial.ticker == ticker and backed_by_calculation(trial, (ROOT / (ticker + ".reconciled.json")).read_bytes()):
            return trial_view(trial, datetime.now(ZoneInfo("America/New_York")).date(), last_run, latest_end)
    except (OSError, TypeError, ValueError, ArithmeticError):
        pass
    return None
