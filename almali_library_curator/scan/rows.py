"""The published scan snapshot as paged, filtered rows (#48).

Migration 014 keeps the latest published snapshot as one typed row per
candidate and per protected item, and its triggers rebuild those rows
whenever that snapshot is written. This module reads them: the Library page
asks for one page, one count and one set of category counts, and SQLite does
the ordering, the filtering and the counting. Nothing here re-reads or
re-parses the snapshot JSON.
"""

from __future__ import annotations

import json

from almali_library_curator.detection.models import Category, Unit
from almali_library_curator.protection.models import is_series_unit
from almali_library_curator import library_scope
from almali_library_curator.ratings import as_rating

#: The kinds of row the cache holds, one table column each.
KINDS = ('candidate', 'protected')

#: The columns the Library page displays, in the order ``ItemView`` reads them.
COLUMNS = (
    'media_item_id', 'unit', 'seasons', 'title', 'type_badge', 'categories',
    'reasons', 'reason', 'reason_parts', 'size_bytes', 'disk', 'last_played_at',
    'rating', 'rating_source', 'protection_kind', 'protection_reason',
    'protection_reason_parts',
    # #139: the poster of the row's item, copied from the published snapshot
    # when the row was written. NULL means no poster, never a broken image.
    'thumb',
    # #153: the IMDb link of the row's item, built by the scan and copied with
    # the row. NULL means no link.
    'imdb_url',
    # #162: the IMDb score, and the TMDB score and search.
    'imdb_rating', 'tmdb_rating', 'tmdb_url',
)

#: The orders the list can be asked for (#134): size (largest first), age
#: (added longest ago), rating (lowest first) and time without plays (longest
#: first). The current order stays the default. #177: score (the IMDb score,
#: else the TMDB score, best first).
SORTS = ('size', 'age', 'rating', 'unplayed', 'score')
DEFAULT_SORT = 'size'

#: The types a list can be filtered to (#176), each with the row units it
#: keeps: a whole series and a seasons row are told apart, as on the cards.
TYPES = ('all', 'movie', 'series', 'seasons')
DEFAULT_TYPE = 'all'
TYPE_UNITS = {'movie': (Unit.MOVIE.value,), 'series': (Unit.SERIES.value,),
              'seasons': (Unit.SEASONS.value,)}

#: #133/#176: the same rule, for the Leaving soon screen, where a removal may
#: keep one extra version of a movie and delete the others: that is still a
#: movie removal, so the Movies filter keeps those requests too. Built on
#: :data:`TYPE_UNITS`, so the two screens can never disagree.
LEAVING_TYPE_UNITS = dict(TYPE_UNITS)
LEAVING_TYPE_UNITS['movie'] += (Unit.VERSION.value,)

#: The SQL order of every sort key (#134), starting with the published order:
#: largest first, then by title and item id, so the pages of two requests
#: agree and page 2 continues page 1. ``media_items`` joins the rows only for
#: the two orders that read a date, because the cache keeps no added date of
#: its own. Every order ends with the title and the item id.
#:
#: The rating and score orders read the stored column as it is (#192 R3-4):
#: the sync refuses a value that is not a score, so it is stored as NULL and
#: sorts with the unknowns, and these expressions are what migration 025's
#: indexes are built on. A value an earlier version stored as text or out of
#: range is read as no score by :func:`decoded_row` for the card, while its
#: place in these two orders still comes from the stored column until the next
#: scan republishes the row.
_SQL_ORDERS = {
    'size': 'r.size_bytes DESC, r.title, r.media_item_id',
    # A row with no added date sorts last.
    'age': 'media.added_at IS NULL, media.added_at, r.title, r.media_item_id',
    # A row with no rating sorts last.
    'rating': 'r.rating IS NULL, r.rating, r.title, r.media_item_id',
    # The detection engine's reference: the last play, else the added date.
    # A never-played row comes first, and an unknown one before every dated
    # row, so a missing instant never reads as long ago.
    'unplayed': ('(r.last_played_at IS NULL) DESC,'
                 ' COALESCE(r.last_played_at, media.added_at),'
                 ' r.title, r.media_item_id'),
    # #177: the IMDb score, else the TMDB one; a row with neither sorts last.
    'score': ('COALESCE(r.imdb_rating, r.tmdb_rating) IS NULL,'
              ' COALESCE(r.imdb_rating, r.tmdb_rating) DESC, r.title, r.media_item_id'),
}

