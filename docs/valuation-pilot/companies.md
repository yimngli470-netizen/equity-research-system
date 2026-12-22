# Five issuer playbooks

[Roadmap and sequence](README.md) · [Shared calculation rules](engineering.md)

Each business model consumes the same dated forecast, produces a quarterly operating and cash schedule and names its largest uncertainty. A company adapter maps disclosures to inputs. Shared code owns discounting, security claims, reconciliation and outcomes. Issuer names here specify the pilot scope. Production route assignments and saved research remain private.

The links below are dated starting evidence available on December 21, 2026. A later run must identify the applicable filing, update period-specific guidance and retain the old evidence for replay. Never carry a transaction or guide forward solely because its ticker matches.

## NOW · Subscription software

**Decision to test.** Does organic growth produce enough additional cash per existing share after employee pay, acquisition spending and the cost of delivering AI features?

**Reuse.** Start with the [filing series](../../backend/app/valuation_model/servicenow_filings.csv), [software cash rules](../../backend/app/valuation_model/software_cash.py) and [software market checks](../../backend/app/valuation_model/software_market.py). Keep the split-adjusted share basis and seasonal Q4 cash reconciliation. The current Q3 2026 guidance bridge has a limited period and applies to the base case. Test expiry and bear/bull independence.

**Build.**

