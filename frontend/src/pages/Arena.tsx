import { useState } from 'react';
import { Link } from 'react-router-dom';
import './arena.css';

const managers = ['astra', 'opus'] as const;
type Manager = typeof managers[number];
const labels = {
  astra: 'Astra', opus: 'Opus', house: 'House entries · 012', technical: 'Technical · 010',
  both: 'House + Technical · 012', methods: 'Technical + YouTube · 011',
  spy: 'SPY', qqq: 'QQQ', capped: 'Capped SPY · 010',
};
type Lane = keyof typeof labels;
const colors: Record<Lane,string> = {astra:'#14887b',opus:'#cc6c32',spy:'#758598',qqq:'#9673c4',
  technical:'#407bd3',house:'#ae557d',methods:'#9a872e',both:'#68a23c',capped:'#817061'};
const lanes = Object.keys(labels) as Lane[];
type Metric = number | null;
type Book = {curve:number[]; equity:number; cash:number; net:number; fills:number; holdings:string[];
  returns:Metric; exposure:Metric; drawdown:Metric; turnover:Metric};
type Board = Partial<Record<Lane,Book>> & Record<Manager|'spy'|'qqq',Book>;
type Decision = {symbol:string; thesis:string; invalidation:string; action:string; target_pct:Metric};
type Order = Decision & {quantity:number; activation_session:string; reference:number};
type Activity = {id:number; kind:string; session:string; symbol:string; quantity?:number; price?:number;
  net_pnl?:number; amount?:number; ratio?:number; reason?:string; fee?:number; method?:string; slippage_cost?:number; cash_change?:number};
type Detail = {positions:{symbol:string; quantity:number; price:number; close:number; since:string;
  net:number; thesis:string; invalidation:string}[]; pending:Order[]; events:Activity[];
  costs:number; realized:number; outside:Metric; dividends:number};
type Verdict = {status:string; searches:number; at:string; orders:Order[];
  checks:{symbol:string; reason?:string; status:string; quantity?:number; price?:number; sizing_price?:number}[];
  report:{summary:string; decisions:Decision[]; sources:string[]} | null};
type Review = {session:string; day:string; managers:Record<Manager,Verdict>;
  launch_correction?:{at:string; astra_recovery:boolean}|null;
  average_execution?:{session:string; recorded_at:string; minutes:number; original_error:string}|null};
type Settings = {first:string; in_progress:boolean; models:Record<Manager,string>; verified:string;
  missed:string[]; rules:{initial_cash:number; target_limit_pct:number; max_positions:number;
  slippage_bps:number; minimum_commission:number; commission_per_share:number}};
type Live = Settings & {phase:'running'; dates:string[]; books:Board; managers:Record<Manager,Detail>;
  reviews:Review[]; reference:string[]; eligible:number; through:string|null; common:string[];
  comparison:Partial<Board>};
export type ArenaData = Live | (Settings & {phase:'waiting'}) | {phase:'inactive'} | {phase:'unavailable'};

const cash = (v:number) => v.toLocaleString('en-US',{style:'currency',currency:'USD'});
const fmt = (n:Metric, unit='%', signed=true) => n == null ? '—' :
  (signed && n >= .00005 ? '+' : '') + (Math.abs(n)<.00005 ? 0 : n*100).toFixed(2)+unit;
const tone = (n:Metric) => !n || Math.abs(n)<.00005 ? '' : n>0 ? 'perf-green':'perf-red';
const gap = (v:Metric, base:Metric) => v == null || base == null ? null : v-base;
const words = (s:string) => s.replaceAll('_',' ');
const dayLabel = (d:string) => new Date(d+'T12:00:00Z').toLocaleDateString('en-US',
  {month:'short',day:'numeric',year:'numeric',timeZone:'UTC'});
function Key({lane}:{lane:Lane}) {
  return <><i aria-hidden="true" style={{background:colors[lane]}} className="perf-dot"/>{labels[lane]}</>;
}

