"""A portable, private review of frozen inputs. No access to mutable storage."""
from decimal import Decimal as D
from pathlib import Path

from .issuers.now import CASES
from .issuers.now_facts import M
from .receipts import metadata


def usd(n):
    return f"${D(str(n)):,.2f}"


def mm(n):
    return f"{D(str(n))/M:,.1f}"


def pct(n):
    return "—" if n is None else f"{D(str(n)):.2%}"


def table(lines, headings, records):
    lines += ["", "| "+" | ".join(headings)+" |", "|---|"+"---:|"*(len(headings)-1)]
    lines.extend("| "+" | ".join(map(str, row))+" |" for row in records)
    lines.append("")


def render(ids, b, study, comp):
    h, cases = comp["house"], study["cases"]
    base = cases["base"]
    v = base["value"]
    today, year = v["today"], v["month_12"]
    now, due = today["as_of"], year["as_of"]
    out = [f"# ServiceNow · valuation review · {now}", "",
           f"Research only · forecast {study['forecast_id']} · {study['version']} · USD per diluted share",
           "", f"The pilot base case is **{usd(today['per_share'])} today** and "
           f"**{usd(year['per_share'])} on {due}**. The latter includes retained cash. "
           "It estimates what the business would be worth under the assumed cash flows. "
           "The House market method estimates a future trading price.",
           "", "## Same forecast, different questions", ""]
    if comp["market_status"] == "ready":
        price = comp["close"]
        out += [f"The {now} close was {usd(price)}. The base present value is "
                f"{today['per_share']/price-1:+.1%} relative to this close. "
                "The close enters after valuation. All market prices are dated local snapshots."]
    if h["status"] == "ready":
        out += [f"The published House reference was {usd(h['reference'])} on {h['reference_day']}. "
                "The original judge weights below serve only as a common comparison." if h.get("weights")
                else "No verified common weights. Compare scenarios individually."]
        rows = []
        for k in CASES:
            old = h["cases"][k]
            new = cases[k]["value"]
            rows.append([k.title(), usd(old["dcf_today"]), usd(new["today"]["per_share"]),
                         usd(old["dcf"]), usd(new["month_12"]["per_share"]), usd(old["blended"]),
                         usd(old["check_price"])])
        if h.get("weights"):
            w, p = h["weighted"], h["pilot_at_house_weights"]
            rows.append(["Weighted", usd(w["dcf_today"]), usd(p["today"]), usd(w["dcf"]),
                         usd(p["month_12"]), usd(w["blended"]), usd(w["check_price"])])
        table(out, ["Case", "Equity DCF now", "Pilot now", "Equity DCF 12m", "Pilot 12m",
                    "House market 12m", "Market check 12m"], rows)
        out += [f"House market uses {h['market_label']}. Its cross-check uses {h['check_label']}. "
                "Both depend on market multiples. The pilot does not vote on the recommendation."]
        if h.get("weights"):
            out += ["", "House weights by case · "+" · ".join(k+" "+pct(p) for k, p in h["weights"].items())]
        if h.get("matched_rate"):
            original = h["cases"]["base"]["dcf_today"]
            aligned = h["matched_rate"]["today"]
            out += ["", "### What changes at a common discount rate?", "",
                    f"Moving the pilot from {pct(v['rate'])} to the equity DCF’s {pct(h['rate'])} changes "
                    f"present value by {aligned-today['per_share']:+.2f} to **{usd(aligned)}**. "
                    f"Month 12 becomes **{usd(h['matched_rate']['month_12'])}**. "
                    f"The remaining present-value difference versus the old {usd(original)} is "
                    f"{aligned-original:+.2f} per share. That residual includes financing, cash generation, "
                    "timing, share count and maturity differences. The common rate isolates one choice."]
    else:
        out.append(h["reason"])
    if comp["analysts"]:
        table(out, ["Independent 12m market opinion", "Reference date", "Reference", "Estimate"],
              [[k.title(), r["reference_day"], usd(r["quote"]), usd(r["target"])]
               for k, r in comp["analysts"].items()])
        out.append("Independent opinions are context. They are excluded from the calculation and weights.")
    g = comp["fundamental"]
    if "cash_difference" in comp:
        d = comp["cash_difference"]
        kind = "Reconstructed" if g.get("reconstructed") else "Published"
        out += ["", "## Why the generic DCF is different", "",
                f"{kind} {g['version']} gives **{usd(g['value'])} at month 12**, base only. "
                f"It uses {g['sales_to_capital']:.2f} dollars of incremental sales per dollar invested "
                f"and fades operating margin toward {pct(g['history_margin'])}. "
                "Its first cash year uses a sales-to-capital estimate. The pilot models specific uses of cash.",
                "", f"Matched operating cash bridge from {d['start']} to {d['end']}, USD millions. "
                "This explains the first year before financing. Future years and terminal economics also affect value."]
        table(out, ["Step", "Cash effect"], [[label, mm(d[k])] for label, k in (
            ("Generic FCFF", "generic"), ("Reverse generic reinvestment", "implied_investment"),
            ("Change in after-tax profit, including dates and tax", "nopat_change"),
            ("Depreciation and amortization", "da"), ("Working capital release", "wc"),
            ("Gross capex", "capex"), ("New acquisitions", "acquisition"), ("Pilot FCFF", "fcff"))])
    out += ["", "## What the price requires", ""]
    if comp.get("reverse"):
        names = {"margin": "Mature cash margin at current close", "growth": "Year 4 growth at current close",
                 "hurdle": "Mature margin for 10% one-year return", "flat": "Mature margin for flat year-end price",
                 "matched_rate": "Mature margin at old discount rate"}
        table(out, ["Solve one assumption", "Horizon", "Rate", "Target", "Required"],
              [[names[k], r["horizon"].replace("_", " "), pct(r["rate"]), usd(r["target"]),
                pct(r["required"]) if r.get("required") else r["reason"]] for k, r in comp["reverse"].items()])
        out += [f"Base year 4 growth is {pct(v['years'][3]['growth'])}, followed by a fade to "
                f"{pct(v['growth'])}. Mature cash margin is {pct(base['options']['mature_margin'])}. "
                "Each row holds the other drivers fixed. No interim dividends are assumed."]
    else:
        out.append("A matching dated quote was unavailable.")
    out += ["", "### Present value by rate and mature owner cash margin", ""]
    table(out, ["Rate"]+[f"{m}%" for m in range(12, 21, 2)],
          [[pct(group[0]["rate"])]+[usd(item["today"]) for item in group]
           for group in [study["grid"][i:i+5] for i in range(0, 20, 5)]])
    labels = dict(no_new_deals="No new deals or related revenue", pay_up_1pt="Equity pay +1 point of sales for 12 quarters",
                  collections_delayed_300m="$300M collected one quarter later", seasonal_instead_of_guide="Q4 seasonal collections",
                  reserve_up_1b="Additional $1B liquidity reserve", shorter_advantage="Start fading in year 4",
                  amortization_runoff="Remove acquired amortization tax benefit at transition",
                  flat_advances="Deferred revenue flat year over year after year 1",
                  compute_up_1pt="Uncovered compute expense +1 point of sales throughout")
    table(out, ["One change to base", "Present", "Change", "Month 12"],
          [[labels[k], usd(r["today"]), f"{r['today']-today['per_share']:+.3f}", usd(r["month_12"])]
           for k, r in study["stresses"].items()])
    out += ["## Cash audit", "",
            "USD millions unless stated. The trailing year to September 2026 produced 5,334 operating cash "
            "less 584 capex and 2,323 stock compensation, leaving **2,427** or **15.73%** of revenue. "
            "That proxy omits acquisition consideration and principal payments.",
            "", "### September 2026 actual quarter", ""]
    history = study["history"]
    table(out, ["Operating cash bridge", "USD millions"],
          [[k.replace("_", " ").capitalize(), mm(x)] for k, x in history["cash_statement"].items()]
          + [["Reported operating cash", "839.0"], ["Gross capex", "−91.0"],
             ["Cash-equivalent stock pay", "−630.0"], ["Historical proxy", "118.0"]])
    q = base["quarters"][0]
    out += ["The quarter also included $391M of net acquisition consideration. Removing $99M of other "
            "items and this outlay from the $118M proxy leaves **−$372M** before principal flows. "
            "This one quarter does not set the recurring cash margin.",
            "", "### December 2026 base forecast", "",
            f"Subscription revenue {mm(q['contract']['subscription'])} plus services "
            f"{mm(q['contract']['services'])} gives {mm(q['revenue'])}. "
            f"At 98% renewal and 10% expansion on renewed revenue, the remaining net new requirement "
            f"is {mm(q['contract']['required_net_new'])}. This is a required contribution, not reported ACV.",
            "", f"The annual guidance implies {mm(q['house_cfo'])} operating cash in Q4, versus "
            f"{mm(q['mechanical_cfo'])} under seasonal collection timing. The base assumes "
            f"{mm(q['implied_collection_shift'])} of accelerated collections that reverse next quarter. "
            "Check the filed receivable balance and customer advances before accepting this bridge."]
    rows = []
    for q in base["quarters"]:
        src = q["ledger"]["inputs"]
        rows.append([q["end"]]+[mm(x) for x in (
            q["revenue"], q["operating_income"], q["house_cfo"], src["cfo"], src["capex"],
            src["sbc"], q["owner_cash_proxy"], src["acquisitions"], src["nonoperating_cfo"],
            -src["net_borrowing"], q["owner_cash"])])
    table(out, ["End", "Sales", "EBIT", "House CFO", "Pilot CFO", "Capex", "Stock pay",
                "Proxy", "Deals", "Other income removed", "Principal", "Owner cash"], rows)
    out += ["Interest is in CFO. Negative quarterly owner cash uses available liquidity. "
            "The first forecast year starts in October 2026, before the valuation date. "
            "The stub accrues operating cash uniformly and handles debt payments on specific dates.",
            "", "### Customer cash and funding", ""]
    table(out, ["Quarter", "Billings", "Collected", "Receivables", "Deferred sales", "Deferred commissions",
                "Closing liquidity", "Debt face"],
          [[q["end"]]+[mm(q[k]) for k in ("billings","collections","receivables","deferred_revenue","commissions")]
           +[mm(q["funding"][k]) for k in ("closing_cash","closing_debt")] for q in base["quarters"]])
    if comp.get("dilution", {}).get("status") == "ready":
        dil = comp["dilution"]
        table(out, ["Separate vesting illustration", "Gross vesting (M)", "Buybacks ($M)", "End shares (M)", "Dilution"],
              [[label, mm(dil[k]["gross_issuance"]), mm(dil[k]["buyback_spend"]), mm(dil[k]["closing_shares"]),
                pct(dil[k]["dilution"])] for k, label in (("no_offset","No offset"), ("affordable_offset","Affordable offset"))])
        out.append(dil["basis"])
    out += ["", "## Transition to maturity", "",
            "Annual cash after year 3 excludes separately discounted debt service. The year 3 transition "
            "adds back scheduled after-tax interest once. A negative investment balance indicates cash "
            "released by working capital or noncash charges above spending. Such years cannot establish "
            "a reliable incremental return on invested capital."]
    table(out, ["Year end", "Sales", "Growth", "After-tax operating margin", "Cash", "Margin"],
          [[y["end"], mm(y["revenue"]), pct(y["growth"]), pct(y["nopat_margin"]), mm(y["cash"]), pct(y["cash_margin"])]
           for y in v["years"]+[v["mature"]]])
    table(out, ["USD millions", now, due],
          [[label, mm(today[k]), mm(year[k])] for label,k in (
              ("Explicit cash including all scheduled debt service","pv_explicit"),
              ("Of which contractual service","pv_dated"), ("Continuing value","pv_terminal"),
              ("Excess liquidity","surplus"), ("Equity","equity"))]
          + [["Diluted shares (millions)", mm(today["shares"]), mm(year["shares"])],
             ["Value per share", usd(today["per_share"]), usd(year["per_share"])]])
    out += [f"Continuing value supplies {pct(today['terminal_share'])} of the discounted cash stream "
            "before adding surplus liquidity. Treat the terminal cash margin as a key research question.",
            "", "## What to challenge before expanding coverage", "",
            "1. Test the 10% equity hurdle against the legacy rate. The former is an analyst assumption.",
            "2. Check whether advances continue to scale. Deferred revenue can temporarily finance growth.",
            "3. Verify whether cloud costs, equipment contracts and replacement acquisitions fit the forecast. "
            "Armis and Veza were previously purchased. Future deal spending remains a scenario.",
            "4. Verify actual debt refinancing and vesting. The 62-day average paper term is a timing assumption.",
            "", "## Frozen inventory and sources", ""]
    for ticker, item in b["issuers"].items():
        out.append(f"- **{ticker}** · "+(" ".join(item["issues"]) or "No inventory exceptions recorded."))
    out += ["", "Only NOW has a new valuation. The others appear here for baseline coverage.", "",
            f"[Q3 company release]({history['release']}) · "+
            " · ".join(f"[{s['period']}]({s['url']})" for s in history["sources"][-4:]), "",
            f"Data cutoff {b['cutoff']}. Reconstructed for review. The first operating test uses "
            "the actual registration time. Earlier prices and history remain diagnostic.", ""]
    out += [f"- {k.title()} · `{x}`" for k, x in ids.items()]
    return "\n".join(out)+"\n"


def write_report(directory, ids, b, study, comp):
    report = render(ids, b, study, comp)
    if "registration" in ids:
        stamp = metadata(directory, ids["registration"])["sealed_at"]
        report += f"- Operating tests sealed at {stamp}. All outcomes pending.\n"
    name = ids.get("registration", ids["comparison"])
    path = Path(directory)/f"NOW-{name[:12]}.md"
    try:
        with path.open("x", encoding="utf-8") as f:
            f.write(report)
    except FileExistsError:
        if path.read_text(encoding="utf-8") != report:
            raise ValueError("Review path already contains different content") from None
    return path
