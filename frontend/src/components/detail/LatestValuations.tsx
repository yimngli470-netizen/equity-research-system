import { useEffect, useState } from 'react';
import type { Decision } from '../../api/client';
import './LatestValuations.css';

type Props = {
  ticker: string;
  decision: Decision | null;
  pilot: { today: number; month_12: number; month_36: number };
  scenario: 'bear' | 'base' | 'bull';
  asOf: string;
};
type Analyst = {
  author: 'opus' | 'astra';
  near: number | null;
  near_due?: string | null;
  price: number | null;
  due: string | null;
  blocked: boolean;
};
type Brief = { ticker: string; day: string | null; issue?: string; independent: Analyst[] };
type Price = number | null | undefined;
const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });

// Use the same latest-run gate as the research page. Older successes cannot
// replace missing assessments or override a reconciliation or distribution block.
function useAnalysts(ticker: string) {
  const [attempt, setAttempt] = useState(0);
  const [data, setData] = useState<{ ticker: string; attempt: number; brief: Brief | null }>();
  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const url = '/api/track-record/briefing?ticker=' + encodeURIComponent(ticker);
        const response = await fetch(url, { signal: controller.signal, cache: 'no-store' });
        if (!response.ok) throw Error();
        const { rows }: { rows: Brief[] } = await response.json();
        const brief = rows.find(r => r.ticker === ticker);
        if (!brief || !Array.isArray(brief.independent)) throw Error();
        if (!controller.signal.aborted) setData({ ticker, attempt, brief });
      } catch {
        if (!controller.signal.aborted) setData({ ticker, attempt, brief: null });
      }
    }
    void load();
    return () => controller.abort();
  }, [ticker, attempt]);
  return {
    brief: data?.ticker === ticker && data.attempt === attempt ? data.brief : undefined,
    retry: () => setAttempt(x => x + 1),
  };
}

function amount(value: Price, date?: string | null) {
  return value == null || !Number.isFinite(value) ? '—' :
    <>{usd.format(value)}{date && <small><time dateTime={date}>{date}</time></small>}</>;
}

type ModelValues = {
  day?: string | null;
  present?: Price;
  near?: Price;
  nearDay?: string | null;
  far?: Price;
  farDay?: string | null;
};

function row(name: string, basis: string, { day, present, near, nearDay, far, farDay }: ModelValues = {}) {
  return <tr key={name}>
    <th scope="row">{name}<small>{basis}</small></th>
    <td>{day ? <time dateTime={day}>{day}</time> : '—'}</td>
    <td>{amount(present)}</td>
    <td>{amount(near, nearDay)}</td>
    <td>{amount(far, farDay)}</td>
  </tr>;
}

export default function LatestValuations({ ticker, decision, pilot, scenario, asOf }: Props) {
  const { brief, retry } = useAnalysts(ticker);
  const target = decision?.ticker === ticker ? decision.price_target : null;
  const status = target?.method.status;
  const ready = target != null && status === 'ready' && target.horizon_months === 12;
  const leg = ready ? target.scenarios?.[scenario] : null;
  const check = target?.fundamental_value;
  const validCheck = ready && check?.status === 'ready' && check.as_of === target.as_of &&
    check.target_date === target.method.target_date;
  const reason = target?.notice?.title ?? (status === 'refresh_required' ? 'Out of date'
    : status === 'review_required' ? 'Withheld for review' : 'Unavailable');
  const pilotDue = (years: number) => String(Number(asOf.slice(0, 4)) + years) + asOf.slice(4);

  function analystRow(name: 'Opus' | 'Astra') {
    const report = brief?.independent.find(r => r.author === name.toLowerCase());
    if (!report) return row(name, brief === undefined ? 'Loading…' : brief === null
      ? 'Unavailable' : 'No report in latest run');
    if (report.blocked !== false) return row(name, 'Withheld for review', { day: brief?.day });
    // The original December 7 Astra report assumed a potential transaction
    // that Tesla subsequently disclosed had been abandoned.
    if (ticker === 'TSLA' && name === 'Astra' && brief?.day === '2026-12-07' &&
        report.due === '2029-12-07') {
      return row(name, 'Merger case superseded', { day: brief.day });
    }
    return row(name, report.price == null && report.near == null ? 'Unpriced' : 'Market outlook', {
      day: brief?.day, near: report.near, nearDay: report.near_due, far: report.price, farDay: report.due,
    });
  }

  return <div className="latest-valuations">
    <div className="lv-scroll" role="region" aria-label="Compare model prices" tabIndex={0}>
      <table aria-label="Values and market targets in dollars per share">
        <thead><tr><th scope="col">Model</th><th scope="col">As of</th>
          <th scope="col">Present value</th><th scope="col">12 months</th><th scope="col">36 months</th>
        </tr></thead>
        <tbody>
          {row('Independent DCF', scenario + ' case', {
            day: asOf, present: pilot.today, near: pilot.month_12, nearDay: pilotDue(1),
            far: pilot.month_36, farDay: pilotDue(3),
          })}
          {target && leg && row('House DCF', scenario + ' case', {
            day: target.as_of, present: leg.dcf_today, near: leg.dcf, nearDay: target.method.target_date,
          })}
          {ready ? row('House', 'Weighted DCF and target', {
            day: target.as_of, present: target.fair_value, near: target.price_target, nearDay: target.method.target_date,
          }) : row('House', reason, { day: target?.as_of })}
          {validCheck ? row(check.version, check.reconstructed ? 'Rebuilt base case' : 'Base case', {
            day: check.as_of, near: check.value, nearDay: check.target_date,
          }) : row('fundamental-1', 'Unavailable')}
          {analystRow('Opus')}
          {analystRow('Astra')}
        </tbody>
      </table>
    </div>
    {brief?.issue && <p><strong>Latest research</strong> · {brief.issue}</p>}
    {brief === null && <p role="status">Couldn’t load analyst reports. <button type="button" onClick={retry}>Retry</button></p>}
    <p>DCF rows estimate intrinsic value on each date. The House target and analyst outlooks estimate
      market prices. Opus and Astra reflect the latest research run only. A dash means no comparable price.</p>
    {check?.status === 'unavailable' && <p>Fundamental check · {check.reason}</p>}
  </div>;
}
