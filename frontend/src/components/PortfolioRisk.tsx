import type { Book } from '../api/client';
import './PortfolioRisk.css';

const percent = (v: number) => (100 * v).toFixed(1) + '%';
const signed = (v: number, unit = '%') => (v > 0 ? '+' : '') + (100 * v).toFixed(1) + unit;

export default function PortfolioRisk({ risk }: { risk: NonNullable<Book['risk']> }) {
  if (!risk.basis) return <section className="risk-summary" aria-label="Portfolio risk">
    <div className="risk-heading"><h2>Portfolio risk</h2></div>
    <p>{risk.issue}</p>
  </section>;
  const pair = risk.pairs?.[0];
  return <section className="risk-summary" aria-label="Portfolio risk">
    <div className="risk-heading"><h2>Portfolio risk</h2>
      {risk.basis && <span>{risk.basis === 'estimated' ? 'Estimated equity weights · cash excluded' : 'Share values and cash'}</span>}
      {risk.end && <time dateTime={risk.end}>Through {risk.end}</time>}
    </div>
    {risk.top && <div className="risk-grid">
      <div><span>Largest {risk.top.length === 1 ? 'holding' : risk.top.length + ' holdings'}</span>
        <strong>{percent(risk.top_weight)}</strong><span>{risk.top.join(' · ')}</span></div>
      <div><span>If {risk.top.length === 1 ? 'it falls' : 'each falls'} 20%</span>
        <strong>{signed(risk.shock)}</strong><span>Other prices unchanged</span></div>
      {pair && pair.corr > 0 && <div><span>Closest daily moves</span>
        <strong>{pair.a} + {pair.b}</strong><span>{pair.corr.toFixed(2)} correlation · {percent(pair.weight)} combined</span></div>}
      {risk.gap != null && <div><span>Hypothetical vs SPY · 63 sessions</span>
        <strong>{signed(risk.gap, ' pp')}</strong>
        <span>Current weights {signed(risk.mix)} · SPY {signed(risk.benchmark)}</span></div>}
    </div>}
    {risk.issue && <p>{risk.issue}</p>}
    {risk.basis && <details>
      <summary>Exposure and assumptions</summary>
      <p>A 20% fall in {risk.top[0]} alone would change the total by {signed(risk.single_shock)} if everything else stayed flat. These are hypothetical shocks.</p>
      {risk.gap != null && <p>We applied today’s weights at the start of {risk.start} through {risk.end}, using adjusted closing prices and zero return on cash. The difference versus SPY is in percentage points. Actual trades and historical weights are unknown.</p>}
      <div className="risk-tables">
        <div><strong>Sector weights</strong>
          {Object.entries(risk.sector_weights).map(([name, weight]) =>
            <div key={name}><span>{name}</span><b>{percent(weight)}</b></div>)}</div>
        {!!risk.pairs?.length && <div><strong>Daily return correlations · 63 sessions</strong>
          {risk.pairs.map(p => <div key={p.a + ':' + p.b}><span>{p.a} / {p.b} · {percent(p.weight)} combined</span><b>{p.corr.toFixed(2)}</b></div>)}</div>}
      </div>
    </details>}
  </section>;
}
