"""#210: Leaving soon is paged like Candidates, and the other tabs do not pay
per open request.

Before, every Library load built every open request, on every tab, with one
extra statement per version request, and the Leaving soon tab rendered all
of them (one poster each) on one page.
"""

from __future__ import annotations

import re

from test_leaving_soon_queries import engine_for, page_text, seed_movies, traced_page
from test_duplicates import seed_library_row, seed_movie


def test_leaving_soon_shows_fifty_rows_a_page_with_a_pager(app, conn, client):
    engine = engine_for(app, conn)
    seed_movies(conn, engine, 60)

    first = client.get("/?tab=leaving_soon&lang=en")
    html = first.get_data(as_text=True)

    assert html.count('class="candidate-row card leaving-row"') == 50
    assert "Page 1 of 2" in html and "60 items" in html
    # The tab still counts every open removal, and so does the summary.
    tab = re.search(r'<a class="tab-link[^"]*" href="[^"]*tab=leaving_soon[^"]*"[^>]*>'
                    r'(?:(?!</a>).)*?<span class="count">([^<]+)<', html, re.S)
    assert tab and "60" in tab.group(1)
    nxt = re.search(r'rel="next" href="([^"]+)"', html).group(1).replace("&amp;", "&")
    assert "tab=leaving_soon" in nxt and "page=2" in nxt

    second = client.get(nxt).get_data(as_text=True)
    assert second.count('class="candidate-row card leaving-row"') == 10
    shown = set(re.findall(r"Movie \d+", page_text(first))) | set(
        re.findall(r"Movie \d+", re.sub(r"<[^>]+>", " ", second)))
    assert {f"Movie {index}" for index in range(60)} <= shown


def test_a_page_past_the_end_answers_the_last_page(app, conn, client):
    engine = engine_for(app, conn)
    seed_movies(conn, engine, 3)

    html = client.get("/?tab=leaving_soon&page=9&lang=en").get_data(as_text=True)

    assert html.count('class="candidate-row card leaving-row"') == 3
    assert 'rel="next"' not in html


def seed_version_requests(conn, client, count, *, first=0):
    library = conn.execute("SELECT id FROM libraries WHERE plex_key = '7'").fetchone()
    library = library[0] if library else seed_library_row(conn, "7", "Films")
    for index in range(first, first + count):
        hd = f"/media/Films/F{index}/F{index} 1080p.mkv"
        item = seed_movie(conn, library, f"v{index}", f"Film {index}",
                          path=f"/media/Films/F{index}/F{index} 2160p.mkv")
        conn.executemany(
            "INSERT INTO media_versions (media_item_id, position, plex_media_id, resolution,"
            " video_codec, size_bytes, file_path) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(item, 0, 9000 + 2 * index, "4k", "hevc", 40, f"/media/Films/F{index}/F{index} 2160p.mkv"),
             (item, 1, 9001 + 2 * index, "1080", "h264", 12, hd)])
        conn.commit()
        response = client.post(f"/items/{item}/versions/{9001 + 2 * index}/remove/confirm?lang=en",
                               data={"file_path": hd})
        assert response.status_code == 303


def test_version_requests_add_no_statement_to_any_tab(app, conn, client):
    seed_version_requests(conn, client, 1)
    _, few = traced_page(client, conn, "/?tab=candidates&lang=en")
    _, few_leaving = traced_page(client, conn, "/?tab=leaving_soon&lang=en")
    seed_version_requests(conn, client, 4, first=1)

    response, many = traced_page(client, conn, "/?tab=candidates&lang=en")
    leaving, many_leaving = traced_page(client, conn, "/?tab=leaving_soon&lang=en")

    assert response.status_code == leaving.status_code == 200
    # Each version still says what it removes and how big it is.
    text = page_text(leaving)
    assert all(f"Film {index} · 1080 · h264" in text for index in range(5)), text
    assert len(many) == len(few), (len(few), len(many))
    assert len(many_leaving) == len(few_leaving), (len(few_leaving), len(many_leaving))
