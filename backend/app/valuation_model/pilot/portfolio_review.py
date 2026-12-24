"""Private, self-contained comparison dossier. No web routes, network calls or DB."""
from hashlib import sha256
from html import escape
import os
from pathlib import Path
import tempfile

from . import receipts
from .portfolio_comparison import compare
from .portfolio_fundamental import calculate, TICKERS
from .study import json_safe

NAMES = dict(AMZN="Amazon", MU="Micron", TSLA="Tesla", FLEX="Flex & Axiom")
FOCUS = dict(
    AMZN="Can new AWS capacity earn its cost before the next investment cycle?",
    MU="How long can today's unusually high free cash flow last?",
    TSLA="What must a paid autonomous fleet earn beyond the core business?",
    FLEX="What would an entitled holder own if the separation closes?",
)
STYLE = """
:root{color-scheme:light;--ink:#182f3d;--muted:#485f68;--line:#cddad9;--accent:#006f67;--soft:#e5f5ef}
*{box-sizing:border-box}
body{font:16px/1.55 system-ui,sans-serif;margin:0;color:var(--ink);background:#fff}
main{width:min(1080px,93%);margin:42px auto 90px}a{color:var(--accent);text-underline-offset:3px}
header{padding-bottom:20px}h1,h2{font:500 clamp(2rem,5vw,3.65rem)/1.1 Georgia,serif;margin:12px 0 20px}
h2{font-size:2.35rem}h3{font-size:1.18rem;margin:28px 0 10px}p{max-width:89ch;margin:10px 0 16px}
small,footer{color:var(--muted);font-size:.86rem}nav{display:flex;gap:16px;flex-wrap:wrap}
.kicker,nav a{font-size:.78rem;letter-spacing:.11em;text-transform:uppercase;font-weight:700}
.kicker{color:var(--accent)}section{border-top:3px solid var(--ink);padding:32px 0 50px;scroll-margin:10px}
.grid{overflow:auto;margin:10px 0 18px}table{width:100%;border-collapse:collapse;font-size:.9rem;
font-variant-numeric:tabular-nums}th,td{padding:10px 12px;border-bottom:1px solid var(--line);
text-align:right;vertical-align:top;min-width:76px}th:first-child,td:first-child{text-align:left}
th{font-weight:600;color:var(--muted);background:#f3f6f6}td:first-child{min-width:150px}
table.wide td:nth-child(3){min-width:230px;text-align:left}tr.hot td{background:var(--soft);font-weight:600}
tbody tr:hover{background:#f6f9f8}details{border-top:1px solid var(--line);padding:12px 0}
summary{cursor:pointer;font-size:1rem;color:var(--accent);font-weight:650;padding:4px 0}
details[open] summary{margin-bottom:12px}a:focus-visible,summary:focus-visible{outline:2px solid var(--accent)}
.key{background:var(--soft);padding:16px 20px;border-left:4px solid var(--accent);max-width:none}
.sources{display:flex;flex-wrap:wrap;gap:10px 20px;font-size:.9rem}
@media(max-width:680px){body{font-size:15px}main{margin-top:22px}td,th{padding:8px}summary{min-height:44px}}
@media print{section{break-before:page}details>*{display:block!important}table{font-size:8pt}
.grid{overflow:visible}td,th{padding:4px!important;min-width:0!important}tr{break-inside:avoid}nav{display:none}}
"""


def _fmt(x):
    return escape(str(x))


def usd(x):
    return "—" if x is None else f"${x:,.2f}"


def bn(x):
    return f"{x/1000:,.2f}"


def table(columns, rows, highlight=None, wide=False):
    cls = "wide" if wide else ""
    header = "".join(f"<th scope='col'>{_fmt(k)}</th>" for k in columns)
    content = []
    for i, row in enumerate(rows):
        if len(row) != len(columns):
            raise ValueError("Report columns differ")
        cells = "".join(f"<td>{_fmt(v)}</td>" for v in row)
        content.append("<tr"+(" class='hot'" if i == highlight else "")+">"+cells+"</tr>")
    return f"<div class='grid'><table class='{cls}'><thead><tr>{header}</tr></thead><tbody>"+(
        "".join(content)+"</tbody></table></div>")


def note(s):
    return "<p>"+_fmt(s)+"</p>"


def fold(label, text):
    return f"<details><summary>{_fmt(label)}</summary>{text}</details>"


