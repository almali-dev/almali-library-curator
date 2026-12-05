"""#234: a whole-movie removal covers every version Radarr takes with it.

``RadarrClient.delete_movie(delete_files=True)`` removes every version of a
movie, but the movie scope, the sharing guard (#136) and the per-file
"proved gone" check used to look at ``media_items.file_path`` alone: a
version another library's row points at was deleted without ever being
seen by the guard, and "deleted" vouched for one file while the removal took
two.

Every case runs through the public lifecycle API (mark, final check,
``DeletionExecutor.run_deletions``) with the existing fake Plex, Radarr and
Sonarr HTTP servers and real files on disk, never through mocks of the app's
own code.
"""

from __future__ import annotations

from contextlib import contextmanager

import pytest

from almali_library_curator.detection.models import Unit
from almali_library_curator.lifecycle import LifecycleEngine
from almali_library_curator.lifecycle.deletion import DeletionExecutor
from almali_library_curator.radarr import RadarrClient
from almali_library_curator.sonarr import SonarrClient
from fake_radarr_server import FakeRadarrServer, movie_resource
from fake_sonarr_server import FakeSonarrServer
from lifecycle_helpers import FakeCollections, default_settings
from test_shared_arr_entry import Scenario

PREVIEW_SETTINGS = dict(dry_run=True)


def seed_versions(conn, media_item_id: int, versions) -> None:
    """Store one ``media_versions`` row per version, as a sync would (#132)."""
    conn.executemany(
        "INSERT INTO media_versions (media_item_id, position, plex_media_id,"
        " file_path, resolution, video_codec, size_bytes)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (media_item_id, position, 500 + position,
             str(path) if path is not None else None, label, "h264", 17)
            for position, (path, label) in enumerate(versions)
        ],
    )
    conn.commit()


def second_version(scenario, name: str):
    """A second version file of the same movie, on the same disk."""
    path = scenario.root / name
    path.write_bytes(b"x" * 17)
    return path


def removes_every_version(scenario, paths) -> None:
    """The fake Radarr folder delete: ``deleteFiles=true`` takes them all."""
    scenario.radarr.on_delete_movie = lambda _identifier: [
        path.unlink(missing_ok=True) for path in paths
    ]


@contextmanager
def preview(scenario):
    """A dry-run executor over the same database and clock (#64 preview)."""
    engine = LifecycleEngine(
        scenario.conn,
        settings=default_settings(
            dry_run=True,
            plex_path_map=(("/data", str(scenario.root)),),
            media_root=str(scenario.root)),
        clock=scenario.clock, collections=FakeCollections(),
    )
    with FakeRadarrServer(scenario.radarr) as radarr, FakeSonarrServer(scenario.sonarr) as sonarr:
        yield DeletionExecutor(
            engine,
            radarr=RadarrClient(radarr.base_url, scenario.radarr.api_key,
                                rate_limit_per_second=0, max_retries=0),
            sonarr=SonarrClient(sonarr.base_url, scenario.sonarr.api_key,
                                rate_limit_per_second=0, max_retries=0),
        )


