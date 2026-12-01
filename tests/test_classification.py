import csv
import io
import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, nullcontext, redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import URLError

from chatgpt_plan import PLAN_SCOPE, PlanSession
from classification import MAX_REASON_LENGTH, classify_pending, parse_classification
from database import open_database
from main import FIELDS, load_delivery


ROOT = Path(__file__).resolve().parents[1]
POSITIVE = {"topic": "effect", "sentiment": "positive", "side_effect_flag": False, "reason": "Reports relief."}
FLAGGED = {"topic": "side_effect", "sentiment": "negative", "side_effect_flag": True, "reason": "Reports a rash."}


def model_response(answer):
    response = SimpleNamespace(status="completed", output_text=json.dumps(answer))
    return nullcontext([SimpleNamespace(type="response.completed", response=response)])


class ClassificationTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / "example.sqlite3"

    def delivery(self, name, *rows):
        folder = self.root / name
        folder.mkdir()
        with (folder / "comments.csv").open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=FIELDS["comments"])
            writer.writeheader()
            writer.writerows(rows)
        return folder

    def labels(self):
        with open_database(self.db) as db:
            rows = db.execute("SELECT comment_id, topic, sentiment, side_effect_flag, reason FROM comments")
            return {key: tuple(labels) for key, *labels in rows}

    def mock_chatgpt(self):
        session = PlanSession("test-client", "test-user", {"access_token": "fixture",
                              "token_type": "Bearer", "expires_in": 300, "scope": PLAN_SCOPE})
        session.model = "test-model"
        mocks = ExitStack()
        self.addCleanup(mocks.close)
        login = mocks.enter_context(patch("chatgpt_plan.sign_in", return_value=session))
        sdk = mocks.enter_context(patch("openai.OpenAI"))
        return login, sdk.return_value.__enter__.return_value.responses.create

    def test_only_pending_rows_are_sent_and_replay_skips_sign_in(self):
        login, request = self.mock_chatgpt()
        folder = self.delivery("first", {"comment_id": "saved", "comment_text": "It helped."},
                               {"comment_id": "new", "comment_text": "I got a rash."},
                               {"comment_id": "blank", "comment_text": ""})
        load_delivery(folder, self.db)
        with open_database(self.db) as db:
            db.execute("UPDATE comments SET topic='effect', sentiment='positive', side_effect_flag=0, "
                       "reason='Existing reason.' WHERE comment_id='saved'")
        original = self.labels()["saved"]
        request.return_value = model_response(FLAGGED)
        run = classify_pending(self.db)
        self.assertEqual((run.saved, run.already_classified, run.blank, run.llm_calls), (1, 1, 1, 1))
        self.assertEqual(request.call_args.kwargs["input"], [{"role": "user", "content": "I got a rash."}])
        self.assertEqual(self.labels()["saved"], original)
        self.assertEqual(self.labels()["new"], ("side_effect", "negative", 1, "Reports a rash."))
        self.assertEqual(classify_pending(self.db).llm_calls, 0)
        login.assert_called_once_with()
        request.assert_called_once()

    def test_validate_all_four_fields(self):
        self.assertEqual(parse_classification(json.dumps(FLAGGED)), FLAGGED)
        invalid = [
            dict(POSITIVE, topic="unknown"), dict(POSITIVE, sentiment="mixed"),
            dict(POSITIVE, side_effect_flag=0), dict(POSITIVE, side_effect_flag="false"),
            dict(POSITIVE, side_effect_flag=True), dict(FLAGGED, side_effect_flag=False),
            dict(POSITIVE, reason="  "), dict(POSITIVE, reason="a" * (MAX_REASON_LENGTH + 1)),
            dict(POSITIVE, extra=True), {"topic": "effect"}, [],
        ]
        for answer in invalid:
            with self.subTest(answer=answer), self.assertRaises(ValueError):
                parse_classification(json.dumps(answer))
        for text in ("not JSON", json.dumps(FLAGGED)[:-1] + ', "side_effect_flag": false}'):
            with self.assertRaises(ValueError):
                parse_classification(text)

    def test_invalid_result_is_pending_and_retry_only_sends_unfinished_text(self):
        login, request = self.mock_chatgpt()
        folder = self.delivery("first", {"comment_id": "a", "comment_text": "It helped."},
                               {"comment_id": "b", "comment_text": "I got a rash."},
                               {"comment_id": "c", "comment_text": "   "})
        load_delivery(folder, self.db)
        request.side_effect = [model_response(POSITIVE), model_response(dict(FLAGGED, side_effect_flag=False)),
                               model_response(FLAGGED)]
        with self.assertRaisesRegex(ValueError, "Stopped at b: .*saved=1 .*llm_calls=2"):
            classify_pending(self.db)
        self.assertEqual(self.labels(), {
            "a": ("effect", "positive", 0, "Reports relief."), "b": (None,) * 4, "c": (None,) * 4,
        })
        resumed = classify_pending(self.db)
        self.assertEqual((resumed.saved, resumed.llm_calls, resumed.already_classified, resumed.blank), (1, 1, 1, 1))
        self.assertEqual(self.labels()["b"], ("side_effect", "negative", 1, "Reports a rash."))
        self.assertEqual(classify_pending(self.db).llm_calls, 0)
        self.assertEqual(login.call_count, 2)
        texts = [call.kwargs["input"][0]["content"] for call in request.call_args_list]
        self.assertEqual(texts, ["It helped.", "I got a rash.", "I got a rash."])

    def test_blank_comment_can_gain_and_lose_classifiable_text(self):
        login, request = self.mock_chatgpt()
        blank = {"comment_id": "a", "comment_text": " "}
        load_delivery(self.delivery("blank", blank), self.db)
        self.assertEqual(classify_pending(self.db).llm_calls, 0)
        login.assert_not_called()
        filled = dict(blank, comment_text="I got a rash.", edited_at="2026-01-02 12:00:00")
        load_delivery(self.delivery("filled", filled), self.db)
        request.return_value = model_response(FLAGGED)
        self.assertEqual(classify_pending(self.db).llm_calls, 1)
        self.assertEqual(self.labels()["a"][2], 1)
        emptied = dict(blank, edited_at="2026-01-03 12:00:00")
        load_delivery(self.delivery("emptied", emptied), self.db)
        self.assertEqual(classify_pending(self.db).llm_calls, 0)
        self.assertEqual(self.labels()["a"], (None,) * 4)
        login.assert_called_once_with()
        request.assert_called_once()

    def test_token_refresh_timeout_retries_before_the_model_call(self):
        login, request = self.mock_chatgpt()
        login.return_value.expires = 0
        login.return_value.refresh_token = "test-refresh"
        refreshed = {"access_token": "fixture", "token_type": "Bearer", "expires_in": 300}
        load_delivery(self.delivery("first", {"comment_id": "a", "comment_text": "It helped."}), self.db)
        request.return_value = model_response(POSITIVE)
        response = io.BytesIO(json.dumps(refreshed).encode())
        with patch("chatgpt_plan.urlopen", side_effect=[URLError(TimeoutError()), response]) as refresh, \
                patch("classification.time.sleep") as sleep:
            run = classify_pending(self.db)
        self.assertEqual(refresh.call_count, 2)
        sleep.assert_called_once_with(2)
        self.assertEqual((run.saved, run.llm_calls), (1, 1))
        request.assert_called_once()

    def test_openfda_outage_still_exports_flags_and_retry_only_fetches_reactions(self):
        login, request = self.mock_chatgpt()
        request.return_value = model_response(FLAGGED)
        folder = self.delivery("first", {"comment_id": "c1", "comment_text": "My skin itches after use."})
        with (folder / "products.csv").open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=FIELDS["products"])
            writer.writeheader()
            writer.writerow({"product_id": "p1", "active_ingredient": "hydrocortisone"})
        command = [str(ROOT / "main.py"), str(folder), "--database", str(self.db)]
        recovered = io.BytesIO(b'{"results":[{"term":"TEST TERM","count":2}]}')
        with patch("openfda.urlopen", side_effect=[URLError("unavailable"), recovered]) as fda, \
                patch.object(sys, "argv", command), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as errors:
            with self.assertRaises(SystemExit) as stopped:
                runpy.run_path(command[0], run_name="__main__")
            self.assertEqual(stopped.exception.code, 1)
            self.assertIn("openFDA", errors.getvalue())
            output = self.db.parent / "output" / "classified_comments.csv"
            with output.open(encoding="utf-8", newline="") as file:
                row, = csv.DictReader(file)
            self.assertEqual((row["comment_id"], row["side_effect_flag"], row["reason"]), ("c1", "true", FLAGGED["reason"]))
            before_retry = output.read_bytes()
            runpy.run_path(command[0], run_name="__main__")
        self.assertEqual(output.read_bytes(), before_retry)
        self.assertEqual(fda.call_count, 2)
        with open_database(self.db) as db:
            self.assertEqual(db.execute("SELECT reaction, report_count FROM ingredient_reactions").fetchall(),
                             [("TEST TERM", 2)])
        login.assert_called_once()
        request.assert_called_once()

    def test_delivery_edit_and_replay_through_default_cli(self):
        login, request = self.mock_chatgpt()
        request.side_effect = [model_response(answer) for answer in (
            POSITIVE, dict(POSITIVE, topic="usage_question", sentiment="neutral"),
            dict(POSITIVE, topic="price_availability", sentiment="neutral"), FLAGGED, FLAGGED,
        )]

        def run_cli(command):
            output = io.StringIO()
            with patch.object(sys, "argv", command), redirect_stdout(output):
                runpy.run_path(command[0], run_name="__main__")
            return output.getvalue()

        self.check_delivery_edit_and_replay(run_cli)
        self.assertEqual(login.call_count, 2)
        self.assertEqual(request.call_count, 5)

    @unittest.skipUnless(os.environ.get("WEFRA_LIVE_TEST") == "1", "opt-in live ChatGPT delivery check")
    def test_live_delivery_edit_and_replay_through_cli(self):
        def run_cli(command):
            return subprocess.check_output([sys.executable, *command], text=True, timeout=1200)

        self.check_delivery_edit_and_replay(run_cli)

    def check_delivery_edit_and_replay(self, run_cli):
        edit = {"comment_id": "edit", "comment_text": "Das Mittel hilft mir sehr. Endlich kann ich gut schlafen!"}
        same = {"comment_id": "same", "comment_text": "Is the small pack in stock?"}
        likes = {"comment_id": "likes", "comment_text": "Should I take it before breakfast?", "likes": "1"}
        first = self.delivery("delivery_1", edit, same, likes, {"comment_id": "blank"})
        second = self.delivery(
            "delivery_2", same,
            dict(edit, comment_text="Es hilft, aber seit der zweiten Tablette zittern meine Hände. Das macht mir Sorgen.",
                 edited_at="2026-01-02 12:00:00"),
            dict(likes, likes="3"),
            {"comment_id": "new", "post_id": "missing", "comment_text": "My daughter got a rash after using it."},
        )

        def process(folder):
            output = run_cli([str(ROOT / "main.py"), str(folder), "--database", str(self.db)])
            line = next(line for line in output.splitlines() if line.startswith("Classification: "))
            return {name: int(n) for name, n in (field.split("=") for field in line.split()[1:])}

        one = process(first)
        baseline = self.labels()
        self.assertEqual(one["saved"], 3)
        self.assertGreaterEqual(one["llm_calls"], 3)
        self.assertEqual(baseline["edit"][:3], ("effect", "positive", 0))
        self.assertEqual(baseline["blank"], (None,) * 4)

        two = process(second)
        final = self.labels()
        self.assertEqual(two["saved"], 2)
        self.assertGreaterEqual(two["llm_calls"], 2)
        for key in ("same", "likes", "blank"):
            self.assertEqual(final[key], baseline[key])
        for key in ("edit", "new"):
            self.assertEqual((final[key][0], final[key][2]), ("side_effect", 1))
        with open_database(self.db) as db:
            self.assertEqual(db.execute("SELECT unresolved_post_id FROM comments WHERE comment_id='new'").fetchone(),
                             ("missing",))
            before_replay = list(db.iterdump())
        exported = self.db.parent / "output" / "classified_comments.csv"
        with exported.open(encoding="utf-8", newline="") as file:
            rows = list(csv.DictReader(file))
        self.assertEqual(len(rows), len(final))
        self.assertEqual({row["comment_id"] for row in rows if row["side_effect_flag"] == "true"}, {"new", "edit"})
        before_csv = exported.read_bytes()

        replay = process(second)
        self.assertEqual(replay, {"saved": 0, "already_classified": 4, "blank": 1, "llm_calls": 0})
        self.assertEqual(exported.read_bytes(), before_csv)
        with open_database(self.db) as db:
            self.assertEqual(list(db.iterdump()), before_replay)
