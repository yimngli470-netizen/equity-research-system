import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import type { Decision, PriceTargetInfo } from '../../api/client';
import ReverseDcf from './ReverseDcf';
import MarketOutlook from './MarketOutlook';
import { epsNotice } from './epsNotice';
import './ResearchBrief.css';
import { StockComparison } from '../../pages/HouseComparison';

const usd = new Intl.NumberFormat('en-US', {style:'currency',currency:'USD'});
const names = {bear:'Bear',base:'Base',bull:'Bull'};
const reasons = {
  adjusted_eps:'Adjusted earnings could not be matched to the issuer’s figures.',
  financial_reconciliation:'A financial calculation did not reconcile.',
  valuation:'A reviewed valuation is missing or no longer supports entry.',
  method_disagreement:'The valuation methods disagree materially.',
};
type Review = {review:string; session:string; status:string; decisions?:{symbol:string;action:string;thesis:string}[]};
type Paper = {verified?:string;first:string;reviews:Review[]};

type DatedCheck = {
  observed: string; through: string; price_date: string; price: number;
  title: string; summary: string; detail: string; limit: string; sources: string[];
};

function DatedResearchCheck({ticker}:{ticker:string}) {
  const [check, setCheck] = useState<DatedCheck | null>(null);
  useEffect(() => {
    const ctrl = new AbortController();
    async function load() {
      try {
        const response = await fetch('/api/decision/' + encodeURIComponent(ticker) + '/research-check',
          {signal: ctrl.signal, cache:'no-store'});
        if (!response.ok) return;
        const data = await response.json();
        if (!ctrl.signal.aborted && data?.role === 'sensitivity_only') setCheck(data);
      } catch { /* A missing optional example leaves the published decision intact. */ }
    }
    void load();
    return () => ctrl.abort();
  }, [ticker]);
  if (!check) return null;
  return <details className="brief-method">
    <summary>{check.title} · {check.observed} · Research only</summary>
    <p><b>{check.summary}</b> {check.detail}</p>
    <p>{check.limit}</p>
    <p>Snapshot through {check.through} · {usd.format(check.price)} on {check.price_date} · No rating or price forecast.
      {check.sources.map((source,i) => <span key={source}> <a href={source} target="_blank" rel="noreferrer">Filing {i+1}</a></span>)}</p>
  </details>;
}

function PaperRead({ticker}:{ticker:string}) {
  const [paper,set] = useState<Paper | null>();
  useEffect(()=>{
    const ctrl = new AbortController();
    let busy = false;
    async function load(){
      if (busy || document.hidden) return;
      busy = true;
      try{
        const response = await fetch('/api/track-record/paper',{signal:ctrl.signal,cache:'no-store'});
        if(!response.ok) throw Error();
        const body = await response.json();
        if (!ctrl.signal.aborted) set(body?.verified && Array.isArray(body.reviews) ? body : null);
      } catch { if (!ctrl.signal.aborted) set(null); }
      finally { busy=false; }
    }
    void load();
    const timer = setInterval(load,60000);
    document.addEventListener('visibilitychange',load);
    return ()=>{ctrl.abort();clearInterval(timer);document.removeEventListener('visibilitychange',load);};
  },[]);
  const last = paper?.reviews.at(-1);
  const shot = last?.status === 'accepted' ? last.decisions?.find(d=>d.symbol===ticker) : undefined;
  const label = !paper ? (paper===null ? 'Unavailable' : 'Checking…') : !last ? 'Awaiting review'
    : last.status !== 'accepted' ? 'No valid call' : !shot ? 'No assessment'
    : ({looking:'Watching',hold:'Hold',buy:'Buy call',sell:'Sell call'} as Record<string,string>)[shot.action] ?? 'No assessment';
  return <div className="brief-paper">
    <span>Technical AI · paper</span>
    <Link to="/track-record#technical">{label} <span aria-hidden="true">↗</span></Link>
    <small>{last ? 'Review '+last.review : paper ? 'Starts '+paper.first : 'Paper study 010'}</small>
  </div>;
}

