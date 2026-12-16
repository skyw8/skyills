---
name: claude-connector
description: Control Claude Code (cc) sessions over its stream-json stdio protocol, with no third-party dependencies. Use whenever the user mentions Claude Code or `cc`, asks to run or ask Claude, wants a second opinion or independent implementation work, or needs to start, send to, stream, interrupt, approve, resume, fork, stop, or inspect Claude Code sessions, or keep Claude as an independent second agent.
---

# Claude Code session control

This skill runs Claude Code as an independent agent. It does not call the
Claude API and does not use the Claude Agent SDK. It talks to the `claude`
binary's **stream-json** stdio protocol, so no pip/npm dependency is needed.

## Use this first

This is the default path for any Claude Code (`cc`) operation. Before running
`claude -p ...`, parsing `~/.claude/projects/` transcripts, or inspecting
processes by hand, try `daemon status`, `session list`, `session status`,
`session read`, `events`, and `agents`.

Read-only subcommands — `daemon status`, `session list`, `session status`,
`session read`, `events`, `agents`, `approvals list` — never modify a session
and are safe against a session another agent is driving.

Do not use `send` or `interrupt` on a session another agent is driving: you
would inject into or cancel its live turn.

Sessions started by this daemon can be fully read; sessions outside it are only
*visible* through `agents` (live list), with no control handle and no
transcript access. Do not parse `~/.claude/projects/` as a stable API.

Use the daemon rather than `claude -p "..."`: a one-shot process cannot be
interrupted, approved, resumed, or steered from another tool call.

## Defaults

- Permissions: **disabled** via `--dangerously-skip-permissions`
- Approval: no prompts
- Settings: `user,project,local`, so the existing Claude login, model,
  CLAUDE.md, skills, hooks, and MCP configuration load
- Model: whatever the local Claude settings use; pass `--model` to override

Claude can read and write any path and run any command. Treat it as a
full-access second agent, not a sandbox.

## Architecture

`scripts/claude_session.py` starts a local daemon on first use. The daemon:

- owns one `claude -p --input-format stream-json ...` child per session
- speaks newline-delimited JSON on the child's stdin/stdout
- keeps session/turn state and pending approvals in memory
- writes events to `events.jsonl`
- exposes a token-authenticated localhost socket to the CLI

```text
CLI  -- local socket + JSON commands -->  Python daemon
Python daemon  -- NDJSON over stdin/stdout -->  claude child per session
```

Claude Code is not JSON-RPC here. Messages are objects like
`{"type":"user",...}`, `{"type":"assistant",...}`, `{"type":"result",...}`,
and `control_request` / `control_response` pairs.

State lives in `CLAUDE_CONNECTOR_HOME` or `~/.cache/claude-connector`
(`%LOCALAPPDATA%\claude-connector` on Windows). `daemon.json` contains the
control token and is mode 0600. Do not print or edit it by hand.

## Quick start

```bash
S=<skill-dir>/scripts/claude_session.py

python3 $S daemon start
python3 $S session list

# Start a persistent session (no prompt yet; it gets its Claude ID on first send)
python3 $S session start --cwd "$PWD" --name my-task

# Send the first prompt; stdout is the assistant text
python3 $S send --session <id> 'Implement the fix. Do not commit. Run the tests.'
```

`send` without `--session` creates a new session in the current directory.
Agent text goes to stdout; tool calls, approvals, and usage go to stderr.
`--json` emits raw protocol events.

## Commands

### Daemon

```bash
daemon start|stop|restart|status|logs
```

### Sessions

```bash
session start  [--cwd DIR] [--model M] [--name NAME] [--approval MODE]
               [--permission-mode MODE] [--setting-sources LIST]
               [--effort LEVEL] [--max-turns N] [--max-budget-usd N]
               [--add-dir DIR] [--no-partial]
session list
session status <id>
session read   <id>
session resume <id> [--cwd DIR] [same options]
session fork   <id> [--cwd DIR] [same options]
session stop   <id>
session set-mode  <id> <mode>
session set-model <id> <model>
interrupt <id>
```

`session start` may return a `localId` before Claude emits its first
`system init`. Send the first prompt, then use the canonical `sessionId` from
`session status` or `session list`.

`session fork` uses `--resume <id> --fork-session`; the fork inherits the
conversation from the original.

### Send

```bash
send [PROMPT] [--prompt-file FILE] [--session ID] [--cwd DIR] [--model M]
     [--name NAME] [--approval MODE] [--permission-mode MODE]
     [--setting-sources LIST] [--effort LEVEL] [--max-turns N]
     [--max-budget-usd N] [--add-dir DIR] [--no-partial]
     [--timeout SECONDS] [--no-wait]
```

