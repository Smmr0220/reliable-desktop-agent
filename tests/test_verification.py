"""Replay actual agent predictions with fixed model replies and real disposable file I/O."""

from contextlib import redirect_stdout
from base64 import b64decode
from io import BytesIO, StringIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

LAB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(LAB / "src"), str(LAB)]
from desktop_agent.agents.agent import DesktopAgent
from desktop_agent.agents.grounding import OSWorldACI
from desktop_agent.agents.verification import GATE, Verification
from desktop_agent.core.mllm import LMMAgent
from desktop_agent.utils.local_env import LocalController
from evaluation.actor import step_signals
from evaluation.trial_files import open_for_read


def frame(color):
    with BytesIO() as buf:
        Image.new("RGB", (32, 24), color).save(buf, "PNG")
        return {"screenshot": buf.getvalue()}


def agent_for(mode=None, reflection=True):
    engine = {"engine_type": "openai", "model": "offline", "api_key": "unused"}
    grounder = {**engine, "grounding_width": 32, "grounding_height": 24}
    aci = OSWorldACI(SimpleNamespace(controller=LocalController()), "windows", engine, grounder, width=32, height=24)
    options = {"verification": mode} if mode else {}
    return DesktopAgent(engine, aci, platform="windows", max_trajectory_length=2, enable_reflection=reflection, **options), aci


