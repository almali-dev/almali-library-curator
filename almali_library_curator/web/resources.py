"""Lazy request-local resources; no connection or settings cross a request.

#217: the settings themselves are cached per process, keyed by the files
they are read from and by the ALC_* environment, so an unchanged install does
not re-read three files and decrypt its secrets on every request, while a
change on disk (a save, a forgotten key) is seen by the very next request.
"""
from dataclasses import replace
import os
from pathlib import Path
import threading

from flask import current_app, g

from almali_library_curator.config import ENV_PREFIX, SETTINGS_FILE_NAME
from almali_library_curator.db import connect
from almali_library_curator.scan.settings import load_runtime_settings
from almali_library_curator.secret_store import KEY_FILE_NAME, STORE_FILE_NAME

_SETTINGS_SOURCES = (SETTINGS_FILE_NAME, STORE_FILE_NAME, KEY_FILE_NAME)
_settings_cache: dict[str, tuple[tuple, object]] = {}
_settings_lock = threading.Lock()


def reset_settings_cache():
    """Forget the cached settings (a test starts from a fresh process)."""
    with _settings_lock:
        _settings_cache.clear()


def _fingerprint(config_dir) -> tuple:
    """What the settings are read from: each file's identity, and the env.

    An atomic save replaces the file, so its inode changes even when the
    modification time and the size happen to match.
    """
    files = []
    for name in _SETTINGS_SOURCES:
        try:
            info = os.stat(Path(config_dir) / name)
        except OSError:
            files.append(None)
            continue
        files.append((info.st_ino, info.st_mtime_ns, info.st_size))
    environment = tuple(sorted(
        (key, value) for key, value in os.environ.items() if key.startswith(ENV_PREFIX)))
    return tuple(files), environment


def _runtime_settings(config_dir):
    key = str(config_dir)
    fingerprint = _fingerprint(config_dir)
    with _settings_lock:
        cached = _settings_cache.get(key)
    if cached is not None and cached[0] == fingerprint:
        return cached[1]
    settings = load_runtime_settings(config_dir)
    with _settings_lock:
        _settings_cache[key] = (fingerprint, settings)
    return settings


def get_settings():
    if 'settings' not in g:
        initial = current_app.config['SETTINGS']
        g.settings = replace(_runtime_settings(initial.config_dir),
                             database_path=initial.database_path)
    return g.settings


def get_db():
    if 'db' not in g:
        g.db = connect(get_settings().database_path)
    return g.db


def close_db(error=None):
    conn = g.pop('db', None)
    if conn is not None:
        conn.close()
