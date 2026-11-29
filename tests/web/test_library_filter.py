"""#183: every Library card names its Plex library, and the lists filter by it.

Owner request: "saber en quina biblioteca està la serie o la película, i que
es pogues seleccionar també". The library travels in the ``library`` query
parameter (its Plex key), combines with the type, the category and the sort,
shows a count per library, and survives the tabs, the other filters, the
pager and a row action. An unknown value shows every library.
"""
from __future__ import annotations

from html import unescape
import re
from urllib.parse import parse_qs, urlsplit

import pytest

from almali_library_curator.i18n import load_catalogs, translate
import test_type_filter as typed
from test_sort_lists import page, sort_hrefs, titles

# Movies (key 1): Alpha, Gamma. Kids (key 2): Beta, Delta.
LIBRARY_OF = {'Alpha': 'Movies', 'Gamma': 'Movies', 'Beta': 'Kids', 'Delta': 'Kids'}
LIBRARY_NAV = re.compile(r'<nav class="category-filters library-filters" aria-label="([^"]*)">'
                         r'(.*?)</nav>', re.S)


def into_two_libraries(conn, identifiers):
    kids = conn.execute("INSERT INTO libraries (plex_key, title, section_type, protected)"
                        " VALUES ('2', 'Kids', 'movie', 0)").lastrowid
    for title in ('Beta', 'Delta'):
        conn.execute('UPDATE media_items SET library_id = ? WHERE id = ?',
                     (kids, identifiers[title]))
    conn.commit()
    return identifiers


def publish(conn, protected=False):
    return into_two_libraries(conn, typed.publish(conn, protected=protected))


def publish_leaving(conn):
    return into_two_libraries(conn, typed.publish_leaving(conn))


def library_links(html):
    """Each library button: its href, its count, its words and whether it is active."""
    match = LIBRARY_NAV.search(html)
    assert match, html[:400]
    links = {}
    for classes, href, body in re.findall(
            r'<a class="btn filter-button([^"]*)" href="([^"]+)"[^>]*>(.*?)</a>',
            match.group(2), re.S):
        href = href.replace('&amp;', '&')
        key = parse_qs(urlsplit(href).query).get('library', ['all'])[0]
        count = re.search(r'<span class="count">(\d+)</span>', body).group(1)
        words = unescape(re.sub(r'<[^>]+>', '', re.sub(r'<span class="count">.*?</span>', '',
                                                         body, flags=re.S))).strip()
        links[key] = (href, count, words, 'active' in classes)
    return links


def card_libraries(html):
    """The library each rendered card names, by title."""
    names = {}
    for article in re.findall(r'<article class="candidate-row card[^"]*"[^>]*>(.*?)</article>',
                              html, re.S):
        title = re.search(r'<h3 class="candidate-title">([^<]+)</h3>', article).group(1)
        library = re.search(r'<dt[^>]*>' + re.escape(translate('item.library', 'en'))
                            + r'</dt>\s*<dd[^>]*>(.*?)</dd>', article, re.S)
        names[title] = (re.sub(r'<[^>]+>', '', library.group(1)).strip()
                        if library else None)
    return names


# -- the name on every card ---------------------------------------------------

@pytest.mark.parametrize('tab,publisher', [
    ('candidates', publish), ('protected', lambda conn: publish(conn, protected=True)),
    ('leaving_soon', publish_leaving)])
def test_every_card_names_its_library(app, conn, client, tab, publisher):
    publisher(conn)

    html = page(client, tab=tab).get_data(as_text=True)

    # Leaving soon titles a seasons row with its seasons.
    expected = dict(LIBRARY_OF)
    if tab == 'leaving_soon':
        expected['Gamma S1'] = expected.pop('Gamma')
    assert card_libraries(html) == expected


# -- each library selects its rows ---------------------------------------------

@pytest.mark.parametrize('tab,protected', [('candidates', False), ('protected', True)])
@pytest.mark.parametrize('key,expected', [('all', ['Delta', 'Alpha', 'Gamma', 'Beta']),
                                          ('1', ['Alpha', 'Gamma']),
                                          ('2', ['Delta', 'Beta'])])
def test_each_library_selects_its_rows(app, conn, client, tab, protected, key, expected):
    publish(conn, protected=protected)

    response = page(client, tab=tab, library=key)
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert titles(html) == expected
    assert [name for name, link in library_links(html).items() if link[3]] == [key]


def test_the_library_filter_selects_the_leaving_soon_rows(app, conn, client):
    publish_leaving(conn)

    html = page(client, tab='leaving_soon', library='1').get_data(as_text=True)

    # The soonest deletion first, Movies only (a seasons row names its seasons).
    assert titles(html) == ['Gamma S1', 'Alpha']
    counts = {key: link[1] for key, link in library_links(html).items()}
    assert counts == {'all': '4', '1': '2', '2': '2'}


def test_the_buttons_name_each_library_with_its_count(app, conn, client):
    publish(conn)

    links = library_links(page(client, tab='candidates').get_data(as_text=True))

    assert {key: (link[1], link[2]) for key, link in links.items()} == {
        'all': ('4', translate('library.all', 'en')),
        '1': ('2', 'Movies'),
        '2': ('2', 'Kids'),
    }


# -- combined with the other filters --------------------------------------------

