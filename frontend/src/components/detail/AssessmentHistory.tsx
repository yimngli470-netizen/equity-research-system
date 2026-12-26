import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { api } from '../../api/client';
import type { AssessmentAuthor, AssessmentRunDetail, AssessmentRunSummary } from '../../api/client';
import Markdown from '../primitives/Markdown';
import ValuationNotice from './ValuationNotice';
import MarketOutlook from './MarketOutlook';
import './AssessmentHistory.css';

type Report = AssessmentRunDetail['reports'][number];
const names: Record<AssessmentAuthor, string> = {
  opus: 'Claude Opus', astra: 'GPT Astra', house: 'House valuation',
  opus_panel: 'Opus Bull / Bear / Judge', opus_12m: 'Original Opus outlook',
};
const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
const calendarDay = (day: string) => new Date(day).toLocaleDateString('en-US', {
  timeZone: 'UTC', month: 'short', day: 'numeric', year: 'numeric',
});
const when = (instant: string) => new Date(instant).toLocaleString('en-US', {
  dateStyle: 'medium', timeStyle: 'short',
});
const dateOf = (r: AssessmentRunSummary) => r.origin === 'archived_vintage' ? calendarDay(r.as_of)
  : new Date(r.event_at).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
const nameOf = (report: Report) => {
  const version = report.model?.match(/^gpt-([\d.]+)-astra$/)?.[1];
  return report.author === 'astra' && version ? 'GPT-' + version + ' Astra' : names[report.author];
};

function Chevron() {
  return <svg aria-hidden="true" width="16" height="16" viewBox="0 0 20 20" fill="none">
    <path d="m5 8 5 5 5-5" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" />
  </svg>;
}

function Mark({ author }: { author: AssessmentAuthor }) {
  return <svg aria-hidden="true" className={'assessment-mark ' + author} width="22" height="22" viewBox="0 0 24 24"
    fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
    {author === 'house' ? <path d="m2 8 10-5 10 5H2Zm3 3v7m5-7v7m4-7v7m5-7v7M2 21h20"/> :
      author === 'astra' ? <path fill="currentColor" strokeWidth="0" d="M10 2C11.6 9.6 13 11 20 12.5 13 14 11.6 15.4 10 23 8.4 15.4 7 14 0 12.5 7 11 8.4 9.6 10 2ZM19 0C19.7 3.3 20.7 4.3 24 5 20.7 5.7 19.7 6.7 19 10 18.3 6.7 17.3 5.7 14 5 17.3 4.3 18.3 3.3 19 0Z"/> :
      Array.from({ length: 12 }, (_, i) => <path key={i} d="M12 2.1V9" strokeWidth="2.3" transform={'rotate(' + (i * 30 + 10) + ' 12 12)'}/>)}
  </svg>;
}

function Rating({ value }: { value?: string | null }) {
  if (!value) return null;
  const label = value.replaceAll('_', ' ').toLowerCase();
  const tone = label.endsWith('buy') ? 'positive' : label.endsWith('sell') || label === 'reduce' ? 'negative'
    : label === 'hold' ? 'neutral' : 'review';
  return <span className={'assessment-rating ' + tone}>{label[0].toUpperCase() + label.slice(1)}</span>;
}

