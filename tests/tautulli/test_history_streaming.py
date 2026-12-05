"""#236: the Tautulli history is handed to the caller page by page.

A large server can hold millions of plays. Collecting every page into one
list of entries puts all of them in the process that also serves the UI, so
the client also offers a page consumer: each page is delivered while the
next one is still being read, and the client keeps none of them.
"""

from __future__ import annotations

from fake_tautulli_server import (
    FakeTautulliDataset,
    FakeTautulliServer,
    history_row,
)
from almali_library_curator.tautulli import TautulliClient

API_KEY = "test-api-key"


def _history(count: int) -> list[dict]:
    return [
        history_row(row_id=index, rating_key=100 + index, user_id=1, user="Marc")
        for index in range(count)
    ]


def _client(server: FakeTautulliServer, **overrides) -> TautulliClient:
    options = {
        "base_url": server.base_url,
        "api_key": API_KEY,
        "rate_limit_per_second": 1000.0,
        "backoff_seconds": 0.0,
    }
    options.update(overrides)
    return TautulliClient(**options)


def test_every_page_reaches_the_consumer_and_no_list_is_returned():
    dataset = FakeTautulliDataset(api_key=API_KEY)
    dataset.history = _history(5)

    with FakeTautulliServer(dataset) as server:
        pages: list[list] = []
        result = _client(server, page_size=2).history(on_page=pages.append)

    assert result is None
    assert [[entry.rating_key for entry in page] for page in pages] == [
        [100, 101],
        [102, 103],
        [104],
    ]


def test_a_page_reaches_the_consumer_before_the_next_one_is_requested():
    """Streaming, not collecting: no page waits behind the whole history."""
    dataset = FakeTautulliDataset(api_key=API_KEY)
    dataset.history = _history(5)

    with FakeTautulliServer(dataset) as server:
        seen: list[int] = []

        def count_requests(page: list) -> None:
            seen.append(len(server.requests_for("get_history")))

        _client(server, page_size=2).history(on_page=count_requests)
        calls = len(server.requests_for("get_history"))

    # Page 1 is delivered after the first request and before the second one,
    # and so on: nothing is collected for the caller.
    assert seen == [1, 2, 3]
    assert calls == 3


def test_an_empty_history_reaches_the_consumer_with_no_page():
    dataset = FakeTautulliDataset(api_key=API_KEY)

    with FakeTautulliServer(dataset) as server:
        pages: list[list] = []
        result = _client(server).history(on_page=pages.append)

    assert result is None
    assert pages == []


def test_the_consumer_and_the_filters_exclude_nothing_else():
    """The user and date filters ride along on every page request."""
    dataset = FakeTautulliDataset(api_key=API_KEY)
    dataset.history = _history(3)

    with FakeTautulliServer(dataset) as server:
        pages: list[list] = []
        _client(server, page_size=2).history(
            user_id=1, after="2024-01-01", on_page=pages.append
        )
        bodies = [request["body"] for request in server.requests_for("get_history")]

    assert [len(page) for page in pages] == [2, 1]
    assert all(body["user_id"] == "1" for body in bodies)
    assert all(body["after"] == "2024-01-01" for body in bodies)