1. Forecast opening contracts, renewal and churn, net expansion, new customers and acquired cohorts on a common currency basis. Allocate contracted amounts to recognition periods. Use current remaining performance obligations as a coverage check. Adding those obligations to projected subscription revenue would count contracts twice.
2. Separate subscriptions from professional services. Bridge gross profit through infrastructure, selling, research, integration and administration costs to GAAP operating profit. Reconcile the ramp against the third year of the House forecast. Inspect statements about compute constraints against the [issuer's Q3 release](https://investor.servicenow.com/news/news-details/2026/ServiceNow-Reports-Third-Quarter-2026-Financial-Results/default.aspx) before using them as evidence.
3. Forecast billings and collections separately. Explain deferred revenue, receivables, capitalized commissions, acquired-intangible amortization, cash taxes, interest, capex and integration cash. Model normalization of upfront payments as growth slows. Charge ongoing acquisition cash when acquired growth is necessary. Tag historical consideration already paid as sunk and carry its financing.
4. Use fixed-share **owner cash** as the pilot's primary equity valuation. Deduct cash-equivalent equity pay once. Separately simulate dilution net of repurchases the company can afford. Reconcile to enterprise cash after removing financing effects. Do not capitalize employee pay as a free source of cash.

**First acceptance example.** Reconstruct the trailing year through September from the [2025 annual filing](https://www.sec.gov/Archives/edgar/data/1373715/000137371526000007/now-20251231.htm) plus [nine months of 2026 less the comparative period](https://www.sec.gov/Archives/edgar/data/1373715/000137371526000096/now-20260930.htm). In USD millions, operating cash 5,334 less capex 584 gives 4,750. Deduct 2,323 of share compensation to get 2,427, or 15.73% of 15,431 sales. This tests one historical proxy. It does not establish a forward margin.

**Reverse question and failure tests.** Solve for mature owner margin at fixed organic growth, then growth at fixed margin. Keep employee pay explicit. The result should fall if pay rises and shares stay flat. Show a collections-delay case with unchanged recognized sales. Test a zero-acquisition case with acquired growth removed, pre/post-Armis capital comparisons, split errors, and an attempted double deduction of buybacks and share expense.

**Market check.** Keep forward EV/gross profit and price/operating cash labeled as related estimates using the same starting price and forecast. Grade organic subscription growth, cash after equity pay, dilution and capex at the next disclosures. Use a separately labeled proxy if organic growth is undisclosed.

## AMZN · Segment cash and infrastructure

**Decision to test.** Does utilization of commissioned capacity produce returns above the cost of capital after replacement, energy, leases and additional construction?

**Reuse.** Keep [Amazon historical statements](../../backend/app/valuation_model/amazon_filings.csv), [segment market pricing](../../backend/app/valuation_model/amazon_house.py), [sales weights](../../backend/app/valuation_model/amazon_lenses.py) and [financing tests](../../backend/app/valuation_model/financing.py) as separate checks. Existing price calibrations and financing packages depend on specific filings. Update or withhold them on a new filing. The current sales basket combines advertising and other services.

**Build.**

1. Reconcile North America, International and AWS to the [filed Q3 segment totals](https://www.sec.gov/Archives/edgar/data/1018724/000101872426000040/amzn-20260930.htm). Advertising is another disclosure dimension. Carve it out of retail only when its revenue and cost allocations reconcile. Otherwise keep it inside geography and expose ad profitability as a sensitivity. Allocate corporate costs and shared assets once.
2. For AWS, distinguish construction, installed equipment, equipment in service and billable utilization. Roll forward capacity cohorts with commissioning delay, usage, realized price, depreciation lives, replacement, power and financing. Test early, delayed and stranded capacity. Historical spending earns future revenue only as capacity becomes usable. Estimate incremental spending still required under each path.
3. For retail, model volume, first-party versus seller mix, fee revenue, fulfillment costs and inventory/payables. Preserve the different gross and net revenue bases. Stress supplier terms separately. Reconcile segment investments and central outlays to the funded group cash budget.
4. Discount segment operating cash on a consistent enterprise basis. Deduct parent overhead and senior claims once. Reconcile cash, leases and debt to the funded balance. Separate strategic stakes from operating capital and from recurring investment income. For each asset, record ownership, conversion caps, dilution, marketability, tax and financing obligations. Distinguish a filing-based intrinsic case from an optional dated market mark. The [Anthropic prospectus](https://www.sec.gov/Archives/edgar/data/2130357/000162828026074944/anthropicpbc-424b4.htm?output=1) requires a new ownership basis. Replacing a carrying value with a quoted stake must remove the old value.

**Reverse question and failure tests.** Solve for cloud utilization or after-replacement cash margin under fixed retail assumptions. Report infeasible capacity explicitly. Hold capital efficiency fixed and vary growth twice, first with flat margins, then with margin compression. Show the profit erosion on existing sales separately. Delay commissioning by two quarters and check that growth cash shifts while committed spend remains. Reject duplicate advertising, lease principal in enterprise cash plus a second debt charge, and a stake included in both operating returns and surplus assets.

**Market check.** Track the segment basket and forward EBITDA check on their actual windows. The first four forecast quarters can differ from the next twelve months. Compare AWS revenue, operating margin and consolidated investment with filings. Label utilization as inferred unless the issuer discloses it.

## MU · Memory cycle

**Decision to test.** How much value comes from near-term scarcity and how much from cash earning power after supply catches up?

**Reuse.** Keep [cycle measurements](../../backend/app/measurement/normalized_earnings.py), [historical observations](../../backend/app/valuation_model/history.py), [sales normalization](../../backend/app/valuation_model/scale.py) and the existing disagreement warning. Label the legacy mid-cycle P/E as an effective historical P/S check. Applying the same margin to the historical denominator and projected earnings cancels that margin.

**Build.**

1. Split commodity DRAM, high-bandwidth memory (HBM), NAND and other revenue. HBM is included in DRAM in [Micron's filing](https://www.sec.gov/Archives/edgar/data/723125/000072312526000044/mu-20261203.htm). Use either DRAM with a mix adjustment or mutually exclusive component rows. Where only growth is reported, use documented volume and selling-price indices tied to reported dollars. Preserve the volume-price interaction.
2. Forecast bits delivered, price per bit, mix, cost per bit, yield, customer commitments, utilization and inventory. Link production capacity to fab and packaging spending with a commissioning lag. Model tax, working capital, maintenance, expansion, grants and deposits explicitly.
3. Separate contracted scarcity, oversupply and sustainable conditions. Preserve the explicit forecast, then extend through a defensible normalized year even if the first three years are all unusually strong. Test an earlier price decline, prolonged HBM scarcity and a lower cost curve. Avoid capitalizing peak margins in perpetuity.
4. Reconcile the [reported cash and investment balances](https://investors.micron.com/news/press-release/2026/Micron-Technology-Inc--Reports-Record-Results-for-the-First-Quarter-of-Fiscal-2027/) to genuinely distributable liquidity. Keep refundable deposits reserved or schedule their repayment, with one economic deduction. Track gross capex and incentives separately, including any restrictions on distributions.

**Reverse question and failure tests.** At a fixed bit path, solve for sustainable selling prices or normalized free cash margin. Compare an equal-sales case with different unit costs. The old P/S check will be unchanged while intrinsic cash should move. Require a credible downside scenario, but never force it below the quote. Test a funding gap, grant timing, refundable deposits, inventory build and a cycle lasting beyond the forecast.

**Market check.** Compare through-cycle cash yield and margins with prior cycles on consistent share units. Track price, volume, inventory, gross margin and net fab cash by disclosure. Keep screen normalization and risk flags outside the pilot.

## TSLA · Existing businesses and contingent operations

**Decision to test.** What share of the price requires future businesses beyond the cash generated by autos, energy and services?

**Reuse.** Keep [capital planning](../../backend/app/valuation_model/cash_budget.py), [share funding](../../backend/app/valuation_model/funding.py) and stale-report guards. Use [Tesla's quarterly filing](https://www.sec.gov/Archives/edgar/data/1318605/000162828026066775/tsla-20260930.htm) and [operating volumes](https://ir.tesla.com/press-release/tesla-third-quarter-2026-production-deliveries-and-deployments) together. The existing route asks the analyst to separate activities but does not calculate a complete sum of the parts.

**Build.**

1. For autos, bridge external deliveries, effective selling prices, leasing, mix, unit costs, warranty and regulatory credits. Keep existing paid assistance software in one business only. For energy, model delivered GWh, price per kWh, mix, backlog and manufacturing investment. Reconcile service, charging, corporate and shared development costs to reported totals.
2. Model incremental autonomy using the probability and timing of approval, deployment ramp, active fleet, annual paid miles, pricing, insurance, support, replacement and fleet ownership. Use mutually exclusive operating outcomes, including delay and failure. Keep unavoidable development spending in failure. Exclude internal fleet transfers from external sales and deduct lost auto or software profit when relevant.
3. Show core-only equity first. Add incremental expected cash only when supported. If success odds lack a defensible basis, show conditional values and break-even odds. Leave robotics and other unmeasured projects outside the priced base and disclose what the remaining premium could represent.
4. Reconcile new funding, other assets, minority claims, share classes and contingent awards by state. Use a separate diluted-share sensitivity when the award conditions cannot be established. An issued restricted share cannot be added twice. Treat an annual capex lower bound as an inequality on matched spending, never as an exact point estimate.

**Reverse question and failure tests.** Solve for paid fleet size or net cash per mile after the core valuation. Show when required probability exceeds 100% before imposing bounds. Zero success removes incremental upside, while committed costs remain. Test simultaneous delay and cost overrun, negative cash with and without funding, and no duplicate assistance revenue.

**Market check.** Report core multiples and the unexplained price premium separately. Track deliveries, storage, cash investment and verified paid service activity. Marketing announcements cannot settle a paid-mile forecast.

## FLEX · Manufacturing and a change in what one share owns

**Decision to test.** What will an investor who owns an entitled original share receive, and what are the economics of each resulting company?

**First parallel work item.** Freeze the terms known on each observation date. [Flex's announcement](https://investors.flex.com/news/news-details/2026/FLEX-BOARD-OF-DIRECTORS-APPROVES-SPIN-OFF-OF-AXIOM/default.aspx) and [Nasdaq's notice](https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2026-947) describe the following planned sequence. Confirm effectiveness and any revisions before changing security basis.

| Date or event | Claim and handling |
| --- | --- |
| December 21, 2026 record date | Preserve the original holding and terms. A later regular-way sale before distribution can convey the entitlement. Record date alone does not determine ownership. |
| Expected December 28–31 trading | Distinguish regular FLEX carrying the right, FLEXV excluding it, and AXMVV when issued. Never treat these as three independent assets of one investor. |
| Scheduled January 4, 2027 distribution and ex-date | On confirmation, track ex-distribution FLEX and one AXM per entitled original share. Flex expects to distribute 88% of Axiom and retain 12%. Verify the actual ratio and any changed terms. |
| Delay, cancellation or missing leg | Retain the last verified basis or withhold the comparison. Record what is missing. Never infer completion from the calendar alone. |

**Reuse.** Keep [supplementary compensation checks](../../backend/app/valuation_model/compensation.py) and the [distribution review guard](../../backend/app/assessments/performance.py). The existing alternative path requires eight quarters and two annual ties. For a public regression, [Flex's September filing](https://www.sec.gov/Archives/edgar/data/866374/000086637426000042/flex-20260925.htm) distinguishes $43M of quarterly expense from $94M year to date. Missing pay is unknown. Recheck it after separation.

**Build.**

1. Reconcile historical consolidated accounts to continuing Flex and Axiom using the [information statement](https://www.sec.gov/Archives/edgar/data/866374/000119312526495915/d176167dex991.htm). Allocate new debt, preferred claims, proceeds, transaction costs, shared services, dis-synergies, stranded costs and employee awards. Eliminate transfers between the two businesses. Keep forecasts on a consistent reporting perimeter.
2. Model manufacturing value added, pass-through sales, customer contracts, backlog conversion, production yields, inventory turns and supplier terms for each company. Prefer cash after working-capital investment to a consolidated sales multiple.
3. Derive ex-FLEX equity as remaining operations net of claims plus the value of retained AXM shares, net of documented restrictions or disposal costs. Divide by FLEX shares. Add the distributed AXM shares per entitled original share to value the package. A quoted ex-FLEX price already includes the retained stake. Do not add it again.
4. Freeze event status, security IDs, entitlement ratio, effective and observation dates and raw versus adjusted price basis. Reset multiple histories across the perimeter change. Link the child as a valuation leg without automatically enrolling another stock in coverage.

**Reverse question and failure tests.** Solve for the remaining company's required value-added margin at a specified child value. As a synthetic test, a $60 ex-parent and $25 child at one-for-one imply $85 for the package. A holder who bought ex receives only the $60 claim. Test entitlement transfer, revised terms, a missing child close, and an already adjusted series. No loss is inferred solely from the parent's ex-date price drop.

**Market check.** Reconcile simultaneous cum-rights, ex-rights and when-issued quotes when available. Grade against the original property on matched dates. Keep results pending if the ownership basis or adjusted-price history is ambiguous.
