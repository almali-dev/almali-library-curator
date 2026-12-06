"""S8 (#236, AUD-015): a pre-migration backup, restored the documented way.

``docs/UNRAID.md`` tells the owner to stop the container, copy a file from
``backups/`` over the database, delete the ``-wal``/``-shm`` sidecars and
start the container again. These tests walk exactly that path with the app's
own code: the backup comes from ``init_db`` (or from the same
``_backup_before_migration`` call it makes), it is copied over the database
by the file system, and the result is reopened through ``init_db``.
"""

from __future__ import annotations

import shutil
import sqlite3

from almali_library_curator import db as db_module
from almali_library_curator.db import MIGRATIONS, SCHEMA_VERSION, connect, init_db


def _database_awaiting_migration(path, *, title: str = "Film") -> None:
    """A database two migrations behind, with one item in it."""
    conn = connect(path)
    try:
        for script in MIGRATIONS[:2]:
            conn.executescript(script)
        conn.execute(
            "INSERT INTO media_items (plex_rating_key, title, item_type)"
            " VALUES ('1', ?, 'movie')",
            (title,),
        )
        conn.execute("PRAGMA user_version = 2")
        conn.commit()
    finally:
        conn.close()


def _restore(database_path, backup_path) -> None:
    """The documented restore: replace the ``.db``, drop ``-wal`` and ``-shm``."""
    shutil.copyfile(backup_path, database_path)
    for suffix in ("-wal", "-shm"):
        sidecar = database_path.parent / f"{database_path.name}{suffix}"
        if sidecar.exists():
            sidecar.unlink()


def _titles(conn: sqlite3.Connection) -> set[str]:
    return {row[0] for row in conn.execute("SELECT title FROM media_items")}


def _only_backup(tmp_path):
    backups = sorted((tmp_path / "backups").glob("almali-library-curator-*.db"))
    assert len(backups) == 1
    return backups[0]


def test_an_automatic_backup_restores_through_the_app(tmp_path):
    """The documented restore brings the pre-upgrade rows back."""
    path = tmp_path / "almali-library-curator.db"
    _database_awaiting_migration(path)

    # The upgrade: the app copies the database before migrating it.
    init_db(path).close()
    backup_path = _only_backup(tmp_path)
    # Owner-only, and one standalone file: the documented restore only ever
    # copies this file.
    assert backup_path.stat().st_mode & 0o777 == 0o600
    assert not (tmp_path / "backups" / f"{backup_path.name}-wal").exists()
    assert not (tmp_path / "backups" / f"{backup_path.name}-shm").exists()

    # Afterwards the owner loses the item and gains a wrong one.
    conn = connect(path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        conn.execute("DELETE FROM media_items WHERE title = 'Film'")
        conn.execute(
            "INSERT INTO media_items (plex_rating_key, title, item_type)"
            " VALUES ('2', 'Wrong', 'movie')"
        )
        conn.commit()
    finally:
        conn.close()

    # The restore makes the copied file world-readable on purpose: the app
    # has to restrict it again on the next start.
    _restore(path, backup_path)
    path.chmod(0o644)

    conn = init_db(path)
    try:
        # The backup was taken before the migration, so the app migrates the
        # restored copy again instead of refusing it as too old.
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert _titles(conn) == {"Film"}
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        conn.close()
    assert path.stat().st_mode & 0o777 == 0o600

    # Migrating the restored copy made a second backup, as documented.
    assert len(list((tmp_path / "backups").glob("almali-library-curator-*.db"))) == 2


def test_a_backup_keeps_the_content_a_plain_copy_of_the_database_would_miss(tmp_path):
    """The copy runs through SQLite, so committed WAL content travels with it."""
    path = tmp_path / "almali-library-curator.db"
    conn = connect(path)
    try:
        # Keep every committed row in the -wal file: no checkpoint runs while
        # the connection that wrote them stays open.
        conn.execute("PRAGMA wal_autocheckpoint = 0")
        for script in MIGRATIONS[:2]:
            conn.executescript(script)
        conn.execute(
            "INSERT INTO media_items (plex_rating_key, title, item_type)"
            " VALUES ('1', 'Film', 'movie')"
        )
        conn.execute("PRAGMA user_version = 2")
        conn.commit()
        wal = tmp_path / "almali-library-curator.db-wal"
        assert wal.exists() and wal.stat().st_size > 0
        # A plain file copy of the .db alone, the shortcut the docs warn
        # against, does not carry those rows.
        naive = tmp_path / "naive.db"
        shutil.copyfile(path, naive)
        naive_conn = sqlite3.connect(naive)
        try:
            assert (
                naive_conn.execute(
                    "SELECT count(*) FROM sqlite_master WHERE name = 'media_items'"
                ).fetchone()[0]
                == 0
            )
        finally:
            naive_conn.close()

        # The app's own pre-migration copy runs on the connection that holds
        # the WAL, which is how ``init_db`` calls it.
        db_module._backup_before_migration(conn, path)
    finally:
        conn.close()

    backup_path = _only_backup(tmp_path)
    _restore(path, backup_path)

    conn = init_db(path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert _titles(conn) == {"Film"}
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        conn.close()
