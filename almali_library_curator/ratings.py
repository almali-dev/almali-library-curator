"""What a score is, in one place (#192 R3-4).

A rating is a finite number inside the 0-10 scale Plex, IMDb and TMDB all
use. Anything else — text ("N/A", an empty string), a non-finite number
(``nan``, ``inf``) or a number outside the scale — is no rating at all.
Owner, verbatim: "3. rebutjar-la".

The rule lives here, in a module with no other imports, because every layer
that meets a score needs it: the Plex payload models (a section read must
never abort on a value it cannot believe), the sync, the published rows, the
read path of every screen, detection and the rating protection.
"""

from __future__ import annotations

import math

#: The scale a score is measured in.
RATING_MIN = 0.0
RATING_MAX = 10.0


def as_rating(value: object) -> float | None:
    """One score as a number, or ``None`` when it is not a rating.

    A score reaches the app from outside (Plex's payloads, TMDB's answers)
    and from rows an earlier version stored, so any of them may hold text, a
    non-finite number or a number outside :data:`RATING_MIN`-:data:`RATING_MAX`.
    None of those is a rating: every reader gets ``None``, exactly as for a
    missing score, so the card shows none, the orders put the row with the
    unknowns and nothing compares it. A number in text form ("8.4") is read
    as its number; a boolean is not a number here.
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)  # a stored text value, or a number
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number) or not RATING_MIN <= number <= RATING_MAX:
        return None
    return number
