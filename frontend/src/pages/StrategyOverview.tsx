import { Fragment, useState } from 'react';
import { Link } from 'react-router-dom';
import type { ArenaData } from './Arena';
import { useLive } from './ledger';
import './reading.css';
import './strategies.css';

const strategies = ['010','011','house','both','014','015','rules','random','spy'] as const;
type Code = typeof strategies[number];
const labels: Record<Code, [string,string,string]> = {
  '010':['010','Astra','Technical signals with the SPY trend filter.'],
  '011':['011','Astra + YouTube','Same technical rules as 010, with reviewed lessons.'],
  house:['012','House entries','Eligible house buys only, with the same mechanical exits.'],
  both:['012','House + Astra','A house buy also needs a buy from 010. Explicit 010 sells apply.'],
  '014':['014','Astra · no SPY veto','SPY is visible. A weak trend cannot veto an entry.'],
  '015':['015','Astra + YouTube · no veto','Same rules as 014, with reviewed lessons.'],
  rules:['Control','Rules only','Fixed trend and momentum rules, without an analyst.'],
  random:['Control','Random entry','One predetermined seed. The full group of random controls is reported below.'],
  spy:['Control','Passive SPY','SPY under the original exposure cap. Includes cash and modeled costs.'],
};
type Order = {action:string; symbol:string; quantity:number; cap?:number; stop?:number; activation_session:string; thesis?:string};
type Fill = {kind:string; symbol:string; quantity:number; price:number; session:string};
type Metric = number|null;
type Row = {
  start:string; first:string; recorded:number; scheduled:number; missed:string[]; days:number;
  status:string; held:string[]; pending:Order[]; recent:Fill[]; net:number; returns:Metric;
  drawdown:Metric; exposure:Metric; cost:number; fills:number; closed:number; wins:number; average:Metric;
  curve:[string,number][];
};
type Pair = {left:Code;right:Code;start:string;end:string;intervals:number;left_return:Metric;right_return:Metric;difference:Metric;exposure_delta:Metric;left_fills:number;right_fills:number};
type Coverage = {day:string; buys:number; qualified:number; total:number; missing:number};
type Choice = {action:string;thesis:string};
type Board = {
  through:string;latest:string;verified:string;rows:Partial<Record<Code,Row>>;unavailable:string[];
  pairs:Pair[];coverage:Coverage[];
  market?:{spy:number;sma200:number;spy_veto:boolean;identical:boolean;paired:boolean;
    differences:{symbol:string;'014':Choice;'015':Choice}[]};
  controls?:{n:number;median:number|null;ahead:number;tied:number};
  match:Partial<Record<Code,{reviews:number;shared:number;different:number}>>;
};
type EntryData = {verified?:string;last?:string; preview?:{cutoff:string;qualified:number;total:number;eligible:number;
  groups:Record<string,string[]>;queue?:{waiting:string[]; repairs:Record<string,string>; assigned:string[];day:string}}};
const reasons:Record<string,string> = {buy:'Buy',pass:'Qualified pass',methods:'Methods disagree',funding:'Funding gap',
  compensation:'Missing compensation',failed:'Failed',pending:'Pending',uncovered:'Uncovered',specialist:'Specialist needed',other:'Other gaps'};
const cash = (v?:Metric) => v==null?'—':v.toLocaleString('en-US',{style:'currency',currency:'USD'});
const pct = (v?:Metric,unit='%') => v==null?'—':(v*100).toFixed(2)+unit;
const signed = (v:Metric) => v==null?'—':(v>0?'+':'')+pct(v);
const pp = (v:Metric) => v==null?'—':(v>0?'+':'')+pct(v,' pp');
const date = (v:string) => new Date(v+'T12:00:00').toLocaleDateString('en-US',{month:'short',day:'numeric'});
const tone = (x:Metric) => !x?'':x>0?'perf-green':'perf-red';

