"""Fetch the ten most-reported reaction terms for each product ingredient."""

import json
from datetime import datetime, timezone
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

from database import SQLITE_MAX_INTEGER, open_database


ENDPOINT = "https://api.fda.gov/drug/event.json"
TOP_REACTIONS = 10


def reaction_url(ingredient):
    substance = ingredient.upper()
    if substance.endswith(" HCL"):
        substance = substance[:-4] + " HYDROCHLORIDE"
    # Keep a substance name containing quotes or backslashes inside the search phrase.
    substance = substance.replace("\\", "\\\\").replace('"', '\\"')
    params = {
        "search": f'patient.drug.openfda.substance_name.exact:"{substance}"',
        "count": "patient.reaction.reactionmeddrapt.exact",
        "limit": TOP_REACTIONS,
    }
    return ENDPOINT + "?" + urlencode(params)


def fetch_reactions(ingredient):
    try:
        with urlopen(reaction_url(ingredient), timeout=20) as response:
            data = json.load(response)
    except HTTPError as exc:
        with exc:
            if exc.code == 404:
                body = json.load(exc)
                error = body.get("error") if isinstance(body, dict) else None
                if error == {"code": "NOT_FOUND", "message": "No matches found!"}:
                    return []
            raise

    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list) or len(results) > TOP_REACTIONS:
        raise ValueError("invalid results list")
    reactions = []
    seen = set()
    for row in results:
        if not isinstance(row, dict):
            raise ValueError("invalid reaction row")
        term, count = row.get("term"), row.get("count")
        if (not isinstance(term, str) or not term.strip()
                or type(count) is not int or not 0 <= count <= SQLITE_MAX_INTEGER):
            raise ValueError("invalid reaction term or report count")
        term = term.strip()
        if term.casefold() in seen:
            raise ValueError("duplicate reaction term")
        seen.add(term.casefold())
        reactions.append((term, count))
    return reactions


def enrich_reactions(database, refresh=False):
    """Fetch missing ingredients, or replace all current product rankings on refresh."""
    messages = []
    fetched = {}
    with open_database(database) as db:
        ingredients = db.execute("""
            SELECT DISTINCT p.active_ingredient, EXISTS (
                SELECT 1 FROM ingredient_reactions r WHERE r.active_ingredient = p.active_ingredient
            )
            FROM products p WHERE p.active_ingredient IS NOT NULL
            ORDER BY p.active_ingredient
        """).fetchall()
        for ingredient, cached in ingredients:
            if cached and not refresh:
                messages.append(f"{ingredient}: reused stored reactions")
                continue
            try:
                fetched[ingredient] = fetch_reactions(ingredient)
            except (OSError, ValueError, HTTPException) as exc:
                raise ValueError(f"{ingredient}: openFDA request failed ({exc})") from exc

        # Fetch first so a failed request cannot leave half-refreshed rankings.
        if fetched:
            db.execute("BEGIN IMMEDIATE")
            today = datetime.now(timezone.utc).date().isoformat()
            for ingredient, reactions in fetched.items():
                db.execute("DELETE FROM ingredient_reactions WHERE active_ingredient = ?", (ingredient,))
                db.executemany(
                    "INSERT INTO ingredient_reactions (active_ingredient, reaction, report_count) VALUES (?, ?, ?)",
                    ((ingredient, term, count) for term, count in reactions),
                )
                messages.append(f"{ingredient}: fetched {len(reactions)} reaction terms on {today} UTC")
    return messages
