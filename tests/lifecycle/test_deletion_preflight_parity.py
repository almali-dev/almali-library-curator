"""#236 S1/S6: one preflight, so the preview cannot drift from the real run.

``run_deletions`` used to carry the dry-run preflight and the live
preflight as two copies of the same checks. These tests pin the invariant
that made the copies worth merging: for the same input, every refusal
code is the same in both modes, in the same order, and a refused input
leaves the stored state and the disk untouched. The preview stores
nothing at all; the real run records the failure and nothing else.

The version branch (#133) is pinned too: it decides both modes with one
flag, and its refusals are preflight refusals as well.

S6 (#236, AUD-013): a request that the final check never passed must
never be executed. Only the retry tests caught that mutation, so the
refusal is pinned here as well.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field, replace
from enum import Enum
import logging

import pytest

from almali_library_curator.detection.models import Unit
from lifecycle_helpers import seed_item
from test_s15_plex_fallback import WRITES, Scenario
from test_s3_plex_multi_version import multi_version_item
from test_version_removal_execution import World


@dataclass
class Refusal:
    """One input both modes must refuse, and the code both must report."""

    scenario: Scenario
    request: object
    code: str
    options: dict = field(default_factory=dict)


def _stored_media(conn) -> dict:
    """The stored media rows a refusal must leave exactly as they were."""
    tables = ("media_items", "episodes", "media_versions")
    return {
        table: [dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]
        for table in tables
    }


def _files_on_disk(root) -> dict:
    return {path.name: path.read_bytes() for path in root.glob("*.mkv")}


def _requests(servers) -> list:
    return [request for server in servers for request in server.requests]


def assert_refusal_parity(scenario: Scenario, request, code: str, *, options=None) -> None:
    """Preview and execute one refusal without touching anything.

    The preview runs first, over the same rows and files, and must report
    the same refusal the real run then records. Neither may send a
    mutating request; the preview must store nothing at all.
    """
    options = options or {}
    expected = [("failed", f"removal.failed.{code}")]
    before_db = tuple(scenario.conn.iterdump())
    before_media = _stored_media(scenario.conn)
    before_files = _files_on_disk(scenario.root)
    before_collections = deepcopy(vars(scenario.engine.collections))

    scenario.engine.settings = replace(scenario.settings, dry_run=True)
    with scenario.servers(**options) as (executor, plex, radarr, sonarr):
        preview = executor.run_deletions(passed_ids=scenario.passed_ids)
        preview_requests = _requests((plex, radarr, sonarr))
    assert [(outcome.status, outcome.error) for outcome in preview.outcomes] == expected
    assert not [r for r in preview_requests if r["method"] in WRITES]
    assert tuple(scenario.conn.iterdump()) == before_db
    assert vars(scenario.engine.collections) == before_collections

    scenario.engine.settings = scenario.settings
    with scenario.servers(**options) as (executor, plex, radarr, sonarr):
        real = executor.run_deletions(passed_ids=scenario.passed_ids)
        real_requests = _requests((plex, radarr, sonarr))
    assert [(outcome.status, outcome.error) for outcome in real.outcomes] == expected
    assert not [r for r in real_requests if r["method"] in WRITES]
    assert _stored_media(scenario.conn) == before_media
    assert _files_on_disk(scenario.root) == before_files
    assert vars(scenario.engine.collections) == before_collections
    row = scenario.row(request)
    assert (row["state"], row["last_error"], row["deleted_at"]) == (
        "removal_failed", expected[0][1], None)
    events = scenario.conn.execute(
        "SELECT outcome, error, freed_bytes FROM removal_events").fetchall()
    assert [tuple(event) for event in events] == [("failed", expected[0][1], 0)]


# -- one fixture per preflight refusal code ---------------------------------

def _empty_scope(conn, tmp_path) -> Refusal:
    scenario = Scenario(conn, tmp_path)
    request = scenario.add()
    # Plex no longer holds the movie, and the store knows no file for it.
    conn.execute("UPDATE media_items SET file_path = NULL")
    conn.commit()
    return Refusal(scenario, request, "empty_scope")


def _failed_stat(conn, tmp_path) -> Refusal:
    scenario = Scenario(conn, tmp_path)
    request = scenario.add()

    def stat(path):
        raise PermissionError("unreadable before deletion")

    return Refusal(scenario, request, "files_unknown", {"stat": stat})


def _never_seen_file(conn, tmp_path) -> Refusal:
    scenario = Scenario(conn, tmp_path, unit=Unit.SERIES)
    request = scenario.add()
    # Strict per file (#39): one file no attempt ever saw refuses the scope.
    scenario.files["item-1-s1e1"].unlink()
    return Refusal(scenario, request, "files_unknown")


def _missing_season(conn, tmp_path) -> Refusal:
    scenario = Scenario(conn, tmp_path, unit=Unit.SEASONS)
    request = scenario.add(seasons=(1,))
    conn.execute("DELETE FROM media_items WHERE plex_rating_key = 'item-1-s1'")
    conn.commit()
    return Refusal(scenario, request, "seasons_missing")


class _LaterUnit(str, Enum):
    """A unit value this build does not know, standing in for a future one."""

    VERSION = "version"


def _unknown_unit(conn, tmp_path) -> Refusal:
    scenario = Scenario(conn, tmp_path, unit=Unit.SERIES, sonarr=True, radarr=True)
    request = scenario.add()
    read = scenario.engine._request_by_id
    scenario.engine._request_by_id = lambda identifier: replace(
        read(identifier), unit=_LaterUnit.VERSION)
    return Refusal(scenario, request, "unsupported_scope")


def _other_curated_row(conn, library, *, column=None, value=None, file_path=None) -> None:
    """A second curated row that still depends on this removal (#136)."""
    other = seed_item(conn, library, "item-other", "Other copy")
    if column is not None:
        conn.execute(f"UPDATE media_items SET {column} = ? WHERE id = ?", (value, other))
    if file_path is not None:
        conn.execute("UPDATE media_items SET file_path = ? WHERE id = ?", (file_path, other))
    conn.commit()


def _shared_arr_entry(conn, tmp_path) -> Refusal:
    scenario = Scenario(conn, tmp_path, radarr=True)
    request = scenario.add()
    _other_curated_row(conn, scenario.library, column="radarr_id", value=1)
    return Refusal(scenario, request, "shared_arr_entry")


def _shared_file(conn, tmp_path) -> Refusal:
    scenario = Scenario(conn, tmp_path, radarr=True)
    request = scenario.add()
    _other_curated_row(conn, scenario.library, file_path=str(scenario.files["item-1"]))
    return Refusal(scenario, request, "shared_file")


def _radarr_identity(conn, tmp_path) -> Refusal:
    scenario = Scenario(conn, tmp_path, radarr=True)
    request = scenario.add(linked=False)
    return Refusal(scenario, request, "radarr_identity")


def _sonarr_identity(conn, tmp_path) -> Refusal:
    scenario = Scenario(conn, tmp_path, unit=Unit.SERIES, sonarr=True)
    request = scenario.add(linked=False)
    return Refusal(scenario, request, "sonarr_identity")


def _plex_refused(conn, tmp_path) -> Refusal:
    scenario = Scenario(conn, tmp_path)
    request = scenario.add()
    scenario.plex.fail_always("/library/metadata/item-1", 403)
    return Refusal(scenario, request, "plex_refused")


def _plex_auth(conn, tmp_path) -> Refusal:
    scenario = Scenario(conn, tmp_path)
    request = scenario.add()
    scenario.plex.required_token = "rejected-token"
    return Refusal(scenario, request, "plex_auth")


def _plex_unavailable(conn, tmp_path) -> Refusal:
    scenario = Scenario(conn, tmp_path)
    request = scenario.add()
    scenario.plex.fail_always("/library/metadata/item-1", 503)
    return Refusal(scenario, request, "plex_unavailable")


def _plex_multi_version(conn, tmp_path) -> Refusal:
    scenario = Scenario(conn, tmp_path)
    request = scenario.add()
    scenario.plex.metadata["item-1"] = multi_version_item(
        "item-1", "Title 1", "/data/movie-4k.mkv", "/data/movie-1080p.mkv")
    return Refusal(scenario, request, "plex_multi_version")


def _files_present(conn, tmp_path) -> Refusal:
    scenario = Scenario(conn, tmp_path)
    request = scenario.add()
    # An item Plex no longer knows: the files on disk decide, and they are
    # there, so nothing would be sent and nothing may be claimed.
    scenario.plex.metadata.clear()
    return Refusal(scenario, request, "files_present")


CASES = {
    "empty_scope": _empty_scope,
    "failed_stat": _failed_stat,
    "never_seen_file": _never_seen_file,
    "missing_season": _missing_season,
    "unknown_unit": _unknown_unit,
    "shared_arr_entry": _shared_arr_entry,
    "shared_file": _shared_file,
    "radarr_identity": _radarr_identity,
    "sonarr_identity": _sonarr_identity,
    "plex_refused": _plex_refused,
    "plex_auth": _plex_auth,
    "plex_unavailable": _plex_unavailable,
    "plex_multi_version": _plex_multi_version,
    "files_present": _files_present,
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_preview_and_the_real_run_refuse_the_same_input_identically(
        conn, tmp_path, case):
    refusal = CASES[case](conn, tmp_path)
    assert_refusal_parity(refusal.scenario, refusal.request, refusal.code,
                          options=refusal.options)


def test_an_unreadable_media_root_refuses_in_both_modes(conn, tmp_path):
    # #39: the marked files live under a media root that cannot be read, so
    # the gate refuses before any request. The chmod is what makes the
    # directory unreadable, not the missing files (every file is present).
    scenario = Scenario(conn, tmp_path, radarr=True, sonarr=True)
    request = scenario.add()
    before = dict(scenario.row(request))
    tmp_path.chmod(0o300)
    try:
        scenario.engine.settings = replace(scenario.settings, dry_run=True)
        with scenario.servers() as (executor, plex, radarr, sonarr):
            preview = executor.run_deletions(passed_ids=scenario.passed_ids)
            preview_requests = _requests((plex, radarr, sonarr))
        assert [(outcome.status, outcome.error) for outcome in preview.outcomes] == [
            ("failed", "removal.failed.files_unknown")]
        assert not [r for r in preview_requests if r["method"] in WRITES]
        assert dict(scenario.row(request)) == before
        scenario.engine.settings = scenario.settings
        with scenario.servers() as (executor, plex, radarr, sonarr):
            real = executor.run_deletions(passed_ids=scenario.passed_ids)
            real_requests = _requests((plex, radarr, sonarr))
    finally:
        tmp_path.chmod(0o700)
    assert [(outcome.status, outcome.error) for outcome in real.outcomes] == [
        ("failed", "removal.failed.files_unknown")]
    assert not [r for r in real_requests if r["method"] in WRITES]
    assert all(path.exists() for path in scenario.files.values())
    row = scenario.row(request)
    assert (row["state"], row["last_error"]) == (
        "removal_failed", "removal.failed.files_unknown")


# -- the version branch refuses the same way in both modes -------------------

def assert_version_refusal_parity(world: World, request, code: str) -> None:
    """The one-file branch (#133) decides both modes with one flag."""
    expected = [("failed", f"removal.failed.{code}")]
    before_db = tuple(world.conn.iterdump())
    before_files = _files_on_disk(world.root)

    world.engine.settings = replace(world.settings, dry_run=True)
    with world.executor() as (executor, plex, radarr):
        preview = executor.run_deletions(passed_ids=world.passed)
        preview_requests = _requests((plex, radarr))
    assert [(outcome.status, outcome.error) for outcome in preview.outcomes] == expected
    assert not [r for r in preview_requests if r["method"] in WRITES]
    assert tuple(world.conn.iterdump()) == before_db

    world.engine.settings = world.settings
    report = world.run()
    assert [(outcome.status, outcome.error) for outcome in report.outcomes] == expected
    assert world.plex_deletes == [] and world.radarr_writes == []
    assert _files_on_disk(world.root) == before_files
    row = world.row(request)
    assert (row["state"], row["last_error"], row["deleted_at"]) == (
        "removal_failed", expected[0][1], None)


def test_a_file_radarr_manages_is_refused_in_both_modes(conn, tmp_path):
    world = World(conn, tmp_path, radarr=True, managed="1080")
    request = world.mark_hd()
    assert_version_refusal_parity(world, request, "radarr_managed_version")


def test_a_kept_version_already_missing_is_refused_in_both_modes(conn, tmp_path):
    world = World(conn, tmp_path)
    request = world.mark_hd()
    world.four_k.unlink()
    assert_version_refusal_parity(world, request, "kept_version_missing")


def test_a_version_plex_no_longer_holds_is_refused_in_both_modes(conn, tmp_path):
    world = World(conn, tmp_path)
    request = world.mark_hd()
    world.plex.metadata["11"]["Media"][1]["Part"][0]["file"] = "/data/Heat other.mkv"
    assert_version_refusal_parity(world, request, "plex_version_changed")


def test_a_stacked_version_is_refused_in_both_modes(conn, tmp_path):
    world = World(conn, tmp_path)
    request = world.mark_hd()
    world.plex.metadata["11"]["Media"][1]["Part"].append(
        {"id": 3, "file": "/data/Heat 1080p part 2.mkv", "size": 5})
    assert_version_refusal_parity(world, request, "plex_version_parts")


# -- S6: only a request the final check passed may be executed ---------------

def test_a_never_rechecked_request_is_never_executed(conn, tmp_path, caplog):
    # Mutation D (adding ``marked`` to the real run's allowlist) was only
    # caught by the retry tests. The final check is what authorises a
    # deletion: a request still ``marked`` is skipped, silently and
    # completely. The claim alone would not stop it early enough to be
    # harmless: nothing about the scope may even be read, and no attempt
    # may start, so the injection and the log record both fail the test.
    caplog.set_level(logging.INFO)
    scenario = Scenario(conn, tmp_path, radarr=True, sonarr=True)
    request = scenario.add()
    scenario.passed_ids = [request.id]
    conn.execute("UPDATE removal_requests SET state = 'marked' WHERE id = ?", (request.id,))
    conn.commit()
    before_db = tuple(conn.iterdump())

    def stat(path):
        raise AssertionError(f"a marked request must not be preflighted: {path}")

    with scenario.servers(stat=stat) as (executor, plex, radarr, sonarr):
        report = executor.run_deletions(passed_ids=scenario.passed_ids)
        requests = _requests((plex, radarr, sonarr))

    assert report.outcomes == ()
    assert requests == []
    assert [r for r in caplog.records if r.message == "removal_deletion_started"] == []
    assert tuple(conn.iterdump()) == before_db
    assert all(path.exists() for path in scenario.files.values())
    assert scenario.row(request)["state"] == "marked"


def test_the_preview_still_reports_a_never_rechecked_request(conn, tmp_path):
    # The deliberate difference: the preview answers for the Leaving soon
    # screen before the final check runs, and stores nothing, so a marked
    # request may be previewed. The real run above may never execute it.
    scenario = Scenario(conn, tmp_path, dry_run=True)
    request = scenario.add()
    scenario.passed_ids = [request.id]
    conn.execute("UPDATE removal_requests SET state = 'marked' WHERE id = ?", (request.id,))
    conn.commit()
    before_db = tuple(conn.iterdump())

    report = scenario.run()

    assert [(outcome.request.id, outcome.status) for outcome in report.outcomes] == [
        (request.id, "would_delete")]
    assert scenario.plex_deletes == [] and scenario.arr_writes == []
    assert tuple(conn.iterdump()) == before_db
