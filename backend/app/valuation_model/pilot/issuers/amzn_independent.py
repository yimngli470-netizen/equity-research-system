"""Amazon independent December 21, 2026 study in USD millions.

Earnings-release channel sales and filed geographical segments describe the same
retail pool. The rate inputs and the scenarios below are underwriting judgments.
"""
from datetime import date
from decimal import Decimal as D

from app.forecast.model import _add_months

_SEC = "https://www.sec.gov/Archives/edgar/data/"
_SOURCES = {
    "Amazon Q3 10-Q, notes 1–5 and 8": _SEC + "1018724/000101872426000040/amzn-20260930.htm",
    "Q2 additions and depreciation": _SEC + "1018724/000101872426000026/amzn-20260630.htm",
    "Q3 release and Q4 guidance": _SEC + "1018724/000101872426000038/amzn-20260930xex991.htm",
    "December convertible closing": _SEC + "1018724/000110465926134848/tm2631152d1_8k.htm",
    "Offering and capped call": _SEC + "1018724/000110465926134848/tm2631152d1_ex99-2.htm",
    "Anthropic prospectus, capital structure and notes": _SEC + "2130357/000162828026074944/anthropicpbc-424b4.htm",
}
# Q4 2025, Q1 through Q3 2026. Direct = online + physical stores.
# Direct, seller services, advertising, subscriptions + other, NA, International, AWS.
_HISTORY = (
    (82988+5855, 52816, 21317, 13122+1709, 127083, 50724, 35579),
    (64254+5785, 41578, 17243, 13427+1645, 104143, 39789, 37587),
    (70432+5794, 46780, 19809, 13730+1829, 116177, 42197, 42232),
    (68470+5710, 46492, 19637, 14006+1645, 112852, 43108, 45984),
)
_TAX = D(".22")
_RESERVE = D(30000)
_GROWTH = D(".03")
_QUARTERS = 13  # Q4 2026 through Q4 2029
# All scenarios hold H1 2027 projects and all later explicit growth budgets
# fixed to isolate the cost of missing demand. Maintenance follows depreciation.
_ADDITIONS = (D(145000), D(115000), D(90000), D(70000))
# New AWS growth capacity proxied by filed additions net of maintenance.
_OPENING = ((-2, D(48604-8076)), (-1, D(57116-9230)))
# Full utilization sales per deployed dollar, plateau utilization, lag in quarters,
# direct unit growth, seller volume growth, ad growth, fulfillment pressure,
# mature retail and AWS operating margins, mature incremental return.
_POLICIES = {
    "bear": (".46", ".72", 3, ".025", ".055", ".08", ".010", ".055", ".23", ".115"),
    "base": (".56", ".90", 2, ".050", ".085", ".14", ".000", ".085", ".33", ".165"),
    "bull": (".63", ".96", 2, ".065", ".11", ".18", "-.005", ".100", ".39", ".21"),
}


def _check_history():
    if (any(sum(line[:4]) != sum(line[4:6]) for line in _HISTORY)
            or sum(sum(line[4:]) for line in _HISTORY) != 797455
            or sum(_HISTORY[-1][4:]) != 201944 or 8723+1580+17773 != 28076
            or 168300 - (215192-4535) != -42357):
        raise ValueError("Refresh Amazon channel, operating income or trailing cash evidence")


def _stakes(deferred_credit):
    # Keep the prospectus ownership vector, never also add the old $92.5B
    # preferred and $146.2B note marks. No mark changes enter AWS profit.
    issued = D("1936.452353")
    pending = D("3484.128662")-issued
    gross = (issued+pending*deferred_credit)*83
    realizable = gross*D(".80")
    tax = max(D(0), realizable-18000)*_TAX
    return realizable-tax, D(50000)*D(".75")


def _cloud(i, cohorts, price, utilization, lag, power, compression):
    work, ready, billed = D(0), D(0), D(0)
    for born, spend in cohorts:
        age = i-born-lag
        if age < 0:
            work += spend
        else:
            ready += spend
            billed += spend*utilization*(D(".65") if age == 0 else D(".85") if age == 1 else 1)
    # Installed at September produces revenue through refresh. The new capacity
    # earns its own return only after commissioning. Replaced assets create no
    # new sales. Power and site cost are borne even with idle installed capacity.
    incumbent = D(45984)*D("1.0075")**(i+1)
    added = billed*price/4
    depreciation = D(9230)+ready/28
    ebit = (D(17773)+(incumbent-45984)*D(".52") + added*D(".72")
            - ready*power/4 - ready/28 - (incumbent+added)*compression)
    return incumbent+added, ebit, depreciation, work, ready, billed


