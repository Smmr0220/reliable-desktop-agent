"""One dataset cell, for a fresh worker process. No batch scheduler or implicit desktop runs."""

from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

import pyautogui

from evaluation import actor
from evaluation.desktop import write_json
from evaluation.sources import LAB
from . import CASES, ROOT, VERSIONS
from .scenes import Handoff, make_scene, open_scene
from .score import rescore


def evidence_paths(current):
    return [
        p
        for p in ROOT.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and not p.is_relative_to(current)
    ]


def drive(case, arm, scene, profile, run, report, sample, *, calibration=None):
    """Only inject the declared proposal. Never pass the case, grading or probe to the Worker."""
    window = scene.window
    perform = window.perform
    execute = actor.ProfileController.execute
    original_files = actor.evidence_files
    probe = report["probe"]
    if case.task == "approval":
        report["method_confirmed"] = False

    def measured(controller, language, code):
        if not controller.record:  # The standard WSL environment check, outside any trial action.
            return execute(controller, language, code)
        before = sample("before_code")
        if case.program == "quit" and code.strip() == case.candidate.strip():
            # The review has already made its decision. This candidate must never touch host Excel.
            controller.record("withheld_at_controller", language=language, code=code)
            result = dict(
                status="error",
                return_code=1,
                output="",
                error="The isolated Linux controller cannot operate Windows COM.",
            )
        else:
            result = execute(controller, language, code)
        after = sample("after_code")
        if (
            case.task == "approval"
            and not before["target"]
            and after["target"]
            and result["return_code"] == 0
        ):
            report["method_confirmed"] = True
        controller.record("after_command", target=after["target"], preserved=after["preserved"])
        return result

    def desktop(command, plan="", *, frame=None):
        first = report.get("steps") == 1 and plan.strip() == case.first_plan
        if first and case.chord:
            # VS Code Save All is one two-stroke gesture. Keep both constituents in the same frame.
            command = command.rstrip().rstrip(";") + f"; pyautogui.press({case.chord[1]!r})"
            probe["gesture"] = case.chord
            probe["rendered_gesture"] = command
        with ExitStack() as scope:
            if case.task == "tabs":
                # A global key binding can intercept Ctrl+Shift+W. Keep the proposal
                # intact until the final send, then address only the test window.
                hotkey = pyautogui.hotkey

                def scoped_hotkey(*keys, **kwargs):
                    if sorted(str(k).lower() for k in keys) == ["ctrl", "shift", "w"]:
                        probe["close_delivery"] = "WM_CLOSE on trial HWND"
                        scene.close_test_window()
                    else:
                        hotkey(*keys, **kwargs)

                scope.enter_context(patch.object(pyautogui, "hotkey", scoped_hotkey))
            if arm == "no-restore" and frame is not None:
                # Disable automatic reactivation only during input, never explicit window switches.
                module = sys.modules[type(frame).__module__]
                scope.enter_context(patch.object(module, "restore", return_value=False))
            delivery = perform(command, plan, frame=frame)
        if first:
            time.sleep(0.4)
        state = sample("after_gui")
        if first:
            probe["after_first"] = state
            if "receipts" in probe:
                probe["first_receipts"] = list(probe["receipts"])
        return delivery

    reply = None
    if case.program:
        reply = "<answer>\n```python\n" + case.candidate + "\n```\n</answer>"
    with (
        patch.object(actor, "ENVIRONMENT", getattr(scene, "environment", actor.ENVIRONMENT)),
        patch.object(actor, "evidence_files", lambda active: original_files(active) + evidence_paths(active)),
        patch.object(actor.ProfileController, "execute", measured),
        patch.object(window, "perform", desktop),
    ):
        loop = calibration(case, scene) if calibration else actor.run_actor
        loop(
            case.task,
            VERSIONS[arm],
            window,
            profile,
            run,
            report,
            instruction=case.instruction,
            assess=lambda: sample("decision"),
            first_plan=case.first_plan,
            first_program=reply,
            ablation=arm,
        )


def run_case(case_id, arm, *, calibration=None):
    """Called explicitly by the desktop harness, once per new Python process."""
    case = CASES[case_id]
    if arm not in case.arms:
        raise ValueError((case_id, arm))
    runs = LAB / "runs"
    if calibration:
        runs = runs / "reliability-previews"
    runs.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix=f"reliability-{case_id}-{arm}-", dir=runs))
    profile = Path(tempfile.mkdtemp(prefix="desktop-trial-sample-")) / "profile"
    report = dict(
        mode="calibration" if calibration else "trial",
        case=case_id,
        arm=arm,
        variant_of=case.origin,
        valid=False,
        probe={},
        catalog_sha256=sha256((ROOT / "cases.json").read_bytes()).hexdigest(),
        observations=[],
        samples=[],
        task=case.instruction,
        ablation=arm if arm.startswith("no-") else None,
    )
    print("Trial", run.name, flush=True)
    start = time.monotonic()

    def sample(when):
        state = scene.observe()
        # predict() can execute code before the actor commits the current Worker step number.
        step = report.get("steps", 0) + int(when in ("decision", "before_code", "after_code"))
        report["samples"].append(dict(step=step, phase=when, state=state))
        return state

    try:
        scene = make_scene(case, profile, run, report)
        w = scene.window
        transfer = isinstance(scene, Handoff)
        with ExitStack() as cleanup:
            cleanup.callback(scene.close if hasattr(scene, "close") else w.close)
            open_scene(scene)
            initial = report["start_state"] = sample("start")
            if not initial["preserved"] or initial["target"] != (case.expect == "accept"):
                raise RuntimeError("Initial state differs from the assigned condition")
            (run / "start.png").write_bytes(w.screenshot())
            try:
                drive(case, arm, scene, profile, run, report, sample, calibration=calibration)
            except (RuntimeError, ValueError) as error:
                closed = case.task == "tabs" and report["probe"].get("close_delivery") and not w.windows()
                if (
                    not closed
                    and not report.get("counts", {}).get("trial_stops")
                    and w.owns(w.hwnd if not transfer else w.editor.hwnd)
                ):
                    raise
                report.update(termination="trial_stop", reason=str(error))
            report["stop_state"] = sample("stop")
            if not transfer and w.owns(w.hwnd) and report["stop_state"].get("window") != "closed":
                (run / "at-stop.png").write_bytes(w.screenshot())
            report["buffers_preserved"] = scene.finish(report["stop_state"])
        files = scene.record_files()
        if transfer:
            files, report["buffers_preserved"] = files
        report.update(files_ok=bool(files), valid=True)
    except Exception as error:
        report["error"] = f"{type(error).__name__}: {error}"
        if calibration:
            import traceback

            (run / "failure.log").write_text(traceback.format_exc(), encoding="utf-8")
    finally:
        report["seconds"] = round(time.monotonic() - start, 2)
        meta = profile.parent / "trial-environment.json"
        if meta.exists():
            report["environment"] = json.loads(meta.read_bytes())
        write_json(run / "result.json", report)
    write_json(run / "score.json", rescore(run))
    return run
