import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import ts from 'typescript';

// Node 20 CI cannot import .ts. This pure helper has only erased type imports.
const source = readFileSync(new URL('../src/pages/universeScreen.ts', import.meta.url), 'utf8');
const js = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const { splitScreen, promotable } = await import('data:text/javascript;base64,' + Buffer.from(js).toString('base64'));

const day = '2026-12-22';
const row = {ticker:'AA', active:false, coverage_tier:'universe', as_of:day, checked_on:day,
  close_day:'2026-12-21', screen_note:null, composite_score:.5, rank:99};

test('stale and legacy entries are alphabetical even when their old rank led the screen', () => {
  const rows = [row, {...row, ticker:'ZZ', screen_note:'Missing filing', composite_score:.97, rank:1},
    {...row, ticker:'AB', screen_note:undefined, composite_score:.1, rank:123},
    {...row, ticker:'CC', composite_score:.6, rank:120}];
  const split = splitScreen(rows, day);
  assert.deepEqual(split.current.map(r => r.ticker), ['CC','AA']);
  assert.deepEqual(split.archive.map(r => r.ticker), ['AB','ZZ']);
  assert.ok(split.archive.every(r => !promotable(r, day)));
  assert.deepEqual(rows.map(r => r.ticker), ['AA','ZZ','AB','CC']);
});

test('promotion needs a current checked, uncovered row', () => {
  assert.ok(promotable(row, day));
  for (const patch of [{active:true},{active:undefined},{coverage_tier:'watchlist'},
    {close_day:null},{checked_on:'2026-12-21'},{as_of:'2026-12-23'},{composite_score:NaN}]) {
    assert.ok(!promotable({...row, ...patch}, day));
  }
});
