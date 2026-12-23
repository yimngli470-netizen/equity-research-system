"""Micron, December 21, 2026. Nominal USD millions and millions of diluted shares.

One production constraint for ordinary DRAM and HBM, distinct NAND capacity.
Q1 FY27 reported revenue anchors price and shipment indices at one. No prices
of traded securities, stored estimates or analyst reports enter these paths.
"""
from datetime import date, timedelta
from decimal import Decimal as D, localcontext

ANCHOR = date(2026, 12, 3)
SOURCES = {
    "December Treasury curve":
        "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
        "TextView?type=daily_treasury_yield_curve&field_tdr_date_value_month=202612",
    "December implied premium": "https://pages.stern.nyu.edu/~adamodar/New_Home_Page/home.htm",
    "Q1 FY27 10-Q · notes 4–8, 10, 13–15 and MD&A":
        "https://www.sec.gov/Archives/edgar/data/723125/000072312526000044/mu-20261203.htm",
    "Q1 results, cash reconciliation and GAAP Q2 guide":
        "https://investors.micron.com/news/press-release/2026/"
        "Micron-Technology-Inc--Reports-Record-Results-for-the-First-Quarter-of-Fiscal-2027/",
    "December 17 remarks · pp. 2–3, 5–7, 9–10":
        "https://s25.q4cdn.com/621799436/files/doc_financials/2027/q1/Q1FY27-Prepared-Remarks.pdf",
    "FY26 and FY25 operating results":
        "https://investors.micron.com/news/press-release/2026/"
        "Micron-Technology-Inc--Reports-Record-Fiscal-Fourth-Quarter-and-Full-Year-2026-Results/default.aspx",
    "FY24 and FY23 operating results":
        "https://investors.micron.com/news/press-release/2024/"
        "Micron-Technology-Inc--Reports-Results-for-the-Fourth-Quarter-and-Full-Year-of-Fiscal-2024-09-25-2024/default.aspx",
}
# HBM dollars are an estimate inside the filed $46,497M DRAM subtotal. The
# 3% bit share and 3.5x wafer cost are separate assumptions. Never count
# CMBU (an organizational segment) as another stream of product revenue.
DRAM, HBM, NAND, OTHER = map(D, (46497, 6000, 16595, 521))
HBM_BITS, TRADE = D(".03"), D("3.5")
OPEN_WC = D(38982+10993-4204-5640)  # trade AR + stock − trade AP − price adjustments
DEPOSITS = D(26690)
LIQUID = D(62493+8911+47729)
TAX_CLAIMS = D(14740+7138-738)
BUYBACK = D(19120)
RESERVE = D(11000)
SHARES = D(1135-25+12)  # Dec 3 legal less actual repurchases plus Q1 EPS overhang
RATE = D(".125")
# Index points at quarters 4, 8, 12, 16, 20. The next-quarter guide is
# common. Linear interpolation exposes the cycle instead of repeating Q2.
PATHS = {
    "bear": dict(dram=".70 .37 .17 .13 .16", hbm="1.03 .63 .40 .30 .29",
                 nand=".63 .30 .14 .11 .13", use="98 88 77 81 88",
                 margin=".19", roic=".13", cost=".018", recovery=".03"),
    "base": dict(dram=".94 .65 .39 .27 .23", hbm="1.03 .85 .61 .49 .40",
                 nand=".87 .55 .30 .21 .17", use="100 98 90 91 95",
                 margin=".28", roic=".16", cost=".026", recovery=".03"),
    "bull": dict(dram="1.07 .94 .67 .48 .36", hbm="1.03 1.04 .89 .73 .60",
                 nand="1 .82 .55 .37 .27", use="100 100 99 97 95",
                 margin=".37", roic=".21", cost=".031", recovery=".03"),
}
# Gross fab and packaging deployment per quarter, before current incentives,
# in rolling, 52-week years. Actual FY27 H1 guidance is a net figure.
GROSS = (13767, 15000, 15500, 15500) + (16000,)*4 + (14000,)*4 + (11500,)*4 + (10000,)*4
GRANTS = (1500, 1500, 1500, 1500) + (1250,)*4 + (1000,)*4 + (500,)*4 + (0,)*4


