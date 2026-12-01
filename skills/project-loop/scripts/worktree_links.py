"""Mutually selected Git worktrees. Every write stays in the caller's worktree."""

import contextlib
import json
import os
import re
import sqlite3
from pathlib import Path

from exchange import digest, git_query, require, string
from project_store import VERSION, location, open_store

READ_LINKS = {"worktree_links", "linked_summary"}
LINK_ACTIONS = {
    "worktree_link": ("path", "key"),
    "worktree_unlink": ("workspace", "key"),
    "worktree_links": (),
    "linked_summary": ("workspace", "after"),
    "set_visibility": ("record", "expected", "scope", "key"),
}


def git_worktrees(root):
    raw = git_query(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    common = Path(os.fsdecode(raw).removesuffix("\n").removesuffix("\r")).resolve(
        strict=True
    )
    info = common.stat()
    identity = digest([location(common), info.st_dev, info.st_ino])
    listing = git_query(root, "worktree", "list", "--porcelain", "-z")
    trees = {}
    for block in listing.split(b"\0\0"):
        fields = dict(line.partition(b" ")[::2] for line in block.split(b"\0") if line)
        if b"worktree" not in fields or b"HEAD" not in fields or b"prunable" in fields:
            continue
        path = Path(os.fsdecode(fields[b"worktree"])).resolve()
        trees[path] = {
            "branch": os.fsdecode(fields.get(b"branch", b"")).removeprefix(
                "refs/heads/"
            )
            or None,
            "commit": fields[b"HEAD"].decode("ascii"),
        }
    require(root in trees, "not a registered Git worktree")
    return identity, trees


def installed(db):
    return (
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='worktree_peer'"
        ).fetchone()
        is not None
    )


