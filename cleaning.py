"""Normalize values from the campaign CSV exports before writing them to SQLite."""

import re
from datetime import date, datetime, timezone
from html import unescape

from database import SQLITE_MAX_INTEGER


PLATFORMS = {
    "fb": "Facebook", "facebook": "Facebook",
    "ig": "Instagram", "insta": "Instagram", "instagram": "Instagram",
    "tiktok": "TikTok", "yt": "YouTube", "youtube": "YouTube",
}


def clean_date(value):
    if value is None:
        return None
    if "." in value:
        return datetime.strptime(value, "%d.%m.%Y").date().isoformat()
    return date.fromisoformat(value).isoformat()


def clean_timestamp(value):
    if value is None:
        return None
    if re.fullmatch(r"[0-9]{10}", value):
        parsed = datetime.fromtimestamp(int(value), timezone.utc)
    elif "/" in value:
        parsed = datetime.strptime(value, "%m/%d/%Y %I:%M %p")
    elif re.match(r"\d{2}\.\d{2}\.", value):
        parsed = datetime.strptime(value, "%d.%m.%Y %H:%M")
    else:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is not None:
        return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return parsed.isoformat()


def checked_integer(number):
    if number > SQLITE_MAX_INTEGER:
        raise ValueError("number exceeds SQLite's integer range")
    return number


def whole_number(value):
    if value is None:
        return None
    if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+)", value):
        raise ValueError("expected a nonnegative whole number")
    return checked_integer(int(value.replace(".", "")))


def euro_cents(value):
    if value is None:
        return None
    # German exports use dots for thousands and commas for decimal cents.
    euros, separator, cents = value.partition(",")
    if separator and not re.fullmatch(r"[0-9]{1,2}", cents):
        raise ValueError("expected a euro amount with at most two decimal places")
    return checked_integer(whole_number(euros) * 100 + int(cents.ljust(2, "0")))


def clean_ingredient(value):
    if value is None:
        return None
    return re.sub(r"\s+\d+(?:[.,]\d+)?\s*(?:mg|%)$", "", value, flags=re.I).casefold()


def clean_comment(value):
    text = value or ""
    # UTF-8 read as Latin-1 can leave control characters or pairs such as "Ã¼".
    if re.search(r"[\u0080-\u009f]|[ÃÂ][\u0080-\u00bf]", text):
        try:
            text = text.encode("latin-1").decode("utf-8")
        except UnicodeError:
            pass  # Keep the source wording if a lossless reversal is impossible.
    return unescape(text).strip()


def clean_row(table, row):
    """Trim outer whitespace and normalize only the fields specific to each export."""
    row = {key: value.strip() or None for key, value in row.items()}
    if table == "products":
        row["launch_date"] = clean_date(row["launch_date"])
        row["active_ingredient"] = clean_ingredient(row["active_ingredient"])
    elif table == "campaigns":
        row["start_date"] = clean_date(row["start_date"])
        row["end_date"] = clean_date(row["end_date"])
        row["budget_eur_cents"] = euro_cents(row.pop("budget_eur"))
    elif table == "posts":
        platform = row["platform"]
        if platform:
            row["platform"] = PLATFORMS.get(platform.casefold(), platform)
        row["impressions"] = whole_number(row["impressions"])
        row["likes"] = whole_number(row["likes"])
        row["published_at"] = clean_timestamp(row["published_at"])
    elif table == "comments":
        row["comment_text"] = clean_comment(row["comment_text"])
        row["created_at"] = clean_timestamp(row["created_at"])
        row["edited_at"] = clean_timestamp(row["edited_at"])
        row["likes"] = whole_number(row["likes"])
    return row
