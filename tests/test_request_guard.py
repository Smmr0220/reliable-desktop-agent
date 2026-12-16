import unittest
from unittest.mock import Mock

import httpx
from openai import BadRequestError

from evaluation.actor import RepeatedModelRejection, guard_model_requests


class TrialRequestGuardTest(unittest.TestCase):
    def test_same_400_stops_but_changed_observation_can_recover(self):
        rejection = BadRequestError("input too long", body={},
                                    response=httpx.Response(400, request=httpx.Request("POST", "http://localhost")))
        create = Mock(side_effect=[rejection, rejection, "next action", rejection, rejection])
        counts = {"http_calls": 0, "http_400": 0}
        log = Mock()
        guarded = guard_model_requests(create, counts, log, lambda: 3)
        for frames in (["oldest", "old", "current"], ["old", "current"]):
            with self.assertRaises(BadRequestError):
                guarded(None, model="fixture", messages=frames)
        self.assertEqual(guarded(None, model="fixture", messages=["current"]), "next action")
        with self.assertRaises(BadRequestError):
            guarded(None, model="fixture", messages=["current"])
        with self.assertRaises(RepeatedModelRejection):
            guarded(None, model="fixture", messages=["current"])
        self.assertEqual(counts, {"http_calls": 5, "http_400": 4})
        self.assertEqual([call.kwargs["repeated"] for call in log.call_args_list], [False, False, False, True])
