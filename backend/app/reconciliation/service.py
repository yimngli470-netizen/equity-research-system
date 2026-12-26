"""Join the exact run, evidence packet, forecast revision and valuation by identity."""
from datetime import date
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.models.accountability import ResearchEvidence
from app.models.assessment import AssessmentReport, AssessmentRun
from app.models.financial import Financial
from app.models.forecast import Forecast
from app.models.portfolio import PortfolioPosition
from app.models.price_target import PriceTarget
from .audit import Audit, iso, statements
from .forecast import compiled
from .coverage import coverage, preview
from .independent import independent
from .valuation import cash_flows, pricing, decision
from . import specialist

NY = ZoneInfo("America/New_York")
AUTHORS = ("house", "opus", "astra")


async def live_rows(db, ticker):
    fields = ("period_end_date", "filed_date", "as_of", "source", "revenue", "operating_income",
              "gross_profit", "shares_outstanding", "eps", "net_income", "free_cash_flow", "operating_cash_flow",
              "cash_and_equivalents")
    rows = (await db.execute(select(*(getattr(Financial, field) for field in fields))
            .where(Financial.ticker == ticker).order_by(Financial.period_end_date.desc()).limit(12))).mappings()
    return [dict(r) for r in rows]


async def live_inputs(db, ticker):
    rows = await live_rows(db, ticker)
    audit = Audit()
    statements(audit, {"financials": rows}, date.today())
    audit.require_consistent()
    return rows


async def forecast_check(db, audit, ticker, forecast_id, rows, *, replay=False):
    if not forecast_id:
        audit.add("gap", "no_forecast", "No linked company forecast to replay.")
        return
    f = await db.get(Forecast, forecast_id)
    if not f or f.ticker != ticker:
        audit.add("block", "forecast_identity", "Forecast missing or linked to a different issuer.")
        return
    audit.measures.update(forecast_id=f.id, forecast_inputs=f.evidence_id)
    evidence = await db.get(ResearchEvidence, f.evidence_id) if f.evidence_id else None
    inputs = (evidence.payload or {}).get("inputs") if evidence else None
    if inputs and inputs.get("fingerprint") != f.input_fingerprint:
        audit.add("block", "forecast_identity", "Forecast fingerprint differs from its archived inputs.")
    compiled(audit, f, inputs, rows)
    if (replay and "projection_rows" in audit.measures and "quarter_bridge" not in audit.measures
            and not any(i["level"] == "block" for i in audit.findings)):
        try:
            alternative = preview(f, inputs)
        except (ArithmeticError, ValueError, TypeError, KeyError, AttributeError, IndexError, StopIteration):
            alternative = None
        if alternative:
            audit.measures["policy_preview"] = alternative


async def before_target(db, ticker, forecast_id, values, judge, at):
    """Reconcile the full calculator output before committing a price."""
    from app.valuation_model.target import scenario_summary
    audit = Audit()
    method = values["method"]
    if specialist.identified(method):
        await specialist.inputs(audit, db, ticker, forecast_id, values, at)
    else:
        await _corporate_inputs(audit, db, ticker, forecast_id, values, at)
    pricing(audit, dict(values, scenarios=scenario_summary(values["scenarios"]), as_of=str(at)), judge or {})
    method["reconciliation"] = audit.snapshot()
    errors = [f["detail"] for f in audit.findings if f["level"] == "block"]
    if errors:
        method["status"] = "review_required"
        method["issues"].extend(errors[:3])
        values.update(price_target=None, fair_value=None, upside=None, modes={},
                      probabilities={"source": "financial reconciliation required"})


