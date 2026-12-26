// Run from frontend with node --test tests/latest-valuations.test.mjs.
import assert from 'node:assert/strict';
import { after, test } from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

// Use the application's TypeScript/JSX loader without opening a browser or listening on a port.
const vite = await createServer({
  server: { middlewareMode: true, hmr: false, watch: null },
  optimizeDeps: { noDiscovery: true },
});
after(() => vite.close());
const { LatestValuationsTable } = await vite.ssrLoadModule('/src/components/detail/LatestValuations.tsx');

const day = '2026-12-21', due = '2027-12-21', period = '2026-09-30';
const publication = { status: 'published', valuation_day: day, forecast_id: 11, blocked: false };
const brief = {
  ticker: 'NOW', day, period, target: 123, target_day: due, reference_only: false,
  house_publication: publication, independent: [],
};
const target = {
  as_of: day, price_target: 123, fair_value: 100, horizon_months: 12,
  method: { target_date: due, financial_end: period, status: 'ready', scenario_packet: { forecast_id: 11 } },
  scenarios: { base: { dcf_today: 95, dcf: 105 } },
  fundamental_value: { status: 'ready', version: 'fundamental-1', value: 85, as_of: day, period, target_date: due },
};
const decision = { ticker: 'NOW', date: day, price_target: target };

function render(snapshot, current = decision) {
  const html = renderToStaticMarkup(createElement(LatestValuationsTable, {
    ticker: 'NOW', decision: current, brief: snapshot, asOf: day, scenario: 'base',
    pilot: { today: 55, month_12: 60, month_36: 75 }, retry() {},
  }));
  assert.match(html, /Independent DCF/);
  assert.match(html, /\$55\.00/);
  return html;
}

function withheld(snapshot, current) {
  const html = render(snapshot, current);
  assert.doesNotMatch(html, /House DCF|\$(95|105|100|123|85)\.00/);
  return html;
}

test('same publication shows the DCF, weighted House prices and fundamental check together', () => {
  for (const snapshot of [brief, { ...brief, house_publication: undefined }]) {
    const html = render(snapshot);
    for (const price of [95, 105, 100, 123, 85]) assert.ok(html.includes('$' + price + '.00'));
  }
});

test('loading, missing, failed and pending briefings cannot reuse the previous decision', () => {
  assert.match(withheld(undefined), /Loading/);
  assert.match(withheld(null), /Briefing unavailable/);
  assert.match(withheld(brief, null), /Decision unavailable/);
  const later = { ...brief, day: '2026-12-22', target: null, reference_only: true };
  assert.match(withheld({ ...later, house_publication: { status: 'pending' } }), /Awaiting publication/);
  assert.match(withheld({ ...later, house_publication: { status: 'failed' } }), /Latest House run failed/);
  withheld({ ...later, house_publication: undefined, issue: 'Latest house run failed.' });
});

test('same-day replacement, filing differences, blocks and reference-only prices stay out', () => {
  for (const patch of [
    { target: 124 }, { target_day: '2027-12-22' }, { period: '2026-12-31' },
    { house_publication: { ...publication, valuation_day: '2026-12-20' } },
    { house_publication: { ...publication, forecast_id: 12 } },
    { house_publication: { ...publication, blocked: true } },
  ]) withheld({ ...brief, ...patch });
  assert.match(withheld({ ...brief, reference_only: true }), /Reference only/);
  withheld(brief, { ...decision, date: '2026-12-20' });
  withheld(brief, { ...decision, price_target: { ...target, as_of: '2026-12-20' } });
});

test('an unmatched fundamental period cannot leak a stale benchmark into a current House decision', () => {
  const check = { ...target.fundamental_value, period: '2026-06-30' };
  const html = render(brief, { ...decision, price_target: { ...target, fundamental_value: check } });
  assert.match(html, /\$123\.00/);
  assert.doesNotMatch(html, /\$85\.00/);
});

