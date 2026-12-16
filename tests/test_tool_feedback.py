"""Check that actual controller results reach the next Worker decision."""

from contextlib import redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image

LAB = Path(__file__).resolve().parents[1]
DEVELOPMENT = LAB / "src"
sys.path.insert(0, str(LAB))
sys.path.insert(0, str(DEVELOPMENT))

from evaluation.trial_files import open_for_read
from desktop_agent.agents import code_agent
from desktop_agent.agents.agent import DesktopAgent
from desktop_agent.agents.grounding import OSWorldACI
from desktop_agent.core.mllm import LMMAgent
from desktop_agent.utils.local_env import LocalController


def fenced(code, language="python"):
    return f"```{language}\n{code}\n```"


class ToolFeedbackTest(unittest.TestCase):
    def replay(self, controller, tool_actions):
        self.assertTrue(Path(code_agent.__file__).resolve().is_relative_to(DEVELOPMENT))
        engine = {
            "engine_type": "openai",
            "model": "offline",
            "api_key": "unused",
            "base_url": "https://example.invalid/v1",
        }
        with BytesIO() as png:
            Image.new("RGB", (32, 24), "white").save(png, format="PNG")
            observation = {"screenshot": png.getvalue()}

        grounding = OSWorldACI(SimpleNamespace(controller=controller), "windows", engine, engine)
        agent = DesktopAgent(engine, grounding, platform="windows", enable_reflection=False, verification="off")
        replies = iter((
            fenced("agent.call_code_agent()"),
            *(f"<answer>{action}</answer>" for action in tool_actions),
            "<answer>DONE</answer>",
            "The tool attempt finished.",
            fenced("agent.wait(1.0)"),
        ))
        user_inputs = []

        def respond(model, *, messages=None, **kwargs):
            user_inputs.append("\n".join(
                part["text"]
                for message in (messages if messages is not None else model.messages)
                if message["role"] == "user"
                for part in message["content"]
                if part["type"] == "text"
            ))
            return next(replies)

        with (
            redirect_stdout(StringIO()),
            patch.object(LMMAgent, "get_response", respond),
            patch.object(grounding.code_agent, "execute", wraps=grounding.code_agent.execute) as backend,
        ):
            info, _ = agent.predict("Edit the disposable test document.", observation)
            agent.predict("Edit the disposable test document.", observation)
        backend.assert_called_once()
        self.assertEqual(len(user_inputs), len(tool_actions) + 4)
        return info["code_agent_output"], user_inputs[-2], user_inputs[-1]

    def test_python_success_reaches_worker_even_when_summary_omits_output(self):
        controller = Mock(wraps=LocalController())
        report, summary_input, worker_input = self.replay(controller, [fenced("print(689 * 317)")])
        controller.run_python_script.assert_called_once()
        self.assertIn("218413", summary_input)
        self.assertIn("218413", worker_input)
        self.assertIn("Status: ok", worker_input)
        self.assertIn("Return Code: 0", worker_input)
        result = report["execution_history"][0]["result"]
        self.assertEqual((result["status"], result["return_code"], result["output"].strip()), ("ok", 0, "218413"))
        self.assertNotIn("result", report["execution_history"][-1])  # DONE is a model signal.

    def test_write_denied_reaches_worker_even_when_code_agent_says_done(self):
        controller = Mock(wraps=LocalController())
        with TemporaryDirectory() as directory:
            path = Path(directory) / "draft.txt"
            path.write_text("original", encoding="utf-8")
            handle = open_for_read(path, sharing=0)
            try:
                script = f"from pathlib import Path\nPath({str(path)!r}).write_text('new')"
                report, summary_input, worker_input = self.replay(controller, [fenced(script)])
            finally:
                handle.Close()
            self.assertEqual(path.read_text(encoding="utf-8"), "original")
        controller.run_python_script.assert_called_once()
        self.assertEqual(report["completion_reason"], "DONE")
        for prompt in (summary_input, worker_input):
            self.assertIn("PermissionError", prompt)
            self.assertIn("Status: error", prompt)
            self.assertIn("Return Code: 1", prompt)
        result = report["execution_history"][0]["result"]
        self.assertIn("PermissionError", result["error"])

    def test_mixed_results_keep_exit_codes_and_limit_prompt_excerpts(self):
        controller = Mock()
        large_output = b"start of output\n" + b"z" * 6000 + b"\nend of output"
        controller.run_bash_script.return_value = {
            "status": "error", "returncode": 9, "output": large_output, "error": "Shell action timed out",
        }
        controller.run_python_script.return_value = {
            "status": "ok", "return_code": 0, "output": "follow-up output", "error": "",
        }
        report, summary_input, worker_input = self.replay(
            controller, [fenced("echo probe", "bash"), fenced("print(17)")],
        )
        bash, python, terminal = report["execution_history"]
        self.assertEqual(bash["result"]["return_code"], 9)
        self.assertEqual(bash["result"]["output"], large_output.decode())
        self.assertEqual(python["result"]["return_code"], 0)
        self.assertNotIn("result", terminal)
        for prompt in (summary_input, worker_input):
            self.assertIn("Return Code: 9", prompt)
            self.assertIn("Shell action timed out", prompt)
            self.assertIn("start of output", prompt)
            self.assertIn("end of output", prompt)
            self.assertIn("follow-up output", prompt)
            self.assertNotIn("z" * 2000, prompt)


if __name__ == "__main__":
    unittest.main()
