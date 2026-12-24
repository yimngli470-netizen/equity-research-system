import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api, type Decision } from '../../api/client';
import { pilotTickers, scenarios, type PilotReview, type Scenario } from '../../api/independent';
import ErrorBoundary from '../primitives/ErrorBoundary';
import { money, billions, pct, title } from './independentFormat';
import { CashForecast, Sensitivities } from './IndependentForecast';
import LatestValuations from './LatestValuations';
import ValuationGaps from './ValuationGaps';
import './IndependentValuation.css';

const focus: Record<string, string> = {
  NOW: 'Subscription growth, equity pay and the cash cost of acquisitions.',
  AMZN: 'How quickly AWS capacity starts earning cash after construction.',
  MU: 'Memory pricing through the cycle and the cost of new fabrication capacity.',
  TSLA: 'Core auto and energy cash flows plus a paid autonomous fleet. No merger or robotics value.',
  FLEX: 'Combined value per entitled share if the Axiom separation closes on the announced terms.',
};

function Review({ data, decision, retry }: { data: PilotReview; decision: Decision | null; retry: () => void }) {
  const [scenario, setScenario] = useState<Scenario>('base');
  const { cases, ticker, archive } = data;
  const path = cases[scenario];
  const close = archive?.close;
  const scale = Math.max(...scenarios.map(s => cases[s].today), close ?? 0, 1);
  return <article className="iv" aria-label={ticker + ' independent valuation'}>
    <div className="iv-row iv-toolbar">
      <span>Research only · {data.as_of} · USD per share</span>
      <nav aria-label="Pilot companies">{pilotTickers.map(t =>
        <Link key={t} to={'/stock/' + t + '?tab=independent'} aria-current={ticker === t ? 'page' : undefined}>{t}</Link>
      )}</nav>
    </div>
    <section className="iv-summary">
      <div className="iv-headline" aria-live="polite">
        <h2>{title(scenario)} case · Intrinsic value</h2>
        <strong>{money(path.today)}</strong>
        {close != null && <span>{pct(Math.abs(path.today / close - 1))}
          {path.today >= close ? ' above' : ' below'} the {money(close)} close on {data.as_of}</span>}
        <p>{focus[ticker]}</p>
      </div>
      <div className="iv-paths" role="group" aria-label="Choose an operating scenario">
        {scenarios.map(s => <button key={s} type="button" aria-pressed={scenario === s} onClick={() => setScenario(s)}>
          <span>{title(s)}{cases[s].legs.some(l => l.gap > 0) && <sup title="Requires funding">*</sup>}</span>
          <span className="iv-track" aria-hidden="true">
            <span style={{ width: (100 * cases[s].today / scale) + '%' }} />
            {close != null && <i style={{ left: (100 * close / scale) + '%' }} />}
          </span>
          <b>{money(cases[s].today)}</b>
        </button>)}
        <small>Select a case · Unweighted{close != null && <span><i /> {data.as_of} close</span>}
          {scenarios.some(s => cases[s].legs.some(l => l.gap > 0)) && <span>* Requires funding</span>}</small>
      </div>
    </section>
    {path.legs.filter(l => l.gap > 0).map(l => <p className="iv-warning" key={l.name}>
      <b>Conditional value.</b> {l.name} needs up to {billions(l.gap)} beyond modeled financing.
      The first shortfall occurs in the period ending {l.first_gap}.</p>)}
    {path.package && <p className="iv-warning">
      Continuing Flex {money(path.package.ex_parent)} already includes {money(path.package.retained_value)} of retained Axiom.
      Add only the {money(path.package.distributed)} distributed stake. Compare the package with an entitled holding.
    </p>}
    <section className="iv-block">
      <div className="iv-row"><h2>Latest published models</h2><small>Selected DCF case · {title(scenario)}</small></div>
      <ErrorBoundary label="Latest model comparison">
        <LatestValuations ticker={ticker} decision={decision} pilot={path} scenario={scenario} asOf={data.as_of} />
      </ErrorBoundary>
    </section>
    <ErrorBoundary label="Archived analyst comparison">
      <ValuationGaps data={data} retry={retry} />
    </ErrorBoundary>
    <CashForecast path={path} scenario={scenario} />
    <Sensitivities data={data} />
    <section className="iv-block">
      <h2>Evidence and limitations</h2>
      <p className="iv-sub">The pilot uses a fixed set of assumptions dated {data.as_of}. Running the pipeline does
        not refresh this study. Share prices and analyst forecasts are excluded from the valuation inputs. Researchers had seen earlier
        reports. Changing a scenario here has no effect on ratings or portfolio decisions.</p>
      <details className="iv-fold">
        <summary>Model notes and accounting choices</summary>
        <div className="iv-inset">{data.notes.map(n => <p key={n}>{n}</p>)}</div>
      </details>
      <div className="iv-sources">{data.sources.map(s =>
        <a key={s.label} href={s.url} target="_blank" rel="noreferrer">{s.label} ↗</a>)}</div>
      <small>Model version · {data.version}</small>
    </section>
  </article>;
}

export default function IndependentValuation({ ticker, decision }: { ticker: string; decision: Decision | null }) {
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<{ ticker: string; attempt: number; data: PilotReview | null }>();
  useEffect(() => {
    const controller = new AbortController();
    api.stocks.independent(ticker, controller.signal).then(data => {
      if (data.ticker !== ticker || !data.cases?.base) throw Error();
      if (!controller.signal.aborted) setState({ ticker, attempt, data });
    }).catch(() => {
      if (!controller.signal.aborted) setState({ ticker, attempt, data: null });
    });
    return () => controller.abort();
  }, [ticker, attempt]);
  const retry = () => setAttempt(n => n + 1);
  if (state?.ticker !== ticker || state.attempt !== attempt) return <p role="status">Loading {ticker} valuation…</p>;
  if (!state.data) return <p role="alert">Independent valuation unavailable for {ticker}.
    {' '}<button type="button" className="iv-retry" onClick={retry}>Retry</button></p>;
  return <Review data={state.data} decision={decision} retry={retry} />;
}
