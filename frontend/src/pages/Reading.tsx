import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import type { Decision } from '../api/client';
import FundamentalDetails from '../components/detail/FundamentalDetails';
import { epsNotice } from '../components/detail/epsNotice';
import './reading.css';

const levels = {
  attention: 'Requires attention',
  investigate: 'Worth investigating',
  system: 'System issues',
  quiet: 'No change flagged',
};
type Level = keyof typeof levels;
type Risk = {kind: string; day?: string; text: string; note?: string};
type Brief = {
  ticker: string; name?: string; day?: string; held: boolean; weight: number | null;
  level: Level; title: string; reason: string; changed?: string; previous?: string; issue?: string;
  thesis?: string; driver?: string; next_test?: string; next_event?: string; period?: string;
  view?: {label: string; ownership?: string; entry: string; review?: string};
  metrics: [string,string][]; risks: Risk[]; target: number|null; target_day?: string; reference_only: boolean;
  conditional?: {low: number; base: number; high: number; check: number; dcf: number; spending: number; conflict: boolean};
  implied?: {required: number; modeled: number; years: number; price: number; date: string};
  independent: {author: string; verdict: string; near: number|null; price: number|null; due?: string; driver?: string; blocked: boolean}[];
  disputes: {title: string; driver?: string; test?: string}[];
};
type Queue = {rotation?: string; focus: string[]; rows: Brief[]; as_of: string};
type Filter = Level | 'priority' | 'all';
const fmt = new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'});
const price = (x?:number|null) => x == null ? '—' : fmt.format(x);
const pct = (x:number|null) => x == null ? '—' : (100*x).toFixed(1)+'%';
const gapPct = (x:number) => (x > 0 ? '+' : '') + pct(x);
const day = (v?:string) => v ? new Date(v+'T12:00:00').toLocaleDateString('en-US',{month:'short',day:'numeric'}) : '—';
const link = (t:string) => '/stock/'+encodeURIComponent(t);

function useBriefs(ticker?:string, membership?:string) {
  const [data, setData] = useState<{name?:string; value:Queue|null}>();
  useEffect(() => {
    const ctrl = new AbortController();
    let busy = false;
    async function load() {
      if (busy || document.hidden) return;
      busy = true;
      try {
        const url = '/api/track-record/briefing'+(ticker?'?ticker='+encodeURIComponent(ticker):'');
        const response = await fetch(url,{signal:ctrl.signal,cache:'no-store'});
        if (!response.ok) throw Error();
        const value = await response.json() as Queue;
        if (!Array.isArray(value?.rows)) throw Error();
        if (!ctrl.signal.aborted) setData({name:ticker,value});
      } catch { if (!ctrl.signal.aborted) setData({name:ticker,value:null}); }
      finally { busy=false; }
    }
    // Preserve the selected filter when account data arrives or refreshes.
    void load();
    const timer = window.setInterval(load,120000);
    document.addEventListener('visibilitychange',load);
    return () => {ctrl.abort();clearInterval(timer);document.removeEventListener('visibilitychange',load);};
  }, [ticker, membership]);
  return data?.name===ticker ? data?.value : undefined;
}

