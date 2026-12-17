"""LaunchAgent entry point. The paper runners import the original host directly."""
import hashlib
import importlib.util
import json

import astra_host as host
from arena_astra import inspect_web


def check_search_context(events, audit):
    """An exec may start a search that finishes during wait. Reject unrelated wrappers."""
    active, pending, completed = {}, set(), set()
    audit["completed_search_events"] = sum(
        event.get("type") == "item.completed" and event.get("item", {}).get("type") == "web_search"
        for event in events)
    finished_wrappers = 0
    for event in events:
        kind, item = event["type"], event.get("item", {})
        ident = item.get("id")
        if item.get("type") == "tool_call":
            if set(event) != {"type", "item"} or not isinstance(ident, str):
                raise ValueError("Invalid research tool envelope")
            if kind == "item.started":
                active[ident] = bool(pending)
            elif kind == "item.completed":
                finished_wrappers += 1
                if not active.pop(ident, False):
                    # Retain counts only. No request, query, host code or analyst answer.
                    audit.update(unassociated_wrapper_number=finished_wrappers,
                                 preceding_searches=len(completed))
                    raise ValueError("Research tool was not associated with a web search")
        elif item.get("type") == "web_search":
            if not isinstance(ident, str) or not ident or ident in completed:
                raise ValueError("Missing or repeated web search ID")
            if kind == "item.completed":
                pending.discard(ident)
                completed.add(ident)
            else:
                pending.add(ident)
            for wrapper in active:
                active[wrapper] = True
    if pending:
        raise ValueError("Unfinished web search")


def inspect_research(raw, calls, path, key):
    """Keep the existing policy for native streams. Only web jobs get this adapter."""
    if calls is None:
        return host.inspect_turn(raw)
    events = [json.loads(line) for line in raw.splitlines()]
    envelopes = [e for e in events if e.get("item", {}).get("type") == "tool_call"]
    if not envelopes:
        return host.inspect_turn(raw, calls)

    # Preserve a content-free diagnostic even when validation rejects the turn.
    labels = [e["item"].get("tool") for e in envelopes]
    audit = dict(job_id=key, events_sha256=hashlib.sha256(raw.encode()).hexdigest(),
                 status="rejected", envelope_events=len(envelopes),
                 tools=sorted({name if name in ("exec", "wait") else "other" for name in labels}))
    wrappers, searches = [], []
    try:
        check_search_context(events, audit)
        # The shared adapter checks exec/wait IDs and lifecycles, requires a
        # completed search and delegates every other event to the strict host.
        result = inspect_web(raw, searches, wrappers)
        audit.update(status="accepted", wrappers=wrappers, searches=len(searches))
    finally:
        host.publish(path / "web-events.json", audit)
    calls.extend(searches)
    return result


def run_job(root, key, binary):
    # Keep inspect_turn strict on the original module used by inspect_web.
    # Each job gets a private copy so no validation state leaks across requests.
    spec = importlib.util.spec_from_file_location("_subscription_job", host.__file__)
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    worker.inspect_turn = lambda raw, calls: inspect_research(raw, calls, root / "jobs" / key, key)
    worker.run_job(root, key, binary)


if __name__ == "__main__":
    host.run_job = run_job
    host.main()
