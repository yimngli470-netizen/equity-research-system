"""Local-only portfolio review. Regenerate from the same run ids without LLM calls."""
import asyncio
from datetime import datetime, timezone
from html import escape
import json
import os
from pathlib import Path
import re
from uuid import UUID, uuid5

from sqlalchemy import select

from app.assessments.performance import performance, positive
from app.database import async_session
from app.models.assessment import AssessmentReport
from app.models.accountability import ResearchEvidence

ROOT = Path(__file__).resolve().parents[2] / "config/research/portfolio-audit"


def review_note(text):
    """Link the reviewer's HTTPS sources. Model output remains escaped plain text."""
    return "<p>" + "".join(
        f'<a href="{escape(x)}" rel="noreferrer">{escape(x)}</a>' if i % 2 else escape(x)
        for i, x in enumerate(re.split(r'(https://[^\s"<>]+)', text))
    ) + "</p>"


def checks(facts, evidence, reports):
    notes = []
    company = facts.get("company") or {}
    financials = facts.get("financials") or []
    latest = next(iter(financials), {})
    if " ETF" in (company.get("name") or "").upper():
        notes.append("This is a pooled investment. Verify fund-specific coverage before applying a company model.")
    elif not financials:
        notes.append("The independent starting packet contained no quarterly statements. Check each analyst’s external sources separately from house data.")
    elif not latest.get("source") or latest.get("revenue") is None:
        notes.append("The most recent financials lack provenance or revenue. Check reporting currency and units before comparing the target to the US quote.")
    elif latest.get("eps") is None:
        notes.append("Latest quarter lacks filed diluted EPS in the structured feed. Never subtract earlier EPS from annual EPS.")
    for disclosure in facts.get("issuer_disclosures", []):
        period = disclosure.get("period_end")
        if period and period > (latest.get("period_end_date") or ""):
            notes.append(f"Release for {period} is ahead of the structured accounts. Review any price based on the previous quarter.")
    judge = evidence.get("judge") or {}
    house = reports.get("house") or {}
    if judge.get("adjusted_eps_review_required"):
        notes.append("The adjusted EPS evidence gate deferred the action. Verify the original table columns before interpreting Hold.")
    if judge.get("scenario_review_issue"):
        notes.append("Scenario weights withheld. " + judge["scenario_review_issue"])
    if house.get("status") == "published" and not house.get("target"):
        notes.extend(house.get("issues") or ["No publishable house price target."])
    valuation = evidence.get("valuation") or {}
    if house.get("target"):
        weights = valuation.get("probabilities") or {}
        cases = valuation.get("scenarios") or {}
        keys = ["bear", "base", "bull"]
        if all(isinstance(weights.get(k), (float,int)) and positive((cases.get(k) or {}).get("blended")) for k in keys):
            recomputed = sum(weights[k]*cases[k]["blended"] for k in keys)
            if abs(recomputed - house["target"]) > .02 or abs(sum(weights[k] for k in keys) - 1) > .00001:
                notes.append("The published target does not reconcile to its own weighted cases.")
            if not cases["bear"]["blended"] <= cases["base"]["blended"] <= cases["bull"]["blended"]:
                notes.append("Scenario prices cross. Compare dilution, cash conversion and exit assumptions.")
        else:
            notes.append("No complete set of weights and cases to reproduce the house target.")
    for author, item in reports.items():
        if item.get("tension"):
            notes.append(f"{author.title()} has a large price move relative to its stance. Check the hurdle rate, quoted price and risk conditions.")
        if item.get("status") == "failed":
            notes.append(f"{author.title()} had an operational failure. {item.get('rationale', '')[:180]}")
    return list(dict.fromkeys(notes))


