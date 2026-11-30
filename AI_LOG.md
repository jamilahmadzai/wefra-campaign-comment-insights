# AI log

I used Codex to inspect the CSVs and draft the SQLite schema, the Python initializer, and the README. During review, I checked the proposed relationships against the brief and used temporary records to exercise them.

## Simplifying the first schema

Codex initially proposed seven tables. When I compared the diagram with WEFRA’s brief, I noticed that each product already had an active ingredient and each comment needed only one current classification. I removed the two separate tables (`ingredients` and `classifications`), kept the ingredient name on the product, and stored the AI labels and reason directly on the comment. That left five tables in total, one for each of the four CSV exports and one for openFDA reaction counts.

To check the change, we gave two sample products the same ingredient and verified that both matched the same reaction row. We also changed a classified comment’s text and confirmed that its old labels cleared. An edit to its like count kept the labels.

## An unchanged comment could look like a conflict

The first loader Codex wrote compared an incoming comment with its stored row. A two-step test exposed a false conflict. The first export contained a comment whose post was missing. The second supplied that post and repeated the exact same comment. The loader saw the newly available post ID and rejected the row because the saved comment still had an unresolved link.

We moved link resolution to just after the posts import. The [missing-post test](tests/test_missing_posts.py) now checks both versions of the second export, with and without the repeated comment. In both cases the flagged comment stays visible and picks up its post, campaign and product. Replaying the export keeps one comment with its original text and labels.

## The test for a post arriving alone still wrote a comments file

During the commit review, we ran the test helper with only a post and listed the files it created. Codex’s helper wrote four CSVs, including a header-only `comments.csv`. The test passed, but it had never exercised a delivery containing just `posts.csv`.

We changed the helper to write only the supplied tables. The test now checks whether `comments.csv` exists in each scenario. With only `posts.csv` present, the stored comment still picks up its post, campaign and product. Running the same delivery again preserves its flag and keeps one copy of the comment.
