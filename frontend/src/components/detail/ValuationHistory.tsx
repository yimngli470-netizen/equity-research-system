import { useEffect, useRef, useState } from 'react';
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import './ValuationHistory.css';

type Amount = number | null;
type Point = {
  date: string; filed: string; period: string; price: number; url?: string;
  dates: (string | null)[]; outcomes: Amount[];
  models: Record<string, Amount[]>;
};
type Lens = {
  name: string; sales: number[]; operating: number[]; aws: number; other: number; residual: number;
  awsGrowth: number; otherGrowth: number; cost: number; contrib: number[]; net: number; shares: number;
  fcf: number; parts: number; forward: number; ebitda: number; growth: number;
  daSensitivity: number; mixSensitivity: number;
  hurdles: { rate: number; margin: number; faster: number; terminal: number; finalSales: number }[];
};
type Amazon = {
  cases: Lens[]; forecast: string; filing: string; period: string; spot: number; date: string;
  scale: number; forward: number; debt: number; daRatio: number; currentSales: number;
  currentCash: number; currentOperating: number; currentAWS: number; currentOther: number;
};
type Report = {
  ticker: string; window: number; labels: Record<string, string>; latest: string; points: Point[];
  fallback: { date: string; price: number }[]; reason?: string; financial: boolean;
  missingSales: number; missingShares: number; amazon?: Amazon; amazonThrough?: string; lastStatement?: string;
};
const pct = (n: Amount, signed = false) => n === null ? '—' :
  (signed && n > 0 ? '+' : '') + (100*n).toFixed(1) + '%';
const usd = (n?: Amount) => n == null ? '—' : '$' + n.toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2});
const bn = (n: number) => (n < 0 ? '−' : '') + '$' + (Math.abs(n)/1000).toFixed(1) + 'B';
const finite = (n: number | undefined | null): n is number => typeof n === 'number' && Number.isFinite(n);

function median(values: number[]) {
  if (!values.length) return null;
  const x = [...values].sort((a,b) => a-b);
  return (x[Math.floor((x.length-1)/2)] + x[Math.floor(x.length/2)]) / 2;
}
function errorStats(errors: number[]) {
  return { med: median(errors), mean: errors.length ? errors.reduce((a,b) => a+b,0) / errors.length : null, n: errors.length };
}