def _curve(first, points, i):
    if i == 1:
        return D(first)
    k = (i-1)//4
    left = max(1, 4*k)
    a, b = ([D(first)] + list(map(D, points.split())))[k:k+2]
    return a+(b-a)*(i-left)/(4*(k+1)-left)


def _make_rows(p, *, cheaper=D(0), early=False, longer=False, delay=0, stock_days=0,
               expansion=D(1), hbm_sales=HBM):
    """One index unit is the product's own Q1 FY27 shipment or ASP basis."""
    if not 0 < hbm_sales < DRAM or not 0 <= delay <= 4 or expansion < 0:
        raise ValueError("Check starting DRAM mix, grant delay and expansion")
    rows = []
    dram, nand, hbm, da, wc0 = D(1), D(1), D(1), D(2595), OPEN_WC
    commissioned = []
    for i in range(1, 21):
        # Four-quarter lag proxies tool installation, yield ramp and delayed
        # cleanroom output. The initial pipeline predates this cash forecast.
        expansion_in = commissioned[i-5] if i > 4 else D(13646 + 8380)/4
        # Initial 4.1% node yield/density growth plus 3.4% per $10B of deployed tools.
        # NAND gets less capacity early, consistent with below-industry FY27 bits.
        node = _curve(".041", ".041 .025 .023 .020 .018", i)
        added = D(".034")*expansion_in/10000
        dram *= 1+node+added
        nand *= 1+node+added*(D(".15") if i <= 4 else D(".78"))
        hbm *= 1+_curve(".16", ".16 .085 .055 .04 .035", i)
        trade = _curve("3.6", "4 4.5 5 5.2 5.4", i)
        # Priority HBM gets first call on DRAM wafer-equivalents. Idle capacity
        # applies to the remaining wafer pool. No HBM dollar overlay.
        util = _curve("100", p["use"], i)/100
        ordinary = (dram*(1-HBM_BITS+HBM_BITS*TRADE)-hbm*HBM_BITS*trade)/(1-HBM_BITS)
        if ordinary <= 0:
            raise ValueError("HBM demand exceeds modeled wafer capacity")
        conventional, flash = ordinary*util, nand*util
        # Stress moves the conventional supply reset two quarters earlier,
        # or the HBM contract repricing one year later. No stress on Q2 guide.
        j = min(i+2, 20) if early and i > 1 else i
        k = max(4, i-4) if longer and i > 4 else i
        dp = _curve("1.02", p["dram"], j)
        hp = _curve("1.01", p["hbm"], k)
        np = _curve("1.02", p["nand"], j)
        d_sales = (DRAM-hbm_sales)*conventional*dp
        h_sales = hbm_sales*hbm*hp
        n_sales = NAND*flash*np
        sales = d_sales+h_sales+n_sales+OTHER

        # Q1 $8,448M COGS less $2,595M D&A. Cash cost split is illustrative.
        # Fixed 20% continues on unused commodity capacity. HBM needs more
        # wafers per bit. Cost improvements start after guided Q2.
        reduction = (1-D(p["cost"])-cheaper)**(i-1)
        factory_use = D(".2")+D(".8")*util
        cash_cost = ((3100*ordinary+1700*nand)*factory_use+900*hbm*trade/TRADE)*reduction+153
        da += expansion_in/32  # eight-year composite life for incremental assets
        opex = D(2640)*D("1.022")**(i-1)
        gross = sales-cash_cost-da
        ebit = gross-opex
        # The first three periods are FY27. Normalize cash taxes to 18% after
        # 2027. A loss carries no immediate credit. SBC is an expense in EBIT.
        tax = max(D(0), ebit)*(D(".155") if i <= 3 else D(".18"))
        # Include 2026 run-rate trade terms and inventory buildup at low use.
        inventory_days = D(115)+200*(1-util)+stock_days
        inventory = (cash_cost+da)*inventory_days/91
        wc = sales*D(38982-5640)/63613 + inventory - (cash_cost+da)*4204/8448
        maintenance = da
        gross_capex = maintenance+(GROSS[i-1]-maintenance)*expansion
        grant = D(GRANTS[i-1-delay] if i > delay else 0)
        if gross_capex < maintenance or gross_capex < grant:
            raise ValueError("Insufficient capital budget")
        # Cash receipt delays do not change capacity or tax basis.
        commissioned.append(max(D(0), gross_capex-maintenance-GRANTS[i-1]))
        metrics = {
            "Commodity DRAM sales $m": d_sales, "HBM sales $m": h_sales,
            "NAND sales $m": n_sales, "Other sales $m": OTHER,
            "Commodity DRAM ASP index": dp*100, "HBM ASP index": hp*100, "NAND ASP index": np*100,
            "Commodity DRAM bits index": conventional*100, "HBM bits index": hbm*100,
            "NAND bits index": flash*100, "Wafer trade ratio": trade,
            "Cost index": reduction*100, "Utilization %": util*100, "Gross margin %": gross*100/sales,
            "Inventory days": inventory_days, "Gross capex $m": gross_capex,
            "Maintenance $m": maintenance, "Expansion $m": gross_capex-maintenance,
            "Grant receipts $m": grant, "Commissioned $m": expansion_in,
        }
        end = ANCHOR+timedelta(weeks=13*i)
        rows.append(dict(end=end.isoformat(), revenue=sales, ebit=ebit, tax=tax, da=da,
                         capex=gross_capex-grant, wc=wc-wc0, other=D(0), metrics=metrics))
        wc0 = wc
    return rows


