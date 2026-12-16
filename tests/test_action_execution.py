"""Exercise release dispatch, also comparing upstream when .baseline is present."""

from contextlib import redirect_stdout
from io import BytesIO, StringIO
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image


LAB = Path(__file__).resolve().parents[1]
WAIT = "import time; time.sleep(1.333)"


def replay(checkout):
    sys.path.insert(0, str(LAB))
    from evaluation.sources import load_components

    modules = load_components(checkout)
    worker, DesktopAgent = modules.worker, modules.agent
    CodeAgent, OSWorldACI = modules.code_agent, modules.grounding
    LMMAgent, common_utils = modules.model, modules.common_utils

    engine = {"engine_type": "openai", "model": "offline", "api_key": "unused",
              "base_url": "https://example.invalid/v1"}
    result = {"completion_reason": "DONE", "steps_executed": 1, "summary": "Fixed backend result"}
    with BytesIO() as png:
        Image.new("RGB", (32, 24), "white").save(png, format="PNG")
        observation = {"screenshot": png.getvalue()}

    real_format_check = worker.call_llm_formatted

    def predict(action):
        plan = f"```python\n{action}\n```"
        grounding = OSWorldACI(
            SimpleNamespace(controller=SimpleNamespace(run_python_script=lambda code: None)), "windows", engine,
            {**engine, "grounding_width": 640, "grounding_height": 480}, width=640, height=480,
        )
        options = {"verification": "off"} if checkout.name == "src" else {}
        agent = DesktopAgent(engine, grounding, platform="windows", enable_reflection=False, **options)
        counts = {}
        with (
            patch.object(LMMAgent, "get_response", return_value=plan) as model,
            patch.object(CodeAgent, "execute", return_value=result) as backend,
            patch.object(OSWorldACI, "generate_coords", return_value=[120, 90]) as locate,
            patch.object(common_utils.time, "sleep"),
        ):
            def record_after_validation(*args, **kwargs):
                response = real_format_check(*args, **kwargs)
                counts["backend_after_validation"] = backend.call_count
                counts["grounding_after_validation"] = locate.call_count
                return response

            with patch.object(worker, "call_llm_formatted", side_effect=record_after_validation):
                info, actions = agent.predict("Edit the test workbook.", observation)
            counts.update(
                backend_after_dispatch=backend.call_count, grounding_after_dispatch=locate.call_count,
                model_responses=model.call_count, backend_result=info["code_agent_output"], actions=actions,
            )
        return counts

    return {
        "backend": predict('agent.call_code_agent("Check the test sheet")'),
        "click": predict('agent.click("The Save button", 1, "left")'),
        "type": predict('agent.type(None, text="First line\\n复核", overwrite=True, enter=True)'),
        "done": predict("agent.done()"),
        "unknown_action": predict("agent.unknown_action()"),
        "wrong_argument_type": predict("agent.call_code_agent(task=7)"),
        "multiple_actions": predict("agent.call_code_agent()\nagent.done()"),
    }


def replay_in_new_process(checkout):
    proc = subprocess.run(
        [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), "--replay", checkout],
        cwd=LAB, capture_output=True, encoding="utf-8", timeout=60,
    )
    if proc.returncode:
        raise RuntimeError(f"Replay failed in {checkout}:\n{proc.stdout}{proc.stderr}")
    return json.loads(proc.stdout)


class ActionExecutionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.development = replay_in_new_process("src")
        cls.original = None
        if (LAB / ".baseline").exists():
            from evaluation.sources import require_baseline
            cls.original = replay_in_new_process(require_baseline().name)

    def test_one_worker_decision_calls_the_backend_once(self):
        result = self.development["backend"]
        self.assertEqual((result["backend_after_validation"], result["backend_after_dispatch"]), (0, 1))
        if self.original:
            upstream = self.original["backend"]
            self.assertEqual((upstream["backend_after_validation"], upstream["backend_after_dispatch"]), (1, 2))
            self.assertEqual(result["backend_result"], upstream["backend_result"])
            self.assertEqual(result["actions"], upstream["actions"])

    def test_gui_actions_keep_their_commands_and_ground_once(self):
        from desktop_agent.agents.window_input import desktop_calls

        def primitives(arm, name):
            # The release no longer emits the upstream clipboard installation script.
            return [(method, args, kwargs) for command in arm[name]["actions"]
                    for method, _, args, kwargs in desktop_calls(command)]

        for name in ("click", "type", "done"):
            self.assertEqual(self.development[name]["model_responses"], 1)
            if self.original and name != "done":
                self.assertEqual(primitives(self.development, name), primitives(self.original, name))
        self.assertIn(("write", ["First line\n复核"], {}), primitives(self.development, "type"))
        self.assertEqual(self.development["done"]["actions"], ["DONE"])
        self.assertIn("pyautogui.click(120, 90", self.development["click"]["actions"][0])
        self.assertEqual(self.development["click"]["grounding_after_validation"], 0)
        self.assertEqual(self.development["click"]["grounding_after_dispatch"], 1)

    def test_invalid_actions_do_not_call_a_tool_even_after_retries(self):
        for action in ("unknown_action", "wrong_argument_type", "multiple_actions"):
            with self.subTest(action=action):
                invalid = self.development[action]
                self.assertEqual(invalid["model_responses"], 3)
                self.assertEqual(invalid["backend_after_validation"], 0)
                self.assertEqual(invalid["backend_after_dispatch"], 0)
                self.assertEqual(invalid["grounding_after_dispatch"], 0)
                self.assertEqual(invalid["actions"], [WAIT])


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--replay":
        with redirect_stdout(StringIO()):
            report = replay((LAB / sys.argv[2]).resolve())
        print(json.dumps(report))
    else:
        unittest.main()
