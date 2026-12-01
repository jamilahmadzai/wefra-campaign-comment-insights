import sqlite3
import tempfile
import unittest
from pathlib import Path

from dashboard import campaign_counts, product_counts, render_dashboard
from database import initialize_database, open_database


class DashboardTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.database = Path(temp.name) / "campaign.sqlite3"
        initialize_database(self.database)

    def test_counts_only_current_sentiment_for_linked_comments(self):
        with open_database(self.database) as db:
            db.executescript("""
                INSERT INTO campaigns (campaign_id, campaign_name) VALUES ('C1','A & B'), ('C2','A & B');
                INSERT INTO posts (post_id, campaign_id) VALUES ('p1','C1'), ('p2','C1'), ('p3',NULL);
                INSERT INTO comments (comment_id, post_id, comment_text, topic, sentiment, side_effect_flag, reason)
                VALUES ('a','p1','Helped','effect','positive',0,'Relief.'),
                       ('b','p2','Also helped','effect','positive',0,'Relief.'),
                       ('c','p2','How much?','usage_question','neutral',0,'Question.'),
                       ('d','p1','Rash','side_effect','negative',1,'Rash.'),
                       ('e','p2','',NULL,NULL,NULL,NULL),
                       ('f','p2','Awaiting classification',NULL,NULL,NULL,NULL),
                       ('g',NULL,'Missing post','other','positive',0,'Positive.'),
                       ('h','p3','Post without a campaign','other','neutral',0,'Neutral.');
            """)
        rows, total = campaign_counts(self.database)
        self.assertEqual(total, 8)
        self.assertEqual([tuple(row) for row in rows], [
            ("C1", "A & B", 2, 1, 1, 2), ("C2", "A & B", 0, 0, 0, 0),
        ])
        page = render_dashboard(self.database)
        self.assertIn("A &amp; B", page)
        self.assertIn("2 comments have no linked campaign", page)
        # A later edit invalidates the old labels. Refreshing should move the count immediately.
        with open_database(self.database) as db:
            db.execute("UPDATE comments SET comment_text='Edited' WHERE comment_id='a'")
        rows, _ = campaign_counts(self.database)
        self.assertEqual(tuple(rows[0])[2:], (1, 1, 1, 3))

    def test_empty_database_and_missing_file(self):
        self.assertIn("No campaigns loaded.", render_dashboard(self.database))
        self.assertIn("No products loaded.", render_dashboard(self.database, "/products"))
        empty_review = render_dashboard(self.database, "/review")
        self.assertIn("No comments are currently flagged.", empty_review)
        self.assertNotIn("Refresh after classification", empty_review)
        missing = self.database.with_name("missing.sqlite3")
        with self.assertRaises(sqlite3.OperationalError):
            campaign_counts(missing)
        self.assertFalse(missing.exists())

    def test_product_flags_stay_separate_from_shared_ingredient_reactions(self):
        with open_database(self.database) as db:
            db.executescript("""
                INSERT INTO products (product_id, product_name, active_ingredient)
                VALUES ('P1','One','hydrocortisone'), ('P2','Two','HYDROCORTISONE'), ('P3','Three',NULL);
                INSERT INTO campaigns (campaign_id, product_id) VALUES ('C1','P1'), ('C2','P2'), ('C3',NULL);
                INSERT INTO posts (post_id, campaign_id) VALUES ('p1','C1'), ('p2','C2'), ('p3','C3');
                INSERT INTO comments (comment_id, post_id, comment_text, topic, sentiment, side_effect_flag, reason)
                VALUES ('a','p1','Rash','side_effect','negative',1,'Rash.'),
                       ('b','p1','Pending',NULL,NULL,NULL,NULL),
                       ('c','p2','Helped','effect','positive',0,'Relief.'),
                       ('d','p3','Itching','side_effect','negative',1,'Itching.');
                INSERT INTO ingredient_reactions VALUES ('hydrocortisone','FATIGUE',5);
            """)
        before, _, _ = product_counts(self.database)
        with open_database(self.database) as db:
            db.executemany("INSERT INTO ingredient_reactions VALUES ('hydrocortisone',?,?)",
                           [("RASH", 20), ("NAUSEA", 5), ("ITCHING", 3)])
        after, reactions, unlinked = product_counts(self.database)
        self.assertEqual(before, after)
        self.assertEqual([(r["product_id"], r["linked"], r["classified"], r["flagged"]) for r in after],
                         [("P1", 2, 1, 1), ("P2", 1, 1, 0), ("P3", 0, 0, 0)])
        self.assertEqual(unlinked, 1)
        self.assertEqual(reactions["P1"], [("RASH", 20), ("FATIGUE", 5), ("NAUSEA", 5), ("ITCHING", 3)])
        self.assertEqual(reactions["P2"], reactions["P1"])
        self.assertFalse(reactions["P3"])
        page = render_dashboard(self.database, "/products")
        self.assertIn("1 flagged comment has no linked product.", page)
        self.assertIn("No openFDA results stored.", page)
        for product in ("One (P1)", "Two (P2)"):
            self.assertIn(f'aria-label="1 more reaction for {product}"', page)

    def test_queue_shows_current_flags_with_partial_context(self):
        with open_database(self.database) as db:
            db.executescript("""
                INSERT INTO campaigns (campaign_id, campaign_name, unresolved_product_id)
                VALUES ('C1','Spring & Summer','P99');
                INSERT INTO posts (post_id, campaign_id, unresolved_campaign_id, platform)
                VALUES ('post1','C1',NULL,'Instagram'), ('post2',NULL,'C99','TikTok');
                INSERT INTO comments (comment_id, post_id, comment_text, topic, sentiment, side_effect_flag, reason)
                VALUES ('flag1','post1','Rötung & Jucken','side_effect','negative',1,'Reports a rash & itching.'),
                       ('flag2','post2','Felt unwell','side_effect','neutral',1,'Mentions feeling unwell.'),
                       ('safe','post1','It helped','effect','positive',0,'Reports relief.'),
                       ('pending',NULL,'Unclassified text',NULL,NULL,NULL,NULL),
                       ('blank',NULL,'',NULL,NULL,NULL,NULL);
            """)
        page = render_dashboard(self.database, "/review")
        for key in ("flag1", "flag2"):
            self.assertEqual(page.count(f"<small>{key}</small>"), 1)
        for key in ("safe", "pending", "blank"):
            self.assertNotIn(f"<small>{key}</small>", page)
        for value in ("Rötung &amp; Jucken", "Reports a rash &amp; itching.", "Spring &amp; Summer",
                      "<small>P99</small> Record unavailable", "<small>C99</small> Record unavailable"):
            self.assertIn(value, page)
        self.assertIn("<b>1</b><span>Awaiting classification</span>", page)
        with open_database(self.database) as db:
            db.execute("UPDATE comments SET comment_text = 'Edited text' WHERE comment_id = 'flag1'")
        page = render_dashboard(self.database, "/review")
        self.assertNotIn("<small>flag1</small>", page)
        self.assertIn("<small>flag2</small>", page)
        with open_database(self.database) as db:
            db.execute("UPDATE comments SET comment_text = 'Updated text' WHERE comment_id = 'flag2'")
        page = render_dashboard(self.database, "/review")
        self.assertIn("<b>0</b><span>Flagged comments</span>", page)
        self.assertIn("<b>3</b><span>Awaiting classification</span>", page)
        self.assertIn("Refresh after classification", page)