// One card per published opinion. A missing price is different from a zero price.
function Summary({ report, expanded, onToggle }: { report: Report; expanded: boolean; onToggle: () => void }) {
  const body = report.body;
  const target = body.targets?.at(-1);
  const forecast = report.conditional_forecast;
  const near = body.outlook_12m;
  const annual = report.author === 'opus_12m' || (report.author === 'house' && (body.targets?.length ?? 0) < 2);
  const rating = report.house_view?.label ?? report.verdict;
  return <button type="button" className="assessment-summary" aria-expanded={expanded}
    aria-controls={expanded ? 'assessment-reader' : undefined} onClick={onToggle}>
    <span className="assessment-author"><Mark author={report.author}/><strong>{nameOf(report)}</strong></span>
    <span className="assessment-call">
      <span className="assessment-horizon">{forecast ? '1–3 year rating' : report.author === 'house' && report.house_view?.review ? 'As issued' : annual ? '12-month valuation' : '3-year outlook'}</span>
      <Rating value={rating}/>
    </span>
    <span className="assessment-value">
      {target ? <><strong>{usd.format(target.usd)}</strong>
        <span>by <time dateTime={target.date}>{calendarDay(target.date)}</time></span></>
        : <span className="assessment-unpriced">{forecast ? 'Target withheld' : report.valuation_notice?.title ?? 'No published target'}</span>}
    </span>
    {forecast && <span className="assessment-near">
      <span>12m conditional {forecast.kind === 'market' ? 'price' : 'valuation'} · {forecast.confidence} confidence</span>
      <strong>{usd.format(forecast.usd)}</strong>
    </span>}
    {near && <span className="assessment-near"><span>12 months</span><Rating value={near.stance}/>
      <strong>{near.target_usd == null ? 'Unpriced' : usd.format(near.target_usd)}</strong></span>}
    <span className="assessment-read">{expanded ? 'Close report' : 'Read report'} <Chevron/></span>
  </button>;
}

function Reader({ report, onClose }: { report: Report; onClose: () => void }) {
  const b = report.body;
  const cases = b.parameters ?? b.valuation?.parameters;
  const opinion = b.original_verdict;
  const math = b.scenario_calculation;
  const view = report.house_view;
  const forecast = report.conditional_forecast;
  const reader = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = reader.current;
    if (el && el.getBoundingClientRect().top > window.innerHeight - 210) el.scrollIntoView({ block: 'start' });
  }, []);
  return <div ref={reader} id="assessment-reader" role="region" aria-label={nameOf(report) + ' report'}>
    <div className="assessment-byline">
      <strong>{nameOf(report)}</strong><time dateTime={report.event_at}>{when(report.event_at)}</time>
      <button type="button" onClick={onClose} aria-label="Close report">×</button>
    </div>
    <article className="assessment-prose">
      {view && <p className="assessment-note">Ownership · {view.ownership ?? 'Unrated'}{view.review && ' (provisional)'} &nbsp; · &nbsp; Entry · {view.entry}</p>}
      {forecast && <div className="assessment-note">
        <strong>Conditional base case for {calendarDay(forecast.date)} · {usd.format(forecast.usd)}</strong>
        <p>{forecast.method} · {usd.format(forecast.low)}–{usd.format(forecast.high)} · {forecast.confidence} confidence</p>
        <p>{forecast.condition}</p>
        {forecast.reason && <p>{forecast.reason}</p>}
        <small>Only approved targets count toward target accuracy.</small>
      </div>}
      {report.author === 'house' && b.market_outlook && <details className="assessment-note">
        <summary>Price scenarios at publication</summary>
        <MarketOutlook data={b.market_outlook} recorded/>
      </details>}
      {b.outlook_12m && <p className="assessment-note"><strong>Outlook to {calendarDay(b.outlook_12m.date)}</strong> · {b.outlook_12m.driver}</p>}
      {math?.status === 'calculated' && <details className="assessment-note">
        <summary>3-year weighted {math.basis === 'weighted' ? 'target' : 'cross-check'} · {usd.format(math.weighted_usd)}</summary>
        {math.cases.map(c => <div key={c.name}>{c.name} · {c.probability_pct}% × {usd.format(c.price_usd)}</div>)}
        {math.basis === 'discretionary' ? <p>The analyst chose a separate point estimate.</p> :
          math.reported_usd != null && Math.abs(math.reported_usd - math.weighted_usd) > .01 &&
          <p>The submitted price was {usd.format(math.reported_usd)}. The published target uses the calculated mean.</p>}
      </details>}
      {math?.status === 'invalid' && <p className="assessment-note">Weighted estimate unavailable. {math.reason}</p>}
      {b.report_markdown && <Markdown source={b.report_markdown}/>}
      {opinion?.thesis && <p>{opinion.thesis}</p>}
      {opinion?.valuation && <p>{opinion.valuation}</p>}
      {opinion?.revisit && <p><strong>What would change the view</strong><br/>{opinion.revisit}</p>}
      {b.targets && (b.targets.length > 1 || !b.report_markdown) && <dl className="assessment-dates">
        {b.targets.map(t => <div key={t.date}><dt>{calendarDay(t.date)}</dt><dd>{usd.format(t.usd)}</dd></div>)}
      </dl>}
      {cases && Object.entries(cases).map(([name, c]) => c.premise && <details key={name}>
        <summary>{name[0].toUpperCase() + name.slice(1)} case</summary><p>{c.premise}</p>
        {c.milestone && <p><strong>Milestone</strong><br/>{c.milestone}</p>}
        {c.falsifier && <p><strong>What would disprove it</strong><br/>{c.falsifier}</p>}
      </details>)}
      {b.combined_release_markdown && <Markdown source={b.combined_release_markdown}/>}
    </article>
  </div>;
}

