import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, build_opener, urlopen
from urllib.error import HTTPError
from threading import Thread

from chatgpt_plan import PLAN_SCOPE, PlanSession, browser_grant


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class ChatGPTPlanTest(unittest.TestCase):
    def test_browser_callback_checks_state_and_accepts_issued_client(self):
        observations = {}

        def browser_flow(origin):
            try:
                # Inspect the redirect locally. No request goes to an identity provider.
                build_opener(NoRedirect).open(origin + "connect", timeout=3)
            except HTTPError as redirect:
                with redirect:
                    target = urlsplit(redirect.headers["Location"])
                    params = parse_qs(target.query)
            observations["destination"] = (target.netloc, params["code_challenge_method"], params["client_id"])
            callback = params["redirect_uri"][0]
            try:
                urlopen(callback + "?state=incorrect&code=sample", timeout=3)
            except HTTPError as rejected:
                with rejected:
                    observations["rejected"] = rejected.code
            query = urlencode(dict(state=params["state"][0], code="sample", client_id="issued-client"))
            with urlopen(callback + "?" + query, timeout=3) as accepted:
                observations["accepted"] = accepted.status

        workers = []
        def open_local(origin):
            worker = Thread(target=browser_flow, args=(origin,), daemon=True)
            workers.append(worker)
            worker.start()

        with patch("chatgpt_plan.webbrowser.open", side_effect=open_local):
            client, code, _, _, _ = browser_grant("test-host", None)
        workers[0].join(timeout=5)
        self.assertEqual((client, code), ("issued-client", "sample"))
        self.assertEqual(observations, {"destination": ("auth.openai.com", ["S256"], ["dynamic_agent_client"]),
                                        "rejected": 400, "accepted": 200})

    def test_identity_only_token_cannot_use_the_plan(self):
        with self.assertRaisesRegex(ValueError, "not granted"):
            PlanSession("test-client", "test-user", {"scope": "openid profile email"})

    def test_expired_login_makes_zero_model_calls(self):
        session = PlanSession("test-client", "test-user", {"access_token": "fixture",
                              "token_type": "Bearer", "expires_in": 1, "scope": PLAN_SCOPE})
        count_request = Mock()
        with patch("openai.OpenAI") as sdk, self.assertRaisesRegex(ValueError, "sign-in has expired"):
            session.classify("prompt", "It helped.", on_request=count_request)
        count_request.assert_not_called()
        sdk.assert_not_called()

    def test_only_completed_response_can_be_saved(self):
        from httpx import ReadTimeout

        session = PlanSession("test-client", "test-user", {"access_token": "fixture",
                              "token_type": "Bearer", "expires_in": 300, "scope": PLAN_SCOPE})
        session.model = "test-model"
        answer = dict(topic="side_effect", sentiment="neutral", side_effect_flag=True, reason="Asks about dizziness.")
        final = SimpleNamespace(type="response.completed",
                                response=SimpleNamespace(status="completed", output_text=json.dumps(answer)))
        count_request = Mock()
        with patch("openai.OpenAI") as sdk:
            create = sdk.return_value.__enter__.return_value.responses.create
            create.return_value.__enter__.return_value = [final]
            self.assertEqual(session.classify("prompt", "Could this make me dizzy?", on_request=count_request), answer)
            count_request.assert_called_once_with()
            self.assertFalse(create.call_args.kwargs["store"])
            self.assertEqual(create.call_args.kwargs["input"], [{"role": "user", "content": "Could this make me dizzy?"}])
            create.return_value.__enter__.return_value = [SimpleNamespace(type="response.output_text.delta")]
            with self.assertRaisesRegex(ValueError, "ended without"):
                session.classify("prompt", "Could this make me dizzy?")
            create.return_value.__enter__.side_effect = ReadTimeout("timed out")
            with self.assertRaisesRegex(ValueError, r"stream interrupted \(ReadTimeout\)"):
                session.classify("prompt", "Could this make me dizzy?", on_request=count_request)
            self.assertEqual(count_request.call_count, 2)
