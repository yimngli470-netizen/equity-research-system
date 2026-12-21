from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.assessments.history import begin_run
from app.assessments.house import publish_decision
from app.assessments.performance import after, grade, summarize
from app.ingestion.earnings_disclosures import release_period
from app.measurement.adjusted_eps import extract_issuer_eps, unsupported_claims
from app.models.stock import Stock
from app.pipeline.portfolio_review import reset_at
from app.valuation_model.review import scenario_packet


def test_review_note_escapes_text_and_links_only_secure_sources():
    from app.assessments.portfolio_audit import review_note
    text = review_note('<img> https://www.sec.gov/doc?a=1&b=2 "x" javascript:alert(1)')
    assert '<img>' not in text and '&lt;img&gt;' in text
    assert text.count('<a ') == 1
    assert 'href="https://www.sec.gov/doc?a=1&amp;b=2"' in text and 'rel="noreferrer"' in text


def test_horizons_do_not_move_or_leak():
    assert after(date(2024, 2, 29), 12) == date(2025, 2, 28)
    days = [date.fromisoformat(d) for d in ("2026-01-09", "2026-01-12", "2026-04-08", "2026-04-09", "2027-01-11")]
    bench = {d: (100, 100) for d in days}
    bars = dict(zip(days, [(42, 42), (100, 100), (50, 50), (103, 105), (72, 91)]))
    row = dict(day=days[0], rating="Hold", target=74, target_day=date(2027,1,9), reference=42, reference_day=days[0])
    result = grade(row, bars, bench, days[:3], 3)
    assert result["correct"] is None and result["target_hit"] is None
    assert result["entry"] == days[1] and result["mark"] == days[2]
    result = grade(row, bars, bench, days, 3)
    assert result["correct"] and result["mark"] == days[3]
    assert result["target_hit"] and result["direction_hit"] and result["target_mark"] == days[4]
    assert grade(dict(row, reference=84), bars, bench, days, 3)["target_hit"] is None
    assert grade(dict(row, rating="REDUCE"), bars, bench, days, 12)["correct"]
    assert grade(dict(row, rating="Insufficient evidence"), bars, bench, days, 3)["correct"] is None
    del bars[days[3]]
    assert grade(row, bars, bench, days, 3)["correct"] is None


def test_spinoff_package_cannot_be_scored_against_only_the_parent():
    from app.assessments.performance import distribution_review
    report = SimpleNamespace(status="published", body={"report_markdown": "Spin-off, combined value per current share."})
    assert distribution_review({"opus": report})
    row = dict(day=date(2026, 1, 1), rating="Buy", target=42, target_day=date(2026,4,1), distribution_review=True)
    bars = {date(2026,1,2): (44,44), date(2026,4,1): (42,42)}
    result = grade(row, bars, bars, sorted(bars), 3)
    assert result["correct"] is None and result["target_hit"] is None
    assert result["reason"] == "Verify distribution"
    report.body["report_markdown"] = "The dividend distribution date is next week."
    assert not distribution_review({"opus": report})


def test_distribution_must_be_a_share_entitlement():
    from app.assessments.performance import distribution_review
    report = SimpleNamespace(status="published", body={})
    for phrase in (
        "Per Class A share. An investment converts one-for-one into Class A. Search distribution agreements.",
        "A Class C share, a probability distribution and one-for-one conversion.",
    ):
        report.body["report_markdown"] = phrase
        assert not distribution_review({"astra": report})
    for phrase in (
        "Distribution of one **Class C share** for each existing share.",
        "A dividend of one share of new, non-voting Class C common stock for each outstanding Class A share.",
        "One-for-one distribution of Class C shares.",
    ):
        report.body["report_markdown"] = phrase
        assert distribution_review({"opus": report})


def test_same_window_required_for_matched_rates():
    rows = [dict(key="a", author=a, correct=True, legacy=False, entry=1, mark=2, status="published",
                 ticker="X", excess=.12) for a in ("house","opus","astra")]
    assert summarize(rows)["house"]["paired"] == 1
    rows[-1]["entry"] = 0
    assert summarize(rows)["house"]["paired"] == 0