def _cash(leg, part):
    t = leg["terms"]
    html = f"<h3>{_fmt(leg['name'])}</h3>"
    html += note(f'Nominal operating rate {t["rate"]:.2%} · perpetual growth {t["growth"]:.2%} · '
                 f'mature EBIT margin {t["margin"]:.2%} · tax {t["tax"]:.1%} · return on new investment '
                 f'{t["roic"]:.1%}. Terminal cash of ${bn(leg["next_fcff"])}B funds growth by reinvesting '
                 f'{t["growth"]/t["roic"]:.1%} of next year’s operating profit after tax.')
    html += table(["December 21, 2026", "USD billions"], [
        ["PV of explicit operations", bn(part["explicit"])], ["PV of continuing value", bn(part["terminal"])],
        ["Retained cash above reserve, net of draws", bn(part["cash"])], ["Other assets or adjustments", bn(t["other"])],
        ["Debt and other senior claims", bn(-t["debt"])], ["Equity before any retained stake", bn(part["equity"])],
    ], 5)
    html += note(f'Divisor {part["shares"]:,.2f}M shares. Peak incremental borrowing need '
                 f'${bn(leg["peak_draw"])}B against ${bn(t["facility"])}B modeled capacity. '
                 f'Annual financing and payout allowance ${bn(t["annual_service"])}B. '
                 f'Shortfall ${bn(leg["funding_gap"])}B'+
                 (f', first seen {leg["first_gap"]}.' if leg["first_gap"] else '.'))
    fields = ("revenue", "ebit", "tax", "da", "capex", "wc", "other", "fcff")

    def financial(rows):
        return table(["Period end", "Sales", "EBIT", "Tax", "D&A", "Capex", "Δ WC", "Other", "FCFF"],
                     [[r["end"], *(bn(r[k]) for k in fields)] for r in rows])

    html += "<small>Full years · USD billions · positive working capital changes consume cash</small>"
    html += financial(leg["annual"])
    html += fold("Quarterly cash schedule · USD billions", financial(leg["rows"][:leg["quarter_count"]]))
    years = leg["annual"][:3]
    html += fold("Operating drivers by year", table(["Driver", *(y["end"] for y in years)], [
        [k, *(f'{y["metrics"][k]:,.2f}' if k in y["metrics"] else "—" for y in years)]
        for k in years[0]["metrics"]])+
        note("Dollar metrics in millions sum the quarters. Percentages are simple quarterly averages. "
             "Other indicators show the last quarter of each year."))
    return html


def _replay(a):
    h = (f'<h3>{_fmt(a["author"].title())} · {_fmt(a["issued"])} · {usd(a["target"])} '
         f'for {_fmt(a["target_date"])}</h3>')
    message = (f'The independent DCF on that target date is {usd(a["independent"])}. '
               f'The published target is {a["target"]-a["independent"]:+,.2f} dollars away. ')
    if a["hurdle"] is not None:
        message += (f'Discounting the issued price back to December 21 at the stated {a["hurdle"]:.0%} '
                    f'hurdle gives {usd(a["purchase_threshold"])} before distributions. ')
    if a["quote_date"]:
        message += f'The analyst started at {usd(a["quote"])} on {a["quote_date"]}.'
    h += note(message)
    if a["near_published"] is not None:
        text = (f'One year to {a["near_date"]} · reported {usd(a["near_published"])} · '
                f'rebuilt {usd(a["near"])} · remaining independent DCF {usd(a["near_independent"])}.')
        h += note(text)
    else:
        h += note("No separate 12-month outlook was recorded.")
    h += table(["Case", "Weight", "Displayed economics", "Rebuilt", "Published"], [
        [r["name"].split(" — ")[0], f'{r["weight"]:.0%}', r["formula"], usd(r["rebuilt"]), usd(r["published"])]
        for r in a["rows"]]+[["Scenario mix", "100%", "Weighted average before any discretionary adjustment",
                               usd(a["rebuilt_mix"]), usd(a["weighted"])]], a["central"], wide=True)
    h += table(["Change in order", "USD / share", "Change"], [
        [s["label"], usd(s["price"]), f'{s["change"]:+,.2f}' if i else "—"] for i, s in enumerate(a["bridge"])])
    h += "".join(note(n) for n in a["notes"])
    return h+f'<small>Saved {_fmt(a["model"])} report · {_fmt(a["report_id"])}</small>'


