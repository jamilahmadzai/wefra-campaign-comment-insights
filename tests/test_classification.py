import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from classification import MAX_REASON_LENGTH, classify_pending, parse_classification
from database import open_database
from main import FIELDS, load_delivery


ROOT = Path(__file__).resolve().parents[1]
POSITIVE = {"topic": "effect", "sentiment": "positive", "side_effect_flag": False, "reason": "Reports relief."}
FLAGGED = {"topic": "side_effect", "sentiment": "negative", "side_effect_flag": True, "reason": "Reports a rash."}


def model_response(answer, finish="STOP"):
    candidate = {"finishReason": finish, "content": {"parts": [{"text": json.dumps(answer)}]}}
    return io.BytesIO(json.dumps({"candidates": [candidate]}).encode())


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

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"})
    @patch("classification.urlopen")
    def test_invalid_result_is_pending_and_retry_only_sends_unfinished_text(self, request):
        folder = self.delivery("first", {"comment_id": "a", "comment_text": "It helped."},
                               {"comment_id": "b", "comment_text": "I got a rash."},
                               {"comment_id": "c", "comment_text": "   "})
        load_delivery(folder, self.db)
        request.side_effect = [model_response(POSITIVE), model_response(dict(FLAGGED, side_effect_flag=False))]
        with self.assertRaisesRegex(ValueError, "Stopped at b: .*saved=1 .*llm_calls=2"):
            classify_pending(self.db)
        self.assertEqual(self.labels(), {
            "a": ("effect", "positive", 0, "Reports relief."), "b": (None,) * 4, "c": (None,) * 4,
        })
        request.side_effect = [model_response(FLAGGED)]
        resumed = classify_pending(self.db)
        self.assertEqual((resumed.saved, resumed.llm_calls, resumed.already_classified, resumed.blank), (1, 1, 1, 1))
        self.assertEqual(self.labels()["b"], ("side_effect", "negative", 1, "Reports a rash."))
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            self.assertEqual(classify_pending(self.db).llm_calls, 0)
        texts = [json.loads(call.args[0].data)["contents"][0]["parts"][0]["text"] for call in request.call_args_list]
        self.assertEqual(texts, ["It helped.", "I got a rash.", "I got a rash."])

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"})
    @patch("classification.time.sleep")
    @patch("classification.urlopen")
    def test_counts_transient_retry_and_rejects_truncated_answer(self, request, sleep):
        load_delivery(self.delivery("first", {"comment_id": "a", "comment_text": "It helped."}), self.db)
        request.side_effect = [model_response(POSITIVE, finish="MAX_TOKENS")]
        with self.assertRaisesRegex(ValueError, "complete answer.*saved=0 .*llm_calls=1"):
            classify_pending(self.db)
        self.assertEqual(self.labels()["a"], (None,) * 4)
        request.side_effect = [HTTPError("url", 503, "Unavailable", {}, io.BytesIO()), model_response(POSITIVE)]
        run = classify_pending(self.db)
        self.assertEqual((run.saved, run.llm_calls), (1, 2))
        sleep.assert_called_once()

    @patch("classification.urlopen")
    def test_blank_comment_can_gain_and_lose_classifiable_text(self, request):
        blank = {"comment_id": "a", "comment_text": " "}
        load_delivery(self.delivery("blank", blank), self.db)
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            self.assertEqual(classify_pending(self.db).llm_calls, 0)
            filled = dict(blank, comment_text="I got a rash.", edited_at="2026-01-02 12:00:00")
            load_delivery(self.delivery("filled", filled), self.db)
            with self.assertRaisesRegex(ValueError, "GEMINI_API_KEY.*llm_calls=0"):
                classify_pending(self.db)
        request.assert_not_called()
        request.return_value = model_response(FLAGGED)
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            self.assertEqual(classify_pending(self.db).llm_calls, 1)
            self.assertEqual(self.labels()["a"][2], 1)
            emptied = dict(blank, edited_at="2026-01-03 12:00:00")
            load_delivery(self.delivery("emptied", emptied), self.db)
            self.assertEqual(classify_pending(self.db).llm_calls, 0)
        self.assertEqual(self.labels()["a"], (None,) * 4)
        request.assert_called_once()

    @unittest.skipUnless(os.environ.get("WEFRA_LIVE_TEST") == "1", "opt-in live Gemini delivery check")
    def test_live_delivery_edit_and_replay_through_cli(self):
        edit = {"comment_id": "edit", "comment_text": "Das Mittel hilft mir sehr. Endlich kann ich gut schlafen!"}
        same = {"comment_id": "same", "comment_text": "Is the small pack in stock?"}
        likes = {"comment_id": "likes", "comment_text": "Should I take it before breakfast?", "likes": "1"}
        first = self.delivery("delivery_1", edit, same, likes, {"comment_id": "blank"})
        second = self.delivery(
            "delivery_2", same,
            dict(edit, comment_text="Es hilft, aber seit der zweiten Tablette zittern meine Hände. Das macht mir Sorgen.",
                 edited_at="2026-01-02 12:00:00"),
            dict(likes, likes="3", edited_at="2026-01-02 12:00:00"),
            {"comment_id": "new", "post_id": "missing", "comment_text": "My daughter got a rash after using it."},
        )

        def run_cli(folder, env):
            proc = subprocess.run([sys.executable, str(ROOT / "main.py"), str(folder), "--database", str(self.db)],
                                  env=env, capture_output=True, text=True, timeout=360)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            line = next(line for line in proc.stdout.splitlines() if line.startswith("Classification: "))
            print(f"\n{folder.name} — {line}", flush=True)
            return {name: int(n) for name, n in (field.split("=") for field in line.split()[1:])}

        one = run_cli(first, os.environ)
        baseline = self.labels()
        self.assertEqual(one["saved"], 3)
        self.assertGreaterEqual(one["llm_calls"], 3)
        self.assertEqual(baseline["edit"][:3], ("effect", "positive", 0))
        self.assertEqual(baseline["blank"], (None,) * 4)

        two = run_cli(second, os.environ)
        final = self.labels()
        self.assertEqual(two["saved"], 2)
        self.assertGreaterEqual(two["llm_calls"], 2)
        for key in ("same", "likes", "blank"):
            self.assertEqual(final[key], baseline[key])
        for key in ("edit", "new"):
            self.assertEqual((final[key][0], final[key][2]), ("side_effect", 1))
            print(f"{key}: {final[key]}", flush=True)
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

        replay = run_cli(second, {**os.environ, "GEMINI_API_KEY": ""})
        self.assertEqual(replay, {"saved": 0, "already_classified": 4, "blank": 1, "llm_calls": 0})
        self.assertEqual(exported.read_bytes(), before_csv)
        with open_database(self.db) as db:
            self.assertEqual(list(db.iterdump()), before_replay)