def test_a_version_another_library_points_at_refuses_the_whole_movie(conn, tmp_path):
    # The issue's reproduction: the movie has two versions, library B's row
    # points at the non-primary one, and B is not linked to the same Radarr
    # id. Radarr's folder delete takes both files, so the sharing guard must
    # see the version file before anything is sent.
    scenario = Scenario(conn, tmp_path, unit=Unit.MOVIE, radarr=True)
    item = scenario.add_movie("item-1", scenario.library, "Title 1",
                              radarr_id=10, tmdb_id=2010)
    other = scenario.add_movie("item-2", scenario.other_library, "Title 1 4K",
                               filename="item-1-4k.mkv")
    primary = scenario.files["item-1"]
    version = scenario.files["item-2"]
    seed_versions(conn, item, [(primary, "1080p"), (version, "2160p")])
    scenario.radarr.movies.append(movie_resource(10, "Title 1", path="/data"))
    removes_every_version(scenario, [primary, version])
    request = scenario.mark(item, "item-1", "Title 1")
    report = scenario.run(scenario.passed_ids())

    assert [(outcome.status, outcome.error) for outcome in report.outcomes] == [
        ("failed", "removal.failed.shared_file")]
    assert scenario.arr_writes == []
    assert scenario.arr_requests == 0
    assert scenario.radarr.import_exclusions == []
    assert scenario.radarr.movies[0]["monitored"] is True
    assert primary.exists()
    assert version.exists(), "the other library's version file was deleted"
    row = scenario.row(request)
    assert (row["state"], row["last_error"]) == ("removal_failed", "removal.failed.shared_file")
    event = conn.execute("SELECT * FROM removal_events").fetchone()
    assert (event["outcome"], event["error"]) == ("failed", "removal.failed.shared_file")
    second = conn.execute(
        "SELECT file_path FROM media_items WHERE id = ?", (other,)).fetchone()
    assert second["file_path"] == str(version)


def test_a_multi_version_movie_is_deleted_only_with_every_version_file_gone(conn, tmp_path):
    # No sharing row: the whole-movie removal goes through Radarr, which
    # removes both versions. "Deleted" is claimed only after every one of
    # them is proved gone, and the freed size counts both files.
    scenario = Scenario(conn, tmp_path, unit=Unit.MOVIE, radarr=True)
    item = scenario.add_movie("item-1", scenario.library, "Title 1",
                              radarr_id=10, tmdb_id=2010)
    primary = scenario.files["item-1"]
    version = second_version(scenario, "item-1-4k.mkv")
    seed_versions(conn, item, [(primary, "1080p"), (version, "2160p")])
    scenario.radarr.movies.append(movie_resource(10, "Title 1", path="/data"))
    removes_every_version(scenario, [primary, version])
    request = scenario.mark(item, "item-1", "Title 1")
    passed = scenario.passed_ids()
    report = scenario.run(passed)

    assert [(outcome.status, outcome.error) for outcome in report.outcomes] == [
        ("deleted", None)]
    assert not primary.exists()
    assert not version.exists()
    assert scenario.row(request)["state"] == "deleted"
    event = conn.execute("SELECT * FROM removal_events").fetchone()
    assert (event["outcome"], event["size_bytes"], event["freed_bytes"]) == (
        "deleted", 34, 34)


def test_the_preview_lists_every_version_file_of_a_multi_version_movie(conn, tmp_path):
    # The preview runs the same scope as the real run, so it promises exactly
    # the files the removal will take and nothing is deleted by asking.
    scenario = Scenario(conn, tmp_path, unit=Unit.MOVIE, radarr=True)
    item = scenario.add_movie("item-1", scenario.library, "Title 1",
                              radarr_id=10, tmdb_id=2010)
    primary = scenario.files["item-1"]
    version = second_version(scenario, "item-1-4k.mkv")
    seed_versions(conn, item, [(primary, "1080p"), (version, "2160p")])
    scenario.radarr.movies.append(movie_resource(10, "Title 1", path="/data"))
    removes_every_version(scenario, [primary, version])
    request = scenario.mark(item, "item-1", "Title 1")
    with preview(scenario) as executor:
        report = executor.run_deletions(passed_ids=[request.id])

    assert [(outcome.status, set(outcome.files), outcome.size_bytes)
            for outcome in report.outcomes] == [
        ("would_delete", {str(primary), str(version)}, 34)]
    assert primary.exists()
    assert version.exists()
    assert scenario.row(request)["state"] == "marked"


