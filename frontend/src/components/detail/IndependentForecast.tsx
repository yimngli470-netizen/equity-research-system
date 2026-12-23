import { useState } from 'react';
import type { Business, CashPeriod, OperatingCase, PilotReview, Scenario } from '../../api/independent';
import { billions, change, money, pct, title } from './independentFormat';

const amount = (x: number | null) => x == null ? '—' : (x / 1000).toLocaleString(
  'en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function CashTable({ rows }: { rows: CashPeriod[] }) {
  const max = Math.max(...rows.map(r => Math.abs(r.fcff)), 1);
  return <div className="iv-overflow" role="region" tabIndex={0} aria-label="Cash flow projections">
    <table className="iv-table iv-cash">
      <thead><tr><th>Period end</th><th>Sales</th><th>EBIT</th><th>Capex</th><th>FCFF</th>
        <th aria-hidden="true">Cash flow</th></tr></thead>
      <tbody>{rows.map(r => <tr key={r.end}>
        <th scope="row">{r.end}</th><td>{amount(r.revenue)}</td><td>{amount(r.ebit)}</td>
        <td>{amount(r.capex)}</td><td>{amount(r.fcff)}</td>
        <td aria-hidden="true"><div className="iv-axis">
          <span className={r.fcff < 0 ? 'iv-loss' : ''} style={{ width: 50 * Math.abs(r.fcff) / max + '%' }} />
        </div></td>
      </tr>)}</tbody>
    </table>
  </div>;
}

function BusinessCash({ leg, split }: { leg: Business; split: boolean }) {
  const [quarterly, setQuarterly] = useState(false);
  return <div className="iv-business">
    <div className="iv-row">
      <h3>{leg.name}</h3>
      <div role="group" aria-label={leg.name + ' forecast periods'} className="iv-toggle">
        <button type="button" aria-pressed={!quarterly} onClick={() => setQuarterly(false)}>Annual</button>
        <button type="button" aria-pressed={quarterly} onClick={() => setQuarterly(true)}>Quarterly</button>
      </div>
    </div>
    <p className="iv-sub">USD billions · EBIT is operating income. FCFF is free cash flow to the firm after reinvestment.
      Missing amounts appear as a dash.</p>
    <CashTable rows={quarterly ? leg.quarters : leg.annual} />
    <dl className="iv-rates">
      <div><dt>Discount rate</dt><dd>{pct(leg.rate)}</dd></div>
      <div><dt>Mature EBIT margin</dt><dd>{pct(leg.margin)}</dd></div>
      <div><dt>Perpetual growth</dt><dd>{pct(leg.growth)}</dd></div>
      <div><dt>Return on new capital</dt><dd>{pct(leg.roic)}</dd></div>
    </dl>
    <p className="iv-sub">Discounted operations {billions(leg.explicit)} plus continuing value {billions(leg.terminal)}
      {' '}and net financial claims of {billions(leg.claims)}, divided by {leg.shares.toLocaleString('en-US', { maximumFractionDigits: 2 })} million shares,
      give <b>{money((leg.explicit + leg.terminal + leg.claims) / leg.shares)}</b> per share
      {split ? ' before retained stakes or distribution adjustments' : ''}. Figures may differ slightly due to rounding.</p>
  </div>;
}

export function CashForecast({ path, scenario }: { path: OperatingCase; scenario: Scenario }) {
  return <section className="iv-block">
    <div className="iv-row"><h2>Operating assumptions and cash flow</h2><small>{title(scenario)} case</small></div>
    <details className="iv-fold">
      <summary>Business drivers and model checks</summary>
      <dl className="iv-assumptions">{[...path.assumptions, ...(path.checks ?? [])].map(p =>
        <div key={p.label}><dt>{p.label}</dt><dd>{p.value}</dd></div>)}</dl>
    </details>
    {path.legs.map(l => <BusinessCash key={l.name} leg={l} split={path.legs.length > 1} />)}
  </section>;
}

export function Sensitivities({ data }: { data: PilotReview }) {
  const { grid, stresses, cases, ticker } = data;
  const [chosen, choose] = useState(4);
  const [expanded, expand] = useState(false);
  const selected = grid[chosen];
  const base = cases.base;
  return <section className="iv-block">
    <div className="iv-row"><h2>How sensitive is the base case?</h2><small>Present value · USD per share</small></div>
    <div className="iv-sensitivities">
      <div>
        <h3>Discount rate and mature EBIT margin</h3>
        <p className="iv-sub">Select a cell to test a different discount rate (rows) and margin (columns).
          {ticker === 'FLEX' && ' Labels refer to continuing Flex. Both businesses move by the same percentage points.'}</p>
        <table className="iv-grid" aria-label="Base value at different discount rates and margins">
          <thead><tr><th>Rate</th>{grid.slice(0, 3).map(c => <th scope="col" key={c.margin}>{pct(c.margin)}</th>)}</tr></thead>
          <tbody>{[0, 3, 6].map(i => <tr key={i}><th scope="row">{pct(grid[i].rate)}</th>
            {grid.slice(i, i + 3).map((cell, j) => <td key={cell.margin}>
              <button type="button" aria-pressed={chosen === i + j} onClick={() => choose(i + j)}
                aria-label={pct(cell.rate) + ' rate, ' + pct(cell.margin) + ' margin, ' + money(cell.price)}>
                {money(cell.price)}
              </button>
            </td>)}
          </tr>)}</tbody>
        </table>
        <p className="iv-result" aria-live="polite">
          {pct(selected.rate)} rate · {pct(selected.margin)} margin<br />
          <strong>{money(selected.price)}</strong> {change(selected.price - base.today)} vs base
        </p>
        {base.legs.some(l => l.gap > 0) && <p className="iv-sub">The grid retains the base case funding gap.</p>}
      </div>
      <div>
        <h3>Operating and funding changes</h3>
        <p className="iv-sub">Each row changes one plan. An asterisk marks a funding shortfall.</p>
        <div className="iv-overflow iv-stresses" role="region" tabIndex={0} aria-label="Operating sensitivities">
          <table className="iv-table"><thead><tr><th>Variation</th><th>Present</th><th>Change</th></tr></thead>
            <tbody>{(expanded ? stresses : stresses.slice(0, 5)).map(s => <tr key={s.label}>
              <th scope="row">{s.label}{!s.funded && <b title="Funding shortfall"> *</b>}</th>
              <td>{money(s.today)}</td><td>{change(s.today - base.today)}</td>
            </tr>)}</tbody>
          </table>
        </div>
        {stresses.length > 5 && <button className="iv-retry" type="button" aria-expanded={expanded}
          onClick={() => expand(!expanded)}>{expanded ? 'Show fewer changes' : 'See all ' + stresses.length + ' changes'}</button>}
      </div>
    </div>
  </section>;
}
