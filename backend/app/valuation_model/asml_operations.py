"""ASML 2026 Q3 EUR earnings bridge. No listing price enters these estimates."""
from datetime import date

FILING = "https://www.sec.gov/Archives/edgar/data/937966/000162828026065813/"


def operating_cases(plan, prior, bridge, fx, at):
    # The historical quarterly observations in the issuer packet are rounded to EUR millions.
    if (at < date(2026, 12, 26) or plan["sales_m"] != [9718, 8767, 9326, 11662]
            or plan["profit_m"] != [2840, 2757, 2918, 4960]
            or plan["annual_range_m"] != [44000, 45000]
            or plan["final_quarter_range_m"] != [14200, 15200]
            or abs(prior["base"]["shares_m"] - 383.1) > .1):
        raise ValueError("Recheck the ASML operating bridge against the Q3 filing and outlook.")
    # Operating income + equity gain + other income - taxes + equity method profit.
    gross, rd, sga = 6699.8, 1174.4, 352.6
    operating = gross - rd - sga
    reported = operating + 509.7 + 68.2 - 925.0 + 134.7
    tax, shares = .17, 383.1
    gross_rates = dict(bear=.54, base=.56, bull=.57)
    scenarios = plan["scenarios"]
    discount = scenarios["base"]["discount"]
    years, g, r = plan["years"], plan["growth"], plan["terminal_return"]
    out, estimates, margins = {}, {}, {}
    for name, old in prior.items():
        s = scenarios[name]
        # Use Q4's cost run rate without an automatic cut on lower sales.
        spend = 4 * (1200 + 400) * (1 + max(0., s["sales_growth"]))
        sales = old["sales_m"]
        ebit = sales * gross_rates[name] - spend
        margin = ebit * (1 - tax) / sales
        h = s["earnings_growth"]
        ratio = (1 + h) / (1 + discount)
        explicit = sum(ratio**t * (1 - h/s["reinvestment_return"]) for t in range(1, years+1))
        tail = ratio**years * (1 + g) * (1 - g/r) / (discount - g)
        out[name] = dict(old, usd_per_local=fx, shares_m=shares, implied_pe=explicit+tail,
                         terminal_fraction=tail/(tail+explicit))
        margins[name] = margin
        estimates[name] = dict(sales_m=sales, gross_margin=gross_rates[name], opex_m=spend,
                               operating_income_m=ebit, after_tax_m=ebit*(1-tax))
    bridge.update(
        statements=FILING+"financial_statementsxusx.htm", guidance=FILING+"a2026_10x14xpresentation.htm",
        q3_m=dict(sales=11662, gross=gross, rd=rd, sga=sga, operating=operating, gain=509.7,
                  interest_other=68.2, taxes=925., equity_method=134.7, reported=reported,
                  operating_after_normal_tax=operating*(1-tax), basic_shares=shares),
        q4_guidance_m=dict(gross_margin=.57, rd=1200, sga=400), annual_tax=tax,
        operating_cases_m=estimates, primary_net_margins=margins, common_discount=discount,
        common_usd_per_eur=fx,
        policy="EUR millions. Q3 operating margin rose from Q2's 37.1% to 44.4% on gross margin "
               "and operating leverage. Exclude all non-operating income including the EUR 509.7M "
               "investment gain. Model FY27 gross margin at Q2 actual, FY26 guide or Q4 guide. "
               "Annualize Q4 guided operating expenses and scale up with positive sales growth. "
               "Use FY26 tax guidance and Q3 basic shares. These extrapolations are House assumptions. "
               "Hold discount and EUR conversion fixed. Vary those separately only in sensitivities.")
    return out