function Comparison({ run }: { run: AssessmentRunDetail }) {
  const [active, select] = useState('');
  const grid = useRef<HTMLDivElement>(null);
  const reports = run.reports.filter(r => r.status === 'published')
    .sort((a, b) => Object.keys(names).indexOf(a.author) - Object.keys(names).indexOf(b.author));
  const selected = reports.find(r => r.id === active);
  return <>
    {run.house_only && <p className="assessment-message">House-only review · Run the full pipeline for independent assessments.</p>}
    {run.origin === 'archived_vintage' && <p className="assessment-message">Archived filings-only comparison</p>}
    <div className="assessment-grid" ref={grid}>
      {reports.map(r => <Summary key={r.id} report={r} expanded={active === r.id}
        onToggle={() => select(active === r.id ? '' : r.id)}/>)}
    </div>
    {selected?.valuation_notice && <ValuationNotice value={selected.valuation_notice} inHistory/>}
    {run.differences?.map(d => <div key={d} className="assessment-difference">
      <svg aria-hidden="true" width="17" height="17" viewBox="0 0 20 20" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" fill="none">
        <path d="M2 10h3c4 0 5-6 9-6h4m-3-3 3 3-3 3M5 10c4 0 5 6 9 6h4m-3-3 3 3-3 3"/>
      </svg>
      <span><strong>{d.includes(' · ') ? d.split(' · ')[0] : 'Valuation methods differ'}</strong>
        {d.includes(' · ') ? d.slice(d.indexOf(' · ') + 3) : d}</span>
      <Link to="/track-record#disagreements">All disagreements →</Link>
    </div>)}
    {selected && <Reader key={selected.id} report={selected} onClose={() => {
      grid.current?.querySelector<HTMLButtonElement>('[aria-expanded=true]')?.focus();
      select('');
    }}/>}
  </>;
}

// The audit API retains every attempt. The date picker only offers runs with published research.
async function listDates(ticker: string) {
  const rows: AssessmentRunSummary[] = [];
  for (let offset = 0; ; offset += 100) {
    const page = await api.assessmentHistory.list(ticker, offset, 100);
    rows.push(...page);
    if (page.length < 100) break;
  }
  return rows;
}

