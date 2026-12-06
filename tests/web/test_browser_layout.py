"""T10 gap (c): 320 px and 44 x 44 px, measured in a real headless browser.

S7: "Works from 320 px wide with no horizontal page scroll; touch targets at
least 44 x 44 px." Every screen is served with seeded demo data and opened in
Chromium at 320 px wide, in English, Catalan and Spanish (the longest strings,
L108 decision 4). The page must not scroll sideways, and every visible link,
button, tab, filter, checkbox, radio, select, input and locale switch must
measure at least 44 x 44 px. The one exemption is a link inside running text
(WCAG 2.5.8's inline exception, L108 decision 2). A checkbox or radio may
meet the rule through its clickable label.

Install the browser extra and Chromium to run these checks. When either is
unavailable they skip locally; ALC_REQUIRE_OPTIONAL_TESTS=1 turns skips into
failures through tests/conftest.py (the reusable CI gate sets this flag).
"""
from dataclasses import replace
import json
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from werkzeug.serving import make_server  # noqa: E402

from almali_library_curator.app import create_app  # noqa: E402
from almali_library_curator.config import Settings, save_settings  # noqa: E402
from almali_library_curator.db import connect  # noqa: E402
from demo_data import configure_arrs, seed_demo  # noqa: E402

# This module's server is module-scoped, so it sets its own login (S17).
BROWSER_USER = "owner"
BROWSER_PASSWORD = "browser-test password 51d2"
WIDTH = 320
TARGET = 44
LOCALES = ("en", "ca", "es")
SCREENS = {
    "candidates": "/",
    "leaving_soon": "/?tab=leaving_soon",
    "protected": "/?tab=protected",
    "history": "/history",
    "duplicates": "/duplicates",
    "connections": "/connections",
    "settings": "/settings",
    "about": "/about",
    "setup_plex": "/setup?step=plex",
    "setup_libraries": "/setup?step=libraries",
    "setup_connections": "/setup?step=connections",
    "not_found": "/no-such-screen",
    "login": "/login",
}

# Measured in the page: overflow and every undersized interactive control.
MEASURE = """
() => {
  const visible = (el) => {
    const style = getComputedStyle(el);
    const box = el.getBoundingClientRect();
    return style.visibility !== 'hidden' && style.display !== 'none' && box.width > 0 && box.height > 0;
  };
  const letters = /[\\p{L}]/u;
  // A link inside running text: inline, and its block has other words.
  const inline = (el) => {
    if (el.tagName !== 'A' || getComputedStyle(el).display !== 'inline') return false;
    if (el.closest('nav, .locale-switcher, .row-actions, .wizard-nav')) return false;
    const block = el.parentElement;
    const rest = Array.from(block.childNodes).filter((node) => node !== el)
      .map((node) => node.textContent).join('');
    return letters.test(rest);
  };
  const controls = document.querySelectorAll(
    'a[href], button, input:not([type=hidden]), select, textarea, summary, [role=tab]');
  const small = [];
  for (const el of controls) {
    if (!visible(el) || inline(el)) continue;
    let target = el;
    if (el.matches('input[type=checkbox], input[type=radio]') && el.closest('label')) {
      target = el.closest('label');
    }
    const box = target.getBoundingClientRect();
    // Half a CSS pixel absorbs subpixel layout rounding (43.99 is 44).
    if (box.width < %(target)d - 0.5 || box.height < %(target)d - 0.5) {
      small.push(`${target.tagName.toLowerCase()}.${target.className || '-'} "${
        (target.textContent || target.name || '').trim().replace(/\\s+/g, ' ').slice(0, 40)
      }" ${Math.round(box.width)}x${Math.round(box.height)}`);
    }
  }
  return {scrollWidth: document.documentElement.scrollWidth, small};
}
""" % {"target": TARGET}


@pytest.fixture(scope="module")
def chromium():
    try:
        manager = sync_api.sync_playwright().start()
    except Exception as error:  # pragma: no cover - depends on the host
        pytest.skip(f"Playwright cannot start: {type(error).__name__}")
    try:
        browser = manager.chromium.launch()
    except Exception as error:  # pragma: no cover - depends on the host
        manager.stop()
        pytest.skip(f"Chromium cannot launch: {type(error).__name__}")
    yield browser
    browser.close()
    manager.stop()