#: #177: every order reversed. An unknown value still sorts last (a
#: never-played row is the one played longest ago, so it goes last too), and
#: the title and the item id stay ascending so the pages still agree. #181:
#: the flip is not one rule (an order may carry a nullable value, and time
#: without plays reads two dates), so the table is written out; tests/web/
#: test_sort_direction.py holds both tables to the same sorts and pins the
#: SQL every one of them reads.
_REVERSED_SQL_ORDERS = {
    'size': 'r.size_bytes, r.title, r.media_item_id',
    'age': 'media.added_at IS NULL, media.added_at DESC, r.title, r.media_item_id',
    'rating': 'r.rating IS NULL, r.rating DESC, r.title, r.media_item_id',
    'unplayed': ('(r.last_played_at IS NULL),'
                 ' COALESCE(r.last_played_at, media.added_at) IS NULL,'
                 ' COALESCE(r.last_played_at, media.added_at) DESC,'
                 ' r.title, r.media_item_id'),
    'score': ('COALESCE(r.imdb_rating, r.tmdb_rating) IS NULL,'
              ' COALESCE(r.imdb_rating, r.tmdb_rating), r.title, r.media_item_id'),
}

#: The columns of an order that read ``media_items``, joined by that order.
_JOINED_SORTS = frozenset({'age', 'unplayed'})

#: The placeholder :meth:`Scope.predicate` fills with the table prefix of the
#: query it is spliced into.
_PREFIX = '{prefix}'


class Scope:
    """The curated scope of one request, resolved once (#148 S3).

    Every reader of the Library's rows asks the same question: which stored
    item ids are inside the curated libraries, with every row Plex proved
    absent left out. Asking it cost one probe and one subquery per reader,
    six to eight times per page; one :class:`Scope` answers all of them, and
    the page builds exactly one.
    """

    def __init__(self, conn, settings) -> None:
        self._conn = conn
        self._settings = settings
        self._resolved: tuple[str, tuple] | None = None
        self._marked: str | None = None

    def predicate(self, prefix: str = '') -> tuple[str, tuple]:
        """The scope as a SQL predicate, its column qualified by ``prefix``."""
        if self._resolved is None:
            self._resolved = _scope_template(self._conn, self._settings)
        sql, params = self._resolved
        return sql.replace(_PREFIX, prefix), params

    def marked(self) -> str:
        """#211: the ids of the marked candidate rows, read once per request.

        A JSON array, so every statement of the page excludes them with one
        uncorrelated lookup instead of re-checking each row against the open
        removal requests.
        """
        if self._marked is None:
            self._marked = json.dumps([int(row[0]) for row in self._conn.execute(
                f"SELECT r.id FROM scan_rows r WHERE r.kind = 'candidate' AND {_MARKED}")])
        return self._marked


def active_sort(sort: str | None) -> str:
    """The sort a request asked for, or the default when it is unknown (#134)."""
    return sort if sort in _SQL_ORDERS else DEFAULT_SORT


def active_type(type_: str | None) -> str:
    """The type a request asked for, or every type when it is unknown (#176)."""
    return type_ if type_ in TYPES else DEFAULT_TYPE


def _scope_template(conn, settings) -> tuple[str, tuple]:
    """The curated scope as a predicate template, built once (#148 S3).

    ``None`` settings means no restriction, exactly as in the other screen
    builders, and so does a store with no proven-absent row: then every
    stored id is in scope, including the ids of a scan published before the
    store held its media items (#186: a dry run stores them now). The column is left as :data:`_PREFIX` so one resolution
    serves every query that splices it in.
    """
    if settings is None:
        return '1 = 1', ()
    keys = library_scope.curated_library_keys(settings)
    if not keys and not library_scope.any_proven_absent(conn):
        return '1 = 1', ()
    predicate = (
        f'{_PREFIX}media_item_id IN (SELECT mi.id FROM media_items mi'
        ' JOIN libraries l ON l.id = mi.library_id WHERE mi.plex_present = 1'
    )
    if not keys:
        return predicate + ')', ()
    marks = ', '.join('?' for _ in keys)
    return predicate + f' AND l.plex_key IN ({marks}))', tuple(keys)