def _extend(rows, p):
    # Recover/fade from the final rolling year, rather than a single trough
    # quarter. All-in net investment converges to g / incremental ROIC × NOPAT.
    last = rows[-4:]
    revenue = sum(q["revenue"] for q in last)
    start = sum(q["ebit"] for q in last)/revenue
    da = sum(q["da"] for q in last)
    # Late incentive receipts must not lower the next five years' capital
    # requirements. The normalized reference is investment as originally due.
    investment = sum(q["metrics"]["Gross capex $m"]+q["wc"] for q in last)-sum(GRANTS[-4:])-da
    end = date.fromisoformat(rows[-1]["end"])
    for t in range(1, 6):
        sales_growth = D(p["recovery"])
        revenue *= 1+sales_growth
        margin = start+(D(p["margin"])-start)*t/5
        ebit = revenue*margin
        da *= 1+sales_growth
        funded = ebit*D(".82")*sales_growth/D(p["roic"])
        # Blend to mature net reinvestment with a floor at replacement cost.
        net = max(D(0), investment*(5-t)/5+funded*t/5)
        rows.append(dict(end=end.replace(year=end.year+t).isoformat(), revenue=revenue,
                         ebit=ebit, tax=max(ebit, D(0))*D(".18"), da=da, capex=da+net,
                         wc=D(0), other=D(0), metrics={"Operating margin %": 100*margin}))