function stage(code:Code,row:Row,b:Board) {
  const count = b.coverage.at(-1);
  if (row.pending.length) return row.pending.map(x=>x.action[0].toUpperCase()+x.action.slice(1)+' '+x.quantity+' '+x.symbol).join(', ')+' · pending';
  if (code==='house'||code==='both') {
    if (!count?.qualified) return 'No usable reports';
    if (!count.buys) return 'No buy · '+count.qualified+'/'+count.total+' usable';
    return code==='both'?'No joint order':'No new order';
  }
  if (row.status==='control') return row.held.length ? row.held.join(', ') : 'In cash';
  if (row.status==='no_candidates') return (code==='010'||code==='011') && b.market?.spy_veto ? 'SPY filter blocked' : 'No candidates';
  if (row.status==='accepted') return row.held.length ? 'Holding · '+row.held.join(', ') : 'Analyst waited';
  return row.status.replaceAll('_',' ');
}

function StrategyTable({board:b}:{board:Board}) {
  const [expanded,show] = useState<Code|null>(null);
  const random = b.controls;
  return <div className="sb-rows">
    <div className="sb-line sb-head"><span>Portfolio</span><span>Latest review</span>
      <span>Net return</span><span>Net P&amp;L</span><span>Drawdown</span><span>Avg. invested</span><span>Cost</span><span>Closed</span><span/></div>
    {strategies.map(code=>{
      const row=b.rows[code];
      const [id,name,policy]=labels[code];
      const open = code===expanded;
      if (!row) return <div key={code} className="sb-missing">{id} · {name} — Awaiting matching verification</div>;
      return <Fragment key={code}>
        <button className={'sb-line sb-strategy'+(code==='rules'?' sb-control':'')} onClick={()=>show(open?null:code)} aria-expanded={open}>
          <span><em>{id}</em>{name}</span>
          <span className={row.pending.length?'sb-pending':''}>{stage(code,row,b)}</span>
          <strong className={tone(row.returns)}>{signed(row.returns)}</strong>
          <span>{row.days?cash(row.net):'—'}</span>
          <span>{row.drawdown==null?'—':pct(-row.drawdown)}</span>
          <span>{pct(row.exposure)}</span>
          <span>{cash(row.cost)}</span>
          <span>{row.closed}</span><span aria-hidden>{open?'−':'+'}</span>
        </button>
        {open && <div className="sb-breakdown">
          <b>{policy}</b>
          <p>First scheduled {row.first} · {row.recorded}/{row.scheduled} reviews · {row.days} return intervals · {row.fills} fills
            {row.missed.length>0 && ' · Missed '+row.missed.join(', ')}</p>
          <p>Net {cash(row.net)} · Costs {cash(row.cost)} · Peak drawdown {pct(row.drawdown)} · Average invested {pct(row.exposure)}
            {row.closed ? ' · '+row.wins+'/'+row.closed+' profitable · Average trade '+cash(row.average) : ' · No closed trades'}</p>
          {!!row.held.length && <p>Open positions · {row.held.join(', ')}</p>}
          {row.pending.map(o=><p key={o.symbol}><b>Pending {o.activation_session} · {o.action} {o.quantity} {o.symbol}</b>
            {o.cap!=null && ' · Cap '+cash(o.cap)} {o.stop!=null && ' · Stop '+cash(o.stop)}<br/>{o.thesis}</p>)}
          {row.recent.length>0 && <div><b>Latest simulated fills</b>{row.recent.map((f,i)=><p key={i}>{f.session} · {f.kind==='buy_fill'?'Buy':'Sell'} {f.quantity} {f.symbol} at {cash(f.price)}</p>)}</div>}
        </div>}
      </Fragment>;
    })}
    <div className="sb-foot">{random && <>Of {random.n} random controls, {random.ahead} beat 010 and {random.tied} tied it. Median {signed(random.median)}. </>}
      Net of modeled fees and slippage. Each row starts at its own opening balance. A dash means no elapsed return.</div>
  </div>;
}

