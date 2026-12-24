"""Public research contract tests. No network, subscriptions or Docker required."""
import json
from pathlib import Path
from subprocess import CompletedProcess, run
import tempfile
import unittest
from unittest.mock import patch

import arena_astra
import arena_managers
import arena_opus
import arena_research as tools
from test_arena_astra import AT, ANSWER, SEARCH, stream, tool
from paper_arena import book, f


def mcp(name, server="arena", status="completed"):
    return dict(type="item.completed", item=dict(type="mcp_tool_call", tool=name, server=server, status=status))


class ResearchTools(unittest.TestCase):
    def test_clean_stdio_server_supports_discovery_and_local_errors(self):
        server = tools.server()
        self.assertEqual(server["command"], "/usr/bin/env")
        self.assertEqual(server["args"][0], "-i")
        messages = [
            dict(id=1, method="initialize", params=dict(protocolVersion="2025-06-18")),
            dict(method="notifications/initialized"),
            dict(id=2, method="tools/list"),
            dict(id=3, method="tools/call", params=dict(name="read_file", arguments={"path":"/etc/passwd"})),
            dict(id=4, method="ping"),
        ]
        with tempfile.TemporaryDirectory() as folder:
            result = run([server["command"],*server["args"]], cwd=folder,
                         input="".join(json.dumps(dict(jsonrpc="2.0",**msg))+"\n" for msg in messages),
                         capture_output=True, text=True, timeout=5, check=True)
        responses = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([r["id"] for r in responses], [1,2,3,4])
        self.assertEqual({t["name"] for t in responses[1]["result"]["tools"]}, tools.TOOLS.keys())
        self.assertTrue(responses[2]["result"]["isError"])
        self.assertFalse(result.stderr)

    def test_two_reviews_have_disjoint_datasets_and_no_host_execution(self):
        left, right = tools.Review(), tools.Review()
        with patch.object(tools, "fetch", return_value="observation_date,DGS10\n2026-10-01,4.0\n2026-10-02,4.1\n"):
            preview = left.call("fred", {"series":"DGS10", "limit":1})
        self.assertEqual(preview["count"], 2)
        self.assertEqual(preview["preview"], [{"date":"2026-10-02","value":4.1}])
        self.assertTrue(preview["source"].startswith("https://fred.stlouisfed.org/"))
        self.assertFalse(right.data)
        code = "print(data)"
        with patch.object(tools.subprocess, "run", return_value=CompletedProcess([],0,"ok","")) as launch:
            for review in left, right:
                self.assertEqual(review.call("python", {"code":code}), {"output":"ok"})
                args = launch.call_args.args[0]
                self.assertTrue({"--network=none","--read-only","--cap-drop=ALL","--pull=never",
                                 "--security-opt=no-new-privileges","--user=65534:65534"} <= set(args))
                self.assertFalse(any(v.startswith(("--volume", "--mount", "-v")) for v in args))
                self.assertNotIn(code, args)
                options = launch.call_args.kwargs
                self.assertEqual(set(options["env"]), {"PATH","HOME","DOCKER_HOST"})
                self.assertEqual(json.loads(options["input"]), {"code":code, "data":review.data})
        with patch.object(tools.subprocess, "run", side_effect=FileNotFoundError("private directory")):
            failure = left.request("tools/call",dict(name="python", arguments=dict(code=code)))
        self.assertTrue(failure["isError"])
        self.assertNotIn("private directory",str(failure))
        self.assertEqual(len(left.data[preview["handle"]]),2)

    def test_provider_selection_and_parameter_bounds(self):
        review = tools.Review()
        with patch.object(tools, "fetch") as fetch:
            for name, args in [
                ("prices", {"symbol":"http://localhost:3000"}), ("prices", {"symbol":"AAPL","period":"&token=x"}),
                ("prices", {"symbol":"AAPL", "url":"file:///home"}), ("fred", {"series":"../HOUSE"}),
                ("bls", {"series":"A?x=2"}), ("treasury", {"year":"2026/.."}),
                ("listings", {"limit":-1}), ("facts", {"symbol":"MSFT","concepts":["x"]*13}),
                ("shell",{}), ("python",{"code":"print(1)", "mount":"/Users"}),
            ]:
                with self.subTest(name=name, args=args), self.assertRaises(ValueError):
                    review.call(name, args)
            fetch.assert_not_called()
        self.assertIsNone(tools.NoRedirects().redirect_request(None,None,302,None,None,"http://127.0.0.1"))

    def test_fred_client_uses_a_fixed_origin_and_no_user_settings(self):
        payload = b"observation_date,DGS10\n2026-12-01,4.5\n"
        with patch.object(tools.subprocess, "run", return_value=CompletedProcess([],0,payload,b"")) as cli:
            result = tools.Review().call("fred", {"series":"dgs10"})
            self.assertEqual(result["preview"][0]["value"],4.5)
            args = cli.call_args.args[0]
            self.assertEqual(args[:2], ["/usr/bin/curl","-q"])
            self.assertEqual(args[-1],"https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10")
            self.assertEqual(set(cli.call_args.kwargs["env"]),{"PATH"})
            self.assertNotIn("--location",args)

    def test_public_series_retain_source_dates_units_and_missing_prices(self):
        review = tools.Review()
        chart = dict(meta=dict(regularMarketPrice=21, regularMarketTime=32), timestamp=[10,20],
                     indicators=dict(quote=[dict(close=[20,None])], adjclose=[dict(adjclose=[19,None])]))
        with patch.object(tools,"fetch",return_value=json.dumps(dict(chart=dict(result=[chart])))):
            result = review.call("prices",dict(symbol="BRK.B",limit=1))
        self.assertIn("/BRK-B?",result["source"])
        self.assertIsNone(result["preview"][0]["close"])
        self.assertEqual(result["regularMarketPrice"],21)
        self.assertEqual(review.data["d1"][0]["adjclose"],19)
        rows = {k:dict(units={"USD":[dict(val=v,filed="2026-11-01",end="2026-09-30")]})
                for k,v in [("Revenues",123),("Assets",99)]}
        with patch.object(tools,"companies",return_value={"AAPL":1}), \
             patch.object(tools,"company_facts",return_value={"us-gaap":rows}):
            result = review.call("facts",dict(symbol="AAPL",concepts=["Revenues","Assets","Missing"]))
        self.assertEqual(result["preview"]["us-gaap:Assets"][0]["unit"],"USD")
        self.assertEqual(result["missing"],["us-gaap:Missing"])
        self.assertEqual(result["count"],2)


