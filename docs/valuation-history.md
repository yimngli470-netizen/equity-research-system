# Valuation history

Open the **Valuation history** fold directly below House valuation on a stock page, or append `#valuation-history` to its URL. The browser fetches `GET /api/decision/{ticker}/valuation-history?window=8` on demand. The route has no network fetch, model call, trade or write path. Changing the calibration window recalculates the replay. The year filter selects the displayed dates after calibration, including for the rebound comparison.

## Reading the scores

- **Same day** compares an estimate using earlier multiples with the first available close strictly after a filing. The benchmark is the preceding filing observation.
- **12 months ahead** places each projection on the calendar anniversary of the starting close. The year filter selects that target year. Hover or tap to see the start and the actual observation, which may be up to six days later than the target if a close is unavailable. February 29 rolls to February 28. The daily price line stops at the last stored close in view. Today follows New York time.
- Only matched estimates and observed closes enter the score. Daily prices between targets and pending targets contribute no extra observations. The 12-month benchmark holds the starting price unchanged. Error is the absolute difference divided by the observed price. Ties do not count as wins.
- **Did a discount precede a rebound?** groups starting dates by whether the close was at most 80% of the first model’s same-day estimate. Each horizon reports the median change in split-adjusted price and its own count. Dividends are excluded. Overlapping intervals are dependent. A later recovery cannot repair a missed one-year forecast.
- These are reconstructions. Current archives may include restatements, changes in classification, survivorship and incomplete histories. Use Track Record for forecasts that were actually recorded before the outcome.

## Inputs and scope

For the general case, use four consecutive dated local quarterly statements, beginning with periods ending in 2015 or later, and a closing price within six days of the desired observation date. Sales growth needs two complete years of comparable filings. Missing dollars, shares and debt stay missing. Reject non-positive quarterly sales, gross profit above sales and repeated discrepancies between diluted EPS and the share basis. The share unit table in `backend/app/valuation_model/model_replay.py` reflects observed pre-split and restated units on the local split-adjusted price basis. Review it when importing new corporate actions. A large unexplained jump resets the multiple window. This check cannot identify every historical unit change or spin-off.

Fit only positive ratios from the preceding 4, 8 or 12 filing observations, requiring at least four. Fixed uses the first seven observations and begins scoring after them. The earliest scored year is 2017. Gaps in the inputs can lengthen the calendar interval. For multiples, grow the trailing denominator by observed annual sales growth once, preserving margins, debt, shares and mix. Hold book value constant. Restrict financial and property businesses to book and earnings with constant denominators. Debt less cash is deducted once from enterprise values. DCF sensitivities fade growth to 3% and operating margin to 10%, 15% or 20% over ten years, with 25% tax, two dollars of incremental sales per dollar of reinvestment and 9% discounting.

## Amazon supplement

