import { useState } from 'react';
import Card from '../primitives/Card';
import ConfidencePill from '../primitives/ConfidencePill';
import SignalBadge from '../primitives/SignalBadge';
import type { Decision, PriceTargetInfo, SoftwareMarket } from '../../api/client';
import ValuationNotice from './ValuationNotice';
import { epsNotice } from './epsNotice';
import './DecisionPanel.css';

type PtBasis = 'gaap' | 'operating';

interface Props {
  decision: Decision;
}

export default function DecisionPanel({ decision }: Props) {
  const view = decision.house_view;
  const market = decision.price_target?.method?.market_model;
  return (
    <Card padding={24} className="decision-panel" style={{ marginBottom: 18 }}>
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          marginBottom: 16,
          flexWrap: 'wrap',
          gap: 12,
        }}
      >
        <div className="decision-panel-signal" style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
          <SignalBadge signal={view?.review ? 'NEEDS_REVIEW' : decision.final_signal} size="lg" variant="prominent" />
          <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
            <ConfidencePill confidence={decision.confidence} />
          </div>
        </div>
        <div
          style={{
            fontSize: 'var(--text-caption, 11px)',
            color: 'var(--color-ink-3)',
            letterSpacing: '.06em',
            textTransform: 'uppercase',
            fontWeight: 600,
          }}
        >
          {decision.reasoning.startsWith('Investment view') ? '1–3 year house rating' : 'Recorded pipeline decision'} · {decision.date}
        </div>
      </div>
      {view && <div className="house-outlook" style={{display:'flex',flexWrap:'wrap',gap:'4px 22px',marginBottom:10}}>
        <span>Ownership thesis · <strong>{view.ownership ?? 'Unavailable'}</strong>{view.review && ' (provisional)'}</span>
        <span>New entry · <strong>{view.entry}</strong></span>
      </div>}
      <p
        style={{
          fontSize: 'var(--text-reading, 14px)',
          lineHeight: 1.65,
          color: 'var(--color-ink)',
          margin: 0,
          fontFamily: 'var(--font-ui)',
          textWrap: 'pretty' as const,
          maxWidth: '70ch',
        }}
      >
        {view?.review === 'valuation' && (decision.final_signal === 'BUY' || decision.final_signal === 'STRONG_BUY')
          ? 'The recorded Buy has no matching, verified valuation supporting entry today. The original call remains in Track Record.'
          : view?.review === 'adjusted_eps'
          ? epsNotice(decision) ?? 'The House deferred this rating pending verification of adjusted EPS. The next full run will recheck the filing.'
          : !view?.review && market?.version === 'nvda-operating-2' && decision.price_target?.method?.status === 'ready'
          ? <>The House projects operating EPS of ${market.first_eps.toFixed(2)} in year one and ${market.cases.base.eps.toFixed(2)} in year two
              {' '}({((market.cases.base.eps / market.first_eps - 1) * 100).toFixed(1)}% growth). At an unchanged {market.pe.toFixed(2)}× P/E,
              the base case is <strong>${market.cases.base.primary.toFixed(2)}</strong>.</>
          : decision.reasoning.startsWith('Investment view') ? decision.reasoning : 'This saved decision used the earlier scoring and risk rules.'}
      </p>
      {decision.price_target && <PriceTargetBlock pt={decision.price_target} signal={decision.final_signal} />}
      {!view?.review && decision.position_sizing && <SizingBlock sizing={decision.position_sizing} />}
    </Card>
  );
}

const SCENARIO_ORDER = ['bear', 'base', 'bull'] as const;

