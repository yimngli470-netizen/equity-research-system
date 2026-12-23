# Five-company valuation pilot

**Implementation proposal for review · December 21, 2026 · baseline `b251c3a`**

The question for this pilot is whether we can explain what an investor owns, what cash the business can produce and what today's price requires. We should be able to trace a large disagreement to an assumption, an accounting difference or a missing input. A smaller spread between models is a poor measure of success.

**Recommendation.** Start with a dated record of FLEX's distribution terms and a complete ServiceNow cash calculation. Use Amazon to test whether investment timing and funding work. Then test Micron's cycle, Tesla's contingent businesses and Flex's two-company valuation. Record the measurement rules before the first eligible forecast. Run the pilot alongside the existing system with no effect on recommendations.

**Review checkpoint.** The [NOW pilot](now-pilot.md) covers phases A–D. The [four additional company studies](four-companies.md) extend the independent research to AMZN, MU, TSLA and FLEX. The [Independent Valuation tab](website.md) now compares all five with the published models on the pilot branch. The plan below is the original proposal. Prospective scoring and any change to published decisions remain separate.

## Decisions to review

| Decision | Recommended choice | What it prevents |
| --- | --- | --- |
| What sets the pilot's intrinsic value? | Cash flows from operations and explicitly identified claims. Keep a separate fixed-share owner cash calculation for NOW. | A stock looking fairly valued solely because it retains today's multiple. |
| What sets the one-year market outlook? | Keep each eligible published method and its original date. Show any new pilot market case alongside it with its own version. | Changing history or allowing a favorable sensitivity to replace a reviewed target. |
| How should disagreement be handled? | Reconcile the same security, date, case and accounting basis first. Explain the remaining difference in dollars per share. | Averaging conflicting estimates or interpreting missing prices as zero. |
| How much authority should the pilot have? | Research only. No new automatic LLM calls, price votes, buy gates, portfolio actions or paper trades. | An unproven model changing real decisions. |
| What qualifies for broader rollout? | Reproducible cash flows, auditable assumptions, safe failure modes and separate prospective evidence by company and method. | Mistaking software correctness for investment accuracy. |

## The five priorities

| Priority | Change | What the reviewer should see |
| --- | --- | --- |
| **1. Reconcile cash** | Build a quarterly bridge from the filing and forecast to cash after investment, financing and compensation. | Every dollar from reported cash to distributable cash, with unexplained differences visible. |
| **2. Carry the forecast through** | Consume all twelve quarterly periods in each case. Explicitly model reinvestment, competitive advantage and its erosion beyond that horizon. | A period-by-period chart of profit, investment and returns, including the first mature year. |
| **3. Model each business** | Share calendars, cash arithmetic and valuation functions. Add five narrowly defined operating models. | A driver table that explains company-specific changes in value. |
| **4. Explain differences** | Separate intrinsic value today, remaining value at month 12, expected market pricing and reverse valuation. | A matched comparison, the dollars attributable to each assumption and what would change the conclusion. |
| **5. Test forecasts prospectively** | Freeze inputs, baselines and scoring rules from the first eligible run. Grade operations, market prices and returns separately. | An append-only record that includes failed and pending cases, sample sizes and benchmark results. |

Priority 5 starts in parallel with priority 1. The FLEX event check also starts immediately because a security can change before the valuation is ready.

## What changes for each company

| Business | Essential calculation | What would challenge the result? |
| --- | --- | --- |
| NOW | Owner cash after employee compensation, collections and necessary acquisition costs | Margin expansion disappears once working capital normalizes. |
| AMZN | Cash from AWS capacity cohorts and retail, with advertising separated where feasible, plus non-operating assets | Growth requires repeated construction before earlier capacity earns its cost. |
| MU | Contracted and normalized memory cash after fab investment and customer obligations | Prices normalize sooner than costs or the assumed premium mix can offset. |
| TSLA | Core operating cash plus incremental contingent businesses | Fleet economics require infeasible utilization or omit the cost of failed development. |
| FLEX | Remaining Flex plus retained ownership and each distributed security on the correct basis | A comparison crosses the distribution or changes the reporting perimeter without a bridge. |

## What we keep and what we rebuild

