"""#218: only the Tabler CSS the app uses is shipped, with no visual change.

The vendored ``tabler.min.css`` was 548 kB, loaded on every page. It is now
the subset PurgeCSS keeps for the app's templates, scripts and Python (see
``static/vendor/tabler/1.0.0-beta20/TRIMMED.md``). The full file stays in
``tests/fixtures`` only, so every screen can be drawn with each stylesheet
and compared pixel for pixel.
"""
from __future__ import annotations

from pathlib import Path

import pytest

import test_sort_lists as base
from test_browser_layout import _serve_demo, chromium, signed_in_page  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
SHIPPED = ROOT / "almali_library_curator/static/vendor/tabler/1.0.0-beta20/tabler.min.css"
FULL = ROOT / "tests/fixtures/tabler-1.0.0-beta20.full.min.css"

SCREENS = ["/?tab=candidates", "/?tab=protected", "/?tab=leaving_soon", "/history",
           "/duplicates", "/settings", "/connections", "/about", "/setup"]
WIDTHS = [(320, 640), (390, 844), (1280, 900)]


def test_the_shipped_tabler_css_is_a_small_subset():
    shipped = SHIPPED.read_text(encoding="utf-8")
    assert len(shipped.encode()) < 60_000
    assert "Licensed under MIT" in shipped  # the licence header stays
    assert len(FULL.read_bytes()) > 500_000


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    with pytest.MonkeyPatch.context() as monkeypatch:
        yield from _serve_demo(tmp_path_factory, monkeypatch, plex=True,
                               seed=lambda app, conn: base.publish(conn))


@pytest.mark.parametrize("width,height", WIDTHS)
def test_every_screen_looks_the_same_with_the_full_tabler(chromium, demo, width, height):
    full_css = FULL.read_bytes()
    context, page = signed_in_page(chromium, demo, width, height)
    try:
        def shot(full_css_in):
            page.unroute("**/tabler.min.css*")
            if full_css_in:
                page.route("**/tabler.min.css*", lambda route: route.fulfill(
                    status=200, body=full_css, content_type="text/css"))
            page.goto(url)
            page.wait_for_load_state("networkidle")
            return page.screenshot(full_page=True, animations="disabled", caret="hide")

        differing = []
        for screen in SCREENS:
            url = f"{demo}{screen}{'&' if '?' in screen else '?'}lang=en"
            # A real CSS difference shows every time; a page whose own text
            # changed between two loads (a relative time, say) does not.
            for _attempt in range(3):
                if shot(False) == shot(True):
                    break
            else:
                differing.append(screen)
        assert differing == []
    finally:
        context.close()