function ScenarioLegsTable({
  scenarios,
  probabilities,
  basis,
  alphabet,
  nvidia,
  software,
  operatingCheck,
  specialist,
  industrial,
}: {
  scenarios: NonNullable<NonNullable<Decision['price_target']>['scenarios']>;
  probabilities: Record<string, number | string>;
  basis: PtBasis;
  alphabet?: boolean;
  nvidia?: boolean;
  software?: SoftwareMarket;
  operatingCheck?: boolean;
  industrial?: PriceTargetInfo['method']['assignment'];
  specialist?: PriceTargetInfo['method']['assignment'];
}) {
  const cols = SCENARIO_ORDER.filter((s) => scenarios[s]);
  if (cols.length === 0) return null;
  const op = basis === 'operating';
  const dcfOf = (s: string) => (op ? scenarios[s]?.dcf_operating : scenarios[s]?.dcf);
  const hasCheck = !op && cols.every(s => scenarios[s].check_price != null);
  const segment = hasCheck && !specialist;
  const retention = !op && cols.every(s => scenarios[s]?.retention?.retained_per_share != null);
  const secondLeg = (s: string) => retention ? scenarios[s].retention?.retained_per_share
    : op ? scenarios[s]?.multiple_operating : hasCheck ? scenarios[s]?.check_price : scenarios[s]?.multiple;
  const serviceNow = software?.version === 'now-cash-1';
  const operatingPE = nvidia || software?.version === 'msft-operating-1';
  const comparison = retention ? 'Retained cash per share' : industrial ? industrial.check + ' check' : specialist ? specialist.check + ' check' : serviceNow ? 'P/operating cash flow check' : operatingPE ? 'EV/gross profit check' : operatingCheck ? 'Operating P/E check' : alphabet ? 'EV/EBITDA check' : segment ? 'Forward EV/EBITDA check' : 'Multiple value';
  const targetLabel = industrial ? industrial.primary + ' target' : specialist ? specialist.primary + ' target' : serviceNow ? 'EV/gross profit target' : operatingPE ? 'Operating P/E target' : alphabet ? 'Operating cash target' : segment ? 'Segment sales target' : 'Scenario target';
  const multipleLabel = serviceNow ? 'Applied EV/gross profit' : 'Applied operating P/E';
  const multiple = (s: typeof cols[number]) => serviceNow ? software.cases[s].gross_multiple
    : software?.version === 'msft-operating-1' ? software.cases[s].pe : scenarios[s].multiple_pe;
  const showCash = cols.some(s => dcfOf(s) != null);
  const cashLabel = retention ? 'DCF after distributions' : segment ? 'DCF sensitivity' : 'DCF at target date';
  const blendOf = (s: string) => (op ? scenarios[s]?.blended_operating : scenarios[s]?.blended);
  const showBothLegs = !op && cols.some((s) => secondLeg(s) != null);
  const fmt = (v: number | null | undefined) => (v != null ? `$${v.toFixed(segment || specialist || retention ? 2 : 0)}` : '—');
  const cell: React.CSSProperties = {
    padding: '2px 10px 2px 0',
    fontFamily: 'var(--font-mono)',
    fontSize: 'var(--text-caption-plus, 11.5px)',
    textAlign: 'right',
  };
  const label: React.CSSProperties = { ...cell, textAlign: 'left', color: 'var(--color-ink-3)' };
  return (
    <>
    <table className="scenario-comparison-table" aria-label="Valuation scenarios" style={{ borderCollapse: 'collapse', margin: '8px 0 0' }}>
      <thead>
        <tr>
          <th style={label} />
          {cols.map((s) => (
            <th key={s} scope="col" style={{ ...cell, color: 'var(--color-ink-3)', fontWeight: 600, textTransform: 'capitalize' }}>
              {s}
              {typeof probabilities?.[s] === 'number' && (
                <span style={{ fontWeight: 400 }}> {((probabilities[s] as number) * 100).toFixed(0)}%</span>
              )}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {showBothLegs && <>
        {showCash && <tr>
          <th scope="row" style={{ ...label, fontWeight: 400 }}>{cashLabel}</th>
          {cols.map((s) => (
            <td key={s} style={cell}>{fmt(dcfOf(s))}</td>
          ))}
        </tr>}
        <tr>
          <th scope="row" style={{ ...label, fontWeight: 400 }}>{comparison}</th>
          {cols.map((s) => (
            <td key={s} style={cell}>{fmt(secondLeg(s))}</td>
          ))}
        </tr>
        </>}
        <tr>
          <th scope="row" style={{ ...label, fontWeight: 400, color: 'var(--color-ink-2)' }}>{targetLabel}</th>
          {cols.map((s) => (
            <td key={s} style={{ ...cell, fontWeight: 600, color: 'var(--color-ink)' }}>
              {fmt(blendOf(s))}
            </td>
          ))}
        </tr>
        {(nvidia || software) && <tr>
          <th scope="row" style={label}>{multipleLabel}</th>
          {cols.map(s => <td key={s} style={cell}>{multiple(s)?.toFixed(2) ?? '—'}{multiple(s) != null && '×'}</td>)}
        </tr>}
        {!op && <tr>
        <th scope="row" style={label}>{specialist ? 'Implied P/E (proxy EPS)' : 'Implied forward GAAP P/E'}</th>
        {cols.map(s => <td key={s} style={cell}>{scenarios[s].implied_forward_pe?.toFixed(1) ?? '—'}{scenarios[s].implied_forward_pe != null && '×'}</td>)}
      </tr>}
      </tbody>
    </table>
    <div className="scenario-comparison-cards" aria-label="Valuation scenarios">
      {cols.map((s) => (
        <section key={s} className={`scenario-comparison-card scenario-comparison-card--${s}`} aria-label={`${s} scenario`}>
          <div className="scenario-comparison-heading">
            <div>
              <strong className="scenario-comparison-name">{s}</strong>
              {typeof probabilities?.[s] === 'number' && (
                <span className="scenario-comparison-probability">{((probabilities[s] as number) * 100).toFixed(0)}% probability</span>
              )}
            </div>
            <div className="scenario-comparison-target">
              <span>{segment || specialist ? targetLabel : 'Scenario target'}</span>
              <strong>{fmt(blendOf(s))}</strong>
              {!op && scenarios[s].implied_forward_pe != null && <small style={{display:'block'}}>{specialist ? 'P/E (proxy EPS)' : nvidia || software ? 'Implied GAAP P/E' : 'Forward P/E'} {scenarios[s].implied_forward_pe.toFixed(1)}×</small>}
            </div>
          </div>
          {showBothLegs && (
            <dl className="scenario-comparison-legs">
              {(nvidia || software) && multiple(s) != null && <div><dt>{multipleLabel}</dt><dd>{multiple(s)?.toFixed(2)}×</dd></div>}
              {showCash && <div><dt>{cashLabel}</dt><dd>{fmt(dcfOf(s))}</dd></div>}
              <div><dt>{comparison}</dt><dd>{fmt(secondLeg(s))}</dd></div>
            </dl>
          )}
        </section>
      ))}
    </div>
    </>
  );
}

function BasisToggle({ basis, onChange }: { basis: PtBasis; onChange: (b: PtBasis) => void }) {
  const opts: [PtBasis, string][] = [['gaap', 'GAAP'], ['operating', 'Operating DCF sensitivity']];
  return (
    <div className="valuation-basis-toggle" role="group" aria-label="Valuation basis">
      {opts.map(([key, lbl]) => {
        const active = basis === key;
        return (
          <button
            key={key}
            type="button"
            aria-pressed={active}
            onClick={() => onChange(key)}
            title={key === 'operating'
              ? 'Sensitivity using an operating earnings-to-cash bridge; not company-reported non-GAAP EPS'
              : 'Value on reported GAAP net income'}
            style={{
              background: active ? 'var(--color-ink)' : 'transparent',
              color: active ? 'var(--color-bg)' : 'var(--color-ink-3)',
            }}
          >
            {lbl}
          </button>
        );
      })}
    </div>
  );
}

function PriceTargetBlock({ pt, signal }: { pt: NonNullable<Decision['price_target']>; signal: string }) {
  const specialist = pt.method.scenario_packet?.specialist_id ? pt.method.assignment : undefined;
  const retained = pt.scenarios?.base?.retention;
  const cycle = pt.method.cycle_diagnostic;
  const stress = pt.method?.cash_stress;
  const plan = pt.method?.cash_plan;
  const guide = plan?.guidance.capex_margin;
  const google = pt.method.market_model?.version === 'googl-operating-1' ? pt.method.market_model : undefined;
  const nvda = pt.method.market_model?.version === 'nvda-operating-2' ? pt.method.market_model : undefined;
  const software = pt.method.market_model?.version === 'msft-operating-1' || pt.method.market_model?.version === 'now-cash-1'
    ? pt.method.market_model : undefined;
  const check = pt.method.operating_check;
  const base = google?.cases.base;
  const eaton = pt.method.market_model?.version === 'etn-cash-1' || pt.method.market_model?.version === 'etn-cycle-2' ? pt.method.market_model : undefined;
  const applied = pt.method.market_model?.version === 'amat-equipment-1' ? pt.method.market_model : undefined;
  const industrial = eaton || applied ? pt.method.assignment : undefined;
  const first = plan?.first_quarters.base;
  const policy = pt.method?.financing?.policy;
  const capital = pt.method?.financing?.cases.base;
  const dollars = (value: number) => new Intl.NumberFormat('en-US', {
    style: 'currency', currency: 'USD', notation: 'compact', maximumFractionDigits: 2,
  }).format(value);
  const sensitivity = stress && pt.probabilities?.source !== 'financial reconciliation required' &&
    <details className="valuation-cases">
      <summary>{nvda || software ? 'Base DCF sensitivity' : 'Cash and discount sensitivity'} · ${stress.low.toFixed(2)}–${stress.high.toFixed(2)}</summary>
      {guide && <p><a href={guide.source} target="_blank" rel="noreferrer">FY{guide.year} capex guidance</a>
        {' '}≈ {dollars(guide.annual)} less {dollars(guide.ytd)} of filed gross purchases leaves {dollars(guide.remaining)} for the rest of the fiscal year.
        {' '}This treats guidance as gross spending before sale proceeds and incentives.</p>}
      {first && <p>Base quarter ending around {first.end} · {dollars(first.operating)} operating cash less {dollars(first.capex)} capex
        {' '}leaves {dollars(first.operating - first.capex)} before financing.
        {!!plan?.seasonal.length && ' Uses the company’s seasonal history.'}</p>}
      {capital && policy && <p>Base financing · {dollars(capital.available)} of modeled liquidity, {dollars(capital.note)} of notes
        {' '}and {dollars(capital.draws)} of equipment borrowing. The model repays {dollars(capital.repaid)} of principal
        {' '}and {dollars(capital.interest_and_coupons)} of interest and coupons. It assumes access to {(policy.securities*100).toFixed(0)}% of securities
        {' '}and up to {(policy.access*100).toFixed(0)}% of the facility at {(policy.interest*100).toFixed(1)}%.</p>}
      {stress.retrospective && <p>Calculated now using the saved forecast. The original judge did not see these tests.</p>}
      <p>Each test changes one input in the base DCF and recalculates affordable buybacks and dilution.
        The range describes these tests only. {stress.crosses_price && 'The result crosses the reference price.'}</p>
      {stress.history.map(h=><p key={h.end}>Four quarters through {h.end} · Cash flow after capex divided by earnings {h.conversion == null ? 'unavailable' : (h.conversion*100).toFixed(1)+'%'}</p>)}
      {stress.tests.map(x=><div key={x.test} style={{display:'flex',flexWrap:'wrap',justifyContent:'space-between',gap:8}}>
        <span>{x.test}</span><strong>{x.target == null ? x.blocked || 'Unsupported' : '$'+x.target.toFixed(2)}</strong>
      </div>)}
    </details>;
  const conflict = pt.method?.disagreement;
  const notice = conflict && <p style={{ color: 'var(--color-ink)', margin: '6px 0' }}>
    <strong>Methods disagree · Entry deferred</strong><br/>
    Primary base ${conflict.reference.toFixed(2)} · Full scenario range ${conflict.low.toFixed(2)}–${conflict.high.toFixed(2)}<br/>
    {conflict.message}
  </p>;
  const hasOperating = !nvda && !software && pt.modes?.operating?.price_target != null;
  const [selectedBasis, setBasis] = useState<PtBasis>('gaap');
  const basis = hasOperating ? selectedBasis : 'gaap';
  if (pt.price_target == null || pt.method?.status !== 'ready') return (
    <div style={{ marginTop: 16, paddingTop: 16, borderTop: '1px solid var(--color-rule-soft)', fontSize: 'var(--text-small, 12px)', lineHeight: 1.6 }}>
      {notice}
      {sensitivity}
      {pt.method?.assignment && <p>{pt.method.assignment.primary} · {pt.method.assignment.driver}</p>}
      {pt.notice ? <ValuationNotice value={pt.notice}/> : <p>{pt.method?.issues?.join(' ') || 'No house target available.'}</p>}
      {pt.fundamental_value?.status === 'unavailable' && <p><b>Fundamental value unavailable.</b> {pt.fundamental_value.reason}</p>}
      {pt.reference_check && !pt.reference_check.outlook && <div className="valuation-reference">
        <strong>{pt.reference_check.title}</strong>
        {pt.reference_check.through && <span> · {pt.reference_check.through} · Reference only</span>}
        <p>{pt.reference_check.summary} {pt.reference_check.detail}</p>
        {pt.reference_check.outlook_issue && <p>{pt.reference_check.outlook_issue}</p>}
      </div>}
      {pt.method?.status === 'review_required' && pt.scenarios && Object.keys(pt.scenarios).length > 0 &&
        pt.probabilities?.source !== 'financial reconciliation required' &&
        <details className="valuation-cases"><summary>Inspect unpublished scenarios</summary>
          <ScenarioLegsTable scenarios={pt.scenarios} specialist={specialist} industrial={industrial} alphabet={!!google} nvidia={!!nvda} software={software} operatingCheck={!!check} probabilities={{}} basis="gaap" />
        </details>}
      <span style={{ color: 'var(--color-ink-3)' }}>Last calculation {pt.as_of} · {specialist ? 'Statements through ' + pt.method.financial_end : 'Forecast ' + (pt.forecast_as_of || 'unavailable')}</span>
    </div>
  );
  const p = pt.probabilities || {};
  const probTxt = ['bull', 'base', 'bear']
    .map((k) => `${k} ${typeof p[k] === 'number' ? ((p[k] as number) * 100).toFixed(0) : '—'}%`)
    .join(' / ');
  // Selected basis drives the headline PT/upside; fall back to the scalar (GAAP) fields.
  const m = (hasOperating && pt.modes?.[basis]) || null;
  const shownPt = m?.price_target ?? pt.price_target;
  const shownUpside = m?.upside ?? pt.upside;
  const checkValue = basis === 'gaap' ? pt.fundamental_value : null;
  return (
    <div className="decision-panel-section valuation-target-block">
      <div className="decision-panel-headline">
        <span
          style={{
            fontSize: 'var(--text-micro, 10px)',
            letterSpacing: '.06em',
            textTransform: 'uppercase',
            fontWeight: 600,
            color: 'var(--color-ink-3)',
          }}
        >
          {basis === 'operating' || pt.pricing_test ? 'DCF value' : conflict ? 'Reference only' : google?.external_equity ? 'Conditional 12-month target' : pt.method.market_model ? '12-month market target' : 'Target'} · {pt.method.target_date || `${pt.horizon_months}mo`}
        </span>
        <span
          style={{
            fontFamily: 'var(--font-mono)',
            fontSize: 22,
            fontWeight: 700,
            color:
              shownUpside != null
                ? shownUpside >= 0
                  ? 'var(--color-pos-fg)'
                  : 'var(--color-neg-fg)'
                : 'var(--color-ink)',
          }}
        >
          ${shownPt.toFixed(pt.method.market_model || specialist || retained ? 2 : 0)}
        </span>
        <span style={{ fontSize: 'var(--text-caption, 11px)', color: 'var(--color-ink-3)' }}>
          {shownUpside != null && (
            <>
              {shownUpside >= 0 ? '+' : ''}
              {(shownUpside * 100).toFixed(1)}% vs reference price
            </>
          )}
          {pt.street_target_mean != null && <>{' · street $'}{pt.street_target_mean.toFixed(0)} ({pt.method.street_as_of})</>}
        </span>
        <span style={{ fontSize: 'var(--text-caption, 11px)', color: 'var(--color-ink-3)' }}>
          Reference ${pt.price_at?.toFixed(2) ?? '—'} · {pt.method.price_date}
        </span>
        {(m?.fair_value ?? pt.fair_value) != null && <span style={{ fontSize: 'var(--text-caption, 11px)', color: 'var(--color-ink-3)' }}>
          {pt.method.market_model ? 'Cash value today (DCF)' : 'Present DCF'} ${(m?.fair_value ?? pt.fair_value)?.toFixed(software ? 2 : 0) ?? '—'} · {pt.as_of}
        </span>}
        {hasOperating && <BasisToggle basis={basis} onChange={setBasis} />}
        {checkValue?.status === 'ready' && checkValue.as_of === pt.as_of && checkValue.target_date === pt.method.target_date &&
          <div className="decision-value-check">
            <span>12-month fundamental value · Base case</span>
            <strong>${checkValue.value.toFixed(2)}</strong>
            <span>{checkValue.upside > 0 ? '+' : ''}{(checkValue.upside*100).toFixed(1)}% vs reference price</span>
            <span>{checkValue.reconstructed ? 'Reconstructed' : 'Research only'} · No effect on rating</span>
          </div>}
      </div>
      <div className="valuation-target-analysis">
        {notice}
      {sensitivity}
        <p
          style={{
            fontSize: 'var(--text-small, 12px)',
            lineHeight: 1.6,
            color: 'var(--color-ink-2)',
            margin: 0,
            fontFamily: 'var(--font-mono)',
            textWrap: 'pretty' as const,
          }}
        >
          P({probTxt}) · {pt.probabilities.source === 'judge' ? 'Judge weights' : 'Provisional weights'} · {basis === 'operating' ? 'DCF sensitivity' : pt.method?.selected ?? (pt.method?.w_dcf != null ? `Base method: ${(pt.method.w_dcf * 100).toFixed(0)}% DCF / ${(100 - pt.method.w_dcf * 100).toFixed(0)}% multiples` : '')}
          {basis === 'gaap' && !pt.method.market_model && !cycle && pt.method?.multiple_basis ? ` · ${pt.method.multiple_basis}` : ''}
          {typeof pt.wacc?.cost_of_equity === 'number' ? ` · Cost of equity ${(pt.wacc.cost_of_equity * 100).toFixed(1)}%` : ''}
          {typeof pt.wacc?.beta === 'number' ? ` (β ${(pt.wacc.beta as number).toFixed(2)})` : ''}
        </p>
        {eaton && <p>Eaton’s base assumes {eaton.cash.median.toFixed(1)}× operating cash flow. At the current {eaton.current_multiple.toFixed(1)}×,
          the same business forecast gives <b>${eaton.cases.base.no_rerating.toFixed(2)}</b>. After capital spending the forecast leaves {dollars((eaton.cases.base.operating_cash-eaton.cases.base.capex)*1e6)}.</p>}
        {applied && <p>The base uses {applied.sales.base.toFixed(2)}× equipment sales and checks that price against {applied.earnings.base.toFixed(2)}× operating income adjusted for net debt.
          Cash available for shareholders depends on collections, inventory and capital spending.</p>}
        {google && base && <p>The base case prices {dollars(base.operating_cash*1e6)} of operating cash at {google.cash.median.toFixed(1)}×.
          After {dollars(base.capex*1e6)} of capital spending, {base.operating_cash < base.capex ? 'the shortfall is' : 'cash left is'} <b>{dollars(Math.abs(base.operating_cash-base.capex)*1e6)}</b>.{' '}
          {base.after_depreciation != null && <>Using operating income after depreciation gives ${base.after_depreciation.toFixed(2)} as a sensitivity. </>}
          {google.external_equity && <>Entry depends on confirming funding. The share count assumes new equity at 70% of the reference price where cash falls short. </>}
          {google.needs_corporate_bonds && <>Funding at least one case requires access to corporate bond holdings. </>}
          {google.capital_conflict
            ? <>Entry is on hold. The model assumes {dollars(base.fy2027_capex*1e6)} of 2027 capex, below management’s expectation of growth from roughly $200B.</>
            : 'The DCF still constrains entry.'}</p>}
        {pt.method.market_model?.version === 'amzn-segments-1' && <p>
          At ${pt.method.market_model.spot.toFixed(2)}, a 12% annual return requires cash available to shareholders
          to reach <b>{(100*pt.method.market_model.cases.base.required_margins['12']).toFixed(1)}% of sales</b> by year seven in the base case.
          Current operating cash flow is {(100*pt.method.market_model.operating_cash_margin).toFixed(1)}% of sales before capital spending.
        </p>}
        {check && basis === 'gaap' && <p>Only cash flows set the target. At a steady {check.pe.toFixed(2)}× operating P/E,
          base earnings of ${check.second_eps.base.toFixed(2)} per share would imply <b>${(check.pe * check.second_eps.base).toFixed(2)}</b>.</p>}
        {checkValue?.status === 'unavailable' && <p><b>Fundamental value unavailable.</b> {checkValue.reason}</p>}
        {(nvda || software) && <p>The weighted market target uses {software?.primary_label ?? 'operating P/E'}.
          Both the base case and the {software?.check_label ?? 'EV/gross profit'} check carry forward the report’s market multiples.
          Cash flows must also support a new entry.</p>}
        {retained && basis === 'gaap' && <p>
          The price adds cash kept through the target date after capex, funded buybacks and an assumed ${retained.assumed_annual_dividend.toFixed(2)} annual dividend per share.
        </p>}
        {pt.scenarios && <ScenarioLegsTable scenarios={pt.scenarios} specialist={specialist} industrial={industrial} alphabet={!!google} nvidia={!!nvda} software={software} operatingCheck={!!check} probabilities={pt.probabilities} basis={basis} />}
        {hasOperating && (
          <p style={{ fontSize: 'var(--text-micro-plus, 10.5px)', color: 'var(--color-ink-3)', margin: '6px 0 0', fontStyle: 'italic' }}>
            {basis === 'operating'
              ? 'Operating DCF sensitivity. Uses a historical operating earnings-to-cash bridge and a 21% normalization tax; not company-reported non-GAAP EPS.'
              : 'GAAP earnings basis. Scenario targets value the cash flows and earnings remaining at the future target date.'}
          </p>
        )}
        <p style={{ fontSize: 'var(--text-caption, 11px)', color: 'var(--color-ink-3)', margin: '8px 0' }}>
          {specialist ? 'Statements through ' + pt.method.financial_end : 'Forecast ' + pt.forecast_as_of}
          {basis === 'gaap' && Object.values(pt.scenarios || {}).some((s) => s.multiple != null) && <> · {!pt.method.market_model && pt.method.explicit_reinvestment && 'P/E uses trailing earnings at target · '}Implied forward EPS window {pt.method.earnings_start} to {pt.method.earnings_end}</>}
        </p>
        {shownUpside != null && shownUpside < -.2 && ['BUY', 'STRONG_BUY'].includes(signal) && (
          <p style={{ fontSize: 'var(--text-small, 12px)', color: 'var(--color-warn-fg)', margin: '8px 0' }}>
            Valuation and the buy thesis disagree. Review the growth, margin and multiple assumptions before adding capital; a lower price alone would not confirm the thesis.
          </p>
        )}
        {(pt.method.warnings || []).map((warning) => <p key={warning} style={{ fontSize: 'var(--text-caption, 11px)', color: 'var(--color-ink-2)' }}>{warning}</p>)}
        <details className="valuation-assumptions" style={{ fontSize: 'var(--text-caption, 11px)', lineHeight: 1.6, color: 'var(--color-ink-2)', marginTop: 8 }}>
          <summary style={{ cursor: 'pointer' }}>Why this model and these assumptions</summary>
          {specialist ? <>
            <p>The target uses {specialist.primary} alone. {pt.method.period_note}</p>
            <p>{pt.method.earnings_basis}</p>
            {SCENARIO_ORDER.map(name => {
              const details = pt.method.scenario_packet?.cases?.[name];
              return details?.driver && <p key={name}><strong style={{ textTransform: 'capitalize' }}>{name}</strong>
                {' · '}{details.driver}. {details.detail}</p>;
            })}
          </> : <>
          {cycle && <p>
            <b>{cycle.eligible ? 'Matched P/E.' : 'P/E sensitivity only.'}</b> Annualized base EPS
            of ${cycle.cases.base.eps.toFixed(2)} uses all 12 funded quarters at an aggregate net margin of
            {' '}{(100 * cycle.cases.base.aggregate_net_margin).toFixed(1)}%. Historical margins ranged from
            {' '}{(100 * cycle.realized_margin_range[0]).toFixed(1)}% to {(100 * cycle.realized_margin_range[1]).toFixed(1)}%.
            {' '}The median was {cycle.multiples.full.toFixed(2)}× over {cycle.observations} overlapping windows
            through {cycle.last_price} and {cycle.multiples.recent_four.toFixed(2)}× over the latest four.
            {' '}These ratios use subsequently reported earnings.
            {!cycle.eligible && ' The ratios have zero weight in all three targets.'}
          </p>}
          {software && <>
            <p>The base case holds the forward multiples at their {software.quote_date} levels. Bear and bull cases apply the lower and upper
              quartiles of historical annual multiple changes. Both models use the same forecast.</p>
            {software.version === 'msft-operating-1' && <p><b>Operating P/E.</b> The House projects operating EPS of ${software.cases.base.first_eps.toFixed(2)} in months 1–12
              and ${software.cases.base.eps.toFixed(2)} in months 13–24. At {software.cases.base.pe.toFixed(2)}×, that gives ${software.cases.base.primary.toFixed(2)}.
              The model taxes operating profit at 20% and excludes investment gains.</p>}
            <p><b>EV/gross profit.</b> The House projects gross profit of {dollars(software.cases.base.first_gross_profit * 1e6)} in months 1–12
              and {dollars(software.cases.base.gross_profit * 1e6)} in months 13–24. Apply {software.cases.base.gross_multiple.toFixed(2)}× to year two,
              {' '}{software.opening_debt < 0 ? 'add net cash of' : 'subtract net debt of'} {dollars(Math.abs(software.opening_debt) * 1e6)}
              {software.version === 'msft-operating-1' && ' including finance leases'} and divide by {(software.cases.base.shares / 1000).toFixed(2)}B shares.</p>
            {software.version === 'now-cash-1' && <p><b>P/operating cash flow.</b> The House projects {dollars(software.cases.base.first_ocf * 1e6)} in year one
              and {dollars(software.cases.base.ocf * 1e6)} in year two. The {software.cases.base.cash_multiple.toFixed(2)}× check uses cash flow per share before capital spending.</p>}
          </>}
          {nvda && <>
            <p><b>Operating P/E.</b> The ${nvda.spot.toFixed(2)} close divided by ${nvda.first_eps.toFixed(2)} of expected operating EPS for months 1–12
              gives {nvda.pe.toFixed(2)}×. At that multiple, ${nvda.cases.base.eps.toFixed(2)} in months 13–24 gives ${nvda.cases.base.primary.toFixed(2)}.
              Operating EPS includes stock compensation, excludes investment gains and assumes 17% tax. The implied GAAP P/E uses reported-basis earnings instead.</p>
            <p>The model scales bear and bull P/E by operating EPS growth after month 24 relative to the base, bounded by the middle half of historical annual P/E changes.
              Holding the multiple flat would give ${nvda.cases.bear.unchanged_pe_price.toFixed(2)} in the bear case and ${nvda.cases.bull.unchanged_pe_price.toFixed(2)} in the bull case.</p>
            <p><b>EV/gross profit.</b> The base applies today’s {nvda.gross_multiple.toFixed(2)}× forward multiple to {dollars(nvda.cases.base.gross_profit * 1e6)} of gross profit in months 13–24.
              We {nvda.cases.base.net_debt < 0 ? 'add net cash of' : 'subtract net debt of'} {dollars(Math.abs(nvda.cases.base.net_debt) * 1e6)} and divide by {(nvda.cases.base.shares / 1000).toFixed(2)}B funded shares.</p>
            <p>The trailing multiple is {nvda.trailing_gross_multiple.toFixed(2)}× versus a median of {nvda.median_gross_multiple.toFixed(2)}× over the previous eight filings.
              The bear case tests a drop to {nvda.cases.bear.gross_multiple.toFixed(2)}× forward. The bull case allows {nvda.cases.bull.gross_multiple.toFixed(2)}× forward,
              recovering up to half any relative trailing discount. The lower and upper quartiles of annual multiple changes limit these moves.</p>
            <p>Both prices depend on the same operating forecast. DCF separately tests the value of the cash shareholders receive.</p>
          </>}
          {check && <p>The check divides the ${check.price.toFixed(2)} close by ${check.first_eps.toFixed(2)} of operating earnings per share
            over the next year, then applies that multiple to the following year in each scenario.
            Operating earnings exclude investment gains, include stock compensation and assume {(100*check.normalized_tax).toFixed(0)}% tax.
            The implied GAAP P/E divides each DCF target by its projected GAAP earnings. Both methods depend on the same growth assumptions.</p>}
          {google && base && <p>The eight most recent post-filing closes set the base multiple. The bear and bull cases apply historical
            repricing of {((google.cash.factors.bear-1)*100).toFixed(0)}% and +{((google.cash.factors.bull-1)*100).toFixed(0)}%.
            The check uses {google.earnings.median.toFixed(1)}× operating income plus estimated depreciation and adjusts for net debt and preferred stock.
            Both estimates use four projected quarters and {(base.shares/1000).toFixed(2)}B funded shares. Neither capitalizes investment gains as recurring profit.
            The model assumes {dollars(base.fy2027_capex*1e6)} of 2027 capex. Alphabet expects a significant increase from its 2026 range of $195–205B.</p>}
          {pt.method.market_model?.version === 'amzn-segments-1' ? <p>Only segment sales set the scenario prices. The base uses median multiples from eight filing dates.
            The bear and bull cases use historical one-year changes relative to those medians
            ({((pt.method.market_model.sales.factors.bear-1)*100).toFixed(0)}% and +{((pt.method.market_model.sales.factors.bull-1)*100).toFixed(0)}%).
            Forward EV/EBITDA checks the price using projected operating income and estimated depreciation.</p>
            : !google && !nvda && !software && <p>{pt.method.policy?.rationale}. {pt.method.policy?.source}.</p>}
          {basis === 'gaap' && pt.method.cycle_sensitivity && <p>
            All three DCFs use the same normalized annual earnings (${(pt.method.cycle_sensitivity.normalized_income_today / 1e9).toFixed(1)}B today).
            {' '}If each case instead holds its last forecast year's earnings through maturity, the DCF targets are{' '}
            {SCENARIO_ORDER.map(name => `${name} $${pt.method.cycle_sensitivity!.targets[name].toFixed(0)}`).join(' · ')}.
            {' '}This sensitivity uses the same cash conversion, share counts and discount rate.
          </p>}
          <p>Scenario economics below compare revenue in the second forecast year with the first; margins cover that second year.</p>
          {SCENARIO_ORDER.map((name) => {
            const scenario = pt.scenarios?.[name];
            if (!scenario) return null;
            return <p key={name}>
              <strong style={{ textTransform: 'capitalize' }}>{name}</strong>
              {scenario.revenue_growth != null && <> · revenue growth {(scenario.revenue_growth * 100).toFixed(1)}%</>}
              {scenario.operating_margin != null && <> · operating margin {(scenario.operating_margin * 100).toFixed(1)}%</>}
              {basis === 'gaap' && !pt.method.market_model && scenario.w_dcf != null && <> · DCF weight {(scenario.w_dcf * 100).toFixed(0)}%</>}
            </p>;
          })}
          {(pt.method.comparable_anchor?.source || pt.method.comparable_anchor?.reason) &&
            <p>{pt.method.comparable_anchor.source} {pt.method.comparable_anchor.reason}</p>}
          {Boolean(pt.method.comparable_anchor?.constituents?.length) && <p>Peers: {pt.method.comparable_anchor?.constituents?.map((c) => `${c.ticker} ${c.pe.toFixed(1)}× (weight ${c.weight.toFixed(2)})`).join(' · ')}</p>}
          <p>Cash conversion: {pt.method.cash_conversion?.observed_conversion?.toFixed(2) ?? '—'}× · {pt.method.cash_conversion?.source} · {pt.method.cash_conversion?.start} to {pt.method.cash_conversion?.end}.</p>
          {pt.method.share_funding && <p>
            Stock compensation: {(pt.method.share_funding.stock_comp_ratio * 100).toFixed(1)}% of revenue · {pt.method.share_funding.source} · {pt.method.share_funding.start} to {pt.method.share_funding.end}.
            {' '}Buybacks needed to reach the modeled share count reduce distributable cash flow, priced at a constant ${pt.method.share_funding.reference_price.toFixed(2)} per share. {pt.method.share_funding.assumption}
          </p>}
          <p>{pt.method.period_note} Growth-duration and multiple adjustments are declared assumptions, not calibrated forecasts. {pt.method.market_model?.version === 'amzn-segments-1' ? 'The cash model includes debt service and uses' : 'The DCF assumes zero net borrowing and uses'} {pt.method.explicit_reinvestment ? 'projected operating cash and capex budgets' : 'historical cash conversion'}.</p>
          </>}
        </details>
      </div>
    </div>
  );
}

function SizingBlock({ sizing }: { sizing: NonNullable<Decision['position_sizing']> }) {
  const actionLabel: Record<string, string> = {
    accumulate: 'Accumulate',
    hold: 'Hold — no new capital',
    trim: 'Trim',
    exit: 'Exit',
  };
  const delta = sizing.delta_pct ?? 0;
  const isAdd = delta > 0.25;
  const isTrim = delta < -0.25;
  // Headline = the action against the current holding: +add / −trim, else the target weight.
  const headline = isAdd
    ? `+${delta.toFixed(1)}%`
    : isTrim
      ? `−${Math.abs(delta).toFixed(1)}%`
      : `${sizing.target_weight_pct.toFixed(1)}%`;
  const headColor = isAdd ? 'var(--color-pos-fg)' : isTrim ? 'var(--color-neg-fg)' : 'var(--color-ink-3)';
  return (
    <div className="decision-panel-section decision-sizing-block">
      <div className="decision-panel-headline">
        <span
          style={{
            fontSize: 'var(--text-micro, 10px)',
            letterSpacing: '.06em',
            textTransform: 'uppercase',
            fontWeight: 600,
            color: 'var(--color-ink-3)',
          }}
        >
          {isAdd ? 'Add' : isTrim ? 'Trim' : 'Position size'}
        </span>
        <span style={{ fontFamily: 'var(--font-mono)', fontSize: 22, fontWeight: 700, color: headColor }}>
          {headline}
        </span>
        <span style={{ fontSize: 'var(--text-caption, 11px)', color: 'var(--color-ink-3)' }}>
          {actionLabel[sizing.action] ?? sizing.action}
          {' · target '}{sizing.target_weight_pct.toFixed(1)}%
          {' · now '}{(sizing.current_weight_pct ?? 0).toFixed(1)}%
          {' · cap '}{sizing.max_weight_pct.toFixed(0)}%
        </span>
      </div>
      <p
        className="decision-sizing-rationale"
        style={{
          fontSize: 'var(--text-small, 12px)',
          lineHeight: 1.6,
          color: 'var(--color-ink-2)',
          margin: 0,
          fontFamily: 'var(--font-mono)',
          textWrap: 'pretty' as const,
        }}
      >
        {sizing.rationale}
      </p>
    </div>
  );
}
