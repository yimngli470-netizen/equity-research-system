"""Prospective operating diagnostics. Separate original periodic filings from amendments.

Re-read the same companyfacts response that fed normal ingestion. The ordinary
Financial table deliberately prefers restated values and cannot be used here.
Only USD GAAP facts with matching filing and fiscal spans are comparable.
"""
from collections import defaultdict
from datetime import timedelta
from statistics import fmean

from sqlalchemy import select

from app.accountability.contracts import digest
from app.accountability.store import lock, save_evidence, utcnow
from app.assessments.decision_grades import publication_day
from app.assessments.decision_history import DECISION, NY
from app.ingestion.edgar import CONCEPT_TAGS
from app.models.accountability import ResearchEvidence as Evidence
from app.reconciliation.audit import iso, numeric

ACTUAL = "decision-first-filing-v1"
METRICS = ("revenue", "operating_margin", "operating_income", "net_income", "operating_cash_flow", "capex")


def filing_rows(facts, today):
    """Keep current-period facts. A prior-year comparative cannot masquerade as a release."""
    grouped = defaultdict(dict)
    gaap = facts.get("us-gaap", {})
    for metric in (*METRICS, "net_revenue"):
        for tag in CONCEPT_TAGS.get(metric, ()):
            for item in gaap.get(tag, {}).get("units", {}).get("USD", []):
                form, accn = item.get("form"), item.get("accn")
                if form not in ("10-Q","10-K","10-Q/A","10-K/A") or not accn:
                    continue
                start, end, filed = (iso(item.get(field)) for field in ("start", "end", "filed"))
                if not (start and end and filed and start < end <= filed <= today
                        and (filed-end).days <= 150 and numeric(item.get("val"))):
                    continue
                period = item.get("fp")
                n = {"Q1": 1, "Q2": 2, "Q3": 3, "FY": 4}.get(period)
                if not n or ("10-K" in form) != (n == 4):
                    continue
                span = (end-start).days
                if not (80 <= span <= 101 or n*84-5 <= span <= n*98+5):
                    continue
                key = (end, filed, accn, form, n, item.get("fy"))
                grouped[key].setdefault(metric, []).append(dict(
                    tag=tag, start=str(start), value=item["val"]))
    records = []
    for (end, filed, accn, form, n, fy), measures in sorted(grouped.items(), key=lambda pair: pair[0][:3]):
        records.append(dict(end=str(end), filed=str(filed), accession=accn, form=form, n=n, fy=fy,
                            facts=measures))
    return records


def _value(filing, metric, first):
    """Use a direct quarter or the same tag in two consecutive fiscal YTD statements."""
    rows = filing["facts"].get(metric, [])
    if not rows:
        return None
    end, n = iso(filing["end"]), filing["n"]
    prior = [r for r in first if r["n"] == n-1 and r["fy"] == filing["fy"]
             and 80 <= (end-iso(r["end"])).days <= 101 and r["filed"] < filing["filed"]]
    values = set()
    for r in rows:
        if 80 <= (end-iso(r["start"])).days <= 101:
            values.add(r["value"])
        elif n > 1 and len(prior) == 1 and filing["fy"]:
            for old in prior[0]["facts"].get(metric, []):
                if old["tag"] == r["tag"] and old["start"] == r["start"]:
                    values.add(r["value"] - old["value"])
    return values.pop() if len(values) == 1 else None


def first_actual(rows, end):
    chosen = {}
    for r in rows:
        if not r["form"].endswith("/A"):
            chosen.setdefault(r["end"], r)
    filing = chosen.get(end)
    if not filing:
        return None
    first = list(chosen.values())
    actual = {k: _value(filing, k, first) for k in METRICS}
    if "net_revenue" in filing["facts"]:
        actual["revenue"] = _value(filing, "net_revenue", first)
    if (actual["revenue"] or 0) > 0 and numeric(actual["operating_income"]):
        actual["operating_margin"] = actual["operating_income"] / actual["revenue"]
    return dict(filed=filing["filed"], end=end, accession=filing["accession"],
                values={k: v for k, v in actual.items() if numeric(v)},
                sources=[r for r in first if r is filing or (r["n"] == filing["n"]-1
                         and r["fy"] == filing["fy"] and r["filed"] < filing["filed"])])


