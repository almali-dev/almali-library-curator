"""#190: the Library card reads in one column, with its ratings together.

Owner, verbatim: "Es raro que la valoració de plex estigui en un costat i les
valoracions imdb i tmdb en un altre costat. La biblioteca per mi queda amada.
Dona-li una volta al disseny." Chosen direction: A, "Todo bajo el título"
(design/library-card/01-grouped-header.html). Under the title, one meta line
names the library, the size and the disk; one Ratings group holds the Plex
rating beside the IMDb and TMDB buttons; the reason follows.
"""
from __future__ import annotations

from html import unescape
import re

import pytest

from almali_library_curator.i18n import load_catalogs, translate
from lifecycle_helpers import seed_item, seed_library
from test_imdb_links import GB, TITLE_PAGE, candidate_row, page, publish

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
    # The old fact column no longer repeats the rating.
    assert f"<dt>{translate('item.rating', 'en')}</dt>" not in fragment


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