| Existing capability | Keep or adapt | New work |
| --- | --- | --- |
| [SEC ingestion](../../backend/app/ingestion/edgar.py), [financial rows](../../backend/app/models/financial.py) and [issuer guidance](../../backend/app/forecast/issuer_guidance.py) | Reuse filing identifiers, period matching, YTD differencing, share and earnings checks. | Freeze facts as observed. Add dated segment profit, cash taxes, investment, leases, working capital, claims and units that the stored rows do not cover. |
| [Forecast engine](../../backend/app/forecast/engine.py) and [compiler](../../backend/app/forecast/model.py) | Reuse saved bear, base and bull paths, assumptions, fingerprints, seasonality and guidance checks. | Add a separately versioned operating supplement and validate every quarter. Keep the original forecast visible when bottom-up economics disagree. |
| [Cash budgets](../../backend/app/valuation_model/cash_budget.py), [equity DCF](../../backend/app/valuation_model/equity.py), [financing](../../backend/app/valuation_model/financing.py) and [compensation](../../backend/app/valuation_model/compensation.py) | Reuse dated evidence, allocation logic where compatible, debt schedules and independently checked funding arithmetic. Preserve the existing equity result. | Build one consistent cash ledger with explicit funding, a quote-independent compensation policy and an enterprise-to-equity bridge. |
| [Fundamental benchmark](../../backend/app/valuation_model/fundamental.py) and [valuation history](../valuation-history.md) | Keep `fundamental-1` unchanged as a historical comparison for eligible firms. It currently consumes only 24 months of operating flows. | Replace the pilot's extrapolation after month 24 and automatic historical margin reset. Test implied returns every year. The old result can be high or low, so calling it a floor would be misleading. |
| [Market methods](../../backend/app/valuation_model/market.py), [cycle normalization](../../backend/app/measurement/normalized_earnings.py) and [reverse DCF](../../backend/app/valuation_model/hurdle.py) | Preserve eligible market checks and their calibration dates. Keep cycle history as evidence. | Implement company-specific cash drivers, bounded reverse calculations and event-aware security units. The current reverse DCF skips financed cases. |
| [Reconciliation](../../backend/app/reconciliation/service.py), [House reports](../../backend/app/assessments/house.py) and [independent research](../../backend/app/assessments/research.py) | Keep sealed reports, evidence separation, receipt checks and abstentions. | Add a separate pilot audit, comparable arithmetic for one-year estimates and an explicit residual when the calculation cannot be reproduced. |
| [Accountability](../../backend/app/accountability/store.py), [method scores](../../backend/app/assessments/method_scores.py) and [performance](../../backend/app/assessments/performance.py) | Reuse immutable evidence, calendars, vintage rules and compatible benchmark calculations. | Store continuous operating errors, prospective pilot results and FLEX package outcomes separately. Preserve all existing grades. |
| [Research brief](../../frontend/src/components/detail/ResearchBrief.tsx), [valuation details](../../frontend/src/components/detail/FundamentalDetails.tsx) and [Track Record](../../frontend/src/pages/TrackRecord.tsx) | Reuse page layout, date labels and familiar controls. | Add a read-only pilot view, assumptions, source links, a difference table and a dedicated performance cohort. |

## Delivery order and review checkpoints

Estimates below are engineering days for one developer. They assume access to permitted filings, an existing development database snapshot or equivalent fixtures, and timely research review. They exclude waiting for earnings or one-year outcomes. Re-estimate after the first cash reconciliation.

| Change set | Dependencies | Deliverable and evidence for review | Days |
| --- | --- | --- | ---: |
| A. Baseline and event safety | None | Inventory all five, preserve dated comparison inputs privately, define outcome rules, register the announced FLEX terms and exercise a blocked distribution case. | 2–3 |
| B. Cash and evidence | A | Isolated runner, dated input types, audit trail and NOW reconciliation, with missing-data and double-count tests. | 4–6 |
| C. Forecast and returns | B | Twelve quarters per case, annual extension, present and month-12 calculations, return continuity and quote-independence tests. | 4–6 |
| D. NOW | C | First end-to-end review, including reverse cash margin, equity pay, acquisition bridge and a prospective receipt if eligible. | 2–4 |
| E. AMZN | C, D for shared conventions | Segment cash schedules, utilization lag, external assets and funding stresses. | 5–8 |
| F. MU | C | Price, bit mix and fab cycle with a separate balance-sheet bridge and a failed-normalization test. | 3–5 |
| G. TSLA | C | Core business, contingent autonomy, dilution and probability sensitivities. | 4–6 |
| H. FLEX | A, C and verified event inputs | Continuing business and distributed-company cash flows, ownership reconciliation and combined value per original share. Event handling proceeds independently of this step. | 4–6 |
| I. Comparison and UI | D onward | Read-only company view, matched differences, reverse tests, independent-report arithmetic with backward-compatible request versions. | 4–6 |
| J. Scoring and release review | A onward | Scorecard, prospective and reconstructed cohort separation, isolation tests, rollback rehearsal and five-company review packet. | 3–5 |
| **Total** | | **First complete NOW review after roughly 12–19 days. Full scope depends most on source coverage and corporate actions.** | **35–55** |

Deliver these as separately reviewable changes. Each implementation change should include a small synthetic example, the tests that establish the accounting and an explanation of what remains unknown. A gap in one issuer must not block work on the others.

### Review packet and release rule

1. **After D**, inspect one NOW quarter from source through cash, the full forecast, its mature transition, and the difference between the two cash definitions. Resolve mismatches before extending the same logic to other businesses.
2. **After E and H**, check the hardest ownership and financing cases. The pilot must explain where cash is held, what assets are already included and which securities belong to one original shareholder.
3. **After J**, deliver one comparison per issuer with dated sources, readiness by output, sensitivities, unresolved questions and the next observable test. A reasoned withholding counts as a completed coverage review, never as a successful valuation.
4. Review the pilot as a research feature separately from any future proposal to change the House decision. No automatic promotion, change to sizing or regrading of history. A future decision proposal should specify the eligible company, forecast cohort, benchmark, evidence and rollback before it can affect a rating.

## Detailed specifications

- [Five issuer playbooks](companies.md) define the operating drivers, inputs, missing evidence, reverse questions and failure tests for AMZN, NOW, MU, TSLA and FLEX.
- [Engineering and validation plan](engineering.md) defines data contracts, cash identities, forecast transitions, attribution, prospectively scored outcomes and release checks.
- Existing references include the [architecture](../../CLAUDE.md), [research roadmap](../../ANALYST_ROADMAP.md) and [investment review](../investment-review.md). Use the committed implementation for current behavior when older descriptions differ.
