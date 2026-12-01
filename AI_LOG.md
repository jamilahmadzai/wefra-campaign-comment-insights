# AI log

I used **Codex** to inspect the CSVs, help write the pipeline and dashboard, draft the documentation and run the checks below.

I first tested the prompt with **Gemini 3.1 Flash-Lite**. Its daily quota stopped delivery 1 after 483 saved classifications. I chose **ChatGPT** (`gpt-6.2-sol`) as the only classifier for the submission and had it classify both deliveries from scratch, including those first 483 comments. [Full run and model comparison](output/run_log.md)

## 1. I simplified the schema from seven tables to five

Codex proposed separate `ingredients` and `classifications` tables. When I followed one product and one comment through the diagram, I saw that the product already named its ingredient and the brief asked for one current decision per comment. I removed those two tables. Products share openFDA reactions by ingredient name, and each comment stores its own classification.

**How we checked it.** Two sample products with the same ingredient both matched one stored reaction row. On a classified comment, changing the likes preserved all four classification fields. Editing the text cleared them so the new wording could be classified. [Schema change](https://github.com/jamilahmadzai/wefra-campaign-comment-insights/commit/66aca88594cd65b4e00081b390f17b8d5021ae03)

## 2. An unchanged comment had to keep its flag when its post arrived

I wanted to keep comments with missing posts because a reviewer might still need to see a possible side effect. A two-delivery test exposed a bug in Codex’s loader. We loaded comment `C42` before its post, `P42`, and gave it a test flag. When the second delivery supplied both `P42` and the identical comment, the loader rejected the comment as conflicting. We corrected the import order so the loader restores post links before comparing comments.

**How we checked it.** The regression test sends `P42` both alone and with the repeated comment. Replaying either delivery leaves exactly one `C42`. Its flag and reason stay the same, and the reviewer can now see its post, campaign and product. [Missing-post test](tests/test_missing_posts.py)

## 3. Gemini added a detail the commenter never gave

For the prompt review, I wanted to see which examples were flagged and why. All eight German and English examples passed the label checks. Comparing the reasons with the original comments exposed a timing error. Gemini correctly flagged burning skin, but its reason said “immediately after applying the product.” The commenter wrote “seit dem Einreiben” (“since applying it”), leaving the exact onset open. We changed the prompt to require a short quotation in the original language and to preserve the commenter’s timing.

**How we checked it.** On the repeat Gemini run, the reason quoted “seit dem Einreiben brennt meine Haut” and dropped “immediately.” The same four examples were correctly flagged, and the four controls stayed unflagged. [Classification prompt](prompts/classify_comment.txt) · [Recorded Gemini check](https://github.com/jamilahmadzai/wefra-campaign-comment-insights/blob/1588c6dc15bca20f973de9f9b28ebba2f9bce26f/AI_LOG.md#a-correct-flag-came-with-an-unsupported-detail)

## 4. I asked for clearer product cards and smoother transitions

When I reviewed the dashboard, I asked Codex for clearer cards and smoother transitions when switching tabs or opening a reaction list. Each product card now shows its flagged-comment count beside its openFDA reactions. The underline moves to the selected tab, and the reaction list expands and collapses smoothly.

**How we checked it.** In the browser’s accessibility tree, all three expand controls had the same name, “7 more reactions.” We added the product name and ID to each label so a screen reader can identify the card. We checked that each list opened and closed from the keyboard and that enabling reduced motion switched off the animations. [Product dashboard screenshot](output/screenshots/product-side-effects.png) · [Dashboard styles](templates/dashboard.css)
