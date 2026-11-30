"""Clean and load a campaign delivery into SQLite."""

import argparse
import csv
import sqlite3
from pathlib import Path

from cleaning import clean_row
from database import initialize_database, open_database


# The first field is the primary key. Parents are loaded before their children.
FIELDS = {
    "products": ("product_id", "product_name", "category", "form", "active_ingredient", "launch_date"),
    "campaigns": ("campaign_id", "product_id", "campaign_name", "start_date", "end_date", "budget_eur", "target_age"),
    "posts": ("post_id", "campaign_id", "platform", "published_at", "impressions", "likes"),
    "comments": ("comment_id", "post_id", "author_handle", "created_at", "edited_at", "comment_text", "likes"),
}
PARENTS = {"campaigns": "products", "posts": "campaigns", "comments": "posts"}


def insert_or_verify(db, table, key, row):
    """Insert a new ID or verify that a previously imported source row is unchanged."""
    columns = ", ".join(row)
    values = tuple(row.values())
    placeholders = ", ".join("?" for _ in values)
    result = db.execute(
        f"INSERT INTO {table} ({columns}) VALUES ({placeholders}) ON CONFLICT ({key}) DO NOTHING",
        values,
    )
    if result.rowcount:
        return True
    saved = db.execute(f"SELECT {columns} FROM {table} WHERE {key} = ?", (row[key],)).fetchone()
    if saved != values:
        raise ValueError(f"stored {key} differs from the initial delivery")
    return False


def load_table(db, folder, table):
    fields = FIELDS[table]
    key = fields[0]
    path = folder / f"{table}.csv"
    parent = PARENTS.get(table)
    if parent:
        parent_key = FIELDS[parent][0]
        parent_ids = {row[0] for row in db.execute(f"SELECT {parent_key} FROM {parent}")}

    seen = {}
    inserted = unchanged = total = 0
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source, strict=True)
        if sorted(reader.fieldnames or []) != sorted(fields):
            raise ValueError(f"{path.name}: expected the fields {', '.join(fields)}")
        for raw in reader:
            total += 1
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
                record_id = row[key]
                if record_id in seen:
                    if row != seen[record_id]:
                        raise ValueError(f"conflicting versions of the same {key} in initial delivery")
                    continue
                seen[record_id] = row
                if insert_or_verify(db, table, key, row):
                    inserted += 1
                else:
                    unchanged += 1
            except (ValueError, sqlite3.IntegrityError) as exc:
                raise ValueError(f"{path.name}, line {reader.line_num}: {exc}") from exc
    return total, inserted, total - len(seen), unchanged


def load_delivery(folder, database):
    initialize_database(database)
    with open_database(database) as db:
        db.execute("BEGIN IMMEDIATE")
        return {table: load_table(db, folder, table) for table in FIELDS}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("delivery", type=Path, help="Folder containing the CSV exports")
    parser.add_argument("--database", type=Path, default=Path("campaign.sqlite3"))
    args = parser.parse_args()
    try:
        report = load_delivery(args.delivery, args.database)
    except (OSError, ValueError, csv.Error, sqlite3.Error) as exc:
        parser.exit(1, f"Import failed: {exc}\n")
    print("table       CSV rows   inserted   repeats in CSV   already stored")
    for table, (total, inserted, repeats, unchanged) in report.items():
        print(f"{table:<10} {total:>9} {inserted:>10} {repeats:>16} {unchanged:>16}")
