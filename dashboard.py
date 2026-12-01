"""Serve the campaign dashboard from the saved SQLite database."""

import argparse
import sqlite3
from collections import defaultdict
from contextlib import closing, contextmanager
from functools import partial
from html import escape
from pathlib import Path
from string import Template
from wsgiref.simple_server import make_server


TEMPLATES = Path(__file__).with_name("templates")
COLUMNS = ("positive", "neutral", "negative", "unclassified")


@contextmanager
def read_database(database):
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        yield db


def campaign_counts(database):
    with read_database(database) as db:
        rows = db.execute("""
            SELECT ca.campaign_id, ca.campaign_name,
                   COUNT(*) FILTER (WHERE c.sentiment = 'positive') AS positive,
                   COUNT(*) FILTER (WHERE c.sentiment = 'neutral') AS neutral,
                   COUNT(*) FILTER (WHERE c.sentiment = 'negative') AS negative,
                   COUNT(c.comment_id) - COUNT(c.sentiment) AS unclassified
            FROM campaigns AS ca
            LEFT JOIN posts AS p ON p.campaign_id = ca.campaign_id
            LEFT JOIN comments AS c ON c.post_id = p.post_id
            GROUP BY ca.campaign_id, ca.campaign_name
            ORDER BY ca.campaign_id
        """).fetchall()
        total = db.execute("SELECT COUNT(*) FROM comments").fetchone()[0]
    return rows, total


def render_campaigns(database):
    rows, total = campaign_counts(database)
    totals = {key: sum(row[key] for row in rows) for key in COLUMNS}
    linked = sum(totals.values())
    metrics = []
    for key, count in totals.items():
        share = 100 * count / linked if linked else 0
        metrics.append(f'<div class="metric {key}" style="--share:{share:.2f}%">'
                       f'<dt>{key.title()}</dt><dd>{count:,}</dd></div>')

    table_rows = []
    for row in rows:
        campaign_id = escape(row["campaign_id"])
        name = escape(row["campaign_name"] or "Unnamed campaign")
        cells = "".join(f'<td data-label="{key.title()}"><span class="{key if row[key] else "zero"}">'
                        f'{row[key]:,}</span></td>' for key in COLUMNS)
        table_rows.append(f'<tr><th scope="row"><small>{campaign_id}</small> {name}</th>{cells}</tr>')
    if not rows:
        table_rows.append('<tr><td class="empty" colspan="5">No campaigns loaded.</td></tr>')

    missing = total - linked
    coverage = ""
    if missing:
        noun = "comment has" if missing == 1 else "comments have"
        coverage = (f'<p class="coverage">{missing:,} {noun} no linked campaign '
                    'and cannot be counted above.</p>')
    return Template((TEMPLATES / "campaigns.html").read_text(encoding="utf-8")).substitute(
        linked=f"{linked:,}", campaigns=f"{len(rows):,}",
        metrics="".join(metrics), table_rows="".join(table_rows), coverage=coverage,
    )


def product_counts(database):
    with read_database(database) as db:
        products = db.execute("""
            SELECT pr.product_id, pr.product_name, pr.active_ingredient,
                   COUNT(c.comment_id) AS linked, COUNT(c.side_effect_flag) AS classified,
                   COUNT(*) FILTER (WHERE c.side_effect_flag = 1) AS flagged
            FROM products AS pr
            LEFT JOIN campaigns AS ca ON ca.product_id = pr.product_id
            LEFT JOIN posts AS p ON p.campaign_id = ca.campaign_id
            LEFT JOIN comments AS c ON c.post_id = p.post_id
            GROUP BY pr.product_id
            ORDER BY pr.product_id
        """).fetchall()
        # Count comments before looking up reactions: one ingredient can have many terms.
        reactions = defaultdict(list)
        for row in db.execute("""
            SELECT pr.product_id, r.reaction, r.report_count
            FROM products AS pr
            JOIN ingredient_reactions AS r ON r.active_ingredient = pr.active_ingredient
            ORDER BY pr.product_id, r.report_count DESC, r.reaction
        """):
            reactions[row["product_id"]].append((row["reaction"], row["report_count"]))
        total_flags = db.execute("SELECT COUNT(*) FROM comments WHERE side_effect_flag = 1").fetchone()[0]
    return products, reactions, total_flags - sum(row["flagged"] for row in products)