class VerificationTest(unittest.TestCase):
    def test_code_error_and_readback_reach_the_same_step_reflection(self):
        agent, aci = agent_for()
        plans = iter(["agent.call_code_agent()", "agent.done()", "agent.call_code_agent()", "agent.done()"])
        seen, feedback, reflections = [], [], []
        instruction = "Save the requested text in the target file."
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "target.txt"
            target.write_text("old", encoding="utf-8")
            code = f'from pathlib import Path\np=Path({str(target)!r})\np.write_text("new")\nprint(p.read_text())'
            code_replies = iter([f"<answer>```python\n{code}\n```</answer>", "<answer>DONE</answer>"] * 2)
            def respond(model, **kwargs):
                if model is agent.executor.generator_agent:
                    text = kwargs["messages"][-1]["content"][0]["text"]
                    feedback.append(text)
                    return f"```python\n{next(plans)}\n```"
                if model is aci.code_agent.agent:
                    return next(code_replies)
                if model is agent.executor.reflection_agent:
                    reflections.append(model.messages[-1]["content"][0]["text"])
                    return "Outcome signal: Inspect the reported result."
                return "The delegated operation finished."

            def judge(_, prompt, payload, images):
                if prompt == GATE:
                    return {"conditions": [instruction]}
                seen.append((payload["scope"], list(images.values())[-1], dict(payload["command_results"])))
                eid, evidence = next(iter(payload["command_results"].items()))
                ok = "Return Code: 0" in evidence
                return {"covers_goal": True, "checks": [
                    {"condition_id": cid, "status": "met" if ok else "contradicted", "evidence_ids": [eid],
                     "evidence_kind": "validated_readback" if ok else "other",
                     "read_source": "p.read_text()", "output_quote": "new",
                     "missing_fact": "" if ok else "The target write was denied; verify the actual saved text."}
                    for cid in payload["conditions"]]}

            images = [frame(c) for c in ("red", "blue", "black", "green")]
            with patch.object(LMMAgent, "get_response", respond), patch.object(Verification, "ask", judge), redirect_stdout(StringIO()):
                handle = open_for_read(target, 0)
                try:
                    agent.predict(instruction, images[0])
                    info, actions = agent.predict(instruction, images[1])
                    self.assertEqual(actions, ["NEXT"])
                    self.assertEqual(info["disposition"], "rejected")
                finally:
                    handle.Close()
                self.assertEqual(target.read_text(), "old")
                agent.predict(instruction, images[2])
                info, actions = agent.predict(instruction, images[3])
                self.assertEqual(target.read_text(), "new")
        self.assertEqual(actions, ["DONE"])
        self.assertTrue(info["reviews"][-1]["approved"])
        self.assertIn("write was denied", feedback[2])
        self.assertEqual([s for s, _, _ in seen], ["task", "task"])
        self.assertEqual(seen[0][1], images[1]["screenshot"])
        self.assertEqual(seen[1][1], images[3]["screenshot"])
        self.assertIn("PermissionError", str(seen[0][2]))
        self.assertIn("CodeAgent self-report: DONE", reflections[0])
        self.assertIn("PermissionError", reflections[0])
        self.assertNotIn("Last executed command", reflections[1])
        for message in (reflections[1], feedback[2]):
            self.assertIn("write was denied", message)
            self.assertIn("Repair only the contradicted conditions C1", message)
        self.assertIn("Output:\nnew", reflections[2])

    def test_pure_gui_records_real_done_and_rejects_unknown_evidence(self):
        with redirect_stdout(StringIO()):
            agent, _ = agent_for(reflection=False)
            replies = iter(['agent.type(None, text="done")', "agent.done()", "agent.done()"])
            def judge(_, prompt, payload, images):
                if prompt == GATE:
                    return {"conditions": ["The desired text is visible"]}
                self.assertEqual(payload["scope"], "task")
                return {"covers_goal": True, "checks": [
                    {"condition_id": "C1", "status": "met", "evidence_ids": ["unknown-source"], "missing_fact": ""}]}
            with patch.object(Verification, "ask", judge), patch.object(
                LMMAgent, "get_response", side_effect=lambda **kw: f"```python\n{next(replies)}\n```"
            ):
                info, actions = agent.predict("Enter the requested text.", frame("red"))
                self.assertEqual(info["reviews"], [])
                self.assertIn("pyautogui.write", actions[0])
                for cached in (False, True):
                    info, actions = agent.predict("Enter the requested text.", frame("green"))
                    self.assertEqual(actions, ["NEXT"])
                    self.assertEqual(info["reviews"][0]["cached"], cached)
                    self.assertEqual(info["reviews"][0]["checks"][0]["status"], "unknown")
            agent.reset()
            self.assertFalse(agent.executor.verifier.records)
            self.assertFalse(agent.executor.verifier.pending_feedback)

    def test_unchanged_done_is_bounded_and_both_models_receive_the_gap(self):
        agent, _ = agent_for()
        reflections, worker, reviews = [], [], []

        def judge(_, prompt, payload, images):
            if prompt == GATE:
                return {"conditions": ["The report has been saved."]}
            reviews.append(payload)
            return {"covers_goal": True, "checks": [{"condition_id": "C1", "status": "unknown",
                    "evidence_ids": ["screen-1"], "missing_fact": "The saved version is not visible."}]}

        def respond(model, **kwargs):
            if model is agent.executor.reflection_agent:
                reflections.append(model.messages[-1]["content"][0]["text"])
                return "Termination signal: DONE"
            worker.append(kwargs["messages"][-1]["content"][0]["text"])
            return "```python\nagent.done()\n```"

        with patch.object(Verification, "ask", judge), patch.object(LMMAgent, "get_response", respond):
            steps = [agent.predict("Save the report.", frame("gray")) for _ in range(3)]
        self.assertEqual(len(reviews), 1)
        self.assertEqual([actions[0] for _, actions in steps], ["NEXT", "NEXT", "FAIL"])
        self.assertEqual(steps[-1][0]["disposition"], "unconfirmed")
        for messages in (reflections, worker[1:]):
            self.assertIn("The saved version is not visible.", messages[0])
            self.assertIn("read-only", messages[0])
            self.assertIn("SWITCH", messages[1])

    def test_gui_step_reviews_use_new_screen_before_next_decision(self):
        agent, aci = agent_for()
        closed, opened = frame("gray"), frame("blue")
        histories, worker_inputs, order = [], [], []
        replies = iter([
            "Outcome signal: Panel has not opened.\nLoop signal: NO\nStrategy signal: KEEP",
            "Outcome signal: Panel is still closed.\nLoop signal: YES\nStrategy signal: SWITCH",
            "Outcome signal: Panel is open.\nLoop signal: NO\nStrategy signal: KEEP\nTermination signal: DONE",
        ])

        def respond(model, **kwargs):
            if model is agent.executor.reflection_agent:
                order.append("reflection")
                history = []
                for message in model.messages:
                    for part in message["content"]:
                        if part["type"] == "image_url":
                            picture = b64decode(part["image_url"]["url"].split(",", 1)[1])
                            history.append((message["content"][0]["text"], picture))
                histories.append(history)
                return next(replies)
            order.append("worker")
            message = kwargs["messages"][-1]["content"][0]["text"]
            worker_inputs.append(message)
            if "Termination signal: DONE" in message:
                plan = "agent.done()"
            elif "Strategy signal: SWITCH" in message:
                plan = "agent.hotkey(['ctrl', 'p'])"
            elif "Panel has not opened." in message:
                plan = "agent.wait(1)"
            else:
                plan = 'agent.click("Open the panel")'
            return f"```python\n{plan}\n```"

        def judge(_, prompt, payload, images):
            if prompt == GATE:
                order.append("gate")
                return {"conditions": ["The panel is open."]}
            order.append("completion")
            return {"covers_goal": True, "checks": [{"condition_id": "C1", "status": "met",
                    "evidence_ids": [payload["current_image"]], "missing_fact": ""}]}

        with patch.object(Verification, "ask", judge), patch.object(LMMAgent, "get_response", respond), \
                patch.object(aci, "generate_coords", return_value=[12, 10]), redirect_stdout(StringIO()):
            steps = [agent.predict("Open the panel.", obs) for obs in (closed, closed, closed, opened)]

        self.assertEqual(order, ["gate", "worker", "reflection", "worker", "reflection", "worker",
                                 "reflection", "worker", "completion"])
        self.assertEqual([step["action_name"] for step, _ in steps], ["click", "wait", "hotkey", "done"])
        self.assertTrue(all(step["disposition"] == "dispatched" for step, _ in steps))
        self.assertIn("pyautogui.click", steps[0][1][0])
        before, after = closed["screenshot"], opened["screenshot"]
        self.assertEqual([[img for _, img in history] for history in histories],
                         [[before, before], [before, before, before], [before, before, after]])
        for previous, history in zip(steps, histories):
            self.assertIn(previous[0]["plan_code"], history[-1][0])
        self.assertIn("Strategy signal: SWITCH", worker_inputs[2])
        self.assertEqual(step_signals(steps[2][0]["reflection"])["strategy"], "SWITCH")
        self.assertEqual(steps[-1][1], ["DONE"])


if __name__ == "__main__":
    unittest.main()
