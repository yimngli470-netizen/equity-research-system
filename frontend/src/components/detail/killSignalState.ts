import type { KillSignal, KillVerdict } from '../../api/client';

export const signalDisplay = {
  tripped: { label: 'Flagged', color: 'var(--color-neg-fg)' },
  approaching: { label: 'Near threshold', color: 'var(--color-threshold-near)' },
  not_tripped: { label: 'Clear', color: 'var(--color-ink)' },
  undetermined: { label: 'Inconclusive', color: 'var(--color-ink-2)' },
  unevaluated: { label: 'Not evaluated', color: 'var(--color-ink-2)' },
} satisfies Record<KillVerdict | 'unevaluated', { label: string; color: string }>;

// The API's flagged bucket persists until resolved. Severity measures the
// consequence of a breach, not how close the signal is to its threshold.
export function signalState(row: Pick<KillSignal, 'status' | 'evaluation'>): keyof typeof signalDisplay {
  if (row.status === 'tripped') return 'tripped';
  const verdict = row.evaluation?.verdict;
  if (!verdict) return 'unevaluated';
  return verdict === 'tripped' ? 'undetermined' : verdict;
}
