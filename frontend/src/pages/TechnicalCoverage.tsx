import { useLive } from './ledger';

export type Coverage = {
  first:string; last_original:string; first_recorded:string|null; expanded_reviews:number;
  registered:string[]; original:string[]; added:string[]; missing:string[]; context:number;
  holdings:number; covered:number; original_covered:number; shortlist:number;
  periods:{ phase:'original'|'expanded'; start:string; end:string; returns:Record<string,number|null> }[];
};

const percent = (v:number|null) => v == null ? '—' : (v*100).toFixed(2)+'%';
const names:Record<string,string> = {rules:'Rules',random:'Random',spy:'SPY'};

export function TechnicalCoverage({coverage:c}:{coverage?:Coverage|null}) {
  if (!c) return null;
  const active = !!c.first_recorded;
  const intervals = c.periods.filter(p=>p.start!==p.end);
  return <details className="perf-details paper-coverage tech-universe">
    <summary>
      {c.registered.length} names {active?'screened since '+c.first_recorded:'registered from '+c.first}
      <span>{c.holdings>0 && <>{c.covered}/{c.holdings} current holdings · </>}Up to {c.shortlist} shortlisted</span>
      {c.missing.length>0 && <span className="perf-red">Outside screen · {c.missing.join(', ')}</span>}
    </summary>
    <section>
      <p>{active ? c.expanded_reviews+' expanded 010 reviews recorded.' : 'Waiting for the first verified expanded review.'}
        {' '}All four strategies rank the same names. The SPY filter can block entries in 010 and 011.</p>
      <dl>
        <div>
          <dt>Added · {c.added.length}</dt>
          <dd>{c.added.join(', ')}</dd>
          <dd>FLKR is a Korea ETF grouped with technology for position limits.</dd>
        </div>
        <div>
          <dt>Original {c.original.length} through {c.last_original}</dt>
          <dd>{c.original.join(', ')}</dd>
          {c.holdings>0 && <dd>This list covers {c.original_covered}/{c.holdings} current holdings.</dd>}
        </div>
      </dl>
      <p>The {c.context} benchmarks provide context. Eligibility does not guarantee a trade.
        {' '}The main table includes the full history. Balances, positions and orders carry forward.</p>
      {intervals.map(p=><p key={p.phase}>
        <strong>{p.phase==='original'?c.original.length:c.registered.length} names · {p.start} – {p.end}</strong>
        <br/>{Object.entries(p.returns).map(([k,v])=>(names[k]||k)+' '+percent(v)).join(' · ')}
      </p>)}
      {intervals.length>0 && <p>Returns use common closes after costs. The close before the first expanded review separates the two periods. Exposure can differ across accounts.</p>}
    </section>
  </details>;
}

export function CoverageInLog({review}:{review?:string}) {
  const {data,error} = useLive<{coverage?:Coverage;latest:string}>('strategies');
  if(error || !data || data.latest!==review) return null;
  return <TechnicalCoverage coverage={data.coverage}/>;
}
