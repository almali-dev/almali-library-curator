"""#192 R3-4: a score that is not a number never reaches a card.

Owner, verbatim: "3. rebutjar-la". The sync rejects a score that is not a
finite number inside the 0-10 scale, so nothing like it is stored any more.
A card also shows only numbers, because rows an earlier version published can
still hold text or a number outside the scale: those are read as no score at
all, and the Plex chip shows the same dash as for a missing rating while the
IMDb and TMDB buttons carry no number, exactly as when Plex sent none.

A non-finite score cannot even travel through a published snapshot: SQLite's
``json_valid`` refuses it, so the page would read no rows at all. That is one
more reason the sync refuses it before it is stored.
"""

from __future__ import annotations

from html import unescape
import re

import pytest

from lifecycle_helpers import seed_item, seed_library
from test_imdb_links import GB, TITLE_PAGE, candidate_row, page, publish
from test_score_buttons import TMDB_TENET, link

INFINITY = float('inf')

#: Every shape a published row takes when the value is not a score: text, the
#: empty string, and a number outside the scale.
NOT_A_SCORE = [('text', 'N/A'), ('empty', ''), ('not rated', 'not rated'),
               ('out of range', 11.0), ('negative', -1.0)]


def card(app, conn, client, lang='en', **fields):
    library = seed_library(conn, '1', 'Movies')
    item = seed_item(conn, library, '11', 'Tenet')
    row = candidate_row(item, 'Tenet', 10 * GB, imdb_url=TITLE_PAGE)
    row.update(imdb_rating=7.3, tmdb_rating=7.2, tmdb_url=TMDB_TENET)
    row.update(fields)
    publish(conn, [row])
    html = page(client, f'/?tab=candidates&lang={lang}')
    match = re.search(r'<article class="candidate-row card"[^>]*>(.*?)</article>', html, re.S)
    assert match, html[:400]
    return match.group(1)


def words(fragment):
    return ' '.join(unescape(re.sub(r'<[^>]+>', ' ', fragment)).split())


def plex_chip(fragment):
    """The Plex chip of a card: whether it is the empty one, its accessible
    name and its visible words."""
    match = re.search(r'<span class="score-badge score-badge--plex( score-badge--none)?"'
                      r'[^>]*aria-label="([^"]*)"[^>]*>(.*?)</span>\s*</span>',
                      fragment, re.S)
    assert match, fragment
    return bool(match.group(1)), unescape(match.group(2)), words(match.group(3))


# -- the Plex chip ------------------------------------------------------------

@pytest.mark.parametrize('what, value', NOT_A_SCORE, ids=[name for name, _ in NOT_A_SCORE])
def test_a_plex_rating_that_is_not_a_number_shows_no_score(app, conn, client, what, value):
    fragment = card(app, conn, client, rating=value, rating_source='Plex')

    none, label, shown = plex_chip(fragment)
    assert none, fragment
    assert shown == 'Plex —'
    # The stored value is never rendered as it came.
    if isinstance(value, str) and value:
        assert value not in words(fragment)


@pytest.mark.parametrize('value', (7.4, 0.0, 10.0), ids=('six', 'lowest', 'highest'))
def test_a_plex_rating_that_is_a_number_is_shown_as_before(app, conn, client, value):
    fragment = card(app, conn, client, rating=value, rating_source='Plex')

    none, _label, shown = plex_chip(fragment)
    assert not none
    assert shown == f'Plex {value:.1f}'


# -- the IMDb and TMDB buttons ------------------------------------------------

@pytest.mark.parametrize('what, value', NOT_A_SCORE, ids=[name for name, _ in NOT_A_SCORE])
def test_an_imdb_score_that_is_not_a_number_carries_no_score(app, conn, client, what, value):
    html = card(app, conn, client, imdb_rating=value)

    _href, label, _tooltip, shown = link(html, 'imdb')
    assert shown == '', shown
    assert label == 'Open Tenet on IMDb'


@pytest.mark.parametrize('what, value', NOT_A_SCORE, ids=[name for name, _ in NOT_A_SCORE])
def test_a_tmdb_score_that_is_not_a_number_carries_no_score(app, conn, client, what, value):
    html = card(app, conn, client, tmdb_rating=value)

    _href, label, _tooltip, shown = link(html, 'tmdb')
    assert shown == '', shown
    assert label == 'Open Tenet on TMDB'


def test_the_scores_that_are_numbers_are_shown_as_before(app, conn, client):
    html = card(app, conn, client)

    assert link(html, 'imdb')[3] == '7.3'
    assert link(html, 'imdb')[1] == 'Open Tenet on IMDb, rated 7.3'
    assert link(html, 'tmdb')[3] == '7.2'
    assert link(html, 'tmdb')[1] == 'Open Tenet on TMDB, rated 7.2'


