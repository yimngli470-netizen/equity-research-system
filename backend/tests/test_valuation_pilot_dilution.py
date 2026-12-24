"""Synthetic NOW award run-rate sensitivities. All dollars and shares in actual units."""
from copy import deepcopy
from datetime import date
from decimal import Decimal
from unittest import TestCase

from app.valuation_model.pilot.dilution import simulate
from app.valuation_model.pilot.ledger import reconcile_cash

M = 1_000_000
OPEN = dict(shares=1_037_917_000, cash=200*M, reserve=100*M, debt=1_000*M)


def ledger(*, net_borrowing=0, capex=50*M):
    return reconcile_cash(ebit=500*M, tax_rate=".2", depreciation=50*M, capex=capex,
                          delta_wc=0, interest=0, acquisitions=0, sbc=100*M, cfo=550*M,
                          net_borrowing=net_borrowing, cfo_source="forecast")


def quarters():
    return [dict(q=i+1, ledger=ledger(),
                 end=str(date(2026 + (i+3)//4, (i+3)%4*3+3, 30))) for i in range(12)]


class TestDilution(TestCase):
    def test_repurchase_price_does_not_change_operating_input_or_no_offset(self):
        rows = quarters()
        saved = deepcopy(rows)
        low = simulate(rows, reference_price=75, **OPEN)
        high = simulate(rows, reference_price=200, **OPEN)
        unchanged = low["no_offset"]
        self.assertEqual(unchanged, high["no_offset"])
        self.assertEqual(rows, saved)
        self.assertEqual(unchanged["gross_issuance"], 4*12_407_000)
        self.assertEqual(unchanged["closing_shares"], OPEN["shares"] + 4*12_407_000)
        self.assertEqual(unchanged["buyback_spend"], 0)
        # Issuance restores the noncash expense once. Fixed owner cash was $400M.
        self.assertEqual(unchanged["closing_cash"], OPEN["cash"] + 12*500*M)
        affordable = low["affordable_offset"]
        self.assertEqual(affordable["dilution"], 0)
        self.assertEqual(affordable["buyback_spend"], 75*4*12_407_000)
        self.assertEqual(affordable["closing_cash"], unchanged["closing_cash"] - 75*4*12_407_000)
        partial = high["affordable_offset"]
        self.assertEqual(partial["repurchased_shares"], 12*2_500_000)
        self.assertGreater(partial["dilution"], 0)
        self.assertLess(partial["dilution"], unchanged["dilution"])

    def test_repay_debt_before_retiring_shares(self):
        rows = quarters()
        rows[1]["ledger"] = ledger(net_borrowing=-1_000*M)
        path = simulate(rows, reference_price="80.75", **OPEN)["affordable_offset"]
        self.assertEqual(path["status"], "ready")
        first, second = path["quarters"][:2]
        self.assertEqual(first["required_cash"], 600*M)
        self.assertEqual(first["repurchased_shares"], Decimal(100*M) // Decimal("80.75"))
        self.assertEqual(second["closing_debt"], 0)
        self.assertGreaterEqual(second["closing_cash"], OPEN["reserve"])

    def test_prior_reserve_covers_a_dated_payment(self):
        rows = quarters()
        rows[1]["ledger"] = ledger(net_borrowing=-500*M)
        rows[1]["dated_cash"] = [dict(date="2027-01-02", amount=-500*M)]
        path = simulate(rows, reference_price=100, **OPEN)["affordable_offset"]
        first, second = path["quarters"][:2]
        self.assertEqual(first["buyback_spend"], 100*M)
        self.assertEqual(second["opening_cash"], 600*M)
        self.assertEqual(second["closing_cash"], 600*M)
        rows[0]["ledger"] = ledger(net_borrowing=-500*M)
        rows[0]["dated_cash"] = [dict(date="2026-10-01", amount=-500*M)]
        unavailable = simulate(rows, reference_price=100, **OPEN)["affordable_offset"]
        self.assertEqual(unavailable["shortfall"], 400*M)

    def test_no_borrowing_for_buybacks_and_no_fictitious_funding(self):
        rows = quarters()
        rows[0]["ledger"] = ledger(net_borrowing=500*M, capex=550*M)
        path = simulate(rows, reference_price=100, **OPEN)["affordable_offset"]
        self.assertEqual(path["quarters"][0]["buyback_spend"], 0)
        rows[0]["ledger"] = ledger(net_borrowing=-1_000*M)
        result = simulate(rows, reference_price=100, **OPEN)
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["no_offset"]["failed_q"], 1)
        self.assertEqual(result["affordable_offset"]["shortfall"], 400*M)

    def test_optional_quote_and_incomplete_input(self):
        missing = simulate(quarters(), **OPEN)
        self.assertEqual(missing["no_offset"]["status"], "ready")
        self.assertEqual(missing["affordable_offset"]["status"], "unavailable")
        with self.assertRaises(ValueError):
            simulate(quarters(), reference_price=0, **OPEN)
        with self.assertRaises(ValueError):
            simulate(quarters()[:-1], **OPEN)
        rows = quarters()
        rows[4]["end"] = rows[3]["end"]
        with self.assertRaises(ValueError):
            simulate(rows, **OPEN)
        rows = quarters()
        rows[0]["ledger"]["fcff"] = 0
        with self.assertRaises(ValueError):
            simulate(rows, **OPEN)
