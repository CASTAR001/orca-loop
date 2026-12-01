"""Run the macOS Orca Loop smoke test against a copied app, fresh profiles and two loopback models."""

import argparse
import io
import json
import os
import select
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

if sys.platform != "darwin":
    raise SystemExit("This fixture exercises the macOS Orca application.")

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument(
    "--orca-source",
    type=Path,
    required=True,
    help="source tree matching the installed app",
)
parser.add_argument(
    "--ui-deps",
    type=Path,
    required=True,
    help="directory containing node_modules with tsx and playwright-core",
)
parser.add_argument("--orca-app", type=Path, default=Path("/Applications/Orca.app"))
parser.add_argument(
    "--opencode-cli",
    type=Path,
    default=Path("/Applications/OpenCode.app/Contents/Resources/opencode-cli"),
)
project = Path(__file__).resolve().parents[2]
parser.add_argument(
    "--codex-source", type=Path, default=project
)
parser.add_argument(
    "--opencode-package",
    type=Path,
    default=project / "plugins/long-conversation-loop",
)
parser.add_argument(
    "--mailbox-only",
    action="store_true",
    help="exercise a pair of pinned v1 clients without the project extension",
)
parser.add_argument(
    "--rollback-codex-source",
    type=Path,
    help="also reinstall this original plugin in the isolated profile",
)
parser.add_argument(
    "--rollback-opencode-package",
    type=Path,
    help="original OpenCode package for the same rollback rehearsal",
)
args = parser.parse_args()
if bool(args.rollback_codex_source) != bool(args.rollback_opencode_package) or (
    args.mailbox_only and args.rollback_codex_source
):
    parser.error("supply both rollback sources when exercising the project extension")
codex_source = args.codex_source.resolve(strict=True)
pkg = args.opencode_package.resolve(strict=True)
ui_deps = args.ui_deps.resolve(strict=True)
tsx = (ui_deps / "node_modules/.bin/tsx").resolve(strict=True)
orca_source = args.orca_source.resolve(strict=True)
opencode_cli = args.opencode_cli.resolve(strict=True)
script_dir = Path(__file__).resolve().parent
sys.path[:0] = [str(codex_source / "tests"), str(pkg / "test")]
from host_probe import Model, fixture_environment
from test_sci_loop_native_codex import (
    ResponsesFixture,
    config_for,
    install_fixture,
    responses_fixture,
)

root = Path(tempfile.mkdtemp(prefix="orca-loop-native-", dir="/private/tmp")).resolve()
print("Isolated evidence directory", root, flush=True)
bundle = root / "Orca.app"
subprocess.run(
    ["/bin/cp", "-cR", str(args.orca_app.resolve(strict=True)), str(bundle)], check=True
)
runtime = bundle / "Contents"
cli = runtime / "Resources/bin/orca"
workspace = root / "workspace"
original = ResponsesFixture.do_POST
commands = {}


def responses(self):
    payload = self.rfile.read(int(self.headers["Content-Length"]))
    request = json.loads(payload)
    self.rfile = io.BytesIO(payload)
    # Only an exact synthetic user marker can request a tool. Title and completion
    # requests can arrive between turns or come from another chat.
    reply = "Fixture processed."
    inputs = request.get("input", [])
    last = inputs[-1] if inputs else {}
    if last.get("role") == "user":
        for part in last.get("content", []):
            if isinstance(part, dict) and part.get("text") in commands:
                reply = commands[part["text"]]
                break
    self.server.replies.put(reply)
    return original(self)


ResponsesFixture.do_POST = responses


