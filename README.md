# Campaign Comment Insights

## Load delivery 1

From the supplied ZIP, place the four original CSVs in `data/delivery_1/`. Run this command from the repository root with Python 3 and SQLite 3.37 or later. The loader creates `campaign.sqlite3` if needed. Use `--database PATH` to choose a different file.

```sh
python3 main.py data/delivery_1
```

The command reads products, campaigns, posts and comments in that order. All four imports run in one transaction. A bad row or conflicting ID rolls back the delivery. Repeating this initial import on the same data preserves existing rows and classifications. This stage loads the first delivery only.

| Table | CSV rows | Repeated rows | Rows in SQLite after the first load |
|---|---:|---:|---:|
| Products | 3 | 0 | 3 |
| Campaigns | 10 | 1 | 9 |
| Posts | 73 | 1 | 72 |
| Comments | 3,105 | 75 | 3,030 |

### Verify the counts independently

This reads the original CSVs and the database directly. For each table it checks the entire set of IDs, so a missing ID cannot be hidden by a different row with the same total count.

```sh
python3 - <<'PY'
import csv
import sqlite3
from pathlib import Path

with sqlite3.connect("file:campaign.sqlite3?mode=ro", uri=True) as db:
    for table, key in [("products", "product_id"), ("campaigns", "campaign_id"),
                       ("posts", "post_id"), ("comments", "comment_id")]:
        with Path("data/delivery_1", table + ".csv").open(encoding="utf-8-sig", newline="") as f:
            source = [r[key].strip() for r in csv.DictReader(f)]
        stored = [r[0] for r in db.execute(f"SELECT {key} FROM {table}")]
        assert set(stored) == set(source) and len(stored) == len(set(source)), table
        print(f"{table}: {len(source)} source rows, {len(set(source))} distinct IDs, {len(stored)} stored")
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
PY
```

### Cleaning decisions for delivery 1

- **IDs and duplicates.** Keep one row per supplied primary key. All 77 repeat rows in delivery 1 match their originals in every CSV field. Two comments with different IDs keep their own records, even if their text is identical.
- **Comment text.** Strip outer whitespace and decode HTML entities once (for example, `&lt;3` becomes `<3`). Three source rows contained control characters from UTF-8 text being read as Latin-1. Reverse that decoding only when the whole comment converts losslessly. Preserve wording, punctuation, emoji and interior whitespace. Keep all 18 distinct blank comments with empty text and empty AI fields so their IDs still reconcile to the input.
- **Missing relationships.** Keep all 25 comments with an unknown post ID and the one campaign with an unknown product ID. Store the supplied reference in the matching `unresolved_*` column and leave the foreign key empty. This preserves comments for later review without assigning them to the wrong campaign or product.
- **Platforms and ingredients.** Normalize the ten platform labels to Facebook, Instagram, TikTok and YouTube. For example, `IG` and `Insta` both map to Instagram. Lowercase ingredient names and remove a trailing dose or concentration, so `Calcium Carbonate 680mg` becomes `calcium carbonate`. Preserve salt names such as `hcl`. The original CSV retains the full product description.
- **Numbers.** Interpret the German grouping separator in whole-number fields. For example, `86.073` impressions becomes `86073`. Store campaign budgets as integer euro cents, so `25.000` euros becomes `2500000` cents. Both blank impression counts stay SQL `NULL` because their values are unknown.
- **Dates and times.** Store dates in ISO year-month-day order. Dotted dates are day-first, and slash dates with AM/PM are month-first. Store Unix seconds and timestamps with explicit offsets as UTC. Preserve offset-free timestamps as local clock values with no timezone suffix because the export supplies none. Blank edit timestamps stay `NULL`.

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
