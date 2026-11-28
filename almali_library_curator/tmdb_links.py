"""The TMDB address of an item card (#162 follow-up).

The card links to a TMDB search for the item's own title, like the IMDb
button does without an id. One helper builds that address, and the screens
render a stored one only when it still has exactly that shape.
"""

from __future__ import annotations

import re
from urllib.parse import urlencode

SEARCH = "https://www.themoviedb.org/search"

#: The only address :func:`tmdb_url` builds: a search whose query is exactly
#: what ``urlencode`` writes.
_TMDB_ADDRESS = re.compile(r"https://www\.themoviedb\.org/search\?query=[A-Za-z0-9%+._~-]+")


def tmdb_url(title: object) -> str | None:
    """The TMDB search for a title, or ``None`` without one."""
    query = title.strip() if isinstance(title, str) else ""
    if not query:
        return None
    return f"{SEARCH}?{urlencode({'query': query})}"


def is_tmdb_url(value: object) -> bool:
    """True when ``value`` is an address :func:`tmdb_url` could have built."""
    return isinstance(value, str) and _TMDB_ADDRESS.fullmatch(value) is not None


def safe_tmdb_url(value: object) -> str | None:
    """The address to render as a link, or ``None``."""
    if isinstance(value, str) and is_tmdb_url(value):
        return value
    return None
