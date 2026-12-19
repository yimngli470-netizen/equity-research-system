import { Link } from 'react-router-dom';
import { useLive } from './ledger';
import './timing.css';

type Side = 'A' | 'B';
type Order = {symbol:string; day:string; action:string; first:string; run?:string; target?:number};
type Entry = Order & {event:string; book?:Side; price?:number; dollars?:number; fee?:number;
  reason?:string; timing?:string; trigger?:string};
type Book = {equity:number; cash:number; exposure:number; costs:number; net:number; drawdown:number;
  orders:Order[]; positions:Record<string,number>; fills:number};
type Study = {
  verified:boolean; status?:string; through:string; last:string|null; next:string; reviews:number;
  holdings:string[]; universe:string[]; waiting:Record<string,Order>; difference:number; spy:number|null;
  books:Record<Side,Book>; statuses:Record<string,string>; counts:Record<string,number>; timing:Record<string,number>;
  events:Entry[]; latest:{timing:string; candidates:string[]}|null; missed:string[]; overdue?:string; problems:string[];
  policy:{cash:number; lot:number; fee:number; bps:number; max_wait:number; history:number};
  archive?:{verified:boolean; last:string; reviews:number; ending_cash:number; fills:number};
};
const sides:Side[] = ['A','B'];
const names = {A:'Next open', B:'Astra timing'};
const labels:Record<string,string> = {awaiting:'Awaiting first check', no_report:'No House report', prelaunch:'Before launch',
  pending:'Research pending', failed:'Research failed', review:'Needs review', expired:'Expired', buy:'Buy',
  reduce:'Reduce', sell:'Sell', hold:'Hold'};
const descriptions:Record<string,string> = {chart:'Chart',order:'Queued',fill:'Filled',cancel:'Cancelled',
  no_cash:'Cash limit',unfilled:'Opening at or above target',price_review:'Price check',incomplete_chart:'Incomplete history'};
const money = (v:number) => v.toLocaleString('en-US',{style:'currency',currency:'USD',minimumFractionDigits:2});
const pct = (v:number) => (100*v).toFixed(2)+'%';
const day = (v:string) => new Date(v+'T12:00:00').toLocaleDateString('en-US',{month:'short',day:'numeric',year:'numeric'});
const list = (o:Order) => o.action+' '+o.symbol;

function BookView({side,book:b,start}:{side:Side;book:Book;start:number}){
  const positions = Object.entries(b.positions);
  return <div className={'tm-book tm-'+side}>
    <div className="tm-title"><b>016{side}</b> {names[side]}</div>
    <div className="tm-balance">{money(b.equity)} <span>{b.fills?pct(b.net/start):'Cash only'}</span></div>
    <div>{positions.length} held · {b.fills} fills{b.fills>0 && ' · '+pct(b.exposure)+' invested'}</div>
    {!!b.orders.length && <p className="tm-flag">Pending · {b.orders.map(list).join(', ')}</p>}
  </div>;
}

function Log({items}:{items:Entry[]}){
  if (!items.length) return null;
  return <details className="tm-fold">
    <summary>Orders, fills and timing decisions · {items.length}</summary>
    {items.map((e,i)=><div key={i} className="tm-log">
      <time>{day(e.day)}</time>
      <div><strong>{e.book?'016'+e.book+' · ':''}{descriptions[e.event] || e.event} {e.timing && '· '+e.timing} · {list(e)}</strong>
        {e.run && <> · <Link to={'/stock/'+e.symbol+'?assessment='+encodeURIComponent(e.run)+'#assessment-history'}>House report ↗</Link></>}
        {e.price!=null && <p>{money(e.price)} at open{e.dollars!=null && ' · '+money(e.dollars)+' simulated · '+money(e.fee||0)+' cost'}</p>}
        {e.reason && <p>{e.reason}</p>}
        {e.trigger && <p>Watch for {e.trigger}</p>}
      </div>
    </div>)}
  </details>;
}

