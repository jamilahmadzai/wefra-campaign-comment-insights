# AI log

I used Codex to inspect the CSVs and draft the SQLite schema, the Python initializer, and the README. During review, I checked the proposed relationships against the brief and used temporary records to exercise them.

## Simplifying the first schema

Codex initially proposed seven tables. While reviewing the diagram, I asked which tables the assignment actually required. The ingredient name was already available on each product, and each comment needed only one current classification.

We reduced the schema to the four export tables and one table for openFDA reaction counts. To check the change, we gave two sample products the same ingredient and verified that both matched the same reaction row. We also changed a classified comment’s text and confirmed that its old labels cleared. An edit to its like count kept the labels.
