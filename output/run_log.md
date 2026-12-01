# Delivery replay proof

Started 1 December 2026 with an empty SQLite database and ChatGPT plan sign-in (model `gpt-6.2-sol`). The pipeline sent each pending nonblank comment to the model individually. Blank comments retained their IDs and empty classification fields. [Prompt used for this run](https://github.com/jamilahmadzai/wefra-campaign-comment-insights/blob/1588c6dc15bca20f973de9f9b28ebba2f9bce26f/prompts/classify_comment.txt)

| Delivery | Comment input rows | Inserted / edited / unchanged IDs | CSV rows | Classifications saved | LLM calls | Blank | Flags in database |
|---|---:|---|---:|---:|---:|---:|---:|
| 1 | 3,105 | 3,030 / 0 / 0 | 3,030 | 3,012 | 3,023 | 18 | 128 |
| 2 | 514 | 434 / 30 / 39 | 3,464 | 462 | 463 | 20 | 155 |
| 2 replay | 514 | 0 / 0 / 503 | 3,464 | 0 | 0 | 20 | 155 |

The counts of inserted, edited and unchanged IDs describe each delivery’s initial import. Model calls include 12 unsuccessful attempts. After a request failed or a response failed validation, the pipeline resumed at the first unsaved comment. For one interrupted stream, the call count was reconstructed from 258 saved decisions and one timed-out request. Delivery 2 introduced 432 new nonblank comments and 30 text edits. Every comment with unchanged text kept all four saved classification fields. The final database contains 3,444 classified comments and 20 blank comments. openFDA supplied ten reaction terms for each of the three active ingredients.

**Replay.** After making ChatGPT the only classifier, we repeated the offline replay on a copy of the delivery 2 database. The plain delivery command skipped sign-in and made zero LLM calls. All five tables matched run 2 in both directions and contained zero duplicate keys. The five-column CSV matched SQLite row for row and the saved export byte for byte, with SHA-256 `503671605dc19e371369d735d0e1a9c37066b97e9598729e5ef9f72b6298c314`. SQLite integrity and foreign-key checks passed.

**Flag consistency.** Across the full export, three repeated comment texts received both flag values. All ended in 😴. The flagged reasons interpreted the emoji as possible sleepiness, while the unflagged reasons focused on the reported benefit. The unflagged IDs for human review are `CM002250` (same text as flagged `CM001320`), `CM001565` (same as `CM000951`) and `CM002898` (same as `CM001295` and `CM001695`).

**Why we switched to ChatGPT.** We first used Gemini 3.1 Flash-Lite. It reported a quota of 500 requests per day for our project and stopped after 483 saved classifications. We switched to ChatGPT and independently classified those same 483 delivery 1 texts as part of the full run. Both models flagged 16, ChatGPT alone flagged 0, Gemini alone flagged 13, and neither flagged 454. Of the 13 differences, 12 describe burning or itching returning after brief relief and one asks about breastfeeding without naming a reaction. These differences are candidates for human review.

To reproduce the run with the current ChatGPT-only CLI, install the dependencies from `requirements.txt` and run these commands from the repository root. Start with a new database file and use that same file for each delivery. The runner resumed interrupted attempts against that same database and kept a snapshot after each completed delivery.

```sh
(
set -e
proof=$(mktemp -d)
db="$proof/campaign.sqlite3"
.venv/bin/python main.py data/delivery_1 --database "$db"
.venv/bin/python main.py data/delivery_2 --database "$db"
cp "$proof/output/classified_comments.csv" "$proof/before.csv"
.venv/bin/python main.py data/delivery_2 --database "$db" > "$proof/replay.log"
cat "$proof/replay.log"
grep -q '^Classification: saved=0 .* llm_calls=0$' "$proof/replay.log"
cmp "$proof/before.csv" "$proof/output/classified_comments.csv"
)
```