def _decision(result, comparison):
    t, b = result["ticker"], result["cases"]["base"]
    leg = b["legs"][0]
    year = leg["reference"]
    if t == "AMZN":
        cut = next(x for k, x in result["stresses"].items() if k.startswith("AWS growth investment cut"))
        text = (f'Year to {year["end"]} has ${bn(year["ebit"])}B of operating income and only '
                f'${bn(year["fcff"])}B left after reinvestment. The central path requires another '
                f'${bn(leg["funding_gap"])}B beyond the modeled facility. Cutting AWS expansion by '
                f'20% yields {usd(cut["today"])} and stays within modeled capacity. '
                'Test actual commissioning, utilization and financing terms before relying on the base.')
    elif t == "MU":
        nxt = leg["annual"][3]
        text = (f'Operating cash after investment falls from ${bn(year["fcff"])}B in the year to '
                f'{year["end"]} to ${bn(nxt["fcff"])}B one year later. The timing of the price reset '
                'matters more than a single peak earnings or free cash flow multiple. '
                'Check contract pricing, customer deposits, fab spending and the undisclosed HBM mix.')
    elif t == "TSLA":
        core = result["stresses"]["Core only, retain development"]["today"]
        scale = result["stresses"]["Scaled network on base core"]["today"]
        text = (f'Core with development spending gives {usd(core)}. The delayed fleet adds '
                f'{usd(b["values"]["today"]["price"]-core)}. Scaling the fleet on the same core gives '
                f'{usd(scale)}. The base is conditional on delayed deployment. Other ventures have no assigned value.')
        if comparison:
            text += (f' The closing quote would require {comparison["reverse"]["implied_odds"]:.0%} success '
                     'in the core-versus-scale mix. A result above 100% means neither endpoint supports the quote.')
    else:
        v = b["values"]["today"]
        text = (f'Conditional on the announced terms, {usd(v["ex_parent"])} for continuing Flex already '
                f'includes {usd(v["retained_value"])} of retained Axiom. Only the distributed '
                f'{usd(v["distributed"])} is added to reach {usd(v["price"])} per entitled share. '
                'Verify closing, actual claims and entitlement before comparing prices across separation.')
    return "<p class='key'>"+_fmt(text)+"</p>"


def company(result, comp, ids):
    t, base = result["ticker"], result["cases"]["base"]
    html = f"<section id='{t}'><div class='kicker'>{t} / {_fmt(NAMES[t])}</div><h2>{FOCUS[t]}</h2>"
    html += _decision(result, comp)
    html += table(["Conditional path", "Present", "Dec 2027", "Dec 2029", "Funding gap"],
                  [[k.title(), *(usd(v["price"]) for v in r["values"].values()),
                    " / ".join("$"+bn(p["funding_gap"])+"B" for p in r["legs"]) if not r["funded"] else "None modeled"]
                   for k, r in result["cases"].items()], 1)
    if t == "FLEX":
        html += table(["Claim per entitled share", "Present", "Dec 2027", "Dec 2029"], [
            [label, *(usd(v[k]) for v in base["values"].values())] for k, label in
            (("ex_parent", "Ex-parent including retained"), ("distributed", "Distributed child"),
             ("price", "One original package"))], 2)
    if comp:
        house = comp["house"]
        known = (f'House on {house["date"]} · weighted DCF {usd(house["fair"])} and '
                 f'{usd(house["target"])} market target for {house["target_date"]}.' if house["status"] == "published"
                 else "House target "+house["status"].replace("_", " ")+".")
        rev = comp["reverse"]
        subject = "continuing Flex only" if t == "FLEX" else NAMES[t]
        html += note(f'December 21 close {usd(comp["close"])}. {known} Holding all explicit cash and other '
                     f'claims fixed, matching that quote through the terminal EBIT margin of {subject} alone '
                     f'would require {rev["required"]:.1%}, versus {rev["margin"]:.1%} modeled. '
                     'This is a mechanical stress. Values above 100% are economically infeasible.')
    html += "<h3>Operating assumptions</h3>"
    cases = [result["cases"][k] for k in ("bear", "base", "bull")]
    html += table(["Driver", "Bear", "Base", "Bull"],
                  [[k, *(c["assumptions"].get(k, "—") for c in cases)] for k in base["assumptions"]])
    if base["details"]:
        html += table(["Base check", "Model output"], list(base["details"].items()))
    html += fold("Evidence, judgments and limitations", "".join(note(n) for n in result["notes"]))
    html += fold("Cash flows, reinvestment and financing",
                 "".join(_cash(l, part) for l, part in zip(base["legs"], base["values"]["today"]["parts"], strict=True)))
    html += "<h3>Change one operating assumption or financing plan</h3>"
    html += table(["Sensitivity", "Present", "Δ today", "Dec 2029", "Funding gap"], [
        [name, usd(v["today"]), f'{v["today"]-base["values"]["today"]["price"]:+,.2f}', usd(v["month_36"]),
         "Yes" if not v["funded"] else "—"] for name, v in result["stresses"].items()])
    grid = result["grid"]
    html += fold("Discount rate and terminal profit sensitivity", table(
        ["Rate change / final EBIT margin", "−2 points", "Base", "+2 points"],
        [[f'{grid[i]["rate_shift"]:+.1%}', *(usd(r["price"]) for r in grid[i:i+3])] for i in (0, 3, 6)], 1)+
        note("All operating legs move together. These sensitivities keep the base funding assumptions."))
    if comp:
        html += "<h3>Reconstruction of the original analyst reports</h3>"
        if "opus" not in comp["reports"]:
            html += note("No eligible Opus report exists in the frozen baseline.")
        for r in comp["reports"].values():
            html += _replay(r)
    links = [f'<a href="{_fmt(url)}">{_fmt(label)}</a>' for label, url in result["sources"].items()
             if url.startswith("https://")]
    links += [f'<a href="{key}.json">{_fmt(k.title())} receipt</a>' for k, key in ids.items() if k != "baseline"]
    html += "<h3>Sources and calculation records</h3><div class='sources'>"+"".join(links)+"</div>"
    return html+"<p><a href='#top'>Back to overview ↑</a></p></section>"


