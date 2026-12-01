"""Create the case database with Python and SQLite 3.37 or later."""

import argparse
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


SQLITE_MAX_INTEGER = 2**63 - 1


@contextmanager
def open_database(path):
    """Enable foreign keys, commit or roll back pending work, and close the connection."""
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        with connection:
            yield connection


def initialize_database(path):
    """Create missing tables and indexes while preserving existing records."""
    schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    with open_database(path) as connection:
        previous_layout = connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'classifications'"
        ).fetchone()
        if previous_layout:
            raise ValueError("This file uses the earlier case schema. Choose a new database filename.")
        connection.executescript(schema)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="Path to the SQLite database file")
    args = parser.parse_args()
    initialize_database(args.database)
    print(f"Database schema ready in {args.database}")