function AmazonCases({info}: {info: Amazon}) {
  const [name, setName] = useState('base');
  const [compression, setCompression] = useState(20);
  const r = info.cases.find(c => c.name === name)!;
  return <details className="vh-more vh-amzn">
    <summary>Amazon in depth · business mix, earnings and cash returns</summary>
    <div className="vh-pair">
      <p><strong>{usd(info.spot)}</strong> on {info.date} · House inputs from {info.forecast} · <a href={info.filing} target="_blank" rel="noreferrer">Filing through {info.period}</a></p>
      <div className="vh-toggle" role="group" aria-label="Amazon scenario">
        {info.cases.map(c => <button key={c.name} aria-pressed={r === c} onClick={() => setName(c.name)}>{c.name}</button>)}
      </div>
    </div>
    <p>Trailing sales of {bn(info.currentSales)} generated {bn(info.currentOperating)} in operating income and {bn(info.currentCash)} in free cash flow. The scenario uses the saved business forecast plus the assumptions below. These are conditional prices, separate from the House decision.</p>
    <div className="vh-cases">
      <div>
        <h4>Segment sales · year 1</h4><strong>{usd(r.parts)}</strong> <span>{pct(r.parts/info.spot-1,true)}</span>
        <p>Of {bn(r.sales[0])} projected sales, AWS grows {pct(r.awsGrowth)} and ads plus other grow {pct(r.otherGrowth)}. Remaining sales balance the total.</p>
        <table><thead><tr><th>Business</th><th>Sales</th><th>EV / sales</th><th>Per share</th></tr></thead>
          <tbody>{['AWS','Ads + other','Remaining'].map((label,i) => <tr key={label}>
            <td>{label}</td><td>{bn([r.aws,r.other,r.residual][i])}</td><td>{([8,4,1.8][i]*info.scale).toFixed(2)}×</td><td>{usd(r.contrib[i])}</td>
          </tr>)}<tr><td colSpan={3}>Less forecast net debt</td><td>{usd(r.net/r.shares)}</td></tr></tbody>
        </table>
        <p>Reallocating $10B of remaining sales to AWS adds {usd(r.mixSensitivity)} per share at unchanged total sales.</p>
      </div>
      <div>
        <h4>Forward EBITDA proxy · year 1</h4><strong>{usd(r.forward)}</strong> <span>{pct(r.forward/info.spot-1,true)}</span>
        <p>At year one the following four quarters have sales of {bn(r.sales[1])}. Operating income of {bn(r.operating[1])} plus D&amp;A at {pct(info.daRatio)} of sales produces {bn(r.ebitda)} of EBITDA.</p>
        <p>{info.forward.toFixed(2)}× EBITDA less {bn(r.net)} net debt, divided by {(r.shares/1000).toFixed(2)}B shares. Each additional point of D&amp;A as a share of sales raises this estimate by {usd(r.daSensitivity)}, holding operating income fixed.</p>
        <p>Both methods use {bn(info.debt)} of starting net debt less {bn(r.fcf)} first-year free cash flow plus {bn(r.cost)} in net financing and repurchase costs. Private stakes and lease liabilities are outside this bridge.</p>
      </div>
    </div>
    <div className="vh-pair">
      <h4>How much could multiples fall?</h4>
      <label>Multiple decline
        <select value={compression} onChange={e => setCompression(Number(e.target.value))}>
          {[10,20,30,40].map(c => <option key={c} value={c}>{c}%</option>)}
        </select>
      </label>
    </div>
    <table>
      <thead><tr><th>Year-one price</th><th>At prior multiples</th><th>After decline</th><th>Break-even change</th></tr></thead>
      <tbody>{[r.parts, r.forward].map((v,i) => {
        const debt = r.net/r.shares;
        return <tr key={i}><td>{i ? 'Forward EBITDA' : 'Segment sales'}</td><td>{usd(v)}</td>
          <td>{usd((v+debt)*(1-compression/100)-debt)}</td><td>{pct((info.spot+debt)/(v+debt)-1,true)}</td></tr>;
      })}</tbody>
    </table>
    <p>Break-even is the multiple change that would leave the price at {usd(info.spot)}. The stress changes only what investors pay per dollar of business activity. Margins, growth, debt and shares stay fixed.</p>
    <h4>Reverse DCF · what has to be true at {usd(info.spot)}?</h4>
    <p>Required annual cash available to shareholders as a share of sales, after investment, financing and offsetting future dilution. The two columns show how long Amazon takes to reach that margin.</p>
    <table><thead><tr><th>Annual return</th><th>By year 5</th><th>By year 7</th><th>Terminal share¹</th></tr></thead>
      <tbody>{r.hurdles.map(h => <tr key={h.rate}><td>{pct(h.rate)}</td><td>{pct(h.faster)}</td><td><b>{pct(h.margin)}</b></td><td>{pct(h.terminal)}</td></tr>)}</tbody>
    </table>
    <p>First three years retain all cash. Sales of {bn(r.sales[2])} in year three grow {pct(r.growth)} annually for two years, then fade to 3% by year ten ({bn(r.hurdles[0].finalSales)}). Distributable margin rises linearly from zero in year three to the stated level and stays there. Equity cash flows use year-three shares and the selected required return. No separate cash windfall is assumed.</p>
    <small>¹ Share of present value after year ten on the year-seven path. Mix, growth after year three and conversion timing are research assumptions. The selected window calibrates both multiples using filing dates through {info.period}. The historical chart uses mechanical projections to avoid hindsight.</small>
  </details>;
}

