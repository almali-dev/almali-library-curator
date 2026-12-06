"""AUD-009 (#236): a "Keep forever" on any part of a series protects it all.

The owner decided (L30, "Serie sencera") that keeping any part of a series
— the series itself or any of its seasons — protects the whole series: no
unit of it is a candidate, can be marked or is removed while the keep
exists. A movie keep is unchanged.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from almali_library_curator.detection.models import Unit
from almali_library_curator.i18n import SUPPORTED_LOCALES, translate
from almali_library_curator.protection import ProtectionEngine, ProtectionKind
from almali_library_curator.protection.engine import (
    keep_forever_covers,
    kept_forever_units,
)

from helpers import default_settings, make_candidate, seed_item, seed_library

SERIES = "Lost in Space"


def series_scenario(conn):
    """One series and every unit of it the app can keep."""
    library_id = seed_library(conn, "2", "Shows", section_type="show")
    item = seed_item(conn, library_id, "700", SERIES, item_type="series")
    return (
        item,
        make_candidate(item, "700", SERIES, unit=Unit.SERIES),
        make_candidate(item, "700", f"{SERIES} S1", unit=Unit.SEASONS, seasons=(1,)),
        make_candidate(item, "700", f"{SERIES} S2", unit=Unit.SEASONS, seasons=(2,)),
        make_candidate(item, "700", f"{SERIES} S2–S3", unit=Unit.SEASONS, seasons=(2, 3)),
    )


def test_keeping_a_season_removes_every_unit_of_its_series_from_the_candidates(conn):
    _, series, season_one, season_two, seasons_2_3 = series_scenario(conn)
    engine = ProtectionEngine(conn, settings=default_settings())

    engine.keep_forever(season_two)

    outcome = engine.protect([series, season_one, season_two, seasons_2_3])
    assert outcome.candidates == ()
    assert [entry.candidate for entry in outcome.protected] == [
        series, season_one, season_two, seasons_2_3,
    ]
    assert all(
        entry.protection.kind is ProtectionKind.KEEP_FOREVER
        for entry in outcome.protected
    )


def test_keeping_the_series_covers_every_season_of_it(conn):
    _, series, season_one, season_two, seasons_2_3 = series_scenario(conn)
    engine = ProtectionEngine(conn, settings=default_settings())

    engine.keep_forever(series)

    for candidate in (season_one, season_two, seasons_2_3):
        assert engine.protection_for(candidate) is not None, candidate.title
        assert engine.protection_for(candidate).kind is ProtectionKind.KEEP_FOREVER


def test_undoing_the_keep_restores_every_unit_of_the_series(conn):
    _, series, season_one, season_two, seasons_2_3 = series_scenario(conn)
    engine = ProtectionEngine(conn, settings=default_settings())
    engine.keep_forever(season_two)

    engine.undo_keep_forever(season_two)

    outcome = engine.protect([series, season_one, season_two, seasons_2_3])
    assert outcome.protected == ()
    assert outcome.candidates == (series, season_one, season_two, seasons_2_3)


def test_undoing_one_keep_removes_the_whole_series_protection(conn):
    """A keep on the series and a keep on a season are one protection."""
    _, series, season_one, season_two, _ = series_scenario(conn)
    engine = ProtectionEngine(conn, settings=default_settings())
    engine.keep_forever(series)
    engine.keep_forever(season_two)

    # Snapshot rows carry the series' own scope; undoing it removes the
    # protection of the whole series, not just that scope.
    engine.undo_keep_forever(series)

    assert engine.protection_for(series) is None
    assert engine.protection_for(season_one) is None
    assert engine.protection_for(season_two) is None


def test_a_movie_keep_still_covers_only_the_movie(conn):
    """Movies are unchanged: a movie keep covers the movie, nothing wider."""
    library_id = seed_library(conn, "1", "Movies")
    kept = seed_item(conn, library_id, "100", "Tenet")
    other = seed_item(conn, library_id, "101", "Oldboy")
    kept_candidate = make_candidate(kept, "100", "Tenet")
    other_candidate = make_candidate(other, "101", "Oldboy")
    engine = ProtectionEngine(conn, settings=default_settings())

    engine.keep_forever(kept_candidate)

    assert engine.protection_for(kept_candidate) is not None
    assert engine.protection_for(other_candidate) is None


@pytest.mark.parametrize("locale", SUPPORTED_LOCALES)
def test_the_protected_reason_says_the_whole_series_is_protected(conn, locale):
    _, series, season_one, season_two, _ = series_scenario(conn)
    engine = ProtectionEngine(conn, settings=default_settings(locale=locale))

    engine.keep_forever(season_two)
    (entry,) = engine.protect([season_one]).protected

    assert entry.reason_parts == (
        {"key": "protection.reason.keep_forever_series", "params": {}},
    )
    assert entry.reason == translate("protection.reason.keep_forever_series", locale)
    assert "series" in entry.reason or "sèrie" in entry.reason or "serie" in entry.reason


def test_the_whole_series_sentence_is_in_every_catalog():
    from almali_library_curator.i18n import load_catalogs

    catalogs = load_catalogs()
    for locale in SUPPORTED_LOCALES:
        assert "protection.reason.keep_forever_series" in catalogs[locale], locale


def test_every_protection_consumer_answers_with_the_one_rule(conn):
    """AUD-009 guard: no path may keep its own idea of what a keep covers."""
    _, series, season_one, season_two, seasons_2_3 = series_scenario(conn)
    engine = ProtectionEngine(conn, settings=default_settings())
    engine.keep_forever(season_two)
    units = [series, season_one, season_two, seasons_2_3]
    facts = [(c.media_item_id, c.unit, tuple(c.seasons)) for c in units]

    # The scan (candidate detection) and the entry point marking and the
    # final re-check use answer every unit of the series the same way.
    assert engine.protect(units).candidates == ()
    for candidate in units:
        assert engine.protection_for(candidate) is not None, candidate.title

    # The screens ask the same rule, read in one query.
    covered = kept_forever_units(conn, facts)
    assert covered == frozenset(facts), covered

    # And the rule function itself, on the stored details, agrees.
    stored = conn.execute(
        "SELECT detail FROM protections WHERE kind = 'keep_forever'"
    ).fetchall()
    details = tuple(row[0] for row in stored)
    for candidate in units:
        assert keep_forever_covers(
            media_item_id=candidate.media_item_id, unit=candidate.unit,
            seasons=candidate.seasons, details=details,
        ) is not None, candidate.title


def test_no_path_outside_the_protection_package_reads_the_rule_itself():
    """AUD-009 guard: the rule lives in one place only.

    A second copy of "which stored keeps cover this unit" is how the guard
    could disagree between paths, so nothing outside ``protection/`` may
    query the ``protections`` table for a keep.
    """
    import almali_library_curator

    package = Path(almali_library_curator.__file__).resolve().parent
    offenders = []
    for path in package.rglob("*.py"):
        if path.parent.name == "protection":
            continue
        source = path.read_text(encoding="utf-8")
        for statement in ("FROM protections", "INTO protections", "UPDATE protections"):
            if statement in source:
                offenders.append((path.relative_to(package).as_posix(), statement))
    assert offenders == []
