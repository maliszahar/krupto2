"""Durable atomic text writes for small safety/financial JSON state (AUD-P01).

The naive ``write_text`` + ``os.replace`` pattern is atomic against readers
of the *name*, but without ``fsync`` the new contents may still be sitting in
the page cache when power is lost. Then the rename can be durable while the
data is not: after a restart the file is empty or truncated, and the caller
either fails closed (good) or silently resets emergency switches (bad).

`atomic_write_text` flushes the temporary file to disk before the rename and,
on POSIX, fsyncs the parent directory so the rename itself is durable.
On Windows directories cannot be opened for fsync, so only the file is synced.
"""
from __future__ import annotations

import os
from pathlib import Path


def _fsync_directory(directory: Path) -> None:
    if os.name == "nt":
        return
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write_text(path: str | Path, text: str) -> None:
    """Replace ``path`` atomically with ``text`` and sync it to disk first."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(target.name + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp_path, target)
    _fsync_directory(target.parent)
