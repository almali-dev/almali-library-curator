"""#236 (AUD-008): the Leaving soon collection reaches every Home.

The spec promises the collection is "promoted to every user's Home". The
engine promotes it right after the collection is ensured, reads first so an
already promoted collection sends no write, and treats a refusing or
unsupported Plex as a warning it retries at the next scan -- never as a
failure of the mark or of the scan. A dry run promotes nothing, like every
other collection write.
"""

from __future__ import annotations

import logging

import pytest

from fake_plex_server import FakePlexDataset, FakePlexServer

from lifecycle_helpers import (
    FakeCollections,
    FrozenClock,
    default_settings,
    make_candidate,
    seed_item,
    seed_library,
)

from almali_library_curator.lifecycle import LifecycleEngine, RemovalState
from almali_library_curator.plex import PlexClient
from almali_library_curator.plex.client import PlexUnavailableError
from almali_library_curator.protection import ProtectionEngine

ENGINE_LOGGER = "almali_library_curator.lifecycle.engine"
TOKEN = "promotion-token-4f7c"
MANAGE = "/hubs/sections/1/manage"
FOUR_K = "/media/Movies/Heat/Heat 2160p.mkv"
HD = "/media/Movies/Heat/Heat 1080p.mkv"


def seed_version(conn, item, position, media_id, path, resolution="1080") -> None:
    """One stored version of a movie (#133), the way a sync writes it."""
    conn.execute(
        "INSERT INTO media_versions (media_item_id, position, plex_media_id, resolution,"
        " size_bytes, file_path) VALUES (?, ?, ?, ?, 10, ?)",
        (item, position, media_id, resolution, path),
    )
    conn.commit()


@pytest.fixture()
def clock():
    return FrozenClock()


@pytest.fixture()
def collections():
    return FakeCollections()


@pytest.fixture()
def settings():
    return default_settings()


def build_engine(conn, settings, clock, collections):
    return LifecycleEngine(
        conn,
        settings=settings,
        clock=clock,
        collections=collections,
        protection=ProtectionEngine(conn, settings=settings),
    )


@pytest.fixture()
def engine(conn, settings, clock, collections):
    return build_engine(conn, settings, clock, collections)


@pytest.fixture()
def movies(conn):
    library_id = seed_library(conn, "1", "Movies")
    first = seed_item(conn, library_id, "11", "Tenet", rating=7.3)
    second = seed_item(conn, library_id, "12", "Heat", rating=7.3)
    return (
        make_candidate(first, "11", "Tenet"),
        make_candidate(second, "12", "Heat"),
    )


def promotion_warnings(caplog) -> list[logging.LogRecord]:
    return [
        record for record in caplog.records
        if record.getMessage() == "removal_collection_promotion_failed"
    ]


def test_a_mark_promotes_the_collection_right_after_it_is_ensured(
    engine, collections, movies
):
    tenet, _heat = movies

    engine.mark_for_removal(tenet)

    collection_key = collections.keys[("1", "Leaving soon")]
    assert collections.promote_calls == [("1", collection_key)]
    assert collections.promoted == {("1", collection_key)}
    assert collections.promote_writes == 1
    # The promotion follows the ensure and precedes the membership writes.
    assert collections.holds("11")


def test_a_second_mark_never_writes_the_promotion_again(
    engine, collections, movies
):
    tenet, heat = movies

    engine.mark_for_removal(tenet)
    engine.mark_for_removal(heat)

    assert len(collections.promote_calls) == 2
    assert collections.promote_writes == 1


def test_a_refused_promotion_is_one_warning_and_the_mark_still_finishes(
    engine, collections, clock, movies, caplog
):
    tenet, _heat = movies
    collections.refuse_promotion = True

    with caplog.at_level(logging.INFO, logger=ENGINE_LOGGER):
        request = engine.mark_for_removal(tenet)

    assert request.state is RemovalState.MARKED
    assert collections.holds("11")
    warnings = promotion_warnings(caplog)
    assert len(warnings) == 1
    assert warnings[0].levelno == logging.WARNING
    assert warnings[0].section_key == "1"
    assert warnings[0].collection_key == collections.keys[("1", "Leaving soon")]
    assert warnings[0].error == "RuntimeError"


def test_the_next_scan_retries_a_refused_promotion(
    engine, collections, clock, movies, caplog
):
    tenet, _heat = movies
    collections.refuse_promotion = True
    with caplog.at_level(logging.INFO, logger=ENGINE_LOGGER):
        engine.mark_for_removal(tenet)
    collections.refuse_promotion = False
    caplog.clear()

    with caplog.at_level(logging.INFO, logger=ENGINE_LOGGER):
        report = engine.run_recheck()

    assert report.errors == ()
    assert collections.promote_writes == 1
    assert collections.promoted == {("1", collections.keys[("1", "Leaving soon")])}
    assert promotion_warnings(caplog) == []


def test_a_scan_whose_promotion_is_still_refused_finishes_anyway(
    engine, collections, clock, movies, caplog
):
    tenet, _heat = movies
    engine.mark_for_removal(tenet)
    collections.refuse_promotion = True
    collections.promoted.clear()
    caplog.clear()

    with caplog.at_level(logging.INFO, logger=ENGINE_LOGGER):
        report = engine.run_recheck()

    assert report.errors == ()
    assert len(promotion_warnings(caplog)) == 1


