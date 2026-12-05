"""S5 (#236): README's variable table and ``_ENV_OVERRIDES`` must not drift.

Every ``ALC_`` variable that overrides a setting has a row in README's
configuration table, and every variable that table documents as a setting
override still exists. Variables the app reads outside the settings table
(the config directory and the login, cookie and proxy variables) are listed
here so the reverse check stays exact.
"""

from __future__ import annotations

import re
from pathlib import Path

from almali_library_curator.config import _ENV_OVERRIDES

ROOT = Path(__file__).resolve().parents[2]

# Read by the app, but not through ``_ENV_OVERRIDES``: the config directory is
# resolved before the settings file, the login and cookie variables belong to
# the web layer, and the proxy count to the reverse-proxy setup.
NOT_SETTINGS_OVERRIDES = frozenset({
    "ALC_CONFIG_DIR",
    "ALC_AUTH_USER",
    "ALC_AUTH_PASSWORD",
    "ALC_AUTH_PASSWORD_FILE",
    "ALC_AUTH_PASSWORD_HASH",
    "ALC_SECURE_COOKIES",
    "ALC_TRUSTED_PROXIES",
})

_ROW = re.compile(r"^\|\s*`ALC_[^|]*\|")
_NAME = re.compile(r"ALC_[A-Z0-9_]+")


def _documented_names() -> set[str]:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    rows = "\n".join(line for line in text.splitlines() if _ROW.match(line))
    assert rows, "no ALC_ rows in README's variable table"
    return set(_NAME.findall(rows))


def test_every_settings_override_has_a_readme_row():
    expected = {f"ALC_{suffix}" for suffix in _ENV_OVERRIDES}
    missing = sorted(expected - _documented_names())
    assert not missing, "undocumented in README: " + ", ".join(missing)


def test_readme_documents_no_settings_override_the_code_dropped():
    expected = {f"ALC_{suffix}" for suffix in _ENV_OVERRIDES}
    stale = sorted(_documented_names() - expected - NOT_SETTINGS_OVERRIDES)
    assert not stale, "documented but not an override: " + ", ".join(stale)
