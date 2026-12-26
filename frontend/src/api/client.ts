import type { PilotReview } from './independent';

export type AssessmentAuthor = 'opus' | 'astra' | 'house' | 'opus_panel' | 'opus_12m';

export interface AssessmentReportSummary {
  house_view?: HouseView | null;
  id: string;
  author: AssessmentAuthor;
  status: 'published' | 'failed';
  attempt: number;
  verdict: string | null;
  model: string | null;
  event_at: string;
}

export interface AssessmentRunSummary {
  id: string;
  ticker: string;
  origin: 'archived_vintage' | 'company_pipeline' | 'batch_pipeline';
  house_only?: boolean;
  as_of: string;
  event_at: string;
  reports: AssessmentReportSummary[];
}

export type AssessmentStatus = Record<'opus' | 'astra', 'pending' | 'published' | 'failed' | 'not_requested'>;

// getRandomValues works on the laptop's HTTP LAN origin as well as localhost.
export function newRequestId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, v => v.toString(16).padStart(2, '0')).join('');
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-');
}

export type ValuationNotice = {
  earnings?: { base: number; bear: number; bull: number; eps: number; pe: number; due: string };
  title: string; reason: string; action: string; evidence?: string | null; detail?: string | null;
};

type PricingPath = 'unchanged' | 'halfway' | 'house';
type PathValues = Record<PricingPath, number>;

export interface MarketOutlookData {
  version: string;
  role: 'research_only';
  ticker: string;
  forecast_id: number;
  as_of: string;
  price_date: string;
  reference: number;
  current_eps: number;
  current_pe: number;
  rates: PathValues;
  growth: number;
  explicit_end: string;
  terminal_fraction: number;
  horizons: {
    months: number;
    date: string;
    earnings_through: string;
    cases: Record<'bear' | 'base' | 'bull', {
      eps: number;
      weight: number;
      prices: PathValues;
      forward_pe: PathValues;
    }>;
    weighted: PathValues;
    break_even_rate: number;
    flat_price_pe: number;
    constant_pe_price: number;
  }[];
}

export interface AssessmentBody {
  market_outlook?: MarketOutlookData;
  scenario_calculation?: {status: 'invalid'; reason: string} | {
    status: 'calculated'; basis: 'weighted' | 'discretionary'; weighted_usd: number;
    reported_usd?: number|null; cases: {name: string; probability_pct: number; price_usd: number}[];
  };
  status?: string;
  outlook_12m?: { date: string; target_usd: number|null; stance: string; driver: string };
  report_markdown?: string;
  sources?: string[];
  web_tool_calls?: number;
  targets?: { date: string; usd: number }[];
  parameters?: Record<string, { premise?: string; milestone?: string; falsifier?: string }>;
  valuation?: { parameters?: AssessmentBody['parameters'] };
  original_verdict?: { thesis?: string; valuation?: string; revisit?: string };
  combined_release_markdown?: string;
  error?: string;
}

export type ConditionalForecast = {
  date:string; usd:number; low:number; high:number; confidence:'low'|'moderate';
  kind:'market'|'valuation'; method:string; condition:string; reason:string; check:string|null;
  price_at:number; price_date:string; source:'issued'|'reconstructed';
};

export interface AssessmentRunDetail extends AssessmentRunSummary {
  differences?: string[];
  evidence: Record<string, unknown>;
  reports: (AssessmentReportSummary & {
    body: AssessmentBody;
    valuation_notice?: ValuationNotice | null;
    conditional_forecast?: ConditionalForecast | null;
  })[];
}

const API_BASE = '/api';

// A single ticker's full analysis can legitimately take several minutes (an Opus run), so this is
// generous — its job is only to ensure a dropped/stuck connection eventually REJECTS instead of
// hanging forever (the failure mode that silently stalled the old client-side Run All).
const REQUEST_TIMEOUT_MS = 15 * 60 * 1000;
// The full House chain runs sequentially. Its final judge may still be working
// after 15 minutes. Keep the request alive so scoring and publication can run.
const ANALYSIS_TIMEOUT_MS = 60 * 60 * 1000;

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
    signal: options?.signal ?? AbortSignal.timeout(REQUEST_TIMEOUT_MS),
  });
  if (!res.ok) {
    const error = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(error.detail || `Request failed: ${res.status}`);
  }
  if (res.status === 204) return undefined as T;
  return res.json();
}

