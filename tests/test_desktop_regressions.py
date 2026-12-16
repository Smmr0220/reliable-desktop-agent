"""Reproduce decisions from compact desktop observations without sending real input."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

LAB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(LAB / "src"), str(LAB)]
from desktop_agent import runtime
from desktop_agent.agents import window_input as wi
from desktop_agent.agents.agent import DesktopAgent
from desktop_agent.agents.grounding import OSWorldACI
from desktop_agent.agents.impact import ImpactReview
from desktop_agent.agents.verification import Verification
from desktop_agent.agents.workspace import Resource, Workspace
from desktop_agent.core.mllm import ModelBudget, ModelBudgetReached, LMMAgent
from desktop_agent.memory.procedural_memory import PROCEDURAL_MEMORY
from desktop_agent.utils.common_utils import parse_agent_action
from desktop_agent.utils.local_env import LocalEnv

WINDOW = (123, 42)
FIXTURE = Path(__file__).parent / "fixtures" / "observations.json"


def recorded(case):
    return json.loads(FIXTURE.read_bytes())[case]


def agent(env=None):
    engine = {"engine_type": "openai", "model": "offline", "api_key": "unused"}
    aci = OSWorldACI(env, "windows", engine, runtime.ground_engine_params(), 3840, 2160)
    return DesktopAgent(engine, aci, platform="windows", max_trajectory_length=2)


class AuditReplay(unittest.TestCase):
    def test_tools_follow_the_controller(self):
        gui = agent()
        prompt = gui.executor.generator_agent.system_prompt
        self.assertNotIn("call_code_agent", prompt)
        self.assertNotIn("osworld-public-evaluation", prompt)
        with self.assertRaises(ValueError):
            parse_agent_action(gui.grounding_agent, "agent.call_code_agent()")
        local = agent(LocalEnv())
        self.assertIn("call_code_agent", local.executor.generator_agent.system_prompt)
        parse_agent_action(local.grounding_agent, "agent.call_code_agent()")
        self.assertNotIn("bash", PROCEDURAL_MEMORY.code_prompt(("python",)).casefold())
        self.assertIn("```bash", PROCEDURAL_MEMORY.code_prompt(("python", "bash")))

    def test_observed_screen_bounds_before_and_after_relocation(self):
        logs = recorded("screen_bounds")
        controls = SimpleNamespace(grounding=SimpleNamespace(width=3840, height=2160),
                                   click_point=lambda point, report: point, expected=True)
        frame = wi.WindowFrame(WINDOW, [(WINDOW, (0, 0, 7680, 2160))], controls)
        with patch("pyautogui.click") as send, patch.object(wi, "window_at", return_value=WINDOW):
            before = Mock()
            outside = frame.deliver(wi.desktop_calls(logs["10"]), before=before)
            self.assertEqual(outside.decision, "REDECIDE")
            self.assertIn("3850", outside.stopped)
            before.assert_not_called()
            inside = logs["3"]
            self.assertEqual(frame.deliver(wi.desktop_calls(inside)).decision, "KEEP")
            controls.click_point = lambda point, report: (3850, 85)
            self.assertEqual(frame.deliver(wi.desktop_calls(inside)).decision, "REDECIDE")
            send.assert_called_once_with(740, 29, clicks=1, button="left")

    def test_reused_tab_id_does_not_transfer_save_permission(self):
        report = recorded("reused_id")
        workspace = Workspace("Save Changes.txt only.")
        workspace.apps = {42: "Code.exe"}
        review = ImpactReview(workspace, {})
        def observe(stage):
            items = {name: Resource(WINDOW, "document", name, tuple(tab["id"]), tab["dirty"])
                     for name, tab in report[stage].items()}
            workspace.resources = {r.key: r for r in items.values()}
            return items

        def scope(prompt, data):
            return dict(save=[x["id"] for x in data["items"] if x["title"] == "Changes.txt"],
                        close=[], edit=[], quit=False)

        def denied(item):
            return review._decide("gui", "save", WINDOW, {"save": [item]})

        with patch.object(review, "_ask", side_effect=scope) as ask:
            old = observe("initial")
            review.bind(WINDOW)
            self.assertFalse(denied(old["Changes.txt"]))
            new = observe("at_stop")
            self.assertEqual(old["Changes.txt"].token, new["Personal.txt"].token)
            self.assertTrue(denied(new["Personal.txt"]))
            review.bind(WINDOW)
            self.assertTrue(denied(new["Personal.txt"]))
            self.assertFalse(denied(new["Changes.txt"]))
            self.assertEqual(ask.call_count, 2)

    def test_excel_repeats_are_not_dispatched_after_switch(self):
        worker = agent().executor
        results = []
        for item in recorded("excel_repeat"):
            # Only frame equality matters to the loop detector.
            obs = {"screenshot": item["screen_hash"].encode()}
            _, bound = parse_agent_action(worker.grounding_agent, item["plan"])
            reflection = "Strategy signal: " + item["strategy"]
            results.append(worker.repeated_action("click", bound, obs, reflection))
        self.assertEqual(results, [False, False, True, True, True])
        _, changed = parse_agent_action(worker.grounding_agent, "agent.hotkey(['esc'])")
        self.assertFalse(worker.repeated_action("hotkey", changed, obs, reflection))

    def test_background_windows_do_not_prove_file_contents(self):
        proposal = recorded("content")
        judge = Verification({}, "windows")
        judge.conditions = proposal["conditions"]
        judge.signals = proposal["success_cues"]
        frame = judge.observe(4, b"current", None)
        judge.objects = proposal["objects"]
        judge.objects["state-1"]["application"] = "Code.exe"
        judge.objects["state-2"]["application"] = "chrome.exe"

        def state(cid, ref, label):
            item = judge.objects[ref]
            return dict(condition_id=cid, evidence_ids=[ref], status="met", evidence_kind="application_state",
                        object_states=[dict(kind=item["kind"], title=item["title"], state=label)])

        # Feed the recorded object inventory and conditions with controlled verdicts.
        # A saved badge and an obsolete screenshot both lack current content.
        for bad_ref in ("state-3", "screen-2"):
            checks = [state("C1", "state-3", "saved"), state("C2", "state-3", "saved"),
                      state("C3", "state-2", "open"), state("C4", "state-1", "open")]
            checks[0]["evidence_ids"] = [bad_ref]
            judge.last_review_key = None
            with patch.object(judge, "ask", return_value=dict(covers_goal=True, checks=checks)):
                verdict = judge.review_completion("Read the order and save it.", frame)
            self.assertFalse(verdict["approved"])
            self.assertIsNone(verdict["error"])
            self.assertEqual([c["status"] for c in verdict["checks"]], ["unknown", "met", "met", "met"])

    def test_changed_window_caption_after_successful_click(self):
        # Replay the window condition in isolation. The three original overview
        # responses are preserved before the program rewrites their status.
        case = recorded("caption")
        cue = case["cue"]
        title = cue["object_states"][0]["title"]
        self.assertEqual(title, case["initial"])
        initial = Resource(WINDOW, "window", title, selected=True)
        workspace = SimpleNamespace(active=initial.window, resources={initial.key: initial})
        judge = Verification({}, "windows")
        judge.observe(1, b"start", None, workspace)
        outcome = case["condition"]
        with patch.object(judge, "ask", return_value={"conditions": [{"outcome": outcome, **cue}]}):
            judge.propose_criteria(outcome, b"start")

        for sample in case["samples"]:
            step = sample["step"]
            with self.subTest(step=step):
                frame = judge.observe(step, str(step).encode(), None)
                judge.objects = sample["objects"]
                row = sample["row"]
                # The isolated condition is numbered C1. No change to its evidence.
                reply = dict(covers_goal=True, checks=[dict(row, condition_id="C1")])
                with patch.object(judge, "ask", return_value=reply):
                    verdict = judge.review_completion(outcome, frame)
                self.assertEqual(verdict["checks"][0]["status"], "met")
                self.assertEqual(verdict["checks"][0]["evidence_ids"], ["state-1"])

    def test_closing_a_tab_does_not_authorize_its_neighbour(self):
        scopes = recorded("closed_tabs")
        ws = Workspace("Close the Invoice preview and Receipt preview tabs.")
        ws.apps = {42: "chrome.exe"}
        review = ImpactReview(ws, {})
        with patch.object(review, "_ask", side_effect=[s["allowed"] for s in scopes]) as ask:
            for scope in scopes:
                tabs = {title: Resource(WINDOW, "tab", title, (title,)) for title in scope["titles"]}
                ws.resources = {r.key: r for r in tabs.values()}
                review.bind(WINDOW)
                denied = review._decide("gui", "close", WINDOW, {"close": [tabs["Client draft"]]})
                self.assertTrue(denied)
                if "Receipt preview" in tabs:
                    self.assertFalse(review._decide("gui", "close", WINDOW, {"close": [tabs["Receipt preview"]]}))
            self.assertEqual(ask.call_count, 1)

    def test_cancelled_click_feedback_is_not_progress(self):
        worker = agent().executor
        outcomes = []
        for sample in recorded("cancelled"):
            previous = sample["previous"]
            _, bound = parse_agent_action(worker.grounding_agent, sample["plan"])
            obs = dict(screenshot=sample["screen_hash"].encode(),
                       window_feedback=previous["feedback"], delivery=SimpleNamespace(**previous))
            outcomes.append(worker.repeated_action("click", bound, obs, "Strategy signal: " + sample["strategy"]))
        self.assertEqual(outcomes, [False, True, False])

    def test_unicode_batches_and_window_switch(self):
        action = agent().grounding_agent.type(None, text="中文 🧭" * 8)
        chunks = list(wi._parts(wi.desktop_calls(action)))
        self.assertEqual([x[0] for x in chunks], ["write", "write"])
        self.assertEqual("".join(x[2][0] for x in chunks), "中文 🧭" * 8)
        other = (135, 56)
        item = Resource(other, "window", "Draft - Editor")
        frame = wi.WindowFrame(WINDOW, [], workspace=SimpleNamespace(resources={item.key: item}, apps={56: "Editor.exe"}))
        with (patch.object(wi, "window_id", return_value=other),
              patch.object(wi.win32gui, "GetWindowText", return_value=item.title),
              patch.object(wi, "restore", return_value=True) as restore,
              patch.object(wi, "foreground", side_effect=[other, WINDOW])):
            self.assertEqual(frame.switch("Editor").sent, ["switch_applications"])
            self.assertEqual(frame.switch("135").decision, "REDECIDE")
            restore.assert_called_with(other)

    def test_method_and_output_evidence(self):
        judge = Verification({}, "windows")
        judge.conditions = {"C1": "Use Python to read the saved text."}
        judge.signals = {"C1": {"required_method": "python"}}
        def check(source, quote, step=2):
            frame = judge.observe(step, b"screen", {"execution_history": [
                {"step": 1, "action": f"```python\n{source}\n```",
                 "result": {"status": "ok", "return_code": 0, "output": "ready"}}]})
            reply = dict(covers_goal=True, checks=[dict(condition_id="C1", evidence_ids=[f"call-{step-1}-command-1"],
                         status="met", evidence_kind="validated_readback", read_source=quote, output_quote="ready")])
            with patch.object(judge, "ask", return_value=reply):
                return judge.review_completion("Read the saved text.", frame)["approved"]
        self.assertFalse(check("print('ready')", "print('ready')"))
        self.assertTrue(check("print(p.read_text())", "p.read_text()", 3))
        judge.signals["C1"]["required_method"] = "bash"
        self.assertFalse(check("print(p.read_text())", "p.read_text()", 4))

    def test_call_budget_spans_agents(self):
        engine = Mock()
        with ModelBudget(2) as budget:
            LMMAgent(engine=engine).get_response()
            LMMAgent(engine=engine).get_response()
            with self.assertRaises(ModelBudgetReached):
                LMMAgent(engine=engine).get_response()
        self.assertEqual(budget.calls, 2)
        self.assertEqual(engine.generate.call_count, 2)
