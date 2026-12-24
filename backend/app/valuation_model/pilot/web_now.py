"""Project the existing ServiceNow model onto the read-only pilot response."""
from . import now_comparison
from .issuers.now_facts import M
from .now_review import LABELS


def _period(row):
    # The FY30–36 fade only projects revenue and cash after reinvestment.
    # Missing income and spending are deliberately left unestimated.
    end = row["end"] if "end" in row else f'{row["year"]}-12-31'
    return dict(end=end, revenue=row["revenue"]/M, fcff=row["fcff"]/M,
                ebit=row["operating_income"]/M if "operating_income" in row else None,
                capex=row["capex"]/M if "capex" in row else None)


def _prices(values):
    return {k: values[k]["per_share"] for k in ("today", "month_12", "month_36")}


def _case(c):
    v = c["values"]["today"]
    t = c["terminal"]
    assumptions = [
        dict(label=label, value=" / ".join(f"{x:.2%}" for x in c["drivers"][key]))
        for key, label in LABELS.items()
    ]
    assumptions.extend([
        dict(label="Mature cash margin", value=f'{t["cash_margin"]:.2%}'),
        dict(label="Years at FY29 growth before fade", value=str(t["hold"])),
    ])
    # The underlying forecast rejects any unfunded period. Move dated debt
    # service out of explicit FCFF since net claims already include it.
    leg = dict(name="ServiceNow", rate=t["rate"], growth=t["growth"],
               roic=t["incremental_return"], margin=t["ebit"], gap=0, first_gap=None,
               shares=v["shares"]/M, explicit=(v["pv_explicit"]-v["pv_dated"])/M,
               terminal=v["pv_terminal"]/M, claims=v["net_claims"]/M,
               annual=[_period(y) for y in c["years"] + c["annual"]],
               quarters=[_period(q) for q in c["quarters"]])
    return dict(**_prices(c["values"]), assumptions=assumptions, legs=[leg])


def study(s):
    history = s["history"]
    common = s["common"]
    inputs = common["rate_inputs"]
    base = s["cases"]["base"]
    last = base["years"][-1]
    notes = [
        "Operating assumptions run from FY2027 through FY2029, in that order. "
        "The first forecast quarter uses Q4 2026 guidance. Later years through 2036 "
        "project sales and free cash flow directly.",
        f'Base FY2029 cash margin falls from {last["pre_margin"]:.2%} after stock compensation '
        f'and capex to {last["cash_margin"]:.2%} after acquisitions. Shares stay fixed.',
        f'The operating rate rounds a {inputs["treasury"]:.2%} Treasury yield plus an assumed '
        f'{inputs["beta"]:.2f} operating beta times a {inputs["premium"]:.2%} equity premium '
        f'to {base["terminal"]["rate"]:.1%}. Contractual debt service is discounted separately '
        f'at {common["debt_rate"]:.1%}. The model sets aside ${common["reserve"]/(1000*M):.1f}B of cash.',
    ]
    sources = [
        dict(label="Q3 results and guidance", url=history["release"]),
        *(dict(label=f'{r["period"]} filing', url=r["url"]) for r in history["sources"][-4:]),
        dict(label="Treasury yields", url="https://home.treasury.gov/resource-center/data-chart-center/"
             "interest-rates/TextView?type=daily_treasury_yield_curve&field_tdr_date_value_month=202612"),
        dict(label="NYU implied equity premium", url="https://pages.stern.nyu.edu/adamodar/New_Home_Page/home.htm"),
    ]
    return dict(cases={k: _case(v) for k, v in s["cases"].items()},
                stresses=[dict(label=k, today=v["today"], month_36=v["month_36"], funded=True)
                          for k, v in s["stresses"].items()],
                grid=[dict(rate=r["rate"], margin=r["ebit"], price=r["today"]) for r in s["grid"]],
                notes=notes, sources=sources)


def _report(author, r, gap, near):
    one, three = r["month_12"], r["month_36"]
    if one["date"] != near["as_of"]:
        raise ValueError("Mismatched ServiceNow one-year comparison")
    mult = r["base"]["inputs"]["multiple"]
    basis = "pre-acquisition cash" if author == "astra" else "cash per share after stock compensation"
    notes = [
        f'The independent model implies {gap["implicit_multiple"]:.2f}× {basis}. '
        f'Applying the analyst’s {mult}× multiple to the independent cash proxy '
        f'with the analyst’s valuation method gives ${gap["same_cash"]:.2f}.',
        f'The displayed scenario formulas rebuild to ${three["rebuilt"]:.2f} on a weighted basis. '
        "The published target uses the analyst’s stated scenario prices.",
        *r["limitations"],
    ]
    return dict(author=author, issued=r["as_of"], target_date=three["date"], target=three["published"],
                near_date=one["date"], near=one["published"], near_rebuilt=one["rebuilt"],
                near_independent=near["per_share"], weighted=three["published"],
                central=r["base"]["published"], steps=gap["steps"], notes=notes)


def _expectation(author, r, gap):
    inputs = r["base"]["inputs"]
    need = gap["required_driver"]
    driver = (f'a {need:.2%} cash margin on ${inputs["sales"]/(1000*M):.1f}B of sales'
              if author == "astra" else f'${need:.2f} of cash per share')
    return (f'{author.title()}’s {r["hurdle"]:.1%} annual return hurdle from the closing price '
            f'requires ${gap["required_exit"]:.2f} in three years, or {driver} '
            f'at {inputs["multiple"]}× under its central assumptions.')


def archive(s, baseline):
    c = now_comparison.compare(s, baseline)
    h = c["house"]
    saved = baseline["issuers"]["NOW"]["house"]
    near = s["cases"]["base"]["values"]["month_12"]
    house = dict(date=saved["as_of"], fair=h["fair"], target=h["target"],
                 target_date=saved["body"]["targets"][0]["date"], status="published")
    benchmarks = [
        dict(label="House base DCF", today=h["dcf"], month_12=h["dcf_12"], month_36=None),
        dict(label="Original pilot DCF", **_prices(c["historical"]["original"])),
        dict(label="Prior revised DCF", **_prices(c["historical"]["revised"])),
    ]
    reports, reverse = [], []
    for k in ("astra", "opus"):
        r, gap = c["reports"][k], c["gaps"][k]
        reports.append(_report(k, r, gap, near))
        reverse.append(_expectation(k, r, gap))
    return dict(close=c["close"], house=house, reports=reports, reverse=reverse, benchmarks=benchmarks)