export interface Stock {
  ticker: string;
  name: string;
  sector: string | null;
  industry: string | null;
  added_date: string;
  active: boolean;
  archetype: string | null;
  latest_price: number | null;
  price_date?: string | null;
  price_change_pct: number | null;
}

export interface ScreenRank {
  ticker: string;
  archetype: string | null;
  composite_score: number;
  signal: string;
  rank: number;
  total: number;
  archetype_rank: number;
  archetype_total: number;
}

export interface DailyPrice {
  date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  adj_close: number;
  volume: number;
}

export interface StockScore {
  ticker: string;
  date: string;
  growth_score: number;
  profitability_score: number;
  valuation_score: number;
  momentum_score: number;
  sentiment_score: number;
  risk_score: number;
  event_score: number;
  composite_score: number;
  signal: string;
  archetype: string | null;
  weights: Record<string, number> | null;
}

export interface AnalysisReport {
  id: number;
  ticker: string;
  agent_type: string;
  run_date: string;
  report: Record<string, unknown>;
  version: number;
  created_at: string;
}

export interface RiskFlag {
  level: string;
  rule: string;
  category: string;
  message: string;
}

export interface HouseView {
  ownership: 'Positive' | 'Neutral' | 'Negative' | null;
  entry: 'Eligible' | 'Wait' | 'Deferred' | 'Avoid';
  review: 'adjusted_eps' | 'financial_reconciliation' | 'method_disagreement' | 'valuation' | null;
  label: string;
}

export interface Decision {
  house_view?: HouseView | null;
  ticker: string;
  date: string;
  created_at: string | null;  // full run timestamp; `date` is date-only
  raw_signal: string;
  raw_composite: number;
  final_signal: string;
  confidence: string;
  risk_flags: RiskFlag[];
  reasoning: string;
  scores: Record<string, number>;
  judge_leaning: string | null;
  judge_conviction: number | null;
  position_sizing: PositionSizing | null;
  price_target: PriceTargetInfo | null;
}

export interface EventProbabilityReport {
  n_primary_submissions: number;
  n_scored: number;
  n_unique_events: number;
  n_event_clusters: number;
  by_forecaster: Record<string, {
    n_registered: number; n_scored: number; n_abstained: number;
    brier: number | null; log_loss: number | null; log_loss_infinite: boolean;
  }>;
  note: string;
}

export interface ResearchNote {
  ticker: string;
  as_of: string;
  note_md: string;
  changes: string[] | null;
}

export interface ReverseDcfTest {
  as_of:string; price:number; year_three_income:number; mature_income:number; end:string; years:number;
  rate:number; stable_growth:number; required_growth:number|null; terminal_share:number; present_value:number;
}

type SoftwareCases<T> = Record<'bear' | 'base' | 'bull', T & {
  primary: number; check: number; shares: number;
  first_gross_profit: number; gross_profit: number; gross_multiple: number;
}>;

export type SoftwareMarket = {
  spot: number; quote_date: string; opening_debt: number; opening_shares: number;
  primary_label: string; check_label: string;
} & ({
  version: 'msft-operating-1';
  cases: SoftwareCases<{ first_eps: number; eps: number; pe: number }>;
} | {
  version: 'now-cash-1';
  cases: SoftwareCases<{ first_ocf: number; ocf: number; cash_multiple: number }>;
});

export type FundamentalValue = { status: 'unavailable'; reason: string } | {
  status: 'ready'; version: string; reconstructed: boolean;
  as_of: string; period: string; source: string; target_date: string;
  value: number; upside: number; low: number; high: number;
  // USD millions and millions of shares. All rates are fractions.
  multiple: number; nopat: number; opening_debt: number; first_cash: number; net_debt: number; shares: number;
  revenue_growth: number; operating_margin: number; tax_rate: number;
  discount_rate: number; starting_growth: number; terminal_growth: number;
  fade_years: number; terminal_share: number;
  sales_to_capital: number; incremental_return: number; latest_return: number | null;
  history_periods: string[]; history_growth: number; history_margin: number; risk_reason: string;
};

