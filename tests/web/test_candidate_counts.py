"""#211: a Candidates page counts its rows once and reads the marked set once.

Before, about eight statements each re-evaluated the scope and the per-row
"is this row marked?" check, and up to four of them returned the same count.
"""

from __future__ import annotations

import re
from unittest.mock import patch

import pytest

from test_library_queries import publish

MARKED_CHECK = "json_extract(cand.facts, '$.unit')"
COUNT_ROWS = "SELECT COUNT(*), COALESCE(SUM(r.size_bytes), 0) FROM scan_rows r"


def seed(conn, count=6):
    conn.execute("INSERT INTO libraries (plex_key, title, section_type)"
                 " VALUES ('1', 'Movies', 'movie')")
    rows = []
    for index in range(1, count + 1):
        conn.execute(
            "INSERT INTO media_items (library_id, plex_rating_key, title, item_type, plex_present)"
            " VALUES (1, ?, ?, 'movie', 1)", (str(index), f"Film {index}"))
        rows.append(dict(media_item_id=index, title=f"Film {index}", unit="movie",
                         size_bytes=index * 10, categories=["never_watched"],
                         type_badge="MOVIE"))
    publish(conn, rows)


def traced_page(client, conn, url):
    statements = []
    with patch("almali_library_curator.web.routes.get_db", return_value=conn):
        conn.set_trace_callback(statements.append)
        try:
            html = client.get(url).get_data(as_text=True)
        finally:
            conn.set_trace_callback(None)
    return html, statements


@pytest.mark.parametrize("query, most_counts", [
    ("/?tab=candidates&lang=en", 0),
    ("/?tab=candidates&category=never_watched&lang=en", 1),
    ("/?tab=candidates&type=movie&library=1&lang=en", 2),
])
def test_the_marked_set_is_read_once_and_the_total_counted_once(
        app, conn, client, query, most_counts):
    seed(conn)

    html, statements = traced_page(client, conn, query)

    assert "Film 6" in html
    marked = [s for s in statements if MARKED_CHECK in s]
    assert len(marked) == 1, len(marked)
    # The Protected tab's own filtered count is another question; only the
    # Candidates counts are this page's to share.
    counts = [s for s in statements if COUNT_ROWS in s and "r.kind = 'candidate'" in s]
    assert len(counts) <= most_counts, counts
    # Every count on the page still says six.
    assert re.search(r"6 items", html) or "· 6" in html or ">6<" in html