test('specialist prices show their own method and check without an industrial DCF', async () => {
  const { default: DecisionPanel } = await vite.ssrLoadModule('/src/components/detail/DecisionPanel.tsx');
  const { normalizeAgent } = await vite.ssrLoadModule('/src/components/detail/agentView.ts');
  for (const [ticker, primary, check] of [
    ['ASML', 'Normalized EUR earnings', 'Trailing margin sensitivity'],
    ['SOFI', 'Residual income', 'Steady-state P/B'],
  ]) {
    const method = { ...target.method, assignment: { primary, check }, selected: primary,
      scenario_packet: { specialist_id: 'reviewed', cases: { base: { driver: 'Base assumption' } } } };
    const pt = { ...target, price_at: 100, price_target: 123.45, fair_value: null, forecast_as_of: null,
      method, fundamental_value: null, probabilities: { bear: .2, base: .6, bull: .2, source: 'judge' },
      scenarios: { base: { blended: 123.45, check_price: 100.33, implied_forward_pe: 12.4, dcf: null } } };
    const current = { ...decision, ticker, price_target: pt, final_signal: 'HOLD', confidence: 'medium',
      reasoning: 'Investment view' };
    const html = renderToStaticMarkup(createElement(DecisionPanel, { decision: current }));
    for (const text of [primary, check, '$123.45', '$100.33', 'proxy EPS', 'Base assumption', period]) {
      assert.ok(html.includes(text), text);
    }
    assert.doesNotMatch(html, /DCF|GAAP P\/E|EBITDA|Segment sales|historical cash conversion|Forecast null/);
    const agent = normalizeAgent({ agent_type: 'valuation', report: { valuation_model: { method, status: 'verified' },
      target_price_range: { mid: 123.45 }, current_price: 100, valuation_verdict: 'unknown' } });
    assert.doesNotMatch(JSON.stringify(agent.valuation_tiles), /DCF|unknown/);
    const comparison = renderToStaticMarkup(createElement(LatestValuationsTable, {
      ticker, decision: current, brief: { ...brief, ticker, target: 123.45,
        house_publication: { ...publication, forecast_id: null, specialist_id: 'reviewed' } }, asOf: day, scenario: 'base',
      pilot: { today: 55, month_12: 60, month_36: 75 }, retry() {},
    }));
    assert.ok(comparison.includes(primary));
    assert.doesNotMatch(comparison, /House DCF|Weighted DCF|fundamental-1/);
  }
});

test('cash retained through the target date is distinct from the distribution DCF and historical P/E', async () => {
  const { default: DecisionPanel } = await vite.ssrLoadModule('/src/components/detail/DecisionPanel.tsx');
  const method = { ...target.method, selected: 'Cycle DCF plus retained cash', cycle_diagnostic: {
    eligible: false, observations: 24, last_price: '2024-12-20', realized_margin_range: [.04, .36],
    multiples: { full: 10.48, recent_four: 5.94 }, cases: { base: { aggregate_net_margin: .48, eps: 12 } },
  } };
  const scenario = { blended: 123.45, dcf: 110.10, implied_forward_pe: 11.6, multiple: null,
    retention: { assumed_annual_dividend: .60, retained_per_share: 13.35, price: 123.45 } };
  const pt = { ...target, price_at: 100, price_target: 123.45, forecast_as_of: day,
    method, fundamental_value: null, probabilities: { bear: .2, base: .6, bull: .2, source: 'judge' },
    scenarios: { base: scenario } };
  const current = { ...decision, ticker: 'MU', price_target: pt, final_signal: 'HOLD', confidence: 'medium',
    reasoning: 'Investment view' };
  const html = renderToStaticMarkup(createElement(DecisionPanel, { decision: current }));
  for (const text of ['Retained cash per share', '$13.35', '$110.10', '$123.45', '$0.60', 'P/E sensitivity only',
    '10.48×', '5.94×', '48.0%', 'zero weight']) assert.ok(html.includes(text), text);
  assert.doesNotMatch(html, /Multiple value|EBITDA|Segment sales/);
});
