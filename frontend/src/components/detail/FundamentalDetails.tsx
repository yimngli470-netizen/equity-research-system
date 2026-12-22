import type { FundamentalValue, PriceTargetInfo } from '../../api/client';
import './FundamentalDetails.css';

const usd = new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD'});
const billions = (millions: number) => usd.format(millions / 1000) + 'B';
const percent = (rate: number) => (100 * rate).toFixed(1) + '%';

type Props = {
  model: Extract<FundamentalValue, {status: 'ready'}>;
  target: PriceTargetInfo;
};

export default function FundamentalDetails({model: f, target}: Props) {
  const market = target.method.market_model;
  const carriesPrice = market?.version === 'msft-operating-1' ||
    market?.version === 'now-cash-1' || market?.version === 'nvda-operating-2';
  // Put both base prices on the same enterprise and forward-profit basis.
  const base = target.scenarios?.base?.blended;
  const implied = base != null && base > 0 ? (base*f.shares + f.net_debt) / f.nopat : null;
  const returnGap = f.latest_return == null ? null : Math.abs(f.incremental_return - f.latest_return);
  const highReturn = f.incremental_return > 1;
  const wideGap = returnGap != null && returnGap >= .10;
  const terminalHeavy = f.terminal_share >= 2/3;
  const sensitivity = [
    {rate: f.discount_rate - .01, value: f.high},
    {rate: f.discount_rate, value: f.value},
    {rate: f.discount_rate + .01, value: f.low},
  ];

  return <details className="fv-detail">
    <summary>
      <strong>How the two values differ</strong>
      <span>{f.reconstructed ? 'Rebuilt from saved forecast' : 'Research only'} · Due {f.target_date}</span>
      {target.price_at != null && <span>Both vs {usd.format(target.price_at)} on {target.method.price_date}</span>}
    </summary>
    <div className="fv-content">
      <p><b>Market target.</b> The House weights three scenarios. {carriesPrice
        ? 'The base case carries the report’s market multiple forward, so a higher starting quote raises the target.'
        : 'The base multiple comes from historical prices after filings.'} <b>Fundamental value.</b> This research
        estimate uses the same base operating forecast. It calculates a multiple from future cash flows before
        comparing the result with the quote. It leaves the rating and entry decision unchanged.</p>
      {implied != null && base != null && <p><b>Compare the two base cases.</b> With the same debt, shares and
        after-tax operating profit, the market model’s {usd.format(base)} implies <b>{implied.toFixed(2)}×</b>.
        Discounted cash flows support <b>{f.multiple.toFixed(2)}×</b> or <b>{usd.format(f.value)}</b>.</p>}
      {(terminalHeavy || highReturn || wideGap) && <div className="fv-watch">
        <b>Assumptions to test</b>
        {terminalHeavy && <> Cash flows beyond the explicit forecast account for <b>{percent(f.terminal_share)}</b> of enterprise value.</>}
        {(highReturn || wideGap) && <> The model assumes <b>{percent(f.incremental_return)}</b> on new capital
          {f.latest_return != null && <> versus <b>{percent(f.latest_return)}</b> over the last three years</>}.
          {highReturn ? ' A return above 100% may reflect an unusually small investment base.' : ' Check how much capital the next expansion needs.'}</>}
      </div>}
      <div className="fv-columns">
        <div>
          <h3>From operating profit to a share price</h3>
          <p>In months 13–24, sales grow {percent(f.revenue_growth)} and the operating margin is {percent(f.operating_margin)}.
            At {percent(f.tax_rate)} tax, that leaves {billions(f.nopat)} of after-tax operating profit.</p>
          <p>Shares stay fixed. {f.first_cash < 0
            ? <>Funding the first year’s growth adds {billions(-f.first_cash)} to net debt.</>
            : <>The model assumes the business distributes {billions(f.first_cash)} in first-year surplus cash. The share value excludes that distribution.</>}</p>
          <dl className="fv-math">
            <div><dt>Enterprise value at {f.multiple.toFixed(2)}× profit</dt><dd>{billions(f.multiple*f.nopat)}</dd></div>
            <div><dt>{f.net_debt < 0 ? 'Add net cash' : 'Less net debt'}</dt><dd>{billions(Math.abs(f.net_debt))}</dd></div>
            <div><dt>Divide by filed shares</dt><dd>{(f.shares/1000).toFixed(3)}B</dd></div>
            <div><dt>12-month base value</dt><dd>{usd.format(f.value)}</dd></div>
          </dl>
        </div>
        <div>
          <h3>What supports the multiple</h3>
          <p>After year two, the model limits growth to the lowest of forecast growth, the historical median and 25%.
            Sales growth moves from {percent(f.starting_growth)} to {percent(f.terminal_growth)}
            {' '}over {f.fade_years} years. Margins move toward the historical
            median of {percent(f.history_margin)}.</p>
          <p>Each $1 reinvested initially supports {usd.format(f.sales_to_capital)} in added sales the following year.
            Including margin changes, the first modeled return on new capital is {percent(f.incremental_return)}. Mature investment earns the assumed discount rate.
            {f.latest_return != null && <> The last three years imply {percent(f.latest_return)} from the change in
              after-tax operating profit divided by the change in invested capital.</>}</p>
          <p><b>Assumed discount rate of {percent(f.discount_rate)}.</b> {f.risk_reason}
            {!terminalHeavy && <> Cash flows beyond the explicit forecast account for {percent(f.terminal_share)} of enterprise value.</>}</p>
          <dl className="fv-rates" aria-label="Value with the discount rate one percentage point lower or higher">
            {sensitivity.map(s => <div key={s.rate}><dt>{percent(s.rate)}{s.rate === f.discount_rate && ' · base'}</dt>
              <dd>{usd.format(s.value)}</dd></div>)}
          </dl>
        </div>
      </div>
      <small>
        {f.reconstructed && 'Uses the saved operating forecast and current records for the original filing dates. '}
        <a href={f.source} target="_blank" rel="noreferrer">Filing through {f.period} ↗</a>
        {' · '}Median sales growth {percent(f.history_growth)} in the four prior periods closest in growth and margin
        {' · '}{f.history_periods.join(', ')}
      </small>
    </div>
  </details>;
}
