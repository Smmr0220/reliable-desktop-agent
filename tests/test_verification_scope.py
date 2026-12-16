from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from desktop_agent.agents.verification import Verification


class VerificationScopeTest(unittest.TestCase):
    def test_met_condition_can_have_a_null_missing_fact_with_current_evidence(self):
        for status, refs, missing, expected in (
            ("met", ["screen-1"], None, True),
            ("met", [], None, False),
            ("met", ["another-task"], None, False),
            ("met", ["screen-1"], 17, False),
            ("unknown", ["screen-1"], None, False),
            ("contradicted", ["screen-1"], "The item is still pending.", False),
        ):
            with self.subTest(status=status, refs=refs, missing=missing):
                judge = Verification({}, "windows")
                judge.conditions = {"C1": "The item is ready."}
                frame = judge.observe(1, b"current", None)
                raw = {"covers_goal": True, "checks": [{"condition_id": "C1", "status": status,
                        "evidence_ids": refs, "missing_fact": missing}]}
                with patch.object(judge, "ask", return_value=raw):
                    verdict = judge.review_completion("Mark the item ready.", frame)
                self.assertEqual(verdict["approved"], expected)

    def test_complete_current_set_can_change_a_review_with_the_same_screen(self):
        from types import SimpleNamespace
        from desktop_agent.agents.workspace import Resource

        window = (74, 17)

        def group(titles, total):
            rows = [Resource(window, "tab", name, (name,), selected=i == 1, position=i, total=total)
                    for i, name in enumerate(titles, 1)]
            return {item.key: item for item in rows}

        original = group(["Catalog", "Options", "Notes"], 3)
        workspace = SimpleNamespace(active=window, initial=original, resources=original)
        judge = Verification({}, "windows")
        judge.conditions = {"C1": "The Options tab is closed."}
        judge.signals = {"C1": {"exact": True, "object_states": [
            {"kind": "tab", "title": "Options", "state": "closed"}]}}

        def answer(_prompt, payload, _frames):
            return {"covers_goal": True, "checks": [{"condition_id": "C1", "status": "met",
                    "observed": "The crop does not show Options.", "evidence_ids": [payload["current_image"]]}]}

        with patch.object(judge, "ask", side_effect=answer):
            for step, (current, status) in enumerate([
                    (original, "contradicted"),
                    (group(["Catalog", "Notes"], 3), "unknown"),
                    (group(["Catalog", "Notes"], 2), "met")], 1):
                workspace.resources = current
                frame = judge.observe(step, b"same screenshot", None, workspace)
                result = judge.review_completion("Close Options.", frame)
                self.assertFalse(result["cached"])
                self.assertEqual(result["checks"][0]["status"], status)
                self.assertEqual(result["approved"], status == "met")
            ref, = result["checks"][0]["evidence_ids"]
            self.assertEqual(result["current_objects"][ref]["states"], ["closed"])

    def test_only_executed_commands_invalidate_prior_reads(self):
        read = dict(step=1, action="```bash\ncat counts.csv\n```",
                    result=dict(status="ok", return_code=0, output="apples,17"))
        for status in ("skipped", "blocked", "error", "ok"):
            with self.subTest(status=status):
                judge = Verification({}, "windows")
                other = dict(step=2, result=dict(status=status))
                judge.observe(2, b"screen", {"execution_history": [read, other]})
                self.assertEqual("call-1-command-1" in judge.readbacks, status in ("skipped", "blocked"))

    def test_summary_uses_cited_output_without_repeating_a_line(self):
        judge = Verification({}, "windows")
        judge.conditions = {"C1": "The inventory has 17 apples."}
        for language, source, valid in [
            ("python", "print(inventory.total('apples'))", True),
            ("bash", "cat counts.csv", True),
            ("python", "print('apples,17')", False),
            ("python", "p = Path('counts.csv')\nprint('apples,17')", False),
            ("bash", "echo 'apples,17'", False),
            ("python", "a = p.read_text()\np.write_text('changed')\nprint(a)", False),
        ]:
            with self.subTest(source=source):
                judge.readbacks = {"cmd": (language, source, "apples,17")}
                row = dict(condition_id="C1", evidence_ids=["cmd"], evidence_kind="validated_readback",
                           observed="The inventory shows 17 apples.")
                self.assertEqual(judge.has_readback(row), valid)
                self.assertFalse(judge.has_readback(dict(row, output_quote="apples,20")))

    def test_unusable_command_does_not_cancel_independent_visual_evidence(self):
        from io import BytesIO
        from PIL import Image

        with BytesIO() as buf:
            Image.new("RGB", (320, 180), "gray").save(buf, format="PNG")
            screen = buf.getvalue()
        for effect, approved in [(False, True), (True, False)]:
            with self.subTest(requires_effect=effect):
                judge = Verification({}, "windows")
                goal = "Confirm the saved setting is active." if effect else "Confirm the displayed value."
                judge.conditions = {"C1": goal}
                judge.signals = {"C1": dict(exact=True, requires_effect=effect)}
                frame = judge.observe(2, screen, {"execution_history": [
                    dict(step=1, action="read", result=dict(status="error", return_code=1))]})
                row = dict(condition_id="C1", status="met", focus=[500, 500], evidence_kind="application_state",
                           observed="The editor shows the value.", evidence_ids=[frame])
                detail = frame + "-detail-C1"
                final = dict(row, evidence_kind="validated_readback", evidence_ids=["call-1-command-1", detail])
                with patch.object(judge, "ask", side_effect=[
                    dict(covers_goal=True, checks=[row]), dict(covers_goal=True, checks=[final])]):
                    verdict = judge.review_completion(goal, frame)
                self.assertIsNone(verdict["error"])
                self.assertEqual(verdict["approved"], approved)
                if approved:
                    self.assertEqual(verdict["checks"][0]["evidence_ids"], [detail])

    def test_a_completed_lookup_can_precede_an_unfinished_user_goal(self):
        judge = Verification({}, "windows")
        judge.conditions = {"C1": "Update the selected item's name and save it."}
        frame = judge.observe(2, b"post-delegation", {
            "execution_history": [{"step": 1, "action": "Read the selected item",
                                    "result": {"status": "ok", "return_code": 0, "output": "Existing name"}}]})
        # The read succeeded, but the user's requested update is still outstanding.
        def answer(_prompt, payload, _frames):
            return {"checks": [{"condition_id": next(iter(payload["conditions"])), "status": "met",
                                "evidence_ids": ["call-1-command-1"], "missing_fact": ""}],
                    "covers_goal": False, "missing_requirement": "The user also asked to save the later change."}
        with patch.object(judge, "ask", side_effect=answer):
            whole = judge.review_completion("Update the selected item's name and save it.", frame)
        self.assertFalse(whole["approved"])
        self.assertIn("save", whole["missing_requirement"])


if __name__ == "__main__":
    unittest.main()
