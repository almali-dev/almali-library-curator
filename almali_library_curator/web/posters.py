"""The poster of one item, served by the app (#139).

S2: the browser learns neither the Plex address nor the token; the image is
one response of this app, behind the owner login. S3: only a thumb the sync
stored, and only when it has the shape Plex sends, ever becomes a request, and
that request goes through :class:`PlexClient` (throttle, retries, redirect
refusal and the token header). S4: each image is kept on disk under the config
directory, named by the digest of the thumb and the requested size, and served
for a day from the browser's own private cache. S5: every failure is a
placeholder that nothing caches; and because Plex is one server behind four
request threads, an outage is remembered for a minute instead of waited on
(the fail-fast rule of L5).
"""

from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
import tempfile
import threading
import time

from flask import Response, abort, current_app

from almali_library_curator.plex import PlexClient
from almali_library_curator.plex.client import PlexAuthError, PlexError, PlexUnavailableError
from almali_library_curator.plex.posters import is_poster_thumb
from almali_library_curator.scan.rows import KINDS as ROW_KINDS
from almali_library_curator.web.resources import get_db, get_settings

logger = logging.getLogger(__name__)

# #148 S4: the two kinds of published row, named in the lookup so it is an
# index search of ``idx_scan_rows_item`` (kind, media_item_id) instead of a
# scan of every row of the cache.
_ROW_KINDS = ", ".join(f"'{kind}'" for kind in ROW_KINDS)

# S5: the small poster the photo transcoder builds from the stored thumb.
POSTER_WIDTH = 240
POSTER_HEIGHT = 360
TRANSCODER_PATH = "/photo/:/transcode"

# S4: only these three types are an image this route will serve, and the
# suffix each one keeps in the cache.
ACCEPTED_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
IMAGE_CACHE_CONTROL = "private, max-age=86400"

# S4: one directory under the config directory, one file per thumb and size.
POSTER_DIRECTORY = "posters"
# S5: the neutral image a failure gets instead of a broken one.
PLACEHOLDER_ASSET = "poster-placeholder.svg"

# S5 fail fast (L5): gunicorn runs one worker with four threads, so a poster
# may never wait long for Plex.
POSTER_TIMEOUT_SECONDS = 5.0
COOLDOWN_SECONDS = 60.0

# S5: the moment the cooldown ends, read through :data:`_monotonic` so a test
# moves the clock instead of sleeping. The lock keeps the one fact the request
# threads share safe.
_monotonic = time.monotonic
_cooldown_until = 0.0
_cooldown_lock = threading.Lock()

# S12 (#212): a thumb Plex answered with no image (a 404, a refused redirect,
# an oversized or non-image body) is remembered on disk for an hour, next to
# the images, so its card stops asking Plex on every view. The placeholder it
# gets may stay in the browser for five minutes. The wall clock is read
# through :data:`_wallclock` so a test moves it instead of sleeping.
NO_IMAGE_TTL_SECONDS = 3600.0
NO_IMAGE_CACHE_CONTROL = "private, max-age=300"
NO_IMAGE_SUFFIX = ".none"
_wallclock = time.time

# S13 (#213): one Plex client per process for every poster, so its session
# (and connection pool) and its throttle are shared by the request threads,
# and one fetch in flight per poster: a concurrent miss waits for it.
_client = None
_client_settings: tuple | None = None
_client_lock = threading.Lock()
_inflight: dict[str, threading.Event] = {}
_inflight_lock = threading.Lock()

# S9 (#209): a half-written temporary file older than this is debris.
STALE_TEMPORARY_SECONDS = 86400.0


def reset_cooldown() -> None:
    """Forget any cooldown in force (a test starts from a calm process)."""
    global _cooldown_until
    with _cooldown_lock:
        _cooldown_until = 0.0


def _cooling_down() -> bool:
    with _cooldown_lock:
        return _monotonic() < _cooldown_until


def _open_cooldown() -> None:
    """S5: Plex is down, so stop asking it for a minute."""
    global _cooldown_until
    with _cooldown_lock:
        _cooldown_until = _monotonic() + COOLDOWN_SECONDS


