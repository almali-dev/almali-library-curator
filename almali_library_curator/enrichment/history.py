"""Import attributed Tautulli history without inventing users or items."""
from __future__ import annotations

import logging
import sqlite3

from almali_library_curator.plex.models import is_watched
from almali_library_curator.plex.sync import epoch_to_iso
from almali_library_curator.tautulli import TautulliClient, TautulliHistoryEntry

logger = logging.getLogger(__name__)

#: How many unmatched Tautulli users the finished log names. A server can
#: know hundreds of accounts, so the record stays one bounded line and lists
#: the users whose plays were skipped the most (#127).
UNKNOWN_USER_LOG_LIMIT = 10

#: The columns of a spooled play, in the order every statement here uses.
SPOOL_COLUMNS = (
    "user_id, plex_rating_key, watched, played_at, position_ms, duration_ms"
)

#: The connection-local table the pages wait in (#236). It lives in SQLite's
#: temp database, which takes no write lock on the main one, so a scan that
#: is still reading history never blocks another writer.
SPOOL_TABLE = "tautulli_history_spool"

_SPOOL_INSERT = (
    f"INSERT INTO temp.{SPOOL_TABLE} ({SPOOL_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?)"
)
_SPOOL_MERGE = (
    f"INSERT INTO play_events ({SPOOL_COLUMNS}, source)"
    f" SELECT {SPOOL_COLUMNS}, 'tautulli' FROM temp.{SPOOL_TABLE}"
    # The WHERE clause is mandatory: without it SQLite's parser cannot tell
    # the upsert's ON CONFLICT from a join's ON.
    " WHERE true"
    " ON CONFLICT(user_id, plex_rating_key, played_at, position_ms) DO NOTHING"
)


def _drop_spool(conn: sqlite3.Connection) -> None:
    """Leave no spool behind, whether the import finished or failed."""
    try:
        conn.execute(f"DROP TABLE IF EXISTS temp.{SPOOL_TABLE}")
    except sqlite3.Error:
        # A failed import may leave the connection unable to touch its temp
        # database; the spool is connection-local and dies with it.
        logger.debug("tautulli_spool_drop_failed", exc_info=True)


