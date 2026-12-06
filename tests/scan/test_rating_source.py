"""#128: the rating source label names where the number really came from.

The sync stores the Plex number chosen by the Rating source setting; the
snapshot labels TMDB when detection's fallback supplies the shown number.
"""

from __future__ import annotations

import pytest

from almali_library_curator.db import init_db
from almali_library_curator.scan.snapshot import candidate_snapshot

from lifecycle_helpers import make_candidate, seed_item, seed_library


@pytest.fixture()
def conn(tmp_path):
    connection = init_db(tmp_path / "rating-source.db")
    yield connection
    connection.close()


def snapshot(conn, *, item_rating, rating_source, candidate_rating):
    library = seed_library(conn, "1", "Movies")
    item_id = seed_item(conn, library, "100", "Tenet", rating=item_rating)
    conn.execute("UPDATE media_items SET rating_source = ? WHERE id = ?",
                 (rating_source, item_id))
    conn.commit()
    candidate = make_candidate(item_id, "100", "Tenet", rating=candidate_rating)
    return candidate_snapshot(conn, candidate)


@pytest.mark.parametrize(
    ("item_rating", "rating_source", "candidate_rating", "expected"),
    [
        (8.7, "plex", 8.7, "Plex"),
        (8.1, "plex_audience", 8.1, "Plex audience"),
        # highest: TMDB wins over the stored Plex number, so it is labelled.
        (8.1, "plex_audience", 8.7, "TMDB"),
        (None, None, 8.0, "TMDB"),
        (None, None, None, None),
    ],
)
def test_the_label_names_the_real_source_or_nothing(
        conn, item_rating, rating_source, candidate_rating, expected):
    stored = snapshot(conn, item_rating=item_rating, rating_source=rating_source,
                      candidate_rating=candidate_rating)

    assert stored["rating_source"] == expected


# -- #192 R3-4: a stored value that is not a score is read as no score -------

@pytest.mark.parametrize("value", ["N/A", "", "nan", "inf", 11, -1])
def test_a_stored_value_that_is_not_a_score_is_published_as_no_score(conn, value):
    """A row an earlier version stored is read as no rating, never as it came.

    The same rule the card applies: none, so the row sorts with the unknowns
    at the next scan and its card shows no score, exactly as a missing one.
    """
    stored = snapshot(conn, item_rating=value, rating_source="plex",
                      candidate_rating=value)

    assert (stored["rating"], stored["rating_source"]) == (None, None)


def test_stored_item_scores_that_are_not_scores_are_published_as_none(conn):
    library = seed_library(conn, "1", "Movies")
    item = seed_item(conn, library, "100", "Tenet", rating=7.0)
    conn.execute("UPDATE media_items SET imdb_rating = 'N/A', tmdb_rating = 11"
                 " WHERE id = ?", (item,))
    conn.commit()

    stored = candidate_snapshot(conn, make_candidate(item, "100", "Tenet", rating=7.0))

    assert (stored["imdb_rating"], stored["tmdb_rating"]) == (None, None)


def test_a_stored_score_on_the_scale_is_published_as_before(conn):
    stored = snapshot(conn, item_rating=8.7, rating_source="plex", candidate_rating=8.7)

    assert (stored["rating"], stored["rating_source"]) == (8.7, "Plex")
