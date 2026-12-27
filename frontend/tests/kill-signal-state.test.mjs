import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import ts from 'typescript';

const source = readFileSync(new URL('../src/components/detail/killSignalState.ts', import.meta.url), 'utf8');
const js = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const { signalDisplay, signalState } = await import('data:text/javascript;base64,' + Buffer.from(js).toString('base64'));

function display(status, verdict, severity) {
  return signalDisplay[signalState({ status, severity, evaluation: verdict ? { verdict } : null })];
}

test('threshold proximity, not severity, colors a signal', () => {
  assert.equal(display('active', 'approaching', 'medium').color, 'var(--color-threshold-near)');
  assert.equal(display('active', 'not_tripped', 'critical').color, 'var(--color-ink)');
  assert.equal(display('tripped', 'tripped', 'medium').color, 'var(--color-neg-fg)');
});

test('a flagged signal stays red and cannot also count as approaching', () => {
  for (const verdict of ['approaching', 'not_tripped', null]) {
    assert.equal(display('tripped', verdict), signalDisplay.tripped);
  }
});

test('missing, inconclusive or inconsistent readings are never labeled clear', () => {
  assert.equal(display('active', null).label, 'Not evaluated');
  assert.equal(display('active', 'undetermined').label, 'Inconclusive');
  assert.equal(display('active', 'tripped').label, 'Inconclusive');
});