class ResearchReceipts(unittest.TestCase):
    def test_astra_can_use_only_public_data_and_python_without_wrapper_matching(self):
        calls, metadata = [], []
        raw = stream(tool("completed",name="wait"), mcp("filings"), mcp("python"), mcp("fred",status="failed"))
        self.assertEqual(arena_astra.inspect_web(raw, calls, metadata)[0],ANSWER)
        self.assertEqual([c["tool"] for c in calls],["filings","python"])
        for steps in [(mcp("python"),), (mcp("facts",status="failed"),),
                      (SEARCH,mcp("facts",server="house")), (SEARCH,mcp("peer_ledger"))]:
            with self.subTest(steps=steps), self.assertRaises(ValueError):
                arena_astra.inspect_web(stream(*steps), [], [])

    def test_opus_verified_public_calls_ignore_failed_fetches_and_reject_unrelated_tools(self):
        job = arena_managers.question("opus","2026-12-22",{"session":"2026-12-22"},
                                      book.empty(),book.RULES,None,slot="1430")
        def simulate(*names):
            output = [
                dict(type="assistant",message=dict(model=job["model"],content=[
                    dict(type="tool_use", id=name, name=name, input={}) for name in names])),
                dict(type="user",message=dict(content=[
                    dict(type="tool_result", tool_use_id="mcp__arena__fred", is_error=True)])),
                dict(type="result",subtype="success",result=ANSWER),
            ]
            with tempfile.TemporaryDirectory() as tmp, patch.object(arena_opus, "subscription", return_value=("cli",{})), \
                 patch.object(f,"now",return_value=AT), patch("subprocess.run",return_value=CompletedProcess(
                     [],0,"\n".join(map(json.dumps,output)),"")):
                folder = Path(tmp)/"review"
                arena_managers.offer(folder,job)
                return arena_managers.receipt(folder, job, AT, AT)
        response = simulate("mcp__arena__fred","mcp__arena__prices","mcp__arena__python")
        self.assertEqual([c["name"] for c in response["web_calls"]],["mcp__arena__prices","mcp__arena__python"])
        for names in [("mcp__arena__python",), ("mcp__arena__fred",), ("WebSearch","Bash"),
                      ("WebFetch","mcp__peer__prices"), ("WebSearch","mcp__arena__house")]:
            with self.subTest(names=names), self.assertRaises(ValueError):
                simulate(*names)