def poster_response(media_item_id: int) -> Response:
    """The poster of one item, or the placeholder, or a 404 (S3, S4, S5)."""
    thumb = stored_thumb(get_db(), media_item_id)
    if not is_poster_thumb(thumb) or not isinstance(thumb, str):
        # S3 and S5: an unknown item, no thumb, or a stored value that is not
        # the shape Plex sends is a 404, and Plex is never asked anything.
        abort(404)
    settings = get_settings()
    key = cache_key(thumb)
    directory = _directory(settings.config_dir)
    cached = _read_cache(directory, key)
    if cached is not None:
        # S5: the disk cache outlives the cooldown, so a poster already read
        # is still served while Plex is down.
        return _image_response(*cached)
    if _remembered_missing(directory, key):
        # S12: Plex had no image for this thumb a moment ago.
        return _placeholder(NO_IMAGE_CACHE_CONTROL)
    if _cooling_down():
        # S5 fail fast (L5): Plex failed a minute ago; do not wait on it again.
        logger.debug("poster_cooldown", extra={"media_item_id": media_item_id})
        return _placeholder()
    with _inflight_lock:
        pending = _inflight.get(key)
        if pending is None:
            pending = _inflight[key] = threading.Event()
            owner = True
        else:
            owner = False
    if not owner:
        # S13: another thread is fetching this poster; wait for it (bounded by
        # the two attempts it may make), then answer from what it left.
        pending.wait(2 * POSTER_TIMEOUT_SECONDS + 1)
        cached = _read_cache(directory, key)
        if cached is not None:
            return _image_response(*cached)
        if _remembered_missing(directory, key):
            return _placeholder(NO_IMAGE_CACHE_CONTROL)
        return _placeholder()
    try:
        image = _fetch(media_item_id, thumb, settings)
        if image is None:
            if _remembered_missing(directory, key):
                return _placeholder(NO_IMAGE_CACHE_CONTROL)
            return _placeholder()
        _write_cache(directory, key, *image)
        return _image_response(*image)
    finally:
        with _inflight_lock:
            _inflight.pop(key, None)
        pending.set()


def stored_thumb(conn, media_item_id: int) -> str | None:
    """S3: the thumb the sync stored for the item, or for a dry run's row.

    The thumb also travels in the published snapshot, for a row published
    before the store held its item (dry runs before #186); the item's own
    column wins when both carry one.
    #148 S4: the snapshot lookup names the two kinds explicitly, so it is an
    index search of ``idx_scan_rows_item`` instead of a scan of every row.
    """
    row = conn.execute(
        "SELECT thumb FROM media_items WHERE id = ?", (media_item_id,)
    ).fetchone()
    if row is not None and row["thumb"]:
        return row["thumb"]
    row = conn.execute(
        "SELECT thumb FROM scan_rows WHERE kind IN (" + _ROW_KINDS + ")"
        " AND media_item_id = ? AND thumb IS NOT NULL"
        " ORDER BY id DESC LIMIT 1",
        (media_item_id,),
    ).fetchone()
    return row["thumb"] if row is not None else None


def cache_key(thumb: str) -> str:
    """S4: the name of one image's file, from the thumb and the size asked for.

    Plex's thumb path carries a timestamp, so new artwork is a new key.
    """
    material = f"{thumb}|{POSTER_WIDTH}x{POSTER_HEIGHT}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _directory(config_dir) -> Path:
    return Path(config_dir) / POSTER_DIRECTORY


def _read_cache(directory: Path, key: str) -> tuple[bytes, str] | None:
    """The cached image and its type, or ``None`` when the disk has none."""
    for content_type, suffix in ACCEPTED_TYPES.items():
        path = directory / f"{key}{suffix}"
        try:
            return path.read_bytes(), content_type
        except FileNotFoundError:
            continue
        except OSError:
            # An unreadable cache file is a miss, never a failed poster.
            logger.warning("poster_cache_unreadable")
            return None
    return None


