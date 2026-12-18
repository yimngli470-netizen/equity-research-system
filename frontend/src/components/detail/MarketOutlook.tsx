import { useState } from 'react';
import type { MarketOutlookData } from '../../api/client';
import './MarketOutlook.css';

const money = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
const pct = (rate: number) => (100 * rate).toFixed(2) + '%';
const pe = (multiple: number) => multiple.toFixed(1) + '×';
const paths = ['unchanged', 'halfway', 'house'] as const;
const names = { unchanged: 'Fitted', halfway: 'Halfway', house: 'House' };
const cases = ['bear', 'base', 'bull'] as const;

export default function MarketOutlook({ data, recorded = false }: { data: MarketOutlookData; recorded?: boolean }) {
  const [months, setMonths] = useState(12);
  const h = data.horizons.find(x => x.months === months);
  if (!h) return null;
  const { base } = h.cases;
  const delta = base.prices.unchanged / data.reference - 1;
  return <section className="market-outlook" aria-label="Conditional price scenarios">
    <div className="mo-head">
      <span>{recorded ? 'At publication' : 'Preview'} · {money.format(data.reference)} on {data.price_date}</span>
      <div role="group" aria-label="Price horizon">
        {data.horizons.map(x => <button type="button" key={x.months} aria-pressed={x.months === months}
          onClick={() => setMonths(x.months)}>{x.months} months</button>)}
      </div>
    </div>
    <div aria-live="polite">
      <p>With base cash flows and a steady <b>{pct(data.rates.unchanged)}</b> discount rate, the model gives
        <strong> {money.format(base.prices.unchanged)} ({delta > 0 ? '+' : ''}{(100 * delta).toFixed(1)}%)</strong> by {h.date}.
        At <b>{pct(h.break_even_rate)}</b> the price would be flat before dividends.</p>
      {h.earnings_through > data.explicit_end &&
        <p className="mo-caution">The forward earnings estimate extends beyond {data.explicit_end} and relies on extrapolated annual profits.</p>}
    </div>
    <table>
      <caption>Price per share by business case and discount rate</caption>
      <thead><tr><th scope="col">Case</th>{paths.map(p =>
        <th key={p} scope="col">{names[p]}<small>{pct(data.rates[p])}</small></th>)}</tr></thead>
      <tbody>{cases.map(c => <tr key={c} className={'mo-' + c}>
        <th scope="row">{c}<small>{+(100 * h.cases[c].weight).toFixed(1)}%</small></th>
        {paths.map(p => <td key={p}>{money.format(h.cases[c].prices[p])}</td>)}
      </tr>)}</tbody>
      <tfoot><tr><th scope="row">Weighted</th>
        {paths.map(p => <td key={p}>{money.format(h.weighted[p])}</td>)}</tr></tfoot>
    </table>
    <p className="mo-note">The fitted rate matches the saved close using base cash flows. Halfway splits the difference in rates.
      Each column uses the original business weights. The model assigns no odds to the columns and makes no trade recommendation.</p>
    <details>
      <summary>Earnings, multiples and model limits</summary>
      <p>Base forward GAAP EPS goes from {money.format(data.current_eps)} to {money.format(base.eps)} for the year ending {h.earnings_through}.
        A flat share price would require {pe(h.flat_price_pe)} forward earnings. Keeping the original {pe(data.current_pe)} would give {money.format(h.constant_pe_price)}.</p>
      <p>The three base prices imply {pe(base.forward_pe.unchanged)}, {pe(base.forward_pe.halfway)} and {pe(base.forward_pe.house)} earnings.
        The steady-rate case rolls the same cash flows forward. It cannot independently predict a return.</p>
      <p>At the fitted rate, {(100 * data.terminal_fraction).toFixed(0)}% of the reference price comes from the terminal value with {pct(data.growth)} perpetual growth.
        A different cash-flow forecast would change the fitted rate. These sensitivities leave the house rating and paper trades unchanged.</p>
    </details>
  </section>;
}