def test_the_counts_follow_the_type_and_the_type_counts_follow_the_library(app, conn, client):
    publish(conn)

    html = page(client, tab='candidates', type='movie', library='2').get_data(as_text=True)

    # Movies are Alpha (Movies) and Delta (Kids).
    assert titles(html) == ['Delta']
    counts = {key: link[1] for key, link in library_links(html).items()}
    assert counts == {'all': '2', '1': '1', '2': '1'}
    type_counts = {name: count for name, (_h, count, _a) in typed.type_links(html).items()}
    assert type_counts == {'all': '2', 'movie': '1', 'series': '1', 'seasons': '0'}


def test_the_library_combines_with_the_category(app, conn, client):
    publish(conn)

    html = page(client, tab='candidates', category='never_watched',
                library='1').get_data(as_text=True)

    # never_watched is everything but Beta: Alpha, Gamma in Movies.
    assert titles(html) == ['Alpha', 'Gamma']
    assert typed.category_counts(html)['stalled_series'] == '0'


def test_every_link_keeps_the_chosen_library(app, conn, client):
    publish(conn)

    html = page(client, tab='candidates', library='2', type='movie', sort='age',
                category='never_watched').get_data(as_text=True)

    tabs = [href.replace('&amp;', '&')
            for href in re.findall(r'<a class="tab-link[^"]*" href="([^"]+)"', html)]
    assert len(tabs) == 3 and all('library=2' in href for href in tabs), tabs
    assert all('library=2' in href for href in typed.category_links(html))
    assert all('library=2' in href for href, _c, _a in typed.type_links(html).values())
    assert all('library=2' in href for href in sort_hrefs(html).values())
    reverse = re.search(r'<a class="btn sort-reverse[^"]*" href="([^"]+)"', html)
    assert reverse and 'library=2' in reverse.group(1).replace('&amp;', '&')
    # The library buttons keep the other filters.
    for key, (href, _count, _words, _active) in library_links(html).items():
        assert 'type=movie' in href and 'sort=age' in href and 'category=never_watched' in href
        assert ('library=' in href) == (key != 'all'), href


def test_the_pager_keeps_the_chosen_library(app, conn, client):
    import json
    identifiers = publish(conn)
    rows = [typed.display_row(identifiers['Alpha'], 'Alpha', 100 + index, 5.0, None)
            for index in range(56)]
    for index, row in enumerate(rows):
        row['title'] = f'Extra {index:02d}'
    report = json.loads(conn.execute('SELECT report FROM scan_runs').fetchone()[0])
    report['detection']['counts']['candidate_rows'].extend(rows)
    report['detection']['counts']['candidates'] += len(rows)
    conn.execute('UPDATE scan_runs SET report = ?', (json.dumps(report),))
    conn.commit()

    first = page(client, tab='candidates', library='1').get_data(as_text=True)
    next_href = re.search(r'rel="next" href="([^"]+)"', first).group(1).replace('&amp;', '&')
    second = client.get(next_href).get_data(as_text=True)

    assert 'library=1' in next_href
    # The 56 extra rows (Alpha's item, Movies) largest first, then Alpha and Gamma.
    assert titles(second) == [f'Extra {i:02d}' for i in range(5, -1, -1)] + ['Alpha', 'Gamma']


@pytest.mark.parametrize('tab,form_action,publisher', [
    ('candidates', '/mark', publish), ('leaving_soon', '/keep', publish_leaving)])
def test_a_row_action_returns_to_the_same_library(app, conn, client, tab, form_action,
                                                  publisher):
    publisher(conn)
    html = page(client, tab=tab, library='2').get_data(as_text=True)
    form = re.search(r'<form method="post" action="([^"]*' + form_action
                     + r'[^"]*)"[^>]*>(.*?)</form>', html, re.S)
    assert form, html[:400]
    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"',
                             form.group(2)))
    assert fields['library'] == '2'

    response = client.post(form.group(1).replace('&amp;', '&'), data=fields)

    assert response.status_code == 303
    location = response.headers['Location']
    assert 'library=2' in location and f'tab={tab}' in location
    landing = client.get(location.split('#')[0]).get_data(as_text=True)
    assert library_links(landing)['2'][3]


def test_a_posted_bogus_library_is_dropped(app, conn, client):
    publish(conn)
    html = page(client, tab='candidates').get_data(as_text=True)
    form = re.search(r'<form method="post" action="([^"]*/mark[^"]*)"[^>]*>(.*?)</form>', html, re.S)
    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"',
                             form.group(2)))
    fields['library'] = '"><script>'

    response = client.post(form.group(1).replace('&amp;', '&'), data=fields)

    assert response.status_code == 303
    assert 'library=' not in response.headers['Location']


@pytest.mark.parametrize('value', ('99', 'bogus', ''))
def test_an_unknown_library_shows_every_library(app, conn, client, value):
    publish(conn)

    response = page(client, tab='candidates', library=value)
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert titles(html) == ['Delta', 'Alpha', 'Gamma', 'Beta']
    assert library_links(html)['all'][3]


# -- translated ---------------------------------------------------------------------

@pytest.mark.parametrize('locale', ('en', 'ca', 'es'))
def test_the_library_filter_and_name_are_translated(app, conn, client, locale):
    publish(conn)

    html = page(client, tab='candidates', lang=locale).get_data(as_text=True)

    label = unescape(LIBRARY_NAV.search(html).group(1))
    assert label == translate('library.label', locale)
    assert library_links(html)['all'][2] == translate('library.all', locale)
    assert ('>' + translate('item.library', locale) + '</dt>') in unescape(html)


def test_the_three_catalogs_share_the_library_keys():
    catalogs = load_catalogs()
    for locale in ('en', 'ca', 'es'):
        assert {'library.label', 'library.all', 'item.library'} <= set(catalogs[locale]), locale