def test_a_version_file_radarr_leaves_behind_is_never_reported_deleted(conn, tmp_path):
    # Radarr deletes only the file it manages, so a version can survive a
    # whole-movie removal. "Deleted" must not vouch for a removal that left
    # one of the movie's versions on disk.
    scenario = Scenario(conn, tmp_path, unit=Unit.MOVIE, radarr=True)
    item = scenario.add_movie("item-1", scenario.library, "Title 1",
                              radarr_id=10, tmdb_id=2010)
    primary = scenario.files["item-1"]
    version = second_version(scenario, "item-1-4k.mkv")
    seed_versions(conn, item, [(primary, "1080p"), (version, "2160p")])
    scenario.radarr.movies.append(movie_resource(10, "Title 1", path="/data"))
    removes_every_version(scenario, [primary])
    request = scenario.mark(item, "item-1", "Title 1")
    report = scenario.run(scenario.passed_ids())

    assert [(outcome.status, outcome.error, outcome.freed_bytes)
            for outcome in report.outcomes] == [
        ("failed", "removal.failed.files_present", 0)]
    assert not primary.exists()
    assert version.exists()
    row = scenario.row(request)
    assert (row["state"], row["last_error"], row["deleted_at"]) == (
        "removal_failed", "removal.failed.files_present", None)
    event = conn.execute("SELECT * FROM removal_events").fetchone()
    assert (event["outcome"], event["error"]) == ("failed", "removal.failed.files_present")


def test_a_version_the_store_cannot_locate_refuses_the_whole_movie(conn, tmp_path):
    # Fail closed: a multi-version movie whose second version has no stored
    # file cannot be checked on disk, so the removal is refused instead of
    # vouching for a file Radarr would take anyway.
    scenario = Scenario(conn, tmp_path, unit=Unit.MOVIE, radarr=True)
    item = scenario.add_movie("item-1", scenario.library, "Title 1",
                              radarr_id=10, tmdb_id=2010)
    primary = scenario.files["item-1"]
    seed_versions(conn, item, [(primary, "1080p"), (None, "2160p")])
    scenario.radarr.movies.append(movie_resource(10, "Title 1", path="/data"))
    removes_every_version(scenario, [primary])
    request = scenario.mark(item, "item-1", "Title 1")
    report = scenario.run(scenario.passed_ids())

    assert [(outcome.status, outcome.error) for outcome in report.outcomes] == [
        ("failed", "removal.failed.files_unknown")]
    assert scenario.arr_writes == []
    assert scenario.radarr.import_exclusions == []
    assert primary.exists()
    row = scenario.row(request)
    assert (row["state"], row["last_error"]) == (
        "removal_failed", "removal.failed.files_unknown")


def test_a_single_version_movie_is_deleted_exactly_as_before(conn, tmp_path):
    # A movie whose one stored version is the file its row already names
    # keeps the scope it always had: the same three writes, in the same
    # order, and one file removed.
    scenario = Scenario(conn, tmp_path, unit=Unit.MOVIE, radarr=True)
    item = scenario.add_movie("item-1", scenario.library, "Title 1",
                              radarr_id=10, tmdb_id=2010)
    primary = scenario.files["item-1"]
    seed_versions(conn, item, [(primary, "1080p")])
    scenario.radarr.movies.append(movie_resource(10, "Title 1", path="/data"))
    removes_every_version(scenario, [primary])
    request = scenario.mark(item, "item-1", "Title 1")
    with scenario.servers() as (executor, _plex, radarr, _sonarr):
        report = executor.run_deletions(passed_ids=scenario.passed_ids())
        writes = [(r["method"], r["path"]) for r in radarr.requests
                  if r["method"] in ("PUT", "POST", "DELETE")]
        deleted = radarr.requests_for("/api/v3/movie/10")[-1]

    assert [(outcome.status, outcome.error, outcome.freed_bytes)
            for outcome in report.outcomes] == [("deleted", None, 17)]
    assert writes == [
        ("PUT", "/api/v3/movie/editor"),
        ("POST", "/api/v3/exclusions"),
        ("DELETE", "/api/v3/movie/10"),
    ]
    assert deleted["query"]["deleteFiles"] == "true"
    assert not primary.exists()
    assert scenario.row(request)["state"] == "deleted"
