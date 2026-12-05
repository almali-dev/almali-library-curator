"""#236: the Tautulli import stores page by page, and stays all or nothing.

The whole history is still read on every import (#112), but never as one
list: each page is delivered while the next one is being read, and its plays
go into a connection-local spool straight away, so the memory the import
needs is one page, not one history.

The main database is only touched at the end. The spool lives in SQLite's
temp database, which takes no write lock on the main one: a scan that is
still reading history never blocks another writer. The finished spool is
copied into ``play_events`` in one short transaction, so a failure half way
through the download leaves the main database exactly as it was.
"""

from __future__ import annotations

import sqlite3

import pytest

from fake_tautulli_server import (
    FakeTautulliDataset,
    FakeTautulliServer,
    history_row,
)
from almali_library_curator.db import init_db
from almali_library_curator.enrichment import import_tautulli_history
from almali_library_curator.tautulli import TautulliClient, TautulliUnavailableError

API_KEY = "test-api-key"


@pytest.fixture()
def database_path(tmp_path):
    return tmp_path / "curator.db"


@pytest.fixture()
def conn(database_path):
    connection = init_db(database_path)
    connection.execute(
        "INSERT INTO libraries (plex_key, title, section_type) VALUES ('1', 'Movies', 'movie')"
    )
    for key in range(100, 105):
        connection.execute(
            "INSERT INTO media_items (library_id, plex_rating_key, title, item_type)"
            " VALUES (1, ?, 'Film', 'movie')",
            (str(key),),
        )
    connection.execute("INSERT INTO users (plex_user_id, title) VALUES ('1', 'Marc')")
    connection.commit()
    yield connection
    connection.close()


def client_for(server: FakeTautulliServer, **overrides) -> TautulliClient:
    options = {
        "base_url": server.base_url,
        "api_key": API_KEY,
        "rate_limit_per_second": 0,
        "backoff_seconds": 0.0,
    }
    options.update(overrides)
    return TautulliClient(**options)


def history(count: int) -> list[dict]:
    """``count`` plays, one per media item key starting at 100."""
    return [
        history_row(row_id=index, rating_key=99 + index, user_id=1, user="Marc")
        for index in range(1, count + 1)
    ]


def stored_keys(conn: sqlite3.Connection) -> list[str]:
    return [row[0] for row in conn.execute(
        "SELECT plex_rating_key FROM play_events ORDER BY plex_rating_key"
    )]


def spool_rows(conn: sqlite3.Connection) -> int:
    """The rows waiting in this connection's temp database.

    Read by discovery rather than by table name, so the test pins that the
    plays wait in the temp database and not in a Python list.
    """
    return sum(
        conn.execute(f"SELECT COUNT(*) FROM temp.{name}").fetchone()[0]
        for name in temp_tables(conn)
    )


