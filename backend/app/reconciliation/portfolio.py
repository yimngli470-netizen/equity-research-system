"""Read-only review of the newest full run per holding. Writes private HTML and JSON."""
import asyncio
from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.database import async_session
from .audit import VERSION
from .service import AUTHORS, latest

ROOT = Path(__file__).resolve().parents[2] / "config/research/portfolio-audit"
LABELS = {"inputs": "Starting evidence", "house": "House", "opus": "Opus", "astra": "Astra"}
LEVEL = {"block": "Conflict", "review": "Check", "gap": "Evidence gap", "existing": "Prior safeguard"}


def findings(row):
    for source, section in [("inputs", row.get("inputs", {})), *row["reports"].items()]:
        for item in section.get("findings", []):
            yield source, item
    for source in AUTHORS:
        status = row["reports"].get(source, {}).get("status", "missing")
        if status != "published":
            yield source, dict(level="gap", code="coverage", detail="Report " + status)


def summarize(rows):
    all_reports = [s for row in rows for s in row["reports"].values() if s["status"] == "published"]
    counts = {level: sum(any(f["level"] == level for _, f in findings(row)) for row in rows)
              for level in LEVEL}
    m = [s["measures"] for s in all_reports]
    stages = [s["coverage"] for s in m if "coverage" in s]
    return dict(holdings=len(rows), reports=len(all_reports),
                target_coverage={name: sum(i["category"] == name for i in stages)
                                 for name in sorted({i["category"] for i in stages})},
                dcf_only=sum(bool(i.get("dcf_only")) for i in stages),
                challenged_below_quote=sum(i["category"] == "challenged" and i.get("maximum_upside", 0) < 0
                                           for i in stages), holdings_by_level=counts,
                forecast_count=sum("projection_rows" in s for s in m),
                quarter_rows=sum(s.get("projection_rows", 0) for s in m),
                guidance_ranges=sum(len(s.get("guidance", {})) for s in m),
                priced_cases=sum(s.get("priced_cases", 0) for s in m),
                dcf_paths=sum(s.get("dcf_paths", 0) for s in m),
                approved_targets=sum("weighted_target" in s for s in m),
                parsed_tables=sum("scenario_math" in s for s in m),
                comparable_means=sum("claimed" in s.get("scenario_math", {}) for s in m),
                receipts_matched=sum(bool(s.get("receipt_matched")) for s in m),
                return_checks=sum("price_cagr_pct" in s for s in m))


def report_detail(author, r):
    if r.get("status") != "published":
        return ""
    m = r["measures"]
    lines = []
    cov = m.get("coverage") or {}
    if cov.get("case_prices"):
        prices = " / ".join(f"${n:,.2f}" for n in cov["case_prices"])
        lines.append(f"Bear / base / bull · {prices} against ${cov['quote']:,.2f} · highest case {cov['maximum_upside']:+.1%}")
        if cov.get("dcf_only"):
            lines.append("DCF only. " + cov["multiple_limit"].removeprefix("DCF only: "))
    if m.get("driver_end"):
        lines.append(f"Driver history through {m['driver_end']} · forecast {m['forecast_id']}")
    if "quarter_bridge" in m:
        bridge = m["quarter_bridge"]
        lines.append(f"Next-quarter net income / operating income {bridge['factor']:.2%} · "
                     f"later quarters {bridge['normalized_factor']:.2%} · "
                     f"{bridge['basis'].replace('_', ' ')} · initial EPS ${bridge['original_eps']:.3f}")
    if "next_quarter" in m:
        q = m["next_quarter"]
        lines.append(f"Next quarter · ${q['revenue']/1e6:,.1f}M sales · ${q['operating_income']/1e6:,.1f}M operating income · "
                     f"${q['net_income']/1e6:,.1f}M net income / {q['shares']/1e6:,.2f}M shares = ${q['eps']:.3f} EPS")
    for key, g in m.get("guidance", {}).items():
        band = f"${g['low']:,.2f} – ${g['high']:,.2f}" if g["high"] is not None else f"≥ ${g['low']:,.2f}"
        metric = "EPS" if key == "eps" else key.replace("_", " ")
        lines.append(f"Issuer {metric} · {band} ({g['date']})")
    if "priced_cases" in m:
        lines.append(f"{m['priced_cases']} scenario prices · {m.get('dcf_paths',0)} discounted cash-flow paths checked")
    if "weighted_target" in m:
        lines.append(f"Recalculated price ${m['weighted_target']:,.2f} · present fair value ${m['fair_value']:,.2f}")
    if "scenario_math" in m:
        s = m["scenario_math"]
        calc = " + ".join(f"{w:g}% × ${v:g}" for w, v in zip(s["weights_pct"], s["prices"]))
        claims = ", ".join(f"${p:g}" for p in dict.fromkeys(s.get("claimed", []))) or "no single quoted mean"
        lines.append(f"{calc} = ${s['computed']:,.2f} · report mentions {claims}")
    elif author != "house":
        lines.append("No unambiguous weighted scenario table. Arithmetic coverage is partial.")
    if "price_cagr_pct" in m:
        lines.append(f"From ${m['quote_usd']:,.2f} on {m['quote_date']} · {m['price_cagr_pct']:+.2f}% annual price growth · "
                     f"{m['hurdle_pct']:g}% required return")
    if m.get("receipt_matched"):
        lines.append("Published text, rating and numbers match the saved analyst response.")
    heading = LABELS[author] + (f" · {r['model']}" if r.get("model") and r["model"] != LABELS[author] else "")
    return f"<h4>{escape(heading)}</h4>" + "".join(
        f"<p>{escape(t)}</p>" for t in lines)


