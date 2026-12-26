"""A dated rating test and a separate, illustrative long-or-cash action test.

Only the existing 1,200-day price refresh can freeze a result. Each leg of an
adjusted return must use both prices from ONE download so later distributions
cannot silently change the adjusted price scale. Missing outcomes retain their
place in the sample. This module never places orders or calls analysts.
"""
from collections import defaultdict
from datetime import datetime, timedelta
from statistics import fmean

from sqlalchemy import select

from app.accountability.store import lock, save_evidence, utcnow
from app.assessments.decision_history import DECISION, DIRECTION, NY, POLICY
from app.forecast.model import _add_months
from app.models.accountability import ResearchEvidence as Evidence
from app.reconciliation.audit import iso, numeric
from app.timing.calendar import session

RETURN = "decision-return-v1"


def next_close(day):
    # Do not let a missing SPY bar silently select a later trading day.
    for n in range(7):
        candidate = day + timedelta(days=n)
        try:
            if session(candidate):
                return candidate
        except ValueError:
            return None  # Calendar not yet reviewed for this year.
    return None


def publication_day(receipt):
    return datetime.fromisoformat(receipt["registered"]).astimezone(NY).date()


def capture_windows(day, due, through):
    """Freeze candidate data during a calendar delay without choosing a trading date.

    The reader still requires an exact reviewed session for each endpoint. After
    the calendar is extended the original observation is available even when the
    entry has already fallen out of the ordinary 1,200-day download.
    """
    if not due or due > through:
        return

    def candidates(start):
        exact = next_close(start)
        if exact:
            return [exact]
        return [start + timedelta(days=n) for n in range(7)]

    for start in candidates(day + timedelta(days=1)):
        for end in candidates(due):
            if start < end <= through:
                yield start, end


def windows(record, through):
    day = publication_day(record)
    dates = {_add_months(day, m) for m in record["policy"]["months"]}
    dates.update(iso(v.get("target_date")) for v in record["views"].values())
    for due in dates:
        yield from capture_windows(day, due, through)


def return_key(symbol, start, end):
    return f"{symbol}|{start}|{end}"


async def capture_returns(db, symbol, prices):
    """Called once per ordinary checkpoint ingestion, inside its transaction."""
    now = utcnow()
    local = now.astimezone(NY)
    cutoff = local.date() - timedelta(days=int(local.hour < 16))
    valid = {p["date"]: p for p in prices if p["ticker"] == symbol and p["date"] <= cutoff
             and p["volume"] > 0 and all(numeric(p[k]) and p[k] > 0 for k in ("close", "adj_close"))}
    if not valid:
        return
    through = max(valid)
    p = Evidence.payload
    query = select(p).where(p["kind"].astext == DECISION, p["late"].astext == "false",
                            p["registered"].astext < (through - timedelta(days=70)).isoformat())
    if symbol != POLICY["benchmark"]:
        query = query.where(p["ticker"].astext == symbol)
    pairs = defaultdict(set)
    from app.assessments.opportunities import shortlist_windows
    await shortlist_windows(db, symbol, valid, through, pairs)
    for record in await db.scalars(query):
        for start, end in windows(record, through):
            if start in valid and end in valid:
                pairs[start, end].add(iso(record["reference"].get("date")))
    if not pairs:
        return
    await lock(db, f"{RETURN}:{symbol}")
    known = set(await db.scalars(select(p["key"].astext).where(
        p["kind"].astext == RETURN, p["ticker"].astext == symbol)))
    for (start, end), references in sorted(pairs.items()):
        key = return_key(symbol, start, end)
        if key in known:
            continue
        a, b = valid[start], valid[end]
        await save_evidence(db, dict(kind=RETURN, key=key, ticker=symbol, at=now.isoformat(),
            source="yfinance daily close and adjusted close", start=str(start), end=str(end),
            entry=[a["close"], a["adj_close"]], exit=[b["close"], b["adj_close"]],
            references={str(d): valid[d]["close"] for d in references if d in valid}))


async def return_receipts(db, names):
    p = Evidence.payload
    records = await db.scalars(select(Evidence).where(
        p["kind"].astext == RETURN, p["ticker"].astext.in_(names | {POLICY["benchmark"]})))
    return {r.payload["key"]: dict(r.payload, id=r.id) for r in records}


