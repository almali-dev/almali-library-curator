"""#215: the History page reads its items in its own query, and the deleted
sums read an index instead of every event.

Before, each of the 50 events of a page looked its item up on its own, and
``SUM(freed_bytes) WHERE outcome='deleted'`` scanned the whole table, which
is never pruned.
"""

from __future__ import annotations

from contextlib import closing
from unittest.mock import patch

from almali_library_curator.db import MIGRATIONS, SCHEMA_VERSION, connect, init_db

THUMB = '/library/metadata/{key}/thumb/1700000000'


def seed(conn, count, *, first=0):
    library = conn.execute("SELECT id FROM libraries WHERE plex_key = '1'").fetchone()
    library = library[0] if library else conn.execute(
        "INSERT INTO libraries (plex_key, title, section_type) VALUES ('1', 'Movies', 'movie')"
    ).lastrowid
    for index in range(first, first + count):
        item = conn.execute(
            "INSERT INTO media_items (library_id, plex_rating_key, title, item_type, thumb, year,"
            " imdb_id, imdb_rating) VALUES (?, ?, ?, 'movie', ?, 2001, ?, 7.5)",
            (library, f'k{index}', f'Film {index}', THUMB.format(key=index),
             f'tt{1000000 + index}')).lastrowid
        conn.execute(
            "INSERT INTO removal_events (media_item_id, outcome, title, unit, size_bytes,"
            " freed_bytes, disk, reason, marked_by, occurred_at) VALUES"
            " (?, 'deleted', ?, 'movie', 100, 100, 'disk3', 'A reason', 'owner', ?)",
            (item, f'Film {index}', f'2026-11-{1 + index % 28:02d}T10:00:00+00:00'))
    # One event whose item is gone keeps its stored title.
    conn.execute(
        "INSERT INTO removal_events (media_item_id, outcome, title, unit, size_bytes,"
        " freed_bytes, disk, reason, marked_by, occurred_at) VALUES"
        " (NULL, 'cancelled', 'Gone film', 'movie', 0, 0, NULL, 'A reason', 'owner',"
        " '2026-12-01T10:00:00+00:00')")
    conn.commit()


def traced(client, conn, url):
    statements = []
    with patch('almali_library_curator.web.routes.get_db', return_value=conn):
        conn.set_trace_callback(statements.append)
        try:
            response = client.get(url)
        finally:
            conn.set_trace_callback(None)
    return response, statements


def test_the_history_page_runs_the_same_statements_however_many_events(client, conn):
    seed(conn, 3)
    _, few = traced(client, conn, '/history?lang=en')
    seed(conn, 40, first=3)

    response, many = traced(client, conn, '/history?lang=en')
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert all(f'Film {index}' in html for index in range(43))
    assert 'Gone film' in html
    # Each card still carries its item's poster, IMDb link and score.
    assert '/poster/' in html and 'tt1000042' in html
    assert len(many) == len(few), (len(few), len(many))


def test_the_deleted_sums_read_the_outcome_index(tmp_path):
    with closing(init_db(tmp_path / 'db.sqlite')) as conn:
        for sql in ("SELECT COALESCE(SUM(freed_bytes), 0) FROM removal_events"
                    " WHERE outcome='deleted'",
                    "SELECT substr(occurred_at,1,7) AS month, COALESCE(SUM(freed_bytes),0)"
                    " FROM removal_events WHERE outcome='deleted' GROUP BY month"):
            plan = ' '.join(row[3] for row in conn.execute('EXPLAIN QUERY PLAN ' + sql))
            assert 'idx_removal_events_outcome' in plan, plan
            assert 'COVERING INDEX' in plan, plan


def test_migration_024_only_adds_the_index_and_keeps_every_event(tmp_path):
    path = tmp_path / 'curator.db'
    with closing(connect(path)) as conn:
        for script in MIGRATIONS[:23]:
            conn.executescript(script)
        conn.execute('PRAGMA user_version = 23')
        seed(conn, 5)
        before = [tuple(row) for row in conn.execute('SELECT * FROM removal_events ORDER BY id')]

    with closing(init_db(path)) as conn:
        assert conn.execute('PRAGMA user_version').fetchone()[0] == SCHEMA_VERSION >= 24
        assert [tuple(row) for row in conn.execute(
            'SELECT * FROM removal_events ORDER BY id')] == before
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'index'"
            " AND name = 'idx_removal_events_outcome'").fetchone()