def ensure_tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS worktree_peer(
        workspace TEXT PRIMARY KEY, path TEXT NOT NULL UNIQUE, repository TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS repository_record(
        record TEXT PRIMARY KEY, version INTEGER NOT NULL, branch TEXT, commit_id TEXT NOT NULL, repository TEXT NOT NULL)""")


def workspace_id(value):
    require(
        isinstance(value, str) and re.fullmatch("[0-9a-f]{32}", value),
        "invalid workspace ID",
    )
    return value


@contextlib.contextmanager
def peer_reader(path, repo):
    # Validate the peer using Git at its own location as well as the caller's listing.
    require(git_worktrees(path)[0] == repo, "peer belongs to another repository")
    conn = open_store(path, False, False)
    require(conn is not None, "enable Loop in both worktrees first")
    with contextlib.closing(conn) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        require(
            db.execute("PRAGMA user_version").fetchone()[0] == VERSION,
            "unsupported peer database",
        )
        row = db.execute(
            "SELECT id FROM workspace WHERE location=?", (location(path),)
        ).fetchone()
        require(row, "peer workspace moved or was replaced")
        yield db, row["id"]


def write_link(db, root, member, req):
    ensure_tables(db)
    op = req["op"]
    if op == "worktree_unlink":
        peer = workspace_id(req.get("workspace"))
        db.execute("DELETE FROM worktree_peer WHERE workspace=?", (peer,))
        return {"workspace": peer, "selected": False}
    if op == "worktree_link":
        path = Path(string(req.get("path"), 4096, "absolute peer worktree"))
        require(path.is_absolute(), "peer path must be absolute")
        path = path.resolve(strict=True)
        repo, trees = git_worktrees(root)
        require(
            path != root and path in trees,
            "select another registered worktree of the same repository",
        )
        with peer_reader(path, repo) as (_, peer):
            # Replacing a checkout at the same path requires a fresh selection on both ends.
            db.execute(
                "DELETE FROM worktree_peer WHERE path=? OR workspace=?",
                (str(path), peer),
            )
            db.execute(
                "INSERT INTO worktree_peer VALUES(?,?,?)", (peer, str(path), repo)
            )
        return {"workspace": peer, "selected": True}
    record = string(req.get("record"), 64, "record")
    event = db.execute(
        "SELECT author,version,state,kind FROM event WHERE record=? ORDER BY version DESC LIMIT 1",
        (record,),
    ).fetchone()
    require(
        event and event["author"] == member["id"] and event["kind"] != "progress",
        "select your own explicit publication",
    )
    require(
        type(req.get("expected")) is int and event["version"] == req["expected"],
        "stale publication version",
    )
    scope = req.get("scope")
    require(scope in ("worktree", "repository"), "invalid scope")
    if scope == "worktree":
        db.execute("DELETE FROM repository_record WHERE record=?", (record,))
    else:
        require(event["state"] != "withdrawn", "publication withdrawn")
        repo, trees = git_worktrees(root)
        head = trees[root]
        db.execute(
            """INSERT OR REPLACE INTO repository_record(record,version,branch,commit_id,repository)
                      VALUES(?,?,?,?,?)""",
            (record, event["version"], head["branch"], head["commit"], repo),
        )
    return {"record": record, "version": event["version"], "scope": scope}


def reciprocal(db, local_workspace, root, repo):
    return (
        installed(db)
        and db.execute(
            "SELECT 1 FROM worktree_peer WHERE workspace=? AND path=? AND repository=?",
            (local_workspace, str(root), repo),
        ).fetchone()
        is not None
    )


def published_page(db, repo, after):
    require(type(after) is int and 0 <= after < 2**63 - 1, "invalid cursor")
    rows = db.execute(
        """
        SELECT e.seq,e.record,e.version,m.alias AS author,m.harness,e.kind,e.body AS text,
               e.source,e.artifact,e.state,e.at,p.branch AS source_branch,p.commit_id AS source_commit
        FROM repository_record p JOIN event e ON e.record=p.record AND e.version=p.version
        JOIN member m ON m.id=e.author
        WHERE p.repository=? AND e.seq>? AND e.state!='withdrawn'
          AND NOT EXISTS(SELECT 1 FROM event n WHERE n.record=e.record AND n.version>e.version)
        ORDER BY e.seq LIMIT 33""",
        (repo, after),
    ).fetchall()
    entries = [dict(r) for r in rows[:32]]
    for entry in entries:
        if entry["artifact"]:
            entry["artifact"] = json.loads(entry["artifact"])
            entry["artifact"]["verification"] = "source-worktree-only"
    return {
        "entries": entries,
        "next_after": entries[-1]["seq"] if len(rows) > 32 else None,
    }


def read_links(db, root, space, req):
    listing = req["op"] == "worktree_links"
    if not listing:
        requested = workspace_id(req.get("workspace"))
    rows = []
    if installed(db):
        rows = (
            db.execute("SELECT * FROM worktree_peer ORDER BY path")
            if listing
            else db.execute(
                "SELECT * FROM worktree_peer WHERE workspace=?", (requested,)
            )
        ).fetchall()
    if not rows:
        require(listing, "workspace not linked")
        return {"enabled": True, "links": []}
    repo, trees = git_worktrees(root)
    links = []
    for peer in rows:
        path = Path(peer["path"])
        try:
            require(
                peer["repository"] == repo and path in trees and path != root,
                "peer moved or no longer registered",
            )
            with peer_reader(path, repo) as (other, actual):
                require(actual == peer["workspace"], "peer identity changed")
                linked = reciprocal(other, space["id"], root, repo)
                if not listing:
                    require(linked, "both worktrees must select one another")
                    return {
                        "scope": "repository",
                        "workspace": actual,
                        "worktree": str(path),
                        **published_page(other, repo, req.get("after", 0)),
                    }
                state = "linked" if linked else "pending"
        except (OSError, ValueError, sqlite3.Error):
            if not listing:
                raise
            state = "unavailable"
        links.append(
            {"workspace": peer["workspace"], "worktree": str(path), "state": state}
        )
    return {"enabled": True, "links": links}
