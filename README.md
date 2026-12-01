# Campaign Comment Insights

The pipeline uses Gemini 3.1 Flash-Lite to classify campaign comments and saves the results in SQLite. Any possible side effect takes priority and is flagged for human review. [Classification prompt](prompts/classify_comment.txt)

## Set up and run

Use Python 3 (standard library) with SQLite 3.37+. Place the supplied `data/delivery_1/` and `data/delivery_2/` under the repository root. Set `GEMINI_API_KEY` in your shell. Fetching openFDA reactions and classifying comments require internet access. For a small trial, run the [live check](#verify-classification-on-small-deliveries).

Run from the repository root. The first command creates `campaign.sqlite3`.

```sh
python3 main.py data/delivery_1
python3 main.py data/delivery_2
python3 main.py data/delivery_2
```

Interrupted runs resume from saved decisions. Each successful run writes `output/classified_comments.csv` beside the database, with one row per comment ordered by ID. Review flags are `true` or `false`.

Run `python3 dashboard.py` and open [the local dashboard](http://127.0.0.1:8000/). It shows sentiment per campaign, product flag counts alongside openFDA reactions, and a **Needs human review** list with each flagged comment, its reason and available post, campaign and product details.

## Database

```mermaid
erDiagram
    PRODUCTS }o..o{ INGREDIENT_REACTIONS : "matches by active ingredient"
    PRODUCTS |o--o{ CAMPAIGNS : "is promoted by"
    CAMPAIGNS |o--o{ POSTS : contains
    POSTS |o--o{ COMMENTS : receives
```

Solid lines are foreign keys. The dotted line matches products to reactions by ingredient. Comments hold the topic, sentiment, review flag and reason. [Schema](schema.sql)

## Cleaning decisions

- **Duplicates and edits.** Keep one row per ID. The latest `edited_at` wins regardless of row order. Ambiguous conflicts stop the import. Text edits trigger reclassification, while likes-only edits preserve labels. Delivery 2 added 434 comments, edited 30 and repeated 39 unchanged (3,464 total).
- **Text.** Trim outer whitespace, decode HTML entities and repair reversible encoding errors to preserve wording and emoji. The 20 blank comments keep their IDs in SQLite and the CSV, with all four classification fields empty.
- **Names.** Normalize platform aliases (`IG` → `Instagram`) for grouping. Strip ingredient strengths but keep salt names to match the correct substance.
- **Numbers and dates.** Parse German thousands separators and store budgets in integer cents for exact amounts. Missing impressions stay unknown. Use ISO dates and UTC for timestamps with known offsets. Keep local times when the timezone is unknown.

**Missing posts.** We retain all 29 affected comments so possible side effects remain reviewable. The supplied ID goes in `unresolved_post_id`, leaving `post_id` empty. When the post arrives, the loader restores the link and preserves any classification. The same rule handles the campaign with a missing product.

## Reported reactions by active ingredient

On 30 November 2026, the top 10 reaction terms and their counts matched openFDA for all three ingredients. These counts measure reports mentioning both substance and reaction. They cannot establish causation. Refresh with `--refresh-openfda`. [Hydrocortisone query](https://api.fda.gov/drug/event.json?search=patient.drug.openfda.substance_name.exact%3A%22HYDROCORTISONE%22&count=patient.reaction.reactionmeddrapt.exact&limit=10)

## Verify classification on small deliveries

```sh
python3 -m unittest discover -s tests -v
WEFRA_LIVE_TEST=1 python3 -m unittest discover -s tests -p test_classification.py -v
```

The first command runs offline. The live check uses your Gemini key and a temporary database. It made 3 calls initially, 2 for one new and one edited comment, and 0 on replay. The replay preserved every row and label.

## With more time

I would check the labelled sample for missed side effects before revising the prompt, and record the prompt and model version for each decision so reviewers can trace older flags. [AI development log](AI_LOG.md)
