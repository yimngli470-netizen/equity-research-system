import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import type { ConditionalForecast, Decision } from '../api/client';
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
type Publication = {day:string; verdict?:string; target:number|null; run:string; issued:string};
type Current = {
  pricing?:'rated_only'|'priced'|'withheld'; rating_basis?:string; target_reason?:string;
  conditional_forecast?:ConditionalForecast|null;
  recheck?:string; resolution?:string; eps_diagnostic?:string;
  label:string|null; ownership:string|null; entry:string; reason?:string; blocked:string[]; guard?:string;
  target:number|null; target_day?:string; quote:number|null; quote_day?:string; original_quote:number|null; original_day?:string;
  expected_close?:string; trend:number[]; change_pct:number|null; requested?:string; run_id?:string; issued?:string;
  attempts:Record<string,string>; last_valid?:Publication; last_published:Record<string,Publication>;
  position:string; portfolio_guard:string; street:number|null; forecast_id?:number; specialist_id?:string;
};
type Check = {title:string; question:string; finding:string; test:string; basis:string; status:string;
  checks:{label:string;value:string;detail:string}[]};
type Health = {status:string;reason?:string;checked_at?:string; changes:{message:string; observed_at:string}[];
  jobs:Record<string,{status:string}>; feeds:Record<string,{state:string; reason?:string}>};
type Brief = {
  current: Current; monitoring: Health; investigation?:Check; distribution:boolean;
  ticker: string; name?: string; day?: string; held: boolean; weight: number | null;
  level: Level; title: string; reason: string; changed?: string; previous?: string; issue?: string;
  thesis?: string; driver?: string; review_test?: string; next_test?: string; next_event?: string; period?: string;
  view?: {eps_url?:string; eps_filed?:string; label: string; ownership?: string; entry: string; review?: string};
  metrics: [string,string][]; risks: Risk[]; target: number|null; target_day?: string; reference_only: boolean;
  conditional?: {low: number; base: number; high: number; check: number; dcf: number; spending: number; conflict: boolean;
    funding?: {shortfall: number; equity: number; shares: number}};
  implied?: {required: number; modeled: number; years: number; price: number; date: string};
  independent: {issued:string; near_stance?:string; near_due?:string; quote?:number;quote_day?:string; author: string; verdict: string; near: number|null; price: number|null; due?: string; driver?: string; blocked: boolean}[];
  disputes: {title: string; driver?: string; test?: string}[];
};
type Queue = {book:{reason:string; confirmed:boolean}; monitoring:{enabled:boolean; status:string;last_run?:{finished_at?:string; status:string};next_due?:string}; rotation?: string; focus: string[]; rows: Brief[]; as_of: string};
type Filter = Level | 'priority' | 'all';
const fmt = new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'});
const price = (x?:number|null) => x == null ? '—' : fmt.format(x);
const pct = (x:number|null) => x == null ? '—' : (100*x).toFixed(1)+'%';
const day = (v?:string) => v ? new Date(v+'T12:00:00').toLocaleDateString('en-US',{month:'short',day:'numeric'}) : '—';
const link = (t:string) => '/stock/'+encodeURIComponent(t);
const confidence = (f:ConditionalForecast) => f.confidence==='moderate'?'Moderate confidence':'Low confidence';
const estimateName = (f:ConditionalForecast) => f.kind==='market'?'Conditional price':'Conditional valuation';

function ForecastDetails({forecast:f}:{forecast:ConditionalForecast}) {
  return <details className="rb-forecast">
    <summary><strong>Base case assumptions</strong>
      <span>Bear {price(f.low)} · Bull {price(f.high)}</span>
      <span>{f.source==='reconstructed'?'Reconstructed · ':''}For {f.date}</span>
    </summary>
    <p><b>{f.method}</b> · {f.condition}</p>
    {f.check && <p>{f.check}</p>}
    {f.reason && <p><b>{confidence(f)}</b> · {f.reason}</p>}
    <p>The base case uses no scenario weights. Confidence describes support for the assumptions.
      The bear and bull cases show possible outcomes without assigning probabilities.
      {f.source==='reconstructed' && ' This estimate was rebuilt from saved inputs after the report was issued.'}</p>
  </details>;
}