type ChartRow = { date: string; actual?: Amount; a?: Amount; b?: Amount; due?: string | null; price: number };
function Plot({rows, names, forward}: {rows: ChartRow[]; names: string[]; forward: boolean}) {
  return <div className="vh-chart" role="group" aria-label="Historical price comparison">
    <ResponsiveContainer width="100%" height="100%" minWidth={0} minHeight={0}>
      <LineChart data={rows} margin={{top: 12, right: 34, bottom: 4, left: 0}}>
        <CartesianGrid vertical={false} stroke="var(--color-rule)" strokeDasharray="3 4" />
        <XAxis dataKey="date" minTickGap={28} interval="preserveStartEnd" tickLine={false} axisLine={false}
          tickFormatter={(s: string) => s.slice(0,7)} stroke="var(--color-ink-2)" fontSize={11} />
        <YAxis tickLine={false} axisLine={false} width={57} tickFormatter={(n: number) => '$'+n.toLocaleString('en-US',{maximumFractionDigits: 2})}
          stroke="var(--color-ink-2)" fontSize={11}/>
        <Tooltip cursor={{stroke:'var(--color-ink-3)'}} content={({ active, payload }) => {
          const p = payload?.[0]?.payload as ChartRow | undefined;
          if (!active || !p) return null;
          return <div className="vh-tip">
            <b>{p.date} · {usd(p.price)}</b>
            {forward && <div>{p.due ? 'Close on '+p.due : 'No 12-month close'} <b>{usd(p.actual)}</b></div>}
            {names.map((n,i) => <div key={n}>{n} <b>{usd(i ? p.b : p.a)}</b></div>)}
          </div>;
        }}/>
        {names.length > 0 && <Line dataKey="a" name={names[0]} stroke="var(--vh-a)" strokeWidth={2} dot={rows.length < 7} isAnimationActive={false}/>}
        {names.length > 1 && <Line dataKey="b" name={names[1]} stroke="var(--vh-b)" strokeDasharray="6 3" strokeWidth={2} dot={rows.length < 7} isAnimationActive={false}/>}
        <Line dataKey="actual" name="Observed close" stroke="var(--color-ink)" strokeWidth={2.6} dot={{r:2}} isAnimationActive={false}/>
      </LineChart>
    </ResponsiveContainer>
  </div>;
}

function Returns({points, model, label}: {points: Point[]; model: string; label: string}) {
  const rows = points.filter(p => finite(p.models[model]?.[0]));
  if (!rows.length || model === 'flat') return null;
  return <details className="vh-more"><summary>Did a discount precede a rebound? · {label}</summary>
    <p>Compare price changes after each filing. A deep discount means the closing price was at least 20% below that day’s model value. Each cell gives the median and the number of completed periods. These observations overlap.</p>
    <table><thead><tr><th>At the start</th><th>12 mo</th><th>24 mo</th><th>36 mo</th></tr></thead>
      <tbody>{[true,false].map(deep => {
        const selected = rows.filter(p => (p.price <= .8 * p.models[model][0]!) === deep);
        return <tr key={String(deep)}><td>{deep?'≥20% below':'Other dates'}</td>
          {[0,1,2].map(i => {
            const v = selected.map(p => p.outcomes[i] == null ? null : p.outcomes[i]!/p.price-1).filter(finite);
            return <td key={i}>{pct(median(v),true)} <small>({v.length})</small></td>;
          })}</tr>;
      })}</tbody>
    </table>
    <p>Later returns answer a separate question. They never change the score for a missed 12-month estimate.</p>
  </details>;
}