export default function ResearchBrief({decision,ticker}:{decision:Decision|null;ticker:string}) {
  const pt = decision?.price_target;
  const view = decision?.house_view;
  const ready = pt?.method?.status === 'ready' && pt.price_target != null;
  const test = pt?.reference_check?.outlook;
  const gap = pt?.method?.disagreement;
  const pricing = ready ? pt?.pricing_test : undefined;
  const hurdle = pt?.method?.reverse_dcf;
  const market = pt?.method?.market_model;
  const epsChecked = pt && 'eps_evidence_recheck' in pt && pt.eps_evidence_recheck && view?.review==='method_disagreement';
  const eps = decision?.ticker === ticker ? epsNotice(decision) : null;
  const issue = test?.historical ? pt?.notice?.reason
    : eps && view?.review === 'adjusted_eps' ? (gap ? reasons.method_disagreement : pt?.notice?.reason)
    : epsChecked ? 'Adjusted earnings rechecked against the filing. The valuation methods still disagree.'
    : (view?.review && reasons[view.review])
    || (pt?.method?.disagreement && reasons.method_disagreement) || pt?.notice?.reason;
  const reason = [issue, eps].filter(Boolean).join(' ');
  return <section className="research-brief" aria-label="Dated model checks">
    <div className="brief-data">
      <div><span>Original model date</span><strong>{decision?.date || 'Unavailable'}</strong>
        <small>Reference only</small></div>
      <div><span>{pt?.horizon_months || 12}-month {market ? 'market' : 'house'} {pricing ? 'DCF value' : ready && pt.method?.disagreement ? 'reference' : 'target'}</span>
        <strong>{ready ? usd.format(pt.price_target!) : test ? 'Test only' : pt?.notice ? 'Withheld' : 'Unavailable'}</strong>
        <small>{ready && market?.version === 'googl-operating-1' && market.external_equity ? 'Conditional on funding' : ready && pt.method?.disagreement ? 'Entry deferred' : pricing ? 'Market price path unknown' : ready ? (pt.method.target_date ? 'Due '+pt.method.target_date : 'Published') : test?.historical ? 'Historical inputs' : test ? test.model : pt?.as_of ? 'Reviewed '+pt.as_of : 'No estimate'}</small>
      </div>
      <PaperRead key={ticker} ticker={ticker}/>
    </div>
    {reason && <div className="brief-why"><b>{issue ? 'Key issue' : 'EPS check'}</b> <span>{reason}</span></div>}
    <StockComparison key={ticker+'-'+decision?.date+'-'+decision?.created_at+'-'+pt?.price_target} ticker={ticker}/>
    {!ready && <DatedResearchCheck key={ticker} ticker={ticker}/>}
    {(gap?.check || hurdle || pricing || market) && <details className="brief-method">
      <summary>{gap ? 'Why the valuations differ' : pricing ? 'What would move the share price?' : 'What the price requires'}</summary>
      {gap && <p>{gap.message}</p>}
      {pricing && pt?.market_outlook && !view?.review && decision?.date === pt.market_outlook.as_of ? <MarketOutlook data={pt.market_outlook}/> : pricing && pt?.price_at != null && <>
        <p>The headline weighs three estimates of intrinsic value. The model does not predict when the market will reach that value.</p>
        <p><b>Base earnings.</b> The house estimates GAAP EPS of {usd.format(pricing.first_eps)} in the next 12 months and {usd.format(pricing.next_eps)} in the following 12.
          At that second estimate, a {pricing.flat_price_pe.toFixed(1)}× forward P/E would keep the price at the {pricing.price_date} close of {usd.format(pt.price_at)} before dividends. The base DCF implies {pricing.base_dcf_pe.toFixed(1)}×.</p>
        <p><b>If the multiple stays flat.</b> Keeping {pricing.current_pe.toFixed(1)}× on those earnings gives {usd.format(pricing.same_pe_price)}.
          This tests one assumption. No probability is assigned.</p>
      </>}
      {pricing?.peer && <p><b>Peer check.</b> {pricing.peer.largest} supplies {(100*pricing.peer.yield_share).toFixed(0)}% of the weighted earnings yield across {pricing.peer.count} peers. The comparison also uses house earnings forecasts.</p>}
      {(market?.version === 'msft-operating-1' || market?.version === 'now-cash-1') && <>
        <p>{market.primary_label} gives a base case of <b>{usd.format(market.cases.base.primary)}</b>.
          {' '}{market.check_label} gives {usd.format(market.cases.base.check)}. Both use the same forecast and carry forward the report’s market multiples.</p>
        <p>{ready ? 'Only the first method sets the weighted price.' : 'These scenarios have no published target.'}
          {' '}New entry also requires discounted cash flows after capital spending to support the {usd.format(market.spot)} close.</p>
      </>}
      {market?.version === 'nvda-operating-2' && <>
        <p>Holding the {market.pe.toFixed(2)}× operating P/E steady gives a base price of <b>{usd.format(market.cases.base.primary)}</b>.
          The EV/gross profit check gives {usd.format(market.cases.base.check)}. Both depend on the same operating forecast.</p>
        <p>{ready ? 'Only operating P/E sets the weighted market price.' : 'These scenarios have no published target.'}
          {' '}New entry also requires discounted cash flows to support paying {usd.format(market.spot)} today.</p>
      </>}
      {market?.version === 'amat-equipment-1' && <>
        <p>At {market.sales.base.toFixed(2)}× sales, the base case is <b>{usd.format(market.cases.base.primary)}</b>.
          At {market.earnings.base.toFixed(2)}× operating income, the debt-adjusted check gives {usd.format(market.cases.base.check)}.</p>
        <p>Both use 20 quarterly observations. The cash test separately accounts for factory investment and cash tied up in growth.</p>
      </>}
      {(market?.version === 'etn-cash-1' || market?.version === 'etn-cycle-2') && <>
        <p>The base assumes {market.cash.median.toFixed(1)}× operating cash flow for <b>{usd.format(market.cases.base.primary)}</b>.
          The gross profit check gives {usd.format(market.cases.base.check)} after net debt.</p>
        <p>At today’s {market.current_multiple.toFixed(1)}× the same cash flow implies {usd.format(market.cases.base.no_rerating)}.
          {market.cases.base.post_disposal != null && <> Pricing that cash flow at the 2021–25 annual median gives {usd.format(market.cases.base.post_disposal)}. </>}
          Removing Mobility’s sales share of cash flow alone gives {usd.format(market.cases.base.split_sensitivity)} at the historical multiple.
          These are separate sensitivities. Actual exchange terms could change shares and debt.</p>
      </>}
      {market?.version === 'googl-operating-1' && <>
        {market.external_equity && <p><b>Funding is unconfirmed.</b> Cash shortfalls are modeled as new shares issued at 70% of the reference close.
          {!!market.cases.base.new_capital && <> The base case requires {usd.format(market.cases.base.new_capital/1000)} billion
            over three years ({market.cases.base.new_shares?.toFixed(0)} million extra shares).</>} This is a stress assumption.</p>}
        {market.cases.base.after_depreciation != null && <p>Including depreciation in the operating income check gives {usd.format(market.cases.base.after_depreciation)}.
          The model assumes {usd.format(market.cases.base.fy2027_capex/1000)} billion in 2027 capital spending.</p>}
        <p>The base case is <b>{usd.format(market.cases.base.primary)}</b> at {market.cash.median.toFixed(1)}× operating cash flow.
          EV/EBITDA gives {usd.format(market.cases.base.check)}. {ready ? 'Only the operating cash prices receive weights.' : 'These scenarios have no published target.'}</p>
        <p>Capital spending consumed {((1-market.filed_fcf/(market.filed_sales*market.operating_cash_margin))*100).toFixed(0)}% of the last four quarters’ operating cash.{' '}
          {market.capital_conflict
            ? 'The base case assumes spending falls in 2027. Alphabet expects a significant increase, so these prices cannot support a new purchase.'
            : 'Both multiples can overstate the value to shareholders if spending stays high.'}</p>
      </>}
      {market?.version === 'amzn-segments-1' && <>
        <p>The base case prices segment sales at <b>{usd.format(market.cases.base.primary)}</b> per share.
          Forward EV/EBITDA gives {usd.format(market.cases.base.check)}. Only segment prices enter the weighted target.</p>
        <p>At {usd.format(market.spot)}, a 12% annual return would require {(100*market.cases.base.required_margins['12']).toFixed(1)}% of sales
          available to owners by year seven. The latest operating cash margin was {(100*market.operating_cash_margin).toFixed(1)}% before capital spending.</p>
      </>}
      {hurdle && <ReverseDcf test={hurdle}/>}
      {gap?.check?.explanation.map(line => <p key={line}>{line}</p>)}
      {gap && <Link to={'/track-record?ticker='+encodeURIComponent(ticker)+'#disagreements'}>Compare the dated reports →</Link>}
    </details>}
  </section>;
}