@pytest.fixture(scope="module")
def demo_server(tmp_path_factory):
    """The real app with demo data, served over HTTP on a free local port."""
    with pytest.MonkeyPatch.context() as monkeypatch:
        yield from _serve_demo(tmp_path_factory, monkeypatch, plex=True)


@pytest.fixture(scope="module")
def first_run_server(tmp_path_factory):
    """The same app before Plex is connected: the first-run checklist."""
    with pytest.MonkeyPatch.context() as monkeypatch:
        yield from _serve_demo(tmp_path_factory, monkeypatch, plex=False)


def _serve_demo(tmp_path_factory, monkeypatch, *, plex, seed=None):
    """Serve the app with demo data; ``plex`` writes a working connection.

    S3: a first-run install shows the checklist on the home page and a
    configured one does not, so both are measured. The configured server is
    the default: #65's guarantee (the list starts within the first phone
    screen) is a promise about a working install, while the checklist is the
    first-run page the artboard accepts pushes the list below the fold.
    """
    configure_arrs(monkeypatch)
    if plex:
        monkeypatch.setenv("ALC_PLEX_BASE_URL", "http://plex.invalid:32400")
        monkeypatch.setenv("ALC_PLEX_TOKEN", "plex-token")
    monkeypatch.setenv("ALC_AUTH_USER", BROWSER_USER)
    monkeypatch.setenv("ALC_AUTH_PASSWORD", BROWSER_PASSWORD)
    settings = replace(Settings(config_dir=tmp_path_factory.mktemp("browser") / "config"),
                       scheduler_enabled=False)
    save_settings(settings)
    app = create_app(settings)
    conn = connect(settings.database_path)
    try:
        # #197: a test may seed its own rows (with stored items) instead.
        (seed or seed_demo)(app, conn)
        # The deletions are stopped: the screen that asks before resuming
        # them is one click away (#20).
        conn.execute("INSERT INTO app_meta (key, value) VALUES ('kill_switch', 'on')"
                     " ON CONFLICT(key) DO UPDATE SET value='on'")
        conn.commit()
    finally:
        conn.close()
    # A waiting Plex sign-in: the panel with the polled status line is
    # measured too, on the two screens that show it (#16).
    (settings.config_dir / "plex-signin.json").write_text(json.dumps({
        "version": 1, "state": "pending", "pin_id": 7, "code": "ABCD",
        "client_identifier": "client", "message": None}))
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join(timeout=5)


@pytest.fixture(scope="module")
def narrow(chromium):
    context = chromium.new_context(viewport={"width": WIDTH, "height": 640},
                                   device_scale_factor=1, reduced_motion="reduce")
    yield context.new_page()
    context.close()


@pytest.fixture(scope="module")
def signed_in(demo_server, narrow):
    """The owner signs in once through the real login form."""
    narrow.goto(f"{demo_server}/login")
    narrow.fill("#login-user", BROWSER_USER)
    narrow.fill("#login-password", BROWSER_PASSWORD)
    with narrow.expect_navigation():
        narrow.click("form[action^='/login'] button[type=submit]")
    assert narrow.url.rstrip("/") == demo_server
    return narrow


@pytest.mark.parametrize("locale", LOCALES)
@pytest.mark.parametrize("screen", sorted(SCREENS))
def test_every_screen_fits_320px_with_44px_targets(demo_server, signed_in, screen, locale):
    narrow = signed_in
    path = SCREENS[screen]
    response = narrow.goto(f"{demo_server}{path}{'&' if '?' in path else '?'}lang={locale}")
    assert response.status == (404 if screen == "not_found" else 200)
    narrow.evaluate("document.fonts.ready")
    assert narrow.evaluate("document.documentElement.lang") == locale
    measured = narrow.evaluate(MEASURE)
    assert measured["scrollWidth"] <= WIDTH, measured
    assert measured["small"] == []


