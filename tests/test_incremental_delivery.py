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

    def write_table(self, table, *rows):
        with (self.folder / f"{table}.csv").open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=FIELDS[table])
            writer.writeheader()
            writer.writerows(rows)

    def import_comments(self, *rows):
        self.write_table("comments", *rows)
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

    def test_engagement_refresh_keeps_labels_and_replays_cleanly(self):
        post = {"post_id": "P1", "likes": "3", "impressions": "100"}
        first = {"comment_id": "C1", "post_id": "P1", "comment_text": "My skin itches.", "likes": "3"}
        dated = dict(first, comment_id="C2", edited_at="2026-01-02 12:00:00")
        self.write_table("posts", post)
        self.import_comments(first, dated)
        with open_database(self.database) as db:
            db.execute("UPDATE comments SET topic='side_effect', sentiment='negative', side_effect_flag=1, "
                       "reason='Reports itching.'")

        self.write_table("posts", dict(post, likes="2", impressions="200"))
        self.write_table("comments", dict(first, likes="2"), dict(dated, likes="4"))
        report = load_delivery(self.folder, self.database)
        self.assertEqual((report["posts"]["updated"], report["comments"]["updated"]), (1, 2))
        with open_database(self.database) as db:
            self.assertEqual(db.execute("SELECT likes, impressions FROM posts").fetchone(), (2, 200))
            self.assertEqual(db.execute("SELECT likes,topic,sentiment,side_effect_flag,reason FROM comments "
                                        "ORDER BY comment_id").fetchall(),
                             [(n, "side_effect", "negative", 1, "Reports itching.") for n in (2, 4)])
        replay = load_delivery(self.folder, self.database)
        self.assertEqual((replay["posts"]["unchanged"], replay["comments"]["unchanged"]), (1, 2))
        with self.assertRaisesRegex(ValueError, "conflicting rows"):
            self.import_comments(first, dict(first, likes="2"))

    def test_oversized_count_or_budget_reports_source_line_and_rolls_back(self):
        self.write_table("campaigns", {"campaign_id": "A", "budget_eur": "92233720368547758,07"})
        self.import_comments({"comment_id": "C", "likes": str(2**63 - 1)})
        self.write_table("campaigns", {"campaign_id": "new", "budget_eur": "0,01"})
        with self.assertRaisesRegex(ValueError, "comments.csv, line 2: .*integer range"):
            self.import_comments({"comment_id": "large", "likes": str(2**63)})
        self.write_table("campaigns", {"campaign_id": "large", "budget_eur": "92233720368547758,08"})
        with self.assertRaisesRegex(ValueError, "campaigns.csv, line 2: .*integer range"):
            load_delivery(self.folder, self.database)
        with open_database(self.database) as db:
            self.assertEqual(db.execute("SELECT campaign_id,budget_eur_cents FROM campaigns").fetchall(),
                             [("A", 2**63 - 1)])
            self.assertEqual(db.execute("SELECT comment_id,likes FROM comments").fetchall(), [("C", 2**63 - 1)])

    def test_repeated_comment_matches_after_reversible_text_repair(self):
        text = "Für mich ist das zu kühl."
        row = {"comment_id": "C", "comment_text": text}
        damaged = text.encode("utf-8").decode("latin-1")
        self.assertTrue(damaged.isprintable())
        self.import_comments(dict(row, comment_text=damaged))
        self.assertEqual(self.import_comments(row)["unchanged"], 1)

    def test_youtube_abbreviation_in_new_and_previously_loaded_posts(self):
        self.write_table("posts", {"post_id": "P", "platform": "YT"})
        comment = {"comment_id": "C", "post_id": "P", "comment_text": "My skin itches."}
        self.import_comments(comment)
        with open_database(self.database) as db:
            self.assertEqual(db.execute("SELECT platform FROM posts").fetchone(), ("YouTube",))
            db.execute("UPDATE posts SET platform='YT'")
            db.execute("UPDATE comments SET topic='side_effect', sentiment='negative', side_effect_flag=1, "
                       "reason='Reports itching.'")
        # An existing database can also receive a delivery containing only comments.
        (self.folder / "posts.csv").unlink()
        self.assertEqual(self.import_comments(comment)["unchanged"], 1)
        with open_database(self.database) as db:
            self.assertEqual(db.execute("SELECT platform, side_effect_flag, reason FROM posts JOIN comments "
                                        "USING(post_id)").fetchone(), ("YouTube", 1, "Reports itching."))
