"""Shared file and database identity checks for the worktree protocol."""

import os
import socket
import sqlite3
import stat
from pathlib import Path

from exchange import digest, plain, require

VERSION = 1


def db_path(root):
    return root / ".ai-loop/project/v1/state.sqlite3"


def open_store(root, enable, write):
    file = db_path(root)
    for path in (root / ".ai-loop", file.parent.parent, file.parent):
        plain(path)
        require(
            not os.path.lexists(root / ".ai-loop/loop.config.json"),
            "legacy phase workspace",
        )
        if enable:
            path.mkdir(mode=0o777 if os.name == "nt" else 0o700, exist_ok=True)
        if not path.is_dir():
            return None
    for suffix in ("", "-journal", "-wal", "-shm"):
        path = Path(str(file) + suffix)
        plain(path)
        try:
            info = path.stat()
        except FileNotFoundError:
            continue
        require(
            stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
            "redirected project store",
        )
    if enable:
        ignore = file.parent / ".gitignore"
        try:
            with ignore.open("x", encoding="ascii") as stream:
                stream.write("*\n")
        except FileExistsError:
            plain(ignore)
        try:
            os.close(os.open(file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            pass
    elif not file.exists():
        return None
    mode = "rw" if write else "ro"
    return sqlite3.connect(
        file.as_uri() + "?mode=" + mode, uri=True, timeout=5, isolation_level=None
    )


def location(root):
    return digest([socket.gethostname(), os.path.normcase(str(root))])