function PathComparison({board:b,pair:p}:{board:Board;pair:Pair}) {
  if (!p.intervals) return <p>No common return interval yet.</p>;
  const trails=[p.left,p.right].map(k=>{
    const rows=(b.rows[k]?.curve||[]).filter(([d])=>d>=p.start&&d<=p.end);
    return rows.map(([,v])=>(1+v)/(1+rows[0][1])-1);
  });
  if (!trails.every(v=>v.length===p.intervals+1)) return null;
  const hi=Math.max(.001,...trails.flat()), lo=Math.min(-.001,...trails.flat());
  const y=(v:number)=>5+62*(hi-v)/(hi-lo);
  const shared=trails[0].every((v,i)=>Math.abs(v-trails[1][i])<.000001);
  return <div className="sb-path">
    <div><span>{labels[p.left][1]} <b>{signed(p.left_return)}</b></span>
      <span>{labels[p.right][1]} <b>{signed(p.right_return)}</b></span></div>
    {shared?<p>Both had the same net return at each close.</p>:
      <svg viewBox="0 0 400 72" role="img" aria-label="Cumulative net returns from a common starting balance">
        <line x1={0} x2={400} y1={y(0)} y2={y(0)} stroke="var(--border)" strokeDasharray="3 3"/>
        {trails.map((values,i)=><polyline key={i} stroke={i?'var(--muted)':'var(--accent)'}
          strokeDasharray={i?'5 3':undefined} strokeWidth="2" fill="none"
          points={values.map((v,j)=>(j*400/p.intervals)+','+y(v)).join(' ')}/>)}
      </svg>}
  </div>;
}

function Matchup({board:b}:{board:Board}) {
  const [selection,pick] = useState('015-014');
  const key = (p:Pair)=>p.left+'-'+p.right;
  const pair = b.pairs.find(x=>key(x)===selection)||b.pairs[0];
  if (!pair) return <div className="sb-card">No verified pairs available.</div>;
  const {left,right} = pair;
  const pairName = (v:Code) => v==='house'?'012 house':v==='both'?'012 joint':v==='spy'?'SPY':v;
  const match = (left==='011' && right==='010')||(left==='015'&&right==='014') ? b.match[left] : null;
  const market=b.market;
  const latestDifference = left==='015' && right==='014' && market?.paired && market.identical ? market.differences[0] : null;
  return <section className="sb-card">
    <div className="sb-label"><h3>Matched comparison</h3>
      <select value={key(pair)} aria-label="Strategy comparison" onChange={e=>pick(e.target.value)}>
        {b.pairs.map(p=><option value={key(p)} key={key(p)}>{pairName(p.left)} vs {pairName(p.right)}</option>)}
      </select>
    </div>
    <p>{pair.intervals?date(pair.start)+' – '+date(pair.end)+' · '+pair.intervals+' daily returns':'Opening balance only'}</p>
    <PathComparison board={b} pair={pair}/>
    <dl><div><dt>Return difference</dt><dd>{pp(pair.difference)}</dd></div><div><dt>Exposure difference</dt><dd>{pp(pair.exposure_delta)}</dd></div>
      <div><dt>Fills</dt><dd>{pair.left_fills} / {pair.right_fills}</dd></div></dl>
    {match && <p>{match.reviews} identical-input {match.reviews===1?'review':'reviews'} · {match.different} of {match.shared} shared decisions differed.</p>}
    {latestDifference && <details><summary>{latestDifference.symbol} · 015 {latestDifference['015'].action} vs 014 {latestDifference['014'].action}</summary>
      {(['015','014'] as const).map(k=><p key={k}><b>{k}</b> {latestDifference[k].thesis}</p>)}</details>}
    {!match && <p>{left==='house'||left==='both'?'Missing reports limit this test.':right==='random'?'This is one preselected random seed.':right==='spy'?'SPY uses the registered exposure cap.':right==='rules'?'The control uses fixed momentum and trend rules.':'The SPY filter changes when a stock can enter.'} Matching dates do not guarantee equal exposure.</p>}
  </section>;
}

