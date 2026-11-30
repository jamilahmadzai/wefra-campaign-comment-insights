"""Run the prompt against synthetic comments using Gemini. Invoke this live check explicitly."""

import json
import os
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


MODEL = "gemini-3.1-flash-lite"
PROMPT = Path(__file__).resolve().parents[1] / "prompts" / "classify_comment.txt"
# Expectations stay in the test. Only the comment and the classification prompt go to Gemini.
CASES = [
    ("DE uncertain", "Seit der zweiten Tablette zittern meine Hände. Vielleicht liegt es am Kaffee, aber das macht mir Sorgen.",
     "side_effect", "negative", True),
    ("EN mixed", "It helped me sleep, but I woke up so groggy I missed work. I won't take it again.",
     "side_effect", "negative", True),
    ("DE partial denial", "Kein Ausschlag, aber seit dem Einreiben brennt meine Haut. Das ist unangenehm.",
     "side_effect", "negative", True),
    ("EN possible reaction", "Can this make someone feel faint?",
     "side_effect", "neutral", True),
    ("DE relief and denial", "Endlich ist der Juckreiz weg! Nebenwirkungen hatte ich keine.",
     "effect", "positive", False),
    ("EN denial only", "I didn't experience any side effects.",
     "other", "neutral", False),
    ("DE stock", "Ist die kleine Packung wieder in der Apotheke erhältlich?",
     "price_availability", "neutral", False),
    ("EN timing", "Should I take it before breakfast or afterwards?",
     "usage_question", "neutral", False),
]


def ask_gemini(key, prompt, comment):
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
    candidates = body.get("candidates", [])
    if not candidates or candidates[0].get("finishReason") != "STOP":
        raise ValueError("model did not return a complete answer")
    parts = candidates[0]["content"]["parts"]
    answer = json.loads("".join(part["text"] for part in parts if not part.get("thought")))
    if not isinstance(answer, dict) or set(answer) != {"topic", "sentiment", "side_effect_flag", "reason"}:
        raise ValueError("expected an object with the four classification fields")
    if type(answer["side_effect_flag"]) is not bool or not isinstance(answer["reason"], str) or not answer["reason"].strip():
        raise ValueError("expected a boolean flag and a nonempty reason")
    return answer


def main():
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        sys.exit("Set GEMINI_API_KEY in your environment to run this live check.")
    prompt = PROMPT.read_text(encoding="utf-8")
    passed = 0
    print(f"Testing {len(CASES)} comments with {MODEL}", flush=True)
    for name, comment, topic, sentiment, flag in CASES:
        try:
            answer = ask_gemini(key, prompt, comment)
        except HTTPError as exc:
            sys.exit(f"{name}: Gemini returned HTTP {exc.code}.")
        except (URLError, TimeoutError, ValueError, KeyError) as exc:
            sys.exit(f"{name}: {exc}")
        actual = (answer["topic"], answer["sentiment"], answer["side_effect_flag"])
        expected = (topic, sentiment, flag)
        if actual == expected:
            passed += 1
            print(f"PASS {name}: {actual} | {answer['reason']}", flush=True)
        else:
            print(f"FAIL {name}: expected {expected}, received {actual} | {answer['reason']}", flush=True)
    print(f"{passed}/{len(CASES)} matched the expected topic, sentiment and flag.")
    return int(passed != len(CASES))


if __name__ == "__main__":
    sys.exit(main())
