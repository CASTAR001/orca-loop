"""Worktree-local private bindings and versioned publications, JSON protocol 1."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import sqlite3
import sys
import uuid
from pathlib import Path

# The installed sibling is part of the pinned package, even under python -I.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from exchange import (
    digest,
    evidence_path,
    name,
    project,
    require,
    snapshot,
    string,
)
from project_store import VERSION, db_path, location, open_store
from worktree_links import LINK_ACTIONS, READ_LINKS, read_links, write_link

__all__ = ["actor_id", "bound_task", "db_path", "dispatch"]

KINDS = {"decision", "constraint", "result", "blocker", "question", "progress"}
FIELDS = {
    "codex": {"mode", "next", "artifacts"},
    "opencode": {"constraints", "done", "next"},
}
NATIVE = frozenset(FIELDS)
ACTIONS = {
    **LINK_ACTIONS,
    "capabilities": (),
    "summary": ("after",),
    "history": ("record", "after"),
    "enable": (),
    "join": ("alias",),
    "self": (),
    "share": ("fields", "expected", "key"),
    "save": ("expected", "key", "done", "next"),
    "refresh": (),
    "publish": ("kind", "text", "source", "artifact", "key", "basis"),
    "revise": ("record", "expected", "text", "source", "artifact", "key", "basis"),
    "withdraw": ("record", "expected", "source", "key"),
}
DDL = (
    "CREATE TABLE workspace(id TEXT PRIMARY KEY, location TEXT NOT NULL)",
    """CREATE TABLE member(id TEXT PRIMARY KEY, actor TEXT UNIQUE, alias TEXT UNIQUE,
       harness TEXT NOT NULL, fields TEXT NOT NULL DEFAULT '[]', policy_rev INTEGER NOT NULL DEFAULT 0,
       note TEXT, note_rev INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE event(seq INTEGER PRIMARY KEY, record TEXT NOT NULL, version INTEGER NOT NULL,
       author TEXT NOT NULL, kind TEXT NOT NULL, body TEXT NOT NULL, source TEXT NOT NULL,
       artifact TEXT, state TEXT NOT NULL, at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
       UNIQUE(record, version))""",
    """CREATE TABLE receipt(actor TEXT NOT NULL, key TEXT NOT NULL, signature TEXT NOT NULL,
       result TEXT NOT NULL, PRIMARY KEY(actor,key))""",
)


def bound_task(root, task):
    if not re.fullmatch(r"chat-[a-f0-9]{32}", task):
        return False
    conn = open_store(root, False, False)
    if conn is None:
        return False
    with contextlib.closing(conn) as db:
        require(
            db.execute("PRAGMA user_version").fetchone()[0] == VERSION,
            "unsupported project database version",
        )
        return (
            db.execute("SELECT 1 FROM member WHERE id=?", (task[5:],)).fetchone()
            is not None
        )


def number(value):
    require(type(value) is int and 0 <= value < 2**63 - 1, "invalid revision or cursor")
    return value


def actor_id(harness, session):
    require(
        isinstance(harness, str) and re.fullmatch(r"[a-z][a-z0-9-]{0,48}", harness),
        "invalid adapter",
    )
    return digest([harness, string(session, 256, "native session")])


def member_view(row):
    return {
        "alias": row["alias"],
        "harness": row["harness"],
        "task": "chat-" + row["id"],
        "share": json.loads(row["fields"]),
        "share_version": row["policy_rev"],
        "checkpoint": json.loads(row["note"]) if row["note"] else None,
        "checkpoint_version": row["note_rev"],
    }


def page(db, req):
    cursor = number(req.get("after", 0))
    if req["op"] == "history":
        record = string(req.get("record"), 64, "record")
        condition, params = "record=? AND seq>?", (record, cursor)
    else:
        condition = "seq>? AND version=(SELECT MAX(n.version) FROM event n WHERE n.record=e.record) AND state!='withdrawn'"
        params = (cursor,)
    rows = db.execute(
        f"""SELECT e.seq,e.record,e.version,m.alias AS author,m.harness,e.kind,e.body AS text,
                       e.source,e.artifact,e.state,e.at FROM event e JOIN member m ON m.id=e.author
                       WHERE {condition} ORDER BY e.seq LIMIT 33""",
        params,
    ).fetchall()
    result = [dict(r) for r in rows[:32]]
    for item in result:
        if item["artifact"]:
            item["artifact"] = json.loads(item["artifact"])
    return {
        "scope": "worktree",
        "entries": result,
        "next_after": result[-1]["seq"] if len(rows) > 32 else None,
    }


def observation(root, relative):
    if relative is None:
        return None
    path = evidence_path(root, string(relative, 512, "artifact"))
    require(
        path.is_file() and not path.is_relative_to(root / ".ai-loop"),
        "expected a project artifact",
    )
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 128), b""):
            checksum.update(block)
    return json.dumps(
        {"path": path.relative_to(root).as_posix(), "sha256": checksum.hexdigest()}
    )


def append(db, record, version, owner, kind, body, source, artifact, state):
    cur = db.execute(
        "INSERT INTO event(record,version,author,kind,body,source,artifact,state) VALUES(?,?,?,?,?,?,?,?)",
        (record, version, owner, kind, body, source, artifact, state),
    )
    return {"record": record, "version": version, "seq": cur.lastrowid, "state": state}


def project_progress(db, owner, selected):
    record = "progress-" + owner
    prior = db.execute(
        "SELECT * FROM event WHERE record=? ORDER BY version DESC LIMIT 1", (record,)
    ).fetchone()
    body = json.dumps(selected, ensure_ascii=False, sort_keys=True)
    if not selected:
        if not prior or prior["state"] == "withdrawn":
            return {"published": False}
        return append(
            db,
            record,
            prior["version"] + 1,
            owner,
            "progress",
            "",
            "sharing changed",
            None,
            "withdrawn",
        )
    require(len(body) <= 4096, "selected progress too large")
    if prior and prior["body"] == body and prior["state"] == "reported":
        return {"record": record, "version": prior["version"], "seq": prior["seq"]}
    return append(
        db,
        record,
        prior["version"] + 1 if prior else 1,
        owner,
        "progress",
        body,
        "selected checkpoint fields",
        None,
        "reported",
    )


def operation(db, root, harness, member, req, native_progress, artifact):
    op = req["op"]
    if op in LINK_ACTIONS:
        return write_link(db, root, member, req)
    owner = member["id"]
    fields = json.loads(member["fields"])
    if op == "share":
        require(
            number(req.get("expected")) == member["policy_rev"], "stale sharing policy"
        )
        allowed = FIELDS.get(harness, {"done", "next"})
        selected = req.get("fields")
        require(
            isinstance(selected, list)
            and all(isinstance(f, str) and f in allowed for f in selected),
            "unsupported fields",
        )
        selected = sorted(set(selected))
        if selected != fields:
            db.execute(
                "UPDATE member SET fields=?, policy_rev=policy_rev+1 WHERE id=?",
                (json.dumps(selected), owner),
            )
            project_progress(db, owner, {})
        return {
            "fields": selected,
            "version": member["policy_rev"] + int(selected != fields),
        }
    if op == "save":
        require(harness not in NATIVE, "use this harness's native checkpoint")
        require(
            number(req.get("expected")) == member["note_rev"],
            "stale private checkpoint",
        )
        note = {f: string(req[f], 1600, f) for f in ("done", "next") if f in req}
        require(note, "empty checkpoint")
        db.execute(
            "UPDATE member SET note=?,note_rev=note_rev+1 WHERE id=?",
            (json.dumps(note), owner),
        )
        project_progress(db, owner, {f: note[f] for f in fields if f in note})
        return {"version": member["note_rev"] + 1}
    if op == "refresh":
        if not fields:
            return {"published": False}
        if harness == "codex":
            progress = json.loads(
                snapshot(root, "chat-" + owner, fields, member["actor"])
            )
        elif harness == "opencode":
            require(
                isinstance(native_progress, dict),
                "record the current native checkpoint again",
            )
            progress = {f: native_progress[f] for f in fields if f in native_progress}
        else:
            note = json.loads(member["note"] or "{}")
            progress = {f: note[f] for f in fields if f in note}
        return project_progress(db, owner, progress)
    if "basis" in req:
        basis = req["basis"]
        require(
            isinstance(basis, dict) and len(basis) <= 32, "invalid publication basis"
        )
        for reference, seen in basis.items():
            record_id = string(reference, 64, "basis record")
            current = db.execute(
                "SELECT version,state FROM event WHERE record=? ORDER BY version DESC LIMIT 1",
                (record_id,),
            ).fetchone()
            require(
                current
                and current["version"] == number(seen)
                and current["state"] != "withdrawn",
                "stale publication basis: reread " + record_id,
            )
    source = string(req.get("source"), 512, "source")
    if op == "publish":
        kind = req.get("kind")
        require(isinstance(kind, str) and kind in KINDS - {"progress"}, "invalid kind")
        record, version = uuid.uuid4().hex, 1
    else:
        record = string(req.get("record"), 64, "record")
        prior = db.execute(
            "SELECT * FROM event WHERE record=? ORDER BY version DESC LIMIT 1",
            (record,),
        ).fetchone()
        require(
            prior and prior["author"] == owner and prior["kind"] != "progress",
            "not your publication",
        )
        version = number(req.get("expected")) + 1
        require(
            version == prior["version"] + 1 and prior["state"] != "withdrawn",
            "stale or withdrawn publication",
        )
        kind = prior["kind"]
    if op == "withdraw":
        return append(db, record, version, owner, kind, "", source, None, "withdrawn")
    body = string(req.get("text"), 4096, "text")
    state = "proposed" if kind in ("decision", "constraint") else "reported"
    return append(db, record, version, owner, kind, body, source, artifact, state)


def dispatch(
    root, harness, session, req, *, native_progress=None, operator_confirm=False
):
    """Adapters pass trusted session identity separately. A reader supplies neither identity nor write authority."""
    require(
        isinstance(req, dict)
        and type(req.get("protocol")) is int
        and req["protocol"] == VERSION,
        "unsupported project protocol",
    )
    op = req.get("op")
    confirm = operator_confirm and op == "confirm"
    require(isinstance(op, str) and (op in ACTIONS or confirm), "unknown operation")
    keys = ("record", "expected", "source") if confirm else ACTIONS[op]
    require(req.keys() <= {"op", "protocol", *keys}, "unexpected input field")
    if op == "capabilities":
        binding = bool(session and harness)
        storage = "native" if harness in NATIVE else "local"
        return {
            "protocol": VERSION,
            "private_checkpoint": storage if binding else "unavailable",
            "binding": binding,
            "repository_summary": True,
            "linked_worktrees": True,
        }
    public = op in ("summary", "history") or op in READ_LINKS
    actor = None if public or confirm else actor_id(harness, session)
    root = project(root)
    write = not public and op != "self"
    conn = open_store(root, op == "enable", write)
    if conn is None:
        if op in READ_LINKS:
            if op == "worktree_links":
                return {"enabled": False, "links": []}
            raise ValueError("project loop disabled")
        if public or op == "self":
            return (
                {
                    "enabled": False,
                    "scope": "worktree",
                    "entries": [],
                    "next_after": None,
                }
                if public
                else {"enabled": False, "member": None}
            )
        raise ValueError("project loop disabled")
    with contextlib.closing(conn) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        artifact = None
        if op in ("publish", "revise") and req.get("artifact") is not None:
            require(
                db.execute("PRAGMA user_version").fetchone()[0] == VERSION,
                "unknown project schema",
            )
            require(
                db.execute(
                    "SELECT 1 FROM workspace WHERE location=?", (location(root),)
                ).fetchone(),
                "wrong worktree",
            )
            require(
                db.execute("SELECT 1 FROM member WHERE actor=?", (actor,)).fetchone(),
                "join first",
            )
            previous = db.execute(
                "SELECT signature,result FROM receipt WHERE actor=? AND key=?",
                (actor, string(req.get("key"), 120, "idempotency key")),
            ).fetchone()
            if previous:
                require(
                    previous["signature"] == digest(req),
                    "key reused for different contents",
                )
                return json.loads(previous["result"])
            artifact = observation(root, req["artifact"])
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        schema = db.execute("PRAGMA user_version").fetchone()[0]
        if schema == 0 and op == "enable":
            require(
                not db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone(),
                "unrecognized project database",
            )
            for ddl in DDL:
                db.execute(ddl)
            db.execute(
                "INSERT INTO workspace VALUES(?,?)", (uuid.uuid4().hex, location(root))
            )
            db.execute("PRAGMA user_version=1")
            schema = 1
        require(schema == VERSION, "unsupported project database version")
        space = db.execute("SELECT * FROM workspace").fetchone()
        require(
            space and space["location"] == location(root),
            "store belongs to another host or worktree",
        )
        if op == "enable":
            result = {"workspace": space["id"]}
        elif op in READ_LINKS:
            result = read_links(db, root, space, req)
        elif public:
            result = {"enabled": True, "workspace": space["id"], **page(db, req)}
        elif confirm:
            previous = db.execute(
                "SELECT * FROM event WHERE record=? ORDER BY version DESC LIMIT 1",
                (req["record"],),
            ).fetchone()
            require(
                previous
                and previous["state"] == "proposed"
                and previous["version"] == number(req["expected"]),
                "stale or ineligible decision",
            )
            result = append(
                db,
                previous["record"],
                previous["version"] + 1,
                previous["author"],
                previous["kind"],
                previous["body"],
                string(req["source"], 512, "operator confirmation source"),
                previous["artifact"],
                "operator-confirmed",
            )
        else:
            me = db.execute("SELECT * FROM member WHERE actor=?", (actor,)).fetchone()
            if op == "join":
                alias = name(req.get("alias"))
                require(
                    not me or me["alias"] == alias, "already bound under another alias"
                )
                if not me:
                    require(
                        not db.execute(
                            "SELECT 1 FROM member WHERE alias=?", (alias,)
                        ).fetchone(),
                        "alias in use",
                    )
                    db.execute(
                        "INSERT INTO member(id,actor,alias,harness) VALUES(?,?,?,?)",
                        (uuid.uuid4().hex, actor, alias, harness),
                    )
                    me = db.execute(
                        "SELECT * FROM member WHERE actor=?", (actor,)
                    ).fetchone()
            if op in ("self", "join"):
                result = {"enabled": True, "member": member_view(me) if me else None}
            else:
                require(me, "join from this conversation first")
                if op == "refresh":
                    result = operation(
                        db, root, harness, me, req, native_progress, artifact
                    )
                else:
                    key = string(req.get("key"), 120, "idempotency key")
                    sign = digest(req)
                    receipt = db.execute(
                        "SELECT * FROM receipt WHERE actor=? AND key=?", (actor, key)
                    ).fetchone()
                    if receipt:
                        require(
                            receipt["signature"] == sign,
                            "key reused for different contents",
                        )
                        result = json.loads(receipt["result"])
                    else:
                        result = operation(
                            db, root, harness, me, req, native_progress, artifact
                        )
                        db.execute(
                            "INSERT INTO receipt VALUES(?,?,?,?)",
                            (actor, key, sign, json.dumps(result)),
                        )
        db.commit()
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument(
        "--host", choices=("reader", "codex", "opencode"), default="reader"
    )
    parser.add_argument("--confirm", metavar="RECORD")
    parser.add_argument("--version-seen", type=int)
    args = parser.parse_args()
    try:
        host_vars = {
            "codex": "CODEX_THREAD_ID",
            "opencode": "OPENCODE_EXCHANGE_SESSION",
        }
        session = (
            os.environ.get(host_vars[args.host]) if args.host in host_vars else None
        )
        progress = None
        if args.confirm:
            require(
                sys.stdin.isatty() and sys.stdout.isatty(),
                "local operator terminal required",
            )
            root = project(args.root)
            read = {"protocol": 1, "op": "history", "record": args.confirm}
            # Show the exact revision the operator will attest; the write rechecks its version.
            rows = dispatch(root, None, None, read)
            while rows["next_after"]:
                rows = dispatch(root, None, None, {**read, "after": rows["next_after"]})
            current = rows["entries"][-1] if rows["entries"] else None
            require(
                current and current["version"] == args.version_seen,
                "inspect current decision first",
            )
            print(json.dumps(current, ensure_ascii=True))
            require(
                input("Confirm this revision as local operator? [yes] ") == "yes",
                "cancelled",
            )
            req = {
                "protocol": 1,
                "op": "confirm",
                "record": args.confirm,
                "expected": args.version_seen,
                "source": "local operator terminal",
            }
        else:
            raw = sys.stdin.buffer.read(65537)
            require(len(raw) <= 65536, "request too large")
            req = json.loads(raw.decode("utf-8-sig"))
            if (
                isinstance(req, dict)
                and args.host == "opencode"
                and req.get("op") == "refresh"
            ):
                progress = req.pop("native_progress", None)
        data = dispatch(
            args.root,
            args.host,
            session,
            req,
            native_progress=progress,
            operator_confirm=bool(args.confirm),
        )
        print(json.dumps({"ok": True, "data": data}))
        return 0
    except (ValueError, TypeError, OSError, sqlite3.Error, KeyError) as err:
        print(json.dumps({"ok": False, "error": str(err)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