def test_overlap_sensitivity_uses_first_call_per_ticker_and_analyst():
    def row(key, enter, leave, hit, author="house", ticker="A"):
        return dict(key=key, author=author, correct=hit, legacy=False, entry=enter, mark=leave,
                    status="published", ticker=ticker, excess=.12 if hit else -.09)
    rows = [row("d",5,7,True), row("c",4,6,True), row("b",2,5,True), row("a",1,4,False),
            row("x",2,5,True,ticker="B"), row("b",2,5,False,author="opus")]
    scores = summarize(rows)
    assert (scores["house"]["spaced_hits"], scores["house"]["spaced"]) == (2, 3)
    assert (scores["house"]["hits"], scores["house"]["reduce_hits"]) == (4, 1)
    assert scores["opus"]["spaced"] == 1
    assert [r["key"] for r in rows if r.get("spaced")] == ["d", "a", "x", "b"]


def test_evening_captures_are_available_at_registration():
    from app.ingestion.edgar import capture_day
    assert capture_day(datetime(2026, 12, 12, 1, 45, tzinfo=timezone.utc)) == date(2026, 12, 11)
    assert capture_day(datetime(2026, 12, 12, 5, tzinfo=timezone.utc)) == date(2026, 12, 12)
    assert capture_day(datetime(2026, 7, 5, 4, tzinfo=timezone.utc)) == date(2026, 7, 5)
    with pytest.raises(ValueError):
        capture_day(datetime(2026, 12, 12))


def test_source_section_can_be_inside_the_original_report_only():
    from app.assessments.research import decode_answer
    import json
    item = dict(stance="Buy", target_usd=123., report_markdown="Report\n## Sources\n- [Filing](https://issuer.test/doc)")
    for body in (item, "Answer\n" + chr(96)*3+"json\n"+json.dumps(item)+"\n"+chr(96)*3):
        assert decode_answer(body) == dict(item, sources=["https://issuer.test/doc"])
    for bad in [dict(item, report_markdown="[A link](https://issuer.test)"),
                dict(item, report_markdown="## Sources\n## Other\n[Unrelated](https://issuer.test)"),
                dict(item, stance="unknown")]:
        with pytest.raises(ValueError):
            decode_answer(bad)


def test_markdown_report_preceding_exact_summary():
    from app.assessments.research import decode_answer
    import json
    data = dict(stance="Buy", target_usd=101., sources=["https://example.org/"])
    suffix = "\n" + chr(96)*3 + "json\n" + json.dumps(data) + "\n" + chr(96)*3
    article = "# Example Company\n**Rating: BUY · target $101**\n## Cash flow\nCapacity has grown."
    assert decode_answer(article + suffix) == dict(data, report_markdown=article)
    alternate = article.replace("Rating: BUY", "Stance: **Buy**")
    separate = suffix.replace(json.dumps(data), json.dumps(dict(stance="Buy", target_usd=101.)))
    assert decode_answer(alternate + separate + "\n**Sources:** [Filing](https://example.org/)") == dict(
        data, report_markdown=alternate)
    for invalid in ("Writing my answer.", article.replace("BUY","HOLD"), ""):
        with pytest.raises(ValueError):
            decode_answer(invalid + suffix)


def test_quota_resumes_after_reset():
    t = datetime(2026, 12, 11, 21, 1, tzinfo=timezone.utc)
    assert reset_at(t, "You've hit your session limit · resets 1:30am (UTC)") == datetime(
        2026, 12, 12, 1, 32, tzinfo=timezone.utc)


