import type { PilotReview, Replay } from '../../api/independent';
import { money, change, title } from './independentFormat';

function AnalystGap({ report, superseded }: { report: Replay; superseded: boolean }) {
  const { steps, target, near, weighted, central } = report;
  const matched = steps[0].price;
  const gap = target - matched;
  const largest = steps.slice(1).reduce((a, b) => Math.abs(a.change) >= Math.abs(b.change) ? a : b);
  return <details className="iv-gap">
    <summary>
      <span className="iv-gap-name">{title(report.author)} · {report.issued}
        <small>{superseded ? 'Superseded transaction case' : 'Target for ' + report.target_date}</small>
      </span>
      <span>{money(matched)} → {money(target)} <b>{change(gap)}</b></span>
    </summary>
    <div className="iv-inset">
      {superseded && <p className="iv-warning">This target included a potential merger.
        The standalone scenario average was {money(weighted)}. The transaction case is preserved only for audit.</p>}
      <p>On {report.target_date}, the base DCF is {money(matched)}. The largest step changes the value by
        {' '}<strong>{change(largest.change)}</strong> (“{largest.label}”).</p>
      <div className="iv-overflow">
        <table className="iv-table iv-steps" aria-label={title(report.author) + ' price reconciliation'}>
          <thead><tr><th scope="col">Substitution in order</th><th scope="col">Change</th><th scope="col">Per share</th></tr></thead>
          <tbody>{steps.map((s, i) => <tr key={s.label}>
            <th scope="row">{s.label}</th><td>{i === 0 ? '—' : change(s.change)}</td><td>{money(s.price)}</td>
          </tr>)}</tbody>
        </table>
      </div>
      <p>Published central case <b>{money(central)}</b> · Weighted scenarios <b>{money(weighted)}</b>
        {' '}· Issued target <b>{money(target)}</b></p>
      {near != null && <p>For {report.near_date}, independent value is {money(report.near_independent)} and the
        published target is {money(near)}. {report.near_rebuilt == null ? 'The formula lacks a precise input.'
          : 'The displayed inputs give ' + money(report.near_rebuilt) + '.'}</p>}
      {report.notes.map(note => <p key={note}>{note}</p>)}
    </div>
  </details>;
}

export default function ValuationGaps({ data, retry }: { data: PilotReview; retry: () => void }) {
  const a = data.archive;
  if (!a) return <section className="iv-block">
    <h2>Historical comparison</h2>
    <p className="iv-sub">{data.archive_status === 'unconfigured'
      ? 'No private baseline is connected to this server.'
      : 'The private baseline could not be verified.'} The independent calculations are still available.
      {' '}<button className="iv-retry" type="button" onClick={retry}>Retry</button></p>
  </section>;

  const h = a.house;
  const base = data.cases.base;
  return <section className="iv-block">
    <div className="iv-row"><h2>What explains the gaps?</h2><small>Historical comparison · {data.as_of}</small></div>
    <p className="iv-sub">Open a report to trace the change from base DCF to the issued target on the same date.
      Each step depends on the order shown. The reports may predate the evidence in the pilot.</p>
    {data.ticker === 'FLEX' && <p className="iv-warning">Historical package prices assume entitlement to the distribution.
      Confirm actual terms before comparing with a post-separation quote.</p>}
    {a.reports.map(r => <AnalystGap key={r.author} report={r} superseded={data.ticker === 'TSLA'} />)}
    {!a.reports.some(r => r.author === 'opus') && <p className="iv-sub">No eligible Opus report in the snapshot.</p>}
    <details className="iv-fold">
      <summary>Archived House comparison and implied expectations</summary>
      <div className="iv-inset">
        {h.status === 'published'
          ? <p>On {h.date}, the House weighted DCF was <strong>{money(h.fair)}</strong>.
              Its market target for {h.target_date} was <strong>{money(h.target)}</strong>.</p>
          : <p>Archived House status · {h.status.replaceAll('_', ' ')}.</p>}
        {a.benchmarks.length > 0 && <div className="iv-overflow"><table className="iv-table">
          <thead><tr><th>DCF benchmark</th><th>Present</th><th>12 months</th><th>36 months</th></tr></thead>
          <tbody>{[...a.benchmarks, { label: 'Independent base', ...base }].map(b =>
            <tr key={b.label}><th scope="row">{b.label}</th><td>{money(b.today)}</td>
              <td>{money(b.month_12)}</td><td>{money(b.month_36)}</td></tr>)}</tbody>
        </table></div>}
        <p>The {data.as_of} closing price was {money(a.close)}.</p>
        {a.reverse.map(note => <p key={note}>{note}</p>)}
      </div>
    </details>
  </section>;
}