export interface PriceTargetInfo {
  fundamental_value?: FundamentalValue | null;
  market_outlook?: MarketOutlookData;
  pricing_test?: {
    role: "sensitivity_only"; price_date: string; first_eps: number; next_eps: number;
    current_pe: number; flat_price_pe: number; base_dcf_pe: number; same_pe_price: number;
    peer: {count: number; largest: string; yield_share: number} | null;
  };
  model_trial?: NonNullable<PriceTargetInfo["reference_check"]>["outlook"];
  reference_check?: {
    title: string; through?: string; summary: string; detail?: string; sources?: string[]; outlook_issue?:string;
    outlook?: {model:string; as_of:string; through:string; latest_close:string; historical:boolean; rationale:string;
      cases: Record<'bear'|'base'|'bull', {price:number; driver:string; detail:string}>};
  } | null;
  notice?: ValuationNotice | null;
  as_of: string;
  forecast_as_of: string | null;
  price_at: number | null;
  fair_value: number | null;
  price_target: number | null;
  horizon_months: number;
  upside: number | null;
  probabilities: Record<string, number | string>;
  // Per-scenario legs: the DCF value vs the multiple value (the spread = the expectations gap).
  // Operating cash-conversion variants present when an operating DCF was computed.
  scenarios?: Record<string, {
    dcf: number | null; dcf_today?: number | null; check_price?: number; multiple: number | null; blended: number | null;
    retention?: { assumed_annual_dividend: number; retained_per_share: number; price: number };
    implied_forward_pe?: number | null; eps_at_horizon?: number | null; multiple_pe?: number | null; w_dcf?: number;
    revenue_growth?: number; operating_margin?: number;
    dcf_operating?: number | null; multiple_operating?: number | null; blended_operating?: number | null;
  }>;
  // Dual-basis price targets — GAAP vs operating cash-conversion sensitivity. Toggle in the UI.
  modes?: Record<string, { fair_value: number | null; price_target: number | null; upside: number | null }> | null;
  method: {
    financial_end?: string | null;
    scenario_packet?: {
      forecast_id?: number | null;
      specialist_id?: string;
      cases?: Record<string, { driver?: string; detail?: string }>;
    } | null;
    version?: string;
    status?: 'ready' | 'unavailable' | 'refresh_required' | 'review_required';
    issues?: string[];
    warnings?: string[];
    target_date?: string;
    selected?: string;
    assignment?: {primary:string; check:string; driver:string; profile:string};
    operating_check?: {
      version:string; normalized_tax:number; price:number; pe:number; first_eps:number;
      second_eps:Record<string,number>; basis:string;
    };
    disagreement?: {message:string; low:number; high:number; reference:number; check?:{explanation:string[]}};
    explicit_reinvestment?:boolean;
    cash_plan?: {
      first_quarters: { base?: { end:string; operating:number; capex:number } };
      guidance: { capex_margin?: { year:number; annual:number; ytd:number; remaining:number; source:string } };
      seasonal: string[];
    };
    financing?: {
      policy: { access:number; securities:number; interest:number };
      cases: { base?: { available:number; note:number; draws:number; interest_and_coupons:number; repaid:number } };
    };
    earnings_start?: string;
    earnings_end?: string;
    price_date?: string;
    street_as_of?: string;
    policy?: { maturity_year: number; rationale: string; source: string };
    reverse_dcf?: ReverseDcfTest;
    market_model?: SoftwareMarket | {
      spot: number; quote_date: string;
    } & ({
      version: 'amzn-segments-1'; operating_cash_margin: number;
      sales: {factors: {bear: number; bull: number}};
      cases: Record<string, {primary: number; check: number; required_margins: Record<string, number>}>;
    } | {
      version: 'amat-equipment-1';
      sales: {base: number}; earnings: {base: number};
      cases: Record<string, {primary: number; check: number; sales: number; operating_income: number}>;
    } | {
      version: 'etn-cash-1' | 'etn-cycle-2'; cash: {median: number}; current_multiple: number;
      cases: Record<string, {primary: number; check: number; operating_cash: number; capex: number;
        no_rerating: number; split_sensitivity: number; post_disposal?: number; post_disposal_check?: number}>;
    } | {
      version: 'googl-operating-1'; external_equity?: boolean; needs_corporate_bonds?: boolean; capital_conflict: boolean; operating_cash_margin: number;
      filed_sales: number; filed_fcf: number;
      cash: {median: number; factors: {bear: number; bull: number}};
      earnings: {median: number};
      cases: Record<string, {primary: number; check: number; operating_cash: number; capex: number;
        shares: number; ebitda: number; net_debt: number; fy2027_capex: number; after_depreciation?: number;
        new_capital?: number; new_shares?: number; issue_price?: number | null}>;
    } | {
      version: 'nvda-operating-2';
      pe: number; first_eps: number; gross_multiple: number;
      trailing_gross_multiple: number; median_gross_multiple: number;
      cases: Record<'bear' | 'base' | 'bull', {
        primary: number; check: number; pe: number; eps: number;
        gross_multiple: number; gross_profit: number; shares: number; net_debt: number;
        unchanged_pe_price: number;
      }>;
    });
    cash_stress?: {
      retrospective?:boolean;
      low:number; high:number; crosses_price:boolean; blocked:number;
      tests:{test:string; target:number|null; rate:number; conversion?:number; blocked?:string}[];
      history:{window:string;end:string;conversion:number|null}[];
    };
    cycle_sensitivity?: { normalized_income_today: number; targets: Record<string, number> };
    cycle_diagnostic?: {
      eligible: boolean; observations: number; last_price: string; realized_margin_range: [number, number];
      multiples: { full: number; recent_four: number };
      cases: Record<'bear' | 'base' | 'bull', { aggregate_net_margin: number; eps: number }>;
    };
    comparable_anchor?: { source: string; reason?: string; constituents?: { ticker: string; pe: number; weight: number; forecast_as_of: string }[] };
    cash_conversion?: { observed_conversion?: number; source?: string; start?: string; end?: string };
    share_funding?: {
      stock_comp_ratio: number;
      reference_price: number;
      source: string;
      start: string;
      end: string;
      assumption: string;
    };
    period_note?: string;
    w_dcf?: number;
    multiple_basis?: string;
    terminal_growth?: number;
    earnings_basis: string;
    // Cyclicals only: our NTM EPS × market fwd P/E — the street's method on OUR earnings.
    forward_multiple_check?: { value: number; ntm_eps: number; fwd_pe: number; note: string } | null;
  };
  wacc: Record<string, number | string>;
  street_target_mean: number | null;
}

