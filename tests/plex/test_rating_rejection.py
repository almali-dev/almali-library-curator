"""#192 R3-4: a score Plex sends is stored only when it really is a score.

Owner, verbatim: "3. rebutjar-la". Plex measures a score in 0-10, and a score
is a finite number. A payload may carry something else: a non-finite number
(``nan``, ``inf``), a number outside the range, or text ("N/A", an empty
string). None of those is a rating: the payload models read it as no rating
(so a section read never aborts on it), and the sync stores no number and no
source, exactly as for a missing rating. The card then shows no score and the
score order puts the row with the unknowns.

The refusal is reported at debug — the payload model names the field it came
from, and the sync names the item and source of a value it had to refuse
itself — never as a warning per scan.
"""

from __future__ import annotations

import logging

import pytest

from fake_plex_server import FakePlexDataset, FakePlexServer, movie

from almali_library_curator.db import init_db
from almali_library_curator.plex import PlexClient, PlexSync
from almali_library_curator.plex.models import PlexMetadata, PlexRating
from almali_library_curator.plex.sync import plex_rating, plex_scores

INFINITY = float("inf")


def stored(conn, key):
    row = conn.execute(
        "SELECT rating, rating_source, imdb_rating, tmdb_rating FROM media_items"
        " WHERE plex_rating_key = ?", (key,)).fetchone()
    return tuple(row)


def run_sync(data, conn, rating_source="critic"):
    with FakePlexServer(data) as server:
        client = PlexClient(base_url=server.base_url, token="test-token",
                            page_size=100, rate_limit_per_second=1000.0,
                            backoff_seconds=0.0)
        PlexSync(client, conn, rating_source=rating_source).run()


@pytest.fixture()
def conn(tmp_path):
    connection = init_db(tmp_path / "curator.db")
    yield connection
    connection.close()


# -- the Plex number the sync stores, and its source --------------------------

def test_a_non_finite_critic_rating_is_stored_as_no_rating(conn):
    data = FakePlexDataset()
    data.items["1"] = [movie("100", "Infinite", rating=INFINITY)]

    run_sync(data, conn)

    assert stored(conn, "100")[0:2] == (None, None)


def test_a_nan_rating_is_stored_as_no_rating(conn):
    data = FakePlexDataset()
    data.items["1"] = [movie("100", "Not a number", rating=float("nan"))]

    run_sync(data, conn)

    assert stored(conn, "100")[0:2] == (None, None)


def test_a_rating_above_the_scale_is_stored_as_no_rating(conn):
    data = FakePlexDataset()
    data.items["1"] = [movie("100", "Out of range", rating=11.0)]

    run_sync(data, conn)

    assert stored(conn, "100")[0:2] == (None, None)


def test_a_negative_rating_is_stored_as_no_rating(conn):
    data = FakePlexDataset()
    data.items["1"] = [movie("100", "Below the scale", rating=-1.0)]

    run_sync(data, conn)

    assert stored(conn, "100")[0:2] == (None, None)


def test_a_number_on_the_scale_is_stored_with_its_source(conn):
    data = FakePlexDataset()
    data.items["1"] = [movie("100", "Fine", rating=7.3)]

    run_sync(data, conn)

    assert stored(conn, "100")[0:2] == (7.3, "plex")


def test_the_audience_rating_is_rejected_too(conn):
    data = FakePlexDataset()
    data.items["1"] = [movie("100", "Infinite audience", rating=None,
                             audienceRating=INFINITY)]

    run_sync(data, conn, rating_source="audience")

    assert stored(conn, "100")[0:2] == (None, None)


def test_highest_keeps_the_one_number_on_the_scale(conn):
    data = FakePlexDataset()
    data.items["1"] = [movie("100", "One bad one good", rating=11.0,
                             audienceRating=8.1)]

    run_sync(data, conn, rating_source="highest")

    assert stored(conn, "100")[0:2] == (8.1, "plex_audience")


def test_the_audience_number_on_the_scale_is_stored(conn):
    data = FakePlexDataset()
    data.items["1"] = [movie("100", "Audience", rating=None, audienceRating=8.1)]

    run_sync(data, conn, rating_source="audience")

    assert stored(conn, "100")[0:2] == (8.1, "plex_audience")


# -- the two scores Plex sends for IMDb and TMDB ------------------------------

def test_a_non_finite_imdb_score_is_stored_as_no_score(conn):
    data = FakePlexDataset()
    data.items["1"] = [movie("100", "Infinite IMDb", rating=7.0, Rating=[
        {"image": "imdb://image.rating", "value": INFINITY, "type": "audience"}])]

    run_sync(data, conn)

    assert stored(conn, "100")[2:] == (None, None)


def test_a_tmdb_score_above_the_scale_is_stored_as_no_score(conn):
    data = FakePlexDataset()
    data.items["1"] = [movie("100", "Out of range TMDB", rating=7.0, Rating=[
        {"image": "themoviedb://image.rating", "value": 11.0, "type": "audience"}])]

    run_sync(data, conn)

    assert stored(conn, "100")[2:] == (None, None)


def test_a_negative_imdb_score_from_the_attributes_is_stored_as_no_score(conn):
    data = FakePlexDataset()
    data.items["1"] = [movie("100", "Below the scale", rating=7.0,
                             audienceRating=-0.5,
                             audienceRatingImage="imdb://image.rating")]

    run_sync(data, conn)

    assert stored(conn, "100")[2:] == (None, None)


def test_the_scores_on_the_scale_are_stored_as_before(conn):
    data = FakePlexDataset()
    data.items["1"] = [movie("100", "Fine", rating=7.0, Rating=[
        {"image": "imdb://image.rating", "value": 7.3, "type": "audience"},
        {"image": "themoviedb://image.rating", "value": 7.2, "type": "audience"}])]

    run_sync(data, conn)

    assert stored(conn, "100")[2:] == (7.3, 7.2)