def render_products(database):
    products, reactions, unlinked = product_counts(database)
    # All products share one report-count scale, including the expanded rows.
    peak = max((count for terms in reactions.values() for _, count in terms), default=0)
    card = Template((TEMPLATES / "product.html").read_text(encoding="utf-8"))
    cards = []
    for product in products:
        product_id = product["product_id"]
        name = escape(product["product_name"] or "Unnamed product")
        items = [f'<li style="--share:{100 * count / (peak or 1):.2f}%">'
                 f'<span>{escape(term)}</span><strong>{count:,}</strong></li>'
                 for term, count in reactions[product_id]]
        if items:
            ranking = f'<ul class="reactions">{"".join(items[:3])}</ul>'
            if len(items) > 3:
                remaining = len(items) - 3
                label = f"{remaining} more reaction" if remaining == 1 else f"{remaining} more reactions"
                ranking += (f'<details><summary aria-label="{label} for {name} ({escape(product_id)})">{label}</summary>'
                            f'<ul class="reactions">{"".join(items[3:])}</ul></details>')
        else:
            ranking = '<p class="summary-note">No openFDA results stored.</p>'
        cards.append(card.substitute(
            product_id=escape(product_id), name=name,
            ingredient=escape(product["active_ingredient"] or "Unknown"),
            flag_style=" has-flags" if product["flagged"] else "",
            flagged=f"{product['flagged']:,}", classified=f"{product['classified']:,}",
            linked=f"{product['linked']:,}", ranking=ranking,
        ))
    coverage = ""
    if unlinked:
        noun = "flagged comment has" if unlinked == 1 else "flagged comments have"
        coverage = f'<p class="coverage">{unlinked:,} {noun} no linked product.</p>'
    return Template((TEMPLATES / "products.html").read_text(encoding="utf-8")).substitute(
        product_count=f"{len(products):,}", linked_flags=f"{sum(p['flagged'] for p in products):,}",
        cards="".join(cards) or '<p class="empty">No products loaded.</p>', coverage=coverage,
    )


def render_review(database):
    with read_database(database) as db:
        rows = db.execute("""
            SELECT c.comment_id, c.comment_text, c.reason, c.unresolved_post_id,
                   p.post_id, p.platform, p.unresolved_campaign_id,
                   ca.campaign_id, ca.campaign_name, ca.unresolved_product_id,
                   pr.product_id, pr.product_name
            FROM comments AS c
            LEFT JOIN posts AS p ON p.post_id = c.post_id
            LEFT JOIN campaigns AS ca ON ca.campaign_id = p.campaign_id
            LEFT JOIN products AS pr ON pr.product_id = ca.product_id
            WHERE c.side_effect_flag = 1
            ORDER BY c.comment_id
        """).fetchall()
        pending = db.execute("""
            SELECT COUNT(*) FROM comments WHERE side_effect_flag IS NULL AND comment_text <> ''
        """).fetchone()[0]

    entry = Template((TEMPLATES / "review_entry.html").read_text(encoding="utf-8"))
    entries = []
    for row in rows:
        entries.append(entry.substitute(
            comment_id=escape(row["comment_id"]), text=escape(row["comment_text"]), reason=escape(row["reason"]),
            post=review_context(row["post_id"], row["platform"], row["unresolved_post_id"], "Platform unavailable"),
            campaign=review_context(row["campaign_id"], row["campaign_name"], row["unresolved_campaign_id"]),
            product=review_context(row["product_id"], row["product_name"], row["unresolved_product_id"]),
        ))
    if not entries:
        message = "No comments are currently flagged."
        if pending:
            message += " Refresh after classification to see newly flagged comments."
        entries.append(f'<p class="empty">{message}</p>')
    return Template((TEMPLATES / "review.html").read_text(encoding="utf-8")).substitute(
        flagged=f"{len(rows):,}", pending=f"{pending:,}", entries="".join(entries),
    )


def review_context(record_id, label, unresolved_id, missing_label="Name unavailable"):
    if record_id is not None:
        return f'<small>{escape(record_id)}</small> {escape(label or missing_label)}'
    if unresolved_id is not None:
        return f'<small>{escape(unresolved_id)}</small> Record unavailable'
    return "Unavailable"


VIEWS = {
    "/": ("Campaign sentiment", render_campaigns),
    "/products": ("Product side effects", render_products),
    "/review": ("Needs human review", render_review),
}


def render_dashboard(database, path="/"):
    title, render_view = VIEWS[path]
    links = []
    for url, (label, _) in VIEWS.items():
        current = ' aria-current="page"' if path == url else ''
        links.append(f'<a href="{url}"{current}>{label}<span class="tab-indicator" aria-hidden="true"></span></a>')
    return Template((TEMPLATES / "dashboard.html").read_text(encoding="utf-8")).substitute(
        styles=(TEMPLATES / "dashboard.css").read_text(encoding="utf-8"),
        title=title, navigation="".join(links), content=render_view(database),
    )


def serve(database, environ, start_response):
    status = "200 OK"
    path = environ["PATH_INFO"]
    if path not in VIEWS:
        status, body = "404 Not Found", "Page not found."
    else:
        body = render_dashboard(database, path)
    data = body.encode("utf-8")
    start_response(status, [("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(data)))])
    return [b"" if environ["REQUEST_METHOD"] == "HEAD" else data]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=Path("campaign.sqlite3"))
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    try:
        campaign_counts(args.database)
        with make_server("127.0.0.1", args.port, partial(serve, args.database)) as server:
            print(f"Dashboard at http://127.0.0.1:{server.server_port}/", flush=True)
            server.serve_forever()
    except (OSError, sqlite3.Error) as exc:
        parser.exit(1, f"Could not open dashboard: {exc}\n")
    except KeyboardInterrupt:
        pass