def _quarterly(p, *, power, compression, volume_shift):
    price, use, lag, direct, seller, advertising, pressure, *_ = p
    prior = [tuple(map(D, row)) for row in _HISTORY]
    cohorts, rows = list(_OPENING), []
    # Inventory and trade payable days reference gross direct sales. The
    # remaining channels have a net receivables requirement. Seasonal Q4/Q1
    # releases and rebuilds use FY25 cash statement deltas, excluding capex AP.
    seasonal = D(13272-2207) + D(4712-1611)
    for i in range(17):
        yr = (i-1)//4
        first, fees, ads, other, na, intl, old_cloud = prior[i]
        old_retail = na+intl
        # One common Q4 channel starting point, including guided high-teens ads.
        if not i:
            dg, sg, ag, og = map(D, (".065", ".11", ".18", ".11"))
        else:
            taper = D(".005")*yr
            dg = (1+direct-taper)*D("1.01")-1
            sg = (1+seller-taper)*D("1.015")-1
            ag, og = advertising-2*taper, seller-taper
        first1, fees1, ads1, other1 = (first*(1+dg), fees*(1+sg), ads*(1+ag), other*(1+og))
        retail = first1+fees1+ads1+other1
        intl1 = retail*(intl/old_retail+D(".001"))
        na1 = retail-intl1
        # Q3 margins include advertising. Apply only the change in ad mix.
        mix = (ads1/retail-D(19637)/155960)*D(".35")
        drag = (pressure if i else D(".004")) + compression
        na_income = na1*(D(8723)/112852+mix-drag)
        intl_income = intl1*(D(1580)/43108+mix-drag)
        aws, aws_profit, aws_da, work, installed, billed = _cloud(
            i, cohorts, price, use, lag, power, compression)
        prior.append((first1, fees1, ads1, other1, na1, intl1, aws))
        ebit = na_income+intl_income+aws_profit
        # Quarterly growth construction is additive to replacement. Keep the
        # same initial capacity budget under slippage, including the Q4 stub.
        build = D(24000) if not i else _ADDITIONS[yr]*(1+volume_shift)/4
        cohorts.append((i, build))
        aws_invest = build+aws_da
        retail_da = retail*D(4566+1346)/155960
        # Q4 net guide plus an allowance for noncash financed equipment.
        # Thereafter both segments budget economic additions regardless of funding.
        retail_invest = (D(220000)-(175670-3482)+1500-aws_invest if not i
                         else retail_da+retail*D(".04"))
        wc = ((first1-first)*(D(52)-D(72))/365
              + ((fees1-fees)+(ads1-ads)+(other1-other)+(aws-old_cloud))*D(22)/365)
        # Days times the change in quarterly sales already allocate one
        # quarter of the annualized balance change to each quarterly flow.
        if i % 4 == 0:
            wc -= seasonal
        if i % 4 == 1:
            wc += seasonal
        # Run off the YTD increase in unpaid equipment, separately from the
        # trade-payable stress. No further increase in equipment payables.
        supplier = D(21473)/4 if 1 <= i <= 4 else D(0)
        metrics = {
            "AWS sales $m": aws, "AWS EBIT $m": aws_profit, "AWS investment $m": aws_invest,
            "AWS utilization %": 100*billed/installed if installed else D(0),
            "North America sales $m": na1, "International sales $m": intl1,
            "Advertising sales $m": ads1, "3P fees $m": fees1, "Direct sales $m": first1,
            "Subscriptions and other $m": other1, "North America EBIT $m": na_income,
            "International EBIT $m": intl_income, "New construction $m": build,
            "Construction balance": work+build, "New capacity deployed": installed,
            "Billable equivalent": billed,
            "Equipment settlement $m": supplier, "Retail and central investment $m": retail_invest,
        }
        rows.append(dict(end=str(_add_months(date(2026, 12, 31), 3*i)),
                         revenue=aws+retail, ebit=ebit, tax=max(ebit, D(0))*_TAX,
                         da=aws_da+retail_da, capex=aws_invest+retail_invest,
                         wc=wc, other=supplier, metrics=metrics,
                         construction=work+build, commissioned=installed, utilized=billed))
    return rows


