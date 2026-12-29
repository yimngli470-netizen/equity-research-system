"""Read-only Arena projections. No DB, market feed, or external inference."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.assessments import arena


def store(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def seal(path, previous, value):
    store(path/"result.json", value)
    sha = hashlib.sha256((path/"result.json").read_bytes()).hexdigest()
    entry = dict(previous=previous, hashes={"result.json":sha})
    store(path/"seal.json", entry)
    return arena.digest(entry)


def account(dates, equity):
    return dict(cash=equity[-1], last_session=dates[-1], positions={}, events=[], pending=[],
                slippage=0., fees=0., realized_pnl=0., dividends=0., trades=[],
                history=[dict(session=d,equity=v,cash=v,gross_fraction=0.) for d,v in zip(dates,equity)])


class ArenaView(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root/"arena-013"
        self.reg = dict(first="2026-12-15", models=dict(astra="a",opus="o"), rules=dict(initial_cash=100000),
                        study="arena-013")
        self.days = ["2026-12-15","2026-12-16","2026-12-17","2026-12-18"]
        self.at = dict(status="failed", at="2026-12-15T23:00:00Z", report=None, searches=0,
                       orders=[], checks=[], usage={"private":True})
        self.head = arena.digest(self.reg)
        self.recorded = []
        root = patch.object(arena, "ROOT", self.root)
        root.start()
        self.addCleanup(root.stop)

    def publish(self, n, books=arena.BOOKS):
        store(self.folder/"manifest.json", self.reg)
        while len(self.recorded)<n:
            i = len(self.recorded)+1
            day = self.days[i]
            result = dict(day=day, session=self.days[i-1], eligible=5000,
                          accounts={k:account(self.days[:i],[100000,105000,90000][:i]) for k in books},
                          managers={k:self.at for k in arena.MANAGERS})
            self.head = seal(self.folder/"days"/day,self.head,result)
            self.recorded.append(day)
        store(self.folder/"dashboard.json",dict(head=self.head, verified="today",days=self.recorded,missed=[]))
        return arena.view()

    def test_absent_registered_pending_and_private(self):
        self.assertEqual(arena.view()["phase"],"inactive")
        self.assertFalse(self.folder.exists())
        self.assertEqual(self.publish(0)["phase"],"waiting")
        result = self.publish(1)
        self.assertEqual(result["phase"],"running")
        self.assertIsNone(result["books"]["astra"]["returns"])
        self.assertNotIn("private",json.dumps(result))
        self.assertEqual(result["comparison"],{})

    def test_correction_is_part_of_first_day_and_linked_to_next(self):
        self.publish(1)
        first = self.folder/"days"/self.days[1]
        revised = arena.read(first/"result.json")
        revised["managers"]["opus"]["status"] = "accepted"
        revised["launch_correction"] = dict(at="2026-12-15T23:20:00Z",astra_recovery=False)
        correction = self.folder/"launch-receipt"
        self.head = seal(correction,self.head,revised)
        self.assertEqual(arena.view()["phase"], "unavailable")
        view = self.publish(2)
        self.assertEqual(len(view["reviews"]), 2)
        self.assertEqual(view["reviews"][0]["managers"]["opus"]["status"], "accepted")
        self.assertFalse(view["reviews"][0]["launch_correction"]["astra_recovery"])
        self.assertIsNone(view["reviews"][1]["launch_correction"])
        store(correction/"result.json",{})
        self.assertEqual(arena.view()["phase"], "unavailable")

    def test_post_close_correction_does_not_create_a_review(self):
        self.publish(2)
        path = self.folder/"dec17-average"
        books = {k:account(self.days[:3],[100000,105000,90000]) for k in arena.BOOKS}
        checks = [dict(symbol="U"+str(i),quantity=5,price=101.,status="assumed") for i in range(10)]
        books["astra"]["events"] = [dict(c,kind="buy_fill",session=self.days[2],method="session_average")
                                     for c in checks]
        note = dict(session=self.days[2],recorded_at="2026-12-17T22:01:00Z",original_error="Malformed citation",
                    minutes=390,method="session_average")
        amended = dict(accounts=books, astra=dict(self.at,status="assumed",checks=checks),
                       average_execution=note, protocol="private")
        self.head = seal(path,self.head,amended)
        self.assertEqual(arena.view()["phase"], "unavailable")
        view = self.publish(2)
        self.assertEqual(view["dates"], self.days[:3])
        self.assertEqual(len(view["reviews"]),2)
        self.assertEqual(view["reviews"][-1]["managers"]["astra"]["status"],"assumed")
        self.assertEqual(view["books"]["astra"]["fills"],10)
        self.assertNotIn("private",json.dumps(view))
        self.assertEqual(self.publish(3)["reviews"][1]["average_execution"]["minutes"],390)
        store(path/"result.json",{})
        self.assertEqual(arena.view(),{"phase":"unavailable"})

    def test_unchanged_history_and_broken_receipt(self):
        result = self.publish(3)
        self.assertAlmostEqual(result["books"]["opus"]["drawdown"],1-90000/105000)
        self.assertEqual(result, arena.view())
        (self.folder/"days"/self.days[1]/"result.json").write_text("{}")
        self.assertEqual(arena.view(), {"phase":"unavailable"})

    def test_rebase_and_common_window(self):
        self.publish(3)
        control = self.root/"forward-010"
        store(control/"manifest.json", dict(rules=dict(universe={"AAPL":"XLK"})))
        days = ["2026-12-14"] + self.days[:2]
        state = account(days,[100000,90000,99000])
        seal(control/"days"/self.days[2],"parent",dict(accounts={"ai":state,"spy":state}))
        book = dict(equity=99000,curve=[[r["session"],r["equity"]] for r in state["history"]],
                    fees=0.,modeled_slippage=0.,pending=[],trades=[],closed_trades=0,
                    holdings=[],max_drawdown=.1,mean_close_exposure=0.)
        paper = dict(verified="today",through=days[-1],reviews=[dict(review=self.days[2])],
                     forward={"ai":book,"spy":book})
        store(self.root/"dashboard.json",paper)
        results = arena.view()
        self.assertEqual(results["common"],self.days[:2])
        peers = results["comparison"]
        self.assertNotIn("house",peers)
        self.assertAlmostEqual(peers["technical"]["returns"],.10)
        self.assertEqual(peers["technical"]["drawdown"],0.)
        self.assertAlmostEqual(peers["astra"]["returns"],.05)
        self.assertAlmostEqual(results["books"]["astra"]["returns"],-.1)
        paper["forward"]["ai"]["equity"]=1
        store(self.root/"dashboard.json",paper)
        self.assertEqual(arena.view()["comparison"],{})
        self.assertEqual(arena.view()["phase"],"running")

    def test_required_marks_and_anchor_costs(self):
        dates = self.days[:3]
        state = account(dates,[100000,101000,103000])
        state["events"] = [dict(kind="buy_fill",session=d,quantity=10,price=100.) for d in dates]
        self.assertEqual(arena.measure(state,dates)["fills"],2)
        broken = deepcopy(state)
        del broken["history"][1]
        with self.assertRaises(ValueError):
            arena.measure(broken,dates)

    def test_manager_only_views_ignore_missing_corrupt_stale_or_unrelated_books(self):
        self.reg["scope"] = "managers"
        self.head = arena.digest(self.reg)
        v = self.publish(3, arena.MANAGERS)
        self.assertEqual(set(v["books"]), set(arena.MANAGERS))
        self.assertEqual(v["phase"], "running")
        for key in ("spy", "qqq"):
            data = dict(symbol=key.upper(), manager_head=self.head,
                        account=account(self.days[:3], [100000, 100100, 101000]))
            store(self.folder/"indexes"/key/"dashboard.json", dict(record=data, digest=arena.digest(data)))
        v = arena.view()
        self.assertEqual(set(v["books"]), set(arena.BOOKS))
        self.assertAlmostEqual(v["books"]["spy"]["returns"], .01)
        store(self.root/"dashboard.json", {"verified":"today","reviews":[{"review":self.days[3]}],
                                           "through":self.days[2]})
        store(self.root/"forward-010"/"manifest.json", {"rules":{"universe": ["unknown"]}})
        stale = dict(symbol="SPY", manager_head="earlier", account=data["account"])
        for value in ({"record":stale,"digest":arena.digest(stale)}, {}, {"record":data,"digest":"changed"}):
            store(self.folder/"indexes"/"spy"/"dashboard.json", value)
            result = arena.view()
            self.assertEqual(set(result["books"]), {"astra", "opus", "qqq"})
            for k in ("managers","reviews","head","dates"):
                self.assertEqual(result[k], v[k])
            self.assertEqual(result["comparison"], {})
        store(self.folder/"days"/self.days[3]/"result.json", {})
        self.assertEqual(arena.view(), {"phase":"unavailable"})

    def test_separation_links_old_accounts_to_only_the_two_managers(self):
        v = self.publish(2)
        note = dict(after=self.days[2], through=self.days[1], previous=self.head,
                    protocol=dict(self.reg, scope="managers"))
        store(self.folder/"independent.json",dict(record=note,digest=arena.digest(note,ascii_only=True)))
        self.assertEqual(arena.view(), {"phase":"unavailable"})
        self.head = arena.digest(note)
        linked = self.publish(2)
        self.assertEqual(linked["managers"], v["managers"])
        self.assertEqual(set(linked["books"]), set(arena.MANAGERS))
        view = self.publish(3, arena.MANAGERS)
        self.assertEqual(view["phase"], "running")
        self.assertEqual(view["dates"], self.days[:3])
        store(self.folder/"independent.json",dict(record=dict(note,previous="changed"),
                                                  digest=arena.digest(note,ascii_only=True)))
        self.assertEqual(arena.view(), {"phase":"unavailable"})

    def test_portfolio_dates_and_independent_receipt_validation(self):
        self.reg["scope"] = "managers"
        self.head = arena.digest(self.reg)
        self.publish(2,arena.MANAGERS)
        parent, day, last = self.head, self.days[3], self.days[2]
        link = dict(after=self.days[2], previous=parent, protocol=self.reg)
        store(self.folder/"portfolios.json", dict(record=link,digest=arena.digest(link,ascii_only=True)))
        origin = arena.digest(link)
        rows = {k:dict(head=arena.digest(dict(previous=origin,manager=k)), through=self.days[1],
                       last_review=self.days[1], days=[], missed=[]) for k in arena.MANAGERS}

        def add(k):
            path = self.folder/"portfolios"/k/"days"/day
            value = dict(day=day, session=last, eligible=5500,
                         accounts={k:account(self.days[:3],[100000,105000,90000])},
                         managers={k:dict(self.at,status="accepted")})
            rows[k] = dict(head=seal(path,rows[k]["head"],value),days=[day],through=last,
                           last_review=last,missed=[])

        def view():
            head = arena.digest(dict(previous=origin,heads={k:v["head"] for k,v in rows.items()}))
            store(self.folder/"dashboard.json", dict(head=head,verified="today",days=self.recorded,
                                                   missed=[],parent=parent,portfolios=rows))
            return arena.view()

        add("opus")
        rows["astra"]["gap"] = last
        v = view()
        self.assertEqual(v["dates"], self.days[:2])
        self.assertEqual(v["books"]["opus"]["equity"],105000)
        self.assertEqual(v["managers"]["opus"]["latest"]["equity"],90000)
        self.assertEqual(v["reviews"][-1]["managers"]["astra"]["status"], "no_review")
        self.assertEqual(v["portfolios"]["astra"]["gap"],last)
        self.assertEqual(v["portfolios"]["opus"]["head"],rows["opus"]["head"])
        add("astra")
        self.assertEqual(view()["dates"],self.days[:3])
        store(self.folder/"portfolios"/"astra"/"days"/day/"result.json",{})
        v = view()
        self.assertEqual(v["phase"],"running")
        self.assertTrue(v["portfolios"]["astra"]["unavailable"])
        self.assertNotIn("astra",v["books"])
        self.assertEqual(v["books"]["opus"]["equity"],90000)

    def test_intraday_reviews_are_independent_and_rank_only_closed_equity(self):
        self.reg["scope"] = "managers"
        self.head = arena.digest(self.reg)
        self.publish(2,arena.MANAGERS)
        link = dict(after=self.days[2], previous=self.head, protocol=self.reg)
        def receipt(file, record):
            store(self.folder/file, dict(record=record, digest=arena.digest(record, ascii_only=True)))
        receipt("portfolios.json", link)
        origin = arena.digest(link)
        old = {k:arena.digest(dict(previous=origin,manager=k)) for k in arena.MANAGERS}
        note = dict(heads=old, previous=arena.digest(dict(previous=origin,heads=old)), first=self.days[2],
                    policy=dict(reviews_et=["1030","1430"], max_age_seconds=60, expires_seconds=90), protocol=self.reg)
        receipt("intraday.json",note)
        rows = {k:dict(head=arena.digest(dict(previous=v,intraday=arena.digest(note),manager=k)),
                       through=self.days[1], last_review=self.days[1], days=[], slots=[], missed=[])
                for k,v in old.items()}

        def view():
            head = arena.digest(dict(previous=origin,heads={k:v["head"] for k,v in rows.items()}))
            store(self.folder/"dashboard.json",dict(head=head,verified="today",days=self.recorded,
                                                   missed=[],parent=self.head,portfolios=rows))
            return arena.view()

        def record(name, slot, opus_model=None):
            session = self.days[2]
            key = session+"-"+slot
            path = self.folder/"portfolios"/name/"sessions"/key
            state = account(self.days[:2],[100000,105000])
            state.update(last_session=session,cash=108000)
            r = rows[name]
            managers = {}
            if slot == "close":
                state = account(self.days[:3],[100000,105000,106000])
                r["through"] = session
            else:
                managers[name] = dict(self.at,status="accepted")
                r.update(last_review=session,last_slot=slot)
            r["head"] = seal(path,r["head"],dict(session=session, slot=slot, eligible=5500,
                                                  accounts={name:state},managers=managers))
            if opus_model:
                job = dict(author="opus", model=opus_model, prompt="private")
                request = path/"opus/request.json"
                store(request, dict(record=job, digest=arena.digest(job, ascii_only=True)))
                signed = arena.read(path/"seal.json")
                signed["hashes"]["opus/request.json"] = hashlib.sha256(request.read_bytes()).hexdigest()
                store(path/"seal.json", signed)
                r["head"] = arena.digest(signed)
            r["slots"].append(key)
            return path

        self.assertNotIn("entry_policy", view()["intraday"])
        old_heads = {k:v["head"] for k,v in rows.items()}
        change = dict(protocol=self.reg, heads=old_heads,
                      previous=arena.digest(dict(previous=origin,heads=old_heads)),
                      first=note["first"], policy=dict(note["policy"], entry_policy="purchase-case-v1"))
        receipt("purchase-policy.json", change)
        for k,v in rows.items():
            v["head"] = arena.digest(dict(previous=old_heads[k],purchase_policy=arena.digest(change),manager=k))
        self.assertEqual(view()["intraday"]["entry_policy"],"purchase-case-v1")
        receipt("purchase-policy.json",dict(change, previous="wrong head"))
        self.assertEqual(view()["phase"],"unavailable")
        receipt("purchase-policy.json",change)
        record("astra","1030")
        record("opus","1030","claude-opus-5-6")
        afternoon = record("astra","1430")
        v = view()
        self.assertEqual([r["slot"] for r in v["reviews"][-2:]],["1030","1430"])
        self.assertEqual(v["reviews"][-1]["managers"]["opus"]["status"],"no_review")
        self.assertEqual(v["models"]["opus"],"claude-opus-5-6")
        self.assertEqual(v["reviews"][-2]["managers"]["opus"]["model"],"claude-opus-5-6")
        self.assertEqual(v["reviews"][0]["managers"]["opus"]["model"],self.reg["models"]["opus"])
        self.assertEqual(v["managers"]["astra"]["current"]["equity"],108000)
        self.assertEqual(v["books"]["astra"]["equity"],105000)
        self.assertNotIn("private",json.dumps(v))
        record("astra","close")
        self.assertEqual(view()["dates"][-1],self.days[1])
        record("opus","close")
        v = view()
        self.assertEqual(v["dates"][-1],self.days[2])
        self.assertEqual(v["books"]["astra"]["equity"],106000)
        self.assertNotIn("current",v["managers"]["astra"])
        self.assertNotIn("research_max_age_seconds",v["intraday"])
        heads = {k:r["head"] for k,r in rows.items()}
        pricing = dict(heads=heads,previous=arena.digest(dict(previous=origin,heads=heads)),
                       through=self.days[2],after=self.days[2]+"-close",effective=self.days[3],
                       policy=dict(research_max_age_seconds=900,max_age_seconds=60,expires_seconds=90))
        receipt("review-quotes.json",pricing)
        self.assertEqual(view()["intraday"]["research_max_age_seconds"],900)
        self.assertEqual(view()["intraday"]["review_quotes_effective"],self.days[3])
        self.assertEqual(view()["intraday"]["max_age_seconds"],60)
        receipt("review-quotes.json",dict(pricing,policy=dict(pricing["policy"],max_age_seconds=900)))
        self.assertEqual(view()["phase"],"unavailable")
        receipt("review-quotes.json",pricing)
        store(afternoon/"result.json",{})
        self.assertEqual(set(view()["managers"]),{"opus"})

    def test_unsealed_model_label_rejected(self):
        job = dict(author="opus",model="claude-opus-5-6")
        store(self.folder/"opus/request.json", dict(record=job,digest=arena.digest(job)))
        with self.assertRaises(ValueError):
            arena.opus_request_model(self.folder, {"hashes":{"opus/request.json":"changed"}})
