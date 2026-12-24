"""Run without database fixtures via python -m unittest discover -s tests -p test_valuation_pilot_ledger.py."""
from datetime import date
from decimal import Decimal as D
from unittest import TestCase

from app.valuation_model.pilot.funding import principal_due, roll_forward
from app.valuation_model.pilot.ledger import reconcile_cash


def quarter(**overrides):
    # Worked example in docs/valuation-pilot/engineering.md, shown in USD millions.
    inputs = dict(ebit=20, tax_rate=".2", depreciation=6, capex=12, delta_wc=3,
                  sbc=4, interest=2, cfo="21.40", acquisitions=0)
    return reconcile_cash(**(inputs | overrides))


def fund(ledger, **overrides):
    inputs = dict(opening_cash=10, reserve=2, opening_debt=7, opening_shares=100)
    return roll_forward(ledger=ledger, **(inputs | overrides))


class TestCash(TestCase):
    def test_two_cash_routes(self):
        r = quarter()
        self.assertEqual(r["status"], "ready")
        self.assertEqual(r["nopat"], 16)
        self.assertEqual(r["net_investment"], 9)
        self.assertEqual(r["fcff"], 7)
        self.assertEqual(r["reported_fcf"], D("9.4"))
        self.assertEqual(r["owner_cash"], D("5.40"))
        self.assertEqual(r["cfo_owner_cash"], r["owner_cash"])
        self.assertEqual(r["residual"], 0)
        self.assertEqual(reconcile_cash(**r["inputs"]), r)

    def test_double_charge_fails_reconciliation_and_funding(self):
        for cfo, missing in (("18.4", 3), ("17.4", 4)):
            r = quarter(cfo=cfo)
            self.assertEqual(r["status"], "needs_review")
            self.assertEqual(r["residual"], missing)
            self.assertEqual(fund(r)["status"], "unavailable")

    def test_declared_rounding_and_shared_items(self):
        self.assertEqual(quarter(cfo=21, rounding={"cfo": ".5"})["status"], "ready")
        self.assertEqual(quarter(cfo=21, rounding={"capex": 1})["status"], "needs_review")
        # Include interaction of EBIT and rate precision around pretax profit of 18.
        r = quarter(cfo="21.989", rounding={"ebit": ".5", "tax_rate": ".01"})
        self.assertEqual(r["rounding_bound"], D(".585"))
        self.assertEqual(r["status"], "needs_review")
        self.assertEqual(quarter(cfo="21.985", rounding={"ebit": ".5", "tax_rate": ".01"})["status"], "ready")

    def test_disjoint_investments_nonoperating_cash_and_taxes(self):
        r = quarter(cfo="22.4", tax_adjustment=1, nonoperating_cfo=2, proceeds=3,
                    grants_received=1, capitalized_development=2, other_investment=1,
                    acquisitions=4, senior_distributions=1, cfo_source="forecast")
        self.assertEqual(r["cash_tax"], 5)
        self.assertEqual(r["fcff"], 3)
        self.assertEqual(r["owner_cash"], D(".4"))
        self.assertEqual(r["residual"], 0)
        self.assertEqual(fund(r)["closing_cash"], D("10.4"))

    def test_signed_cash_releases_and_unusable_tax_credit(self):
        # Loss of 10 at 20%, with no realizable credit, releases 3 of working capital.
        r = quarter(ebit=-10, interest=0, tax_adjustment=2, delta_wc=-3, cfo=3)
        self.assertEqual(r["cash_tax"], 0)
        self.assertEqual(r["fcff"], -13)
        self.assertEqual(r["residual"], 0)

    def test_invalid_or_missing_inputs(self):
        for bad in (dict(ebit=float("nan")), dict(cfo=None), dict(acquisitions=None),
                    dict(capex=-1), dict(delta_wc="inf"), dict(sbc=True),
                    dict(tax_rate=1.1), dict(share_policy="both"), dict(lease_policy=None),
                    dict(rounding={"mystery": 1}), dict(rounding={"cfo": -1}),
                    dict(cfo_source="plug"), dict(lease_principal=1)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                quarter(**bad)


class TestFunding(TestCase):
    def test_lease_asset_and_funding_move_together(self):
        r = quarter(lease_policy="financing", lease_additions=10, lease_principal=2)
        self.assertEqual(r["fcff"], -3)
        self.assertEqual(r["owner_cash"], D("3.4"))
        funded = fund(r, opening_lease=5, lease_due=2)
        self.assertEqual(funded["closing_lease"], 13)
        self.assertEqual(funded["closing_cash"], D("13.4"))
        self.assertEqual(funded["status"], "ready")
        self.assertEqual(fund(r, opening_lease=5, lease_due=3)["status"], "unavailable")
        with self.assertRaises(ValueError):
            fund(quarter(), opening_lease=5)

    def test_fixed_economic_shares_and_legal_shares(self):
        fixed = fund(quarter(), grants=3, vested=2)
        self.assertEqual(fixed["closing_shares"], 100)
        self.assertEqual(fixed["closing_legal_shares"], 102)
        self.assertEqual(fixed["closing_awards"], 1)
        with self.assertRaises(ValueError):
            fund(quarter(), buybacks=4, repurchased_shares=1)

    def test_issuance_charges_repurchases_once(self):
        r = quarter(share_policy="issuance")
        self.assertEqual(r["owner_cash"], D("9.4"))
        self.assertEqual(r["residual"], 0)
        funded = fund(r, opening_awards=2, grants=5, forfeitures=1, vested=4,
                      buybacks=4, repurchased_shares=2, distributions=3)
        self.assertEqual(funded["cash_after_buybacks"], D("5.4"))
        self.assertEqual(funded["closing_cash"], D("12.4"))
        self.assertEqual(funded["closing_shares"], 102)
        self.assertEqual(funded["closing_awards"], 2)
        self.assertEqual(funded["excess_cash"], D("10.4"))
        for row in funded["audit"].values():
            self.assertEqual(row["residual"], 0)
        unaffordable = fund(r, grants=2, buybacks=18, repurchased_shares=9)
        self.assertEqual(unaffordable["status"], "unavailable")

    def test_reserve_funding_and_debt(self):
        unfunded = fund(quarter(capex=30))
        self.assertEqual(unfunded["status"], "unavailable")
        self.assertEqual(unfunded["shortfall"], D("4.6"))
        r = quarter(capex=30, net_borrowing=5)
        funded = fund(r, borrowing=7, repayment=2, due=2)
        self.assertEqual(funded["status"], "ready")
        self.assertEqual(funded["closing_debt"], 12)
        self.assertEqual(funded["closing_cash"], D("2.4"))
        self.assertEqual(funded["excess_cash"], D(".4"))
        overdue = fund(r, borrowing=7, repayment=2, due=3)
        self.assertEqual(overdue["unpaid_principal"], 1)
        self.assertEqual(overdue["status"], "unavailable")

    def test_equity_raise_never_increases_earnings(self):
        r = quarter(share_policy="issuance", capex=36)
        funded = fund(r, grants=1, new_shares=5, issuance_proceeds=8)
        self.assertEqual(funded["status"], "ready")
        self.assertEqual(funded["closing_shares"], 105)
        self.assertEqual(funded["cash_after_buybacks"], D("-14.6"))
        self.assertEqual(funded["closing_cash"], D("3.4"))

    def test_principal_lands_once(self):
        start, end, next_end = date(2026, 9, 30), date(2026, 12, 31), date(2027, 3, 31)
        schedule = {start: 7, end: 3, date(2027, 1, 1): 2}
        self.assertEqual(principal_due(start, end, schedule), 3)
        self.assertEqual(principal_due(end, next_end, schedule), 2)
        with self.assertRaises(ValueError):
            principal_due(end, start, schedule)

    def test_invalid_funding(self):
        issuance = quarter(share_policy="issuance")
        for bad in (dict(), dict(grants=1, vested=2), dict(grants=1, buybacks=2),
                    dict(grants=1, new_shares=1), dict(grants=1, opening_shares=0),
                    dict(grants=1, reserve=None), dict(grants=1, borrowing=8)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                fund(issuance, **bad)
        with self.assertRaises(ValueError):
            fund(quarter(net_borrowing=-9), repayment=9)
        with self.assertRaises(ValueError):
            fund(quarter() | {"owner_cash": 9})