def test_the_measure_flags_a_small_control_and_exempts_an_inline_link(narrow):
    # Leave the app document's CSP behind so the calibration styles can apply.
    narrow.goto("about:blank")
    narrow.set_content(
        '<p>Read the <a href="/a">guide</a> first.</p>'
        '<button style="width:30px;height:30px;padding:0">x</button>'
        '<label style="display:block;min-height:44px">'
        '<input type="checkbox" /> A long enough clickable label</label>'
        '<div style="width:400px">wide</div>')
    measured = narrow.evaluate(MEASURE)
    assert measured["scrollWidth"] > WIDTH
    assert measured["small"] == ['button.- "x" 30x30']


@pytest.mark.parametrize("locale", LOCALES)
def test_the_confirmation_screen_fits_320px_with_44px_targets(demo_server, signed_in, locale):
    """#20: the confirmation screen is a screen of the app too."""
    narrow = signed_in
    narrow.goto(f"{demo_server}/settings?lang={locale}")
    # The deletions are stopped: resuming them asks for a confirmation.
    with narrow.expect_navigation():
        narrow.click("form[action^='/settings/kill-switch?'] button[type=submit]")
    narrow.wait_for_selector("#confirm-heading")
    measured = narrow.evaluate(MEASURE)
    assert measured["scrollWidth"] <= WIDTH, measured
    assert measured["small"] == []


STICKY_FLASH = """
() => {
  const region = document.querySelector('.flash-region');
  const message = document.querySelector('.flash-message');
  const box = (el) => el ? el.getBoundingClientRect() : null;
  return {
    scrolled: Math.round(window.scrollY),
    height: window.innerHeight,
    position: region ? getComputedStyle(region).position : null,
    top: region ? Math.round(box(region).top) : null,
    bottom: region ? Math.round(box(region).bottom) : null,
    message: message ? message.textContent.trim() : null,
    dismiss: document.querySelectorAll('[data-dismiss-flash]').length,
  };
}
"""


def test_a_row_action_outcome_stays_in_view_at_the_row_anchor(demo_server, signed_in):
    """S1 (#147): the message is at the top of <main>, the redirect lands on a
    row far below it. A sticky region keeps the outcome where the owner is.

    The flash is set through the app's own POST (a refused Mark), then the page
    is opened at the row anchor, exactly as the redirect does.
    """
    page = signed_in
    page.goto(f"{demo_server}/?lang=en")
    anchor = page.evaluate(
        "() => { const rows = document.querySelectorAll('.candidate-row[id]');"
        " return rows.length ? rows[rows.length - 1].id : null; }")
    assert anchor
    token = page.eval_on_selector(
        "form[action^='/actions/scan'] input[name=csrf_token]", "el => el.value")
    # The app's own refused Mark: it flashes the error and redirects to the row
    # anchor the action carried, exactly as a real row action does.
    with page.expect_navigation():
        page.evaluate(
            """([token, anchor]) => {
              const form = document.createElement('form');
              form.method = 'POST';
              form.action = '/items/999/mark';
              const fields = {unit: 'movie', anchor: anchor, tab: 'candidates',
                              csrf_token: token};
              for (const [name, value] of Object.entries(fields)) {
                const input = document.createElement('input');
                input.type = 'hidden';
                input.name = name;
                input.value = value;
                form.appendChild(input);
              }
              document.body.appendChild(form);
              form.submit();
            }""", [token, anchor])
    assert page.url.endswith(f"#{anchor}"), page.url
    page.evaluate("document.fonts.ready")
    measured = page.evaluate(STICKY_FLASH)

    assert measured["message"], "the flash reached the page the redirect lands on"
    assert measured["position"] == "sticky", measured
    assert measured["scrolled"] > 0, measured
    assert measured["top"] >= 0 and measured["bottom"] <= measured["height"], measured
    assert measured["dismiss"] == 1, measured

    # It can be closed by hand, and only then leaves the page.
    page.click("[data-dismiss-flash]")
    assert page.evaluate("() => document.querySelectorAll('.flash-message').length") == 0


