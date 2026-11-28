"""#162 follow-up: the scores the library listing does not carry come from the
item itself.

Owner, after a fresh scan on 0.53.0: the movie card showed "IMDb 7.3" but no
second score, and the series showed no score at all. The owner then chose
IMDb and TMDB, without Rotten Tomatoes. A library listing only
carries the score of that library's "Ratings Source" (IMDb for the movies,
The Movie Database for the series), while the item's own metadata carries
every source as ``Rating`` entries. The sync reads an item's metadata once
when its listing lacks a score, keeps what it found, and reads it again only
after 30 days, so a scan does not ask Plex for every item each time.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from fake_plex_server import FakePlexDataset, FakePlexServer, movie, series

from almali_library_curator.db import init_db
from almali_library_curator.plex import PlexClient, PlexSync

EVERY_SOURCE = [
    {"image": "imdb://image.rating", "value": 7.4, "type": "audience"},
    {"image": "rottentomatoes://image.rating.ripe", "value": 8.4, "type": "critic"},
    {"image": "themoviedb://image.rating", "value": 7.9, "type": "audience"},
]


def scores(conn, key):
    row = conn.execute(
        "SELECT imdb_rating, tmdb_rating FROM media_items WHERE plex_rating_key = ?", (key,)
    ).fetchone()
    return tuple(row)


def detail_reads(server):
    return sorted(r["path"] for r in server.requests
                  if r["method"] == "GET" and r["path"].startswith("/library/metadata/")
                  and r["path"].count("/") == 3)


@pytest.fixture()
def dataset() -> FakePlexDataset:
    data = FakePlexDataset()
    data.items["1"] = [
        # The movies library rates with IMDb: the listing has only that score.
        movie("100", "The Conjuring 2", audienceRating=7.3,
              audienceRatingImage="imdb://image.rating"),
        # Both scores already in the listing: nothing more is read.
        movie("101", "Tenet", Rating=EVERY_SOURCE),
    ]
    # The series library rates with The Movie Database.
    data.items["2"] = [series("200", "Bridgerton", audienceRating=7.1,
                              audienceRatingImage="themoviedb://image.rating")]
    # What the item's own metadata answers.
    data.metadata["100"] = movie("100", "The Conjuring 2", Rating=EVERY_SOURCE)
    data.metadata["200"] = series("200", "Bridgerton", Rating=[
        {"image": "imdb://image.rating", "value": 7.3, "type": "audience"},
        {"image": "themoviedb://image.rating", "value": 7.1, "type": "audience"},
    ])
    return data


@pytest.fixture()
def db(tmp_path):
    conn = init_db(tmp_path / "curator.db")
    yield conn
    conn.close()


def sync(db, dataset):
    with FakePlexServer(dataset) as server:
        client = PlexClient(base_url=server.base_url, token="test-token",
                            rate_limit_per_second=1000.0, backoff_seconds=0.0)
        PlexSync(client, db).run()
        return detail_reads(server)


def test_a_missing_score_is_read_from_the_item_and_the_listing_still_wins(db, dataset):
    reads = sync(db, dataset)

    # The listing's own scores stay; the item adds what the listing lacks.
    assert scores(db, "100") == (7.3, 7.9)
    assert scores(db, "200") == (7.3, 7.1)
    assert scores(db, "101") == (7.4, 7.9)
    assert reads == ["/library/metadata/100", "/library/metadata/200"]


def test_the_item_is_not_read_again_on_the_next_scan(db, dataset):
    sync(db, dataset)

    reads = sync(db, dataset)

    assert reads == []
    assert scores(db, "100") == (7.3, 7.9)
    assert scores(db, "200") == (7.3, 7.1)


def test_the_item_is_read_again_after_thirty_days(db, dataset):
    sync(db, dataset)
    old = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
    db.execute("UPDATE media_items SET scores_read_at = ? WHERE plex_rating_key = '100'", (old,))
    db.commit()
    dataset.metadata["100"] = movie("100", "The Conjuring 2", Rating=[
        {"image": "themoviedb://image.rating", "value": 8.0, "type": "audience"}])

    reads = sync(db, dataset)

    assert reads == ["/library/metadata/100"]
    assert scores(db, "100") == (7.3, 8.0)


def test_an_item_plex_cannot_answer_keeps_what_the_listing_gave(db, dataset):
    dataset.fail_always("/library/metadata/100", 500)

    sync(db, dataset)

    assert scores(db, "100") == (7.3, None)
    assert scores(db, "200") == (7.3, 7.1)
