import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api/client';
import type { UniverseStatus } from '../api/client';
import Card from '../components/primitives/Card';
import { archiveReason, marketDay, promotable, splitScreen } from './universeScreen';
import type { ScreenEntry } from './universeScreen';

/** Universe screen (roadmap 6.1) — the two-tier idea-generation surface. A ranked screen across the
 * ~520 S&P 500 + NASDAQ-100 names (tier-1: hard features + a provisional rule archetype, ~zero LLM),
 * with promote-to-watchlist as the explicit tier-2 transition into the full pull-model pipeline. */
const ARCHETYPES = [
  'cyclical-commodity', 'secular-grower', 'platform',
  'mature-compounder', 'financial', 'deep-value-turnaround',
];

export default function Universe() {
  const [rows, setRows] = useState<ScreenEntry[]>([]);
  const [status, setStatus] = useState<UniverseStatus | null>(null);
  const [archetype, setArchetype] = useState<string | null>(null);
  const [tier, setTier] = useState<string | null>(null);
  const [promoting, setPromoting] = useState<Record<string, boolean>>({});
  const [showHow, setShowHow] = useState(false);
  const [loading, setLoading] = useState(true);
  const [showArchive, setShowArchive] = useState<boolean | null>(null);
  const [confirm, setConfirm] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [starting, setStarting] = useState(false);
  const sequence = useRef(0);
  const load = useCallback(async () => {
    const id = ++sequence.current;
    try {
      const [data, state] = await Promise.all([api.universe.screen({limit: 1000}), api.universe.status()]);
      if (id !== sequence.current) return;
      setRows(data);
      setStatus(state);
      setError(previous => previous.startsWith('The screen could not be checked.') ? '' : previous);
    } catch {
      if (id !== sequence.current) return;
      setStatus(null);
      setRows([]);
      setError('The screen could not be checked. Reload to try again.');
    } finally {
      if (id === sequence.current) setLoading(false);
    }
  }, []);

  const refreshing = starting || !!status?.refresh_job.running;
  const running = refreshing || Object.values(status?.promotions ?? {}).some(p => p.running);
  useEffect(() => {
    void load();
  }, [load]);

  // Only poll existing jobs. No requests that write data on mount or on a timer.
  useEffect(() => {
    const interval = setInterval(load, running ? 4000 : 300000);
    return () => clearInterval(interval);
  }, [load, running]);

  async function onRefresh() {
    if (running) return;
    setStarting(true);
    setConfirm(null);
    setError('');
    try {
      await api.universe.refresh({ refresh_constituents: true, skip_fresh_days: 0 });
      await load();
    } catch {
      setError('Could not start the refresh. Check job status before trying again.');
    } finally {
      setStarting(false);
    }
  }

  async function onPromote(row: ScreenEntry) {
    const ticker = row.ticker;
    if (!status || running || promoting[ticker] || !promotable(row, marketDay()) || confirm !== ticker) return;
    setPromoting((p) => ({ ...p, [ticker]: true }));
    setConfirm(null);
    setError('');
    try {
      await api.universe.promote(ticker);
      await load();
    } catch {
      setError(`Could not add ${ticker}. Refresh the screen to check eligibility.`);
    } finally {
      setPromoting((p) => ({ ...p, [ticker]: false }));
    }
  }

  const today = marketDay();
  const { current, archive } = splitScreen(rows, today);
  const archived = showArchive ?? !current.length;
  const visible = (archived ? archive : current).filter(r =>
    (!archetype || r.archetype === archetype) && (!tier || r.coverage_tier === tier));

  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 16 }}>
        <div>
          <h1 style={{ fontSize: 22, fontWeight: 700, color: 'var(--color-ink)', margin: '0 0 4px' }}>
            Universe Screen
          </h1>
          <p style={{ fontSize: 13, color: 'var(--color-ink-3)', margin: '0 0 0', maxWidth: '74ch' }}>
            Browse index members and saved scores. Only companies with current data enter the screen.
            Adding a company to coverage starts a full research run after you confirm.
            {' '}
            <button onClick={() => setShowHow((v) => !v)} style={howLinkStyle} aria-expanded={showHow}>
              {showHow ? 'Hide scoring detail' : 'How is the composite scored?'}
            </button>
          </p>
        </div>
        <button onClick={onRefresh} disabled={running || loading || !status} style={btnStyle(running || loading || !status)}>
          {refreshing ? 'Refreshing…' : 'Refresh universe'}
        </button>
      </div>

      {showHow && <HowScored />}

      {status && <StatusStrip s={status} />}

      {error && <p role="alert">{error}</p>}
      {!loading && status && <>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 12 }}>
          <Chip label={`Current · ${current.length}`} active={!archived} onClick={() => setShowArchive(false)} />
          <Chip label={`Archive · ${archive.length}`} active={archived} onClick={() => setShowArchive(true)} />
        </div>
        <p role="status" style={{ color: 'var(--color-ink-2)', fontSize: 13, lineHeight: 1.6 }}>
          {archived ? 'Archive only. Saved results are listed alphabetically without rankings or actions.'
            : 'Recent data only. The composite helps choose what to research. It is separate from the House rating.'}
          {' '}Refreshing updates index membership and checks prices and filings across the full list.
        </p>
      </>}

      {/* Filters */}
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', margin: '4px 0 16px' }}>
        <Chip label="All archetypes" active={archetype === null} onClick={() => setArchetype(null)} />
        {ARCHETYPES.map((a) => (
          <Chip key={a} label={a} active={archetype === a} onClick={() => setArchetype(a)} />
        ))}
        <span style={{ width: 1, height: 18, background: 'var(--color-rule)', margin: '0 4px' }} />
        <Chip label="All tiers" active={tier === null} onClick={() => setTier(null)} />
        <Chip label="universe" active={tier === 'universe'} onClick={() => setTier('universe')} />
        <Chip label="watchlist" active={tier === 'watchlist'} onClick={() => setTier('watchlist')} />
      </div>

      <Card padding={0} style={{ overflow: 'hidden' }}>
        <div role="region" aria-label="Universe results" tabIndex={0} style={{overflowX: 'auto'}}>
        <table style={{ width: '100%', minWidth: 780, borderCollapse: 'collapse', fontSize: 12.5 }}>
          <thead>
            <tr>
              {['Ticker', 'Name', 'Sector', 'Archetype', 'Score date',
                ...(archived ? ['Reason'] : ['Close date', 'Composite']), 'Coverage'].map((h, i) => (
                <th scope="col" key={h} style={thStyle(i)}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {visible.map(r => (
              <tr key={r.ticker} style={{ borderTop: '1px solid var(--color-rule-soft)' }}>
                <Td><Link to={`/stock/${r.ticker}`} style={linkStyle}>{r.ticker}</Link></Td>
                <Td muted ellipsis>{r.name}</Td>
                <Td muted>{r.sector ?? '—'}</Td>
                <Td>
                  <span style={{ textTransform: 'capitalize' }}>{r.archetype ?? '—'}</span>
                  {r.archetype_source === 'rules' && <ProvisionalBadge />}
                </Td>
                <Td mono muted>{r.as_of}</Td>
                {archived ? <Td muted>{archiveReason(r, today)}</Td> : <>
                  <Td mono muted>{r.close_day}</Td>
                  <Td mono><CompositeBar value={r.composite_score} /></Td>
                </>}
                <Td>
                  {r.coverage_tier === 'watchlist' ? (r.active ? 'Covered' : 'Inactive')
                    : archived || !promotable(r, today) ? 'Universe'
                    : promoting[r.ticker] || status?.promotions[r.ticker]?.running ? 'Adding…'
                    : confirm === r.ticker ? (
                      <div style={{display:'flex', gap:6}}>
                        <button disabled={running} style={promoteBtnStyle(running)} onClick={() => onPromote(r)}>
                          Add {r.ticker} and run research
                        </button>
                        <button style={promoteBtnStyle(false)} onClick={() => setConfirm(null)}>Cancel</button>
                      </div>
                    ) : (
                      <button disabled={running} style={promoteBtnStyle(running)} onClick={() => setConfirm(r.ticker)}>
                        Add to coverage
                      </button>
                    )}
                </Td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
        {loading && <p role="status" style={{padding: 20}}>Checking the screen…</p>}
        {!loading && status && !visible.length && (
          <p style={{ fontSize: 12, color: 'var(--color-ink-3)', padding: 20, margin: 0 }}>
            {rows.length ? 'No companies match this view.' : 'Refresh the universe to create the first screen.'}
          </p>
        )}
      </Card>
    </div>
  );
}

function HowScored() {
  const rows: [string, string, string][] = [
    ['Growth', '~30%', 'Revenue & EPS YoY, consistency, acceleration — from EDGAR financials.'],
    ['Profitability', '~23%', 'Operating/net margins, margin trend, FCF conversion.'],
    ['Valuation', '~31%', 'PEER-RELATIVE: each multiple (P/E, P/S, FCF yield) becomes its percentile within the archetype peer set — not a fixed absolute ruler. With ~520 names the peer pools are real.'],
    ['Momentum', '~15%', '1 / 3 / 12-month price returns.'],
  ];
  return (
    <Card padding={20} style={{ margin: '4px 0 18px', background: 'var(--color-surface-2)' }}>
      <div style={{ fontSize: 11, fontWeight: 700, letterSpacing: '.08em', textTransform: 'uppercase', color: 'var(--color-ink-3)', marginBottom: 10 }}>
        How the tier-1 composite is scored
      </div>
      <p style={{ fontSize: 12.5, lineHeight: 1.6, color: 'var(--color-ink-2)', margin: '0 0 12px', maxWidth: '78ch' }}>
        Universe names run through the <b>same scoring engine as the watchlist, minus the AI layer</b>.
        Four hard-fundamental categories are each scored, then combined with{' '}
        <b>archetype-conditioned weights</b> (a cyclical and a compounder aren&apos;t judged on the same
        ruler) into the 0–1 composite. We require index membership checked within 31 days, a completed
        close, a score at least as recent as that close and a filing check within seven days. A cyclical
        company needs eight consecutive quarters of reported sales and earnings. Other companies need four.
      </p>
      <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12.5 }}>
        <tbody>
          {rows.map(([cat, w, desc]) => (
            <tr key={cat} style={{ borderTop: '1px solid var(--color-rule-soft)' }}>
              <td style={{ padding: '7px 12px 7px 0', fontWeight: 600, color: 'var(--color-ink)', whiteSpace: 'nowrap', verticalAlign: 'top' }}>{cat}</td>
              <td style={{ padding: '7px 12px 7px 0', fontFamily: 'var(--font-mono)', color: 'var(--color-ink-3)', verticalAlign: 'top' }}>{w}</td>
              <td style={{ padding: '7px 0', color: 'var(--color-ink-2)', lineHeight: 1.5 }}>{desc}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p style={{ fontSize: 11.5, color: 'var(--color-ink-3)', margin: '12px 0 0', fontStyle: 'italic', maxWidth: '78ch' }}>
        The AI categories (sentiment / risk / event) have no agent coverage for universe names, so they
        sit at neutral. Adding a company to coverage starts research, a forecast and a price
        target. Weights shown are the secular-grower profile and shift by archetype.
      </p>
    </Card>
  );
}

function StatusStrip({ s }: { s: UniverseStatus }) {
  const job = s.refresh_job;
  const cells: [string, string][] = [
    ['Universe', String(s.universe)],
    ['Watchlist records', String(s.watchlist)],
    ['Scored', String(s.scored)],
    ['Constituents', s.constituents_as_of ?? '—'],
  ];
  return (
    <Card padding={16} style={{ margin: '16px 0' }}>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 28, alignItems: 'center' }}>
        {cells.map(([label, value]) => (
          <div key={label} style={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
            <span style={{ fontSize: 10, letterSpacing: '.06em', textTransform: 'uppercase', color: 'var(--color-ink-3)', fontWeight: 600 }}>
              {label}
            </span>
            <span style={{ fontFamily: 'var(--font-mono)', fontSize: 18, fontWeight: 700, color: 'var(--color-ink)' }}>
              {value}
            </span>
          </div>
        ))}
        {job.running && (
          <span style={{ fontSize: 11, color: 'var(--color-ink-2)', display: 'flex', alignItems: 'center', gap: 6 }}>
            <Spinner /> Tier-1 ingest running…
          </span>
        )}
        {!job.running && job.summary && (
          <span style={{ fontSize: 11, color: 'var(--color-ink-3)', fontStyle: 'italic' }}>
            Last refresh: {Object.entries(job.summary).map(([k, v]) => `${k} ${v}`).join(' · ')}
            {job.error_count ? ` · ${job.error_count} with errors` : ''}
          </span>
        )}
      </div>
    </Card>
  );
}

// ── presentational helpers ───────────────────────────────────────────────────
const linkStyle: React.CSSProperties = { color: 'var(--color-ink)', fontFamily: 'var(--font-mono)', textDecoration: 'none', fontWeight: 600 };
const howLinkStyle: React.CSSProperties = { background: 'none', border: 'none', padding: 0, color: 'var(--color-ink-2)', textDecoration: 'underline', cursor: 'pointer', fontSize: 13 };

function thStyle(i: number): React.CSSProperties {
  return { textAlign: i === 6 ? 'right' : 'left', padding: '12px 12px 10px', color: 'var(--color-ink-3)', fontWeight: 600, fontSize: 11, whiteSpace: 'nowrap' };
}

function Td({ children, mono, muted, ellipsis }: {
  children: React.ReactNode; mono?: boolean; muted?: boolean; ellipsis?: boolean;
}) {
  return (
    <td style={{
      padding: '8px 12px',
      color: muted ? 'var(--color-ink-3)' : 'var(--color-ink)',
      fontFamily: mono ? 'var(--font-mono)' : undefined,
      maxWidth: ellipsis ? 200 : undefined,
      overflow: ellipsis ? 'hidden' : undefined,
      textOverflow: ellipsis ? 'ellipsis' : undefined,
      whiteSpace: ellipsis ? 'nowrap' : undefined,
    }}>
      {children}
    </td>
  );
}

function CompositeBar({ value }: { value: number }) {
  const pct = Math.max(0, Math.min(1, value)) * 100;
  return (
    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'flex-end', gap: 8 }}>
      <span style={{ fontVariantNumeric: 'tabular-nums' }}>{value.toFixed(3)}</span>
      <div style={{ width: 54, height: 5, background: 'var(--color-rule)', borderRadius: 3, overflow: 'hidden' }}>
        <div style={{ width: `${pct}%`, height: '100%', background: 'var(--color-ink-2)' }} />
      </div>
    </div>
  );
}

function ProvisionalBadge() {
  return (
    <span title="Provisional rule-based label — upgraded to a grounded-LLM label on promotion"
      style={{ marginLeft: 6, fontSize: 9, padding: '0 5px', borderRadius: 8, border: '1px dashed var(--color-rule)', color: 'var(--color-ink-3)', textTransform: 'uppercase', letterSpacing: '.04em', verticalAlign: 'middle' }}>
      prov
    </span>
  );
}

function Chip({ label, active, onClick }: { label: string; active: boolean; onClick: () => void }) {
  return (
    <button onClick={onClick} aria-pressed={active} style={{
      fontSize: 11, padding: '4px 10px', borderRadius: 14,
      border: `1px solid ${active ? 'var(--color-ink)' : 'var(--color-rule)'}`,
      background: active ? 'var(--color-ink)' : 'transparent',
      color: active ? 'var(--color-bg)' : 'var(--color-ink-2)',
      cursor: 'pointer', textTransform: 'capitalize', transition: 'all .12s ease',
    }}>
      {label}
    </button>
  );
}

function btnStyle(disabled: boolean): React.CSSProperties {
  return {
    fontSize: 12, fontWeight: 500, padding: '8px 16px', borderRadius: 7, whiteSpace: 'nowrap',
    border: '1px solid var(--color-ink)', background: disabled ? 'transparent' : 'var(--color-ink)',
    color: disabled ? 'var(--color-ink-3)' : 'var(--color-bg)',
    cursor: disabled ? 'default' : 'pointer',
  };
}

function promoteBtnStyle(disabled: boolean): React.CSSProperties {
  return {
    fontSize: 11, fontWeight: 500, padding: '3px 11px', borderRadius: 6, whiteSpace: 'nowrap',
    border: `1px solid ${disabled ? 'var(--color-rule)' : 'var(--color-ink-3)'}`,
    background: 'transparent', color: disabled ? 'var(--color-ink-3)' : 'var(--color-ink)',
    cursor: disabled ? 'default' : 'pointer',
  };
}

function Spinner() {
  return (
    <span style={{
      display: 'inline-block', width: 11, height: 11, borderRadius: '50%',
      border: '2px solid var(--color-rule)', borderTopColor: 'var(--color-ink-2)',
      animation: 'spin 0.8s linear infinite',
    }} />
  );
}
