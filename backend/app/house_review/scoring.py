"""Read-only marked outcomes. Original forecasts never adopt the current quote."""

import itertools
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import date, timedelta
from statistics import fmean

from sqlalchemy import select

from app.accountability.contracts import digest
from app.accountability.store import utcnow
from app.forecast.model import _add_months
from app.models.accountability import ResearchEvidence
from app.models.financial import Financial
from app.models.price import DailyPrice
from app.reconciliation.audit import numeric

from .analysis import POLICY
from .capital import positive, require
from .registry import NY, get_opening, versioned


def business_mark(record, filings, today):
    p = record.get("business")
    if not p:
        return None
    end = date.fromisoformat(p["next_end"])
    filed = [
        f
        for f in filings
        if abs((f.period_end_date - end).days) <= 10 and f.period_end_date <= f.filed_date <= today
    ]
    if not filed:
        return {"state": "Awaiting filing"}
    if len(filed) != 1 or filed[0].filed_date <= date.fromisoformat(record["day"]):
        return {"state": "Check filing dates"}
    row = filed[0]
    actual = {"revenue": row.revenue, "eps": row.eps}
    if positive(row.revenue) and numeric(row.operating_income):
        actual["operating_margin"] = row.operating_income / row.revenue
    errors = {}
    for d in p["drivers"]:
        v = actual.get(d["metric"])
        if numeric(v):
            control = p.get("seasonal", {}).get(d["metric"])
            errors[d["metric"]] = {
                "actual": v,
                "miss": v - d["base"],
                "seasonal_miss": v - control if numeric(control) else None,
                "inside": d["low"] <= v <= d["high"] if "low" in d else None,
            }
    return {
        "state": "Reported" if errors else "Missing measures",
        "period": str(row.period_end_date),
        "filed": str(row.filed_date),
        "errors": errors,
    }


def investing_path(bars, sessions, already_held=False):
    """Adjusted return proxy. Charge purchases at entry and liquidation at exit."""
    values = [bars[d].adj_close if d in bars else None for d in sessions]
    if len(values) < 2 or not all(positive(v) for v in values):
        return None
    fee = POLICY["one_way_cost"]
    peak = 1.0
    worst = 0.0
    for i, v in enumerate(values):
        level = v / values[0] / (1 if already_held else 1 + fee)
        if i == len(values) - 1:
            level *= 1 - fee
        peak = max(peak, level)
        worst = min(worst, level / peak - 1)
    return {"gain": level - 1, "drawdown": worst}


def decisions(record, tape, dates):
    if not record["decision_test"]:
        return None
    stock = tape.get(record["ticker"], {})
    held = investing_path(stock, dates, True)
    own = investing_path(stock, dates)
    spy = investing_path(tape.get("SPY", {}), dates)
    if not own or not spy:
        return None
    sector = investing_path(tape.get(record["sector"], {}), dates)
    choice = record["decision"]
    old = choice["prior"].upper().replace("_", " ")
    cash = {"gain": 0.0, "drawdown": 0.0}
    result = {
        "buy_hold": own,
        "spy": spy,
        "sector": sector,
        "candidate": own if choice["invest"] else cash,
        "original": own if old in POLICY["old_entry"] else cash,
    }
    if choice["held"]:
        sell = {"gain": -POLICY["one_way_cost"], "drawdown": -POLICY["one_way_cost"]}
        result.update(
            original_holder=held if old in POLICY["old_continue"] else sell,
            candidate_holder=held if choice["holder_invest"] else sell,
        )
    return result


def mark(record, months, tape, sessions, today):
    start = date.fromisoformat(record["day"])
    due = _add_months(start, months)
    result = {"months": months, "due": str(due), "state": "Pending"}
    if today < due:
        return result
    i, j = bisect_right(sessions, start), bisect_left(sessions, due)
    if (
        i >= j
        or j >= len(sessions)
        or sessions[j] > today
        or max((sessions[i] - start).days, (sessions[j] - due).days) > POLICY["max_delay"]
    ):
        return dict(result, state="Missing benchmark")
    dates = sessions[i : j + 1]
    if any((b - a).days > 5 for a, b in itertools.pairwise(dates)):
        return dict(result, state="Check benchmark gap")
    bars = tape.get(record["ticker"], {})
    original = bars.get(date.fromisoformat(record["price_day"]))
    if (
        not original
        or not positive(original.close)
        or abs(original.close / record["reference"] - 1) > POLICY["basis_tolerance"]
    ):
        return dict(result, state="Check share basis")
    end = bars.get(dates[-1])
    if not end or not positive(end.close):
        return dict(result, state="Missing close")
    result.update(
        state="Checkpoint" if months == POLICY["checkpoint"] else "Mature",
        start=str(dates[0]),
        end=str(dates[-1]),
        close=end.close,
        change=end.close / record["reference"] - 1,
        strategies=decisions(record, tape, dates),
    )
    if months != POLICY["checkpoint"]:
        window = next(w for w in record["windows"] if w["months"] == months)
        prices = window["prices"]
        require(window["due"] == str(due), "Mismatched forecast horizon.")
        targets = {
            "candidate": prices["base"],
            "flat": window["flat"],
            "constant_pe": window["constant_pe"],
        }
        if months == 12:
            targets["original"] = record["official"]
        result.update(
            errors={k: abs(v / end.close - 1) for k, v in targets.items()},
            inside=min(prices.values()) <= end.close <= max(prices.values()),
        )
    return result


