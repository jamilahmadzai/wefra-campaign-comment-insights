# AI log

I used Codex to inspect the CSVs and draft the SQLite schema, the Python initializer, and the README. During review, I checked the proposed relationships against the brief and used temporary records to exercise them.

I started with Gemini 3.1 Flash-Lite. Its daily request quota stopped the first delivery after 483 saved classifications, so I switched to ChatGPT (`gpt-6.2-sol`). I ran both deliveries from an empty database, including those same 483 comments. [Full run and comparison](output/run_log.md)

Codex also built the campaign and product dashboard views. A keyboard test showed that “Skip to report” scrolled the page but left focus on the document body. The browser’s accessibility tree also gave all three reaction controls the name “7 more reactions.” We made the report focusable and included the product name and ID in each control’s accessible label. A repeat check confirmed both changes.

## Simplifying the first schema

Codex initially proposed seven tables. When I compared the diagram with WEFRA’s brief, I noticed that each product already had an active ingredient and each comment needed only one current classification. I removed the two separate tables (`ingredients` and `classifications`), kept the ingredient name on the product, and stored the AI labels and reason directly on the comment. That left five tables in total, one for each of the four CSV exports and one for openFDA reaction counts.

To check the change, we gave two sample products the same ingredient and verified that both matched the same reaction row. We also changed a classified comment’s text and confirmed that its old labels cleared. An edit to its like count kept the labels.

## An unchanged comment could look like a conflict

The first loader Codex wrote compared an incoming comment with its stored row. A two-step test exposed a false conflict. The first export contained a comment whose post was missing. The second supplied that post and repeated the exact same comment. The loader saw the newly available post ID and rejected the row because the saved comment still had an unresolved link.

We moved link resolution to just after the posts import. The [missing-post test](tests/test_missing_posts.py) now checks both versions of the second export, with and without the repeated comment. In both cases the flagged comment stays visible and picks up its post, campaign and product. Replaying the export keeps one comment with its original text and labels.

## The test for a post arriving alone still wrote a comments file

During the commit review, we ran the test helper with only a post and listed the files it created. Codex’s helper wrote four CSVs, including a header-only `comments.csv`. The test passed, but it had never exercised a delivery containing just `posts.csv`.

We changed the helper to write only the supplied tables. The test now checks whether `comments.csv` exists in each scenario. With only `posts.csv` present, the stored comment still picks up its post, campaign and product. Running the same delivery again preserves its flag and keeps one copy of the comment.

## A correct flag came with an unsupported detail

Codex drafted the classification prompt and eight German and English test comments. Gemini 3.1 Flash-Lite classified them from the prompt and comment alone. In the first run, all eight decisions matched the expected labels. Reading the reasons against the comments exposed a separate issue. Gemini said the skin burned “immediately after applying the product.” The German comment said “seit dem Einreiben” (since applying it), which leaves the precise onset open.

We revised the [prompt](prompts/classify_comment.txt) to ask for a short quotation from any flagged comment and to use only the timing and consequences the commenter described. On the repeat run, the explanation quoted “seit dem Einreiben brennt meine Haut” and omitted the invented timing. All four expected flags and all four controls still matched.

In a second check, a German commenter said they stared at the ceiling at night instead of sleeping. Gemini correctly flagged the comment but called the experience “insomnia.” Asking for everyday language still produced that term. We asked it to say whether the commenter reported, suspected or asked about a reaction and to quote what happened. An intermediate edit also led the model to label relief accompanied by a denial of side effects as `other`, so we clarified that relief belongs to `effect`. The final wording passed the original eight cases and matched the expected topic and flag on six new ones. The explanation for lying awake used the commenter’s own description and omitted the medical label.
