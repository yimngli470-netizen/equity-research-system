from datetime import date
import json
from types import SimpleNamespace as Obj

import pytest

from app.valuation_model.specialist_models import BankPlan, ForeignPlan, FundPlan, attach, bank_cases, foreign_cases, fund_cases


PERIOD = date(2026, 9, 30)
CLOSE = date(2026, 12, 11)
TODAY = date(2026, 12, 14)
COMMON = dict(ticker="XYZ",period=str(PERIOD),captured=str(TODAY),review_by="2027-01-01",
              rationale="Three hypothetical paths to stress the economics of this security.")
KEYS = ["bear","base","bull"]
LINK = "https://example.org/issuer"


def test_fund_local_returns_fx_fee_distributions_and_historical_warning():
    item = Obj(top_issuers_pct={"One":40,"Two":10}, nav_usd=100., weights_date=PERIOD, captured=TODAY)
    raw = json.dumps(dict(COMMON, kind="fund",cash_weight=.1,expense=.01,
        scenarios={k:dict(price_moves={"One":.2,"Two":0.},rest_move=-.05,fx_change=fx,cash_distribution_yield=.02)
            for k,fx in zip(KEYS,[-.1,.1,.2])})).encode()
    plan = FundPlan.model_validate_json(raw)
    result = {"through":"2026-12-03","sources":[]}
    attach(result,raw,"fund","XYZ",TODAY,CLOSE,item=item,close=101.)
    outlook = result["outlook"]
    assert outlook["historical"] and outlook["role"] == "sensitivity_only"
    assert "target" not in outlook
    base = outlook["cases"]["base"]
    ex = ((48+10+38)*1.1 + 10)*.99
    assert base["price"] == round(ex,2)
    assert base["total_return"] == pytest.approx((ex+2)/101-1)
    assert sum(base["change_per_share"].values()) == pytest.approx(ex+2-101)
    assert base["change_per_share"]["nav_spread"] == -1
    plan.scenarios["bear"].price_moves.clear()
    with pytest.raises(ValueError,match="issuer"):
        fund_cases(plan,item,101.)
    with pytest.raises(ValueError):
        attach(result,raw,"fund","NEW",TODAY,CLOSE,item=item,close=101.)
    with pytest.raises(ValueError):
        attach(result,raw,"fund","XYZ",date(2027,1,2),CLOSE,item=item,close=101.)


def test_local_profit_midcycle_and_listing_ratio_without_price_anchoring():
    q = Obj(end=PERIOD,eps=2.)
    item = Obj(currency="EUR",quarters=[q]*4,usd_per_local=1.2,ordinary_per_listing=.5,eps_basis="basic")
    plan = ForeignPlan.model_validate_json(json.dumps(dict(COMMON,kind="foreign",currency="EUR",
        sales_m=[100.]*4,profit_m=[20.]*4,annual_range_m=[400.,420.],final_quarter_range_m=[95.,110.],
        historical_margins=[.15,.25,.20,.23,.17],history_source=LINK,growth=.03,terminal_return=.15,years=5,
        scenarios={k:dict(sales_growth=.1,earnings_growth=.03,reinvestment_return=.15,discount=.1,fx_change=0.)
                   for k in KEYS})))
    base = foreign_cases(plan,item)[1]["base"]
    assert base["sales_m"] == pytest.approx(405*1.1)
    assert base["local_eps"] == pytest.approx(405*1.1*.2/10)
    # Same growth and reinvestment in both stages collapses to the perpetual model.
    assert base["price"] == pytest.approx(base["local_eps"]*1.03*.8/.07*1.2*.5)
    assert base["price"] == pytest.approx(base["cross_check"])
    assert 0 < base["terminal_fraction"] < 1
    plan.scenarios["bear"].discount = .03
    with pytest.raises(ValueError,match="Growth"):
        foreign_cases(plan,item)
    plan.final_quarter_range_m=(50.,70.)
    with pytest.raises(ValueError,match="intersect"):
        foreign_cases(plan,item)


def test_bank_provision_is_already_in_profit_and_capital_is_binding():
    rows = [Obj(period_end_date=date.fromisoformat(day),filed_date=date(2026,10,30),net_income=25e6,
                total_equity=1e9) for day in ["2026-09-30","2026-06-30","2026-03-31","2025-12-31"]]
    doc = Obj(source_url=LINK,date=date(2026,10,20),content="""
        Loans 4,000,000 3,200,000 Provision for credit losses 20,000 5,000
        CET1 risk-based capital $ 750,000 15.0 % $ 500,000 13.0 % 7.0 %
        Risk-weighted assets 5,000,000 4,000,000""")
    plan = BankPlan.model_validate_json(json.dumps(dict(COMMON,kind="bank",source=LINK,
        loans_avg=4e9,provision=20e6,cet1=750e6,rwa=5e9,minimum=.07,buffer=.04,growth=.03,
        scenarios={k:dict(profit_growth=.20,extra_loss_rate=loss,rwa_growth=.10,mature_roe=.14,discount=.115)
                   for k,loss in zip(KEYS,[.008,.005,0.])})))
    result = {"book_per_share":10.}
    cases = bank_cases(plan,result,doc,rows)[1]
    assert cases["base"]["earnings"] == 100e6
    assert cases["base"]["ledger"][0]["book"] == 11.
    assert cases["bull"]["earnings"] == 120e6
    assert all(c["price"] == pytest.approx(c["cross_check"]) for c in cases.values())
    assert all(c["minimum_headroom"] >= 0 and c["terminal_cet1_ratio"] >= .11 for c in cases.values())
    # Abundant initial CET1 can mask insufficient retained book in perpetuity.
    small = [Obj(**{**vars(q), "total_equity":3e8, "net_income":7.5e6}) for q in rows]
    with pytest.raises(ValueError, match="Terminal dividends"):
        bank_cases(plan, {"book_per_share":3.}, doc, small)
    plan.scenarios["bear"].rwa_growth = 1.
    with pytest.raises(ValueError,match="financing"):
        bank_cases(plan,result,doc,rows)
    plan.provision -= 1000
    with pytest.raises(ValueError,match="provisions"):
        bank_cases(plan,result,doc,rows)