def explain_move(r, outcome, filings):
    """Decompose the error on comparable quarters observable before the mark.

    Earnings proxy = sum of quarterly net income / that quarter's shares.
    Price residual includes expectations, risk and all other omitted factors.
    """
    if not outcome.get("end") or not r.get("earnings_path"):
        return None
    through = date.fromisoformat(outcome["end"])
    pairs = []
    for q in r["earnings_path"]:
        end = date.fromisoformat(q["end"])
        available = [
            f
            for f in filings
            if abs((f.period_end_date - end).days) <= 10
            and f.period_end_date <= f.filed_date < through
            and f.filed_date > date.fromisoformat(r["day"])
        ]
        pairs.append((q, available[0] if len(available) == 1 else None))
    indices = [i for i, (_, f) in enumerate(pairs) if f]
    if not indices:
        return None
    last = indices[-1]
    matched = pairs[max(0, last - 3) : last + 1]
    if not all(
        f
        and numeric(f.net_income)
        and positive(f.shares_outstanding)
        and positive(q["shares"])
        and numeric(q["income"])
        for q, f in matched
    ):
        return None
    if (through - matched[-1][1].period_end_date).days > 150:
        return None
    projected = sum(q["income"] / q["shares"] for q, _ in matched)
    observed = sum(f.net_income / f.shares_outstanding for _, f in matched)
    if not positive(projected) or not positive(observed):
        return None
    m = outcome["months"]
    baseline = (
        r["reference"]
        if m == POLICY["checkpoint"]
        else next(w["prices"]["base"] for w in r["windows"] if w["months"] == m)
    )
    effect = baseline * (observed / projected - 1)
    return {
        "quarters": len(matched),
        "end": str(matched[-1][1].period_end_date),
        "expected": projected,
        "observed": observed,
        "earnings": effect,
        "remainder": outcome["close"] - baseline - effect,
    }


def driver_scores(rows):
    # Only first registered forecast per ticker. Comparatives use identical
    # reported quarters, excluding missing metrics on both sides.
    scores = defaultdict(list)
    seen = set()
    for r in rows:
        if r.get("business", {}).get("origin") != "Saved projection" or r["ticker"] in seen:
            continue
        seen.add(r["ticker"])
        for name, item in (r["observed"] or {}).get("errors", {}).items():
            if item["seasonal_miss"] is None:
                continue
            factor = item["actual"] if name == "revenue" else 1.0
            if positive(factor):
                scores[name].append(
                    (abs(item["miss"]) / factor, abs(item["seasonal_miss"]) / factor, item["inside"])
                )
    return {
        k: {
            "n": len(v),
            "forecast": fmean(x[0] for x in v),
            "seasonal": fmean(x[1] for x in v),
            "inside": fmean(x[2] for x in v),
        }
        for k, v in scores.items()
    }


def summarize(rows):
    output = []
    for m in [POLICY["checkpoint"], *POLICY["horizons"]]:
        matched = [mark for r in rows for mark in r["marks"] if mark["months"] == m]
        claims = [r for r in matched if r["price_sample"]]
        scored = [r for r in claims if r.get("errors")]
        trials = [r for r in matched if r["entry_sample"]]
        ready = [r["strategies"] for r in trials if r.get("strategies")]
        summary = {
            "months": m,
            "eligible": len(claims),
            "graded": len(scored),
            "decisions": len(trials),
            "evaluated": len(ready),
            "strategies": {},
            "errors": {},
            "unavailable": sum(r["state"] not in ("Pending", "Mature", "Checkpoint") for r in claims),
        }
        if scored:
            summary.update(
                errors={key: fmean(r["errors"][key] for r in scored) for key in scored[0]["errors"]},
                coverage=fmean(r["inside"] for r in scored),
            )
        for key in (
            "original",
            "candidate",
            "buy_hold",
            "spy",
            "sector",
            "original_holder",
            "candidate_holder",
        ):
            pairs = [s for s in ready if s.get(key)]
            if pairs:
                opponent = "original_holder" if key.endswith("_holder") else "candidate"
                summary["strategies"][key] = {
                    "n": len(pairs),
                    "gain": fmean(s[key]["gain"] for s in pairs),
                    "worst": min(s[key]["drawdown"] for s in pairs),
                    "paired": fmean(s[opponent]["gain"] for s in pairs),
                }
        output.append(summary)
    return output


