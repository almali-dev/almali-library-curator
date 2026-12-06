"""The protection engine (S4).

The engine answers one question per item: what protection covers it?
Three protections exist — a protected library, a high rating and a
hand-pressed "Keep forever" — and when several apply, the deterministic
precedence is library, then rating, then kept forever.

The engine only filters and records protections. It never creates,
marks or otherwise advances a removal, so removing a protection can only
make items candidates again.

One rule answers what a stored "Keep forever" covers (AUD-009): a keep on
any part of a series keeps the whole series. Every guard and every screen
asks that rule, so none of them can disagree.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Sequence

from almali_library_curator.config import Settings
from almali_library_curator.detection import text
from almali_library_curator.detection.models import Candidate, Unit
from almali_library_curator.i18n import DEFAULT_LOCALE
from almali_library_curator.protection.models import (
    ProtectedCandidate,
    Protection,
    ProtectionKind,
    ProtectionOutcome,
    is_series_unit,
)
from almali_library_curator.ratings import as_rating

logger = logging.getLogger(__name__)


def keep_forever_detail(unit: Unit, seasons: Sequence[int]) -> str:
    """The stored scope of a kept-forever row: the unit that was pressed.

    A seasons row stores ``seasons:2,3`` (sorted, deduplicated); a series
    or movie row stores its bare unit. The scope records what the owner
    kept; it no longer narrows what the protection covers, because a keep
    on any part of a series protects the whole series (AUD-009).
    """
    if unit is Unit.SEASONS:
        numbers = ",".join(str(number) for number in sorted(set(seasons)))
        return f"{unit.value}:{numbers}"
    return unit.value


def parse_keep_forever_detail(detail: str | None) -> tuple[Unit, tuple[int, ...]] | None:
    """Decode a kept-forever scope; ``None`` when the detail is malformed."""
    if not detail:
        return None
    unit_text, separator, seasons_text = detail.partition(":")
    try:
        unit = Unit(unit_text)
    except ValueError:
        return None
    if unit is not Unit.SEASONS:
        return (unit, ()) if not separator else None
    if not seasons_text:
        return None
    try:
        numbers = tuple(sorted({int(part) for part in seasons_text.split(",") if part}))
    except ValueError:
        return None
    return unit, numbers


# The size of the chunks of a query, so a long list of ids never exceeds
# the number of parameters SQLite accepts.
_CHUNK = 500


def _chunks(values: list[int]):
    """The values in chunks of a size every SQLite accepts."""
    for start in range(0, len(values), _CHUNK):
        yield values[start:start + _CHUNK]


def keep_forever_details(
    conn: sqlite3.Connection, media_item_ids: Sequence[int]
) -> dict[int, tuple[str, ...]]:
    """The stored "Keep forever" scopes of those items, read once."""
    grouped: dict[int, list[str]] = {}
    for chunk in _chunks(sorted({int(identifier) for identifier in media_item_ids})):
        marks = ", ".join("?" for _ in chunk)
        for row in conn.execute(
            "SELECT media_item_id, detail FROM protections"
            f" WHERE kind = ? AND media_item_id IN ({marks}) ORDER BY id",
            (ProtectionKind.KEEP_FOREVER.value, *chunk),
        ):
            if row["media_item_id"] is None:
                continue
            grouped.setdefault(int(row["media_item_id"]), []).append(row["detail"])
    return {key: tuple(values) for key, values in grouped.items()}


def keep_forever_covers(
    *,
    media_item_id: int,
    unit: Unit,
    seasons: Sequence[int] = (),
    details: Sequence[str],
) -> Protection | None:
    """The one "Keep forever" rule (AUD-009).

    A keep on any part of a series protects the whole series: the stored
    scope that was pressed (the series, one season, several seasons) never
    narrows it. A movie keep covers the movie, and a kept version covers
    that version, exactly as before.

    A damaged scope names no unit, so it fails closed: the item stays
    protected instead of silently losing a keep the app cannot read (S4
    lead sentence, S6 anti-goal).
    """
    for detail in details:
        scope = parse_keep_forever_detail(detail)
        if scope is None:
            logger.warning(
                "keep_forever_scope_damaged",
                extra={"media_item_id": media_item_id, "detail": detail},
            )
            return Protection(
                kind=ProtectionKind.KEEP_FOREVER,
                media_item_id=media_item_id,
                detail=detail,
            )
        kept_unit, kept_seasons = scope
        if is_series_unit(unit):
            # Any keep on the series covers every unit of it.
            if is_series_unit(kept_unit):
                return Protection(
                    kind=ProtectionKind.KEEP_FOREVER,
                    media_item_id=media_item_id,
                    detail=detail,
                )
            continue
        if kept_unit is not unit:
            continue
        if unit is Unit.SEASONS and set(kept_seasons) != set(seasons):
            continue
        return Protection(
            kind=ProtectionKind.KEEP_FOREVER,
            media_item_id=media_item_id,
            detail=detail,
        )
    return None


def kept_forever_units(
    conn: sqlite3.Connection,
    units: Sequence[tuple[int, Unit, Sequence[int]]],
) -> frozenset[tuple[int, Unit, tuple[int, ...]]]:
    """Which of ``units`` a stored keep covers, read in one query.

    The screens ask this function instead of keeping a copy of the rule, so
    no two paths can disagree about a kept series.
    """
    normalized = [
        (int(media_item_id), unit, tuple(seasons))
        for media_item_id, unit, seasons in units
    ]
    if not normalized:
        return frozenset()
    details = keep_forever_details(
        conn, [media_item_id for media_item_id, _, _ in normalized]
    )
    return frozenset(
        (media_item_id, unit, seasons)
        for media_item_id, unit, seasons in normalized
        if keep_forever_covers(
            media_item_id=media_item_id,
            unit=unit,
            seasons=seasons,
            details=details.get(media_item_id, ()),
        )
        is not None
    )


def kept_forever_ids(
    conn: sqlite3.Connection, media_item_ids: Sequence[int]
) -> frozenset[int]:
    """The items with a stored "Keep forever", read in one query.

    A keep is always stored on a part of the item it protects, and under
    the whole-series rule that protects every unit of the item, so a
    marker only needs to know whether the item has a keep at all.
    """
    return frozenset(keep_forever_details(conn, media_item_ids))


def keep_forever_key(unit: Unit) -> str:
    """The reason a kept unit shows: on a series, the whole series is kept."""
    if is_series_unit(unit):
        return "protection.reason.keep_forever_series"
    return "protection.reason.keep_forever"


class ProtectionEngine:
    """Decides what protection covers an item (S4)."""

    def __init__(self, conn: sqlite3.Connection, *, settings: Settings) -> None:
        self.conn = conn
        self.settings = settings
        self.locale = settings.locale or DEFAULT_LOCALE

    # -- public interface -------------------------------------------------

    def protection_for(self, candidate: Candidate) -> Protection | None:
        """The protection covering ``candidate``, or ``None``.

        The answer follows the database and the settings, so the same
        state always answers the same way: this is the entry point the
        final re-check before deletion reuses (S4, S5 step 4).
        """
        return self._protection_for(candidate, self._protected_libraries())

    def protect(self, candidates: Sequence[Candidate]) -> ProtectionOutcome:
        """Split ``candidates`` into the survivors and the protected."""
        protected_libraries = self._protected_libraries()
        library_ids = self._library_ids(candidates)
        keep_forever = self._keep_forever_protections(candidates)
        survivors: list[Candidate] = []
        protected: list[ProtectedCandidate] = []
        for candidate in candidates:
            protection = self._protection_for(candidate, protected_libraries, library_ids, keep_forever)
            if protection is None:
                survivors.append(candidate)
            else:
                parts = self._reason_parts(protection, candidate)
                protected.append(
                    ProtectedCandidate(
                        candidate=candidate,
                        protection=protection,
                        reason=text.render_reason(self.locale, parts),
                        reason_parts=parts,
                    )
                )
        logger.info(
            "protection_applied",
            extra={"candidates": len(survivors), "protected": len(protected)},
        )
        return ProtectionOutcome(candidates=tuple(survivors), protected=tuple(protected))

    def keep_forever(self, candidate: Candidate) -> None:
        """Persist the "Keep forever" protection for exactly this row."""
        detail = keep_forever_detail(candidate.unit, candidate.seasons)
        existing = self.conn.execute(
            "SELECT id FROM protections WHERE kind = ? AND media_item_id = ?"
            " AND detail = ?",
            (ProtectionKind.KEEP_FOREVER.value, candidate.media_item_id, detail),
        ).fetchone()
        if existing is None:
            self.conn.execute(
                "INSERT INTO protections (kind, media_item_id, detail)"
                " VALUES (?, ?, ?)",
                (ProtectionKind.KEEP_FOREVER.value, candidate.media_item_id, detail),
            )
        self.conn.commit()
        logger.info(
            "keep_forever_recorded",
            extra={"media_item_id": candidate.media_item_id, "detail": detail},
        )

    def undo_keep_forever(self, candidate: Candidate) -> None:
        """Remove the "Keep forever" protection, making the item a
        candidate again.

        On a series, one keep protects the whole series, so removing the
        keep removes the protection of the whole series: every stored keep
        of that item goes, whatever scope it was stored with (AUD-009).
        A movie keeps the exact scope.

        A damaged stored scope belongs to no unit and no set of seasons, so
        it is cleared too: the owner must be able to undo a protection the
        engine could not read.
        """
        detail = keep_forever_detail(candidate.unit, candidate.seasons)
        if is_series_unit(candidate.unit):
            self.conn.execute(
                "DELETE FROM protections WHERE kind = ? AND media_item_id = ?",
                (ProtectionKind.KEEP_FOREVER.value, candidate.media_item_id),
            )
        else:
            self.conn.execute(
                "DELETE FROM protections WHERE kind = ? AND media_item_id = ?"
                " AND detail = ?",
                (ProtectionKind.KEEP_FOREVER.value, candidate.media_item_id, detail),
            )
            damaged = self.conn.execute(
                "SELECT id, detail FROM protections WHERE kind = ? AND media_item_id = ?",
                (ProtectionKind.KEEP_FOREVER.value, candidate.media_item_id),
            ).fetchall()
            for row in damaged:
                if parse_keep_forever_detail(row["detail"]) is None:
                    self.conn.execute(
                        "DELETE FROM protections WHERE id = ?", (row["id"],)
                    )
        self.conn.commit()
        logger.info(
            "keep_forever_removed",
            extra={"media_item_id": candidate.media_item_id, "detail": detail},
        )

    def keep_forever_for(self, candidate: Candidate) -> Protection | None:
        """The "Keep forever" protection covering ``candidate``, or ``None``.

        The keep-only answer: the screens and the row movement ask it after
        a keep or an undo, so what they show follows the same rule the scan
        and the final re-check apply.
        """
        return self._keep_forever_protection(candidate)

    def protected_library_ids(self) -> tuple[int, ...]:
        """Ids of the libraries protected by their flag or by the settings."""
        return tuple(sorted(self._protected_libraries()))

    # -- resolution ---------------------------------------------------------

    def _protection_for(
        self,
        candidate: Candidate,
        protected_libraries: dict[int, str],
        library_ids: dict[int, int] | None = None,
        keep_forever: dict[int, tuple[str, ...]] | None = None,
    ) -> Protection | None:
        """One item's protection, in the S4 precedence order: library,
        then rating, then kept forever.

        A whole pass hands over the facts it already read, so one query
        answers for every candidate instead of one query per candidate.
        """
        library = self._library_protection(candidate, protected_libraries, library_ids)
        if library is not None:
            return library
        rating = self._rating_protection(candidate)
        if rating is not None:
            return rating
        return self._keep_forever_protection(candidate, keep_forever)

    def _protected_libraries(self) -> dict[int, str]:
        """The protected libraries with their titles.

        A library is protected when its ``libraries.protected`` flag is
        set or when ``settings.protected_libraries`` names it — a
        ``plex_key`` matched exactly, a ``title`` case-insensitively.
        It is unprotected only when neither source names it any more.
        """
        names = {
            name.strip() for name in self.settings.protected_libraries if name.strip()
        }
        titles = {name.casefold() for name in names}
        libraries: dict[int, str] = {}
        for row in self.conn.execute(
            "SELECT id, plex_key, title, protected FROM libraries"
        ):
            if (
                row["protected"]
                or row["plex_key"] in names
                or (row["title"] or "").casefold() in titles
            ):
                libraries[int(row["id"])] = row["title"]
        return libraries

    def _library_ids(self, candidates: Sequence[Candidate]) -> dict[int, int]:
        """The library of the items of this pass, read once for the pass.

        Only the items of the pass are read, so a pass over one item does
        not read the whole library.
        """
        ids = [candidate.media_item_id for candidate in candidates]
        library_ids: dict[int, int] = {}
        for chunk in _chunks(ids):
            marks = ", ".join("?" for _ in chunk)
            for row in self.conn.execute(
                f"SELECT id, library_id FROM media_items WHERE id IN ({marks})", chunk
            ):
                if row["library_id"] is not None:
                    library_ids[int(row["id"])] = int(row["library_id"])
        return library_ids

    def _library_protection(
        self,
        candidate: Candidate,
        protected_libraries: dict[int, str],
        library_ids: dict[int, int] | None = None,
    ) -> Protection | None:
        if library_ids is None:
            row = self.conn.execute(
                "SELECT library_id FROM media_items WHERE id = ?",
                (candidate.media_item_id,),
            ).fetchone()
            if row is None or row["library_id"] is None:
                return None
            library_id = int(row["library_id"])
        else:
            library_id = library_ids.get(candidate.media_item_id)
            if library_id is None:
                return None
        title = protected_libraries.get(library_id)
        if title is None:
            return None
        return Protection(kind=ProtectionKind.LIBRARY, library_id=library_id, detail=title)

    def _rating_protection(self, candidate: Candidate) -> Protection | None:
        if not self.settings.rating_protection_enabled:
            return None
        # #192 R3-4: a rating an earlier version stored that is not a finite
        # number inside the 0-10 scale is no rating, exactly as a missing
        # one (owner: "3. rebutjar-la"): it protects nothing, and the pass
        # never stops on it.
        rating = as_rating(candidate.rating)
        if rating is None or rating < self.settings.minimum_rating:
            return None
        return Protection(
            kind=ProtectionKind.RATING,
            media_item_id=candidate.media_item_id,
            detail=text.format_rating(rating),
        )

    def _keep_forever_protections(self, candidates: Sequence[Candidate]) -> dict[int, tuple[str, ...]]:
        """The "Keep forever" scopes of the items of this pass, read once."""
        return keep_forever_details(
            self.conn, [candidate.media_item_id for candidate in candidates]
        )

    def _keep_forever_protection(
        self, candidate: Candidate, keep_forever: dict[int, tuple[str, ...]] | None = None
    ) -> Protection | None:
        details = (
            keep_forever.get(candidate.media_item_id, ())
            if keep_forever is not None
            else keep_forever_details(self.conn, [candidate.media_item_id]).get(
                candidate.media_item_id, ()
            )
        )
        return keep_forever_covers(
            media_item_id=candidate.media_item_id,
            unit=candidate.unit,
            seasons=candidate.seasons,
            details=details,
        )

    def _reason_parts(
        self, protection: Protection, candidate: Candidate
    ) -> tuple[text.ReasonPart, ...]:
        """The same sentence as a key plus raw parameters (#47)."""
        if protection.kind is ProtectionKind.LIBRARY:
            return (
                text.reason_part(
                    "protection.reason.library",
                    library=protection.detail or "",
                ),
            )
        if protection.kind is ProtectionKind.RATING:
            return (
                text.reason_part(
                    "protection.reason.rating",
                    rating=protection.detail or "",
                    minimum=self.settings.minimum_rating,
                ),
            )
        return (text.reason_part(keep_forever_key(candidate.unit)),)
