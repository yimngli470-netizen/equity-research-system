# Engineering and validation plan

[Roadmap and sequence](README.md) · [Issuer playbooks](companies.md)

Build the smallest useful path first. A reviewer should be able to reproduce a single quarter of NOW cash with a calculator, change one assumption, and see the effects on every subsequent cash flow and on value per share. Keep this capability inside a separate, default-off research path.

## A. Freeze the evidence and measurement rules

**Starting point.** Inventory each issuer on a read-only copy. Capture the latest available forecast revision, filing vintage, guidance, corporate actions, reported cash, diluted and basic shares, existing House decision, any one-year estimates and the reason for every missing leg. Distinguish a stale forecast, a disputed scenario, a missing cash input and an unsupported security. Confirm whether a dated compensation supplement has since resolved an earlier failure.

Use saved [Forecast](../../backend/app/models/forecast.py), [AssessmentRun and AssessmentReport](../../backend/app/models/assessment.py) and [ResearchEvidence](../../backend/app/models/accountability.py) records. A [PriceTarget](../../backend/app/models/price_target.py) can be updated on the same date. Read the original House calculation from the sealed report evidence when available. Missing original inputs make a reconstruction diagnostic only.

Create a new package under `backend/app/valuation_model/pilot/`. Suggested internal boundaries follow. These proposed modules would live entirely inside the new package.

| Module | Input and output |
| --- | --- |
| `contracts.py`, `capture.py` | Strict, versioned facts and case assumptions, selected by ID and availability cutoff. Separate the operating packet from the market and comparison packets. |
| `issuers/` | Map company disclosures to reusable operating schedules for software, infrastructure, memory, vehicle and energy units, or manufacturing. Keep the event logic in `claims.py`. |
| `ledger.py`, `funding.py` | Cash, net investment, debt, cash reserves, compensation, ownership and an audit per quarter. |
| `extension.py`, `value.py` | Complete the forecast through maturity. Produce enterprise and equity values today and at month 12 with no subject share quote. |
| `reverse.py`, `compare.py` | Read quotes only after freezing the intrinsic outputs. Solve required operating assumptions and attribute differences. |
| `receipts.py`, `outcomes.py` | Store original inputs and outputs, register pending outcomes and attach later observations without changing the original run. |
| `__main__.py` | Explicit offline commands for capture, replay, comparison and grading. No scheduler, agent invocation or live market request. |

### Data contracts

- **Run.** Store issuer ID, security ID, entitlement basis, UTC cutoff, local valuation date, source publication and observation timestamps, exact forecast ID and content digest, optional assessment run and report IDs, evidence and policy digests, code version, case and output horizon. Separate `reconstructed`, `prospective` and `synthetic` modes. A replay retains the original mode and timestamp.
- **Fact.** Record metric, value, unit, source precision, sign, reporting currency, period bounds, instant versus flow, quarterly versus cumulative basis, accession or source URL, table or quoted passage, known-at date and transformations. Classify filed, issuer guidance, derived and analyst assumptions separately. Preserve both raw and standardized values. Use USD, actual shares and decimal rates internally. Explicitly convert the committed million-unit CSVs.
- **Operating supplement.** Store all three 12-quarter schedules, segment and consolidated totals, evidence for assignments, policy dates, uncertainties, capital commitments, state probabilities where warranted and the first falsifiable test. Bind to the forecast and filing digests. A changed assumption creates a new revision. A later quote leaves the operating packet unchanged.
- **Result.** Each output carries a role, status, dates, scenario, units, source IDs, component values, checks and reasons. Allow `ready`, `needs_review`, `unavailable` and `stale` per output. Technical reconciliation and business uncertainty are separate. Show supported diagnostics without a replacement target for a failed case.
- **Market packet.** Include quote and session, currency, instrument, split and distribution basis, reference shares and any weight source. Keep prices, market-derived buyback assumptions, beta, independent estimates, judge verdicts and broker targets outside the intrinsic input schema. Declare when upstream House growth assumptions already considered consensus.

Use a frozen public or synthetic fixture for each issuer in CI. Local assignments and financing packages are intentionally absent from a clean checkout. Explicitly inject test dependencies. Store private inputs, replay artifacts and assessment receipts outside Git. Only read existing snapshots for historical work. Calling `ensure_forecast` may trigger a model and writes, and `compute_price_target` is a current-day production path.

