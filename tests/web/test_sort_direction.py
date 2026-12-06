"""#177: the Library lists sort by score, and any sort can be reversed.

The score sort reads the IMDb score, else the TMDB score, highest first; an
item with neither goes last in both directions. A reverse button flips the
chosen sort (date added newest first, size smallest first...), with the
unknown values still last. The choice travels in the ``reverse`` query
parameter, so the tabs, the category and type buttons, the pager and a row
action keep it; choosing another sort starts it in its own direction.
"""
from __future__ import annotations

from html import unescape
import json
import re
from urllib.parse import parse_qs, urlsplit

import pytest

from almali_library_curator.i18n import load_catalogs, translate
from almali_library_curator.scan import rows as scan_rows
import sort_seeding as seeding
from test_sort_lists import active_sort, page, sort_hrefs, sort_nav, titles

# IMDb first, else TMDB: Beta 9.0 (TMDB), Alpha 8.0, Gamma 6.5 (IMDb beats
# its TMDB 9.9), Delta has neither.
SCORES = {'Alpha': (8.0, None), 'Beta': (None, 9.0), 'Gamma': (6.5, 9.9),
          'Delta': (None, None)}
SORTS = ('size', 'age', 'rating', 'unplayed', 'score')

EXPECTED = {
    'score': ['Beta', 'Alpha', 'Gamma', 'Delta'],
}
REVERSED = {
    'size': ['Beta', 'Gamma', 'Alpha', 'Delta'],
    # Newest first; no added date still last.
    'age': ['Beta', 'Gamma', 'Alpha', 'Delta'],
    # Best rating first; no rating still last.
    'rating': ['Alpha', 'Delta', 'Beta', 'Gamma'],
    # Played most recently first; never played last.
    'unplayed': ['Alpha', 'Beta', 'Gamma', 'Delta'],
    # Lowest score first; no score still last.
    'score': ['Gamma', 'Alpha', 'Beta', 'Delta'],
    # Leaving soon: the latest deletion first.
    'due': ['Alpha', 'Gamma', 'Beta', 'Delta'],
}
REVERSE_LINK = re.compile(r'<a class="btn sort-reverse[^"]*" href="([^"]+)"([^>]*)>(.*?)</a>',
                          re.S)


def with_scores(conn, identifiers):
    """The scores the score sort reads, on the items Leaving soon builds from."""
    for title, (imdb, tmdb) in SCORES.items():
        conn.execute('UPDATE media_items SET imdb_rating = ?, tmdb_rating = ? WHERE id = ?',
                     (imdb, tmdb, identifiers[title]))
    conn.commit()


def score_row(row, title):
    """The same scores on the published cache row the lists read."""
    row['imdb_rating'], row['tmdb_rating'] = SCORES[title]


def publish(conn, protected=False):
    identifiers = seeding.publish(conn, protected=protected, decorate=score_row)
    with_scores(conn, identifiers)
    return identifiers


def publish_leaving(conn):
    identifiers = seeding.publish_leaving(conn)
    with_scores(conn, identifiers)
    return identifiers


def reverse_link(html):
    match = REVERSE_LINK.search(sort_nav(html))
    assert match, sort_nav(html)
    href = match.group(1).replace('&amp;', '&')
    pressed = re.search(r'aria-pressed="(true|false)"', match.group(2))
    return href, pressed and pressed.group(1), unescape(re.sub(r'<[^>]+>', '', match.group(3))).strip()


def query(href):
    return {name: values[0] for name, values in parse_qs(urlsplit(href).query).items()}


# -- the score sort ------------------------------------------------------------

@pytest.mark.parametrize('tab,protected', [('candidates', False), ('protected', True)])
def test_the_score_sort_puts_the_best_score_first(app, conn, client, tab, protected):
    publish(conn, protected=protected)

    html = page(client, tab=tab, sort='score').get_data(as_text=True)

    assert titles(html) == EXPECTED['score']
    assert active_sort(html) == 'score'


def test_the_score_sort_orders_leaving_soon(app, conn, client):
    publish_leaving(conn)

    html = page(client, tab='leaving_soon', sort='score').get_data(as_text=True)

    assert titles(html) == EXPECTED['score']


# -- every sort reverses -------------------------------------------------------

@pytest.mark.parametrize('tab,protected', [('candidates', False), ('protected', True)])
@pytest.mark.parametrize('sort', SORTS)
def test_every_sort_reverses_with_the_unknown_values_last(app, conn, client, tab, protected,
                                                          sort):
    publish(conn, protected=protected)

    html = page(client, tab=tab, sort=sort, reverse=1).get_data(as_text=True)

    assert titles(html) == REVERSED[sort]
    assert active_sort(html) == sort


@pytest.mark.parametrize('sort', ('due',) + SORTS)
def test_every_leaving_soon_sort_reverses(app, conn, client, sort):
    publish_leaving(conn)

    html = page(client, tab='leaving_soon', sort=sort, reverse=1).get_data(as_text=True)

    assert titles(html) == REVERSED[sort]


def test_the_default_order_reverses_too(app, conn, client):
    publish(conn)

    html = page(client, tab='candidates', reverse=1).get_data(as_text=True)

    assert titles(html) == REVERSED['size']


