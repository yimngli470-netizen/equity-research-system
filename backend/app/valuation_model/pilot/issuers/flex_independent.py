"""December 21, 2026 conditional FLEX package, USD and shares in millions.

The two businesses carry external sales only. Standalone EPS divisors are
equivalents for valuing one entitled share, not record-date legal counts.
"""
from datetime import date
from decimal import Decimal as D, localcontext

from ..claims import NOTICE, flex_check, flex_terms

DAY = date(2026, 12, 21)
_ANCHOR = "2026-09-25"
_SEC = "https://www.sec.gov/Archives/edgar/data/866374/"
_SOURCES = {
    "September consolidated 10-Q": _SEC+"000086637426000042/flex-20260925.htm",
    "Axiom information statement, pp. 90–108": _SEC+"000119312526495915/d176167dex991.htm",
    "Axiom CY27 outlook, slides 14, 20 and 23": "https://www.sec.gov/Archives/edgar/data/"
                                              "2130999/000119312526502209/d174120dex991.htm",
    "December 15 preferred completion": _SEC+"000086637426000054/flex-20261215.htm",
    "December 11 board terms": NOTICE,
    "Exchange notice": "https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2026-947",
    "FY27 guidance before separation": "https://investors.flex.com/news/news-details/2026/"
                                       "FLEX-REPORTS-SECOND-QUARTER-FISCAL-2027-RESULTS/default.aspx",
}
# Quarter ends estimated on a calendar-month basis. March fiscal year.
_ENDS = [f"{y}-{md}" for y in range(2026, 2030) for md in ("03-31", "06-30", "09-30", "12-31")
         if "2026-09-30" < f"{y}-{md}" < "2029-12-31"]
# Rolling year one, two, three. Two future quarters to March plus two to September.
# First year external sales by business. Internal transfer revenue is eliminated.
_INITIAL = (((3120, 2650), (3300, 2811), (3360, 2800), (3440, 2850)),
            ((1900, 1350), (2200, 1650), (2160, 1650), (2270, 1760)))
# Growth in the two revenue lines in years 2 / 3, operating margin in
# perpetuity and mature return on new investment. Entries are percentages.
_PATHS = {
    "bear": (((-5, 0), (1, 2), 3.5, 11), ((-10, 2), (2, 6), 6.5, 13)),
    "base": (((6, 5), (5, 4), 5, 15), ((21, 27), (16, 20), 10.5, 19)),
    "bull": (((10, 8), (8, 7), 6, 18), ((32, 39), (24, 30), 13, 24)),
}


def _pct(x):
    return D(str(x))/100


def _bases():
    # Consolidated minus the historical carve-out. Pro forma Axiom adds
    # EPC, purchase accounting, employee transfers and standalone costs.
    sales = 6362+5347
    parent_ebit = 806-374
    ax_sales = 3160+1550+451+24
    ax_ebit = 374+68-42-10-32
    if sales+4710 != 16419 or ax_sales != 5185 or ax_ebit != 358 or parent_ebit != 432:
        raise ArithmeticError("Flex perimeter mismatch")
    # Current operating assets less liabilities, net of cash. Includes
    # customer-controlled inventories and customer funding. No current debt.
    parent_wc = (20174-3083-15049)-(6393-65-5213)
    child_wc = 7808-1000-5745
    # Acquisition financing at face, rather than net carrying values. EPC's
    # cash travels with Axiom. Pay issuance costs from parent cash once.
    parent_cash = 3083-65-775-88
    child_cash = 65+160+775
    if parent_cash+child_cash != 3083+160-88:
        raise ArithmeticError("Cash transfer does not balance")
    return (
        dict(sales=sales, ebit=parent_ebit, wc=parent_wc, cash=parent_cash, reserve=750,
             debt=5232, facility=2750, tax=_pct(24), rate=_pct(9.75), growth=_pct(2.5)),
        dict(sales=ax_sales, ebit=ax_ebit, wc=child_wc, cash=child_cash, reserve=350,
             debt=2400+32+2000, facility=1265, tax=_pct(23), rate=_pct(11.25), growth=_pct(3)),
    )


def _guide_sales(i, y2, y3):
    """CY27 guidance stress. Phase the cloud ramp after Flex fiscal year-end."""
    # Keep Q1 CY27 intact so the entire FY27 guide still reconciles.
    if i <= 4:
        return tuple(map(D, ((2200, 1650), (3350, 1500), (4050, 1500), (4750, 1500))[i-1]))
    # Normalize quarter weights after the ramp. The two forecast growth
    # steps apply to full calendar sales without repeating the launch pattern.
    year, quarter = divmod(i-5, 4)
    weight = _pct((23, 24, 26, 27)[quarter])
    return tuple(weight*total*(1+_pct(g2))*(1+_pct(g3) if year else 1)
                 for total, g2, g3 in zip((14350, 6150), y2, y3, strict=True))