function Comparison({data}: {data: Report}) {
  const keys = Object.keys(data.labels);
  const [first,setFirst] = useState(keys[0]);
  const [second,setSecond] = useState(keys[1]);
  const [year,setYear] = useState('all');
  const [forward,setForward] = useState(false);
  const a = keys.includes(first) ? first : keys[0];
  const b = keys.includes(second) && second !== a ? second : keys.find(k => k !== a)!;
  const years = [...new Set(data.points.map(p => p.date.slice(0,4)))];
  const chosen = years.includes(year) ? year : 'all';
  const points = data.points.filter(p => chosen === 'all' || p.date.startsWith(chosen));
  const index = forward ? 1 : 0;
  const pair = [a,b];
  const rows = points.map(p => ({date:p.date, actual:forward ? p.outcomes[0] : p.price,
    price:p.price, due:p.dates[0], a:p.models[a]?.[index] ?? null, b:p.models[b]?.[index] ?? null}));
  const labels = pair.map(k => data.labels[k]);
  const scores = [...new Set([...pair,'flat'])].map(key => {
    const errors = points.flatMap((p,i) => {
      const v = p.models[key]?.[index], actual = rows[i].actual;
      return finite(v) && actual && finite(rows[i].a) && finite(rows[i].b) ? [Math.abs(v/actual-1)] : [];
    });
    const wins = points.filter((p,i) => {
      const v = p.models[key]?.[index], actual = rows[i].actual;
      return finite(v) && actual && finite(rows[i].a) && finite(rows[i].b)
        && Math.abs(v-actual) < Math.abs(p.models.flat[index]!-actual);
    }).length;
    return {key, wins, ...errorStats(errors)};
  });
  const count = scores[0].n;
  return <>
    <div className="vh-pair">
      <div className="vh-toggle" role="group" aria-label="Valuation horizon">
        <button onClick={() => setForward(false)} aria-pressed={!forward}>Same day</button>
        <button onClick={() => setForward(true)} aria-pressed={forward}>12 months ahead</button>
      </div>
      <label>Filing year <select value={chosen} onChange={e => setYear(e.target.value)}>
        <option value="all">All years</option>{years.map(y => <option key={y}>{y}</option>)}
      </select></label>
    </div>
    <div className="vh-picker">
      <span><i/>{forward?'Close 12 months later':'Observed close'}</span>
      {pair.map((k,i) => <label key={i}><i className={i?'vh-b':'vh-a'}/>
        <select value={k} aria-label={i ? 'Comparison model' : 'Primary model'} onChange={e => {
          const next = e.target.value;
          if (i) { if (next === a) setFirst(b); setSecond(next); }
          else { if (next === b) setSecond(a); setFirst(next); }
        }}>
          {keys.map(id => <option key={id} value={id}>{data.labels[id]}</option>)}
        </select>
      </label>)}
    </div>
    {data.lastStatement && data.points.at(-1)!.period < data.lastStatement && <p>Latest usable quarter ends {data.points.at(-1)!.period}. A newer statement lacks matched inputs.</p>}
    <Plot rows={rows} names={labels} forward={forward}/>
    <p className="vh-caption">Dates mark the first available close after filing. {forward ? 'The dark line shows the close a year later. Missing outcomes stay unscored.' : 'Same-day fit measures how closely the model tracked the market.'} Hover or tap a point for prices.</p>
    <div className="vh-metrics">{scores.map(({key,med,mean,wins}) => <div key={key}>
      <span>{data.labels[key]}</span><strong>{pct(med)}</strong> <small>median error</small>
      <small>Mean {pct(mean)}</small>
      {key !== 'flat' && !!count && <small>Beat price only on {wins} of {count} dates</small>}
    </div>)}</div>
    <p>{count ? 'Scored on '+count+' of '+points.length+' dates with both estimates and an observed close. Lower absolute percentage error is better.' : 'No matched outcomes in this view. Try another model or filing year.'} Price only uses {forward?'the starting price.':'the preceding filing close.'}</p>
    {data.amazon && <AmazonCases info={data.amazon}/>}
    {data.ticker==='AMZN' && !data.amazon && <p>Amazon’s separate scenario comparison needs a matching reviewed filing, funding schedule, forecast and recent price.</p>}
    <Returns points={points} model={a} label={labels[0]}/>
    <details className="vh-more"><summary>See every observation and its outcome</summary>
      <div className="vh-scroll"><table>
        <thead><tr><th>First close</th><th>Price</th><th>{labels[0]}</th><th>{labels[1]}</th><th>12 mo</th><th>24 mo</th><th>36 mo</th></tr></thead>
        <tbody>{points.map((p,i) => <tr key={p.date}><td>{p.date}<small>{p.url ? <a href={p.url} target="_blank" rel="noreferrer">Filed {p.filed}</a> : 'Filed '+p.filed}</small></td>
          <td>{usd(p.price)}</td><td>{usd(rows[i].a)}</td><td>{usd(rows[i].b)}</td>
          {p.outcomes.map((v,j) => <td key={j}>{usd(v)}<small>{p.dates[j]}</small></td>)}
        </tr>)}</tbody>
      </table></div>
    </details>
    <details className="vh-more"><summary>How the comparison works</summary>
      <p>Split-adjusted USD closes through {data.latest}. The first four or more post-filing observations train the multiples. Comparisons start in 2017 or later. Each multiple uses at least four positive observations from the selected earlier window. Fixed uses the first seven filing dates, then starts scoring. Each anniversary uses the first available close within six days. Dividends are excluded.</p>
      <p>Enterprise multiples add net debt to market value at calibration and deduct it once when valuing equity. The one-year projection repeats trailing year-over-year sales growth at constant margins, mix, shares and debt. Missing share counts and non-positive denominators can leave gaps. Sales growth beyond 100% is excluded from forward multiples. Book value and financial-sector earnings stay level.</p>
      {!data.financial && <p>DCF assumes a 9% discount rate, 25% tax and $1 reinvestment for every $2 of new sales. Sales growth fades from the trailing rate to 3% in year ten. Operating margin moves to the selected level. One-year enterprise value accrues at 9% less first-year free cash flow. These are fixed sensitivities.</p>}
      {data.amazonThrough && <p>Original Amazon filings through {data.amazonThrough} include current marketable securities. Segment sales apply relative weights of 8 to AWS, 4 to advertising plus other and 1.8 to remaining revenue, scaled to the historical median. EBITDA adds reported depreciation and amortization, including content and lease amounts. The forward proxy repeats sales growth once before applying the multiple and twice for the year-ahead comparison. The first four 2015–16 calibration values come from archived market capitalizations.</p>}
      {!!(data.missingShares || data.missingSales) && <p>Input gaps including the calibration period · {data.missingShares} dates with missing or inconsistent shares and {data.missingSales} with unusable sales. Only supported methods are scored.</p>}
      <p>Local statements may include later revisions or changes in share basis. Filing dates can follow earnings releases. These reconstructions do not enter the live track record. Close fit alone cannot establish fair value or trading skill.</p>
    </details>
  </>;
}

