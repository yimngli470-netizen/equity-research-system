"""Check identifiable claims in free-form research. Never replace an analyst's view."""
from datetime import timedelta
import re

from .audit import iso, numeric

_USD = re.compile(r"^[~≈]?\s*(?:USD\s*)?\$\s*([\d,]+(?:\.\d+)?)(?:\s*/share)?$")
_PCT = re.compile(r"^(\d+(?:\.\d+)?)%$")
_PRICE = re.compile(r"^(?:(?:implied |share |exit |terminal |target |usd |etf |[a-z]{1,5} |dec(?:ember)?[- ]|20\d\d )*price(?: per share)?|target|\$/share|package|combined value per current share|value|total)$", re.I)
_CLAIM = re.compile(
    r"\bprobability[- ]weighted(?:\s+(?:dec(?:ember)?[- ](?:\d+, )?20\d\d|three-year|nominal|"
    r"terminal|exit|result|outcome|target|price|value|is|of|roughly|approximately))*"
    r"[\s:|≈~]*\$\s*(\d+(?:,\d{3})*(?:\.\d+)?)(?!\d|[,.]\d)(?!\s*(?:[-–—]|\bto\b|billion|million|[bmt]\b))", re.I)


def _numbers(cells, pattern):
    matches = [pattern.fullmatch(c) for c in cells]
    if not all(matches):
        return None
    return [float(m[1].replace(",", "")) for m in matches]


def _table(lines):
    rows = [[c.strip() for c in t.strip().strip("|").split("|")] for t in lines]
    if len(rows) < 4 or not all(re.fullmatch(r":?-+:?", x) for x in rows[1]):
        return
    header, data = rows[0], rows[2:]
    if any(len(r) != len(header) for r in rows):
        return
    if any(c.lower() in ("scenario", "case") or "scenario" in c.lower() for c in header[:1]) and not any(
            "bear" in x.lower() for x in header[1:]):
        labels = [x[0] for x in data]
        columns = list(zip(header[1:], zip(*(x[1:] for x in data))))
    elif any("bear" in x.lower() for x in header[1:]) and any("bull" in x.lower() for x in header[1:]):
        labels = header[1:]
        columns = [(row[0], row[1:]) for row in data]
    else:
        return
    weights = None
    prices = []
    for name, cells in columns:
        if re.fullmatch(r"prob\.?|probability|my probability|weight|p|wt", name, re.I):
            weights = _numbers(cells, _PCT)
        if _PRICE.fullmatch(name) and (values := _numbers(cells, _USD)):
            prices.append((name, values))
    if weights is None:
        weights = _numbers([m[1] if (m := re.search(r"\(([\d.]+%)\)", s)) else "" for s in labels], _PCT)
    if weights and not prices:
        yield labels, weights, None
        return
    # Use an explicit all-in row before considering separate per-share components.
    totals = [p for p in prices if p[0].lower() in ("package", "combined value per current share", "total")]
    candidates = totals or prices
    if len(candidates) == 1:
        yield labels, weights, candidates[0][1]


def _scenarios(text):
    lines, parts = [], []
    for line in text.splitlines() + [""]:
        if line.strip().startswith("|"):
            lines.append(line)
        elif lines:
            parts.extend(_table(lines))
            lines = []
    # Only join a split valuation across uniquely matching case headers.
    prose = re.findall(r"(?i)([\d.]+)% to the bear case, ([\d.]+)% to the base case and ([\d.]+)% to the bull case", text)
    for labels, odds, prices in parts:
        if not prices:
            continue
        if odds is None:
            possible = [w for names, w, _ in parts if w and names == labels]
            if len(possible) == 1:
                odds = possible[0]
            elif not possible and len(prose) == 1 and [s.lower() for s in labels] == ["bear", "base", "bull"]:
                odds = list(map(float, prose[0]))
        if odds:
            yield labels, odds, prices
    bullets = re.findall(r"(?im)^\s*[-•] (bear|base|bull)\s+([\d.]+)%:[^\n]*→\s*[~≈]?\$([\d,]+(?:\.\d+)?)[.]?\s*$", text)
    if len(bullets) == 3 and len({t[0].lower() for t in bullets}) == 3:
        yield [t[0] for t in bullets], [float(t[1]) for t in bullets], [float(t[2].replace(",", "")) for t in bullets]