async def export(batch, symbols):
    path = ROOT / str(batch)
    path.mkdir(parents=True, exist_ok=True)
    notes_path = path / "notes.json"
    notes = json.loads(notes_path.read_text()) if notes_path.exists() else {}
    ids = {str(uuid5(batch,t)): t for t in symbols}
    collected = {t:{} for t in symbols}
    async with async_session() as db:
        scorecard = await performance(db, 3)
        for r in scorecard["rows"]:
            if r["key"] in ids:
                collected[r["ticker"]][r["author"]] = r
        data = await db.execute(select(AssessmentReport.run_id, ResearchEvidence.payload)
                   .join(ResearchEvidence, ResearchEvidence.id == AssessmentReport.evidence_id)
                   .where(AssessmentReport.author == "house", AssessmentReport.run_id.in_(ids),
                          AssessmentReport.status == "published"))
        evidence = {ids[key]:payload for key,payload in data}
        from app.models.assessment import AssessmentRun
        facts = {t:f for t,f in await db.execute(select(AssessmentRun.ticker, ResearchEvidence.payload)
            .join(ResearchEvidence, ResearchEvidence.id == AssessmentRun.evidence_id).where(AssessmentRun.id.in_(ids)))}
    from app.assessments.history import requested_authors
    expected = sum(len(requested_authors(facts.get(t, {}))) for t in symbols)
    completed = sum(sum(r["status"] == "published" for r in reports.values()) for reports in collected.values())
    parts = ["""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Portfolio research audit</title><style>
body{overflow-wrap:anywhere;color:#1c2935;background:#f4f4f1;font:15px/1.55 system-ui;margin:4% auto;padding:0 4%;max-width:1050px}
header,section{background:white;padding:20px 24px;margin:18px 0;border:1px solid #e4e4de;border-radius:10px}
h1,h2,h3{margin:0 0 6px}small{color:#526477}table{width:100%;text-align:left;font-size:14px}
td,th{border-bottom:1px solid #eee;padding:8px}summary{cursor:pointer;color:#185b61}details{margin:10px 0}
pre{white-space:pre-wrap;overflow-wrap:anywhere;font:14px/1.6 system-ui}a{color:#185b61}
nav{display:flex;flex-wrap:wrap;gap:6px;margin:15px 0}
nav a{padding:4px 10px;border-radius:5px;background:#e3efec;font-weight:600}
section:target{box-shadow:inset 4px 0 #185b61}section{scroll-margin-top:12px}
@media(max-width:550px){td,th{padding:4px 2px}table{font-size:12px}section,header{padding:10px}body{padding:4px}ul{padding-left:18px}}
</style><header><h1>Portfolio research audit</h1>""",
             f"<b>{completed} of {expected} published</b> · {datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC}",
             "<p>Every row uses its own dated forecast. An empty target means the analyst withheld a price, the pipeline failed, or a report is still pending. No trade instructions.</p>"]
    parts.append('<nav id="tickers" aria-label="Company reports">' + "".join(
        f'<a href="#{escape(t)}">{escape(t)}</a>' for t in collected
    ) + '</nav>')
    parts.extend(review_note(n) for n in notes.get("overview", []))
    parts.append("</header>")
    for t, reports in collected.items():
        parts.append(f'<section id="{escape(t)}"><h2>{escape(t)}</h2>')
        parts.append("<table><tr><th>Analyst</th><th>Verdict</th><th>Target</th><th>Due</th><th>Price Δ</th></tr>")
        for author in requested_authors(facts.get(t, {})):
            r = reports.get(author, {})
            usd = f"${r['target']:,.2f}" if r.get("target") else "—"
            delta = f"{r['implied']:+.1%}" if r.get("implied") is not None else "—"
            cells = [author.title(), r.get("rating") or r.get("status") or "Queued", usd, r.get("target_day") or "—", delta]
            parts.append("<tr>"+"".join("<td>"+escape(str(v))+"</td>" for v in cells)+"</tr>")
        parts.append("</table>")
        if t in notes:
            parts.extend(review_note(n) for n in notes[t])
        if t in facts:
            ref = facts[t].get("prior_daily_close") or {}
            spot = f"{ref['price']:,.2f} USD" if positive(ref.get("price")) else "unavailable"
            parts.append(f"<small>Initial reference {spot} · {ref.get('date','unavailable')} · Each report may use a later quote.</small>")
            issues = checks(facts[t],evidence.get(t,{}),reports)
            for author, report in reports.items():
                for message in report.get("issues", []):
                    if message not in issues:
                        issues.append(f"{author.title()} · {message}")
            if issues:
                parts.append("<details open><summary>Checks to review</summary><ul>"+"".join(
                     "<li>"+escape(n)+"</li>" for n in issues)+"</ul></details>")
            for author, r in reports.items():
                if r.get("rationale"):
                    parts.append("<details><summary>"+escape(str(r.get("model") or author))+" · "+escape(
                        str(r["issued"]))+"</summary><pre>"+escape(r["rationale"])+"</pre></details>")
        parts.append('<p><a href="#tickers">All companies</a></p></section>')
    parts.append("</html>")
    tmp = path / f"review-{os.getpid()}.tmp"
    tmp.write_text("".join(parts))
    tmp.chmod(0o600)
    tmp.replace(path / "review.html")
    print("Local review", str(batch), completed, "published")


if __name__ == "__main__":
    import sys
    asyncio.run(export(UUID(sys.argv[1]), sys.argv[2:]))
