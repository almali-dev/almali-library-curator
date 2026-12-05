"""#197: in a real browser, a row action moves the row without a reload."""
from __future__ import annotations

import re

from playwright.sync_api import expect

from almali_library_curator.i18n import translate
import pytest

import test_sort_lists as base
from test_browser_layout import _serve_demo, chromium, signed_in_page  # noqa: F401


@pytest.fixture(scope='module')
def rows_server(tmp_path_factory):
    """The real app over rows whose items are stored, so the actions succeed."""
    with pytest.MonkeyPatch.context() as monkeypatch:
        yield from _serve_demo(tmp_path_factory, monkeypatch, plex=True,
                               seed=lambda app, conn: base.publish(conn))


def tab_count(page, tab):
    text = page.locator(f'.tab-link[href*="tab={tab}"] .count').first.inner_text()
    return int(re.search(r'\d+', text).group(0))


def test_keeping_a_row_moves_it_without_reloading_and_focuses_the_next(chromium, rows_server):
    context, page = signed_in_page(chromium, rows_server, 1280, 900)
    try:
        page.goto(f'{rows_server}/?tab=candidates&lang=en')
        page.evaluate('() => { window.__stillHere = true; }')
        rows = page.locator('.candidate-row')
        before = rows.count()
        assert before >= 2
        second_title = rows.nth(1).locator('.candidate-title').inner_text()
        candidates, protected = tab_count(page, 'candidates'), tab_count(page, 'protected')

        rows.first.locator('form[data-moves-to="protected"] button').click()
        expect(rows).to_have_count(before - 1)

        # No navigation happened: the page's own state survived the action.
        assert page.evaluate('() => window.__stillHere === true')
        assert (tab_count(page, 'candidates'), tab_count(page, 'protected')) == (
            candidates - 1, protected + 1)
        assert translate('web.flash.keep_forever', 'en') in page.locator('.flash-region').inner_text()
        # The focus is on the row that took its place.
        focused_row_title = page.evaluate(
            '() => document.activeElement.closest(".candidate-row")'
            '.querySelector(".candidate-title").innerText')
        assert focused_row_title == second_title
    finally:
        context.close()


def test_a_refused_action_keeps_the_row_and_shows_why(chromium, rows_server):
    """The demo's own rows have no stored item: the error path, no reload."""
    context, page = signed_in_page(chromium, rows_server, 1280, 900)
    try:
        page.goto(f'{rows_server}/?tab=candidates&lang=en')
        page.evaluate('() => { window.__stillHere = true; }')
        rows = page.locator('.candidate-row')
        before = rows.count()
        # A form whose item no longer exists: point it at a missing id.
        page.evaluate('() => { const form = document.querySelector(\'form[data-moves-to="protected"]\');'
                      ' form.action = form.action.replace(/items\\/\\d+/, "items/999999"); }')

        rows.first.locator('form[data-moves-to="protected"] button').click()
        expect(page.locator('.flash-region [role="alert"]')).to_contain_text(
            translate('web.flash.invalid_scope', 'en'))

        assert rows.count() == before
        assert page.evaluate('() => window.__stillHere === true')
    finally:
        context.close()