class ProjectModel(Model):
    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        payload = json.loads(raw)
        self.rfile = io.BytesIO(raw)
        last = payload["messages"][-1]
        text = last.get("content")
        if (
            last["role"] != "user"
            or not isinstance(text, str)
            or not text.startswith("PROJECT ")
        ):
            return super().do_POST()
        self.server.requests.append((False, payload["messages"]))
        assert any(t["function"]["name"] == "project_loop" for t in payload["tools"])
        args = json.loads(text[8:])
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for delta, reason in [
            (
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_" + uuid4().hex,
                            "type": "function",
                            "function": {
                                "name": "project_loop",
                                "arguments": json.dumps(args),
                            },
                        }
                    ],
                },
                None,
            ),
            ({}, "tool_calls"),
        ]:
            chunk = {
                "id": "fixture",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "demo",
                "choices": [{"index": 0, "delta": delta, "finish_reason": reason}],
            }
            self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")


with (
    responses_fixture() as cp,
    ThreadingHTTPServer(("127.0.0.1", 0), ProjectModel) as oc,
):
    oc.requests = []
    oc.pressure = False
    oc.hold = False
    threading.Thread(target=oc.serve_forever, daemon=True).start()
    cod = root / "cod"
    cod.mkdir()
    ce, cf = config_for(cod, cp)
    cf.write_text(cf.read_text().replace('"read-only"', '"workspace-write"'))
    code = shutil.which("codex")
    installed = install_fixture(code, cod, ce)
    env = fixture_environment(oc, root, True, package=pkg)
    bin = root / "bin"
    bin.mkdir()
    (bin / "opencode2").symlink_to(opencode_cli)
    (bin / "opencode").symlink_to(opencode_cli)
    (bin / "codex").symlink_to(code)
    node = Path(shutil.which("node")).parent
    env.update({k: v for k, v in ce.items() if k not in ("HOME", "PATH")})
    env["PATH"] = os.pathsep.join(
        map(
            str,
            [
                bin,
                node,
                Path(sys.executable).parent,
                "/usr/bin",
                "/bin",
                "/usr/sbin",
                "/sbin",
            ],
        )
    )
    h = root / "home"
    data = root / "orca"
    data.mkdir()
    # Orca may select the system codex home on owned launches.
    (h / ".codex").symlink_to(cf.parent, target_is_directory=True)
    (h / ".config").mkdir(exist_ok=True)
    (h / ".config/opencode").symlink_to(
        root / "config/opencode", target_is_directory=True
    )
    env.update(
        USERPROFILE=str(h),
        ORCA_E2E_HOME_DIR=str(h),
        ORCA_USER_DATA_PATH=str(data),
        ORCA_E2E_USER_DATA_DIR=str(data),
        ORCA_BACKGROUND_LAUNCH="1",
        ORCA_E2E_HEADLESS="1",
        ORCA_DISABLE_MACOS_LOGIN_SHELL="1",
        LANG="en_US.UTF-8",
    )
    (data / "orca-data.json").write_text(
        json.dumps(
            {
                "settings": {
                    "agentPermissionDefault": "auto",
                    "nativeChatPermissionMode": "auto",
                    "agentStatusHooksEnabled": False,
                    "telemetry": {"optedIn": False},
                    "orchestrationEnabled": True,
                },
                "onboarding": {
                    "flowVersion": 1,
                    "closedAt": 1,
                    "outcome": "completed",
                    "lastCompletedStep": 5,
                },
            }
        )
    )

    def boot():
        # A restored profile can still contain a stopped instance's debugging port.
        (data / "DevToolsActivePort").unlink(missing_ok=True)
        log = (root / "runtime.log").open("a")
        p = subprocess.Popen(
            [
                runtime / "MacOS/Orca",
                "--remote-debugging-port=0",
                "--remote-debugging-address=127.0.0.1",
                "--user-data-dir=" + str(data),
                "--use-mock-keychain",
                "--password-store=basic",
                "--orca-background-open",
                "--disable-background-networking",
                "--proxy-server=http://127.0.0.1:9",
                "-ApplePersistenceIgnoreState",
                "YES",
            ],
            env=env,
            cwd=root,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
        log.close()
        return p

    def call(*args):
        t = subprocess.run(
            [cli, *args, "--environment", "local", "--json"],
            env=env,
            cwd=workspace,
            text=True,
            capture_output=True,
            check=False,
            timeout=35,
        )
        try:
            return json.loads(t.stdout or t.stderr)
        except ValueError:
            return {"error": (t.stderr or t.stdout)[-400:]}

    def check():
        status = call("status")
        pid = status.get("result", {}).get("app", {}).get("pid")
        if pid != proc.pid:
            raise RuntimeError(
                f"Isolated PID mismatch: expected {proc.pid}, actual {pid}, exit {proc.poll()}, CLI {status.get('error')}"
            )

    def ready():
        for _ in range(40):
            if proc.poll() is not None:
                raise RuntimeError("early exit")
            if call("status").get("result", {}).get("app", {}).get("pid") == proc.pid:
                return
            time.sleep(0.3)
        raise RuntimeError("runtime unavailable")

    def launch(name, prompt, directory=workspace):
        check()
        result = call(
            "agent",
            "launch",
            "--agent",
            name,
            "--worktree",
            "path:" + str(directory),
            "--surface",
            "chat",
            "--prompt",
            prompt,
        )
        print("Launch", name, result.get("result", {}).get("receipt"), flush=True)
        return result

    def run_cmd(req, board=False):
        q = json.dumps({"protocol": 1, **req})
        cmd = (
            "printf %s "
            + shlex.quote(q)
            + " | "
            + shlex.join(
                [
                    sys.executable,
                    "-IB",
                    str(installed / "scripts/project_loop.py")
                    if board
                    else str(installed / "scripts/exchange.py"),
                    *(["--host", "codex"] if board else []),
                ]
            )
        )
        marker = "LOOP_TEST_" + uuid4().hex
        commands[marker] = {
            "type": "function_call",
            "name": "exec_command",
            "call_id": "call_" + uuid4().hex,
            "id": "fc_" + uuid4().hex,
            "arguments": json.dumps({"cmd": cmd, "login": False}),
        }
        return marker

    bridge = None

    def stop():
        global bridge
        if bridge is not None:
            bridge.stdin.close()
            try:
                bridge.wait(timeout=3)
            except subprocess.TimeoutExpired:
                bridge.kill()
                bridge.wait(timeout=3)
            bridge.stdout.close()
            bridge = None
        proc.terminate()
        proc.wait(timeout=15)

    proc = boot()
    try:
        ready()
        check()
        subprocess.run(["git", "init", "-q"], cwd=workspace, env=env, check=True)
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@localhost",
                "commit",
                "--allow-empty",
                "-qm",
                "fixture",
            ],
            cwd=workspace,
            env=env,
            check=True,
        )
        if not args.mailbox_only:
            review_tree = root / "审核 工作树"
            subprocess.run(
                ["git", "worktree", "add", "-qb", "loop-review", str(review_tree)],
                cwd=workspace,
                env=env,
                check=True,
            )
        repo = call("repo", "add", "--kind", "git", "--path", str(workspace))["result"][
            "repo"
        ]["id"]
        assert repo
        opening = run_cmd({"op": "join", "alias": "Codex"})
        a = launch("codex", opening)
        b = launch(
            "opencode2", "MAILBOX " + json.dumps({"op": "join", "alias": "OpenCode"})
        )
        ca = a["result"]["outcome"]["sessionId"]
        ob = b["result"]["outcome"]["sessionId"]
        wt = a["result"]["worktreeId"]

        def ui(action, sid, text=""):
            global bridge
            check()
            if bridge is None:
                with (root / "bridge.log").open("a") as log:
                    bridge = subprocess.Popen(
                        [tsx, script_dir / "chat.cjs", data, ui_deps, orca_source],
                        env={**env, "PATH": str(node) + ":" + env["PATH"]},
                        cwd=workspace,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=log,
                        text=True,
                        bufsize=1,
                    )
            message = json.dumps(
                {"action": action, "sessionId": sid, "text": text, "worktreeId": wt}
            )
            for attempt in range(3):
                bridge.stdin.write(message + "\n")
                bridge.stdin.flush()
                if not select.select([bridge.stdout], [], [], 18)[0]:
                    raise RuntimeError("isolated renderer response timed out")
                line = bridge.stdout.readline()
                if not line:
                    raise RuntimeError(
                        f"isolated renderer bridge closed; app exit={proc.poll()}"
                    )
                result = json.loads(line)
                if result["ok"]:
                    return result.get("value", "")
                error = result["error"]
                # Connection refusal occurs before a renderer mutation is sent.
                if "connect ECONNREFUSED" not in error or attempt == 2:
                    raise RuntimeError(
                        f"isolated app exit={proc.poll()}: {error[-900:]}"
                    )
                time.sleep(0.3)

        def until(checker):
            for _ in range(100):
                result = checker()
                if result is not None:
                    return result
                time.sleep(0.15)
            raise RuntimeError("fixture result timeout")

        def codout(entries, marker):
            for request in entries:
                for x in request.get("input", [])[-1:]:
                    if (
                        x.get("type") == "function_call_output"
                        and x.get("call_id") == commands[marker]["call_id"]
                        and '{"ok":' in x["output"]
                    ):
                        return json.JSONDecoder().raw_decode(
                            x["output"][x["output"].index('{"ok":') :]
                        )[0]

        def ocout(entries):
            for _, msgs in entries:
                if msgs[-1]["role"] == "tool":
                    return json.loads(msgs[-1]["content"])

        def step(who, req, sid=None, expected=True, board=False):
            before = len(cp.requests if who == "codex" else oc.requests)
            if who == "codex":
                marker = run_cmd(req, board)
                ui("send", sid or ca, marker)
                res = until(lambda: codout(cp.requests[before:], marker))
            else:
                ui(
                    "send",
                    sid or ob,
                    ("PROJECT " if board else "MAILBOX ") + json.dumps(req),
                )
                res = until(lambda: ocout(oc.requests[before:]))
            assert res["ok"] == expected, res
            return res.get("data", res)

        assert until(lambda: codout(cp.requests, opening))["ok"]
        assert until(lambda: ocout(oc.requests))["ok"]

        def ordinary_turns(codex_chat, opencode_chat):
            counts = {}
            for driver, session, traffic in [
                ("codex", codex_chat, cp.requests),
                ("opencode", opencode_chat, oc.requests),
            ]:
                ui("settled", session)
                start = len(traffic)
                marker = "ordinary-turn-" + uuid4().hex
                ui("send", session, marker)
                until(
                    lambda traffic=traffic, start=start: (
                        True if len(traffic) > start else None
                    )
                )
                ui("settled", session)
                kinds = []
                for request in traffic[start:]:
                    messages = request["input"] if driver == "codex" else request[1]
                    last = messages[-1] if messages else {}
                    content = last.get("content", "")
                    texts = (
                        [p.get("text", "") for p in content if isinstance(p, dict)]
                        if isinstance(content, list)
                        else [content]
                    )
                    if last.get("role") == "user" and marker in texts:
                        kinds.append("reply")
                    elif any(
                        isinstance(t, str)
                        and "message the user is most likely to send you next" in t
                        for t in texts
                    ):
                        kinds.append("next-prompt suggestion")
                    else:
                        kinds.append("auxiliary")
                print(driver, "ordinary requests", kinds, flush=True)
                assert kinds.count("reply") == 1, (driver, kinds)
                counts[driver] = kinds
            return counts

        def board(who, op, **kw):
            return step(who, dict(op=op, **kw), board=True)

        ui("tabs", ca, ob)
        assert step("codex", {"op": "peers"})["self"] == "Codex"
        assert step("opencode", {"op": "peers"})["self"] == "OpenCode"
        print(
            "Rendered chat tab switching preserves both runtime identities", flush=True
        )
        if args.mailbox_only:
            before = len(cp.requests)
            marker = run_cmd({"op": "peers"})
            launch("codex", marker)
            assert until(lambda: codout(cp.requests[before:], marker))["ok"] is False
        else:
            board("codex", "enable")
            first = board("codex", "join", alias="Implement")["member"]
            second = board("opencode", "join", alias="Review")["member"]
            assert first["task"] != second["task"]
            assert board("opencode", "self")["member"]["task"] == second["task"]
            assert board("codex", "self")["member"]["task"] == first["task"]
            board("opencode", "share", fields=["done"], expected=0, key="share-done")
            ui("send", ob, "SAVE_PROGRESS")

            def progress_committed():
                with closing(
                    sqlite3.connect(workspace / ".ai-loop/project/v1/state.sqlite3")
                ) as db:
                    return (
                        True
                        if db.execute(
                            "select 1 from event where kind='progress'"
                        ).fetchone()
                        else None
                    )

            until(progress_committed)
            print("Automatic native OpenCode publication passed", flush=True)
            rows = board("codex", "summary")["entries"]
            assert (
                "SHELF_PROOF_52" in str(rows)
                and "await approval" not in str(rows)
                and "publish immediately" not in str(rows)
            )
            item = board(
                "codex",
                "publish",
                kind="result",
                text="macOS verified; Windows pending",
                source="native fixture",
                key="export",
            )
            assert item["record"] in str(board("opencode", "summary"))
            # A separate Codex chat must get only the published portion before enrollment.
            before = len(cp.requests)
            marker = run_cmd({"op": "summary"}, True)
            third = launch("codex", marker)["result"]["outcome"]["sessionId"]
            third_result = until(lambda: codout(cp.requests[before:], marker))
            assert item["record"] in str(third_result)
            assert step("codex", {"op": "self"}, third, board=True)["member"] is None
            step("codex", {"op": "peers"}, third, False)
            print(
                "Third native chat scoped reads and inbox isolation passed", flush=True
            )
            proposal = board(
                "codex",
                "publish",
                kind="decision",
                text="prepare release",
                source="test proposal",
                key="decision",
            )
            decision = proposal["record"]
            board(
                "codex",
                "revise",
                record=decision,
                expected=1,
                text="local verification only",
                source="changed plan",
                key="rev",
            )
            handoff = {
                "op": "publish",
                "kind": "result",
                "text": "local checks complete",
                "source": "project decision",
                "key": "review",
            }
            rejected = step(
                "opencode",
                {**handoff, "basis": {decision: 1}},
                board=True,
                expected=False,
            )
            assert "stale publication basis" in rejected["error"]
            current = board("opencode", "history", record=decision)["entries"][-1]
            assert current["text"] == "local verification only"
            step(
                "opencode",
                {**handoff, "basis": {decision: current["version"]}},
                board=True,
            )
            board(
                "codex",
                "withdraw",
                record=decision,
                expected=current["version"],
                source="complete",
                key="withdraw",
            )
            assert decision not in [
                r["record"] for r in board("opencode", "summary")["entries"]
            ]
            print(
                "Stale dependent handoff rejected; corrected version accepted and withdrawal visible",
                flush=True,
            )
            before = len(oc.requests)
            peer_session = launch("opencode2", 'PROJECT {"op":"enable"}', review_tree)[
                "result"
            ]["outcome"]["sessionId"]
            enabled_peer = until(lambda: ocout(oc.requests[before:]))
            assert enabled_peer["ok"], enabled_peer

            def peer(op, **kw):
                return step("opencode", dict(op=op, **kw), sid=peer_session, board=True)

            peer("join", alias="其他工作树")
            local_id = board("codex", "enable")["workspace"]
            peer_id = enabled_peer["data"]["workspace"]
            assert local_id != peer_id
            board("codex", "worktree_link", path=str(review_tree), key="link-review")
            assert board("codex", "worktree_links")["links"][0]["state"] == "pending"
            peer("worktree_link", path=str(workspace), key="link-source")
            board(
                "codex",
                "set_visibility",
                record=item["record"],
                expected=1,
                scope="repository",
                key="select-export",
            )
            shared = peer("linked_summary", workspace=local_id)["entries"]
            assert [r["record"] for r in shared] == [item["record"]]
            assert shared[0]["source_commit"]
            reverse = peer(
                "publish",
                kind="result",
                text="review result",
                source="second worktree",
                key="reverse",
            )
            peer(
                "set_visibility",
                record=reverse["record"],
                expected=1,
                scope="repository",
                key="select-review",
            )
            assert (
                board("codex", "linked_summary", workspace=peer_id)["entries"][0][
                    "source_branch"
                ]
                == "loop-review"
            )
            candidate_turns = ordinary_turns(ca, ob)
            print("Native cross-worktree sharing passed in both directions", flush=True)
        step("codex", {"op": "link", "peer": "OpenCode"})
        step("opencode", {"op": "link", "peer": "Codex"})
        basis = step("codex", {"op": "sync", "peer": "OpenCode"})["basis"]
        q = step(
            "codex",
            {
                "op": "publish",
                "kind": "question",
                "peer": "OpenCode",
                "key": "q",
                "body": "check export?",
                "basis": {"OpenCode": basis},
            },
        )
        page = step("opencode", {"op": "sync", "peer": "Codex"})
        step(
            "opencode",
            {
                "op": "ack",
                "peer": "Codex",
                "seqs": [q["seq"]],
                "receipt": page["receipt"],
            },
        )
        step(
            "opencode",
            {
                "op": "publish",
                "peer": "Codex",
                "kind": "reply",
                "key": "reply",
                "ref": q["seq"],
                "body": "checked",
                "basis": {"Codex": page["basis"]},
            },
        )
        page = step("codex", {"op": "sync", "peer": "OpenCode"})
        assert page["entries"][0]["body"] == "checked"
        step(
            "codex",
            {
                "op": "ack",
                "peer": "OpenCode",
                "seqs": [page["entries"][0]["seq"]],
                "receipt": page["receipt"],
            },
        )
        stop()
        if not args.mailbox_only:
            control = workspace / ".ai-loop"
            snapshot = root / "recovery-snapshot"
            tool = project / "scripts/loop-snapshot.py"

            def snapshot_cmd(action):
                return subprocess.run(
                    [
                        sys.executable,
                        "-IB",
                        str(tool),
                        action,
                        "--root",
                        str(workspace),
                        "--snapshot",
                        str(snapshot),
                    ],
                    cwd=root,
                    env=env,
                    capture_output=True,
                    check=False,
                )

            assert snapshot_cmd("backup").returncode == 0
            assert snapshot_cmd("backup").returncode != 0
            assert snapshot_cmd("restore").returncode != 0
            control.rename(root / "before-recovery")
            restored = snapshot_cmd("restore")
            assert restored.returncode == 0, restored.stderr
        proc = boot()
        ready()
        assert not step("codex", {"op": "sync", "peer": "OpenCode"})["entries"]
        assert not step("opencode", {"op": "sync", "peer": "Codex"})["entries"]
        print("Restart and acknowledged pages passed", flush=True)
        if not args.mailbox_only:
            assert peer("linked_summary", workspace=local_id)["entries"] == shared
            assert (
                board("codex", "linked_summary", workspace=peer_id)["entries"][0][
                    "record"
                ]
                == reverse["record"]
            )
            assert board("codex", "self")["member"]["task"] == first["task"]
            print(
                "Restored snapshot preserves links, selected publication, membership and acknowledged mailbox",
                flush=True,
            )
        fork = ui("fork", ca, "codex")
        step("codex", {"op": "peers"}, fork, False)
        print("Fork isolated", flush=True)
        ui("clear", ca)
        step("codex", {"op": "peers"}, ca, False)
        if not args.mailbox_only:
            assert step("codex", {"op": "self"}, ca, board=True)["member"] is None
        print("Clear isolated", flush=True)
        ui("clear", ob)
        step("opencode", {"op": "peers"}, ob, False)
        if not args.mailbox_only:
            assert step("opencode", {"op": "self"}, ob, board=True)["member"] is None
        print("OpenCode clear isolated", flush=True)
        for agent in ["codex", "opencode2"]:
            check()
            request = {"op": "join", "alias": "Terminal-" + agent}
            prompt = (
                run_cmd(request)
                if agent == "codex"
                else "MAILBOX " + json.dumps(request)
            )
            receipt = call(
                "agent",
                "launch",
                "--agent",
                agent,
                "--worktree",
                "path:" + str(workspace),
                "--surface",
                "terminal",
                "--prompt",
                prompt,
            )
            assert receipt["result"]["outcome"]["kind"] == "terminal", receipt

        def terminals_registered():
            with closing(
                sqlite3.connect(workspace / ".ai-loop/exchange/v1/mailbox.sqlite3")
            ) as db:
                aliases = {row[0] for row in db.execute("select alias from peers")}
            return (
                True
                if {"Terminal-codex", "Terminal-opencode2", "Codex", "OpenCode"}
                <= aliases
                else None
            )

        until(terminals_registered)
        print(
            "Both Orca terminal clients registered independent identities", flush=True
        )
        if args.rollback_codex_source:
            stop()
            target = cod / "marketplace/plugins/codex-sci-loop"
            target.rename(cod / "candidate-source")
            shutil.copytree(
                args.rollback_codex_source.resolve(strict=True)
                / "plugins/codex-sci-loop",
                target,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            plugin_id = "codex-sci-loop@codex-sci-loop-local"
            subprocess.run(
                [code, "plugin", "remove", plugin_id],
                cwd=cod,
                env=ce,
                capture_output=True,
                check=True,
            )
            receipt = json.loads(
                subprocess.check_output(
                    [code, "plugin", "add", plugin_id, "--json"], cwd=cod, env=ce
                )
            )
            installed = Path(receipt["installedPath"])
            assert installed.is_relative_to(Path(ce["CODEX_HOME"]) / "plugins/cache")
            assert (
                receipt["version"]
                == json.loads((target / ".codex-plugin/plugin.json").read_text())[
                    "version"
                ]
            )
            config = root / "config/opencode/opencode.json"
            settings = json.loads(config.read_text())
            settings["plugins"] = [
                args.rollback_opencode_package.resolve(strict=True).as_uri()
            ]
            config.write_text(json.dumps(settings))
            proc = boot()
            ready()
            assert (
                step("codex", {"op": "join", "alias": "回退-Codex"})["joined"]
                == "回退-Codex"
            )
            assert (
                step("opencode", {"op": "join", "alias": "回退-OpenCode"})["joined"]
                == "回退-OpenCode"
            )
            original_turns = ordinary_turns(ca, ob)
            for driver in original_turns:
                assert sorted(candidate_turns[driver]) == sorted(
                    original_turns[driver]
                ), (driver, candidate_turns, original_turns)
            print(
                "Ordinary request counts matched original plugins for both harnesses",
                flush=True,
            )
            assert "Codex" in {
                p["alias"] for p in step("opencode", {"op": "peers"})["peers"]
            }
            step("codex", {"op": "link", "peer": "回退-OpenCode"})
            step("opencode", {"op": "link", "peer": "回退-Codex"})
            stamp = step("codex", {"op": "sync", "peer": "回退-OpenCode"})["basis"]
            step(
                "codex",
                {
                    "op": "publish",
                    "peer": "回退-OpenCode",
                    "kind": "question",
                    "key": "old",
                    "body": "old plugins active?",
                    "basis": {"回退-OpenCode": stamp},
                },
            )
            assert (
                step("opencode", {"op": "sync", "peer": "回退-Codex"})["entries"][0][
                    "body"
                ]
                == "old plugins active?"
            )
            print(
                "Original Codex and OpenCode plugins exchanged messages after candidate removal in the same recovered workspace",
                flush=True,
            )
    finally:
        stop()
        oc.shutdown()
