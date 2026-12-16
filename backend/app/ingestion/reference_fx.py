"""Append exact-date ECB observations for EUR issuers with USD listings."""
from datetime import date, datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select

from app.models.price import DailyPrice

URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml"
NY = ZoneInfo("America/New_York")
NS = "{http://www.ecb.int/vocabulary/2002-08-01/eurofxref}"


def usd_per_euro(xml, day):
    if len(xml) > 512_000 or "<!" in xml:
        raise ValueError("Invalid ECB feed.")
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise ValueError("Malformed ECB feed.") from exc
    rows = root.findall(f"./{NS}Cube/{NS}Cube[@time='{day}']")
    quotes = rows[0].findall(f"./{NS}Cube[@currency='USD']") if len(rows) == 1 else []
    if len(quotes) != 1:
        raise ValueError("Missing or ambiguous USD observation for the exact listing date.")
    rate = float(quotes[0].get("rate", "nan"))
    if not math.isfinite(rate) or rate <= 0:
        raise ValueError("Invalid EUR reference rate.")
    return rate


def _path(folder: Path, day: date):
    return folder / "fx" / f"ecb-eur-usd-{day}.json"


def matched_rate(folder, day, today):
    path = _path(folder, day)
    if not path.exists():
        return None
    data = json.loads(path.read_bytes())
    try:
        timestamp = datetime.fromisoformat(data["observed_at"])
        xml = data["xml"]
        if (timestamp.tzinfo is None or not day <= timestamp.astimezone(NY).date() <= today
                or data["source"] != URL or data["date"] != str(day)
                or hashlib.sha256(xml.encode()).hexdigest() != data["sha256"]):
            raise ValueError
        return dict(date=str(day), observed_at=data["observed_at"], source=URL,
                    sha256=data["sha256"], usd_per_local=usd_per_euro(xml, day))
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("The saved exchange-rate observation needs verification.") from exc


def save_observation(folder, day, xml, now):
    """Create once, with the complete source. Never overwrite a conflicting rate."""
    today = now.astimezone(NY).date()
    if now.tzinfo is None or not 0 <= (today - day).days <= 7:
        raise ValueError("A recent completed listing date is required.")
    rate = usd_per_euro(xml, day)
    path = _path(folder, day)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = dict(date=str(day), source=URL, observed_at=now.isoformat(), xml=xml,
                  sha256=hashlib.sha256(xml.encode()).hexdigest())
    with NamedTemporaryFile(mode="w", dir=path.parent) as tmp:
        json.dump(record, tmp)
        tmp.flush()
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            pass
    saved = matched_rate(folder, day, today)
    if not saved or saved["usd_per_local"] != rate:
        raise ValueError("A conflicting ECB observation needs review.")
    return saved


async def refresh_euro_reference(db, ticker):
    from app.valuation_model.routes import route_for
    from app.valuation_model.specialist import ROOT

    if ((route_for(ticker) or {}).get("reporting_currency") != "EUR"
            or not (ROOT / f"{ticker}.json").is_file()):
        return
    today = datetime.now(NY).date()
    day = await db.scalar(select(DailyPrice.date).where(
        DailyPrice.ticker == ticker, DailyPrice.date < today, DailyPrice.volume > 0,
        DailyPrice.close > 0, DailyPrice.close < float("inf")).order_by(DailyPrice.date.desc()).limit(1))
    if not day or (today-day).days > 7 or matched_rate(ROOT, day, today):
        return
    async with httpx.AsyncClient(timeout=12.) as client:
        response = await client.get(URL)
        response.raise_for_status()
    return save_observation(ROOT, day, response.content.decode("utf-8"), datetime.now(timezone.utc))