def render(records):
    nav = "".join(f'<a href="#{t}">{t}</a>' for t in records)
    rows = []
    for t, (s, c, ids) in records.items():
        base = s["cases"]["base"]
        reports = c["reports"] if c else {}
        rows.append([t, usd(c["close"] if c else None),
                     *(usd(s["cases"][k]["values"]["today"]["price"]) for k in ("bear","base","bull")),
                     usd(base["values"]["month_36"]["price"]),
                     *(usd(reports.get(k, {}).get("target")) for k in ("astra", "opus"))])
    overview = table(["Issuer", "Close", "Bear", "Base", "Bull", "Dec 2029 DCF", "Astra 2029", "Opus 2029"], rows)
    html = ("<!doctype html><html lang='en'><meta charset='utf-8'><meta name='viewport' "
            "content='width=device-width, initial-scale=1'><title>Independent valuation review</title>"
            "<style>"+STYLE+"</style><main id='top'><header><div class='kicker'>Private research · 21 December 2026</div>"
            "<h1>What accounts for the valuation gaps?</h1><nav>"+nav+"</nav>"+overview+
            note("The three cases are unweighted intrinsic values today. The 2029 DCF is remaining value on "
                 "December 21, 2029. Analyst columns preserve issued market targets on their own dates. "
                 "Detailed comparisons use the same day as each analyst. A dash means unavailable."))
    if "AMZN" in records:
        html += note("Amazon's base requires new financing.")
    if "FLEX" in records:
        html += note("Flex assumes an entitled holding if the separation closes.")
    if "TSLA" in records and records["TSLA"][1]:
        html += note("Tesla's archived target includes a transaction branch overtaken by events.")
    html += ("</header>"+"".join(company(*v) for v in records.values())+
             "<footer>Research only · No price or analyst inputs enter the independent calculations. "
             "Researchers had access to earlier discussions. Figures are dated reconstructions. "
             "Each operating path discounts free cash to the firm at period end, with cash accruing uniformly "
             "during a partial period. Surplus above reserves earns zero. Existing senior claims roll at par. "
             "Facility capacity is a modeled ceiling, subject to refinancing. A shortfall makes the price conditional. "
             "Flow weights and cash are calculated before display rounding. Each bridge uses sequential substitutions. "
             "A residual records the effect of imprecision or undisclosed assumptions. "
             "Analyst hurdle equivalents exclude interim distributions. These reports do not affect live decisions."
             "</footer></main></html>")
    return html


def run(directory, tickers=TICKERS, baseline_id=None, *, report=False):
    """Complete the standalone pass for every requested company before opening the baseline."""
    records, result = {}, {}
    for t in tickers:
        study = calculate(t)
        key = receipts.seal(directory, "independent-operating", json_safe(study))
        records[t] = [study, None, dict(independent=key)]
    if baseline_id:
        baseline = receipts.read(directory, baseline_id, kind="baseline")
        for t, (study, _, ids) in records.items():
            comp = compare(study, baseline)
            ids["comparison"] = receipts.seal(directory, "analyst-replay", json_safe(dict(
                comp, baseline_id=baseline_id, independent_id=ids["independent"])))
            records[t][1] = comp
    for t, (s, _, ids) in records.items():
        result[t] = dict(ids, values={k: str(round(v["values"]["today"]["price"], 2))
                                      for k, v in s["cases"].items()}, funded=s["cases"]["base"]["funded"])
    if report:
        data = render(records).encode()
        path = Path(directory)/f"Independent-review-{sha256(data).hexdigest()[:12]}.html"
        with tempfile.NamedTemporaryFile(dir=directory) as tmp:
            tmp.write(data)
            tmp.flush()
            try:
                os.link(tmp.name, path)
            except FileExistsError:
                if path.is_symlink() or path.read_bytes() != data:
                    raise ValueError("Review path conflicts with prior file") from None
        result["review"] = str(path)
    return result