function Audit({data:d}:{data:Study}) {
  const p=d.policy;
  const other=d.universe.filter(x=>!d.holdings.includes(x));
  return <>
    <Log items={d.events}/>
    <details className="tm-fold">
      <summary>House coverage · {d.holdings.length} holdings and {other.length} watchlist names</summary>
      {Object.entries(d.counts).map(([key,n])=><p key={key}><b>{labels[key] || key} · {n}</b> · {d.universe.filter(x=>d.statuses[x]===key).join(', ')}</p>)}
      <p>Holdings · {d.holdings.join(', ') || 'None'}</p>
      <p>Watchlist only · {other.join(', ') || 'None'}</p>
      <p>These lists set eligibility. Both paper accounts started entirely in cash. Only a new, published House Buy with a supported target can open a position.</p>
    </details>
    <details className="tm-fold">
      <summary>Positions, costs and study rules</summary>
      {sides.map(s=>{
        const b=d.books[s];
        return <div className="tm-audit" key={s}>
          <b>016{s} · {names[s]}</b>
          <p>Cash {money(b.cash)} · Costs {money(b.costs)} · Worst drawdown {pct(b.drawdown)}</p>
          <p>{Object.entries(b.positions).map(([t,v])=>t+' '+money(v)).join(' · ') || 'No open positions'}</p>
        </div>;
      })}
      <p>Fully invested SPY reference · {d.spy==null?'Unavailable':money(d.spy)}. Compare exposure before drawing conclusions.</p>
      <p>Each book starts at {money(p.cash)}. One {money(p.lot)} lot per name. A Reduce trims half once per new report. A Sell exits both books at the next eligible open. There is no time stop.</p>
      <p>Astra sees {p.history} completed daily bars for pending buys and trims. After {p.max_wait} market sessions a still-valid instruction proceeds. A changed thesis cancels a wait. No entry at or above the House target.</p>
      <p>Fractional simulated positions use adjusted daily returns and regular opening prices. Costs are {p.bps} basis points plus {money(p.fee)} per fill. The next morning confirms fills.</p>
      <p>{d.reviews} reviews · {d.timing.accepted||0} accepted chart batches · {d.missed.length} missed sessions{d.missed.length>0 && ' · '+d.missed.join(', ')}</p>
      {Object.entries(d.timing).filter(([k])=>!['accepted','not_needed'].includes(k)).map(([k,n])=>
        <p key={k}>Chart batches · {k.replaceAll('_',' ')} · {n}</p>)}
    </details>
    {d.archive?.verified && <details className="tm-fold">
      <summary>Archived · 012 ended {day(d.archive.last)}</summary>
      <p>House entries and House + Astra used short-term exits. Both finished in cash with {money(d.archive.ending_cash)} each, {d.archive.fills} fills and no pending orders across {d.archive.reviews} reviews. Their history stays separate from 016.</p>
    </details>}
  </>;
}

export default function Timing({compact=false}:{compact?:boolean}) {
  const {data:d,error} = useLive<Study>('timing');
  if (error || !d?.verified) return <p className="tm-unavailable" role="status">016 · {error || (!d?'Verifying paper balances…':
    d.status==='in_progress'?'Review in progress':d.status==='unregistered'?'Waiting for registration':'Verification needs review. Balances withheld.')}</p>;
  const wait=Object.values(d.waiting);
  const pending=sides.flatMap(s=>d.books[s].orders);
  const hasFills=sides.some(s=>d.books[s].fills);
  const failed=d.latest && !['not_needed','accepted'].includes(d.latest.timing);
  const problem=d.problems.find(x=>!d.last || x>d.last);
  const gap=d.events.some(e=>e.day===d.last && ['price_review','incomplete_chart'].includes(e.event));
  const title=problem?'Market data needs review':d.overdue?'Review overdue':failed?'Chart assessment unavailable':gap?'Price history needs review':
    pending.length?'Opening orders pending':wait.length?'Astra is waiting':!hasFills?'Waiting for a fresh House Buy':'Following the House thesis';
  return <section className={'tm-study'+(compact?' tm-compact':'')} aria-label="016 long-term paper comparison">
    <div className="tm-head">
      <div>
        <div className="tm-label">016 · Fundamental timing · Paper only</div>
        <h2>{title}</h2>
        <p>{d.universe.length} names · {d.last?'Reviewed '+day(d.last)+' · Priced through '+day(d.through):'First check '+day(d.next)} · 5 am Pacific</p>
      </div>
      {compact ? <Link to="/track-record#technical">Compare books ↗</Link> :
        <div className="tm-gap"><span>Timing difference · B − A</span><strong>{hasFills?(d.difference>0?'+':'')+money(d.difference):'No fills yet'}</strong></div>}
    </div>
    {(failed || problem || d.overdue || gap) && <p className="tm-alert" role="status">
      {problem || d.overdue ? 'Last verified balances shown. Missing review for '+(problem||d.overdue)+'.' :
        failed ? 'Astra timing was '+d.latest?.timing.replaceAll('_',' ')+'. A missing decision is never counted as a vote to wait.' :
        'A price check or incomplete chart prevented a decision. See the record below.'}</p>}
    {compact ? <div className="tm-line">{sides.map(s=><span key={s}>016{s} · {names[s]} <b>{money(d.books[s].equity)}</b></span>)}</div> :
      <>
        <div className="tm-books">{sides.map(s=><BookView key={s} side={s} book={d.books[s]} start={d.policy.cash}/>)}</div>
        <p className="tm-note">The House chooses what to own over 1–3 years. Astra can delay a buy or trim. A Sell exits both books at the next opening.</p>
        {wait.map(w=><p key={w.symbol} className="tm-flag">016B · {list(w)} pending since {day(w.first)}</p>)}
        <Audit data={d}/>
      </>}
  </section>;
}