## B. Reconcile the cash before discounting

Proposed conventions apply per fiscal quarter, per case. Show credits and reversals with their actual signs. Start from two independent accounting views and explain the difference in named rows.

| Step | Rule |
| --- | --- |
| Reported cash | Start with operating cash less gross cash purchases of operating assets. Reconcile any company-adjusted measure separately. Show proceeds, grants, interest classification and capitalized development. |
| Operating profit | Derive after-tax recurring operating profit (NOPAT) from EBIT with a documented tax bridge. Identify non-operating gains, loss carryforwards and one-offs. Keep stock compensation in operating expenses. |
| Enterprise cash (FCFF) | NOPAT plus noncash operating charges eligible for reversal, less investment in fixed assets, operating working capital and any other growth required to support the forecast. Count recurring acquisition cash when the forecast assumes acquired growth. |
| Cross-check | From the reported cash route remove non-operating receipts, undo financing costs included in CFO on an after-tax basis, remove any stock-pay add-back under fixed shares and align taxes, leases, capitalized costs and acquisition cash. Tie to FCFF. |
| Equity cash | From FCFF deduct after-tax interest and senior distributions and add net borrowing on an explicitly funded path. Reconcile to the owner's cash calculation. Keep shareholder distributions, retained cash and buybacks as separate uses. |
| Balance and shares | Roll opening liquidity forward through cash generation, obligations, funding and payouts. Close debt and shares independently. Enforce reserves and maturity dates. Maintain a legal share count alongside the economic share convention. |

**Mutually exclusive treatments**

- Under fixed shares, expense equity compensation as cash and do not pay again for dilution offset. Under explicit issuance, reverse only the noncash cost represented by awards, model grants, forfeitures and vesting, then fund any repurchases once. Price-dependent repurchases belong only to the comparison run. Exclude cash used for buybacks from any residual cash distributed per remaining share.
- Under an operating lease convention, retain rent and exclude the matched liability from debt. Under financing, reconstruct operating profit and capital additions consistently and deduct the liability once in the equity bridge. Schedule principal for liquidity. Keep gross purchases and lease commencements distinct.
- Do not charge an increase in operating working capital to CFO a second time. Do not add amortization without identifying the replacement cost. Expensed R&D and selling costs remain expensed unless a separate recast adjusts both earnings and invested capital. Do not charge a historical sales-to-capital ratio on top of an explicit growth budget.
- Track operating and excess cash separately. Remove investment marks from operating capital when adding the stake outside operations. A negative operating cash period is valid. An uncovered funding need is a finding that blocks the affected valuation until cash, financing or dilution is evidenced.

**Worked test, synthetic USD millions.** Assume an operating profit of 20 after expensing 4 in stock pay, tax of 20%, depreciation of 6, gross purchases of 12 and a working-capital increase of 3. Assume interest of 2 is deductible, no net borrowing and no other adjustments.

| Calculation | Expected amount |
| --- | ---: |
| Operating route to enterprise cash | 20 × 0.80 + 6 − 12 − 3 = 7.00 |
| Reported CFO including the noncash stock-pay reversal | (20 − 2) × 0.80 + 6 + 4 − 3 = 21.40 |
| Owner cash on a fixed share count | 21.40 − 12 − 4 = 5.40 |
| Reconciliation to enterprise cash | 5.40 + 2 × 0.80 = 7.00 |

An extra working-capital charge would create a 3.00 shortfall. A second compensation charge would create a 4.00 shortfall. Both are regression tests. Apply the bridge to the same period under all compared methods before interpreting a valuation gap.

**Acceptance.** Return opening balance, changes, closing balance and reconciliation residual for each row. Use exact decimal units for ledger identities. Carry source rounding intervals through transformations. If a mismatch exceeds those intervals, require a named, evidenced adjustment or block that reconciliation. Missing data never becomes a zero or a balancing plug. Independently recompute each value from saved flows to within one cent per share, rounding only for display. This cent-level check establishes that the saved inputs reproduce the reported number. It gives no assurance that the cash forecast, margin or investment assumption is realistic. Show the effect of changing a forward assumption separately.

## C. Preserve the operating forecast and test its economics

