"""House-entry and dual-entry paper portfolios. No new analyst calls or brokerage APIs."""
import argparse
from datetime import date, datetime, timedelta
import fcntl
import json
import os
from pathlib import Path
import tempfile
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler

import paper_methods as m
from paper_methods import f, require

ROOT = f.ROOT / "entries-012"
APP = Path(__file__).resolve().parents[1]/"backend"/"app"
BOOKS = ("house", "both")


class LocalOnly(HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("Unexpected redirect")


def cohort(day, universe):
    client = build_opener(ProxyHandler({}), LocalOnly())
    with client.open("http://localhost:3000/api/track-record/entry-study", timeout=12) as response:
        raw = json.load(response)
    require(raw["version"] == "entry-v1" and raw["coverage"]["day"] == day, "Unaligned house snapshot")
    return validate(raw["cohort"], day, universe)


def validate(rows, day, universe):
    require(set(rows) == set(universe), "Incomplete house universe")
    for row in rows.values():
        require(row["group"] in ("kept", "skipped", "missing"), "Invalid house classification")
        if row["group"] != "missing":
            age = (date.fromisoformat(day) - date.fromisoformat(row["as_of"])).days
            require(0 < age <= 35 and row["report"], "Future or stale assessment")
        if row["group"] == "kept":
            require(row["verdict"] in ("BUY", "STRONG_BUY"), "Inconsistent house buy")
    return rows


def proposals(states, prices, plain, rows, cfg, at):
    """House eligibility drives entries only. Both books use the same stop, trend and time exits."""
    eligible = sorted(s for s, v in rows.items() if v["group"] == "kept")
    technical = {d["symbol"]:d["action"] for d in (plain["decisions"] or [])} if plain["status"] == "accepted" else {}
    matches = [s for s in plain["picks"] if s in eligible and technical.get(s) == "buy"]
    features = prices["features"]
    out = {}
    for name, picks in (("house", eligible), ("both", matches)):
        state = states[name]
        decisions = f.eng.mechanical_decisions(state, picks, features, cfg)
        for row in decisions:
            s = row["symbol"]
            if row["action"] == "buy":
                row["thesis"] = name + " entry from report " + str(rows[s]["report"])
            elif name == "both" and row["action"] == "hold" and technical.get(s) == "sell":
                row.update(action="sell", reason="technical_sell")
        out[name] = f.eng.submit(state, decisions, features, cfg, at, picks)
    f.audit(out, cfg)
    return out


def step(day, previous, states, cfg, record=False):
    parent = f.RUN/"days"/day
    path = ROOT/("attempts" if record else "days")/day
    plain = f.read(parent/"result.json")
    prices = f.read(parent/"prices.json")
    require(day >= m.START and prices["session"] == plain["session"] and not prices["gaps"] and
            set(cfg["universe"]) <= set(prices["features"]), "Unmatched paper data")
    if not record:
        require(f.read(path/"seal.json") == dict(previous=previous, hashes=f.files(path)), "Changed study receipt")
    current = f.base.advance_accounts(states, prices, cfg)
    if record:
        rows, stamp = cohort(day, cfg["universe"]), f.now()
        if f.eng.stamp(stamp) >= m.opening(day) - timedelta(seconds=20):
            return None
    else:
        saved = f.read(path/"result.json")
        rows, stamp = validate(saved["cohort"], day, cfg["universe"]), saved["at"]
    require(f.eng.stamp(plain["committed"]) <= f.eng.stamp(stamp) < m.opening(day), "Invalid commitment time")
    out = proposals(current, prices, plain, rows, cfg, stamp)
    expected = dict(day=day, session=prices["session"], at=stamp, parent=f.digest(f.read(parent/"seal.json")),
                    cohort=rows, accounts=out)
    if record:
        path.mkdir(parents=True, exist_ok=False)
        f.write_once(path/"result.json", expected)
        require(f.eng.stamp(f.now()) < m.opening(day), "Late commitment. Preserve for review.")
        f.write_once(path/"seal.json", dict(previous=previous, hashes=f.files(path)))
        (ROOT/"days").mkdir(exist_ok=True)
        path.rename(ROOT/"days"/day)
        return step(day, previous, states, cfg)
    require(expected == saved, "House classifications, fills or paper balances disagree")
    return f.digest(f.read(path/"seal.json")), out, dict(day=day, at=stamp, cohort=rows,
        orders={k:v["pending"] for k,v in out.items()}, technical=plain["status"])


def run(command):
    parent = f.read(f.RUN/"manifest.json")
    require(parent == f.manifest(), "Control registration changed")
    for name in ("revision.json", "decision-started.json"):
        require(not any((f.RUN/"attempts").glob("*/"+name)), "Unresolved control transaction or revision")
    _, _, records = f.verify(parent)
    cfg = parent["rules"]
    latest = records[-1]["review"]
    clock = datetime.now(f.NY)
    day = clock.date().isoformat()
    initial = f.read(f.RUN/"days"/m.ANCHOR/"result.json")["accounts"]["ai"]
    require(initial["cash"] == cfg["initial_cash"] and not any(initial[k] for k in
            ("positions","pending","trades","events")), "Expected a flat opening book")
    reg = dict(study="entries-012", first=m.START, parent=f.digest(parent),
               opening=f.digest(f.read(f.RUN/"days"/m.ANCHOR/"seal.json")),
               source={p.name:f.checksum(p) for p in (Path(__file__), Path(m.__file__),
                       APP/"assessments/entry_study.py", APP/"decision/presentation.py")},
               comparison="Net results after costs, close exposure and peak drawdown versus 010 AI",
               order="House only by ticker. Joint buys by 010 shortlist rank. Shared risk exits, plus AI sells for joint.")
    manifest = ROOT/"manifest.json"
    if command == "register":
        require(day < m.START and latest == m.ANCHOR and not manifest.exists() and not (ROOT/"days").exists()
                and not (ROOT/"attempts").exists(), "Registration closed or already present")
        f.write_once(manifest, reg)
    require(f.read(manifest) == reg, "Entry policy drift")
    require(not any((ROOT/"attempts").glob("*")), "Incomplete entry transaction. Preserve for review.")
    head = f.digest(reg)
    states = {name:initial for name in BOOKS}
    reviews, last = [], m.ANCHOR
    for path in sorted((ROOT/"days").glob("????-??-??")):
        head, states, review = step(path.name, head, states, cfg)
        reviews.append(review)
        last = path.name
    result = "verified" if command != "tick" else "waiting_or_already_recorded"
    if command == "tick" and day == latest and day > last and (8,30) <= (clock.hour, clock.minute) < (9,30):
        tick = step(day, head, states, cfg, True)
        result = "late_collection"
        if tick:
            head, states, review = tick
            reviews.append(review)
            last, result = day, "recorded"
    plain = f.read(f.RUN/"days"/last/"result.json")["accounts"]["ai"]
    books = dict(states, plain=plain)
    require(all(v["last_session"] == plain["last_session"] for v in states.values()), "Mismatched portfolio dates")
    summary = dict(study=reg["study"], first=m.START, verified=f.now(), head=head, through=plain["last_session"],
                   last=reviews[-1]["day"] if reviews else None, behind=last != latest, control_review=latest,
                   missed=[r["review"] for r in records if m.START <= r["review"] < last
                           and r["review"] not in {x["day"] for x in reviews}],
                   books={k:dict(f.eng.account_summary(v,cfg), holdings=list(v["positions"]),
                       pending=v["pending"],trades=v["trades"],
                       curve=[[d["session"],d["equity"]] for d in v["history"]]) for k,v in books.items()},
                   reviews=reviews)
    with tempfile.NamedTemporaryFile("w",dir=ROOT,delete=False) as tmp:
        json.dump(summary, tmp, allow_nan=False)
    os.replace(tmp.name, ROOT/"dashboard.json")
    print(json.dumps(dict(status=result, last=summary["last"], behind=summary["behind"], through=summary["through"],
          missed=summary["missed"], head=head, accounts={k:[f.eng.account_summary(v,cfg),v["pending"]]
          for k,v in states.items()})))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["register", "tick", "verify"])
    command = parser.parse_args().command
    f.activate()
    if command == "register":
        ROOT.mkdir(exist_ok=True)
    with (f.RUN/"writer.lock").open("r") as control, (ROOT/"writer.lock").open("a") as lock:
        try:
            fcntl.flock(control, fcntl.LOCK_SH | fcntl.LOCK_NB)
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("in_progress")
        else:
            run(command)