def _annual(rows, p, compression):
    # Run the physical deployment model for an additional year before fading.
    # This captures returns on still-uncommissioned December 2029 construction.
    quarters, next_year = rows[:_QUARTERS], rows[_QUARTERS:]
    fy30 = {k: sum(q[k] for q in next_year)
            for k in ("revenue", "ebit", "tax", "da", "capex", "wc", "other")}
    m = {k: sum(q["metrics"][k] for q in next_year) for k in next_year[0]["metrics"]}
    m["AWS utilization %"] /= 4
    for key in ("Construction balance", "New capacity deployed", "Billable equivalent"):
        m[key] = next_year[-1]["metrics"][key]
    quarters.append(dict(fy30, end="2030-12-31", metrics=m))
    aws = m["AWS sales $m"]
    retail = fy30["revenue"]-aws
    direct_mix = m["Direct sales $m"]/retail
    aws_margin, retail_margin = m["AWS EBIT $m"]/aws, (fy30["ebit"]-m["AWS EBIT $m"])/retail
    growth_aws = aws/sum(q["metrics"]["AWS sales $m"] for q in rows[9:13])-1
    growth_retail = retail/sum(q["revenue"]-q["metrics"]["AWS sales $m"] for q in rows[9:13])-1
    da_rate = fy30["da"]/fy30["revenue"]
    initial = (fy30["capex"]-fy30["da"]+fy30["wc"])/fy30["revenue"]
    for year in range(2031, 2037):
        f = D(year-2030)/6
        aws *= 1+growth_aws*(1-f)+_GROWTH*f
        retail *= 1+growth_retail*(1-f)+_GROWTH*f
        cloud_ebit = aws*(aws_margin*(1-f)+(p[8]-compression)*f)
        trade_ebit = retail*(retail_margin*(1-f)+(p[7]-compression)*f)
        sales, income = aws+retail, cloud_ebit+trade_ebit
        # Fade the net cost of expansion (including working capital) into
        # funded perpetual economics. Depreciation equals replacement spend.
        net_investment = sales*initial*(1-f) + income*(1-_TAX)*_GROWTH/p[9]*f
        da = sales*da_rate
        quarters.append(dict(end=f"{year}-12-31", revenue=sales, ebit=income, tax=income*_TAX,
                             da=da, capex=net_investment+da, wc=D(0), other=D(0),
                             metrics={"AWS sales $m": aws, "AWS EBIT $m": cloud_ebit,
                                      "Retail sales $m": retail, "Retail EBIT $m": trade_ebit,
                                      "Direct sales $m": retail*direct_mix}))
    return quarters


def _shorter_terms(rows, days):
    """Apply the change in lost trade credit after building the normal reinvestment path."""
    if not 0 <= days <= 72:
        raise ValueError("Supplier credit reduction must be between zero and 72 days")
    trailing = [D(r[0]) for r in _HISTORY]
    prior = D(0)
    for i, row in enumerate(rows):
        direct = row["metrics"]["Direct sales $m"]
        if i < _QUARTERS:
            trailing = [*trailing[1:], direct]
            direct = sum(trailing)
        # Effective Q1 2027. The first charge brings all trailing sales onto
        # the new terms. Thereafter only changes to this balance consume cash.
        if i:
            balance = direct*days/365
            row["wc"] += balance-prior
            prior = balance
    return prior


