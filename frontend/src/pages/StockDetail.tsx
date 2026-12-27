import { CompanyBrief } from './Reading';
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { Link, useParams, useNavigate, useSearchParams } from 'react-router-dom';
import { pilotTickers } from '../api/independent';
import { api } from '../api/client';
import type {
  AnalysisReport,
  KillSignalBuckets,
  Decision,
  ScreenRank,
  Stock,
  StockScore,
  ValuationResponse,
} from '../api/client';
import AgentLayoutToggle from '../components/detail/AgentLayoutToggle';
import AgentReports, { type AgentLayout } from '../components/detail/AgentReports';
import ResearchBrief, { ScenarioTest } from '../components/detail/ResearchBrief';
import ValuationHistory from '../components/detail/ValuationHistory';
import DecisionPanel from '../components/detail/DecisionPanel';
import AssessmentHistory from '../components/detail/AssessmentHistory';
import DetailHeader from '../components/detail/DetailHeader';
import FinancialsTable from '../components/detail/FinancialsTable';
import PriceChart from '../components/detail/PriceChart';
import ResearchNotePanel from '../components/detail/ResearchNotePanel';
import RiskFlagsPanel from '../components/detail/RiskFlagsPanel';
import { signalDisplay, signalState } from '../components/detail/killSignalState';
import KillSignalsPanel from '../components/detail/KillSignalsPanel';
import ScoreBreakdownPanel from '../components/detail/ScoreBreakdownPanel';
import ScreenRankBar from '../components/detail/ScreenRankBar';
import ErrorBoundary from '../components/primitives/ErrorBoundary';
import SectionHeader from '../components/primitives/SectionHeader';
import { normalizeAgent } from '../components/detail/agentView';
import { runPipeline, usePipelineState } from '../state/pipelineTracker';

const IndependentValuation = lazy(() => import('../components/detail/IndependentValuation'));
const AGENT_LAYOUT_KEY = 'agent-layout';
const AGENT_ORDER = ['earnings', 'industry', 'valuation', 'bull', 'bear', 'judge', 'validation'];

function loadAgentLayout(): AgentLayout {
  const v = localStorage.getItem(AGENT_LAYOUT_KEY);
  if (v === 'cards' || v === 'narrative' || v === 'tabs') return v;
  return 'tabs';
}

