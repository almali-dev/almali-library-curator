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
import json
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
    form = re.search(r'<form method="post" action="([^"]*/' + action + r'[^"]*)"[^>]*>(.*?)</form>',
                     row(html, anchor), re.S)
    assert form, (anchor, action)
    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"',
                             form.group(2)))
    response = client.post(form.group(1).replace('&amp;', '&'), data=fields)
    assert response.status_code == 303
    return client.get(response.headers['Location'].split('#')[0]).get_data(as_text=True)


def anchor_of(identifiers, title, unit='movie', seasons=()):
    return '-'.join(['item', str(identifiers[title]), unit, *map(str, seasons)])


# -- #195: a kept row moves to Protected and a marked row to Leaving soon at
#    once. Owner: "millor passar-la a la llista de conservar i a la de se'n
#    van de forma automàtica" (this replaces #182's "Es queda amb insígnia").

def tab_titles(client, tab, **params):
    return base.titles(page(client, tab=tab, **params).get_data(as_text=True))


def tab_count(html, tab):
    match = re.search(r'<a class="tab-link[^"]*" href="[^"]*tab=' + tab
                      + r'[^"]*"[^>]*>.*?<span class="count">· (\d+)</span>', html, re.S)
    assert match, tab
    return int(match.group(1))


def test_keeping_rows_moves_them_to_protected_at_once(app, conn, client):
    identifiers = base.publish(conn)
    html = page(client, tab='candidates').get_data(as_text=True)

    html = post_row_action(client, html, anchor_of(identifiers, 'Alpha'), 'keep-forever')
    html = post_row_action(client, html, anchor_of(identifiers, 'Beta'), 'keep-forever')

    assert base.titles(html) == ['Delta', 'Gamma']
    assert (tab_count(html, 'candidates'), tab_count(html, 'protected')) == (2, 2)
    protected = page(client, tab='protected').get_data(as_text=True)
    assert sorted(base.titles(protected)) == ['Alpha', 'Beta']
    for title in ('Alpha', 'Beta'):
        fragment = row(protected, anchor_of(identifiers, title))
        assert form_actions(fragment) == ['undo-keep-forever'], title
        assert translate('protection.reason.keep_forever', 'en') in unescape(fragment)


def test_undoing_the_keep_moves_the_row_back_to_candidates(app, conn, client):
    identifiers = base.publish(conn)
    html = page(client, tab='candidates').get_data(as_text=True)
    post_row_action(client, html, anchor_of(identifiers, 'Alpha'), 'keep-forever')
    protected = page(client, tab='protected').get_data(as_text=True)

    post_row_action(client, protected, anchor_of(identifiers, 'Alpha'), 'undo-keep-forever')

    assert 'Alpha' in tab_titles(client, 'candidates')
    assert 'Alpha' not in tab_titles(client, 'protected')
    fragment = row(page(client, tab='candidates').get_data(as_text=True),
                   anchor_of(identifiers, 'Alpha'))
    assert form_actions(fragment) == ['keep-forever', 'mark']


def test_a_marked_row_leaves_candidates_for_leaving_soon(app, conn, client):
    identifiers = base.publish(conn)
    base.open_request(conn, identifiers['Gamma'], 5)
    base.open_request(conn, identifiers['Delta'], 9)

    html = page(client, tab='candidates').get_data(as_text=True)

    assert base.titles(html) == ['Alpha', 'Beta']
    assert tab_count(html, 'candidates') == 2
    # The category counts follow: Gamma and Delta were never_watched.
    assert re.search(r'category=never_watched[^"]*"[^>]*>.*?<span class="count">1</span>',
                     html, re.S)
    assert sorted(tab_titles(client, 'leaving_soon')) == ['Delta', 'Gamma']


def test_a_marked_row_stays_out_of_candidates_after_the_next_scan(app, conn, client):
    identifiers = base.publish(conn)
    base.open_request(conn, identifiers['Gamma'], 5)
    # The next scan publishes the same rows again: detection does not read
    # the removal requests, so Gamma is a candidate row once more.
    report = conn.execute('SELECT report FROM scan_runs ORDER BY id DESC').fetchone()[0]
    conn.execute(
        "INSERT INTO scan_runs (started_at, finished_at, status, mode, trigger,"
        " candidates_found, report) VALUES (?, ?, 'finished', 'dry_run', 'manual', 4, ?)",
        (base.NOW.isoformat(), base.NOW.isoformat(), report))
    conn.commit()

    assert 'Gamma' not in tab_titles(client, 'candidates')


def test_cancelling_the_removal_brings_the_row_back(app, conn, client):
    identifiers = base.publish(conn)
    base.open_request(conn, identifiers['Gamma'], 5)
    leaving = page(client, tab='leaving_soon').get_data(as_text=True)
    form = re.search(r'<form method="post" action="([^"]*/keep[^"]*)"[^>]*>(.*?)</form>', leaving, re.S)
    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', form.group(2)))

    response = client.post(form.group(1).replace('&amp;', '&'), data=fields)

    assert response.status_code == 303

    assert 'Gamma' in tab_titles(client, 'candidates')


def test_a_marked_seasons_row_leaves_only_its_own_scope(app, conn, client):
    identifiers = typed.publish(conn)
    # A removal of season 2 only: the published row is season 1.
    facts = json.dumps({'unit': 'seasons', 'seasons': [2]})
    candidate = conn.execute(
        "INSERT INTO candidates (media_item_id, category, reason, facts)"
        " VALUES (?, 'never_watched', 'A reason.', ?)", (identifiers['Gamma'], facts)).lastrowid
    conn.execute(
        'INSERT INTO removal_requests (media_item_id, candidate_id, category, reason,'
        ' grace_days, due_at, marked_at) VALUES (?, ?, ?, ?, ?, ?, ?)',
        (identifiers['Gamma'], candidate, 'never_watched', 'A reason.', 14,
         base.NOW.isoformat(), base.NOW.isoformat()))
    conn.commit()

    assert 'Gamma' in tab_titles(client, 'candidates')


def test_the_kept_badge_follows_the_series_of_the_kept_scope(app, conn, client):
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


def test_a_keep_of_other_seasons_marks_this_row_too(app, conn, client):
    """AUD-009: keeping one season protects the whole series."""
    identifiers = typed.publish(conn)
    conn.execute("INSERT INTO protections (kind, media_item_id, detail)"
                 " VALUES ('keep_forever', ?, 'seasons:2')", (identifiers['Gamma'],))
    conn.commit()

    html = page(client, tab='candidates').get_data(as_text=True)

    assert state_badges(row(html, anchor_of(identifiers, 'Gamma', 'seasons', (1,)))) == [
        translate('state.kept_forever', 'en')]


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
    """#188: "Marcado" did not say whether it was to delete or to keep. The
    badge now shows on the Leaving soon row (#195)."""
    base.publish_leaving(conn)

    html = page(client, tab='leaving_soon', lang=locale).get_data(as_text=True)

    assert words in [unescape(re.sub(r'<[^>]+>', '', text)).strip() for text in re.findall(
        r'<span class="badge badge-state[^"]*">(.*?)</span>', html, re.S)]
