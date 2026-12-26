"""A confirmation attests to the exact share ledger and cash, without recording amounts in receipts."""
from datetime import datetime, timedelta

from sqlalchemy import select

from app.accountability.contracts import digest
from app.accountability.store import lock, save_evidence, utcnow
from app.assessments.performance import positive
from app.models.accountability import ResearchEvidence as Evidence
from app.models.portfolio import PortfolioAccount, PortfolioPosition
from app.models.price import DailyPrice

CONFIRMATION = "confirmed-ledger-v1"


async def _identity(db, positions):
    account = await db.scalar(select(PortfolioAccount).order_by(PortfolioAccount.id).limit(1))
    if not account or account.cash is None or account.cash < 0 or not positions:
        return None
    rows = await db.execute(select(PortfolioPosition.ticker, PortfolioPosition.shares, PortfolioPosition.updated_at))
    shares = {t: [float(n), at.isoformat()] for t, n, at in rows if positive(n)}
    if set(shares) != set(positions):
        return None
    return digest(dict(cash=float(account.cash), updated=account.updated_at.isoformat(), shares=shares))


def _basis(p):
    if getattr(p, "estimated_weight", None) is not None:
        return "estimated"
    return "shares" if positive(p.shares) else "unknown"


async def confirm(db):
    """Explicit operator command after checking the ledger, never called by the website."""
    await lock(db, CONFIRMATION)
    positions = {p.ticker: p for p in await db.scalars(select(PortfolioPosition).with_for_update())}
    key = await _identity(db, positions)
    if not key or any(_basis(p) != "shares" for p in positions.values()):
        raise ValueError("Confirm actual shares and a nonnegative cash balance first.")
    return await save_evidence(db, dict(kind=CONFIRMATION, ledger=key, at=utcnow().isoformat()))


async def position_context(db, positions, expected, now):
    basis = {t: _basis(p) for t, p in positions.items()}
    result = dict(basis=basis, confirmed=False, as_of=None)
    if not positions:
        return dict(result, reason="No positions recorded.")
    if set(basis.values()) != {"shares"}:
        return dict(result, reason="Estimated or unknown positions. Sizing is off.")
    record = await db.scalar(select(Evidence.payload).where(Evidence.payload["kind"].astext == CONFIRMATION)
                             .order_by(Evidence.payload["at"].astext.desc()).limit(1))
    if not record or record["ledger"] != await _identity(db, positions):
        return dict(result, reason="Share counts and cash await confirmation.")
    at = datetime.fromisoformat(record["at"])
    result["as_of"] = at
    if not timedelta() <= now-at <= timedelta(days=7):
        return dict(result, reason="Book confirmation expired.")
    marks = set(await db.scalars(select(DailyPrice.ticker).where(
        DailyPrice.ticker.in_(positions.keys()), DailyPrice.date == expected, DailyPrice.volume > 0,
        DailyPrice.close > 0)))
    if marks != set(positions):
        return dict(result, reason="Missing marks on the same completed date.")
    return dict(result, confirmed=True, reason="Confirmed ledger. No automatic sizing or orders.")


if __name__ == "__main__":
    import argparse
    import asyncio
    from app.database import async_session

    async def main():
        parser = argparse.ArgumentParser()
        parser.add_argument("--confirm-shares-and-cash", action="store_true", required=True)
        parser.parse_args()
        async with async_session.begin() as db:
            print((await confirm(db)).id)

    asyncio.run(main())