1. Read each scenario's original assumption arrays, adjustments and compiled quarters. Require 12 consecutive quarter rows per case, with raw and compiled differences visible. Reject silent padding, duplicate periods and unsupported substitutions. Check fiscal calendars including 53-week years. Adapt [window totals](../../backend/app/valuation_model/economics.py) for complete coverage and verified dates. Prorate only flows with a declared accrual assumption. Place dated debt payments, issuances and distributions on their dates.
2. Preserve the full 36-row House comparison. Reconcile the new driver forecast to consolidated revenue and EBIT for every quarter. If the analyst explicitly proposes a different path, freeze it as a separate case with a dollar bridge. Do not change the original. Apply approved guidance with scope, basis, units and expiration, distinguishing a lower bound from a midpoint. Keep a quarterly cash plan alongside any annual assumptions.
3. For the period after the last explicit quarter, define the duration of excess returns, transition years, margin drivers, incremental return on new investment, construction lag, maintenance and sustainable growth by business. Start from the final forecast run rate, adjusted for seasonality. Any reversal requires a stated economic mechanism and test. Historical distributions challenge the proposed path.
4. Use either a physical investment schedule or a return-driven investment schedule for a component and period. For the latter, incremental capital is the intended profit from new investment divided by its expected return, allocated to spending periods according to the lag. Keep changes in profitability of existing assets separate. Where investment is observed, treat return as an output. Report inconsistency instead of forcing both constraints.
5. Show annual change in NOPAT as `prior after-tax margin × change in sales + current sales × change in after-tax margin`. Further separate mix, price and installed capacity where evidence permits. Report total change divided by appropriately lagged net investment as an aggregate diagnostic. Do not claim a project return from a margin change on existing sales. Flag noisy or nonpositive denominators as undefined and switch to cohort or through-cycle analysis.
6. At maturity require nominal discount rate above perpetual growth and an internally funded reinvestment path. Where a positive sustainable incremental return applies, check `terminal FCFF = next NOPAT × (1 − growth / incremental return)`. For owner cash, validate reinvestment in the cash margin itself. Avoid a second retention deduction. Show the last two explicit years and first mature year, terminal contribution and an equal-return stress. Flag an unexplained jump, reversal, impossible utilization or unfunded growth for review.
7. Discount dated enterprise cash at an enterprise hurdle. Add surplus assets and subtract matched claims at that date. Discount equity cash directly at an equity hurdle without subtracting debt again. Explicitly justify the rate and its source date independently of the quote. Show comparable rate, duration and reinvestment sensitivities. Revalue at month 12 from remaining flows, the rolled balance sheet and shares then outstanding. Report prior distributions separately.

**Economic acceptance test, synthetic USD millions.** Hold next year's NOPAT at 100 and the discount rate at 10%. With no growth, continuing value is 1,000. With 3% perpetual growth and a 10% return on new investment, the business must reinvest 30. The remaining 70 divided by 7% is still 1,000. At a 20% return it reinvests 15 and value rises to 1,214.29. At an 8% return it reinvests 37.50 and value falls to 892.86. Require all four results and a blocked case when growth reaches the discount rate. This isolates the effect of new investment. In the Amazon and ServiceNow replays, change the margin on existing sales separately to show whether it drove the observed effect.

**Analyst boundary.** The analyst proposes sourced assumptions, causal explanations and alternative hypotheses once per evidence revision. Python validates schedules and calculates all amounts, scenarios, inversions and diagnostics. Start with reviewed supplements. Any later prompt integration must preserve legacy cache identities, use explicit runs and keep House inputs out of independent analyst requests.

## D–H. Apply the five business models

Use the [issuer playbooks](companies.md) as the interface tests for each adapter. Require a source map, roll-forward, share basis, business sensitivities and reverse question. Resolve FLEX event identity before scoring any period that crosses the separation. An issuer may have a valid intrinsic case with no contemporaneous market estimate, or vice versa. No synthetic target is needed to fill a missing cell.

## I. Explain differences on the same basis

**Four separate outputs.** Display intrinsic value today, remaining cash value at month 12, the original one-year market estimate and the economics implied by a dated price. Keep a three-year analyst opinion in its own column. Show December 21 spot comparisons separately from any report's earlier reference price. Retain the prior equity DCF and `fundamental-1` when available with their original roles.

