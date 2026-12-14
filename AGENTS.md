# AGENTS.md

## Publishing changes

After verifying a project fix or update, commit it and push it to this project’s GitHub repository. Confirm the commit reached the remote and report the result.

This project's canonical documentation for AI coding agents lives in **[`CLAUDE.md`](./CLAUDE.md)**
(architecture, how to run, project structure, data flow, conventions) and
**[`ANALYST_ROADMAP.md`](./ANALYST_ROADMAP.md)** (current direction + dated progress log).

Read those instead of a second copy here — a previous standalone copy of the docs in this file
had drifted out of date, so it was replaced with this pointer to keep a single source of truth.

## LLM surface (2026-12-13)

The default house pipeline has up to six language model tasks, with smart
caching when unchanged. Explicit runs also request two fresh independent reports
from Opus and GPT-6.3 Astra. News reports are opt-in and isolated from decisions.
See [Investment review](docs/investment-review.md) for the valuation safeguards,
independent calculations and portfolio risk limits. House stages
(`orchestrator.run_all_agents`): **`forecast`** (Opus, 4.2 — `forecast/assumptions.py`, basis-cited
assumption paths, ≈once per ticker per QUARTER) → `earnings, industry, valuation`
(Opus, analytical) → the **bull/bear `debate`** (one Opus call in `agents/debate.py::DebateAgent`
that produces BOTH the `bull` and `bear` report rows — was two calls) → `judge` (Opus) →
`validation` (**deterministic-only, no LLM** — the pure-Python `decision/deterministic_validator`).

Why the trim: the bull and bear advocate the *same* evidence pack, so one dual-advocate call suffices
(judge/UI/features still read two rows). And the validation LLM (semantic) pass confirmed ~95% of
claims and almost never moved the gate — its real value (catching hallucinated numbers) was already
in the deterministic validator, which stays. See roadmap "LLM-cost trim".

**5 LLM utilities** (call Claude but aren't orchestrated agents, mostly once-per-ticker-cached):
`ingestion/archetype` (business-model label), `ingestion/bootstrap` (KPI defs + IR discovery),
`ingestion/kpi_extractor`, `agents/transcript_summarizer`, `ingestion/ir/repair`.

**Architecture rule (§4a):** the LLM assigns knowledge-laden *labels once* (e.g. `stocks.archetype`,
cached on the row); all downstream numbers (normalization basis, peer weights, scoring, the
normalized-earnings `basis`) are **deterministic code keyed off those labels** — no LLM per
calculation. Keep new measurement logic on the deterministic side; reserve the LLM for
language/knowledge/judgment.

## Known limitations (logged — measurement audit 2026-06-03)

Descriptive measurements (`compute_quant_profile`, `computed_metrics`, peer similarity) are
correctly universal. But the quant **SCREEN** still applies *universal rulers that are peak-biased
for cyclicals* — a cyclical at its cycle top scores maximally bullish:
- `quant/normalizer.py` — fixed growth/profitability/momentum bounds (MU's 196% YoY, 74% GM, 684%
  12m momentum all clamp to 1.0). **High.**
- `measurement/peer_normalize.py` — valuation percentiles use **spot** multiples (a cyclical's
  peak-earnings P/E looks cheap). **Medium.**
- `decision/risk_flags.py` — flags fire on the downside only; there is **no peak-cycle/blow-off
  flag**, so a cyclical at the top trips nothing. **Medium.**

Root cause is shared; the fix is one feature: feed `cycle_position` (already computed in
`measurement/normalized_earnings.py`) into all three (= roadmap **ML M3**). The valuation *reasoning*
and the *binding decision* are already cycle-aware (normalized earnings + judge gate); only the
*screen* lags. Not urgent — the decision overrides the screen — but tracked.
