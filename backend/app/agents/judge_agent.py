"""Judge Agent — reconciles the bull and bear cases into a leaning (roadmap 2.1).

The judge MUST engage every bear point (it cannot dismiss the bear because momentum or the quant
screen is positive). This is the structural fix for P2: skepticism is forced into the verdict rather
than averaged away.
"""

import json
import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.fingerprints import ISSUER_POLICY
from app.measurement.adjusted_eps import latest_issuer_eps, supported_rule
from app.measurement.eps_review import POLICY_VERSION, assess, evidence_marker, judge_context

from app.agents.base import BaseAgent
from app.agents.synthesis import historical_margins, build_judge_context, numeric_disagreements

logger = logging.getLogger(__name__)


class JudgeAgent(BaseAgent):
    agent_type = "judge"
    max_age_days = 1
    tier = "opus"

    async def build_context(self, db: AsyncSession, ticker: str) -> str:
        prepared = getattr(self, "_prepared_packet", None)
        packet = prepared[2] if prepared and prepared[:2] == (db, ticker) else await self._scenario_packet(db, ticker)
        self._prepared_packet = None
        self._review_input = packet
        # Pin exactly the issuer rows shown on this call, even if ingestion runs
        # while the judge is thinking.
        self._eps_input = await latest_issuer_eps(db, ticker)
        context = await build_judge_context(db, ticker)
        context += "\n\n" + judge_context(self._eps_input)
        if packet.get("specialist_id"):
            context += """
SPECIALIST REVIEW. These cases replace the industrial forecast. Evaluate the year-one prices,
not a current intrinsic value. Copy cases.target and cases.implied_forward_pe exactly. The P/E
uses the disclosed forward EPS proxy, not reported diluted EPS. Challenge the economics before
weighting. Check the credit loss, capital floor and transition to mature ROE for a bank. For a
foreign listing, check normalized margins, growth duration, reinvestment, terminal value, share
conversion and FX. The alternate prices are sensitivities, never additional weighted cases.
If the evidence cannot support the range, identify the specific issue and withhold weights.
"""
        if ticker in ("MSFT", "NOW") and packet.get("market_model"):
            from datetime import date
            from app.valuation_model.software_cash import guidance
            model = packet["market_model"]
            context += f"""
For {ticker}, review each 12-month {model['primary_label']} price and {model['check_label']} cross-check.
Return the exact cases.target and cases.implied_forward_pe (GAAP) in scenario_review. Both prices
depend on today's price and the same House projections. Keep the market outlook distinct from
cash value. The base holds multiples constant. Bear and bull use stress ratios, not probabilities.
Assess plausible weights only after reviewing the actual prices, margins, cash and implied P/Es.
Challenge unsupported assumptions. Judge ownership and entry separately using the reinvestment DCF
and reverse hurdle. Consider dilution, lease obligations and temporary liquidity needs. Never count
the two methods as independent confirmation or attribute House projections to management.
State top-level leaning. Keep explanations concise. Use strictly valid JSON.
"""
            context += guidance(ticker, model["period"], date.today())
        elif ticker == "NVDA" and packet.get("market_model"):
            from datetime import date
            from app.valuation_model.nvidia import guidance
            context += """
For NVIDIA review each 12-month forward operating P/E market target. Echo each exact
cases.target and cases.implied_forward_pe (GAAP) in scenario_review. The applied operating
multiple uses a different denominator. Only the operating P/E prices set the market target.
Explain compression, persistence or recovery based on demand, pricing, margins and growth
duration, including what happens if the multiple stays constant. Compare the forward EV/gross
profit check. Both use the same forecast and spot price. Never count them as independent
confirmation. Stress quartiles are judgmental assumptions, not scenario probabilities.
Separately assess ownership and entry with the equity DCF, reverse DCF, funded shares,
cash conversion, commitments and customer financing. Challenge implausible outcomes.
Describe both rolling operating EPS windows as House estimates. Attribute only explicitly
guided metrics and periods to management. Sales or gross margin guidance does not establish EPS.
State top-level leaning. Keep answers concise and JSON valid. Avoid embedded double quotes.
"""
            context += guidance((packet.get("cases", {}).get("base", {}).get("dcf_conversion_window") or {}).get("end"),
                                date.today())
        elif ticker in ("ETN", "AMAT") and packet.get("market_model"):
            context += """
Review the three actual 12-month prices, cross-checks, implied P/Es and funding before assigning
weights. Historical multiples describe past pricing, never probabilities. Quantify reliance on
multiple expansion or compression. Evaluate the ownership and entry question separately with
after-capex cash and DCF. Explain what operating evidence would change your assessment.
"""
            if ticker == "ETN":
                context += """
Check price to operating cash flow against EV to gross profit after net debt. Challenge whether
cash conversion can support historical multiples given acquisition costs, leverage and backlog.
Assess the Mobility split sensitivity as a stress. No assumed proceeds or share retirement.
Distinguish the guided seasonal Q4 midpoint from future assumptions and examine after-capex cash.
For etn-cycle-2, explicitly compare keeping the current cash multiple, the post-disposal median
and the eight-observation median. The decade downside includes an earlier business mix and
is a stress. Inspect the discrepancy with the gross-profit price and leverage. Challenge scenarios
whose implied pricing is unsupported. There is no requirement to assign weights.
"""
            else:
                context += """
Check price to sales against EV to operating income after net debt. Evaluate the persistence of
the equipment cycle, customer collection times, normalized margin, working capital and expansion
capex. The cash plan assumes no automatic reversal of the receivables build. Challenge high
sales or profit assumptions even when the historical multiples agree.
"""
        elif ticker == "GOOGL" and packet.get("market_model"):
            market = packet["market_model"]
            spending = {name: round(case["fy2027_capex"]/1000, 2) for name, case in market["cases"].items()}
            context += f"""
The actual FY2027 capex totals in USD billions by scenario are {spending}.
The base multiple uses {len(market['anchors'])} filing closes. The {market['cash']['observations']}
overlapping stress observations have a different purpose. Check calendar years separately from rolling years.
Review the 12-month operating cash flow prices, their implied forward P/Es and the EV/EBITDA
cross-check before assigning any weights. Treat both as conditional market prices. Both can
overstate value when capital intensity rises. Check Search and Cloud margins, cash conversion,
depreciation, dilution, the pricing stress and the effect of excluding investment gains.
Historical stress percentiles are not probabilities. Challenge the cases if unsupported.
Use after_depreciation as a separate EV/EBIT stress and after_capex as first-year cash
before repurchases. Do not average them with the market target. Do not assign probabilities
based on the reference quote. The funding test excludes later note proceeds. Where
needs_corporate_bonds is true, the tighter cash and government bond test fails and new entry
is deferred. Evaluate the actual economics and distinguish scenario risk from missing inputs.
If external_equity is true, prices depend on an UNCOMMITTED common equity stress. Each
case's new_capital and new_shares are totals over 12 forecast quarters in millions.
Hypothetical shares at 70% of the reference close net of costs cover the residual quarterly
shortfalls. They dilute earnings and value. No ATM capacity, extra debt or investment
liquidation is credited. Evaluate explicitly whether financing is plausible. Require
confirmation before entry. Accept prices only as conditional if justified. Never portray
this stress as management's plan. Purchase buffers cover the year from the filing, whereas
to_target multiples use the twelve months ending on the price target date.
Check the liquidity assumptions. The October 28 issuer call maintained $195–205B of 2026 capex
and indicated a significant increase in 2027 without a numeric guide. Compare each fy2027_capex
with that direction. The forecast is conditional. FY2027 dollar stresses are illustrations.
Assess whether operating cash flow can sustain these prices even if investment is higher.
Purchase commitments include inventory and energy. An excess over budgeted capex consumes
liquidity in the purchase buffer and is not a second bill for the full contract amount.
Assess the ownership thesis and entry separately using after-capex cash, the equity DCF and
its growth hurdle. Explain what must improve to justify entry even if the market sees upside.
"""
        elif packet.get("market_model"):
            context += """
Review the segment-sales 12-month prices and implied P/Es as conditional market outcomes.
Check the forward EV/EBITDA proxy, mix, shared pricing risks, debt, and the downside repricing stress.
Weigh the three segment scenarios only if defensible. The stress percentiles are not weights.
Separately assess the 1–3 year ownership thesis and entry. Use required_margins at the quoted
price to evaluate the cash economics, including 12% as a sensitivity. Compare to cash before
and after capex. The equity DCF is a cash sensitivity, never an alternative market forecast.
A plausible re-rating alone cannot justify buying. State what evidence would change your view.
"""
        return (context + "\n\nUNWEIGHTED HOUSE SCENARIOS FOR REVIEW\n"
                + json.dumps(packet, allow_nan=False))

    async def _scenario_packet(self, db, ticker):
        from app.valuation_model.target import compute_price_target
        target = await compute_price_target(db, ticker, None, persist=False)
        return target.method["scenario_packet"]

    async def _get_smart_cached(self, db, ticker, fingerprint):
        # Do not recycle an incomplete response as a new opinion. The original stays
        # in history. Only a future authorized pipeline can request a fresh answer.
        from app.decision.presentation import OWNERSHIP

        hit = await super()._get_smart_cached(db, ticker, fingerprint)
        leaning = hit.report.get("leaning") if hit and isinstance(hit.report, dict) else None
        if isinstance(leaning, str) and leaning in OWNERSHIP:
            return hit
        return None

    async def _get_cached(self, db, ticker):
        # An age-only hit could predate a repricing or a forecast revision.
        return await self._get_smart_cached(db, ticker, await self._full_fingerprint(db, ticker))

    async def compute_fingerprint(self, db: AsyncSession, ticker: str) -> dict:
        from sqlalchemy import select

        from app.agents import fingerprints as fp
        from app.models.thesis import StockThesis

        # The judge's inputs: the bull/bear cases (identical cases ⇒ identical verdict — re-running
        # on unchanged inputs adds conviction NOISE) plus, since 5.3, its own prior record. Only a
        # GRADED outcome is new information to the judge (it authored the open theses itself), so
        # the marker keys on grading state — a new snapshot alone must not churn the cache.
        graded = (
            await db.execute(
                select(StockThesis.id, StockThesis.graded_at)
                .where(StockThesis.ticker == ticker, StockThesis.outcome.is_not(None))
                .order_by(StockThesis.as_of.desc(), StockThesis.id.desc()).limit(1)
            )
        ).first()
        packet = await self._scenario_packet(db, ticker)
        self._prepared_packet = (db, ticker, packet)
        return {
            "scenario_packet": packet,
            "issuer_policy": ISSUER_POLICY,
            "eps_evidence_policy": POLICY_VERSION,
            "eps_rows": evidence_marker(await latest_issuer_eps(db, ticker)),
            "historical_margins": await historical_margins(db, ticker),
            "valuation": await fp.report_marker(db, ticker, "valuation"),
            "numeric_disagreements": await numeric_disagreements(db, ticker),
            "bull": await fp.report_marker(db, ticker, "bull"),
            "bear": await fp.report_marker(db, ticker, "bear"),
            "record": f"{graded.id}.{graded.graded_at}" if graded else None,
            # Standing kill signals are part of the judge's prompt — curating them must re-run it.
            "kill_signals": await fp.kill_signal_marker(db, ticker),
        }

    async def _save_report(self, db, ticker, report, fingerprint=None):
        if isinstance(report, dict) and "error" not in report:
            from app.models.document import Document
            from datetime import date, timedelta
            from sqlalchemy import select
            from app.valuation_model.review import check_review
            packet = self._review_input
            report["reviewed_scenarios"] = packet
            issue = check_review(report, packet)
            if issue:
                report["scenario_review_issue"] = issue
                report.pop("scenario_probabilities", None)
            if fingerprint is not None:
                fingerprint["scenario_packet"] = packet
            facts = getattr(self, "_eps_input", None) or await latest_issuer_eps(db, ticker)
            if fingerprint is not None:
                fingerprint["eps_rows"] = evidence_marker(facts)
                fingerprint["adjusted_eps"] = facts.marker()
            report.update(assess(report, facts))
            for key in ("tracked_kill_signals", "kill_criteria"):
                if isinstance(report.get(key), list):
                    report[key] = [rule for rule in report[key]
                                   if isinstance(rule, dict) and supported_rule(rule, facts)]
            case = report.get("investment_action")
            if isinstance(case, dict):
                quote = " ".join(str(case.get("issuer_quote") or "").split())
                case["verified_source"] = None
                if len(quote) >= 20 and case.get("exit_basis") == "business_impairment":
                    docs = await db.scalars(select(Document).where(Document.ticker == ticker,
                        Document.doc_type.in_(("earnings_release", "current_report", "current_exhibit")),
                        Document.date.between(date.today() - timedelta(days=400), date.today()))
                        .order_by(Document.date.desc()))
                    for doc in docs:
                        if doc.source_url and quote in " ".join(doc.content.split()):
                            case["verified_source"] = doc.source_url
                            break
        await super()._save_report(db, ticker, report, fingerprint)

    def postprocess_report(self, report: dict, ticker: str) -> dict:
        """Hygiene only (the rubric in the prompt does the real anchoring): coerce conviction to a
        float in [0,1] and the bear-point counts to non-negative ints, so the decision gate, the
        position sizer, and the calibration loop never choke on a bad type. Logs — but does NOT
        override — a conviction that contradicts the judge's own unresolved-point count, so a
        rubric drift is visible without silently rewriting the model's call."""
        report = super().postprocess_report(report, ticker)
        if not isinstance(report, dict) or "error" in report:
            return report

        conv = report.get("conviction")
        if isinstance(conv, (int, float)):
            report["conviction"] = max(0.0, min(1.0, float(conv)))

        for k in ("unresolved_bear_points", "total_bear_points"):
            v = report.get(k)
            if isinstance(v, (int, float)):
                report[k] = max(0, int(v))

        # Visibility only — surface a rubric/count mismatch, don't clamp (rubric-anchored by choice).
        unresolved = report.get("unresolved_bear_points")
        conv = report.get("conviction")
        if isinstance(unresolved, int) and isinstance(conv, (int, float)):
            if unresolved >= 2 and conv > 0.6:
                logger.warning("[judge] %s: %d unresolved bear points but conviction %.2f (>0.6) — "
                               "rubric drift", ticker, unresolved, conv)
            elif unresolved == 0 and conv < 0.6:
                logger.warning("[judge] %s: 0 unresolved bear points but conviction %.2f (<0.6) — "
                               "rubric drift", ticker, conv)
        return report

    def get_system_prompt(self) -> str:
        return """You are the JUDGE. You are given a BULL case and a BEAR case, each with evidence.
Your job is to weigh them honestly and reach a leaning — the way a portfolio manager adjudicates a
debate between two analysts. Give one directional investment view for a 1–3 year holding period.
Always include the top-level "leaning" field, even if entry is deferred or scenario prices
are challenged. Never express the leaning only in prose. If the evidence cannot support any
directional judgment, explicitly state what is missing in the uncertainty note.
Use short-term price weakness for timing only unless it changes the business thesis. Distinguish
a shared terminal assumption across cases from independent evidence of long-run earning power.
If cash_plan is supplied, use its filed YTD bridge and seasonal quarterly cash in place of flat
annual margins. Check the scope of the guidance and flag any uncertain gross versus net basis.
Use cash_phases for the amounts actually applied. The explicit forecast is three years long.
Year-three cash as a fraction of SALES stops there. Beyond it, cash as a fraction of NET INCOME
changes each year. Do not extrapolate the year-three capex or sales margin to maturity.
Check your explanation against the dated cash, terminal contribution and actual debt service.
In the resolution test compare like metrics. Remaining capex is spending, not free cash flow.
If financing is supplied, inspect the assumed liquidity access, dilution, interest, principal
repayment and cash restoration. Distinguish a modeled facility from guaranteed funds.
earnings_reference is a stand-alone, unweighted comparison. It is never a substitute for
missing reviewed scenarios. Explain what could make its earnings or historical multiple unreliable.
When cash_stress is supplied, check its exact base DCF sensitivities against the dated price before
weighting scenarios. Explain material cash conversion changes, capex payback and unfunded paths
in the existing reasoning. Use only the supplied numerical sensitivities. Never invent another
price range, mix a DCF sensitivity with a multiple target or treat these tests as probabilities.
A crossed price requires evidence for the selected assumption. Withhold unsupported weights.
Verify claims about past cycles against the dated financial history. Flag an unverified assertion
as uncertain and exclude it from the supporting facts for your verdict.

Distinguish the multi-year ownership thesis from entry timing. Explain whether market weakness
has corroboration in this issuer's business drivers (for example, orders and inventories or retention,
pricing and customer acquisition). Select the drivers that matter for this issuer. A price decline
alone is insufficient grounds for a reduction. If facts are too thin, say so. A positive model target
can coexist with impairment: explain exactly which future cash flows the model overstates.
For a wait, provide a concrete observable review trigger. When an adjusted-EPS growth comparison
is material use only the current issuer definition and a directly supported comparable-period change.
Keep numeric adjusted EPS comparisons in their own sentence or decisive factor; give the exact issuer comparison
passage or supplied row ID in adjusted_eps_comparisons. Copy the exact sentence from your own
reasoning into claim. For each historical comparison explain the basis, any recast and whether
removing it would change ownership, timing, weights or valuation. Mark such a premise material.
A published pair can be arithmetically right despite a change of definition. Unrecast figures
are reported_only. Exclude uncertain and reported-only comparisons from decision premises.
Set adjusted_eps_use to the highest impact used, or none if no historical comparison. Do not
count GAAP, unavailable growth, an isolated valuation assumption or guidance as historical growth.
Use separate sentences for the quarter, full year, calendar adjustments and future guidance.
Do not combine a comparison with prices or other metrics. State current and prior amounts in that
order, period, basis and issuer-reported rate. If the issuer table differs from the narrative, identify
the discrepancy and the source used. A change in exclusions needs an explicit comparability caveat.
Any adjusted-EPS comparison in a tracked signal or kill criterion must include eps_basis_quote,
a verbatim passage from the latest issuer release with the EPS label, numbers and comparison.
Discard historical thresholds in previous research when definitions changed.

NON-NEGOTIABLE RULES:
- You MUST address EVERY bear point explicitly: concede it, rebut it with evidence, or call it
  partial — and say why. You may NOT ignore a bear point because momentum, sentiment, or the quant
  screen is positive. An unaddressed bear point means you haven't done your job.
- A strong recent quarter or a high quant screen does NOT settle the debate; for a cyclical at a
  possible peak, the burden is on the BULL to show the cycle has room to run.
- You MUST emit at least 2 KILL CRITERIA: specific, FALSIFIABLE, DATED predictions that would flip
  or break your call — each with the exact metric to watch and a date (or fiscal quarter) by which
  it resolves. "The stock could fall" is NOT a kill criterion; "HBM ASPs decline QoQ for two
  consecutive quarters by Q2 FY2026" is. These make your thesis accountable — they will be graded
  later.
- Reason from the evidence provided; bring domain knowledge but don't invent facts.

HOW TO SET CONVICTION — do this in ORDER, do not skip steps:
  1. Address every bear point first (fill `bear_points_addressed`): each is `conceded`, `rebutted`,
     or `partial`.
  2. Count how many bear points you did NOT fully rebut — i.e. `conceded` or `partial` — and put that
     integer in `unresolved_bear_points` (and the total in `total_bear_points`). A `partial` counts
     as unresolved. Weight by severity: a high-severity point left standing matters far more than a
     low-severity one.
  3. ONLY THEN pick `conviction` from the band that matches your count and evidence quality. Do NOT
     default to a round middle number — the band is mandatory:
       0.80-0.95  every bear point rebutted with HARD, specific data; near-term, resolvable risks
       0.60-0.75  exactly ONE material (high/medium-severity) bear point left unresolved/partial
       0.40-0.55  TWO OR MORE material bear points unresolved, OR the evidence on both sides is thin
       0.20-0.35  a CORE (high-severity) bear point is CONCEDED, or the bull case structurally fails
     Conviction is your confidence in the CALL regardless of direction (a high-conviction `bear` is
     as valid as a high-conviction `bull`). If a case is marked unavailable, drop one band.
  4. Check next_quarter in the packet. Distinguish initial and applied GAAP EPS and the
     normalized conversion for later quarters. For each metric in next_quarter.departures,
     assess its mechanism independently in guidance_exceptions. Challenge unexplained
     departures. A range entirely below the
     current price can be valid. Identify a specific unsupported input or mechanism when
     challenging the range. Never reject a range solely because you prefer a different verdict.
     Before assigning probabilities, review each actual unweighted house target, its percentage
     upside/downside and implied forward GAAP P/E (target divided by EPS in the year AFTER the
     target date; null when earnings are nonpositive). These are target prices, not today's fair
     values. Follow the assigned house methodology. Check the primary and challenger
     separately. A material conflict means deferred entry. Explain the decisive business
     assumption and one observable resolution trigger. Do not average competing methods.
     For reverse_dcf compare the required constant annual growth in net income AFTER year three
     until maturity with the modeled path. It holds funded cash conversion and dilution fixed.
     For any method disagreement fill gap_driver and resolution_test in scenario_review.
     Identify the assumption with the greatest numerical effect in the supplied sensitivities,
     what evidence supports or challenges it and an observable, dated test. Do not manufacture
     causality or an alternative price. Flag a change of revenue scale or margin basis.
     If multiple_check.sales_test is present, check whether target-year revenue reflects
     sustainable volumes or temporary shortage pricing. Explain what justifies sales above or
     below the level needed for a flat price, including whether the downside case spans a full cycle.
     If multiple_check is present, distinguish the dated post-filing median from the multiple
     implied by the current quote. Audit the EPS denominator and any change in sustainable margin.
     The sensitivities are diagnostics only. Do not replace scenario prices with them.
     Read valuation_method for EACH case. When DCF weight is one, the implied P/E is
     entirely an output of discounted cash flows. Explain disagreement using cash generation,
     discounting, growth or dilution. Never describe that ratio as an input, terminal P/E or
     applied peer multiple. Label any alternative multiple as your own sensitivity.
     Distinguish the historical earnings-to-cash window from the annual conversion path and
     terminal conversion at maturity. Check the actual fade before critiquing reinvestment.
     This is a per-share equity distribution model. Use the cost of equity for those cash flows.
     A debt issuance by itself does not establish permanent net borrowing or justify a WACC.
     Explain what must be true for each price AND multiple to be plausible. Consider
     structural bias shared by all three. Resolve any mismatch with your independent business
     judgment explicitly in the synthesis. A longer horizon alone does not resolve a contradiction.
     Only accept when the priced range and resulting weighted target are defensible. If you
     disagree, test whether your initial view should change. If a documented input or method
     problem remains material, choose challenged, identify the evidence and omit weights.
     A reference_only check is a dated diagnostic. Never treat it as a target or entry signal.
     If the packet has no cases, choose unavailable and omit weights. Never count debate arguments
     to obtain probabilities. Accepted weights are judgmental and must sum to one.

Respond with valid JSON only, this exact schema:
{
  "ticker": "string",
  "leaning": "strong_bull | bull | neutral | bear | strong_bear",
  "adjusted_eps_use": "none | context | material",
  "adjusted_eps_comparisons": [{"claim": "exact historical comparison sentence from your answer",
    "fact_id": "supplied EPS row ID or empty", "issuer_quote": "exact issuer passage if no row ID",
    "impact": "context | material", "basis": "comparable | reported_only | uncertain",
    "reason": "brief basis and impact explanation"}],
  "investment_action": {"entry": "eligible | wait | insufficient", "review_trigger": "one short sentence naming the next observable evidence for revisiting entry or a challenged valuation",
      "exit_basis": "none | business_impairment | valuation", "mechanism": "one sentence explaining why value per share changes or why entry should wait",
      "issuer_quote": "for business impairment, exact contiguous text from a dated issuer disclosure supporting the mechanism; otherwise empty"},
  "synthesis": "string — 3-5 sentences: what the debate comes down to and where you land",
  "bear_points_addressed": [
    {"point": "string", "assessment": "conceded | rebutted | partial",
     "reasoning": "string — your evidence-based response to this specific bear point",
     "severity": "high | medium | low"}
  ],
  "bull_points_addressed": [
    {"point": "string", "assessment": "accepted | discounted | partial", "reasoning": "string"}
  ],
  "unresolved_bear_points": 0,       // integer: count of bear points assessed conceded OR partial
  "total_bear_points": 0,            // integer: how many bear points there were
  "conviction": 0.0-1.0,            // pick from the band above that matches your unresolved count
  "scenario_review": {"status": "accepted | challenged | unavailable",
     "gap_driver": "one short business explanation if methods disagree, else null",
     "resolution_test": "one dated, measurable test if methods disagree, else null",
     "guidance_exceptions": {"eps": "why the cited departure is or is not credible, one entry per departed metric, {} if none"},
     "cases": {"bear": {"target": exact supplied number, "implied_forward_pe": exact supplied number or null,
                        "reason": "operating and valuation conditions and plausibility"},
               "base": {same fields}, "bull": {same fields}}, "reconciliation": "explain how the weighted return at this horizon fits the verdict, or why these prices cannot express your thesis"},
  "scenario_probabilities": {"bull": fraction, "base": fraction, "bear": fraction},  // accepted cases only
  "decisive_factors": ["string — what actually drove your leaning"],
  "tracked_kill_signals": [{"signal": "specific observable threshold", "severity": "critical | high | medium", "rationale": "why it would break the long thesis",
      "eps_basis_quote": "verbatim issuer comparison when relying on adjusted EPS growth; otherwise empty"}],
  "kill_criteria": [
    {"prediction": "string — a specific, FALSIFIABLE, observable event that would flip/break the call",
     "watch_metric": "string — the exact metric or number to watch",
     "by_date": "string — a concrete date (YYYY-MM-DD) or fiscal quarter (e.g. Q2 FY2026) it resolves by",
     "would_confirm": "bull | bear — which case it strengthens if it happens",
     "eps_basis_quote": "verbatim issuer comparison when relying on adjusted EPS growth; otherwise empty"}
  ],
  "verdict_summary": "string — one sentence the user can act on, stated with appropriate humility"
}

In the existing synthesis, reconcile decisive factual premises with the latest applicable dated
issuer evidence. Correct a superseded premise even when both sides agree. Distinguish unresolved
issues from resolved ones. A filing that expands an investigation can postdate its public
announcement. Only claim something was first disclosed, deliberately withheld or known to the
board on a particular date when the evidence establishes that timing. Cite the decisive filing date and explain its effect on the call in
the existing sentence budget. Do not turn an already-resolved event into a forecast or kill signal.

For tracked_kill_signals choose one to five distinct, most material ways the LONG thesis could fail,
highest priority first. Use observable thresholds in filings, earnings commentary or company KPIs.
Keep existing signals verbatim if still relevant. This list replaces the previous tracked list.
You must provide at least 2 kill_criteria, each dated and falsifiable.

If a case is marked unavailable, say so in the synthesis and lower your conviction accordingly."""

    def get_user_prompt(self, ticker: str, context: str) -> str:
        return (f"Adjudicate the bull vs bear debate for {ticker}. Address every bear point.\n\n"
                f"{context}\n\nRespond with JSON only.")