`backend/app/valuation_model/amazon_filings.csv` contains derived figures in USD millions, shares in millions, and URL and filing date for each original [Amazon filing](https://www.sec.gov/edgar/browse/?CIK=1018724). Inputs span Q1 2015 through Q3 2026. Reconstruct trailing flows from the previous annual filing plus current YTD minus prior YTD using the disclosed comparatives. Compute net debt as current and non-current borrowings less cash and current marketable securities, excluding lease liabilities and private stakes. Earlier share counts use the [20-for-1 basis](https://www.sec.gov/Archives/edgar/data/1018724/000101872422000009/amzn-20220309.htm). Four early calibration market caps use the first post-filing [archived close](https://finance.yahoo.com/quote/AMZN/history/) multiplied by the reported shares. They predate continuous local price coverage. All subsequent observations require local prices. Later local filings can extend the equity series. Update the accession series before using later Amazon enterprise values.

The segment denominator uses weights of 8 for AWS, 4 for advertising and other, and 1.8 for the remainder, inspired by the relative sales multiples in [Baird’s October 2015 note](https://cdn.base.parameter1.com/files/base/acbm/fl/document/2015/10/RW_Baird_AMZN2015-10-19_report.pdf#page=8). These are analyst assumptions, scaled by the earlier median EV divided by this weighted basket. The EBITDA proxy adds reported cash-flow D&A to operating income, including content and lease amounts. Its forward variant projects one extra year of sales growth. No historical consensus is inferred.

The separate Amazon scenario exercise requires a matched forecast digest, dated financing schedule, balance sheet and three years of retained cash. Its calibration ends with the last observed filing. Year-one sales use the compiled total plus explicit assumptions for AWS and ads. Forward EBITDA uses forecast year-two sales and operating income plus the current D&A ratio. Net debt includes first-year cash burn and financing costs. Compression is applied to enterprise value before subtracting debt. The reverse equity DCF solves for distributable cash as a percentage of sales at the specified return. It retains cash for three years, holds year-three shares constant thereafter with dilution offsets charged to owners, and fades growth to 3% by year ten. No cash is added twice. Review the case assumptions in `amazon_lenses.py` before advancing the filing vintage. These sensitivities have no probability weights.

## Amazon House pricing

The live House reuses the funded operating forecast and the segment, debt, depreciation and dilution calculations above. Only an explicit research run publishes a new assessment. Changing a chart filter never reprices a decision. The Amazon comparison in the history fold keeps market multiples flat in all three scenarios. The live bear and bull scenarios also test historical changes in multiples.

- The 12-month primary price uses the segment basket for the first four forecast quarters. The cross-check uses forecast quarters five to eight for forward EBITDA. These fiscal windows can end before the corresponding target anniversaries. Debt and diluted shares use the end of forecast quarter four. The trailing P/E has no weight.
- Each base multiple is the median of eight consecutive post-filing observations. For each past quarter with that history and an observed multiple four quarters later, divide the later multiple by the prior median. Apply the 10th and 90th percentiles of these ratios to today's median in the bear and bull cases respectively. These overlapping samples are stress assumptions. They do not establish the probability of either outcome.
- The judge receives the actual prices, implied forward P/Es, financing and cash assumptions. Only approved probabilities weight the three primary prices. A material gap between the two market methods still defers entry. They share sales and capital structure inputs, so agreement alone is weak evidence.
- Reverse DCF asks how much cash must reach owners for the quoted price to earn a given return. The 12% illustration is one of three sensitivities. For a new entry, a higher market price target alone is insufficient. The funded present cash value must also cover the quote at the House cost of equity. A low cash value alone never triggers a sale.
- The current source review covers Amazon through September 2026. A later filing needs a new accession, mix review and financing reconciliation. Missing or mismatched evidence, non-retained explicit distributions, stale forecasts, unsupported horizons and incomplete price windows withhold the estimate. A later model cannot overwrite the evidence of an archived review.

Run `pytest -q tests/test_model_replay.py tests/test_amazon_house.py` in the backend test environment.

## Alphabet Class A

The Alphabet replay uses [original 10-Q and 10-K accessions](../backend/app/valuation_model/alphabet_filings.csv) for Q4 2015 through Q3 2026. Currency and share counts are in millions. The first post-filing GOOGL close in the study is May 4, 2016. To extend the reviewed file, use the first issued statement for each period. For flows, use the preceding full fiscal year plus current YTD less prior comparative YTD from the same interim report. Use the filed aggregate period-end share count with the [20-for-one split](https://www.sec.gov/Archives/edgar/data/1652044/000165204423000016/goog-20221231.htm) applied once. Treat all common classes at the Class A price. Use the debt on the balance sheet plus current debt and preferred liquidation preference, less cash and marketable securities. The debt series is an approximation, particularly for older current lease amounts. No separate value is assigned to private stakes. Record depreciation and Google Cloud sales from the cash statement and segment disclosures.

- P/OCF divides common market value by trailing operating cash flow. The EV/EBITDA check uses operating income plus reported depreciation, including impairment where grouped historically. The operating P/E proxy taxes operating income at a constant 21% and excludes all non-operating results. It differs from adjusted EPS.
- The Cloud sensitivity weights group revenue plus 25% of Cloud sales. This illustrates a relative premium inspired by a [published segment breakdown](https://research1.ml.com/C/?q=uENuCk7K1YN4OzMfM-K-ww#page=8). It is an exploratory specification with shorter coverage. The premium was selected with hindsight. The underlying historical prices and statements are dated.
- Require the full rolling warm-up period for Alphabet. The default uses eight previous filing observations. The study ending December 18, 2026 has 35 matched price dates and 31 complete 12-month outcomes. All forecasts are reconstructions using constant margin and the most recently known sales growth. At one year P/OCF and EV/EBITDA had mean absolute percentage errors of 29.94% and 30.33%, versus 26.17% for unchanged price. They fit contemporary prices well, but the trial provides no basis to assume a trading edge. EV/sales was marginally better at one year at 29.91% and worse for contemporaneous fit. The live forecast uses scenario budgets, different share paths and valuation stresses, so it has no such track record.

### Publication and spending

The House prices the first four projected quarters of cash from operations per funded share at the trailing median multiple. The cross-check adds estimated depreciation at the filed sales ratio to projected operating profit, applies an enterprise multiple and bridges to common shares. Apply the actual projected change in reserves and earmarked cash. Each model stresses its own multiple using prior observed one-year changes. Only the operating cash prices get the judge's weights. Real issuer outlook, quote date, historical prices, budget, funded shares, valuation legs and review must match. The separate equity DCF and the spending outlook can prevent entry even at a higher price target.

For the [September 2026 10-Q](https://www.sec.gov/Archives/edgar/data/1652044/000165204426000084/goog-20260930.htm) and [October earnings call](https://abc.xyz/investor/events/event-details/2026/2026-Q3-Earnings-Call-2026-Ujou16CTw9/default.aspx), the midpoint of $195–205B less $131.953B of filed purchases implies $68.047B for Q4. The 2027 direction is qualitative. Keep the House projection visible and separately stress $220B and $240B. A growing investment program can produce very different owner returns at similar operating multiples.

For this filing, first earmark operating surpluses for later shortfalls ahead of repurchases. The temporary liquidity limit assumes access to 10% of cash plus 80% of marketable government bonds outside cash equivalents. Deduct current debt, the full disclosed equity funding commitment and an estimated year of dividends. Reserve the excess of one-year purchase commitments over the corresponding modeled capex against that limit. This is conservative where commitments are already in operating costs. The assumed ability to monetize bonds, timing of contracted purchases, tax, refinancing and other calls on liquidity remain risks. No new loan or equity issuance funds a shortfall. The model gives no incremental liquidity credit for the November note proceeds. Draws must clear before the final cash-conversion year. Failure blocks publication.

A later filing, conflicting guidance or stale inputs require a refreshed source and funding check. Update the dated inputs and tests before extending this route. Do not use a previous filing's reserve or guidance on a new budget. Eligible house pricing is independent of the legacy Alphabet thesis and independent AI reports.

### Guidance and challenged scenarios

The GOOGL forecast, cache and target use the same dated instructions. The October outlook applies to the September 2026 filing through February 15, 2027 at most. An explicit House capex estimate in nominal US dollars for calendar 2027 scales the seasonal spending in forecast quarters 2–5 only. The January–December total is a model assumption. The issuer gave direction only. The quarterly cash path is reconciled again before publication.

An archived House Hold can stand even if the judge refuses probabilities. The company brief can show an unweighted range from the corresponding reviewed and reconciled market scenarios. This requires the same forecast, share prices, cases and no other blocking finding. The range is excluded from the target, scoring and entry decisions. An actual share distribution still prevents price comparisons. A reference to commercial distribution in a different passage from a security conversion is insufficient.

## NVIDIA

### What sets the price

For new NVIDIA reports on the structural growth route, **forward operating P/E** sets the 12-month target. **Forward enterprise value / gross profit** checks the market assumptions. The **multi-stage equity DCF and reverse DCF** test whether cash generation supports ownership and a new entry. The judge reviews the three cases before assigning weights. The calculation never averages valuation methods.

Both market methods use the same dated price and the same forecast. Months 1–12 set the starting multiples using the base forecast. At the one-year price date the corresponding forward window is months 13–24. The calculator prorates partial quarters. Keeping the base multiples unchanged avoids assuming a return to the higher market valuations observed in earlier quarters. Agreement can reflect shared assumptions.

- Operating EPS equals quarterly operating income times 0.83 divided by funded diluted shares, summed over the relevant window. The normalized 17% tax cancels from relative growth. Stock compensation stays in expenses. Investment gains on securities stay out. The displayed implied GAAP P/E uses a separate denominator.
- Divide the closing price by base operating EPS for months 1–12. For each case calculate operating EPS from the end of month 24 through the last modeled quarter, divided by earnings in the matching period one year earlier. Scale the starting P/E by the ratio of this growth factor to the base growth factor. Bound the adjustment by the 25th and 75th percentiles of one-year changes in trailing operating P/E. Multiply the resulting P/E by that case's forward operating EPS for months 13–24. Comparing to a constant multiple isolates the repricing effect.
- For the second price, opening enterprise value equals the closing price times filed diluted shares plus net debt. Divide by base gross profit over months 1–12. Apply each case's enterprise multiple to forecast gross profit for months 13–24, subtract unchanged net debt and divide by the funded target-date share count. Gross profit comes from quarterly sales times each modeled gross margin. The latest filing and the historical panel must match.
- The bear enterprise multiple applies the lower quartile of historical annual changes. The bull case allows half the relative gap between today's trailing enterprise multiple and the median at the prior eight filings, only if below that median, capped by the upper quartile. Historical changes use ratios at post-filing closes four fiscal quarters apart. At least 24 completed pairs and eight consecutive prior filings are required. The assumption that trailing multiple movements inform forward stress bounds is unproven. These overlapping observations do not establish scenario probabilities.
- The equity DCF applies eight filed quarters of operating cash less purchases of equipment and intangibles, relative to operating profit after normalized tax, to recurring modeled income. It accounts for funded repurchases, dilution, growth duration and mature margins. The reverse DCF solves for the growth required after forecast year three. The weighted **present** cash value must exceed the quote for a new Buy, even when the 12-month market outlook is favorable. A material difference between the base P/E and gross-profit prices still defers entry under the existing 35% or opposite-side rule.

### Prospective comparison

Track Record uses the three published scenario prices for each method and the same original judge weights. The one-year cash sensitivity excludes intervening distributions. The three estimates share a due date and are graded against the same closing price. Only the operating P/E target counts as the official House forecast. The scenario weights are judgmental. A missed or rejected review produces no substitute forecast.

Earlier records keep their original methods. The December 17 peer approach applied a premium to a two-company multiple of 26.36×, producing 30.78× and a $702.29 check against a $171.56 DCF. The first December 21 release used a $170.77 weighted DCF with a constant operating P/E check. The new method, `nvda-operating-2`, is scored separately. The historical chart below still tests simplified proxies. It cannot establish how the new forward models would have performed.

The [October 2026 quarterly filing](https://www.sec.gov/Archives/edgar/data/1045810/000104581026000101/nvda-20261025.htm) reports $25.474B of equity gains over nine months, $390B of multiyear supply commitments and weaknesses in controls. The [November earnings release](https://investor.nvidia.com/news/press-release-details/2026/NVIDIA-Announces-Financial-Results-for-Third-Quarter-Fiscal-2027/) and [call, page 7](https://s201.q4cdn.com/141608511/files/content_files/NVDA-3Q27-Earnings-Transcript.pdf#page=7) separate the extra week in fiscal Q4 from management's conditional FY2028 outlook. These instructions apply only to this filing from December 9 through February 15, 2027. The forecast fingerprint changes when the dated guidance expires.

### Historical comparison

The [NVIDIA filing series](../backend/app/valuation_model/nvidia_filings.csv) contains 44 observations from January 2016 through October 2026, each linked to the original 10-Q or 10-K. All amounts and shares are in millions. Compute trailing amounts from the preceding annual statement plus current YTD minus the comparative YTD in the same filing. Q4 flows are annual less nine months. Diluted share counts use the quarter's weighted average, split-adjusted by 40 before the 2021 split and by 10 until the 2024 split. Q4 shares use a day-weighted estimate from annual and nine-month averages. Net debt deducts cash and marketable securities, excluding separately identified public equity from FY2026 year-end. The January 2016 filing predates the local price series. Add a verified row for each later filing before extending this historical panel.

The first available close strictly after each filing sets the observation date. Use the latest quarter scaled to 52 weeks as the next annual run rate. Price at unchanged operating P/E or P/S scales the starting price by the ratio of that run rate to the trailing year, with shares fixed. Same-day values for these two checks would be circular and are omitted. Rolling multiple models instead use earlier observations and apply the run-rate **sales** growth factor once. DCF reconstructions use that starting sales growth, 30%, 40% or 50% mature operating margin and the common ten-year assumptions above. The historical archive lacks the original forward forecasts. These tests measure simple proxies. Only prospective Track Record entries can measure the live strategy.

Eight prior filings, first forecast May 2018, prices through December 18, 2026. Errors use the observed 12-month close as denominator. The four 2026 forecasts have no settled outcome.

| Price reconstruction | Mean absolute error, 31 observations | Median absolute error | Mean absolute error, 12 starts since 2023 |
| --- | ---: | ---: | ---: |
| EV / gross profit | 41.6% | 47.8% | 35.7% |
| Rolling P/S | 42.7% | 47.6% | 40.7% |
| Unchanged P/S | 43.8% | 44.6% | 30.6% |
| Unchanged operating P/E | 46.8% | 34.8% | 25.6% |
| Rolling GAAP P/E | 50.6% | 54.4% | 39.0% |
| Mechanical DCF, 40% mature margin | 67.0% | 70.3% | 64.2% |
| Unchanged share price | 45.8% | 43.4% | 41.2% |

EV/gross profit had the lowest mean error across the full period, but its median miss was large. The operating P/E check beat an unchanged price on 11 of 12 recent starts and only 7 of 19 earlier starts. The 2023 split is descriptive and the one-year periods overlap. Neither the economic DCF nor the operating P/E check has established a reliable trading advantage.

## Microsoft and ServiceNow

### What sets the 12-month target

- **Microsoft** uses forward operating P/E, with EV/gross profit as a check. The House taxes operating profit at 20% and excludes nonoperating investment gains and losses. [Microsoft’s earnings release](https://www.microsoft.com/en-us/investor/earnings/fy-2027-q1/press-release-webcast/) shows why OpenAI can distort GAAP comparisons. [RBC uses forward earnings](https://wealthwise.rbc.com/docs/6923fbda-86d3-4773-8bed-fa4f40571108.pdf#page=44). The House chooses its own earnings definition and multiple. [Microsoft’s October call](https://www.microsoft.com/en-us/investor/events/fy-2027/earnings-fy-2027-q1) includes finance lease commencements in capex. That budget differs from cash paid for equipment.
- **ServiceNow** uses forward EV/gross profit to capture both sales growth and cost of delivery. Price/operating cash flow checks whether collections support the valuation. The [FY2026 outlook](https://www.sec.gov/Archives/edgar/data/1373715/000137371526000095/erq3fy262.htm) implies 37% operating cash margin less 3% cash capex, leaving 34% before a 2-point acquisition-related add-back. Only the base case reconciles the full-year guidance to nine months of actuals to infer Q4. The adjusted 36% is unsuitable for the cash ledger.

Both start with today's price and the base forecast for months 1–12. Apply those multiples to each case’s months 13–24. Hold the base multiples flat. For bear and bull scenarios multiply each by the lower and upper quartiles of historical one-year changes in that issuer’s trailing multiple, measured as ratios. Hold net debt fixed in enterprise valuations. Only primary prices receive the judge’s weights. The checks share forecast inputs. Present DCF must still support entry.

### Historical comparison

The historical proxies use trailing statements because the original forward forecasts are unavailable. **Unchanged** holds the starting multiple and projects its denominator by its own last annual growth rate. **Rolling** applies the median of eight earlier filing multiples and grows the denominator at the trailing sales growth rate. Both hold shares and net debt fixed. DCF uses the mechanical assumptions above with a 35% mature margin.

Mean absolute percentage error against the 12-month close, prices through December 18, 2026. The first matched starts were October 25, 2018 for MSFT and May 9, 2018 for NOW. Recent starts begin in 2023.

| Method | MSFT all (29) | MSFT recent (12) | NOW all (31) | NOW recent (12) |
| --- | ---: | ---: | ---: | ---: |
| Unchanged price | 21.2% | 15.2% | 35.2% | 46.6% |
| Unchanged operating P/E | 20.4% | 19.3% | — | 98.6% |
| Unchanged EV/gross profit | 19.7% | 17.0% | 34.7% | 52.4% |
| Unchanged EV/sales | 20.0% | 17.2% | 35.4% | 52.9% |
| Unchanged price/operating cash flow | 22.2% | 21.7% | 38.2% | 54.3% |
| Rolling GAAP P/E | 19.5% | 15.5% | — | 143.8% |
| Rolling EV/gross profit | 21.3% | 13.5% | 43.8% | 50.8% |
| Rolling price/operating cash flow | 22.8% | 16.4% | 39.3% | 49.1% |
| Mechanical DCF | 42.1% | 50.2% | 41.8% | 40.3% |

Dashes exclude shorter NOW earnings samples. Both selected unchanged-multiple proxies for each company trailed a flat price on recent starts. The slight full-period improvement for NOW gross profit also masks a +21.2% signed mean error. The windows overlap. Use Track Record to judge the live forecasts.

### Filing basis

Each CSV links to the original SEC filings. Amounts and diluted shares are in millions. Estimate fiscal Q4 diluted shares from day-weighted annual and nine-month figures. Trailing flows use the last annual report plus current year to date less the comparative period. Only closes strictly after filing qualify.

- [MSFT](../backend/app/valuation_model/microsoft_filings.csv) has 41 filings from September 2016 through September 2026. For September 2017 through March 2018 use the [published FY2017 recast](https://www.sec.gov/Archives/edgar/data/789019/000119312517247395/d410488dex991.htm). Net debt includes borrowings and finance leases less cash and short-term investments. Through June 2017 use minimum capital lease payments less interest.
- [NOW](../backend/app/valuation_model/servicenow_filings.csv) has 44 filings from December 2015 through September 2026. The first predates available quotes. Multiply pre-split shares by five for the December 2025 split. For Q1–Q3 2018 sum four originally issued quarters to avoid mixing the old annual basis with recast prior periods. Deduct cash and marketable investments from short- and long-term debt. Both issuers exclude operating leases.

## Fundamental base value at month 12

The company brief compares the House market target with a separate enterprise value derived from operating cash flows. The House target weights bear, base and bull prices. To isolate pricing differences, the expanded comparison also expresses **both base cases** as enterprise value divided by the same months 13–24 net operating profit after tax (NOPAT), using the fundamental model’s shares and net debt. The multiple is an output of the calculation.

The deterministic calculation runs before the binding price-target calculation reads a quote. It receives only dates, base sales and operating income from the existing forecast, the issuer’s filing series, book equity and fixed policy assumptions. The shared operating forecast can already reflect management guidance and consensus earnings or revenue. The multiple calculation excludes prices, buyback projections, projected shares, market weights, beta, judge probabilities and other targets. Preview calls for the valuation agent and judge omit the benchmark.

### Assumptions in fundamental-1

| Issuer | Normalized tax | Nominal USD discount rate | Explicit years after month 12 | Risk considered |
| --- | ---: | ---: | ---: | --- |
| MSFT | 20% | 9% | 9 | Recurring contracts, data center utilization |
| NOW | 20% | 10% | 9 | Renewal rates, acquisition integration |
| NVDA | 17% | 11% | 6 | Customer concentration and hardware cycles |
| AMZN | 21% | 10% | 8 | Retail margins and cloud investment |
| GOOGL | 21% | 9.5% | 8 | Search economics and computing returns |

These are research assumptions. No optimization against share prices or historical accuracy went into choosing them. A discount rate one percentage point higher or lower reprices the same cash flows. That sensitivity covers one input and carries no probability.

1. Match 21 consecutive quarter ends from the SEC filing series to EDGAR book equity by period and filing date. The latest quarter and each of the preceding eight quarters define overlapping three-year windows. Take the four earlier windows with trailing sales growth and operating margin closest to the second forecast year, using squared distance in percentage points. Require rising sales and rising positive invested capital (book equity plus net debt). Include the latest window in the median of incremental sales divided by incremental capital. Acquisitions, write-offs and capital distributions can distort book-based ratios.
2. Prorate base operating flows across months 1–12 and 13–24. First-year free cash equals NOPAT less the increase in annual sales divided by that capital efficiency. Add a shortfall to net debt. Assume a surplus is distributed at year end and exclude it from the share price. Use the last filed diluted share count throughout. This simplified bridge omits financing costs, further dilution and repurchases. Stock compensation remains an operating expense.
3. At month 12, discount cash flows beginning with months 13–24. Start the next growth rate at the lowest of second-year growth, median growth of the four historical matches and 25%. Fade growth to 3% and operating margin to the historical median. Each year deduct the investment needed for the next year’s sales growth. Linearly move the capital required per added sales dollar from the historical estimate to mature after-tax margin divided by the discount rate. This assumes mature investments earn their cost of capital. Compare the first modeled change in NOPAT per dollar invested with the most recent three-year observation.
4. Capitalize the following year’s NOPAT times (1 − 3% / base discount rate) at the discount rate less 3%, and discount back to month 12. Add the present value of the explicit years. Subtract modeled net debt and divide by filed shares. Only now compare the result to the report quote.

For background on the investment and growth relationship, see [Damodaran’s valuation notes](https://pages.stern.nyu.edu/~adamodar/pdfiles/eqnotes/valpacket1spr24.pdf#page=195). The policies and dates here are specific to this app.

The benchmark has no vote in the House rating, entry test or paper strategies. New eligible publications save the estimate and the assumptions alongside the matching dated forecast. Track Record grades the benchmark separately against the 12-month outcome. Earlier reports can show a reconstruction from the saved forecast and current records matched to the original filing dates. Reconstructions never enter the scorecard. Incomplete inputs, blocked reviews and mismatched filings cannot supply a substitute target.
