"""#209, #212, #213: the poster cache stays bounded and spares Plex.

S9 (#209): files no stored thumb names any more are pruned after a scan, and a
failed prune never breaks the scan. S12 (#212): a thumb Plex has no image for
is remembered for an hour, so its card does not ask Plex on every view; an
outage keeps the one-minute cooldown. S13 (#213): poster fetches share one
Plex client per process, and concurrent misses for one poster fetch it once.
"""

from __future__ import annotations

from dataclasses import replace
import os
import threading
import time

import pytest

from poster_fakes import OTHER_THUMB, PNG, THUMB, TRANSCODER
from test_poster_route import (  # noqa: F401  (fixtures)
    add_item, assert_placeholder, client, cooldown, db, plex, poster_files, posters,
)

from almali_library_curator.config import Settings, save_settings
from almali_library_curator.db import connect, init_db
from almali_library_curator.plex import PlexClient
from almali_library_curator.web import posters as posters_module


class WallClock:
    """The marker's wall clock, moved by hand."""

    def __init__(self, start: float = 1_800_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


@pytest.fixture(autouse=True)
def wall(monkeypatch):
    clock = WallClock()
    monkeypatch.setattr(posters_module, "_wallclock", clock)
    posters_module.reset_client()
    yield clock
    posters_module.reset_client()


# -- S12 (#212): a missing image is remembered for a while --------------------

def test_a_thumb_plex_has_no_image_for_is_not_asked_again_for_an_hour(
        client, db, posters, plex, wall):
    identifier = add_item(db)
    plex.statuses[TRANSCODER] = 404
    plex.statuses[THUMB] = 404

    first = client.get(f"/poster/{identifier}")

    assert first.status_code == 200
    assert first.headers["Content-Type"].startswith("image/svg+xml")
    assert first.headers["Cache-Control"] == posters_module.NO_IMAGE_CACHE_CONTROL
    assert first.headers["Cache-Control"].startswith("private, max-age=")
    assert [request["path"] for request in plex.requests] == [TRANSCODER, THUMB]

    # Inside the hour the same card asks Plex nothing.
    wall.now += posters_module.NO_IMAGE_TTL_SECONDS - 1
    again = client.get(f"/poster/{identifier}")
    assert again.status_code == 200 and b"<svg" in again.data
    assert [request["path"] for request in plex.requests] == [TRANSCODER, THUMB]

    # Past the hour Plex is asked again, and new artwork is served.
    wall.now += 2
    plex.statuses.clear()
    plex.serve(THUMB)
    later = client.get(f"/poster/{identifier}")
    assert later.data == PNG
    assert [request["path"] for request in plex.requests] == [TRANSCODER, THUMB, TRANSCODER]


def test_an_outage_is_not_remembered_as_a_missing_image(client, db, posters, plex, cooldown):
    identifier = add_item(db)
    plex.fail_all = 500

    assert_placeholder(client.get(f"/poster/{identifier}"))

    # Only the one-minute cooldown holds: after it, Plex is asked again.
    cooldown.advance(61)
    plex.fail_all = None
    plex.serve(THUMB)
    assert client.get(f"/poster/{identifier}").data == PNG


# -- S13 (#213): one client, one fetch per poster ------------------------------

def test_poster_fetches_share_one_plex_client(client, db, posters, plex, monkeypatch):
    built = []
    original = PlexClient.from_settings.__func__

    def counting(cls, settings, **overrides):
        built.append(True)
        return original(cls, settings, **overrides)

    monkeypatch.setattr(PlexClient, "from_settings", classmethod(counting))
    first = add_item(db, plex_rating_key="11", thumb=THUMB)
    second = add_item(db, plex_rating_key="12", thumb=OTHER_THUMB, title="Heat")
    plex.serve(THUMB)
    plex.serve(OTHER_THUMB)

    assert client.get(f"/poster/{first}").data == PNG
    assert client.get(f"/poster/{second}").data == PNG
    assert len(built) == 1


def test_concurrent_misses_for_one_poster_fetch_it_once(posters, db, plex, monkeypatch):
    identifier = add_item(db)
    started, release = threading.Event(), threading.Event()
    calls = []

    def slow_fetch(media_item_id, thumb, settings):
        calls.append(media_item_id)
        started.set()
        assert release.wait(5)
        return PNG, "image/png"

    monkeypatch.setattr(posters_module, "_fetch", slow_fetch)
    answers = {}

    def ask(name):
        answers[name] = posters.test_client().get(f"/poster/{identifier}")

    first = threading.Thread(target=ask, args=("first",))
    first.start()
    assert started.wait(5)
    second = threading.Thread(target=ask, args=("second",))
    second.start()
    second.join(0.3)
    assert second.is_alive()  # it waits for the fetch in flight, it does not start one
    release.set()
    first.join(5)
    second.join(5)

    assert calls == [identifier]
    assert answers["first"].data == PNG and answers["second"].data == PNG


# -- S9 (#209): the cache is pruned after a scan -------------------------------

def cache_file(config_dir, thumb, suffix=".jpg", body=b"img"):
    directory = posters_module._directory(config_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{posters_module.cache_key(thumb)}{suffix}"
    path.write_bytes(body)
    return path


def seed_thumb(conn, thumb):
    library = conn.execute(
        "INSERT OR IGNORE INTO libraries (plex_key, title, section_type) VALUES ('1', 'M', 'movie')"
    ).lastrowid or conn.execute("SELECT id FROM libraries WHERE plex_key = '1'").fetchone()[0]
    conn.execute(
        "INSERT INTO media_items (library_id, plex_rating_key, title, item_type, thumb)"
        " VALUES (?, ?, 'T', 'movie', ?)", (library, thumb, thumb))
    conn.commit()


def test_prune_removes_files_no_stored_thumb_names(tmp_path):
    conn = init_db(tmp_path / "db.sqlite")
    seed_thumb(conn, THUMB)
    kept = cache_file(tmp_path, THUMB)
    orphan = cache_file(tmp_path, OTHER_THUMB, ".png")
    stale_temp = posters_module._directory(tmp_path) / ".poster.abc"
    stale_temp.write_bytes(b"half")
    old = time.time() - 2 * 86400
    os.utime(stale_temp, (old, old))

    removed = posters_module.prune_cache(conn, tmp_path)

    assert removed == 2
    assert kept.exists() and not orphan.exists() and not stale_temp.exists()
    conn.close()


def test_a_scan_prunes_the_cache_and_a_failed_prune_never_fails_it(tmp_path, monkeypatch):
    from almali_library_curator.scan import ScanRunner

    settings = Settings(config_dir=tmp_path, dry_run=False, scheduler_enabled=False)
    save_settings(settings)
    init_db(settings.database_path).close()
    orphan = cache_file(tmp_path, OTHER_THUMB)

    def factory(conn, loaded, clock, enrichment):
        return {name: (lambda: {"count": 0})
                for name in ("sync", "enrichment", "detection", "recheck", "deletion")}

    report = ScanRunner(settings, steps_factory=factory).run("manual")
    assert report.status == "finished"
    assert not orphan.exists()

    def broken(conn, config_dir):
        raise OSError("disk gone")

    monkeypatch.setattr(posters_module, "prune_cache", broken)
    assert ScanRunner(replace(settings), steps_factory=factory).run("manual").status == "finished"
    with connect(settings.database_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM scan_runs WHERE status = 'finished'").fetchone()[0] == 2