function CoverageCard({board:b}:{board:Board}) {
  const {data,error} = useLive<EntryData>('entries');
  const sealed = b.coverage.at(-1);
  if (!sealed) return <section className="sb-card">012 coverage awaits verification.</section>;
  const p = !error && data?.verified && data.last===sealed.day ? data.preview : null;
  return <section className="sb-card">
    <div className="sb-label"><h3>House coverage · 012</h3><Link to="/track-record#technical">Audit ↗</Link></div>
    <p>Sealed {date(sealed.day)} · <b>{sealed.qualified} of {sealed.total} usable</b> · {sealed.buys} buys</p>
    <div className="sb-bars" aria-hidden>{Array.from({length:sealed.total},(_,i)=><i key={i} className={i<sealed.qualified?'sb-ok':''}/>)}</div>
    {!p?<p>Next cutoff check unavailable.</p>:<>
      <p><b>Preview · {date(p.cutoff)} midnight ET</b> · {p.qualified}/{p.total} usable, {p.eligible} buys. Excluded names have no vote.</p>
      {p.queue && <p>{p.queue.waiting.length} awaiting research · {Object.keys(p.queue.repairs||{}).length} need data first</p>}
      <details><summary>What is missing?</summary>
        {p.groups.pass?.length>0 && <p><b>Qualified, no buy · </b>{p.groups.pass.join(', ')}</p>}
        {p.groups.buy?.length>0 && <p><b>Qualified buy · </b>{p.groups.buy.join(', ')}</p>}
        {Object.entries(p.groups).filter(([k])=>k!=='buy'&&k!=='pass').map(([k,group])=><p key={k}><b>{reasons[k]||k} · </b>{group.join(', ')}</p>)}
        {p.queue && <p>{p.queue.assigned.length>0 && 'Assigned '+p.queue.day+' · '+p.queue.assigned.join(', ')+'. '}
          {p.queue.waiting.length>0 && 'Research queue · '+p.queue.waiting.join(', ')}</p>}
        {Object.entries(p.queue?.repairs||{}).map(([t,why])=><p key={t}><b>{t} · </b>{why}</p>)}
        <p>Usable at each review · {b.coverage.slice(-5).map(c=>date(c.day)+' '+c.qualified+'/'+c.total).join(' · ')}</p>
        <p>The preview uses reports already recorded. Only a future sealed session can change eligibility.</p>
      </details>
    </>}
  </section>;
}

type Grades = {rows:{key:string;author:string;status:string;deferred?:boolean;correct?:boolean;entry?:string;mark?:string;due?:string;
  target_hit?:boolean;target_day?:string;rating?:string;target?:number;issues?:string[];basis_changed?:boolean;distribution_review?:boolean}[]};
function FundamentalSummary(){
  const {data,error} = useLive<Grades>('performance?scope=book&vintage=current&months=12&annual=true');
  const authors=['house','opus','astra'];
  const valid=(data?.rows||[]).filter(r=>r.status==='published'&&!r.deferred&&!r.distribution_review&&!r.basis_changed);
  const firstDue=valid.filter(r=>r.target!=null && r.target_hit==null && r.target_day).map(r=>r.target_day!).sort()[0];
  const graded=valid.filter(r=>r.correct!=null&&r.entry&&r.mark);
  const group = (r:Grades['rows'][number]) => [r.key,r.entry,r.mark].join('/');
  const sets = new Map<string,Set<string>>();
  for (const r of graded) {
    const key = group(r);
    if (!sets.has(key)) sets.set(key,new Set());
    sets.get(key)?.add(r.author);
  }
  const paired=graded.filter(r=>authors.every(a=>sets.get(group(r))?.has(a)));
  return <section className="sb-card">
    <div className="sb-label"><h3>12-month outlooks</h3><Link to="/track-record?outlook=annual#fundamentals">Fundamentals ↗</Link></div>
    {error||!data ? <p role="status">{error || 'Checking outcomes…'}</p> : <>
      <p>Portfolio · Astra 6.3 cohort · Deferred views excluded</p>
      <table><thead><tr><th>Analyst</th><th>Ratings</th><th>Paired hits</th><th>Target hits</th></tr></thead>
      <tbody>{authors.map(a=>{
        const subset=paired.filter(r=>r.author===a);
        const prices=valid.filter(r=>r.author===a&&r.target_hit!=null);
        return <tr key={a}><td>{a==='house'?'House':a==='opus'?'Opus':'Astra'}</td>
          <td>{valid.filter(r=>r.author===a && r.rating).length}</td>
          <td>{subset.length?subset.filter(r=>r.correct).length+' / '+subset.length:'—'}</td>
          <td>{prices.length?prices.filter(r=>r.target_hit).length+' / '+prices.length:'—'}</td></tr>;
      })}</tbody></table>
      <p>{!paired.length?'No matched rating outcomes yet. ':''}Paired ratings share a run and return window. Targets score individually within 10% at maturity.{firstDue && ' First ungraded target due '+firstDue+'.'}</p>
    </>}
  </section>;
}

