"""#182: a kept or marked Candidates row says so, row by row.

"Keep forever" writes a protection, and the Candidates list is the cached
scan, rebuilt only by the next scan. Until then, the row itself shows a
"Kept forever" state badge and offers only "Undo keep forever"; a row with
an open removal shows a "To delete" badge (#188) beside its Undo button. Any number of
rows keep their own state at once: the outline of the last action is no
longer the only sign that something happened.
"""
from __future__ import annotations

from html import unescape
import re

import pytest

from almali_library_curator.i18n import load_catalogs, translate
import test_sort_lists as base
import test_type_filter as typed
from test_sort_lists import page


def row(html: str, anchor: str) -> str:
    match = re.search(r'<article class="candidate-row card" id="' + re.escape(anchor)
                      + r'">(.*?)</article>', html, re.S)
    assert match, (anchor, html[:400])
    return match.group(1)


def state_badges(fragment: str) -> list[str]:
    return [unescape(re.sub(r'<[^>]+>', '', text)).strip()
            for text in re.findall(r'<span class="badge badge-state[^"]*">(.*?)</span>',
                                   fragment, re.S)]


def form_actions(fragment: str) -> list[str]:
    return [action.replace('&amp;', '&').split('?')[0].rsplit('/', 1)[-1]
            for action in re.findall(r'<form method="post" action="([^"]+)"', fragment)]


def post_row_action(client, html: str, anchor: str, action: str):
    form = re.search(r'<form method="post" action="([^"]*/' + action + r'[^"]*)">(.*?)</form>',
                     row(html, anchor), re.S)
    assert form, (anchor, action)
    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"',
                             form.group(2)))
    response = client.post(form.group(1).replace('&amp;', '&'), data=fields)
    assert response.status_code == 303
    return client.get(response.headers['Location'].split('#')[0]).get_data(as_text=True)


def anchor_of(identifiers, title, unit='movie', seasons=()):
    return '-'.join(['item', str(identifiers[title]), unit, *map(str, seasons)])


def test_each_kept_row_keeps_its_own_badge(app, conn, client):
    identifiers = base.publish(conn)
    html = page(client, tab='candidates').get_data(as_text=True)

    html = post_row_action(client, html, anchor_of(identifiers, 'Alpha'), 'keep-forever')
    html = post_row_action(client, html, anchor_of(identifiers, 'Beta'), 'keep-forever')

    kept = translate('state.kept_forever', 'en')
    for title in ('Alpha', 'Beta'):
        fragment = row(html, anchor_of(identifiers, title))
        assert state_badges(fragment) == [kept], title
        # Only the undo is offered: neither keeping again nor a removal.
        assert form_actions(fragment) == ['undo-keep-forever'], title
    for title in ('Gamma', 'Delta'):
        fragment = row(html, anchor_of(identifiers, title))
        assert state_badges(fragment) == [], title
        assert form_actions(fragment) == ['keep-forever', 'mark'], title


def test_undoing_the_keep_brings_the_row_back_to_a_plain_candidate(app, conn, client):
    identifiers = base.publish(conn)
    html = page(client, tab='candidates').get_data(as_text=True)
    html = post_row_action(client, html, anchor_of(identifiers, 'Alpha'), 'keep-forever')

    html = post_row_action(client, html, anchor_of(identifiers, 'Alpha'), 'undo-keep-forever')

    fragment = row(html, anchor_of(identifiers, 'Alpha'))
    assert state_badges(fragment) == []
    assert form_actions(fragment) == ['keep-forever', 'mark']


def test_a_marked_row_shows_its_marked_badge(app, conn, client):
    identifiers = base.publish(conn)
    base.open_request(conn, identifiers['Gamma'], 5)
    base.open_request(conn, identifiers['Delta'], 9)

    html = page(client, tab='candidates').get_data(as_text=True)

    marked = translate('state.marked', 'en')
    for title in ('Gamma', 'Delta'):
        fragment = row(html, anchor_of(identifiers, title))
        assert state_badges(fragment) == [marked], title
        assert form_actions(fragment) == ['keep-forever', 'undo'], title
    assert state_badges(row(html, anchor_of(identifiers, 'Alpha'))) == []


def test_the_kept_badge_follows_the_exact_seasons_scope(app, conn, client):
    identifiers = typed.publish(conn)
    seasons_anchor = anchor_of(identifiers, 'Gamma', 'seasons', (1,))
    # The protection Keep forever writes for a seasons row (this seed has no
    # episodes, so the route itself would refuse the scope).
    conn.execute("INSERT INTO protections (kind, media_item_id, detail)"
                 " VALUES ('keep_forever', ?, 'seasons:1')", (identifiers['Gamma'],))
    conn.commit()

    html = page(client, tab='candidates').get_data(as_text=True)

    assert state_badges(row(html, seasons_anchor)) == [translate('state.kept_forever', 'en')]
    # The whole series row of another item is untouched.
    assert state_badges(row(html, anchor_of(identifiers, 'Beta', 'series'))) == []


def test_a_keep_of_other_seasons_does_not_mark_this_row(app, conn, client):
    identifiers = typed.publish(conn)
    conn.execute("INSERT INTO protections (kind, media_item_id, detail)"
                 " VALUES ('keep_forever', ?, 'seasons:2')", (identifiers['Gamma'],))
    conn.commit()

    html = page(client, tab='candidates').get_data(as_text=True)

    assert state_badges(row(html, anchor_of(identifiers, 'Gamma', 'seasons', (1,)))) == []


@pytest.mark.parametrize('locale', ('en', 'ca', 'es'))
def test_the_kept_badge_is_translated(app, conn, client, locale):
    identifiers = base.publish(conn)
    conn.execute("INSERT INTO protections (kind, media_item_id, detail)"
                 " VALUES ('keep_forever', ?, 'movie')", (identifiers['Alpha'],))
    conn.commit()

    html = page(client, tab='candidates', lang=locale).get_data(as_text=True)

    assert state_badges(row(html, anchor_of(identifiers, 'Alpha'))) == [
        translate('state.kept_forever', locale)]


def test_the_three_catalogs_share_the_kept_state():
    catalogs = load_catalogs()
    for locale in ('en', 'ca', 'es'):
        assert 'state.kept_forever' in catalogs[locale], locale


@pytest.mark.parametrize('locale,words', [('es', 'A eliminar'), ('ca', 'Per eliminar'),
                                          ('en', 'To delete')])
def test_the_marked_badge_says_it_is_for_deletion(app, conn, client, locale, words):
    """Owner: "Marcado" did not say whether it was to delete or to keep."""
    identifiers = base.publish(conn)
    base.open_request(conn, identifiers['Gamma'], 5)

    html = page(client, tab='candidates', lang=locale).get_data(as_text=True)

    assert state_badges(row(html, anchor_of(identifiers, 'Gamma'))) == [words]