async def capture_actuals(db, ticker, facts, source):
    """Restrict capture to registered next-quarter tests, with no new data fetch."""
    now = utcnow()
    today = now.astimezone(NY).date()
    p = Evidence.payload
    expected = {iso(v) for v in await db.scalars(select(p["forecast"]["next_end"].astext).where(
        p["kind"].astext == DECISION, p["ticker"].astext == ticker,
        p["author"].astext == "house", p["late"].astext == "false")) if iso(v)}
    if not expected or today < min(expected)-timedelta(days=10):
        return
    available = filing_rows(facts, today)
    eligible = {r["end"] for r in available if any(abs((iso(r["end"])-e).days) <= 10 for e in expected)}
    if not eligible:
        return
    await lock(db, f"{ACTUAL}:{ticker}")
    existing = defaultdict(list)
    for rec in await db.scalars(select(Evidence).where(p["kind"].astext == ACTUAL,
            p["ticker"].astext == ticker).order_by(p["sequence"].as_integer().asc())):
        existing[rec.payload["end"]].append(rec)
    for end in eligible:
        actual = first_actual(available, end)
        if not actual:
            continue
        data = dict(first=actual, later=[r for r in available
                         if r["end"] == end and r["accession"] != actual["accession"]])
        fingerprint = digest(data)
        previous = existing[end]
        if previous and previous[-1].payload["fingerprint"] == fingerprint:
            continue
        await save_evidence(db, dict(kind=ACTUAL, ticker=ticker, source=source, end=end,
            captured=now.isoformat(), previous=previous[-1].id if previous else None,
            sequence=len(previous)+1, fingerprint=fingerprint, **data))


def component_result(record, filings, today):
    projected = record["forecast"]
    end = iso(projected["next_end"])
    day = publication_day(record)
    candidates = [v for v in filings if abs((iso(v["end"])-end).days) <= 10]
    if not candidates:
        return dict(state="Missing original filing" if (today-end).days > 100 else "Awaiting filing")
    original = [v for v in candidates if v["sequence"] == 1]
    if len(original) != 1:
        return dict(state="Ambiguous period")
    first = original[0]["first"]
    if day >= iso(first["end"]) or day >= iso(first["filed"]):
        return dict(state="Period already ended")
    errors = {}
    for key, estimate in projected["base"].items():
        actual = first["values"].get(key)
        if numeric(estimate) and numeric(actual):
            errors[key] = dict(estimate=estimate, actual=actual, error=estimate-actual,
                               absolute_pct=abs((estimate-actual)/actual) if actual else None)
    return dict(state="Comparable" if errors else "No comparable fields", errors=errors,
                filed=first["filed"], end=first["end"], accession=first["accession"],
                revision=len(candidates)>1 or bool(original[0]["later"]))


async def component_summary(db, rows, today):
    selected = [r for r in rows if (r.get("decision") or {}).get("forecast")
                and r["decision"]["revision"] in ("first", "changed")]
    if not selected:
        return None
    filings = defaultdict(list)
    p = Evidence.payload
    for v in await db.scalars(select(p).where(p["kind"].astext == ACTUAL,
            p["ticker"].astext.in_({r["ticker"] for r in selected}))):
        filings[v["ticker"]].append(v)
    # A single next quarter may have many forecasts. Use the first registered
    # projection per issuer and period even if a later one would score better.
    tests, seen = [], set()
    for row in sorted(selected, key=lambda r: r["decision"]["registered"]):
        record = row["decision"]
        result = component_result(record, filings[row["ticker"]], today)
        row["components"] = result
        end = iso(record["forecast"]["next_end"])
        if any(name == row["ticker"] and abs((period-end).days) <= 20 for name, period in seen):
            continue
        seen.add((row["ticker"], end))
        result["primary"] = True
        tests.append(result)
    metrics = {}
    for field in METRICS:
        key = "error" if field == "operating_margin" else "absolute_pct"
        values = [abs(r["errors"][field][key]) for r in tests if field in r.get("errors", {})
                  and r["errors"][field][key] is not None]
        metrics[field] = dict(n=len(values), mae=fmean(values) if values else None)
    return dict(n=len(tests), graded=sum(bool(t.get("errors")) for t in tests),
                pending=sum(t["state"] == "Awaiting filing" for t in tests), metrics=metrics)