def import_tautulli_history(conn: sqlite3.Connection, tautulli: TautulliClient | None) -> int:
    """Return newly inserted events, counting unknown mappings in structured logs.

    The database's source-independent unique index also deduplicates events
    already supplied by Plex. Excluded accounts remain known; detection owns
    their exclusion from calculations. The whole history is asked for on
    every import (#112): Tautulli can store a play late with the date it
    happened at, so a window that started from the newest imported day would
    skip it for good. Asking for the whole history again inserts nothing
    twice, because the unique index refuses the rows it already holds.

    A play is attributed by its Tautulli user id and, when no account carries
    that id, by the Tautulli username compared case-insensitively with the
    account title (#127). A Tautulli user that matches neither is skipped, and
    the finished log names its heaviest skipped plays.

    The history is stored page by page, as the client delivers it (#236): a
    large server holds millions of plays, and waiting for the whole list
    would hold every one of them in the process that also serves the UI.
    Each page goes into a connection-local temp table as it arrives, so the
    memory the import needs is one page.

    That spool is what keeps the import off the main database until it ends.
    SQLite's temp database takes no write lock on the main one, so no other
    writer waits while history is still being downloaded; on ``main`` the
    pages were read before the transaction for the same reason, and reading
    them page by page must not turn a slow download into a long lock. The
    finished spool is copied into ``play_events`` in one short transaction,
    which keeps the import all-or-nothing: a page that fails half way through
    drops the spool and leaves the main database as it was, with the plays of
    earlier imports untouched. The database's unique index cannot replace
    that transaction: it would leave the earlier pages of a failed import
    stored. The spool is dropped either way.
    """
    if tautulli is None:
        return 0
    users = {row["plex_user_id"]: row["id"] for row in conn.execute("SELECT id, plex_user_id FROM users")}
    titles: dict[str, int] = {}
    for row in conn.execute("SELECT id, title FROM users ORDER BY id"):
        titles.setdefault(row["title"].strip().casefold(), row["id"])
    keys = {row[0] for row in conn.execute(
        "SELECT plex_rating_key FROM media_items UNION SELECT plex_rating_key FROM episodes"
    )}
    imported = unknown_users = unknown_items = invalid = 0
    unknown_plays: dict[str, int] = {}
    # The rows of the page being stored, so the buffer never outlives a page.
    spooled: list[tuple[int, str, int, str, int, int]] = []

    def store(page: list[TautulliHistoryEntry]) -> None:
        nonlocal unknown_users, unknown_items, invalid
        spooled.clear()
        for entry in page:
            if entry.rating_key is None:
                # #119: a row that names no item cannot be stored.
                invalid += 1
                continue
            user_id = users.get(str(entry.user_id))
            if user_id is None and entry.user:
                # #127: Plex calls the owner 1 and Tautulli the owner's
                # plex.tv id, so the id alone cannot name the owner. The
                # Tautulli username is compared, case-insensitively, with the
                # account title; the id decides first when both could apply.
                user_id = titles.get(entry.user.strip().casefold())
            if user_id is None:
                unknown_users += 1
                name = (entry.user or "").strip()
                if name:
                    unknown_plays[name] = unknown_plays.get(name, 0) + 1
                continue
            key = str(entry.rating_key)
            if key not in keys:
                unknown_items += 1
                continue
            timestamp = entry.started if entry.started is not None else entry.date
            try:
                played_at = epoch_to_iso(timestamp)
            except (ValueError, OverflowError, OSError):
                played_at = None
            if played_at is None:
                invalid += 1
                continue
            duration = entry.duration or 0
            position = entry.view_offset
            if position is None:
                position = int(duration * (entry.percent_complete or 0) / 100)
            watched = is_watched(position, duration) or (entry.percent_complete or 0) >= 90
            spooled.append((user_id, key, int(watched), played_at, position, duration))
        if spooled:
            conn.executemany(_SPOOL_INSERT, spooled)

    _drop_spool(conn)
    try:
        conn.execute(
            f"CREATE TEMP TABLE {SPOOL_TABLE} (user_id INTEGER NOT NULL,"
            " plex_rating_key TEXT NOT NULL, watched INTEGER NOT NULL,"
            " played_at TEXT NOT NULL, position_ms INTEGER NOT NULL,"
            " duration_ms INTEGER NOT NULL)"
        )
        # A savepoint of its own, so the spool writes never join a transaction
        # the caller still has open (the same shape as the Plex sync's
        # snapshot). It writes to the temp database only, so it holds no lock
        # on the main one; releasing it when it is the outermost transaction
        # commits the spool and leaves the caller's work alone.
        conn.execute("SAVEPOINT tautulli_history_import")
        try:
            tautulli.history(on_page=store)
            conn.execute("RELEASE SAVEPOINT tautulli_history_import")
        except BaseException:
            try:
                conn.execute("ROLLBACK TO SAVEPOINT tautulli_history_import")
                conn.execute("RELEASE SAVEPOINT tautulli_history_import")
            except sqlite3.Error:
                # A fatal statement error already unwound the savepoint; the
                # download's failure is the one worth reporting.
                logger.debug("tautulli_spool_rollback_failed", exc_info=True)
            raise
        # One short transaction on the main database: nothing of the download
        # is left behind when it fails, and nothing else waits for it.
        with conn:
            imported = conn.execute(_SPOOL_MERGE).rowcount
    finally:
        _drop_spool(conn)
    logger.info("enrichment_history_finished", extra={
        "imported": imported, "skipped_unknown_users": unknown_users,
        "skipped_unknown_items": unknown_items, "skipped_invalid": invalid,
        "skipped_unknown_user_plays": dict(sorted(
            unknown_plays.items(), key=lambda item: (-item[1], item[0]))[:UNKNOWN_USER_LOG_LIMIT]),
    })
    return imported
