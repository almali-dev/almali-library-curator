"""#236: a loaded play event carries no per-instance dictionary.

Detection loads every stored play as a :class:`PlayEvent`, and a server with
millions of them pays for an attribute dictionary no code reads. The event is
a slotted dataclass: one fixed layout per event, and every behaviour it had
(construction, equality, hashing and the watched rule) is unchanged.
"""

from __future__ import annotations

from dataclasses import fields
from datetime import datetime, timezone

import pytest

from almali_library_curator.detection.engine import PlayEvent, counts_as_watched


def event(**overrides) -> PlayEvent:
    values = {
        "user_id": 7,
        "user_name": "Marc",
        "rating_key": "100",
        "watched_flag": True,
        "played_at": datetime(2024, 3, 1, tzinfo=timezone.utc),
        "position_ms": 2_700_000,
        "duration_ms": 2_700_000,
    }
    values.update(overrides)
    return PlayEvent(**values)


def test_a_play_event_has_no_instance_dictionary():
    play = event()

    assert PlayEvent.__slots__ == tuple(field.name for field in fields(PlayEvent))
    assert not hasattr(play, "__dict__")
    # A frozen slotted dataclass refuses a new attribute: the layout is fixed.
    with pytest.raises((AttributeError, TypeError)):
        play.unexpected = 1  # type: ignore[attr-defined]


def test_a_play_event_still_compares_and_hashes_by_its_values():
    assert event() == event()
    assert event() != event(rating_key="101")
    assert len({event(), event()}) == 1


def test_the_watched_rule_reads_a_slotted_event_unchanged():
    played = event()
    unfinished = event(watched_flag=False, position_ms=60_000)

    assert counts_as_watched(played) is True
    assert counts_as_watched(unfinished) is False
    assert played.season_number is None and played.sequence == 0
