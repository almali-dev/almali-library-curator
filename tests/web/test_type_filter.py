"""#176: the Library lists filter by type: all, movies, series or seasons.

Every test drives the real screen over a real migrated database. The choice
travels in the ``type`` query parameter, combines with the detection
category and the sort, shows a count per type, and survives the tabs, the
category and sort buttons, the pager and a row action. An unknown value
falls back to every type, without an error.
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
from sort_seeding import display_row
from test_sort_lists import page, sort_hrefs, titles

# One unit per title: two movies, one whole series and one seasons row.
UNITS = {'Alpha': 'movie', 'Beta': 'series', 'Gamma': 'seasons', 'Delta': 'movie'}
TYPES = ('all', 'movie', 'series', 'seasons')
# Largest first (the default order) within each type.
EXPECTED = {
    'all': ['Delta', 'Alpha', 'Gamma', 'Beta'],
    'movie': ['Delta', 'Alpha'],
    'series': ['Beta'],
    'seasons': ['Gamma'],
}
TYPE_NAV = re.compile(r'<nav class="category-filters type-filters" aria-label="([^"]*)">'
                      r'(.*?)</nav>', re.S)


def publish(conn, protected=False):
    """The four rows with one unit per title, the shape the types read."""
    return seeding.publish(conn, protected=protected, units=UNITS)


def publish_leaving(conn):
    """The same rows as open requests, each kept under its own unit."""
    return seeding.publish_leaving(conn, units=UNITS)


def type_nav(html: str) -> tuple[str, str]:
    match = TYPE_NAV.search(html)
    assert match, html[:400]
    return unescape(match.group(1)), match.group(2)


def type_links(html: str) -> dict[str, tuple[str, str, bool]]:
    """Each type button: its href, its count and whether it is the active one."""
    links = {}
    for classes, href, body in re.findall(
            r'<a class="btn filter-button([^"]*)" href="([^"]+)"[^>]*>(.*?)</a>',
            type_nav(html)[1], re.S):
        href = href.replace('&amp;', '&')
        query = parse_qs(urlsplit(href).query)
        count = re.search(r'<span class="count">(\d+)</span>', body).group(1)
        links[query.get('type', ['all'])[0]] = (href, count, 'active' in classes)
    return links


def category_links(html: str) -> list[str]:
    nav = re.search(r'<nav class="category-filters" aria-label="[^"]*">(.*?)</nav>', html, re.S)
    assert nav, html[:400]
    return [href.replace('&amp;', '&')
            for href in re.findall(r'<a class="btn[^"]*" href="([^"]+)"', nav.group(1))]


def category_counts(html: str) -> dict[str, str]:
    nav = re.search(r'<nav class="category-filters" aria-label="[^"]*">(.*?)</nav>', html, re.S)
    counts = {}
    for href, count in re.findall(r'href="([^"]+)".*?<span class="count">(\d+)</span>',
                                  nav.group(1), re.S):
        counts[parse_qs(urlsplit(href.replace('&amp;', '&')).query)['category'][0]] = count
    return counts


# -- each type selects its own rows, on every list ---------------------------

@pytest.mark.parametrize('tab,protected', [('candidates', False), ('protected', True)])
@pytest.mark.parametrize('chosen', TYPES)
def test_each_type_selects_its_rows(app, conn, client, tab, protected, chosen):
    publish(conn, protected=protected)

    response = page(client, tab=tab, type=chosen)
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert titles(html) == EXPECTED[chosen]
    links = type_links(html)
    assert [name for name, (_href, _count, active) in links.items() if active] == [chosen]


def test_the_movies_filter_selects_the_leaving_soon_movies(app, conn, client):
    publish_leaving(conn)

    html = page(client, tab='leaving_soon', type='movie').get_data(as_text=True)

    # The soonest deletion first, movies only.
    assert titles(html) == ['Delta', 'Alpha']
    assert type_links(html)['movie'][2]


def test_the_type_rule_is_one_table_for_both_lists():
    """#181 R2-duplicated-type-rule: the SQL rows and Leaving soon read one rule.

    A version removal (#133) is still a movie's, and only Leaving soon reads
    it, so the second table is the first one plus that one unit: the two
    screens cannot disagree about which units a type keeps.
    """
    assert scan_rows.TYPE_UNITS == {'movie': ('movie',), 'series': ('series',),
                                    'seasons': ('seasons',)}
    assert scan_rows.LEAVING_TYPE_UNITS == {'movie': ('movie', 'version'),
                                            'series': ('series',),
                                            'seasons': ('seasons',)}


@pytest.mark.parametrize('tab,protected', [('candidates', False), ('protected', True)])
def test_the_type_buttons_show_a_count_per_type(app, conn, client, tab, protected):
    publish(conn, protected=protected)

    html = page(client, tab=tab).get_data(as_text=True)

    counts = {name: count for name, (_href, count, _active) in type_links(html).items()}
    assert counts == {'all': '4', 'movie': '2', 'series': '1', 'seasons': '1'}


def test_the_leaving_soon_type_buttons_count_the_open_requests(app, conn, client):
    publish_leaving(conn)

    html = page(client, tab='leaving_soon', type='series').get_data(as_text=True)

    counts = {name: count for name, (_href, count, _active) in type_links(html).items()}
    assert counts == {'all': '4', 'movie': '2', 'series': '1', 'seasons': '1'}
    assert titles(html) == ['Beta']


# -- combined with the category and the sort ---------------------------------

def test_the_type_combines_with_the_category_and_the_counts_follow(app, conn, client):
    publish(conn)

    html = page(client, tab='candidates', category='never_watched',
                type='movie').get_data(as_text=True)

    assert titles(html) == ['Delta', 'Alpha']
    # The type counts are within the chosen category...
    counts = {name: count for name, (_href, count, _active) in type_links(html).items()}
    assert counts == {'all': '3', 'movie': '2', 'series': '0', 'seasons': '1'}
    # ...and the category counts within the chosen type.
    categories = category_counts(html)
    assert categories['all'] == '2'
    assert categories['never_watched'] == '2'
    assert categories['stalled_series'] == '0'


def test_the_type_combines_with_the_sort(app, conn, client):
    publish(conn)

    html = page(client, tab='candidates', type='movie', sort='age').get_data(as_text=True)

    # Added longest ago first: Alpha (2020), then Delta (no date, last).
    assert titles(html) == ['Alpha', 'Delta']


def test_every_link_of_the_screen_keeps_the_chosen_type(app, conn, client):
    publish(conn)

    html = page(client, tab='candidates', category='never_watched', type='movie',
                sort='age').get_data(as_text=True)

    tabs = [href.replace('&amp;', '&')
            for href in re.findall(r'<a class="tab-link[^"]*" href="([^"]+)"', html)]
    assert len(tabs) == 3 and all('type=movie' in href for href in tabs), tabs
    assert all('type=movie' in href for href in category_links(html))
    assert all('type=movie' in href for href in sort_hrefs(html).values())
    # The type buttons keep the category and the sort.
    for name, (href, _count, _active) in type_links(html).items():
        assert 'category=never_watched' in href and 'sort=age' in href, href
        assert ('type=' in href) == (name != 'all'), href


def test_the_pager_keeps_the_chosen_type(app, conn, client):
    publish(conn)
    rows = [display_row(1000 + index, 'Alpha', 100 + index, 5.0, None)
            for index in range(56)]
    for index, row in enumerate(rows):
        row['title'] = f'Extra {index:02d}'
    report = json.loads(conn.execute('SELECT report FROM scan_runs').fetchone()[0])
    report['detection']['counts']['candidate_rows'].extend(rows)
    report['detection']['counts']['candidates'] += len(rows)
    conn.execute('UPDATE scan_runs SET report = ?', (json.dumps(report),))
    conn.commit()

    first = page(client, tab='candidates', type='movie').get_data(as_text=True)
    next_href = re.search(r'rel="next" href="([^"]+)"', first).group(1).replace('&amp;', '&')
    second = client.get(next_href).get_data(as_text=True)

    assert 'type=movie' in next_href
    # Largest first: the 56 extra movies, then Delta and Alpha.
    assert titles(second) == [f'Extra {i:02d}' for i in range(5, -1, -1)] + ['Delta', 'Alpha']


@pytest.mark.parametrize('tab,form_action,publisher', [
    ('candidates', '/mark', publish),
    ('leaving_soon', '/keep', publish_leaving),
])
def test_a_row_action_returns_to_the_same_filtered_view(app, conn, client, tab, form_action,
                                                        publisher):
    publisher(conn)
    html = page(client, tab=tab, type='movie').get_data(as_text=True)
    form = re.search(r'<form method="post" action="([^"]*' + form_action
                     + r'[^"]*)"[^>]*>(.*?)</form>', html, re.S)
    assert form, html[:400]
    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"',
                             form.group(2)))
    assert fields['type'] == 'movie'

    response = client.post(form.group(1).replace('&amp;', '&'), data=fields)

    assert response.status_code == 303
    location = response.headers['Location']
    assert 'type=movie' in location and f'tab={tab}' in location
    landing = client.get(location.split('#')[0]).get_data(as_text=True)
    assert type_links(landing)['movie'][2]


def test_a_posted_unknown_type_is_dropped_from_the_redirect(app, conn, client):
    publish(conn)
    html = page(client, tab='candidates').get_data(as_text=True)
    form = re.search(r'<form method="post" action="([^"]*/mark[^"]*)"[^>]*>(.*?)</form>', html, re.S)
    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"',
                             form.group(2)))
    fields['type'] = 'bogus'

    response = client.post(form.group(1).replace('&amp;', '&'), data=fields)

    assert response.status_code == 303
    assert 'type=' not in response.headers['Location']


@pytest.mark.parametrize('value', ('bogus', ''))
def test_an_unknown_type_falls_back_to_every_type_without_error(app, conn, client, value):
    publish(conn)

    response = page(client, tab='candidates', type=value)
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert titles(html) == EXPECTED['all']
    assert type_links(html)['all'][2]


# -- translated and named ----------------------------------------------------

@pytest.mark.parametrize('locale', ('en', 'ca', 'es'))
def test_the_type_filter_is_translated_in_every_language(app, conn, client, locale):
    publish(conn)

    html = page(client, tab='candidates', lang=locale).get_data(as_text=True)
    label, nav = type_nav(html)

    assert label == translate('type.label', locale)
    for name in TYPES:
        assert translate(f'type.{name}', locale) in unescape(nav), (locale, name)


def test_the_three_catalogs_share_the_type_keys():
    catalogs = load_catalogs()
    keys = {f'type.{name}' for name in ('label',) + TYPES}
    for locale in ('en', 'ca', 'es'):
        assert keys <= set(catalogs[locale]), locale


# -- the markup of the filter rows (#181) ------------------------------------

#: The static-asset query string is a hash of the shipped files; it says
#: nothing about the markup a row draws, so the pin leaves it out.
ASSET_VERSION = re.compile(r'(icons\.svg\?v=)[0-9a-f]+')

#: The check an active filter button carries, exactly as the icon macro
#: renders it.
CHECK = '<svg class="icon" aria-hidden="true" focusable="false" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"> <use href="/static/icons.svg?v=VERSION#check"></use> </svg>'

# The type buttons, as the page draws that row.
TYPE_ROW = (
    '<nav class="category-filters type-filters" aria-label="Type"> <a class="btn '
    'filter-button active" href="/?tab=candidates&amp;lang=en" aria-current="page">'
    f'{CHECK}All <span class="count">4</span></a> <a class="btn filter-button" '
    'href="/?tab=candidates&amp;lang=en&amp;type=movie" >Movies <span '
    'class="count">2</span></a> <a class="btn filter-button" '
    'href="/?tab=candidates&amp;lang=en&amp;type=series" >Series <span '
    'class="count">1</span></a> <a class="btn filter-button" '
    'href="/?tab=candidates&amp;lang=en&amp;type=seasons" >Seasons <span '
    'class="count">1</span></a> </nav>'
)

# The library buttons, as the page draws that row.
LIBRARY_ROW = (
    '<nav class="category-filters library-filters" aria-label="Library"> <a class="btn '
    'filter-button active" href="/?tab=candidates&amp;lang=en" aria-current="page">'
    f'{CHECK}All libraries <span class="count">4</span></a> <a class="btn filter-button" '
    'href="/?tab=candidates&amp;lang=en&amp;library=2" >Kids <span '
    'class="count">0</span></a> <a class="btn filter-button" '
    'href="/?tab=candidates&amp;lang=en&amp;library=1" >Movies <span '
    'class="count">4</span></a> </nav>'
)

# The detection categories, as the page draws that row.
CATEGORY_ROW = (
    '<nav class="category-filters" aria-label="Detection categories"> <a class="btn '
    'filter-button active" href="/?tab=candidates&amp;category=all&amp;lang=en" '
    'aria-current="page">'
    f'{CHECK}All <span class="count">4</span></a> <a class="btn filter-button" '
    'href="/?tab=candidates&amp;category=stalled_series&amp;lang=en" >Stalled series '
    '<span class="count">1</span></a> <a class="btn filter-button" '
    'href="/?tab=candidates&amp;category=never_watched&amp;lang=en" >Never watched <span '
    'class="count">3</span></a> <a class="btn filter-button" '
    'href="/?tab=candidates&amp;category=cancelled_no_viewers&amp;lang=en" >Cancelled, no'
    ' viewers <span class="count">0</span></a> <a class="btn filter-button" '
    'href="/?tab=candidates&amp;category=seasons_everyone_finished&amp;lang=en" >Seasons '
    'everyone finished <span class="count">0</span></a> <a class="btn filter-button" '
    'href="/?tab=candidates&amp;category=running_series_finished_seasons&amp;lang=en" '
    '>Finished seasons of a running series <span class="count">0</span></a> <a class="btn'
    ' filter-button" '
    'href="/?tab=candidates&amp;category=movies_not_rewatched&amp;lang=en" >Movies not '
    'rewatched <span class="count">0</span></a> </nav>'
)

# The sort bar, drawn by its own macro and left alone, as the page draws that row.
SORT_ROW = (
    '<nav class="category-filters sort-filters" aria-label="Sort by"> <a class="btn '
    'filter-button active" href="/?tab=candidates&amp;sort=size&amp;lang=en" '
    'aria-current="page">'
    f'{CHECK}Largest first</a> <a class="btn filter-button" '
    'href="/?tab=candidates&amp;sort=age&amp;lang=en" >Added longest ago</a> <a '
    'class="btn filter-button" href="/?tab=candidates&amp;sort=rating&amp;lang=en" '
    '>Lowest rating first</a> <a class="btn filter-button" '
    'href="/?tab=candidates&amp;sort=unplayed&amp;lang=en" >Longest without plays</a> <a '
    'class="btn filter-button" href="/?tab=candidates&amp;sort=score&amp;lang=en" >Best '
    'score first</a> <a class="btn sort-reverse" '
    'href="/?tab=candidates&amp;lang=en&amp;sort=size&amp;reverse=1" role="button" '
    'aria-pressed="false">Reverse order</a> </nav>'
)

FILTER_ROWS = re.compile(r'<nav class="category-filters[^"]*"[^>]*>.*?</nav>', re.S)


def add_second_library(conn) -> int:
    """A second curated library, so the page draws the library row too."""
    cursor = conn.execute(
        "INSERT INTO libraries (plex_key, title, section_type, protected)"
        " VALUES ('2', 'Kids', 'movie', 0)")
    conn.commit()
    return int(cursor.lastrowid)


def filter_rows(html: str) -> list[str]:
    """The filter rows of a page, whitespace and asset version aside."""
    html = ASSET_VERSION.sub(r'\1VERSION', html)
    return [re.sub(r'\s+', ' ', row).strip() for row in FILTER_ROWS.findall(html)]


def test_every_filter_row_draws_the_markup_it_drew_before_the_macro_split(
        app, conn, client):
    """#181 R2-macro-double-duty: the type buttons get their own macro.

    The type, library, category and sort rows are pinned exactly as they
    rendered before the split, so the two macros cannot drift apart: same
    tags, same classes, same hrefs, same counts, and the check icon only on
    the active button.
    """
    publish(conn)
    add_second_library(conn)

    html = page(client, tab='candidates').get_data(as_text=True)

    assert filter_rows(html) == [TYPE_ROW, LIBRARY_ROW, CATEGORY_ROW, SORT_ROW]
