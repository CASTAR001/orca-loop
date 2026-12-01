# Worktree publications and private checkpoints

Version 1 is implemented in `plugins/codex-sci-loop/scripts/project_loop.py`. It uses Python 3, Git and the standard SQLite module. All operations run against a local filesystem. A first public read is side-effect free. Explicit `enable` creates a separate database in `.ai-loop/project/v1/`. The existing v1 pairwise mailbox and older checkpoints have their own storage. Each checkout has its own publications and membership.

## Native clients

Codex runs `python3 -IB /absolute/path/to/project_loop.py --host codex` in the workspace and passes one JSON request on stdin. On Windows use `py -3 -IB`. The process receives the Codex thread ID from its caller. OpenCode exposes `project_loop` and binds the host tool's session ID. A caller with no verified identity can run the standalone CLI without a host to read public entries. Each request uses protocol 1.

| Operation | Inputs and behavior |
| --- | --- |
| capabilities, enable, join, self | Discover capabilities, enable a worktree, then join under an alias. Self returns only the current caller's membership, task key, sharing policy and generic checkpoint. Native checkpoint contents are read through each client's own tools. |
| publish | Supply kind, text, source, a unique retry key and an optional worktree-relative evidence file. The response includes a record ID and version. |
| summary, history | Read current visible records or the versions of a specific record. Follow next_after using after until the cursor is null. |
| revise, withdraw | Use the original author's binding, record, expected version, source and a fresh key. Revisions also take text and optional evidence. Withdrawn items remain traceable in history. |
| share, refresh | Select fields with fields, expected policy version and a key. No fields are shared by default. Refresh projects an authoritative private checkpoint using the current selection. |
| save | A generic adapter can save short done and next strings with expected private revision and a key. Self can recover them after reopening the same authenticated conversation. |

When a new publication or revision relies on existing decisions, pass a `basis` object mapping those record IDs to the versions you read. A changed or withdrawn dependency rejects the new write in the same transaction.

Bound Codex checkpoints use `.ai-loop/project/v1/checkpoints/<actor>/<task>.json`. A legacy reader can still read its own original named checkpoints. The new mailbox can also project the calling owner’s selected fields.

A retry after commit must reuse its key and original request. A version conflict requires rereading the record. Decisions are proposed on publication. The operator may confirm a displayed version from a local interactive terminal using `--confirm RECORD --version-seen N`. A revised decision requires fresh confirmation. Local filesystem access and the operator's OS account define the trust boundary.

## New harnesses

An adapter provides the worktree path and the session binding from the transport, separately from model arguments. A resumed conversation uses the same binding. New, forked and cleared conversations require independently verified bindings. Prefer native private state when available. With an adapter-supplied stable identity, the fallback keeps a minimal private checkpoint using save/self.

```python
from project_loop import dispatch

def handle(context, arguments):
    return dispatch(context.worktree, "example", context.session_id, arguments)
```

Choose a stable harness name. Do not forward identity, worktree, operator confirmation or raw native checkpoint arguments from the tool input. OpenCode obtains native progress from the completed checkpoint in host history. Field selection and revision checks execute again inside the database transaction.

An adapter without a reliable session identity can configure the two read-only stdio MCP tools using `python3 -IB /absolute/path/to/project_mcp.py --root /absolute/path/to/worktree`. Give each server one explicit root. Its tools expose only project publications and revision history. Private state, the v1 mailbox, raw conversation history and account information are outside the MCP interface.

## Select publications for another Git worktree

In each worktree, enable Loop and join from a native session. Run `worktree_link` with the other checkout's absolute `path` and a new retry `key`. Both selections are required for reading. `worktree_links` reports the peer's workspace ID and whether it is pending, linked or unavailable. Links are direct. An independently cloned repository has a different Git common directory even when its name, remote and commit match.

An author can grant repository visibility to one current, explicitly written publication using `set_visibility` with its `record`, `expected` revision, `scope: "repository"` and a retry `key`. All mutually linked worktrees may read that version, including peers linked later. An unenrolled chat in a linked worktree can run `linked_summary` with the source `workspace` and follow the integer `next_after` cursor. The returned branch and commit describe the source checkout when the author selected that revision. The evidence digest belongs to the recorded source file. Verify the file locally before treating that observation as local evidence.

Local changes, operator confirmation and withdrawal all supersede the selected version. The previous version disappears immediately from linked reads. The author can select a new revision, reduce its scope to `worktree`, or disconnect a peer with `worktree_unlink` and its workspace ID. Local history, checkpoint fields and mailbox messages stay local. Re-select a moved or replaced checkout after confirming its identity.

The standard MCP configuration keeps its original two tools. Add `--linked-worktrees` to the scoped reader to expose `project_loop_worktree_links` and `project_loop_linked_summary`. Both are read-only. Git provides worktree registration and the common directory. Only local Loop databases are written. All linked reads verify identities and access live source data, so an unavailable source cannot supply a fresh summary.
