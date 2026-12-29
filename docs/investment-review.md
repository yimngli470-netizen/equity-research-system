# Reviewing research and paper results

Open [Track Record](http://localhost:3000/track-record) to inspect published opinions and
[Technical](http://localhost:3000/track-record#technical) to inspect simulated accounts.
Opening either view reads saved data and makes no analyst calls.

Use [Fundamentals](http://localhost:3000/track-record#fundamentals) for ratings and
price targets across companies. Older bookmarks to `#forecasts` open this view with
their filters preserved. Under **All coverage**, clear the ticker and expand **Event
forecasts** for the separate probability study. The house still saves its reasons
and what would invalidate them. The old thesis and quarterly EPS grading stopped,
so their archived scores no longer appear on Track Record.

## What a DCF can tell you

For a fully weighted DCF, the future value discounts the cash flows remaining at
the stated horizon. The judge weights the business cases. Neither step estimates
how quickly the market will converge, the probability of losing money, or the
return from selling short. Legacy forecasts retain their original labels and
horizon for scoring.

On the current stock page, open **What would move the share price?** when available.
This reads the saved, funded base case and uses two consecutive 12-month GAAP EPS
windows. Each is prorated by days using the existing earnings calculator.

* Reference close divided by first-window EPS gives the starting forward P/E.
* The same close divided by second-window EPS gives the multiple for a flat
  price at the horizon, before dividends. Base DCF divided by second-window EPS
  gives the multiple consistent with the base valuation.
* Starting P/E times second-window EPS isolates the effect of forecast earnings
  if the multiple stays constant. This assumes no change in the multiple and has
  no assigned likelihood. All figures depend on the same earnings path.
* For compatible peer baskets, the largest contribution to earnings yield is
  the largest weight times EPS divided by price, divided by the sum of those
  products. A single stock can dominate even with similar investment weights.

The comparison requires complete positive earnings windows, three DCF cases,
matching dates and a reproducible weighted value. It never substitutes current
data into the dated analyst packet or changes a score.

## Conditional 12-month forecasts

The stock brief and portfolio separate the 1–3 year ownership opinion, the
entry decision, the conditional price and the approved weighted target. Open
**Base case assumptions** for the bear and bull cases, the key condition and
the next evidence to check. A conditional price answers what one operating
path and pricing method imply. It carries no scenario probabilities. A range
shows two other cases and has no statistical coverage guarantee.

The same rule runs for every company after the decision and reconciliation.
Use the reviewed market multiple for each of the three cases. If the primary
model is DCF, a separately reviewed, complete and ordered P/E or P/S check
can supply the market sensitivity. Never average the methods. When only an
intrinsic or specialist model qualifies, display **conditional valuation**.
Missing cases, failed financial checks, unresolved funding calculations and
unmatched documents or share bases leave the field blank. Explicitly modeled
external financing can qualify as a condition. It remains hypothetical.

* **Low** applies when the judge declines to weight complete cases, a
  comparison is unavailable or materially conflicts, or evidence needs a
  separate check. The existing materiality test flags a 35% difference
  relative to the lower estimate or prices at least 10% on opposite sides
  of the report close.
* **Moderate** requires accepted cases with a supporting comparison and no
  such warning. These labels reflect assumption support. There is no
  calibrated success probability or high-confidence category.

A fresh publication records the conditional estimate in its own House
receipt. The forecast cannot create an approved target, an entry, a paper
order or a target grade. An older current report may show a **reconstructed**
estimate when the saved evidence still matches exactly. History and Track
Record show only forecasts recorded at publication. The separate DCF preview
below still uses weighted cash-flow paths.

### Conditional prices at 12 and 36 months

The **Preview** on a current stock page is a sensitivity test on the dated
valuation. The close and the valuation day may differ. The horizon starts on
the valuation day. The original target, ownership assessment, entry rules,
analyst prompts and performance score stay separate. No procedure estimates
the probability of a change in market pricing yet.

1. Require a matching reviewed, funded, GAAP equity DCF with three cases and
   no unresolved method conflict. Check the dated close, earnings, share
   counts, cash distributions and discounting against the saved calculation.
   Reproduce the weighted 12-month DCF from cent-rounded case prices. Withhold
   the sensitivity if these tests fail.
2. Fit one annual discount rate that values **base** cash flows at the saved
   close. Hold each case's original perpetual growth rate fixed. A different
   growth or reinvestment path could explain the same close. The fitted rate
   is conditional on this particular model.
3. At each horizon remove elapsed cash pro rata. Discount the remaining
   distributions per share and terminal value back to that horizon, using
   actual days divided by 365.25. Use three rates for each business case.
   The first keeps the fitted rate. The second takes the arithmetic midpoint
   of the fitted and house rates. The third uses the house cost of equity.
   The midpoint is illustrative. Each column reuses the original business
   weights. There is no averaging across rates. The steady-rate calculation
   mechanically rolls the same cash flows forward.
4. Solve again for the base discount rate that keeps the price flat. Compare
   with the flat-price forward P/E. Forward EPS uses the following 12 months
   of funded GAAP earnings. After the twelve explicit quarters it uses
   prorated annual net income and frozen diluted shares. The 36-month multiple
   depends on this extrapolation. Price changes exclude dividends and trading
   costs. Modeled distributable cash is not a forecast of dividends.

For new eligible publications, the history reader uses the house report's
own calculation. The private evidence receipt stores the exact per-share
inputs under `market_calculation` for offline replay via
`app.valuation_model.market_outlook.calculate`. Unsupported reports receive
a withheld receipt. Older publications remain untouched. Keep these cases
unscored until a pricing rule with a testable mechanism and a benchmark is
registered prospectively.

## Reinvestment cash plans

For an explicit reinvestment forecast the calculator preserves the analyst's
original paths. It builds a separate cash ledger for each of the three cases.

* With two or three complete sets of consecutive filed quarters, use the
  issuer's median operating cash and gross purchase margins for each fiscal
  quarter. Scale each set of four forecasts to conserve the original dollar
  budget. When the history is insufficient or its median margins are
  nonpositive, keep the flat input for that measure.
* Use explicit fiscal-year US dollar guidance from the captured SEC exhibits.
  Reconcile the midpoint with matching filed year-to-date amounts and allocate
  the remainder only to the guided quarters. A quoted estimate is approximate.
  Cash capex means gross purchases in this model. Issuer cash-flow definitions
  may deduct sale proceeds or incentives. Missing statements or contradictory
  amounts can block the bridge. Unsupported language is left unpriced by the
  guidance parser, with the original forecast budget available for review.
* A dated liquidity package must match the listing, period, filed cash, original
  forecast and review dates. Check its original forecast hash and cash path before
  applying the financing terms to a newer forecast on the same statements.
  Recompute every cash flow. With no package, the legacy reserve stress and its
  publication restriction remain in force.
* The financed path makes 10% of cash and 80% of securities available. It models
  the note net of issuance and hedge costs. A supplier facility can fund up to
  half the stated capacity at an assumed 6%, subject to dates and equipment
  spending. The last eligible purchase can preserve cash for later obligations.
  Draws repay in five years. No-facility and higher-rate tests show dependence
  on those assumptions. Eligibility, floating rates, future stock prices and
  hedge performance remain uncertain.
* Keep explicit cash for reinvestment. Model stock compensation as dilution
  without buybacks. Existing debt is assumed to roll over and forecast operating
  cash includes its servicing. Incremental coupon and loan interest are cash
  costs. At maturity repay face in cash and recognize net conversion shares at
  the reference price, with a separate above-cap example. After the explicit
  forecast, accrue annual operating cash evenly to payment dates. Release cash
  above restored liquidity and remaining principal. Require a clean terminal
  year after settlement. Any residual shortfall blocks that DCF.
* Calculate the company's own post-filing trailing P/E independently, using the
  twelve months of forecast GAAP profit ending at the target date and diluted
  shares without buybacks. This comparison assumes the earnings forecast as
  supplied. A DCF failure can leave an unweighted P/E estimate visible.
  Reconciliation failures and stale results suppress that estimate. Only
  complete, ordered and approved cases can support an official weighted price.
  Large method disagreements continue to defer entry.

## Specialist research checks

When the stock lacks a publishable target, the brief can show a separate, dated
example. Python reads a private, reviewed snapshot from
`backend/config/research/specialist-inputs/<ticker>.check.json`. The
stock view requests the historical example. For a reinvestment company the
calculator can also verify that file together with its matching capital
disclosures, under the separate rules above. The date on the example and its reference
close remain fixed until a new snapshot is reviewed. These calculations have no
connection to an order path, signal, eligible universe or recorded target.

* Bank common equity excludes preferred capital. Inverting a steady-state
  residual income model gives required ROE = growth + price/book × (equity cost − growth).
* The property check removes the specified net disposition gains and the share
  compensation addback from trailing AFFO. The denominator includes matching
  common shares and units. The growth test assumes full distribution of that cash.
* The utility check estimates regulated equity from trailing segment earnings
  and allowed ROE, subtracts the equity required to fund growth and discounts the
  residual distributions. The remainder of the price belongs to the other operations.
* The liquidity check replays 12 quarters of operating cash less cash capex. The
  financing and securities tests are optimistic capacity bounds before servicing
  costs. The treasury check reconciles purchases to net inventory at constant
  issued shares. Neither is a substitute for an audited forecast of funding or dilution.

The cost and growth assumptions are illustrative. See `research_checks.py` for
input types and `test_research_checks.py` for examples and identities.

## Read an investment call

1. Choose the portfolio or all coverage, a checkpoint and the history to examine. The
   portfolio filter uses today's membership, including when reviewing older calls. It
   cannot reconstruct a portfolio held at the time.
2. Expand a row to see the original rationale, dated target, quoted price and required
   return where supplied. An analyst may use a newer price than the shared reference.
   Check the target date before comparing models. The standard house valuation is a
   one-year estimate. Independent reports retain their original three-year call.
   New requests also ask for a separate one-year opinion and its decisive assumption.
3. Check **Evidence or share basis** first. A missing price estimate is different from
   zero upside. Some issued Holds reflect a verification failure. Check whether the
   business thesis, entry timing or a data check drove the decision.
4. Use **Rating misses** to compare stock and SPY returns over the same window. Read
   the original reasoning before viewing subsequent disclosures and any later opinion.
   The filing comparison uses the current database, which can include corrections. A
   change in reported EPS alone cannot identify the cause of a price move.

## Ownership and entry

For the 1–3 year policy, **Ownership thesis** shows the judge’s view before the final
checks. **New entry** describes the issued decision after those checks. A positive
thesis can coexist with Wait because of valuation, risk or timing. For new decisions
from December 13, 2026, a Buy or Strong Buy also requires a reviewed, reconciled
house target with positive price upside against the same quote. There is no extra
percentage hurdle. The approved one-year target and the multi-year thesis answer
different questions. A fully priced but unattractive entry can remain a Hold.

**Needs review** defers action when the original adjusted EPS comparison lacks
verification, valuation arithmetic fails or an otherwise positive entry lacks a
supported valuation. The latter preserves the positive ownership thesis. Position
sizing is skipped for deferrals. Older reports can contain an unpriced Buy.
The live stock and portfolio views flag a dated Buy when its matching valuation
is missing, stale or unsupported. Historical decisions and their scores keep the
originally published values.

The adjusted EPS check distinguishes a hypothetical earnings level from a
reported change in earnings. A decline in cash conversion in the same sentence
does not establish an EPS decline. Reported growth can be verified against one
dated, unambiguous issuer row with comparable quarterly adjusted EPS columns.
Any quoted amounts must agree in order, and the printed year-over-year growth
must be consistent with rounding. A new decision can recheck a previously
flagged claim only if the original evidence fingerprint still matches. Other
review reasons, including valuation disagreements, remain in force.

A single valuation denominator can occur in a sentence about a change in
cash flow or a price decline. The Python checker records those mentions in
`adjusted_eps_context` when the scope is clear. It does not certify the
estimate. A historical change, a quoted pair or a rate still requires evidence.
For a labelled quarter containing year-over-year and sequential changes, the
test compares the stated amounts, direction, periods and stated rate with
the matching year-over-year row. There is no second AI verification call.

The history filter isolates these deferrals. The headline and matched results
retain all originally issued ratings under the existing score rules, including
precautionary Holds. A separate house score excludes these deferrals and shows
the remaining number of graded opinions. Price targets are evaluated independently.
Older decisions without separate ownership and entry records retain their original labels.

The shared API supplies `house_view` on stock decisions, detailed assessment reports
and Track Record rows. The dashboard and stock page consume it directly. Installations
that also have the optional Company Research portfolio table can use the
[page adapters](house-view-optional-pages.patch). These changes are already applied
on the local research installation. The main checkout works independently of them.

## Read a company's assessments

On a stock page, **Independent AI assessments** shows the published Opus, Astra
and house views from the selected run. Open a card to read its report. When
multiple runs have published research, use **History** to switch dates. Each
date stands alone. A missing analyst stays absent even if an older run contains
a report from that analyst. The archive API retains unsuccessful attempts and
original evidence for investigation, outside the reading view.

[Material disagreements](http://localhost:3000/track-record#disagreements) is a
top-level tab in Track Record. Each entry opens the exact research run, so a
later forecast cannot replace the assessment that triggered the comparison.

## Compare like horizons

**12m** measures performance a year after an original call. **12m outlooks** selects
the independent one-year ratings and dated prices from the same research runs as
the house decisions. The house rating remains its entry decision. A single request
to each independent analyst asks both questions. The analyst can withhold a target.
The annual comparison starts with the first recorded request for a one-year outlook,
including failed requests. Earlier reports stay in regular history. The API query
is `/api/track-record/performance?months=12&annual=true`.

Use **Material disagreements** in Track Record or read the weekly coordinator output.
A comparison requires published calls from one run with dates at most seven days
apart. The flag appears for opposing buy and reduce/sell calls, a higher price at
least 35% above the lower one, or estimates on opposite sides of the reference
close by at least 10% each. These are review thresholds chosen for visibility.
Analysts work independently. Their disputes cannot change the house decision.

For a material difference between the two base house calculations, inspect the
selected reference, the lowest and highest scenario prices across both methods,
and the company-specific assumption. The interval shows sensitivities and carries
no statistical confidence level. New exposure is deferred. A verified impairment
of the business can still support an exit. The judge can weight reviewed cases
within a method. The methods themselves are never averaged in new calculations.

### Filed cash flows and fiscal calendars

Quarterly cash flow, capex, repurchases and stock compensation use cumulative
filing contexts matched to the fiscal start and actual quarter ends. A
standalone amount in a later quarter cannot replace Q1. Adjacent cumulative
amounts must use the same concept. A conflicting discrete disclosure from
the same filing leaves the amount unresolved.

A company reporting three 12-week quarters can close its year with a 16-
or 17-week quarter. The annual residual requires contiguous periods starting
on the annual start date. The forecast check and historical valuation windows
require consecutive fiscal labels and the corresponding week lengths.
Projected dates remain approximate three-month intervals. A future statement
refresh updates the calculation inputs without editing original reports.

### What drives the gap?

Open **Track Record → Material disagreements**. The compact view names the
run and the competing estimates. Expand a comparison for the assumptions
and the next observation that could change the conclusion.

* The existing house judge receives the actual scenario prices and the
  dated sensitivity tests. It can name a business driver and an observable
  test. The result is saved only against the packet it reviewed.
* Independent authors see their own question and evidence. They can
  describe the most important assumption and a falsification test in their
  original report. Python assembles a comparison after publication. Older
  reports may show a valuation passage or a scenario from that report.
  Missing explanations stay missing. A flagged share distribution stops
  return comparisons until the entitlement is understood.
* When both independent analysts use weighted scenarios on the same dated
  quote, Python splits their three-year gap into weighted gains and losses
  relative to that quote. Each model keeps its own case definitions. If the
  weighted price cannot be reproduced, the comparison omits this attribution.
* When a cyclical P/E uses the same margin on both sides, that margin
  cancels. The comparison shows the equivalent sales multiple and revenue
  needed for a flat 12-month share price. A matching last filing also
  allows a sensitivity holding sales at the trailing level.
* Python reconciles the original base cash flows to the original present
  value, then solves for constant annual earnings growth after year three
  that would support the dated market price. The first three years, share
  path, cash conversion, discount rate and terminal growth stay fixed.
  Growth can require additional investment. This test neither estimates
  its cost nor identifies a unique set of market expectations.
* Historical detail is recovered only from the saved run or a matching
  calculator record. Tests on margins and cash flows never replace a target.

The house scorecard also groups dated 12-month base-case estimates by model
version, policy, business profile, pairing and deferral status. Both methods
in a pair use the same due-date close and eligibility checks. Unpaired
estimates and missing or suspect closes cannot establish a winner. The
scorecard measures base-case error separately from the weighted house target.

## Set house methods privately

The backend reads the ignored file `backend/config/valuation-routes.private.json`
from the running installation. Each entry specifies a supported profile and the
question to resolve for that company. A fictional example follows.

```json
{
  "EXAMPLE": {
    "profile": "reinvestment",
    "driver": "Test revenue per unit of new capacity, utilization and the replacement budget."
  }
}
```

| Profile | Preferred model | Check |
| --- | --- | --- |
| reinvestment | DCF with operating cash and capex budgets | Own trailing P/E |
| franchise | DCF with an explicit growth duration | Own trailing P/E |
| subscription | DCF with funded shares and dilution | Own trailing P/S at comparable operating margins |
| earnings | Comparable forward P/E | Equity DCF |
| structural | Multi-stage DCF | Economically matched forward P/E, then own trailing P/E |
| equipment | Through-cycle DCF | Mid-cycle P/E |
| cycle | Mid-cycle P/E | Cycle DCF |
| bank | Residual income per share | Compare against discounted distributions, research only |
| foreign listing | Normalized earnings, growth and payout | Translate to the listing currency once, research only |
| fund | Holdings and currency shocks on NAV | Check sponsor price, separate income, research only |

New names without an assignment use the general economic policy. Changing an
assignment changes the forecast cache key. The original research history stays
intact. Historical multiples need at least eight post-filing samples spanning 700
days, with the newest within 180 days. Reconstructed accounting history may reflect
restatements. An unsupported multiple cannot determine the target. A valid cash-flow
method can then price all three scenarios. An incomplete reinvestment budget falls
back to documented historical conversion when supported. Cash-funded share
repurchases use the same budget as the valuation.

For structural growth, apply the case-specific revenue growth rate after
year three to that year's sales, then apply the sustainable net margin at
maturity. Both require explicit evidence. For cyclical and equipment
companies, bring each projected year's sales to the maturity date at the
stable growth rate and average the three. Earnings transition from the
explicit path to that scale at the sustainable margin. For the multiple,
apply the same historical margin to historical and projected sales.
It cancels mathematically, so this is economically a historical price to
sales check. The two models share sales assumptions.

The forward peer multiple is the P/E of one dollar invested in the eligible
peers at their normalized economic similarity weights. Divide one by the
weighted average of peer EPS divided by peer price. Use those same weights
for growth and margin comparisons. This avoids switching from one company's
entire P/E to another's as a weight crosses 50%. Low multiples have more
influence on this calculation. Small peer sets still warrant caution. The
judge receives each constituent, underlying dates and economics. Previous
weighted-median calculations remain in their own dated records.

A missing share-compensation field cannot be valued at zero. The optional
dated compensation supplement can use two annual checks against the issuer's
equity statement and expense note, plus same-filing quarterly changes,
where the standard annual cash-flow tag is absent. A direct observation
must match. The supplement is private, dated, hashed and confined to the
calculation. When newer filings arrive, check the evidence again.

On a temporary SEC connection failure, the pipeline retries the statement read once.
A conflict in the financials stops that path. The next full run checks the sources
again. For a persistent extraction problem or missing model, review the dated
source and fix the importer or model with regression tests. For a business
disagreement, test an alternative assumption separately before changing the
private instructions for a future run. No website edits are needed.

The [optional page adapters](outlook-optional-pages.patch) extend installations
that already have the Company Research portfolio table and earlier house-view
adapters. The stock assessment reader ships with the application. The local
installation includes these changes. Keep private assignments, holdings and
research evidence outside version control.

## Interpret the rates

| Measure | Calculation |
| --- | --- |
| 3, 6, 12 or 36 month rating | Adjusted stock return minus adjusted SPY return from the first session close strictly after publication to the first close on or after the checkpoint. Buy requires over +5 percentage points, Reduce or Sell below −5, Hold the band in between. Strong ratings share their direction. |
| Target hit | Absolute difference between the forecast and the actual nominal close divided by the actual close, at most 10%. Use the target’s own due date or the next session. |
| Direction | Do the target and subsequent price imply the same direction relative to the saved reference? A flat target provides no direction. |
| Matched calls | Only complete three-way ratings on the same run with the same market entry and exit. |
| Non-overlapping calls | Keep the first graded call per analyst and ticker. Skip later calls that enter before or on its exit date, then repeat. |

The thresholds are evaluation conventions. They are independent of the analysts’ own
return requirements. A profitable holding can lag SPY. A correct three-month rating can
coexist with a missed long-term price target. Check the sample size and the three
constant-rating comparisons alongside the hit rate. Repeated dates, shared market
conditions and common inputs limit independence even after removing overlap.

Only matured calls with usable prices count. Missing observations, uncertain share
basis, undated targets and possible distributions can leave grades open. A rating and
its target can have different denominators. Earlier daily records retain at most one
house call per day. The Astra 6.3 filter isolates runs with the current independent model.
The separate older filings-only assessments keep their own model identity.

The visible page refreshes approximately once per minute. With the daily data job
enabled, a weekday price refresh at 17:30 New York time updates SPY and evaluated names.
Use the displayed settled date and actual matched observation dates to check freshness.
This is end-of-day measurement. Provider revisions can change reconstructed returns.

## Why a house price is missing

The stock page and dated assessment explain why the price is withheld and what
the next full review needs. A judge can reject an entire scenario range. In that
case the displayed assumptions are diagnostic and carry no assigned odds.
A failed financial check, missing specialist inputs and a stale valuation each
have different explanations. No manual sign-off is required. An older daily
calculation may only use a review trigger from a unique matching ticker, date,
scenario packet and issue list. A dated report always uses its own evidence.

**Independent scenario math.** Both analysts can return a 36-month distribution
with distinct named outcomes, nonnegative USD prices per listed share and
percentage probabilities totaling 100. Python computes the mean in decimal
arithmetic and rounds once to cents. It becomes the published price only when
the analyst chooses the weighted basis. A discretionary target remains separate.
Invalid weighted cases withhold that price and retain the report and one-year
outlook. Receipts replay the calculation. Historical reports are unchanged.

**Specialist checks.** These are dated comparisons only. They cannot approve a
target, a rating or a position. Bank common book value must reconcile a filed
balance sheet with the issuer's reported period-end common shares and book value.
The implied sustained ROE assumes unchanged book value, full payout and a 10%
cost of equity solely as a sensitivity. See the [residual income model](https://www.cfainstitute.org/insights/professional-learning/refresher-readings/2026/residual-income-valuation).

For a foreign listing, set the non-USD statement currency in the local route's
`reporting_currency` field. Supply an ignored, dated
`backend/config/research/specialist-inputs/<TICKER>.json` matching the
`Foreign` or `Fund` schema in `app/valuation_model/specialist.py`. Foreign
checks total four reported EPS observations on a common basis, apply the
listing ratio and translate at the dated reference exchange rate. A fund uses
a sponsor price matched to a stored close and same-day NAV. The weights have
their own date. References older than 31 days are withheld. These files are
maintained outside Git and do not refresh automatically. Current reference
checks never fill in an older report or its return history.

**Specialist scenarios.** An optional private file named
`<TICKER>.outlook.json` next to the input files supplies dated assumptions for
`app/valuation_model/specialist_models.py`. Inspect the bear, base and bull
estimates as alternatives with no assigned probabilities. A fund whose NAV
predates the latest closing price is a historical illustration. A missing or
expired plan cannot replace a published forecast. A stale reference or a failed
calculation never grants permission to enter a position.

**Calculator tests.** The stock page can show a dated, unweighted 12-month
sensitivity in the research details. The private `<TICKER>.trial.json` and
`<TICKER>.reconciled.json` must agree on their hash, inputs and displayed
calculations. A newer report, changed statement period or age over 30 days hides
the test. It cannot enter forecast history, position sizing or performance scores.

For missing quarterly diluted EPS, the importer recognizes two specific GAAP
quarterly statement layouts. It checks period, unit scale, revenue, net income,
diluted shares and EPS before supplementing the forecast packet. It preserves
the original financial row. An unlinked note is kept apart from guidance evidence.
Each required guidance item still needs a supported citation.

A reinvestment stress case may draw up to 10% of recently filed cash as a
sensitivity. Operating shortfalls remain in the cash flows. The balance must
be restored before the final forecast year, ahead of buybacks. This ceiling is
a modeling assumption. Any draw blocks publication pending a liquidity review.

**Portfolio risk.** The book uses all positions at the same closing date and
cash when actual quantities are available. Otherwise a complete set of
estimated equity weights may be used, excluding cash. The 20% shocks hold
every other price fixed. The 63-session comparison applies the current mix
once at the start of the window and assumes zero interest on cash. The
calculation requires all 64 matching adjusted closes, including SPY.
It illustrates sensitivity and opportunity cost. It cannot measure the
owner's actual past returns. Neither these estimates nor correlations feed sizing.

The heading links to each holding with a triggered thesis risk or an active
warning in the most recent evaluation. A triggered risk takes precedence.
A missing warning does not confirm that the company has been evaluated.

## Testing the link between fundamentals and technical entries

The read-only entry study v1 begins with the December 14, 2026 paper 010
review. Can a prior positive house assessment improve realized dollar profit
on the same technical calls? Use only the latest eligible house run and report
recorded before the review day starts in New York. Require a published Buy or
Strong Buy from the preceding 35 days with a positive 1–3 year thesis, a
matching reconciled valuation above its dated price and no material disagreement.
A newer unsuccessful review cannot be replaced by an older success. Show missing
evidence separately from contrary assessments. The coverage line uses the same
cutoff across the entire registered stock universe for the latest review, or
the first scheduled review while the ledger is empty.

Apply this rule to the original AI paper entries. Keep original sizes, costs,
distributions and exits. A skipped trade contributes zero, with no replacement,
interest or reinvestment. Count realized outcomes only after matching closed
trades and reconciling the ledger total. The two results use different capital
and exposure. This diagnostic cannot measure an executable portfolio's return.

Separate prospective accounts now measure actual paper capital constraints.
Independent forward validation, matched-exposure tests and evidence across
market conditions remain future work before any consideration of live capital.
No part of this study sends orders.

## Record a review

Full pipeline requests on an individual company or in a batch link the house conclusion,
Opus and GPT-6.3 Astra to a run ID. New independent requests use `public-ticker-v1`.
Each fresh session receives the US ticker, date, horizons, common question and
answer format. Each analyst identifies the security, looks up the quote and selects
its own public sources. The queue reads only run ID, date and ticker after filtering
for eligible work. The model sees no internal run ID, saved prices, financial rows,
issuer excerpts, portfolio weights, previous answers, House outputs or other analyst's work.

The local snapshot remains available for House inputs and later scorekeeping.
Earlier requests retain their exact starting packets. Retries preserve the recorded
request. Replay checks each version against its own input contract. A mismatched
stored request cannot silently replace a fresh assignment.

The local worker checks the research session and allowed tools before accepting
a response. A failed tool check means there is no verified report. It carries
no investment opinion. After the call, the app records the analyst's own verdict
and dated targets. Python computes a scenario mean only if the analyst chooses
that basis for its target. Later financial checks can flag a discrepancy without
voting on the recommendation.

Full house runs skip the news agent. Editorial text and news scores are
excluded from the debate, its cache keys and new scores. The sentiment field now
measures industry indicators and cycle position. Earlier cached debate and valuation
reports do not qualify for reuse under this policy. Standalone news requests remain
available. The house still receives numerical revenue and earnings consensus.
Broker price targets are for comparison outside the valuation prompt.
A quiet data refresh does not issue a fresh opinion. Attempts, source snapshots and
publications live in the research database. Read them through
`/api/independent-assessments/{ticker}/runs` and `/api/track-record/performance`.

For the subscription workflow, run the development backend with its Claude subscription
and the assessment migration applied. On the signed-in Mac, install the on-demand
worker using `python3 scripts/install_astra_worker.py` when its queue is idle. Mount
`~/Library/Application Support/EquityResearch/Astra/queue` into the backend and set
`ALPHABET_ASTRA_QUEUE` to the container path of that mount. The historical variable
name also applies to company-wide research. Keep credentials and raw receipts local.

The installer stages the host and its independent web validator without importing Arena code.
Only independent research accepts the client's paired `exec` and `wait` events around
web searches. A search can start in one call and finish in a later wait. Only
completed searches count. The worker rejects unrelated tools and unfinished
calls. Wrapped requests leave a local `web-events.json` receipt with the event
stream hash and validation status. The filings and technical paper runners keep
their strict tool-free policy. Installing a worker never replays earlier jobs.

Run the worker regression tests offline with
`python3 scripts/test_astra_research_worker.py`.

For an audit in pairs, supply the portfolio symbols in order on the first line and
save the printed ID and symbol order privately before starting the coordinator.

```sh
tickers=( FIRST_SYMBOL SECOND_SYMBOL )
REVIEW_ID=$(python3 -c 'import uuid; print(uuid.uuid4())')
printf '%s\n' "$REVIEW_ID"
docker compose exec -T backend python -m app.pipeline.portfolio_review --id "$REVIEW_ID" "${tickers[@]}"
```

Replace the sample symbols before running these commands in zsh or Bash. The coordinator
can wait through quota resets.
Resume an interrupted coordinator with the same ID and list only after checking that
the original process has stopped. For a corrected input set use a fresh ID. Preserve
the original to distinguish data repair from a changed thesis. Rebuild the local
HTML audit from stored reports without any inference using
`docker compose exec -T backend python -m app.assessments.portfolio_audit "$REVIEW_ID" "${tickers[@]}"`.
Keep the database, queue and private files under `backend/config/research` out of Git.

## Rotate the portfolio over four weeks

The optional local coordinator is separate from the data refresh. Run the preview
on the signed-in host with the backend and independent workers available. Set
`START` to the date of the first Monday in YYYY-MM-DD format and keep it fixed.

```sh
docker compose exec -T backend python -u -m app.pipeline.weekly_review --start "$START"
```

The preview only reads the database. It lists this week's symbols, any remaining
provisional groups and any names outside capacity. Once reserved, it also reads the
actual publication status, label and targets for each analyst. Adding `--run` starts
or resumes this Pacific week's full review and consumes subscription usage. Schedule
that command once a week on the host. The backend does not install its own timer.

- The coordinator selects current portfolio positions. It brings forward uncovered
  earnings periods and then transcripts among names still due this cycle. Otherwise
  the oldest review goes first, with unreviewed names first of all.
- Each week gets at most a quarter of the book rounded up. With stable holdings and
  four uninterrupted weeks, every name gets one scheduled review. Missed weeks,
  new holdings or quota exhaustion can leave gaps. Check the published reports and
  outstanding alerts before interpreting coverage. A manual review is separate.
- The database reserves a weekly list before opening the first pair. The same
  command within the same week reuses run IDs and skips positions since removed.
  Allow the existing coordinator to finish if the lock is busy. A subscription
  reset beyond Sunday night ends the wait for that week. Inspect unfinished work
  in the original history. Never backdate a missed assessment.
- The usual house cache and fresh independent subscriptions apply. Each batch
  writes a private `review.html` under the audit folder named for its batch ID.
  A published report can withhold a price or require evidence review.

## First-quarter earnings and the normalized forecast

The house estimates net income as a fraction of operating income. Each scenario
can use a separate, explained estimate for the first projected quarter. The normal
fraction applies to the remaining eleven quarters and serves as a disclosed fallback.
The controller inspects the dated issuer passages independently of the analyst's
selection. It uses only identifiable next-quarter outlooks and excludes ambiguous
periods, currencies and adjusted earnings from automatic EPS adjustments.

For a base forecast outside a clear, positive, two-sided GAAP EPS range, the default
uses the midpoint for the first quarter only, provided the implied conversion is
within the model bounds. The original estimate is retained alongside it. A reasoned
exception linked to the specific issuer passage can stand only after separate judge
review. Unresolved revenue or operating income differences block target approval.
Missing guidance never generates a range. The compiler and prompt changes invalidate
earlier caches on each company's next regular run.

## Reconcile a portfolio or run

Run `docker compose exec -T backend python -m app.reconciliation.portfolio` from
the repository root. The command reviews the newest company or batch run for each
current holding in one read-only database snapshot. It writes a private
`report.html` and `audit.json` under
`backend/config/research/portfolio-audit/reconciliation-<timestamp>/`.
For one saved run use
`GET /api/independent-assessments/{ticker}/runs/{run_id}/reconciliation`.
Neither operation requests new research or changes any issued rating.

- **Conflict** means a contradiction in the comparable inputs, dates or arithmetic.
  On new runs a conflict at ingestion or forecast generation prevents that result
  from being saved. A conflict at valuation withholds the price and defers action.
- **Check** means investigate a discrepancy such as EPS outside the captured
  issuer range or a positive entry call without a valuation. The analyst can
  intentionally differ from guidance. These flags preserve the original opinion.
- **Evidence gap** identifies missing information or incompatible coverage.
  Older runs never borrow a newer statement, opinion or quote. **Prior safeguard**
  identifies an existing decision deferral or withheld target. Counts may overlap.

The report separates reviewed targets, challenges and unavailable inputs. It
records the best scenario against the original quote, use of DCF alone, evidence
gaps and known blockers. Where possible, a labeled preview applies the new rule to
legacy assumptions using only the issuer passages saved at the time. It requires
all eleven subsequent quarterly projections to reproduce exactly. It creates no
new investment call, target or graded result.

The Python checks replay archived assumptions, projected earnings, share counts,
funded forward EPS, cash flows, selected valuations, legacy blends and judge-reviewed weights. A
supplemental daily ledger must match the saved scenarios, price and review packet.
The checks cover identifiable next-quarter guidance in saved passages only.
Independent reports are checked against saved responses. The weighted-price
check uses an explicit claim and an unambiguous USD scenario set. Its tolerance
is the greater of 0.5% and one cent, with a one-dollar minimum for whole-dollar
scenario prices. A discretionary target can differ from the weighted price.
Return checks use price growth excluding dividends. Missing comparisons stay
unscored. These checks cannot establish every source fact or forecast accuracy.

## Read the technical experiment

The closed paper study and the forward study have separate accounts. The forward
analyst sees completed bars and technical features. Compare the AI with rules-only
selection, 32 random rankings and capped passive SPY. Inspect exposure, trade count,
drawdown and fees together. The displayed random account is a single path. The median
and the number of paths matching or beating AI summarize the whole group.

The forward runner depends on the separate historical lab, its sealed prior result,
reviewed source files and the pinned collection runtime. Set `STOCK_KNOWLEDGE_PIPELINE`
to that lab if it is outside the default sibling directory. The public checkout alone
cannot reproduce the private experiment. The host needs to be awake before market open.

### Shared 34-name phase from the December 21, 2026 review

The December 18 registration anchors are the last sealed reviews using 23 names.
The new phase adds AMAT, ASML, CEG, DIS, ETN, FLEX, FLKR, INTU, NOW, SOFI and
TTD to the original list. It covers all 16 positions at registration. FLKR is a
Korea ETF. Its XLK risk bucket limits concentration alongside the semiconductor
exposure. The other additions use the corresponding sector funds. Track Record
compares the fixed list with current holdings at read time. A new position outside
the list is flagged and requires a prospective amendment to join the screen.

Use only the following host entry point after the one-time data-policy amendment.
The original writers assume a single universe. Never run them independently.
Keep the weekday 05:30 Pacific schedule, one bounded sleep assertion for both
commands and the 08:30–09:30 New York review window.

```sh
/opt/homebrew/bin/python3 -B scripts/paper_technical_review.py tick
/opt/homebrew/bin/python3 -B scripts/paper_technical_review.py verify
```

The pre-launch December 19 data amendment leaves the original 034
registration intact. It pins the new runner and data checks in
`technical-034/data-policy.json`. Never repeat admission or start the older
phase writer. The four strategies share the following pre-open procedure.

1. Try one complete read-only capture of the previous exchange session. If any
   history is unavailable, retry up to twice, starting at least five minutes
   apart. The nominal Pacific times are 05:30, 05:35 and 05:40. Stop on full
   data. Do not start a retry with 33½ minutes or less before the open.
   Existing market-open and assessment deadlines also apply.
2. Use the final attempt alone. Never mix observations, substitute instruments,
   splice prices or choose an earlier more favorable screen. Keep all attempts.
   Require SPY plus every held or pending symbol in all 38 paper accounts,
   including rules, random and passive controls. Require at least 90% each of
   34 eligible names and 13 benchmarks (31 and 12 respectively).
3. On a qualifying partial day, drop missing symbols from every screen.
   Preserve sector caps even if a reference ETF is absent. The effective
   policy names the exclusions in `excluded_unavailable_today`. Raw captures,
   result gaps and the market receipt preserve the evidence. Track Record
   distinguishes partial, skipped and complete reviews.
4. Seal a data-only outage for the day without research or orders. The next
   qualified morning accounts for existing orders and protection in sequence.
   Never reconstruct missed decisions. Retain prior observation pins while a
   symbol is absent. Revisions, integrity failures or interrupted transactions
   require review and do not qualify for automatic retry.

Only a freshly sealed 010 review enables the companion assessments. Preserve the SPY test in 010/011 and the five-name
momentum and trend shortlist in each pair. Reviewed lessons go only to 011/015.
At most one isolated subscription call per strategy is allowed, with larger
inputs possible. The rules and 32 random rankings share the expanded list.
Passive SPY, Arena and long-term 016 are separate. No broker orders.

The phase record pins the original heads, balances, policies and implementation.
All accounts keep their own books, including 014's pending order for 22 PLTR.
A submitted paper order only becomes a fill on eligible subsequent accounting.
Each new seal also has a write-once phase receipt. Preserve all failed attempts.
Stop for review on a partial write, altered data, protocol drift, unexpected
registration or changed seal. Never reroll, backfill or initialize new books.
Review the exchange calendar before 2029.

Track Record shows full histories and splits common-close returns at the prior
close of the first expanded decision. This keeps the last legacy opening in the
original period even if the first expanded collection is delayed. Carried
positions and differing exposure still affect the later period. Do not infer
skill from the change in universe.

## Matched paper studies from December 15, 2026

010 remains the control. Its December 14 morning review used the December 11 close.
The AI had no candidates, orders or exposure. Each companion starts at the same
sealed $100,000 cash balance. No December 14 decision is added. The first review
is December 15. A skipped morning cannot be reconstructed.

| Portfolio | Entry decision | Exit decision |
| --- | --- | --- |
| 010 AI | Isolated Astra 6.3 on the fixed technical shortlist | Analyst plus mandatory protection |
| 011 AI with YouTube methods | A second isolated Astra 6.3 sees the same market observations plus three lesson notes | Its own analyst plus the same mandatory protection |
| 012 house entries | Latest eligible house buys across the universe, alphabetically for capacity | Common gap, stop, trend and holding-period rules |
| 012 combined entries | House approval and an accepted 010 buy on the same stock, in 010 shortlist order | Common protection plus explicit 010 sells |

**012 retired on December 19.** Its short holding rules answered a different
question from timing a long-term investment. The last review on December 18
was priced through December 17. Across three reviews each book finished with
$100,000 cash, no fills and no pending orders. The sealed results remain in
the private archive. The dedicated 23-stock coverage queue has stopped.
Use 016 to study fundamental decisions with and without chart timing.

### What 011 measures

Reuse the actual 010 prompt observations captured before its response. An isolated
session receives no answer, rationale or new order from the control. Both calls
use the same model, effort, no-tool policy, next-open protocol, costs and size limits.
The companion uses its own cash, holdings, recent exits and required actions.
When the books differ it still sees the same candle slices and indicators, so a
name held only in 011 may have indicators alone. Reports count days with identical
pre-lesson packets separately. No assessment is needed with an empty decision set.

Two reviewed notes cover entry setups and reasons to avoid a purchase (ep302 and
ep301). A third covers the hammer pattern (ep16) if any decision symbol has a lower
wick of at least 55% of a nonzero daily range. Otherwise, a volume ratio of 1.5 or
higher selects price and volume (ep10). The remaining case selects on-balance volume
(ep53). This is a predefined subset of five source-reviewed methods. The archive,
the registration, code and parent seals are pinned. Historical examples in notes
are excluded as evidence for the current decision. A citation is required for each
thesis and only shows attribution. The intervention includes the application
instruction and citation requirement. Results cannot isolate the effect of a
particular lesson or eliminate model randomness and sequential timing.

Read the net equity difference, drawdown, average close exposure, costs, closed
trades and decision counts together. The paired diagnostic only compares calls
for common unheld candidates on days with two valid assessments. Calls are
correlated across symbols and time. Cash, missed assessments and different exposures
can dominate a short record. No positive expectancy or live-readiness conclusion
follows from an initial lead.

### Operation and integrity

The shared phase runner requires a current sealed parent. Never start a
second writer. Verify the parent at `/api/track-record/paper`.

011 permits at most one additional subscription assessment per eligible review.
Precommitted mechanical protection stands if that call fails. Do not retry an
analyst, replay a missed morning, reset accounts or clear a partial transaction.
Review input drift and unmatched marks before resuming. Check the 011 receipts
against /api/track-record/methods and the same dated 010 control. No real
execution path is part of these studies. Do not run the retired 012 writer.

### Technical paper portfolios 014 and 015 · December 17, 2026

The new pair starts from $100,000 per portfolio. At registration both controls
were flat with no trades, so there is no inherited position or prior gain. The
last sealed review before registration was December 16, through December 15.
Earlier reviews do not count as observations for the new pair.

| Portfolio | Selection | Comparison |
| --- | --- | --- |
| 014 | Isolated Astra 6.3 | Compare with 010 to test removing the SPY veto |
| 015 | Isolated Astra 6.3 with the same reviewed notes as 011 | Compare with 011 to test removing the veto and with 014 to study the lessons |

Only the hard requirement that SPY close above its 200-day average is removed.
SPY remains visible. Both pairs use the same dated universe, positive momentum, each
stock's own 200-day filter, ranking and five-stock limit. Both analysts can
stay in cash. Their prompts are built from the sealed 010 observations and
their own books, including 60 daily bars per candidate or holding reconstructed
from that capture even if 010 had no candidates. They receive no other
analyst's decisions. Position sizing, opening cap, sector and portfolio
limits, costs, stops, cooldown and holding rules are unchanged.

The shared phase runner handles the pair once per fresh review.

Registration is a one-time, pre-start action. Never re-register or backfill.
The phase runner holds all three writer locks. One paired writer commits each book’s
protective orders first, then allows at most one isolated, tool-free ChatGPT
subscription call per book with decision symbols and sufficient time. The
calls can run concurrently. A failed or late call leaves that book on its
precommitted protection. Preserve partial or invalid receipts for review.
No inference runs during verification. Check `/api/track-record/open-market`
against the verified head. A stale comparison stays hidden.

Evaluate net equity after fees and slippage alongside exposure, missed reviews
and drawdown. Days when SPY vetoed new entries are especially informative.
A comparison of decisions includes only common unheld candidates where both
calls succeeded. Book differences, missed calls and model variability can
affect outcomes. A few trades cannot establish a reliable advantage.

### House publication dates

Compose uses the New York business date for house valuations, forecasts and
theses, matching assessment registration. Evidence timestamps stay UTC. Keep
the strict date check on a genuine overnight mismatch. For the coverage
rotation, independent-only requests before linked house history began on
December 11 do not count as house attempts. Actual attempts, including
failed or pending ones, keep the existing cooldown.

### Dated inputs and valuation disagreements

The judge and publisher share a single dated Treasury observation when the
forecast, listing price, close date and horizon match. The calculator uses
completed daily observations through the listing close and discloses a
fallback when none qualify. The remaining inputs and the full scenario
packet are checked again before accepting weights. A challenged range
still needs review.

For a reconciled base DCF, the disagreement detail also explains how the
model gets from present value to its future price. It subtracts the assumed
interim cash distributions after carrying both amounts to the horizon.
These cash flows are modeling assumptions. No dividend is promised.

For supported EUR reporters, price ingestion can save the corresponding
[ECB observation](https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml)
under the local specialist inputs. Reads check the captured source, date
and digest. A missing exact-date match leaves the original dated reference.
An FX update neither extends the plan expiry nor grants an investment rating.

### Coverage and sensitivity

The coverage queue is separate from the four-week holdings rotation. Preview
with `docker compose exec -T backend python -m app.pipeline.technical_coverage --watchlist`.
The Tuesday and Thursday 09:00 Pacific windows allow at most two active
non-holdings with a supported model, recent filed period and quote.
Oldest reviews go first. A name
becomes due after 28 days. The shared coordinator lock and per-day identifiers
prevent a duplicate assignment. New holdings leave this queue.

Preview is read-only. If `quotes_to_refresh` lists assigned symbols, the
scheduled run first tries to append missing completed daily prices for those
symbols. A quote must have positive volume, a finite positive close and be at
most seven calendar days old. An unavailable quote blocks that slot for the
day, even on resume. The coordinator checks membership again after ingestion
and never replaces removed names. The preview's `usage_28d` counts started
watchlist runs and each author's latest publication, failure or pending state.
It measures reports, not tokens.

New `active_watchlist_016_v1` reservations use `watchlist_full_v1`.
Each admitted ticker gets the standard House pipeline and independent
subscription assessments from Opus and GPT-6.3 Astra, saved together under
one stable batch run ID. The ticker-only assignment also applies to these
independent watchlist requests.
The House publication alone can authorize 016 actions. Earlier House-only
reservations and reports keep their original scope and cannot trigger new
independent work. The holdings rotation and Arena are separate.
Quotas can reduce coverage. A completed refresh does not guarantee a qualifying valuation. Specialist
requirements for banks, utilities and property trusts remain explicit.

When DCF and a historical P/E disagree, the judge and stock detail page can
inspect the original filing dates, median, EPS basis and cash budget. The
diagnostic separates the latest four observations and tests a constant
mid-cycle margin if the last comparison uses the same trailing sales. A
sensitivity cannot change the saved target, probability or entry decision.

For an issuer with eight missing compensation amounts, an optional local
`config/research/specialist-inputs/TICKER.compensation.json` can support a
current calculation. Store the capture day, ticker, Companyfacts source and
USD fact rows for both ShareBasedCompensation and
AllocatedShareBasedCompensationExpense. The latter is usable only when two
annual totals, period dates, accession numbers and interim changes reconcile.
Never replace a reported series. Store the source hash and quarterly proof
with the new calculation and refresh the capture after a new filing.
Diagnostic checks for financial institutions, foreign shares and funds
stay separate from ratings and trade eligibility.

For new base DCFs, reconstruct the original funded share path and rerun the
equity model. Hold sales, earnings and duration constant. Vary cost of equity by
150 basis points in each direction. Where the forecast has explicit budgets,
change capital spending by one percentage point of sales and recompute final-year
cash conversion. Otherwise test a ten percentage point change in conversion and
each available four-quarter conversion ratio. Each test recalculates affordable
repurchases and dilution. Exclude unsupported paths and show their reason.
The range is a sensitivity diagnostic, with no assigned confidence level. The
judge sees the results before assigning probabilities. Existing forecasts retain
their original methods, weights, dates and publication status.

A signal evaluated against evidence already present at enrollment cannot establish
a new breach. Keep the saved evaluation, show the starting observation separately
and test again on subsequent reporting periods. Manual signals retain their
existing status. The optional company research page can display the reason a
target was withheld using the patch in `docs/valuation-notice-optional-pages.patch`.

## Independent paper portfolios · 013

[Track Record → Arena](http://localhost:3000/track-record#arena) follows two
independent, long-only paper managers. The starting reference is the December 15,
2026 close. Each has $100,000 in simulated cash and a three-to-five-year objective
of beating SPY. The managers can research listed US equities beyond the covered
companies. Either review can leave the entire book unchanged.

| Decision | How the Arena handles it |
| --- | --- |
| Research | Astra and Opus receive the same mandate and reference session. Each sees only its own account, original holding theses, recent activity and previous report. They use separate subscription sessions with the same public data tools and private Python calculators. Neither receives house signals, a shortlist or the other manager's work. |
| Eligibility | Check new tickers against the [Nasdaq Trader directory](https://www.nasdaqtrader.com/trader.aspx?id=symboldirdefs) and a regular US equity bar in USD. Common stocks, REITs and exchange-listed ADRs can qualify. Unsupported listings and unverified prices are recorded without an order. |
| Allocation | Up to 12 positions. New targets are capped at 15% each. Hold preserves shares even when a market move has raised a weight. A target can add or trim. A zero-weight sale exits. No short sales, leverage or derivatives. |
| Fill | Size whole shares using fresh regular-session prices after research. Save orders, observe new prices and apply 5 bp of adverse slippage per side and $0.005 per share, minimum $1 per fill. Price sales first, then buys in priority order subject to available cash. |
| Accounting | Value each portfolio after the close using public Yahoo Finance daily bars. Apply splits, credit dividends on the ex-date and leave cash uninvested. Exact fills, fees, rejections, evidence links and thesis changes are available in the journal and activity history. |

The Arena bought SPY and QQQ once at launch under the original opening rules.
The existing 010 SPY control has a different exposure limit. The comparison
rebases the verified 010 and 011 accounts to the first Arena close,
retaining positions and excluding gains and losses before that close. The
comparison ends at the latest common close. The evening Arena view can be one
session ahead of the morning studies. Before two common marks there is no rank.

Read net return differences in percentage points alongside peak-to-close drawdown,
average exposure, turnover and fill count. Universe, time horizon, review time
and risk limits differ, so these results cannot isolate model skill. During the
session the cards show estimates at each manager's review. Only completed closes
enter the ranking. The journal lists both reviews in Eastern time. Select
**vs technical** for 010 and 011.

**vs House** is an optional display comparison. It uses 016A as the pure House
benchmark and shows 016B separately to distinguish chart timing. Only opening
this view requests `/api/track-record/arena/house`. The endpoint replays the
verified 016 books and reads the verified Arena view. It returns aggregate
performance, dates and ledger identifiers. No manager receives House reports,
positions, signals, returns or account lists. A busy or damaged 016 ledger
affects only this tab. The Arena worker, its receipts and its own dashboard
do not require the comparison.

Rebase every series to the same close. Registered House cash at the December 18
close is the starting balance for the first eligible opening on December 21.
Exclude earlier Arena gains and losses, include subsequent costs and time in cash,
and stop at the last shared closing date. A missing interior session withholds the
comparison. Never insert a flat day or substitute an intraday estimate. The first
return needs the next verified close in both ledgers, normally available after
016 settles the December 21 session on December 22. Cash only means no fills
through the comparison date.

### Public research and private calculations

Each scheduled review starts a fresh workspace and its own local research
server. Both managers can use their native public web tools, choose securities
independently and call any of these methods.

| Tool | Research available |
| --- | --- |
| `listings`, `prices` | Nasdaq Trader's directory and Yahoo Finance price, volume and historical bars |
| `filings`, `facts` | [SEC submissions and XBRL](https://www.sec.gov/search-filings/edgar-application-programming-interfaces), including document links, units and reporting periods |
| `treasury`, `bls`, `fred` | Daily Treasury yield curves, Bureau of Labor Statistics series and FRED observations |
| `python` | Python with NumPy, pandas and SciPy for the manager's own calculations |

A data request returns a source URL, retrieval time, short preview and a handle.
For example, Python can read a price series with `pd.DataFrame(data["d1"])`
after importing pandas. The server holds full rows in memory only until the
review ends. Each Python call runs in a new unprivileged, network-disabled
container without host mounts, account credentials or shared workspaces.
Neither manager can use the calculator to read the project, the other book,
the Docker socket or the House databases. Public data tools accept structured
arguments for specific providers. Web research remains open to public sites.
Research prices never determine fills.

The dashboard counts research calls including calculations. A calculation
alone cannot establish public research. If a feed or the calculator is
unavailable, a manager can use other sources. A review still needs evidence,
citations, an authenticated session and a valid portfolio decision.

### Running 013 on this Mac

The local weekday task starts research at 10:30 and 14:30 Eastern (07:30 and
11:30 Pacific). The evening run at 17:30 Pacific records closing values without
calling either analyst. On early closes only the morning review is eligible.
The runner uses the New York trading calendar. Each review has a 15-minute
start window. Orders must finish within 45 minutes of the scheduled time and
before the regular close. Keep the Mac
awake with Codex and the Claude CLI available. Astra uses the ChatGPT login.
Opus runs in a temporary home using the configured Claude subscription token
from the environment or the project's local `.env`. Both check login type.
Docker serves the dashboard and the optional Python calculator. The review
and verification commands run directly on the Mac
using the Arena's own exchange calendar, accounting and subscription workers.
No other strategy, database, web server or adjacent repository is required.
The runner skips holidays. Maintain the [exchange calendar](https://www.nyse.com/trade/hours-calendars)
before 2029. The runner has no brokerage connection or paid API fallback.

```sh
/usr/bin/caffeinate -is -t 1800 /opt/homebrew/bin/python3 -B scripts/paper_arena.py tick
/opt/homebrew/bin/python3 -B scripts/paper_arena.py verify
```

Register once on a fresh installation only. `preview` is read-only. `verify`
replays the local evidence without contacting models or data providers and
publishes a derived dashboard. Compare its chain head with
`/api/track-record/arena`. Receipts stay in the ignored
`backend/config/research/paper/arena-013` directory. A late wakeup can mark
missed sessions and previously submitted orders. It cannot backdate research.
If a review fails the account keeps its positions. Preserve any interrupted
attempt, unsupported corporate action or source mismatch for inspection.
Do not reset or edit the ledger to resume a run.

### Purchase decisions from the first intraday review

For each new position and **every addition**, Astra and Opus each give their
own three-year USD target, valuation calculation, reference price, required annual
price return, maximum entry price, key assumption, case for choosing this
allocation over an alternative, and an observable exit condition. The manager
chooses the method and assumptions. A valuation range includes a central or
expected price for the calculation. Expand the stock in the decision journal to
inspect the case and any skipped order. Each manager receives only its own
investment history. There is no additional analyst call or cross-review.

Python computes `100 × ((target / price)^(1/3) − 1)` at the manager's reference
price and again using the all-in sizing and fill costs. The all-in ceiling is
the lesser of the manager's maximum and `target / (1 + hurdle_pct / 100)^3`,
rounded down to cents. These are annualized price projections. Dividends enter
portfolio cash when earned. They are excluded from the forecast calculation.
The checks verify the arithmetic and fields. They cannot establish whether the
business forecasts are reasonable.

Missing or invalid purchase evidence skips that purchase. Both sizing and the
fresh post-order print must clear the ceiling, including 5 bp of slippage and
the commission for the actual quantity after cash clipping. A quote change
cannot switch an addition to a trim or vice versa. Existing hold, trim and
exit instructions require no purchase calculation. The simulator retains the
original holding thesis and records each later addition separately.

The one-time `entry-policy --expected-head <verified-head>` transition links
`purchase-policy.json` to both verified intraday heads before either manager's
first slot on December 21, 2026. It preserves the prior registration, account
history and opening commitments. Future scheduled jobs use the usual `tick`
and `verify` commands. Missing or changed policy records block the runner.

### Independent manager records and optional comparisons

On December 17 a revised SPY price blocked the old combined review before
either analyst ran. A one-time `separate --expected-head <verified-head>`
transition links that combined history to the manager-only policy. It verifies
the original evidence and preserves the earlier balances, corrections and
missed review.

On December 18 the closing price for a holding in Astra's portfolio was missing
from the daily bar. The original runner checked the union of both portfolios
before starting either review. The one-time `isolate --expected-head <verified-head>`
transition keeps the shared history and starts a separate receipt chain for each
manager. Fresh registrations use this arrangement automatically.

Each manager verifies listings, holding marks, fills, model receipts and balances
under `portfolios/astra/` or `portfolios/opus/`. Each publishes as soon as its
review is verified. A market data gap leaves that manager at its previous mark.
A damaged receipt or an interrupted attempt pauses only its owner. The cards show
each manager’s latest verified balances. The comparison uses the latest shared close.

A price gap before research can be retried in the same review window with
`tick --manager astra` or `tick --manager opus`. A sealed review, including an
analyst failure, cannot be commissioned again. On the next successful review
the book accounts for any intervening opens and closes without inventing decisions.

The December 22 Astra afternoon run failed during CLI event validation. Its
original worker retained the request but discarded stdout before saving a
response. The review remains failed, with no inferred trades. The one-time
`astra-transport --expected-head <verified-head>` update pins the changed
worker to both verified closes. It leaves the decision chains intact.

The one-time `research-tools --expected-head <verified-head>` update follows
that change and preserves both verified closing balances. New requests record
the public research instructions. Replay reconstructs earlier requests without
adding them. Build the calculator on the Mac with an empty Docker context.

```sh
docker build -t arena-quant:1 - < scripts/arena_quant.Dockerfile
```

For [SEC fair access](https://www.sec.gov/edgar/searchedgar/accessing-edgar-data.htm),
store the operator's descriptive user agent and contact email on one line in
the ignored `backend/config/research/paper/arena-013/sec-user-agent.txt` with
mode 0600. Only the local server uses this value for SEC requests. Missing
contact information disables the SEC data methods. The calculator image
contains no project files and the worker never pulls images during a review.

Astra treats `exec`, `wait` and tool discovery as progress information.
Missing or duplicate progress events do not change the decision or count
as evidence. The worker checks completed public research, allowed tools,
the completed turn and the final answer. It rejects unauthorized operations
such as shell commands, file changes and calls to unrelated servers.

Astra now writes private `events.jsonl` and a separate final message in
`capture.json` under its job directory before parsing. A rejection leaves
`rejected.json` with the diagnostic and stream hash. For offline inspection,
`arena_astra.read_capture(job_dir, arena_receipts.load(job_dir/"request.json"))`
validates retained output without calling a model or writing orders. Treat a
recovered answer as evidence only. Never backdate a trade or modify a sealed
slot. Keep these files out of source control and dashboard responses.

The December 18 continuation used `intraday --expected-head <verified-head>` to
link both closed books and the new rules to the last verified portfolio head.
It applies from December 21. All earlier receipts retain their original prices
and timing. Outstanding next-open orders still require a valid opening bar. They are
processed once when the first session observation is recorded. No new instruction carries overnight.

The one-time `review-quotes --expected-head <verified-head>` change is
anchored to both December 28 closing records. It applies from December 29,
2026. The missed December 28 morning reviews and all earlier receipts retain
their original rules. Each manager sees only its own holdings and quote history.

- **Research** uses regular-session trades up to 15 minutes old at the snapshot
  time. `last_close` is the research mark. `regular_quotes` includes the UTC
  trade time and age in seconds for each symbol. An unavailable holding or
  pending order mark after retries pauses only that manager.
- **Sizing** starts with new requests after the decision. Prices must be at
  most 60 seconds old at sizing. A missing candidate price skips that target.
  A missing holding price prevents percentage sizing. Verified full exits can
  still proceed. A research price cannot substitute for a missing sizing price.
- **Paper fills** require a Yahoo Finance `regularMarketTime` strictly after
  order submission and a `regularMarketPrice` no more than 60 seconds old at
  receipt. Each order expires within 90 seconds. The first eligible trade
  determines the simulated fill, subject to fees, cash and entry limits.
  [Feed timing varies](https://help.yahoo.com/kb/SLN2321.html). A last sale
  cannot guarantee an executable bid or offer.

Research and sizing check the age of every quote again once the batch is ready.
If one expires while the others arrive, only expired symbols are requested again.
Each stage allows up to five attempts per symbol within its deadline, including
refreshes. All attempts are saved. Replay checks that a replacement was requested
only after the previous valid quote expired. All stages still check ticker,
currency, trading day, regular hours, day range, volume and delayed-feed flags.

Opening actions are applied once per session, checked again at the close and
kept in `portfolios/<manager>/sessions/<date>-1030`, `-1430` and `-close`.
The close is a separate valuation. Inconsistent opens are discarded for
mark-only holdings. A missing daily close requires a corroborated regular
print within ten minutes of the bell. Catch-up runs may record missing
closing balances and previously committed opening orders. A missed research
window stays missed. Never replay a model call to choose a better outcome.

Astra and Opus publish first. Each index then uses its own quote receipts
under `indexes/`. A revision to an already held index within 0.10% keeps the
original mark and records both prices. Larger discrepancies or missing quotes
withhold only that comparison. The next tick can catch up. The optional
`indexes` command retries quotes without requesting an opinion or changing
a decision. The dashboard checks dates and the manager ledger hash before
showing each index. The only access to other paper runs is a read-only
performance comparison in the dashboard. An offline dashboard does not
invalidate a verified review.

The initial reader rejected the new Astra search envelope and the length of
Opus's original submission. A one-time, pre-open correction record extends
the original receipt chain. It retains the failed attempts and records whether
a replacement Astra request was made. Opus uses the exact first report. The
correction requires the original source hashes and failure conditions. Ordinary
daily runs cannot use this exception or request a second opinion.

### December 17 assumed entries

The Arena now accepts a bare HTTP(S) address or a single Markdown link per
citation. It validates the extracted destination and keeps the original
response. Allocation, identity, timing and public research checks still apply.

A separate, user-authorized paper adjustment follows the December 16 review.
Its original rejection remains sealed. A linked receipt holds the prior and
revised protocol evidence, the actual recording time and the market data.
Astra's ten targets came from the saved pre-open submission. The December 16
close determines whole shares. The assumed December 17 price is the arithmetic
mean of all 390 regular-session one-minute closes, excluding any extra closing
summary print. Missing or duplicate minutes invalidate the calculation.
Commissions and the usual 5 bp of slippage are charged separately so the
recorded entry price equals the mean.

Only those Astra entries use this assumption. The other books follow their
original instructions. The adjustment marks all books at the same close and
does not generate a new opinion or consume the evening review. The journal
identifies the affected entries. Returns including that session reflect
different entry conventions.

### Prospective house comparison

**Track Record → House comparison** is a separate research study. Stock pages also show
a dated, expandable comparison when there is a numerical case to inspect.
It never writes a decision, changes a published target, places an order or grants
eligibility to any of the technical portfolios.

Run `python -m app.house_review` from the backend for a preview. With an installed
technical coverage manifest, `python -m app.house_review --register` atomically
registers the union of the held companies and the technical universe precisely
once. Repeating the command reads the original inception receipts. Company and
batch house publications append a new receipt in the same transaction using a
savepoint. A failed calculation cannot withdraw a publication. A failed house
attempt can record missing evidence. The study uses the versioned research
evidence store and needs no new database tables or analyst calls. Review the
server log for skipped receipts. Never recreate a past forecast from current data.

- First, compare revenue, operating margin and EPS for the next fiscal quarter
  against the original case range and a same-quarter, prior-year control. The
  control has no quote or commentary inputs. The original projection retains
  its actual provenance and may incorporate estimates. Forecast and seasonal
  errors use the same available observations. Revenue uses absolute percentage
  errors, margin uses percentage points and EPS uses dollars per share.
- Require the same filing period, eligible listing, matched forecast, dated
  price, business cases, accounting reconciliation and published weights.
  A diagnostic can explain a wide range even when there is no matched test.
  A disagreement between methods can block the entry test while leaving an
  otherwise valid paired price forecast intact. A breakdown attributes the
  secondary price difference to the earnings basis first, then to the multiple.
  For cyclical companies the cycle calculation stays the primary reference.
- The trial asks whether the price-to-base-DCF ratio at inception decays toward
  one by the last modeled cash-flow date. Apply that original ratio raised to
  the fraction of the forecast remaining to each case's future DCF. The trial
  point is the base case. The alternatives are immediate convergence and a
  constant premium. This is an uncalibrated timing hypothesis. Estimated
  residual cash is a payout sensitivity. It is excluded from the price target.
- For fresh capital, require at least 15% upside to the primary 12-month
  reference, 10% annualized price appreciation in the three-year base
  projection and a positive one-year price change. Unknown or over-10%
  estimated exposure in a held position prevents another entry. A position
  already owned has a separate impairment test requiring a declining
  three-year price, declining net income after year three and both methods
  below the quote. The trial is long or cash. Personal taxes and transaction
  constraints must be evaluated independently.
- Every attempt stays visible. The primary summaries take the first eligible
  observation per issuer separately for prices, decisions and business tests,
  even if later outcomes are missing. Each outcome is a read-time mark from
  stored evidence. Provider corrections can change subsequent marks and the
  filing values are the current stored versions. A changed reference close
  beyond 0.5% requires a share-basis review. Live marks do not overwrite the
  frozen forecasts. Use a new study version for any policy change.
- Three months is an interim checkpoint. At 12 months the original weighted
  target competes against the base repricing trial, a flat price and an unchanged
  forward P/E. At 36 months there is no synthetic original target. Error is
  absolute price miss over the observed close. Range coverage is descriptive.
  To explain price differences, apply the baseline price to the ratio of
  actual to forecast net income per share across up to four common quarters
  filed strictly before each mark. The residual includes expectations, risk
  and unmodeled effects. This proxy does not replace reported EPS.
- Compare entries from the first observed SPY close strictly after registration
  through the first observed session on or after the due date, within seven days.
  Complete adjusted closes approximate reinvested distributions. Buy on Buy or
  Strong Buy in the original rule. Hold or better retains an existing position.
  New purchases and liquidation cost 10 basis points each. Cash earns zero.
  Report mean paired returns and worst individual drawdown for the trial,
  original, stock, SPY and available sector ETFs. Sector returns use their own
  matched subset. These are company-level tests, with no pooled account,
  shorting, taxes or automatic strategy promotion.

Private `config/research/specialist-inputs/<SYMBOL>.capital.json` files link to
reviewed `.check.json` snapshots by SHA-256. The loader checks the issuer,
period, model, source, observed date, review deadline and applicable projection
digest. A newer filing, stale packet or conflicting projection requires fresh
evidence. Cash forecasts test borrowing capacity, coupons, maturity and
conversion. Treasury stock bridges separate gross repurchases, withholding,
releases and distributions. Bank distributions respect capital constraints.
Property cases deduct reinvestment and refinancing with partial asset coverage.
Utility projections separate regulated capital and other project returns.
These remain dated sensitivities outside the paired entry test.

The 28-day outside-portfolio queue allows a narrowly scoped exception after a
failed long-fourth-quarter reconciliation. The original revenue observations must
match and the current cash-flow, compensation and repurchase observations must
resolve a documented missing field. That failed report can be assigned once
inside the usual two slots. The reservation and the original failure are retained.

## Where to start

- **Portfolio** opens the reading list for current holdings. A confirmed condition,
  a question worth investigating, a system issue and a quiet review are distinct.
  The first view shows investment questions. The filters and all-holdings view
  retain every position. A system issue conveys no sell or hold instruction.
  Urgency and critical conditions affect ordering within each group. Estimated
  weights are approximate. For a book with actual shares, use the latest
  available closes and cash only when every position can be marked.
- **Company research** shows the dated ownership thesis, entry decision,
  target or provisional reference and next check. Open the supporting sections
  for the full reports and original scenarios. Independent comparisons use
  the same request. Failed or absent assessments are never filled from an older
  run. A newer filing or a conflicting trailing cash-flow observation can
  withhold an actionable entry on this page without rewriting the original call.
  Guidance about an upcoming quarter stays distinct from a realized observation.
- **Track Record** opens the paper overview. Expand a book for the mandate,
  review dates, holdings, simulated fills and pending orders. The table measures
  each book from its own opening balance. Use Matched comparison to rebase both
  books to the later starting close. Inherited history before launch contributes
  no returns. The complete series of dated closes must agree. A single opening
  balance has no return, drawdown or mean exposure. A pending order has no fill.
  Return differences are percentage points. Check invested exposure, missed
  reviews, costs and closed trades together. The random row is one seed and
  the summary compares the whole random cohort to 010. Arena has a different
  universe and execution model. The annual outlook summary excludes deferrals
  and unresolved share or accounting basis changes. The detailed tab retains
  the original records, including deferrals.

The read-only briefing and strategies endpoints are under /api/track-record.
The paper overview checks dated result hashes, receipt chains and matching
verified balances from the original writers. It cannot create decisions, run
research or place orders. A failed companion check removes that comparison.
No sample size or ranking here enables a brokerage connection.

## Fundamental timing 016

Open [Track Record → Paper strategies](http://localhost:3000/track-record#technical).
This is a prospective comparison of two long-only simulated portfolios. Each
starts in $100,000 cash. The actual holdings define part of the universe but
supply no positions or sizing. The live set each morning is the union of
portfolio tickers and active coverage. Retain removed names for marking and
selling any paper positions. The fixed technical test universe is unchanged.

The first review is December 21, 2026. At 05:00 Pacific on exchange weekdays
the host takes a read-only database snapshot. It reads the latest explicit
single or batch pipeline request and its House publication. Both must postdate
enrollment. A newer pending or failed run prevents reuse of an older Buy.
A fresh Buy or Strong Buy requires a positive ownership thesis, the current
dated valuation and reconciled target, a matching quote basis and no unresolved
blocker. A trial estimate, news sentiment and the two independent valuations
cannot open trades. Hold or an unavailable review does not liquidate a position.
An opinion expires for new actions after 35 calendar days.

| House decision | 016A | 016B |
| --- | --- | --- |
| Buy | Queue the upcoming open | Astra may wait for selling to stabilize |
| Reduce | Trim half at the upcoming open | Astra may wait for signs of a top |
| Sell or Strong Sell | Exit at the upcoming open | Same immediate exit, no technical veto |

A new Buy commits a $5,000 fractional position once per report while flat.
There is no averaging up, borrowing, shorting or fixed holding period.
Use ticker order for capacity, counting costs and reserving cash before crediting
any opening sales. A new Reduce can trim again. A Buy lapses if the completed
close reaches the target or if the opening print is at or above the target.
A changed or invalid instruction cancels a pending wait. Another report with
the same direction preserves the wait clock. After ten market sessions the
still-valid House instruction proceeds. It must still pass the price and
cash tests. No order follows from a missing or invalid chart response itself.

A and all mandatory actions commit before the optional timing assessment.
One isolated GPT-6.3 Astra ChatGPT subscription request can examine the last
60 completed daily OHLCV bars for all pending discretionary B names. It sees
the authorized side, ticker and chart only. No web, news, report, targets,
other analyst output or previous answers enter the timing prompt. The worker
can execute or wait and explain the pattern. Missing charts, worker failures
and late answers have explicit statuses. No same-day second attempt.

Opening orders are prospective. Settle from the next completed daily bar
in the existing local price store. Use $1 plus 5 basis points of notional
per fill. Between closes a position follows the adjusted-close ratio. At
the open its value before trading is yesterday's value times that ratio
times today's open divided by today's close. Apply trades and cash costs,
then multiply the remaining position by close divided by open. This
fractional total-return approximation incorporates adjustments in the
price data. It does not reproduce individual broker executions or taxes.
A revised booked close or missing settlement price for a position or opening
order in either book stops both books before the timing call. A new unheld
Buy without its quoted close or latest close instead records a price check
for that ticker. Missing older chart bars defer that B timing assessment
while the A order and other eligible charts proceed. A missing report
does not authorize an action. 016 reads one database snapshot per morning.
Its next scheduled run can account for intervening closes without backdating
an opinion. SPY is an optional fully invested reference. A broken benchmark series is
withheld. Compare the net B minus A equity gap with exposure, missed sessions,
costs and the decision log. This measures the combined impact of timing and
time in cash. A single sample does not establish a trading edge.

### Operations

The private registration, source hashes, snapshots, orders and receipts live
under `backend/config/research/paper/timing-016`. Enrollment is a one-time
operation. The API replays the hash-linked results from those inputs without
research calls. The writer holds an exclusive lock. Only these daily commands
are needed, from the project root.

```sh
/opt/homebrew/bin/python3 -B scripts/paper_016.py tick
/opt/homebrew/bin/python3 -B scripts/paper_016.py verify
```

The pre-open window runs from 08:00 until 09:30 Eastern. Check
`/api/track-record/timing` against the verified head. An interrupted transaction,
changed source or revised booked price needs investigation. Preserve failures
and never reset, backdate or start another worker. A missed day permits catch-up
accounting of committed orders only. The reviewed calendar runs through 2028
and needs extension before then. There is no brokerage integration.

The monthly watchlist rotation uses a rolling 28-day cooldown and separate
Tuesday and Thursday 09:00 Pacific windows. Use the watchlist preview above.
For a new assignment append `--run` once. The coordinator checks both
subscription workers and membership again. It reserves at most two eligible names and
never replaces a reserved name. Manual linked runs count toward freshness.
Missing compensation, stale prices, unsupported businesses and quota limits can
delay research. The watchlist and holdings rotations both request all three
reports. The four-week holdings batch remains separate.