def _scope(conn, settings, prefix: str = '') -> tuple[str, tuple]:
    """The curated scope as a SQL predicate (S14 rule 4).

    Proven-absent Plex items and deselected libraries stay stored but are
    outside the scope. A page resolves it once through :class:`Scope` and
    hands that answer to every reader; this one-shot form stays for the
    callers that ask a single question.
    """
    sql, params = _scope_template(conn, settings)
    return sql.replace(_PREFIX, prefix), params


def _decoded(raw):
    """One stored JSON list, or an empty tuple when it cannot be read."""
    if not raw:
        return ()
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return ()
    return tuple(value) if isinstance(value, list) else ()


def decoded_row(row) -> dict:
    """One cache row with its JSON columns decoded for the view models."""
    values = {name: row[name] for name in COLUMNS}
    for name in ('seasons', 'categories', 'reasons'):
        values[name] = _decoded(values[name])
    for name in ('reason_parts', 'protection_reason_parts'):
        values[name] = tuple(part for part in _decoded(values[name])
                             if isinstance(part, dict) and part.get('key'))
    # #192 R3-4: a row an earlier version stored with text, with a non-finite
    # number or with one outside the scale is read as no rating, exactly as a
    # missing one, so it is never rendered as it came. The row itself is not
    # rewritten: the next scan publishes it from the items, where the sync
    # already refused the value.
    for name in ('rating', 'imdb_rating', 'tmdb_rating'):
        values[name] = as_rating(values[name])
    return values


def _category_filter(category, kind: str) -> tuple[str, tuple]:
    """The category filter as a SQL predicate, served by its own index."""
    if not category or category == 'all':
        return '1 = 1', ()
    return ('r.id IN (SELECT scan_row_id FROM scan_row_categories'
            ' WHERE category = ? AND kind = ?)', (category, kind))


def _type_filter(type_) -> tuple[str, tuple]:
    """The type filter as a SQL predicate on the row's unit (#176)."""
    units = TYPE_UNITS.get(active_type(type_))
    if not units:
        return '1 = 1', ()
    return f"r.unit IN ({', '.join('?' for _ in units)})", units


#: #195: a candidate row whose exact scope (item, unit and set of seasons) has
#: an open removal request. It is listed in Leaving soon instead, and stays
#: out of Candidates after later scans too: the detection does not read the
#: removal requests, so the next scan publishes the row as a candidate again.
_MARKED = (
    "EXISTS (SELECT 1 FROM removal_requests rr"
    " JOIN candidates cand ON cand.id = rr.candidate_id"
    " WHERE rr.media_item_id = r.media_item_id"
    " AND rr.state NOT IN ('cancelled', 'deleted')"
    " AND json_extract(cand.facts, '$.unit') = r.unit"
    " AND (SELECT group_concat(value, ',') FROM"
    "      (SELECT value FROM json_each(cand.facts, '$.seasons') ORDER BY value))"
    "  IS (SELECT group_concat(value, ',') FROM"
    "      (SELECT value FROM json_each(r.seasons) ORDER BY value)))"
)


def _library_filter(library) -> tuple[str, tuple]:
    """The library filter (#183): the rows of one Plex library, by its key."""
    if not library or library == 'all':
        return '1 = 1', ()
    return ('r.media_item_id IN (SELECT mi.id FROM media_items mi'
            ' JOIN libraries l ON l.id = mi.library_id WHERE l.plex_key = ?)', (library,))


