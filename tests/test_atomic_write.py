"""AUD-014: the one atomic write every in-place file of the app goes through.

A wrong write here loses the settings file, the secret store, the signing key,
the Plex identifier or the sign-in state, so the helper is tested on its own
before any call site uses it: the content lands, the file is owner-only from
the moment it exists, a failure leaves the target untouched and no temporary
file behind, and the rename is made durable by an fsync of the file and of its
directory.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from almali_library_curator import atomic_write


def _hidden_names(directory: Path) -> list[str]:
    """The temporary files a write may leave behind, which must never stay."""
    return sorted(item.name for item in directory.iterdir() if item.name.startswith("."))


def test_bytes_are_written_whole_and_no_temporary_file_is_left(tmp_path):
    target = tmp_path / "secret.bin"

    atomic_write.write_bytes(target, b"first")

    assert target.read_bytes() == b"first"
    assert _hidden_names(tmp_path) == []


def test_text_is_written_with_the_encoding_the_caller_asks_for(tmp_path):
    target = tmp_path / "identifier"

    atomic_write.write_text(target, "abc123\n", encoding="ascii")

    assert target.read_bytes() == b"abc123\n"


def test_a_new_file_is_owner_only_from_the_moment_it_exists(tmp_path):
    target = tmp_path / "settings.json"

    atomic_write.write_bytes(target, b"{}")

    assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_the_mode_is_set_on_the_descriptor_before_any_byte_is_written(tmp_path, monkeypatch):
    """A private file has no window in which another user can read it."""
    target = tmp_path / "secrets.json"
    modes_at_write: list[int] = []
    real_write = os.write

    def spy(fd, data):
        modes_at_write.append(stat.S_IMODE(os.fstat(fd).st_mode))
        return real_write(fd, data)

    monkeypatch.setattr(os, "write", spy)

    atomic_write.write_bytes(target, b"ciphertext")
    atomic_write.write_bytes(target.with_name("relaxed"), b"cache", mode=0o644)

    assert modes_at_write
    assert modes_at_write[0] == 0o600
    assert modes_at_write[-1] == 0o644


def test_replacing_a_looser_file_leaves_it_owner_only_again(tmp_path):
    target = tmp_path / "plex_client_identifier"
    target.write_bytes(b"previous")
    target.chmod(0o644)

    atomic_write.write_text(target, "fresh\n", encoding="ascii")

    assert target.read_text(encoding="ascii") == "fresh\n"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_a_missing_parent_directory_is_created(tmp_path):
    target = tmp_path / "config" / "settings.json"

    atomic_write.write_bytes(target, b"{}")

    assert target.read_bytes() == b"{}"


def test_a_failed_write_leaves_the_target_untouched_and_no_temporary_file(tmp_path, monkeypatch):
    target = tmp_path / "settings.json"
    target.write_bytes(b"previous")

    def refuse(fd, data):
        raise OSError("No space left on device")

    monkeypatch.setattr(os, "write", refuse)

    with pytest.raises(OSError):
        atomic_write.write_bytes(target, b"replacement")

    assert target.read_bytes() == b"previous"
    assert _hidden_names(tmp_path) == []


def test_a_failed_replace_leaves_the_target_untouched_and_no_temporary_file(tmp_path, monkeypatch):
    target = tmp_path / "settings.json"
    target.write_bytes(b"previous")

    def refuse(source, destination):
        raise OSError("the rename was refused")

    monkeypatch.setattr(atomic_write.os, "replace", refuse)

    with pytest.raises(OSError):
        atomic_write.write_bytes(target, b"replacement")

    assert target.read_bytes() == b"previous"
    assert _hidden_names(tmp_path) == []


def test_an_encoding_failure_leaves_the_target_untouched(tmp_path):
    target = tmp_path / "plex_client_identifier"
    target.write_bytes(b"previous")

    with pytest.raises(UnicodeEncodeError):
        atomic_write.write_text(target, "not ascii: \u00e9", encoding="ascii")

    assert target.read_bytes() == b"previous"
    assert _hidden_names(tmp_path) == []


def test_the_file_and_then_its_directory_are_synced(tmp_path, monkeypatch):
    target = tmp_path / "secret_key"
    synced_directories: list[bool] = []
    real_fsync = os.fsync

    def record(fd):
        synced_directories.append(stat.S_ISDIR(os.fstat(fd).st_mode))
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", record)

    atomic_write.write_bytes(target, b"key")

    # The bytes are durable before the rename, and the rename is durable too.
    assert synced_directories == [False, True]


def test_a_directory_that_cannot_be_synced_never_fails_the_write(tmp_path, monkeypatch):
    """A filesystem that refuses the directory fsync is not a lost file."""
    target = tmp_path / "settings.json"
    real_fsync = os.fsync

    def refuse_the_directory(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("fsync is not supported here")
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", refuse_the_directory)

    atomic_write.write_bytes(target, b"{}")

    assert target.read_bytes() == b"{}"


# -- the call sites whose own test module is not part of this task ------------
#
# app.py, auth.py, web/actions.py and web/posters.py each kept a private copy
# of the dance; these four tests pin their switch to the one helper.


def _record_helper_calls(monkeypatch, function: str) -> list[tuple[Path, object]]:
    """Run the real helper and remember every file a call site asked for."""
    calls: list[tuple[Path, object]] = []
    real = getattr(atomic_write, function)

    def record(path, data, **kwargs):
        calls.append((Path(path), data))
        real(path, data, **kwargs)

    monkeypatch.setattr(atomic_write, function, record)
    return calls


def test_the_signing_key_is_written_through_the_helper(tmp_path, monkeypatch):
    from almali_library_curator import app as app_module

    calls = _record_helper_calls(monkeypatch, "write_bytes")

    key = app_module._signing_key(tmp_path)

    assert [path.name for path, _ in calls] == [app_module.SECRET_KEY_FILE]
    assert calls[0][1] == key
    assert stat.S_IMODE((tmp_path / app_module.SECRET_KEY_FILE).stat().st_mode) == 0o600


def test_the_session_epoch_is_written_through_the_helper(tmp_path, monkeypatch):
    from almali_library_curator import auth

    epoch = auth.SessionEpoch(tmp_path / auth.SESSION_EPOCH_FILE)
    calls = _record_helper_calls(monkeypatch, "write_text")

    assert epoch.ensure()
    assert epoch.advance()

    assert [path.name for path, _ in calls] == [auth.SESSION_EPOCH_FILE] * 2
    assert all(len(text.strip()) == 32 for _, text in calls)
    assert stat.S_IMODE(epoch.path.stat().st_mode) == 0o600


def test_the_signin_state_is_written_through_the_helper(tmp_path, monkeypatch):
    import json

    from almali_library_curator.web import actions

    calls = _record_helper_calls(monkeypatch, "write_text")

    actions._write_signin_state(tmp_path, {"state": "pending"})

    assert [path.name for path, _ in calls] == [actions.SIGNIN_FILE_NAME]
    assert json.loads(calls[0][1]) == {"state": "pending"}
    assert stat.S_IMODE(calls[0][0].stat().st_mode) == 0o600


def test_the_poster_cache_is_written_through_the_helper(tmp_path, monkeypatch):
    from almali_library_curator.web import posters

    directory = tmp_path / posters.POSTER_DIRECTORY
    calls = _record_helper_calls(monkeypatch, "write_bytes")

    posters._write_cache(directory, "digest", b"image-bytes", "image/png")

    assert [path.name for path, _ in calls] == ["digest.png"]
    assert (directory / "digest.png").read_bytes() == b"image-bytes"
    assert stat.S_IMODE((directory / "digest.png").stat().st_mode) == 0o600