export default function StockDetail() {
  const { ticker: rawTicker } = useParams<{ ticker: string }>();
  const ticker = rawTicker?.toUpperCase() || '';
  const navigate = useNavigate();
  const [search] = useSearchParams();
  const pilot = pilotTickers.includes(ticker);
  const independent = pilot && search.get('tab') === 'independent';
  const researchParams = new URLSearchParams(search);
  researchParams.delete('tab');
  const pilotParams = new URLSearchParams(researchParams);
  pilotParams.set('tab', 'independent');

  const [stock, setStock] = useState<Stock | null>(null);
  const [score, setScore] = useState<StockScore | null>(null);
  const [screenRank, setScreenRank] = useState<ScreenRank | null>(null);
  const [decision, setDecision] = useState<Decision | null>(null);
  const [valuation, setValuation] = useState<ValuationResponse | null>(null);
  const [reports, setReports] = useState<AnalysisReport[]>([]);
  const [loading, setLoading] = useState(true);
  const generation = useRef(0);
  const riskPanel = useRef<HTMLDetailsElement>(null);
  const [signals, setSignals] = useState<KillSignalBuckets | null>();
  const risks = signals?.ticker === ticker ? signals : undefined;
  const tripped = risks?.tripped.length ?? 0;
  const near = risks?.active.filter(r => signalState(r) === 'approaching').length ?? 0;

  const { running, message: pipelineMsg, warnings: pipelineWarnings } = usePipelineState(ticker);
  const [dataRefreshKey, setDataRefreshKey] = useState(0);
  const prevRunningRef = useRef(running);

  const [agentLayout, setAgentLayoutRaw] = useState<AgentLayout>(() => loadAgentLayout());
  const setAgentLayout = (v: AgentLayout) => {
    setAgentLayoutRaw(v);
    localStorage.setItem(AGENT_LAYOUT_KEY, v);
  };

  useEffect(() => {
    if (!ticker) return;
    loadAll();
    prevRunningRef.current = running;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ticker]);

  // Refetch when a backgrounded pipeline run finishes (running: true → false).
  // This handles the case where the user clicks Run, navigates away, and comes
  // back after the run already completed — they should see fresh numbers.
  useEffect(() => {
    if (!ticker) return;
    if (prevRunningRef.current && !running) {
      loadAll();
      setDataRefreshKey((v) => v + 1);
    }
    prevRunningRef.current = running;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [running, ticker]);

  async function loadAll() {
    setSignals(undefined);
    const request = ++generation.current;
    setLoading(true);
    try {
      const [stockData, scoreData, decisionData, valuationData, reportsData, screenData] =
        await Promise.all([
          api.stocks.get(ticker),
          api.scores.latest(ticker).catch(() => null),
          api.decision.latest(ticker).catch(() => null),
          api.stocks.valuation(ticker).catch(() => null),
          api.analysis.list(ticker).catch(() => []),
          api.scoring.screen().catch(() => [] as ScreenRank[]),
        ]);
      if (request !== generation.current) return;
      setStock(stockData);
      setScore(scoreData);
      setDecision(decisionData);
      setValuation(valuationData);
      setReports(reportsData);
      setScreenRank(screenData.find((r) => r.ticker === ticker) ?? null);
    } catch {
      if (request === generation.current) setStock(null);
    } finally {
      if (request === generation.current) setLoading(false);
    }
  }

  function handleRunPipeline() {
    if (!ticker) return;
    // Fire-and-forget: the module-level tracker drives state. The
    // running→false transition handler above will refetch when it completes,
    // even if the user navigates away and returns.
    void runPipeline(ticker);
  }

  async function handleRemove() {
    if (!ticker || !window.confirm(`Remove ${ticker} from your watchlist?`)) return;
    await api.stocks.remove(ticker);
    navigate('/coverage');
  }

  if (loading || (stock && stock.ticker !== ticker)) {
    return <div style={{ color: 'var(--color-ink-3)', fontSize: 13 }}>Loading…</div>;
  }
  if (!stock) {
    return (
      <div style={{ color: 'var(--color-neg-fg)', fontSize: 13 }}>
        Stock {ticker} not found.
      </div>
    );
  }

  // Build the agent list in canonical order, then normalize each.
  const reportsByType = new Map<string, AnalysisReport>();
  [...reports]
    .sort((a, b) => {
      const byRunDate = new Date(b.run_date).getTime() - new Date(a.run_date).getTime();
      if (byRunDate !== 0) return byRunDate;
      return new Date(b.created_at).getTime() - new Date(a.created_at).getTime();
    })
    .forEach((r) => {
      if (!reportsByType.has(r.agent_type)) reportsByType.set(r.agent_type, r);
    });
  const agentsOrdered = AGENT_ORDER.flatMap((type) => {
    const r = reportsByType.get(type);
    return r ? [normalizeAgent(r)] : [];
  });

  return (
    <div>
      <DetailHeader
        stock={stock}
        valuation={valuation}
        onRunPipeline={handleRunPipeline}
        onRemove={handleRemove}
        running={running}
        readOnly={independent}
      />

      {pipelineMsg && (
        <div
          style={{
            background: 'var(--color-surface-2)',
            border: '1px solid var(--color-rule-soft)',
            borderRadius: 6,
            padding: '10px 14px',
            marginBottom: 18,
            fontSize: 12,
            color: 'var(--color-ink-2)',
          }}
        >
          {pipelineMsg}
        </div>
      )}

      {pipelineWarnings && pipelineWarnings.length > 0 && (
        <div
          style={{
            background: 'rgba(180, 120, 20, 0.10)',
            border: '1px solid rgba(180, 120, 20, 0.45)',
            borderRadius: 6,
            padding: '10px 14px',
            marginBottom: 18,
            fontSize: 12,
            color: 'var(--color-ink-2)',
          }}
        >
          <strong>⚠ Data coverage warnings</strong>
          <ul style={{ margin: '6px 0 0', paddingLeft: 18 }}>
            {pipelineWarnings.map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
        </div>
      )}

      {pilot && <nav className="stock-views" aria-label="Company research">
        <Link to={{ search: researchParams.toString() }} aria-current={!independent ? 'page' : undefined}>Research</Link>
        <Link to={{ search: pilotParams.toString() }} aria-current={independent ? 'page' : undefined}>
          Independent Valuation
        </Link>
      </nav>}
      {independent ? (
        <ErrorBoundary key={ticker} label="Independent valuation">
          <Suspense fallback={<p role="status">Loading valuation…</p>}>
            <IndependentValuation ticker={ticker} decision={decision} />
          </Suspense>
        </ErrorBoundary>
      ) : <>
      <ErrorBoundary label="Current research snapshot">
        <CompanyBrief key={ticker+':'+dataRefreshKey} ticker={ticker} decision={decision}/>
        <details className="research-fold">
          <summary><span>Dated model checks</span><small>Scenarios and paper context</small></summary>
          <ResearchBrief ticker={ticker} decision={decision} />
        </details>
        {(tripped > 0 || near > 0 || signals === null) &&
          <button type="button" className="brief-risk" onClick={() => {
            const panel = riskPanel.current;
            if (!panel) return;
            panel.open = true;
            panel.querySelector('summary')?.focus({preventScroll:true});
            panel.scrollIntoView({block:'start'});
          }}>
            <strong>
              {signals === null ? 'Risk check unavailable' : <>
                {tripped > 0 && <span style={{ color: signalDisplay.tripped.color }}>{tripped} flagged</span>}
                {tripped > 0 && near > 0 && ' · '}
                {near > 0 && <span style={{ color: signalDisplay.approaching.color }}>{near} to monitor</span>}
              </>}
            </strong>
            <span>Review thesis risks ↓</span>
          </button>}
      </ErrorBoundary>
      <ErrorBoundary label="Independent assessment history">
        <AssessmentHistory key={ticker + ':' + dataRefreshKey} ticker={ticker} />
      </ErrorBoundary>

      {decision && <ErrorBoundary label="House valuation">
        <details className="research-fold">
          <summary><span>Archived House reasoning &amp; valuation</span><small>{decision.date}</small></summary>
          <div className="fold-body">
            <p className="rd-foot">Original research record. See the decision brief for current eligibility.</p>
            <DecisionPanel decision={{...decision, position_sizing:null}} />
          </div>
        </details>
      </ErrorBoundary>}
      <details className="research-fold">
        <summary><span>Valuation history and model tests</span><small>Historical estimates</small></summary>
      <ErrorBoundary label="Valuation history">
        <ValuationHistory key={ticker + ':' + dataRefreshKey} ticker={ticker} />
      </ErrorBoundary>
      <ErrorBoundary label="Model test">
        <ScenarioTest pt={decision?.price_target}/>
      </ErrorBoundary>
      </details>
      <details className="research-fold">
        <summary><span>Price history</span><small>1 month to 5 years</small></summary>
        <div className="fold-body">
          <ErrorBoundary label="Price chart">
            <PriceChart ticker={ticker} refreshKey={dataRefreshKey} />
          </ErrorBoundary>
        </div>
      </details>
      <details className="research-fold" ref={riskPanel}>
        <summary><span>Thesis &amp; risks</span><small>Research note and signals</small></summary>
        <div className="fold-body">
          <ErrorBoundary label="Kill signals">
            <KillSignalsPanel ticker={ticker} refreshKey={dataRefreshKey} onSignals={setSignals} />
          </ErrorBoundary>
          <ErrorBoundary label="Research note">
            <ResearchNotePanel ticker={ticker} refreshKey={dataRefreshKey} />
          </ErrorBoundary>

          {screenRank && (
            <ErrorBoundary label="Screen rank">
              <ScreenRankBar rank={screenRank} />
            </ErrorBoundary>
          )}

          {score && (
            <ErrorBoundary label="Score breakdown">
              <div className="score-risk-grid">
                <ScoreBreakdownPanel score={score} />
                <RiskFlagsPanel flags={decision?.risk_flags || []} />
              </div>
            </ErrorBoundary>
          )}
        </div>
      </details>
      <details className="research-fold">
        <summary><span>House research</span><small>Earnings, industry and debate</small></summary>
        <div className="fold-body">
          <SectionHeader
            kicker="Agents"
            title="AI Research"
            sub={
              agentsOrdered.length > 0
                ? `${agentsOrdered.length} agent${agentsOrdered.length !== 1 ? 's' : ''} reported${agentsOrdered.some((a) => a.agent_type === 'validation') ? ' · validation cross-checked claims against DB' : ''}`
                : 'No agent reports yet — click Run full pipeline above.'
            }
            actions={<AgentLayoutToggle value={agentLayout} onChange={setAgentLayout} />}
          />
          <ErrorBoundary label="Agent reports">
            <AgentReports agents={agentsOrdered} layout={agentLayout} />
          </ErrorBoundary>
        </div>
      </details>
      <details className="research-fold">
        <summary><span>Financial statements</span><small>Quarterly results</small></summary>
        <div className="fold-body">
          <div style={{ marginTop: 28 }}>
            <ErrorBoundary label="Financials table">
              <FinancialsTable ticker={ticker} refreshKey={dataRefreshKey} />
            </ErrorBoundary>
          </div>
        </div>
      </details>
      </>}
    </div>
  );
}
