# Independent valuations for Amazon, Micron, Tesla and Flex

These four studies extend the [ServiceNow review](now-pilot.md) using the December 21, 2026 cutoff. They are dated research reconstructions. The model authors had seen earlier estimates. The operating calculations run without market prices, House forecasts, Opus or Astra inputs. A separate step compares the results with the seven eligible assessments in the original snapshot.

## Reproduce the review

Run from `backend` with the project dependencies installed. Choose a private folder outside the Git worktree.

```sh
PILOT="$HOME/.local/share/equity-research/pilot-review"
python -m app.valuation_model.pilot --directory "$PILOT" independent --report
python -m app.valuation_model.pilot --directory "$PILOT" independent --ticker MU --report
```

Both commands work with an empty output folder. Open the HTML path in the result. Each company has an expandable cash ledger, sources, financing checks, operating stresses, a rate and margin sensitivity table and a link to the full calculation in JSON. Omit `--report` to generate only the records.

For the analyst comparison, set `PILOT` to the folder holding the original [sealed five-company baseline](now-pilot.md) and replace `BASELINE_ID` with its digest.

```sh
python -m app.valuation_model.pilot --directory "$PILOT" independent --baseline BASELINE_ID --report
```

The runner seals all requested operating records before opening the baseline. The comparison requires the original USD quote date, issuer and reviewed report contents. A changed report requires review of its formulas and source digest. To inspect a company separately, pass its `--ticker`. Keep the baseline, HTML and JSON private. No live database, model call, web route, recommendation, portfolio action or performance grade is involved in either command.

## Read the differences

* **Present value** discounts free cash flow to the firm. Each path has at least twelve quarters, a transition to mature economics and perpetual reinvestment equal to growth divided by return on invested capital times after-tax operating profit. Cash, debt and other claims bridge to equity. Operating amounts and share counts are in millions unless labeled otherwise. Share prices are in USD.
* **Future value** reprices the remaining business on the requested date, carrying forward cash earned and financing costs to that date. A partial period accrues evenly. Positive surplus earns zero, debt rolls at par and the funding test checks period ends against modeled facilities. A shortfall makes the path conditional. Future intrinsic value can differ from a market price forecast.
* **Analyst comparison** starts on each report's exact target date. Follow the successive changes in operating assumptions, valuation method, claims, scenario weights and discretion. The attribution depends on substitution order. Published figures, formula results and residuals remain distinct. A close arithmetic match cannot establish that the underlying forecast was sound.
* **Expectations** holds the explicit forecast fixed and solves for the mature operating margin required by the close. For Flex only the continuing parent moves. An impossible margin or fleet success probability indicates the assumed range cannot explain the price.
* **Timing** matters. The December 21 model can use information unavailable to an earlier analyst. Repricing on a common target date does not eliminate that difference. The three independent scenarios are unweighted. No prospective accuracy can be inferred from this replay.

The Amazon supplier stress shortens payment terms from 72 to 62 days in Q1 2027. The first charge is ten days of trailing direct sales. Subsequent periods charge or release only the change in that balance. Beyond FY2030, the model holds the direct share of retail sales constant and funds growth in that balance through the terminal reinvestment rate. Equipment payables settle separately.

## Questions for the next review

| Company | What to test | What could change the conclusion |
| --- | --- | --- |
| [Amazon](../../backend/app/valuation_model/pilot/issuers/amzn_independent.py) | Compare AWS capacity additions, utilization, profit and funding needs. | The base spending plan exceeds the modeled borrowing allowance. Compare the funded lower-spending case and the cost of new financing before relying on base value. |
| [Micron](../../backend/app/valuation_model/pilot/issuers/mu_independent.py) | Track commodity prices, high-bandwidth memory mix within DRAM and fab investment. | Earlier price normalization or evidence of durable contracted margins changes cash generation. The Opus report predates the earnings update. |
| [Tesla](../../backend/app/valuation_model/pilot/issuers/tsla_independent.py) | Separate core operations, development spending and paid autonomous fleet economics. | Check fleet scale, paid utilization and unit cost. Astra included a transaction that [Tesla subsequently said it had stopped discussing](https://www.sec.gov/Archives/edgar/data/1318605/000162828026077532/tsla-20261207.htm). Preserve the historical target and inspect standalone scenarios separately. The baseline has no eligible Opus report. |
| [Flex](../../backend/app/valuation_model/pilot/issuers/flex_independent.py) | Reconcile continuing Flex, its retained Axiom interest and the separately distributed shares. | Verify [closing terms](https://investors.flex.com/news/news-details/2026/FLEX-BOARD-OF-DIRECTORS-APPROVES-SPIN-OFF-OF-AXIOM/default.aspx), entitlement, debt, supplier terms and Axiom margins. The package value applies only to an entitled holder if the separation closes. A parent-only quote cannot measure that return. |

## Verification

Run the targeted tests from `backend` with the project test environment configured.

```sh
python -m pytest -q tests/test_pilot_portfolio.py tests/test_pilot_amzn.py tests/test_pilot_mu.py tests/test_pilot_flex.py \
  tests/test_amzn_replay.py tests/test_mu_replay.py tests/test_flex_replay.py
```

To verify independence with the private data, compare the four operating record IDs from the empty-folder run and the comparison run using the same code. They must match. Repeating the comparison with identical inputs must return the same report and comparison IDs.
