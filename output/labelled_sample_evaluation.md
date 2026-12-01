# Bonus A — agreement with WEFRA’s labels

ChatGPT flagged all **3 of 3** comments WEFRA marked for human review and left the other **17 of 17** unflagged. That gives **zero missed side effects and zero extra flags** on this sample. The three flagged examples described burning skin (`CM000244`), constipation (`CM002823`) and feeling sick after use (`CM001873`). Only three reference positives were available to test for misses.

I matched the 20 distinct IDs in WEFRA’s `labelled_sample.csv` to the final saved ChatGPT classifications. WEFRA supplied labels for topic, sentiment and side-effect flag. The comparison used zero new model calls. [Saved classifications](classified_comments.csv) · [Run log](run_log.md)

| Agreement with WEFRA | All 20 IDs | 19 with identical cleaned text |
|---|---:|---:|
| Topic | 20/20 (100%) | 19/19 |
| Sentiment | 18/20 (90%) | 17/19 |
| Side-effect flag | 20/20 (100%) | 19/19 |
| All three fields on the same comment | 18/20 (90%) | 17/19 |

I compared the sample text with `comments.comment_text` in the final SQLite database for each ID. Only `CM001235` differed. The sample uses “und”, while the classified text uses “&” and adds “<3” at the end. Both describe a greasy product that barely helps, and all three labels agreed. The right-hand column excludes that row.

## The two disagreements

| Comment | WEFRA sentiment | ChatGPT sentiment | What differed |
|---|---|---|---|
| `CM001873` | Negative | Positive | The commenter praised the taste and speed, then wrote “Felt a bit sick afterwards but probably the pizza”. The praise and the symptom support different readings of overall sentiment. ChatGPT’s saved reason quoted the symptom, and both sides marked the topic as `side_effect` and the flag as true. |
| `CM002180` | Neutral | Positive | The comment advertised “300% profit”. Both sides marked it as `spam` and left it unflagged. The upbeat sales pitch is one possible explanation for the positive label. The identical text under `CM000217` received neutral from both, showing that ChatGPT assigned different sentiments to the same wording. |

## Reproduce the comparison

From the repository root, place WEFRA’s supplied sample at `intake/labelled_sample.csv`. These SQLite CLI commands reproduce the counts for all 20 IDs and list the disagreements.

```sh
sqlite3 -bail -header -column :memory: <<'SQL'
.import --csv intake/labelled_sample.csv wefra
.import --csv output/classified_comments.csv saved
SELECT COUNT(*) AS paired, SUM(w.topic = s.topic) AS topic_matches,
       SUM(w.sentiment = s.sentiment) AS sentiment_matches,
       SUM(w.side_effect_flag = s.side_effect_flag) AS flag_matches,
       SUM((w.topic, w.sentiment, w.side_effect_flag) =
           (s.topic, s.sentiment, s.side_effect_flag)) AS full_matches,
       SUM(w.side_effect_flag = 'true' AND s.side_effect_flag = 'false') AS missed,
       SUM(w.side_effect_flag = 'false' AND s.side_effect_flag = 'true') AS extra
FROM wefra w JOIN saved s USING (comment_id);
SELECT w.comment_id, w.sentiment AS wefra_sentiment, s.sentiment AS chatgpt_sentiment
FROM wefra w JOIN saved s USING (comment_id)
WHERE (w.topic, w.sentiment, w.side_effect_flag) <> (s.topic, s.sentiment, s.side_effect_flag)
ORDER BY w.comment_id;
SQL
```