export interface PositionSizing {
  action: string;               // accumulate | hold | trim | exit
  target_weight_pct: number;
  current_weight_pct: number;   // what you hold today (6.2)
  delta_pct: number;            // target − current: +add / −trim
  max_weight_pct: number;
  tier: string;                 // none | starter | half | full | max
  multipliers: Record<string, number>;
  rationale: string;
}

export interface BookPosition {
  ticker: string;
  name: string | null;
  sector: string | null;
  archetype: string | null;
  shares: number;
  cost_basis: number | null;
  last_price: number | null;
  market_value: number | null;
  weight: number | null;
  unrealized_pnl: number | null;
  unrealized_pnl_pct: number | null;
  beta: number | null;
  opened_date: string | null;
  notes: string | null;
}

export interface Book {
  alerts?: {tripped: string[]; approaching: string[]};
  risk?: {issue: string; basis?: undefined} | {
    issue?: string; basis: 'shares' | 'estimated'; start?: string; end?: string;
    top: string[]; top_weight: number; shock: number; single_shock: number;
    sector_weights: Record<string, number>; mix: number; benchmark: number; gap?: number;
    pairs?: {a: string; b: string; weight: number; corr: number}[];
  };
  positions: BookPosition[];
  cash: number;
  total_invested: number;
  total_book: number;
  cash_pct: number;
  n_positions: number;
  sector_weights: Record<string, number>;
  portfolio_beta: number | null;
  top_correlations: { a: string; b: string; corr: number }[];
  total_unrealized_pnl: number | null;
  as_of: string | null;
}

export interface ScreenRow {
  ticker: string;
  name: string;
  sector: string | null;
  archetype: string | null;
  archetype_source: string | null;   // "rules" (provisional) | "llm" (confirmed)
  coverage_tier: string;             // "universe" | "watchlist"
  composite_score: number;
  signal: string;
  as_of: string;
  rank: number;
  total: number;
  archetype_rank: number;
  archetype_total: number;
}

export interface UniverseStatus {
  total_names: number;
  watchlist: number;
  universe: number;
  scored: number;
  constituents_as_of: string | null;
  refresh_job: {
    running: boolean;
    started_at: string | null;
    finished_at: string | null;
    summary: Record<string, number | string> | null;
    error_count?: number;
  };
  promotions: Record<string, { running: boolean; started_at: string | null; finished_at: string | null }>;
}

