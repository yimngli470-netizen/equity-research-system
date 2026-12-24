export const pilotTickers = ['NOW', 'AMZN', 'MU', 'TSLA', 'FLEX'];
export const scenarios = ['bear', 'base', 'bull'] as const;
export type Scenario = (typeof scenarios)[number];

type Pair = { label: string; value: string };
type Values = { today: number; month_12: number; month_36: number };
export type CashPeriod = {
  end: string;
  revenue: number;
  ebit: number | null;
  capex: number | null;
  fcff: number;
};
export type Business = {
  name: string;
  rate: number;
  growth: number;
  roic: number;
  margin: number;
  gap: number;
  first_gap: string | null;
  shares: number;
  explicit: number;
  terminal: number;
  claims: number;
  annual: CashPeriod[];
  quarters: CashPeriod[];
};
export type OperatingCase = Values & {
  assumptions: Pair[];
  checks?: Pair[];
  legs: Business[];
  package?: { ex_parent: number; distributed: number; retained_value: number };
};
export type Replay = {
  author: 'astra' | 'opus';
  issued: string;
  target_date: string;
  target: number;
  near_date: string | null;
  near: number | null;
  near_independent: number | null;
  near_rebuilt: number | null;
  weighted: number;
  central: number;
  steps: { label: string; price: number; change: number }[];
  notes: string[];
};
type Archive = {
  close: number;
  house: {
    status: string;
    date: string | null;
    fair: number | null;
    target: number | null;
    target_date: string | null;
  };
  reports: Replay[];
  benchmarks: (Omit<Values, 'month_36'> & { label: string; month_36: number | null })[];
  reverse: string[];
};
export type PilotReview = {
  ticker: string;
  version: string;
  as_of: string;
  cases: Record<Scenario, OperatingCase>;
  grid: { rate: number; margin: number; price: number }[];
  stresses: { label: string; today: number; month_36: number; funded: boolean }[];
  notes: string[];
  sources: { label: string; url: string }[];
  archive: Archive | null;
  archive_status: 'unconfigured' | 'unavailable' | 'ready';
};
