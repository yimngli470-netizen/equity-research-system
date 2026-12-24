"""Read the legacy standalone and transaction cases without assuming a merger."""
from decimal import Decimal as D
import re


def _one(pattern, text):
    match, = re.findall(pattern, text)
    return D(match.replace(",", ""))


def replay(author, body):
    if author != "astra":
        raise ValueError("No reviewed TSLA report from that author")
    text = body["report_markdown"]
    shares = _one(r"use ([\d.]+) billion diluted shares", text)
    ratio = _one(r"assume ([\d.]+) SpaceX shares per Tesla share", text)
    probability = _one(r"judgmental ([\d.]+)% probability", text)/100
    acquirer = _one(r"Combining \$([\d.]+) trillion", text)*1000
    standalone = _one(r"\$([\d.]+) trillion weighted standalone", text)*1000
    old_shares = _one(r"assuming ([\d.]+) billion pre-deal", text)
    rows = []
    for line in text.splitlines():
        if not line.startswith("|") or "B × " not in line:
            continue
        name, odds, core, optional, mult, price = (s.strip() for s in line.strip("|").split("|"))
        sales, margin = map(D, re.fullmatch(r"\$([\d.]+)B × ([\d.]+)%", core).groups())
        option = D(0)
        if "Break-even" not in optional:
            units, million, unit = re.search(r"([\d.,]+)(M?) (?:active )?cars × \$([\d,]+)", optional).groups()
            option = D(units.replace(",", ""))*D(unit.replace(",", ""))/(1000 if million else 10**9)
            if "Optimus" in optional:
                option += _one(r"plus \$([\d.]+)B from Optimus", optional)
        multiple = D(mult.removesuffix("×"))
        rows.append(dict(name=name, weight=D(odds.removesuffix("%"))/100,
                         published=D(price.removeprefix("$")),
                         rebuilt=(sales*margin/100+option)*multiple/shares,
                         formula=f"(${sales}B × {margin}% + ${option}B) × {multiple} / {shares}B shares",
                         core=sales*margin/100, optional=option, multiple=multiple))
    if len(rows) != 3 or not 0 <= probability <= 1:
        raise ValueError("Review Tesla standalone and deal cases")
    merger = (acquirer+standalone)*ratio/(old_shares+ratio*shares)
    weighted = sum(r["weight"]*r["published"] for r in rows)
    combined = merger*probability+weighted*(1-probability)
    mid = rows[1]
    return dict(rows=rows, central=1, near=None, notes=[
        f"The standalone probability average is ${weighted:.2f}. The archived analyst then "
        f"used a {probability:.0%} merger probability, {ratio} new shares per Tesla share and "
        f"{old_shares}B old SpaceX shares. Combined equity of ${acquirer+standalone:,.0f}B gives "
        f"${merger:.2f} per original share. Mixing those branches gives ${combined:.2f} before rounding.",
        "Tesla terminated the talks on December 7. Preserve the old transaction branch for audit only. "
        "The standalone weighted estimate is the relevant historical comparison. No separate published "
        "hurdle was supplied. The earnings cases include a robotics contribution only in broad adoption."
    ], inputs=dict(shares=shares*1000, multiple=mid["multiple"], core=mid["core"]*1000,
                   optional=mid["optional"]*1000, probability=probability, ratio=ratio,
                   merger=merger, combined=combined))
