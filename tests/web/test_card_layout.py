"""#190: the Library card reads in one column, with its ratings together.

Owner, verbatim: "Es raro que la valoració de plex estigui en un costat i les
valoracions imdb i tmdb en un altre costat. La biblioteca per mi queda amada.
Dona-li una volta al disseny." Chosen direction: A, "Todo bajo el título"
(design/library-card/01-grouped-header.html). Under the title, one meta line
names the library, the size and the disk; one Ratings group holds the Plex
rating beside the IMDb and TMDB buttons; the reason follows.

S9/S11 (#236 AUD-016, #192) extend the same module: every card that shares the
meta line and the ratings group is pinned here (Leaving soon, R3-1), an empty
library title is pinned as it is (R3-2), a badge never stretches across the
card (S9), and a rating that is not a number is shown as it came (R3-4).
"""
from __future__ import annotations

from html import unescape
import re

import pytest

from almali_library_curator.i18n import load_catalogs, translate
from almali_library_curator.web.format import human_size
from lifecycle_helpers import MOVIE_SIZE, seed_item, seed_library
from test_duplicates import seed_library_row, seed_movie, seed_version
from test_imdb_links import GB, TITLE_PAGE, candidate_row, marked, page, publish

TMDB_TENET = 'https://www.themoviedb.org/search?query=Tenet'


def card(app, conn, client, lang='en', year=2020, **fields):
    library = seed_library(conn, '1', 'Movies Halloween')
    item = seed_item(conn, library, '11', 'Tenet')
    conn.execute('UPDATE media_items SET year = ? WHERE id = ?', (year, item))
    conn.commit()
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


def scores_group(fragment):
    match = re.search(r'<div class="score-group" role="group" aria-label="([^"]*)">(.*?)</div>',
                      fragment, re.S)
    assert match, fragment
    return unescape(match.group(1)), match.group(2)


def test_the_card_reads_title_meta_ratings_then_reason(app, conn, client):
    fragment = card(app, conn, client)

    order = [fragment.index(marker) for marker in (
        'class="candidate-title"', 'class="candidate-facts card-meta"',
        'class="score-group"', 'class="candidate-reason')]
    assert order == sorted(order), order
    # The facts are no longer a column of their own beside the text.
    text_column = re.search(r'<div class="candidate-line-text">(.*)', fragment, re.S).group(1)
    assert 'class="candidate-facts card-meta"' in text_column


# -- #193: a larger title with its year, no Ratings label, the reason at the
#    bottom of the text column, level with the bottom of the poster ----------

def test_the_title_carries_the_year_in_parentheses(app, conn, client):
    fragment = card(app, conn, client, year=1995)

    title = re.search(r'<h3 class="candidate-title">(.*?)</h3>', fragment, re.S).group(1)
    assert words(title) == 'Tenet (1995)'
    assert '<span class="candidate-year">(1995)</span>' in title


def test_an_unknown_year_adds_no_parentheses(app, conn, client):
    fragment = card(app, conn, client, year=None)

    title = re.search(r'<h3 class="candidate-title">(.*?)</h3>', fragment, re.S).group(1)
    assert words(title) == 'Tenet'


def test_the_ratings_group_has_no_visible_label(app, conn, client):
    fragment = card(app, conn, client)

    label, group = scores_group(fragment)
    assert label == translate('item.scores', 'en')  # still named for assistive technology
    assert 'score-group-label' not in group
    assert translate('item.scores', 'en') not in words(group)


def test_the_reason_closes_the_text_column(app, conn, client):
    fragment = card(app, conn, client)

    text_column = re.search(r'<div class="candidate-line-text">(.*?)</div>\s*</div>\s*<div class="row-actions">',
                            fragment, re.S).group(1)
    foot = re.search(r'<div class="card-foot">(.*?)</div>\s*$', text_column, re.S)
    assert foot, text_column[-400:]
    assert 'class="candidate-reason' in foot.group(1)


def test_the_css_pushes_the_reason_to_the_bottom_and_enlarges_the_title():
    from pathlib import Path
    css = (Path(__file__).resolve().parents[2] / 'almali_library_curator/static/css/hud.css').read_text()
    rule = lambda selector: re.search(r'^' + re.escape(selector) + r' \{([^}]*)\}', css, re.M)
    assert 'margin-top: auto' in rule('.card-foot').group(1)
    assert 'flex-direction: column' in rule('.candidate-line-text').group(1)
    assert 'align-self: stretch' in rule('.candidate-line-text').group(1)
    assert 'font-size: 1.125rem' in rule('.candidate-title').group(1)


def test_the_meta_line_names_the_library_size_and_disk_with_readable_labels(app, conn, client):
    fragment = card(app, conn, client)

    meta = re.search(r'<dl class="candidate-facts card-meta">(.*?)</dl>', fragment, re.S).group(1)
    labels = [unescape(label) for label in re.findall(r'<dt class="visually-hidden">([^<]+)</dt>', meta)]
    # #128: the disk appears only when the host filesystem is configured.
    assert labels == [translate(key, 'en') for key in ('item.library', 'item.size')]
    library = re.search(r'<dd class="card-library">(.*?)</dd>', meta, re.S)
    assert library and words(library.group(1)) == 'Movies Halloween'
    assert '#folder' in library.group(1)  # the folder icon
    assert '10 GB' in words(meta)


