"""Classify pending comment texts with Gemini and save validated decisions in SQLite."""

import json
import os
import sqlite3
import time
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from database import open_database


MODEL = "gemini-3.1-flash-lite"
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


def ask_gemini(key, prompt, comment):
    """Make one request for one comment. Only the prompt and comment text are sent."""
    payload = {
        "systemInstruction": {"parts": [{"text": prompt}]},
        "contents": [{"role": "user", "parts": [{"text": comment}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0},
    }
    request = Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "x-goog-api-key": key},
    )
    with urlopen(request, timeout=45) as response:
        body = json.load(response)
    try:
        candidate = body["candidates"][0]
        if candidate["finishReason"] != "STOP":
            raise ValueError("Gemini did not return a complete answer")
        text = "".join(part["text"] for part in candidate["content"]["parts"] if not part.get("thought"))
    except (AttributeError, IndexError, KeyError, TypeError) as exc:
        raise ValueError("Gemini did not return a usable candidate") from exc
    return parse_classification(text)


@dataclass
class ClassificationRun:
    already_classified: int
    blank: int
    saved: int = 0
    llm_calls: int = 0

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
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise ValueError(f"Set GEMINI_API_KEY to classify pending comments. {run}")
        prompt = PROMPT.read_text(encoding="utf-8")
        for (comment_id,) in pending:
            try:
                classify_one(db, comment_id, key, prompt, run)
            except (OSError, ValueError, HTTPException, sqlite3.Error) as exc:
                raise ValueError(f"Stopped at {comment_id}: {exc}. {run}") from exc
    return run


def classify_one(db, comment_id, key, prompt, run):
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
                run.llm_calls += 1
                answer = ask_gemini(key, prompt, row[0])
                db.execute("""
                    UPDATE comments SET topic = :topic, sentiment = :sentiment,
                        side_effect_flag = :side_effect_flag, reason = :reason WHERE comment_id = :comment_id
                """, {**answer, "comment_id": comment_id})
            run.saved += 1
            return
        except HTTPError as exc:
            with exc:
                if exc.code not in (500, 502, 503, 504) or attempt == 3:
                    raise
            # The transaction has rolled back before waiting or retrying.
            time.sleep(2 ** attempt)