def action_comparison(action, held, stock):
    """One hypothetical dollar. Mark remaining shares to market without selling."""
    cost = POLICY["one_way_cost"]
    if DIRECTION[action] > 0:
        # For an add, the old position is unchanged on each side and cancels.
        return dict(change="add" if held else "enter", baseline=0., proposed=(1 + stock)/(1 + cost) - 1)
    if not held or DIRECTION[action] == 0:
        return None
    fraction = .5 if action == "REDUCE" else 1.
    return dict(change="trim half" if fraction < 1 else "exit",
                baseline=stock, proposed=(1 - fraction) * stock - fraction * cost)


def frozen_grade(row, receipts, cutoff, months):
    """Replace any mature mutable mark. Preserve interim progress only before due."""
    record = row["decision"]
    day = publication_day(record)
    start = next_close(day + timedelta(days=1))
    due = _add_months(day, months)
    end = next_close(due)
    action = record["action"]
    clear = dict(correct=None, outcome=None, expected=None, entry=None, entry_price=None,
                 mark=None, mark_price=None, stock=None, spy=None, excess=None)
    row.update(due=due, scheduled_entry=start, scheduled_exit=end,
               target_hit=None, direction_hit=None, target_mark=None, target_error=None, actual_price=None)
    if row.get("distribution_review"):
        row.update(clear, reason="Verify distribution")
        return
    target_date = row.get("target_day")
    if row.get("target") and target_date and target_date > day:
        target_day = next_close(target_date)
        if target_date <= cutoff:
            mark = receipts.get(return_key(row["ticker"], start, target_day))
            close = (mark or {}).get("references", {}).get(str(row.get("reference_day")))
            price = row.get("reference")
            if not target_day:
                row["target_issue"] = "Exchange calendar unavailable"
            elif target_day > cutoff:
                row.pop("target_issue", None)
            elif not mark:
                row["target_issue"] = "Awaiting verified closing prices"
            elif not close or not numeric(price) or price <= 0 or abs(close / price - 1) > .005:
                row["target_issue"] = "Check original share basis"
            else:
                row.pop("target_issue", None)
                actual = mark["exit"][0]
                error = row["target"]/actual - 1
                row.update(target_source=mark["id"], target_mark=target_day,
                           actual_price=actual, target_error=error,
                           target_hit=abs(error) <= POLICY["target_tolerance"] + 1e-10,
                           direction_hit=(row["target"] - price) * (actual - price) > 0
                           if row["target"] != price else None)
    if not action or record["revision"] == "late":
        row.update(clear, reason="Late report" if record["revision"] == "late" else "No opinion")
        return
    if not start or not end:
        row.update(clear, reason="Exchange calendar pending")
        return
    if cutoff < end:
        if row.get("entry") != start and cutoff >= start:
            row.update(clear, reason="Missing entry close")
        else:
            row.update(correct=None, reason="Checkpoint pending" if cutoff >= start else "Waiting for next close")
        return
    row.update(clear)
    a = receipts.get(return_key(row["ticker"], start, end))
    b = receipts.get(return_key(POLICY["benchmark"], start, end))
    if not a or not b:
        missing = " and ".join(k for k, leg in ((row["ticker"], a), ("SPY", b)) if not leg)
        row.update(reason=f"Missing {missing} closing prices")
        return
    stock = a["exit"][1] / a["entry"][1] - 1
    spy = b["exit"][1] / b["entry"][1] - 1
    excess = stock - spy
    direction = DIRECTION[action]
    band = POLICY["band"] + 1e-10
    actual = 1 if excess > band else -1 if excess < -band else 0
    row.update(entry=start, entry_price=a["entry"][0], mark=end, mark_price=a["exit"][0],
               stock=stock, spy=spy, excess=excess, correct=direction == actual, reason="Checkpoint complete",
               outcome={-1: "lagged SPY", 0: "finished within the SPY band", 1: "beat SPY"}[actual],
               expected={-1: "underperformance", 0: "a result near SPY", 1: "outperformance"}[direction],
               outcome_sources=[a["id"], b["id"]],
               proposal=action_comparison(action, record["held"], stock))


