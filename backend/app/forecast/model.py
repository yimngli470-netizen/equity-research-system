"""Forecast compiler (roadmap 4.2) — pure arithmetic from assumptions to EPS path.

The LLM sets the assumption paths ONCE (with cited basis); this module turns them into quarterly
projections deterministically, so two runs with the same assumptions produce byte-identical numbers
(§4a). Revenue is YoY-anchored — forward quarter i grows vs the ACTUAL quarter 4 back (i ≤ 4) or
the already-forecast quarter 4 back (i ≥ 5) — which carries seasonality through for free.

    revenue_i = base_{i-4} × (1 + yoy_i)
    op_income_i = revenue_i × operating_margin_i      (← primary; falls back to gm_i − opex_i)
    net_income_i = op_income_i × (next_quarter_factor for i=1, otherwise net_factor)
    shares_i = shares_0 × (1 + share_change_qoq)^i
    eps_i = net_income_i / shares_i

Operating margin is projected DIRECTLY (operating_income/revenue is always filed), not decomposed
into gross_margin − opex_ratio — that decomposition silently collapses for names that don't file a
gross-profit line (UBER: gm/opex NULL → a guessed ~5% op margin vs the actual ~14%).
"""

import calendar
import math
from dataclasses import dataclass, field
from datetime import date

HORIZON = 12
COMPILER_VERSION = "2026-12-13.1"

# Hygiene clamps (the P8 lesson: every LLM-emitted number gets bounds enforced in code).
_CLAMPS = {
    "revenue_yoy": (-0.90, 3.00),
    "operating_margin": (-1.0, 1.0),
    "gross_margin": (0.0, 1.0),
    "opex_ratio": (0.0, 1.0),
    "net_factor": (0.0, 1.5),
    "share_change_qoq": (-0.05, 0.05),
}


def _clamp(v: float, key: str) -> float:
    if not math.isfinite(float(v)):
        raise ValueError(f"Non-finite forecast assumption: {key}")
    lo, hi = _CLAMPS[key]
    return max(lo, min(hi, float(v)))


def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


