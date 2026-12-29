import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useLive } from './ledger';
import './arena.css';

const managers = ['astra', 'opus'] as const;
type Manager = typeof managers[number];
const labels = {
  astra: 'Astra', opus: 'Opus', technical: 'Technical · 010',
  methods: 'Technical + YouTube · 011', house: 'House · 016A', timed: 'House + timing · 016B',
  spy: 'SPY', qqq: 'QQQ', capped: 'Capped SPY · 010',
};
type Lane = keyof typeof labels;
const colors: Record<Lane,string> = {astra:'#14887b',opus:'#cc6c32',spy:'#758598',qqq:'#9673c4',
  house:'#407bd3',timed:'#9468b2',technical:'#407bd3',methods:'#9a872e',capped:'#817061'};
const lanes = Object.keys(labels) as Lane[];
type Metric = number | null;
type Book = {curve:number[]; equity:number; cash:number; net:number; fills:number; holdings:string[];
  returns:Metric; exposure:Metric; drawdown:Metric; turnover:Metric};
type Board = Partial<Record<Lane,Book>>;
type PurchaseCase = {reference_usd:number; target_3y_usd:number; expected_return_pct:number;
  required_return_pct:number; max_entry_usd:number; effective_max_usd:number;
  valuation:string; key_assumption:string; opportunity_cost:string};
type Decision = {symbol:string; thesis:string; invalidation:string; action:string; target_pct:Metric;
  entry?:PurchaseCase|null};
type Order = Decision & {quantity:number; activation_session:string; reference:number};
type Activity = {id:number; print_at?:string; reference?:number; kind:string; session:string; symbol:string; quantity?:number; price?:number;
  net_pnl?:number; amount?:number; ratio?:number; reason?:string; fee?:number; method?:string; slippage_cost?:number};
type Detail = {latest?:Book; current?:Pick<Book,'equity'|'cash'|'holdings'|'fills'|'returns'>; positions:{symbol:string; quantity:number; price:number; close:number; since:string;
  net:number; thesis:string; invalidation:string}[]; pending:Order[]; events:Activity[];
  costs:number; realized:number; dividends:number};
type Verdict = {status:string; model?:string|null; searches:number; at:string; orders:Order[];
  checks:{symbol:string; reason?:string; status:string; quantity?:number; price?:number; sizing_price?:number;
    print_at?:string; sizing_return_pct?:number; fill_return_pct?:number}[];
  report:{summary:string; decisions:Decision[]; sources:string[]} | null};
type Review = {session:string; slot?:string|null; day:string; managers:Record<Manager,Verdict>;
  launch_correction?:{at:string; astra_recovery:boolean}|null;
  average_execution?:{session:string}|null};
type Progress = {missed_slots?:string[]; last_slot?:string|null; through?:string; last_review?:string; missed:string[]; gap?:string;
  blocked?:boolean; unavailable?:boolean; in_progress:boolean};
type Settings = {intraday?:{first:string; max_age_seconds:number; expires_seconds:number; entry_policy?:string;
  research_max_age_seconds?:number; review_quotes_effective?:string};
  portfolios?:Partial<Record<Manager,Progress>>; first:string; in_progress:boolean; models:Record<Manager,string>; verified:string;
  missed:string[]; rules:{initial_cash:number; target_limit_pct:number; max_positions:number;
  slippage_bps:number; minimum_commission:number; commission_per_share:number}};