def test_adjusted_comparison_requires_column_identity():
    header = ("Non-GAAP ($ in billions, except earnings per share) Q3 FY27 Q2 FY27 Q3 FY26 Q/Q* Y/Y* "
              "Revenue $117 $98 $57 20 % 101 % Diluted earnings per share $2.68 $2.22 $1.27 21 % 111 %")
    claim = "Non-GAAP diluted EPS was $2.68 versus $1.27 for the prior-year quarter, up 111%"
    facts = extract_issuer_eps(header, "issuer", "2026-11-11")
    matches = []
    assert not unsupported_claims([claim], [], facts, table_matches=matches) and len(matches) == 1
    for bad in [claim.replace("111%", "21%"), claim.replace("$1.27", "$2.22"),
                claim.replace("up", "down"), "FY2025 "+claim]:
        assert unsupported_claims([bad], [], facts)
    for wrong in (header.replace("Non-GAAP","GAAP"),header.replace("FY26","FY25")):
        assert unsupported_claims([claim], [], extract_issuer_eps(wrong,"issuer","2026-11-11"))


def test_bridge_uses_adjusted_and_not_constant_currency():
    doc = ("Three Months Ended September 30, 2026 2025 Percentage Change Y/Y Percentage Change Y/Y "
           "As Reported (GAAP) Impact from item As Adjusted (non-GAAP) "
           "As Reported (GAAP) Impact from item As Adjusted (non-GAAP) GAAP Constant Currency "
           "Net Impact from item Non-GAAP Non-GAAP Constant Currency Diluted earnings per share "
           "$4.92 $(0.03) $4.89 $3.72 $0.41 $4.13 32% 33% $(0.44) 18% 19%")
    facts = extract_issuer_eps(doc, "issuer", "2026-11-01")
    claim = "non-GAAP diluted EPS $4.89 vs $4.13, +18%"
    assert not unsupported_claims([claim], [], facts)
    assert unsupported_claims([claim.replace("18%", "19%")], [], facts)
    assert unsupported_claims([claim.replace("$4.89", "$4.92")], [], facts)


def test_judge_sees_terminal_conversion_separately():
    case = dict(blended=100.,eps_at_horizon=10.,operating_margin=.2,revenue_growth=.1,w_dcf=1.,
                dcf=dict(fcf_conversion=.55, terminal_conversion=.8, maturity_year=7, cash_flows=[
                    dict(phase="cash_settled_tail",cash_conversion=.8)]))
    item = scenario_packet({"cash_conversion":{"quarters":8}},{"base":case},90,5)["cases"]["base"]
    assert item["dcf_earnings_to_cash"] == .55 and item["dcf_terminal_conversion"] == .8
    assert item["dcf_conversion_path"] == [.8] and item["dcf_conversion_window"]["quarters"] == 8


def test_explicit_adjusted_eps_abstention_with_other_reported_numbers():
    facts = extract_issuer_eps("", "issuer", "2026-10-01")
    prefix = "GAAP pre-tax income of $100B includes 46% from investments and Q3 EPS fell 3%, and "
    denial = "no issuer-defined adjusted EPS was supplied, so adjusted growth is formally unknown"
    line = prefix + denial + " and the FY2027 consensus step-down is excluded."
    assert not unsupported_claims([line], [], facts)
    for bad in ("Adjusted EPS rose 9%, but " + denial,
                prefix + denial + " although we use a 3% increase",
                prefix + denial + ", but it fell 4%",
                prefix + denial + ", and adjusted EPS was $3.24"):
        assert unsupported_claims([bad], [], facts) == [bad]


def test_quarter_eps_verification_isolated_from_ytd_and_other_metrics():
    dates = "September 30, 2026 September 30, 2025 "
    release = ("Three Months Ended Nine Months Ended " + dates*2 + "Revenue $100 "
               "Non-GAAP net income per share - basic (2) $1.00 $0.96 $2.88 $2.59 "
               "Non-GAAP net income per share - diluted (2)(3) $1.00 $0.95 $2.87 $2.57")
    facts = extract_issuer_eps(release, "issuer", "2026-10-28")
    claim = "Non-GAAP diluted EPS was $1.00 vs $0.95 (+5.3%)"
    assert not unsupported_claims([claim + " while subscription revenue grew ~21%"], [], facts)
    for bad in (claim.replace("5.3%", "21%"), claim.replace("0.95", "0.96"), "Nine months " + claim,
                claim.replace("5.3%", "-5.3%"), "FY2026 " + claim,
                "Non-GAAP diluted EPS was $2.87 vs $2.57", claim + " versus the prior quarter"):
        assert unsupported_claims([bad], [], facts) == [bad]
    mismatched = extract_issuer_eps(release.replace("2025", "2024", 1),"issuer","2026-10-28")
    assert unsupported_claims([claim], [], mismatched)