def _leg(name, idx, shares, *, lost_customer=False, slower_payment=False, extra_pref=0,
         immediate=False, guided=False):
    company = _bases()[idx]
    guided = bool(guided and idx)
    if guided:
        company["tax"] = _pct(22.5)
    y2, y3, margin, roic = _PATHS[name][idx]
    stress = {"bear": -1, "base": 0, "bull": 1}[name]
    # The normalized manufacturing spread applies only to estimated value
    # added. This decomposition is an underwriting proxy, not reported mix.
    pass_through = (_pct(70), _pct(55))[idx]
    capture = (_pct(29.5), _pct(31))[idx]
    # Unit yields and utilization flow through gross profit. Small deviations
    # from segment guidance cover standalone functions, stranded overhead,
    # awards and purchased amortization on a consolidated GAAP basis.
    shock = (_pct(2.5), _pct(4))[idx]*stress
    cash_sga = (_pct(3.45), _pct(3.8))[idx]
    annual_amort = (D(24), D(118))[idx]
    # EBIT includes an assumed compensation allocation of 0.55%/0.7%.
    stock = (_pct(.55), _pct(.7))[idx]
    prior_run = D(company["sales"]*2)
    balance = D(company["wc"])
    wc_ratio = balance/prior_run
    history = []
    mix = []
    for i, end in enumerate(_ENDS):
        y, q = divmod(i, 4)
        if guided and i:
            left, right = _guide_sales(i, y2, y3)
        elif y == 0:
            # Preserve Q3 midpoint for all cases. Diverge on orders from Q4.
            units = 1 + stress*(_pct(3), _pct(7))[idx] if q else D(1)
            left, right = (D(v)*units for v in _INITIAL[idx][q])
        else:
            a, b = mix[i-4]
            g1, g2 = (y2, y3)[y-1]
            left, right = a*(1+_pct(g1)), b*(1+_pct(g2))
        if lost_customer and idx and 1 <= i <= 4:
            # Stress one full year of quarter bases, then keep the loss
            # through the YoY recursion, without taking the haircut twice.
            left -= (left+right)*_pct(23)
        mix.append((left, right))
        sales = left+right
        added = sales*(1-pass_through)
        ramp = D(min(i, 8))/8
        spread = capture+ramp*(_pct(1.5), _pct(3))[idx]+(shock if i else 0)
        gross = added*spread
        awards = sales*stock
        overhead = sales*cash_sga
        # Estimate cash dis-synergies and duplicate functions beyond
        # recurring overhead in the initial transition year only.
        transition = D((15, 12)[idx]) if y == 0 else D(0)
        ebit = gross-overhead-awards-transition-annual_amort/4
        depreciation = sales*_pct(((1.65, 1.65, 1.65), (1.5, 2, 2.4))[idx][y])
        capex = sales*_pct(((1.9, 1.9, 1.9), (6, 5, 4))[idx][y])
        if guided and 1 <= i <= 4:
            # Midpoint of the adjusted operating guide. This GAAP bridge
            # is our assumption. Standalone overhead is already in EBITDA.
            depreciation = D(450)*sales/20500
            capex = sales*_pct(6)
            ebit = sales*_pct(13.5)-awards-transition-depreciation-annual_amort/4
            spread = (ebit+overhead+awards+transition+annual_amort/4)/added
        # Use trailing half-year sales annualized for balance intensity. The
        # initial period uses the prior half-year's quarterly mean as lag.
        lag = history[-1]["revenue"] if i else prior_run/4
        run = (lag+sales)*2
        days_shock = D(10)/365 if slower_payment and i >= 1 else D(0)
        new_balance = run*(wc_ratio+days_shock)
        # $85m of past separation cash is sunk. This is additional spending.
        residual_cost = D((65, 35)[idx]) if i == 0 else D(0)
        metrics = {("ITS $m", "Cloud and cooling $m")[idx]: left,
                   ("RMS $m", "Power incl EPC $m")[idx]: right,
                   "Value added $m": added, "Conversion spread %": spread*100,
                   "Stock pay in costs $m": awards, "Working capital days": (wc_ratio+days_shock)*365}
        history.append(dict(end=end, revenue=sales, ebit=ebit, tax=max(D(0), ebit)*company["tax"],
                            da=depreciation+annual_amort/4, capex=capex, wc=new_balance-balance,
                            other=residual_cost, metrics=metrics))
        balance = new_balance
    # Explicit fade to steady state. Avoid replacing year-three funded
    # investment with the mature return requirement in one step.
    sales = sum(x["revenue"] for x in history[-4:])
    sales_growth = sales/sum(x["revenue"] for x in history[-8:-4])-1
    start_margin = sum(x["ebit"] for x in history[-4:])/sales
    fixed_ratio = sum(x["capex"]-x["da"] for x in history[-4:])/sales
    for step in range(1, 8):
        t = D(step)/7
        g = (1-t)*sales_growth+t*company["growth"]
        prior = sales
        sales *= 1+g
        ebit = sales*((1-t)*start_margin+t*_pct(margin))
        tax = ebit*company["tax"]
        wc = (sales-prior)*(wc_ratio+days_shock)
        mature_fixed = (ebit-tax)*g/_pct(roic)-wc
        weight = D(1) if immediate else t
        fixed = (1-weight)*fixed_ratio*sales + weight*mature_fixed
        da = sales*(_pct(1.65), _pct(2.4))[idx]
        history.append(dict(end=f"{2029+step}-09-30", revenue=sales, ebit=ebit, tax=tax, da=da,
                            capex=da+fixed, wc=wc, other=D(0),
                            metrics={"Reinvestment $m": fixed+wc}))
    annual_service = (D(5232)*_pct(4.9)*(1-company["tax"]) if not idx else
                      D(165 if guided else 136)*(1-company["tax"])+120)
    return dict(name=("Continuing Flex", "Axiom")[idx], anchor=_ANCHOR,
                cash=D(company["cash"]-company["reserve"]),
                debt=D(company["debt"]+(extra_pref if idx else 0)), other=D(0),
                shares=shares, facility=D(company["facility"]), annual_service=annual_service,
                rate=company["rate"], growth=company["growth"], roic=_pct(roic),
                margin=_pct(margin), tax=company["tax"], rows=history)