def _not_marked(scope: Scope | None) -> tuple[str, tuple]:
    """#195: a marked candidate is listed in Leaving soon, not here.

    #211: with a request's :class:`Scope`, the marked ids are read once and
    excluded by an uncorrelated lookup.
    """
    if scope is None:
        return f'NOT {_MARKED}', ()
    return 'r.id NOT IN (SELECT value FROM json_each(?))', (scope.marked(),)


def _filters(category, type_, kind: str, library=None,
             scope: Scope | None = None) -> tuple[str, tuple]:
    """The category, the type (#176) and the library (#183) filters, combined."""
    by_category, category_params = _category_filter(category, kind)
    by_type, type_params = _type_filter(type_)
    by_library, library_params = _library_filter(library)
    marked, marked_params = _not_marked(scope) if kind == 'candidate' else ('1 = 1', ())
    return (f'{by_category} AND {by_type} AND {by_library} AND {marked}',
            (*category_params, *type_params, *library_params, *marked_params))


def page_rows(conn, kind: str, *, category=None, limit: int = 50, offset: int = 0,
              settings=None, sort: str | None = None, scope: Scope | None = None,
              type_: str | None = None, reverse: bool = False,
              library: str | None = None) -> list[dict]:
    """One page of the rows of ``kind``, filtered and ordered in SQL."""
    scope = scope if scope is not None else Scope(conn, settings)
    predicate, params = scope.predicate(prefix='r.')
    filtered, filter_params = _filters(category, type_, kind, library, scope)
    chosen = active_sort(sort)
    order = (_REVERSED_SQL_ORDERS if reverse else _SQL_ORDERS)[chosen]
    join = (' LEFT JOIN media_items media ON media.id = r.media_item_id'
            if chosen in _JOINED_SORTS else '')
    columns = ', '.join(f'r.{name}' for name in COLUMNS)
    sql = (f'SELECT {columns} FROM scan_rows r{join}'
           f' WHERE r.kind = ? AND {predicate} AND {filtered}'
           f' ORDER BY {order} LIMIT ? OFFSET ?')
    values = [kind, *params, *filter_params, limit, offset]
    rows = [decoded_row(row) for row in conn.execute(sql, values)]
    _scope_counts(conn, rows)
    return rows


def _scope_counts(conn, rows) -> None:
    """Add what each series or seasons row would delete (#128).

    The counts are read from the synced episode rows of this page's items,
    never stored in the cache: migration 014's columns are fixed, and a
    derived value does not need a schema change. Proven-absent episodes are
    outside the scope, exactly as the size is.
    """
    wanted = sorted({row['media_item_id'] for row in rows
                     if row['unit'] in (Unit.SERIES.value, Unit.SEASONS.value)})
    if not wanted:
        return
    marks = ', '.join('?' for _ in wanted)
    series_keys = {int(row['id']): row['plex_rating_key'] for row in conn.execute(
        f'SELECT id, plex_rating_key FROM media_items WHERE id IN ({marks})', wanted)}
    if not series_keys:
        return
    key_marks = ', '.join('?' for _ in series_keys)
    episodes: dict[str, dict[int, int]] = {}
    for row in conn.execute(
            'SELECT series_rating_key, season_number, COUNT(*) FROM episodes'
            f' WHERE plex_present = 1 AND series_rating_key IN ({key_marks})'
            ' GROUP BY series_rating_key, season_number', tuple(series_keys.values())):
        episodes.setdefault(row[0], {})[row[1]] = int(row[2])
    for row in rows:
        key = series_keys.get(row['media_item_id'])
        if key is None:
            continue
        seasons = episodes.get(key, {})
        if row['unit'] == Unit.SEASONS.value:
            wanted_seasons = set(row['seasons'])
            row['episode_count'] = sum(count for number, count in seasons.items()
                                       if number in wanted_seasons)
        else:
            row['season_count'] = len(seasons)
            row['episode_count'] = sum(seasons.values())