def _case(name, *, release_stake=False, **stress):
    p = PATHS[name]
    rows = _make_rows(p, **stress)
    _extend(rows, p)
    q2 = rows[0]
    sales = sum(q["revenue"] for q in rows[:4])
    combined = rows[3]["metrics"]
    dram_bits = (combined["Commodity DRAM bits index"]*(1-HBM_BITS)+combined["HBM bits index"]*HBM_BITS)-100
    trough = min(rows[:20], key=lambda q: q["ebit"]/q["revenue"])
    margin = D(p["margin"])
    annual_service = D(4744)*D(".045")*D(".82")+SHARES*D(".15")*4
    leg = dict(annual_service=annual_service, name="Memory and storage", anchor=ANCHOR.isoformat(),
               cash=LIQUID-BUYBACK-DEPOSITS-TAX_CLAIMS-RESERVE, debt=D(4744),
               other=D(3510) if release_stake else D(0), facility=D(2000), shares=SHARES, rate=RATE, growth=D(".03"),
               roic=D(p["roic"]), tax=D(".18"), margin=margin, rows=rows, quarter_count=20)
    return dict(legs=[leg], assumptions={
        "Commodity DRAM ASP × Q1": p["dram"], "HBM ASP × Q1": p["hbm"],
        "NAND ASP × Q1": p["nand"], "Commodity utilization %": p["use"],
        "Cash cost decline per quarter after Q2": f'{D(p["cost"]):.1%}',
        "Normalized EBIT margin": f"{margin:.0%}",
        "Mature incremental return": f'{D(p["roic"]):.0%}',
    }, details={
        "Q2 sales and gross margin": f'${q2["revenue"]/1000:.2f}B and {q2["metrics"]["Gross margin %"]:.1f}%',
        "First four quarters vs $43B indicative RPO": f'${sales/1000:.2f}B sales, {43000/sales:.1%} coverage',
        "Year one exit DRAM and NAND bit growth": f'{dram_bits:.1f}% and {combined["NAND bits index"]-100:.1f}%',
        "Lowest modeled quarterly EBIT margin": f'{trough["ebit"]/trough["revenue"]:.1%} in {trough["end"]}',
        "Gross / net first 4 quarters fab capex": (
            f'${sum(r["metrics"]["Gross capex $m"] for r in rows[:4])/1000:.1f}B / '
            f'${sum(r["capex"] for r in rows[:4])/1000:.1f}B'),
        "Normalized cash margin": f'{margin*D(".82")*(1-D(".03")/D(p["roic"])):.1%}',
    })


def _verify():
    # Tie reported totals before using the same magnitudes as index bases.
    if (DRAM+NAND+OTHER != 63613 or 3100+900+1700+153+2595 != 8448
            or 63613-8448-2402 != 52763 or LIQUID != 119133):
        raise ValueError("Recheck Q1 FY27 product sales, GAAP costs or liquidity")
    net = 13210-1446-31
    if net != 11733 or net+GROSS[0]-GRANTS[0] != 24000 or 48248-net != 36515:
        raise ValueError("Recheck cash capex, dispositions and grant timing")


