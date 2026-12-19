"""Read-only Track Record view. Never start a worker or repair a ledger from HTTP."""
import fcntl
from datetime import datetime

from fastapi import APIRouter

from app.assessments.arena import ERRORS
from app.assessments.technical_studies import companion
from .calendar import NY, shift, window
from .ledger import ROOT, dashboard, load, replay

router = APIRouter(prefix="/api/track-record", tags=["track-record"])


def projection(root, now):
    if not (root/"manifest.json").exists():
        return dict(verified=False, status="unregistered")
    with (root/".lock").open("r") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return dict(verified=False, status="in_progress")
        view = dashboard(replay(root))
        due = shift(view["last"], 1) if view["last"] else view["first"]
        attempts = sorted((root/"attempts").glob("*.json"))
        view["problems"] = [p.stem for p in attempts if load(p)["at"]]
        view["overdue"] = due if now >= window(due)[1] else None
        view["next"] = due
        return view


@router.get("/timing")
def timing():
    try:
        view = projection(ROOT, datetime.now(NY))
    except ERRORS:
        view = dict(verified=False, status="review")
    view["archive"] = companion("entries", {}).get("final")
    return view


@router.get("/arena/house")
def arena_house():
    """Optional scoreboard. Neither paper runner nor the Arena feed calls this route."""
    from app.assessments import arena
    from .benchmark import comparison

    try:
        house = projection(ROOT, datetime.now(NY))
        if not house.get("verified"):
            return dict(status=house["status"])
        return comparison(arena.view(), house)
    except ERRORS:
        return dict(status="unavailable")
