"""Eaton issuing scope, filing dates, matched denominators and numerical replay."""
from copy import deepcopy
from datetime import date, timedelta
from types import SimpleNamespace as Row
from unittest import TestCase

from app.forecast.model import _add_months
from app.reconciliation.audit import Audit
from app.reconciliation.eaton_market import prices
from app.valuation_model import eaton_market as etn

DAY = date(2026, 12, 24)
AT = date(2026, 12, 26)


def sample():
    fins, quotes = [], {}
    for i in range(25):
        end = _add_months(date(2026, 10, 1), -3*i) - timedelta(days=1)
        filed = end + timedelta(days=34)
        fins.append(Row(ticker="ETN", source="edgar", filed_date=filed, period_end_date=end,
                        period=f"Q{end.month//3} FY{end.year}", revenue=8e9,
                        shares_outstanding=400e6, total_debt=20106e6, cash_and_equivalents=528e6,
                        operating_cash_flow=1e9, gross_profit=2e9, net_income=.9e9, free_cash_flow=.7e9))
        quotes[filed] = 3000.
        quotes[filed+timedelta(days=1)] = 300. + 15*((i % 6)-3)
    for i, (filed, *_) in enumerate(etn.ANNUALS):
        session = date.fromisoformat(filed) + timedelta(days=1)
        quotes.setdefault(session, 75. + 18*i)
        quotes.setdefault(_add_months(session, 12), 85. + 18*i)
    quotes[DAY] = 360.
    quotes[AT] = 1e5
    rows = [dict(end_approx=str(_add_months(etn.PERIOD, i)), revenue=8e9, gross_margin=.25, shares=400e6,
                 operating_income=1.2e9, net_income=.9e9, operating_cash_margin=.125, capex_margin=.025) for i in range(3, 37, 3)]
    flows = [dict(start=str(etn.PERIOD) if i == 0 else rows[i-1]["end_approx"],
                  end=q["end_approx"], reported_fcf=.8e9, shares=400e6) for i, q in enumerate(rows)]
    cases = {name: dict(funded_quarters=deepcopy(rows), dcf=dict(cash_flows=flows, target_shares=400e6))
             for name in ("bear", "base", "bull")}
    f = Row(ticker="ETN", as_of=AT, content_sha256="synthetic", projections={n: dict(quarters=rows) for n in cases})
    return [fins, list(quotes.items()), f, cases, quotes[DAY], DAY, AT, etn.PERIOD]


class EatonTests(TestCase):
    def test_guidance_uses_explicit_capex_and_expires(self):
        budget = dict(guidance={}, next_quarter=4,
                      history=[dict(end=end, filed=filed, revenue=sales*1e6, operating_cash_margin=cash*1e6,
                                    capex_margin=cost*1e6) for end, filed, sales, cash, cost in [
                          ("2026-09-30", "2026-11-03", 8947, 1309, 275),
                          ("2026-06-30", "2026-07-31", 8531, 1127, 253),
                          ("2026-03-31", "2026-05-05", 7451, 507, 193)]])
        latest = sample()[0][0]
        etn.qualify(budget, latest, DAY, AT)
        self.assertEqual(budget["guidance"]["capex_margin"]["remaining"], 429e6)
        self.assertEqual(budget["guidance"]["operating_cash_margin"]["remaining"], 2257e6)
        with self.assertRaises(ValueError):
            etn.qualify(budget, latest, DAY, date(2027, 3, 1))
        budget["history"][1]["capex_margin"] -= 1e6
        with self.assertRaises(ValueError):
            etn.qualify(budget, latest, DAY, AT)

    def test_price_excludes_filing_day_and_current_quote(self):
        args = sample()
        result = etn.calculate(*args)
        self.assertEqual(len(result["cash"]["inputs"]), 8)
        self.assertEqual(result["comparison"]["count"], 10)
        self.assertLess(max(result["cash"]["levels"]), 40)
        self.assertEqual(result["anchors"][-1], str(args[0][1].filed_date + timedelta(days=1)))
        self.assertTrue(all(date.fromisoformat(due) <= DAY for _, due in result["comparison"]["dates"]))
        self.assertEqual(result["opening_debt"], 19578.)
        args[4] = 420.
        args[1].append((DAY, args[4]))
        updated = etn.calculate(*args)
        self.assertEqual(result["comparison"], updated["comparison"])
        for key in ("primary", "check", "split_sensitivity"):
            self.assertEqual(result["cases"]["base"][key], updated["cases"]["base"][key])
        self.assertNotEqual(result["cases"]["base"]["no_rerating"], updated["cases"]["base"]["no_rerating"])

    def test_decade_downside_does_not_change_the_recent_base(self):
        args = sample()
        old = etn.calculate(*args)
        cycle = old["cycle"]
        self.assertEqual(cycle["comparison"]["count"], 7)
        self.assertEqual(cycle["annual"][0]["profit"], 6347)
        self.assertEqual(cycle["annual"][-1]["debt"], 9273)
        first = date(2017, 2, 23)
        args[1] = [(d, p*.5 if d == first else p) for d, p in args[1]]
        changed = etn.calculate(*args)
        self.assertLess(changed["cases"]["bear"]["primary"], old["cases"]["bear"]["primary"])
        for name in ("base", "bull"):
            self.assertEqual(changed["cases"][name], old["cases"][name])
        args[1] = [(d, p) for d, p in args[1] if d != first]
        with self.assertRaises(ValueError):
            etn.calculate(*args)

    def test_impossible_operating_profit_is_rejected(self):
        args = sample()
        for rows in (args[3]["base"]["funded_quarters"], args[2].projections["base"]["quarters"]):
            rows[0]["operating_income"] = 3e9
        with self.assertRaises(ValueError):
            etn.calculate(*args)

    def test_invalid_history_or_cash_is_rejected(self):
        for key, bad in (("total_debt", 9895e6), ("shares_outstanding", 10e6),
                         ("gross_profit", 18e9), ("filed_date", DAY)):
            args = sample()
            setattr(args[0][0], key, bad)
            with self.assertRaises(ValueError):
                etn.calculate(*args)
        for key in ("gross_margin", "operating_cash_margin", "shares"):
            args = sample()
            args[3]["base"]["funded_quarters"][0][key] *= .75
            with self.assertRaises(ValueError):
                etn.calculate(*args)

    def test_reconciliation_detects_unsupported_rerating_or_missing_debt(self):
        args = sample()
        result = etn.calculate(*args)
        method = dict(assignment=dict(primary=etn.PRIMARY, check=etn.CHECK, price_model=etn.MODEL),
                      selected=etn.PRIMARY, financial_end=str(etn.PERIOD), price_date=str(DAY), warnings=[])
        etn.apply_prices(method, args[3], result)
        value = dict(method=method, horizon_months=12, price_at=args[4])
        cases = {n: dict(multiple=x["multiple_value"], check_price=x["check_price"], w_dcf=0)
                 for n, x in args[3].items()}
        audit = Audit()
        prices(audit, value, cases, dict(market_model=result))
        self.assertFalse(audit.findings)
        altered = deepcopy(result)
        altered["cycle"]["annual"][0]["debt"] = 0
        with self.assertRaises(ValueError):
            prices(audit, dict(value, method=dict(method, market_model=altered)), cases, dict(market_model=altered))
        result["cases"]["base"]["net_debt"] = 0
        result["cases"]["base"]["no_rerating"] = result["cases"]["base"]["primary"]
        prices(audit, value, cases, dict(market_model=result))
        self.assertEqual({issue["code"] for issue in audit.findings}, {"market_price", "market_debt"})
