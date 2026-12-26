import { Link } from 'react-router-dom';
import Btn from '../primitives/Btn';
import ChangePct from '../primitives/ChangePct';
import { fmtPrice, fmtCompactCurrency } from '../primitives/format';
import type { Stock, ValuationResponse } from '../../api/client';

interface Props {
  stock: Stock;
  valuation: ValuationResponse | null;
  onRunPipeline: () => void;
  onRemove: () => void;
  running: boolean;
  readOnly?: boolean;
}

function archetypeLabel(a: string): string {
  const s = a.replace(/-/g, ' ');
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export default function DetailHeader({ stock, valuation, onRunPipeline, onRemove, running, readOnly }: Props) {
  const meta: string[] = [];
  if (stock.sector) meta.push(stock.sector);
  if (stock.industry) meta.push(stock.industry);
  if (valuation?.market_cap != null) meta.push(`Mkt cap ${fmtCompactCurrency(valuation.market_cap)}`);
  if (valuation?.forward_pe != null) meta.push(`Fwd P/E ${valuation.forward_pe.toFixed(1)}`);
  if (valuation?.peg_ratio != null) meta.push(`PEG ${valuation.peg_ratio.toFixed(2)}`);

  return (
    <div className="stock-mast">
      <Link
        to="/coverage"
        style={{
          fontSize: 12,
          color: 'var(--color-ink-2)',
          textDecoration: 'none',
          padding: '4px 0',
          display: 'inline-block',
          marginBottom: 14,
        }}
      >
        ← Coverage
      </Link>

      <div className="detail-heading">
        <div style={{ minWidth: 0, flex: 1 }}>
          <div style={{ display: 'flex', alignItems: 'baseline', gap: 14, marginBottom: 6, flexWrap: 'wrap' }}>
            <h1
              style={{
                fontSize: 36,
                fontWeight: 600,
                color: 'var(--color-ink)',
                margin: 0,
                letterSpacing: '-.02em',
              }}
            >
              {stock.ticker}
            </h1>
            <div style={{ fontSize: 16, color: 'var(--color-ink-2)' }}>{stock.name}</div>
            {stock.archetype && (
              <span
                title="Business-model archetype — sets the peer group and scoring weights"
                style={{
                  fontSize: 11,
                  fontWeight: 600,
                  letterSpacing: '.03em',
                  color: 'var(--color-ink-2)',
                  background: 'var(--color-surface-2)',
                  border: '1px solid var(--color-rule-soft)',
                  borderRadius: 4,
                  padding: '2px 8px',
                  whiteSpace: 'nowrap',
                }}
              >
                {archetypeLabel(stock.archetype)}
              </span>
            )}
          </div>
          {meta.length > 0 && <div className="mast-meta">{meta.join('  ·  ')}</div>}
        </div>
        <div className="detail-price-actions">
          <div
            style={{
              fontSize: 32,
              fontWeight: 500,
              color: 'var(--color-ink)',
              fontFamily: 'var(--font-mono)',
              fontVariantNumeric: 'tabular-nums',
              letterSpacing: '-.02em',
            }}
          >
            {fmtPrice(stock.latest_price)}
          </div>
          <div style={{ fontSize: 13 }}>
            <ChangePct pct={stock.price_change_pct} />
            <span style={{ color: 'var(--color-ink-3)', marginLeft: 6 }}>{stock.price_date ? 'as of '+stock.price_date : 'Date unavailable'}</span>
          </div>
          {!readOnly && <div className="detail-actions" style={{ display: 'flex', gap: 8 }}>
            <Btn variant="danger" size="md" onClick={onRemove}>
              Remove
            </Btn>
            <Btn onClick={onRunPipeline} disabled={running} variant="primary" size="md">
              {running ? 'Running pipeline…' : 'Run full pipeline'}
            </Btn>
          </div>}
        </div>
      </div>
    </div>
  );
}