export function ReadingList({holdings}:{holdings?:string[]}) {
  const data = useBriefs(undefined, holdings?.join(','));
  const [filter, set] = useState<Filter>('priority');
  const rows = data?.rows ?? [];
  const priorities = rows.filter(r => r.level==='attention'||r.level==='investigate');
  const active = filter==='priority' ? priorities : filter==='all' ? rows : rows.filter(r=>r.level===filter);
  const rotated = data?.focus.filter(t=>rows.some(x=>x.ticker===t)) ?? [];
  const largest = rows.filter(r=>r.weight!=null).sort((a,b)=>b.weight!-a.weight!).slice(0,3);
  const aligned = !holdings || (rows.length===holdings.length && rows.every(x=>holdings.includes(x.ticker)));
  return <section className="reading" aria-label="Portfolio priorities">
    <header className="rd-top">
      <div><div className="rd-kicker">Investment review {data && ' · '+data.as_of}</div><h1>Portfolio</h1></div>
      <Link to="/track-record">Track record <span aria-hidden>↗</span></Link>
    </header>
    {!data || !aligned ? <p role="status" className="rd-empty">{data===null || !aligned
      ? 'Reading list unavailable. Check the detailed holdings below.' : 'Checking the latest reports…'}</p> :
    !rows.length ? <p className="rd-empty">Add a holding below to start your reading list.</p> : <>
      <div className="rd-counts" role="group" aria-label="Filter holdings">
        {(Object.keys(levels) as Level[]).map(k=><button key={k} type="button" className={'rd-'+k}
          aria-pressed={filter===k} onClick={()=>set(filter===k?'priority':k)}>
          <span><i/>{levels[k]}</span><strong>{rows.filter(r=>r.level===k).length}</strong></button>)}
      </div>
      <div className="rd-split">
        <section className="rd-list">
          <div className="rd-list-head"><h2>{filter==='priority'?'Read first':filter==='all'?'All holdings':levels[filter]}</h2>
            <button onClick={()=>set(filter==='priority'?'all':'priority')}>{filter==='priority'?'All '+rows.length+' holdings':'Back to priorities'} →</button>
          </div>
          {active.length===0 && <p className="rd-empty">{filter==='priority'?'No new investment flags. Check data issues separately.':'No holdings in this group.'}</p>}
          {active.map(r=><Link key={r.ticker} className={'rd-row rd-'+r.level} to={link(r.ticker)}>
            <div><b>{r.ticker}</b><small>{pct(r.weight)}{r.weight!=null && ' est.'}</small></div>
            <div><strong><i/>{r.title}</strong><p>{r.reason}</p></div>
            <div className="rd-date">{day(r.day)} <span aria-hidden>›</span></div>
          </Link>)}
          <div className="rd-foot">Ordered by evidence, urgency and estimated weight. System issues carry no investment signal.</div>
        </section>
        <aside className="rd-side">
          <div className="rd-kicker">Weekly rotation {data.rotation && ' · '+day(data.rotation)}</div>
          <h2>{rotated.length ? 'Deep reviews' : 'Review schedule'}</h2>
          <div className="rd-chips">{rotated.map(t=><Link key={t} to={link(t)}>{t} ↗</Link>)}
            {!rotated.length && <span>No recorded assignment yet.</span>}</div>
          {largest.length===3 && <div className="rd-weight"><strong>{pct(largest.reduce((a,r)=>a+r.weight!,0))}</strong>
            <p>Estimated in {largest.map(x=>x.ticker).join(', ')}. Check shared risks together.</p>
          </div>}
          <details><summary>Seven-hour reading plan</summary>
            <dl>{[['Scan for changes','40 min'],['One industry theme','90 min'],['Four company reviews','180 min'],
              ['Two disagreements','80 min'],['Risk and strategy','30 min']].map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
          </details>
          <Link to="/track-record#disagreements">Compare assumptions ↗</Link>
        </aside>
      </div>
    </>}
  </section>;
}

function RiskWatch({risk}:{risk:Risk}) {
  return <section className="rd-watch">
    <h3>{risk.kind==='guidance'?'Guidance · actuals pending':risk.kind==='near'?'Near a threshold':risk.kind==='breach'?'Triggered condition':'Verify the evidence'}</h3>
    <p>{risk.text}</p>{risk.note && <details><summary>Evidence review · {risk.day}</summary><p>{risk.note}</p></details>}
  </section>;
}

export function CompanyBrief({ticker, decision}:{ticker:string; decision:Decision|null}) {
  const data = useBriefs(ticker);
  const r = data?.rows.find(x=>x.ticker===ticker);
  if (!r) return <p className="rd-empty" role="status">{data===undefined?'Loading the decision brief…':'Summary unavailable. Open the dated reports below.'}</p>;
  const v = r.view;
  const band = r.conditional;
  const blocked = r.reference_only && !band;
  // The briefing refreshes independently. Never pair different report dates or targets.
  const pt = decision?.ticker === ticker && decision.date === r.day ? decision.price_target : null;
  const eps = pt ? epsNotice(decision) : null;
  const existing = eps && r.issue === 'Adjusted EPS needs comparable issuer figures.' ? null : r.issue;
  const issue = existing || (eps && pt?.method?.disagreement ? 'The valuation methods still disagree.' : null);
  const check = pt?.as_of === r.day && pt?.method?.status === 'ready' && !blocked && !band &&
    pt.price_target != null && pt.price_target === r.target && pt.method.target_date === r.target_day
    ? pt.fundamental_value : null;
  const fundamental = check?.status === 'ready' && check.as_of === r.day &&
    check.target_date === r.target_day && check.period === r.period ? check : null;
  const hurdle = r.implied;
  const watch = r.risks.find(x=>x.kind!=='monitor');
  const test = r.next_test || r.risks[0]?.text;
  const calls = r.independent;
  const same = calls.length===2 && !calls.some(x=>x.blocked) && calls[0].verdict===calls[1].verdict;
  return <section className={'reading rd-company rd-'+r.level} aria-label="Decision brief">
    <div className="rd-context"><strong><i/>{levels[r.level]}</strong><span>House review · {r.day||'unavailable'}</span>
      <Link to="/portfolio">{r.held ? (r.weight==null?'In portfolio':pct(r.weight)+' estimated weight'):'Portfolio'} ↗</Link></div>
    <div className={fundamental ? 'rd-verdict rd-paired' : 'rd-verdict'}>
      <div><span>Ownership · 1–3 years</span><b>{v?.ownership||'Unrated'}</b><small>{blocked?'Provisional':band?'House · '+v?.label:'House thesis'}</small></div>
      <div><span>New entry</span><b>{blocked?'Deferred':v?.entry||'Unrated'}</b><small>{blocked?'Evidence under review':band?'Target withheld':v?.label||'No rating'}</small></div>
      {fundamental ? <>
        <div><span>12m fundamental value</span><b>{price(fundamental.value)}</b>
          <small>Base case · {gapPct(fundamental.upside)}</small></div>
        <div><span>12m market target</span><b>{price(r.target)}</b>
          <small>Weighted{pt?.upside != null && ' · '+gapPct(pt.upside)}</small></div>
      </> : band ? <div><span>12-month scenarios</span><b>${Math.round(band.low)}–${Math.round(band.high)}</b>
        <small>Unweighted range</small></div> :
        <div><span>12-month {blocked?'reference':'house target'}</span><b>{price(r.target)}</b><small>{r.target_day?'Due '+r.target_day:'Valuation unavailable'}</small></div>}
      <div><span>Next check</span><b>{r.next_event?.match(/\d{4}-\d\d-\d\d/)?.[0]|| (r.issue?'Data review':'Next filing')}</b><small>{r.period?'Financials to '+r.period:'Check source dates'}</small></div>
    </div>
    {fundamental && pt && <FundamentalDetails model={fundamental} target={pt}/>}
    {check?.status === 'unavailable' && <p className="rd-notice"><b>Fundamental value unavailable</b> {check.reason}</p>}
    {(issue || eps) && <div className="rd-notice"><b>Data check</b> {[issue, eps].filter(Boolean).join(' ')}</div>}
    <div className="rd-story">
      <div>
        <h3>{r.thesis?'Investment thesis':'What to verify'}</h3>
        <p className="rd-thesis">{r.thesis||r.driver||'No linked house thesis. The full research history is below.'}</p>
        {r.changed && <div className="rd-change"><b>Since {day(r.previous)}</b> {r.changed}</div>}
        {watch && !r.issue?.includes('cash') && <RiskWatch risk={watch}/>}
        {hurdle && !r.issue && <section className="rd-hurdle">
          <h3>What the price assumes</h3>
          <p>At {price(hurdle.price)} on {hurdle.date}, the DCF needs <strong>{pct(hurdle.required)}</strong> annual net income growth for the {hurdle.years} years after year three. The house models <strong>{pct(hurdle.modeled)}</strong>.</p>
        </section>}
        {!!r.metrics.length && <div className="rd-metrics" aria-label={'Reported quarter '+r.period}>{r.metrics.map(([name,value])=>
          <div key={name}><small>{name}</small><strong>{value}</strong></div>)}</div>}
      </div>
      <div className="rd-question">
        <h3>{r.disputes.length?'What divides the estimates':'What matters most'}</h3>
        {r.disputes.length ? r.disputes.map((g,i)=><div key={i}><b>{g.title}</b><p>{g.driver}</p></div>)
          : <p>{r.driver||r.risks[0]?.text||'No same-run disagreement available.'}</p>}
        {test && <><h3>What would change the view</h3><p>{test}</p></>}
        <Link to={'/track-record?ticker='+encodeURIComponent(ticker)+'#disagreements'}>Inspect the assumptions →</Link>
      </div>
    </div>
    {!!calls.length && <div className="rd-independent">
      <div><h3>Independent views</h3><p>{same?'Same 3-year rating':calls.length===1?'One available view':calls.some(x=>x.blocked)?'Check comparability':'Different 3-year ratings'}</p></div>
      {calls.map(a=><div key={a.author}><b>{a.author==='opus'?'Opus':'Astra'} · {a.verdict}</b>
        <span>{a.blocked?'Price comparison withheld':'12m '+price(a.near)+'  /  3y '+price(a.price)}</span><p>{a.driver}</p></div>)}
    </div>}
  </section>;
}
