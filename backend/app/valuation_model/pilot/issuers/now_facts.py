"""ServiceNow evidence frozen at Q3 FY26. USD and post-split shares throughout."""
import csv
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace

from ... import cash_budget, software_cash
from ..ledger import reconcile_cash

M = D(1_000_000)
ANCHOR = date(2026, 9, 30)
RELEASE = ("https://investor.servicenow.com/news/news-details/2026/"
           "ServiceNow-Reports-Third-Quarter-2026-Financial-Results/default.aspx")
# Q4'25 through Q3'26. 10-K and 10-Q balance sheets, current + noncurrent.
BALANCES = ((2627, 8314+120, 590+1114), (1713, 8030+99, 591+1129),
            (2201, 8057+135, 594+1136), (2222, 7600+133, 606+1158))
# Note 6, remaining 2026 and FY27-29, then Note 11 senior notes (USD millions).
AMORTIZATION = (197, 783, 730, 702)
NOTES = (("2030-09-01", 1500, ".014"), ("2028-05-15", 750, ".0425"),
         ("2031-08-15", 600, ".047"), ("2033-05-15", 650, ".0505"),
         ("2036-05-15", 1250, ".054"), ("2056-05-15", 750, ".063"))
# Q3 standalone per earnings release. Signs follow the cash statement.
Q3 = dict(net_income=277, da=390, commission_amortization=179, sbc=630,
          deferred_tax=29, investment_marks=-7, other=40, receivables=-29,
          deferred_commissions=-213, prepayments=-103, payables=72,
          deferred_revenue=-463, accrued_liabilities=37)


def filings(as_of):
    if not software_cash.current(str(ANCHOR), as_of) or as_of >= date(2027, 1, 1):
        raise ValueError("Refresh the Q3 FY26 evidence and outstanding stub")
    with Path(__file__).parents[2].joinpath("servicenow_filings.csv").open() as f:
        rows = [r for r in csv.DictReader(f) if r["filed"] <= str(as_of)][-12:]
    if len(rows) != 12 or rows[-1]["period"] != str(ANCHOR):
        raise ValueError("Need 12 consecutive quarters to September 2026")
    for i, r in enumerate(rows):
        end = date.fromisoformat(r["period"])
        if end.year*4 + end.month//3 != 2026*4+3+i-11 or end.month % 3:
            raise ValueError("Missing calendar quarter")
    last = rows[-1]
    for k, expected in dict(shares="1043.011", sales=15431, cfo=5334, capex=584, sbc=2323,
                            debt=7524, liquid=6961, q_sales=4106, q_oi=385, q_cfo=839).items():
        if D(last[k]) != D(expected):
            raise ValueError("Recheck filing basis for " + k)
    for k in ("sales", "cfo", "capex", "oi"):
        if sum(D(r["q_"+k]) for r in rows[-4:]) != D(last[k]):
            raise ValueError("Quarterly tie failed for " + k)
    return rows


def historical(rows):
    last = rows[-1]
    if sum(Q3.values()) != D(last["q_cfo"]):
        raise ValueError("Q3 net income to cash mismatch")
    # Tax provision less deferred tax. Assign all observed net cash tax to operations
    # at zero assumed incremental shield for this historical reconciliation only.
    wc = -sum(Q3[k] for k in ("receivables", "deferred_commissions", "prepayments",
                              "payables", "deferred_revenue", "accrued_liabilities",
                              "commission_amortization"))
    bridge = reconcile_cash(
        ebit=385*M, tax_rate=0, tax_adjustment=(93-29)*M, depreciation=390*M,
        sbc=630*M, interest=81*M, nonoperating_cfo=(69-3-7+40)*M, delta_wc=wc*M,
        cfo=D(last["q_cfo"])*M, capex=D(last["q_capex"])*M, acquisitions=391*M,
        rounding={"ebit": M/2, "tax_adjustment": M, "depreciation": M/2,
                  "sbc": M/2, "interest": M/2, "nonoperating_cfo": 2*M,
                  "delta_wc": 7*M/2, "cfo": M/2})
    if bridge["residual"]:
        raise ValueError("Q3 CFO reconciliation failed")
    trailing = {k: D(last[k])*M for k in ("sales", "cfo", "capex", "sbc", "shares",
                                           "liquid", "debt", "oi", "da")}
    cash = trailing["cfo"]-trailing["capex"]-trailing["sbc"]
    return dict(
        period=str(ANCHOR), unit="USD except actual shares and decimal margins",
        sources=[{k: r[k] for k in ("filed", "period", "url")} for r in rows],
        release=RELEASE, release_date=software_cash.FILED,
        cash_statement={k: v*M for k, v in Q3.items()}, q3=bridge, trailing=trailing,
        trailing_proxy=cash, trailing_margin=cash/trailing["sales"],
        seasonal_balances=[[x*M for x in r] for r in BALANCES],
        amortization=[v*M for v in AMORTIZATION],
        debt_face=7600*M, unamortized_discounts=76*M, strategic_excluded=2050*M,
        nine_month_net_acquisitions=9167*M, pre_armis=rows[-3]["period"],
        note="Q3 other and non-operating items removed together. Tax net of deferral "
             "is an accrual proxy. The trailing proxy excludes acquisition consideration.")


def budget(rows, as_of):
    def filed(r):
        end = date.fromisoformat(r["period"])
        return SimpleNamespace(
            period_end_date=end, filed_date=date.fromisoformat(r["filed"]), source="edgar",
            period=f"Q{end.month//3} FY{end.year}", revenue=float(D(r["q_sales"])*M),
            operating_cash_flow=float(D(r["q_cfo"])*M),
            free_cash_flow=float((D(r["q_cfo"])-D(r["q_capex"]))*M))
    history = [filed(r) for r in reversed(rows)]
    plan = cash_budget.cash_inputs(history, [], as_of)
    software_cash.prepare("NOW", plan, history[0], as_of, as_of)
    return plan


def payments():
    # CP due date uses Note 11 weighted remaining term of 62 days. Discount
    # accretion is included in face redemption, never a second interest payment.
    items = [(date(2026, 12, 1), 2100*M, D(0))]
    for maturity, face, coupon in NOTES:
        end = date.fromisoformat(maturity)
        for year in range(2026, end.year+1):
            for month in sorted((end.month, (end.month+5) % 12 + 1)):
                when = date(year, month, end.day)
                if ANCHOR < when <= end:
                    items.append((when, face*M if when == end else D(0), face*M*D(coupon)/2))
    if sum(p for _, p, _ in items) != 7600*M:
        raise ValueError("Debt schedule must reconcile to principal")
    return sorted(items)
