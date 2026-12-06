"""#236 (AUD-008): the Leaving soon collection on Recommended and every Home.

The endpoint and its parameters are the ones python-plexapi uses:
``Collection.visibility()`` reads ``/hubs/sections/{section}/manage`` with
``metadataItemId`` and gets back the managed Hub of one collection (no Hub at
all when the collection is not promoted), and
``ManagedHub.updateVisibility()`` writes ``promotedToRecommended``,
``promotedToOwnHome`` and ``promotedToSharedHome``: a POST to ``manage`` for a
collection that is not promoted yet, a PUT to ``manage/{identifier}`` for one
that is.
"""

from __future__ import annotations

import pytest

from fake_plex_server import FakePlexDataset, FakePlexServer, managed_hub, movie

from almali_library_curator.plex import PlexClient, PlexError, PlexNotFoundError

COLLECTION = "900001"
MANAGE = "/hubs/sections/1/manage"


@pytest.fixture()
def dataset() -> FakePlexDataset:
    data = FakePlexDataset()
    data.items["1"] = [movie("11", "Heat")]
    return data


@pytest.fixture()
def server(dataset):
    with FakePlexServer(dataset) as running:
        yield running


def build_client(server, **overrides) -> PlexClient:
    options = {
        "base_url": server.base_url,
        "token": "test-token",
        "page_size": 100,
        "rate_limit_per_second": 1000.0,
        "backoff_seconds": 0.0,
    }
    options.update(overrides)
    return PlexClient(**options)


def writes(server, path: str = MANAGE) -> list[dict]:
    return [
        request
        for request in server.requests_for(path)
        if request["method"] in ("POST", "PUT")
    ]


def test_the_promotion_sends_all_three_flags_once(server, dataset):
    client = build_client(server)
    collection_key = client.ensure_collection("1", "Leaving soon")

    promoted = client.promote_collection("1", collection_key)

    assert promoted is True
    posts = [request for request in writes(server) if request["method"] == "POST"]
    assert len(posts) == 1
    assert posts[0]["query"] == {
        "metadataItemId": COLLECTION,
        "promotedToRecommended": "1",
        "promotedToOwnHome": "1",
        "promotedToSharedHome": "1",
    }
    hub = dataset.hubs[("1", COLLECTION)]
    assert hub["promotedToRecommended"] == 1
    assert hub["promotedToOwnHome"] == 1
    assert hub["promotedToSharedHome"] == 1


def test_an_unpromoted_collection_reads_as_no_hub(server, dataset):
    client = build_client(server)
    collection_key = client.ensure_collection("1", "Leaving soon")

    assert client.collection_visibility("1", collection_key) == {}
    assert writes(server) == []


def test_an_already_promoted_collection_sends_no_write(server, dataset):
    client = build_client(server)
    collection_key = client.ensure_collection("1", "Leaving soon")
    dataset.hubs[("1", collection_key)] = managed_hub("1", collection_key)

    promoted = client.promote_collection("1", collection_key)

    assert promoted is False
    assert writes(server) == []


def test_a_hub_promoted_only_to_recommended_is_updated_by_its_identifier(
    server, dataset
):
    client = build_client(server)
    collection_key = client.ensure_collection("1", "Leaving soon")
    dataset.hubs[("1", collection_key)] = managed_hub(
        "1", collection_key, recommended=1, home=0, shared=0
    )

    promoted = client.promote_collection("1", collection_key)

    assert promoted is True
    updates = writes(server, f"{MANAGE}/custom.collection.1.{collection_key}")
    assert len(updates) == 1
    assert updates[0]["method"] == "PUT"
    assert updates[0]["query"] == {
        "promotedToRecommended": "1",
        "promotedToOwnHome": "1",
        "promotedToSharedHome": "1",
    }
    hub = dataset.hubs[("1", collection_key)]
    assert (hub["promotedToRecommended"], hub["promotedToOwnHome"],
            hub["promotedToSharedHome"]) == (1, 1, 1)


def test_the_promotion_carries_the_token_in_the_header_only(server, dataset):
    client = build_client(server, token="super-secret-token")
    collection_key = client.ensure_collection("1", "Leaving soon")

    client.promote_collection("1", collection_key)

    for request in server.requests_for(MANAGE):
        assert request["headers"]["X-Plex-Token"] == "super-secret-token"
        assert "super-secret-token" not in request["query"]


def test_promoting_twice_writes_once(server, dataset):
    """The read makes the second call a no-op (#236)."""
    client = build_client(server)
    collection_key = client.ensure_collection("1", "Leaving soon")

    assert client.promote_collection("1", collection_key) is True
    assert client.promote_collection("1", collection_key) is False

    assert len(writes(server)) == 1


def test_a_hub_answering_string_flags_reads_as_promoted(server, dataset):
    """Plex may answer the flags as "1"/"0" instead of booleans (#236)."""
    client = build_client(server)
    collection_key = client.ensure_collection("1", "Leaving soon")
    dataset.hubs[("1", collection_key)] = {
        **managed_hub("1", collection_key),
        "promotedToRecommended": "1",
        "promotedToOwnHome": "1",
        "promotedToSharedHome": "1",
    }

    assert client.promote_collection("1", collection_key) is False
    assert writes(server) == []


def test_a_plex_without_the_endpoint_is_refused_before_any_write(server, dataset):
    client = build_client(server, max_retries=0)
    collection_key = client.ensure_collection("1", "Leaving soon")
    dataset.fail_always(MANAGE, 404)

    with pytest.raises(PlexNotFoundError):
        client.promote_collection("1", collection_key)

    assert writes(server) == []


def test_a_refused_write_is_an_error_after_the_read(server, dataset):
    client = build_client(server, max_retries=0)
    collection_key = client.ensure_collection("1", "Leaving soon")
    dataset.fail_always(f"POST {MANAGE}", 400)

    with pytest.raises(PlexError):
        client.promote_collection("1", collection_key)

    assert [request["method"] for request in server.requests_for(MANAGE)] == [
        "GET", "POST",
    ]
