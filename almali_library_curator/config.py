"""Application settings.

Settings live in a JSON file inside the config directory (``/config`` in the
container) and can be overridden per run by environment variables prefixed
with ``ALC_``. A fresh install starts in dry-run mode and never deletes media
until the owner turns real deletion on.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import tempfile
import threading
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from typing import Any, Mapping

from almali_library_curator import secret_store
from almali_library_curator.i18n import SUPPORTED_LOCALES

logger = logging.getLogger(__name__)

ENV_PREFIX = "ALC_"
DEFAULT_CONFIG_DIR = "/config"
SETTINGS_FILE_NAME = "settings.json"
DATABASE_FILE_NAME = "almali-library-curator.db"

_TRUE_VALUES = {"1", "true", "yes", "on"}

# Credentials: never written to the settings file, never logged (S2). Each
# resolves as its non-blank ``ALC_`` variable > the encrypted ``secret_store``
# entry (S12 for the Plex token, S20 for the service keys) > empty.
SECRET_FIELDS = frozenset(
    {
        "plex_token",
        "sonarr_api_key",
        "radarr_api_key",
        "tautulli_api_key",
        "tmdb_api_token",
    }
)

# Resolved per run from the environment and the secrets store; never read
# from or written to the settings file.
RUNTIME_FIELDS = frozenset(
    {"plex_token_status", "plex_env_managed", "stored_secrets", "unreadable_secrets",
     "env_managed_services", "env_managed_fields", "settings_file_unreadable",
     "settings_invalid_keys"}
)

# S20: the optional services whose keys are entered in the app, with their
# key field and the environment fields that, while set, manage the service.
SERVICE_KEY_FIELDS = {
    "sonarr": "sonarr_api_key",
    "radarr": "radarr_api_key",
    "tautulli": "tautulli_api_key",
    "tmdb": "tmdb_api_token",
}
SERVICE_ENVIRONMENT_FIELDS = {
    "sonarr": ("sonarr_base_url", "sonarr_api_key"),
    "radarr": ("radarr_base_url", "radarr_api_key"),
    "tautulli": ("tautulli_base_url", "tautulli_api_key"),
    "tmdb": ("tmdb_api_token",),
}

# #128 S2: the numbers the app can show, in the order the setting names them.
RATING_SOURCES = ("critic", "audience", "highest")
RATING_SOURCE_DEFAULT = "critic"

# S5 (#236): the range the Settings form enforces for the minimum rating
# (``web/forms.py``, the ``rating`` parser), checked here too, so an
# environment value can never start the app with a protection the screen
# does not offer. Grace days reuse the lifecycle engine's own rule instead of
# a second copy of the numbers.
MINIMUM_RATING_MIN = 0.0
MINIMUM_RATING_MAX = 10.0

# Plex token origin, as ``Settings.plex_token_status`` reports it.
PLEX_TOKEN_NONE = "none"
PLEX_TOKEN_ENVIRONMENT = "environment"
PLEX_TOKEN_STORED = "stored"
PLEX_TOKEN_UNREADABLE = "unreadable"

# The environment variables that, while set, manage Plex instead of the app.
PLEX_ENVIRONMENT_FIELDS = ("plex_base_url", "plex_token")


@dataclass(frozen=True)
class Thresholds:
    """Detection thresholds, in months. Global settings in v1."""

    stalled_series_months: int = 6
    never_watched_months: int = 3
    cancelled_no_viewers_months: int = 6
    everyone_finished_months: int = 1
    # #135: its own category, so its own window. Wider than the everyone
    # finished one on purpose: the latest finished season always stays.
    running_series_finished_seasons_months: int = 3
    movies_not_rewatched_months: int = 18


@dataclass(frozen=True)
class Settings:
    """Resolved settings for one application run."""

    config_dir: Path
    database_path: Path | None = None
    log_level: str = "INFO"
    dry_run: bool = True
    locale: str = "en"
    grace_days: int = 14
    collection_name: str = "Leaving soon"
    minimum_rating: float = 8.0
    rating_protection_enabled: bool = True
    # #128 S2: which number the card shows and the rating protection reads:
    # Plex's critic rating (the released behaviour), the audience rating, or
    # the highest of critic, audience and TMDB.
    rating_source: str = RATING_SOURCE_DEFAULT
    protected_libraries: tuple[str, ...] = ()
    curated_libraries: tuple[str, ...] = ()
    excluded_users: tuple[str, ...] = ()
    scan_time: str = "06:00"
    scheduler_enabled: bool = True
    plex_base_url: str = ""
    plex_token: str = field(default="", repr=False)
    plex_token_status: str = PLEX_TOKEN_NONE
    plex_env_managed: bool = False
    plex_timeout_seconds: float = 15.0
    # S23: a Plex server on the local network answers a full sync in a few
    # dozen requests; five a second turned that into minutes of sleep. The
    # retries, the backoff and the redirect refusal still apply.
    plex_rate_limit_per_second: float = 20.0
    plex_page_size: int = 200
    plex_path_map: tuple[tuple[str, str], ...] = ()
    sonarr_base_url: str = ""
    sonarr_api_key: str = field(default="", repr=False)
    radarr_base_url: str = ""
    radarr_api_key: str = field(default="", repr=False)
    # S15 rule 2: a configured arr removes its own unit type unless its
    # switch is off; its status and linking jobs keep working either way.
    radarr_deletes: bool = True
    sonarr_deletes: bool = True
    tautulli_base_url: str = ""
    tautulli_api_key: str = field(default="", repr=False)
    tmdb_base_url: str = ""
    tmdb_api_token: str = field(default="", repr=False)
    # S20 runtime facts: which service keys came from the encrypted store,
    # which stored entries could not be read, which services the
    # environment manages.
    stored_secrets: tuple[str, ...] = ()
    unreadable_secrets: tuple[str, ...] = ()
    env_managed_services: tuple[str, ...] = ()
    # #231: the settings an ALC_* variable sets for this run.
    env_managed_fields: tuple[str, ...] = ()
    # #232: the settings file exists but cannot be read. The defaults are in
    # use, every screen says so, and no write replaces the damaged bytes.
    settings_file_unreadable: bool = False
    # #232: the stored keys whose value had the wrong type, so its default is
    # in use. A default can widen what deletion may touch (no protected
    # library, every library curated, no excluded user), so every screen names
    # them. Runtime only: the file keeps the value the owner must repair.
    settings_invalid_keys: tuple[str, ...] = ()
    media_root: str = "/media"
    unraid_root: str = ""
    thresholds: Thresholds = field(default_factory=Thresholds)

    def __post_init__(self) -> None:
        if not isinstance(self.scan_time, str) or not re.fullmatch(
            r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", self.scan_time
        ):
            raise ValueError("scan_time must be a local time in HH:MM format")
        # S1e (#47): an unsupported language is refused, like an invalid scan
        # time, instead of silently rendering a half-translated screen.
        _validated_locale(self.locale)
        if self.rating_source not in RATING_SOURCES:
            raise ValueError(
                "rating_source (ALC_RATING_SOURCE) must be one of: "
                + ", ".join(RATING_SOURCES)
            )
        object.__setattr__(self, "config_dir", Path(self.config_dir))
        database_path = (
            self.config_dir / DATABASE_FILE_NAME
            if self.database_path is None
            else Path(self.database_path)
        )
        object.__setattr__(self, "database_path", database_path)
        object.__setattr__(self, "protected_libraries", tuple(self.protected_libraries))
        object.__setattr__(self, "curated_libraries", tuple(self.curated_libraries))
        object.__setattr__(self, "excluded_users", tuple(self.excluded_users))
        for name in ("stored_secrets", "unreadable_secrets", "env_managed_services",
                     "env_managed_fields", "settings_invalid_keys"):
            object.__setattr__(self, name, tuple(getattr(self, name)))
        object.__setattr__(self, "plex_path_map", _parse_path_map(self.plex_path_map))


_ENV_OVERRIDES: dict[str, tuple[str, type]] = {
    "DATABASE_PATH": ("database_path", str),
    "LOG_LEVEL": ("log_level", str),
    "DRY_RUN": ("dry_run", bool),
    "LOCALE": ("locale", str),
    "GRACE_DAYS": ("grace_days", int),
    "COLLECTION_NAME": ("collection_name", str),
    "MINIMUM_RATING": ("minimum_rating", float),
    "RATING_SOURCE": ("rating_source", str),
    "SCAN_TIME": ("scan_time", str),
    "SCHEDULER_ENABLED": ("scheduler_enabled", bool),
    "PROTECTED_LIBRARIES": ("protected_libraries", list),
    "CURATED_LIBRARIES": ("curated_libraries", list),
    "EXCLUDED_USERS": ("excluded_users", list),
    "PLEX_BASE_URL": ("plex_base_url", str),
    "PLEX_TOKEN": ("plex_token", str),
    "PLEX_TIMEOUT_SECONDS": ("plex_timeout_seconds", float),
    "PLEX_RATE_LIMIT_PER_SECOND": ("plex_rate_limit_per_second", float),
    "PLEX_PAGE_SIZE": ("plex_page_size", int),
    "PLEX_PATH_MAP": ("plex_path_map", list),
    "SONARR_BASE_URL": ("sonarr_base_url", str),
    "SONARR_API_KEY": ("sonarr_api_key", str),
    "RADARR_BASE_URL": ("radarr_base_url", str),
    "RADARR_API_KEY": ("radarr_api_key", str),
    "RADARR_DELETES": ("radarr_deletes", bool),
    "SONARR_DELETES": ("sonarr_deletes", bool),
    "TAUTULLI_BASE_URL": ("tautulli_base_url", str),
    "TAUTULLI_API_KEY": ("tautulli_api_key", str),
    "TMDB_BASE_URL": ("tmdb_base_url", str),
    "TMDB_API_TOKEN": ("tmdb_api_token", str),
    "MEDIA_ROOT": ("media_root", str),
    "UNRAID_ROOT": ("unraid_root", str),
}

# #231: the variable that manages each setting, as the Settings page names it.
ENV_VARIABLES: dict[str, str] = {
    field_name: f"ALC_{suffix}" for suffix, (field_name, _) in _ENV_OVERRIDES.items()
}


def _parse_bool(raw: str) -> bool:
    return raw.strip().lower() in _TRUE_VALUES


def _grace_days(raw: str) -> int:
    """S5 (#236): the environment path is checked like the Settings form."""
    # Imported here because the lifecycle engine imports this module.
    from almali_library_curator.lifecycle.engine import MAX_GRACE_DAYS, MIN_GRACE_DAYS

    value = int(raw)
    if not MIN_GRACE_DAYS <= value <= MAX_GRACE_DAYS:
        raise ValueError(
            f"grace_days (ALC_GRACE_DAYS) must be between {MIN_GRACE_DAYS} "
            f"and {MAX_GRACE_DAYS}, got {value}"
        )
    return value


def _minimum_rating(raw: str) -> float:
    """S5 (#236): finite and inside the range the Settings form accepts."""
    value = float(raw)
    if not math.isfinite(value) or not MINIMUM_RATING_MIN <= value <= MINIMUM_RATING_MAX:
        raise ValueError(
            "minimum_rating (ALC_MINIMUM_RATING) must be a finite number "
            f"between {MINIMUM_RATING_MIN:g} and {MINIMUM_RATING_MAX:g}, "
            f"got {raw.strip()}"
        )
    return value


def _validated_locale(value: Any) -> str:
    """S1e (#47): only a language the catalogs carry is accepted."""
    if value not in SUPPORTED_LOCALES:
        raise ValueError(
            "locale (ALC_LOCALE) must be one of: " + ", ".join(SUPPORTED_LOCALES)
        )
    return value


class SettingsFileUnreadable(RuntimeError):
    """#232: the settings file exists but cannot be read.

    A write would replace the damaged bytes with the defaults, which makes the
    loss permanent, so every write refuses instead and the owner repairs or
    removes the file.
    """


def _file_signature(path: Path) -> tuple:
    try:
        info = path.stat()
    except OSError:
        return (None,)
    return (info.st_ino, info.st_size, info.st_mtime_ns)


_reported: set[tuple] = set()
_reported_lock = threading.Lock()


def _report_once(signature: tuple) -> bool:
    """True the first time a problem is seen for this path and on-disk state."""
    with _reported_lock:
        if signature in _reported:
            return False
        _reported.add(signature)
        return True


def _report_unreadable(path: Path, reason: str) -> None:
    # Reported once per file and distinct on-disk state, not on every request.
    if _report_once(("unreadable", str(path), reason, _file_signature(path))):
        logger.warning("settings_file_unreadable",
                       extra={"path": str(path), "reason": reason})


def _report_invalid_value(path: Path, key: str) -> None:
    # The values themselves are never logged: a key name is enough to repair.
    if _report_once(("invalid", str(path), key, _file_signature(path))):
        logger.warning("settings_value_invalid", extra={"path": str(path), "key": key})


def _read_settings_file_with_reason(path: Path) -> tuple[dict[str, Any], str | None]:
    """The stored object, or the reason it cannot be used (never a raise)."""
    if not path.exists():
        return {}, None
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError:
        # Bytes that are not UTF-8 are a damaged file too: the same defaults,
        # the same banner and the same refusal to overwrite it.
        return {}, "invalid_encoding"
    except OSError:
        return {}, "os_error"
    except json.JSONDecodeError:
        return {}, "invalid_json"
    if not isinstance(content, dict):
        return {}, "not_an_object"
    return content, None


def _readable_settings_file(path: Path) -> dict[str, Any]:
    """The stored settings, or a refusal: a damaged file is never overwritten."""
    values, reason = _read_settings_file_with_reason(path)
    if reason is not None:
        _report_unreadable(path, reason)
        raise SettingsFileUnreadable(
            f"the settings file {path} exists but cannot be read ({reason}); "
            "repair or remove it before saving"
        )
    return values


def _atomic_write(path: Path, content: bytes) -> None:
    """Replace ``path`` atomically, durably and owner-only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


def _fsync_directory(directory: Path) -> None:
    """Make the rename durable; a filesystem that refuses is not an error."""
    try:
        handle = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(handle)
    except OSError:
        pass
    finally:
        os.close(handle)


def _write_settings_file(path: Path, values: Mapping[str, Any]) -> None:
    """Atomically replace the settings file with owner-only permissions."""
    with secret_store.writer_lock(path.parent):
        _write_settings_changes(path, values, replace=True)


def update_settings_file(config_dir: str | Path, changes: Mapping[str, Any]) -> Path:
    """Change only the named non-secret keys of the settings file, atomically.

    Unlike :func:`save_settings`, values resolved from the environment are
    never written back: every other key keeps its stored value. A file that
    cannot be read is refused, so a damaged file is never replaced by the
    changes alone (#232).
    """
    refused = (SECRET_FIELDS | RUNTIME_FIELDS | {"config_dir", "database_path"}) & set(changes)
    if refused:
        raise ValueError("secret or runtime fields cannot be written to the settings file")
    path = Path(config_dir) / SETTINGS_FILE_NAME
    with secret_store.writer_lock(path.parent):
        return _write_settings_changes(path, changes)


def _write_settings_changes(
    path: Path, changes: Mapping[str, Any], *, replace: bool = False
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    # A symlinked settings file keeps its link: the new content replaces the
    # resolved target, not the link itself.
    target = path.resolve() if path.is_symlink() else path
    target.parent.mkdir(parents=True, exist_ok=True)
    # The damaged bytes of an unreadable file stay untouched (#232): a write
    # never starts from {} nor from the values the screens happen to hold.
    values = _readable_settings_file(target)
    previous = target.read_bytes() if target.exists() else None
    if not replace:
        values.update(changes)
    else:
        values = dict(changes)
    if previous is not None:
        # The last good copy, kept before the new one replaces it.
        _atomic_write(target.with_name(target.name + ".bak"), previous)
    _atomic_write(target, (json.dumps(values, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    _fsync_directory(target.parent)
    return path


def _parse_path_map(entries: Any) -> tuple[tuple[str, str], ...]:
    """Reject unusable mappings rather than silently losing filesystem visibility."""
    message = (
        "plex_path_map (ALC_PLEX_PATH_MAP) must use absolute source=target paths, "
        "with entries separated by commas; for example /data=/media,/tv=/media/tv"
    )
    if not isinstance(entries, (list, tuple)):
        raise ValueError(message)
    pairs = []
    for entry in entries:
        if isinstance(entry, str) and entry.count("=") == 1:
            source, target = entry.split("=")
        elif (isinstance(entry, (list, tuple)) and len(entry) == 2
              and all(isinstance(part, str) for part in entry)):
            source, target = entry
        else:
            raise ValueError(message)
        source, target = source.strip(), target.strip()
        if any(not part.startswith("/") or any(c in part for c in "=;,\r\n\0")
               for part in (source, target)):
            raise ValueError(message)
        pairs.append((source, target))
    return tuple(pairs)


def _env_overrides(env: Mapping[str, str]) -> dict[str, Any]:
    overrides: dict[str, Any] = {}
    for suffix, (name, kind) in _ENV_OVERRIDES.items():
        raw = env.get(f"{ENV_PREFIX}{suffix}")
        if raw is None:
            continue
        if kind is bool:
            overrides[name] = _parse_bool(raw)
        elif name == "locale":
            # An empty variable (the Unraid template's default) leaves the
            # language chosen in Settings; a bad one is refused before it is
            # ever persisted.
            if not raw.strip():
                continue
            overrides[name] = _validated_locale(raw)
        elif name == "rating_source":
            if raw not in RATING_SOURCES:
                raise ValueError(
                    "rating_source (ALC_RATING_SOURCE) must be one of: "
                    + ", ".join(RATING_SOURCES)
                )
            overrides[name] = raw
        elif name == "grace_days":
            # S5 (#236): an out-of-range value is refused here, exactly as an
            # unparsable one already is, instead of starting the app with a
            # grace period the Settings form would reject.
            overrides[name] = _grace_days(raw)
        elif name == "minimum_rating":
            overrides[name] = _minimum_rating(raw)
        elif kind is int:
            overrides[name] = int(raw)
        elif kind is float:
            overrides[name] = float(raw)
        elif name == "plex_path_map":
            overrides[name] = _parse_path_map(raw.split(",") if raw.strip() else [])
        elif kind is list:
            overrides[name] = [item.strip() for item in raw.split(",") if item.strip()]
        else:
            overrides[name] = raw
    return overrides


# #232: the stored values are typed like the environment path types them. A
# value of the wrong type falls back to its default with a warning instead of
# reaching a later bare TypeError. A value of the right type that a validator
# refuses (an unsupported language, a bad scan time, an unusable path map) is
# still refused, exactly as the environment path refuses it.
def _coerced_stored_value(default: Any, value: Any) -> tuple[bool, Any]:
    """The stored JSON value as the type of its default, or a refusal."""
    if isinstance(default, bool):
        return isinstance(value, bool), value
    if isinstance(default, int):
        # ``True`` is an ``int`` in Python; a switch is never a number.
        return isinstance(value, int) and not isinstance(value, bool), value
    if isinstance(default, float):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False, None
        return True, float(value)
    if isinstance(default, str):
        return isinstance(value, str), value
    if isinstance(default, (tuple, list)):
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            return True, tuple(value)
        return False, None
    return False, None


def _serializable(settings: Settings) -> dict[str, Any]:
    values = asdict(settings)
    values.pop("config_dir", None)
    values.pop("database_path", None)
    for name in SECRET_FIELDS | RUNTIME_FIELDS:
        values.pop(name, None)
    return values


def load_settings(
    config_dir: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Settings:
    """Load settings from disk and environment.

    The settings file is created with the defaults on first run. Environment
    variables win over the file and are never written back to it.

    #232: a settings file that cannot be read never stops the app. It is
    logged once as ``settings_file_unreadable``, the defaults apply and
    ``settings_file_unreadable`` is ``True`` so every screen says so; the
    damaged bytes stay and a save refuses to replace them. Bytes that are not
    UTF-8 count as damaged like invalid JSON.

    #232: a stored value of the wrong type falls back to its default and is
    named in ``settings_invalid_keys``, so the screens can say which defaults
    widened what deletion may touch. That alone never refuses a save, because
    the Settings form is how the owner repairs it.

    The Plex token resolves as ``ALC_PLEX_TOKEN`` > the encrypted store >
    empty. An unreadable store never raises: the token is empty and
    ``plex_token_status`` is ``unreadable`` (S12 rule 9). A blank
    ``ALC_PLEX_BASE_URL`` or ``ALC_PLEX_TOKEN`` counts as unset.

    S5 (#236): an env value that cannot be parsed, or that is outside its
    documented range (``ALC_GRACE_DAYS`` 3 to 60, ``ALC_MINIMUM_RATING`` 0 to
    10), raises ``ValueError`` here, before the defaults file is created or a
    stored one changes.
    """
    environment = os.environ if env is None else env
    directory = Path(
        config_dir
        or environment.get(f"{ENV_PREFIX}CONFIG_DIR")
        or DEFAULT_CONFIG_DIR
    )
    directory.mkdir(parents=True, exist_ok=True)

    settings_path = directory / SETTINGS_FILE_NAME
    saved, unreadable_reason = _read_settings_file_with_reason(settings_path)
    if unreadable_reason is not None:
        _report_unreadable(settings_path, unreadable_reason)

    base = Settings(config_dir=directory)
    stored: dict[str, Any] = {
        name: getattr(base, name)
        for name in (field_.name for field_ in fields(Settings))
        if name not in {"config_dir", "database_path"} | SECRET_FIELDS | RUNTIME_FIELDS
    }
    # #232: the stored keys that fell back to their default, so every screen
    # can name them; never written back to the file.
    invalid_keys: list[str] = []
    for name, value in saved.items():
        if name == "thresholds" or name not in stored:
            continue
        if name == "plex_path_map":
            # Its validator owns every refusal: an unusable mapping is never
            # silently dropped, because that would lose filesystem visibility.
            stored[name] = _parse_path_map(value)
            continue
        ok, coerced = _coerced_stored_value(stored[name], value)
        if not ok:
            _report_invalid_value(settings_path, name)
            invalid_keys.append(name)
            continue
        try:
            # The per-field validators of ``__post_init__`` decide the rest. A
            # value they refuse (an unsupported language, a bad scan time) is
            # still refused, exactly as the environment path refuses it.
            replace(base, **{name: coerced})
        except TypeError:
            _report_invalid_value(settings_path, name)
            invalid_keys.append(name)
            continue
        stored[name] = coerced

    threshold_values = asdict(Thresholds())
    raw_thresholds = saved.get("thresholds")
    if isinstance(raw_thresholds, Mapping):
        for name, default in threshold_values.items():
            if name not in raw_thresholds:
                continue
            value = raw_thresholds[name]
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                threshold_values[name] = value
            else:
                _report_invalid_value(settings_path, f"thresholds.{name}")
                invalid_keys.append(f"thresholds.{name}")
    elif raw_thresholds is not None:
        _report_invalid_value(settings_path, "thresholds")
        invalid_keys.append("thresholds")
    stored["thresholds"] = threshold_values

    # Validate overrides before creating the defaults file, so a refused
    # environment configuration does not change persisted settings.
    overrides = _env_overrides(environment)
    if not settings_path.exists():
        _write_settings_file(settings_path, stored)
    # A blank Plex or service credential variable counts as unset (S12, S20).
    blank_unset = set(PLEX_ENVIRONMENT_FIELDS).union(*SERVICE_ENVIRONMENT_FIELDS.values())
    for name in blank_unset:
        if name in overrides and not str(overrides[name]).strip():
            del overrides[name]
    # S14 rule 1: an explicit empty ALC_CURATED_LIBRARIES means the same
    # as unset, so a stored selection keeps applying.
    if not overrides.get("curated_libraries"):
        overrides.pop("curated_libraries", None)
    resolved = dict(stored)
    resolved.update(overrides)
    resolved.pop("thresholds", None)

    resolved["plex_env_managed"] = any(name in overrides for name in PLEX_ENVIRONMENT_FIELDS)
    resolved["env_managed_fields"] = tuple(sorted(overrides))
    # #232: the defaults are in use and every screen says so; the damaged file
    # is left alone and a save refuses instead of replacing it.
    resolved["settings_file_unreadable"] = unreadable_reason is not None
    # #232: a value of the wrong type fell back to its default, which can widen
    # what deletion may touch; the screens name the keys until a save repairs
    # them. A save is never refused for this (it is the repair path).
    resolved["settings_invalid_keys"] = tuple(invalid_keys)
    resolved["env_managed_services"] = tuple(
        service for service, names in SERVICE_ENVIRONMENT_FIELDS.items()
        if any(name in overrides for name in names)
    )
    from_store = [name for name in SECRET_FIELDS if name not in overrides]
    states = secret_store.read_secrets(directory, from_store) if from_store else {}
    stored_secrets, unreadable_secrets = [], []
    for name in sorted(SERVICE_KEY_FIELDS.values()):
        if name not in states:
            continue
        resolved[name] = states[name].token
        if states[name].status == secret_store.STORED:
            stored_secrets.append(name)
        elif states[name].status == secret_store.UNREADABLE:
            unreadable_secrets.append(name)
    resolved["stored_secrets"] = tuple(stored_secrets)
    resolved["unreadable_secrets"] = tuple(unreadable_secrets)
    if "plex_token" in overrides:
        resolved["plex_token_status"] = PLEX_TOKEN_ENVIRONMENT
    else:
        state = states[secret_store.PLEX_TOKEN]
        resolved["plex_token"] = state.token
        resolved["plex_token_status"] = {
            secret_store.STORED: PLEX_TOKEN_STORED,
            secret_store.UNREADABLE: PLEX_TOKEN_UNREADABLE,
        }.get(state.status, PLEX_TOKEN_NONE)

    if isinstance(resolved.get("protected_libraries"), list):
        resolved["protected_libraries"] = tuple(resolved["protected_libraries"])
    if isinstance(resolved.get("curated_libraries"), list):
        resolved["curated_libraries"] = tuple(resolved["curated_libraries"])
    if isinstance(resolved.get("excluded_users"), list):
        resolved["excluded_users"] = tuple(resolved["excluded_users"])
    return Settings(config_dir=directory, **resolved)


def save_settings(settings: Settings) -> Path:
    """Write the settings back to the settings file and return its path."""
    path = settings.config_dir / SETTINGS_FILE_NAME
    _write_settings_file(path, _serializable(settings))
    return path