@dataclass
class ScenarioPath:
    """One scenario's assumption paths, post-hygiene. Arrays are length HORIZON."""
    revenue_yoy: list[float]
    operating_margin: list[float]    # PRIMARY profitability driver
    net_factor: float
    share_change_qoq: float
    gross_margin: list[float] | None = None   # optional context (may be absent)
    opex_ratio: list[float] | None = None
    rationale: str = ""
    adjustments: list[str] = field(default_factory=list)

    @classmethod
    def from_llm(cls, raw: dict, defaults: dict, *, recent_growth=(), actual_revenue=()) -> "ScenarioPath":
        """Parse + clamp one scenario from the LLM payload; pad/truncate paths to HORIZON.
        Missing values fall back to the driver-history medians (`defaults`)."""
        adjustments: list[str] = []

        def path(key: str, clamp_key: str, default: float | None) -> list[float] | None:
            xs = raw.get(key)
            if xs is None:
                return None
            if not isinstance(xs, list) or any(
                isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x)
                for x in xs
            ):
                raise ValueError(f"Invalid forecast path: {key}")
            if not xs:
                xs = [default if default is not None else 0.0]
            if len(xs) != HORIZON:
                adjustments.append(f"{key}: supplied {len(xs)} quarters; padded/truncated to {HORIZON}")
            xs = (xs + [xs[-1]] * HORIZON)[:HORIZON]
            if clamp_key == "revenue_yoy":
                revenues = list(actual_revenue)
                amounts = raw.get("revenue_usd_path") or []
                for i, change in enumerate(xs):
                    if change < -1:
                        raise ValueError(f"Revenue growth below -100% in quarter {i + 1}")
                    projected = revenues[-4] * (1 + change) if len(revenues) >= 4 else None
                    if not -.9 <= change <= 3:
                        observed = [g for g in recent_growth if g is not None]
                        supported = bool(observed and (change <= max(observed) if change > 3 else change >= min(observed)))
                        amount = amounts[i] if isinstance(amounts, list) and i < len(amounts) else None
                        reconciles = (type(amount) in (float, int) and math.isfinite(amount)
                                      and projected is not None and math.isclose(projected, amount, rel_tol=.015, abs_tol=1))
                        if not supported and not reconciles:
                            raise ValueError(f"Exceptional revenue growth in quarter {i + 1} needs a reconciling USD revenue assumption")
                    if projected is not None:
                        revenues.append(projected)
                return xs
            bounded = [_clamp(x, clamp_key) for x in xs]
            for i, (before, after) in enumerate(zip(xs, bounded), 1):
                if before != after:
                    adjustments.append(f"{key} q{i}: {before:g} adjusted to {after:g}")
            return bounded

        rev = path("revenue_yoy_path", "revenue_yoy", defaults.get("revenue_yoy")) or [0.0] * HORIZON
        gm = path("gross_margin_path", "gross_margin", defaults.get("gross_margin"))
        opx = path("opex_ratio_path", "opex_ratio", defaults.get("opex_ratio"))
        # Operating margin is primary. If the LLM didn't emit it (older schema), derive from the
        # gm − opex decomposition; if THAT is also missing, fall back to the historical median.
        om = path("operating_margin_path", "operating_margin", defaults.get("operating_margin"))
        if om is None:
            if gm is not None and opx is not None:
                om = [_clamp(gm[i] - opx[i], "operating_margin") for i in range(HORIZON)]
            else:
                base = defaults.get("operating_margin") or 0.0
                om = [_clamp(base, "operating_margin")] * HORIZON

        def scalar(key, default):
            value = raw.get(key)
            if value is None:
                value = default
                adjustments.append(f"{key}: missing; using historical/default value {value:g}")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"Invalid forecast assumption: {key}")
            bounded = _clamp(value, key)
            if value != bounded:
                adjustments.append(f"{key}: {value:g} adjusted to {bounded:g}")
            return bounded

        nf = scalar("net_factor", defaults.get("net_factor") if defaults.get("net_factor") is not None else .8)
        sc = scalar("share_change_qoq", 0.)
        return cls(
            revenue_yoy=rev,
            operating_margin=om,
            net_factor=nf,
            share_change_qoq=sc,
            gross_margin=gm,
            opex_ratio=opx,
            rationale=str(raw.get("rationale") or "")[:1500],
            adjustments=adjustments,
        )


def compile_scenario(
    path: ScenarioPath,
    actual_revenue_last4: list[float],   # chronological: [q-3, q-2, q-1, q0]
    latest_end: date,
    shares_0: float,
    *, next_quarter_factor: float | None = None,
) -> list[dict]:
    """Quarterly projections for one scenario. Deterministic; see module docstring."""
    revenues: list[float] = []
    out: list[dict] = []
    for i in range(HORIZON):
        base = actual_revenue_last4[i] if i < 4 else revenues[i - 4]
        rev = base * (1.0 + path.revenue_yoy[i])
        op_margin = path.operating_margin[i]
        oi = rev * op_margin
        factor = next_quarter_factor if i == 0 and next_quarter_factor is not None else path.net_factor
        ni = oi * factor
        shares = shares_0 * (1.0 + path.share_change_qoq) ** (i + 1)
        eps = (ni / shares) if shares else None
        end = _add_months(latest_end, 3 * (i + 1))
        revenues.append(rev)
        out.append({
            "q": i + 1,
            "end_approx": end.isoformat(),
            "revenue": round(rev, 0),
            "revenue_yoy": round(path.revenue_yoy[i], 4),
            "operating_margin": round(op_margin, 4),
            "gross_margin": round(path.gross_margin[i], 4) if path.gross_margin else None,
            "operating_income": round(oi, 0),
            "net_income": round(ni, 0),
            "eps": round(eps, 3) if eps is not None else None,
            "shares": round(shares, 0),
        })
    return out


def aggregate(projections: list[dict]) -> dict:
    """NTM (q1-4) and the following year (q5-8) sums."""
    def s(rows, key):
        vals = [r[key] for r in rows if r.get(key) is not None]
        return round(sum(vals), 3) if len(vals) == len(rows) else None
    return {
        "ntm_eps": s(projections[:4], "eps"),
        "ntm_revenue": s(projections[:4], "revenue"),
        "next_year_eps": s(projections[4:8], "eps"),
        "next_year_revenue": s(projections[4:8], "revenue"),
    }