@pytest.mark.parametrize("locale", LOCALES)
def test_the_dry_run_off_notice_is_first_and_takes_the_focus(demo_server, signed_in, locale):
    """S4 (#147): a Save that saved nothing must not look like it worked."""
    narrow = signed_in
    narrow.goto(f"{demo_server}/settings?lang={locale}")
    narrow.select_option("#field-dry_run", "false")
    with narrow.expect_navigation():
        narrow.click("form[action^='/settings?'] button[type=submit]")
    narrow.wait_for_selector("#dry-run-off-notice")

    measured = narrow.evaluate("""
      () => {
        const box = (sel) => document.querySelector(sel).getBoundingClientRect().top;
        const link = document.querySelector('#dry-run-off-notice a');
        return {
          focused: document.activeElement ? document.activeElement.id : null,
          notice: Math.round(box('#dry-run-off-notice')),
          locale: Math.round(box('#field-locale')),
          link: link ? link.getAttribute('href') : null,
        };
      }
    """)

    assert measured["focused"] == "dry-run-off-notice", measured
    assert measured["link"] == "#dry-run-off-heading", measured
    assert measured["notice"] < measured["locale"], measured


# #64: the destructive action and the safe one must not read as the same
# control, and the go-live panel must still fit a phone.
DANGER_STYLES = """
() => {
  const row = document.querySelector('.candidate-row');
  if (!row) return null;
  const danger = row.querySelector('button.btn-danger');
  const safe = row.querySelector('button.btn:not(.btn-danger)');
  if (!danger || !safe) return null;
  const style = (el) => {
    const s = getComputedStyle(el);
    return {background: s.backgroundColor, border: s.borderColor, colour: s.color};
  };
  return {
    danger: style(danger), safe: style(safe),
    token: getComputedStyle(document.documentElement).getPropertyValue('--danger-bg').trim(),
  };
}
"""


def test_the_destructive_action_reads_apart_from_the_safe_one(demo_server, signed_in):
    narrow = signed_in
    narrow.goto(f"{demo_server}/?lang=en")
    measured = narrow.evaluate(DANGER_STYLES)

    assert measured, "the Candidates screen shows both actions on one row"
    assert measured["token"]
    assert measured["danger"] != measured["safe"]
    # The danger fill is the stylesheet's own token, not a browser default.
    assert measured["danger"]["background"] != measured["safe"]["background"]


@pytest.mark.parametrize("locale", LOCALES)
def test_the_go_live_panel_fits_320px_with_44px_targets(demo_server, signed_in, locale):
    """#64: the confirmation that arms the deletions is a screen of the app."""
    narrow = signed_in
    narrow.goto(f"{demo_server}/settings?lang={locale}")
    narrow.select_option("#field-dry_run", "false")
    with narrow.expect_navigation():
        narrow.click("form[action^='/settings?'] button[type=submit]")
    narrow.wait_for_selector("#dry-run-off-heading")

    measured = narrow.evaluate(MEASURE)
    assert measured["scrollWidth"] <= WIDTH, measured
    assert measured["small"] == []


# -- #65: the phone chrome folds and the list comes first ---------------------

# The widths the audit named, with the height of a real device of that width,
# and how many screens the list may start after. On the narrowest width the
# brand bar, three 44 px actions, the two guards and six 44 px filters already
# fill a screen in Catalan and Spanish; from 390 px up the list starts inside
# the first screen, in every language. It used to start three screens down.
PHONE_SCREENS = ((320, 640, 1.5), (390, 844, 1.0), (768, 1024, 1.0))

FIRST_ROW = """
() => {
  const row = document.querySelector('.candidate-row');
  const tabs = document.querySelector('.tab-bar');
  const grid = document.querySelector('.summary-grid');
  const box = (el) => el ? el.getBoundingClientRect() : null;
  return {
    height: window.innerHeight,
    scrollWidth: document.documentElement.scrollWidth,
    row: row ? Math.round(box(row).top + window.scrollY) : null,
    tabs: tabs ? Math.round(box(tabs).top + window.scrollY) : null,
    grid: grid ? Math.round(box(grid).top + window.scrollY) : null,
  };
}
"""

