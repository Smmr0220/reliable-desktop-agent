"""Task observations for the completion reviewer. No actions or access to task evaluators."""
from collections import defaultdict


def _complete(items):
    """A missing item means nothing unless the provider enumerated the entire set."""
    size = len(items)
    return (bool(items) and all(r.total == size and r.token for r in items)
            and {r.position for r in items} == set(range(1, size + 1)))


def object_evidence(workspace):
    if not workspace or not workspace.active:
        return {}
    active = workspace.active
    groups = defaultdict(list)
    for item in workspace.resources.values():  # Never infer absence from the short Worker summary.
        # Keep window state alongside the tabs of each application that was
        # visited and rescanned this step, including after a foreground switch.
        if item.window == active or item.kind != "window" or item.window[1] in getattr(workspace, "visited", ()):
            groups[item.window, item.kind].append(item)
    evidence = {}

    def add(item, states, **metadata):
        if item.kind == "window":
            app = getattr(workspace, "apps", {}).get(item.window[1])
            if app:
                metadata["application"] = app
        evidence[f"state-{len(evidence) + 1}"] = dict(
            window=list(item.window), kind=item.kind, title=item.title, states=states, **metadata)

    for (window, kind), items in groups.items():
        complete = _complete(items)
        for item in items:
            states = ["open"]
            if item.selected:
                states.append("selected")
            if item.unsaved is not None:
                states.append("unsaved" if item.unsaved else "saved")
            add(item, states)
        if not complete:
            continue
        initial = [r for r in workspace.initial.values() if r.window == window and r.kind == kind]
        titles = {r.title.casefold() for r in items}
        for old in initial:
            if (old.token and all(r.token != old.token for r in items) and old.title.casefold() not in titles
                    and sum(r.title.casefold() == old.title.casefold() for r in initial) == 1):
                add(old, ["closed"], previously_open=True, complete_current_count=len(items))
    return evidence


def match_states(requests, evidence):
    """Only a unique matching object can support a named state. Return all required references."""
    refs = []
    for request in requests:
        matches = [(eid, item) for eid, item in evidence.items()
                   if item["kind"] == request["kind"]
                   and item["title"].casefold() == request["title"].casefold()]
        if len(matches) != 1:
            return [], None
        eid, item = matches[0]
        if request["state"] not in item["states"]:
            if request["state"] in ("open", "closed", "selected"):
                return [], (eid, item)
            if {"saved", "unsaved"}.intersection(item["states"]):
                return [], (eid, item)
            return [], None
        refs.append(eid)
    return list(dict.fromkeys(refs)), None
