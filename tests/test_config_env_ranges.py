"""S5 (#236): the environment overrides are range-checked at load.

``ALC_GRACE_DAYS`` uses the lifecycle engine's own rule and
``ALC_MINIMUM_RATING`` the range the Settings form enforces. An out-of-range
value is refused exactly as an unparsable one already is: a ``ValueError``
that stops the start with the variable named, before the defaults file is
created or an existing one changes.
"""

from __future__ import annotations

import pytest

from almali_library_curator.config import (
    MINIMUM_RATING_MAX, MINIMUM_RATING_MIN, Settings, load_settings,
)
from almali_library_curator.lifecycle.engine import MAX_GRACE_DAYS, MIN_GRACE_DAYS


@pytest.mark.parametrize("value", [MIN_GRACE_DAYS, 14, MAX_GRACE_DAYS])
def test_a_grace_days_value_inside_the_engine_range_is_accepted(tmp_path, value):
    assert load_settings(tmp_path, env={"ALC_GRACE_DAYS": str(value)}).grace_days == value


@pytest.mark.parametrize("value", [MIN_GRACE_DAYS - 1, MAX_GRACE_DAYS + 1, 0, -5])
def test_an_out_of_range_grace_days_is_refused_at_load(tmp_path, value):
    with pytest.raises(ValueError, match="ALC_GRACE_DAYS"):
        load_settings(tmp_path, env={"ALC_GRACE_DAYS": str(value)})


@pytest.mark.parametrize("value", [MINIMUM_RATING_MIN, 8.0, MINIMUM_RATING_MAX])
def test_a_minimum_rating_inside_the_form_range_is_accepted(tmp_path, value):
    assert load_settings(tmp_path, env={"ALC_MINIMUM_RATING": str(value)}).minimum_rating == value


@pytest.mark.parametrize("value", ["-0.5", "10.5", "nan", "inf", "-inf"])
def test_an_out_of_range_minimum_rating_is_refused_at_load(tmp_path, value):
    with pytest.raises(ValueError, match="ALC_MINIMUM_RATING"):
        load_settings(tmp_path, env={"ALC_MINIMUM_RATING": value})


@pytest.mark.parametrize("suffix,value", [
    ("ALC_GRACE_DAYS", str(MIN_GRACE_DAYS - 1)),
    ("ALC_GRACE_DAYS", str(MAX_GRACE_DAYS + 1)),
    ("ALC_MINIMUM_RATING", "-0.5"),
    ("ALC_MINIMUM_RATING", "10.5"),
])
def test_a_refused_range_creates_no_settings_file_and_changes_no_stored_value(
        tmp_path, suffix, value):
    path = tmp_path / "settings.json"
    with pytest.raises(ValueError):
        load_settings(tmp_path, env={suffix: value})
    assert not path.exists()

    original = b'{"grace_days": 21, "minimum_rating": 9.0}'
    path.write_bytes(original)
    with pytest.raises(ValueError):
        load_settings(tmp_path, env={suffix: value})
    assert path.read_bytes() == original


def test_the_load_range_and_the_settings_form_agree_on_the_minimum_rating():
    # The two refusals must name the same range: the loader must never accept
    # what the Settings form rejects, nor the other way round.
    from almali_library_curator.web.forms import validate_settings

    settings = Settings(config_dir=".")
    below = MINIMUM_RATING_MIN - 0.1
    above = MINIMUM_RATING_MAX + 0.1
    for raw, refused in ((str(MINIMUM_RATING_MIN), False), ("8.0", False),
                         (str(MINIMUM_RATING_MAX), False),
                         (str(below), True), (str(above), True),
                         ("nan", True), ("inf", True)):
        _, errors = validate_settings(settings, {"minimum_rating": raw})
        assert ("minimum_rating" in errors) is refused, raw


def test_the_grace_range_is_the_documented_three_to_sixty_days():
    # README and the spec both promise 3 to 60; the loader reads the engine's
    # constants, so a change there must not silently drift from the docs.
    assert (MIN_GRACE_DAYS, MAX_GRACE_DAYS) == (3, 60)
