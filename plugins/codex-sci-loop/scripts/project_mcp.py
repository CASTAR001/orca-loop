"""Read the published Loop summary of one configured worktree over MCP stdio."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from project_loop import dispatch, project

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
TOOLS = [
    {
        "name": "project_loop_summary",
        "description": "Read current published worktree records.",
        "inputSchema": {
            "type": "object",
            "properties": {"after": {"type": "integer", "minimum": 0}},
            "additionalProperties": False,
        },
    },
    {
        "name": "project_loop_history",
        "description": "Read revisions of one published record.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "record": {"type": "string"},
                "after": {"type": "integer", "minimum": 0},
            },
            "required": ["record"],
            "additionalProperties": False,
        },
    },
]


LINK_TOOLS = [
    {
        "name": "project_loop_worktree_links",
        "description": "List the configured worktree's explicit links.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "project_loop_linked_summary",
        "description": "Read selected current records from a mutually linked worktree.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace": {"type": "string"},
                "after": {"type": "integer", "minimum": 0},
            },
            "required": ["workspace"],
            "additionalProperties": False,
        },
    },
]


def serve(root, stream, output, linked_worktrees=False):
    tools = TOOLS + LINK_TOOLS if linked_worktrees else TOOLS
    schema = {tool["name"]: tool["inputSchema"] for tool in tools}
    ready = False
    initialized = False
    while line := stream.readline(65537):
        ident = None
        try:
            if len(line) > 65536:
                while line and not line.endswith(b"\n"):
                    line = stream.readline(65537)
                raise ValueError("request too large")
            msg = json.loads(line)
            if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
                raise ValueError("invalid JSON-RPC request")
            ident = msg.get("id")
            method = msg.get("method")
            params = msg.get("params", {})
            if ident is None:
                if method == "notifications/initialized" and initialized:
                    ready = True
                continue
            if method == "initialize" and not initialized:
                version = params.get("protocolVersion")
                initialized = True
                result = {
                    "protocolVersion": version if version in VERSIONS else VERSIONS[0],
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "project-loop-reader", "version": "1.0.0"},
                }
            elif method == "ping":
                result = {}
            elif not ready:
                raise ValueError("initialization required")
            elif method == "tools/list":
                result = {"tools": tools}
            elif method == "tools/call":
                name = params.get("name")
                args = params.get("arguments", {})
                if (
                    name not in schema
                    or not isinstance(args, dict)
                    or args.keys() - schema[name]["properties"].keys()
                ):
                    raise ValueError("unknown tool or argument")
                op = name.removeprefix("project_loop_")
                try:
                    data = dispatch(root, None, None, {**args, "op": op, "protocol": 1})
                    result = {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(data, ensure_ascii=False),
                            }
                        ]
                    }
                except (ValueError, OSError, sqlite3.Error) as exc:
                    result = {
                        "isError": True,
                        "content": [{"type": "text", "text": str(exc)}],
                    }
            else:
                response = {"error": {"code": -32601, "message": "unknown method"}}
                print(
                    json.dumps({"jsonrpc": "2.0", "id": ident, **response}),
                    file=output,
                    flush=True,
                )
                continue
            response = {"result": result}
        except (ValueError, TypeError, AttributeError) as exc:
            response = {"error": {"code": -32602, "message": str(exc)}}
        print(
            json.dumps({"jsonrpc": "2.0", "id": ident, **response}),
            file=output,
            flush=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        required=True,
        type=Path,
        help="explicit absolute workspace on this host",
    )
    parser.add_argument(
        "--linked-worktrees",
        action="store_true",
        help="also expose selected repository records from mutually linked worktrees",
    )
    options = parser.parse_args()
    directory = options.root
    if not directory.is_absolute():
        parser.error("--root must be absolute")
    serve(project(directory), sys.stdin.buffer, sys.stdout, options.linked_worktrees)