DESKTOP = """
() => {
  const sidebar = document.querySelector('.sidebar');
  const grid = document.querySelector('.summary-grid');
  const tabs = document.querySelector('.tab-bar');
  const menuSummary = document.querySelector('.menu-disclosure > summary');
  const localeSummary = document.querySelector('.locale-disclosure > summary');
  const sources = document.querySelector('.sources-panel');
  const locales = document.querySelector('.locale-switcher');
  const box = (el) => el ? el.getBoundingClientRect() : null;
  return {
    sidebarPosition: getComputedStyle(sidebar).position,
    columns: getComputedStyle(grid).gridTemplateColumns.split(' ').length,
    summaryTop: Math.round(box(grid).top),
    tabsTop: Math.round(box(tabs).top),
    menuSummary: menuSummary ? getComputedStyle(menuSummary).display : null,
    localeSummary: localeSummary ? getComputedStyle(localeSummary).display : null,
    sourcesVisible: sources ? box(sources).height > 0 : false,
    localesVisible: locales ? box(locales).height > 0 : false,
  };
}
"""

FOLDED = """
() => {
  const menu = document.querySelector('.menu-disclosure');
  const link = document.querySelector('a[data-nav="history"]');
  const sources = document.querySelector('.sources-panel');
  const grid = document.querySelector('.summary-grid');
  const visible = (el) => el.checkVisibility ? el.checkVisibility() : el.getBoundingClientRect().height > 0;
  const box = (el) => el.getBoundingClientRect();
  return {
    open: menu.open,
    menuHeight: Math.round(box(menu).height),
    linkVisible: visible(link),
    linkHeight: Math.round(box(link).height),
    sourcesVisible: visible(sources),
    gridVisible: visible(grid),
  };
}
"""


def signed_in_page(chromium, demo_server, width, height):
    """A fresh browser at one viewport, signed in as the owner."""
    context = chromium.new_context(viewport={"width": width, "height": height},
                                   device_scale_factor=1, reduced_motion="reduce")
    page = context.new_page()
    page.goto(f"{demo_server}/login")
    page.fill("#login-user", BROWSER_USER)
    page.fill("#login-password", BROWSER_PASSWORD)
    with page.expect_navigation():
        page.click("form[action^='/login'] button[type=submit]")
    return context, page


@pytest.mark.parametrize("locale", LOCALES)
@pytest.mark.parametrize("width,height,allowance", PHONE_SCREENS)
def test_the_candidate_list_starts_within_the_first_phone_screen(chromium, demo_server,
                                                                width, height, allowance, locale):
    """#65: the list used to sit two or three screens below the fold."""
    context, page = signed_in_page(chromium, demo_server, width, height)
    try:
        page.goto(f"{demo_server}/?lang={locale}")
        page.evaluate("document.fonts.ready")
        measured = page.evaluate(FIRST_ROW)
    finally:
        context.close()

    assert measured["scrollWidth"] <= width, measured
    # The tabs are part of the first screen, not below the KPI cards.
    assert measured["tabs"] < height, measured
    assert measured["row"] <= height * allowance, measured


@pytest.mark.parametrize("locale", LOCALES)
@pytest.mark.parametrize("width,height", ((320, 640), (390, 844)))
def test_the_first_run_checklist_fits_a_phone_before_plex_is_connected(
        chromium, first_run_server, width, height, locale):
    """S3/S6: the checklist is new markup, measured at the narrowest widths."""
    context, page = signed_in_page(chromium, first_run_server, width, height)
    try:
        page.goto(f"{first_run_server}/?lang={locale}")
        page.evaluate("document.fonts.ready")
        measured = page.evaluate(MEASURE)
        steps = page.evaluate(
            "() => { const section = document.querySelector('.setup-checklist');"
            " return section ? section.querySelectorAll('.setup-step').length : 0; }")
    finally:
        context.close()

    assert measured["scrollWidth"] <= width, measured
    assert measured["small"] == []
    assert steps == 5, steps


@pytest.mark.parametrize("locale", LOCALES)
def test_every_service_card_fits_a_phone_open_and_closed(demo_server, signed_in, locale):
    """S7: an open card is the tallest state of Connections, so it is measured.

    One card per service, in the order of the design (the required one first),
    and the page the owner opens a card on still fits 320 px with 44 px
    targets.
    """
    narrow = signed_in
    narrow.goto(f"{demo_server}/connections?lang={locale}")
    narrow.evaluate("document.fonts.ready")
    names = narrow.evaluate(
        "() => Array.from(document.querySelectorAll('article.card.svc')).map((card) => card.id)")
    assert names == ['plex', 'tautulli', 'sonarr', 'radarr', 'tmdb', 'host'], names
    for name in names:
        narrow.goto(f"{demo_server}/connections?service={name}&lang={locale}")
        narrow.evaluate("document.fonts.ready")
        measured = narrow.evaluate(MEASURE)
        assert measured["scrollWidth"] <= WIDTH, (name, measured)
        assert measured["small"] == [], (name, measured)
        # At most the card the address names is open: the group is exclusive.
        opened = narrow.evaluate(
            "() => Array.from(document.querySelectorAll('details[name=\"connections\"][open]'))"
            ".map((panel) => panel.closest('article.card.svc').id)")
        assert opened in ([], [name]), (name, opened)


