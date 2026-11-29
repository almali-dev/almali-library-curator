"""#197: a row action moves the row without reloading the page.

Owner, verbatim: "Quan es marca una peli o serie a conservar o eliminar sembla
que es recarrega la pàgina i va a la peli o serie seguent. Està bé anar a la
seguent, però no recarregant tot". A script sends the row's form in the
background (``X-Requested-With: fetch``); the server answers JSON instead of
redirecting, and the page removes the row, updates the tab counts, shows the
outcome and moves the focus to the next row. Without scripts, the form posts
and redirects exactly as before.
"""
from __future__ import annotations

from html import unescape
import re

import pytest

from almali_library_curator.i18n import translate
import test_sort_lists as base
from test_row_state import anchor_of, row
from test_sort_lists import page

FETCH = {'X-Requested-With': 'fetch'}


def row_form(html, anchor, action):
    form = re.search(r'<form method="post" action="([^"]*/' + action + r'[^"]*)"([^>]*)>(.*?)</form>',
                     row(html, anchor), re.S)
    assert form, (anchor, action)
    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', form.group(3)))
    return form.group(1).replace('&amp;', '&'), form.group(2), fields


# -- the server answers a background action with JSON --------------------------

def test_a_background_keep_answers_json_and_leaves_no_flash_behind(app, conn, client):
    identifiers = base.publish(conn)
    html = page(client, tab='candidates').get_data(as_text=True)
    url, _attributes, fields = row_form(html, anchor_of(identifiers, 'Alpha'), 'keep-forever')

    response = client.post(url, data=fields, headers=FETCH)

    assert response.status_code == 200
    assert response.is_json
    assert response.get_json() == {'ok': True,
                                   'message': translate('web.flash.keep_forever', 'en')}
    # The outcome is shown by the script; it must not reappear on the next page.
    landing = page(client, tab='candidates').get_data(as_text=True)
    assert '<div class="flash-region">' not in landing
    assert 'Alpha' not in base.titles(landing)


def test_a_background_mark_answers_json(app, conn, client):
    identifiers = base.publish(conn)
    html = page(client, tab='candidates').get_data(as_text=True)
    url, _attributes, fields = row_form(html, anchor_of(identifiers, 'Beta'), 'mark')

    response = client.post(url, data=fields, headers=FETCH)

    assert response.is_json and response.get_json()['ok'] is True
    assert 'Beta' in base.titles(page(client, tab='leaving_soon').get_data(as_text=True))


def test_a_background_action_that_fails_answers_its_error(app, conn, client):
    base.publish(conn)

    response = client.post('/items/999999/keep-forever?lang=en', data={'unit': 'movie'},
                           headers=FETCH)

    assert response.is_json
    body = response.get_json()
    assert body['ok'] is False
    assert body['message'] == translate('web.flash.invalid_scope', 'en')


def test_a_plain_post_still_redirects(app, conn, client):
    identifiers = base.publish(conn)
    html = page(client, tab='candidates').get_data(as_text=True)
    url, _attributes, fields = row_form(html, anchor_of(identifiers, 'Alpha'), 'keep-forever')

    response = client.post(url, data=fields)

    assert response.status_code == 303


# -- the forms say where their row goes ---------------------------------------

def test_each_row_form_names_the_list_its_row_moves_to(app, conn, client):
    identifiers = base.publish(conn)
    html = page(client, tab='candidates').get_data(as_text=True)

    _url, keep, _fields = row_form(html, anchor_of(identifiers, 'Alpha'), 'keep-forever')
    _url, mark, _fields = row_form(html, anchor_of(identifiers, 'Alpha'), 'mark')
    assert 'data-moves-to="protected"' in keep
    assert 'data-moves-to="leaving_soon"' in mark

    url, _attributes, fields = row_form(html, anchor_of(identifiers, 'Alpha'), 'keep-forever')
    client.post(url, data=fields)
    protected = page(client, tab='protected').get_data(as_text=True)
    _url, undo, _fields = row_form(protected, anchor_of(identifiers, 'Alpha'), 'undo-keep-forever')
    assert 'data-moves-to="candidates"' in undo


def test_a_leaving_soon_keep_moves_its_row_back_to_candidates(app, conn, client):
    base.publish_leaving(conn)

    html = page(client, tab='leaving_soon').get_data(as_text=True)

    forms = re.findall(r'<form method="post" action="[^"]*/keep[^"]*"([^>]*)>', html)
    assert forms and all('data-moves-to="candidates"' in attributes for attributes in forms)


def test_the_page_loads_the_row_actions_script(app, conn, client):
    base.publish(conn)

    html = page(client, tab='candidates').get_data(as_text=True)

    assert re.search(r'<script src="/static/js/row-actions\.js\?v=[^"]+" defer></script>', html)
    # The templates the script fills in for each outcome, already translated.
    assert re.search(r'<template data-flash-template="success">', html)
    assert re.search(r'<template data-flash-template="error">', html)
    assert unescape(translate('flash.dismiss', 'en')) in unescape(html)
