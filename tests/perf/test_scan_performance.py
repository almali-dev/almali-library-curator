"""T15 S3: a full scan of a 5,000-movie / 300-series library takes under 5 minutes.

The 1.0.0 roadmap gate (docs/ROADMAP.md) asks for a scan of 5,000 movies and
300 series in under five minutes. This harness builds that library on the
fake Plex Media Server, over real HTTP, and runs the app's own scan path:
``ScanRunner(settings).run("manual")`` with the production defaults (dry
run, the default Plex rate limit and page size, every step of the pipeline).

It is the cold first scan, the slowest one: the listings carry only the IMDb
score (one library's Ratings Source, as a live server answers), so the sync
also reads each item's metadata for its TMDB score, up to its per-sync cap.

Opt-in, so the default suite stays fast: set ``ALC_PERF_TESTS=1``.
"""

from __future__ import annotations

import os
import time

import pytest

from fake_plex_server import (
    FakePlexDataset,
    FakePlexServer,
    episode,
    history_entry,
    movie,
    season,
    series,
)

from almali_library_curator.config import Settings, save_settings
from almali_library_curator.db import init_db

pytestmark = [
    pytest.mark.perf,
    pytest.mark.skipif(os.environ.get("ALC_PERF_TESTS") != "1",
                       reason="opt-in performance harness: set ALC_PERF_TESTS=1"),
]

MOVIES = 5_000
SERIES = 300
BUDGET_SECONDS = 300.0

IMDB = "imdb://image.rating"
TMDB = "themoviedb://image.rating"
ADDED_AT = 1_600_000_000  # 2020-09-13
DAY = 86_400


def _scores(number: int) -> tuple[list[dict], list[dict]]:
    """The listing's scores (IMDb only) and the item metadata's (both)."""
    imdb = {"image": IMDB, "value": round(5.0 + (number % 40) / 10, 1), "type": "audience"}
    tmdb = {"image": TMDB, "value": round(5.5 + (number % 35) / 10, 1), "type": "audience"}
    return [imdb], [imdb, tmdb]


def build_library(movies: int = MOVIES, shows: int = SERIES) -> FakePlexDataset:
    """A deterministic library: ``movies`` movies, ``shows`` series with seasons
    and episodes, four accounts and a play history over most of it."""
    data = FakePlexDataset()
    data.accounts = [{"id": number, "name": f"Account {number}"} for number in range(1, 5)]
    history: list[dict] = []

    for number in range(movies):
        key = str(100_000 + number)
        listed, full = _scores(number)
        entry = movie(key, f"Movie {number:05d}", year=1970 + number % 55,
                      addedAt=ADDED_AT + number * 3_600, rating=6.5,
                      Rating=listed, Guid=[{"id": f"imdb://tt{1_000_000 + number}"}])
        data.items["1"].append(entry)
        data.metadata[key] = {**entry, "Rating": full}
        # Three movies in five were watched, by one or two accounts.
        if number % 5 < 3:
            for account in range(1, 2 + number % 2):
                history.append(history_entry(
                    key, account, ADDED_AT + (number % 900) * DAY, 6_000_000, 6_000_000))

    next_key = 300_000
    for number in range(shows):
        series_key = str(200_000 + number)
        season_count = 1 + number % 8
        episodes_per_season = 6 + number % 7
        leaves = season_count * episodes_per_season
        listed, full = _scores(number)
        entry = series(series_key, f"Series {number:03d}", year=1990 + number % 35,
                       addedAt=ADDED_AT + number * 7_200, rating=7.0, Rating=listed,
                       Guid=[{"id": f"tvdb://{70_000 + number}"}],
                       leafCount=leaves, viewedLeafCount=leaves // 2,
                       childCount=season_count, viewedChildCount=season_count // 2)
        data.items["2"].append(entry)
        data.metadata[series_key] = {**entry, "Rating": full}
        seasons = []
        for season_number in range(1, season_count + 1):
            season_key = str(next_key)
            next_key += 1
            seasons.append(season(season_key, series_key, season_number,
                                  leafCount=episodes_per_season,
                                  viewedLeafCount=episodes_per_season // 2))
            episodes = []
            for episode_number in range(1, episodes_per_season + 1):
                episode_key = str(next_key)
                next_key += 1
                episodes.append(episode(episode_key, series_key, season_key, episode_number))
                # The first half of every season was watched by one account.
                if episode_number <= episodes_per_season // 2:
                    history.append(history_entry(
                        episode_key, 1 + number % 4,
                        ADDED_AT + (number % 900 + episode_number) * DAY,
                        2_700_000, 2_700_000, type="episode",
                        grandparentRatingKey=series_key, parentRatingKey=season_key))
            data.children[season_key] = episodes
        data.children[series_key] = seasons

    data.history = history
    return data


@pytest.fixture()
def clean_environment(monkeypatch):
    """Only the fake server: no host ALC_* setting may add a service or change a default."""
    for name in list(os.environ):
        if name.startswith("ALC_") and name not in (
                "ALC_AUTH_USER", "ALC_AUTH_PASSWORD", "ALC_PERF_TESTS"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("ALC_PLEX_TOKEN", "perf-test-token")


def test_a_full_scan_of_5000_movies_and_300_series_takes_under_five_minutes(
        tmp_path, clean_environment):
    from almali_library_curator.scan import ScanRunner

    data = build_library()
    seasons = sum(len(data.children[item["ratingKey"]]) for item in data.items["2"])
    episodes = sum(len(children) for children in data.children.values()) - seasons
    assert (len(data.items["1"]), len(data.items["2"])) == (MOVIES, SERIES)

    with FakePlexServer(data) as server:
        settings = Settings(config_dir=tmp_path, scheduler_enabled=False,
                            plex_base_url=server.base_url)
        save_settings(settings)
        init_db(settings.database_path).close()

        started = time.perf_counter()
        report = ScanRunner(settings).run("manual")
        elapsed = time.perf_counter() - started
        requests = len(server.requests)

    sync = report.steps["sync"]["counts"]
    statuses = {name: step["status"] for name, step in report.steps.items()}
    print(f"\nT15 perf: {MOVIES} movies, {SERIES} series, {seasons} seasons, "
          f"{episodes} episodes, {len(data.history)} plays; {requests} Plex requests; "
          f"{report.candidates_found} candidates; "
          f"scan {elapsed:.1f} s (budget {BUDGET_SECONDS:.0f} s); steps {statuses}")
    assert report.status == "finished", report.error
    assert sync["media_items"] == MOVIES + SERIES + seasons
    assert sync["episodes"] == episodes
    assert all(step["status"] in ("finished", "skipped") for step in report.steps.values())
    assert elapsed < BUDGET_SECONDS