def card(row):
    issues = sorted(findings(row), key=lambda f: list(LEVEL).index(f[1]["level"]))
    levels = {f["level"] for _, f in issues}
    tag = next((k for k in LEVEL if k in levels), "")
    symbol = escape(row["ticker"])
    parts = [f'<article id="{symbol}" data-flags="{" ".join(sorted(levels))}">',
             f'<header><h2>{symbol}</h2><span class="{tag}">{LEVEL.get(tag, "No flag")}</span>'
             f'<small>{escape(row.get("as_of","Missing run"))}</small></header><div class="opinions">']
    for source in AUTHORS:
        r = row["reports"].get(source, {})
        target = (r.get("targets") or [None])[0]
        price = f"${target['usd']:,.2f} · {escape(str(target['date']))}" if target else "No target"
        verdict = r.get("verdict") or r.get("status", "Missing")
        if source == "house" and any(k == "house" and (f["code"] == "adjusted_eps" or f["level"] == "block")
                                     for k, f in issues):
            verdict = "Needs review"
        parts.append(f'<div><small>{LABELS[source]}</small><b>{escape(verdict.title())}</b>{price}</div>')
    parts.append("</div>")
    house = row["reports"].get("house", {})
    checks = house.get("measures", {})
    coverage = checks.get("coverage") or {}
    if coverage.get("category") not in (None, "approved"):
        parts.append(f'<p><strong>Target coverage</strong> · {escape(coverage["reason"])}</p>')
    if house.get("verdict") in ("BUY", "STRONG_BUY") and not house.get("targets"):
        parts.append("<p><strong>Policy preview</strong> · Needs review. The published Buy is preserved above.</p>")
    simulated = checks.get("policy_preview")
    if simulated and simulated["bridge"]["eps"] != simulated["issued_eps"]:
        parts.append(f'<p><strong>Policy preview</strong> · Next-quarter EPS ${simulated["issued_eps"]:.3f} → '
                     f'${simulated["bridge"]["eps"]:.3f}. Next 12 months ${simulated["issued_ntm"]:.3f} → '
                     f'${simulated["preview_ntm"]:.3f}. The other 11 projected quarters are unchanged.</p>')
    for source, f in issues:
        parts.append(f'<p class="item"><span class="{f["level"]}">{LEVEL[f["level"]]}</span>'
                     f'<strong>{LABELS[source]}</strong> {escape(f["detail"])}</p>')
    parts.append("<details><summary>Calculations and run ID</summary>")
    parts.extend(report_detail(a,r) for a,r in row["reports"].items())
    parts.append(f'<p><code>{escape(row.get("run_id",""))}</code></p></details></article>')
    return "".join(parts)


def render(snapshot):
    stats = snapshot["summary"]
    levels = stats["holdings_by_level"]
    stamp = datetime.fromisoformat(snapshot["generated_at"]).astimezone(ZoneInfo("America/Los_Angeles"))
    html = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Financial reconciliation · Portfolio</title>