function ArenaSummary(){
  const {data,error} = useLive<ArenaData>('arena');
  return <section className="sb-card">
    <div className="sb-label"><h3>Open universe · 013</h3><Link to="/track-record#arena">Arena ↗</Link></div>
    {error || data?.phase!=='running'? <p>{error || (data?'Awaiting verified accounts.':'Checking Arena…')}</p>:<>
      <p>Separate rules · {date(data.first)} – {date(data.dates.at(-1) || data.first)}</p>
      <table><thead><tr><th>Book</th><th>Net</th><th>Invested</th><th>Fills</th></tr></thead>
        <tbody>{(['astra','opus','spy'] as const).map(k=>{
          const a=data.books[k];
          if (!a) return null;
          return <tr key={k}><td>{k==='spy'?'SPY':k==='opus'?'Opus':'Astra'}</td>
            <td className={tone(a.returns)}>{signed(a.returns)}</td><td>{pct(a.exposure)}</td><td>{a.fills}</td></tr>;
        })}</tbody></table>
      <p>{data.reviews.some(x=>x.average_execution)?'Includes assumed session-average fills. ':''}Different universe and sizing. Compare within Arena.</p>
    </>}
  </section>;
}

export default function StrategyOverview() {
  const {data:b,error} = useLive<Board>('strategies');
  const core=b?.rows['010'];
  const rows=(b?strategies.map(k=>b.rows[k]).filter((v):v is Row=>!!v):[]);
  const active=rows.filter(r=>r.status!=='control');
  const pending=active.reduce((n,r)=>n+r.pending.length,0);
  const exits=active.reduce((n,r)=>n+r.closed,0);
  const failed=active.filter(r=>r.status.includes('fail')).length;
  return <div className="scoreboard">
    {error || !b || !core?<p className="rd-empty" role="status">{error || 'Verifying paper records…'}</p> : <>
      <div className="sb-top">
        <div><div className="sb-kicker">Technical strategies · Review {b.latest}</div>
          <h2>{b.unavailable.length ? 'Partial results · verification pending' : !exits?'No closed technical trades yet':'Paper performance after costs'}</h2>
          <p>Prices through {b.through}. {exits?'Compare matched periods and risk before judging performance.':'Pending orders have no return. The sample cannot establish an edge.'}</p>
        </div>
        <div className="sb-stats">
          <div><strong>{core.recorded}/{core.scheduled}</strong><span>010 reviews</span></div>
          <div><strong>{pending}</strong><span>Pending</span></div>
          <div><strong>{exits}</strong><span>Closed</span></div>
        </div>
      </div>
      <div className="sb-facts">
        <span>Paper only</span>
        {core.missed.length>0 && <span>Missed 010 · {core.missed.map(date).join(', ')}</span>}
        {failed>0 && <span>{failed} failed assessments</span>}
        {b.unavailable.length>0 && <span>Unverified · {b.unavailable.join(', ')}</span>}
        {b.market?.spy_veto && <span>SPY {cash(b.market.spy)} below 200-day average {cash(b.market.sma200)}</span>}
        <Link to="/track-record#technical">Review log ↗</Link>
      </div>
      <StrategyTable board={b}/>
      <div className="sb-grid"><Matchup board={b}/><CoverageCard board={b}/></div>
    </>}
    <div className="sb-grid"><ArenaSummary/><FundamentalSummary/></div>
    <details className="sb-evidence"><summary>How to judge a strategy</summary>
      <p>Look for repeated results across different markets, sufficient independent trades and positive returns after costs relative to controls with similar exposure. Check the losses along the way, missed assessments and the effect of holding cash. A large spread on a few dates can be noise.</p>
      <p>Closed counts sum portfolio trades and can include the same underlying position across strategies. The SPY book starts with a limit on exposure. A paired comparison starts at the later opening balance and uses the same dated closes. No threshold here authorizes real orders.</p>
    </details>
  </div>;
}
