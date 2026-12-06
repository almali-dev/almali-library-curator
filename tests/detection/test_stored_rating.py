"""#192 R3-4: a stored value that is not a score is no rating for detection too.

Owner, verbatim: "3. rebutjar-la". The sync refuses a rating that is not a
finite number inside the 0-10 scale, so nothing like it is stored any more.
A database upgraded from an earlier version can still hold text or an
out-of-range number in ``media_items.rating``; detection reads it as no
rating, exactly as a missing one, instead of trusting it or failing on it.
"""

from __future__ import annotations

import pytest

from fake_plex_server import FakePlexDataset, movie

from scenarios import FixedRating, candidates_for, default_settings, scan, sync_dataset

TEXT_RATINGS = ["N/A", "", "nan", "inf", "11", "-1"]


def synced(conn, rating):
    """One movie, synced, then a stored value an earlier version wrote."""
    data = FakePlexDataset()
    data.items["1"] = [movie("100", "Tenet")]
    sync_dataset(conn, data)
    conn.execute("UPDATE media_items SET rating = ? WHERE plex_rating_key = '100'", (rating,))
    conn.commit()


@pytest.mark.parametrize("rating", TEXT_RATINGS)
def test_a_stored_value_that_is_not_a_score_is_no_rating(conn, rating):
    synced(conn, rating)

    [candidate] = candidates_for(scan(conn), "Tenet")

    assert candidate.rating is None


@pytest.mark.parametrize("rating", TEXT_RATINGS)
def test_highest_reads_a_stored_value_that_is_not_a_score_as_none(conn, rating):
    synced(conn, rating)

    [candidate] = candidates_for(
        scan(conn, settings=default_settings(rating_source="highest")), "Tenet")

    assert candidate.rating is None


def test_highest_keeps_the_tmdb_fallback_beside_a_stored_value(conn):
    synced(conn, "N/A")

    [candidate] = candidates_for(
        scan(conn, settings=default_settings(rating_source="highest"),
             rating=FixedRating(value=7.0)), "Tenet")

    assert candidate.rating == 7.0


def test_a_stored_score_on_the_scale_is_the_rating_as_before(conn):
    synced(conn, 8.7)

    [candidate] = candidates_for(scan(conn), "Tenet")

    assert candidate.rating == 8.7


def test_highest_still_keeps_the_larger_of_the_two_numbers(conn):
    synced(conn, 8.1)

    [candidate] = candidates_for(
        scan(conn, settings=default_settings(rating_source="highest"),
             rating=FixedRating(value=8.7)), "Tenet")

    assert candidate.rating == 8.7
