# NOW pilot · phases A through D

[Plan](README.md) · [Operating assumptions](companies.md) · [Technical design](engineering.md)

This is an offline research tool. It has no API endpoints, background jobs, analyst calls, decision votes or database write path. Only the baseline step connects to PostgreSQL. The remaining steps read and write private files. AMZN, MU, TSLA and FLEX are included only in the baseline. The initial NOW adapter is scoped to the September 2026 filing and the outstanding December quarter. It refuses a later quarter pending a new evidence review.

## Independent NOW forecast and analyst reconstruction

This second, December 21, 2026 review is offline. The original `now` command still uses the House projection. The new `now-independent` command works with an empty private directory. From `backend`, run the following in the backend Python environment.

```sh
PILOT="$HOME/.local/share/equity-research/now-review"
python -m app.valuation_model.pilot --directory "$PILOT" now-independent --report
```

To compare with the original material, use the directory containing the original sealed December 21 baseline. Replace `BASELINE_ID` with its digest. A new capture of later reports cannot substitute for the original.

```sh
python -m app.valuation_model.pilot --directory "$PILOT" now-independent --baseline BASELINE_ID --report
```

- [Operating model](../../backend/app/valuation_model/pilot/issuers/now_independent.py) builds the guided Q4 stub plus three calendar years from reported figures. Opening subscriptions less losses plus core, AI, new contract and incremental purchased revenue produce sales. Adjusted gross profit less adjusted costs, equity pay, purchased amortization and integration charges yields GAAP operating income. Working capital uses same-quarter balances. Each quarter must reconcile and fund all due obligations. Historical and forecast CFO have different tax and interest conventions, so the annual guide comparison remains diagnostic.
- [Valuation](../../backend/app/valuation_model/pilot/now_fundamental.py) records operating cases, FY2030–36 transition, funded perpetual growth, dated debt service, three horizons and one-variable sensitivities. The scenario paths and mature economics are underwriting judgments informed by the [Q3 release](https://investor.servicenow.com/news/news-details/2026/ServiceNow-Reports-Third-Quarter-2026-Financial-Results/default.aspx), [10-Q](https://www.sec.gov/Archives/edgar/data/1373715/000137371526000096/now-20260930.htm) and dated market risk assumptions. The model has no House or analyst inputs. The researcher had seen prior assessments. This is a retrospective exercise and does not register another prospective test.
- [Comparison](../../backend/app/valuation_model/pilot/now_comparison.py) seals the forecast first. A separate receipt references the original baseline and independent IDs. [Benchmark replay](../../backend/app/valuation_model/pilot/now_benchmark.py) reproduces the first pilot and revised assumptions on the old operating forecast. Compare the two September-ending paths before using calendar FY2029 with the analysts.
- [Report reconstruction](../../backend/app/valuation_model/pilot/now_analysts.py) checks the two reviewed report digests and the saved weights. It extracts terms from the original private texts. Changes to a report require new review. Opus supplies cash per share as an input. The underlying total cash bridge is incomplete. Published prices, prices rebuilt from the displayed terms and their differences remain separate. The attribution steps are order-dependent.
- Open the printed Markdown path. The independent and comparison JSON files contain the unrounded work. Keep all three private. The independent receipt is reproducible with or without the comparison. The original historical capture, earlier registrations, live database, recommendations and other tickers remain unchanged.

Run `python -m pytest -q tests/test_pilot_now_*.py tests/test_valuation_pilot_*.py` with only the disposable database described below. The new automated tests use public financial history and synthetic reports. Exact reconstruction of the archived analyst texts is a separate private replay.

## Run and audit

From `backend` with the backend environment installed and the intended database configured, use a new private directory outside all Git working trees. Keep it private because a baseline contains original report text, assumptions and internal research. An example for the December review follows.

```sh
PILOT="$HOME/.local/share/equity-research/now-review"
python -m app.valuation_model.pilot --directory "$PILOT" capture \
  --cutoff 2026-12-21T23:59:59+00:00
python -m app.valuation_model.pilot --directory "$PILOT" now BASELINE_ID --report
```

Replace `BASELINE_ID` with the returned digest. To use an existing dated FLEX supplement, add `--flex-compensation /path/to/FLEX.compensation.json` to capture. If absent, existing compensation safeguards apply. No raw source file is copied into the repository. A missing input for one issuer remains visible without replacing it with another issuer's data.

1. **Capture.** A fresh session sets repeatable-read, read-only isolation before selecting five issuers. The cutoff includes a time zone. Forecast content must match sealed evidence when versioned. Report selection requires event and recording time. The latest eligible House report, financial observations, closing price, SPY, disclosure excerpts and original assumptions are retained. Mutable financial and daily rows are dated reconstructions with limited vintage assurance. A missing publication, an unversioned forecast and a missing close are distinct findings. FLEX retains [the planned terms](https://investors.flex.com/news/news-details/2026/FLEX-BOARD-OF-DIRECTORS-APPROVES-SPIN-OFF-OF-AXIOM/default.aspx) and blocks a comparison crossing the [scheduled distribution](https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2026-947).
2. **Replay.** The operating packet contains only the projected amounts and rates required for calculation, fiscal schedule, forecast identity and adjustments. It excludes quotes, beta, analyst views and weights. Saved House growth assumptions may reflect market expectations. A new cash path is calculated for every case. The code seals this calculation before reading comparison prices. Replaying unchanged inputs with the same code returns the same IDs. Changed code or inputs produce a new calculation. The baseline ID links back to the original market information and never enters the pricing equations.
3. **Inspect.** Open the returned Markdown path. Each record lives under its digest as a JSON file. The calculation includes source links, the historical tie, raw operating assumptions, quarterly cash and funding ledgers, annual maturity path, individual discounted flows and stress values. The comparison contains the saved market and equity DCF cases, conditional reverse solutions and a separate issuance check. The original files stay intact on replay. Receipt checks detect unintended changes but are not digital signatures.
4. **Register once for live research.** Supply `--register` to the NOW command before the first forecast quarter ends to record pending future operating outcomes. The actual seal time governs eligibility, never the historical valuation date. Registration checks the NOW calculation version, status, date, forecast identity, content hash and operating packet against the sealed baseline. All twelve registration rows must match the calculated base case, even though only four are scored. Only revenue, GAAP operating income and cash after capex and stock compensation at quarters 1, 4, 8 and 12 qualify. Prior-year comparisons are retained when available. Historical prices remain diagnostic. No recurring grader runs in this phase. If several revisions exist, the first eligible registration is the primary cohort.
5. **Stop.** There is no production switch to enable or disable. Preserve receipts for review. Continue to phases E–H only after the NOW review.

## How to interpret the estimates

**Arithmetic.** The quarterly ledger computes operating and cash-statement routes, validates signs and precision, and requires a funded plan. A derived CFO is an arithmetic cross-check. It cannot independently verify the assumptions. Historical Q3 CFO comes directly from the [company release](https://investor.servicenow.com/news/news-details/2026/ServiceNow-Reports-Third-Quarter-2026-Financial-Results/default.aspx). The annual guidance bridge uses unadjusted 37% operating cash less 3% capex. It does not use the acquisition-adjusted 36% FCF measure. The year-to-date amounts and capex pattern reuse the existing cash planner. Only base Q4 uses the guide. The required change to Q4 collections is shown and unwinds in Q1. A separate seasonal calculation removes that adjustment.

**Pricing basis.** The pilot discounts equity cash with taxes, investment and financing explicitly scheduled. Fixed shares assume equivalent cash pay. A separate illustration restores stock compensation and simulates vesting with and without affordable repurchases. A period-end legal count, a weighted EPS divisor and a forecast share count are different objects. The primary valuation uses the Q3 diluted EPS denominator. Operating leases stay in costs. Debt service already in cash is never subtracted from equity a second time. Operating flows accrue uniformly in partial quarters. The model retains pre-horizon cash at zero incremental yield, carries contractual payments on their assumed dates and includes surplus liquidity at each valuation date. Month 12 includes remaining operations and the rolled balance. Neither horizon predicts the observed market price.

**Funding after quarter 12.** The reconstructed owner model and its revised comparison carry closing cash through the transition. Cash accrues uniformly within each year. The model checks the reserve at debt payment dates and year ends. After the explicit forecast, remaining contractual service must fit within retained cash without drawing on the terminal value. A breach withholds the path. The cash check leaves the discounted debt deductions unchanged.

**Temporary pay stress.** The extra percentage point of equity compensation affects the first twelve quarters, including their tax effects. The year-four cash margin excludes that temporary increase. Permanent operating cost assumptions still carry forward.

**Key hypotheses.** These are explicit analyst assumptions, subject to challenge. The 10% nominal equity hurdle is a round required return used to test the recurring software franchise after integration and competition risk. It is not an empirical cost-of-equity estimate. The comparison repeats pricing at the legacy equity discount rate. Discount contractual debt service separately at 5%, near the effective rates on the new notes. Terminal growth is 3% and cash tax is 24%. The calendar and share data use the [Q3 10-Q](https://www.sec.gov/Archives/edgar/data/1373715/000137371526000096/now-20260930.htm).

| Assumption | Bear | Base | Bull |
|---|---:|---:|---:|
| Annual renewal proxy | 95% | 98% | 99% |
| Expansion on renewed subscriptions | 7% | 10% | 12% |
| New deal spending as a share of sales for 12 quarters | 2.5% | 1.5% | 1.0% |
| Extra years at third-year growth before fade | 0 | 1 | 2 |
| Mature operating margin | 15% | 22% | 28% |
| Net reinvestment as a share of mature sales | 1.40% | 0.72% | 0.28% |
| Mature owner cash margin | 10% | 16% | 21% |

The bear assumes pricing pressure, smaller expansion and continued acquisition needs. Base assumes mix and operating leverage, some integration savings and renewal near the last filing. Bull requires strong pricing, fewer purchased capabilities and greater scale benefits. Maturity year is the original case's named assumption. The first three years are fully explicit. Year three cash is normalized before the fade by moving the remaining scheduled financing into its own cash stream. Net mature investment must cover continuing acquisition needs and replacement capital after noncash charges and changes in working capital. The aggregate allowance is a major uncertainty. No second terminal retention charge applies.

**What remains inferred.**

- The subscription bridge uses constant reported-dollar relationships without a separate FX path. Prior subscription sales come from the [2025 Q4 release](https://investor.servicenow.com/news/news-details/2026/ServiceNow-Reports-Fourth-Quarter-and-Full-Year-2025-Financial-Results-Board-of-Directors-Authorizes-Additional-5B-for-Share-Repurchase-Program/default.aspx), [Q2 10-Q](https://www.sec.gov/Archives/edgar/data/1373715/000137371526000076/now-20260630.htm) and Q3 release. Renewal is an ACV proxy. Net new customer contributions are required residuals, not independently observed new wins. The current contracted backlog is allocated by sales within the first four quarters. Allocate 45% of the remaining balance to each of years two and three for a coverage test. Never add backlog to sales. Services retain Q3 revenue mix. Sales, research and administration retain Q3 relative expense weights. Integration and cloud costs sit within consolidated margins.
- Receivables, deferred revenue and commissions scale with same-quarter sales. Other net working capital stays flat. Negative reinvestment can arise from customer funding or amortization. Suppress return ratios with nonpositive denominators. An alternative holds deferred revenue flat year over year after year one. Interest income uses $69M in the first quarter and a $45M quarterly approximation thereafter, removed after tax before adding liquid assets. A 4% depreciation assumption approximates Q3 equipment depreciation. Note 6 supplies acquired amortization, spread evenly within full fiscal years. One stress removes its tax benefit at transition.
- Already-paid Armis and Veza consideration is excluded from future purchases. Financing remains. A 6× acquired annual recurring revenue assumption determines the cohort bought each quarter. Recognition begins the following quarter. No-deal stress removes that revenue and its proportional EBIT contribution. Existing customers from prior acquisitions are already within the consolidated starting point. Public data cannot isolate all their organic growth. Disclosed infrastructure commitments are assumed inside operating and capital budgets. A permanent additional 1% compute cost tests undercoverage without automatically charging contracted spending twice.
- September liquidity includes cash and marketable securities at reported value. The $1.5B reserve is an assumed liquidity buffer. The pilot excludes strategic stakes. The commercial paper redemption date is a proxy from the weighted remaining term. Verify actual rollover and availability of funds. The model discharges every reported note at face, assumes a usable interest tax shield and discounts future obligations through 2056. No new debt or discretionary distribution is assumed. The three-year issuance check repeats nine-month vesting and excludes still-unvested claims. It is a sensitivity only.

## Validation and scope

Run `python -m pytest -q tests/test_valuation_pilot_*.py` from `backend` with the usual isolated PostgreSQL test infrastructure. Synthetic forecasts exercise real public historical balances. Tests cover as-of selection, tampering, future evidence, stale or split shares, event blocks, guidance, ledger identities, debt shortfalls, post-quarter growth, rate and terminal tests, reverse repricing, last-quarter sensitivity, quote independence, comparisons and offline replay. The full application test suite remains the regression check.

The price-independent calculation can disagree with the generic DCF or the trading multiple. A comparison at a common rate controls one variable. The separate first-year enterprise cash bridge explains operating cash differences over the matched window. Neither is a complete attribution of every dollar of a valuation gap. The broader comparison UI and observed performance review are later phases.