def count_rows(conn, kind: str, *, category=None, settings=None,
               scope: Scope | None = None, type_: str | None = None,
               library: str | None = None) -> tuple[int, int]:
    """How many rows of ``kind`` match, and how many bytes they take."""
    scope = scope if scope is not None else Scope(conn, settings)
    predicate, params = scope.predicate(prefix='r.')
    filtered, filter_params = _filters(category, type_, kind, library, scope)
    row = conn.execute(
        'SELECT COUNT(*), COALESCE(SUM(r.size_bytes), 0) FROM scan_rows r'
        f' WHERE r.kind = ? AND {predicate} AND {filtered}',
        [kind, *params, *filter_params]).fetchone()
    return int(row[0]), int(row[1])


def category_counts(conn, kind: str, *, settings=None,
                    scope: Scope | None = None, type_: str | None = None,
                    library: str | None = None, total: int | None = None) -> dict[str, int]:
    """The counts of the category filters, of one kind, counted in SQL.

    #176/#183: within the chosen type and library, so each count says what
    its button shows.
    """
    scope = scope if scope is not None else Scope(conn, settings)
    predicate, params = scope.predicate(prefix='r.')
    filtered, filter_params = _filters(None, type_, kind, library, scope)
    found = {row[0]: int(row[1]) for row in conn.execute(
        'SELECT c.category, COUNT(*) FROM scan_row_categories c'
        ' JOIN scan_rows r ON r.id = c.scan_row_id'
        f' WHERE c.kind = ? AND {predicate} AND {filtered} GROUP BY c.category',
        [kind, *params, *filter_params])}
    if total is None:  # #211: the caller may already know it
        total = count_rows(conn, kind, settings=settings, scope=scope, type_=type_,
                           library=library)[0]
    return {'all': total, **{category.value: found.get(category.value, 0)
                             for category in Category}}


def type_counts(conn, kind: str, *, category=None, settings=None,
                scope: Scope | None = None, library: str | None = None) -> dict[str, int]:
    """The counts of the type filters, within the chosen category (#176) and
    library (#183)."""
    scope = scope if scope is not None else Scope(conn, settings)
    predicate, params = scope.predicate(prefix='r.')
    filtered, filter_params = _filters(category, None, kind, library, scope)
    found = {row[0]: int(row[1]) for row in conn.execute(
        'SELECT r.unit, COUNT(*) FROM scan_rows r'
        f' WHERE r.kind = ? AND {predicate} AND {filtered} GROUP BY r.unit',
        [kind, *params, *filter_params])}
    return {'all': sum(found.values()),
            **{name: sum(found.get(unit, 0) for unit in units)
               for name, units in TYPE_UNITS.items()}}


def library_counts(conn, kind: str, *, category=None, type_: str | None = None,
                   settings=None, scope: Scope | None = None,
                   total: int | None = None) -> dict[str, int]:
    """The counts of the library filters (#183), by Plex key, within the
    chosen category and type."""
    scope = scope if scope is not None else Scope(conn, settings)
    predicate, params = scope.predicate(prefix='r.')
    filtered, filter_params = _filters(category, type_, kind, None, scope)
    found = {str(row[0]): int(row[1]) for row in conn.execute(
        'SELECT l.plex_key, COUNT(*) FROM scan_rows r'
        ' JOIN media_items mi ON mi.id = r.media_item_id'
        ' JOIN libraries l ON l.id = mi.library_id'
        f' WHERE r.kind = ? AND {predicate} AND {filtered} GROUP BY l.plex_key',
        [kind, *params, *filter_params])}
    if total is None:  # #211: the caller may already know it
        total = count_rows(conn, kind, category=category, settings=settings, scope=scope,
                           type_=type_)[0]
    return {'all': total, **found}


def library_titles(conn, media_item_ids) -> dict[int, str]:
    """The Plex library title of each of those items (#183), in one query."""
    wanted = sorted(set(media_item_ids))
    if not wanted:
        return {}
    marks = ', '.join('?' for _ in wanted)
    return {int(row[0]): row[1] for row in conn.execute(
        'SELECT mi.id, l.title FROM media_items mi JOIN libraries l ON l.id = mi.library_id'
        f' WHERE mi.id IN ({marks})', wanted)}