export interface IngestionResult {
  ticker: string;
  prices: number;
  financials: number;
  valuation: boolean;
  news: number;
  transcripts: number;
  earnings_surprises: number;
  analyst_estimates: number;
  errors: string[];
  warnings: string[];
}

export interface RunAllOutcome {
  ticker: string;
  ok: boolean;
  error?: string | null;
  usage_limited?: boolean;
}

export interface RunAllStatus {
  running: boolean;
  total: number;
  started_at: string | null;
  finished_at: string | null;
  in_flight: string[];
  done: RunAllOutcome[];
  done_count: number;
  stopped_reason: string | null; // "usage_limit" when the run halted early
}

export interface AnalysisRunResult {
  ticker: string;
  ingestion: IngestionResult | null;
  results: {
    agent_type: string;
    success: boolean;
    cached: boolean;
    error?: string | null;
    usage_limited?: boolean;
  }[];
  all_succeeded: boolean;
}

export interface ValuationResponse {
  ticker: string;
  date: string;
  forward_pe: number | null;
  trailing_pe: number | null;
  peg_ratio: number | null;
  price_to_sales: number | null;
  price_to_book: number | null;
  ev_to_revenue: number | null;
  ev_to_ebitda: number | null;
  trailing_eps: number | null;
  forward_eps: number | null;
  earnings_growth: number | null;
  revenue_growth: number | null;
  gross_margins: number | null;
  operating_margins: number | null;
  profit_margins: number | null;
  market_cap: number | null;
  enterprise_value: number | null;
  shares_outstanding: number | null;
}

export interface IrDiscoveryResult {
  status: 'ok' | 'needs_attention';
  ir_url: string | null;
  strategy_type: string | null;
  strategy_pattern: string | null;
  artifact_type: string | null;
  sample_url: string | null;
  sample_chars: number;
  confidence: string | null;
  message: string;
}


// ─── Kill signals ──────────────────────────────────────────────────────────
// Standing per-stock list of what would break the thesis. Distinct from the judge's per-run
// kill_criteria (immutable, graded): the judge feeds proposals in here as `candidate` rows and
// the user accepts / edits / dismisses them.
export type KillSignalStatus = 'candidate' | 'active' | 'tripped' | 'dismissed';
export type KillSignalSeverity = 'critical' | 'high' | 'medium';

export type KillVerdict = 'tripped' | 'approaching' | 'not_tripped' | 'undetermined';

/** The evaluator's verdict for the most recent reported quarter. Written automatically by
 *  kill_signals/evaluator.py during ingest — a `tripped` verdict is what flips the signal's
 *  status, so this is the audit trail behind a red row. */
export interface KillSignalEvaluation {
  verdict: KillVerdict;
  period_end_date: string | null;
  evidence_quote: string | null;
  reasoning: string | null;
  source: string | null;
  source_url: string | null;
}

export interface KillSignal {
  id: number;
  ticker: string;
  signal: string;
  rationale: string | null;
  source: 'llm' | 'manual' | 'judge';
  severity: KillSignalSeverity;
  status: KillSignalStatus;
  by_date: string | null;
  origin_as_of: string | null;
  tripped_on: string | null;
  tripped_note: string | null;
  created_at: string | null;
  evaluation: KillSignalEvaluation | null;
}

export interface KillSignalBuckets {
  ticker: string;
  active: KillSignal[];
  tripped: KillSignal[];
  candidates: KillSignal[];
  dismissed: KillSignal[];
}


// ─── Post-earnings staleness ───────────────────────────────────────────────
// Notification only: the pull model is intact and nothing here triggers an LLM call. `stale`
// means the company reported (or a new transcript landed) since the earnings agent last ran.
export interface EarningsAlert {
  ticker: string;
  stale: boolean;
  severity: 'reported' | 'transcript' | 'ok';
  reason: string;
  latest_period: string | null;
  analyzed_period: string | null;
  last_run: string | null;
  latest_transcript: string | null;
}

const assessmentPath = (ticker: string) => `/independent-assessments/${encodeURIComponent(ticker)}/runs`;