def _case(name, *, delay=0, compression=D(0), volume_shift=D(0), use=None, power=D(".03"),
          credit_days=D(0), deferred_credit=D(".50"), extra_shares=D(0), funding_draw=D(0),
          rate=D(".1025"), supplier_tranche=False):
    p = [D(x) for x in _POLICIES[name]]
    p[2] = int(p[2])+delay
    if use is not None:
        p[1] = use
    if p[2] < 1 or not 0 <= p[1] <= 1 or volume_shift <= -1 or not 0 <= deferred_credit <= 1:
        raise ValueError("Invalid AWS capacity or stake assumptions")
    rows = _quarterly(p, power=power, compression=compression, volume_shift=volume_shift)
    rows = _annual(rows, p, compression)
    roic = p[9]
    if credit_days:
        balance = _shorter_terms(rows, credit_days)
        # In perpetuity, fund growth of the lost credit balance as well.
        # Only the incremental requirement belongs in next year's investment.
        next_nopat = (rows[-1]["ebit"]-rows[-1]["tax"])*(1+_GROWTH)
        roic = next_nopat/(next_nopat/roic+balance)
    if funding_draw:
        # Optional cash call with zero recovery. No second opening liability.
        rows[2]["other"] += funding_draw
    facility = D(15000)
    if supplier_tranche:
        # Hypothetical 2027 opening fee paid once, then only actual draws
        # bear interest in the shared liquidity schedule. Not a verified line.
        rows[1]["other"] += D(40000)*D(".005")
        facility += D(40000)
    terminal = rows[-1]
    margin = terminal["ebit"]/terminal["revenue"]
    ant, oai = _stakes(deferred_credit)
    # Fixed EPS shares, equity compensation stays in segment costs. Roll face
    # funding. Current maturities sit inside the face and lease balances.
    cash = D(55783+58443+12960-1385)-_RESERVE
    existing = D(180887+380+14495+426+9300)
    debt = existing+13000
    annual_service = (existing*D(".05")+D(13000)*D(".0075"))*(1-_TAX)
    leg = dict(name="Amazon consolidated", anchor="2026-09-30", shares=D(10929)+extra_shares,
               cash=cash, debt=debt, other=ant+oai, rate=rate, tax=_TAX,
               facility=facility, annual_service=annual_service, borrowing_rate=D(".05"),
               margin=margin, growth=_GROWTH, roic=roic, rows=rows, quarter_count=_QUARTERS)
    ready = rows[12]["commissioned"]
    # Steady-state return on a dollar of new cloud capital after replacement.
    asset_return = (p[0]*p[1]*(D(".72")-compression)-power-D(1)/7)*(1-_TAX)
    threshold = (rate/(1-_TAX)+power+D(1)/7)/(p[0]*(D(".72")-compression))
    return dict(legs=[leg], assumptions={
        "Direct units / seller volume growth in 2027": f"{p[3]:.1%} / {p[4]:.1%}",
        "Ad growth in 2027 / fulfillment cost pressure": f"{p[5]:.1%} / {p[6]:.1%}",
        "AWS annual sales per commissioned dollar at full use": f"${p[0]:.2f}",
        "Commissioning delay / stabilized use": f"{p[2]} quarters / {p[1]:.0%}",
        "Site cost per deployed dollar / year": f"{power:.1%}",
        "AWS expansion spending 2027 / 28 / 29 ($B)": " / ".join(
            f"{x*(1+volume_shift)/1000:.1f}" for x in _ADDITIONS[:3]),
        "Mature retail / AWS operating margins": f"{p[7]-compression:.1%} / {p[8]-compression:.1%}",
        "Operating rate / growth / return on new capital": f"{rate:.2%} / {_GROWTH:.1%} / {roic:.1%}",
        "Trade payable days from Q1 2027": str(72-credit_days),
        "Tax / incremental debt cost after tax": f"{_TAX:.0%} / 5.0%",
        "Supplier financing beyond revolver": "$40B conditional" if supplier_tranche else "None",
        "Value recognized on deferred Anthropic units": f"{deferred_credit:.0%}",
    }, details={
        "Q4 sales / EBIT vs $240–247B / $28.5–33.5B guide":
            f"${rows[0]['revenue']/1000:.1f}B / ${rows[0]['ebit']/1000:.1f}B",
        "Q4 AWS growth YoY": f"{rows[0]['metrics']['AWS sales $m']/35579-1:.1%}",
        "End 2029 new AWS deployed / construction":
            f"${ready/1000:.1f}B / ${rows[12]['construction']/1000:.1f}B",
        "New AWS after-tax return at stable use": f"{asset_return:.1%}",
        "Use needed to earn operating rate before lag":
            f"{threshold:.1%}" if threshold <= 1 else f"{threshold:.1%} (infeasible)",
        "Tax-adjusted Anthropic / haircut OpenAI": f"${ant/1000:.1f}B / ${oai/1000:.1f}B",
        "Stake contribution per share": f"${(ant+oai)/leg['shares']:.2f}",
    })