async def comparison(db, ticker=None):
    now = utcnow().astimezone(NY)
    today = now.date()
    last = today if now.hour >= 17 else today - timedelta(days=1)
    q = versioned()
    if ticker:
        q = q.where(ResearchEvidence.payload["result"]["ticker"].astext == ticker)
    entries = sorted(await db.scalars(q), key=lambda e: (e.payload["at"], e.id))
    opening = await get_opening(db)
    if opening:
        require(
            digest(opening.payload) == opening.id and opening.payload["policy"] == POLICY,
            "Registration mismatch.",
        )
        expected = {v for k, v in opening.payload["receipts"].items() if not ticker or k == ticker}
        require(expected.issubset({e.id for e in entries}), "Missing comparison record.")
    for e in entries:
        require(
            digest(e.payload) == e.id and e.payload["policy"] == POLICY, "Comparison record mismatch."
        )
    input_ids = {e.payload["inputs"] for e in entries}
    if input_ids:
        # Check the input hashes without exposing private snapshots in the response.
        sources = await db.scalars(select(ResearchEvidence).where(ResearchEvidence.id.in_(input_ids)))
        require(
            {s.id for s in sources if s.id == digest(s.payload)} == input_ids,
            "Missing or changed comparison inputs.",
        )
    rows = [
        dict(
            e.payload["result"],
            id=e.id,
            at=e.payload["at"],
            initial=e.payload["key"].startswith("opening:"),
        )
        for e in entries
    ]
    forecasts = [r for r in rows if r["forecast_test"]]
    tape = defaultdict(dict)
    reports = defaultdict(list)
    if forecasts:
        symbols = (
            {r["ticker"] for r in forecasts} | {r["sector"] for r in forecasts if r["sector"]} | {"SPY"}
        )
        since = min(date.fromisoformat(r["price_day"]) for r in forecasts)
        bars = await db.execute(
            select(DailyPrice.date, DailyPrice.ticker, DailyPrice.close, DailyPrice.adj_close).where(
                DailyPrice.date >= since, DailyPrice.date <= last, DailyPrice.ticker.in_(symbols)
            )
        )
        for bar in bars:
            tape[bar.ticker][bar.date] = bar
    names = {r["ticker"] for r in rows}
    if names:
        financials = await db.scalars(
            select(Financial).where(
                Financial.source == "edgar",
                Financial.ticker.in_(names),
                Financial.filed_date > min(date.fromisoformat(r["day"]) for r in rows),
                Financial.filed_date <= today,
            )
        )
        for f in financials:
            reports[f.ticker].append(f)
    sessions = sorted(tape["SPY"])
    first_price, first_entry = set(), set()
    for r in rows:
        t = r["ticker"]
        r["observed"] = business_mark(r, reports[t], today)
        r["marks"] = []
        if r["forecast_test"]:
            for m in (POLICY["checkpoint"], *POLICY["horizons"]):
                outcome = mark(r, m, tape, sessions, last)
                outcome["bridge"] = explain_move(r, outcome, reports[t])
                r["marks"].append(
                    dict(
                        outcome,
                        price_sample=t not in first_price,
                        entry_sample=r["decision_test"] and t not in first_entry,
                    )
                )
            first_price.add(t)
            if r["decision_test"]:
                first_entry.add(t)
        r.pop("earnings_path", None)
    latest = {r["ticker"]: r for r in rows}
    return {
        "day": str(today),
        "through": str(last),
        "opening": opening.id if opening else None,
        "policy": POLICY,
        "attempts": len(rows),
        "tickers": len(names),
        "latest": dict(Counter(r["status"] for r in latest.values())),
        "technical": sum(r["technical"] for r in latest.values()),
        "technical_matched": sum(r["technical"] and r["decision_test"] for r in latest.values()),
        "forecast_count": sum(r["forecast_test"] for r in latest.values()),
        "drivers": driver_scores(rows),
        "summary": summarize(rows),
        "rows": rows[::-1],
    }