function useBriefs(ticker?:string, membership?:string) {
  const [data, setData] = useState<{name?:string; value:Queue|null}>();
  useEffect(() => {
    const ctrl = new AbortController();
    let busy = false;
    async function load() {
      if (busy || document.hidden) return;
      busy = true;
      try {
        const url = '/api/track-record/briefing'+(ticker?'?ticker='+encodeURIComponent(ticker):'?coverage=true');
        const response = await fetch(url,{signal:ctrl.signal,cache:'no-store'});
        if (!response.ok) throw Error();
        const value = await response.json() as Queue;
        if (!Array.isArray(value?.rows) || value.rows.some(r=>!r.current)) throw Error();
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
  const rows = data?.rows.filter(r=>r.held) ?? [];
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
      <p className="rb-guard">{data.book.reason} <Link to="/today">Check all coverage →</Link></p>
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
            <div><strong><i/>{briefTitle(r)}</strong><p>{r.reason}</p><ForecastLine current={r.current}/></div>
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
          <CoverageStatus rows={rows}/>
          <details><summary>Seven-hour reading plan</summary>
            <dl>{[['Scan for changes','40 min'],['One industry theme','90 min'],['Four company reviews','180 min'],
              ['Two disagreements','80 min'],['Risk and strategy','30 min']].map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
          </details>
          <Link to="/track-record#disagreements">Compare assumptions ↗</Link>
        </aside>
      </div>
    </>}
    {data && aligned && <Comparison rows={data.rows}/>}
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
  const c = r.current;
  const forecast = c.conditional_forecast;
  const checkup = r.investigation;
  const outside = checkup?.checks.find(x=>x.label==='Model limitation');
  const band = r.conditional;
  const blocked = !c.label;
  // The briefing refreshes independently. Never pair different report dates or targets.
  const packet = decision?.price_target?.method.scenario_packet;
  const sameModel = c.specialist_id ? c.specialist_id === packet?.specialist_id
    : c.forecast_id && c.forecast_id === packet?.forecast_id && !packet?.specialist_id;
  const pt = decision?.ticker === ticker && decision.date === r.day && sameModel ? decision.price_target : null;
  const eps = pt && !c.recheck ? epsNotice(decision) : null;
  const existing = eps && r.issue === 'Adjusted EPS needs comparable issuer figures.' ? null : r.issue;
  const issue = c.reason || existing || (eps && pt?.method?.disagreement ? 'The valuation methods still disagree.' : null);
  const check = pt?.as_of === r.day && pt?.method?.status === 'ready' && !blocked && !band &&
    pt.price_target != null && pt.price_target === r.target && pt.method.target_date === r.target_day
    ? pt.fundamental_value : null;
  const fundamental = check?.status === 'ready' && check.as_of === r.day &&
    check.target_date === r.target_day && check.period === r.period ? check : null;
  const hurdle = r.implied;
  const watch = r.risks.find(x=>x.kind!=='monitor');
  const funding = band?.funding;
  const model = pt?.method.market_model;
  const eaton = pt && model?.version === 'etn-cycle-2' && pt.as_of === r.day && pt.price_target === r.target &&
    !blocked && !issue && (pt.method.status === 'ready' || pt.method.status === 'review_required') ? model : null;
  const test = !blocked && !issue && r.review_test ? r.review_test : funding ? 'Check the next spending outlook, operating cash flow and the mix of debt and new shares needed to fund the gap.'
    : c.resolution || checkup?.test || r.next_test || r.risks[0]?.text;
  // A historical change in the analyst's entry view must not contradict the live entry guard.
  const reportChange = r.changed?.split(' · ').filter(part =>
    !part.startsWith('Entry ') || (c.label && part.endsWith(' → '+c.entry))).join(' · ');
  const calls = r.independent;
  const same = calls.length===2 && !calls.some(x=>x.blocked) && calls[0].verdict===calls[1].verdict;
  return <section className={'reading rd-company rd-'+r.level} aria-label="Decision brief">
    <div className="rd-context"><strong><i/>{levels[r.level]}</strong><span>Research request · {r.day||'none'}</span>
      <Link to="/portfolio">{r.held ? (r.weight==null?'In portfolio':pct(r.weight)+(c.position==='estimated'?' estimated':' weight')):'Portfolio'} ↗</Link></div>
    <div className={fundamental || forecast ? 'rd-verdict rd-paired' : 'rd-verdict'}>
      <div><span>Ownership · 1–3 years</span><b>{blocked ? 'Under review' : c.ownership||'Unrated'}</b><small>{c.label?'House · '+c.label:'No current rating'}</small></div>
      <div><span>New entry</span><b>{c.entry}</b><small>Close {price(c.quote)} · {day(c.quote_day)}</small></div>
      {forecast ? <>
        <div><span>12m {estimateName(forecast).toLowerCase()}</span><b>{price(forecast.usd)}</b>
          <small>{confidence(forecast)}</small></div>
        <div><span>12m approved target</span><b>{price(c.target)}</b>
          <small>{c.target!=null?'Weighted · due '+c.target_day:'Withheld'}</small></div>
      </> : fundamental ? <>
        <div><span>12m fundamental value</span><b>{price(fundamental.value)}</b>
          <small>Cash model · base case</small></div>
        <div><span>12m market target</span><b>{price(r.target)}</b>
          <small>Weighted · due {c.target_day}</small></div>
      </> : band ? <div><span>12-month scenarios</span><b>${Math.round(band.low)}–${Math.round(band.high)}</b>
        <small>Reference only · target withheld</small></div> :
        <div><span>12-month target</span><b>{price(c.target)}</b><small>{c.target_day?'Due '+c.target_day:'Withheld'}</small></div>}
      <div><span>Next check</span><b>{r.next_event?.match(/\d{4}-\d\d-\d\d/)?.[0]|| (r.issue?'Data review':'Next filing')}</b><small>{r.period?'Financials to '+r.period:'Check source dates'}</small></div>
    </div>

    {forecast && <ForecastDetails forecast={forecast}/>}
    {check?.status === 'unavailable' && <p className="rd-notice"><b>Fundamental value unavailable</b> {check.reason}</p>}
    {issue && <div className="rd-notice"><b>Review</b> {issue}</div>}
    {c.rating_basis && <div className="rb-explain">
      {funding ? <><b>Target withheld</b> The base case spends ${funding.shortfall.toFixed(1)}B more than operations generate in the target year. Both market estimates use figures before capital spending.</>
        : eaton && c.target_reason === 'The judge challenged the modeled scenario range.'
        ? <><b>Target withheld</b> The base case depends on a higher valuation multiple. The downside case includes years when Eaton owned different businesses.</>
        : <><b>{forecast?'Target withheld':'Rating only'}</b> {c.rating_basis} {c.target_reason}</>}
    </div>}
    {c.eps_diagnostic && issue!==c.eps_diagnostic && <div className="rb-explain">
      <b>EPS evidence</b> {c.eps_diagnostic}
    </div>}
    {c.recheck && <div className="rb-explain">
      <b>EPS rechecked</b> {c.recheck} The original report is unchanged.{' '}
      {r.view?.eps_url?.startsWith('https://www.sec.gov/Archives/edgar/data/') &&
        <a href={r.view.eps_url} target="_blank" rel="noreferrer">Filing · {r.view.eps_filed} ↗</a>}
    </div>}
    {(c.original_day || outside) && <div className="rb-basis">
      {c.original_day && <>House analysis used <b>{price(c.original_quote)}</b> on {c.original_day}. </>}
      {fundamental && forecast && <>12m fundamental value <b>{price(fundamental.value)}</b> · </>}
      {fundamental && 'The cash estimate tests assumptions. It does not forecast a price decline. '}
      {outside && <b>The model range excludes a same-date alternative.</b>}
    </div>}
    <div className="rd-story">
      <div>
        <h3>{r.thesis?'Investment thesis':'What to verify'}</h3>
        <p className="rd-thesis">{r.thesis||r.driver||'No linked house thesis. The full research history is below.'}</p>
        {reportChange && !c.recheck && <div className="rd-change">
          <b>{r.previous === r.day ? 'Since the earlier same-day report' : 'Since '+day(r.previous)}</b> {reportChange}
        </div>}
        {watch && !r.issue?.includes('cash') && <RiskWatch risk={watch}/>}
        {hurdle && !r.issue && <section className="rd-hurdle">
          <h3>What the price assumes</h3>
          <p>At {price(hurdle.price)} on {hurdle.date}, the DCF needs <strong>{pct(hurdle.required)}</strong> annual net income growth for the {hurdle.years} years after year three. The house models <strong>{pct(hurdle.modeled)}</strong>.</p>
        </section>}
        {!!r.metrics.length && <div className="rd-metrics" aria-label={'Reported quarter '+r.period}>{r.metrics.map(([name,value])=>
          <div key={name}><small>{name}</small><strong>{value}</strong></div>)}</div>}
      </div>
      <div className="rd-question">
        <h3>{checkup ? 'The key question' : r.disputes.length?'What divides the estimates':'What matters most'}</h3>
        {funding ? <><b>How would Alphabet fund its investment?</b>
          <p>At ${band.spending.toFixed(0)}B of assumed 2027 spending, the base case needs ${funding.equity.toFixed(1)}B over three years.
          That would mean {funding.shares.toFixed(0)} million new shares at the modeled 30% discount. Financing is unconfirmed.</p></>
        : eaton ? <><b>How much depends on investors paying a higher multiple?</b>
          <p>The base scenario implies {price(eaton.cases.base.primary)} at {eaton.cash.median.toFixed(1)}× operating cash flow.
            At the report’s {eaton.current_multiple.toFixed(1)}×, the same cash flow implies {price(eaton.cases.base.no_rerating)}.
            The gross profit check gives {price(eaton.cases.base.check)} after net debt.</p></>
        : checkup ? <><b>{checkup.question}</b><p>{checkup.finding}</p></> : r.disputes.length ? r.disputes.map((g,i)=><div key={i}><b>{g.title}</b><p>{g.driver}</p></div>)
          : <p>{r.driver||r.risks[0]?.text||'No same-run disagreement available.'}</p>}
        {test && <><h3>{c.resolution ? 'What needs to clear' : 'What would change the view'}</h3><p>{test}</p></>}
        {checkup && <details className="rb-checks"><summary>{checkup.status==='limited'?'Model limits and evidence':'Assumptions and calculations'}</summary>
          {(funding || eaton) && <p><b>{checkup.question}</b> {checkup.finding}</p>}
          <p>{checkup.basis}</p>
          {checkup.checks.map((x,i)=><p key={i}><b>{x.label} · {x.value}</b><br/>{x.detail}</p>)}
          <p>These checks test assumptions. A value gap does not predict a loss.</p>
          {r.disputes.map((g,i)=><p key={i}><b>{g.title}</b> {g.driver}</p>)}
        </details>}
        <Link to={'/track-record?ticker='+encodeURIComponent(ticker)+'#disagreements'}>Inspect the assumptions →</Link>
      </div>
    </div>
    {fundamental && pt && <FundamentalDetails model={fundamental} target={pt}/>}
    <Lineage row={r} eps={eps}/>
    {!!calls.length && <div className="rd-independent">
      <div><h3>Independent views · {day(r.day)}</h3><p>{same?'Same 3-year rating':calls.length===1?'One available view':calls.some(x=>x.blocked)?'Check comparability':'Different 3-year ratings'}</p></div>
      {calls.map(a=><div key={a.author}><b>{a.author==='opus'?'Opus':'Astra'} · {a.verdict}</b>
        <span>{a.blocked?'Price comparison withheld':'12m '+price(a.near)+'  /  3y '+price(a.price)}</span><p>{a.driver}</p></div>)}
    </div>}
  </section>;
}

export async function coverageRows() {
  const response = await fetch('/api/track-record/briefing?coverage=true', {cache:'no-store'});
  if (!response.ok) throw Error('The latest coverage check failed. Ratings are hidden.');
  const data = await response.json() as Queue;
  return new Map(data.rows.map(r => [r.ticker, r]));
}

const at = (iso?:string) => iso ? new Date(iso).toLocaleString('en-US',{
  month:'short',day:'numeric',hour:'numeric',minute:'2-digit',timeZone:'America/New_York'
})+' ET' : 'unconfirmed';
const nameOf = (a:string) => ({house:'House',opus:'Opus',astra:'Astra'}[a] ?? a);
const pretty = (s:string) => s.replaceAll('_',' ');

function Lineage({row:r,eps}:{row:Brief;eps?:string|null}) {
  const c = r.current;
  const m = r.monitoring;
  const last = c.last_valid;
  return <details className="rb-lineage">
    <summary>Evidence and research history · {m.status==='unknown'?'Monitoring unconfirmed':pretty(m.status)}</summary>
    <p>{r.held ? 'Held' : c.position==='unheld'?'No recorded shares':'Unconfirmed'} · {c.portfolio_guard}</p>
    {eps && <p>{eps}</p>}
    <p>Request {at(c.requested)} · Original quote {price(c.original_quote)} on {c.original_day||'unknown date'} · Latest close {price(c.quote)} on {c.quote_day||'unknown date'}</p>
    <p>Last data check {at(m.checked_at)} · {m.reason || pretty(m.status)}</p>
    {Object.entries(m.feeds).filter(([,f])=>f.state!=='ok').map(([name,f])=>
      <p key={name}>{pretty(name)} · {pretty(f.state)} {f.reason}</p>)}
    {c.blocked.map(note=><p key={note}>{note}</p>)}
    {Object.entries(c.attempts).map(([a,state])=>{
      const prior = c.last_published[a];
      return <p key={a}><b>{nameOf(a)}</b> · {pretty(m.jobs[a]?.status || state)}
        {prior && <> · {prior.run===c.run_id?'Published':'Prior publication'} {prior.day} · {at(prior.issued)}</>}</p>;
    })}
    {last && (!c.label || last.run!==c.run_id) && <p>Prior reviewed target · {last.day} · {price(last.target)}. Historical only.</p>}
    {c.run_id && <small>Request ID · {c.run_id}</small>}
  </details>;
}

function Comparison({rows}:{rows:Brief[]}) {
  const [years,setYears] = useState(false);
  const [held,setHeld] = useState(false);
  const sorted = rows.filter(r=>!held || r.held).sort((a,b)=>a.ticker.localeCompare(b.ticker));
  return <details className="rb-compare">
    <summary>Compare forecasts <span>{rows.length} companies · House, Street, Opus and Astra</span></summary>
    <div className="rb-filters">
      <button aria-pressed={!years} onClick={()=>setYears(false)}>12 months</button>
      <button aria-pressed={years} onClick={()=>setYears(true)}>3 years</button>
      <label><input type="checkbox" checked={held} onChange={e=>setHeld(e.target.checked)}/> Holdings only</label>
    </div>
    <p>Each row uses one request. {years?'Only the independent analysts issue comparable 3-year forecasts.':
      'House ratings cover 1–3 years. Conditional estimates show the unweighted base case. Only approved targets count toward target accuracy. Entry is assessed separately.'}</p>
    <div className="rb-scroll" tabIndex={0} role="region" aria-label="Dated forecasts">
      <table><thead><tr><th>Company</th><th>Requested</th>{!years && <><th>House target</th><th>Conditional base</th><th>Entry</th><th>Street</th></>}
        <th>Opus</th><th>Astra</th></tr></thead>
        <tbody>{sorted.map(r=> <tr key={r.ticker}>
          <th><Link to={link(r.ticker)}>{r.ticker}</Link><small>{r.held?'Holding':'Watchlist'}</small></th><td>{r.day||'—'}</td>
          {!years && <><td>{price(r.current.target)}<small>{houseLabel(r.current)}</small></td>
            <td><ForecastCell forecast={r.current.conditional_forecast}/></td>
            <td>{r.current.entry}</td><td>{price(r.current.street)}</td></>}
          {['opus','astra'].map(a=>{
            const item = r.independent.find(x=>x.author===a);
            return <td key={a}>{price(years?item?.price:item?.near)}<small>
              {item?.blocked?'Withheld':item?(years?item.verdict:item.near_stance):pretty(r.current.attempts[a])}</small></td>;
          })}
        </tr>)}</tbody>
      </table>
    </div>
  </details>;
}

function ForecastCell({forecast:f}:{forecast?:ConditionalForecast|null}) {
  return f ? <>{price(f.usd)}
    <small>{f.kind==='market'?'Price':'Valuation'} · {f.confidence} confidence</small>
    {f.source==='reconstructed' && <small>Reconstructed</small>}
  </> : <>—</>;
}

function ForecastLine({current:c}:{current:Current}) {
  const f = c.conditional_forecast;
  return f ? <small className="rb-forecast-line">
    12m {estimateName(f).toLowerCase()} <strong>{price(f.usd)}</strong> · {f.confidence} confidence
    {f.source==='reconstructed' && ' · reconstructed'} · Entry {c.entry}
  </small> : null;
}

function briefTitle(r:Brief) {
  return r.current.conditional_forecast && r.title==='House rating only' ? 'Conditional estimate' : r.title;
}

type Selection = {ticker:string; reason:string; held:boolean; eligible:boolean; entry:string; house?:string};
type Screen = {selected:string[];eligible:string[];simple:string[];rows:Selection[];day:string};
type Outcome = {months:number;status:string;primary:boolean;missing?:string[];start?:string;end?:string;
  selected:number|null;eligible:number|null;simple:number|null;spy:number|null};
type Archive = Screen & {week:string;at:string;outcomes:Outcome[];later_entries:Record<string,string>};
type Discovery = {preview:Screen;history:Archive[];enabled:boolean;scheduled:boolean;fee:number};
function Opportunities() {
  const [data,set] = useState<Discovery|null>();
  useEffect(()=>{
    const ctrl = new AbortController();
    if (location.hash==='#opportunities') document.getElementById('opportunities')?.scrollIntoView();
    async function load() {
      try {
        const result = await fetch('/api/track-record/opportunities',{signal:ctrl.signal,cache:'no-store'});
        if(!result.ok) throw Error();
        const d = await result.json();
        if(!ctrl.signal.aborted) set(d);
      } catch { if (!ctrl.signal.aborted) set(null); }
    }
    void load();
    const timer = window.setInterval(()=>{if(!document.hidden) void load();},120000);
    document.addEventListener('visibilitychange',load);
    return ()=>{ctrl.abort(); clearInterval(timer); document.removeEventListener('visibilitychange',load);};
  },[]);
  const preview = data?.preview;
  return <section className="rd-list rb-opportunities" id="opportunities">
    <div className="rd-list-head"><h2>Research shortlist</h2><span>Watchlist · {day(preview?.day)}</span></div>
    {!preview||!data?<p className="rd-empty">{data===null?'Screen unavailable.':'Checking eligibility…'}</p>:
    <>
      {preview.selected.length===0 && <p className="rd-empty">No names qualify in the current preview. {preview.eligible.length} passed the data checks.</p>}
      {preview.selected.map(t=>{
        const r = preview.rows.find(x=>x.ticker===t)!;
        return <Link to={link(t)} key={t} className="rd-row"><b>{t}</b><span>{r.reason}</span><span>{r.house} · {r.entry} →</span></Link>;
      })}
      <details className="rb-lineage">
        <summary>Screen rules and exclusions · {preview.rows.filter(x=>!x.held).length} tracked names outside the portfolio</summary>
        <p>For research only. The first three by annual sales growth must have rising sales, positive free cash flow, stable or rising positive operating margins, a current House Buy or Hold and a recent data check. Cyclical companies need positive cash generation across five years.</p>
        {preview.rows.filter(x=>!preview.selected.includes(x.ticker)&&!x.held).map(x=>
          <p key={x.ticker}><Link to={link(x.ticker)}>{x.ticker}</Link> · {x.reason}</p>)}
      </details>
      <details className="rb-lineage">
        <summary>Weekly results · {data.history.length} recorded</summary>
        <p>{data.enabled && data.scheduled?'The first scheduled trading-day check each week saves the list, including empty weeks.':'Scheduled shortlist recording is off.'} The preview can change until then.</p>
        <p>Equal weights from the next session’s close. Adjusted returns after {Math.round(data.fee*10000)} basis points each way. Controls use all eligible companies, the three fastest sales growers and SPY. Missing names stay unresolved.</p>
        {data.history.map(s=><details key={s.week}><summary>Week of {s.week} · {s.selected.join(', ')||'Empty'}</summary>
          <p>Saved {at(s.at)} · Eligible {s.eligible.join(', ')||'none'} · Growth screen {s.simple.join(', ')||'none'}</p>
          {s.outcomes.map(o=><p key={o.months}><b>{o.months}m</b> · {o.start} – {o.end} · {o.status}
            {o.status==='complete' && <> · List {pct(o.selected)} · Eligible {pct(o.eligible)} · Growth {pct(o.simple)} · SPY {pct(o.spy)}</>}
            {o.missing && ' · Missing '+o.missing.join(', ')} {o.primary?' · Primary':o.start&&o.end&&s.selected.length?' · Overlapping':''}</p>)}
          {Object.entries(s.later_entries).map(([t,when])=><p key={t}>{t} · Subsequent eligible House rating {at(when)}</p>)}
        </details>)}
      </details>
    </>}
  </section>;
}

function houseLabel(c:Current) {
  if (!c.label) return 'Withheld';
  if (c.pricing==='rated_only' && !c.conditional_forecast) return c.label+' · rating only';
  return c.label+(c.recheck?' · EPS rechecked':'');
}

function CoverageStatus({rows}:{rows:Brief[]}) {
  const heldBack = rows.filter(r=>!r.current.label);
  const conditional = rows.filter(r=>r.current.label && r.current.target==null && r.current.conditional_forecast);
  const opinions = rows.filter(r=>r.current.label && r.current.target==null && !r.current.conditional_forecast);
  const targets = rows.filter(r=>r.current.label && r.current.target!=null);
  return <div className="rb-status">
    <p><strong>{rows.length-heldBack.length} House ratings</strong> · {targets.length} approved targets · {rows.filter(r=>r.current.entry==='Eligible').length} eligible entries</p>
    {([['Ratings withheld',heldBack],['Conditional estimates only',conditional],['Ratings without prices',opinions]] as const).map(([title,items])=>
      items.length>0 && <details key={title}>
        <summary>{title} <b>{items.length}</b></summary>
        {items.map(r=><Link key={r.ticker} to={link(r.ticker)}>
          <strong>{r.ticker}{r.current.label && ' · '+r.current.label} ↗</strong>
          <ForecastLine current={r.current}/>
          <span>{r.current.label ? r.current.target_reason : r.current.reason}</span>
        </Link>)}
      </details>)}
  </div>;
}

function PriorityRow({r}:{r:Brief}) {
  const warning = r.risks.find(x=>x.kind!=='monitor');
  const question = r.investigation?.question;
  const why = r.monitoring.changes[0]?.message || (warning?r.reason:r.current.reason||r.current.target_reason||r.changed||r.reason);
  return <Link className={'rd-row rd-'+r.level} to={link(r.ticker)}>
    <div><b>{r.ticker}</b><small>{r.held?(r.weight==null?'Held':pct(r.weight)+(r.current.position==='estimated'?' est.':'')):'Watchlist'}</small></div>
    <div><strong><i/>{!warning && !r.changed && !r.monitoring.changes.length && question && r.current.issued ? question : briefTitle(r)}</strong>
      <p>{why}</p><ForecastLine current={r.current}/><small className="rb-inline-label">{houseLabel(r.current)} · {day(r.day)}</small></div>
    <div className="rd-date">{houseLabel(r.current)}<small>{day(r.day)} →</small></div>
  </Link>;
}

export function Today() {
  const data = useBriefs();
  const [scope,set] = useState('all');
  if(!data) return <p className="rd-empty" role="status">{data===null?'Today is unavailable. Current recommendations are hidden.':'Reviewing the latest evidence…'}</p>;
  const rows = data.rows.filter(r=>scope==='all' || r.held===(scope==='held'));
  const held = data.rows.filter(r=>r.held);
  const monitored = rows.filter(r=>r.monitoring.status==='current'||r.monitoring.status==='degraded');
  const alert = rows.filter(r=>r.level==='attention');
  const pending = rows.filter(r=>r.level==='investigate').sort((a,b)=>
    Number(!!b.monitoring.changes.length)-Number(!!a.monitoring.changes.length) || Number(b.held)-Number(a.held));
  const first = [...alert,...pending.slice(0,Math.max(0,3-alert.length))];
  const rest = pending.filter(r=>!first.includes(r));
  const system = rows.filter(r=>r.level==='system');
  const quiet = rows.filter(r=>r.level==='quiet');
  const monitoring = data.monitoring;
  const incomplete = rows.filter(r=>Object.values(r.monitoring.jobs).some(x=>x.status!=='published'));
  return <section aria-label="Today" className="reading rb-today">
    <header className="rd-top"><div><div className="rd-kicker">{data.as_of} · New York</div><h1>Today</h1></div>
      <Link to="/track-record">Track record ↗</Link></header>
    <div className="rb-filters" role="group" aria-label="Review scope">
      {[['all','All coverage',data.rows.length],['held','Portfolio',held.length],['watch','Watchlist',data.rows.length-held.length]].map(([key,text,n])=>
        <button key={key} aria-pressed={scope===key} onClick={()=>set(String(key))}>{text} · {n}</button>)}
    </div>
    <div className="rd-split">
      <section className="rd-list">
        <div className="rd-list-head"><h2>Review first</h2><span>{alert.length} triggered · {pending.length} to investigate</span></div>
        {!first.length && <p className="rd-empty">{monitored.length===rows.length&&rows.length?'No priority items in the checked reports.':'No priority items reported. Monitoring is incomplete.'}</p>}
        {first.map(r=><PriorityRow key={r.ticker} r={r}/>)}
        {([[rest,'More to investigate'],[system,'Data and model issues'],[quiet,'No change flagged']] as const).map(([items,title])=>
          items.length>0 && <details className="rb-group" key={title}><summary>{title}<span>{items.length}</span></summary>
            {items.map(r=><PriorityRow key={r.ticker} r={r}/>)}</details>)}
      </section>
      <aside className="rd-side">
        <h3>Evidence check</h3><h2>{monitored.length} of {rows.length} checked</h2>
        <CoverageStatus rows={rows}/>
        <p>{monitored.filter(r=>r.monitoring.status==='degraded').length} partial checks · {rows.length-monitored.length} unconfirmed or blocked</p>
        <p>{monitoring.last_run?'Last refresh '+at(monitoring.last_run.finished_at)+' · '+monitoring.last_run.status:'No completed refresh recorded yet.'}</p>
        <p>{monitoring.enabled?'Next check '+at(monitoring.next_due):'Daily monitoring off'}</p>
        <details><summary>Research jobs · {incomplete.length} incomplete</summary>
          {incomplete.map(r=><p key={r.ticker}><Link to={link(r.ticker)}>{r.ticker}</Link> · {Object.entries(r.monitoring.jobs).filter(([,j])=>j.status!=='published').map(([a,j])=>nameOf(a)+' '+j.status).join(' · ')}</p>)}
          {!incomplete.length && <p>No outstanding recorded attempts.</p>}
        </details>
        <div className="rd-weight"><p>{data.book.reason}</p></div>
        <Link to="/portfolio">Portfolio and exposure →</Link>
      </aside>
    </div>
    <Opportunities/>
    <Comparison rows={rows}/>
  </section>;
}
