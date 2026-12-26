import type { ScreenRow } from '../api/client';

export type ScreenEntry = ScreenRow & {
  screen_note?: string | null;
  close_day?: string | null;
  checked_on?: string;
  active?: boolean;
};

export function marketDay() {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit',
  }).formatToParts(new Date());
  return ['year', 'month', 'day'].map(key => parts.find(p => p.type === key)?.value).join('-');
}

export function archiveReason(row: ScreenEntry, today: string) {
  if (row.checked_on !== today || row.screen_note === undefined) return 'Freshness unverified';
  if (row.screen_note) return row.screen_note;
  if (!row.close_day || !row.as_of || row.close_day > row.as_of || row.as_of > today) return 'Check price and score dates';
  if (!Number.isFinite(row.composite_score)) return 'Score unavailable';
  return null;
}

export function promotable(row: ScreenEntry, today: string) {
  return row.active === false && row.coverage_tier === 'universe' && !archiveReason(row, today);
}

export function splitScreen(rows: ScreenEntry[], today: string) {
  const current: ScreenEntry[] = [], archive: ScreenEntry[] = [];
  for (const row of rows) {
    (archiveReason(row, today) ? archive : current).push(row);
  }
  // The legacy API rank includes archived scores. Never use it for order,
  // position or peer counts in the current comparison.
  current.sort((a, b) => b.composite_score - a.composite_score || a.ticker.localeCompare(b.ticker));
  archive.sort((a, b) => a.ticker.localeCompare(b.ticker));
  return { current, archive };
}