# -- what the models never let through, read defensively ----------------------

@pytest.mark.parametrize("value, expected", [
    ("N/A", None), ("", None), ("  ", None), ("unrated", None),
    ("nan", None), ("inf", None), ("11", None), ("-1", None),
    (None, None), ("8.4", 8.4), (7.3, 7.3), (0, 0.0), (10, 10.0),
])
def test_the_payload_reads_a_rating_that_is_not_a_score_as_no_score(value, expected):
    """A section read never aborts on a rating it cannot believe (#192 R3-4).

    Owner: "3. rebutjar-la". The value is no rating: the item is stored
    without one, exactly as for a missing rating, so the scan finishes.
    """
    item = PlexMetadata.model_validate({"ratingKey": "100", "rating": value,
                                        "audienceRating": value,
                                        "Rating": [{"image": "imdb://image.rating",
                                                    "value": value}]})

    assert item.rating == expected
    assert item.audienceRating == expected
    assert item.Rating[0].value == expected


def test_a_text_rating_does_not_abort_the_section_read(conn):
    data = FakePlexDataset()
    data.items["1"] = [
        movie("100", "Not a number", rating="N/A"),
        movie("101", "Blank", rating=""),
        movie("102", "Above the scale", rating="12"),
        movie("103", "On the scale", rating="7.3"),
    ]

    run_sync(data, conn)

    assert stored(conn, "100")[0:2] == (None, None)
    assert stored(conn, "101")[0:2] == (None, None)
    assert stored(conn, "102")[0:2] == (None, None)
    assert stored(conn, "103")[0:2] == (7.3, "plex")


def test_a_text_score_does_not_abort_the_section_read(conn):
    data = FakePlexDataset()
    data.items["1"] = [movie("100", "Text scores", rating=7.0, Rating=[
        {"image": "imdb://image.rating", "value": "N/A"},
        {"image": "themoviedb://image.rating", "value": ""}])]

    run_sync(data, conn)

    assert stored(conn, "100") == (7.0, "plex", None, None)


@pytest.mark.parametrize("value", ["N/A", "", "  ", "unrated", "nan", "inf"])
def test_a_text_rating_is_rejected_by_the_reader(value):
    # Plex's own payload validation already refuses text, so the value can
    # only arrive through a payload the models did not build (a stored row an
    # earlier version wrote, or an unvalidated entry): the reader still says
    # no rating instead of storing text or failing on it.
    item = PlexMetadata.model_construct(ratingKey="100", rating=value,
                                        audienceRating=value,
                                        Rating=[PlexRating.model_construct(
                                            image="imdb://image.rating", value=value)])

    assert plex_rating(item, "critic") == (None, None)
    assert plex_rating(item, "audience") == (None, None)
    assert plex_rating(item, "highest") == (None, None)
    assert plex_scores(item) == (None, None)


def test_a_numeric_string_is_read_as_its_number():
    item = PlexMetadata.model_construct(ratingKey="100", rating="7.4")

    assert plex_rating(item, "critic") == (7.4, "plex")


# -- the rejection is reported once, at debug --------------------------------

def test_a_rejected_score_is_logged_at_debug_and_never_as_a_warning(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    data = FakePlexDataset()
    # One item whose listing carries an IMDb score the rule must refuse.
    data.items["1"] = [movie("100", "Twice", rating="N/A", Rating=[
        {"image": "imdb://image.rating", "value": 11.0, "type": "audience"}])]

    connection = init_db(tmp_path / "curator.db")
    try:
        run_sync(data, connection)
    finally:
        connection.close()

    rejected = [record for record in caplog.records
                if record.getMessage() == "plex_payload_score_refused"]
    assert rejected, [record.getMessage() for record in caplog.records]
    assert all(record.levelno == logging.DEBUG for record in rejected)
    # Every refusal names the field it came from and the value it refused.
    assert {record.field for record in rejected} == {"rating", "value"}
    # A rejected value is never a warning the owner has to read every scan.
    assert not [record for record in caplog.records
                if record.levelno >= logging.WARNING], caplog.text


def test_the_sync_reports_a_refused_score_once_per_item_and_source(caplog):
    """A payload built without validation is still reported only once."""
    caplog.set_level(logging.DEBUG)
    item = PlexMetadata.model_construct(ratingKey="100", rating=11.0, audienceRating=11.0,
                                        Rating=[])
    rejected: set = set()

    for _ in range(3):
        assert plex_rating(item, "highest", rejected) == (None, None)
        assert plex_scores(item, rejected) == (None, None)

    reported = [record.source for record in caplog.records
                if record.getMessage() == "plex_rating_rejected"]
    assert sorted(reported) == ["plex", "plex_audience"]
    assert all(record.levelno == logging.DEBUG for record in caplog.records)


def test_the_plex_rating_keeps_every_decimal_plex_sent():
    """Only IMDb and TMDB were rounded before #192; the Plex rating never was."""
    item = PlexMetadata.model_validate(
        {"ratingKey": "1", "title": "T", "rating": 7.34, "audienceRating": 7.36})
    assert plex_rating(item, "critic") == (7.34, "plex")
    assert plex_rating(item, "audience") == (7.36, "plex_audience")
    assert plex_rating(item, "highest") == (7.36, "plex_audience")


def test_a_number_too_large_for_a_float_is_no_rating():
    from almali_library_curator.ratings import as_rating

    assert as_rating(10**400) is None
    assert as_rating("1" + "0" * 400) is None
