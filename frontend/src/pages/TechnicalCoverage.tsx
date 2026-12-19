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
  return <details className="perf-details paper-coverage">
    <summary>
      {c.registered.length} names {active?'screened since '+c.first_recorded:'registered from '+c.first}
      <span>{c.holdings>0 && <>{c.covered}/{c.holdings} current holdings · </>}Up to {c.shortlist} shortlisted</span>
      {c.missing.length>0 && <span className="perf-red">Outside screen · {c.missing.join(', ')}</span>}
    </summary>
    <p>010, 011, 014 and 015 use the same list. The SPY trend filter can block new entries in 010 and 011.
      {' '}{c.context} market and sector benchmarks provide context. Holding a name does not guarantee a review or trade.</p>
    <p><strong>Added · </strong>{c.added.join(', ')}. FLKR is a Korea ETF grouped with technology for position limits.</p>
    <p><strong>Original {c.original.length} through {c.last_original} · </strong>{c.original.join(', ')}.
      {c.holdings>0 && <> This list covers {c.original_covered}/{c.holdings} current holdings.</>}</p>
    <p>{active ? c.expanded_reviews+' expanded control reviews recorded.' : 'Waiting for the first verified expanded review.'}
      {' '}The main table includes the full history. Balances, positions and pending orders carry forward.</p>
    {c.periods.map(p=><p key={p.phase}>
      <strong>{p.phase==='original'?c.original.length:c.registered.length} names · {p.start} – {p.end}</strong>
      <br/>{p.start===p.end?'Opening balance only.':Object.entries(p.returns)
        .map(([k,v])=>(names[k]||k)+' '+percent(v)).join(' · ')}
    </p>)}
    <p>Returns use common closes after costs. The first expanded review’s prior close ends the original period and starts the new one. Exposure can differ across accounts.</p>
  </details>;
}

export function CoverageInLog({review}:{review?:string}) {
  const {data,error} = useLive<{coverage?:Coverage;latest:string}>('strategies');
  if(error || !data || data.latest!==review) return null;
  return <TechnicalCoverage coverage={data.coverage}/>;
}
