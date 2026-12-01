# Campaign Comment Insights

The pipeline uses ChatGPT to classify campaign comments, saves the results in SQLite and flags possible side effects for human review. [Classification prompt](prompts/classify_comment.txt)

## Set up and run

Use Python 3.10+ with SQLite 3.37+ and a ChatGPT account that can authorize plan usage. Place the supplied `data/delivery_1/` and `data/delivery_2/` in the repository. Run these commands from the repository root.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py data/delivery_1
python main.py data/delivery_2
python main.py data/delivery_2
```

The first command that processes a delivery creates `campaign.sqlite3`. Fetching openFDA reactions and classifying comments require internet access. When a delivery has pending comments, choose **Continue with ChatGPT** in your browser and authorize plan usage. Tokens stay in memory for that run. Replaying a completed delivery skips sign-in.

If a request fails, rerun the same delivery command with the same database. It resumes at the first unsaved comment. Each completed run writes `output/classified_comments.csv` beside the database, with one row per comment ordered by ID. [Verified delivery run](output/run_log.md) · [Final CSV](output/classified_comments.csv)

Run `python dashboard.py` and open the local dashboard. It shows sentiment per campaign, product flag counts alongside openFDA reactions, and a **Needs human review** list with each flagged comment, its reason and available post, campaign and product details. [Open dashboard](http://127.0.0.1:8000/)

Screenshots from the final database show all three views. [Campaign sentiment](output/screenshots/campaign-sentiment.png) · [Product side effects and openFDA reactions](output/screenshots/product-side-effects.png) · [Needs human review](output/screenshots/needs-human-review.png)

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

## Verify classification

With the virtual environment active, run `python -m unittest discover -s tests -v` for the offline suite. It checks new comments, text edits, likes-only edits and a replay with zero model calls. To try the prompt on eight German and English examples using your ChatGPT plan, run `python tests/check_classification_prompt.py`.

## With more time

I would check the labelled sample for missed side effects before revising the prompt, and record the prompt and model version for each decision so reviewers can trace older flags. [AI development log](AI_LOG.md)
