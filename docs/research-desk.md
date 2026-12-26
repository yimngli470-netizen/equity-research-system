# Research desk

## Start with Today

Use [/today](http://localhost:3000/today) to check incoming evidence, unresolved exceptions
and data health. Use [/coverage](http://localhost:3000/coverage) for the full list.
Open a company to inspect the ownership thesis, entry status, decision question,
conditional cases, original quote and evidence behind an exception. A gap between
the quoted price and a conditional value does not predict the share price change.

The shared read API is `GET /api/track-record/briefing?coverage=true`. Omit the flag
for the portfolio or use `?ticker=AMZN` for one issuer. Coverage includes active names
and holdings even when a legacy classification differs. Check `current` before using
a label or target. Older publications, including the last valid House publication,
are historical. Independent requests cannot refresh the House opinion. The API
checks dates, matching forecast and quote, comparable financials, distribution
issues and monitoring health. A current research opinion alone cannot enable entry.

`GET /api/track-record/opportunities` shows the in-coverage preview and recorded
weeks. An eligible unheld name needs a checked operating history and a usable
House view. Candidates need rising annual sales, positive stable or rising operating
margin, positive free cash flow and a Hold or better. Cyclicals also need five years
of comparable data and positive cumulative cash generation. Up to three candidates
are ranked by sales growth. This list cannot enroll a name or generate an order.

## Operations

- No schema migration is needed for these records. The existing append-only evidence
  store retains requests, revisions, check receipts, first filings, price observations
  and weekly membership. They are local to the installation.
- The existing data job defaults to 07:00 New York time. Check Today for the last
  completed run, missing feeds and the next trigger. A check records evidence and
  flags changes. It does not launch a new analyst. Checkpoint prices refresh at
  17:30 New York time on weekdays. Neither job is a paper runner.
- The first scheduled refresh on a trading day each week records the screen, including
  an empty selection. Manual refreshes and page views do not create weekly observations.
  Set `DISCOVERY_ENABLED=false` to suspend weekly capture. `DAILY_DATA_JOB=false`
  disables both data schedules, so investigate missing checks before using it.
  Rebuild the frontend with `VITE_TODAY_HOME=false` to open Coverage at the root.
  Historical evidence and stale-action safeguards remain in place.
- Estimated or unknown holdings cannot establish a position size. Only after verifying
  actual shares and cash, an operator can run
  `python -m app.assessments.position_review --confirm-shares-and-cash` in the backend.
  Confirmation expires after seven days, fails after ledger edits and requires
  matching completed marks. This command cannot send orders.

## Interpreting Track Record

A request captures membership and the scoring policy before a publication. A repeated
opinion links to its first report. Late completions stay in history. A change to price,
reading the page or a transport retry cannot add a new primary opinion. Prior history
remains separate from prospective outcomes.

The initial policy checks 3, 6, 12 and 36 months from publication. It uses the next
regular close for entry, a close on or after the checkpoint and adjusted stock and SPY
returns on matching dates. The Hold band is ±5 percentage points relative to SPY.
Nominal dated targets have a separate 10% absolute error band. An unverified share
basis, missing price or unavailable calendar leaves the affected comparison ungraded.
Extend the supported exchange calendar before reporting longer-dated outcomes.
Missing constituents also leave the weekly basket comparison unresolved.

For the hypothetical change to one dollar of exposure, cash earns zero and turnover
costs 0.10% per side. A Buy adds a dollar versus cash. A Reduce trims half an existing
holding and a Sell exits it. Both compare with leaving the holding alone. Remaining
shares are marked to market. Weekly baskets charge both sides and compare with
equal-weight eligible names, the simple growth screen and SPY.

Primary samples reserve non-overlapping windows before results arrive. Review counts
of gaps, repeats, overlaps and pending outcomes alongside graded scores. Compare the
first next-quarter operating forecast with the first comparable filing. Later revisions
are evidence of changes. Warning statistics compare like conditions with recorded
follow-up results, so a sample of quiet holdings still merits independent review.
Small or immature samples cannot establish an investment edge.

## Release checks

Use a disposable test database and run `pytest -q` in the backend. In the frontend,
run `node --test tests/*.test.mjs`, `npx tsc --noEmit -p tsconfig.app.json` and
`npx vite build`. On the running site check both widths, keyboard navigation,
the 12-month and three-year views, and direct company links. Verify that an
independent-only run cannot reuse an old House target, guidance stays distinct
from reported results, disagreement defers entry, and a distribution blocks
a price comparison. The first actual scheduled cycle and future checkpoints
must be observed as they occur.