def select_primary(rows):
    """Reserve non-overlapping windows before considering outcomes, including gaps."""
    through = {}
    targets = {}
    for r in sorted((r for r in rows if r.get("decision")),
                    key=lambda r: (r["decision"]["registered"], r["decision"]["report_id"])):
        decision = r["decision"]
        if not decision["action"] or decision["revision"] not in ("first", "changed"):
            continue
        key = (r["ticker"], r["author"])
        start = r["scheduled_entry"]
        if not start:
            r["calendar_pending"] = True
            continue
        # Keep targets on their own horizon, regardless of the selected rating checkpoint.
        if r.get("target") and r.get("target_day") and r["target_day"] > start:
            if key not in targets or start > targets[key]:
                target_end = next_close(r["target_day"])
                if target_end:
                    r["primary_target"] = True
                else:
                    r["target_calendar_pending"] = True
                targets[key] = target_end or r["target_day"] + timedelta(days=6)
        if key not in through or start > through[key]:
            if r["scheduled_exit"]:
                r["primary"] = True
            else:
                r["calendar_pending"] = True
            through[key] = r["scheduled_exit"] or r["due"] + timedelta(days=6)


def _mean(values):
    return fmean(values) if values else None


def _outcomes(rows):
    graded = [r for r in rows if r.get("correct") is not None]
    proposals = [r["proposal"] for r in graded if r.get("proposal")]
    return dict(count=len(rows), graded=len(graded), hits=sum(r["correct"] for r in graded),
                stock=_mean([r["stock"] for r in graded]), spy=_mean([r["spy"] for r in graded]),
                excess=_mean([r["excess"] for r in graded]), proposals=len(proposals),
                unchanged=_mean([p["baseline"] for p in proposals]),
                changed=_mean([p["proposed"] for p in proposals]),
                lift=_mean([p["proposed"]-p["baseline"] for p in proposals]))


def scorecard(rows, authors, cutoff):
    by_author = {}
    matched = defaultdict(set)
    for r in rows:
        if r.get("primary") and r.get("correct") is not None:
            matched[r["key"], r["entry"], r["mark"]].add(r["author"])
    for author in authors:
        history = [r for r in rows if r["author"] == author]
        tracked = [r for r in history if r.get("registered_request")]
        captured = [r for r in tracked if r.get("decision")]
        distinct = [r for r in captured if r["decision"]["revision"] in ("first", "changed")]
        selected = [r for r in distinct if r.get("primary")]
        awaiting_calendar = sum(bool(r.get("calendar_pending")) for r in distinct)
        ungraded = [r for r in selected if r.get("correct") is None]
        pending = [r for r in ungraded if (r.get("scheduled_exit") or r["due"]) > cutoff]
        pairs = [r for r in selected if r.get("correct") is not None and
                 len(matched[r["key"], r["entry"], r["mark"]]) == len(authors)]
        targets = [r for r in distinct if r.get("primary_target")]
        priced = [r for r in targets if r.get("target_hit") is not None]
        actions = sorted({r["decision"]["action"] for r in selected})
        by_author[author] = dict(
            **_outcomes(selected), requested=len(tracked), published=len(captured),
            failed=sum(r["status"] in ("failed", "incomplete") for r in tracked),
            history=len(history) - len(tracked), repeats=sum(r["decision"]["revision"] == "unchanged" for r in captured),
            late=sum(r["decision"]["revision"] == "late" for r in captured),
            abstained=sum(not r["decision"]["action"] for r in distinct),
            overlapping=sum(bool(r["decision"]["action"]) for r in distinct) - len(selected) - awaiting_calendar,
            calendar_pending=awaiting_calendar,
            target_calendar_pending=sum(bool(r.get("target_calendar_pending")) for r in distinct),
            pending=len(pending), gaps=len(ungraded)-len(pending),
            tickers=len({r["ticker"] for r in selected}), matched=len(pairs),
            matched_hits=sum(r["correct"] for r in pairs),
            targets=len(targets), priced=len(priced), target_hits=sum(r["target_hit"] for r in priced),
            mae=_mean([abs(r["target_error"]) for r in priced]),
            actions={action: _outcomes([r for r in selected if r["decision"]["action"] == action])
                     for action in actions})
    return dict(author=by_author, policy=POLICY)