def test_the_folded_chrome_opens_on_a_phone(chromium, demo_server):
    """Nothing is lost: the menu, the sources and the KPI cards are one tap away."""
    context, page = signed_in_page(chromium, demo_server, 390, 844)
    try:
        page.goto(f"{demo_server}/?lang=en")
        page.evaluate("document.fonts.ready")
        folded = page.evaluate(FOLDED)
        assert folded["open"] is False, "the navigation starts folded away"
        assert folded["linkVisible"] is False and folded["sourcesVisible"] is False
        assert folded["gridVisible"] is False, "the cards start folded away"
        assert folded["menuHeight"] <= TARGET + 4, folded

        page.click(".menu-disclosure > summary")
        opened = page.evaluate(FOLDED)
        assert opened["open"] is True and opened["linkVisible"] is True
        assert opened["sourcesVisible"] is True
        assert opened["linkHeight"] >= TARGET, opened

        page.click(".summary-disclosure > summary")
        assert page.evaluate(FOLDED)["gridVisible"] is True
        cards = page.eval_on_selector_all(
            ".summary-card", "els => els.map(e => Math.round(e.getBoundingClientRect().top))")
        assert len(cards) == 4 and len(set(cards)) == 2, "2x2 on a phone"
    finally:
        context.close()


def test_the_desktop_library_keeps_its_layout(chromium, demo_server):
    """The fold, the order and the sidebar are phone-only: desktop is unchanged."""
    context, page = signed_in_page(chromium, demo_server, 1280, 900)
    try:
        page.goto(f"{demo_server}/?lang=en")
        page.evaluate("document.fonts.ready")
        measured = page.evaluate(DESKTOP)
    finally:
        context.close()

    assert measured["sidebarPosition"] == "fixed"
    assert measured["columns"] == 4, measured
    assert measured["summaryTop"] < measured["tabsTop"], measured
    assert measured["sourcesVisible"] and measured["localesVisible"], measured
    assert measured["menuSummary"] == "none", "no disclosure toggle on desktop"
    assert measured["localeSummary"] == "none", "no disclosure toggle on desktop"


# -- #113: About and Sign out leave the phone top bar for the Menu ------------

ACCOUNT_ACTIONS = """
() => {
  const visible = (el) => {
    if (!el) return false;
    const displayed = el.checkVisibility ? el.checkVisibility() : getComputedStyle(el).display !== 'none';
    const box = el.getBoundingClientRect();
    return displayed && box.width > 0 && box.height > 0;
  };
  const size = (el) => {
    const box = el.getBoundingClientRect();
    return {width: Math.round(box.width), height: Math.round(box.height)};
  };
  const headerAbout = document.querySelector('.page-header a[href^="/about"]');
  const headerLogout = document.querySelector('.page-header form[action^="/logout"] button');
  const menu = document.querySelector('.menu-disclosure .menu-account-actions');
  const about = (root) => root ? root.querySelector('a[href^="/about"]') : null;
  const logout = (root) => root ? root.querySelector('form[action^="/logout"] button') : null;
  return {
    headerAboutVisible: visible(headerAbout),
    headerLogoutVisible: visible(headerLogout),
    menuVisible: visible(menu),
    headerAbout: headerAbout ? size(headerAbout) : null,
    headerLogout: headerLogout ? size(headerLogout) : null,
    menuAbout: about(menu) ? size(about(menu)) : null,
    menuLogout: logout(menu) ? size(logout(menu)) : null,
  };
}
"""