async def _corporate_inputs(audit, db, ticker, forecast_id, values, at):
    method = values["method"]
    rows = await live_rows(db, ticker)
    statements(audit, {"financials": rows}, at)
    if forecast_id:
        await forecast_check(db, audit, ticker, forecast_id, rows)
    for name, case in values["scenarios"].items():
        finance = case.get("dcf", {}).get("financing")
        if case.get("cash_budget") != method.get("cash_budget"):
            audit.add("block", "cash_plan", "Cash plan changed across scenarios.")
        if bool(finance) != bool(method.get("financing")):
            audit.add("block", "debt", "Financing changed across scenarios.")
        if finance:
            from app.valuation_model.financing import summary
            plan = finance["inputs"]
            if (not rows or rows[0]["source"] != "edgar" or str(rows[0]["period_end_date"]) != plan["period"]
                    or summary(finance) != (method.get("financing") or {}).get("cases", {}).get(name)):
                audit.add("block", "debt", "Financing differs from the dated filing or judge input.")
            else:
                audit.compare("debt", "Opening cash", plan["terms"]["opening_cash"], rows[0]["cash_and_equivalents"], .01)
        reserve = case.get("operating_reserve")
        if reserve:
            source = rows[0] if rows else {}
            if (source.get("source") != "edgar" or reserve.get("period") != str(source.get("period_end_date"))
                    or reserve.get("filed") != str(source.get("filed_date"))
                    or (method.get("reserve_tests") or {}).get(name) != reserve):
                audit.add("block", "reserve_source", "The draw is missing a matching filed cash balance.")
            audit.compare("reserve_cash", name + " cash", reserve.get("cash"), source.get("cash_and_equivalents"), .01)
    if values["scenarios"] and (method.get("market_model") or (method.get("assignment") or {}).get("price_model")):
        if ticker == "NVDA":
            from .nvidia_market import inputs
        elif ticker in ("MSFT", "NOW"):
            from .software_market import inputs
        elif ticker == "ETN":
            from .eaton_market import inputs
        elif ticker == "AMAT":
            from .amat_market import inputs
        elif ticker == "GOOGL":
            from .alphabet_market import inputs
        else:
            from .amazon import inputs
        await inputs(audit, db, ticker, forecast_id, values, at)
    elif ticker == "NVDA" and values["scenarios"] and (method.get("assignment") or {}).get("profile") == "structural":
        from .nvidia import check
        check(audit, rows, values, at)
    cash_flows(audit, values["scenarios"], at, iso(method["target_date"]))


async def house_checks(db, run, facts, verdict, body, judge, value, *, replay=False):
    audit = Audit()
    if value and replay:
        audit.measures["coverage"] = coverage(facts, value, judge)
    if body.get("specialist_id") or specialist.identified((value or {}).get("method") or {}):
        if value:
            pricing(audit, value, judge)
        specialist.publication(audit, run, facts, body, value or {})
        decision(audit, verdict, body, judge, value or {})
        if any(f["level"] == "block" for f in audit.findings):
            audit.measures.pop("weighted_target", None)
        return audit
    await forecast_check(db, audit, run.ticker, body.get("forecast_id"), facts.get("financials", []), replay=replay)
    if value:
        method = value.get("method") or {}
        if method.get("financial_end") and audit.measures.get("driver_end") and method["financial_end"] > audit.measures["driver_end"]:
            audit.add("review", "newer_financials", "The house identified a newer financial period than the forecast drivers.")
        if (facts.get("financials") and method.get("financial_end") and
                str(facts["financials"][0].get("period_end_date")) < method["financial_end"]):
            audit.add("gap", "vintage_gap", f"The house saw {method['financial_end']} but the starting packet ended earlier.")
        from app.valuation_model.review import review_packet
        packet = review_packet(method.get("scenario_packet") or {})
        if packet.get("forecast_id") != body.get("forecast_id"):
            audit.add("block", "forecast_identity", "Valuation refers to a different forecast revision.")
        pricing(audit, value, judge)
        if replay and value.get("scenarios"):
            # Daily targets are mutable. Only use a supplemental ledger on an
            # exact match to the sealed scenario and review packet.
            from app.valuation_model.target import scenario_summary
            row = await db.scalar(select(PriceTarget).where(PriceTarget.ticker == run.ticker,
                                  PriceTarget.as_of == iso(value.get("as_of"))))
            if (row and packet and row.method.get("scenario_packet") == packet
                    and scenario_summary(row.scenarios) == value["scenarios"]
                    and row.price_target == value.get("price_target")
                    and row.price_at == value.get("price_at")):
                cash_flows(audit, row.scenarios, row.as_of, iso(method["target_date"]))
                audit.measures["ledger_date"] = str(row.as_of)
            else:
                audit.add("gap", "ledger", "No matching detailed cash-flow ledger. Checked the sealed price summary only.")
    decision(audit, verdict, body, judge, value or {})
    return audit


def analyst_check(body, verdict, prompt, event_at):
    audit = Audit()
    try:
        if "outlook_date" in prompt:
            from app.forecast.model import _add_months
            near = body.get("outlook_12m") or {}
            if (not iso(prompt.get("as_of")) or near.get("date") != prompt["outlook_date"]
                    or iso(near.get("date")) != _add_months(iso(prompt["as_of"]), 12)
                    or iso(prompt.get("target_date")) != _add_months(iso(prompt["as_of"]), 36)):
                audit.add("block", "outlook_date", "Analyst horizon differs from the requested date.")
            price, quote = near.get("target_usd"), body.get("quote_usd")
            if price is not None and quote and quote > 0:
                move = price / quote - 1
                audit.measures["outlook_12m_price_change_pct"] = round(100 * move, 3)
                if ((near.get("stance") in ("Strong Buy", "Buy") and move < 0) or
                        (near.get("stance") in ("Strong Sell", "Sell") and move > 0)):
                    audit.add("review", "outlook_stance", "12-month rating and price direction differ. Check the stated driver.")
        independent(audit, body, verdict, prompt.get("target_date"), event_at.astimezone(NY).date(),
                    prompt.get("starting_facts") or {})
    except (ArithmeticError, ValueError, TypeError, KeyError, AttributeError, IndexError):
        audit.add("gap", "parse", "Could not safely parse the report. Review its original text.")
    return audit


