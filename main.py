"""Load a delivery, fetch reactions, classify pending comments and export the results."""

import argparse
import csv
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from cleaning import clean_row
from classification import classify_pending
from database import initialize_database, open_database
from export import export_classifications
from openfda import enrich_reactions


# The first field is the primary key. Parents are loaded before their children.
FIELDS = {
    "products": ("product_id", "product_name", "category", "form", "active_ingredient", "launch_date"),
    "campaigns": ("campaign_id", "product_id", "campaign_name", "start_date", "end_date", "budget_eur", "target_age"),
    "posts": ("post_id", "campaign_id", "platform", "published_at", "impressions", "likes"),
    "comments": ("comment_id", "post_id", "author_handle", "created_at", "edited_at", "comment_text", "likes"),
}
PARENTS = {"campaigns": "products", "posts": "campaigns", "comments": "posts"}
COUNTER_FIELDS = {"posts": {"impressions", "likes"}, "comments": {"likes"}}


def latest_version(table, versions):
    """Prefer the newest explicit comment edit. Reject conflicts that have no ordering."""
    if len(versions) == 1:
        return versions[0]
    key = FIELDS[table][0]
    if table == "comments":
        dated = [row for row in versions if row["edited_at"] is not None]
        if dated:
            try:
                latest = max(dated, key=lambda row: datetime.fromisoformat(row["edited_at"].replace("Z", "+00:00")))
            except TypeError as exc:
                raise ValueError(f"{dated[0][key]}: cannot order edits with and without a timezone") from exc
            versions = [row for row in dated if row["edited_at"] == latest["edited_at"]]
    first = versions[0]
    if any(row != first for row in versions[1:]):
        raise ValueError(f"{table}: conflicting rows for {key} {first[key]!r} without a distinct latest version")
    return first


def save_row(db, table, row):
    key = FIELDS[table][0]
    columns = ", ".join(row)
    result = db.execute(f"SELECT {columns} FROM {table} WHERE {key} = ?", (row[key],)).fetchone()
    if result is None:
        placeholders = ", ".join("?" for _ in row)
        db.execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", tuple(row.values()))
        return "inserted"

    saved = dict(zip(row, result))
    changes = {name: value for name, value in row.items() if saved[name] != value}
    if not changes:
        return "unchanged"
    # Engagement can change between deliveries without a new text-edit timestamp.
    counters_only = changes.keys() <= COUNTER_FIELDS.get(table, set())
    if not counters_only and latest_version(table, [saved, row]) is saved:
        return "older"
    # Write only changed source fields. SQLite clears the AI labels only for a text change.
    assignments = ", ".join(f"{name} = ?" for name in changes)
    db.execute(f"UPDATE {table} SET {assignments} WHERE {key} = ?", (*changes.values(), row[key]))
    return "updated"


def load_table(db, folder, table):
    fields = FIELDS[table]
    key = fields[0]
    path = folder / f"{table}.csv"
    parent = PARENTS.get(table)
    if parent:
        parent_key = FIELDS[parent][0]
        parent_ids = {row[0] for row in db.execute(f"SELECT {parent_key} FROM {parent}")}

    versions = defaultdict(list)
    counts = Counter()
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source, strict=True)
        if sorted(reader.fieldnames or []) != sorted(fields):
            raise ValueError(f"{path.name}: expected the fields {', '.join(fields)}")
        for raw in reader:
            counts["csv_rows"] += 1
            try:
                if None in raw or None in raw.values():
                    raise ValueError("row has a different number of fields than the header")
                row = clean_row(table, raw)
                if not row[key]:
                    raise ValueError(f"missing {key}")
                if parent:
                    ref = row[parent_key]
                    row[f"unresolved_{parent_key}"] = None
                    if ref is not None and ref not in parent_ids:
                        row[parent_key] = None
                        row[f"unresolved_{parent_key}"] = ref
                versions[row[key]].append(row)
            except ValueError as exc:
                raise ValueError(f"{path.name}, line {reader.line_num}: {exc}") from exc
    for candidates in versions.values():
        counts[save_row(db, table, latest_version(table, candidates))] += 1
    counts["extra_rows"] = counts["csv_rows"] - len(versions)
    return counts


def load_delivery(folder, database):
    supplied = {table for table in FIELDS if (folder / f"{table}.csv").is_file()}
    if not supplied:
        raise ValueError(f"{folder}: no recognized delivery CSVs found")
    initialize_database(database)
    with open_database(database) as db:
        db.execute("BEGIN IMMEDIATE")
        # Older imports kept delivery 2's YT abbreviation, even if the post is never resent.
        db.execute("UPDATE posts SET platform = 'YouTube' WHERE platform = 'YT' COLLATE NOCASE")
        report = {}
        for table in FIELDS:
            parent = PARENTS.get(table)
            if parent in supplied:
                # Restore earlier links even when this delivery omits the child CSV.
                key = FIELDS[parent][0]
                db.execute(f"""
                    UPDATE {table}
                    SET {key} = unresolved_{key}, unresolved_{key} = NULL
                    WHERE unresolved_{key} IN (SELECT {key} FROM {parent})
                """)
            if table in supplied:
                report[table] = load_table(db, folder, table)
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("delivery", type=Path, help="Folder containing the CSV exports")
    parser.add_argument("--database", type=Path, default=Path("campaign.sqlite3"))
    parser.add_argument("--refresh-openfda", action="store_true", help="Fetch fresh reaction counts for all ingredients")
    args = parser.parse_args()
    try:
        report = load_delivery(args.delivery, args.database)
    except (OSError, ValueError, csv.Error, sqlite3.Error) as exc:
        parser.exit(1, f"Import failed: {exc}\n")
    print("table       CSV rows  extra rows  inserted  updated  unchanged  older")
    for table, counts in report.items():
        print(f"{table:<10} {counts['csv_rows']:>8} {counts['extra_rows']:>11} {counts['inserted']:>9}"
              f" {counts['updated']:>8} {counts['unchanged']:>10} {counts['older']:>6}")
    reactions_failed = False
    try:
        for message in enrich_reactions(args.database, refresh=args.refresh_openfda):
            print(message)
    except ValueError as exc:
        reactions_failed = True
        print(f"Reaction enrichment failed: {exc}. Continuing with comment classification.", file=sys.stderr)
    except (OSError, sqlite3.Error) as exc:
        parser.exit(1, f"CSV import complete. Reaction enrichment failed: {exc}\n")
    try:
        print(f"Classification: {classify_pending(args.database)}")
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"Classification failed: {exc}\n")
    destination = args.database.parent / "output" / "classified_comments.csv"
    try:
        exported = export_classifications(args.database, destination)
    except (OSError, ValueError, csv.Error, sqlite3.Error) as exc:
        parser.exit(1, f"CSV export failed: {exc}\n")
    print(f"Exported {exported} comments to {destination}")
    if reactions_failed:
        parser.exit(1, "Classifications exported. Rerun the same command to retry openFDA.\n")