def test_the_account_actions_leave_the_phone_top_bar(chromium, demo_server):
    """#113: at 320 px the header carries no About or Sign out; the Menu does."""
    context, page = signed_in_page(chromium, demo_server, WIDTH, 640)
    try:
        page.goto(f"{demo_server}/?lang=en")
        page.evaluate("document.fonts.ready")
        folded = page.evaluate(ACCOUNT_ACTIONS)
        assert folded["headerAboutVisible"] is False, folded
        assert folded["headerLogoutVisible"] is False, folded
        assert folded["menuVisible"] is False, "the Menu starts folded away"

        page.click(".menu-disclosure > summary")
        opened = page.evaluate(ACCOUNT_ACTIONS)
    finally:
        context.close()

    assert opened["menuVisible"] is True, opened
    for name in ("menuAbout", "menuLogout"):
        assert opened[name]["width"] >= TARGET and opened[name]["height"] >= TARGET, (name, opened)


def test_the_desktop_top_bar_keeps_about_and_sign_out(chromium, demo_server):
    """#113: desktop is unchanged; the phone Menu copy is hidden."""
    context, page = signed_in_page(chromium, demo_server, 1280, 900)
    try:
        page.goto(f"{demo_server}/?lang=en")
        page.evaluate("document.fonts.ready")
        measured = page.evaluate(ACCOUNT_ACTIONS)
    finally:
        context.close()

    assert measured["headerAboutVisible"] is True, measured
    assert measured["headerLogoutVisible"] is True, measured
    assert measured["menuVisible"] is False, measured
    for name in ("headerAbout", "headerLogout"):
        assert measured[name]["width"] >= TARGET and measured[name]["height"] >= TARGET, (name, measured)


# -- S9 (#236 AUD-016): the other screens above 320 px -----------------------

# The audit measured every screen at 320 px, but 390 and 768 px only on the
# Library screen. These are the three densest screens outside it: Duplicates
# (posters, two lists of copies), Leaving soon (open and cancelled rows) and
# History (a paged table of every outcome).
WIDE_SCREENS = {
    "duplicates": "/duplicates",
    "leaving_soon": "/?tab=leaving_soon",
    "history": "/history",
}

# A badge is stretched when it fills the card's text column: the column is a
# flex column (hud.css .candidate-line-text), so a badge that is its direct
# child grows to the whole width of the card. The badge of a wrapped row hugs
# its own text.
STRETCHED_BADGES = """
() => {
  const stretched = [];
  for (const row of document.querySelectorAll('.candidate-row, .duplicate-group')) {
    const column = row.querySelector('.candidate-line-text');
    if (!column) continue;
    const width = column.getBoundingClientRect().width;
    for (const badge of row.querySelectorAll('.badge')) {
      const box = badge.getBoundingClientRect();
      if (box.width >= width - 4) {
        stretched.push(`${row.className.split(' ')[0]} "${
          (badge.textContent || '').trim().replace(/\\s+/g, ' ')
        }" ${Math.round(box.width)}/${Math.round(width)}`);
      }
    }
  }
  return stretched;
}
"""


# The cards whose badges this change wraps: the two the audit's screenshot
# check named, and the History rows, which carried the same defect and were
# wrapped in the same change.
BADGE_SCREENS = {"duplicates", "leaving_soon", "history"}


@pytest.mark.parametrize("locale", LOCALES)
@pytest.mark.parametrize("width,height", ((390, 844), (768, 1024)))
def test_the_other_screens_fit_390_and_768px_with_44px_targets(
        chromium, demo_server, width, height, locale):
    """S9: two widths the audit only measured on the Library screen."""
    context, page = signed_in_page(chromium, demo_server, width, height)
    try:
        for screen, path in WIDE_SCREENS.items():
            separator = "&" if "?" in path else "?"
            response = page.goto(f"{demo_server}{path}{separator}lang={locale}")
            assert response.status == 200, (screen, response.status)
            page.evaluate("document.fonts.ready")
            measured = page.evaluate(MEASURE)
            assert measured["scrollWidth"] <= width, (screen, measured)
            assert measured["small"] == [], (screen, measured)
            if screen in BADGE_SCREENS:
                stretched = page.evaluate(STRETCHED_BADGES)
                assert stretched == [], (screen, stretched)
    finally:
        context.close()