def verify_receipt(audit, report, request, receipt):
    """Cross-check released numbers against what the subscription actually returned."""
    from app.assessments.research import decode_answer
    if request.get("author") != report.author or request.get("model") != report.model:
        audit.add("block", "analyst_identity", "Published analyst or model differs from the original request.")
    try:
        prompt = request.get("prompt") or {}
        answer = decode_answer(receipt["response"]["answer"], require_outlook="outlook_date" in prompt)
    except (KeyError, ValueError, TypeError, AttributeError):
        audit.add("gap", "receipt", "Unable to decode the original analyst response.")
        return
    body = report.body
    from app.assessments.scenario_math import calculate
    price, calculation = calculate(answer.get("scenarios_36m"), answer["target_usd"])
    # Undated legacy receipts can only verify the amount. For dated requests, bind the horizon too.
    targets = [] if price is None else [price]
    published = body.get("targets") or []
    dates_match = "target_date" not in prompt or all(t.get("date") == prompt["target_date"] for t in published)
    if body.get("scenario_calculation") != calculation:
        audit.add("block", "receipt", "Scenario calculation differs from the saved response.")
        return
    fields = ("quote_usd", "quote_date", "required_return_pct", "report_markdown")
    near = dict(answer["outlook_12m"], date=prompt["outlook_date"]) if "outlook_date" in prompt else None
    if (body.get("outlook_12m") != near or report.verdict != answer["stance"] or not dates_match
            or [t.get("usd") for t in published] != targets
            or any(body.get(k) != answer.get(k) for k in fields)):
        audit.add("block", "receipt", "Published report differs from the original analyst response.")
    else:
        audit.measures["receipt_matched"] = True


async def replay_run(db, run):
    facts = (await db.get(ResearchEvidence, run.evidence_id)).payload
    common = Audit()
    statements(common, facts, run.as_of)
    if facts.get("company", {}).get("ticker") != run.ticker:
        common.add("block", "issuer", "Starting facts do not identify this issuer.")
    reports = await db.scalars(select(AssessmentReport).where(AssessmentReport.run_id == run.id,
            AssessmentReport.author.in_(AUTHORS)).order_by(AssessmentReport.attempt.desc()))
    chosen = {}
    for report in reports:
        chosen.setdefault(report.author, report)
    result = dict(ticker=run.ticker, run_id=run.id, as_of=str(run.as_of), evidence_id=run.evidence_id,
                  inputs=common.snapshot(), reports={})
    from app.assessments.history import requested_authors
    for author in AUTHORS:
        if author not in requested_authors(facts):
            result["reports"][author] = {"status": "not_requested"}
            continue
        report = chosen.get(author)
        if not report or report.status != "published":
            result["reports"][author] = {"status": report.status if report else "missing"}
            continue
        payload = (await db.get(ResearchEvidence, report.evidence_id)).payload
        body = report.body
        if author == "house":
            audit = await house_checks(db, run, facts, report.verdict, body, payload.get("judge") or {},
                                       payload.get("valuation") or {}, replay=True)
            if payload.get("starting_evidence") != run.evidence_id:
                audit.add("block", "starting_evidence", "House evidence belongs to a different starting packet.")
        else:
            request = payload.get("request") or {}
            prompt = request.get("prompt") or {}
            audit = analyst_check(body, report.verdict, prompt, report.event_at)
            verify_receipt(audit, report, request, payload.get("receipt") or {})
            from app.assessments.research import matching_inputs
            if not matching_inputs(run, request, facts):
                audit.add("block", "starting_evidence", "Independent request differs from the registered research inputs.")
        result["reports"][author] = dict(status=report.status, id=report.id, attempt=report.attempt,
                issued=report.event_at.isoformat(), model=report.model, verdict=report.verdict,
                targets=body.get("targets"), evidence_id=report.evidence_id, **audit.snapshot())
    return result


async def latest(db):
    """One current run per holding. Never patch a missing opinion with an older one."""
    tickers = await db.scalars(select(PortfolioPosition.ticker).order_by(PortfolioPosition.ticker))
    output = []
    for ticker in tickers:
        run = await db.scalar(select(AssessmentRun).where(AssessmentRun.ticker == ticker,
                      AssessmentRun.origin.in_(("company_pipeline", "batch_pipeline")))
                      .order_by(AssessmentRun.event_at.desc(), AssessmentRun.id.desc()).limit(1))
        output.append(await replay_run(db, run) if run else {"ticker": ticker, "reports": {}})
    return output