export const api = {
  assessmentHistory: {
    start: (ticker: string, requestId: string) => request<AssessmentRunSummary>(assessmentPath(ticker), {
      method: 'POST', body: JSON.stringify({ request_id: requestId }),
    }),
    failHouse: (ticker: string, id: string, error: string, limited: boolean) =>
      request<{recorded:boolean}>(`${assessmentPath(ticker)}/${id}/house-failure`, {
        method: 'POST', body: JSON.stringify({error: error.slice(0,700), limited}),
      }),
    status: (ticker: string, id: string) => request<AssessmentStatus>(`${assessmentPath(ticker)}/${id}/status`),
    list: (ticker: string, offset: number, limit: number) =>
      request<AssessmentRunSummary[]>(`${assessmentPath(ticker)}?offset=${offset}&limit=${limit}`),
    run: (ticker: string, id: string) => request<AssessmentRunDetail>(`${assessmentPath(ticker)}/${id}`),
    evidenceUrl: (ticker: string, id: string, report: string) =>
      `${API_BASE}${assessmentPath(ticker)}/${id}/reports/${report}/evidence`,
  },
  stocks: {
    list: () => request<Stock[]>('/stocks/'),
    get: (ticker: string) => request<Stock>(`/stocks/${ticker}`),
    add: (data: { ticker: string; name: string; sector?: string; industry?: string; ir_url?: string }) =>
      request<Stock>('/stocks/', { method: 'POST', body: JSON.stringify(data) }),
    discoverIr: (data: { ticker: string; seed_url: string; name?: string }) =>
      request<IrDiscoveryResult>('/stocks/discover-ir', {
        method: 'POST',
        body: JSON.stringify(data),
      }),
    remove: (ticker: string) => request<void>(`/stocks/${ticker}`, { method: 'DELETE' }),
    independent: (ticker: string, signal: AbortSignal) =>
      request<PilotReview>(`/stocks/${encodeURIComponent(ticker)}/independent-valuation`, { signal, cache: 'no-store' }),
    valuation: (ticker: string) =>
      request<ValuationResponse | null>(`/stocks/${ticker}/valuation`),
  },
  prices: {
    get: (ticker: string, limit = 252) =>
      request<DailyPrice[]>(`/stocks/${ticker}/prices?limit=${limit}`),
  },
  scores: {
    list: (ticker: string) => request<StockScore[]>(`/stocks/${ticker}/scores`),
    latest: (ticker: string) => request<StockScore | null>(`/stocks/${ticker}/scores/latest`),
  },
  analysis: {
    list: (ticker: string, agentType?: string) => {
      const params = agentType ? `?agent_type=${agentType}` : '';
      return request<AnalysisReport[]>(`/stocks/${ticker}/analysis${params}`);
    },
    run: (
      ticker: string,
      options: {
        force?: boolean;
        // 'smart' re-runs an agent only when its inputs changed (new filing/transcript/estimates/
        // material news) — quiet-day pipeline runs cost ~0 LLM calls.
        mode?: 'smart' | 'force' | 'cache';
        ingestFirst?: boolean;
        agentTypes?: string[];
      } = {},
    ) =>
      request<AnalysisRunResult>('/analysis/run', {
        method: 'POST',
        signal: AbortSignal.timeout(ANALYSIS_TIMEOUT_MS),
        body: JSON.stringify({
          ticker,
          force: options.force ?? false,
          mode: options.mode,
          ingest_first: options.ingestFirst ?? true,
          agent_types: options.agentTypes,
        }),
      }),
  },
  scoring: {
    run: (ticker: string, weights?: Record<string, number>) =>
      request<{
        ticker: string;
        date: string;
        growth_score: number;
        profitability_score: number;
        valuation_score: number;
        momentum_score: number;
        sentiment_score: number;
        risk_score: number;
        event_score: number;
        composite_score: number;
        signal: string;
        feature_count: number;
      }>('/scoring/run', {
        method: 'POST',
        body: JSON.stringify({ ticker, weights }),
      }),
    weights: () =>
      request<{
        weights: Record<string, number>;
        thresholds: Record<string, number>;
      }>('/scoring/weights'),
    screen: () => request<ScreenRank[]>('/scoring/screen'),
    features: (ticker: string) =>
      request<{ feature_name: string; feature_value: number; category: string }[]>(
        `/scoring/features/${ticker}`
      ),
  },
  decision: {
    run: (ticker: string, run_id?: string) =>
      request<Decision>('/decision/run', {
        method: 'POST',
        body: JSON.stringify({ ticker, run_id }),
      }),
    latest: (ticker: string) => request<Decision | null>(`/decision/${ticker}/latest`),
  },
  universe: {
    screen: (opts: { archetype?: string; tier?: string; limit?: number } = {}) => {
      const p = new URLSearchParams();
      if (opts.archetype) p.set('archetype', opts.archetype);
      if (opts.tier) p.set('tier', opts.tier);
      if (opts.limit) p.set('limit', String(opts.limit));
      const qs = p.toString();
      return request<ScreenRow[]>(`/universe/screen${qs ? `?${qs}` : ''}`);
    },
    status: () => request<UniverseStatus>('/universe/status'),
    refresh: (body: { refresh_constituents?: boolean; skip_fresh_days?: number; max_names?: number } = {}) =>
      request<{ status: string; note: string }>('/universe/refresh', {
        method: 'POST',
        body: JSON.stringify(body),
      }),
    promote: (ticker: string) =>
      request<{ status: string; ticker: string; note: string }>(`/universe/promote/${ticker}`, {
        method: 'POST',
      }),
  },
  portfolio: {
    book: () => request<Book>('/portfolio/book'),
    upsertPosition: (
      ticker: string,
      body: { shares: number; cost_basis?: number | null; opened_date?: string | null; notes?: string | null },
    ) =>
      request<{ ticker: string; removed?: boolean }>(`/portfolio/positions/${ticker}`, {
        method: 'PUT',
        body: JSON.stringify(body),
      }),
    deletePosition: (ticker: string) =>
      request<{ ticker: string; removed: boolean }>(`/portfolio/positions/${ticker}`, { method: 'DELETE' }),
    setCash: (cash: number) =>
      request<{ cash: number }>('/portfolio/cash', { method: 'PUT', body: JSON.stringify({ cash }) }),
  },
  notes: {
    latest: (ticker: string) => request<ResearchNote | null>(`/notes/${ticker}/latest`),
    build: (ticker: string) =>
      request<ResearchNote>('/notes/build', {
        method: 'POST',
        body: JSON.stringify({ ticker }),
      }),
  },
  ingestion: {
    run: (tickers?: string[]) =>
      request<IngestionResult[]>('/ingestion/run', {
        method: 'POST',
        body: JSON.stringify({ tickers }),
      }),
  },
  pipeline: {
    // Start a server-side Run All over every active ticker (bounded pool, runs in the backend so it
    // survives the browser). No-op if one is already running — returns the live state either way.
    runAll: (concurrency?: number) =>
      request<RunAllStatus>('/pipeline/run-all', {
        method: 'POST',
        body: JSON.stringify({concurrency,request_id:newRequestId()}),
      }),
    runAllStatus: () => request<RunAllStatus>('/pipeline/run-all/status'),
  },
  earningsAlerts: () => request<EarningsAlert[]>('/stocks/earnings-alerts'),
  killSignals: {
    list: (ticker: string, includeDismissed = false) =>
      request<KillSignalBuckets>(
        `/kill-signals/${ticker}${includeDismissed ? '?include_dismissed=true' : ''}`,
      ),
    add: (ticker: string, body: { signal: string; rationale?: string | null; severity?: KillSignalSeverity }) =>
      request<KillSignal>(`/kill-signals/${ticker}`, { method: 'POST', body: JSON.stringify(body) }),
    update: (
      id: number,
      body: Partial<Pick<KillSignal, 'signal' | 'rationale' | 'severity' | 'status' | 'by_date' | 'tripped_note'>>,
    ) => request<KillSignal>(`/kill-signals/id/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
    // Hard-delete. For a JUDGE proposal prefer update({status:'dismissed'}) — a deleted candidate
    // is re-offered by the next judge run, a dismissed one is not.
    remove: (id: number) => request<void>(`/kill-signals/id/${id}`, { method: 'DELETE' }),
    evaluate: (ticker: string, force = false) =>
      request<{ ticker: string; evaluated: number }>(
        `/kill-signals/${ticker}/evaluate${force ? '?force=true' : ''}`,
        { method: 'POST' },
      ),
    generate: (ticker: string, force = false) =>
      request<{ ticker: string; status: string; added: number }>(
        `/kill-signals/${ticker}/generate${force ? '?force=true' : ''}`,
        { method: 'POST' },
      ),
  },
  health: () => request<{ status: string; env: string }>('/health'),
};
