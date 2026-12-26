from datetime import date, timedelta
from types import SimpleNamespace

from app.forecast.model import _add_months
from app.valuation_model.history import history_for_scope


def test_acquisition_multiple_needs_whole_trailing_years_then_original_history_limits():
    def history(count):
        ends = [_add_months(date(2022, 6, 30), 3*i) for i in range(count)]
        rows = [SimpleNamespace(shares_outstanding=10, revenue=100, net_income=10, period_end_date=d,
                                period=None, filed_date=d+timedelta(days=28)) for d in ends]
        closes = {r.filed_date+timedelta(days=1): 100. for r in rows}
        return rows, closes, max(closes)
    args = history(18)
    assert history_for_scope("OTHER", *args)["multiple"] == 25
    anchor = history_for_scope("CEG", *args)
    assert anchor["transition"]["prior_multiple"] == 25
    assert anchor["transition"]["role"] == "sensitivity_only"
    assert anchor["transition"]["matched"] == 0
    assert anchor["multiple"] is None
    assert history_for_scope("CEG", *history(25))["multiple"] is None
    qualified = history_for_scope("CEG", *history(30))
    assert qualified["multiple"] == 25
    assert qualified["samples"][0]["end"].startswith("2027-03")
    assert "transition" not in qualified
