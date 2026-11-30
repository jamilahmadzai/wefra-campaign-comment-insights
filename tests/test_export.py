import csv
import tempfile
import unittest
from pathlib import Path

from database import initialize_database, open_database
from export import export_classifications


class ExportTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "campaign.sqlite3"
        self.csv = self.db.parent / "output" / "classified_comments.csv"
        initialize_database(self.db)

    def test_round_trip_includes_blank_and_missing_post_and_is_stable(self):
        reason = 'Reports "Übelkeit", then\ndizziness.'
        with open_database(self.db) as db:
            db.executemany("""
                INSERT INTO comments
                    (comment_id, comment_text, unresolved_post_id, topic, sentiment, side_effect_flag, reason)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, [
                ("c", "Mir ist übel.", "missing", "side_effect", "negative", 1, reason),
                ("a", "It helped.", None, "effect", "positive", 0, "Reports relief."),
                ("b", "", None, None, None, None, None),
            ])
            count = db.execute("SELECT COUNT(*) FROM comments").fetchone()[0]

        self.assertEqual(export_classifications(self.db, self.csv), count)
        with self.csv.open(encoding="utf-8", newline="") as file:
            rows = csv.reader(file, strict=True)
            self.assertEqual(next(rows), ["comment_id", "topic", "sentiment", "side_effect_flag", "reason"])
            self.assertEqual(list(rows), [
                ["a", "effect", "positive", "false", "Reports relief."],
                ["b", "", "", "", ""],
                ["c", "side_effect", "negative", "true", reason],
            ])
        before = self.csv.read_bytes()
        export_classifications(self.db, self.csv)
        self.assertEqual(self.csv.read_bytes(), before)

    def test_pending_text_edit_preserves_last_complete_export(self):
        with open_database(self.db) as db:
            db.execute("""
                INSERT INTO comments (comment_id, comment_text, topic, sentiment, side_effect_flag, reason)
                VALUES ('a', 'It helped.', 'effect', 'positive', 0, 'Reports relief.')
            """)
        export_classifications(self.db, self.csv)
        before = self.csv.read_bytes()
        with open_database(self.db) as db:
            db.execute("UPDATE comments SET comment_text = 'Now I have a rash.' WHERE comment_id = 'a'")
        with self.assertRaisesRegex(ValueError, "1 nonblank comment"):
            export_classifications(self.db, self.csv)
        self.assertEqual(self.csv.read_bytes(), before)