def play_rows(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM play_events").fetchone()[0]


def temp_tables(conn: sqlite3.Connection) -> list[str]:
    return [row[0] for row in conn.execute("SELECT name FROM sqlite_temp_master")]


class PageWatcher:
    """The client as the import sees it, running a hook after each page."""

    def __init__(self, client: TautulliClient, after_page=None) -> None:
        self.client = client
        self.after_page = after_page
        self.pages = 0

    def history(self, user_id=None, after=None, on_page=None):
        assert on_page is not None, (
            "the import asked for the whole history as one list instead of"
            " page by page"
        )

        def store(page: list) -> None:
            self.pages += 1
            on_page(page)
            if self.after_page is not None:
                self.after_page()

        return self.client.history(user_id=user_id, after=after, on_page=store)


def test_another_connection_can_write_to_the_main_database_while_pages_stream_in(
    database_path, conn
):
    """A history import must not hold the main database's write lock.

    On ``main`` the pages were read before the transaction, so the write lock
    only lasted for the inserts. Reading page by page must not turn a slow
    download into a long lock: the spool takes no lock on the main database,
    and only the final merge is a write to it.
    """
    data = FakeTautulliDataset()
    data.history = history(4)
    written: list[str] = []

    def write_from_another_connection() -> None:
        other = sqlite3.connect(database_path, timeout=0.2)
        try:
            key = f"probe_{len(written)}"
            other.execute("INSERT INTO app_meta (key, value) VALUES (?, ?)", (key, "1"))
            other.commit()
            written.append(key)
        finally:
            other.close()

    with FakeTautulliServer(data) as server:
        watcher = PageWatcher(
            client_for(server, page_size=2), after_page=write_from_another_connection
        )
        assert import_tautulli_history(conn, watcher) == 4

    assert written == ["probe_0", "probe_1"]
    assert [row[0] for row in conn.execute("SELECT key FROM app_meta ORDER BY key")] == [
        "probe_0",
        "probe_1",
    ]
    assert stored_keys(conn) == ["100", "101", "102", "103"]


def test_each_page_is_spooled_as_it_arrives_and_play_events_is_written_once(conn):
    data = FakeTautulliDataset()
    data.history = history(4)
    seen: list[tuple[int, int]] = []

    def look() -> None:
        seen.append((spool_rows(conn), play_rows(conn)))

    with FakeTautulliServer(data) as server:
        watcher = PageWatcher(client_for(server, page_size=2), after_page=look)
        assert import_tautulli_history(conn, watcher) == 4

    # The page is stored in the spool before the next one is read, and
    # play_events stays untouched until the one final merge.
    assert seen == [(2, 0), (4, 0)]
    assert stored_keys(conn) == ["100", "101", "102", "103"]


def test_the_spool_is_dropped_when_the_import_finishes(conn):
    data = FakeTautulliDataset()
    data.history = history(2)

    with FakeTautulliServer(data) as server:
        assert import_tautulli_history(conn, client_for(server, page_size=2)) == 2

    assert temp_tables(conn) == []
    assert stored_keys(conn) == ["100", "101"]


def test_a_later_page_failure_leaves_the_earlier_pages_of_that_import_unstored(conn):
    data = FakeTautulliDataset()
    data.history = history(4)
    data.fail_on_call("get_history", 2, 503)

    with FakeTautulliServer(data) as server:
        client = client_for(server, page_size=2, max_retries=0)
        with pytest.raises(TautulliUnavailableError):
            import_tautulli_history(conn, client)
        calls = len(server.requests_for("get_history"))

    # Two pages were asked for, so the first one was read and spooled; the
    # failed one dropped the spool without touching the main database.
    assert calls == 2
    assert stored_keys(conn) == []
    assert temp_tables(conn) == []


def test_a_failed_download_leaves_a_caller_transaction_as_it_was(database_path, conn):
    """The spool never commits or rolls back work the caller still holds."""
    conn.execute("INSERT INTO app_meta (key, value) VALUES ('pending', 'caller')")
    assert conn.in_transaction
    data = FakeTautulliDataset()
    data.history = history(4)
    data.fail_on_call("get_history", 2, 503)

    with FakeTautulliServer(data) as server:
        client = client_for(server, page_size=2, max_retries=0)
        with pytest.raises(TautulliUnavailableError):
            import_tautulli_history(conn, client)

    # Still pending, in this connection and in no other.
    assert conn.execute(
        "SELECT COUNT(*) FROM app_meta WHERE key = 'pending'"
    ).fetchone()[0] == 1
    other = sqlite3.connect(database_path, timeout=0.2)
    try:
        assert other.execute(
            "SELECT COUNT(*) FROM app_meta WHERE key = 'pending'"
        ).fetchone()[0] == 0
    finally:
        other.close()


def test_a_later_page_failure_keeps_what_an_earlier_import_stored(conn):
    data = FakeTautulliDataset()
    data.history = history(1)

    with FakeTautulliServer(data) as server:
        client = client_for(server, page_size=2)
        assert import_tautulli_history(conn, client) == 1

        data.history = history(4)
        data.fail_on_call("get_history", 2, 503)
        failing = client_for(server, page_size=2, max_retries=0)
        with pytest.raises(TautulliUnavailableError):
            import_tautulli_history(conn, failing)

    assert stored_keys(conn) == ["100"]
