from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

import httpx
from openai import BadRequestError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from desktop_agent.agents.agent import DesktopAgent
from desktop_agent.core.engine import LMMEngineOpenAI, ModelRequestRejected
from desktop_agent.utils.common_utils import call_llm_safe


def rejected(message):
    return BadRequestError(message, response=httpx.Response(400, request=httpx.Request("POST", "http://localhost")),
                           body={"message": message})


def user(text, image):
    return {"role": "user", "content": [{"type": "text", "text": text}, {"type": "image_url", "image_url": {"url": image}}]}


class ModelContextTest(unittest.TestCase):
    def test_retry_keeps_current_evidence_and_leaves_history_intact(self):
        engine = LMMEngineOpenAI(model="fixture", api_key="local")
        engine.llm_client = Mock()
        returned = Mock()
        returned.choices = [Mock()]
        returned.choices[0].message.content = "accepted"
        create = engine.llm_client.chat.completions.create
        create.side_effect = [rejected("maximum context length is 16384"), returned]
        messages = [user("history", "old"), {"role": "assistant", "content": "look again"}, user("readback", "fresh")]
        original = deepcopy(messages)
        self.assertEqual(engine.generate(messages), "accepted")
        self.assertEqual(messages, original)
        trimmed = create.call_args.kwargs["messages"]
        self.assertEqual(trimmed[0]["content"], [messages[0]["content"][0]])
        self.assertEqual(trimmed[1:], messages[1:])
        self.assertEqual(engine.last_context_recovery, 1)

    def test_single_observation_and_unrelated_rejections_stop(self):
        for reason in ("maximum context length", "invalid request parameter"):
            with self.subTest(reason=reason):
                engine = LMMEngineOpenAI(model="fixture", api_key="local")
                engine.llm_client = Mock()
                create = engine.llm_client.chat.completions.create
                create.side_effect = rejected(reason)
                with self.assertRaises(ModelRequestRejected):
                    engine.generate([user("current", "only")])
                create.assert_called_once()
        model = Mock()
        model.get_response.side_effect = ModelRequestRejected("current input cannot fit")
        with self.assertRaises(ModelRequestRejected):
            call_llm_safe(model)
        model.get_response.assert_called_once()
        agent = DesktopAgent.__new__(DesktopAgent)
        agent.executor = Mock()
        agent.executor.generate_next_action.side_effect = ModelRequestRejected("current input cannot fit")
        info, action = agent.predict("change the label", {})
        self.assertEqual(action, ["FAIL"])
        self.assertEqual(info["disposition"], "model_request_rejected")


if __name__ == "__main__":
    unittest.main()
