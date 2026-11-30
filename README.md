# Campaign Comment Insights

## Load the CSV deliveries

Place the supplied `data/delivery_1/` and `data/delivery_2/` folders under the repository root. Run these commands from that root with Python 3 and SQLite 3.37 or later. The loader creates `campaign.sqlite3` if needed. Use `--database PATH` to choose a different file.

```sh
python3 main.py data/delivery_1
python3 main.py data/delivery_2
python3 main.py data/delivery_2
```

Each command imports one folder’s CSVs in a single transaction, reading the available files in parent-to-child order. A missing file leaves existing records in place. Delivery 2 has no products file, so all three products carry forward. After the CSV import, the command fetches openFDA reactions for ingredients without stored results. The first fetch requires internet access. The same command accepts future folders with these headers.

### First delivery

| Table | CSV rows | Repeated rows | Rows in SQLite after the first load |
|---|---:|---:|---:|
| Products | 3 | 0 | 3 |
| Campaigns | 10 | 1 | 9 |
| Posts | 73 | 1 | 72 |
| Comments | 3,105 | 75 | 3,030 |

### Second delivery and replay

| Comment import | Raw CSV rows | Distinct IDs | Inserted | Updated | Unchanged |
|---|---:|---:|---:|---:|---:|
| First pass over delivery 2 | 514 | 503 | 434 | 30 | 39 |
| Second pass over delivery 2 | 514 | 503 | 0 | 0 | 503 |

The 11 extra CSV rows consist of 10 exact repeats and one comment supplied as both an original and an edit. Before writing to SQLite, the loader chooses one version per ID. An explicit `edited_at` takes precedence over an undated original, and the newest timestamp wins even if its row appears first. When a later timestamp changes only metadata, the existing labels stay in place. A replay of an older version leaves the accepted edit intact. Conflicting rows without a distinct latest revision, or competing timestamps with unknown timezone ordering, stop the import and roll back its changes.

Delivery 2 also added one campaign and 14 posts. Both passes ended with 3 products, 10 campaigns, 86 posts and 3,464 comments. The second pass produced the same logical SQLite dump as the first.

### Verify the comment counts independently

After both deliveries, use the original CSVs to count new IDs and compare overlapping texts. In these two supplied files each edited ID has just one dated revision. Sorting the originals before the edits makes the dated text the final value for each ID. The check uses the project's text cleanup to compare the expected wording with SQLite.

```sh
python3 - <<'PY'
import csv
import sqlite3
from pathlib import Path
from cleaning import clean_comment

def source_texts(folder):
    with Path("data", folder, "comments.csv").open(encoding="utf-8-sig", newline="") as file:
        rows = sorted(csv.DictReader(file), key=lambda row: bool(row["edited_at"].strip()))
    return {row["comment_id"].strip(): clean_comment(row["comment_text"]) for row in rows}

first = source_texts("delivery_1")
second = source_texts("delivery_2")
shared = first.keys() & second.keys()
edited = {key for key in shared if first[key] != second[key]}
counts = len(second.keys() - first.keys()), len(edited), len(shared - edited)
assert counts == (434, 30, 39)
print("New, edited, unchanged:", *counts)

with sqlite3.connect("file:campaign.sqlite3?mode=ro", uri=True) as db:
    stored = db.execute("SELECT comment_id, comment_text FROM comments").fetchall()
    assert len(stored) == 3464 and dict(stored) == {**first, **second}
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    print("All 3,464 IDs and their current texts match.")
PY
```

Run the tests with `python3 -m unittest discover -s tests -v`. They use temporary databases to check missing posts, edits, older replays, and openFDA refresh and failure handling. The openFDA tests simulate API responses and run offline.

### Cleaning decisions for delivery 1

- **IDs and duplicates.** Keep one row per supplied primary key. All 77 repeat rows in delivery 1 match their originals in every CSV field. Two comments with different IDs keep their own records, even if their text is identical.
- **Comment text.** Strip outer whitespace and decode HTML entities once (for example, `&lt;3` becomes `<3`). Three source rows contained control characters from UTF-8 text being read as Latin-1. Reverse that decoding only when the whole comment converts losslessly. Preserve wording, punctuation, emoji and interior whitespace. Keep all 18 distinct blank comments with empty text and empty AI fields so their IDs still reconcile to the input.
- **Missing relationships.** Keep all 25 comments with an unknown post ID and the one campaign with an unknown product ID. Store the supplied reference in the matching `unresolved_*` column and leave the foreign key empty. This preserves comments for later review without assigning them to the wrong campaign or product.
- **Platforms and ingredients.** Normalize the ten platform labels to Facebook, Instagram, TikTok and YouTube. For example, `IG` and `Insta` both map to Instagram. Lowercase ingredient names and remove a trailing dose or concentration, so `Calcium Carbonate 680mg` becomes `calcium carbonate`. Preserve salt names such as `hcl`. The original CSV retains the full product description.
- **Numbers.** Interpret the German grouping separator in whole-number fields. For example, `86.073` impressions becomes `86073`. Store campaign budgets as integer euro cents, so `25.000` euros becomes `2500000` cents. Both blank impression counts stay SQL `NULL` because their values are unknown.
- **Dates and times.** Store dates in ISO year-month-day order. Dotted dates are day-first, and slash dates with AM/PM are month-first. Store Unix seconds and timestamps with explicit offsets as UTC. Preserve offset-free timestamps as local clock values with no timezone suffix because the export supplies none. Blank edit timestamps stay `NULL`.

