"""Verify dated private input bundles before any specialist calculations."""

import itertools
import json
import re
from datetime import date
from hashlib import sha256

from app.valuation_model.research_checks import CHECK, Snapshot
from app.valuation_model.specialist import ROOT

from .capital import dilution, liquidity, require
from .specialists import MODELS


def load_bundle(ticker, today, profile, root=ROOT):
    require(re.fullmatch(r"[A-Z0-9.-]{1,10}", ticker), "Unsupported ticker.")
    path = root / f"{ticker}.capital.json"
    if not path.is_file():
        return
    terms = json.loads(path.read_bytes(), parse_constant=lambda s: None)
    raw = (root / f"{ticker}.check.json").read_bytes()
    require(terms["check_sha"] == sha256(raw).hexdigest(), "The dated inputs have changed.")
    doc = CHECK.validate_json(raw)
    expected = {
        "bank": "bank",
        "property": "reit",
        "utility": "utility",
        "liquidity": "reinvestment",
        "treasury": "cycle",
    }
    require(
        ticker == doc.ticker == terms["ticker"] and expected[doc.kind] == profile,
        "Wrong listing or profile.",
    )
    captured, expires = (date.fromisoformat(terms[k]) for k in ("observed", "review_by"))
    require(
        doc.period <= doc.price_day <= doc.observed <= captured <= today <= expires
        and (expires - captured).days <= 90
        and (today - doc.period).days <= 150,
        "Refresh the supporting filing and capital inputs.",
    )
    links = doc.sources + terms["extra"]
    # The same strict SEC archive allowlist applies to all supplementary links.
    Snapshot(
        ticker=ticker,
        observed=captured,
        price_day=doc.price_day,
        period=doc.period,
        close=doc.close,
        sources=links,
    )
    require(len({link.split("/")[6] for link in links}) == 1, "Filing issuer mismatch.")
    doc.calculate()
    return doc, terms


def model_bundle(bundle, forecast, statements):
    doc, terms = bundle
    if statements:
        require(
            date.fromisoformat(statements[0]["end"]) <= doc.period,
            "Newer statement needs reconciliation.",
        )
    if doc.kind in MODELS:
        model = MODELS[doc.kind](doc, terms)
    else:
        require(
            forecast
            and forecast["as_of"] == terms["project"]
            and forecast["digest"] == terms["forecast"]
            and statements
            and statements[0]["end"] == str(doc.period),
            "Refresh the financing inputs for this forecast.",
        )
        if doc.kind == "treasury":
            ends = [date.fromisoformat(r["end"]) for r in statements]
            require(
                all(75 <= (a - b).days <= 100 for a, b in itertools.pairwise(ends)),
                "Nonconsecutive financials.",
            )
            model = dilution(doc, terms, forecast, statements)
        else:
            model = liquidity(doc, terms, forecast)
    if "scenarios" in model:
        for k in ("year1", "year3"):
            a, b, c = (model["scenarios"][s][k] for s in ("bear", "base", "bull"))
            require(0 < a < b < c, "Cases overlap or reverse. Review specialist assumptions.")
    return dict(
        **model,
        sources=doc.sources + terms["extra"],
        review_by=terms["review_by"],
        period=str(doc.period),
        observed=terms["observed"],
        reference=doc.close,
        price_day=str(doc.price_day),
    )