def test_a_number_in_text_form_is_read_as_its_number(app, conn, client):
    fragment = card(app, conn, client, rating='8.4', imdb_rating='7.3', tmdb_rating='7.2')

    assert plex_chip(fragment)[2] == 'Plex 8.4'
    assert link(fragment, 'imdb')[3] == '7.3'
    assert link(fragment, 'tmdb')[3] == '7.2'


# -- a row an earlier version stored ------------------------------------------

def non_finite_row(app, conn):
    """One published row whose cached values are the ones a page could hold.

    ``inf`` cannot come through a snapshot (SQLite's ``json_valid`` refuses
    it), so the cache is written directly: this is the row an earlier version
    or an import left behind.
    """
    library = seed_library(conn, '1', 'Movies')
    item = seed_item(conn, library, '11', 'Tenet')
    row = candidate_row(item, 'Tenet', 10 * GB, imdb_url=TITLE_PAGE)
    row.update(imdb_rating=7.3, tmdb_rating=7.2, tmdb_url=TMDB_TENET)
    publish(conn, [row])
    conn.execute("UPDATE scan_rows SET rating = ?, imdb_rating = ?, tmdb_rating = ?",
                 (INFINITY, INFINITY, INFINITY))
    conn.commit()


def test_a_stored_non_finite_rating_shows_no_score(app, conn, client):
    non_finite_row(app, conn)

    match = re.search(r'<article class="candidate-row card"[^>]*>(.*?)</article>',
                      page(client, '/?tab=candidates&lang=en'), re.S)
    assert match
    fragment = match.group(1)

    assert plex_chip(fragment)[0] is True
    assert 'inf' not in words(fragment).lower()
    assert link(fragment, 'imdb')[3] == ''
    assert link(fragment, 'tmdb')[3] == ''


def test_the_view_model_reads_a_stored_value_that_is_not_a_score_as_none(app, conn, client):
    from almali_library_curator.web import views

    library = seed_library(conn, '1', 'Movies')
    item = seed_item(conn, library, '11', 'Tenet')
    conn.execute("UPDATE media_items SET rating = 'N/A', rating_source = 'Plex',"
                 " imdb_rating = 'inf', tmdb_rating = 42 WHERE id = ?", (item,))
    conn.commit()
    row = candidate_row(item, 'Tenet', 10 * GB, imdb_url=TITLE_PAGE)
    row.update(rating='N/A', rating_source='Plex', imdb_rating='inf', tmdb_rating=42)
    publish(conn, [row])

    [view] = views.candidates_view(conn, settings=None).items
    assert (view.rating, view.imdb_rating, view.tmdb_rating) == (None, None, None)


# -- the other cards that show a score ----------------------------------------

def test_a_leaving_soon_card_reads_a_stored_value_that_is_not_a_score_as_none(app, conn):
    from almali_library_curator.lifecycle import LifecycleEngine
    from almali_library_curator.web import views
    from lifecycle_helpers import FakeCollections, FrozenClock, make_candidate

    library = seed_library(conn, '1', 'Movies')
    item = seed_item(conn, library, '11', 'Tenet', rating=7.0)
    conn.execute("UPDATE media_items SET rating = 'N/A', imdb_rating = 'inf',"
                 " tmdb_rating = 42 WHERE id = ?", (item,))
    conn.commit()
    engine = LifecycleEngine(conn, settings=app.config['SETTINGS'],
                             clock=FrozenClock(), collections=FakeCollections())
    engine.mark_for_removal(make_candidate(item, '11', 'Tenet'), marked_by='owner')

    [leaving] = views.leaving_soon_view(conn, app.config['SETTINGS'],
                                        cancelled=False).items

    assert (leaving.rating, leaving.imdb_rating, leaving.tmdb_rating) == (None, None, None)


def test_a_history_card_reads_a_stored_value_that_is_not_a_score_as_no_score(client, conn):
    library = seed_library(conn, '1', 'Movies')
    item = seed_item(conn, library, '11', 'Tenet')
    conn.execute("UPDATE media_items SET imdb_rating = 'N/A', tmdb_rating = 42"
                 " WHERE id = ?", (item,))
    conn.execute(
        "INSERT INTO removal_events (media_item_id, outcome, title, unit, size_bytes,"
        " freed_bytes, disk, reason, marked_by, occurred_at) VALUES"
        " (?, 'deleted', 'Tenet', 'movie', 100, 100, 'disk3', 'A reason', 'owner',"
        " '2026-11-20T10:00:00+00:00')", (item,))
    conn.commit()

    html = page(client, '/history?lang=en')

    [fragment] = re.findall(r'<article class="candidate-row card history-row">(.*?)</article>',
                            html, re.S)
    assert 'N/A' not in words(fragment)
    assert link(fragment, 'imdb')[3] == ''
    assert link(fragment, 'tmdb')[3] == ''

    from almali_library_curator.web import views
    [event] = views.history_view(conn, locale='en').events
    assert (event.imdb_rating, event.tmdb_rating) == (None, None)