@pytest.mark.parametrize('value', ('0', 'yes', ''))
def test_any_other_reverse_value_keeps_the_sort_direction(app, conn, client, value):
    publish(conn)

    response = page(client, tab='candidates', sort='score', reverse=value)

    assert response.status_code == 200
    assert titles(response.get_data(as_text=True)) == EXPECTED['score']


# -- how the current order breaks its ties (#181) -------------------------------

def test_the_due_order_breaks_its_ties_by_the_request_id_in_both_directions(app, conn, client):
    """#181 R3-DUE-TIES: rows due at the same instant are read in marking order.

    Beta and Gamma are due the same day, Beta marked first, and Alpha is due
    later: the soonest deletion first keeps the marking order, and the
    reverse button flips the whole reading, ties included.
    """
    identifiers = seeding.seed_items(conn)
    seeding.open_request(conn, identifiers['Beta'], 3)
    seeding.open_request(conn, identifiers['Gamma'], 3)
    seeding.open_request(conn, identifiers['Alpha'], 10)

    natural = page(client, tab='leaving_soon').get_data(as_text=True)
    flipped = page(client, tab='leaving_soon', reverse=1).get_data(as_text=True)

    assert titles(natural) == ['Beta', 'Gamma', 'Alpha']
    assert titles(flipped) == ['Alpha', 'Gamma', 'Beta']


# -- the reverse button ----------------------------------------------------------

def test_the_reverse_button_flips_the_chosen_view(app, conn, client):
    publish(conn)

    html = page(client, tab='candidates', category='never_watched', type='movie',
                sort='age').get_data(as_text=True)
    href, pressed, _words = reverse_link(html)

    assert pressed == 'false'
    assert query(href) == {'tab': 'candidates', 'category': 'never_watched', 'type': 'movie',
                           'sort': 'age', 'reverse': '1', 'lang': 'en'}


def test_the_reversed_button_flips_it_back(app, conn, client):
    publish(conn)

    html = page(client, tab='candidates', sort='age', reverse=1).get_data(as_text=True)
    href, pressed, _words = reverse_link(html)

    assert pressed == 'true'
    assert 'reverse' not in query(href)
    assert query(href)['sort'] == 'age'


@pytest.mark.parametrize('locale', ('en', 'ca', 'es'))
def test_the_labels_say_the_current_direction(app, conn, client, locale):
    publish(conn)

    natural = page(client, tab='candidates', sort='age', lang=locale).get_data(as_text=True)
    flipped = page(client, tab='candidates', sort='age', reverse=1,
                   lang=locale).get_data(as_text=True)

    assert reverse_link(natural)[2] == translate('sort.reverse', locale)
    active = re.compile(r'<a class="btn filter-button active"[^>]*>(.*?)</a>', re.S)
    natural_words = unescape(re.sub(r'<[^>]+>', '', active.search(sort_nav(natural)).group(1)))
    flipped_words = unescape(re.sub(r'<[^>]+>', '', active.search(sort_nav(flipped)).group(1)))
    assert natural_words.strip() == translate('sort.age', locale)
    assert flipped_words.strip() == translate('sort.reversed.age', locale)


def test_the_leaving_soon_reverse_button_keeps_its_sort(app, conn, client):
    publish_leaving(conn)

    html = page(client, tab='leaving_soon').get_data(as_text=True)
    href, pressed, _words = reverse_link(html)

    assert pressed == 'false'
    assert query(href)['reverse'] == '1' and query(href)['tab'] == 'leaving_soon'
    landing = client.get(href).get_data(as_text=True)
    assert titles(landing) == REVERSED['due']


# -- the direction travels with the screen ---------------------------------------

def test_another_sort_starts_in_its_own_direction(app, conn, client):
    publish(conn)

    html = page(client, tab='candidates', sort='age', reverse=1).get_data(as_text=True)

    assert all('reverse' not in href for href in sort_hrefs(html).values())


def test_the_tabs_and_filters_keep_the_reversed_order(app, conn, client):
    publish(conn)

    html = page(client, tab='candidates', sort='age', reverse=1).get_data(as_text=True)

    tabs = [href.replace('&amp;', '&')
            for href in re.findall(r'<a class="tab-link[^"]*" href="([^"]+)"', html)]
    assert len(tabs) == 3 and all('reverse=1' in href for href in tabs), tabs
    for nav_class in ('category-filters', 'category-filters type-filters'):
        nav = re.search(r'<nav class="' + nav_class + r'" aria-label="[^"]*">(.*?)</nav>',
                        html, re.S)
        links = re.findall(r'<a class="btn[^"]*" href="([^"]+)"', nav.group(1))
        assert links and all('reverse=1' in link.replace('&amp;', '&') for link in links)