def _case(name, *, lost_customer=False, slower_payment=False, haircut=D(0), extra_pref=0,
          immediate=False, guided=False):
    retained, ratio = D(".12"), D(1)
    shares = D(375)
    legs = [_leg(name, i, n, lost_customer=lost_customer, slower_payment=slower_payment and (not guided or i == 1),
                 extra_pref=extra_pref, immediate=immediate, guided=guided)
            for i, n in enumerate((shares, shares*ratio/(1-retained)))]

    def growth_string(idx):
        first, second = _PATHS[name][idx][:2]
        return f"{first[0]}% / {first[1]}%, then {second[0]}% / {second[1]}%"

    assumptions = {
        "ITS / RMS growth in rolling years 2 and 3": growth_string(0),
        "Cloud / Power growth in rolling years 2 and 3": growth_string(1),
        "First-year order conversion after Q3, Flex / AXM":
            {"bear": "−3% / −7%", "base": "Plan / plan", "bull": "+3% / +7%"}[name],
        "Flex / AXM mature EBIT margins": " / ".join(f"{leg['margin']:.1%}" for leg in legs),
        "Flex / AXM rates": " / ".join(f"{leg['rate']:.2%}" for leg in legs),
        "Flex / AXM terminal growth": " / ".join(f"{leg['growth']:.1%}" for leg in legs),
        "Flex / AXM mature cash return on investment": " / ".join(f"{leg['roic']:.1%}" for leg in legs),
        "Fixed investment transition": "Immediate mature return" if immediate else "Seven-year fade",
        "Leakage on Flex’s retained AXM": f"{haircut:.0%} of retained stake",
    }
    if guided:
        assumptions["AXM calendar 2027 sales / adjusted EBITDA margin"] = "$20.5bn / 13.5%"
        assumptions["AXM cash capex / depreciation / interest and other"] = "6% / $450m / $165m"
        assumptions["AXM working capital days added"] = "10" if slower_payment else "0"
    return dict(legs=legs, retained=retained, retained_haircut=haircut, ratio=ratio, assumptions=assumptions,
                details={"Flex / AXM pre-reserve cash": "$2,155m / $1,000m",
                         "Flex / AXM liquidity held back": "$750m / $350m",
                         "Flex / AXM pre-conversion shares": f"{shares}m / {legs[1]['shares']:.2f}m"})


