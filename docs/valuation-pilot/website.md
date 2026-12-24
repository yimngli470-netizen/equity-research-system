# Independent Valuation on the company page

Open a pilot company's **Independent Valuation** tab or use `/stock/NOW?tab=independent`. **Research** remains the default. NOW, AMZN, MU, TSLA and FLEX have direct links inside the tab. Other tickers retain the original page.

## Review the results

1. Select a bear, base or bull path. The operating forecast, funding warnings, independent value and corresponding House DCF change together. The company header can show a newer quote. The vertical marker and percentage difference use the close from the study date only.
2. Compare the **Latest published models** rows by date. Present and remaining DCF values measure intrinsic value. The weighted House target and the analysts' outlooks estimate future market prices. The existing fundamental check uses its own base case. A missing, withheld or superseded assessment stays visible as such. All House rows require a matching decision day, valuation day, published target amount and date, and filing period. Where supplied, the publication status, reconciliation block and forecast ID must also agree. Pending, failed and reference-only runs withhold House prices. The dated independent study remains visible.
3. Open **What explains the gaps?** for the archived analyst comparison. The starting value is the independent base case on the analyst's exact target date. Follow each substitution to the published price. These historical steps and the sensitivity grid always use base, regardless of the selected scenario. Ordering affects attribution. Inputs may have changed between publication and the pilot cutoff. The archived House section includes the earlier NOW studies and the expectations implied by the closing price.
4. Inspect the operating drivers and switch between annual and quarterly cash flows. Each FLEX leg is shown separately. Its retained Axiom stake is included once in the continuing parent. AMZN funding gaps make the corresponding values conditional. An absent number is never treated as zero.
5. Change the discount rate and mature operating margin in the grid. The remaining stress tests vary one operating or funding plan at a time. The results reflect the [NOW](now-pilot.md) and [four other issuer](four-companies.md) studies. The cutoff is December 21, 2026. Running the existing pipeline does not roll the pilot forward.

## Data boundary

Opening the tab calls `GET /api/stocks/{ticker}/independent-valuation`. The route runs the deterministic issuer model without a database or language model. It caches the five dated calculations in memory. Restart the backend after code or filing changes. The existing stock decision and briefing supply the current comparisons separately. All fields used by the view are read-only. No result enters scoring, recommendations, sizing, trades, forecast history or model grades.

The default route works with no private archive. To enable the historical comparison, configure the **backend** with `INDEPENDENT_VALUATION_BASELINE` set to the full path to the original sealed baseline JSON outside Git. Keep its digest filename. For Docker, an optional local override can mount only that file. Set `PILOT_RECEIPTS` to the absolute private receipts directory and `PILOT_ID` to the baseline digest in the local shell.

```yaml
services:
  backend:
    environment:
      INDEPENDENT_VALUATION_BASELINE: /review/${PILOT_ID}.json
    volumes:
      - type: bind
        source: ${PILOT_RECEIPTS}/${PILOT_ID}.json
        target: /review/${PILOT_ID}.json
        read_only: true
        bind:
          create_host_path: false
```

Only connect the archive to a trusted, private instance. The endpoint verifies the receipt and the pinned report versions on every comparison. An absent or invalid archive leaves the independent valuation available and gives the reviewer a retry option. The browser receives calculation summaries, never the raw report bodies, receipt files or local paths.

## Verification

From `backend`, run `python -m pytest -q tests/test_pilot_web.py` with the test dependencies installed. From `frontend`, run `node --test tests/latest-valuations.test.mjs` and `npm run build`. Check a nonpilot URL with the same query, all five pilot links, the three scenarios, incomplete latest runs, archive retry, the NOW grid, both FLEX legs, mobile layout, dark mode and browser history. The local pilot preview uses a separate loopback port, allows GET and HEAD only, and runs no additional workers or scheduler.
