import { useLive } from './ledger';
import { Fragment, Suspense, lazy, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import Markdown from '../components/primitives/Markdown';
import type { EventProbabilityReport, HouseView, ReverseDcfTest } from '../api/client';
import ReverseDcf from '../components/detail/ReverseDcf';
import './performance.css';
import HouseComparison from './HouseComparison';
import type { ArenaData } from './Arena';

const StrategyOverview = lazy(()=>import('./StrategyOverview'));
const Arena = lazy(()=>import('./Arena'));

const desks = {house: 'House', opus: 'Independent Opus', astra: 'Independent Astra'};
type Desk = keyof typeof desks;
type Score = {
  deferred:number; opinions:number; opinion_hits:number;
  spaced:number; spaced_hits:number; reduce_hits:number; buy_hits:number; hold_hits:number; published: number; total: number; hits: number; graded: number; paired: number; paired_hits: number;
  target_hits: number; priced: number; tickers: number; mean_error: number|null; direction_hits: number; direction_count: number;
};
type Quarter = {day:string; filed:string; revenue?:number; eps?:number; operating?: number};
type Call = {
  house_view?:HouseView;
  differences?:string[];
  outlook_12m?:{date:string; target_usd:number|null; stance:string; driver:string};
  key: string; ticker: string; day: string; issued: string; status: string; rating?: string; author: Desk;
  model?: string; rationale?: string; target?: number; target_day?: string; implied?: number; tension?: boolean;
  legacy: boolean; due?: string; entry?: string; entry_price?: number; mark?: string; mark_price?: number;
  basis_changed?:boolean; deferred?:boolean; distribution_review?:boolean; outcome?:string; expected?:string; spaced?:boolean; correct?: boolean; target_hit?: boolean; reference?: number; reference_day?: string; attempts: number;
  stock?: number; spy?: number; excess?: number; reason?: string; issues?: string[]; latest_close?: number;
  analyst_quote?:number; analyst_quote_day?:string; analyst_move?:number; hurdle?:number;
  original_quarter?: string; original_eps?: number; original_revenue?: number;
  latest_quarter?: Quarter; before?:Quarter; during?:Quarter; risk_flags?:{message:string; level:string}[]; judge_leaning?:string;
  revision?: {deferred?:boolean; day:string; rating:string; target?:number; target_day?:string; model?:string};
  target_mark?: string; actual_price?: number; target_error?: number; target_issue?: string;
};
type Investigation = {
  title:string; lead:string; detail?:string[]; driver?:string; test?:string; hurdle?:ReverseDcfTest;
  analysts?:{author:Desk; driver?:string; test?:string; target?:number; quote?:number; annual?:number}[];
};
type MethodScore = {profile:string; policy:number; vintage:string; method:string; paired:boolean; issued:boolean;
  total:number; due_first:string; graded:number; tickers:number; hits:number; mae:number|null};
type PerformanceData = {investigations?:Record<string,Investigation[]>; method_scores?:MethodScore[]; months:number; rows:Call[]; summary:Record<Desk,Score>; as_of:string; portfolio:string[]};
type Account = {
  fees:number; modeled_slippage:number;
  equity:number; return_fraction:number; max_drawdown:number; mean_close_exposure:number; closed_trades:number;
  curve:[string,number][]; holdings:string[]; pending:{symbol:string; action:string; quantity:number}[];
  trades:{symbol:string; entry_session:string; exit_session:string; reason:string; net_pnl:number; quantity:number}[];
};
const arms = {ai:'Technical AI',core:'Rules only',random:'Random entry',spy:'Passive SPY'};
type Arm = keyof typeof arms;
type Book = Record<Arm,Account>;
type Paper = {verified:string|null; first:string; through:string|null; model:string; controls:{n:number; median:number; ahead:number};
  prior:Book; forward:Book; reviews:{review:string; session:string; status:string; picks:string[]; decisions?:{symbol:string;action:string;thesis:string}[]}[]};
const keys = <T extends object,>(o:T) => Object.keys(o) as (keyof T)[];
const price = (n?:number|null) => n == null ? '—' : n.toLocaleString('en-US',{style:'currency',currency:'USD'});
const pct = (n?:number|null, unit='%') => n == null ? '—' : (n*100).toFixed(1)+unit;
const pp = (n?:number) => pct(n,' pp');
// Historical statements do not consistently store currency. Avoid silently labeling EUR as USD.
const money = (n?:number) => n == null ? '—' : (n/1e9).toFixed(2)+'B';
const eps = (n?:number) => n == null ? '—' : n.toFixed(2);
const tone = (n?:number) => n == null ? '' : n < 0 ? 'perf-red' : n > 0 ? 'perf-green' : '';
const grade = (hit?:boolean) => hit == null ? 'Open' : hit ? 'Hit' : 'Miss';
const ratio = (hits:number,n:number) => n ? hits+' / '+n : 'None due';
const clean = (s?:string) => s?.replaceAll('_',' ').toLowerCase() || '—';

function Scores({summary}:{summary:Record<Desk,Score>}) {
  return <div className="perf-scores">{keys(desks).map(key=>{
    const s = summary[key];
    return <article key={key}>
      <h3>{desks[key]}</h3>
      <div className="perf-rate"><strong>{s.graded?pct(s.hits/s.graded):'—'}</strong>
        <span>{s.graded?ratio(s.hits,s.graded)+' rating hits · '+s.tickers+(s.tickers===1?' ticker':' tickers'):'No mature ratings'}</span></div>
      <div className="perf-bar"><i style={{width:pct(s.graded?s.hits/s.graded:0)}}/></div>
      <dl>
        {s.graded>0 && <>
          <dt>Non-overlapping hits</dt><dd>{ratio(s.spaced_hits,s.spaced)} · {pct(s.spaced_hits/s.spaced)}</dd>
          <dt>Always Buy / Hold / Reduce</dt><dd>{pct(s.buy_hits/s.graded)} / {pct(s.hold_hits/s.graded)} / {pct(s.reduce_hits/s.graded)}</dd>
        </>}
        {s.deferred>0 && <>
          <dt>Needs review / published</dt><dd>{s.deferred} / {s.published}</dd>
          <dt>Hits excluding deferrals</dt><dd>{ratio(s.opinion_hits,s.opinions)}</dd>
        </>}
        <dt>Matched rating hits</dt><dd>{ratio(s.paired_hits,s.paired)}</dd>
        <dt>Targets within 10%</dt><dd>{ratio(s.target_hits,s.priced)}</dd>
        <dt>Target direction hits</dt><dd>{ratio(s.direction_hits,s.direction_count)}</dd>
        <dt>Mean absolute error</dt><dd>{pct(s.mean_error)}</dd>
        <dt>Published / requested</dt><dd>{s.published} / {s.total}</dd>
      </dl>
    </article>;
  })}</div>;
}

function Explanation({r}:{r:Call}) {
  const latest = r.latest_quarter;
  return <div className="perf-detail">
    <div><strong>{r.model || desks[r.author]}</strong> · {new Date(r.issued).toLocaleString('en-US',{timeZone:'America/New_York'})} ET · {r.legacy?'Daily archive':r.key} · {r.attempts} recorded {r.attempts===1?'attempt':'attempts'}</div>
    {r.status==='published' && <>
      {r.house_view && <p><b>Ownership thesis</b> · {r.house_view.ownership || 'Unavailable'}{r.deferred && ' (provisional)'} · <b>New entry</b> · {r.house_view.entry}</p>}
      {r.deferred && <p><b>Needs review</b> · {r.house_view?.review === 'method_disagreement' ? 'Competing methods disagree. The reference price is conditional.' : r.house_view?.review === 'valuation' ? 'Entry requires an approved house valuation.' : r.house_view?.review === 'financial_reconciliation' ? 'The financial calculation could not be reproduced.' : 'The adjusted EPS comparison lacked verified issuer evidence.'} The system recorded Hold as a precaution. Only the separate opinion score excludes these deferrals.</p>}
      <div className="perf-review">
        <div><h4>Rating check</h4>
          <p>{r.entry?price(r.entry_price)+' on '+r.entry:'Awaiting entry'} {r.mark?' → '+price(r.mark_price)+' on '+r.mark:''}</p>
          <p>Stock {pct(r.stock)} · SPY {pct(r.spy)} · Gap {pp(r.excess)}</p>
          <p>{r.reason} · Due {r.due}</p></div>
        <div><h4>Original target</h4>
          <p>Reference {price(r.reference)} {r.reference_day && 'on '+r.reference_day}</p>
          <p>{r.target?price(r.target)+' ('+pct(r.implied)+') · '+(r.target_day || 'Undated, excluded from grading'):'No published target'}</p>
          {r.analyst_quote!=null && <p>Analyst quote {price(r.analyst_quote)} {r.analyst_quote_day} · {pct(r.analyst_move)} to target</p>}
          {r.hurdle!=null && <p>Required annual return {r.hurdle}%</p>}
          <p>{r.target_issue || (r.target_mark?'Actual '+price(r.actual_price)+' on '+r.target_mark+' · error '+pct(r.target_error):'Latest close '+price(r.latest_close))}</p>
        </div>
        <div><h4>Since this call</h4>
          <p>{r.revision?'Latest view on '+r.revision.day+' · '+(r.revision.deferred?'Needs review':clean(r.revision.rating))+' · '+price(r.revision.target)+(r.revision.target_day?' for '+r.revision.target_day:''):'No later view from this analyst'}</p>
          {r.original_quarter && <p>At registration · {r.original_quarter} · revenue {money(r.original_revenue)} · EPS {eps(r.original_eps)}</p>}
          {latest && latest.filed>r.day && <p>Later filing · {latest.day} · revenue {money(latest.revenue)} · EPS {eps(latest.eps)}</p>}
          {!r.original_quarter && <p>No matched starting financial snapshot.</p>}
        </div>
      </div>
      {r.correct===false && r.expected && <p><b>Why it missed</b> · {r.deferred ? 'The recorded fallback Hold was scored against the SPY band.' : 'The rating called for '+r.expected+'.'} {r.ticker} {r.outcome} over this window ({pp(r.excess)}).
        {r.target_day && r.mark && r.target_day>r.mark && ' Its target has a later deadline and gets a separate grade.'}
        {r.spaced ? ' This call counts in the non-overlapping sample.' : ' An earlier call already covers part of this period.'}</p>}
      {r.before && r.during && <p><b>Filings during the measured period</b> · {r.before.day} → {r.during.day} · Revenue {money(r.before.revenue)} → {money(r.during.revenue)} · Operating income {money(r.before.operating)} → {money(r.during.operating)} · EPS {eps(r.before.eps)} → {eps(r.during.eps)}. Amounts in reported units, reconstructed using current filing data. Later revisions and seasonal differences may affect this comparison.</p>}
      {(r.judge_leaning || !!r.risk_flags?.length) && <p><b>Original decision inputs</b> · {r.judge_leaning && 'Judge leaned '+clean(r.judge_leaning)+'. '}{r.risk_flags?.map(f=>f.message).join(' · ')}</p>}
      {r.tension && <p className="perf-red">Check the stance against the implied price move. Timing, risk, dividends or a different quote may explain the gap.</p>}
      {r.issues?.map((v,i)=><p key={i}>{v}</p>)}
    </>}
    {r.differences?.map(d=><p key={d} className="perf-pending">{d}</p>)}
    {r.outlook_12m && <p><b>12-month outlook</b> · {r.outlook_12m.stance} · {price(r.outlook_12m.target_usd)} by {r.outlook_12m.date} · {r.outlook_12m.driver}</p>}
    {r.rationale && <details open={r.status==='failed'}><summary>{r.status==='failed'?'Failure receipt':'Read the original reasoning'}</summary>
      <div className="perf-prose"><Markdown source={r.rationale}/></div></details>}
  </div>;
}

function MethodScores({scores}:{scores:MethodScore[]}) {
  const graded = scores.reduce((n,r)=>n+r.graded,0);
  const total = scores.reduce((n,r)=>n+r.total,0);
  if (!total) return null;
  return <details className="perf-guide">
    <summary>12-month valuation methods · {graded} of {total} estimates graded</summary>
    <p>Each estimate is one base-case calculation. A paired run has both methods on the same stock and date.
      We count a hit within 10% of the actual close. Average absolute error uses that close as the denominator.
      Deferred entries stay separate. Repeated forecasts can overlap.</p>
    {!graded && <p>No method has a verified outcome here yet. First due {scores.map(s=>s.due_first).sort()[0]}.</p>}
    <div className="perf-table" role="region" aria-label="Base case accuracy" tabIndex={0}>
      <table><thead><tr>{['Profile','Method','Comparison','Entry','Estimates','Stocks','Graded','Hits','Avg. error','Model'].map(h=><th key={h}>{h}</th>)}</tr></thead>
        <tbody>{scores.map(s=><tr key={[s.profile,s.policy,s.vintage,s.method,s.paired,s.issued].join('|')}>
          <td>{clean(s.profile)} · v{s.policy}</td><td>{s.method}</td><td>{s.paired?'Paired':'Single'}</td>
          <td>{s.issued?'Issued':'Deferred'}</td><td>{s.total}</td><td>{s.tickers}</td><td>{s.graded}</td>
          <td>{s.graded?ratio(s.hits,s.graded):'—'}</td><td>{pct(s.mae)}</td><td>{s.vintage}</td>
        </tr>)}</tbody>
      </table>
    </div>
  </details>;
}

function EventResults() {
  const {data, error} = useLive<EventProbabilityReport>('events');
  if (error || !data) return <p role="status">{error || 'Loading event forecasts…'}</p>;
  if (!data.n_primary_submissions) return <p>No event forecasts registered yet.</p>;
  const names: Record<string, string> = {'phase5-001-claude': 'Claude Opus', 'phase5-001-jev': 'Jev'};
  return <>
    <p>{data.n_unique_events} events · {data.n_scored} of {data.n_primary_submissions} predictions scored.
      These probabilities cover specific business events. They do not affect the rating or price target scores.
      Lower Brier scores and log loss mean more accurate probabilities.</p>
    <div className="perf-table" role="region" aria-label="Event forecast scores" tabIndex={0}>
      <table>
        <thead><tr><th>Forecaster</th><th>Registered</th><th>Scored</th><th>Brier score</th><th>Log loss</th></tr></thead>
        <tbody>{Object.entries(data.by_forecaster).map(([id, scores]) =>
          <tr key={id}>
            <td>{names[id] ?? id}</td><td>{scores.n_registered}</td><td>{scores.n_scored}</td>
            <td>{scores.brier?.toFixed(3) ?? '—'}</td>
            <td>{scores.log_loss_infinite ? '∞' : scores.log_loss?.toFixed(3) ?? '—'}</td>
          </tr>
        )}</tbody>
      </table>
    </div>
  </>;
}

function EventForecasts() {
  const [open, setOpen] = useState(false);
  return <details className="perf-guide" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>Event forecasts · separate probability study</summary>
    {open && <EventResults/>}
  </details>;
}

function Fundamentals(){
  const fromAnnual = new URLSearchParams(location.search).get('outlook')==='annual';
  const [months,setMonths] = useState<number>(fromAnnual?12:3);
  const [annual,setAnnual] = useState(fromAnnual);
  const [scope,setScope] = useState<string>(fromAnnual?'book':'all');
  const [vintage,setVintage] = useState<string>(fromAnnual?'current':'all');
  const [ticker,setTicker] = useState(()=>new URLSearchParams(location.search).get('ticker')?.toUpperCase()||'');
  const [filter,setFilter] = useState('all');
  const [open,show] = useState('');
  const {data,error} = useLive<PerformanceData>('performance?'+new URLSearchParams({months:String(months),annual:String(annual),scope,vintage,ticker}));
  const filtered = data?.rows.filter(r=>filter==='all'||(filter==='miss'&&r.correct===false)||
       (filter==='different'&&r.differences?.length)||(filter==='deferred'&&r.deferred)||(filter==='evidence'&&(r.deferred||r.distribution_review||r.basis_changed))||(filter==='spaced'&&r.spaced)||(filter==='review'&&r.tension)||(filter==='failed'&&r.status!=='published')||(filter==='graded'&&r.correct!=null));
  return <>
    <div className="perf-tools">
      <div className="perf-range">{[3,6,12,36].map(m=><button key={m} aria-pressed={!annual && m===months} onClick={()=>{setAnnual(false); setMonths(m)}}>{m}m</button>)}
        <button aria-pressed={annual} onClick={()=>{setAnnual(true); setMonths(12)}}>12m outlooks</button></div>
      <select aria-label="Universe" value={scope} onChange={e=>setScope(e.target.value)}><option value="all">All coverage</option><option value="book">My portfolio</option></select>
      <select aria-label="History" value={vintage} onChange={e=>setVintage(e.target.value)}><option value="all">All history</option><option value="linked">Run records only</option><option value="current">Astra 6.3 cohort</option></select>
      <input aria-label="Ticker" placeholder="Ticker" maxLength={10} value={ticker} onChange={e=>setTicker(e.target.value.trim().toUpperCase())}/>
      <span className="perf-note">{data?'Settled through '+(data.as_of||'—'):'Loading…'}</span>
    </div>
    {error && <p role="alert">{error}</p>}
    {data && <>
      {annual && <p>Same-run 12-month calls · House entry rating and 12-month target vs each analyst’s one-year outlook. This view begins with the first recorded request for a one-year outlook. Missing outlooks stay ungraded.</p>}
      <Scores summary={data.summary}/>
      <MethodScores scores={data.method_scores ?? []}/>
      <details className="perf-guide"><summary>How we score a {months}-month checkpoint</summary>
        <p>Buy needs to beat SPY by more than 5 percentage points. Reduce and Sell need to trail by more than 5. Hold covers the middle. Strong calls share their direction. Ratings use adjusted returns from the next session’s close through the first close on or after the checkpoint. An open row shows progress only. The headline counts all issued ratings, including precautionary Holds. The house opinion score separately excludes decisions deferred for missing evidence or conflicting calculations. Ownership shows the judge’s thesis before risk checks. Entry reflects the final decision after those checks. Runs flagged for a possible distribution remain ungraded until share entitlements are reconciled.</p>
        <p>Targets use the nominal closing price at their own due date or next session. The direction test uses the frozen reference. Error divides the distance from the target by the actual price. A missing price, uncertain split basis or undated target leaves that test ungraded.</p>
        <p>Non-overlapping hits count the earliest graded call per analyst and ticker, then skip entries through its final close and repeat. Stocks can still move together. The three constant ratings show what happens if every graded row gets the same rating. Matched scores require all three analysts on one run with identical entry and exit dates. Daily archives can contain only the last house decision that day. All history includes earlier Astra versions. Repeat calls overlap, and the 5-point band is a review convention. A miss alone cannot establish its cause.</p>
      </details>
      {!ticker && scope === 'all' && <EventForecasts/>}
      <div className="perf-tools"><h2>Decision history <small>{filtered?.length} · Expand a date to review the call</small></h2>
        <select aria-label="Decision history filter" value={filter} onChange={e=>setFilter(e.target.value)}>
          <option value="all">All rows</option><option value="graded">Graded ratings</option><option value="spaced">Non-overlapping ratings</option><option value="miss">Rating misses</option>
          <option value="different">Material disagreements</option><option value="deferred">Needs review</option><option value="evidence">Evidence or share basis</option><option value="review">Check rating vs target</option><option value="failed">Failed or waiting</option>
        </select></div>
      <div className="perf-table" role="region" aria-label="Decision history" tabIndex={0}>
      <table><thead><tr>{['Issued · ET','Ticker','Analyst','Rating','Target','Target date','vs SPY','Rating check','Target check'].map(k=><th key={k}>{k}</th>)}</tr></thead>
      <tbody>{filtered?.map(r=>{
        const k = r.key+r.author;
        return <Fragment key={k}><tr className={open===k?'perf-open':''}>
          <td><button aria-expanded={open===k} onClick={()=>show(k===open?'':k)}>{open===k?'−':'+'} {r.day}</button></td>
          <td><Link to={'/stock/'+r.ticker}>{r.ticker}</Link></td>
          <td>{r.legacy?'House · archive':r.author==='house'?'House':r.model?.replace('gpt-','').replace('-astra',' Astra').replace('claude-opus-','Opus ') || desks[r.author]}</td>
          <td title={r.tension?"Check the rating against the target move":undefined} className={r.tension?'perf-red perf-label':'perf-label'}>{r.deferred ? <strong className="perf-pending">Needs review</strong> : clean(r.rating)}{r.basis_changed?' · Check revenue':''}{r.tension?' ⚑':''}
            {r.house_view && <small className="perf-view">{r.deferred?'Entry deferred':'Thesis '+(r.house_view.ownership?.toLowerCase() || 'unavailable')+' · Entry '+r.house_view.entry.toLowerCase()}</small>}
            {!!r.differences?.length && <small className="perf-view perf-pending">Views differ</small>}
          </td>
          <td>{price(r.target)}</td><td>{r.target_day || '—'}</td>
          <td className={tone(r.excess)}>{pp(r.excess)}</td>
          <td className={'perf-label '+(r.correct===true?'perf-green':r.correct===false||r.status==='failed'?'perf-red':'')}>
            {r.status==='published'?(r.correct==null?r.reason:grade(r.correct)):r.status}</td>
          <td>{r.target_day?(r.target_issue?'Check data':grade(r.target_hit)):'—'}</td>
        </tr>{k===open && <tr><td colSpan={9}><Explanation r={r}/></td></tr>}</Fragment>;
      })}</tbody></table>
      {!filtered?.length && <p className="perf-empty">No calls match this selection.</p>}
      </div>
    </>}
  </>;
}

function PaperBook({book}:{book:Book}){
  const paths = keys(arms);
  const values = paths.flatMap(k=>book[k].curve.map(x=>x[1]));
  const hi=Math.max(100001,...values),lo=Math.min(99999,...values);
  const y=(v:number)=>14+146*(hi-v)/(hi-lo);
  return <>
    {values.length>4 && <div className="perf-curve">
      <svg aria-label="Account equity through time" viewBox="0 0 640 188" role="img">
        {[hi,100000,lo].map(n=><g key={n}><line x1={74} y1={y(n)} x2={632} y2={y(n)} stroke="var(--color-rule)" />
          <text x={1} y={y(n)+3} fill="currentColor" fontSize={10}>{price(n).split('.')[0]}</text></g>)}
        {paths.map(k=><polyline key={k} fill="none" className={'line-'+k} strokeWidth={2.3} points={book[k].curve.map((p,i,a)=>
          (74+i*558/Math.max(1,a.length-1))+','+y(p[1])).join(' ')}/>)}
        <text x={74} y={183} fontSize={10} fill="currentColor">{book.ai.curve[0]?.[0]}</text>
        <text x={632} y={183} textAnchor="end" fontSize={10} fill="currentColor">{book.ai.curve.at(-1)?.[0]}</text>
      </svg>
    </div>}
    <div className="perf-table"><table><thead><tr>{['Portfolio','Equity','Return','Drawdown','Avg. exposure','Costs','Closed trades','Holdings','Pending'].map(t=><th key={t}>{t}</th>)}</tr></thead>
    <tbody>{paths.map(k=>{const a=book[k];return <tr key={k}><td><i className={'perf-dot line-'+k}/>{arms[k]}</td>
      <td>{price(a.equity)}</td><td className={tone(a.return_fraction)}>{pct(a.return_fraction)}</td><td>{pct(-Math.abs(a.max_drawdown))}</td>
      <td>{pct(a.mean_close_exposure)}</td><td>{price(a.fees+a.modeled_slippage)}</td><td>{a.closed_trades}</td><td>{a.holdings.join(', ')||'—'}</td>
      <td>{a.pending.map(o=>o.action+' '+o.symbol+' × '+o.quantity).join(', ')||'—'}</td></tr>;})}</tbody></table></div>
    {book.ai.trades.length>0 && <details className="perf-guide"><summary>Closed AI trades</summary>
      {book.ai.trades.slice().reverse().map(t=><p key={t.symbol+t.entry_session}><strong>{t.symbol} × {t.quantity}</strong> · {t.entry_session} → {t.exit_session} · {clean(t.reason)} · <b className={tone(t.net_pnl)}>{price(t.net_pnl)}</b></p>)}</details>}
  </>;
}

type EntryComparison = {
  unavailable?: boolean; closed: number; baseline: number; filtered: number; difference: number;
  coverage:{day:string; universe:number; supported:number; kept:number};
  groups:Record<'kept'|'skipped'|'missing', {n:number;net:number;wins:number}>;
  calls:{symbol:string;day:string;reason:string;as_of?:string;report?:string;pnl?:number;exit?:string}[];
};

function EntryStudy(){
  const {data:s,error} = useLive<EntryComparison>('entry-study');
  if(error || !s || s.unavailable) return <p role="status">{error || (s ? 'Entry comparison unavailable. Check the paper ledger.' : 'Checking prior house reports…')}</p>;
  const groups = {kept:'House buy', skipped:'Other rating', missing:'No qualifying review'};
  return <section className="entry-study">
    <header><h3>Which closed trades passed the house filter?</h3><span>Research only · v1</span></header>
    {s.closed ? <>
      <div className="entry-pair">{([['All technical entries',s.baseline],['House buys only',s.filtered],['Difference',s.difference]] as const).map(([k,v]) =>
        <div key={k}>{k}<strong className={tone(v)}>{price(v)}</strong></div>)}</div>
      <p>Realized P&amp;L on {s.closed} closed trades · {s.groups.kept.n} kept · {s.groups.missing.n} lacked a qualifying review.
        {!s.groups.kept.n && ' The filter has kept no closed trades. This only compares trading with cash.'}</p>
    </> : <p>{s.calls.length ? s.calls.length+' technical buy calls. No closed trades to compare.' : 'Waiting for the first technical buy. There is no performance evidence yet.'}</p>}
    {s.coverage && <p>House coverage at the {s.coverage.day} cutoff · {s.coverage.supported} of {s.coverage.universe} stocks had a qualifying valuation · {s.coverage.kept} met the buy rule.
      {s.coverage.supported === 0 && ' Missing evidence leaves the filter in cash.'}</p>}
    <details><summary>Rules and matching reports</summary>
      <p>For each 010 technical buy from Dec 14, 2026, use the latest house run available before midnight Eastern starting that review day. Keep only a Buy or Strong Buy up to 35 days old with a positive thesis, reconciled upside and no material method disagreement. A failed or missing review skips the trade.</p>
      <p>Compare only completed trades at their original size and exit, after costs and dividends. Skips earn zero. No new picks or reinvestment. A smaller loss can simply reflect less exposure. This measures closed trades only. The separately funded paper books above can have different trades.</p>
      {s.closed > 0 && keys(groups).map(k=><p key={k}>{groups[k]} · {s.groups[k].wins} wins in {s.groups[k].n} closed · {price(s.groups[k].net)}</p>)}
      {s.calls.slice().reverse().map(c=><p key={c.day+c.symbol}><strong>{c.day} · {c.symbol}</strong> · {c.reason}
        {c.report && <> · <Link to={'/stock/'+c.symbol+'?assessment='+encodeURIComponent(c.report)+'#assessment-history'}>House run {c.as_of}</Link></>}
        {' · '}{c.exit ? 'Closed '+c.exit+' at '+price(c.pnl)+' net' : 'No closed trade'}</p>)}
    </details>
  </section>;
}

type ExtraStudy = {
  verified?:string; first:string; last:string|null; through:string; missed:string[];
};
type Methods = ExtraStudy & {
  delta:number; paired:number; identical:number; opportunities:number; different:number; methods:Account;
  reviews:{day:string; status:string; control:string; identical:boolean; episodes:string[];
    pairs:{symbol:string;plain:string;methods:string}[];
    decisions:{symbol:string;action:string;thesis:string}[]}[];
};
type EntryRow = {group:string; reason:string; report?:string; as_of?:string};
type CoveragePreview = {
  cutoff:string; checked_at:string; total:number; qualified:number; eligible:number;
  groups:Record<string,string[]>;
  queue?:{waiting:string[];repairs?:Record<string,string>};
  relative_to_quote?:{above?:string[];below?:string[];split?:string[]};
};
const coverageLabels:Record<string,string> = {
  buy:'Meets the buy rule', pass:'Qualified, no buy', methods:'Valuations disagree',
  funding:'Funding unresolved', compensation:'Missing compensation data', failed:'Run failed',
  pending:'Incomplete', uncovered:'No linked house report', specialist:'Specialist model needed',
  other:'Other review or data gap'
};

function CoverageProgress({preview:p}:{preview:CoveragePreview}) {
  const sides=p.relative_to_quote;
  const comparisons=[
    sides?.above?.length && 'both higher for '+sides.above.join(', '),
    sides?.below?.length && 'both lower for '+sides.below.join(', '),
    sides?.split?.length && 'opposite sides for '+sides.split.join(', '),
  ].filter(Boolean);
  return <details className="paper-coverage paper-readiness">
    <summary>012 preview · {p.qualified} of {p.total} qualified
      <span>{p.eligible} eligible to buy · {p.total-p.qualified} unknown</span>
    </summary>
    <p>Using reports saved so far for the {p.cutoff} midnight Eastern cutoff. The preview can change before midnight. Only sealed reviews count toward paper results.</p>
    {p.qualified<p.total && <p><Link to="/track-record#house-review">Inspect funding and specialist models</Link> · These research cases cannot authorize 012 entries.</p>}
    {p.qualified<p.total && <p><strong>{p.total-p.qualified} stocks could not be assessed.</strong> They cannot trigger entries. A low trade count can reflect missing evidence.</p>}
    {Object.entries(coverageLabels).map(([key,label])=>{
      const names=p.groups[key];
      if (!names?.length) return null;
      return <div key={key}><strong>{names.length} · {label}</strong>
        <span>{names.map(s=><Link key={s} to={'/stock/'+s}>{s}</Link>)}</span>
      </div>;
    })}
    {p.queue && <p><strong>House research queue</strong> · {p.queue.waiting.join(', ')||'No uncovered companies ready'}
      {Object.entries(p.queue.repairs||{}).map(([t,why])=><span key={t}> · {t} — {why}</span>)}</p>}
    {comparisons.length>0 && <p><strong>12-month base estimates vs. the saved quote</strong> · {comparisons.join(' · ')}. These comparisons give no entry approval.</p>}
    {(p.groups.methods?.length ?? 0)>0 && <p><Link to="/track-record#disagreements">Compare the assumptions behind the valuation gaps</Link></p>}
  </details>;
}

type Entries = ExtraStudy & {
  preview?:CoveragePreview|null;
  books:{house:Account; both:Account};
  reviews:{day:string;cohort:Record<string,EntryRow>}[];
  explanations?:Record<string,string[]>;
};

function HouseCoverage({entries}:{entries:Entries}) {
  const last = entries.reviews.at(-1);
  if (!last) return null;
  const rows = Object.entries(last.cohort).sort(([a],[b])=>a.localeCompare(b));
  const missing = rows.filter(([,r])=>r.group==='missing');
  const absent = missing.filter(([,r])=>r.reason==='No prior house report');
  const unlinked = missing.filter(([,r])=>r.reason==='Latest review incomplete at cutoff');
  const legacy = unlinked.filter(([s])=>entries.explanations?.[s]?.length);
  const incomplete = unlinked.filter(([s])=>!entries.explanations?.[s]?.length);
  const blocked = missing.filter(([,r])=>r.reason==='No supported valuation');
  const other = missing.filter(([,r])=>!['No prior house report','Latest review incomplete at cutoff','No supported valuation'].includes(r.reason));
  return <details className="paper-coverage">
    <summary>012 sealed · {last.day} · {rows.length-missing.length} of {rows.length} qualified
      <span>{[absent.length && absent.length+' without a run',legacy.length && legacy.length+' independent only',incomplete.length && incomplete.length+' incomplete',
        blocked.length && blocked.length+' blocked',other.length && other.length+' other gaps'].filter(Boolean).join(' · ')}</span>
    </summary>
    <p>At midnight Eastern on {last.day}, {rows.filter(([,r])=>r.group==='kept').length} met the buy rule. A missing or blocked report gives no opinion. Later corrections apply to future reviews.</p>
    {absent.length>0 && <p><strong>No matching run</strong> · {absent.map(([s])=>s).join(', ')}</p>}
    {legacy.length>0 && <p><strong>Ran before linked house history began</strong> · {legacy.map(([s])=>s).join(', ')}</p>}
    {incomplete.length>0 && <p><strong>No house report for the latest run</strong> · {incomplete.map(([s])=>s).join(', ')}</p>}
    {[...blocked,...other].map(([s,r])=><div key={s}>
      <Link to={'/stock/'+s+(r.report?'?assessment='+encodeURIComponent(r.report)+'#assessment-history':'')}>{s}</Link>
      <span>{entries.explanations?.[s]?.join(' · ')||r.reason}</span>
    </div>)}
  </details>;
}

const openKeys = ['014','015'] as const;
type OpenArm = {status:string; episodes:string[]; decisions:{symbol:string;action:string;thesis:string}[]|null};
type OpenStudy = ExtraStudy & {
  books:Record<typeof openKeys[number],Account>;
  reviews:{day:string; session:string; spy_veto:boolean; spy:number; sma200:number; picks:string[];
    identical:boolean; paired:boolean; pairs:{symbol:string; '014':string; '015':string}[];
    arms:Record<typeof openKeys[number],OpenArm>}[];
};

function MarketReviews({study}:{study:OpenStudy}) {
  const latest = study.reviews.at(-1);
  const matched = study.reviews.filter(r=>r.paired);
  const pairs = matched.flatMap(r=>r.pairs);
  return <details>
    <summary>SPY filter off · 014 and 015 · {latest ? latest.day+' · '+latest.picks.length+' shortlisted' : 'First review '+study.first}</summary>
    <p>Astra sees SPY and can decide to wait. Both portfolios still require positive momentum and a price above the stock’s own 200-day average. Only 015 receives the YouTube lessons. The same sizing, stops, fees and time limits apply.</p>
    <p>Compare 014 with 010 and 015 with 011 to test the market filter. Compare 015 with 014 to test the lessons. Each started with $100,000 in cash. Earlier control days were flat.</p>
    {latest && <p>{matched.length} paired reviews · {matched.filter(r=>r.identical).length} with identical inputs before lessons · {pairs.filter(v=>v['014']!==v['015']).length} differences over {pairs.length} shared entry decisions · {study.missed.length} missed recorded 010 reviews.</p>}
    {study.reviews.slice().reverse().map(r=><details key={r.day}>
      <summary>{r.day} · {r.spy_veto?'SPY blocked control entries':'SPY allowed control entries'} · 014 {clean(r.arms['014'].status)} · 015 {clean(r.arms['015'].status)}</summary>
      <p>{r.session} · SPY {price(r.spy)} · 200-day average {price(r.sma200)} · {r.picks.join(', ')||'No eligible stocks'}</p>
      {openKeys.map(k=><div key={k}>
        <strong>{k} · {clean(r.arms[k].status)} {r.arms[k].episodes.join(', ')}</strong>
        {r.arms[k].decisions?.map(d=><p key={d.symbol}><strong>{d.symbol} · {d.action}</strong> {d.thesis}</p>)}
      </div>)}
    </details>)}
  </details>;
}

function ForwardStudies({paper}:{paper:Paper}){
  const {data:m,error:em} = useLive<Methods>('methods');
  const {data:e,error:ee} = useLive<Entries>('entries');
  const {data:o,error:oe} = useLive<OpenStudy>('open-market');
  const open = o?.verified && !oe && o.through === paper.through ? o : null;
  const methods = m?.verified && !em && m.through === paper.through ? m : null;
  const entries = e?.verified && !ee && e.through === paper.through ? e : null;
  const accounts:[string, Account, boolean][] = [['Astra · 010', paper.forward.ai,true]];
  if(methods) accounts.push(['Astra + YouTube · 011',methods.methods,!!methods.last]);
  if(entries) accounts.push(['House entries · 012',entries.books.house,!!entries.last],
    ['House + Astra · 012',entries.books.both,!!entries.last]);
  if(open) accounts.push(['Astra · 014 · SPY filter off',open.books['014'],!!open.last],
    ['Astra + YouTube · 015 · SPY filter off',open.books['015'],!!open.last]);
  const latest = methods?.reviews.at(-1);
  return <section className="entry-study paper-tests">
    <header><h3>What does each approach add?</h3><span>Prospective · paper only</span></header>
    {(!methods||!entries||!open) && <p role="status">Waiting for matching verification of {[
      !methods && 'the YouTube study',!entries && 'the entry portfolios',!open && '014 and 015'].filter(Boolean).join(', ')}.</p>}
    {methods && <p>{!methods.last ? 'YouTube registered for '+methods.first+'. No paired decisions yet.'
      : methods.paired ? <><strong>{price(methods.delta)}</strong> YouTube equity difference vs Astra · {methods.paired} paired reviews · {methods.different} of {methods.opportunities} common entry decisions differed.</>
      : 'No paired assessments yet. Latest YouTube review · '+clean(latest?.status)+'.'}</p>}
    {entries && !entries.last && <p>House and combined start {entries.first} with $100,000 each.</p>}
    <div className="perf-table"><table><thead><tr>{['Entry approach','Net P&L','Costs','Drawdown','Exposure','Closed','Open / pending'].map(t=><th key={t}>{t}</th>)}</tr></thead>
      <tbody>{accounts.map(([label,a,started])=><tr key={label}><td>{label}</td>
        {started ? <><td className={tone(a.equity-100000)}>{price(a.equity-100000)}</td>
        <td>{price(a.fees+a.modeled_slippage)}</td><td>{pct(-a.max_drawdown)}</td>
        <td>{pct(a.mean_close_exposure)}</td><td>{a.closed_trades}</td>
        <td>{a.holdings.join(', ')||'—'} / {a.pending.map(o=>o.action+' '+o.symbol+' × '+o.quantity).join(', ')||'—'}</td></> :
        <td colSpan={6}>Awaiting first review</td>}</tr>)}</tbody></table></div>
    <p>Exposure is the average invested at each close. Net results include fees and slippage. Lower exposure can reduce losses without improving selection.</p>
    {entries?.preview && <CoverageProgress preview={entries.preview}/>}
    {entries && <HouseCoverage entries={entries}/>}
    {open && <MarketReviews study={open}/>}
    <details><summary>Costs, drawdowns, holdings and orders</summary>
      {accounts.map(([name,a,started])=><div key={name}><strong>{name}</strong>
        <p>{!started?'Awaiting first review':a.holdings.join(', ')||'In cash'} · {a.pending.map(o=>o.action+' '+o.symbol+' × '+o.quantity).join(', ')||'No orders pending'}{started && ' · '+price(a.fees+a.modeled_slippage)+' costs · '+pct(-a.max_drawdown)+' max drawdown · '+a.closed_trades+' closed'}</p>
        {a.trades.slice().reverse().map(t=><p key={t.entry_session+t.symbol}>{t.symbol} × {t.quantity} · {t.entry_session} → {t.exit_session} · {clean(t.reason)} · {price(t.net_pnl)} net</p>)}</div>)}
    </details>
    {methods && <details><summary>YouTube evidence and matched decisions</summary>
      <p>Both isolated Astra 6.3 sessions use the same market snapshot. Only 011 receives three lesson notes. It gets the entry and avoidance lessons plus one on hammers, volume or on-balance volume, selected by a fixed rule. Separate holdings can change later decisions. {methods.identical} paired reviews had identical starting inputs before the lessons. {methods.missed.length} recorded 010 reviews lack a matching companion. The overview also checks days missing from 010.</p>
      <p>Compare buy versus wait only for candidates unheld by both accounts. A cited lesson does not prove it caused an action. Account results also reflect missed calls and model variability.</p>
      {methods.reviews.slice().reverse().map(r=><details key={r.day}>
        <summary>{r.day} · {clean(r.status)} · control {clean(r.control)} · {r.pairs.length} comparable</summary>
        <p>{r.identical?'Identical inputs before lessons':'Different books'} · {r.episodes.join(', ')||'No lesson decision'}</p>
        {r.decisions.map(d=><p key={d.symbol}><strong>{d.symbol} · {d.action}</strong> {r.pairs.some(v=>v.symbol===d.symbol) &&
          ' · plain Astra '+r.pairs.find(v=>v.symbol===d.symbol)?.plain} · {d.thesis}</p>)}
      </details>)}
    </details>}
    {entries && <details><summary>House and combined entry rules</summary>
      <p>House entries use eligible prior buys in ticker order. Combined entries also need a technical buy, in shortlist order. Each portfolio funds its own positions under the same risk limits, stops, trend and time exits. Combined positions also follow explicit technical sells. {entries.missed.length} recorded 010 reviews lack a matching companion. The overview also checks days missing from 010.</p>
      <p>These portfolios test entry rules over weeks. Longer-term house forecasts are scored separately.</p>
      {entries.reviews.slice().reverse().map(r=><details key={r.day}><summary>{r.day} · {Object.values(r.cohort).filter(v=>v.group==='kept').length} house buys</summary>
        {Object.entries(r.cohort).map(([t,v])=><p key={t}><strong>{t}</strong> · {v.reason}</p>)}</details>)}
    </details>}
  </section>;
}

function Technical(){
  const {data:p,error} = useLive<Paper>('paper');
  if(error||!p?.verified) return <p>{error || (p?'Paper ledger unavailable.':'Loading paper records…')}</p>;
  return <>
    <h2>Forward paper trading <small>010 · {p.through?'Accounted through '+p.through:'First review '+p.first}</small></h2>
    {p.reviews.length>0 && <p>010 review · {p.reviews.at(-1)?.review} · {p.reviews.at(-1)?.picks.length} shortlisted · {clean(p.reviews.at(-1)?.status)}. Fills are checked against completed daily prices the next morning.</p>}
    <ForwardStudies paper={p}/>
    <details className="perf-details"><summary>Technical AI, fixed rules, random controls and SPY</summary>
      <PaperBook book={p.forward}/>
    </details>
    <EntryStudy/>
    <p>{p.through?p.controls.ahead+' of '+p.controls.n+' random portfolios matched or beat AI. Median return '+pct(p.controls.median)+'.':'Waiting for the first eligible session. All simulated accounts start at $100,000.'} Last verified {new Date(p.verified).toLocaleString()}.</p>
    {p.reviews.slice().reverse().map(r=><details className="perf-guide" key={r.review}><summary>{r.review} · {clean(r.status)} · {r.picks.join(', ')||'No eligible entries'}</summary>
      <p>Signals through {r.session}</p>{r.decisions?.map(d=><p key={d.symbol}><strong>{d.symbol} · {d.action}</strong> {d.thesis}</p>)}</details>)}
    <details className="perf-details"><summary>Closed pilot · 008</summary>
    <h2>Closed pilot <small>008 · Sep 25 – Nov 20, 2026</small></h2>
    <p>Five reviews covered 20 stocks. Fourteen subsequent reviews covered 23 with positions carried forward. The analyst completed 15 of 19 recorded reviews. One more was missed. Compare exposure before interpreting returns.</p>
    <PaperBook book={p.prior}/></details>
    <p>In both studies the SPY account starts with an 80% allocation cap. The rules portfolio ranks momentum above a 200-day trend filter. Random selections use the same eligibility, sizing and exits. Four closed AI trades cannot establish an edge.</p>
  </>;
}

function Comparison({note, insight}:{note:string; insight?:Investigation}) {
  const [heading, ...rest] = note.split(' · ');
  if (!insight) return <div className="perf-comparison">
    <strong>{rest.length ? heading : 'House valuation methods'}</strong>{rest.length ? rest.join(' · ') : note}
  </div>;
  return <div className="perf-comparison">
    <strong>{insight.analysts ? note : insight.title}</strong>
    <div>{insight.lead}</div>
    <details className="perf-why">
      <summary>What drives the gap?</summary>
      {insight.driver && <p><b>House judge</b> · {insight.driver}</p>}
      {insight.analysts?.map(a=><div className="perf-source" key={a.author}>
        <b>{desks[a.author]} · {price(a.target)}</b>
        {a.annual != null && <small>From {price(a.quote)} · {pct(a.annual)} annualized before dividends</small>}
        <p>{a.driver || 'No comparable assumption in this report.'}</p>
        {a.test && <p><b>Reassessment trigger</b> · {a.test}</p>}
      </div>)}
      {insight.hurdle && <ReverseDcf test={insight.hurdle}/>}
      {!!insight.detail?.length && <ul>{insight.detail.map(line=><li key={line}>{line}</li>)}</ul>}
      {insight.test && <div className="perf-evidence"><b>What to check</b> · {insight.test}</div>}
      <small>{insight.analysts ? 'Uses the original reports. Earnings definitions can differ.' :
        'Sensitivity tests use the saved run. They leave the original assessment unchanged.'}</small>
    </details>
  </div>;
}

function NewerHouse({report}:{report:Call}) {
  const stamp=new Date(report.issued).toLocaleTimeString('en-US',{hour:'numeric',minute:'2-digit',timeZone:'America/New_York'});
  return <Link className="perf-newer" to={'/stock/'+encodeURIComponent(report.ticker)+'?assessment='+encodeURIComponent(report.key)+'#assessment-history'}>
    Newer house report · {report.day} at {stamp} ET · {report.deferred ? 'Needs review' : report.house_view?.label || clean(report.rating)}
    {!report.deferred && report.target != null && <> · {price(report.target)} for {report.target_day}</>} ↗
  </Link>;
}

function Disagreements() {
  const ticker = new URLSearchParams(useLocation().search).get('ticker')?.toUpperCase();
  const {data, error} = useLive<PerformanceData>('performance'+(ticker?'?ticker='+encodeURIComponent(ticker):''));
  const reviews = new Map<string, Call>();
  const house = new Map<string, Call>(), latest = new Map<string, Call>();
  for (const row of data?.rows ?? []) {
    if (row.legacy || row.status!=='published') continue;
    if (row.author==='house') {
      house.set(row.key,row);
      const previous=latest.get(row.ticker);
      if (!previous || Date.parse(row.issued)>Date.parse(previous.issued)) latest.set(row.ticker,row);
    }
    if (row.differences?.length && !reviews.has(row.key)) reviews.set(row.key, row);
  }
  return <div className="perf-disputes">
    <div className="perf-disputes-heading">
      <h2>Material disagreements{ticker && ' · '+ticker}</h2>
      {data && <span>{reviews.size} {reviews.size === 1 ? 'assessment' : 'assessments'}</span>}
      {ticker && <Link to="/track-record#disagreements">All companies</Link>}
    </div>
    {error && <p role="alert">{error}</p>}
    {!data && !error && <p>Loading assessments…</p>}
    {data && !reviews.size && <p>No material disagreements in published assessments.</p>}
    {[...reviews.values()].map(row =>
      <article className="perf-dispute" key={row.key}>
        <div className="perf-dispute-ticker"><strong>{row.ticker}</strong>
          <span>{row.day}</span>
          {row.distribution_review && <span>Share basis under review</span>}
        </div>
        <div>{row.differences?.map(note => {
          const insight = data?.investigations?.[row.key]?.find(i=> i.analysts
            ? note.startsWith(i.title.split(' ')[0]+' disagreement') : !/^\d+-month disagreement/.test(note));
          // An independent report can arrive after the house. Compare house issue times only.
          const original=house.get(row.key), newer=latest.get(row.ticker);
          const superseded=original && newer && original.key!==newer.key && !/^\d+-month disagreement/.test(note)
            && Date.parse(newer.issued)>Date.parse(original.issued);
          return <Fragment key={note}>
            {superseded && <NewerHouse report={newer}/>}
            <Comparison note={note} insight={superseded && insight ? {...insight, title:'Earlier calculation · '+insight.title} : insight}/>
          </Fragment>;
        })}</div>
        <Link className="perf-dispute-open"
          to={'/stock/' + encodeURIComponent(row.ticker) + '?assessment=' + encodeURIComponent(row.key) + '#assessment-history'}>
          View reports <span aria-hidden="true">→</span>
        </Link>
      </article>)}
    <p>Each comparison uses one research run and horizon. We flag opposing buy and sell views, a target at least 35% above the lower target, or targets at least 10% on either side of the reference price. House valuation methods are checked separately.</p>
  </div>;
}

function ArenaTab() {
  const {data, error} = useLive<ArenaData>('arena');
  if (error || !data) return <p role="status">{error || 'Loading paper accounts…'}</p>;
  return <Arena data={data}/>;
}

const resultTabs = [
  ['', 'Overview'], ['#technical', 'Paper strategies'], ['#arena', 'Arena'],
  ['#fundamentals', 'Fundamentals'], ['#disagreements', 'Material disagreements'],
  ['#house-review', 'House comparison'],
];

export default function Performance(){
  const {hash, search} = useLocation();
  const tab = resultTabs.find(([key]) => key === hash && key)?.[0]
    ?? (new URLSearchParams(search).get('ticker') ? '#fundamentals' : '');
  return <section className="performance">
    <h1>Track record</h1>
    <nav aria-label="Results">{resultTabs.map(([key, title]) =>
      <Link key={title} to={{hash:key, search:key?search:''}} aria-current={tab === key ? 'page' : undefined}>{title}</Link>)}</nav>
    <Suspense fallback={<p role="status">Loading results…</p>}>
      {tab === '#house-review' ? <HouseComparison/> : tab === '#disagreements' ? <Disagreements/> : tab === '#technical' ? <Technical/> :
      tab === '#arena' ? <ArenaTab/> : tab === '#fundamentals' ? <Fundamentals/> : <StrategyOverview/>}
    </Suspense>
  </section>;
}
