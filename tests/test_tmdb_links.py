"""The TMDB search address of a card (#162 follow-up)."""

from almali_library_curator.tmdb_links import is_tmdb_url, safe_tmdb_url, tmdb_url


def test_a_title_becomes_a_tmdb_search():
    assert tmdb_url("Los Bridgerton") == "https://www.themoviedb.org/search?query=Los+Bridgerton"
    assert tmdb_url("  ") is None and tmdb_url(None) is None


def test_only_an_address_the_app_builds_is_a_link():
    built = tmdb_url("Tenet & co")
    assert is_tmdb_url(built) and safe_tmdb_url(built) == built
    for other in ("https://evil.example/search?query=Tenet",
                  "https://www.themoviedb.org/search?query=a b",
                  "javascript:alert(1)", None):
        assert safe_tmdb_url(other) is None
