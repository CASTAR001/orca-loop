"""Test repository selection using real Git worktrees and the installed JSON entry points."""

import concurrent.futures
import contextlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/codex-sci-loop/scripts"
sys.path.insert(0, str(SCRIPTS))
from project_loop import dispatch
from project_store import db_path


class LinkedWorktrees(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.a = self.root / "工程 源"
        self.b = self.root / "审核 分支"
        self.a.mkdir()
        self.env = {
            k: os.environ[k]
            for k in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP")
            if k in os.environ
        }
        self.env.update(
            HOME=str(self.root),
            USERPROFILE=str(self.root),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
        )
        self.git(self.a, "init", "-q")
        self.git(
            self.a,
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=test@localhost",
            "commit",
            "--allow-empty",
            "-qm",
            "fixture",
        )
        self.git(self.a, "worktree", "add", "-qb", "审核", str(self.b))
        self.wa = self.enroll(self.a)
        self.wb = self.enroll(self.b)

    def git(self, root, *args):
        return (
            subprocess.check_output(
                ["git", "-C", str(root), *args], env=self.env, stderr=subprocess.DEVNULL
            )
            .decode()
            .strip()
        )

    def run_op(self, root, op, session="owner", **args):
        return dispatch(
            root,
            "test-adapter" if session else None,
            session,
            {"op": op, "protocol": 1, **args},
        )

    def enroll(self, root):
        ws = self.run_op(root, "enable")["workspace"]
        self.run_op(root, "join", alias="本地")
        return ws

    def pair(self):
        self.run_op(self.a, "worktree_link", path=str(self.b), key="choose-b")
        self.run_op(self.b, "worktree_link", path=str(self.a), key="choose-a")

    def read_a(self, **kw):
        return self.run_op(
            self.b, "linked_summary", session=None, workspace=self.wa, **kw
        )["entries"]

    def publish(self, root, text, **kw):
        return self.run_op(
            root, "publish", kind="result", text=text, source="isolated", key=text, **kw
        )["record"]

    def expose(self, root, record, version=1, key="mark"):
        return self.run_op(
            root,
            "set_visibility",
            record=record,
            expected=version,
            scope="repository",
            key=key,
        )

    def test_mutual_consent_clone_and_replacement(self):
        other = self.root / "other" / self.b.name
        other.parent.mkdir()
        self.git(self.a, "clone", "-q", "--no-local", str(self.a), str(other))
        self.enroll(other)
        self.assertEqual(
            self.run_op(self.a, "worktree_links", session=None)["links"], []
        )
        with self.assertRaisesRegex(ValueError, "same repository"):
            self.run_op(self.a, "worktree_link", path=str(other), key="wrong")
        self.run_op(self.a, "worktree_link", path=str(self.b), key="a1")
        self.assertEqual(
            self.run_op(self.a, "worktree_links")["links"][0]["state"], "pending"
        )
        with self.assertRaisesRegex(ValueError, "both worktrees"):
            self.run_op(self.a, "linked_summary", workspace=self.wb)
        self.pair()
        self.assertEqual(
            self.run_op(self.a, "worktree_links")["links"][0]["state"], "linked"
        )
        with self.assertRaisesRegex(ValueError, "not linked"):
            self.run_op(other, "linked_summary", workspace=self.wa)
        self.run_op(self.a, "worktree_unlink", workspace=self.wb, key="unlink")
        with self.assertRaisesRegex(ValueError, "both worktrees"):
            self.read_a()
        self.run_op(self.a, "worktree_link", path=str(self.b), key="again")
        (self.b / ".ai-loop").rename(self.root / "retired-fixture")
        self.assertNotEqual(self.enroll(self.b), self.wb)
        self.assertEqual(
            self.run_op(self.a, "worktree_links")["links"][0]["state"], "unavailable"
        )
        with self.assertRaisesRegex(ValueError, "identity changed"):
            self.run_op(self.a, "linked_summary", workspace=self.wb)

    def test_selected_version_and_source_evidence(self):
        self.pair()
        self.run_op(
            self.a,
            "save",
            done="private",
            next="private-next",
            expected=0,
            key="private",
        )
        self.publish(self.a, "worktree-only")
        (self.a / "证明.md").write_text("macOS result", encoding="utf-8")
        record = self.publish(self.a, "selected", artifact="证明.md")
        self.expose(self.a, record)
        rows = self.read_a()
        self.assertEqual([r["text"] for r in rows], ["selected"])
        self.assertEqual(
            rows[0]["source_commit"], self.git(self.a, "rev-parse", "HEAD")
        )
        self.assertEqual(
            rows[0]["source_branch"], self.git(self.a, "branch", "--show-current")
        )
        self.assertEqual(rows[0]["artifact"]["verification"], "source-worktree-only")
        self.run_op(self.a, "join", session="outsider", alias="其他")
        with self.assertRaisesRegex(ValueError, "your own"):
            self.run_op(
                self.a,
                "set_visibility",
                session="outsider",
                record=record,
                expected=1,
                scope="repository",
                key="steal",
            )
        self.run_op(
            self.a,
            "revise",
            record=record,
            expected=1,
            key="rev",
            text="draft revision",
            source="change",
        )
        self.assertEqual(self.read_a(), [])
        with self.assertRaisesRegex(ValueError, "stale"):
            self.expose(self.a, record, 1, "stale")
        self.expose(self.a, record, 2, "mark-again")
        self.run_op(
            self.a,
            "set_visibility",
            record=record,
            expected=2,
            scope="worktree",
            key="hide",
        )
        self.assertEqual(self.read_a(), [])
        self.expose(self.a, record, 2, "mark-3")
        self.run_op(
            self.a,
            "withdraw",
            record=record,
            expected=2,
            key="withdraw",
            source="cancelled",
        )
        self.assertEqual(self.read_a(), [])
        self.assertFalse((self.b / ".ai-loop/exchange").exists())

    def test_concurrent_pages_rollback_and_restored_snapshot(self):
        self.pair()

        def post(i):
            root = self.a if i % 2 == 0 else self.b
            rec = self.publish(root, str(i))
            self.expose(root, rec, key="share-" + str(i))

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(post, range(68)))
        for reader, source, parity in [(self.a, self.wb, 1), (self.b, self.wa, 0)]:
            first = self.run_op(reader, "linked_summary", workspace=source)
            second = self.run_op(
                reader, "linked_summary", workspace=source, after=first["next_after"]
            )
            self.assertEqual([len(first["entries"]), len(second["entries"])], [32, 2])
            self.assertIsNone(second["next_after"])
            rows = first["entries"] + second["entries"]
            self.assertEqual(
                {r["text"] for r in rows}, {str(i) for i in range(parity, 68, 2)}
            )
            seqs = [r["seq"] for r in rows]
            self.assertEqual(seqs, sorted(set(seqs)))
        page = self.run_op(self.b, "linked_summary", workspace=self.wa)
        # Once all worktree writers are stopped, capture the whole control directory.
        # Snapshot the SQLite content with its online backup API; do not copy active journals.
        snapshot = self.root / "snapshot"
        control = self.a / ".ai-loop"
        shutil.copytree(
            control,
            snapshot,
            ignore=shutil.ignore_patterns("*.sqlite3", "*.sqlite3-*", ".lock"),
        )
        dbfile = db_path(self.a)
        with (
            contextlib.closing(sqlite3.connect(dbfile)) as src,
            contextlib.closing(
                sqlite3.connect(snapshot / dbfile.relative_to(control))
            ) as dst,
        ):
            src.backup(dst)
            self.assertEqual(dst.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        crash = subprocess.run(
            [
                sys.executable,
                "-IB",
                "-c",
                "import os,sqlite3,sys; db=sqlite3.connect(sys.argv[1]); db.execute('BEGIN IMMEDIATE'); db.execute('DELETE FROM repository_record'); os._exit(12)",
                str(dbfile),
            ],
            env=self.env,
            check=False,
        )
        self.assertEqual(crash.returncode, 12)
        self.assertEqual(self.read_a(), page["entries"])
        control.rename(self.root / "pre-restore")
        shutil.copytree(snapshot, control)
        self.assertEqual(self.read_a(), page["entries"])
        self.assertEqual(self.run_op(self.a, "self")["member"]["alias"], "本地")

    def test_reader_opt_in(self):
        self.pair()
        rec = self.publish(self.a, "MCP-selected")
        self.expose(self.a, rec)
        messages = [
            {
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-06-18"},
            },
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/list"},
            {
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "project_loop_linked_summary",
                    "arguments": {"workspace": self.wa},
                },
            },
            {
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "project_loop_linked_summary",
                    "arguments": {"path": str(self.a)},
                },
            },
        ]
        raw = "".join(json.dumps({"jsonrpc": "2.0", **m}) + "\n" for m in messages)
        for switches, count in [([], 2), (["--linked-worktrees"], 4)]:
            run = subprocess.run(
                [
                    sys.executable,
                    "-IB",
                    str(SCRIPTS / "project_mcp.py"),
                    "--root",
                    str(self.b),
                    *switches,
                ],
                input=raw,
                text=True,
                capture_output=True,
                env=self.env,
                check=True,
            )
            responses = {m["id"]: m for m in map(json.loads, run.stdout.splitlines())}
            self.assertEqual(len(responses[2]["result"]["tools"]), count)
            self.assertIn("error", responses[4])
            if switches:
                self.assertIn("MCP-selected", str(responses[3]["result"]))
            else:
                self.assertIn("error", responses[3])


if __name__ == "__main__":
    unittest.main()