function ManagerBook({data, name}:{data:Live; name:Manager}) {
  const book=data.books[name], m=data.managers[name], review=data.reviews.at(-1)!.managers[name];
  const latest=data.reviews.at(-1)!;
  const posted=latest.average_execution?.session===data.dates.at(-1);
  const buys=m.pending.filter(o=>o.action==='buy').length, sells=m.pending.length-buys;
  return <article className="arena-book">
    <header><h3><Key lane={name}/></h3><small>{data.models[name]}</small></header>
    <div className="arena-value"><strong>{cash(book.equity)}</strong>
      {book.returns != null && <b className={tone(book.returns)}>{fmt(book.returns)}</b>}</div>
    <div className="arena-line"><span>{cash(book.cash)} cash</span><span>{book.holdings.length} held</span>
      <span>{book.fills} {book.fills===1?'fill':'fills'}</span></div>
    <div className="arena-action">
      {review.status==='assumed' ? 'Assumed purchases · session averages' :
        posted && review.orders.length ? 'Filled at the open · '+dayLabel(latest.day) :
        review.status !== 'accepted' ? 'Review '+words(review.status)+' · no new orders' :
        m.pending.length ? [buys && buys+' buy'+(buys===1?'':'s'),sells && sells+' sell'+(sells===1?'':'s')].filter(Boolean).join(' · ')+' pending' :
          review.checks.some(c=>c.reason) ? 'No eligible orders' : m.positions.length ? 'Hold positions' : 'Stay in cash'}
      {m.pending.length>0 && <small>For {dayLabel(m.pending[0].activation_session)} open</small>}
    </div>
    {m.pending.length>0 && <ul className="arena-chips">{m.pending.map(o=>
      <li key={o.symbol}>{o.action==='buy'?'+':'−'}{o.quantity} {o.symbol}</li>)}</ul>}
    <details><summary>Positions, costs and activity</summary>
      <dl>{([['Realized P&L',cash(m.realized)],['Distributions',cash(m.dividends)],
        ['Fees and modeled slippage',cash(m.costs)],['Equity outside the technical universe',fmt(m.outside,'%',false)]])
        .map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
      {m.positions.map(p=><details key={p.symbol}>
        <summary>{p.symbol} × {p.quantity} · {fmt(p.quantity*p.close/book.equity,'%',false)} · {cash(p.net)} open P&amp;L</summary>
        <p>Opened {p.since} · Average cost {cash(p.price)} · Mark {cash(p.close)}</p>
        <p>{p.thesis}</p><p><strong>Revisit if </strong>{p.invalidation}</p>
      </details>)}
      {m.events.length===0 && <p>No fills or corporate actions yet.</p>}
      {m.events.slice().reverse().map(e=><p key={e.id}><b>{e.session} · {e.symbol}</b> · {e.method==='session_average'?'assumed buy at session average':words(e.kind)}
        {e.quantity!=null && ' × '+e.quantity}{e.price!=null && ' at '+cash(e.price)}
        {e.slippage_cost!=null && ' · '+cash(e.slippage_cost)+' slippage'}
        {e.fee!=null && ' · '+cash(e.fee)+' fee'}{e.net_pnl!=null && ' · '+cash(e.net_pnl)+' net'}
        {e.amount!=null && ' · '+cash(e.amount)}{e.ratio && ' × '+e.ratio}{e.reason && ' · '+e.reason}</p>)}
    </details>
  </article>;
}

function AverageEntries({data}:{data:Live}) {
  const review=data.reviews.find(r=>r.average_execution);
  const note=review?.average_execution;
  if (!note || !review) return null;
  const fills=data.managers.astra.events.filter(e=>e.method==='session_average' && e.session===note.session);
  return <details className="arena-average">
    <summary>Astra · {fills.length} assumed buys at {dayLabel(note.session)} average prices</summary>
    <p>The {dayLabel(review.session)} report was initially rejected because its citations used Markdown.
      We used the saved targets and prior closing prices to size whole shares. Each assumed entry is the mean of
      {' '}{note.minutes} one-minute closing prices during regular trading. Commission and slippage are separate costs.</p>
    <div className="perf-table arena-table" tabIndex={0}><table aria-label="Assumed Astra purchase prices">
      <thead><tr>{['Stock','Shares','Average entry','Commission','Slippage','Cash spent'].map(h=><th key={h}>{h}</th>)}</tr></thead>
      <tbody>{fills.map(e=><tr key={e.id}><td>{e.symbol}</td><td>{e.quantity}</td>
        <td>{cash(e.price!)}</td><td>{cash(e.fee!)}</td><td>{cash(e.slippage_cost!)}</td>
        <td>{cash(-e.cash_change!)}</td></tr>)}</tbody>
    </table></div>
    <small>Recorded after the close on {new Date(note.recorded_at).toLocaleString('en-US',{dateStyle:'medium',timeStyle:'short'})}.
      {' '}The original rejection remains in the audit history.</small>
  </details>;
}

function Curves({dates,books,shown}:{dates:string[];books:Board;shown:Lane[]}) {
  const [cursor, setCursor] = useState<number|null>(null);
  const index = Math.min(cursor ?? dates.length-1,dates.length-1);
  const lines=shown.map(k=>[k,books[k]!.curve] as const);
  const values=lines.flatMap(([,curve])=>curve);
  const lo=Math.min(0,...values), hi=Math.max(.0001,...values);
  const x=(i:number)=>1000*i/(dates.length-1), y=(r:number)=>12+154*(hi-r)/(hi-lo);
  return <div className="arena-curves">
    <div className="arena-line"><b>{dayLabel(dates[index])}</b>{lines.map(([k,v])=>
      <span key={k}><Key lane={k}/> {fmt(v[index])}</span>)}</div>
    <div className="arena-plot">
      <div><span>{fmt(hi)}</span><span>{fmt(lo)}</span></div>
      <svg viewBox="0 0 1000 180" preserveAspectRatio="none" role="img" aria-label="Net returns since the first common close"
        onPointerMove={e=>{const r=e.currentTarget.getBoundingClientRect();
          setCursor(Math.max(0,Math.round((e.clientX-r.left)/r.width*(dates.length-1))));}}
        onPointerLeave={()=>setCursor(null)}>
        {[hi,0,lo].map((r,i)=><line key={i} x1="0" x2="1000" y1={y(r)} y2={y(r)}
          stroke="var(--color-rule)" strokeDasharray={r?'4 5':'none'}/>)}
        {lines.map(([k,v])=><polyline key={k} points={v.map((r,i)=>x(i)+','+y(r)).join(' ')}
          fill="none" vectorEffect="non-scaling-stroke" strokeWidth="2" stroke={colors[k]}/>)}
        <line x1={x(index)} x2={x(index)} y1="0" y2="180" stroke="var(--color-ink-3)"/>
      </svg>
    </div>
    <input type="range" min={0} max={dates.length-1} step={1} value={index} aria-label="Inspect a closing date"
      aria-valuetext={dates[index]} onChange={e=>setCursor(Number(e.target.value))}/>
  </div>;
}

function Scoreboard({data}:{data:Live}) {
  const [focus, setFocus]=useState<'common'|'latest'>('common');
  const [hidden, setHidden]=useState<Lane[]>(['methods','both','capped','qqq']);
  const aligned=!!data.comparison.astra && data.common.length>1;
  const matched=focus==='common' && aligned;
  const dates=matched?data.common:data.dates;
  const books=matched?data.comparison as Board:data.books;
  const rows=lanes.filter(k=>books[k]).sort((a,b)=>(books[b]!.returns??0)-(books[a]!.returns??0));
  const selection=rows.filter(k=>!hidden.includes(k));
  const shown=selection.length?selection:rows.slice(0,1);
  const toggle=(k:Lane)=>setHidden(h=>shown.includes(k)?(shown.length>1?[...h,k]:h):
    h.filter(i=>i!==k && !shown.includes(i)));
  return <section>
    <div className="arena-heading"><h2>Performance</h2>
      {aligned && <div className="perf-range">{(['common','latest'] as const).map(v=>
        <button key={v} aria-pressed={focus===v} onClick={()=>setFocus(v)}>
          {v==='common'?'All strategies':'Arena & indexes'}</button>)}</div>}
    </div>
    {dates.length>1 ? <>
      <p>{dayLabel(dates[0])} – {dayLabel(dates.at(-1)!)} · {dates.length-1} {dates.length===2?'session':'sessions'} · Select a portfolio name to toggle its line.</p>
      <Curves dates={dates} books={books} shown={shown}/>
      <div className="perf-table arena-table" tabIndex={0}><table aria-label="Matched net performance">
        <thead><tr>{['Portfolio','Net return','vs Astra','vs Opus','vs SPY','Max drawdown','Avg. invested','Turnover','Fills']
          .map(h=><th key={h}>{h}</th>)}</tr></thead>
        <tbody>{rows.map(k=>{const b=books[k]!;return <tr key={k}>
          <td><button onClick={()=>toggle(k)} aria-pressed={shown.includes(k)}><Key lane={k}/></button></td>
          <td className={tone(b.returns)}><strong>{fmt(b.returns)}</strong></td>
          {(['astra','opus','spy'] as const).map(m=>{const v=gap(b.returns,books[m].returns);
            return <td key={m} className={tone(v)}>{k===m?'—':fmt(v,' pp')}</td>;})}
          <td>{fmt(b.drawdown==null?null:-b.drawdown)}</td><td>{fmt(b.exposure,'%',false)}</td>
          <td>{fmt(b.turnover,'%',false)}</td><td>{b.fills}</td></tr>;})}</tbody>
      </table></div>
    </> : <p>Returns begin with the first close after {dayLabel(dates[0])}. No performance ranking yet.</p>}
    {!aligned && <p>The house and technical comparison needs two common closes.
      {data.through && ' The morning studies are marked through '+dayLabel(data.through)+'.'}</p>}
    {matched && (!books.house || !books.methods || !books.both) &&
      <p>Some studies are waiting for matching verified balances.</p>}
    <p>House entries and Technical use {data.reference.length || 'a fixed set of'} stocks and shorter holding periods.
      The managers can invest beyond that list. Compare exposure and drawdowns alongside returns.</p>
  </section>;
}

function ReviewNotes({name,review,reference}:{name:Manager;review:Review;reference:string[]}) {
  const r=review.managers[name];
  const report=r.report;
  const [expanded, expand]=useState(false);
  const text=report?.summary ?? '';
  const long=text.length>400;
  return <article className="arena-notes">
    <header><h3><Key lane={name}/></h3><small>{report?r.searches+(r.searches===1?' web call':' web calls'):words(r.status)}</small></header>
    {!report ? <p>There was no verified decision. Existing shares and cash carried forward.</p> : <>
      <p>{long && !expanded?text.slice(0,340).replace(/\s+\S*$/,'')+'…':text}
        {long && <> <button className="arena-more" aria-expanded={expanded} onClick={()=>expand(!expanded)}>
          {expanded?'Show less':'Full review'}</button></>}</p>
      {report.decisions.map(d=>{
        const order=r.orders.find(o=>o.symbol===d.symbol);
        const check=r.checks.find(o=>o.symbol===d.symbol);
        const outside=reference.length>0 && !reference.includes(d.symbol);
        return <details key={d.symbol}>
          <summary><b>{d.symbol}</b>{outside && <sup title="Outside the technical universe">⁕</sup>}
            <span>{check?.status==='assumed'?'Assumed buy × '+check.quantity+' at '+cash(check.price!):
              order?words(order.action)+' × '+order.quantity:check?.reason || 'Hold'}</span>
            {d.target_pct!=null && <small>{d.target_pct}% target</small>}</summary>
          {check?.sizing_price!=null && <p>Sized at {cash(check.sizing_price)} · {dayLabel(review.day)} session average fill.</p>}
          {order && <p>Submitted for {dayLabel(review.day)} · {cash(order.reference)} sizing price</p>}
          <p>{d.thesis}</p><p><strong>What changes the view</strong> · {d.invalidation}</p>
        </details>;
      })}
      <details><summary>Research sources <small>{report.sources.length}</small></summary>
        <ol>{report.sources.map((url,i)=><li key={i}>
          <a target="_blank" rel="noopener noreferrer" href={url}>{url}</a></li>)}</ol>
      </details>
      <small className="arena-time">{r.status==='assumed'?'Original submission':'Recorded'} {new Date(r.at).toLocaleString('en-US',{dateStyle:'medium',timeStyle:'short'})}</small>
    </>}
  </article>;
}

function Journal({data}:{data:Live}) {
  const [choice,select]=useState('');
  const r=data.reviews.find(v=>v.session===choice) ?? data.reviews.at(-1)!;
  return <section>
    <div className="arena-heading"><h2>Decision journal</h2>
      <select aria-label="Review close" value={choice} onChange={e=>select(e.target.value)}>
        <option value="">Latest review</option>
        {data.reviews.slice().reverse().map(v=><option key={v.session} value={v.session}>{dayLabel(v.session)}</option>)}
      </select>
    </div>
    <p>{dayLabel(r.session)} close · {r.average_execution?
      'Opus used the '+dayLabel(r.day)+' open. Astra used assumed session averages.':
      'Orders for '+dayLabel(r.day)+' open.'} Select a stock to see the thesis and exit criteria.
      {data.reference.length>0 && ' ⁕ Outside the technical universe.'}</p>
    {r.launch_correction && <details className="arena-correction">
      <summary>First review corrected before the open</summary>
      <p>Both submissions initially failed validation. The original Opus report passed after we raised the text and citation limits.
        {r.launch_correction.astra_recovery
          ? ' After a search format error, Astra was asked once more using the same inputs.'
          : ' A search format error prevented us from saving Astra’s report. Astra stayed in cash.'}
        {' '}The original records remain in the audit history.</p>
    </details>}
    <div className="arena-grid">{managers.map(k=><ReviewNotes key={k+r.session} name={k} review={r} reference={data.reference}/>)}</div>
  </section>;
}

function Method({data}:{data:Settings}) {
  const r=data.rules;
  return <details className="arena-method">
    <summary>Mandate, execution and scoring</summary>
    <p>Each manager starts with {cash(r.initial_cash)} and seeks to outperform SPY over three to five years.
      They independently research US-listed stocks, review their own original theses and set allocations.
      Cash is allowed. Each target is capped at {r.target_limit_pct}%, with up to {r.max_positions} positions.
      Market moves can take weights above the target. No shorts, options or leverage.</p>
    <p>We check new names against the US listing directory and regular-session prices. A close determines
      whole-share quantities. Sales precede purchases at the next modeled open, subject to cash.
      The simulation uses {r.slippage_bps} basis points of slippage per side and ${r.commission_per_share}
      {' '}per share with a {cash(r.minimum_commission)} minimum. The next completed daily bar confirms fills.
      Splits adjust shares. Dividends enter cash on the ex-date. Cash earns no interest.
      SPY and QQQ start with the same budget and buy once. The separate 010 SPY account has an 80% starting cap.</p>
    <p>Returns compare closing equity after modeled costs. Earlier accounts keep their positions and are
      rebased to the first Arena close. Differences are in percentage points. Drawdown uses closing peaks.
      Turnover divides the value of all buys and sells by average equity. Strategy horizons, information and exposure differ.
      <Link to="/track-record"> Fundamental forecast grades</Link> remain separate from <Link to="/track-record#technical">paper entry results</Link>.</p>
    <p>Registered from {dayLabel(data.first)} · Last verified {new Date(data.verified).toLocaleString()}.</p>
  </details>;
}

export default function Arena({data}:{data:ArenaData}) {
  if(data.phase==='unavailable') return <p role="alert">Arena verification is unavailable. Results are withheld until the ledger is consistent.</p>;
  if(data.phase==='inactive') return <p>The paper Arena is not registered on this installation.</p>;
  return <div className="arena">
    <div className="arena-heading arena-title"><h2>Portfolio arena</h2>
      <span>Paper only · US-listed stocks</span></div>
    {data.in_progress && <p role="status">A review is awaiting verification. New orders appear once both attempts are recorded.</p>}
    {data.phase==='waiting' ? <p>First close {dayLabel(data.first)} · Astra and Opus each start with {cash(data.rules.initial_cash)}.</p> : <>
      <p>Marked through {dayLabel(data.dates.at(-1)!)} · {data.reviews.length} {data.reviews.length===1?'review':'reviews'} ·
        {' '}{data.eligible.toLocaleString()} listings before price checks</p>
      {data.missed.length>0 && <p className="perf-pending">Missed reviews · {data.missed.join(', ')}</p>}
      <div className="arena-grid">{managers.map(k=><ManagerBook key={k} name={k} data={data}/>)}</div>
      <AverageEntries data={data}/>
      {data.dates.length === 1 && <p>Pending instructions have no effect on equity. Fills are checked after the next market close.</p>}
      {data.dates.length===1 && <Journal data={data}/>}
      <Scoreboard data={data}/>
      {data.dates.length>1 && <Journal data={data}/>}
    </>}
    <Method data={data}/>
  </div>;
}
