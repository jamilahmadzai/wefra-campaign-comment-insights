import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from database import initialize_database, open_database
from openfda import enrich_reactions


def response(payload):
    return io.BytesIO(json.dumps(payload).encode())


def not_found(message):
    body = response({"error": {"code": "NOT_FOUND", "message": message}})
    return HTTPError("https://api.fda.gov/drug/event.json", 404, "Not Found", {}, body)


class OpenFDATest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "case.sqlite3"
        initialize_database(self.db)
        with open_database(self.db) as db:
            db.executemany("INSERT INTO products (product_id, active_ingredient) VALUES (?, ?)",
                           [("a", "diphenhydramine hcl"), ("b", "diphenhydramine hcl")])

    def saved(self):
        with open_database(self.db) as db:
            return db.execute("SELECT active_ingredient, reaction, report_count FROM ingredient_reactions").fetchall()

    @patch("openfda.urlopen")
    def test_shared_ingredient_query_cache_and_replacement(self, request):
        request.return_value = response({"results": [{"term": "TERM A", "count": 12}]})
        enrich_reactions(self.db)
        enrich_reactions(self.db)
        request.assert_called_once()
        url = urlsplit(request.call_args[0][0])
        self.assertEqual((url.hostname, url.path), ("api.fda.gov", "/drug/event.json"))
        self.assertEqual(parse_qs(url.query), {
            "search": ['patient.drug.openfda.substance_name.exact:"DIPHENHYDRAMINE HYDROCHLORIDE"'],
            "count": ["patient.reaction.reactionmeddrapt.exact"], "limit": ["10"],
        })
        self.assertEqual(self.saved(), [("diphenhydramine hcl", "TERM A", 12)])
        request.return_value = response({"results": [{"term": "TERM B", "count": 15}]})
        enrich_reactions(self.db, refresh=True)
        self.assertEqual(self.saved(), [("diphenhydramine hcl", "TERM B", 15)])

    @patch("openfda.urlopen")
    def test_failed_refresh_preserves_every_ingredient_and_no_match_clears_old_terms(self, request):
        with open_database(self.db) as db:
            db.execute("INSERT INTO products (product_id, active_ingredient) VALUES ('c', 'hydrocortisone')")
            db.executemany("INSERT INTO ingredient_reactions VALUES (?, 'OLD TERM', 5)",
                           [("diphenhydramine hcl",), ("hydrocortisone",)])
        before = self.saved()
        for error in (not_found("Unknown route"), HTTPError("url", 503, "Unavailable", {}, io.BytesIO()),
                      response({"results": [{"term": "BROKEN", "count": -1}]}),
                      response({"results": [{"term": "BROKEN", "count": 2**63}]})):
            with self.subTest(error=type(error).__name__):
                request.side_effect = [response({"results": [{"term": "NEW TERM", "count": 9}]}), error]
                with self.assertRaisesRegex(ValueError, "hydrocortisone: openFDA request failed"):
                    enrich_reactions(self.db, refresh=True)
                self.assertEqual(self.saved(), before)

        request.side_effect = [response({"results": []}), not_found("No matches found!")]
        messages = enrich_reactions(self.db, refresh=True)
        self.assertEqual(self.saved(), [])
        self.assertEqual(len(messages), 2)
        self.assertTrue(all("fetched 0 reaction terms" in message for message in messages))