1. Verify issuer, security, entitlement, currency, split basis, target date, forecast windows, quote vintage, case and weights. Mark separate vintages or definitions. Require compatible operands before a numeric attribution. Compare base with base first. Use common reviewed weights only if all required cases and the exact matching review exist. Otherwise report unweighted cases.
2. Where all three share the same assumptions and weights, split the published gap exactly. **Time** equals month-12 cash value less present value. **Method** equals month-12 market price less month-12 cash value. Their sum must reproduce the total. This separates time and prior distributions from the effect of pricing.
3. For two reproducible models, reprice in a fixed sequence using a common comparison engine. Align timing and claims, then operating growth and mix, margin, reinvestment and lag, discount rate, duration and terminal economics, net assets and shares, pricing method and weights. Recompute each dependent cash schedule. Show each sequential dollar change, the remaining residual and a reverse-order check for interactions. Avoid adding this decomposition to the time/method split a second time. Where a step is impossible, identify the unallocated difference and its reason.
4. For reverse valuation freeze the case, vary one declared driver and bracket feasible values. Verify monotonicity and reprice the result. Report multiple solutions, no solution or unavailable funding explicitly. Distinguish a present-value solution, a flat month-12 price and a required total return. For a simple one-year case, target ending property equals opening price times one plus the hurdle, less interim cash carried to the end date. Adjust for claims and shares consistently. Include a two-driver sensitivity to show that the result is conditional.
5. For Opus and Astra, begin with [existing reconciliation](../../backend/app/reconciliation/independent.py) and [scenario math](../../backend/app/assessments/scenario_math.py). Where only narrative exists, retain the original and flag unreproducible arithmetic. For future explicit runs add optional typed one-year components including period, basis, units, multiplier, assets, debt, shares, scenarios, weights and adjustments. Recompute supported formulas independently. Record an unexplained residual instead of guessing a haircut.
6. The current [request validator](../../backend/app/assessments/research.py) matches an exact schema and prompt. Freeze old request definitions and pin versions at job creation before changing the [worker](../../backend/app/assessments/worker.py). Dispatch both queued and historical requests by their original version. Run independent analysts on public inputs only. Join assessments after publication. Test a queued old job during upgrade.

**Review example, synthetic USD per share.** With common weights, a present value of 80, remaining month-12 cash value of 85 and one-year market estimate of 120 produce a 40 gap. Time accounts for 5 and method for 35. If the market estimate instead values an ex-distribution share while the cash valuation includes both securities, withhold attribution until the claims match.

**Proposed UI and API.** Add a read-only pilot section below the current valuation in the stock research view and a separate cohort in [Performance](../../frontend/src/pages/Performance.tsx). Extend [API types](../../frontend/src/api/client.ts). Proposed GET endpoints are `/api/valuation-pilot/{ticker}/runs`, `/api/valuation-pilot/{ticker}/runs/{id}` and `/api/valuation-pilot/outcomes`. Return sanitized summaries, component tables, source references, status and reasons. Never return private raw packets. GET reads must never calculate a new forecast or write a grade. Show date, valuation role, operating case, units, grade eligibility and missing inputs before the price. Keep user-adjusted sensitivities transient.

## J. Register before the outcome and grade it separately

### Capture begins in A

Reuse [evidence storage](../../backend/app/accountability/store.py) with separate, versioned payload kinds for the input snapshot, calculation, comparison and outcome. Use an isolated database/session. Lock by logical run key and persist content-addressed records. Repeating identical inputs is idempotent. Append a new linked revision for changed facts, methodology or terms, including same-day updates. Preserve failed attempts with their reasons. No new assessment author, change to existing report contracts or schema migration is required for the initial offline study. If scale later requires an index table, review the actual Alembic heads in both environments and rehearse an additive migration on a disposable database first.

Register each metric definition, unit, denominator, observation rule, due period, primary scenario, peers or baseline, missing-data treatment and eligible analysis cohort **before** its first eligible forecast. Record the actual UTC seal time. A historical rerun can test machinery but cannot become a prospective observation. Default to the first eligible sealed forecast per issuer, period, method version and horizon. Analyze revisions separately. Include abstentions and unmatched cases in coverage counts.

Use [observation contracts](../../backend/app/accountability/contracts.py) for issuer, accounting basis, period, publication time and first-release provenance. Existing event submissions concern threshold probabilities. Store continuous point estimates and realized errors in a distinct pilot record. Never invent a probability from conviction or turn a conditional range into a statistical confidence interval.

