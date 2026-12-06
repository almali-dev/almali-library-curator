"""AUD-009 (#236): a keep on any part of a series guards the whole series.

Marking and the final re-check both ask the protection engine, so keeping
one season refuses marking another and cancels an open removal of any unit
of that series exactly the way a kept unit already did.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from lifecycle_helpers import (
    FakeCollections,
    FrozenClock,
    default_settings,
    make_candidate,
    seed_episode,
    seed_item,
    seed_library,
)

from almali_library_curator.detection.models import Unit
from almali_library_curator.i18n import translate
from almali_library_curator.lifecycle import LifecycleEngine, ProtectedItemError, RemovalState
from almali_library_curator.protection import ProtectionEngine

MARKED_AT = datetime(2026, 10, 20, 12, 0, tzinfo=timezone.utc)


@pytest.fixture()
def clock():
    return FrozenClock(MARKED_AT)


@pytest.fixture()
def collections():
    return FakeCollections()


@pytest.fixture()
def protection(conn):
    return ProtectionEngine(conn, settings=default_settings())


@pytest.fixture()
def engine(conn, clock, collections, protection):
    return LifecycleEngine(
        conn,
        settings=default_settings(),
        clock=clock,
        collections=collections,
        protection=protection,
    )


@pytest.fixture()
def units(conn):
    library_id = seed_library(conn, "2", "Shows", section_type="show")
    series_id = seed_item(conn, library_id, "21", "Lost in Space", item_type="series")
    seed_episode(conn, "21", 1, 1)
    seed_episode(conn, "21", 2, 1)
    return (
        make_candidate(series_id, "21", "Lost in Space", unit=Unit.SERIES),
        make_candidate(series_id, "21", "Lost in Space S1", unit=Unit.SEASONS, seasons=(1,)),
        make_candidate(series_id, "21", "Lost in Space S2", unit=Unit.SEASONS, seasons=(2,)),
        make_candidate(
            series_id, "21", "Lost in Space S1–S2", unit=Unit.SEASONS, seasons=(1, 2)
        ),
    )


def test_keeping_a_season_blocks_marking_another_season(conn, engine, protection, units):
    series, season_one, season_two, _ = units
    protection.keep_forever(season_one)

    for candidate in (season_two, series):
        with pytest.raises(ProtectedItemError):
            engine.mark_for_removal(candidate)
    assert conn.execute("SELECT COUNT(*) FROM removal_requests").fetchone()[0] == 0


def test_keeping_the_series_blocks_marking_its_seasons(conn, engine, protection, units):
    series, season_one, season_two, seasons_1_2 = units
    protection.keep_forever(series)

    for candidate in (season_one, season_two, seasons_1_2):
        with pytest.raises(ProtectedItemError):
            engine.mark_for_removal(candidate)


def test_a_marked_season_whose_series_gets_kept_is_cancelled_at_the_final_recheck(
    conn, engine, protection, clock, collections, units
):
    """The open removal is cancelled, not passed to deletion."""
    _, season_one, season_two, _ = units
    request = engine.mark_for_removal(season_one, grace_days=3)
    protection.keep_forever(season_two)
    clock.advance(days=11)

    report = engine.run_recheck()

    assert report.passed == ()
    (cancelled,) = report.cancelled
    assert cancelled.request.id == request.id
    assert cancelled.exit_code.value == "protected"
    assert cancelled.cancel_reason == translate("removal.cancel.protected", "en")
    stored = conn.execute(
        "SELECT state FROM removal_requests WHERE id = ?", (request.id,)
    ).fetchone()
    assert stored["state"] == RemovalState.CANCELLED.value
    # The item leaves the Leaving soon collection, as a kept unit always did.
    assert not collections.holds("21")


def test_a_marked_series_whose_season_gets_kept_is_cancelled_at_the_final_recheck(
    conn, engine, protection, clock, units
):
    series, _, season_two, _ = units
    engine.mark_for_removal(series, grace_days=3)
    protection.keep_forever(season_two)
    clock.advance(days=11)

    report = engine.run_recheck()

    assert report.passed == ()
    (cancelled,) = report.cancelled
    assert cancelled.exit_code.value == "protected"
