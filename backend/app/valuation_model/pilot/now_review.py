"""Render the NOW research packet. Narrative and numbers stay outside Git on replay."""
from decimal import Decimal as D
from hashlib import sha256
from pathlib import Path
import tempfile
import os

from .issuers.now_facts import M


def usd(n):
    return f"${n:,.2f}"


def bn(n):
    return ("−" if n < 0 else "") + f"${abs(n)/(1000*M):,.3f}B"


def pct(n):
    return f"{n:.2%}"


def _head(title, columns):
    return ["", "## "+title, "", "| " + " | ".join(columns) + " |",
            "|---|" + "---:|"*(len(columns)-1)]


def _row(*cells):
    return "| " + " | ".join(map(str, cells)) + " |"


def _gap_review(c, study):
    rows = []
    base = study["cases"]["base"]
    year = base["years"][-1]
    v = base["values"]
    house, old = c["house"], c["historical"]
    rows += _head("Same date, different questions",
                  ["Method", "Dec 2026", "Dec 2027", "Dec 2029 central", "Dec 2029 weighted"])
    rows += [_row("House base DCF", usd(house["dcf"]), usd(house["dcf_12"]), "—", "—"),
             _row("House weighted fair value and market target", usd(house["fair"]), usd(house["target"]), "—", "—")]
    for label, path in (("Original pilot", old["original"]), ("Prior revised DCF", old["revised"]),
                        ("Independent base DCF", v)):
        rows.append(_row(label, *(usd(path[k]["per_share"]) for k in ("today", "month_12", "month_36")), "—"))
    for name, r in c["reports"].items():
        rows.append(_row(name.title()+" price outlook", "—", usd(r["month_12"]["published"]),
                         usd(r["base"]["published"]), usd(r["month_36"]["published"])))
    ref = c["reports"]["astra"]
    rows += ["", f'The December 21 close was {usd(c["close"])}. Both analyst notes used '
             f'{usd(ref["quote_usd"])} on {ref["quote_date"]}. The House market target and analyst '
             'outlooks are future prices. DCF rows value remaining operations and retained cash on each date.',
             "", "The following equivalents discount each published three-year target at the analyst’s hurdle "
             "with no interim distributions. These are purchase thresholds. The gap compares a weighted "
             "threshold with a single independent operating case.", "",
             "| Analyst | Hurdle | Central discounted | Weighted discounted | Weighted less base DCF today |",
             "|---|---:|---:|---:|---:|"]
    for k, r in c["reports"].items():
        rows.append(_row(k.title(), pct(r["hurdle"]), usd(r["base"]["present"]),
                         usd(r["month_36"]["present"]), usd(c["gaps"][k]["discounted_gap"])))
    rows += _head("What changed from the prior revised DCF",
                  ["Year to Sep 2029", "Total sales", "Cash before purchases", "Cash after purchases"])
    for label, line in (("Prior revised", old["revised"]["year_3"]), ("Independent", c["rolling"])):
        rows.append(_row(label, bn(line["sales"]), bn(line["pre_deal"]), bn(line["cash"])))
    prior_tail = study["stresses"]["Prior 13.4% mature cash margin"]["today"]
    rows += ["", f'Both use an 11% operating rate. The independent model spends 1.5% of 2027–29 revenue on '
             f'acquisitions versus 3% previously. Substituting the old 13.4% mature cash margin on the new '
             f'path yields {usd(prior_tail)} today. The rest of the difference includes independent growth, '
             'expenses, collections, moving the explicit endpoint to December and the transition to maturity. '
             'The comparison below uses full calendar FY2029 for both independent and analyst estimates.']
    for k in ("astra", "opus"):
        a, g = c["reports"][k], c["gaps"][k]
        rows += _head(k.title()+" · what changes the December 2029 price",
                      ["Substitution in order", "USD per share", "Change"])
        for i, s in enumerate(g["steps"]):
            rows.append(_row(s["label"], usd(s["price"]), f'{s["change"]:+.2f}' if i else "—"))
        m = a["base"]["inputs"]["multiple"]
        rows += ["", f'The starting DCF implies {g["implicit_multiple"]:.2f}× on this cash definition. '
                 'Attribution depends on the order. The multiple step also absorbs differences in later '
                 'growth, reinvestment, cash definitions and discounting.', ""]
        if k == "astra":
            ai = a["base"]["inputs"]
            rows += [f'Using independent pre-purchase cash of **{bn(year["pre_deal"])}** with Astra’s '
                     f'{m}×, {bn(ai["net_cash"])} net cash and {ai["shares"]/(1000*M):.2f}B shares gives '
                     f'**{usd(g["same_cash"])}**. The {pct(a["hurdle"])} return hurdle from the close needs '
                     f'{usd(g["required_exit"])} at exit or {pct(g["required_driver"])} on Astra’s '
                     f'{bn(ai["sales"])} sales. That margin uses a different revenue denominator from our '
                     f'{pct(year["pre_margin"])}. Astra’s {ai["growth"]:.1%} annual cash growth for '
                     f'{ai["years"]} more years and {ai["perpetual_growth"]:.1%} forever support '
                     f'{a["base"]["dcf_multiple"]:.2f}× on an end-of-year basis. '
                     f'If the same {m}× multiple applies to independent cash after purchases, the value is '
                     f'{usd((year["fcff"]*m+ai["net_cash"])/ai["shares"])}. This sensitivity assumes '
                     'purchased growth continues to require cash after the target date.', "",
                     f'The seven-year growth assumption would take Astra’s normalized annual cash '
                     f'from {bn(a["base"]["cash"])} to {bn(a["base"]["cash"]*(1+ai["growth"])**ai["years"])} '
                     f'by FY2036. The independent path reaches {bn(base["annual"][-1]["fcff"])} after investment. '
                     'Those definitions differ. The key research question is how much continued growth costs.']
        else:
            rows += [f'The nearest independent proxy is **{usd(year["proxy"]/v["today"]["shares"])} per share** '
                     f'against {usd(a["base"]["inputs"]["cash_per_share"])} in Opus. At {m}× the proxy gives '
                     f'{usd(g["same_cash"])}. The annual cash needed for {usd(g["required_exit"])} at exit '
                     f'is {usd(g["required_driver"])} per share. The proxy includes after-tax coupons, '
                     'excludes interest income and precedes purchases of other companies.']
        rows += ["", "### Rebuild from the displayed terms", "",
                 "| Case | Weight | Terms | Rebuilt | Published | Published less rebuilt |",
                 "|---|---:|---|---:|---:|---:|"]
        for j, row in enumerate([a["month_12"], *a["cases"], a["month_36"]]):
            u = row.get("inputs", {})
            if not u:
                terms = "Scenario sum"
            elif k == "astra":
                terms = (f'({bn(u["sales"])} × {pct(u["margin"])} × {u["multiple"]} + '
                         f'{bn(u["net_cash"])}) / {u["shares"]/(1000*M):.2f}B')
            elif j == 0:
                terms = f'FY28 EPS {usd(u["eps"])} × {u["multiple"]}'
            else:
                terms = f'{usd(u["cash_per_share"])} × {u["multiple"]} · implies {bn(row["cash"])} cash'
            rows.append(_row(row.get("name", "2027" if not j else "2029 weighted"),
                             pct(row["probability"]) if "probability" in row else "—",
                             terms, usd(row["rebuilt"]), usd(row["published"]), f'{row["residual"]:+.2f}'))
        if k == "opus":
            i = a["base"]["inputs"]
            rows += ["", f'Opus gives {bn(i["subscriptions"])} of subscription revenue and a pre-stock-pay '
                     f'FCF margin of {pct(i["fcf_margin"])}. The calculation starts at the stated cash per share.']
        rows += ["", *["- "+s for s in a["limitations"]],
                 f'- Model {a["model"]} · saved assessment `{a["report_id"]}`.']
    return rows