| Question | Matched outcome | Baseline and metric |
| --- | --- | --- |
| Were the operations forecast correctly? | First eligible filing or release for quarters 1, 4, 8 and 12. Score underlying flows and per-share cash on the original definition. | Same quarter last year and frozen House path. Signed error, absolute dollars, margin error in percentage points and error scaled to sales when cash crosses zero. |
| Did the investment thesis hold? | Actual capex, utilization where reported, working capital, dilution and lag-adjusted operating profit. | Compare actual driver changes with the predeclared mechanism. Keep inferred metrics separate. Keep unresolved items in a separate count. |
| Did the market estimate help? | Original nominal month-12 target vs first matching close on or after the due date within seven calendar days. Require security and reference verification. | Flat quote, unchanged starting multiple when valid and legacy House on the same cohort. Report count, bias, mean and median absolute percentage error, directional hits and conditional range coverage. |
| Was the investment attractive? | Matched total return at 12 and 36 months from the first session close strictly after publication, with reinvestment convention declared. | Same-session SPY excess return, drawdown and non-overlapping counts. For FLEX use verified package returns or abstain. Never add a manual entitlement to a series that includes it. |

Keep the month-12 cash estimate as an additional diagnostic against market prices. Market prices measure trading outcomes. Estimating intrinsic value requires a separate assessment of business performance. Evaluate the underlying cash forecast directly. Use the [historical replay](../../backend/app/valuation_model/model_replay.py) for stress testing and show its selection limits. Report paired results, overlapping and non-overlapping samples, unresolved cases and withheld rates by issuer and version. Five issuers and the first few filings cannot establish statistical superiority.

### Review cadence

| Checkpoint | Evidence to inspect | Decision |
| --- | --- | --- |
| Every explicit run | Release cutoff, driver changes, missing fields, model versions, cash residuals, quoted security and benchmark receipts | Record the original result or withholding. Replaying the same packet adds no fresh observation. |
| Each new filing or verified corporate event | First-release operating surprises and which assumptions failed, with a separate revision for restatements | Keep the old forecast and register any change prospectively. Never optimize the past cases to the observed quote. |
| First complete one-year cohort and each subsequent annual review | Paired error differences, misses by cause, non-overlapping counts and coverage relative to frozen baselines | Retain, investigate or retire each method. Where samples are thin, keep research-only status and identify the missing evidence. |

### Isolation, testing and rollout

- Start with deterministic fixtures and an explicit offline runner. The future feature flag defaults off. Only enable the five pilot issuers. Even when enabled, the production judge, prompts, cache keys, target, decision, notes, sizing, independent requests and paper accounts must remain unchanged. No dependency on optional pages or untracked research configuration.
- In a disposable test database, replay the same inputs twice, reject conflicting evidence and race identical writes. Check that later filings and corrected prices cannot rewrite old receipts. Change only the subject quote and verify the intrinsic result is unchanged while market and reverse outputs can move. Change only the final forecast quarter and verify the relevant cash and value respond. Test stub periods, missing dates, unit scaling, dilution, funded losses and terminal discontinuities.
- Add `backend/tests/test_valuation_pilot_*.py` for identities, adverse cases, issuer regressions, scoring and isolation. Extend coverage around [fundamental values](../../backend/tests/test_fundamental_value.py), [financial reconciliation](../../backend/tests/test_financial_reconciliation.py), [cash budgets](../../backend/tests/test_reinvestment_cash.py), [share funding](../../backend/tests/test_equity_share_funding.py), [independent inputs](../../backend/tests/test_public_research_inputs.py), [performance](../../backend/tests/test_performance.py) and [method scores](../../backend/tests/test_fundamental_scores.py). Run `pytest -q` from `backend` with testcontainers or a throwaway PostgreSQL database. Run `npm ci` then `npm run build` from `frontend`. Inspect narrow and desktop views, empty states, stale reports and the FLEX event transition.
- Before showing the pilot, demonstrate complete arithmetic or an explicit failure for each issuer, no leakage across analysts, no changes in existing decisions, and independent replay from sealed inputs. Compare with at least one non-pilot control. Keep the pilot disabled on failure. Turn it off to remove the UI and stop additional captures while preserving prior evidence. Any later proposal to replace a House method requires its own review and prospective record.