def _write_cache(directory: Path, key: str, body: bytes, content_type: str) -> None:
    """S4: one image written whole, then renamed into its place."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=directory, prefix=".poster.")
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(body)
            os.replace(temporary, directory / f"{key}{ACCEPTED_TYPES[content_type]}")
        except BaseException:
            os.unlink(temporary)
            raise
    except OSError:
        # A cache that cannot be written is not a failed poster: the image is
        # still served, and the next request tries the disk again.
        logger.warning("poster_cache_unwritable")


def _attempts(thumb: str) -> tuple[tuple[str, dict[str, str] | None], ...]:
    """S5: the small poster Plex builds, then the thumb itself."""
    return (
        (TRANSCODER_PATH,
         {"width": str(POSTER_WIDTH), "height": str(POSTER_HEIGHT), "minSize": "1",
          "upscale": "0", "url": thumb}),
        (thumb, None),
    )


def _fetch(media_item_id: int, thumb: str, settings) -> tuple[bytes, str] | None:
    """The image Plex answers with, or ``None`` for the placeholder (S5)."""
    if not (settings.plex_base_url and settings.plex_token):
        _warn(media_item_id, "plex_not_configured")
        return None
    client = _shared_client(settings)
    # S5 fail fast (L5): one attempt per path, and at most five seconds each.
    timeout = min(POSTER_TIMEOUT_SECONDS, settings.plex_timeout_seconds)
    reason = "no_image"
    for path, params in _attempts(thumb):
        try:
            body, content_type = client.image(path, params, timeout=timeout)
        except (PlexUnavailableError, PlexAuthError) as error:
            # S5: Plex is down or refuses the token. The raw thumb would only
            # wait on the same server again, so the whole process stops asking
            # for a minute instead.
            _warn(media_item_id, type(error).__name__)
            _open_cooldown()
            return None
        except PlexError as error:
            # A 404 or a refused redirect is about this thumb alone: the raw
            # path is still worth a try, and nothing cools down.
            reason = type(error).__name__
            continue
        if body and content_type in ACCEPTED_TYPES:
            return body, content_type
        reason = "not_an_image"
    _warn(media_item_id, reason)
    # S12: Plex is up but has no image for this thumb; remember it a while.
    _remember_missing(_directory(settings.config_dir), cache_key(thumb))
    return None


def reset_client() -> None:
    """Forget the shared poster client (a test starts from a fresh process)."""
    global _client, _client_settings
    with _client_lock:
        _client, _client_settings = None, None


def _shared_client(settings):
    """S13: the process's poster client, rebuilt only when Plex settings change."""
    global _client, _client_settings
    wanted = (settings.plex_base_url, settings.plex_token, settings.plex_timeout_seconds,
              settings.plex_rate_limit_per_second, str(settings.config_dir))
    with _client_lock:
        if _client is None or _client_settings != wanted:
            _client, _client_settings = PlexClient.from_settings(settings), wanted
        return _client


def _remember_missing(directory: Path, key: str) -> None:
    """S12: a marker that says until when this thumb has no image."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{key}{NO_IMAGE_SUFFIX}").write_text(
            repr(_wallclock() + NO_IMAGE_TTL_SECONDS), encoding="ascii")
    except OSError:
        logger.warning("poster_cache_unwritable")


def _remembered_missing(directory: Path, key: str) -> bool:
    """S12: True while the marker of this thumb is still valid."""
    try:
        until = float((directory / f"{key}{NO_IMAGE_SUFFIX}").read_text(encoding="ascii"))
    except (OSError, ValueError):
        return False
    return _wallclock() < until


def prune_cache(conn, config_dir) -> int:
    """S9 (#209): remove what no stored thumb names any more; return the count.

    A poster file or a missing-image marker is kept only while a thumb the
    store holds still maps to its key: new artwork in Plex is a new thumb, so
    the old file is dropped after the next scan. Expired markers and stale
    half-written temporary files go too.
    """
    directory = _directory(config_dir)
    if not directory.is_dir():
        return 0
    keys = {cache_key(thumb) for (thumb,) in conn.execute(
        "SELECT thumb FROM media_items WHERE thumb IS NOT NULL"
        " UNION SELECT thumb FROM scan_rows WHERE thumb IS NOT NULL")
        if is_poster_thumb(thumb)}
    removed = 0
    now = _wallclock()
    for path in directory.iterdir():
        if path.name.startswith(".poster."):
            stale = now - path.stat().st_mtime > STALE_TEMPORARY_SECONDS
        elif path.suffix == NO_IMAGE_SUFFIX:
            stale = path.stem not in keys or not _remembered_missing(directory, path.stem)
        else:
            stale = path.stem not in keys
        if stale:
            path.unlink(missing_ok=True)
            removed += 1
    return removed


def _warn(media_item_id: int, reason: str) -> None:
    # S2: never the token and never a URL that carries it; the thumb stays
    # out of the record too, and there is one warning per failed poster.
    logger.warning("poster_unavailable", extra={"media_item_id": media_item_id, "reason": reason})


def _image_response(body: bytes, content_type: str) -> Response:
    """S4: the real image, its real type, and a day of private caching."""
    response = Response(body, content_type=content_type)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = IMAGE_CACHE_CONTROL
    return response


def _placeholder(cache_control: str = "no-store") -> Response:
    """S5: the neutral image, and nothing a cache may keep.

    S12: a thumb Plex has no image for may be kept a few minutes instead.
    """
    response = current_app.send_static_file(PLACEHOLDER_ASSET)
    response.headers["Cache-Control"] = cache_control
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