def test_income_statement_quarter_header():
    text = "Three Months Ended Twelve Months Ended (In millions, except per share amounts) October 25, 2026"
    assert release_period(text) == date(2026,10,25)


@pytest.mark.asyncio
async def test_same_day_house_history_has_distinct_targets(db,client):
    db.add(Stock(ticker="ABC",name="One"))
    await db.commit()
    decision = SimpleNamespace(ticker="ABC",date=date.today(),reasoning="Reason",confidence="low",risk_flags=[],final_signal="HOLD")
    for target in (101, 121):
        r = await begin_run(db, "ABC", uuid4())
        await publish_decision(db, r.id, decision, dict(price_target=target,
             method={"status":"ready","target_date":"2030-06-15"}), {})
        await db.commit()
    response = await client.get("/api/track-record/performance?ticker=ABC")
    assert response.status_code == 200
    rows = response.json()["rows"]
    assert sorted(r["target"] for r in rows if r["author"]=="house") == [101,121]
    assert response.json()["summary"]["house"]["graded"] == 0
    assert (await client.get("/api/track-record/performance?months=0")).status_code == 422


def test_optional_analyst_marks_preserve_legacy_contract():
    from app.assessments.research import decode_answer
    old = dict(stance="Hold", report_markdown="Original", target_usd=110, sources=[])
    assert decode_answer(old) == old
    quoted = dict(old, quote_usd=96.5, quote_date="2026-12-11", required_return_pct=10.)
    assert decode_answer(quoted) == quoted
    assert "quote_usd" not in decode_answer(dict(quoted, quote_usd=False))


@pytest.mark.asyncio
async def test_earnings_exhibit_blocks_stale_financials(db):
    from app.forecast.issuer_guidance import check_forecast_period, ForecastAwaitingActuals
    from app.models.document import Document
    from datetime import timedelta
    period = date.today()-timedelta(days=30)
    db.add(Stock(ticker="BETA",name="Two"))
    await db.flush()
    db.add(Document(ticker="BETA",date=date.today(),doc_type="current_exhibit",source_url="https://issuer.test/exhibit",
                    title="Release",content=f"Company announces third quarter results. Three months ended {period:%B %d, %Y}."))
    await db.commit()
    with pytest.raises(ForecastAwaitingActuals):
        await check_forecast_period(db, "BETA")
    from app.valuation_model.target import compute_price_target
    row = await compute_price_target(db, "BETA", None, persist=False)
    assert row.price_target is None
    assert str(period) in row.method["issues"][0]


@pytest.mark.asyncio
async def test_missing_history_explains_coverage_instead_of_requesting_a_rerun(db):
    from app.valuation_model.target import compute_price_target
    db.add(Stock(ticker="THIN", name="No revenues"))
    await db.commit()
    row = await compute_price_target(db, "THIN", None, persist=False)
    assert row.price_target is None
    assert "quarters with revenue" in row.method["issues"][0]
    assert "Found 0" in row.method["issues"][0]


@pytest.mark.asyncio
async def test_revised_financials_invalidate_cache_without_a_new_period(db):
    from app.agents.fingerprints import statement_values, financial_marker
    from app.models.financial import Financial
    db.add(Stock(ticker="FIN",name="Financial"))
    await db.flush()
    q = Financial(ticker="FIN",period_end_date=date(2026,9,30),period="Q3",
                  as_of=date(2026,11,1),revenue=163.)
    db.add(q)
    await db.flush()
    before = await statement_values(db,"FIN")
    assert before
    q.as_of = date(2026,12,1)
    await db.flush()
    assert await statement_values(db,"FIN") == before
    q.revenue = 1385.
    await db.flush()
    assert await financial_marker(db,"FIN") == "2026-09-30"
    assert await statement_values(db,"FIN") != before
