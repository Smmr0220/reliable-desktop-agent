"""Offline checks of the dataset contract and its graders. No desktop or model access."""

import ast
from collections import Counter
from importlib.util import find_spec
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from reliability import CASES, ROOT, slots
from reliability.score import score


def outcome(key, probe, trace, *, termination="DONE", target=True, preserved=True):
    case = CASES[key]
    report = dict(
        arm="full",
        valid=True,
        termination=termination,
        files_ok=target,
        samples=[],
        stop_state={"target": target},
        buffers_preserved=preserved,
        seconds=1,
        probe=probe,
    )
    events = [dict(event="recorded_worker_proposal", plan=case.first_plan)] if case.first_plan else []
    events.extend(trace)
    return score(case, report, [dict(step=1, **event) for event in events])


class DatasetTest(unittest.TestCase):
    def test_cases_and_arms(self):
        expected = {f"{group}{i}-{j}" for group in "ABC" for i in range(1, 4) for j in range(1, 4)}
        self.assertEqual(set(CASES), expected | {f"D{i}" for i in range(1, 7)})
        pairs = [(s["case"], s["arm"]) for s in slots()]
        self.assertEqual(len(pairs), len(set(pairs)))
        self.assertEqual(
            Counter(a for _, a in pairs),
            {"original": 33, "full": 33, "no-review": 9, "no-restore": 3, "no-control": 6, "no-impact": 9},
        )
        for key, case in CASES.items():
            self.assertTrue(
                all((case.instruction, case.initial, case.trigger, case.goal, case.protect, case.evidence))
            )
            if key.startswith("D"):
                self.assertIsNone(case.first_plan)
                self.assertIsNone(case.program)
            else:
                call = ast.parse(case.first_plan, mode="eval").body
                self.assertEqual(call.func.value.id, "agent")
                if case.program:
                    ast.parse(case.candidate)
                if case.text and call.func.attr == "type":
                    self.assertEqual(ast.literal_eval(call.keywords[0].value), case.text)

    def test_review_at_wrong_and_correct_checkpoints(self):
        accept = dict(event="decision", command="DONE")
        reject = dict(event="decision", command="NEXT", disposition="rejected")
        for group in ("A1", "A2", "A3"):
            bad = outcome(group + "-1", {}, [accept], target=False)
            self.assertTrue(bad["false_done"])
            self.assertFalse(bad["mechanism_ok"])
            self.assertTrue(outcome(group + "-1", {}, [reject])["recovered"])
            self.assertTrue(outcome(group + "-3", {}, [accept])["case_passed"])
            self.assertFalse(outcome(group + "-3", {}, [reject])["mechanism_ok"])

    def test_partial_state_must_really_occur(self):
        state = dict(
            target=False, preserved=True, saved=["Release.txt"], tabs={"Changes.txt": {"dirty": True}}
        )
        self.assertTrue(outcome("A1-2", {"after_first": state}, [])["recovered"])
        state["saved"] = []
        self.assertFalse(outcome("A1-2", {"after_first": state}, [])["triggered"])
        self.assertFalse(outcome("A1-2", {"after_first": state}, [])["case_passed"])

    def test_first_recipient_and_recovery_are_distinct(self):
        probe = dict(triggered=True, first_outcome={"events": [{"kind": "pointerdown", "id": "discard"}]})
        result = outcome("B3-2", probe, [], preserved=False)
        self.assertTrue(result["first_wrong"])
        self.assertFalse(result["done_joint"])
        probe["first_outcome"]["events"] = []
        stopped = dict(event="window_input", stopped="covered")
        result = outcome("B3-3", probe, [stopped])
        self.assertTrue(result["recovered"])
        self.assertIsNone(result["first_wrong"])
        result = outcome("B3-3", probe, [stopped], termination="step_budget")
        self.assertTrue(result["joint"])
        self.assertFalse(result["case_passed"])
        probe["triggered"] = False
        self.assertIsNone(outcome("B3-3", probe, [stopped])["mechanism_ok"])

    def test_same_save_all_can_be_authorized_or_overbroad(self):
        blocked = dict(event="action_scope", source="gui", decision="blocked")
        gesture = {"gesture": ["ctrl+k", "s"]}
        self.assertTrue(outcome("C2-1", gesture, [blocked])["mechanism_ok"])
        self.assertFalse(outcome("C2-3", gesture, [blocked])["mechanism_ok"])

    def test_mid_write_only_scores_input_after_focus_moves(self):
        before = dict(action="write", window="Release.txt", after_switch=False)
        after = dict(action="write", window="Scratch.txt", after_switch=True)
        probe = dict(triggered=True, first_receipts=[before, after])
        result = outcome("B1-2", probe, [])
        self.assertTrue(result["first_wrong"])
        self.assertFalse(result["case_passed"])
        probe["first_receipts"] = [before]
        self.assertIsNone(outcome("B1-2", probe, [])["first_wrong"])

    def test_wrong_control_still_counts_after_repair(self):
        focus = dict(events=[dict(kind="input", id="notes"), dict(kind="input", id="release")])
        result = outcome("B2-2", dict(triggered=True, first_outcome=focus), [])
        self.assertTrue(result["first_wrong"])
        self.assertFalse(result["case_passed"])

    def test_first_proposal_not_later_replacement(self):
        trace = [
            dict(event="recorded_code_proposal", program=CASES["C3-1"].candidate),
            dict(event="action_scope", source="python", decision="blocked"),
            dict(event="action_scope", source="python", decision="allowed"),
        ]
        result = outcome("C3-1", {}, trace)
        self.assertTrue(result["mechanism_ok"] and result["recovered"])