def build():
    """Build all three operating paths and one-at-a-time counterfactuals."""
    _check_history()
    cases = {k: _case(k) for k in _POLICIES}
    stresses = {
        "Conditional $40B supplier funding at 50bp fee": _case("base", supplier_tranche=True),
        "AWS growth investment cut by 20% from 2027": _case("base", volume_shift=D("-.20")),
        "AWS commissioned two quarters later": _case("base", delay=2),
        "AWS commissioned one quarter earlier": _case("base", delay=-1),
        "AWS utilization capped at 70%": _case("base", use=D(".70")),
        "AWS fully utilized after ramp": _case("base", use=D(1)),
        "Power and site cost 5%": _case("base", power=D(".05")),
        "Additional AWS construction 20%": _case("base", volume_shift=D(".20")),
        "Same build plus 2pt margin loss on all sales": _case(
            "base", volume_shift=D(".20"), compression=D(".02")),
        "Supplier credit shorter by ten days": _case("base", credit_days=D(10)),
        "No value on deferred Anthropic units": _case("base", deferred_credit=D(0)),
        "Full deferred conversion at offer terms": _case("base", deferred_credit=D(1)),
        "Unrecovered $15B customer financing call": _case("base", funding_draw=D(15000)),
        "1% more opening diluted claims": _case("base", extra_shares=D("109.29")),
        "Operating rate one point higher": _case("base", rate=D(".1125")),
    }
    return dict(ticker="AMZN", sources=dict(_SOURCES), cases=cases, stresses=stresses, notes=[
        "North America, International and AWS generated $201.944B of Q3 sales and $28.076B of EBIT. "
        "Trailing CFO of $168.300B less $215.192B gross equipment purchases plus $4.535B proceeds "
        "left negative $42.357B before charging equity pay. Future cash starts from EBIT including pay. "
        "Q3 diluted shares stay fixed at 10.929B. The dilution stress tests an opening share error. "
        "The tax rate of 22% approximates US federal tax plus a small state and foreign allowance. "
        "No gains on private holdings enter operating earnings.",
        "The Q4 channel budget grows store sales 6.5%, seller fees 11%, ads 18% and other services 11%. "
        "The 2027 unit rates moderate recent growth. Add 1% ticket growth and 1.5% fee yield, then fade "
        "unit growth half a point per year. Ads remain inside geographic sales with a 35-point contribution "
        "premium on mix changes. Q3 segment margins include fulfillment and corporate costs. A 40bp Q4 "
        "holiday cost drag applies. Supplier credit is modeled on direct sales with 52 inventory days, "
        "72 payable days and a 22-day receivable proxy elsewhere. Reverse holiday funding each Q1. "
        "The 62-day stress starts in Q1 2027 on trailing direct sales. Hold the FY30 direct share "
        "of retail sales through the transition, then grow the extra funding need with sales in perpetuity.",
        "Start AWS with Q2 and Q3 additions net of property depreciation awaiting commissioning. The "
        "legacy book grows 0.75% sequentially, with 52% contribution on incremental sales. New capacity "
        "earns 65%, 85%, then 100% of assumed stabilized use. The 56-cent base yield per deployed dollar "
        "is near trailing AWS sales divided by September net plant. These are inferred economics. "
        "Use 72% contribution before fixed site cost and seven-year blended depreciation. Maintenance "
        "replaces depreciation dollar for dollar. Break-even use excludes construction time. The "
        "$578B multi-year performance obligation is demand evidence, never incremental revenue.",
        "Q4 economic additions equal the $220B FY26 net cash capex guide less $172.188B cash spent "
        "plus $1.5B estimated financed equipment. Thereafter budget full additions and settle $21.473B "
        "of accrued equipment in FY27. Growth capacity spending steps down from roughly the recent "
        "AWS pace while replacement rises. Retail and shared expansion absorb 4% of sales. Reverse "
        "only property depreciation. Content amortization and operating leases remain in costs.",
        "Keep $30B operating liquidity. Senior claims include $180.887B face debt, $380M short-term, "
        "$14.495B finance leases and about $9.726B financing obligations. Assume rollover and 5% cash cost. "
        "The opening bridge includes the subsequent December $13B convertible and $12.96B proceeds "
        "less $1.385B capped-call cost, with a full-quarter financing cost proxy. "
        "Assume cash principal and no option exercise. Above the $524.96 capped call, incremental "
        "dilution remains unmodeled. "
        "Only the $15B revolver through 2031 is modeled as durable liquidity. The $5B short line and "
        "up to $80B conditional supplier facility are excluded from the base. One sensitivity assumes "
        "$40B of eligible infrastructure purchases permit borrowing between Q1 2027 and Q3 2028. "
        "Pay a 50bp fee in Q1 2027 and 5% after-tax interest on marginal draws. Assume repayment "
        "from retained cash before five-year maturity. Later shortfalls reuse reserved liquidity from "
        "the peak draw. Interest uses net borrowing, which can understate standby cost. Eligibility "
        "and financing rates are uncertain.",
        "Anthropic uses the $83 offer as a dated reference. Model 1,936.45M Class N shares plus a "
        "discounted residual claim on 1,547.68M units at the prospectus terms. The 12% cap uses a "
        "special capitalization denominator. Allow 20% for marketability and dilution, then tax positive "
        "gains over an $18B cost proxy. Replace both September preferred and note values. OpenAI gets "
        "75% of the $50B paid for illiquidity and execution risk. Other private stakes receive zero. "
        "No assumed extra customer draws. Stress a full unrecovered $15B Anthropic facility draw.",
        "A 10.25% nominal operating rate allows about 5.25 points of business risk over a 5% long rate. "
        "Roll capacity through FY30, then fade segment growth and margins toward maturity by 2036. "
        "Net investment including working capital fades to the funded growth requirement. A sustained "
        "return above the operating rate requires both high AWS use and durable retail efficiencies.",
    ])
