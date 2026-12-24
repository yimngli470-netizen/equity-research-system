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
