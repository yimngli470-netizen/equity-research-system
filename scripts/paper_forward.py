"""Prospective technical paper ledger. Uses the adjacent stock-knowledge-pipeline
library for read-only candles, accounting and market rules. Never invokes an old
tick, writes its files, or contacts a brokerage order endpoint.

Run on the Mac with python3 scripts/paper_forward.py tick, then verify. The
published dashboard is a derivative. Only sealed session directories are state.
"""
import argparse
import fcntl
import hashlib
import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path
import shutil
import statistics
import sys
import tempfile
from zoneinfo import ZoneInfo

APP = Path(__file__).resolve().parents[1]
LAB = Path(os.environ.get("STOCK_KNOWLEDGE_PIPELINE", APP.parent / "stock-knowledge-pipeline"))
ROOT = APP / "backend/config/research/paper"
RUN = ROOT / "forward-010"
sys.path[:0] = [str(LAB / "scripts"), str(APP / "backend/app/llm")]
import astra_host as model
import qualify_replay_data as cal
import paper_pilot_engine as eng
import paper_pilot as base
import paper_pilot_closeout as source
from paper_pilot_data import now, digest, write_once

NY = ZoneInfo("America/New_York")
ARMS = ("ai", "core", "random", "spy")
SEEDS = 32
FIRST = "2026-12-14"
# https://www.nyse.com/trade/hours-calendars . Extend only this standalone process.
HOLIDAYS = cal.HOLIDAYS | set("""
2027-01-01 2027-01-18 2027-02-15 2027-03-26 2027-05-31 2027-06-18 2027-07-05
2027-09-06 2027-11-25 2027-12-24 2028-01-17 2028-02-21 2028-04-14 2028-05-29
2028-06-19 2028-07-04 2028-09-04 2028-11-23 2028-12-25
""".split())


def sessions(start, end):
    day, limit = map(date.fromisoformat, (start, end))
    if not date(2025, 1, 1) <= day < limit <= date(2029, 1, 1):
        raise ValueError("Extend the reviewed exchange calendar before continuing")
    out = []
    while day < limit:
        if day.weekday() < 5 and day.isoformat() not in HOLIDAYS:
            out.append(day.isoformat())
        day += timedelta(days=1)
    return out


def activate():
    for module in (cal, source, eng, base):
        module.expected_sessions = sessions
    cal.EARLY_CLOSES = cal.EARLY_CLOSES | {"2027-11-26", "2028-07-03", "2028-11-24"}


def read(p):
    return json.loads(p.read_text())