def weighted(audit, markdown):
    text = markdown.translate(str.maketrans({"‑": "-", "‐": "-", "*": "", "\u00a0": " "}))
    tables = list(_scenarios(text))
    claims = [float(v.replace(",", "")) for v in _CLAIM.findall(text)]
    if len(tables) != 1:
        return
    labels, odds, prices = tables[0]
    if abs(sum(odds) - 100) > .1 or any(v < 0 or v > 100 for v in odds):
        audit.add("review", "scenario_sum", f"Parsed scenario percentages total {sum(odds):g}%. Confirm the table is complete.")
        return
    computed = round(sum(p*w for p, w in zip(prices, odds)) / 100, 6)
    audit.measures["scenario_math"] = dict(labels=labels, weights_pct=odds, prices=prices, computed=computed)
    # A headline price can be a different point estimate. Compare only to
    # an explicit weighted-price assertion, with a displayed-precision allowance.
    if not claims:
        return
    # Multiple approximations are common. Do not choose among inconsistent claims.
    tol = max(.01, .005 * computed, 1.0 if all(p.is_integer() for p in prices) else .01)
    if max(claims) - min(claims) > tol:
        audit.add("review", "multiple_means", "Multiple weighted price claims. Check their dates and bases.")
        return
    audit.measures["scenario_math"]["claimed"] = claims
    if min(abs(c - computed) for c in claims) > tol:
        terms = " + ".join(f"{w:g}% × ${p:g}" for w, p in zip(odds, prices))
        audit.add("review", "weighted_claim", f"{terms} gives ${computed:,.2f}. Reported weighted price ≈ ${claims[0]:,.2f}. Check rounding and scope.")


def independent(audit, body, verdict, target_date, issued, facts):
    calculation = body.get("scenario_calculation")
    if calculation:
        if calculation.get("status") == "calculated":
            audit.measures["scenario_calculation"] = calculation
            if calculation["basis"] == "weighted" and calculation.get("reported_usd") is not None:
                audit.compare("weighted_claim", "Submitted versus calculated USD price",
                              calculation["reported_usd"], calculation["weighted_usd"], .01, "review")
        else:
            audit.add("review", "scenario_inputs", "Invalid independent scenario prices or probabilities.")
    targets = body.get("targets") or []
    if not targets:
        audit.add("gap", "no_target", "Analyst withheld a price.")
        return
    price = targets[0].get("usd")
    if not numeric(price) or price < 0 or len(targets) != 1 or not iso(target_date) or targets[0].get("date") != target_date:
        audit.add("review", "target_basis", "Check target amount or requested horizon.")
        return
    text = body.get("report_markdown") or ""
    if not calculation:
        weighted(audit, text)
    quote = body.get("quote_usd")
    at = iso(body.get("quote_date"))
    hurdle = body.get("required_return_pct")
    if not numeric(quote) or quote <= 0 or not at or not numeric(hurdle):
        audit.add("gap", "no_return_basis", "Incomplete structured quote, date or required return. No substitute price used.")
        return
    if at > issued or at >= iso(target_date):
        audit.add("review", "future_quote", "Quote date is after issuance or outside the return period.")
        return
    if issued - at > timedelta(days=7):
        audit.add("review", "stale_quote", f"Reference price dates to {at}.")
    ref = facts.get("prior_daily_close") or {}
    if at == iso(ref.get("date")) and numeric(ref.get("price")):
        audit.compare("same_day_quote", "Analyst versus same-day starting quote", quote, round(ref["price"], 2),
                      max(.02, quote * .005), "review")
    years = (iso(target_date) - at).days / 365.25
    rate = 100 * ((price / quote) ** (1/years) - 1)
    audit.measures.update(price_cagr_pct=round(rate, 3), hurdle_pct=hurdle, quote_usd=quote, quote_date=str(at))
    # Hurdles may include dividends. A lower price CAGR alone is not a contradiction.
    if (verdict in ("Buy", "Strong Buy") and rate < 0 or
            verdict in ("Sell", "Strong Sell") and rate > max(0, hurdle) + 1):
        audit.add("review", "stance", f"Price-only annual growth of {rate:.1f}% warrants an explanation of {verdict}.")
    for stated in re.findall(r"(?i)\b(?:the implied|implies|corresponding|equivalent to|this represents)\s+(?:an? )?([+−-]?\d+(?:\.\d+)?)%\s+(?:annualized|annualised)\s+(?:price )?appreciation\b", text):
        audit.compare("price_cagr", "Annual price appreciation (%)", float(stated.replace("−", "-")),
                      round(rate, 2), .5, "review")
