"""Classify pending comment texts and save validated decisions in SQLite."""

import json
import sqlite3
import time
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path

import chatgpt_plan
from database import open_database


PROMPT = Path(__file__).with_name("prompts") / "classify_comment.txt"
TOPICS = ("effect", "side_effect", "price_availability", "usage_question", "other", "spam")
SENTIMENTS = ("positive", "neutral", "negative")
MAX_REASON_LENGTH = 300


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("classification contains a repeated field")
    return fields


def parse_classification(text):
    answer = json.loads(text, object_pairs_hook=unique_fields)
    if not isinstance(answer, dict) or set(answer) != {"topic", "sentiment", "side_effect_flag", "reason"}:
        raise ValueError("expected exactly topic, sentiment, side_effect_flag and reason")
    if answer["topic"] not in TOPICS or answer["sentiment"] not in SENTIMENTS:
        raise ValueError("unrecognized topic or sentiment")
    flag = answer["side_effect_flag"]
    if type(flag) is not bool or flag != (answer["topic"] == "side_effect"):
        raise ValueError("expected a boolean flag consistent with the topic")
    reason = answer["reason"]
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= MAX_REASON_LENGTH:
        raise ValueError(f"expected a reason of 1 to {MAX_REASON_LENGTH} characters")
    answer["reason"] = reason.strip()
    return answer


@dataclass
class ClassificationRun:
    already_classified: int
    blank: int
    saved: int = 0
    llm_calls: int = 0

    def count_request(self):
        self.llm_calls += 1

    def __str__(self):
        return (f"saved={self.saved} already_classified={self.already_classified} "
                f"blank={self.blank} llm_calls={self.llm_calls}")


def classify_pending(database):
    with open_database(database) as db:
        existing, blank = db.execute("""
            SELECT COUNT(topic), COUNT(CASE WHEN comment_text = '' THEN 1 END) FROM comments
        """).fetchone()
        run = ClassificationRun(existing, blank)
        pending = db.execute("""
            SELECT comment_id FROM comments WHERE topic IS NULL AND comment_text <> '' ORDER BY comment_id
        """).fetchall()
        if not pending:
            return run
        session = chatgpt_plan.sign_in()
        prompt = PROMPT.read_text(encoding="utf-8")
        for (comment_id,) in pending:
            try:
                classify_one(db, comment_id, session, prompt, run)
            except (OSError, ValueError, HTTPException, sqlite3.Error) as exc:
                raise ValueError(f"Stopped at {comment_id}: {exc}. {run}") from exc
    return run


def classify_one(db, comment_id, session, prompt, run):
    for attempt in range(1, 4):
        try:
            with db:
                # Reserve this one decision so another writer cannot edit or classify it mid-request.
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("""
                    SELECT comment_text FROM comments
                    WHERE comment_id = ? AND topic IS NULL AND comment_text <> ''
                """, (comment_id,)).fetchone()
                if row is None:
                    return
                answer = session.classify(prompt, row[0], on_request=run.count_request)
                db.execute("""
                    UPDATE comments SET topic = :topic, sentiment = :sentiment,
                        side_effect_flag = :side_effect_flag, reason = :reason WHERE comment_id = :comment_id
                """, {**answer, "comment_id": comment_id})
            run.saved += 1
            return
        except TimeoutError:
            if attempt == 3:
                raise
            delay = 2 ** attempt
        # The transaction has rolled back before waiting or retrying.
        time.sleep(delay)