def checksum(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def settings():
    old = read(source.PARENT / "config.json")
    cfg = {k: old[k] for k in """commission_per_share context_symbols cooldown_sessions
    entry_cap_atr gross_fraction holding_sessions initial_cash max_positions minimum_commission
    momentum_lookback momentum_skip portfolio_risk_fraction position_fraction risk_fraction
    sector_fraction shortlist_size slippage_bps stop_atr universe warmup_calendar_days""".split()}
    # Open-ended until a separately approved stop. Calendar checks fail closed.
    return dict(cfg, id="technical-010", model=model.INDEPENDENT_MODEL,
                first_review_session=FIRST, first_session="2026-12-11",
                last_entry_session="9999-12-30", last_accounting_session="9999-12-31",
                random_seed="technical-010-0", random_controls=SEEDS)


def manifest():
    paths = [Path(__file__), Path(model.__file__), source.AMENDMENT, source.PARENT / "config.json"]
    paths += [LAB / "scripts" / (name + ".py") for name in
              ("paper_pilot", "paper_pilot_closeout", "paper_pilot_data", "paper_pilot_data_v5",
               "paper_pilot_engine", "qualify_replay_data", "integrated_replay_context",
               "download_robinhood_history", "robinhood_data_client")]
    return {"rules": settings(), "source": {p.name: checksum(p) for p in paths},
            "prior": checksum(source.DEFAULT_RUN / "result.json")}


def initialize():
    path = RUN / "manifest.json"
    current = manifest()
    if path.exists():
        if read(path) != current:
            raise ValueError("Forward strategy or data library changed. Review before collection.")
    elif not (RUN / "days").exists():
        source.verified_runtime(read(source.AMENDMENT)["runtime"])
        write_once(path, current)
    else:
        raise ValueError("Missing run registration")
    return current


def request(packet):
    enum = packet["decision_symbols"]
    schema = {"type": "object", "required": ["decisions"], "additionalProperties": False,
              "properties": {"decisions": {"type": "array", "items": {
                  "type": "object", "additionalProperties": False,
                  "required": ["symbol", "action", "thesis"],
                  "properties": {"symbol": {"type": "string", "enum": enum},
                                 "action": {"type": "string", "enum": ["buy", "hold", "sell", "looking"]},
                                 "thesis": {"type": "string"}}}}}}
    return {"kind": "technical-paper-v1", "model": model.INDEPENDENT_MODEL, "effort": model.EFFORT,
            "schema": schema, "prompt": {"assignment": (
                "Review this paper-only long portfolio over the next 2–4 weeks using only the supplied "
                "completed candles, trend, relative strength, volume, indicators and portfolio. No outside "
                "facts or tools. Give exactly one decision per decision_symbol. For each holding hold or sell. "
                "Sell every forced_sell. Buy or keep looking for each unheld candidate. Explain the main "
                "evidence and what would invalidate it in one short thesis. No order sizes or real orders. "
                "Next opening only. Costs, gap cap, stops, time exits and all sizing are mechanical."),
                "observations": packet}}


def assess(folder, packet, deadline):
    if not packet["decision_symbols"]:
        return [], "no_candidates", None
    if (deadline - eng.stamp(now())).total_seconds() < 630:
        return None, "insufficient_time", None
    job = request(packet)
    key = model.digest(job)
    dest = folder / "jobs" / key
    dest.mkdir(parents=True)
    model.publish(dest / "request.json", job)
    try:
        model.run_job(folder, key, shutil.which("codex") or "codex")
        result = model.load(dest / "response.json")
        if (result["job_id"], result["model"], result["auth"], result["accepted_tool_calls"]) != (
                key, job["model"], "ChatGPT", 0):
            raise ValueError("Unexpected analyst identity or tool use")
        decisions = result["answer"]["decisions"]
        if sorted(x["symbol"] for x in decisions) != sorted(packet["decision_symbols"]):
            raise ValueError("Decision set does not match packet")
        acts = {x["symbol"]: x["action"] for x in decisions}
        if any(acts[s] != "sell" for s in packet["forced_sells"]) or any(not d["thesis"].strip() for d in decisions):
            raise ValueError("Missing exit or explanation")
        return decisions, "accepted", result["usage"]
    except Exception as e:
        write_once(folder / "analyst-failure.json", {"at": now(), "error": str(e)[:600]})
        return None, "failed", None


def accounts(cfg):
    return {a: eng.new_account(cfg) for a in (*ARMS, *(f"seed{i}" for i in range(1, SEEDS)))}


def propose(current, prices, cfg, stamp):
    features = prices["features"]
    picks = eng.shortlist(features, cfg, prices["session"])
    states = dict(current)
    for arm, state in current.items():
        if arm == "spy":
            if not state["positions"]:
                states[arm] = eng.submit(state, [{"symbol": "SPY", "action": "buy", "thesis": "Passive"}],
                                         features, cfg, stamp, ["SPY"], passive=True)
            continue
        eligible = [] if arm == "ai" else picks
        if arm == "random" or arm.startswith("seed"):
            seed = arm[4:] if arm.startswith("seed") else "0"
            eligible = eng.shortlist(features, dict(cfg, random_seed="technical-010-" + seed),
                                     prices["session"], random=True)
        orders = eng.mechanical_decisions(state, eligible, features, cfg)
        states[arm] = eng.submit(state, orders, features, cfg, stamp, eligible)
    return states, picks


def audit(states, cfg):
    for acc in states.values():
        eng.audit_event_cash(acc, cfg)
        eng.account_summary(acc, cfg)
        for order in acc["pending"]:
            if (order["activation_session"] != eng.next_session(acc["last_session"]) or
                    eng.stamp(order["committed_at"]) >= eng.stamp(cal.session_times(order["activation_session"])["market_open_utc"])):
                raise ValueError("Invalid next-open instruction")


def files(folder):
    return {str(f.relative_to(folder)): checksum(f) for f in sorted(folder.rglob("*"))
            if f.is_file() and f.name not in {"seal.json", ".DS_Store"}}


def verify(reg):
    previous, prior, reviews = digest(reg), None, []
    for path in sorted((RUN / "days").glob("????-??-??")):
        seal = read(path / "seal.json")
        if seal != {"previous": previous, "hashes": files(path)}:
            raise ValueError("Ledger chain or captured evidence changed on " + path.name)
        result = read(path / "result.json")
        if (result["review"] != path.name or eng.next_session(result["session"]) != path.name
                or (prior and result["session"] <= prior["session"])):
            raise ValueError("Invalid signal or review sequence")
        if eng.stamp(result["committed"]) >= eng.stamp(cal.session_times(path.name)["market_open_utc"]):
            raise ValueError("Late decision receipt")
        previous = digest(seal)
        reviews.append({k: result[k] for k in ("review", "session", "status", "picks", "decisions", "gaps")})
        prior = result
    if prior:
        audit(prior["accounts"], reg["rules"])
    return previous, prior, reviews


def tick(reg, previous, prior):
    cfg = reg["rules"]
    clock = datetime.now(NY)
    today = clock.date().isoformat()
    tomorrow = (clock.date() + timedelta(days=1)).isoformat()
    if today < FIRST or not sessions(today, tomorrow):
        return "outside_schedule"
    if (RUN / "days" / today).exists():
        return "already_recorded"
    if (RUN / "attempts" / today).exists():
        return "attempt_already_recorded"
    if (clock.hour, clock.minute) < (8, 30) or (clock.hour, clock.minute) >= (9, 30):
        return "outside_review_window"
    if any((RUN / "attempts").glob("*/revision.json")):
        raise RuntimeError("Booked observations changed. Review before resuming.")
    if any((RUN / "attempts").glob("*/decision-started.json")):
        raise RuntimeError("Unsealed decision requires review")
    deadline = eng.stamp(cal.session_times(today)["market_open_utc"])
    session = sessions((clock.date() - timedelta(days=14)).isoformat(), today)[-1]
    attempt = RUN / "attempts" / today
    attempt.mkdir(exist_ok=False, parents=True)
    try:
        binary = source.verified_runtime(read(source.AMENDMENT)["runtime"])
        prices = source.collect(attempt, session, cfg, binary)
        if prices["gaps"] or set(prices["features"]) != set(cfg["universe"]) | set(cfg["context_symbols"]):
            raise ValueError("Incomplete data: " + str(prices["gaps"])[:500])
        if prior:
            oldest = prices["raw_bars"]["SPY"][0]["session"]
            if oldest > prior["session"]:
                raise ValueError("Cannot verify nonoverlapping capture window")
            checks = {s: {d: v for d, v in records.items() if d >= oldest}
                      for s, records in prior["booked_observations"].items()}
            try:
                base.verify_booked({"booked_observations": checks}, prices)
            except eng.PaperError:
                write_once(attempt / "revision.json", {"at": now()})
                raise
        state = base.advance_accounts(prior["accounts"] if prior else accounts(cfg), prices, cfg)
        audit(state, cfg)
    except Exception as exc:
        write_once(attempt / "failure.json", {"at": now(), "error": str(exc)[:600]})
        raise
    if eng.stamp(now()) >= deadline - timedelta(seconds=30):
        return "late_collection"
    committed = now()
    fallback, picks = propose(state, prices, cfg, committed)
    packet, _ = base.make_packet(prices, dict(articles={}, earnings={}, frozen_at=committed, gaps={}),
                                 state["ai"], picks, cfg)
    write_once(attempt / "decision-started.json", {"packet": packet, "committed": committed,
               "intents": {a: s["pending"] for a, s in fallback.items()}})
    if eng.stamp(now()) >= deadline:
        raise RuntimeError("Mechanical commit crossed the opening")
    decisions, status, usage = assess(attempt, packet, deadline)
    if decisions:
        try:
            at = now()
            updated = eng.submit(state["ai"], decisions, prices["features"], cfg, at, picks)
            if eng.stamp(now()) >= deadline:
                raise ValueError("Late response")
            fallback["ai"] = updated
            committed = at
        except Exception as exc:
            write_once(attempt / "rejection.json", {"error": str(exc)[:500], "at": now()})
            status, decisions = "rejected", None
    audit(fallback, cfg)
    if decisions and status == "accepted":
        # The order must be durably on disk before the opening, even if sealing takes longer.
        write_once(attempt / "accepted.json", {"orders": fallback["ai"]["pending"], "committed": committed})
        if eng.stamp(now()) >= deadline:
            raise RuntimeError("Commit crossed the opening. Review interrupted decision.")
    booked = {}
    for symbol, bars in prices["raw_bars"].items():
        actions = prices["actions"][symbol]
        booked[symbol] = {bar["session"]: digest({"bar": bar, "actions": [
            a for a in actions if a["session"] == bar["session"]]}) for bar in bars
            if bar["session"] >= (prior["accounts"]["ai"]["history"][0]["session"] if prior else session)}
    write_once(attempt / "result.json", dict(session=session, review=today, accounts=fallback,
               booked_observations=booked, committed=committed, picks=picks, status=status,
               gaps=prices["gaps"], decisions=decisions, usage=usage))
    write_once(attempt / "seal.json", {"previous": previous, "hashes": files(attempt)})
    dest = RUN / "days" / today
    dest.parent.mkdir(exist_ok=True)
    attempt.rename(dest)
    return "recorded"


def view(states, cfg):
    return {a: dict(eng.account_summary(states[a], cfg), curve=[
                    [v["session"], v["equity"]] for v in states[a]["history"]],
                    trades=states[a]["trades"], pending=states[a]["pending"],
                    holdings=list(states[a]["positions"])) for a in ARMS}


def dashboard(reg, last, reviews):
    cfg = reg["rules"]
    old = read(source.DEFAULT_RUN / "result.json")
    live = last["accounts"] if last else accounts(cfg)
    audit(live, cfg)
    controls = [eng.account_summary(state, cfg)["return_fraction"] for key, state in live.items()
                if key == "random" or key.startswith("seed")]
    ai = eng.account_summary(live["ai"], cfg)["return_fraction"]
    summary = dict(verified=now(), prior=view(old["accounts"], cfg), forward=view(live, cfg),
                   first=FIRST, reviews=reviews, through=last["session"] if last else None,
                   model=cfg["model"], controls=dict(n=len(controls), median=statistics.median(controls),
                   ahead=sum(v >= ai for v in controls)))
    with tempfile.NamedTemporaryFile("w", dir=ROOT, delete=False) as tmp:
        json.dump(summary, tmp, allow_nan=False)
    os.replace(tmp.name, ROOT / "dashboard.json")
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["init", "tick", "verify"])
    args = parser.parse_args()
    activate()
    RUN.mkdir(parents=True, exist_ok=True)
    with (RUN / "writer.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("in_progress")
            return
        reg = initialize() if args.command == "init" else read(RUN / "manifest.json")
        if reg != manifest():
            raise RuntimeError("Forward registration changed. Stop for review.")
        previous, last, reviews = verify(reg)
        status = args.command
        if status == "tick":
            status = tick(reg, previous, last)
            _, last, reviews = verify(reg)
        if any((RUN / "attempts").glob("*/decision-started.json")):
            raise RuntimeError("Unsealed decision requires review")
        summary = dashboard(reg, last, reviews)
        print(json.dumps(dict(status=status, verified=summary["verified"], through=summary["through"],
                              reviews=len(reviews), last=reviews[-1:] if reviews else [],
                              accounts={a: {k: v for k, v in state.items() if k not in ("curve", "trades")}
                                        for a, state in summary["forward"].items()})))


if __name__ == "__main__":
    main()
