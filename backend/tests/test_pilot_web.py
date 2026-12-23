"""Read-only pilot endpoints with standalone models and synthetic archive receipts."""
import pytest
from fastapi.testclient import TestClient

from app.accountability.contracts import digest
from app.config import settings
from app.database import get_db
from app.main import app
from app.valuation_model.pilot import portfolio_comparison, receipts
from tests.test_pilot_now_analysts import reports  # noqa: F401 (shared synthetic fixture)
from tests.test_pilot_now_independent import _baseline as now_baseline
from tests.test_pilot_portfolio import _baseline as tesla_baseline


@pytest.fixture
def pilot(monkeypatch):
    def forbid_db():
        pytest.fail("The pilot route must run without a database")

    monkeypatch.setitem(app.dependency_overrides, get_db, forbid_db)
    monkeypatch.setattr(settings, "independent_valuation_baseline", None)
    # Avoid starting the scheduler and worker tasks in the app lifespan.
    client = TestClient(app)
    try:
        yield client
    finally:
        client.close()


def _url(ticker):
    return f"/api/stocks/{ticker}/independent-valuation"


@pytest.mark.parametrize(("ticker", "prices"), [
    ("NOW", [20.35, 57.86, 103.11]),
    ("AMZN", [57.16, 140.94, 203.04]),
    ("MU", [218.85, 555.43, 1029.30]),
    ("TSLA", [4.71, 30.04, 136.01]),
    ("FLEX", [16.00, 63.53, 122.21]),
])
def test_standalone_endpoint(pilot, ticker, prices):
    response = pilot.get(_url(ticker.lower()))
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    data = response.json()
    assert data["ticker"] == ticker and data["as_of"] == "2026-12-21"
    assert data["archive"] is None and data["archive_status"] == "unconfigured"
    assert data["sources"] and all(s["url"].startswith("https://") for s in data["sources"])
    cases = data["cases"]
    assert set(cases) == {"bear", "base", "bull"}
    assert [round(cases[k]["today"], 2) for k in ("bear", "base", "bull")] == prices
    for case in cases.values():
        assert case["assumptions"] and case["month_12"] > 0 and case["month_36"] > 0
        parent = case["legs"][0]
        value = 0
        for leg in case["legs"]:
            assert leg["shares"] > 0
            assert len(leg["quarters"]) >= 12 and len(leg["annual"]) >= 3
            for rows in (leg["quarters"], leg["annual"]):
                assert all({"end", "revenue", "fcff", "ebit", "capex"} <= r.keys() for r in rows)
                assert [r["end"] for r in rows] == sorted({r["end"] for r in rows})
            value += leg["explicit"] + leg["terminal"] + leg["claims"]
        assert value / parent["shares"] == pytest.approx(case["today"])
        if ticker == "FLEX":
            package = case["package"]
            assert package["retained_value"] > 0
            assert package["ex_parent"] + package["distributed"] == pytest.approx(case["today"])
        else:
            assert len(case["legs"]) == 1
    grid = data["grid"]
    assert len(grid) == 9 and data["stresses"]
    assert grid[1]["price"] > grid[4]["price"] == cases["base"]["today"] > grid[7]["price"]
    assert grid[3]["price"] < grid[4]["price"] < grid[5]["price"]
    base = cases["base"]["legs"][0]
    assert grid[4]["rate"] == base["rate"] and grid[4]["margin"] == base["margin"]
    if ticker == "AMZN":
        assert base["gap"] > 0 and base["first_gap"]
        assert any(test["funded"] for test in data["stresses"])
    if ticker == "NOW":
        assert base["annual"][3]["ebit"] is None and base["annual"][3]["capex"] is None


def test_unknown_ticker_and_write_methods(pilot):
    assert pilot.get(_url("MSFT")).status_code == 404
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert pilot.request(method, _url("NOW")).status_code == 405


def _configure(tmp_path, payload):
    key = receipts.seal(tmp_path, "baseline", payload)
    path = tmp_path / f"{key}.json"
    settings.independent_valuation_baseline = path
    return path


def test_tesla_archive_is_private_read_only_and_rechecked(pilot, monkeypatch, tmp_path):
    url = _url("TSLA")
    standalone = pilot.get(url).json()
    baseline = tesla_baseline()
    report = baseline["issuers"]["TSLA"]["reports"]["astra"]
    monkeypatch.setitem(portfolio_comparison.PINNED["TSLA"], "astra", digest(report))
    path = _configure(tmp_path, baseline)
    before = path.read_bytes()
    response = pilot.get(url)
    data = response.json()
    assert data["archive_status"] == "ready" and data["cases"] == standalone["cases"]
    assert path.read_bytes() == before and list(tmp_path.iterdir()) == [path]
    assert all(k not in response.text for k in ("report_markdown", "report_id", "fixture", path.name))
    astra, = data["archive"]["reports"]
    assert astra["author"] == "astra" and astra["weighted"] == 171 and astra["target"] == 196
    assert astra["near"] is None and astra["near_independent"] is None
    assert astra["steps"][-1]["price"] == astra["target"]
    assert sum(s["change"] for s in astra["steps"]) == pytest.approx(
        astra["target"] - astra["steps"][0]["price"])

    # A stale replay must never survive corruption or loss of the configured archive.
    path.write_bytes(before.replace(b"fixture", b"tampered"))
    for exists in (True, False):
        if not exists:
            path.unlink()
        response = pilot.get(url)
        assert response.json() == dict(standalone, archive_status="unavailable")
        assert str(tmp_path) not in response.text and "tampered" not in response.text
    settings.independent_valuation_baseline = None
    path.write_bytes(before)
    assert pilot.get(url, params={"baseline": str(path), "path": str(path)}).json() == standalone


def test_now_archive_includes_dated_benchmarks(pilot, tmp_path, reports):
    baseline = now_baseline(reports)
    baseline["issuers"]["NOW"]["house"]["as_of"] = baseline["as_of"]
    _configure(tmp_path, baseline)
    data = pilot.get(_url("NOW")).json()
    assert data["archive_status"] == "ready"
    a = data["archive"]
    assert a["house"]["target_date"] == "2027-12-21" and a["house"]["target"] == 52
    assert len(a["benchmarks"]) == 3 and a["reverse"]
    assert {r["author"]: r["target"] for r in a["reports"]} == {"astra": 45.9, "opus": 36.8}
    base = data["cases"]["base"]
    for r in a["reports"]:
        assert r["near_independent"] == base["month_12"]
        assert r["steps"][0]["price"] == base["month_36"]
        assert r["steps"][-1]["price"] == r["target"]