export function ScenarioTest({pt}:{pt?:PriceTargetInfo|null}) {
  const check = pt?.reference_check;
  const test = check?.outlook || pt?.model_trial;
  if (!test) return null;
  return <details className="research-fold test-fold">
    <summary><span>Model test · {test.model}</span><small>{test.historical ? 'Historical inputs' : 'Research only'} · {test.as_of}</small></summary>
    <div className="test-body">
      <p><strong>Three scenarios through {test.through}.</strong> No probabilities or rating. {test.historical && <>Inputs predate the {test.latest_close} close. </>}{check?.summary}</p>
      <div className="test-grid">{(['bear','base','bull'] as const).map(k=>{
        const c = test.cases[k];
        return <article key={k}><span>{names[k]}</span><strong>{usd.format(c.price)}</strong><b>{c.driver}</b><p>{c.detail}</p></article>;
      })}</div>
      <p>{test.rationale}</p>
      {check?.detail && <p>{check.detail}</p>}
      {!!check?.sources?.length && <details><summary>Inputs and sources</summary>
        <p>{check.sources.map((src,i)=><a key={src+i} target="_blank" rel="noreferrer" href={src}>{i+1}. {new URL(src).hostname} ↗</a>)}</p>
      </details>}
    </div>
  </details>;
}
