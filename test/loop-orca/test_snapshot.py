"""Exercise backup and restore through the operator CLI, using only temporary state."""

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/loop-snapshot.py"


class Snapshot(unittest.TestCase):
    def test_recovery_and_integrity_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "工作树"
            database = root / ".ai-loop/project/v1/state.sqlite3"
            database.parent.mkdir(parents=True)
            with closing(sqlite3.connect(database)) as db:
                db.execute("CREATE TABLE fixture(value)")
                db.execute("INSERT INTO fixture VALUES('selected')")
                db.commit()
            checkpoint = root / ".ai-loop/checkpoints/local.json"
            checkpoint.parent.mkdir()
            checkpoint.write_bytes(b'{"next":"resume"}')
            snapshot = Path(tmp) / "backup"

            def run(op, workspace=root, destination=snapshot):
                return subprocess.run(
                    [
                        sys.executable,
                        "-IB",
                        str(SCRIPT),
                        op,
                        "--root",
                        str(workspace),
                        "--snapshot",
                        str(destination),
                    ],
                    capture_output=True,
                    check=False,
                )

            nested = root / ".ai-loop/recursive"
            self.assertNotEqual(run("backup", destination=nested).returncode, 0)
            self.assertFalse(nested.exists())
            transient = root / ".ai-loop/.lock"
            transient.symlink_to(checkpoint)
            self.assertNotEqual(run("backup").returncode, 0)
            self.assertFalse(snapshot.exists())
            transient.unlink()
            self.assertEqual(json.loads(run("backup").stdout)["files"], 2)
            self.assertNotEqual(run("backup").returncode, 0)
            self.assertNotEqual(run("restore").returncode, 0)
            (root / ".ai-loop").rename(Path(tmp) / "original")
            other = Path(tmp) / "other"
            other.mkdir()
            self.assertNotEqual(run("restore", workspace=other).returncode, 0)
            stored = snapshot / "state/checkpoints/local.json"
            original = stored.read_bytes()
            stored.write_bytes(b"changed")
            self.assertNotEqual(run("restore").returncode, 0)
            self.assertFalse((root / ".ai-loop").exists())
            stored.write_bytes(original)
            self.assertEqual(run("restore").returncode, 0)
            self.assertEqual(checkpoint.read_bytes(), original)
            if sys.platform == "darwin":
                self.assertEqual(checkpoint.stat().st_mode & 0o777, 0o600)
            with closing(sqlite3.connect(database)) as db:
                self.assertEqual(
                    db.execute("SELECT value FROM fixture").fetchone()[0], "selected"
                )


if __name__ == "__main__":
    unittest.main()
