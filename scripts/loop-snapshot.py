"""Back up one stopped local Loop workspace, or restore it to its original empty location."""

import argparse
import contextlib
import hashlib
import json
import os
import shutil
import socket
import sqlite3
import stat
import subprocess
import tempfile
from pathlib import Path

DATABASES = {"exchange/v1/mailbox.sqlite3", "project/v1/state.sqlite3"}
TRANSIENT = {".lock"} | {
    file + suffix for file in DATABASES for suffix in ("-wal", "-shm", "-journal")
}
# Python 3.10 does not expose all SQLite result codes by name.
SQLITE_BUSY = getattr(sqlite3, "SQLITE_BUSY", 5)
SQLITE_LOCKED = getattr(sqlite3, "SQLITE_LOCKED", 6)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def identity(root):
    group = None
    if (root / ".git").exists():
        out = subprocess.check_output(
            [
                "git",
                "-C",
                str(root),
                "rev-parse",
                "--path-format=absolute",
                "--git-common-dir",
            ],
            env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
        )
        meta = Path(os.fsdecode(out).removesuffix("\n").removesuffix("\r")).resolve(
            strict=True
        )
        info = meta.stat()
        group = [str(meta), info.st_dev, info.st_ino]
    return [socket.gethostname(), str(root), group]


def regular_tree(root):
    require(not root.is_symlink() and root.is_dir(), "expected a real directory")
    files = {}

    def fail(exc):
        raise exc

    for folder, dirs, names in os.walk(root, onerror=fail):
        for name in dirs:
            require(
                not (Path(folder) / name).is_symlink(),
                "linked directory in snapshot tree",
            )
        for name in names:
            path = Path(folder) / name
            rel = path.relative_to(root).as_posix()
            info = path.lstat()
            require(
                stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
                "expected regular files without links",
            )
            if rel in TRANSIENT:
                continue
            files[rel] = (
                info.st_dev,
                info.st_ino,
                info.st_size,
                info.st_mtime_ns,
                info.st_ctime_ns,
            )
    return files


def checksum(path):
    value = hashlib.sha256()
    with path.open("rb") as src:
        for block in iter(lambda: src.read(128 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def backup(root, destination):
    control = root / ".ai-loop"
    require(
        not destination.is_relative_to(control),
        "snapshot destination is inside Loop state",
    )
    require(
        not (control / "loop.config.json").exists(),
        "legacy phase workspace has a separate recovery workflow",
    )
    files = regular_tree(control)
    require(
        DATABASES.intersection(files)
        or any(f.startswith("checkpoints/") for f in files),
        "no Loop state found",
    )
    require(not os.path.lexists(destination), "snapshot destination already exists")
    with tempfile.TemporaryDirectory(
        dir=destination.parent, prefix=".loop-backup-"
    ) as temp:
        staged = Path(temp) / "snapshot"
        payload = staged / "state"
        payload.mkdir(parents=True, mode=0o700)
        with contextlib.ExitStack() as stack:
            monitors = {}
            for rel in DATABASES.intersection(files):
                db = stack.enter_context(
                    contextlib.closing(
                        sqlite3.connect((control / rel).as_uri() + "?mode=ro", uri=True)
                    )
                )
                monitors[rel] = (db, db.execute("PRAGMA data_version").fetchone())
            for rel in sorted(files):
                out = payload / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                if rel in monitors:
                    with contextlib.closing(sqlite3.connect(out)) as dest:

                        def reject_busy(status, _remaining, _total):
                            require(
                                status not in (SQLITE_BUSY, SQLITE_LOCKED),
                                "database is busy; pause workspace writers before taking a snapshot",
                            )

                        monitors[rel][0].backup(dest, pages=256, progress=reject_busy)
                        require(
                            dest.execute("PRAGMA integrity_check").fetchall()
                            == [("ok",)],
                            "database integrity check failed",
                        )
                else:
                    shutil.copyfile(control / rel, out)
                out.chmod(0o600)
            require(
                files == regular_tree(control)
                and all(
                    db.execute("PRAGMA data_version").fetchone() == version
                    for db, version in monitors.values()
                ),
                "Loop state changed during backup; pause all writers and retry",
            )
        manifest = {
            "format": 1,
            "origin": identity(root),
            "sha256": {rel: checksum(payload / rel) for rel in files},
        }
        (staged / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=True, sort_keys=True), encoding="utf-8"
        )
        # Reserve the destination exclusively. A complete manifest is installed last.
        destination.mkdir(mode=0o700)
        payload.rename(destination / "state")
        (staged / "manifest.json").rename(destination / "manifest.json")
    return len(files)


def restore(root, source):
    control = root / ".ai-loop"
    require(
        not os.path.lexists(control),
        "active .ai-loop exists; preserve it separately before recovery",
    )
    payload = source / "state"
    manifest_file = source / "manifest.json"
    require(
        not source.is_symlink() and not manifest_file.is_symlink(),
        "expected snapshot directory and manifest without links",
    )
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    require(
        isinstance(manifest, dict)
        and manifest.get("format") == 1
        and manifest.get("origin") == identity(root),
        "snapshot belongs to a different workspace or host",
    )
    files = regular_tree(payload)
    require(
        isinstance(manifest.get("sha256"), dict)
        and files
        and set(files) == set(manifest["sha256"]),
        "incomplete or unexpected snapshot contents",
    )
    with tempfile.TemporaryDirectory(dir=root, prefix=".loop-restore-") as temp:
        staged = Path(temp) / "state"
        staged.mkdir(mode=0o700)
        for rel in sorted(files):
            out = staged / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(payload / rel, out)
            out.chmod(0o600)
            require(
                checksum(out) == manifest["sha256"][rel],
                "snapshot checksum mismatch: " + rel,
            )
        require(not os.path.lexists(control), "workspace changed during recovery")
        staged.rename(control)
    return len(files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["backup", "restore"])
    parser.add_argument(
        "--root",
        required=True,
        type=Path,
        help="original workspace root; stop all its writers first",
    )
    parser.add_argument(
        "--snapshot",
        required=True,
        type=Path,
        help="backup creates a new directory; restore reads it",
    )
    args = parser.parse_args()
    try:
        result = {"backup": backup, "restore": restore}[args.operation](
            args.root.resolve(strict=True),
            args.snapshot.parent.resolve(strict=True) / args.snapshot.name,
        )
    except (
        OSError,
        ValueError,
        KeyError,
        sqlite3.Error,
        subprocess.SubprocessError,
    ) as exc:
        parser.exit(1, f"Loop snapshot: {exc}\n")
    print(json.dumps({"operation": args.operation, "files": result}))
