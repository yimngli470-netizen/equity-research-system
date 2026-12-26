"""Forecast assumptions (roadmap 4.2) — the ONE new LLM call per ticker per quarter.

The LLM's job is exactly the judgment slice: read guidance LANGUAGE, weigh it against the
through-cycle anchors in the driver history, and emit assumption PATHS — every material assumption
tagged with its basis (guidance | trend | judgment). All numbers are FRACTIONS; code clamps and
compiles them (`model.py`). Smart-cached by input fingerprint, so it re-fires roughly once per
quarter (new filing/transcript/estimates), not per pipeline run.
"""

import asyncio
import json
import logging
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.llm import make_llm_client
from app.forecast.drivers import DriverHistory, format_drivers_for_llm
from app.models.estimate import AnalystEstimate
from app.models.stock import Stock
from app.forecast.issuer_guidance import guidance_sources, guidance_packet, check_guidance, later_filings

logger = logging.getLogger(__name__)


def system_prompt(ticker):
    """Keep the forecast contract consistent with the issuer's actual calculation."""
    from app.valuation_model.routes import route_for
    from app.valuation_model.software_market import applies
    route = route_for(ticker)
    required = applies(ticker, route) or (ticker == "ETN" and (route or {}).get("profile") == "reinvestment")
    gross = ("Report a full gross_margin_path in every case for the gross profit valuation."
             if required else "You MAY also emit gross_margin_path as optional context, but it is\n  not used to compute operating income.")
    margins = ("REQUIRED consolidated GAAP gross margins, one per quarter" if required
               else "OPTIONAL context; omit if not filed")
    terms = ("""{
        "maturity_year": integer 5 through 12,
        "basis": "explain cash conversion, reinvestment and growth duration",
        "operating_cash_margin": [3 annual fractions of revenue],
        "capex_margin": [3 annual cash purchase fractions of revenue]
      } REQUIRED for base, bear and bull""" if required else
             "OPTIONAL object only when the House methodology section requests it, using its exact fields")
    return """You are a senior equity analyst building the ASSUMPTIONS for a driver-based
quarterly forecast model. Code will compile your assumptions into an EPS path — you set the inputs,
you do NOT compute EPS yourself.

You will receive: the company's driver history with THROUGH-CYCLE MEDIANS (your reversion anchor),
its business-model archetype, management guidance excerpts, and street consensus.

RULES:
- ALL numbers are FRACTIONS, not percents (operating margin 0.14, NOT 14; revenue YoY +0.12, NOT 12).
- Emit 12-quarter paths for revenue YoY growth and OPERATING MARGIN per scenario.
  If any growth is above 300% or below -90%, also give revenue_usd_path for the
  same twelve quarters in nominal dollars. Reconcile q1 to the latest dated issuer
  guidance and explain any divergence. Management guidance is a forecast.
  revenue_yoy_path[i] is growth vs the same quarter one year earlier (seasonality is handled by
  the compiler — do not re-seasonalize).
- OPERATING MARGIN is the primary profitability driver: code computes operating income =
  revenue × operating_margin (it does NOT decompose gross margin minus opex). Anchor operating_margin
  to the company's RECENT ACTUAL operating margin in the driver table, then project operating leverage
  (margin expansion as it scales, or compression in the bear) per guidance/trend. Do NOT let it drift
  far from recent actuals without an explicit driver — a name running a 14% operating margin does not
  collapse to 5% in the base case. (""" + gross + """)
- QUARTER 1 IS USUALLY ALREADY GUIDED (it is the in-progress or just-ended, not-yet-reported
  quarter). Anchor q1 revenue AND operating margin tightly to management guidance and the most recent
  actual in ALL scenarios — guidance for an ending quarter is rarely off by more than a few percent.
  Your cycle/fade view belongs in quarters 2-12, NOT in q1. A thesis about the future must not rewrite
  a quarter that has effectively already happened.
- ARCHETYPE CONDITIONING:
  * cyclical-commodity / deep-value-turnaround: margins MUST trend toward the through-cycle median
    over the horizon unless specific guidance says otherwise — peak margins are not a plateau.
    State which it is.
  * secular-grower / platform: explicitly justify growth DURATION and the fade using demand,
    competition, product mix, reinvestment and current scale. Do not force a fast grower to mature
    within three years just because it shares an archetype with a slower company. Market cap alone
    is not growth runway. Revenue growth, operating leverage and dilution must tell one consistent story.
  * mature-compounder / financial: stability is the prior; deviations need explicit drivers.
- Scenarios must be genuinely distinct and ordered: bear ≤ base ≤ bull on revenue growth and
  margins, quarter by quarter. Bear = things going wrong plausibly, not Armageddon.
- Use the most recent issuer guidance for EACH metric and fiscal period, including changes,
  reaffirmations or withdrawals in interim disclosures. Check subsequent issuer filings before
  relying on an announcement's status, share count or effective date. Omit unrelated developments. Identify superseded ranges and reconcile
  overlapping sources by topic and date. Do not treat an earlier range in a comparison as current.
  For each numbered outlook source select the supplied passage IDs for the operative guidance, including revenue,
  expenses, capex and margins where given; label inapplicable information. Bridge annual guidance
  to the remaining quarters using YTD actuals when possible, separate discrete items, capex and
  depreciation, and quantify material differences between your base case and the issuer range.
  Do not supplement missing guidance from memory or present consensus as management guidance.
- EVERY material assumption needs a basis: "guidance" (management said it — quote/paraphrase),
  "trend" (visible in the driver history), or "judgment" (your call — defend it). If guidance and
  the through-cycle anchor disagree, say which you weighted and why.
- net_factor = normalized net income / operating income for quarters 2–12.
  Separately estimate next_quarter_net_factor for quarter 1 from GAAP taxes, interest,
  one-time items and diluted shares. Explain the bridge in next_quarter_basis. Use null
  when no distinct estimate is defensible. Compare the resulting GAAP EPS with issuer guidance.
  In base, document each intentional difference outside next-quarter guidance in guidance_departures,
  keyed only by eps, revenue or operating_income. Give the exact outlook source and passage IDs
  and the economic reason. Use {} for none. An unexplained out-of-range GAAP EPS forecast
  will use the issuer midpoint where supported. No adjusted EPS substitution.
- share_change_qoq: per-quarter fractional change in diluted shares (buybacks negative, dilution
  positive) — read the share-count trend in the driver table.

Respond with valid JSON only, this exact schema:
{
  "ticker": "string",
  "scenarios": {
    "base": {
      "revenue_yoy_path": [12 fractions],
      "operating_margin_path": [12 fractions],
      "gross_margin_path": [12 fractions]  (""" + margins + """),
      "net_factor": fraction,
      "next_quarter_net_factor": fraction or null,
      "next_quarter_basis": "basis for this quarter alone",
      "guidance_departures": {"eps": {"source_id": "G1", "passage_id": "P1", "reason": "explain the divergence if any"}},
      "valuation_inputs": """ + terms + """,
      "share_change_qoq": fraction,
      "rationale": "string — the 2-3 sentence story of this path"
    },
    "bull": { same shape },
    "bear": { same shape }
  },
  "guidance_review": [{"source_id": "G1", "passage_ids": ["P1", "P2"], "application": "period, current or superseded guidance and effect on assumptions"}],
  "assumption_bases": [
    {"assumption": "string", "basis": "guidance | trend | judgment", "note": "string — the cite or defense"}
  ],
  "key_swing_factors": ["string — what moves the answer most"]
}"""


