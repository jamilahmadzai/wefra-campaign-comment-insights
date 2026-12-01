# Campaign Comment Insights

The Python pipeline cleans campaign data and stores it in SQLite. Its prompt asks ChatGPT to flag possible side effects for human review, even when the commenter is unsure. [Classification prompt](prompts/classify_comment.txt)

## Set up and run

Use Python 3.10+ with SQLite 3.37+, internet access and a ChatGPT account that can authorize plan usage. Copy `data/` from WEFRA’s ZIP into the repository root and run these commands there.

```sh
python3 -m venv .venv &&
. .venv/bin/activate &&
python -m pip install -r requirements.txt &&
python main.py data/delivery_1 &&
python main.py data/delivery_2 &&
python main.py data/delivery_2
```

The first delivery creates `campaign.sqlite3`. When prompted, choose **Continue with ChatGPT** and authorize plan usage. If the browser doesn’t open, follow the terminal link. Tokens stay in memory.

Each completed delivery writes `output/classified_comments.csv`. If openFDA is unavailable, the pipeline still classifies and exports the comments, then reports the failed lookup. Rerun the same command to retry unfinished work. Repeating delivery 2 skips sign-in, makes zero model calls and produces an identical CSV. [Run log](output/run_log.md) · [Final CSV](output/classified_comments.csv)

Run `python dashboard.py` and open the URL it prints. If port 8000 is busy, `python dashboard.py --port 0` selects an available port.

The review queue shows each flag with its reason and available post, campaign and product details. Screenshots from the final database cover all three views. [Campaign sentiment](output/screenshots/campaign-sentiment.png) · [Product side effects and openFDA reactions](output/screenshots/product-side-effects.png) · [Needs human review](output/screenshots/needs-human-review.png)

## Database

```mermaid
erDiagram
    PRODUCTS }o..o{ INGREDIENT_REACTIONS : "matches by active ingredient"
    PRODUCTS |o--o{ CAMPAIGNS : "is promoted by"
    CAMPAIGNS |o--o{ POSTS : contains
    POSTS |o--o{ COMMENTS : receives
```

Solid lines are foreign keys. The dotted line joins on `active_ingredient`. Each comment stores its topic, sentiment, flag and reason. [Schema](schema.sql)

## Cleaning decisions

- **Duplicates and edits.** Keep one row per ID and use the latest `edited_at` for conflicting comment text. Reclassify text edits. When only likes or impressions change, use the counts from the last delivery processed and keep the labels. Reject competing rows within a file if their order is ambiguous. Delivery 2 added 434 comments, edited 30 and repeated 39 unchanged.
- **Text.** Trim outer whitespace, decode HTML entities and repair reversible encoding errors to preserve wording and emoji. The 20 blank comments keep their IDs and empty classification fields because there is no text to assess.
- **Names.** Normalize platform aliases (`IG` → `Instagram`, `YT` → `YouTube`) for grouping. Strip ingredient strengths but keep salt names to match the correct substance.
- **Numbers and dates.** Parse German thousands separators and store budgets in integer cents for exact amounts. Missing impressions stay unknown. Use ISO dates and UTC for timestamps with known offsets. Keep local times when the timezone is unknown.

**Missing posts.** We retain all 29 affected comments so possible side effects remain reviewable. The supplied ID goes in `unresolved_post_id`, leaving `post_id` empty. When the post arrives, the loader restores the link and preserves any classification. The same rule handles the campaign with a missing product.

## Reported reactions by active ingredient

The pipeline stores up to ten of the most-reported reactions per ingredient. Counts measure how often reports mention both the substance and reaction. Establishing causation requires separate evidence. Add `--refresh-openfda` to a delivery command to update them. [Hydrocortisone query](https://api.fda.gov/drug/event.json?search=patient.drug.openfda.substance_name.exact%3A%22HYDROCORTISONE%22&count=patient.reaction.reactionmeddrapt.exact&limit=10)

## Verify classification

Run `python -m unittest discover -s tests -v` in the active environment for offline checks on imports, edits and replay. To test the prompt live on eight German and English examples, run `python tests/check_classification_prompt.py` with your ChatGPT plan.

On WEFRA’s 20 labelled comments, ChatGPT matched all side-effect flags and topics. Two sentiment labels differed. [Bonus A results and disagreements](output/labelled_sample_evaluation.md)

## With more time

I would test more comments that combine praise with a possible reaction, and record the prompt and model version for each decision so reviewers can trace older flags. [AI development log](AI_LOG.md)