## Reported reactions by active ingredient

The pipeline searches adverse event reports by the exact standardized substance name in `patient.drug.openfda.substance_name.exact`. It expands a trailing `HCl` to `HYDROCHLORIDE` for the query. It asks openFDA to count complete reaction terms with `count=patient.reaction.reactionmeddrapt.exact` and keeps the top 10 per ingredient. Products that share an ingredient share its stored counts. A report can list several drugs and reactions. These counts describe what was reported and cannot establish causation or incidence. [FDA counting example](https://open.fda.gov/apis/drug/event/example-api-queries/) · [FDA explanation of the data](https://open.fda.gov/apis/drug/event/)

On 30 November 2026, all 30 stored terms and counts matched the three API responses. The responses listed 28 October 2026 as the dataset’s last update.

| Product | Stored ingredient | Most-reported term | Reports |
|---|---|---|---:|
| Calmeryn Night | diphenhydramine hcl | OFF LABEL USE | 33,773 |
| Gastrelle | calcium carbonate | FATIGUE | 32,126 |
| Dermolyx | hydrocortisone | OFF LABEL USE | 13,803 |

Normal delivery runs reuse saved reactions. To replace the rankings with current figures, rerun a delivery with the refresh option. The command prints the retrieval date in UTC.

```sh
python3 main.py data/delivery_2 --refresh-openfda
```

Compare the ten live hydrocortisone terms and counts with the ten SQLite rows using these commands. Later API updates can change the figures.

```sh
curl --fail --silent --show-error --get 'https://api.fda.gov/drug/event.json' \
  --data-urlencode 'search=patient.drug.openfda.substance_name.exact:"HYDROCORTISONE"' \
  --data-urlencode 'count=patient.reaction.reactionmeddrapt.exact' \
  --data-urlencode 'limit=10'
sqlite3 -readonly -header -column campaign.sqlite3 \
  "SELECT reaction, report_count FROM ingredient_reactions
   WHERE active_ingredient = 'hydrocortisone' ORDER BY report_count DESC, reaction;"
```

A valid empty result or openFDA’s specific `404 No matches found!` response stores zero rows for that ingredient. The next delivery checks it again. A connection error, other API error or malformed response exits the command with an error and preserves the previous rankings for every ingredient. The CSV import has already committed, so the same command can be retried.

## Check the classification prompt

The [classification prompt](prompts/classify_comment.txt) gives possible side effects priority for human review. The [live check](tests/check_classification_prompt.py) sends eight synthetic comments to Gemini 3.1 Flash-Lite, one at a time. It compares each response with the topic, sentiment and review flag chosen before testing. The script prints the model’s reason so a reviewer can check it against the original comment.

With `GEMINI_API_KEY` set in your environment, run this from the repository root. The check uses Python’s standard library and runs independently of the delivery database.

```sh
python3 tests/check_classification_prompt.py
```

On 30 November 2026, all eight examples matched. The model flagged uncertain hand tremors, grogginess despite a benefit, burning skin despite a denial of rash, and a question about feeling faint. The four controls covered relief with an explicit denial, a denial alone, stock availability and dose timing. Each flagged reason quoted the relevant wording from the comment.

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

### Comments whose posts arrive later

A comment whose post is missing keeps the supplied ID in `unresolved_post_id`. Its `post_id` stays empty. A review query starts from flagged comments and uses `LEFT JOIN` for posts, campaigns and products, so a flag stays visible even when its context is unknown.

After importing posts, the loader checks stored comments for matching post IDs. When it finds a match, it moves the supplied ID into `post_id` and clears `unresolved_post_id`. This happens before the loader reads the incoming comments, so it works whether the export repeats the comment or omits it. Only those two link fields change. The comment’s text and classification are preserved.

Run the missing-post test from the repository root. It uses a temporary database and a manually assigned flag.

```sh
python3 -m unittest discover -s tests -p test_missing_posts.py -v
```

## Try the duplicate-ID check

This example uses a temporary in-memory database. The first insert succeeds. SQLite rejects the second with `UNIQUE constraint failed: comments.comment_id` because both rows use the same primary key.

```sh
sqlite3 :memory: <<'SQL'
.read schema.sql
INSERT INTO comments (comment_id, comment_text) VALUES ('demo-1', 'First text');
INSERT INTO comments (comment_id, comment_text) VALUES ('demo-1', 'Edited text');
SQL
```