async def build_assumptions_context(db: AsyncSession, ticker: str, drivers: DriverHistory, *, sources=None) -> str:
    """Driver table + archetype + guidance + consensus — everything the assumptions call reads."""
    from app.measurement.adjusted_eps import latest_issuer_eps
    eps = await latest_issuer_eps(db, ticker)
    sections = [format_drivers_for_llm(drivers), eps.context()]
    from app.valuation_model.routes import forecast_directions, route_for
    from app.valuation_model.market import pricing_route
    route = route_for(ticker)
    if route:
        sections.append(forecast_directions(ticker, route, drivers.latest.end, date.today()))
    if route and (route["profile"] == "reinvestment" or pricing_route(ticker, route).get("explicit_cash")):
        from app.models.financial import Financial
        rows = (await db.scalars(select(Financial).where(Financial.ticker == ticker)
                                .order_by(Financial.period_end_date.desc()).limit(8))).all()
        sections.append("Reported quarters (end, revenue, operating cash, free cash after capex)\n" +
                        json.dumps([[str(r.period_end_date), r.revenue, r.operating_cash_flow,
                                     r.free_cash_flow] for r in rows]))

    stock = await db.get(Stock, ticker)
    if stock and stock.archetype:
        sections.append(f"--- ARCHETYPE ---\n{stock.archetype}"
                        + (f" — {stock.archetype_rationale}" if stock.archetype_rationale else ""))

    if sources is None:
        sources = await guidance_sources(db, ticker)
    sections.append("--- NUMBERED PRIMARY OUTLOOKS (newest first; use only these source and passage IDs in guidance_review; use [] if none) ---\n" +
                    (json.dumps(guidance_packet(sources), ensure_ascii=False) if sources else
                     "No current issuer outlook located. Identify unguided assumptions as estimates."))

    updates = await later_filings(db, ticker, sources)
    if updates:
        sections.append("--- SUBSEQUENT ISSUER FILINGS (context only, never add uncited rows to guidance_review) ---\n"
                        + json.dumps(updates, ensure_ascii=False))

    est = (
        await db.execute(
            select(AnalystEstimate)
            .where(AnalystEstimate.ticker == ticker,
                   AnalystEstimate.period_end_date >= date.today(),
                   AnalystEstimate.period_type != "legacy")
            .order_by(AnalystEstimate.period_end_date.asc())
            .limit(4)
        )
    ).scalars().all()
    if est:
        lines = ["--- STREET CONSENSUS (low-weight reference; do not anchor blindly) ---"]
        for e in est:
            lines.append(
                f"  {e.period_type} ending {e.period_end_date} ({e.date_precision}; {e.accounting_basis}): EPS {e.eps_consensus if e.eps_consensus is not None else 'n/a'}, "
                f"revenue {f'${e.revenue_consensus/1e9:.2f}B' if e.revenue_consensus else 'n/a'} "
                f"({e.number_of_analysts or '?'} analysts, {e.revisions_30d if e.revisions_30d is not None else '?'} revisions/30d)"
            )
        lines.append("Do not compare quarterly EPS to annual EPS, or GAAP EPS to provider-unspecified adjusted EPS. Fiscal years are not rolling NTM periods.")
        sections.append("\n".join(lines))

    return "\n\n".join(sections)


