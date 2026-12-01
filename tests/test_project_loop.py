"""Exercise the project extension and old mailbox together using public processes and a third adapter."""

import concurrent.futures
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/codex-sci-loop/scripts"
sys.path.insert(0, str(SCRIPTS))
from project_loop import db_path, dispatch


class ProjectLoop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.root),
            "USERPROFILE": str(self.root),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            **{
                k: os.environ[k]
                for k in ("SYSTEMROOT", "COMSPEC", "TEMP", "TMP")
                if k in os.environ
            },
        }

    def run_cli(self, script, *args, data=b"", session=None, root=None):
        env = dict(self.env)
        if session:
            env["CODEX_THREAD_ID"] = session
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / script), *args],
            check=False,
            input=data,
            cwd=root or self.root,
            env=env,
            capture_output=True,
            timeout=15,
        )

    def request(self, who, op, **fields):
        return dispatch(self.root, who[0], who[1], {"protocol": 1, "op": op, **fields})

    def join(self, actor):
        self.request(actor, "enable")
        return self.request(actor, "join", alias=actor[1])["member"]

    def test_readonly_isolation_and_legacy(self):
        a = ("codex", "first")
        self.assertFalse(self.request((None, None), "summary")["enabled"])
        self.assertFalse((self.root / ".ai-loop").exists())
        with self.assertRaises(ValueError):
            self.request((None, None), "enable")
        self.assertFalse((self.root / ".ai-loop").exists())
        (self.root / ".ai-loop").mkdir()
        (self.root / ".ai-loop/loop.config.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "legacy"):
            self.join(a)
        self.assertFalse((self.root / ".ai-loop/project").exists())

    def test_native_checkpoint_and_v1(self):
        a, b = ("codex", "one"), ("codex", "two")
        old = self.run_cli(
            "checkpoint.py", "start", "--request-file", "-", data=b"old main"
        )
        self.assertEqual(old.returncode, 0, old.stderr)
        legacy_name = "chat-" + "a" * 32
        self.assertEqual(
            self.run_cli(
                "checkpoint.py",
                "start",
                "--task",
                legacy_name,
                "--request-file",
                "-",
                data=b"old task",
            ).returncode,
            0,
        )
        old_main = self.root / ".ai-loop/checkpoints/main.json"
        original = old_main.read_bytes()
        first, second = self.join(a), self.join(b)
        self.assertNotEqual(first["task"], second["task"])
        self.assertEqual(
            self.run_cli(
                "checkpoint.py", "show", "--task", legacy_name, session=a[1]
            ).returncode,
            0,
        )
        self.assertEqual(
            self.request(("codex", None), "capabilities")["private_checkpoint"],
            "unavailable",
        )
        self.request(a, "share", fields=["next"], expected=0, key="policy")
        for who in (a, b):
            run = self.run_cli(
                "checkpoint.py",
                "start",
                "--request-file",
                "-",
                "--next",
                "reopen " + who[1],
                session=who[1],
                data=b"private contract",
            )
            self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(old_main.read_bytes(), original)
        self.assertFalse((old_main.parent / (first["task"] + ".json")).exists())
        from exchange import digest, snapshot

        self.assertEqual(
            json.loads(snapshot(self.root, first["task"], ["next"], digest(a)))["next"],
            "reopen one",
        )
        with self.assertRaisesRegex(ValueError, "no local checkpoint"):
            snapshot(self.root, first["task"], ["next"], digest(b))
        # The v1 lookup without an actor only searches the original named checkpoint directory.
        with self.assertRaisesRegex(ValueError, "no local checkpoint"):
            snapshot(self.root, first["task"], ["next"])
        res = self.run_cli(
            "checkpoint.py", "show", "--task", second["task"], session=a[1]
        )
        self.assertNotEqual(res.returncode, 0)
        page = self.request((None, None), "summary")["entries"]
        self.assertEqual(len(page), 1)
        self.assertEqual(json.loads(page[0]["text"])["next"], "reopen one")
        self.assertNotIn("private contract", str(page))
        self.assertEqual(
            len(self.request(a, "history", record=page[0]["record"])["entries"]), 1
        )
        self.request(a, "refresh")
        self.assertEqual(
            len(self.request(a, "history", record=page[0]["record"])["entries"]), 1
        )
        self.request(a, "share", fields=[], expected=1, key="stop")
        self.assertFalse(self.request((None, None), "summary")["entries"])
        private_join = self.run_cli(
            "exchange.py",
            data=b'{"protocol":1,"op":"join","alias":"mail"}',
            session=a[1],
        )
        self.assertTrue(json.loads(private_join.stdout)["ok"])
        self.assertTrue((self.root / ".ai-loop/exchange/v1/mailbox.sqlite3").is_file())
        with self.assertRaisesRegex(ValueError, "unexpected"):
            self.request(a, "self", session=b[1])

    def test_new_adapter_private_restart_and_public_history(self):
        a, b, c = ("fixture", "real-a"), ("opencode", "real-b"), ("fixture", "real-c")
        self.join(a)
        self.join(b)
        self.request(
            a,
            "save",
            expected=0,
            key="1",
            done="private receipt",
            next="private contact",
        )
        self.assertEqual(
            self.request(a, "self")["member"]["checkpoint"]["next"], "private contact"
        )
        self.assertIsNone(self.request(b, "self")["member"]["checkpoint"])
        self.assertFalse(self.request(b, "summary")["entries"])
        artifact = self.root / "result.md"
        artifact.write_text("observed")
        self.request(a, "share", fields=["done"], expected=0, key="fields")
        self.request(a, "refresh")
        res = self.request(
            a,
            "publish",
            key="doc",
            text="macOS verified",
            kind="result",
            source="local test",
            artifact=artifact.name,
        )
        self.join(c)
        page = self.request(c, "summary")["entries"]
        self.assertIn("private receipt", str(page))
        self.assertNotIn("private contact", str(page))
        self.assertEqual(page[-1]["artifact"]["path"], artifact.name)
        record = res["record"]
        with self.assertRaisesRegex(ValueError, "not your"):
            self.request(c, "withdraw", record=record, expected=1, source="x", key="x")
        rev = {
            "record": record,
            "expected": 1,
            "source": "test",
            "text": "Windows pending",
            "key": "rev",
        }
        self.assertEqual(
            self.request(a, "revise", **rev), self.request(a, "revise", **rev)
        )
        with self.assertRaisesRegex(ValueError, "stale"):
            self.request(a, "revise", **{**rev, "key": "other"})
        self.request(
            a, "withdraw", record=record, expected=2, source="superseded", key="del"
        )
        self.assertNotIn(record, str(self.request(c, "summary")))
        self.assertEqual(
            [
                r["version"]
                for r in self.request(c, "history", record=record)["entries"]
            ],
            [1, 2, 3],
        )
        with self.assertRaises(ValueError):
            self.request(
                a, "publish", key="doc", kind="result", text="different", source="z"
            )

    def test_concurrency_recovery_and_compatibility(self):
        a, b = ("codex", "alpha"), ("opencode", "beta")
        self.join(a)
        self.join(b)

        def send(i):
            actor = (a, b)[i % 2]
            return self.request(
                actor,
                "publish",
                kind="blocker",
                text="issue " + str(i),
                source="case",
                key=str(i),
            )

        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            results = list(pool.map(send, range(40)))
        self.assertEqual(len({e["seq"] for e in results}), 40)
        page = self.request(a, "summary")
        self.assertEqual(len(page["entries"]), 32)
        self.assertEqual(
            len(self.request(b, "summary", after=page["next_after"])["entries"]), 8
        )
        # A committed write whose response was lost can be retried after reopening the process.
        before = send(0)
        args = {
            "protocol": 1,
            "op": "publish",
            "kind": "blocker",
            "text": "issue 0",
            "source": "case",
            "key": "0",
        }
        retry = self.run_cli(
            "project_loop.py",
            "--host",
            "codex",
            session=a[1],
            data=json.dumps(args).encode(),
        )
        self.assertEqual(json.loads(retry.stdout)["data"], before)
        with sqlite3.connect(db_path(self.root)) as db:
            db.execute("PRAGMA user_version=9")
        with self.assertRaisesRegex(ValueError, "unsupported"):
            send(41)

    def test_read_only_mcp_and_third_adapter_reopen(self):
        actor = ("fixture", "transport-owned-44")
        self.join(actor)
        self.request(
            actor, "save", expected=0, key="checkpoint", done="private", next="review"
        )
        self.request(
            actor,
            "publish",
            kind="question",
            key="ask",
            source="fixture",
            text="Choose layout?",
        )
        # An independent adapter process gets its binding from its transport, outside the request payload.
        driver = "import sys,json;sys.path.insert(0,sys.argv[1]);from project_loop import dispatch;print(json.dumps(dispatch('.', 'fixture','transport-owned-44',{'protocol':1,'op':'self'})))"
        reply = subprocess.run(
            [sys.executable, "-IB", "-c", driver, str(SCRIPTS)],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            check=True,
        )
        self.assertEqual(
            json.loads(reply.stdout)["member"]["checkpoint"]["next"], "review"
        )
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
                "params": {"name": "project_loop_summary", "arguments": {}},
            },
            {
                "id": 4,
                "method": "tools/call",
                "params": {"name": "project_loop_summary", "arguments": {"root": "/"}},
            },
            {
                "id": 5,
                "method": "tools/call",
                "params": {"name": "save", "arguments": {}},
            },
        ]
        data = b"".join(
            (json.dumps({"jsonrpc": "2.0", **m}) + "\n").encode() for m in messages
        )
        run = self.run_cli("project_mcp.py", "--root", str(self.root), data=data)
        self.assertEqual(run.returncode, 0, run.stderr)
        replies = {
            item["id"]: item for item in map(json.loads, run.stdout.splitlines())
        }
        self.assertEqual(replies[1]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(len(replies[2]["result"]["tools"]), 2)
        text = replies[3]["result"]["content"][0]["text"]
        self.assertIn("Choose layout?", text)
        self.assertNotIn("private", text)
        self.assertIn("error", replies[4])
        self.assertIn("error", replies[5])

    def test_old_worktrees_and_unverified_confirmation(self):
        def git(*args):
            subprocess.run(
                ["git", *args],
                env=self.env,
                cwd=self.root,
                check=True,
                capture_output=True,
            )

        git("init", "-q")
        git(
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=test@localhost",
            "commit",
            "--allow-empty",
            "-qm",
            "seed",
        )
        # Create a sibling checkout inside the isolated fixture; its .git file selects its own root.
        other = self.root / "other"
        git("worktree", "add", "-q", "-b", "other", str(other))
        a = ("codex", "Alpha")
        self.join(a)
        record = self.request(
            a, "publish", kind="decision", text="test mac", key="1", source="agent"
        )["record"]
        self.assertFalse(
            dispatch(other, *a, {"protocol": 1, "op": "summary"})["enabled"]
        )
        self.assertEqual(
            self.request(a, "history", record=record)["entries"][0]["state"], "proposed"
        )
        with self.assertRaisesRegex(ValueError, "unknown"):
            self.request(a, "confirm", record=record, expected=1, source="self-claimed")
        self.assertNotEqual(
            self.run_cli(
                "project_loop.py", "--confirm", record, "--version-seen", "1"
            ).returncode,
            0,
        )
        dispatch(
            self.root,
            None,
            None,
            {
                "protocol": 1,
                "op": "confirm",
                "record": record,
                "expected": 1,
                "source": "local operator terminal",
            },
            operator_confirm=True,
        )
        self.assertEqual(
            self.request(a, "summary")["entries"][0]["state"], "operator-confirmed"
        )
        reviewer = ("opencode", "Review")
        self.join(reviewer)
        handoff = dict(
            kind="result", text="local only", key="handoff", source="decision"
        )
        with self.assertRaisesRegex(ValueError, "stale publication basis"):
            self.request(reviewer, "publish", basis={record: 1}, **handoff)
        self.request(reviewer, "publish", basis={record: 2}, **handoff)
        self.request(
            a,
            "revise",
            record=record,
            expected=2,
            source="new proposal",
            text="test pc",
            key="2",
        )
        self.assertEqual(
            self.request(a, "history", record=record)["entries"][-1]["state"],
            "proposed",
        )


if __name__ == "__main__":
    unittest.main()