type Live = Settings & {phase:'running'; head:string; dates:string[]; books:Board; managers:Partial<Record<Manager,Detail>>;
  reviews:Review[]; eligible:number; through:string|null; common:string[];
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
const slotLabel = (slot:string) => slot==='1030'?'10:30 AM ET':'2:30 PM ET';
const reviewKey = (r:Review) => r.session+'-'+(r.slot ?? 'close');
const reviewLabel = (r:Review) => dayLabel(r.session)+' · '+(r.slot?slotLabel(r.slot):'close');
const eastern = (time:string) => new Date(time).toLocaleTimeString('en-US',{timeZone:'America/New_York'})+' ET';
function Key({lane}:{lane:Lane}) {
  return <><i aria-hidden="true" style={{background:colors[lane]}} className="perf-dot"/>{labels[lane]}</>;
}

function ManagerBook({data, name}:{data:Live; name:Manager}) {
  const m=data.managers[name], progress=data.portfolios?.[name], book=m?.current ?? m?.latest ?? data.books[name];
  if (!m || !book || progress?.unavailable) return <article className="arena-book">
    <h3><Key lane={name}/></h3><p>{progress?.in_progress?'Review in progress.':'Awaiting a verified portfolio.'}</p>
  </article>;
  const latest=data.reviews.find(r=>r.session===progress?.last_review &&
    (r.slot ?? null)===(progress?.last_slot ?? null)) ?? data.reviews.at(-1)!;
  const review=latest.managers[name];
  const posted=!latest.slot && latest.day<=(progress?.through ?? data.dates.at(-1)!);
  const fills=review.checks.filter(c=>c.status==='filled'||c.status==='partial').length;
  const skipped=review.checks.filter(c=>c.status==='unfilled'||c.status==='partial'||c.status==='not_ordered').length;
  const missed=progress?.missed.filter(d=>!data.missed.includes(d)) ?? [];
  const buys=m.pending.filter(o=>o.action==='buy').length, sells=m.pending.length-buys;
  return <article className="arena-book">
    <header><h3><Key lane={name}/></h3><small>{data.models[name]}</small></header>
    {progress?.through && <small>{m.current?'Intraday estimate':'Close '+dayLabel(progress.through)}
      {progress.last_review && ' · Last review '+reviewLabel(latest)}</small>}
    {progress?.in_progress ? <p role="status">Review in progress</p> :
      progress?.blocked ? <p role="alert">Review paused for verification</p> :
      progress?.gap ? <p role="status">Market data pending for {dayLabel(progress.gap)}</p> : null}
    {missed.length>0 && <p>Missed reviews · {missed.map(dayLabel).join(', ')}</p>}
    {!!progress?.missed_slots?.length && <p>Missed reviews · {progress.missed_slots.map(key=>
      dayLabel(key.slice(0,10))+' '+slotLabel(key.slice(11))).join(', ')}</p>}
    <div className="arena-value"><strong>{cash(book.equity)}</strong>
      {book.returns != null && <b className={tone(book.returns)}>{fmt(book.returns)}</b>}</div>
    <div className="arena-line"><span>{cash(book.cash)} cash</span><span>{book.holdings.length} held</span>
      <span>{book.fills} {book.fills===1?'fill':'fills'}</span></div>
    <div className="arena-action">
      {review.status==='assumed' ? 'Assumed purchases · session averages' :
        posted && review.orders.length ? 'Opening orders processed · '+dayLabel(latest.day) :
        review.status !== 'accepted' ? 'Review '+words(review.status)+' · no new orders' :
        latest.slot && (fills || skipped) ? [fills && fills+' paper fill'+(fills===1?'':'s'),
          skipped && skipped+' incomplete or skipped'].filter(Boolean).join(' · ') :
        m.pending.length ? [buys && buys+' buy'+(buys===1?'':'s'),sells && sells+' sell'+(sells===1?'':'s')].filter(Boolean).join(' · ')+' pending' :
          review.checks.some(c=>c.reason) ? 'No eligible orders' : m.positions.length ? 'Hold positions' : 'Stay in cash'}
      {m.pending.length>0 && <small>For {dayLabel(m.pending[0].activation_session)} open</small>}
    </div>
    {m.pending.length>0 && <ul className="arena-chips">{m.pending.map(o=>
      <li key={o.symbol}>{o.action==='buy'?'+':'−'}{o.quantity} {o.symbol}</li>)}</ul>}
    <details><summary>Positions, costs and activity</summary>
      <dl>{([['Realized P&L',cash(m.realized)],['Distributions',cash(m.dividends)],
        ['Fees and modeled slippage',cash(m.costs)]])
        .map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
      {m.positions.map(p=><details key={p.symbol}>
        <summary>{p.symbol} × {p.quantity} · {fmt(p.quantity*p.close/book.equity,'%',false)} · {cash(p.net)} open P&amp;L</summary>
        <p>Opened {p.since} · Average cost {cash(p.price)} · Mark {cash(p.close)}</p>
        <p>{p.thesis}</p><p><strong>Revisit if </strong>{p.invalidation}</p>
      </details>)}
      {m.events.length===0 && <p>No fills or corporate actions yet.</p>}
      {m.events.slice().reverse().map(e=><p key={e.id}><b>{e.session} · {e.symbol}</b> · {e.method==='session_average'?'assumed buy at session average':words(e.kind)}
        {e.quantity!=null && ' × '+e.quantity}{e.price!=null && ' at '+cash(e.price)}
        {e.print_at && ' · '+eastern(e.print_at)+' · market price '+cash(e.reference!)}
        {e.slippage_cost!=null && ' · '+cash(e.slippage_cost)+' slippage'}
        {e.fee!=null && ' · '+cash(e.fee)+' fee'}{e.net_pnl!=null && ' · '+cash(e.net_pnl)+' net'}
        {e.amount!=null && ' · '+cash(e.amount)}{e.ratio && ' × '+e.ratio}{e.reason && ' · '+e.reason}</p>)}
    </details>
  </article>;
}

type Lines = Partial<Record<Lane,{curve:number[]}>>;
function Curves({dates,books,shown}:{dates:string[];books:Lines;shown:Lane[]}) {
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

type Score = {curve:number[]; returns:number; drawdown:number; cash_only?:boolean};
type HouseScores = {status:'unregistered'|'unavailable'|'in_progress'} |
  {status:'waiting'; first:string; arena_head:string} |
  {status:'ready'; dates:string[]; arena_head:string; books:Partial<Record<Manager,Score>> & {house:Score; timed:Score}};

function HouseBenchmark({head}:{head:string}) {
  // Only a reader opening this tab requests the comparison.
  const {data,error} = useLive<HouseScores>('arena/house');
  if (error || data?.status==='unavailable') return <p role="status">The House comparison is unavailable.
    Arena reviews continue independently.</p>;
  if (!data || data.status==='in_progress' || ('arena_head' in data && data.arena_head!==head))
    return <p role="status">Checking for matching verified closes…</p>;
  if (data.status==='waiting') return <p role="status">Waiting for the first shared return.
    The <Link to="/track-record#technical">House paper accounts</Link> start {dayLabel(data.first)}.
    A session counts once both ledgers record its close.</p>;
  if (data.status!=='ready') return <p>House paper tracking is not registered.</p>;
  const {dates,books}=data;
  const rows=([...managers,'house','timed'] as const).filter(k=>books[k]);
  return <>
    <p>{dayLabel(dates[0])} – {dayLabel(dates.at(-1)!)} · {dates.length-1} {dates.length===2?'session':'sessions'} ·
      Returns after costs from the first shared close.</p>
    <Curves dates={dates} books={books} shown={rows}/>
    <div className="perf-table arena-table" tabIndex={0}><table aria-label="Arena returns versus House">
      <thead><tr>{['Portfolio','Net return','vs 016A','vs 016B','Max drawdown'].map(h=><th key={h}>{h}</th>)}</tr></thead>
      <tbody>{rows.map(k=>{const b=books[k]!;return <tr key={k}>
        <td><Key lane={k}/>{b.cash_only && <small> · Cash only</small>}</td>
        <td className={tone(b.returns)}><strong>{fmt(b.returns)}</strong></td>
        {(['house','timed'] as const).map(m=>{const diff=b.returns-books[m].returns;
          return <td key={m} className={tone(diff)}>{k===m?'—':fmt(diff,' pp')}</td>;})}
        <td>{fmt(-b.drawdown)}</td>
      </tr>;})}</tbody>
    </table></div>
    {managers.filter(k=>!books[k]).map(k=><p key={k}>{labels[k]} is awaiting verification.</p>)}
    <p>016A follows House decisions at the next open. 016B adds chart timing. Differences are in percentage points.
      The portfolios can hold different stocks and cash balances.</p>
  </>;
}

function Scoreboard({data}:{data:Live}) {
  const [focus, setFocus]=useState<'common'|'latest'|'house'>('latest');
  const [hidden, setHidden]=useState<Lane[]>(['methods','capped','qqq']);
  const aligned=!!data.comparison.astra && !!data.comparison.opus && data.common.length>1;
  const matched=focus==='common' && aligned;
  const dates=matched?data.common:data.dates;
  const books=matched?data.comparison:data.books;
  const rows=lanes.filter(k=>books[k]).sort((a,b)=>(books[b]!.returns??0)-(books[a]!.returns??0));
  const selection=rows.filter(k=>!hidden.includes(k));
  const shown=selection.length?selection:rows.slice(0,1);
  const toggle=(k:Lane)=>setHidden(h=>shown.includes(k)?(shown.length>1?[...h,k]:h):
    h.filter(i=>i!==k && !shown.includes(i)));
  return <section>
    <div className="arena-heading"><h2>Performance</h2>
      <div className="perf-range" role="group" aria-label="Performance comparison">
        <button aria-pressed={!matched && focus!=='house'} onClick={()=>setFocus('latest')}>Latest Arena</button>
        <button aria-pressed={focus==='house'} onClick={()=>setFocus('house')}>vs House</button>
        {aligned && <button aria-pressed={matched} onClick={()=>setFocus('common')}>vs technical</button>}
      </div>
    </div>
    {focus==='house' ? <HouseBenchmark head={data.head}/> : <>
    {managers.some(k=>data.managers[k]?.current) &&
      <p>Intraday estimates appear above. Rankings use completed closes through {dayLabel(dates.at(-1)!)}.</p>}
    {managers.some(k=>data.portfolios?.[k]?.through && data.portfolios[k]!.through!==data.dates.at(-1)) &&
      <p>Returns are compared through the last shared close. Each portfolio above shows its own latest value.</p>}
    {dates.length>1 ? <>
      <p>{dayLabel(dates[0])} – {dayLabel(dates.at(-1)!)} · {dates.length-1} {dates.length===2?'session':'sessions'} · Select a portfolio name to toggle its line.</p>
      <Curves dates={dates} books={books} shown={shown}/>
      <div className="perf-table arena-table" tabIndex={0}><table aria-label="Matched net performance">
        <thead><tr>{['Portfolio','Net return','vs Astra','vs Opus','vs SPY','Max drawdown','Avg. invested','Turnover','Fills']
          .map(h=><th key={h}>{h}</th>)}</tr></thead>
        <tbody>{rows.map(k=>{const b=books[k]!;return <tr key={k}>
          <td><button onClick={()=>toggle(k)} aria-pressed={shown.includes(k)}><Key lane={k}/></button></td>
          <td className={tone(b.returns)}><strong>{fmt(b.returns)}</strong></td>
          {(['astra','opus','spy'] as const).map(m=>{const v=gap(b.returns,books[m]?.returns ?? null);
            return <td key={m} className={tone(v)}>{k===m?'—':fmt(v,' pp')}</td>;})}
          <td>{fmt(b.drawdown==null?null:-b.drawdown)}</td><td>{fmt(b.exposure,'%',false)}</td>
          <td>{fmt(b.turnover,'%',false)}</td><td>{b.fills}</td></tr>;})}</tbody>
      </table></div>
    </> : <p>Returns begin with the first close after {dayLabel(dates[0])}. No performance ranking yet.</p>}
    {(!books.spy || !books.qqq) && <p role="status">
      {[!books.spy && 'SPY', !books.qqq && 'QQQ'].filter(Boolean).join(' and ')} comparison pending.
      Both managers update independently of benchmark prices.</p>}
    {!aligned && <p>The technical comparison needs two common closes.
      {data.through && ' The morning studies are marked through '+dayLabel(data.through)+'.'}</p>}
    {matched && !books.methods &&
      <p>Some studies are waiting for matching verified balances.</p>}
    {matched && <p>The technical portfolios use a fixed stock list and shorter holding periods.
      The managers can invest beyond that list. Compare exposure and drawdowns alongside returns.</p>}
    </>}
  </section>;
}

function PurchaseDetails({entry,check}:{entry:PurchaseCase;check?:Verdict['checks'][number]}) {
  return <>
    <div className="arena-entry">
      <dl>
        <div><dt>3-year target</dt><dd>{cash(entry.target_3y_usd)}</dd></div>
        <div><dt>All-in limit</dt><dd>{cash(entry.effective_max_usd)}</dd></div>
        <div><dt>Expected / yr</dt><dd>{entry.expected_return_pct.toFixed(2)}%</dd></div>
        <div><dt>Required / yr</dt><dd>{entry.required_return_pct.toFixed(2)}%</dd></div>
      </dl>
      <small>Expected annual price return from {cash(entry.reference_usd)}, excluding dividends.</small>
      {entry.effective_max_usd < entry.max_entry_usd &&
        <small>The required return lowers the manager’s {cash(entry.max_entry_usd)} maximum to {cash(entry.effective_max_usd)}.</small>}
      {check?.fill_return_pct != null
        ? <small>At the simulated fill including costs, projected return is <strong>{check.fill_return_pct.toFixed(2)}% per year</strong>.</small>
        : check?.sizing_return_pct != null && <small>At the sizing price including costs, projected return is <strong>{check.sizing_return_pct.toFixed(2)}% per year</strong>.</small>}
    </div>
    <p><strong>Valuation</strong> · {entry.valuation}</p>
    <p><strong>Key assumption</strong> · {entry.key_assumption}</p>
    <p><strong>Why this over alternatives</strong> · {entry.opportunity_cost}</p>
  </>;
}

function ReviewNotes({name,review}:{name:Manager;review:Review}) {
  const r=review.managers[name];
  const report=r.report;
  const [expanded, expand]=useState(false);
  const text=report?.summary ?? '';
  const long=text.length>400;
  return <article className="arena-notes">
    <header><h3><Key lane={name}/></h3><small>{report && r.model && r.model+' · '}
      {report?r.searches+(r.searches===1?' research call':' research calls'):words(r.status)}</small></header>
    {!report ? <p>{r.status==='in_progress' ? 'This review is still running.' :
      r.status==='no_review' ? 'No verified review for this session.' :
        'There was no verified decision. Existing shares and cash carried forward.'}</p> : <>
      <p>{long && !expanded?text.slice(0,340).replace(/\s+\S*$/,'')+'…':text}
        {long && <> <button className="arena-more" aria-expanded={expanded} onClick={()=>expand(!expanded)}>
          {expanded?'Show less':'Full review'}</button></>}</p>
      {report.decisions.map(d=>{
        const order=r.orders.find(o=>o.symbol===d.symbol);
        const check=r.checks.find(o=>o.symbol===d.symbol);
        const skipped=review.slot && check?.status==='not_ordered';
        return <details key={d.symbol}>
          <summary><b>{d.symbol}</b>
            <span>{check?.status==='assumed'?'Assumed buy × '+check.quantity+' at '+cash(check.price!):
              skipped?'Skipped':review.slot && check?.status==='unfilled'?'Unfilled':
              review.slot && order && check?.print_at?words(order.action)+' × '+check.quantity+' at '+cash(check.price!):
              order?words(order.action)+' × '+order.quantity:check?.reason || 'Hold'}</span>
            {d.target_pct!=null && <small>{d.target_pct}% target</small>}</summary>
          {skipped && check?.reason && <p>{check.reason}</p>}
          {check?.sizing_price!=null && <p>Sized at {cash(check.sizing_price)} · {dayLabel(review.day)} session average fill.</p>}
          {order && (review.slot ? <p>Requested {words(order.action)} × {order.quantity} · Sized at {cash(order.reference)}
            {check?.print_at && ' · '+words(check.status)+' at '+eastern(check.print_at)}
            {check?.reason && ' · '+check.reason}</p> :
            <p>Submitted for {dayLabel(review.day)} · {cash(order.reference)} sizing price</p>)}
          <p>{d.thesis}</p>
          {d.entry && <PurchaseDetails entry={d.entry} check={check}/>}
          <p><strong>What changes the view</strong> · {d.invalidation}</p>
        </details>;
      })}
      <details><summary>Research sources <small>{report.sources.length}</small></summary>
        <ol>{report.sources.map((url,i)=><li key={i}>
          <a target="_blank" rel="noopener noreferrer" href={url}>{url}</a></li>)}</ol>
      </details>
      <small className="arena-time">{r.status==='assumed'?'Original submission':'Recorded'} {new Date(r.at).toLocaleString('en-US',{dateStyle:'medium',timeStyle:'short',timeZone:'America/New_York'})} ET</small>
    </>}
  </article>;
}

function Journal({data}:{data:Live}) {
  const [choice,select]=useState('');
  const r=data.reviews.find(v=>reviewKey(v)===choice) ?? data.reviews.at(-1)!;
  return <section>
    <div className="arena-heading"><h2>Decision journal</h2>
      <select aria-label="Review time" value={choice} onChange={e=>select(e.target.value)}>
        <option value="">Latest review</option>
        {data.reviews.slice().reverse().map(v=><option key={reviewKey(v)} value={reviewKey(v)}>{reviewLabel(v)}</option>)}
      </select>
    </div>
    <p>{reviewLabel(r)} · {r.slot?'Same-session paper orders.':r.average_execution?
      'Opus used the '+dayLabel(r.day)+' open. Astra used assumed session averages.':
      'Orders for '+dayLabel(r.day)+' open.'} Select a stock to see the thesis and exit criteria.</p>
    {r.launch_correction && <details className="arena-correction">
      <summary>First review corrected before the open</summary>
      <p>Both submissions initially failed validation. The original Opus report passed after we raised the text and citation limits.
        {r.launch_correction.astra_recovery
          ? ' After a search format error, Astra was asked once more using the same inputs.'
          : ' A search format error prevented us from saving Astra’s report. Astra stayed in cash.'}
        {' '}The original records remain in the audit history.</p>
    </details>}
    <div className="arena-grid">{managers.map(k=><ReviewNotes key={k+reviewKey(r)} name={k} review={r}/>)}</div>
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
    {data.intraday ? <p>From {dayLabel(data.intraday.first)}, each manager reviews its portfolio at 10:30 AM and 2:30 PM Eastern.
      Early closes skip the afternoon review.
      {data.intraday.research_max_age_seconds && data.intraday.review_quotes_effective &&
        <> From {dayLabel(data.intraday.review_quotes_effective)}, research can use timestamped prices up to {data.intraday.research_max_age_seconds/60} minutes old.
          Arena refreshes expired quotes individually.</>}
      {' '}After each decision, Arena requests fresh prices to size orders. A paper fill requires a Yahoo Finance trade after submission.
      Sizing and fill prices must be at most {data.intraday.max_age_seconds} seconds old. Orders expire within {data.intraday.expires_seconds} seconds.
      Earlier orders keep their original opening rules.</p> :
      <p>A close determines whole shares for the next regular open. The next completed daily bar confirms fills.</p>}
    {data.intraday?.entry_policy==='purchase-case-v1' && <p>For new purchases and additions, each manager sets a maximum entry price and a required annual return.
      The all-in limit is the lower of that maximum and the price that delivers the required return at the three-year target.
      The simulated cost per share includes slippage and commission.
      Expand the stock in the decision journal to see the assumptions and any reason a purchase was skipped.</p>}
    <p>Each manager has separate listing and price checks, decisions and trade records.
      Sales precede purchases, subject to available cash.
      The simulation uses {r.slippage_bps} basis points of slippage per side and ${r.commission_per_share}
      {' '}per share with a {cash(r.minimum_commission)} minimum.
      Splits adjust shares. Dividends enter cash on the ex-date. Cash earns no interest.
      SPY and QQQ start with the same budget and buy once. Their prices and the other paper strategies
      enter only the performance comparison. A delayed benchmark never delays a manager review.</p>
    <p>Managers receive their own account, earlier decisions and market data. They research public sources
      without House ratings, watchlists, trades or the other manager’s decisions.
      Missing prices for existing positions can pause that manager. A new candidate without a price is skipped.</p>
    <p>Returns compare closing equity after modeled costs. Earlier accounts keep their positions and are
      rebased to the first common close. Differences are in percentage points. Drawdown uses closing peaks.
      Turnover divides the value of all buys and sells by average equity. Strategy horizons, information and exposure differ.
      <Link to="/track-record"> Fundamental forecast grades</Link> remain separate from <Link to="/track-record#technical">paper entry results</Link>.</p>
    <p>{data.intraday?'Closing valuation runs at 5:30 PM Pacific without a manager review.':'Reviews start at 5:30 PM Pacific on trading days.'} Registered from {dayLabel(data.first)} · Last verified {new Date(data.verified).toLocaleString()}.</p>
  </details>;
}

export default function Arena({data}:{data:ArenaData}) {
  if(data.phase==='unavailable') return <p role="alert">Arena verification is unavailable. Results are withheld until the ledger is consistent.</p>;
  if(data.phase==='inactive') return <p>The paper Arena is not registered on this installation.</p>;
  return <div className="arena">
    <div className="arena-heading arena-title"><h2>Portfolio arena</h2>
      <span>Paper only · US-listed stocks</span></div>
    {data.in_progress && <p role="status">Reviews publish separately as each manager finishes.</p>}
    {data.phase==='waiting' ? <p>First close {dayLabel(data.first)} · Astra and Opus each start with {cash(data.rules.initial_cash)}.</p> : <>
      <p>Each manager selects stocks independently. House results enter only the performance comparison.</p>
      <p>{data.intraday && <>Reviews at 10:30 AM and 2:30 PM ET · </>}Latest review {reviewLabel(data.reviews.at(-1)!)} ·
        {' '}{data.eligible.toLocaleString()} listings before price checks</p>
      {data.missed.length>0 && <p className="perf-pending">Missed reviews · {data.missed.join(', ')}</p>}
      <div className="arena-grid">{managers.map(k=><ManagerBook key={k} name={k} data={data}/>)}</div>
      {!data.intraday && data.dates.length === 1 && <p>Pending instructions have no effect on equity. Fills are checked after the next market close.</p>}
      {data.dates.length===1 && <Journal data={data}/>}
      <Scoreboard data={data}/>
      {data.dates.length>1 && <Journal data={data}/>}
    </>}
    <Method data={data}/>
  </div>;
}
