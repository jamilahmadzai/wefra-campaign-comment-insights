# Campaign Comment Insights

## Create the SQLite database

Run these commands from the repository root. Python 3 with SQLite 3.37 or later is sufficient for this step. The first command shows the SQLite version used by Python. The second reads the table definitions in `schema.sql` and creates a local database.

```sh
python3 -c 'import sqlite3; print(sqlite3.sqlite_version)'
python3 database.py campaign.sqlite3
```

On the first run the database is empty. Running the command again preserves its rows. The database file is ignored by Git.

## Inspect the schema

Use the SQLite command-line shell to list the five tables, inspect the definition of a comment, and see which table its post ID references.

```sh
sqlite3 -readonly campaign.sqlite3 ".tables"
sqlite3 -readonly campaign.sqlite3 ".schema comments"
sqlite3 -readonly -header -column campaign.sqlite3 "PRAGMA foreign_key_list(comments);"
```

A product can have several campaigns, a campaign can have several posts, and a post can have several comments. Each comment holds its own topic, sentiment, side-effect flag and reason. All four fields are empty until classification succeeds. Changing the comment text clears its old classification. An unchanged text or a change to likes alone preserves the result.

```mermaid
erDiagram
    PRODUCTS }o..o{ INGREDIENT_REACTIONS : "matches by active ingredient"
    PRODUCTS |o--o{ CAMPAIGNS : "is promoted by"
    CAMPAIGNS |o--o{ POSTS : contains
    POSTS |o--o{ COMMENTS : receives
```

The dotted line represents a lookup by the cleaned ingredient name. For example, products containing hydrocortisone can all use the same hydrocortisone reaction counts. The solid lines show foreign keys between the four CSV tables.

A comment whose post is missing keeps the supplied ID in `unresolved_post_id`. Its `post_id` stays empty until that post is available. This keeps the comment available for review and lets SQLite enforce the foreign key on resolved links.

## Try the duplicate-ID check

This example uses a temporary in-memory database. The first insert succeeds. SQLite rejects the second with `UNIQUE constraint failed: comments.comment_id` because both rows use the same primary key.

```sh
sqlite3 :memory: <<'SQL'
.read schema.sql
INSERT INTO comments (comment_id, comment_text) VALUES ('demo-1', 'First text');
INSERT INTO comments (comment_id, comment_text) VALUES ('demo-1', 'Edited text');
SQL
```
