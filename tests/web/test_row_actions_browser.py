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


# -- #201, #202, #203, #205: focus, outcome, counts and scrolling ---------------

@pytest.fixture()
def fresh_server(tmp_path_factory):
    """A server per test: these tests move rows and must not share them."""
    with pytest.MonkeyPatch.context() as monkeypatch:
        yield from _serve_demo(tmp_path_factory, monkeypatch, plex=True,
                               seed=lambda app, conn: base.publish(conn))


def open_page(chromium, server, path):
    context, page = signed_in_page(chromium, server, 1280, 900)
    page.goto(f'{server}{path}')
    page.evaluate('() => { window.__stillHere = true; }')
    return context, page


def active_element(page):
    return page.evaluate(
        '() => ({tag: document.activeElement.tagName,'
        ' row: (document.activeElement.closest(".candidate-row") || {}).id || null})')


def test_focus_skips_a_row_without_buttons(chromium, fresh_server):
    """#201: the focus lands on the nearest row that has a button, never on body."""
    context, page = open_page(chromium, fresh_server, '/?tab=candidates&lang=en')
    try:
        rows = page.locator('.candidate-row')
        third = rows.nth(1).get_attribute('id')
        # A row with no action between the pressed row and the next one.
        page.evaluate('() => { const row = document.querySelector(".candidate-row");'
                      ' const bare = document.createElement("article");'
                      ' bare.className = "candidate-row card"; bare.id = "bare";'
                      ' bare.innerHTML = "<h3 class=\\"candidate-title\\">Bare</h3>";'
                      ' row.after(bare); }')
        rows.first.locator('form[data-moves-to="protected"] button').click()
        expect(page.locator(f'#{third} .row-actions button').first).to_be_focused()
    finally:
        context.close()


def test_a_cancelled_row_is_not_the_next_row(chromium, fresh_server):
    """#201: a list whose last active row moves shows its empty state, and #202:
    the outcome survives the reload that draws it."""
    context, page = open_page(chromium, fresh_server, '/?tab=candidates&per_page=1&lang=en')
    try:
        page.evaluate('() => { const row = document.querySelector(".candidate-row");'
                      ' const gone = document.createElement("article");'
                      ' gone.className = "candidate-row card cancelled-row";'
                      ' row.after(gone); }')
        page.locator('form[data-moves-to="protected"] button').first.click()
        page.wait_for_function('() => window.__stillHere !== true')
        page.wait_for_load_state()
        expect(page.locator('.flash-region')).to_contain_text(
            translate('web.flash.keep_forever', 'en'))
    finally:
        context.close()


def test_a_refused_action_returns_the_focus_to_its_button(chromium, fresh_server):
    """#201: after an error the pressed button has the focus again."""
    context, page = open_page(chromium, fresh_server, '/?tab=candidates&lang=en')
    try:
        page.evaluate('() => { const form = document.querySelector(\'form[data-moves-to="protected"]\');'
                      ' form.action = form.action.replace(/items\\/\\d+/, "items/999999"); }')
        button = page.locator('.candidate-row').first.locator('form[data-moves-to="protected"] button')
        button.click()
        expect(page.locator('.flash-region [role="alert"]')).to_be_visible()
        expect(button).to_be_focused()
        expect(button).to_be_enabled()
    finally:
        context.close()


def test_the_outcome_is_announced_with_the_title(chromium, fresh_server):
    """#202: one persistent polite region carries the outcome, naming the item."""
    context, page = open_page(chromium, fresh_server, '/?tab=candidates&lang=en')
    try:
        announcer = page.locator('[data-row-announcer="polite"]')
        expect(announcer).to_have_count(1)
        assert announcer.get_attribute('aria-live') == 'polite'
        title = page.locator('.candidate-row .candidate-title').first.inner_text()
        title = title.split(' (')[0]
        page.locator('.candidate-row').first.locator(
            'form[data-moves-to="protected"] button').click()
        expect(announcer).to_contain_text(title)
        expect(announcer).to_contain_text(translate('web.flash.keep_forever', 'en'))
        # The visible notice is not a second live region.
        assert page.locator('.flash-region [role="status"]').count() == 0
        expect(page.locator('.flash-region')).to_contain_text(title)
    finally:
        context.close()


def test_the_pressed_button_says_it_is_working(chromium, fresh_server):
    """#202: while the request runs, the pressed button shows the working label."""
    context, page = open_page(chromium, fresh_server, '/?tab=candidates&lang=en')
    try:
        held = []
        page.route('**/keep-forever*', lambda route: held.append(route))
        button = page.locator('.candidate-row').first.locator('form[data-moves-to="protected"] button')
        button.click()
        expect(button).to_have_text(translate('action.working', 'en'))
        expect(button).to_have_attribute('aria-busy', 'true')
        held[0].continue_()
        expect(page.locator('.candidate-row')).to_have_count(3)
    finally:
        context.close()


def test_a_server_error_reloads_with_a_generic_error_and_never_posts_again(
        chromium, fresh_server):
    """#202: a 5xx is not re-posted; the page reloads and says what happened."""
    context, page = open_page(chromium, fresh_server, '/?tab=candidates&lang=en')
    try:
        posts = []
        page.on('request', lambda request: posts.append(request.url)
                if request.method == 'POST' else None)
        page.route('**/keep-forever*', lambda route: route.fulfill(status=500, body='boom'))
        page.locator('.candidate-row').first.locator(
            'form[data-moves-to="protected"] button').click()
        page.wait_for_function('() => window.__stillHere !== true')
        page.wait_for_load_state()
        expect(page.locator('.flash-region [role="alert"]')).to_contain_text(
            translate('web.flash.row_action_unknown', 'en'))
        assert len(posts) == 1, posts
    finally:
        context.close()


def test_every_count_follows_the_move(chromium, fresh_server):
    """#203: the pager total and the filter counts follow, not only the tabs."""
    context, page = open_page(chromium, fresh_server, '/?tab=candidates&per_page=2&lang=en')
    try:
        def number(selector):
            return int(re.search(r'\d+', page.locator(selector).first.inner_text()).group(0))

        total = number('.pager-total')
        all_filter = number('.category-filters:not(.sort-filters) a.active .count')
        page.locator('.candidate-row').first.locator(
            'form[data-moves-to="protected"] button').click()
        expect(page.locator('.pager-total')).to_contain_text(str(total - 1))
        expect(page.locator('.category-filters:not(.sort-filters) a.active .count').first
               ).to_have_text(str(all_filter - 1))
        assert page.evaluate('() => window.__stillHere === true')
    finally:
        context.close()


def test_a_row_scrolls_clear_of_the_sticky_message_bar(chromium, fresh_server):
    """#205: an anchored or focused row keeps a margin for the message bar."""
    context, page = open_page(chromium, fresh_server, '/?tab=candidates&lang=en')
    try:
        margin = page.evaluate('() => parseFloat(getComputedStyle('
                               'document.querySelector(".candidate-row")).scrollMarginTop)')
        assert margin >= 64
    finally:
        context.close()
