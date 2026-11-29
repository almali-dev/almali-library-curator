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
from test_sort_lists import GB, ITEMS, NOW, page, seed_library, sort_hrefs, titles

# One unit per title: two movies, one whole series and one seasons row.
UNITS = {'Alpha': 'movie', 'Beta': 'series', 'Gamma': 'seasons', 'Delta': 'movie'}
ITEM_TYPES = {'movie': 'movie', 'series': 'series', 'seasons': 'series'}
TYPES = ('all', 'movie', 'series', 'seasons')
# Largest first (the default order) within each type.
EXPECTED = {
    'all': ['Delta', 'Alpha', 'Gamma', 'Beta'],
    'movie': ['Delta', 'Alpha'],
    'series': ['Beta'],
    'seasons': ['Gamma'],
}
DUE_OFFSET_DAYS = {'Alpha': 10, 'Beta': 3, 'Gamma': 7, 'Delta': 1}
TYPE_NAV = re.compile(r'<nav class="category-filters type-filters" aria-label="([^"]*)">'
                      r'(.*?)</nav>', re.S)


def seed_items(conn) -> dict[str, int]:
    library = seed_library(conn)
    identifiers = {}
    for title, size, added, rating, played in ITEMS:
        cursor = conn.execute(
            'INSERT INTO media_items (library_id, plex_rating_key, title, item_type,'
            ' added_at, last_played_at, rating, rating_source, file_size_bytes, disk)'
            ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (library, f'key-{title}', title, ITEM_TYPES[UNITS[title]], added, played,
             rating, 'Plex' if rating is not None else None, size * GB, 'disk1'))
        identifiers[title] = int(cursor.lastrowid)
    conn.commit()
    return identifiers


def display_row(identifier, title, size, rating, played, *, protected=False) -> dict:
    unit = UNITS[title]
    categories = ['stalled_series'] if title == 'Beta' else ['never_watched']
    row = dict(media_item_id=identifier, title=title, unit=unit,
               seasons=[1] if unit == 'seasons' else [],
               type_badge=unit.upper(), categories=categories, reasons=['A reason.'],
               reason='A reason.', size_bytes=size * GB, disk='disk1', rating=rating,
               rating_source='Plex' if rating is not None else None,
               last_played_at=played)
    if protected:
        row.update(protection_kind='keep_forever', protection_reason='Kept for ever.',
                   protection_reason_parts=[])
    return row


def publish(conn, protected=False):
    identifiers = seed_items(conn)
    rows = [display_row(identifiers[title], title, size, rating, played,
                        protected=protected)
            for title, size, _added, rating, played in ITEMS]
    report = json.dumps({
        'sync': {'status': 'finished'}, 'enrichment': {'status': 'finished'},
        'detection': {'status': 'finished', 'counts': {
            'candidates': 0 if protected else len(rows),
            'protected': len(rows) if protected else 0,
            'candidate_rows': [] if protected else rows,
            'protected_rows': rows if protected else []}},
        'recheck': {'status': 'finished'}, 'deletion': {'status': 'finished'},
    })
    conn.execute(
        "INSERT INTO scan_runs (started_at, finished_at, status, mode, trigger,"
        " candidates_found, report) VALUES (?, ?, 'finished', 'dry_run', 'manual', ?, ?)",
        (NOW.isoformat(), NOW.isoformat(), 0 if protected else len(rows), report))
    conn.commit()
    return identifiers


def publish_leaving(conn):
    from datetime import timedelta
    identifiers = seed_items(conn)
    for title, media_item_id in identifiers.items():
        unit = UNITS[title]
        facts = json.dumps({'unit': unit, 'seasons': [1] if unit == 'seasons' else []})
        candidate = conn.execute(
            "INSERT INTO candidates (media_item_id, category, reason, facts)"
            " VALUES (?, 'never_watched', 'A reason.', ?)", (media_item_id, facts)).lastrowid
        due = (NOW + timedelta(days=DUE_OFFSET_DAYS[title])).isoformat()
        conn.execute(
            'INSERT INTO removal_requests (media_item_id, candidate_id, category, reason,'
            ' grace_days, due_at, marked_at) VALUES (?, ?, ?, ?, ?, ?, ?)',
            (media_item_id, candidate, 'never_watched', 'A reason.', 14, due,
             NOW.isoformat()))
    conn.commit()
    return identifiers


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
