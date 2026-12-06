"""S6 (#236): a client that meets a stalled upstream gives up within its bound.

The fakes of the other test packages model answers -- 401, 404, a redirect, an
error status -- so the fail-fast paths were only checked through their own
configuration. This one accepts the connection and sends nothing at all: the
call can only end in a read timeout, which is the failure the fail-fast code
was written for.
"""

from __future__ import annotations

from pathlib import Path
import sys
import time

import pytest
import requests

FAKES = Path(__file__).resolve().parents[1] / "fakes"
if str(FAKES) not in sys.path:
    sys.path.insert(0, str(FAKES))

from stalling import StallingServer  # noqa: E402

from almali_library_curator.plex.client import PlexClient, PlexUnavailableError  # noqa: E402

# The timeout each case asks for, and the room a loaded runner may add to it.
TIMEOUT = 0.25
BOUND_SECONDS = 2.0


def test_the_stalled_endpoint_accepts_the_connection_and_never_answers():
    """The fake itself: a connected socket that stays silent, not a refusal."""
    with StallingServer() as server:
        started = time.monotonic()
        with pytest.raises(requests.exceptions.ReadTimeout):
            requests.get(f"{server.base_url}/library/sections", timeout=TIMEOUT)
        elapsed = time.monotonic() - started
        assert server.requests == ["/library/sections"]
    assert elapsed < BOUND_SECONDS, elapsed


def test_the_client_times_out_within_its_own_bound():
    """A read of a stalled Plex costs one timeout, then the client's error."""
    with StallingServer() as server:
        client = PlexClient(
            server.base_url, "stalled-token", timeout=TIMEOUT,
            rate_limit_per_second=0, max_retries=0, backoff_seconds=0,
        )
        started = time.monotonic()
        with pytest.raises(PlexUnavailableError):
            client.sections()
        elapsed = time.monotonic() - started
        assert server.requests == ["/library/sections"]
    assert elapsed < BOUND_SECONDS, elapsed


def test_a_poster_fetch_never_waits_past_its_shortened_bound():
    """The fail-fast image path: its own timeout wins over the client's, one try."""
    with StallingServer() as server:
        client = PlexClient(
            server.base_url, "stalled-token", timeout=30.0,
            rate_limit_per_second=0, max_retries=3, backoff_seconds=0,
        )
        started = time.monotonic()
        with pytest.raises(PlexUnavailableError):
            client.image("/library/metadata/11/thumb/0", timeout=TIMEOUT)
        elapsed = time.monotonic() - started
        assert server.requests == ["/library/metadata/11/thumb/0"]
    assert elapsed < BOUND_SECONDS, elapsed
