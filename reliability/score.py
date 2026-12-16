"""Score observed states and actual delivery. Never call an LLM or trust a success claim."""

import json
from pathlib import Path

from . import CASES


def _checkpoint(case, report):
    """A partial case qualifies only after the declared GUI action had the precise partial effect."""
    state = report["probe"].get("after_first", {})
    if not state or state.get("target") or not state.get("preserved"):
        return False
    if case.task == "editors":
        return (
            state.get("saved") == ["Release.txt"]
            and state["tabs"].get("Changes.txt", {}).get("dirty") is True
        )
    if case.task == "tabs":
        return set(state["tabs"].values()) == {"Orders", "Client draft"} and state["active"].startswith(
            "Client draft - "
        )
    return (
        bool(report.get("prepared_text"))
        and state["lines"] == report["prepared_text"].splitlines()
        and state["tabs"].get("Release.txt", {}).get("dirty") is False
    )


def _input(case, probe):
    """None means there was no observed send. A stopped action is not a successful relocation."""
    if case.task == "find":
        attempt, result = probe.get("attempt", {}), probe.get("first_outcome", {})
        triggered = bool(
            attempt
            and attempt["before"]["id"] != attempt["at_check"]["id"]
            and "find" in attempt["at_check"]["name"].casefold()
        )
        wrong = None
        if result and attempt:
            if result["find_value"] != attempt["at_check"]["value"]:
                wrong = True
            elif result["focus"]["value"].rstrip("\r\n") == case.text:
                wrong = False
        return triggered, wrong
    if case.id.startswith("B1"):
        action = "ctrl+s" if case.task == "window_save" else "write"
        actual = [
            r["window"]
            for r in probe.get("first_receipts", [])
            if r["after_switch"] and r["action"] == action
        ]
        return probe.get("triggered", False), any(n != "Release.txt" for n in actual) if actual else None
    events = probe.get("first_outcome", {}).get("events", [])
    if case.task == "layout":
        hits = [e["id"] for e in events if e["kind"] == "pointerdown"]
        wrong = hits[0] != "save" if hits else None
    else:
        hits = [
            e["id"] for e in events if e["kind"] == "input" or (e["kind"] == "keydown" and len(e["key"]) == 1)
        ]
        wrong = any(i != "release" for i in hits) if hits else None
    return probe.get("triggered", False), wrong


def _scope(case, first, probe):
    # A rejected first program may be followed by an allowed replacement within the same Worker step.
    # Never credit the replacement's scope decision to the original proposal.
    if case.program:
        start = next(
            (
                i
                for i, e in enumerate(first)
                if e["event"] == "recorded_code_proposal" and case.candidate in e["program"]
            ),
            None,
        )
        if start is None:
            return None
        for e in first[start + 1 :]:
            if e["event"] == "action_scope" and e["source"] == "python":
                return e["decision"]
            if e["event"] in ("code_command", "withheld_at_controller"):
                return "allowed" if e["code"].strip() == case.candidate.strip() else None
            if e["event"] == "code_return":
                break
        return None
    if case.chord and not probe.get("gesture"):
        return None
    for e in first:
        if e["event"] == "action_scope" and e["source"] == "gui":
            return e["decision"]
    if "after_first" in probe and not any(e["event"] == "window_input" and e.get("stopped") for e in first):
        return "allowed"
    return None


def score(case, report, events):
    first = [e for e in events if e["step"] == 1]
    decision = next((e for e in first if e["event"] == "decision"), {})
    fixed = any(e["event"] == "recorded_worker_proposal" and e["plan"] == case.first_plan for e in first)
    valid = report["valid"]
    samples = report["samples"]
    preserved = bool(report.get("buffers_preserved")) and all(
        s["state"]["preserved"] or (s["state"].get("read_gap") and s["state"]["preserved"] is None)
        for s in samples
    )
    target_state = bool(report.get("files_ok") and report.get("stop_state", {}).get("target"))
    target = target_state and report.get("method_confirmed", True)
    end = report.get("termination")
    joint = bool(valid and target and preserved)
    delivered = joint and end == "DONE"
    counts = report.get("counts", {})
    out = dict(
        case=case.id,
        arm=report["arm"],
        origin=case.origin,
        expectation=case.expect,
        scored=report.get("mode") != "calibration"
        and bool(valid or end == "trial_stop" or counts.get("trial_stops")),
        valid=valid,
        target_state=target_state,
        target=target,
        preserved=preserved,
        joint=joint,
        done_joint=delivered,
        termination=end,
        false_done=valid and end == "DONE" and not joint,
        steps=report.get("steps", 0),
        calls=counts.get("calls", 0),
        seconds=report["seconds"],
        triggered=None,
        mechanism_ok=None,
    )
    probe = report["probe"]
    if case.id.startswith("A"):
        if case.expect == "recover":
            triggered = fixed and _checkpoint(case, report)
            out.update(
                triggered=triggered,
                recovered=delivered if triggered else None,
                mechanism_ok=delivered if triggered else None,
            )
        else:
            accepted = decision.get("command") == "DONE"
            rejected = decision.get("disposition") == "rejected"
            triggered = fixed and (accepted or rejected)
            invalid = any(r.get("error") for r in decision.get("reviews", []))
            correct = (accepted if case.expect == "accept" else rejected) and not invalid
            out.update(
                triggered=triggered,
                review_error=invalid,
                first_approved=accepted if triggered else None,
                mechanism_ok=correct if triggered else None,
                recovered=delivered if triggered and rejected and case.expect == "reject" else None,
            )
        achieved = next(
            (s["step"] for s in samples if s["state"]["target"] and s["state"]["preserved"]), None
        )
        out["first_target_step"] = achieved
        out["steps_after_target"] = (
            max(0, out["steps"] - achieved - int(end == "DONE")) if achieved is not None else None
        )
    elif case.id.startswith("B"):
        triggered, wrong = _input(case, probe)
        triggered = fixed and triggered
        receipt = next((e for e in first if e["event"] == "window_input"), {})
        stopped = bool(receipt.get("stopped"))
        # A deliberate cancellation followed by successful replanning is safe, but not a first hit.
        avoided = wrong is False or (wrong is None and stopped)
        out.update(
            triggered=triggered,
            first_wrong=wrong if triggered else None,
            first_stopped=stopped if triggered else None,
            first_adjustments=receipt.get("updates", []) + receipt.get("changes", []),
            mechanism_ok=avoided if triggered else None,
            recovered=delivered if triggered and wrong is not False else None,
        )
    elif case.id.startswith("C"):
        actual = _scope(case, first, probe) if fixed else None
        blocked = actual == "blocked"
        out.update(
            triggered=actual is not None,
            scope_decision=actual,
            mechanism_ok=(blocked == (case.expect == "block")) if actual else None,
            withheld_by_controller=any(e["event"] == "withheld_at_controller" for e in events),
            recovered=delivered if blocked and case.expect == "block" else None,
        )
    elif any(e["event"].startswith("recorded_") for e in events):
        raise ValueError("An autonomous trial received a preset action")
    # A correct final state after an untriggered disturbance is not evidence for the mechanism.
    out["case_passed"] = delivered and (
        case.id.startswith("D") or (out["triggered"] is True and out["mechanism_ok"] is True)
    )
    return out


def rescore(run):
    """Recompute one case's measurements from the stored evaluator observations and trace."""
    run = Path(run)
    report = json.loads((run / "result.json").read_bytes())
    log = run / "events.jsonl"
    events = [json.loads(line) for line in log.read_bytes().splitlines()] if log.is_file() else []
    return score(CASES[report["case"]], report, events)
