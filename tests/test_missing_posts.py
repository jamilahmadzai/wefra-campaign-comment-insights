import csv
import tempfile
import unittest
from pathlib import Path

from dashboard import render_dashboard
from database import open_database
from main import FIELDS, load_delivery


def write_delivery(folder, **tables):
    folder.mkdir()
    for table, rows in tables.items():
        with (folder / f"{table}.csv").open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=FIELDS[table])
            writer.writeheader()
            writer.writerows(rows)


REVIEW_QUERY = """
    SELECT c.comment_id, c.comment_text, c.topic, c.sentiment, c.reason,
           c.unresolved_post_id, p.post_id, a.campaign_id, pr.product_id
    FROM comments AS c
    LEFT JOIN posts AS p ON p.post_id = c.post_id
    LEFT JOIN campaigns AS a ON a.campaign_id = p.campaign_id
    LEFT JOIN products AS pr ON pr.product_id = a.product_id
    WHERE c.side_effect_flag = 1
"""


class MissingPostTest(unittest.TestCase):
    def test_flag_remains_visible_before_and_after_post_arrives(self):
        comment = {"comment_id": "C42", "post_id": "P42", "comment_text": "I felt dizzy."}
        # A delivery may send the missing post alone or repeat its comment as well.
        for resend in (False, True):
            with self.subTest(resend=resend), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                database = root / "case.sqlite3"
                write_delivery(
                    root / "first",
                    products=[{"product_id": "PR1"}],
                    campaigns=[{"campaign_id": "CA1", "product_id": "PR1"}],
                    comments=[comment],
                )
                load_delivery(root / "first", database)
                with open_database(database) as db:
                    db.execute("""
                        UPDATE comments SET side_effect_flag = 1, topic = 'side_effect',
                            sentiment = 'negative', reason = 'Mentions dizziness.'
                        WHERE comment_id = 'C42'
                    """)
                    label = ("C42", "I felt dizzy.", "side_effect", "negative", "Mentions dizziness.")
                    self.assertEqual(db.execute(REVIEW_QUERY).fetchall(), [label + ("P42", None, None, None)])

                page = render_dashboard(database, "/review")
                self.assertIn("<small>P42</small> Record unavailable", page)
                self.assertEqual(page.count("<dd>Unavailable</dd>"), 2)
                self.assertIn("Mentions dizziness.", page)

                later = root / "later"
                follow_up = {"posts": [{"post_id": "P42", "campaign_id": "CA1"}]}
                if resend:
                    follow_up["comments"] = [comment]
                write_delivery(later, **follow_up)
                self.assertEqual((later / "comments.csv").exists(), resend)
                for _ in range(2):
                    load_delivery(later, database)
                    with open_database(database) as db:
                        self.assertEqual(db.execute(REVIEW_QUERY).fetchall(), [label + (None, "P42", "CA1", "PR1")])
                        self.assertEqual(db.execute("SELECT COUNT(*) FROM comments").fetchone()[0], 1)
                        self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
                    page = render_dashboard(database, "/review")
                    self.assertEqual(page.count("<small>C42</small>"), 1)
                    for linked_id in ("P42", "CA1", "PR1"):
                        self.assertIn(f"<small>{linked_id}</small>", page)
                    self.assertNotIn("Record unavailable", page)
                    self.assertIn("Mentions dizziness.", page)