def test_the_plex_rating_sits_with_imdb_and_tmdb(app, conn, client):
    fragment = card(app, conn, client)

    label, group = scores_group(fragment)
    assert label == translate('item.scores', 'en')
    plex = re.search(r'<span class="score-badge score-badge--plex"[^>]*aria-label="([^"]*)"[^>]*>(.*?)</span>\s*</span>',
                      group, re.S)
    assert plex, group
    assert words(plex.group(2)) == 'Plex 7.4'
    assert unescape(plex.group(1)) == translate('item.rating_plex', 'en').format(
        score='7.4', source='Plex')
    assert 'score-link--imdb' in group and 'score-link--tmdb' in group


def test_an_unknown_plex_rating_shows_a_dash_and_says_so(app, conn, client):
    fragment = card(app, conn, client, rating=None, rating_source=None)

    _label, group = scores_group(fragment)
    plex = re.search(r'<span class="score-badge score-badge--plex score-badge--none"[^>]*'
                     r'aria-label="([^"]*)"[^>]*>(.*?)</span>\s*</span>', group, re.S)
    assert plex, group
    assert words(plex.group(2)) == 'Plex —'
    assert unescape(plex.group(1)) == translate('item.rating_plex_none', 'en')


@pytest.mark.parametrize('value', ['N/A', '', 'not rated', 11.0, -1.0])
def test_a_rating_that_is_not_a_number_shows_no_score(app, conn, client, value):
    """#192 R3-4: the owner chose to reject it, not to show it as it came."""
    fragment = card(app, conn, client, rating=value, rating_source='Plex')

    _label, group = scores_group(fragment)
    assert 'score-badge--none' in group, group
    assert words(group).startswith('Plex —')
    if isinstance(value, str) and value:
        assert value not in words(fragment)


def test_the_rating_names_the_source_it_came_from(app, conn, client):
    fragment = card(app, conn, client, rating=6.1, rating_source='TMDB')

    _label, group = scores_group(fragment)
    assert 'TMDB 6.1' in words(group)


@pytest.mark.parametrize('locale', ('en', 'ca', 'es'))
def test_the_card_labels_are_translated(app, conn, client, locale):
    fragment = card(app, conn, client, lang=locale)

    label, _group = scores_group(fragment)
    assert label == translate('item.scores', locale)
    assert translate('item.library', locale) in unescape(fragment)


def test_the_three_catalogs_share_the_card_keys():
    catalogs = load_catalogs()
    for locale in ('en', 'ca', 'es'):
        assert {'item.scores', 'item.rating_plex', 'item.rating_plex_none'} <= set(
            catalogs[locale]), locale


# -- S11 (#192 R3-1): Leaving soon shares the meta line and the ratings group --

def test_the_leaving_soon_card_has_the_same_meta_line_and_ratings_group(app, conn, client):
    """R3-1: the #190 meta line and ratings group were never pinned here."""
    marked(conn, app)  # Tenet, in the library "Movies", with no stored id

    html = page(client, '/?tab=leaving_soon&lang=en')
    [fragment] = re.findall(r'<article class="candidate-row card leaving-row".*?</article>',
                            html, re.S)
    meta = re.search(r'<dl class="candidate-facts card-meta">(.*?)</dl>', fragment, re.S).group(1)
    labels = [unescape(label)
              for label in re.findall(r'<dt class="visually-hidden">([^<]+)</dt>', meta)]
    # #128: the disk appears only when the host filesystem is configured.
    assert labels == [translate(key, 'en') for key in ('item.library', 'item.size')]
    library = re.search(r'<dd class="card-library">(.*?)</dd>', meta, re.S)
    assert library and words(library.group(1)) == 'Movies'
    assert re.search(rf'<dd class="mono">{human_size(MOVIE_SIZE, "en")}</dd>', meta), meta

    label, group = scores_group(fragment)
    assert label == translate('item.scores', 'en')
    # A Leaving soon card reads no Plex rating, so it shows no Plex chip: the
    # IMDb and TMDB buttons stay.
    assert 'score-badge--plex' not in group
    assert 'score-link--imdb' in group and 'score-link--tmdb' in group


@pytest.mark.parametrize('locale', ('ca', 'es'))
def test_the_plex_chip_names_itself_in_every_language(app, conn, client, locale):
    """R3-3: the accessible name was only pinned in English."""
    fragment = card(app, conn, client, lang=locale)

    _label, group = scores_group(fragment)
    plex = re.search(r'<span class="score-badge score-badge--plex"[^>]*aria-label="([^"]*)"',
                     group, re.S)
    assert plex, group
    assert unescape(plex.group(1)) == translate('item.rating_plex', locale).format(
        score='7.4', source='Plex')