def build():
    """Only the pending, regular-way property as of the record date."""
    terms = flex_terms(DAY)
    if (terms["status"] != "announced" or terms["expected_ex_date"] != "2027-01-04"
            or terms["child_per_entitled_share"] != 1 or terms["child"] != "AXM"
            or terms["distributed_fraction"] != .88 or terms["retained_fraction"] != .12
            or flex_check(DAY, DAY, date(2027, 1, 4))["status"] != "unavailable"):
        raise ValueError("Review the distribution and entitlement before repricing")
    with localcontext() as ctx:
        ctx.prec = 36
        cases = {name: _case(name) for name in _PATHS}
        stresses = {
            "Axiom loses half of its largest customer": _case("base", lost_customer=True),
            "Both companies absorb ten extra working capital days": _case("base", slower_payment=True),
            "20% leakage on retained Axiom block": _case("base", haircut=D(".2")),
            "Preferred claim costs 25% above face": _case("base", extra_pref=500),
            "Require mature capital returns from year four": _case("base", immediate=True),
            "Axiom CY27 operating guide midpoints": _case("base", guided=True),
            "Axiom guide plus ten extra working capital days": _case("base", guided=True, slower_payment=True),
        }
    notes = [
        "Conditional value per entitled regular-way FLEX on December 21, 2026. January 4 separation "
        "is planned. A sale with rights can convey the entitlement. One AXM goes to the investor "
        "and the retained 12% sits inside ex-Flex. Withhold post-event price comparisons until terms, "
        "completion, both raw quotes and entitlement are verified. No standalone holding is added.",
        "Use the guided 375m diluted parent proxy and 426.14m AXM equivalents at 88% distributed. "
        "These replace the information statement’s preliminary 412m EPS assumption for this analysis. "
        "Actual award allocation and conversion terms await review. Retained shares are carried "
        "at child value as a proxy for expected sale proceeds, without a second debt reduction. "
        "If the expected separation fails, the bridge refinancing and standalone values need rebuilding.",
        "September half-year sales / GAAP EBIT were $16,419m / $806m. Removing historical Axiom "
        "$4,710m / $374m leaves $11,709m / $432m. Axiom pro forma reaches $5,185m / $358m after "
        "EPC, purchase accounting and standalone adjustments. Eliminate the $24m intercompany "
        "sales uplift for external demand. Operating series use calendar quarter-end estimates.",
        "Q3 combined sales match $9.02bn guidance midpoint. Base reaches $35.4bn FY27 using "
        "pre-separation perimeter guidance. Segment allocations assume orders convert from Q4, "
        "with no separately verified backlog. Power grows faster than cloud from a smaller base. "
        "Two customers supplied 46% and 20% of historical Axiom sales in the first half.",
        "The base puts calendar 2027 Axiom sales at $15.70bn ($8.93bn cloud and $6.77bn power), "
        "23% below the $20.5bn issuer midpoint. Management reports 95% coverage from backlog and "
        "commitments including customer co-investment. The base assumes slower deployment. "
        "That haircut is a judgment, with limited visibility into conversion timing.",
        "Guide stresses reach $14.35bn cloud and $6.15bn power in CY27, holding March sales fixed "
        "and accelerating cloud deployments thereafter. Use 13.5% adjusted EBITDA including "
        "standalone costs, subtract $450m depreciation, $118m amortization, stock pay and transition "
        "charges, then use 6% capex. Apply 22.5% tax and $165m annual interest proxy. Preserve "
        "the senior claim and pre-conversion shares in place of management’s roughly 460m converted "
        "shares. Later growth runs on the higher base. Compare historical funding days with ten "
        "additional days on Axiom only. The cash conversion goal is not imposed.",
        "Assume 70% / 55% material pass-through. Starting conversion spreads of 29.5% / 31% "
        "translate to 8.85% / 13.95% gross margins and improve with utilization. Overhead of "
        "4% / 4.5% includes equity pay of 0.55% / 0.7% against consolidated $94m H1 expense. "
        "Deduct $60m / $48m duplicate costs for one year plus $100m total remaining cash costs.",
        "Hold working capital at September operating days on annualized half-year sales, including "
        "supplier credit and customer advances. Model 1.9% Flex capex and 6%, 5%, 4% Axiom as capacity "
        "ramps, informed by $345m historical H1 Axiom net capex. Then fade growth and margins with "
        "fixed investment intensity converging over seven years to the level required by mature "
        "returns after funding working capital. Nominal rates are judgments. Axiom carries a 1.5 point premium "
        "over Flex for customer concentration and capacity execution risk.",
        "Conditional refinancing replaces the $4.4bn EPC bridge once with $2.4bn of Axiom term loans "
        "and $2bn preferred issued December 15. Carry $32m inherited debt. Deduct $88m financing "
        "fees from parent cash. Parent $5,232m debt stays intact. Assume rollover including $2,349m due "
        "FY28 and revolvers of $2,750m / $1,265m subject to availability. Parent interest at 4.9% "
        "and annualized $136m Axiom interest receive 24% / 23% tax shields. Retention also allows "
        "$120m annual preferred dividends. Face value approximates the senior claim. Missing VWAP, "
        "conversion timing, dividend resets, bridge carry and actual disposal costs remain risks. "
        "The preferred stress adds $500m to the claim in lieu of simulating an unknown conversion price.",
    ]
    return dict(ticker="FLEX", sources=dict(_SOURCES), notes=notes, cases=cases, stresses=stresses)