export default function AssessmentHistory({ ticker }: { ticker: string }) {
  const { pathname, search, hash } = useLocation();
  const navigate = useNavigate();
  const requested = new URLSearchParams(search).get('assessment');
  const [runs, setRuns] = useState<AssessmentRunSummary[]>();
  const [detail, setDetail] = useState<AssessmentRunDetail>();
  const [error, setError] = useState(false);
  const [reload, refresh] = useState(0);
  const [open, expand] = useState(!!requested || hash === '#assessment-history');
  const section = useRef<HTMLElement>(null);
  const dates = runs?.filter(r => r.reports.some(a => a.status === 'published')) ?? [];
  const current = requested ? dates.find(r => r.id === requested) : dates[0];
  const id = current?.id;
  const published = current?.reports.filter(r => r.status === 'published').map(r => r.id).join(',');
  const run = detail?.id === id ? detail : undefined;

  useEffect(() => {
    let disposed = false;
    let timer: number | undefined;
    const fetchDates = async () => {
      try {
        const rows = await listDates(ticker);
        if (disposed) return;
        setRuns(rows);
        const latest = rows[0];
        if (!latest || latest.origin === 'archived_vintage') return;
        const authors = latest.house_only ? ['house'] : ['opus', 'astra', 'house'];
        const pending = authors.some(a => !latest.reports.some(r => r.author === a));
        if (pending && Date.now() - Date.parse(latest.event_at) < 6 * 3600_000)
          timer = window.setTimeout(fetchDates, 12000);
      } catch { if (!disposed) setError(true); }
    };
    void fetchDates();
    return () => { disposed = true; clearTimeout(timer); };
  }, [ticker, reload]);

  useEffect(() => {
    if (!id) return;
    let disposed = false;
    api.assessmentHistory.run(ticker, id).then(row => {
      if (!disposed) setDetail(row);
    }).catch(() => { if (!disposed) setError(true); });
    return () => { disposed = true; };
  }, [ticker, id, published, reload]);

  const pick = useCallback((value: string) => {
    const params = new URLSearchParams(search);
    if (value) params.set('assessment', value);
    else params.delete('assessment');
    navigate({ pathname, hash, search: params.toString() }, { replace: true });
  }, [navigate, pathname, hash, search]);
  useEffect(() => {
    function onStart(event: Event) {
      if ((event as CustomEvent<string>).detail !== ticker) return;
      if (requested) pick('');
      setError(false);
      refresh(n => n + 1);
    }
    window.addEventListener('assessment-started', onStart);
    return () => window.removeEventListener('assessment-started', onStart);
  }, [ticker, requested, pick]);

  const displayed = run?.id;
  useEffect(() => {
    if (hash === '#assessment-history' && displayed) {
      expand(true);
      section.current?.scrollIntoView({ block: 'start' });
    }
  }, [hash, displayed]);

  const sameDay = current && dates.filter(r => dateOf(r) === dateOf(current)).length > 1;
  return <section ref={section} id="assessment-history" className="assessment-history" aria-label="Independent AI assessments">
    <div className="assessment-heading">
      <h2><button type="button" aria-expanded={open} onClick={() => expand(!open)}>Independent AI assessments <Chevron/></button></h2>
      {dates.length === 1 && current ? <time className="assessment-date" dateTime={current.event_at}>{dateOf(current)}</time>
        : dates.length > 0 && <label className="assessment-picker">
        <svg aria-hidden="true" width="16" height="16" viewBox="0 0 20 20" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" fill="none">
          <rect x="2" y="4" width="16" height="14" rx="3"/><path d="M6 2v4m8-4v4M2 9h16"/>
        </svg>
        <span>History</span>{current ? (sameDay ? when(current.event_at) : dateOf(current)) : 'Select date'}
        <Chevron/>
        <select aria-label="Assessment history by date" value={id ?? ''} onChange={e => {pick(e.target.value);expand(true);setError(false);}}>
          {!id && <option disabled value="">Select date</option>}
          {dates.map((r, i) => <option key={r.id} value={r.id}>{i === 0 ? 'Latest · ' : ''}{r.origin === 'archived_vintage' ? dateOf(r) + ' · Filings' : when(r.event_at) + (r.house_only ? ' · House' : '')}</option>)}
        </select>
      </label>}
    </div>
    {open && (error ? <p className="assessment-message" role="alert">Couldn’t load the reports. <button type="button" onClick={() => {setError(false);refresh(n => n+1);}}>Try again</button></p>
      : !runs ? <p className="assessment-message">Loading assessments…</p>
      : !dates.length ? <p className="assessment-message">No published assessments yet for {ticker}.</p>
      : !current ? <p className="assessment-message">This assessment is unavailable. <button type="button" onClick={() => pick('')}>Show latest</button></p>
      : !run ? <p className="assessment-message">Loading reports…</p>
      : <Comparison key={run.id} run={run}/>)}
  </section>;
}