def test_a_dry_run_promotes_nothing(conn, clock, collections, movies):
    settings = default_settings(dry_run=True)
    engine = build_engine(conn, settings, clock, collections)
    tenet, _heat = movies

    engine.mark_for_removal(tenet)

    assert collections.ensure_calls == []
    assert collections.promote_calls == []
    assert collections.promote_writes == 0


def test_the_real_client_promotes_the_collection_over_the_wire(conn, clock, movies):
    dataset = FakePlexDataset()
    dataset.items["1"] = []
    tenet, _heat = movies
    with FakePlexServer(dataset) as server:
        client = PlexClient(server.base_url, TOKEN, timeout=5.0,
                            rate_limit_per_second=0, max_retries=0,
                            backoff_seconds=0, collection_lock_timeout=5.0)
        engine = build_engine(conn, default_settings(), clock, client)

        engine.mark_for_removal(tenet)

        collection_key = dataset.collections["1"][0]["ratingKey"]
        posts = [
            request for request in server.requests_for(MANAGE)
            if request["method"] == "POST"
        ]
        assert len(posts) == 1
        assert posts[0]["query"]["metadataItemId"] == collection_key
        assert posts[0]["query"]["promotedToRecommended"] == "1"
        assert posts[0]["query"]["promotedToOwnHome"] == "1"
        assert posts[0]["query"]["promotedToSharedHome"] == "1"
        assert dataset.hubs[("1", collection_key)]["promotedToOwnHome"] == 1


def test_a_collection_the_scan_creates_is_promoted_in_that_same_scan(
    conn, clock, movies, caplog
):
    """A failed ensure at mark is finished, and promoted, by the next scan."""
    dataset = FakePlexDataset()
    dataset.items["1"] = []
    tenet, _heat = movies
    dataset.fail_always("/library/sections/1/collections", 503)
    with FakePlexServer(dataset) as server:
        client = PlexClient(server.base_url, TOKEN, timeout=5.0,
                            rate_limit_per_second=0, max_retries=0,
                            backoff_seconds=0, collection_lock_timeout=5.0)
        engine = build_engine(conn, default_settings(), clock, client)

        with pytest.raises(PlexUnavailableError):
            engine.mark_for_removal(tenet)
        assert dataset.hubs == {}

        dataset.always_fail.clear()
        with caplog.at_level(logging.INFO, logger=ENGINE_LOGGER):
            report = engine.run_recheck()

        assert report.errors == ()
        collection_key = dataset.collections["1"][0]["ratingKey"]
        assert dataset.collection_items[collection_key] == {"11"}
        assert dataset.hubs[("1", collection_key)]["promotedToOwnHome"] == 1
        assert promotion_warnings(caplog) == []


def test_a_plex_that_refuses_the_promotion_never_fails_the_scan(
    conn, clock, movies, caplog
):
    dataset = FakePlexDataset()
    dataset.items["1"] = []
    tenet, _heat = movies
    dataset.fail_always(f"POST {MANAGE}", 400)
    with FakePlexServer(dataset) as server:
        client = PlexClient(server.base_url, TOKEN, timeout=5.0,
                            rate_limit_per_second=0, max_retries=0,
                            backoff_seconds=0, collection_lock_timeout=5.0)
        engine = build_engine(conn, default_settings(), clock, client)

        with caplog.at_level(logging.INFO, logger=ENGINE_LOGGER):
            request = engine.mark_for_removal(tenet)

        assert request.state is RemovalState.MARKED
        collection_key = dataset.collections["1"][0]["ratingKey"]
        assert dataset.collection_items[collection_key] == {"11"}
        warnings = promotion_warnings(caplog)
        assert len(warnings) == 1
        assert warnings[0].error == "PlexError"
        logged = caplog.text
        assert TOKEN not in logged

        # The next scan retries it, and a server that answers gets promoted.
        dataset.always_fail.clear()
        caplog.clear()
        with caplog.at_level(logging.INFO, logger=ENGINE_LOGGER):
            report = engine.run_recheck()

        assert report.errors == ()
        assert dataset.hubs[("1", collection_key)]["promotedToRecommended"] == 1
        assert dataset.hubs[("1", collection_key)]["promotedToSharedHome"] == 1
        assert promotion_warnings(caplog) == []


def test_a_version_only_backlog_never_ensures_or_promotes_the_collection(
    conn, clock
):
    """A VERSION request never enters the collection (D5), so the scan's
    promotion retry touches neither the collection nor the hub (#236).

    The section's only open request is one version of one movie: the retry
    must not create the collection, must not read the hub and must not
    promote, because a version removal leaves the item in place.
    """
    dataset = FakePlexDataset()
    dataset.items["1"] = []
    with FakePlexServer(dataset) as server:
        client = PlexClient(server.base_url, TOKEN, timeout=5.0,
                            rate_limit_per_second=0, max_retries=0,
                            backoff_seconds=0, collection_lock_timeout=5.0)
        engine = build_engine(conn, default_settings(), clock, client)
        library = seed_library(conn, "1", "Movies")
        item = seed_item(conn, library, "11", "Heat")
        seed_version(conn, item, 0, 501, FOUR_K, "4k")
        seed_version(conn, item, 1, 502, HD)
        engine.mark_version_for_removal(item, 502, HD, marked_by="owner")
        # The mark of a version never touches the collection either.
        assert server.requests_for("/library/sections/1/collections") == []
        assert server.requests_for(MANAGE) == []
        clock.advance(days=15)

        report = engine.run_recheck()

        assert report.errors == ()
        assert server.requests_for("/library/sections/1/collections") == []
        assert server.requests_for(MANAGE) == []
        assert dataset.collections == {}
        assert dataset.hubs == {}
