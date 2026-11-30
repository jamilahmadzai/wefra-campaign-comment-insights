# AI log

I used Codex to inspect the CSVs and draft the SQLite schema, the Python initializer, and the README. During review, I checked the proposed relationships against the brief and used temporary records to exercise them.

## Simplifying the first schema

Codex initially proposed seven tables. When I compared the diagram with WEFRA’s brief, I noticed that each product already had an active ingredient and each comment needed only one current classification. I removed the two separate tables (`ingredients` and `classifications`), kept the ingredient name on the product, and stored the AI labels and reason directly on the comment. That left five tables in total, one for each of the four CSV exports and one for openFDA reaction counts.

To check the change, we gave two sample products the same ingredient and verified that both matched the same reaction row. We also changed a classified comment’s text and confirmed that its old labels cleared. An edit to its like count kept the labels.