def test_a_rating_that_is_not_a_number_is_shown_as_it_came(app, conn, client):
    """R3-4: pins today's behaviour; formatting or refusing it is the owner's call."""
    fragment = card(app, conn, client, rating='unrated', rating_source='Plex')

    _label, group = scores_group(fragment)
    plex = re.search(r'<span class="score-badge score-badge--plex"[^>]*aria-label="([^"]*)"[^>]*>'
                     r'(.*?)</span>\s*</span>', group, re.S)
    assert plex, group
    assert words(plex.group(2)) == 'Plex unrated'
    assert unescape(plex.group(1)) == translate('item.rating_plex', 'en').format(
        score='unrated', source='Plex')


# -- S11 (#192 R3-2): an empty library title adds no library entry ------------

def test_an_empty_library_title_adds_no_library_entry(app, conn, client):
    """R3-2: pinned as it is; a nameless library is not offered as a blank."""
    library = seed_library(conn, '1', '')
    item = seed_item(conn, library, '11', 'Tenet')
    row = candidate_row(item, 'Tenet', 10 * GB)
    row.update(imdb_url=TITLE_PAGE)
    publish(conn, [row])

    html = page(client, '/?tab=candidates&lang=en')
    [fragment] = re.findall(r'<article class="candidate-row card"[^>]*>(.*?)</article>',
                            html, re.S)
    meta = re.search(r'<dl class="candidate-facts card-meta">(.*?)</dl>', fragment, re.S).group(1)

    assert 'card-library' not in meta
    labels = [unescape(label)
              for label in re.findall(r'<dt class="visually-hidden">([^<]+)</dt>', meta)]
    assert labels == [translate('item.size', 'en')]
    assert '10 GB' in words(meta)


# -- S9 (#236 AUD-016): a badge never stretches across its card ---------------

#: `.candidate-line-text` is a column, so a badge that is its direct child is
#: stretched to the whole width of the card. `.card-badges` is the row that
#: every card puts its badges in: a div where the card allows one, a span
#: inside a heading.
BADGES = re.compile(r'<(?:div|span) class="card-badges">(.*?)</(?:div|span)>', re.S)


def test_every_card_of_the_library_wraps_its_badges_in_a_row(app, conn, client):
    fragment = card(app, conn, client)

    [row] = BADGES.findall(fragment)
    assert 'badge-type' in row
    # The row opens the card's text column, so the badge never stretches and
    # never shares a line with the title.
    text_column = re.search(r'<div class="candidate-line-text">(.*)', fragment, re.S).group(1)
    assert text_column.lstrip().startswith('<div class="card-badges">')


def test_a_cancelled_leaving_soon_row_wraps_its_state_badge(app, conn, client):
    engine, _item, request = marked(conn, app)
    engine.keep_it(request)

    html = page(client, '/?tab=leaving_soon&lang=en')
    [card_html] = re.findall(r'<article class="candidate-row card cancelled-row".*?</article>',
                             html, re.S)
    [row] = BADGES.findall(card_html)

    assert 'badge-state state-cancelled' in row
    # The badge is not a direct child of the column any more.
    assert not re.search(r'<div class="candidate-line-text">\s*<span class="badge',
                         card_html)


def test_a_duplicates_group_wraps_its_type_badge(app, conn, client):
    movies = seed_library_row(conn, '1', 'Movies')
    item = seed_movie(conn, movies, '11', 'Heat', tmdb_id=949)
    seed_version(conn, item, 0, resolution='1080', video_codec='h264')
    seed_version(conn, item, 1, resolution='4k', video_codec='hevc')

    html = page(client, '/duplicates?lang=en')
    [group] = re.findall(r'<article class="card duplicate-group">.*?</article>', html, re.S)
    head = re.search(r'<h3 class="candidate-title candidate-line-text"[^>]*>(.*?)</h3>',
                     group, re.S).group(1)

    [row] = BADGES.findall(head)
    assert 'badge-type' in row
    assert 'duplicate-title' in head


def test_a_history_row_wraps_its_state_badge(app, conn, client):
    """S9: the History rows carry the same state badge and the same column."""
    library = seed_library(conn, '1', 'Movies')
    item = seed_item(conn, library, '11', 'Tenet')
    conn.execute(
        "INSERT INTO removal_events (media_item_id, outcome, title, unit, size_bytes,"
        " freed_bytes, disk, reason, marked_by, occurred_at) VALUES"
        " (?, 'cancelled', 'Tenet', 'movie', 100, NULL, 'disk3', 'Kept it', 'owner',"
        " '2026-11-20T10:00:00+00:00')", (item,))
    conn.commit()

    html = page(client, '/history?lang=en')
    [row_html] = re.findall(r'<article class="candidate-row card history-row">(.*?)</article>',
                            html, re.S)
    [row] = BADGES.findall(row_html)

    assert 'badge-state state-cancelled' in row
    assert not re.search(r'<div class="candidate-line-text">\s*<span class="badge',
                         row_html)