export default function ValuationHistory({ticker}: {ticker: string}) {
  const fold = useRef<HTMLDetailsElement>(null);
  const [opened,setOpened] = useState(false);
  useEffect(() => {
    function visit() {
      if (location.hash === '#valuation-history' && fold.current) {
        fold.current.open = true;
        fold.current.scrollIntoView({block:'start'});
      }
    }
    visit();
    window.addEventListener('hashchange',visit);
    return () => window.removeEventListener('hashchange',visit);
  }, []);
  const [lookback,setLookback] = useState(8);
  const [data,setData] = useState<Report>();
  const [failed,setFailed] = useState(false);
  const [attempt,setAttempt] = useState(0);
  useEffect(() => {
    if (!opened) return;
    const controller = new AbortController();
    fetch('/api/decision/'+encodeURIComponent(ticker)+'/valuation-history?window='+lookback, {signal: controller.signal})
      .then(r => { if (!r.ok) throw Error(); return r.json(); })
      .then(result => { if (!controller.signal.aborted) setData(result); })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [opened,lookback,ticker,attempt]);
  const loaded = !!data;
  useEffect(() => {
    // Upstream research cards and the chart both change the page height on first load.
    if (loaded && location.hash === '#valuation-history' && fold.current?.open) {
      fold.current.scrollIntoView({block:'start'});
    }
  }, [loaded]);
  const ready = data && data.ticker===ticker && data.window===lookback;
  return <details id="valuation-history" ref={fold} className="research-fold vh" onToggle={e => { if (e.currentTarget.open) setOpened(true); }}>
    <summary><span>Valuation history</span><small>Models vs. market price</small></summary>
    {opened && <div className="fold-body">
      <div className="vh-pair vh-head">
        <p>Historical reconstruction · separate from published forecasts</p>
        <label>Calibration <select value={lookback} onChange={e => {setFailed(false); setLookback(Number(e.target.value));}}>
          {[4,8,12].map(n => <option key={n} value={n}>{n} prior filings</option>)}<option value={0}>Fixed first 7</option>
        </select></label>
      </div>
      {failed ? <p role="alert">Unable to load the comparison. <button onClick={() => {setFailed(false);setAttempt(attempt+1);}}>Retry</button></p>
       : !ready && <p role="status">Loading filing dates and closing prices…</p>}
      <div hidden={!ready || failed}>
        {data && (data.reason ? <>
          <p><strong>Price history only.</strong> {data.reason}</p>
          {!!data.fallback.length && <><Plot rows={data.fallback.map(p => ({...p,actual:p.price}))} names={[]} forward={false}/>
            <p>Last available price each month through {data.latest} · USD</p></>}
        </> : <Comparison data={data}/>)}
      </div>
    </div>}
  </details>;
}
