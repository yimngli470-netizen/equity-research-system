import { useLive } from './ledger';

type MarketCheck = {
  review:string; status:'complete'|'partial'|'too_late'|'blocked'|'unavailable'; attempts:number;
  stocks:number|null; context:number|null; missing:string[]; required_missing:string[]; below_minimum:string[];
};

export type Coverage = {
  data_policy?:{limit:number; spacing:number; minimum:number; latest:MarketCheck|null}|null;
  first:string; last_original:string; first_recorded:string|null; expanded_reviews:number;
  registered:string[]; original:string[]; added:string[]; missing:string[]; context:number;
  holdings:number; covered:number; original_covered:number; shortlist:number;
  periods:{ phase:'original'|'expanded'; start:string; end:string; returns:Record<string,number|null> }[];
};

const percent = (v:number|null) => v == null ? '—' : (v*100).toFixed(2)+'%';
const names:Record<string,string> = {rules:'Rules',random:'Random',spy:'SPY'};

export function TechnicalCoverage({coverage:c}:{coverage?:Coverage|null}) {
  if (!c) return null;
  const policy = c.data_policy;
  const check = policy?.latest;
  const skipped = check && !['complete','partial'].includes(check.status);
  const intervals = c.periods.filter(p=>p.start!==p.end);
  return <details className="perf-details paper-coverage tech-universe">
    <summary>
      {c.registered.length} names registered from {c.first}
      <span>{c.holdings>0 && <>{c.covered}/{c.holdings} current holdings · </>}Up to {c.shortlist} shortlisted</span>
      {skipped && <span className="perf-red">{check.review} · Review skipped · {check.status==='too_late'?'Too late':check.required_missing.length?'Missing '+check.required_missing.join(', '):'Insufficient data'}</span>}
      {check?.status==='partial' && <span>{check.review} · Excluded {check.missing.join(', ')}</span>}
      {c.missing.length>0 && <span className="perf-red">Outside screen · {c.missing.join(', ')}</span>}
    </summary>
    <section>
      {check && <p><strong>{check.review} · {check.attempts} data {check.attempts===1?'attempt':'attempts'}</strong>
        {check.stocks!=null && <> · {check.stocks}/{c.registered.length} stocks and funds · {check.context}/{c.context} benchmarks</>}
        {check.below_minimum.length>0 && <> · Below minimum for {check.below_minimum.join(' and ')}</>}
        {skipped && <> · No new analyst decisions</>}</p>}
      <p>{c.first_recorded ? c.expanded_reviews+' expanded 010 reviews recorded.' : 'Waiting for the first verified expanded review.'}
        {' '}All four strategies rank the same available names. The SPY filter can block entries in 010 and 011.</p>
      {policy && <p>Up to {policy.limit} data checks, {policy.spacing} minutes apart. Each group needs {policy.minimum}% coverage.
        {' '}SPY, paper positions and pending orders always require valid data. Only the final capture goes to the analysts.</p>}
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