def _call_llm(system: str, user: str) -> dict:
    client = make_llm_client()
    resp = client.messages.create(model=settings.opus_model, max_tokens=8192, system=system,
                                  messages=[{"role": "user", "content": user}])
    content = resp.content[0].text
    if "```json" in content:
        content = content.split("```json")[1].split("```")[0]
    elif "```" in content:
        content = content.split("```")[1].split("```")[0]
    return json.loads(content.strip())


def resolve_citations(review, packet):
    """Separate extra uncited commentary without letting it satisfy a source requirement."""
    if not isinstance(review, list):
        return check_guidance(review, packet), []
    cited, notes = [], []
    for row in review:
        if (isinstance(row, dict) and isinstance(row.get("source_id"), str)
                and row["source_id"] in packet and row.get("passage_ids") == []
                and isinstance(row.get("application"), str) and row["application"].strip()):
            notes.append(row["application"])
        else:
            cited.append(row)
    # Reject unknown IDs, bogus passages, or any source with no genuine cited entry.
    return check_guidance(cited, packet), notes


async def generate_assumptions(db: AsyncSession, ticker: str, drivers: DriverHistory) -> dict:
    """One Opus call → the raw assumptions payload (clamping happens in model.ScenarioPath)."""
    sources = await guidance_sources(db, ticker)
    context = await build_assumptions_context(db, ticker, drivers, sources=sources)
    user = (f"Today's date is {date.today().isoformat()}.\n\n"
            f"Build the 12-quarter forecast assumptions for {ticker}.\n\n{context}\n\n"
            f"Respond with JSON only.")
    out = await asyncio.to_thread(_call_llm, system_prompt(ticker), user)
    packet = guidance_packet(sources)
    verified, context_notes = resolve_citations(out.get("guidance_review"), packet)
    out["guidance_review"] = verified
    out["uncited_context"] = context_notes
    # The controller reads all supplied issuer passages, independent of analyst selection.
    from app.forecast.near_term import bands
    out["quarter_guidance"] = bands(drivers.latest.period,
        [dict(v, source_id=k) for k, v in packet.items()], date.today())
    logger.info("[forecast] %s: assumptions generated (%d bases cited)",
                ticker, len(out.get("assumption_bases") or []))
    return out