def item_years(conn, media_item_ids) -> dict[int, int]:
    """The year of each of those items that has one (#193), in one query."""
    wanted = sorted(set(media_item_ids))
    if not wanted:
        return {}
    marks = ', '.join('?' for _ in wanted)
    return {int(row[0]): int(row[1]) for row in conn.execute(
        f'SELECT id, year FROM media_items WHERE id IN ({marks}) AND year IS NOT NULL',
        wanted)}


def libraries(conn, settings) -> tuple[tuple[str, str], ...]:
    """The curated Plex libraries a list can be filtered to (#183): key and
    title, by title."""
    curated = library_scope.curated_library_keys(settings)
    return tuple((str(row[0]), row[1]) for row in conn.execute(
        'SELECT plex_key, title FROM libraries ORDER BY title, plex_key')
        if library_scope.library_is_curated(str(row[0]), curated))


def totals(conn, *, settings=None,
           scope: Scope | None = None) -> dict[str, tuple[int, int]]:
    """Count and bytes of every kind in scope, in one query."""
    scope = scope if scope is not None else Scope(conn, settings)
    predicate, params = scope.predicate(prefix='r.')
    marked, marked_params = _not_marked(scope)
    return {row[0]: (int(row[1]), int(row[2])) for row in conn.execute(
        'SELECT r.kind, COUNT(*), COALESCE(SUM(r.size_bytes), 0) FROM scan_rows r'
        f" WHERE {predicate} AND (r.kind != 'candidate' OR {marked})"
        ' GROUP BY r.kind', [*params, *marked_params])}


def move_kept_row(conn, media_item_id: int, unit: str, seasons, *, kept: bool,
                  reason: str = '', reason_parts=()) -> int:
    """#195, AUD-009: move the published rows a keep covers between the lists.

    Keep forever moves the covered rows to Protected at once, with the
    protection reason the next scan will give them; undoing the keep moves
    them back to Candidates. A keep covers exactly its scope, except on a
    series: a keep on any part of a series covers every unit of it, so every
    row of the series moves (the protection engine answers whether the keep
    still exists; this only moves the cached rows). Only the cached rows
    move: the next scan publishes the same result from the protections.
    Returns how many rows moved.
    """
    wanted = sorted(set(int(number) for number in seasons))
    try:
        whole_series = is_series_unit(Unit(unit))
    except ValueError:
        whole_series = False
    source, target = ('candidate', 'protected') if kept else ('protected', 'candidate')
    moved = []
    for row in conn.execute(
            'SELECT id, seasons, protection_kind, unit FROM scan_rows'
            ' WHERE kind = ? AND media_item_id = ?',
            (source, media_item_id)):
        stored = sorted(set(int(number) for number in json.loads(row[1] or '[]')))
        if whole_series:
            try:
                row_is_series = is_series_unit(Unit(row[3]))
            except ValueError:
                continue
            if not row_is_series:
                continue
        elif row[3] != unit or stored != wanted:
            continue
        if kept or row[2] == 'keep_forever':
            moved.append(int(row[0]))
    for row_id in moved:
        conn.execute(
            'UPDATE scan_rows SET kind = ?, protection_kind = ?, protection_reason = ?,'
            ' protection_reason_parts = ? WHERE id = ?',
            (target, 'keep_forever' if kept else None, reason if kept else None,
             json.dumps(list(reason_parts)) if kept else None, row_id))
        conn.execute('UPDATE scan_row_categories SET kind = ? WHERE scan_row_id = ?',
                     (target, row_id))
    conn.commit()
    return len(moved)


def protection_kinds(conn, *, settings=None,
                     scope: Scope | None = None) -> tuple[str, ...]:
    """The protection sources shown by the summary card, in SQL."""
    scope = scope if scope is not None else Scope(conn, settings)
    predicate, params = scope.predicate()
    return tuple(row[0] for row in conn.execute(
        "SELECT DISTINCT protection_kind FROM scan_rows WHERE kind = 'protected'"
        f" AND protection_kind IS NOT NULL AND {predicate}"
        ' ORDER BY protection_kind', params))
