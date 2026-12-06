"""The rows the sort, type and direction tests of the Library read (#134).

Four media items that disagree on every order, one missing value per order
(no added date, no rating, no play), and the removal requests that put the
same rows on Leaving soon. The three test modules that read them assert
different things about the same database, so the seeding lives here instead
of being copied into each (#181 R3-TEST-HELPERS): a change in the rows, or in
the frozen clock, is made once.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

#: The instant every seeded date and the screen's clock are read against.
NOW = datetime(2026, 11, 20, 6, 0, tzinfo=timezone.utc)
GB = 1_000_000_000

# Four rows that disagree on every order, plus one missing value per order:
# no added date (Delta), no rating (Gamma) and no play (Gamma, Delta).
ITEMS = (
    # title, size in GB, added_at, rating, last_played_at
    ('Alpha', 30, '2020-01-01T12:00:00+00:00', 9.0, '2026-11-01T12:00:00+00:00'),
    ('Beta', 10, '2024-06-01T12:00:00+00:00', 3.0, '2023-01-01T12:00:00+00:00'),
    ('Gamma', 20, '2022-03-01T12:00:00+00:00', None, None),
    ('Delta', 40, None, 6.0, None),
)

#: How far from :data:`NOW` each row's removal is due, in days: the soonest
#: first, and every row at its own instant.
DUE_OFFSET_DAYS = {'Alpha': 10, 'Beta': 3, 'Gamma': 7, 'Delta': 1}


def seed_library(conn) -> int:
    """One curated Plex library named Movies."""
    cursor = conn.execute(
        "INSERT INTO libraries (plex_key, title, section_type, protected)"
        " VALUES ('1', 'Movies', 'movie', 0)")
    conn.commit()
    return int(cursor.lastrowid)


def _item_type(unit: str) -> str:
    """The Plex item type a row of that unit belongs to. A seasons row is a
    part of a series, so Plex stores both as a series."""
    return 'movie' if unit == 'movie' else 'series'


def seed_items(conn, units: dict[str, str] | None = None) -> dict[str, int]:
    """The four media items, with the dates and ratings the sorts read.

    ``units`` says which row unit each title is stored as, for the tests that
    need a series and a seasons row beside the movies; a title it leaves out
    is a movie.
    """
    units = units or {}
    library = seed_library(conn)
    identifiers = {}
    for title, size, added, rating, played in ITEMS:
        unit = units.get(title, 'movie')
        cursor = conn.execute(
            'INSERT INTO media_items (library_id, plex_rating_key, title, item_type,'
            ' added_at, last_played_at, rating, rating_source, file_size_bytes, disk)'
            ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (library, f'key-{title}', title, _item_type(unit), added, played, rating,
             'Plex' if rating is not None else None, size * GB, 'disk1'))
        identifiers[title] = int(cursor.lastrowid)
    conn.commit()
    return identifiers


def display_row(identifier, title, size, rating, played, *, protected=False,
                unit='movie') -> dict:
    """One published cache row, as the scan would have written it."""
    categories = ['stalled_series'] if title == 'Beta' else ['never_watched']
    row = dict(media_item_id=identifier, title=title, unit=unit,
               seasons=[1] if unit == 'seasons' else [], type_badge=unit.upper(),
               categories=categories, reasons=['A reason.'], reason='A reason.',
               size_bytes=size * GB, disk='disk1', rating=rating,
               rating_source='Plex' if rating is not None else None,
               last_played_at=played)
    if protected:
        row.update(protection_kind='keep_forever', protection_reason='Kept for ever.',
                   protection_reason_parts=[])
    return row


def publish(conn, protected=False, units=None, decorate=None):
    """Publish the four rows through the scan cache the screen reads.

    ``units`` is passed to :func:`seed_items`. ``decorate`` is called with
    each row and its title before it is published, for the tests that add a
    fact of their own (the scores of the score sort).
    """
    identifiers = seed_items(conn, units)
    rows = []
    for title, size, _added, rating, played in ITEMS:
        row = display_row(identifiers[title], title, size, rating, played,
                          protected=protected, unit=(units or {}).get(title, 'movie'))
        if decorate is not None:
            decorate(row, title)
        rows.append(row)
    report = json.dumps({
        'sync': {'status': 'finished'}, 'enrichment': {'status': 'finished'},
        'detection': {'status': 'finished', 'counts': {
            'candidates': 0 if protected else len(rows),
            'protected': len(rows) if protected else 0,
            'candidate_rows': [] if protected else rows,
            'protected_rows': rows if protected else []}},
        'recheck': {'status': 'finished'}, 'deletion': {'status': 'finished'},
    })
    conn.execute(
        "INSERT INTO scan_runs (started_at, finished_at, status, mode, trigger,"
        " candidates_found, report) VALUES (?, ?, 'finished', 'dry_run', 'manual', ?, ?)",
        (NOW.isoformat(), NOW.isoformat(), 0 if protected else len(rows), report))
    conn.commit()
    return identifiers


def open_request(conn, media_item_id: int, days: int, unit: str = 'movie') -> None:
    """One open removal, due ``days`` from the frozen now.

    The scope carrier is the candidates row the lifecycle engine reads, so
    the Leaving soon screen builds the row exactly as a marked one.
    """
    facts = json.dumps({'unit': unit, 'seasons': [1] if unit == 'seasons' else []})
    candidate = conn.execute(
        "INSERT INTO candidates (media_item_id, category, reason, facts)"
        " VALUES (?, 'never_watched', 'A reason.', ?)", (media_item_id, facts)).lastrowid
    due = (NOW + timedelta(days=days)).isoformat()
    conn.execute(
        'INSERT INTO removal_requests (media_item_id, candidate_id, category, reason,'
        ' grace_days, due_at, marked_at) VALUES (?, ?, ?, ?, ?, ?, ?)',
        (media_item_id, candidate, 'never_watched', 'A reason.', 14, due, NOW.isoformat()))
    conn.commit()


def publish_leaving(conn, units=None) -> dict[str, int]:
    """The four rows as open removal requests, each due on its own day."""
    identifiers = seed_items(conn, units)
    for title, media_item_id in identifiers.items():
        open_request(conn, media_item_id, DUE_OFFSET_DAYS[title],
                     (units or {}).get(title, 'movie'))
    return identifiers