- One active turn per session. A second send is queued and starts after the
  current turn's `result`.
- `send` streams text deltas by default. `--quiet` prints only the final text.
- `--no-wait` returns immediately after writing the prompt.
- `--timeout` returns exit 124 but leaves the turn running.

### Approvals

```bash
approvals list [--session ID]
approvals respond <request-id> --session ID --decision accept
approvals respond <request-id> --session ID --decision decline --message "why"
approvals respond <request-id> --session ID --decision accept --updated-input '{"file_path":"...","content":"..."}'
```

`--approval ask` starts Claude in `manual` mode and leaves `can_use_tool`
requests pending. `--approval accept|acceptForSession|decline|cancel`
auto-responds. The default is `bypass`: no approval requests.

### Events

```bash
events [--session ID] [--after SEQ] [--limit N] [--follow]
```

The event log contains session start/init/exit, turn start/completion,
assistant messages, approval requests/resolutions, and queued turns. It is a
local file, so `events` works even when the daemon is not running. `--follow`
starts at the current end unless `--after` is given.

### Active sessions on this machine

```bash
agents [--all] [--cwd DIR]
```

This runs `claude agents --json` and shows live sessions, including Claude Code
sessions not started by this daemon. It is a visibility interface, not a
control interface: sessions outside this daemon have no control handle here.

### Raw control request

```bash
control <session> get_context_usage
control <session> mcp_status
control <session> set_permission_mode --params '{"mode":"acceptEdits"}'
```

Useful subtypes: `interrupt`, `set_permission_mode`, `set_model`,
`rewind_files`, `get_context_usage`, `mcp_status`, `mcp_reconnect`,
`mcp_toggle`, `stop_task`.

## Permissions and settings

- Default: `--dangerously-skip-permissions`, no approval prompts.
- Explicit safe modes: `--permission-mode read-only` is not a Claude CLI mode;
  use `manual`, `default`, `acceptEdits`, `plan`, `dontAsk`, `auto`, or
  `bypassPermissions`.
- `--approval ask` without an explicit `--permission-mode` switches to
  `manual`.
- `--setting-sources user,project,local` is the default. Without user
  settings, the local Claude login and model are not visible, so keep it
  unless you deliberately provide an API key or a different configuration.
- `--bare` is not used: it discards the local subscription login and requires
  `ANTHROPIC_API_KEY`.

## Supported and not supported

Supported for sessions started or resumed by this daemon:

- start, multi-turn, token streaming, tool events
- interrupt, stop, resume, whole-session fork
- approvals (allow/deny, optional updated input)
- runtime permission-mode and model changes
- context usage / MCP status through `control`
- active session visibility through `agents`

Not provided:

- listing **all historical** Claude sessions
- reading or searching transcripts of sessions this daemon did not start
- rename, tag, archive, or per-session delete
- fork at an arbitrary message (whole-session fork only)
- true mid-turn steer (queue the next message or interrupt and resend)
- cross-machine control

Claude's transcript files under `~/.claude/projects/` are an internal format
and change between versions. Do not parse them as a stable API. If historical
listing is required, use the Claude Agent SDK's `list_sessions` separately.

## Operating rules

- Claude uses its own login (`~/.claude`), not the caller's provider
  credentials. Check with `claude auth status`.
- It reads the repository's `CLAUDE.md` and local settings. Put the full task,
  paths, constraints, and verification commands in the prompt.
- In write tasks, inspect `git diff` and run tests yourself. Claude's final
  message is a claim, not verification.
- Do not let Claude commit, push, or change credentials unless asked.
- One active turn per session. Use `interrupt` for corrections, then send a
  new prompt.
- The daemon is shared across callers. Do not start a second daemon for the
  same `CLAUDE_CONNECTOR_HOME`.
- `daemon stop` stops all sessions owned by the daemon. `daemon restart`
  interrupts active turns.

## Troubleshooting

| Symptom | Action |
| --- | --- |
| `daemon is not running` | `daemon start` (or rerun the command) |
| `session is not running` | `session resume <id>` or send without `--session` |
| approval never arrives | check `approval` and `session status`; ensure `--approval ask` was used at start |
| `Not logged in` | `claude auth status`; run `claude` once to log in |
| no canonical ID after `session start` | expected until the first prompt; use `localId` |
| turn timed out | use `session status`; the turn may still be running |
| stale daemon after code changes | `daemon restart` |
| history not visible after restart | in-memory turns are gone; only the event log remains |

Requires Python 3.9+ and the `claude` binary on `PATH` or `CLAUDE_BIN`.
Tested with Claude Code 2.1.304 on Linux.
