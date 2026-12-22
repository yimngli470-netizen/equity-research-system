"""LaunchAgent entry point. The paper runners import the original host directly."""
import hashlib
import importlib.util
import json

import astra_host as host


def check_search_context(events, audit):
    """An exec may start a search that finishes during wait. Reject unrelated wrappers."""
    active, seen, wrappers = {}, set(), []
    linked, pending, completed = set(), set(), set()
    in_turn = False
    audit["completed_search_events"] = sum(
        event.get("type") == "item.completed" and event.get("item", {}).get("type") == "web_search"
        for event in events)
    for event in events:
        kind, item = event["type"], event.get("item", {})
        if kind in ("turn.started", "turn.completed"):
            in_turn = kind == "turn.started"
        ident = item.get("id")
        if item.get("type") == "tool_call":
            tool = item.get("tool")
            if (not in_turn or set(event) != {"type", "item"} or set(item) != {"type", "id", "tool"}
                    or not isinstance(ident, str) or not ident or tool not in ("exec", "wait")):
                raise ValueError("Invalid research tool envelope")
            if kind == "item.started" and ident not in seen:
                seen.add(ident)
                active[ident] = tool
                if pending:
                    linked.add(ident)
            elif kind == "item.completed" and active.pop(ident, None) == tool:
                if ident not in linked:
                    # Retain counts only. No request, query, host code or analyst answer.
                    audit.update(unassociated_wrapper_number=len(wrappers) + 1,
                                 preceding_searches=len(completed))
                    raise ValueError("Research tool was not associated with a web search")
                wrappers.append(dict(id=ident, tool=tool))
            else:
                raise ValueError("Unmatched tool event")
        elif item.get("type") == "web_search":
            if not isinstance(ident, str) or not ident or ident in completed:
                raise ValueError("Missing or repeated web search ID")
            if kind == "item.completed":
                pending.discard(ident)
                completed.add(ident)
            else:
                pending.add(ident)
            linked.update(active)
    if pending:
        raise ValueError("Unfinished web search")
    if active:
        raise ValueError("Incomplete tool lifecycle")
    return wrappers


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
    searches = []
    try:
        wrappers = check_search_context(events, audit)
        # Only remove validated transport envelopes. The strict host must
        # still accept the complete turn, including every underlying event.
        inner = "\n".join(line for line, event in zip(raw.splitlines(), events)
                          if event.get("item", {}).get("type") != "tool_call")
        result = host.inspect_turn(inner, searches)
        if not searches:
            raise ValueError("No completed web research")
        audit.update(status="accepted", wrappers=wrappers, searches=len(searches))
    finally:
        host.publish(path / "web-events.json", audit)
    calls.extend(searches)
    return result


def run_job(root, key, binary):
    # Each job gets a private copy so no validation state leaks across requests.
    spec = importlib.util.spec_from_file_location("_subscription_job", host.__file__)
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    worker.inspect_turn = lambda raw, calls: inspect_research(raw, calls, root / "jobs" / key, key)
    worker.run_job(root, key, binary)


if __name__ == "__main__":
    host.run_job = run_job
    host.main()
