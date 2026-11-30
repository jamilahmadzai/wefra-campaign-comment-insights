"""Write the current SQLite classifications to WEFRA's five-column CSV."""

import csv
from pathlib import Path
from tempfile import NamedTemporaryFile

from database import open_database


def export_classifications(database, destination):
    """Replace the CSV only after every nonblank comment has a saved decision."""
    with open_database(database) as db:
        # Keep the completeness check, exported rows and file replacement on the same snapshot.
        db.execute("BEGIN IMMEDIATE")
        total, pending = db.execute("""
            SELECT COUNT(*), COUNT(CASE WHEN comment_text <> '' AND topic IS NULL THEN 1 END)
            FROM comments
        """).fetchone()
        if pending:
            raise ValueError(f"{pending} nonblank comment(s) still await classification")

        rows = db.execute("""
            SELECT comment_id, topic, sentiment,
                   CASE side_effect_flag WHEN 1 THEN 'true' WHEN 0 THEN 'false' END AS side_effect_flag,
                   reason
            FROM comments ORDER BY comment_id
        """)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(mode="w", dir=destination.parent, encoding="utf-8",
                                    newline="", delete=False) as file:
                temporary = Path(file.name)
                writer = csv.writer(file)
                writer.writerow([column[0] for column in rows.description])
                writer.writerows(rows)
            temporary.replace(destination)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    return total
