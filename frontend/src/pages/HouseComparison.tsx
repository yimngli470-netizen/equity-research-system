import { useEffect, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import './houseComparison.css';

type Values = Record<string, number>;
type WindowCase = {
  months: number;
  due: string;
  prices: Values;
  flat: number;
  constant_pe?: number;
  full_convergence?: number;
  premium_unchanged?: number;
  forward_eps?: number;
  cash_capacity?: number;
  return_with_capacity?: number;
  quote_pe?: number;
  base_pe?: number;
};
type Result = { gain: number; drawdown: number };
type Mark = {
  months: number;
  due: string;
  state: string;
  price_sample: boolean;
  entry_sample: boolean;
  bridge?: {
    end: string;
    quarters: number;
    expected: number;
    observed: number;
    earnings: number;
    remainder: number;
  };
  close?: number;
  end?: string;
  change?: number;
  errors?: Values;
  inside?: boolean;
  strategies?: Record<string, Result | null>;
};
type Capital = {
  model: string;
  detail: string;
  limit: string;
  period: string;
  observed: string;
  review_by: string;
  sources: string[];
  scenarios?: Record<string, { driver: string; discount: number; today: number; cash: number[] }>;
  funding?: Record<
    string,
    Record<
      string,
      { gap: number; drawn: number; outstanding: number; servicing: number; shortfall_day?: string }
    >
  >;
  dilution?: Record<string, { shares: number; dividend_gap: number; buyback_spend: number }[]>;
  conversion?: { price: number; hedged_shares: number; unhedged_shares: number }[];
  principal?: number;
  maturity?: string;
};
type RecordLine = {
  ticker: string;
  day: string;
  at: string;
  id: string;
  initial: boolean;
  status: string;
  title: string;
  reason: string;
  reference?: number;
  price_day?: string;
  official?: number;
  held: boolean;
  technical: boolean;
  sector?: string;
  forecast_test: boolean;
  decision_test: boolean;
  disputed?: boolean;
  author_day?: string;
  decision?: { prior: string; entry: string; owner: string; reasons: string[]; cagr: number };
  checks?: string[];
  capital?: Capital;
  windows?: WindowCase[];
  legacy_trial?: Values;
  legacy_due?: string;
  legacy_date?: string;
  gap?: {
    method: string;
    primary: number;
    dcf: number;
    multiple?: number;
    explanation: string[];
    test: string;
    flat_pe: number;
    implied_dcf_pe: number;
    forward_eps: number;
  };
  business?: {
    origin: string;
    next_end: string;
    seasonal: Values;
    drivers: { metric: string; low?: number; high?: number; base: number }[];
  };
  observed?: {
    state: string;
    filed?: string;
    errors?: Record<string, { actual: number; miss: number; inside?: boolean }>;
  };
  marks: Mark[];
};
type Summary = {
  months: number;
  eligible: number;
  graded: number;
  decisions: number;
  evaluated: number;
  coverage?: number;
  errors: Values;
  unavailable: number;
  strategies: Record<string, { n: number; gain: number; worst: number; paired: number }>;
};
type Data = {
  day: string;
  attempts: number;
  tickers: number;
  technical: number;
  technical_matched: number;
  forecast_count: number;
  latest: Values;
  rows: RecordLine[];
  summary: Summary[];
  drivers: Record<string, { n: number; forecast: number; seasonal: number; inside: number }>;
};

const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
const dollars = (v?: number) => (v == null ? '—' : usd.format(v));
const percent = (v?: number) => (v == null ? '—' : (v * 100).toFixed(1) + '%');
const big = (v?: number) =>
  v == null ? '—' : Math.abs(v) >= 1e9 ? '$' + (v / 1e9).toFixed(2) + 'B' : '$' + (v / 1e6).toFixed(1) + 'M';
const metric = (k: string, v?: number) =>
  k === 'operating_margin' ? percent(v) : k === 'revenue' ? big(v) : dollars(v);
const labels: Record<string, string> = {
  revenue: 'Revenue',
  operating_margin: 'Operating margin',
  eps: 'EPS',
  candidate: 'Trial',
  original: 'House',
  flat: 'Flat price',
  constant_pe: 'Fixed P/E',
  buy_hold: 'Buy & hold',
  spy: 'SPY',
  sector: 'Sector ETF',
  original_holder: 'House · held',
  candidate_holder: 'Trial · held',
  no_draw: 'No borrowing',
  partial: '50% access',
  full: 'Full access',
  stress: 'Debt stress',
  adjusted_eps: 'Adjusted EPS needs verification',
  withheld: 'House target withheld',
};
const cases = ['bear', 'base', 'bull'];
const short = (r: RecordLine) =>
  r.forecast_test ? (r.decision_test ? 'Price + entry' : 'Price only') : r.status;
const rangeText = (w: Values) => cases.map((k) => dollars(w[k])).join(' / ');

function useComparison(ticker?: string) {
  const [data, setData] = useState<Data>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    const url =
      '/api/track-record/house-comparison' + (ticker ? '?ticker=' + encodeURIComponent(ticker) : '');
    fetch(url, { signal: controller.signal, cache: 'no-store' })
      .then((response) => {
        if (!response.ok) throw Error();
        return response.json();
      })
      .then((next) => {
        if (!controller.signal.aborted) setData(next);
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [ticker]);
  return { data, failed };
}

function CapitalTest({ c, day }: { c: Capital; day: string }) {
  return (
    <div className="hc-sub">
      <h4>{c.model}</h4>
      <p>{c.detail}</p>
      {c.scenarios &&
        Object.entries(c.scenarios).map(([name, s]) => (
          <p key={name}>
            <b>
              {name.toUpperCase()} · {dollars(s.today)} present value
            </b>{' '}
            · {s.driver}. Discount rate {percent(s.discount)}. First year modeled distribution{' '}
            {dollars(s.cash[0])}.
          </p>
        ))}
      {c.funding && (
        <>
          <p>Peak cash shortfall across operating cases</p>
          <div className="hc-grid">
            <b>Facility</b>
            <b>Bear</b>
            <b>Base</b>
            <b>Bull</b>
          </div>
          {Object.keys(c.funding.base).map((s) => (
            <div className="hc-grid" key={s}>
              <span>{labels[s]}</span>
              {cases.map((k) => (
                <b key={k}>{big(c.funding![k][s].gap)}</b>
              ))}
            </div>
          ))}
          <p>
            Principal of {big(c.principal)} falls due {c.maturity}. At the following prices the capped call
            would leave these net share equivalents.
          </p>
          {c.conversion?.map((x) => (
            <div key={x.price}>
              {dollars(x.price)} · {(x.hedged_shares / 1e6).toFixed(2)}M shares after the hedge vs{' '}
              {(x.unhedged_shares / 1e6).toFixed(2)}M before
            </div>
          ))}
        </>
      )}
      {c.dilution &&
        cases.map((k) => {
          const q = c.dilution![k];
          return (
            <p key={k}>
              <b>{k.toUpperCase()}</b> · {big(q.reduce((s, v) => s + v.buyback_spend, 0))} funded repurchases
              over three years · {big(q.reduce((s, v) => s + v.dividend_gap, 0))} cumulative quarterly
              dividend shortfalls · {(q[q.length - 1].shares / 1e9).toFixed(3)}B ending shares.
            </p>
          );
        })}
      <p>{c.limit}</p>
      <small>
        Through {c.period} · {day > c.review_by ? 'Inputs expired' : 'Review by ' + c.review_by} ·{' '}
        {c.sources.map((url, i) => (
          <a href={url} key={url} target="_blank" rel="noreferrer">
            Filing {i + 1}{' '}
          </a>
        ))}
      </small>
    </div>
  );
}

function ResearchDetails({ r, day }: { r: RecordLine; day: string }) {
  const g = r.gap,
    d = r.decision,
    b = r.business,
    actual = r.observed;
  const w = r.windows?.[0];
  const shift = (delta: number) =>
    Math.abs(delta) < 0.005 ? 'no change' : dollars(Math.abs(delta)) + (delta > 0 ? ' higher' : ' lower');
  return (
    <div className="hc-detail">
      <small>
        Recorded {r.day} · {r.initial ? 'Opening review' : 'Pipeline run'}
        {r.author_day ? ' · House run ' + r.author_day : ''}
        {r.reference != null ? ' · ' + dollars(r.reference) + ' close on ' + r.price_day : ''}
      </small>
      {r.checks?.length ? (
        <p>
          <b>{r.checks.map((k) => labels[k] || k).join(' · ')}</b>
        </p>
      ) : null}
      {d && (
        <div className="hc-stance">
          <div>
            <small>Published 12m</small>
            <b>{r.official != null ? d.prior + ' · ' + dollars(r.official) : 'Withheld'}</b>
          </div>
          <div>
            <small>{r.held ? 'Existing position' : 'Ownership test'}</small>
            <b>{d.owner}</b>
          </div>
          <div>
            <small>Trial entry</small>
            <b>{d.entry}</b>
          </div>
        </div>
      )}
      {r.forecast_test && r.official != null && g && w && w.full_convergence != null && (
        <p>
          <b>Why the 12-month prices differ</b> · Using the base DCF alone instead of the weighted house cases
          gives {dollars(w.full_convergence)} ({shift(w.full_convergence - r.official)}). The further change
          from gradual repricing is {shift(w.prices.base - w.full_convergence)}. Both use the same business
          assumptions.
        </p>
      )}
      {d && d.reasons.map((v) => <p key={v}>{v}</p>)}
      {r.windows && (
        <div className="hc-sub">
          <h4>
            {r.capital ? 'Illustrative values' : 'Experimental prices'} ·{' '}
            {r.forecast_test ? 'registered' : 'excluded from matched scores'}
          </h4>
          <div className="hc-grid">
            <b>Horizon</b>
            <b>Bear</b>
            <b>Base</b>
            <b>Bull</b>
          </div>
          {r.windows.map((item) => (
            <div key={item.months} className="hc-grid">
              <span>{item.months} mo</span>
              {cases.map((c) => (
                <b key={c}>{dollars(item.prices[c])}</b>
              ))}
            </div>
          ))}
          {g && w && (
            <>
              <p>
                With base operations unchanged, full convergence to DCF gives {dollars(w.full_convergence)} at
                12 months. Keeping the current price-to-value ratio gives {dollars(w.premium_unchanged)}. The
                trial gradually closes that gap over the modeled cash flows. The timing is unproven.
              </p>
              <p>
                At {dollars(w.forward_eps)} of forward EPS, an unchanged price needs {w.quote_pe?.toFixed(1)}×
                earnings. The trial implies {w.base_pe?.toFixed(1)}×. Keeping today’s P/E gives{' '}
                {dollars(w.constant_pe)}.
              </p>
              <p>
                The three-year base price implies {percent(d?.cagr)} annualized before distributions. Paying
                all modeled residual cash of {dollars(w.cash_capacity)} per share would give{' '}
                {percent(w.return_with_capacity)} total over the first year. Actual payouts may differ.
              </p>
            </>
          )}
        </div>
      )}
      {r.legacy_trial && (
        <p>
          Earlier specialist cases as of {r.legacy_date} through {r.legacy_due} · Bear / base / bull{' '}
          {rangeText(r.legacy_trial)}
        </p>
      )}
      {g && (
        <div className="hc-sub">
          <h4>
            {g.method} · primary reference {dollars(g.primary)}
          </h4>
          <p>
            12-month base DCF {dollars(g.dcf)}
            {g.multiple != null ? ' · Multiple check ' + dollars(g.multiple) : ''}
          </p>
          {g.explanation.map((line) => (
            <p key={line}>{line}</p>
          ))}
        </div>
      )}
      {r.capital ? (
        <CapitalTest c={r.capital} day={day} />
      ) : (
        <p>
          <b>{g ? 'What to verify · ' : ''}</b>
          {r.reason}
        </p>
      )}
      {b && (
        <div className="hc-sub">
          <h4>Next fiscal quarter · around {b.next_end}</h4>
          <p>
            {b.origin === 'Saved projection'
              ? 'A result outside the case range challenges the operating assumptions.'
              : 'Seasonal reference only. The prior-year quarter sets the comparison.'}
          </p>
          {b.drivers.map((x) => {
            const a = actual?.errors?.[x.metric];
            return (
              <p key={x.metric}>
                <b>
                  {labels[x.metric]} {metric(x.metric, x.base)}
                </b>
                {x.low != null ? ' · ' + metric(x.metric, x.low) + ' to ' + metric(x.metric, x.high) : ''}
                {x.low != null && b.seasonal[x.metric] != null
                  ? ' · Prior year ' + metric(x.metric, b.seasonal[x.metric])
                  : ''}
                {a
                  ? ' · Reported ' +
                    metric(x.metric, a.actual) +
                    (a.inside === false ? ' · Outside range' : '')
                  : ''}
              </p>
            );
          })}
          <small>
            {actual?.state} {actual?.filed}
          </small>
        </div>
      )}
      {r.marks.map((m) => (
        <div key={m.months} className="hc-mark">
          <b>
            {m.months} mo · {m.state}
          </b>
          <span>
            {m.end || m.due}
            {m.close != null ? ' · ' + dollars(m.close) + ' (' + percent(m.change) + ')' : ''}
            {!m.price_sample ? ' · Repeat, excluded from price average' : ''}
          </span>
          {m.bridge && (
            <span>
              Through {m.bridge.end}, {m.bridge.quarters} quarter(s) of net income per share totaled{' '}
              {dollars(m.bridge.observed)} vs {dollars(m.bridge.expected)} modeled. At the same multiple, this
              explains {dollars(m.bridge.earnings)} of the {m.months === 3 ? 'price move' : 'trial error'}.
              The remaining {dollars(m.bridge.remainder)} reflects repricing and other factors. This proxy
              uses quarterly share counts.
            </span>
          )}
          {m.errors && (
            <span>
              Absolute error ·{' '}
              {Object.entries(m.errors)
                .map(([key, v]) => labels[key] + ' ' + percent(v))
                .join(' · ')}
              {m.inside ? ' · In range' : ' · Outside range'}
            </span>
          )}
          {m.strategies && (
            <span>
              Net returns ·{' '}
              {Object.entries(m.strategies)
                .map(([key, v]) => labels[key] + ' ' + percent(v?.gain))
                .join(' · ')}
            </span>
          )}
          {r.decision_test && m.close && !m.strategies ? <span>Missing matched daily data</span> : null}
        </div>
      ))}
    </div>
  );
}

export function StockComparison({ ticker }: { ticker: string }) {
  const { data, failed } = useComparison(ticker);
  if (failed) return <p role="status">House comparison unavailable.</p>;
  const r = data?.rows[0];
  if (!r || !data || (!r.capital && !r.windows && !r.legacy_trial)) return null;
  return (
    <details className="brief-method hc">
      <summary>
        House comparison · {r.day} · {r.capital ? 'Capital and funding' : short(r)}
      </summary>
      <p>
        <b>{r.title}</b>
      </p>
      <ResearchDetails r={r} day={data.day} />
      <Link to={'/track-record?ticker=' + encodeURIComponent(ticker) + '#house-review'}>
        View trial history →
      </Link>
    </details>
  );
}

function Scores({ data }: { data: Data }) {
  return (
    <details className="hc-study">
      <summary>How the test works and what has matured</summary>
      <div className="hc-detail">
        <p>
          Each company contributes its first qualifying price and entry test separately. Later runs stay in
          history. Cases have no assigned odds. A three-month check measures progress only.
        </p>
        <p>
          The challenger uses the same business projections as the house. Its base price lets the log premium
          to DCF fade to zero by the last modeled year. It competes against flat price and fixed P/E, plus the
          published house target at 12 months. Error is absolute dollar miss divided by the realized close.
        </p>
        <p>
          The trial requires 15% upside to primary value, 10% annualized price growth over three years and a
          positive one-year outlook. An unresolved method dispute blocks entry. Holdings with unknown weight
          or an estimated weight over 10% cannot be increased. A trial can hold cash and never shorts.
        </p>
        <p>
          The house enters on Buy or Strong Buy and retains holdings on Hold or better. Both rules start at
          the first recorded SPY close after registration and end at the first close on or after each due
          date. Adjusted closes approximate reinvested distributions. Costs are 0.10% per side. Cash earns
          zero. Tax is excluded. Missing sessions or a changed share basis can leave an outcome ungraded.
        </p>
        {Object.entries(data.drivers).map(([k, v]) => (
          <p key={k}>
            {labels[k]} · {v.n} filed · Mean absolute miss{' '}
            {k === 'eps' ? dollars(v.forecast) : percent(v.forecast)} vs seasonal{' '}
            {k === 'eps' ? dollars(v.seasonal) : percent(v.seasonal)} · {percent(v.inside)} in range
          </p>
        ))}
        {data.summary.map((s) => (
          <div key={s.months} className="hc-sub">
            <h4>
              {s.months} months ·{' '}
              {s.months === 3 ? 'Interim' : s.graded + ' of ' + s.eligible + ' price forecasts scored'} ·{' '}
              {s.evaluated} of {s.decisions} decisions measured
            </h4>
            {s.unavailable > 0 && <p>{s.unavailable} need matched prices or a basis review.</p>}
            {s.graded > 0 && (
              <p>
                Mean absolute percentage error ·{' '}
                {Object.entries(s.errors)
                  .map(([k, v]) => labels[k] + ' ' + percent(v))
                  .join(' · ')}{' '}
                · {percent(s.coverage)} in range
              </p>
            )}
            {Object.entries(s.strategies).map(([k, v]) => (
              <p key={k}>
                {labels[k]} · {v.n} pairs · Mean return {percent(v.gain)}
                {k === 'sector' ? ' vs ' + percent(v.paired) + ' trial on the same names' : ''} · Worst
                individual drawdown {percent(v.worst)}
              </p>
            ))}
          </div>
        ))}
      </div>
    </details>
  );
}

export default function HouseComparison() {
  const { data, failed } = useComparison();
  const { search } = useLocation();
  const [query, setQuery] = useState(new URLSearchParams(search).get('ticker') || '');
  const [status, setStatus] = useState('');
  const [history, setHistory] = useState(false);
  if (failed || !data)
    return (
      <p role="status">
        {failed ? 'House comparison unavailable. Check the saved receipts.' : 'Loading registered forecasts…'}
      </p>
    );
  if (!data.attempts) return <p>No comparison records yet.</p>;
  const one = data.summary.find((s) => s.months === 12)!;
  const first = new Map<string, RecordLine>();
  for (const r of data.rows) if (!first.has(r.ticker)) first.set(r.ticker, r);
  const priority = ['Forecast test', 'Funding', 'Specialist', 'Diagnostic', 'Abstained', 'Historical'];
  const latest = Array.from(first.values()).sort(
    (a, b) => priority.indexOf(a.status) - priority.indexOf(b.status) || a.ticker.localeCompare(b.ticker),
  );
  const visible = (history ? data.rows : latest).filter(
    (r) => r.ticker.includes(query.trim().toUpperCase()) && (!status || r.status === status),
  );
  return (
    <div className="hc hc-page">
      <div className="hc-intro">
        <div>
          <small>Prospective study · Research only</small>
          <h2>Does slower repricing improve the forecast?</h2>
        </div>
        <span className="hc-pill">
          {one.graded ? one.graded + ' scored at 12 months' : 'Awaiting 12-month results'}
        </span>
      </div>
      <p>
        The trial uses the same business forecasts as the house. Published ratings and paper accounts stay
        unchanged.
      </p>
      <div className="hc-summary">
        <div>
          <small>Price tests</small>
          <strong>
            {data.forecast_count} / {data.tickers}
          </strong>
          <span>Matched forecasts</span>
        </div>
        <div>
          <small>Entry tests</small>
          <strong>
            {data.technical_matched} / {data.technical}
          </strong>
          <span>Technical names</span>
        </div>
        <div>
          <small>12m error</small>
          <strong>{percent(one.errors.candidate)}</strong>
          <span>{one.graded ? 'House ' + percent(one.errors.original) : 'Pending'}</span>
        </div>
      </div>
      <Scores data={data} />
      <div className="perf-tools">
        <input
          aria-label="Filter by ticker"
          placeholder="Ticker"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <select aria-label="Comparison type" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">All reviews</option>
          {priority.map((s) => (
            <option key={s}>{s}</option>
          ))}
        </select>
        <div className="perf-range">
          <button aria-pressed={!history} onClick={() => setHistory(false)}>
            Latest
          </button>
          <button aria-pressed={history} onClick={() => setHistory(true)}>
            History
          </button>
        </div>
        <span className="perf-note">
          {visible.length} shown · {data.attempts} recorded
        </span>
      </div>
      <div className="hc-list">
        {visible.length === 0 && <p>No matching records.</p>}
        {visible.map((r) => (
          <details key={r.id} data-symbol={r.ticker}>
            <summary>
              <span className="hc-ticker">
                <b>{r.ticker}</b>
                <small>{r.day}</small>
              </span>
              <span className="hc-line">
                {r.forecast_test && r.windows ? (
                  <>
                    <b>
                      12m house {dollars(r.official)} · Trial {dollars(r.windows[0].prices.base)}
                    </b>
                    <small>
                      {dollars(r.reference)} at review ·{' '}
                      {r.disputed
                        ? 'Methods disagree. Entry deferred.'
                        : 'Trial entry · ' + r.decision?.entry}
                    </small>
                  </>
                ) : (
                  <>
                    <b>
                      {r.status === 'Diagnostic'
                        ? r.checks?.map((k) => labels[k] || k).join(' · ') || r.title
                        : r.title}
                    </b>
                    {r.capital && <small>{r.capital.model}</small>}
                  </>
                )}
              </span>
              <span className={'hc-pill' + (r.forecast_test ? ' hc-active' : '')}>{short(r)}</span>
            </summary>
            <ResearchDetails r={r} day={data.day} />
            <Link to={'/stock/' + encodeURIComponent(r.ticker)}>View {r.ticker} research →</Link>
          </details>
        ))}
      </div>
    </div>
  );
}
