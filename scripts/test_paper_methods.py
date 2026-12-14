"""Entirely local synthetic control. No live ledger, subscription, prices or methods."""
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import paper_methods as m
import paper_entries as e

f = m.f


class TestMethods(unittest.TestCase):
    def setUp(self):
        f.activate()
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.clock = stack.enter_context(patch.object(m, "datetime"))
        stack.enter_context(patch.object(m, "ROOT", self.tmp/"methods"))
        stack.enter_context(patch.object(f, "RUN", self.tmp/"plain"))
        stack.enter_context(patch.object(e, "ROOT", self.tmp/"entries"))
        self.time = stack.enter_context(patch.object(f, "now"))
        self.ai = stack.enter_context(patch.object(f.model, "run_job", side_effect=self.simulated))
        self.cfg = f.settings()
        self.reg = {"study":"test"}
        self.refs = {name:"Test only" for name in m.EPISODES}
        self.days = {}
        self.control = f.eng.new_account(self.cfg)
        self.synthetic(m.ANCHOR,"2026-12-11")
        self.head, self.account, _ = m.replay(self.reg,self.cfg,self.refs,self.days)
        self.fake_late = False

    def synthetic(self, day, session):
        root = f.RUN/"days"/day
        t = day+"T13:35:00Z"
        self.clock.now.return_value = datetime.fromisoformat(day+"T08:35:00-05:00")
        self.time.return_value = t
        features = {s:dict(open=100.,close=100.,high=101.,low=99.,volume=10000,
                           sma200=95.,atr14=2.,momentum=.2) for s in [*self.cfg["universe"], "SPY"]}
        bars = {s:[dict(x, session=session, interpolated=False)] for s,x in features.items()}
        prices=dict(session=session,features=features,raw_bars=bars,adjusted_histories=bars,
                    actions={s:[] for s in bars},gaps={},indicator_parameters={})
        self.control=f.base.advance_accounts({"a": self.control},prices,self.cfg)["a"]
        picks=[] if day==m.ANCHOR else ["AAPL"]
        packet,_=f.base.make_packet(prices,dict(articles={},earnings={},frozen_at=t,gaps={}),
                                    self.control,picks,self.cfg)
        plain=dict(session=session,review=day,accounts={"ai":self.control},committed=t,picks=picks,
                   status="accepted" if picks else "no_candidates",decisions=[dict(symbol=k, action="looking",thesis="CONTROL_SECRET") for k in picks])
        for k,v in [("result",plain),("prices",prices),("decision-started",{"packet":packet,"committed":t}),("seal",{"id":day})]:
            f.write_once(root/(k+".json"),v)
        if picks:
            job = f.request(packet)
            path = root / "jobs" / f.model.digest(job)
            path.mkdir(parents=True)
            f.model.publish(path / "request.json", job)
        self.days[day]=plain

    def simulated(self, folder, key, binary):
        path = folder/"jobs"/key
        job = f.model.load(path/"request.json")
        self.assertNotIn("CONTROL_SECRET",str(job))
        obs=job["prompt"]["observations"]
        self.assertTrue("ep302" in job["prompt"]["method_references"])
        action = "hold" if obs["portfolio"]["positions"] else "buy"
        at=f.now()
        if self.fake_late:
            self.time.return_value = m.START+"T14:30:00Z"
        f.model.publish(path/"response.json",dict(job_id=key,model=job["model"],reasoning=job["effort"],
            auth="ChatGPT",accepted_tool_calls=0,usage={},started_at=at,received_at=at,
            answer=dict(decisions=[dict(symbol="AAPL",action=action,thesis="[ep302] Test setup")])))
    def step(self, day):
        status=m.tick(day,self.account,self.cfg,self.refs,self.head)
        self.head,self.account,self.reviews=m.replay(self.reg,self.cfg,self.refs,self.days)
        return status

    def test_paired_decisions_and_next_day_accounting(self):
        self.synthetic(m.START,m.ANCHOR)
        self.assertEqual(self.step(m.START),"recorded")
        self.assertTrue(self.reviews[0]["identical"])
        self.assertEqual(len(self.account["pending"]),1)
        self.assertEqual(self.step(m.START),"already_recorded")
        self.assertEqual(self.ai.call_count,1)
        self.synthetic("2026-12-16",m.START)
        self.step("2026-12-16")
        self.assertTrue("AAPL" in self.account["positions"])
        self.assertFalse(self.reviews[1]["identical"])
        summary=m.summary(self.reg,self.cfg,self.days,self.head,self.account,self.reviews)
        self.assertEqual((summary["different"],summary["opportunities"],summary["paired"]),(1,1,2))
        self.assertEqual(summary["methods"]["positions"],1)
        self.assertEqual(summary["plain"]["positions"],0)
        (m.ROOT/"days"/m.START/"result.json").write_text("{}")
        with self.assertRaisesRegex(ValueError,"seal"):
            m.replay(self.reg,self.cfg,self.refs,self.days)

    def test_no_late_or_backdated_order(self):
        self.synthetic(m.START,m.ANCHOR)
        self.fake_late=True
        self.step(m.START)
        self.assertEqual(self.reviews[0]["status"],"failed")
        self.assertEqual(self.account["pending"],[])
        self.assertEqual(self.step(m.START),"already_recorded")
        self.assertEqual(self.ai.call_count,1)

    def test_no_candidates(self):
        self.synthetic(m.START,m.ANCHOR)
        root = f.RUN/"days"/m.START
        plain=f.read(root/"result.json")
        plain.update(picks=[],decisions=[],status="no_candidates")
        import json
        (root/"result.json").write_text(json.dumps(plain))
        packet=f.read(root/"decision-started.json")
        packet["packet"].update(candidate_rank_order=[], decision_symbols=[], split_adjusted_recent_daily={})
        (root/"decision-started.json").write_text(json.dumps(packet))
        self.step(m.START)
        self.assertEqual(self.reviews[0]["status"],"no_candidates")
        self.ai.assert_not_called()

    def test_insufficient_time(self):
        self.synthetic(m.START, m.ANCHOR)
        self.time.return_value = m.START+"T14:21:00Z"
        self.step(m.START)
        self.assertEqual(self.reviews[-1]["status"], "insufficient_time")
        self.ai.assert_not_called()


    def test_incomplete_attempt_blocks(self):
        (m.ROOT/"attempts"/m.START).mkdir(parents=True)
        with self.assertRaisesRegex(ValueError,"Incomplete"):
            m.replay(self.reg,self.cfg,self.refs,self.days)

    def test_entry_pair_uses_prior_evidence_and_identical_costs(self):
        from copy import deepcopy
        self.synthetic(m.START,m.ANCHOR)
        rows={s:dict(group="missing") for s in self.cfg["universe"]}
        rows["AAPL"]=dict(group="kept", report="example", as_of=m.ANCHOR, verdict="BUY")
        self.assertEqual(e.validate(rows,m.START,rows),rows)
        bad=deepcopy(rows)
        bad["AAPL"]["as_of"]=m.START
        with self.assertRaises(ValueError):
            e.validate(bad,m.START,rows)
        states={k:deepcopy(self.account) for k in e.BOOKS}
        head="test"
        with patch.object(e,"cohort",return_value=rows):
            seal, accounts, _ = e.step(m.START,head,states,self.cfg,True)
        self.assertEqual(len(accounts["house"]["pending"]),1)
        self.assertFalse(accounts["both"]["pending"])
        self.assertEqual(e.step(m.START,head,states,self.cfg)[0],seal)
        prices=f.read(f.RUN/"days"/m.START/"prices.json")
        proposal=e.proposals(f.base.advance_accounts(states,prices,self.cfg),prices,dict(picks=["AAPL"],status="accepted",
                  decisions=[dict(symbol="AAPL", action="buy")]), rows,self.cfg,f.now())
        self.assertEqual(proposal["house"]["pending"][0]["quantity"],proposal["both"]["pending"][0]["quantity"])
        self.synthetic("2026-12-16",m.START)
        future=f.read(f.RUN/"days"/"2026-12-16"/"prices.json")
        filled=f.base.advance_accounts(proposal,future,self.cfg)
        self.assertGreater(filled["house"]["fees"]+filled["house"]["slippage"],0.)
        self.assertEqual(filled["house"]["cash"],filled["both"]["cash"])
        (e.ROOT/"days"/m.START/"result.json").write_text("{}")
        with self.assertRaisesRegex(ValueError,"receipt"):
            e.step(m.START,head,states,self.cfg)

    def test_missing_or_false_attribution(self):
        self.synthetic(m.START,m.ANCHOR)
        job, *_ = m.prepare(m.START,self.account,self.cfg,self.refs)
        for note in ["no citation", "[ep999] unknown", "[ep302]"]:
            with self.assertRaisesRegex(ValueError,"attribution"):
                m.validate(dict(job_id=f.model.digest(job),model=job["model"],reasoning=job["effort"],
                     auth="ChatGPT",accepted_tool_calls=0,answer=dict(decisions=[
                         dict(symbol="AAPL",action="looking",thesis=note)])),job)


if __name__=="__main__":
    unittest.main()
