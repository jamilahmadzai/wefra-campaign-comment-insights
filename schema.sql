BEGIN;

CREATE TABLE IF NOT EXISTS products (
    product_id TEXT PRIMARY KEY,
    product_name TEXT,
    category TEXT,
    form TEXT,
    active_ingredient TEXT COLLATE NOCASE,
    launch_date TEXT
) STRICT;

-- If the source supplies an unknown parent ID, retain it in unresolved_*_id.
-- Once that parent arrives, the loader can move the ID to its foreign key.
CREATE TABLE IF NOT EXISTS campaigns (
    campaign_id TEXT PRIMARY KEY,
    product_id TEXT REFERENCES products(product_id),
    unresolved_product_id TEXT,
    campaign_name TEXT,
    start_date TEXT,
    end_date TEXT,
    budget_eur_cents INTEGER CHECK (budget_eur_cents >= 0),
    target_age TEXT,
    CHECK (product_id IS NULL OR unresolved_product_id IS NULL)
) STRICT;

CREATE TABLE IF NOT EXISTS posts (
    post_id TEXT PRIMARY KEY,
    campaign_id TEXT REFERENCES campaigns(campaign_id),
    unresolved_campaign_id TEXT,
    platform TEXT,
    published_at TEXT,
    impressions INTEGER CHECK (impressions >= 0),
    likes INTEGER CHECK (likes >= 0),
    CHECK (campaign_id IS NULL OR unresolved_campaign_id IS NULL)
) STRICT;

CREATE TABLE IF NOT EXISTS comments (
    comment_id TEXT PRIMARY KEY,
    post_id TEXT REFERENCES posts(post_id),
    unresolved_post_id TEXT,
    author_handle TEXT,
    created_at TEXT,
    edited_at TEXT,
    comment_text TEXT NOT NULL,
    likes INTEGER CHECK (likes >= 0),
    topic TEXT CHECK (topic IN (
        'effect', 'side_effect', 'price_availability', 'usage_question', 'other', 'spam'
    )),
    sentiment TEXT CHECK (sentiment IN ('positive', 'neutral', 'negative')),
    side_effect_flag INTEGER CHECK (side_effect_flag IN (0, 1)),
    reason TEXT CHECK (length(trim(reason)) > 0),
    CHECK (post_id IS NULL OR unresolved_post_id IS NULL),
    CHECK (side_effect_flag = (topic = 'side_effect')),
    -- A comment can await classification or have one complete result.
    CHECK (
        (topic IS NULL AND sentiment IS NULL AND side_effect_flag IS NULL AND reason IS NULL)
        OR
        (topic IS NOT NULL AND sentiment IS NOT NULL AND side_effect_flag IS NOT NULL AND reason IS NOT NULL)
    )
) STRICT;

-- After a text edit, the old decision no longer describes the current comment.
CREATE TRIGGER IF NOT EXISTS clear_classification_after_text_edit
AFTER UPDATE OF comment_text ON comments
WHEN OLD.comment_text <> NEW.comment_text AND NEW.topic IS NOT NULL
BEGIN
    UPDATE comments
    SET topic = NULL, sentiment = NULL, side_effect_flag = NULL, reason = NULL
    WHERE comment_id = NEW.comment_id;
END;

CREATE TABLE IF NOT EXISTS ingredient_reactions (
    active_ingredient TEXT COLLATE NOCASE,
    reaction TEXT COLLATE NOCASE,
    report_count INTEGER NOT NULL CHECK (report_count >= 0),
    PRIMARY KEY (active_ingredient, reaction)
) STRICT;

CREATE INDEX IF NOT EXISTS campaigns_by_product ON campaigns(product_id);
CREATE INDEX IF NOT EXISTS posts_by_campaign ON posts(campaign_id);
CREATE INDEX IF NOT EXISTS comments_by_post ON comments(post_id);

COMMIT;