def test_the_pager_keeps_the_reversed_order(app, conn, client):
    publish(conn)
    rows = [seeding.display_row(1000 + index, f'Extra {index:02d}', 100 + index, 5.0, None)
            for index in range(56)]
    report = json.loads(conn.execute('SELECT report FROM scan_runs').fetchone()[0])
    report['detection']['counts']['candidate_rows'].extend(rows)
    report['detection']['counts']['candidates'] += len(rows)
    conn.execute('UPDATE scan_runs SET report = ?', (json.dumps(report),))
    conn.commit()

    first = page(client, tab='candidates', reverse=1).get_data(as_text=True)
    next_href = re.search(r'rel="next" href="([^"]+)"', first).group(1).replace('&amp;', '&')
    second = client.get(next_href).get_data(as_text=True)

    assert 'reverse=1' in next_href
    # Smallest first: the four seeded rows, then the extras from 100 GB up.
    assert titles(first)[:5] == ['Beta', 'Gamma', 'Alpha', 'Delta', 'Extra 00']
    assert titles(second) == [f'Extra {i:02d}' for i in range(46, 56)]


def test_a_row_action_returns_to_the_reversed_view(app, conn, client):
    publish(conn)
    html = page(client, tab='candidates', sort='score', reverse=1).get_data(as_text=True)
    form = re.search(r'<form method="post" action="([^"]*/mark[^"]*)"[^>]*>(.*?)</form>', html, re.S)
    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"',
                             form.group(2)))
    assert fields['reverse'] == '1'

    response = client.post(form.group(1).replace('&amp;', '&'), data=fields)

    assert response.status_code == 303
    location = response.headers['Location']
    assert 'reverse=1' in location and 'sort=score' in location
    landing = client.get(location.split('#')[0]).get_data(as_text=True)
    # #195: the marked row (the first one) moved to Leaving soon.
    assert titles(landing) == list(REVERSED['score'])[1:]


def test_a_posted_unknown_reverse_is_dropped_from_the_redirect(app, conn, client):
    publish(conn)
    html = page(client, tab='candidates').get_data(as_text=True)
    form = re.search(r'<form method="post" action="([^"]*/mark[^"]*)"[^>]*>(.*?)</form>', html, re.S)
    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"',
                             form.group(2)))
    fields['reverse'] = 'yes'

    response = client.post(form.group(1).replace('&amp;', '&'), data=fields)

    assert response.status_code == 303
    assert 'reverse=' not in response.headers['Location']


# -- the two SQL order tables (#181) ---------------------------------------------

#: Every order the cache rows are read with, spelled out: the sort bar asks
#: for the first table and the reverse button for the second (#134, #177).
#: Both are pinned, so a new sort, or a change of direction, has to be made
#: on purpose in both places and is seen in review.
PINNED_SQL_ORDERS = {
    'size': 'r.size_bytes DESC, r.title, r.media_item_id',
    'age': 'media.added_at IS NULL, media.added_at, r.title, r.media_item_id',
    'rating': 'r.rating IS NULL, r.rating, r.title, r.media_item_id',
    'unplayed': ('(r.last_played_at IS NULL) DESC,'
                 ' COALESCE(r.last_played_at, media.added_at),'
                 ' r.title, r.media_item_id'),
    'score': ('COALESCE(r.imdb_rating, r.tmdb_rating) IS NULL,'
              ' COALESCE(r.imdb_rating, r.tmdb_rating) DESC, r.title, r.media_item_id'),
}
PINNED_REVERSED_SQL_ORDERS = {
    'size': 'r.size_bytes, r.title, r.media_item_id',
    'age': 'media.added_at IS NULL, media.added_at DESC, r.title, r.media_item_id',
    'rating': 'r.rating IS NULL, r.rating DESC, r.title, r.media_item_id',
    'unplayed': ('(r.last_played_at IS NULL),'
                 ' COALESCE(r.last_played_at, media.added_at) IS NULL,'
                 ' COALESCE(r.last_played_at, media.added_at) DESC,'
                 ' r.title, r.media_item_id'),
    'score': ('COALESCE(r.imdb_rating, r.tmdb_rating) IS NULL,'
              ' COALESCE(r.imdb_rating, r.tmdb_rating), r.title, r.media_item_id'),
}


def test_the_reversed_orders_hold_every_sort_and_nothing_more():
    """#181 R3-REVERSED-TABLE: the two tables cannot drift apart."""
    assert set(scan_rows._SQL_ORDERS) == set(SORTS)
    assert set(scan_rows._REVERSED_SQL_ORDERS) == set(SORTS)


@pytest.mark.parametrize('sort', SORTS)
def test_each_sort_reads_the_sql_it_always_read(sort):
    """Characterisation: the order each direction reaches SQLite with."""
    assert scan_rows._SQL_ORDERS[sort] == PINNED_SQL_ORDERS[sort]
    assert scan_rows._REVERSED_SQL_ORDERS[sort] == PINNED_REVERSED_SQL_ORDERS[sort]


# -- translated ------------------------------------------------------------------

def test_the_three_catalogs_share_the_score_and_direction_keys():
    catalogs = load_catalogs()
    keys = {'sort.score', 'sort.reverse',
            *(f'sort.reversed.{name}' for name in ('due',) + SORTS)}
    for locale in ('en', 'ca', 'es'):
        assert keys <= set(catalogs[locale]), (locale, keys - set(catalogs[locale]))