LABELS = dict(renewal="Effective retention", core_expansion="Core expansion on retained",
              ai_expansion="Incremental AI expansion on retained", new_business="New business on opening",
              services_growth="Services growth", subscription_margin="Adjusted subscription gross margin",
              services_margin="Adjusted services gross margin", operating_expenses="Adjusted operating expense / sales",
              stock_pay="Stock compensation / sales", integration="Integration and severance / sales",
              capex="Cash capex / sales", advance_elasticity="Deferred growth / sales growth",
              purchases="Cash acquisitions / sales")


def render(ids, study, comparison):
    base = study["cases"]["base"]
    v, y, check = base["values"], base["years"][-1], base["guidance"]
    h = study["history"]
    out = ["# ServiceNow · independent valuation review", "",
           f'**{usd(v["today"]["per_share"])} per share on {study["as_of"]}** · '
           f'**{usd(v["month_36"]["per_share"])} remaining value in three years**', "",
           f'The central case generates {bn(y["revenue"])} of FY2029 sales. It converts '
           f'{pct(y["pre_margin"])} into operating cash after stock compensation and capex, '
           f'falling to {pct(y["cash_margin"])} after purchases of businesses. '
           'The independent forecast has no market quote, House forecast or analyst price input. '
           'I had already read both analyst reports when choosing the assumptions.']
    out += _head("Unweighted operating cases", ["Case", "FY29 sales", "GAAP EBIT margin", "Cash before deals",
                                               "Today", "Month 12", "Month 36"])
    for k, case in study["cases"].items():
        last = case["years"][-1]
        out.append(_row(k.title(), bn(last["revenue"]), pct(last["margin"]), bn(last["pre_deal"]),
                        *(usd(case["values"][s]["per_share"]) for s in ("today", "month_12", "month_36"))))
    out += ["", "Downside combines seat losses, lower pricing power and higher compute and integration costs. "
            "Upside combines AI adoption, better delivery margins and faster moderation of stock pay. "
            "These are joint stresses without assigned probabilities. They are not statistical bounds."]
    if comparison:
        out += _gap_review(comparison, study)
    out += _head("Independent forecast · demand", ["Fiscal year", "Opening subscriptions", "Lost",
                  "Core expansion", "AI expansion", "New", "Acquired", "Subscription", "Growth", "Services"])
    for row in base["years"]:
        t = row["contract"]
        out.append(_row(row["year"], *(bn(t[k]) for k in ("opening", "lost", "core", "ai", "new", "acquired",
                                                          "subscription")), pct(row["subscription_growth"]), bn(t["services"])))
    out += ["", f'Q4 starts at {bn(base["quarters"][0]["contract"]["subscription"])} of subscriptions, '
            f'plus {bn(base["quarters"][0]["contract"]["services"])} of services at the Q3 run rate. '
            'The Q4 operating guide is 12% GAAP. Reported 98% renewal measures expiring contract value '
            'and can include downsells. The forecast uses effective revenue retention on the prior-year quarter. '
            'For roughly three-year contracts, loss of 2% of renewing value suggests about 0.7% of the book '
            'annually before downsells. The base allows another 1.3 points for contraction. '
            'Core and incremental AI expansion are separate judgments. New contracts contribute recognized '
            'revenue, with neutral currency assumed.', "",
            f'Guided 18.5% growth on $12.85B of prior December current remaining performance obligations '
            f'implies {bn(check["guided_crpo"])} covering {pct(check["forward_coverage"])} of FY27 sales, '
            f'against {pct(check["prior_coverage"])} on estimated FY26 sales. This is a cross-check. '
            'Backlog does not add a second stream of revenue.']
    out += _head("Independent forecast · cash generation",
                 ["USD billions", "FY2027", "FY2028", "FY2029"])
    for key, label in (("revenue", "Sales"), ("normalized_gross", "Adjusted gross profit"),
                       ("normalized_opex", "Adjusted operating cost"), ("stock", "Stock compensation"),
                       ("integration", "Integration / severance"), ("amortization", "Purchased amortization"),
                       ("operating_income", "GAAP operating profit"), ("depreciation", "Equipment depreciation"),
                       ("wc", "Working capital use (negative releases cash)"), ("capex", "Cash capex"),
                       ("cfo", "CFO proxy, including coupons"), ("proxy", "CFO less capex and stock pay"),
                       ("pre_deal", "Before deals, excluding financing"), ("purchases", "Acquisitions"),
                       ("fcff", "Operating cash after purchases")):
        out.append(_row(label, *(bn(row[key]) for row in base["years"])))
    out += ["", "The four cost deductions from adjusted gross profit recover GAAP EBIT. "
            "Tax EBIT at 24%, reverse depreciation and amortization, then subtract working capital use, "
            "capex and purchases. The second calculation uses derived operating cash flow (CFO) to check the arithmetic. Fixed diluted "
            "shares assume cash-equivalent stock pay. No separate dilution charge or buyback credit.",
            "", f'The FY26 CFO proxy is {pct(check["cfo_margin"])} of sales. Reaching the 37% GAAP guide '
            f'would require another {bn(check["cfo_gap"])}. Cash interest income is excluded, tax is '
            'normalized and other working capital stays flat. An illustrative stress advances that amount '
            'into December collections and reverses it in March. The gap cannot be attributed solely to '
            'receivables. The 36% adjusted FCF guide includes a separate transaction-cost adjustment.']
    out += _head("Assumptions · FY2027 / FY2028 / FY2029",
                 ["Driver", "Bear", "Base", "Bull"])
    cases = list(study["cases"].values())
    for key, label in LABELS.items():
        out.append(_row(label, *[" / ".join(f"{n:.2%}" for n in case["drivers"][key]) for case in cases]))
    for key, label in (("ebit", "Mature operating margin"), ("incremental_return", "Mature return on new capital"),
                       ("cash_margin", "Mature cash margin"), ("hold", "Years at FY29 growth before fade")):
        out.append(_row(label, *[case["terminal"][key] if key == "hold" else
                                  pct(case["terminal"][key]) for case in cases]))
    out += ["", "### Why these assumptions", "",
            "- **Demand.** Base subscription growth starts below the 18.5% current backlog guide. "
            "Existing accounts expand more slowly as the installed base grows. Paid AI offsets part of the decline. "
            "FY27 new business includes any unseparated anniversary effect of earlier purchases. "
            "The acquired column isolates purchases after the forecast starts.",
            "- **Delivery and overhead.** Q3 adjusted subscription gross margin was about 80% and services lost "
            f'about 19% of sales on the adjusted basis. Adjusted operating costs were {pct(h["normalized_opex_ratio"])} '
            "of sales. Base assumes small utilization gains and integration costs running off gradually. "
            "Cloud commitments sit inside delivery costs. A one-point cost increase tests undercoverage.",
            "- **Equity pay.** Q3 expense was $633M versus $630M added back in operating cash. The historical "
            f'trailing proxy uses the cash-flow measure and totals {bn(h["trailing_proxy"])}. Future grants '
            "are charged once. Only upside reaches management’s sub-10% objective by 2029.",
            "- **Customer funding.** Sales growth drives receivables and commission balances seasonally. "
            "The base discounts growth in advances by 15% to reflect collection and billing uncertainty. "
            "The share of sales financed by customers is especially sensitive to receivables.",
            "- **Investment.** Q3 equipment depreciation was about 4% of revenue. Base capex keeps pace. "
            "New purchases are a normalized tuck-in budget from FY27, separate from historical consideration. "
            "They buy annual recurring revenue at an assumed 7×, recognized from the next quarter. "
            "Assume 60% finite-lived intangibles over six years, alongside the disclosed amortization schedule. "
            "The no-deal stress removes both future purchases and acquired sales.",
            "- **Maturity.** The base 23% mature EBIT margin allows operating leverage and lower stock pay "
            "after acquired amortization runs down. A 24% return on incremental capital is a judgment about "
            "a mature recurring software platform. The model reinvests 3% / 24% of mature after-tax profit. "
            "Growth fades to 3% by 2036. Cash margins move linearly from FY29 to the funded mature margin, "
            "including future investment. No extra amortization or deal adjustment is layered on top.",
            "- **Capital costs.** A 5.02% Treasury yield plus 1.30 operating beta times a 4.62% premium gives "
            "11.026%, rounded to 11%. The beta is a research assumption. Contractual debt service is discounted "
            "at 5% after applying a 24% coupon tax shield. The $1.5B reserve is withheld, strategic stakes "
            "are excluded and cash earns no incremental yield. Commercial paper redemption follows its "
            "estimated term. Cash accrues uniformly in partial operating periods and debt is paid on scheduled dates."]
    out += _head("Growth after FY2029", ["Year", "Sales", "Growth", "Cash margin", "Cash after reinvestment"])
    for tail in base["annual"]:
        out.append(_row(tail["year"], bn(tail["revenue"]), pct(tail["growth"]), pct(tail["margin"]), bn(tail["fcff"])))
    cagr = (tail["fcff"]/y["fcff"])**(D(1)/7)-1
    out += ["", f'Cash after investment compounds at {pct(cagr)} in the seven years through FY2036. '
            f'The first perpetuity year earns {bn(base["terminal"]["next_nopat"])} after tax, '
            f'reinvests {bn(base["terminal"]["investment"])} and leaves {bn(base["terminal"]["cash"])}.']
    out += _head("DCF audit · present value on each date",
                 ["Date", "Explicit operations", "Continuing value", "Surplus cash", "Debt service", "Equity", "Per share"])
    for r in v.values():
        out.append(_row(r["as_of"], bn(r["pv_explicit"]-r["pv_dated"]), bn(r["pv_terminal"]),
                        bn(r["surplus"]), bn(r["pv_dated"]), bn(r["equity"]), usd(r["per_share"])))
    out += ["", f'The model holds the share count at {v["today"]["shares"]/M:.3f}M diluted shares. '
            f'Continuing value represents {pct(v["today"]["pv_terminal"]/v["today"]["operating_pv"])} '
            'of today’s operating value. The terminal formula divides next year’s cash by the operating '
            'discount rate less perpetual growth. The terminal cash amount includes required reinvestment.']
    out += _head("Sensitivity · present value", ["Operating rate", "20% mature EBIT", "23% mature EBIT", "26% mature EBIT"])
    for i in (0, 3, 6):
        out.append(_row(pct(study["grid"][i]["rate"]), *(usd(z["today"]) for z in study["grid"][i:i+3])))
    out += _head("One change at a time", ["Change from base", "Today", "Change", "Month 36"])
    for label, r in study["stresses"].items():
        out.append(_row(label, usd(r["today"]), f'{r["today"]-v["today"]["per_share"]:+.2f}', usd(r["month_36"])))
    out += ["", "### What would change the conclusion", "",
            "1. Reconcile actual Q4 cash to the $4.25B subscription midpoint, 12% GAAP operating margin "
            "and any acceleration in collections. Check Q1 for reversal.",
            "2. Separate renewal timing, seat contraction and prior acquisitions from paid AI expansion. "
            "A weaker FY27 subscription outlook should change the demand path.",
            "3. Test gross margin, stock compensation, capex and acquisition cash separately. "
            "Revisit the post-2029 runway if incremental AI revenue fails to cover delivery cost.",
            "4. Check FY2030 cloud payments against contracted usage. A mismatch between expense recognition "
            "and payments can change the cash path even when lifetime costs are unchanged.",
            "", "### Evidence and replay", "",
            f'[Q3 results and guidance]({h["release"]}) · '
            '[Q4 2025 backlog](https://investor.servicenow.com/news/news-details/2026/'
            'ServiceNow-Reports-Fourth-Quarter-and-Full-Year-2025-Financial-Results-Board-of-Directors-Authorizes-Additional-5B-for-Share-Repurchase-Program/default.aspx) · '
            '[Q2 objectives](https://investor.servicenow.com/news/news-details/2026/ServiceNow-Reports-Second-Quarter-2026-Financial-Results/default.aspx) · '
            '[Treasury](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve&field_tdr_date_value_month=202612) · '
            '[NYU implied premium](https://pages.stern.nyu.edu/adamodar/New_Home_Page/home.htm)', "",
            " · ".join(f'[{s["period"]} filing]({s["url"]})' for s in h["sources"][-4:]), "",
            "These are dated estimates for review. Inputs, quarterly ledgers, later cash flows and "
            "unrounded sensitivity values are retained in the private receipts. Display rounding may affect totals.", ""]
    out.extend(f'- [{label.title()} receipt]({key}.json)' for label, key in ids.items() if label != "review")
    return "\n".join(out)+"\n"


def write(directory, ids, study, comparison):
    report = render(ids, study, comparison)
    path = Path(directory)/f"NOW-independent-{sha256(report.encode()).hexdigest()[:12]}.md"
    with tempfile.NamedTemporaryFile(dir=directory, mode="w", encoding="utf-8") as tmp:
        tmp.write(report)
        tmp.flush()
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            if path.is_symlink() or path.read_text(encoding="utf-8") != report:
                raise ValueError("Review file conflicts with the new report") from None
    return path
