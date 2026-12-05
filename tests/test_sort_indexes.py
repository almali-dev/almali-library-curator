"""#216: the rating and score sorts read an index instead of sorting every row.

Only the size order had an index (``idx_scan_rows_sort``); the rating and the
score orders sorted all filtered rows in a temporary B-tree on every page.
Migration 025 adds one expression index per order, exactly as the page's
ORDER BY spells it, so SQLite walks the index and stops after one page.
"""

from __future__ import annotations

from contextlib import closing

import pytest

from almali_library_curator.db import MIGRATIONS, SCHEMA_VERSION, connect, init_db
from almali_library_curator.scan import rows as scan_rows


def page_plan(conn, sort, reverse=False):
    statements = []
    conn.set_trace_callback(statements.append)
    try:
        scan_rows.page_rows(conn, 'candidate', sort=sort, reverse=reverse, limit=50)
    finally:
        conn.set_trace_callback(None)
    # The page query itself (the marked-row lookup of #211 sorts its own seasons).
    [statement] = [s for s in statements if 'ORDER BY' in s and 'LIMIT' in s]
    return ' | '.join(row[3] for row in conn.execute('EXPLAIN QUERY PLAN ' + statement))


@pytest.mark.parametrize('sort, index', [('rating', 'idx_scan_rows_rating'),
                                         ('score', 'idx_scan_rows_score'),
                                         ('size', 'idx_scan_rows_sort')])
def test_each_indexed_sort_walks_its_index(tmp_path, sort, index):
    with closing(init_db(tmp_path / 'db.sqlite')) as conn:
        plan = page_plan(conn, sort)
        size_plan = page_plan(conn, 'size')

    assert index in plan, plan
    # The marked-row check sorts its own seasons; the page itself sorts
    # nothing more than the indexed size order does.
    assert plan.count('TEMP B-TREE FOR ORDER BY') == size_plan.count(
        'TEMP B-TREE FOR ORDER BY'), plan


def test_migration_025_only_adds_the_sort_indexes(tmp_path):
    path = tmp_path / 'curator.db'
    with closing(connect(path)) as conn:
        for script in MIGRATIONS[:24]:
            conn.executescript(script)
        conn.execute('PRAGMA user_version = 24')
        tables = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]

    with closing(init_db(path)) as conn:
        assert conn.execute('PRAGMA user_version').fetchone()[0] == SCHEMA_VERSION >= 25
        assert [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")] == tables
        indexes = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index'")}
        assert {'idx_scan_rows_rating', 'idx_scan_rows_score'} <= indexes
