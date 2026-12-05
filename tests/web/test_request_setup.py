"""#217: per-request setup is not recomputed when nothing changed.

The settings (two reads of settings.json, the secret store, the key file and
up to five decryptions) are cached in memory, keyed by the files and the
ALC_* environment, so a change on disk is still picked up on the next
request. A database file already prepared skips the chmods and the WAL
switch, and ``asset_url`` reads each asset once per request.
"""

from __future__ import annotations

from dataclasses import replace
import os
import stat

from almali_library_curator import app as app_module
from almali_library_curator import db as db_module
from almali_library_curator.config import save_settings
from almali_library_curator.web import resources


def count_calls(monkeypatch, module, name):
    calls = []
    original = getattr(module, name)

    def counting(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(module, name, counting)
    return calls


def loaded(app):
    with app.test_request_context('/'):
        return resources.get_settings()


def test_unchanged_settings_are_read_once(client, app, monkeypatch):
    resources.reset_settings_cache()
    calls = count_calls(monkeypatch, resources, 'load_runtime_settings')

    assert client.get('/?lang=en').status_code == 200
    assert client.get('/history?lang=en').status_code == 200
    assert client.get('/?lang=en').status_code == 200

    assert len(calls) == 1


def test_a_settings_file_change_is_picked_up_on_the_next_request(app, monkeypatch):
    resources.reset_settings_cache()
    calls = count_calls(monkeypatch, resources, 'load_runtime_settings')
    first = loaded(app)

    save_settings(replace(first, grace_days=first.grace_days + 7))

    assert loaded(app).grace_days == first.grace_days + 7
    assert len(calls) == 2
    # Still cached after the change.
    loaded(app)
    assert len(calls) == 2


def test_an_environment_change_is_picked_up(app, monkeypatch):
    resources.reset_settings_cache()
    before = loaded(app)
    monkeypatch.setenv('ALC_PLEX_BASE_URL', 'http://plex.example:32400')

    after = loaded(app)

    assert after.plex_base_url == 'http://plex.example:32400' != before.plex_base_url


def test_a_prepared_database_skips_the_chmods_and_keeps_wal(tmp_path, monkeypatch):
    path = tmp_path / 'curator.db'
    db_module.connect(path).close()
    chmods = count_calls(monkeypatch, db_module, '_private_database_files')

    conn = db_module.connect(path)

    assert chmods == []
    assert conn.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
    assert conn.execute('PRAGMA synchronous').fetchone()[0] == 1  # NORMAL
    assert conn.execute('PRAGMA foreign_keys').fetchone()[0] == 1
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    conn.close()


def test_a_replaced_database_file_is_prepared_again(tmp_path, monkeypatch):
    path = tmp_path / 'curator.db'
    db_module.connect(path).close()
    for suffix in ('', '-wal', '-shm'):
        if os.path.exists(f'{path}{suffix}'):
            os.remove(f'{path}{suffix}')
    chmods = count_calls(monkeypatch, db_module, '_private_database_files')

    conn = db_module.connect(path)

    assert len(chmods) == 1
    assert conn.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
    conn.close()


def test_asset_url_reads_each_asset_once_per_request(client, monkeypatch):
    calls = count_calls(monkeypatch, app_module, 'asset_version')

    html = client.get('/?lang=en').get_data(as_text=True)

    names = [args[0] for args in calls]
    assert names, html[:500]
    assert len(names) == len(set(names)), sorted(names)


def test_a_widened_database_mode_is_restricted_again(tmp_path):
    path = tmp_path / 'curator.db'
    db_module.connect(path).close()
    path.chmod(0o666)

    db_module.connect(path).close()

    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_a_prepared_database_switched_off_wal_is_prepared_again(tmp_path, monkeypatch):
    """Review finding: WAL is re-checked, not assumed, on a prepared file."""
    path = tmp_path / 'curator.db'
    db_module.connect(path).close()
    other = db_module.sqlite3.connect(path)
    other.execute('PRAGMA journal_mode = DELETE')
    other.close()
    chmods = count_calls(monkeypatch, db_module, '_private_database_files')

    conn = db_module.connect(path)

    assert conn.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
    assert conn.execute('PRAGMA synchronous').fetchone()[0] == 1
    assert len(chmods) == 1
    conn.close()
