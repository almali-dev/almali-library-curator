"""One atomic, owner-only write for every file the app replaces in place.

#236 AUD-014: seven modules hand-wrote the same dance -- a private temporary
file in the target's directory, the bytes, ``os.replace`` -- and each of them
got a slightly different part of it right. A wrong write here loses the
settings file, the encrypted secret store, the signing key, the Plex client
identifier or the sign-in state, so the dance lives in one place:

1. the temporary file is created in the *same* directory, so the rename stays
   atomic; ``mkstemp`` creates it 0600 and the requested mode is applied to the
   open descriptor, so a private file is never readable by another user, not
   even for an instant;
2. the bytes are written unbuffered, so ``fsync`` is a flush and not a hope;
3. ``os.replace`` puts the fully written file over the target: a reader sees
   either the old file or the new one, never a half-written one;
4. the directory itself is ``fsync``-ed, so the rename survives a power cut;
   a filesystem that refuses that is not an error (the file is still whole).

Any failure removes the temporary file and leaves the target untouched.
"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile

PRIVATE_MODE = 0o600


def write_bytes(path: str | Path, data: bytes, *, mode: int = PRIVATE_MODE) -> None:
    """Replace ``path`` with ``data`` atomically, durably, with ``mode``."""
    _write(Path(path), data, mode)


def write_text(
    path: str | Path, text: str, *, encoding: str = "utf-8", mode: int = PRIVATE_MODE
) -> None:
    """Replace ``path`` with ``text`` encoded as ``encoding``, atomically.

    A value the encoding cannot carry is refused before anything is written.
    """
    _write(Path(path), text.encode(encoding), mode)


def _write(target: Path, payload: bytes, mode: int) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.tmp.")
    try:
        try:
            os.fchmod(fd, mode)
            _write_all(fd, payload)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(temporary, target)
        _fsync_directory(target.parent)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            # The write error is the one that matters: a stray temporary file
            # is not worth replacing it with a different failure.
            pass
        raise


def _write_all(fd: int, payload: bytes) -> None:
    """``os.write`` may write less than asked; a regular file asks for it all."""
    remaining = memoryview(payload)
    while remaining:
        remaining = remaining[os.write(fd, remaining):]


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