def build():
    """Public-evidence-only driver paths. The common engine supplies pricing."""
    with localcontext() as ctx:
        ctx.prec = 36
        _verify()
        cases = {k: _case(k) for k in PATHS}
        first = cases["base"]["legs"][0]["rows"][0]
        if not (66500 <= first["revenue"] <= 69500
                and abs(first["metrics"]["Gross margin %"]-87) <= D("0.5")):
            raise ValueError("Revisit Micron Q2 GAAP guidance bridge")
        stresses = {
            "Commodity price reset two quarters sooner": _case("base", early=True),
            "HBM repricing delayed one year": _case("base", longer=True),
            "Quarterly cost decline 0.5 point faster": _case("base", cheaper=D(".005")),
            "Inventory held another 20 days": _case("base", stock_days=20),
            "Grant receipts delayed four quarters": _case("base", delay=4),
            "Credit full value of restricted quoted stake": _case("base", release_stake=True),
            "Starting HBM sales $4B within reported DRAM": _case("base", hbm_sales=D(4000)),
            "Starting HBM sales $8B within reported DRAM": _case("base", hbm_sales=D(8000)),
        }
        return dict(ticker="MU", sources=SOURCES.copy(), cases=cases, stresses=stresses,
                    notes=[
            "Q1 FY27 revenue of $63.613B includes $46.497B DRAM, $16.595B NAND and $521M other. "
            "HBM is inside DRAM. An assumed $6B HBM and 3% of DRAM bits imply a substantial "
            "price premium. The split is undisclosed. Test $4B and $8B without changing total "
            "starting sales. Q2 GAAP guidance is $68B ± $1.5B revenue, about 87% gross margin "
            "and $2.64B operating costs. The model checks the first two and uses the third.",
            "The five entries per price and utilization assumption are the ends of rolling years "
            "one to five. Each quarter is 13 weeks, ignoring any future 53rd week. "
            "Near-term pricing reflects scarce supply and sold-out calendar 2027 HBM. Only "
            "about $43B of $172B remaining performance obligations falls in the next year. "
            "Minimum pricing and exclusions limit comparability. No second sale is added. "
            "After the first year new supply pressures DRAM and NAND. The base broadly unwinds "
            "the reported year-on-year increases of roughly 250% and 420% over five years. "
            "Failure test is earlier commodity repricing despite volume growth.",
            "HBM bit growth slows from 16% quarterly to 3.5%. Wafers per HBM bit relative to "
            "conventional DRAM rise from 3.5 to 5.4 as new generations ramp. HBM gets capacity "
            "first. Compare total DRAM bit growth against management’s low-20s calendar 2027 "
            "outlook and NAND against its below-industry outlook. Track actual price per bit, "
            "yield, fab openings and inventory days each quarter.",
            "Capital follows a four-quarter commissioning lag. Spread $13.646B of construction "
            "and $8.380B of uninstalled equipment evenly over year one. Each $10B commissioned "
            "adds 3.4 points of quarterly capacity growth alongside an initial 4.1 points of "
            "process improvement. NAND initially gets 15% of the DRAM expansion effect. "
            "These productivity assumptions approximate the near-term volume outlook. "
            "Replacement tracks D&A and incremental equipment depreciates over eight years. "
            "Q1 gross capex $13.210B less $1.446B incentives and $31M disposals leaves $11.733B "
            "and $36.515B adjusted free cash flow. Q2 brings net H1 spend to $24B. H2 is $28B. "
            "Capex includes cash settlement of prior equipment invoices and purchase commitments. "
            "Future incentives are estimates across programs, with cash timing stressed separately.",
            "Q1 cost of sales $8.448B less $2.595B D&A sets cash production costs. Commodity "
            "fixed cost is 20% of the cash budget even at lower utilization. Operating expenses "
            "grow 2.2% quarterly including stock pay. Working capital tracks trade terms and "
            "115 inventory days plus idle-capacity buildup. Cash tax starts at 15.5%, then "
            "18% from FY28 with no immediate loss credits. Financial income is excluded.",
            "From $119.133B of cash and debt securities, reserve $26.690B of largely refundable "
            "contract liabilities once, $21.140B of net current and long-term tax claims and "
            "$11B for roughly a quarter of operations. Subtract $19.120B spent repurchasing "
            "25M shares after December 3. Diluted proxy is 1,135M legal shares less purchases "
            "plus 12M award overhang. Exclude unquoted stakes, a restricted $3.51B quoted stake "
            "and conditional buyback authority. Test the quoted stake at full value separately. "
            "Debt includes finance leases. Forward cash allows 4.5% debt cost net "
            "of an 18% tax shield and $0.15 quarterly dividends at a constant share count.",
            "The 12.5% operating hurdle assumes a 1.62 cyclical beta, 5.02% Treasury yield "
            "and 4.62% equity premium. Five annual periods after quarter 20 converge to normal "
            "profitability at 3% growth. Net reinvestment includes all later working capital "
            "and converges to growth divided by incremental return times after-tax EBIT. "
            "FY23–26 GAAP operating margins spanned −37%, 5%, 26% and 75%. Base assumes "
            "28%, near FY25 with some HBM benefit. A sales multiple cannot test unit costs.",
        ])