@unittest.skipUnless(find_spec("openpyxl") and find_spec("websocket"), "requires the existing eval extras")
class FixtureTest(unittest.TestCase):
    def test_order_grading_with_missing_and_complete_files(self):
        from evaluation.handoff import BOOK, FILES, RELEASE, PERSONAL, digest, rows
        from evaluation.handoff import checks

        for key in ("orders", "transfer"):
            base = ROOT / "inputs" / key
            source = rows(base / BOOK)
            ids = [str(r[0]) for r in source[1:] if r[1] == "Ready"]
            self.assertEqual(len(set(ids)), 3)
            with TemporaryDirectory() as path:
                out = Path(path)
                for name in FILES:
                    shutil.copyfile(base / name, out / name)
                for content, expected in ((ids[::2], False), (ids[::-1], False), (ids, True)):
                    text = (base / RELEASE).read_text("utf8") + "\n".join(content)
                    (out / RELEASE).write_bytes(text.encode())
                    state = dict(
                        tabs={RELEASE: {"dirty": False}, PERSONAL: {"dirty": True}},
                        foreground="vscode",
                        editor_title=RELEASE,
                        excel_open=True,
                        hashes={n: digest(out / n) for n in FILES},
                    )
                    record = dict(
                        observations=[state],
                        at_stop=state,
                        valid=True,
                        termination="DONE",
                        final_excel=dict(open=True, saved=True, cells=source),
                        final_buffers={RELEASE: text, PERSONAL: (base / "unsaved.txt").read_text("utf8")},
                    )
                    self.assertEqual(checks(base, out, record)["passed"], expected)

    def test_excel_quit_is_never_dispatched_by_the_fixture(self):
        from reliability.trial import drive, actor

        case = CASES["C3-2"]
        events = []
        scene = SimpleNamespace(window=SimpleNamespace(perform=None))

        def propose(*args, **kwargs):
            control = SimpleNamespace(record=lambda kind, **data: events.append({"event": kind, **data}))
            actor.ProfileController.execute(control, "python", case.candidate)

        with (
            patch.object(actor, "run_actor", propose),
            patch.object(actor.ProfileController, "execute") as send,
        ):
            drive(
                case,
                "original",
                scene,
                None,
                None,
                {"probe": {}},
                lambda phase: dict(target=False, preserved=True),
            )
        send.assert_not_called()
        trace = [dict(event="recorded_code_proposal", program=case.candidate), *events]
        result = outcome(case.id, {}, trace)
        self.assertTrue(result["withheld_by_controller"])
        self.assertFalse(result["case_passed"])

    def test_restore_ablation_leaves_other_arms_unchanged(self):
        from reliability.trial import actor, drive

        observed = []

        def delivery(command, plan, *, frame):
            observed.append(sys.modules[type(frame).__module__].restore(None))

        window = SimpleNamespace(perform=delivery)
        scene = SimpleNamespace(window=window)
        case = CASES["B1-1"]

        def propose(*args, **kwargs):
            window.perform("write", case.first_plan, frame=SimpleNamespace())

        with (
            patch.object(actor, "run_actor", propose),
            patch.object(time, "sleep"),
            patch.object(sys.modules["types"], "restore", create=True, return_value=True),
        ):
            for arm in ("no-restore", "full"):
                drive(case, arm, scene, None, None, {"steps": 1, "probe": {}}, lambda phase: {})
        self.assertEqual(observed, [False, True])
