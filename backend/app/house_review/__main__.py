"""Preview by default. --register seals the inception cohort exactly once."""

import argparse
import asyncio
from collections import Counter

from app.accountability.store import utcnow
from app.database import async_session
from app.models.accountability import ResearchEvidence

from .registry import build, get_opening, start, universe, versioned


async def main(register):
    async with async_session.begin() as db:
        opening = await start(db) if register else await get_opening(db)
        if opening:
            print("Opening receipt", opening.id)
            ids = list(opening.payload["receipts"].values())
            rows = [
                r.payload["result"]
                for r in await db.scalars(versioned().where(ResearchEvidence.id.in_(ids)))
            ]
            if len(rows) != len(ids):
                raise ValueError("Missing inception receipt")
        else:
            print("Preview only")
            tickers, study = await universe(db)
            now = utcnow()
            rows = [(await build(db, t, now, technical=t in study))[0] for t in sorted(tickers)]
        for result in sorted(rows, key=lambda r: r["ticker"]):
            print(result["ticker"], result["status"], result["title"])
        print(
            len(rows),
            dict(Counter(r["status"] for r in rows)),
            "Matched price",
            sum(r["forecast_test"] for r in rows),
            "Matched entry",
            sum(r["decision_test"] for r in rows),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--register", action="store_true")
    asyncio.run(main(parser.parse_args().register))
