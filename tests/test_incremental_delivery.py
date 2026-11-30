import csv
import tempfile
import unittest
from pathlib import Path

from database import open_database
from main import FIELDS, load_delivery


class IncrementalDeliveryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.database = self.folder / "case.sqlite3"

    def import_comments(self, *rows):
        with (self.folder / "comments.csv").open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=FIELDS["comments"])
            writer.writeheader()
            writer.writerows(rows)
        return load_delivery(self.folder, self.database)["comments"]

    def test_new_edited_unchanged_and_older_replay(self):
        original = {"comment_id": "edit", "comment_text": "Original"}
        same = {"comment_id": "same", "comment_text": "Unchanged"}
        new = {"comment_id": "new", "comment_text": "New"}
        edit = dict(original, comment_text="Edited", edited_at="2026-01-02 12:00:00")
        self.import_comments(original, same)
        with open_database(self.database) as db:
            db.execute("UPDATE comments SET topic='other', sentiment='neutral', side_effect_flag=0, reason='Test label'")

        # The old text appears last. Source order must not override the timestamp.
        first = self.import_comments(new, same, edit, original, new)
        self.assertEqual((first["inserted"], first["updated"], first["unchanged"], first["extra_rows"]), (1, 1, 1, 2))
        with open_database(self.database) as db:
            self.assertEqual(db.execute("SELECT comment_id, topic FROM comments ORDER BY 1").fetchall(),
                             [("edit", None), ("new", None), ("same", "other")])
            db.execute("UPDATE comments SET topic='side_effect', sentiment='negative', side_effect_flag=1, "
                       "reason='Test edit' WHERE comment_id='edit'")
        replay = self.import_comments(original, edit, same, new)
        self.assertEqual((replay["inserted"], replay["updated"], replay["unchanged"]), (0, 0, 3))
        earlier_edit = dict(original, edited_at="2026-01-01 10:00:00")
        self.assertEqual(self.import_comments(earlier_edit)["older"], 1)
        self.assertEqual(self.import_comments(original)["older"], 1)
        # A newer timestamp with only a different like count keeps the classification.
        self.import_comments(dict(edit, edited_at="2026-01-03 12:00:00", likes="2"))
        with open_database(self.database) as db:
            self.assertEqual(db.execute("SELECT comment_text, side_effect_flag, reason, likes FROM comments "
                                        "WHERE comment_id='edit'").fetchone(), ("Edited", 1, "Test edit", 2))

    def test_ambiguous_edit_rolls_back_whole_delivery(self):
        original = {"comment_id": "c1", "comment_text": "First", "edited_at": "2026-01-02 12:00:00"}
        self.import_comments(original)
        new = {"comment_id": "new", "comment_text": "Another comment"}
        with self.assertRaisesRegex(ValueError, "conflicting rows"):
            self.import_comments(new, dict(original, comment_text="Different"))
        with open_database(self.database) as db:
            self.assertEqual(db.execute("SELECT comment_id,comment_text FROM comments").fetchall(), [("c1", "First")])