<style>
*{box-sizing:border-box}body{font:15px/1.5 system-ui;color:#183544;background:#f2f5f6;margin:0 auto;padding:30px 18px;max-width:1030px}
h1,h2,h4,p{margin:5px 0}h1{font-size:clamp(28px,5vw,40px);letter-spacing:-.04em;line-height:1.2}
section,article{padding:22px;background:white;border:1px solid #dae3e7;margin:16px 0;border-radius:12px;overflow-wrap:anywhere}
section{background:#143746;color:white}section small{color:#a8e0d5}small{color:#537181;display:block}
header,nav,.totals,.opinions{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header small{margin-left:auto}.totals div,.opinions div{flex:1;min-width:125px}b{display:block;font-size:17px}
.totals{margin:20px 0}.totals b{font-size:27px}.opinions{margin:8px 0 15px;padding:12px;background:#f3f7f8;border-radius:7px}
.item{padding:5px 0}.item strong{margin:0 6px 0 0}span{display:inline-block;font-size:12px;font-weight:650;background:#e3f1ef;color:#176650;border-radius:5px;padding:3px 7px;margin-right:8px}
.review{color:#823E03;background:#fff0da}.block{color:#972F22;background:#fee4df}.gap{color:#385773;background:#e6effa}.existing{color:#565765;background:#eff0f1}
button,summary{font:inherit;font-weight:600;color:#12695f;cursor:pointer}
button{background:white;border:1px solid #c9d6db;padding:6px 12px;border-radius:20px}
button[aria-pressed=true]{color:white;background:#176650}details{border-top:1px solid #e7eded;margin-top:12px;padding-top:10px}h4{margin-top:12px}
@media(max-width:540px){section,article{padding:14px}body{padding:10px}.opinions{font-size:13px}.opinions div{min-width:118px}header small{margin-left:0}nav{gap:5px}}
@media print{nav{display:none}article{break-inside:avoid}}
</style><main><section>"""
    html += f"<small>PERSONAL RESEARCH · {stamp:%b %d, %Y · %H:%M %Z}</small><h1>Financial reconciliation</h1>"
    html += '<div class="totals">' + "".join(f"<div><b>{n}</b>{label}</div>" for n,label in (
        (stats["holdings"],"Holdings"),(stats["reports"],"Published reports"),(levels["block"],"Hard conflicts"),
        (levels["review"],"Holdings to check"),(stats["approved_targets"],"House targets checked"))) + "</div>"
    html += ("<p>Latest run per holding. A check calls for an explanation. Evidence gaps limit what can be verified. "
             "Prior safeguards were already active when the report was issued. Counts can overlap.</p></section>")
    html += (f'<p>Replayed {stats["quarter_rows"]} projected quarters, {stats["guidance_ranges"]} guidance ranges and '
             f'{stats["dcf_paths"]} discounted cash-flow paths. Matched {stats["receipts_matched"]} independent reports '
             f'to the original responses. Checked {stats["comparable_means"]} explicit independent '
             f'weighted means and {stats["return_checks"]} price returns. Annual price growth excludes dividends. '
             'A return hurdle can include them. Target dates differ by analyst.</p>')
    counts = stats["target_coverage"]
    if counts:
        gaps = sum(v for k, v in counts.items() if k not in ("approved", "challenged"))
        html += (f'<p><b>House valuation coverage</b>{counts.get("approved", 0)} approved · '
                 f'{counts.get("challenged", 0)} challenged by the judge · {gaps} otherwise unavailable. '
                 f'{stats["dcf_only"]} used only DCF. In {stats["challenged_below_quote"]} challenged sets '
                 'every scenario was below the original quote.</p>')
    html += ('<p>Policy previews apply the new checks to saved inputs. They preserve the original ratings '
             'and targets. No forecast performance is inferred.</p><nav>')
    html += '<button data-filter="" aria-pressed="true">All holdings</button>' + "".join(
        f'<button data-filter="{k}" aria-pressed="false">{name} · {levels[k]}</button>' for k,name in LEVEL.items()) + "</nav>"
    rows = snapshot["rows"]
    html += "".join(card(row) for row in sorted(rows, key=lambda row:
        min([list(LEVEL).index(f["level"]) for _, f in findings(row)] or [9])))
    return html + """</main><script>
document.querySelectorAll("button").forEach(b=>b.onclick=()=>{
 document.querySelectorAll("button").forEach(c=>c.setAttribute("aria-pressed",c===b))
 document.querySelectorAll("article").forEach(a=>a.hidden=!!b.dataset.filter&&!a.dataset.flags.split(" ").includes(b.dataset.filter))
})
</script></html>"""


async def snapshot():
    async with async_session.begin() as db:
        await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        rows = await latest(db)
    return dict(version=VERSION, generated_at=datetime.now(timezone.utc).isoformat(),
                summary=summarize(rows), rows=rows)


if __name__ == "__main__":
    result = asyncio.run(snapshot())
    directory = ROOT / datetime.now(timezone.utc).strftime("reconciliation-%Y%m%dT%H%M%S%fZ")
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    (directory / "audit.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    (directory / "report.html").write_text(render(result))
    print(directory)
    print(json.dumps(result["summary"], indent=2))
