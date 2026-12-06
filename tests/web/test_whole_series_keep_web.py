"""AUD-009 (#236): the screens say a keep protects the whole series."""

from __future__ import annotations

import re
from html import unescape

from almali_library_curator.i18n import load_catalogs, translate
from lifecycle_helpers import seed_item, seed_library
from test_row_state import anchor_of, post_row_action, row, state_badges, tab_titles
from test_sort_lists import page
from test_type_filter import publish as publish_typed
from test_views import snapshot

NOW_TITLE = "Lost in Space"
SERIES_KEY = "21"


def flashes(client):
    with client.session_transaction() as session:
        return [key for _, key in session.get("_flashes", [])]


def shown(identifier, title, unit, seasons=(), size=10):
    """One published row, over a real item the route can validate."""
    return dict(media_item_id=identifier, title=title, unit=unit,
                seasons=list(seasons), type_badge=unit.upper(),
                categories=["never_watched"], reasons=["A reason."],
                reason="A reason.", size_bytes=size, disk=None, rating=None,
                rating_source=None)


def series_rows(app, conn):
    """A series with the three units the Candidates list can show of it."""
    library_id = seed_library(conn, "2", "Shows")
    identifier = seed_item(conn, library_id, SERIES_KEY, NOW_TITLE, item_type="series")
    conn.execute(
        "INSERT INTO episodes (plex_rating_key, series_rating_key, season_number,"
        " episode_number) VALUES ('21-s1e1', '21', 1, 1), ('21-s2e1', '21', 2, 1)"
    )
    conn.commit()
    snapshot(app, [
        shown(identifier, NOW_TITLE, "series"),
        shown(identifier, f"{NOW_TITLE} S1", "seasons", (1,)),
        shown(identifier, f"{NOW_TITLE} S2", "seasons", (2,)),
    ])
    return identifier


def anchor(identifier, unit, seasons=()):
    return "-".join(["item", str(identifier), unit, *map(str, seasons)])


def keep(client, html, identifier, unit, seasons=()):
    return post_row_action(client, html, anchor(identifier, unit, seasons), "keep-forever")


def test_keeping_a_season_moves_every_row_of_the_series_to_protected(app, conn, client):
    identifier = series_rows(app, conn)
    candidates = page(client, tab="candidates").get_data(as_text=True)

    keep(client, candidates, identifier, "series")

    assert tab_titles(client, "candidates") == []
    protected = page(client, tab="protected").get_data(as_text=True)
    assert sorted(tab_titles(client, "protected")) == sorted(
        [NOW_TITLE, f"{NOW_TITLE} S1", f"{NOW_TITLE} S2"]
    )
    for unit, seasons in (("series", ()), ("seasons", (1,)), ("seasons", (2,))):
        fragment = unescape(row(protected, anchor(identifier, unit, seasons)))
        assert translate("protection.reason.keep_forever_series", "en") in fragment, unit


def test_undoing_a_season_keep_returns_every_row_of_the_series(app, conn, client):
    identifier = series_rows(app, conn)
    candidates = page(client, tab="candidates").get_data(as_text=True)

    # Keep the whole series and undo the keep of one of its seasons.
    keep(client, candidates, identifier, "series")
    protected = page(client, tab="protected").get_data(as_text=True)
    post_row_action(client, protected, anchor(identifier, "seasons", (2,)),
                    "undo-keep-forever")

    assert sorted(tab_titles(client, "candidates")) == sorted(
        [NOW_TITLE, f"{NOW_TITLE} S1", f"{NOW_TITLE} S2"]
    )
    assert tab_titles(client, "protected") == []


def test_the_kept_badge_covers_every_row_of_the_series(app, conn, client):
    """#182/#195: the cached rows agree with the wider rule at once."""
    identifier = series_rows(app, conn)
    # The protection Keep forever writes for a seasons row.
    conn.execute(
        "INSERT INTO protections (kind, media_item_id, detail)"
        " VALUES ('keep_forever', ?, 'seasons:2')", (identifier,)
    )
    conn.commit()

    html = page(client, tab="candidates").get_data(as_text=True)

    for unit, seasons in (("series", ()), ("seasons", (1,)), ("seasons", (2,))):
        assert state_badges(row(html, anchor(identifier, unit, seasons))) == [
            translate("state.kept_forever", "en")
        ], (unit, seasons)


def test_keeping_a_season_flashes_the_whole_series_message(app, conn, client):
    identifier = series_rows(app, conn)

    response = client.post(f"/items/{identifier}/keep-forever",
                           data={"unit": "seasons", "seasons": "2"})

    assert response.status_code == 303
    assert flashes(client) == ["web.flash.keep_forever_series"]


def test_undoing_a_season_keep_flashes_the_whole_series_message(app, conn, client):
    identifier = series_rows(app, conn)
    client.post(f"/items/{identifier}/keep-forever", data={"unit": "series"})

    response = client.post(f"/items/{identifier}/undo-keep-forever",
                           data={"unit": "seasons", "seasons": "2"})

    assert response.status_code == 303
    # The keep's flash is still queued: this test never rendered the page.
    assert flashes(client)[-1] == "web.flash.keep_forever_undone_series"


def test_keeping_a_movie_keeps_the_movie_flash(app, conn, client):
    identifiers = publish_typed(conn)

    client.post(f"/items/{identifiers['Alpha']}/keep-forever", data={"unit": "movie"})

    assert flashes(client) == ["web.flash.keep_forever"]


def test_the_whole_series_flashes_are_in_every_catalog():
    catalogs = load_catalogs()
    for locale in ("en", "ca", "es"):
        for key in ("web.flash.keep_forever_series",
                    "web.flash.keep_forever_undone_series",
                    "protection.reason.keep_forever_series"):
            assert key in catalogs[locale], (locale, key)


def test_a_kept_season_offers_no_new_keep_on_its_series(app, conn, client):
    """The wider rule reaches the row: a kept series offers only its undo."""
    identifiers = publish_typed(conn)
    conn.execute(
        "INSERT INTO protections (kind, media_item_id, detail)"
        " VALUES ('keep_forever', ?, 'seasons:2')", (identifiers["Gamma"],)
    )
    conn.commit()

    html = page(client, tab="candidates").get_data(as_text=True)
    fragment = row(html, anchor_of(identifiers, "Gamma", "seasons", (1,)))

    assert re.search(r'<form method="post" action="[^"]*/keep-forever', fragment) is None
    assert re.search(r'<form method="post" action="[^"]*/undo-keep-forever', fragment)
