#!/usr/bin/env python3
"""Control Claude Code sessions through its stream-json stdio protocol.

The CLI auto-starts a local daemon. The daemon owns one `claude -p
--input-format stream-json` child per active session and speaks the NDJSON
control protocol with it. No SDK package is required.
"""

import argparse
import json
import os
import queue
import secrets
import shutil
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

VERSION = "0.1.0"
STATE_VERSION = 1
DEFAULT_TIMEOUT = 180
MAX_LINE = 16 * 1024 * 1024
CONTROL_TIMEOUT = 30


class ClaudeError(RuntimeError):
    def __init__(self, message):
        super().__init__(message)
        self.message = message


def iso_now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def compact(value, limit=260):
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "..."


def state_home(value=None):
    if value:
        return Path(value).expanduser()
    if os.environ.get("CLAUDE_CONNECTOR_HOME"):
        return Path(os.environ["CLAUDE_CONNECTOR_HOME"]).expanduser()
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "claude-connector"
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "claude-connector"


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def write_json(path, value, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp." + secrets.token_hex(4))
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.chmod(temp, mode)
    os.replace(temp, path)


def secure_file(path):
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def pid_alive(pid):
    if not pid:
        return False
    try:
        if os.name == "nt":
            import ctypes

            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
            if not handle:
                return False
            ctypes.windll.kernel32.CloseHandle(handle)
            return True
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError):
        return False


def claude_version(claude_bin):
    try:
        proc = subprocess.run(
            [claude_bin, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
        return (proc.stdout or proc.stderr or "").strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def resolve_claude(claude_bin=None):
    return claude_bin or os.environ.get("CLAUDE_BIN") or shutil.which("claude") or "claude"


def find_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def request_line(payload):
    return (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


class EventLog:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self._repair()
        self.seq = self._last_seq()
        self.handle = open(self.path, "a", encoding="utf-8", buffering=1)
        secure_file(self.path)

    def _repair(self):
        try:
            if self.path.exists() and self.path.stat().st_size:
                with open(self.path, "rb+") as handle:
                    handle.seek(-1, os.SEEK_END)
                    if handle.read(1) != b"\n":
                        handle.write(b"\n")
        except OSError:
            pass

    def _last_seq(self):
        try:
            with open(self.path, "rb") as handle:
                handle.seek(0, os.SEEK_END)
                end = handle.tell()
                if not end:
                    return 0
                handle.seek(max(0, end - 8192))
                lines = handle.read().splitlines()
            for line in reversed(lines):
                try:
                    value = json.loads(line)
                except ValueError:
                    continue
                seq = value.get("seq")
                if isinstance(seq, int):
                    return seq
        except OSError:
            pass
        return 0

    def append(self, event_type, session_id, data):
        with self.lock:
            self.seq += 1
            record = {
                "seq": self.seq,
                "ts": iso_now(),
                "type": event_type,
                "sessionId": session_id,
                "data": data,
            }
            self.handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            self.handle.flush()
            return record

    def close(self):
        try:
            self.handle.close()
        except OSError:
            pass


class Subscriber:
    def __init__(self):
        self.queue = queue.Queue()
        self.closed = False

    def put(self, event):
        if not self.closed:
            self.queue.put(event)

    def close(self):
        self.closed = True
        self.queue.put(None)

    def get(self, timeout):
        return self.queue.get(timeout=timeout)


class Turn:
    def __init__(self, prompt):
        self.id = str(uuid.uuid4())
        self.prompt = prompt
        self.status = "running"
        self.text = ""
        self.tools = []
        self.tool_results = []
        self.result = None
        self.error = None
        self.terminal_reason = None
        self.cost_usd = None
        self.usage = None
        self.started_at = iso_now()
        self.finished_at = None
        self.subscribers = []
        self.delta_seen = False

    def add_text(self, text):
        if text:
            self.text += text

    def add_tool(self, block):
        self.tools.append(
            {
                "id": block.get("id"),
                "name": block.get("name"),
                "input": block.get("input"),
            }
        )

    def summary(self):
        return {
            "id": self.id,
            "prompt": self.prompt,
            "status": self.status,
            "text": self.text,
            "tools": self.tools,
            "toolResults": self.tool_results,
            "result": self.result,
            "error": self.error,
            "terminalReason": self.terminal_reason,
            "costUsd": self.cost_usd,
            "usage": self.usage,
            "startedAt": self.started_at,
            "finishedAt": self.finished_at,
        }


class PromptRequest:
    def __init__(self, prompt, subscriber):
        self.prompt = prompt
        self.subscriber = subscriber


class Session:
    def __init__(self, daemon, cwd, model=None, name=None, permission_mode="bypassPermissions",
                 approval="bypass", setting_sources=None, resume=None, fork=False,
                 resume_at=None, session_id=None, effort=None, max_turns=None,
                 max_budget_usd=None, add_dirs=None, include_partial=True,
                 claude_bin=None):
        self.daemon = daemon
        self.local_id = str(uuid.uuid4())
        self.session_id = session_id
        self.cwd = str(Path(cwd).expanduser().resolve())
        self.requested_model = model
        self.model = model
        self.name = name
        self.permission_mode = permission_mode
        self.approval = approval
        self.setting_sources = setting_sources
        self.resume = resume
        self.fork = fork
        self.resume_at = resume_at
        self.effort = effort
        self.max_turns = max_turns
        self.max_budget_usd = max_budget_usd
        self.add_dirs = add_dirs or []
        self.include_partial = include_partial
        self.claude_bin = claude_bin or daemon.claude_bin
        self.proc = None
        self.stdin = None
        self.status = "new"
        self.started_at = iso_now()
        self.last_activity = self.started_at
        self.ready = threading.Event()
        self.write_lock = threading.Lock()
        self.lock = threading.RLock()
        self.active_turn = None
        self.queued = []
        self.pending = {}
        self.pending_control = {}
        self.turns = []
        self.stopping = False
        self.exited = threading.Event()
        self.log_dir = daemon.home / "sessions" / self.local_id
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.stderr_path = self.log_dir / "stderr.log"
        self.stderr_handle = open(self.stderr_path, "ab", buffering=0)
        secure_file(self.stderr_path)
        self.command = []

    # ---------- process ----------

    def build_command(self):
        cmd = [
            self.claude_bin,
            "-p",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--verbose",
            "--permission-prompt-tool",
            "stdio",
        ]
        if self.include_partial:
            cmd.append("--include-partial-messages")
        if self.setting_sources:
            cmd.extend(["--setting-sources", ",".join(self.setting_sources)])
        if self.permission_mode == "bypassPermissions":
            cmd.append("--dangerously-skip-permissions")
        elif self.permission_mode:
            cmd.extend(["--permission-mode", self.permission_mode])
        if self.model:
            cmd.extend(["--model", self.model])
        if self.effort:
            cmd.extend(["--effort", self.effort])
        if self.name:
            cmd.extend(["--name", self.name])
        if self.resume:
            cmd.append("--resume=" + self.resume)
        if self.fork:
            cmd.append("--fork-session")
        if self.resume_at:
            cmd.append("--resume-session-at=" + self.resume_at)
        if self.session_id and not self.resume:
            cmd.extend(["--session-id", self.session_id])
        if self.max_turns:
            cmd.extend(["--max-turns", str(self.max_turns)])
        if self.max_budget_usd is not None:
            cmd.extend(["--max-budget-usd", str(self.max_budget_usd)])
        for directory in self.add_dirs:
            cmd.extend(["--add-dir", str(Path(directory).expanduser().resolve())])
        return cmd

    def start(self):
        self.command = self.build_command()
        env = os.environ.copy()
        env.setdefault("CLAUDE_CODE_ENTRYPOINT", "claude-connector")
        kwargs = {}
        if os.name != "nt":
            kwargs["start_new_session"] = True
        try:
            self.proc = subprocess.Popen(
                self.command,
                cwd=self.cwd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                **kwargs
            )
        except OSError as error:
            self.status = "error"
            raise ClaudeError("cannot start claude: %s" % error)
        self.stdin = self.proc.stdin
        self.status = "starting"
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()
        self.ready.wait(2.0)
        if self.proc.poll() is not None:
            self.stop()
            raise ClaudeError("Claude session exited during startup: %s" % compact(self._stderr_tail()))
        if self.status == "error":
            self.stop()
            raise ClaudeError("Claude session failed to initialize: %s" % compact(self._stderr_tail()))
        if self.session_id is None:
            self.status = "idle"
            self.daemon.log("session %s is waiting for its first prompt" % self.local_id)
        self.daemon.register_session(self)
        self.daemon.emit("session.started", self.session_id or self.local_id, self.to_dict())
        return self

    def _stderr_tail(self):
        try:
            text = self.stderr_path.read_text(encoding="utf-8", errors="replace")
            return "\n".join(text.splitlines()[-8:])
        except OSError:
            return ""

    def _read_stderr(self):
        try:
            for line in self.proc.stderr:
                self.stderr_handle.write(line.encode("utf-8", "replace"))
                self.stderr_handle.flush()
        except Exception:
            pass

    def _read_stdout(self):
        try:
            for line in self.proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    self.daemon.log("non-json stdout: " + compact(line))
                    continue
                try:
                    self._handle_message(message)
                except Exception as error:
                    self.daemon.log("message handler error: %s: %s" % (type(error).__name__, error))
        except Exception as error:
            self.daemon.log("stdout reader error: %s" % error)
        finally:
            self._on_exit()

    def _handle_message(self, message):
        kind = message.get("type")
        if kind == "system":
            if message.get("subtype") == "init":
                self._handle_init(message)
            return
        if kind == "stream_event":
            self._handle_stream_event(message)
            return
        if kind == "assistant":
            self._handle_assistant(message)
            return
        if kind == "user":
            self._handle_user(message)
            return
        if kind == "result":
            self._handle_result(message)
            return
        if kind == "control_request":
            self._handle_control_request(message)
            return
        if kind == "control_response":
            self._handle_control_response(message)
            return
        if kind == "keep_alive":
            return
        self.daemon.emit("event", self.session_id, {"type": kind, "message": message})

    def _handle_init(self, message):
        new_id = message.get("session_id")
        with self.lock:
            if new_id:
                self.session_id = new_id
            if message.get("model"):
                self.model = message.get("model")
            if message.get("cwd"):
                self.cwd = message.get("cwd")
            if message.get("permissionMode"):
                self.permission_mode = message.get("permissionMode")
            self.status = "idle" if self.status in ("new", "starting") else self.status
            self.last_activity = iso_now()
        self.daemon.register_session(self)
        self.daemon.emit("session.init", self.session_id, {
            "sessionId": self.session_id,
            "cwd": self.cwd,
            "model": self.model,
            "permissionMode": self.permission_mode,
            "tools": message.get("tools") or [],
            "claudeVersion": message.get("claude_code_version"),
        })
        self.ready.set()

    def _handle_stream_event(self, message):
        event = message.get("event") or {}
        if event.get("type") == "content_block_delta":
            delta = event.get("delta") or {}
            if delta.get("type") == "text_delta":
                text = delta.get("text") or ""
                if text:
                    with self.lock:
                        if self.active_turn:
                            self.active_turn.delta_seen = True
                            self.active_turn.add_text(text)
                    self._emit_turn({"type": "delta", "text": text})

    def _content_text(self, content):
        if isinstance(content, str):
            return content
        if not isinstance(content, list):
            return ""
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text") or "")
        return "".join(parts)

    def _handle_assistant(self, message):
        body = message.get("message") or {}
        blocks = body.get("content") or []
        if isinstance(blocks, str):
            blocks = [{"type": "text", "text": blocks}]
        with self.lock:
            turn = self.active_turn
            for block in blocks:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text":
                    text = block.get("text") or ""
                    if turn and not turn.delta_seen:
                        turn.add_text(text)
                    self._emit_turn({"type": "message", "text": text})
                elif block.get("type") == "tool_use":
                    if turn:
                        turn.add_tool(block)
                    self._emit_turn({
                        "type": "tool",
                        "id": block.get("id"),
                        "name": block.get("name"),
                        "input": block.get("input"),
                    })
            if body.get("error"):
                error = body.get("error")
                if turn:
                    turn.error = str(error)
                self._emit_turn({"type": "error", "error": str(error)})
        if body.get("content"):
            self.daemon.emit("assistant.message", self.session_id, {
                "text": self._content_text(body.get("content")),
                "uuid": message.get("uuid"),
            })

    def _handle_user(self, message):
        body = message.get("message") or {}
        blocks = body.get("content") or []
        if isinstance(blocks, str):
            return
        with self.lock:
            turn = self.active_turn
            for block in blocks:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    result = {
                        "toolUseId": block.get("tool_use_id"),
                        "isError": block.get("is_error", False),
                        "content": block.get("content"),
                    }
                    if turn:
                        turn.tool_results.append(result)
                    self._emit_turn({"type": "tool_result", "toolResult": result})

    def _handle_result(self, message):
        with self.lock:
            turn = self.active_turn
            if turn:
                turn.result = message.get("result")
                turn.cost_usd = message.get("total_cost_usd")
                turn.usage = message.get("usage")
                turn.terminal_reason = message.get("terminal_reason")
                turn.error = str(message.get("result") or "") if message.get("is_error") else None
                if message.get("terminal_reason") in ("aborted_streaming", "aborted_tools"):
                    turn.status = "interrupted"
                elif message.get("is_error"):
                    turn.status = "error"
                else:
                    turn.status = "completed"
                turn.finished_at = iso_now()
                self.turns.append(turn)
                self.active_turn = None
                self.status = "idle" if not self.pending else "waiting_approval"
                self.last_activity = iso_now()
            self.daemon.emit("turn.completed", self.session_id, {
                "turn": turn.summary() if turn else None,
                "isError": bool(message.get("is_error")),
                "terminalReason": message.get("terminal_reason"),
            })
            if turn:
                self._emit_turn({"type": "result", "sessionId": self.session_id, "turn": turn.summary(), "status": turn.status}, turn)
                for subscriber in list(turn.subscribers):
                    subscriber.close()
                turn.subscribers = []
                self._start_next_locked()
        self.ready.set()

    def _handle_control_request(self, message):
        request_id = message.get("request_id")
        request = message.get("request") or {}
        subtype = request.get("subtype")
        record = {
            "requestId": request_id,
            "subtype": subtype,
            "sessionId": self.session_id,
            "request": request,
            "createdAt": iso_now(),
        }
        with self.lock:
            self.pending[request_id] = record
            if subtype == "can_use_tool":
                self.status = "waiting_approval"
        event_type = "approval" if subtype == "can_use_tool" else "control_request"
        self.daemon.emit(event_type, self.session_id, record)
        self._emit_turn({"type": event_type, "request": record})
        if subtype == "can_use_tool" and self.approval in ("accept", "acceptForSession"):
            try:
                self.respond(request_id, self.approval, None, None)
            except Exception as error:
                self.daemon.log("auto approval failed: %s" % error)
        elif subtype == "can_use_tool" and self.approval in ("decline", "cancel"):
            try:
                self.respond(request_id, self.approval, None, "auto-denied")
            except Exception as error:
                self.daemon.log("auto denial failed: %s" % error)

    def _handle_control_response(self, message):
        response = message.get("response") or {}
        request_id = response.get("request_id")
        waiter = None
        with self.lock:
            waiter = self.pending_control.pop(request_id, None)
        if waiter:
            if response.get("subtype") == "error":
                waiter["error"] = str(response.get("error") or "control request failed")
            else:
                waiter["result"] = response.get("response")
            waiter["event"].set()
        self.daemon.emit("control.response", self.session_id, {"requestId": request_id, "response": response})

    def _on_exit(self):
        active = None
        with self.lock:
            active = self.active_turn
            self.exited.set()
            self.ready.set()
            if self.stopping:
                self.status = "stopped"
            else:
                self.status = "stopped" if self.proc and self.proc.returncode == 0 else "error"
            if active:
                active.status = "error" if not self.stopping else "stopped"
                active.error = "Claude process exited"
                active.finished_at = iso_now()
                self.turns.append(active)
                self.active_turn = None
            for waiter in list(self.pending_control.values()):
                waiter["error"] = "Claude process exited"
                waiter["event"].set()
            self.pending_control.clear()
            self.pending.clear()
        if active:
            self._emit_turn({"type": "result", "sessionId": self.session_id, "turn": active.summary(), "status": active.status}, active)
            for subscriber in list(active.subscribers):
                subscriber.close()
            active.subscribers = []
        self.daemon.emit("session.exit", self.session_id or self.local_id, {
            "sessionId": self.session_id,
            "localId": self.local_id,
            "status": self.status,
            "returncode": self.proc.returncode if self.proc else None,
        })

    # ---------- turn ----------

    def submit(self, prompt, subscriber):
        with self.lock:
            if self.status in ("stopped", "error") or self.proc is None or self.proc.poll() is not None:
                raise ClaudeError("session is not running")
            if self.active_turn is not None or self.queued:
                self.queued.append(PromptRequest(prompt, subscriber))
                if subscriber:
                    subscriber.put({"type": "queued", "position": len(self.queued)})
                self.daemon.emit("turn.queued", self.session_id, {"position": len(self.queued), "prompt": prompt})
                return True
            self._start_prompt_locked(prompt, subscriber)
            return False

    def _start_next_locked(self):
        if self.active_turn is not None or not self.queued:
            return
        request = self.queued.pop(0)
        try:
            self._start_prompt_locked(request.prompt, request.subscriber)
        except Exception as error:
            if request.subscriber:
                request.subscriber.put({"type": "error", "error": str(error)})
                request.subscriber.close()

    def _start_prompt_locked(self, prompt, subscriber):
        turn = Turn(prompt)
        if subscriber:
            turn.subscribers.append(subscriber)
        self.active_turn = turn
        self.status = "busy"
        self.last_activity = iso_now()
        self.daemon.emit("turn.started", self.session_id, {"turnId": turn.id, "prompt": prompt})
        message = {
            "type": "user",
            "message": {"role": "user", "content": prompt},
            "parent_tool_use_id": None,
        }
        try:
            self.write(message)
        except Exception as error:
            self.active_turn = None
            self.status = "error"
            turn.status = "error"
            turn.error = str(error)
            turn.finished_at = iso_now()
            self.turns.append(turn)
            if subscriber:
                subscriber.put({"type": "error", "error": str(error)})
                subscriber.close()
            raise

    def write(self, message):
        if self.stdin is None:
            raise ClaudeError("session stdin is closed")
        data = json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n"
        with self.write_lock:
            try:
                self.stdin.write(data)
                self.stdin.flush()
            except (BrokenPipeError, OSError) as error:
                raise ClaudeError("cannot write to Claude: %s" % error)

    def _emit_turn(self, event, turn=None):
        with self.lock:
            turn = turn or self.active_turn
            subscribers = list(turn.subscribers) if turn else []
        for subscriber in subscribers:
            subscriber.put(event)

    # ---------- control / approvals ----------

    def control(self, subtype, params=None, timeout=CONTROL_TIMEOUT):
        if self.proc is None or self.proc.poll() is not None:
            raise ClaudeError("session is not running")
        request_id = "req_" + uuid.uuid4().hex[:16]
        waiter = {"event": threading.Event(), "result": None, "error": None}
        self.pending_control[request_id] = waiter
        request = {"subtype": subtype}
        if params:
            request.update(params)
        self.write({"type": "control_request", "request_id": request_id, "request": request})
        if not waiter["event"].wait(timeout):
            self.pending_control.pop(request_id, None)
            raise ClaudeError("timed out waiting for control response: %s" % subtype)
        if waiter["error"]:
            raise ClaudeError(waiter["error"])
        return waiter["result"]

    def interrupt(self):
        with self.lock:
            if self.active_turn is None:
                raise ClaudeError("no active turn")
        result = self.control("interrupt")
        return result

    def set_permission_mode(self, mode):
        result = self.control("set_permission_mode", {"mode": mode})
        self.permission_mode = mode
        self.daemon.emit("session.settings", self.session_id, {"permissionMode": mode})
        return result

    def set_model(self, model):
        result = self.control("set_model", {"model": model})
        self.model = model
        self.daemon.emit("session.settings", self.session_id, {"model": model})
        return result

    def respond(self, request_id, decision, updated_input=None, message=None, result_value=None):
        with self.lock:
            record = self.pending.get(request_id)
            if not record:
                raise ClaudeError("unknown approval request: %s" % request_id)
            request = record.get("request") or {}
            subtype = record.get("subtype")
        if decision == "accept" or decision == "acceptForSession":
            if subtype == "can_use_tool":
                body = {
                    "behavior": "allow",
                    "updatedInput": updated_input if updated_input is not None else request.get("input"),
                }
            else:
                body = result_value if result_value is not None else {"behavior": "allow"}
        elif decision in ("decline", "cancel"):
            body = {
                "behavior": "deny",
                "message": message or ("User denied" if decision == "decline" else "User cancelled"),
            }
        else:
            body = result_value if result_value is not None else {"decision": decision}
        self.write({
            "type": "control_response",
            "response": {
                "subtype": "success",
                "request_id": request_id,
                "response": body,
            },
        })
        with self.lock:
            self.pending.pop(request_id, None)
            if not self.pending and self.status == "waiting_approval":
                self.status = "busy" if self.active_turn else "idle"
        self.daemon.emit("approval.resolved", self.session_id, {
            "requestId": request_id,
            "decision": decision,
            "response": body,
        })
        return {"requestId": request_id, "decision": decision}

    def pending_approvals(self):
        with self.lock:
            return [dict(value) for value in self.pending.values()]

    # ---------- lifecycle ----------

    def stop(self):
        self.stopping = True
        with self.lock:
            self.status = "stopping"
        try:
            if self.stdin:
                self.stdin.close()
        except OSError:
            pass
        if self.proc and self.proc.poll() is None:
            try:
                if os.name != "nt":
                    os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
                else:
                    self.proc.terminate()
            except OSError:
                pass
            try:
                self.proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                try:
                    if os.name != "nt":
                        os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)
                    else:
                        self.proc.kill()
                except OSError:
                    pass
                try:
                    self.proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
        with self.lock:
            self.status = "stopped"
            self.pending.clear()
            self.exited.set()
            self.ready.set()
        self.daemon.emit("session.stopped", self.session_id or self.local_id, {"sessionId": self.session_id})
        try:
            self.stderr_handle.close()
        except OSError:
            pass

    def to_dict(self):
        with self.lock:
            return {
                "sessionId": self.session_id,
                "localId": self.local_id,
                "cwd": self.cwd,
                "model": self.model,
                "requestedModel": self.requested_model,
                "name": self.name,
                "status": self.status,
                "pid": self.proc.pid if self.proc else None,
                "permissionMode": self.permission_mode,
                "approval": self.approval,
                "settingSources": self.setting_sources,
                "startedAt": self.started_at,
                "lastActivity": self.last_activity,
                "activeTurn": self.active_turn.summary() if self.active_turn else None,
                "queued": len(self.queued),
                "pendingApprovals": list(self.pending.keys()),
                "resumedFrom": self.resume,
                "forkedFrom": self.resume if self.fork else None,
                "command": self.command,
            }

    def read(self):
        with self.lock:
            turns = [turn.summary() for turn in self.turns]
            if self.active_turn:
                turns.append(self.active_turn.summary())
            return {"session": self.to_dict(), "turns": turns}


class Daemon:
    def __init__(self, home, claude_bin, log_path):
        self.home = Path(home)
        self.claude_bin = claude_bin
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.log_handle = open(self.log_path, "a", encoding="utf-8")
        secure_file(self.log_path)
        self.token = secrets.token_hex(24)
        self.port = None
        self.server = None
        self.sessions = {}
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.stopping = False
        self.started_at = iso_now()
        self.event_log = EventLog(self.home / "events.jsonl")
        self.version = VERSION
        self.claude_version = claude_version(self.claude_bin)

    def log(self, message):
        try:
            self.log_handle.write("%s %s\n" % (iso_now(), message))
            self.log_handle.flush()
        except OSError:
            pass

    def emit(self, event_type, session_id, data):
        try:
            record = self.event_log.append(event_type, session_id, data)
        except OSError:
            return
        self.log("%s %s" % (event_type, compact(data)))

    def register_session(self, session):
        with self.lock:
            self.sessions[session.local_id] = session
            if session.session_id:
                existing = self.sessions.get(session.session_id)
                if existing and existing is not session and existing.status == "stopped":
                    self.sessions.pop(session.session_id, None)
                self.sessions[session.session_id] = session

    def find_session(self, session_id):
        with self.lock:
            session = self.sessions.get(session_id)
            if session:
                return session
            matches = [item for key, item in self.sessions.items() if key.startswith(session_id)]
            unique = {item.local_id: item for item in matches}
            if len(unique) == 1:
                return list(unique.values())[0]
        return None

    def start_session(self, params):
        cwd = params.get("cwd") or os.getcwd()
        resume = params.get("resume")
        fork = bool(params.get("fork"))
        explicit_mode = params.get("permissionMode")
        permission_mode = explicit_mode or "bypassPermissions"
        approval = params.get("approval")
        if approval in ("ask", "accept", "acceptForSession", "decline", "cancel") and not explicit_mode:
            permission_mode = "manual"
        if not approval:
            approval = "bypass" if permission_mode == "bypassPermissions" else "ask"
        setting_sources = params.get("settingSources")
        if setting_sources is None:
            setting_sources = ["user", "project", "local"]
        if isinstance(setting_sources, str):
            setting_sources = [item for item in setting_sources.split(",") if item]
        if resume and not fork:
            existing = self.find_session(resume)
            if existing and existing.status not in ("stopped", "error"):
                return existing
            if existing:
                with self.lock:
                    self.sessions.pop(existing.local_id, None)
                    if existing.session_id:
                        self.sessions.pop(existing.session_id, None)
        session = Session(
            self,
            cwd=cwd,
            model=params.get("model"),
            name=params.get("name"),
            permission_mode=permission_mode,
            approval=approval,
            setting_sources=setting_sources,
            resume=resume,
            fork=fork,
            resume_at=params.get("resumeAt"),
            session_id=params.get("sessionId"),
            effort=params.get("effort"),
            max_turns=params.get("maxTurns"),
            max_budget_usd=params.get("maxBudgetUsd"),
            add_dirs=params.get("addDirs") or [],
            include_partial=params.get("includePartial", True),
            claude_bin=self.claude_bin,
        )
        self.register_session(session)
        try:
            session.start()
        except Exception:
            with self.lock:
                self.sessions.pop(session.local_id, None)
                if session.session_id:
                    self.sessions.pop(session.session_id, None)
            raise
        return session

    def _session_or_resume(self, params):
        session_id = params.get("session")
        session = self.find_session(session_id) if session_id else None
        if session and session.status not in ("stopped", "error"):
            return session
        if session_id:
            params = dict(params)
            params["resume"] = session_id
            params["session"] = None
            return self.start_session(params)
        return self.start_session(params)

    def handle(self, request, wfile):
        cmd = request.get("cmd")
        if cmd == "ping":
            return {"ok": True, "pid": os.getpid(), "version": self.version, "port": self.port}
        if cmd == "status":
            with self.lock:
                sessions = [session.to_dict() for session in {id(s): s for s in self.sessions.values()}.values()]
                active = [s for s in sessions if s.get("status") in ("starting", "busy", "waiting_approval")]
            return {
                "ok": True,
                "pid": os.getpid(),
                "port": self.port,
                "version": self.version,
                "claudeVersion": self.claude_version,
                "startedAt": self.started_at,
                "home": str(self.home),
                "sessions": sessions,
                "active": active,
            }
        if cmd == "stop":
            threading.Timer(0.2, self.stop).start()
            return {"ok": True, "stopping": True}
        if cmd == "session.start":
            session = self.start_session(request)
            return {"ok": True, "session": session.to_dict()}
        if cmd == "session.list":
            with self.lock:
                sessions = [session.to_dict() for session in {id(s): s for s in self.sessions.values()}.values()]
            return {"ok": True, "sessions": sessions}
        if cmd == "session.get":
            session = self.find_session(request.get("session"))
            if not session:
                raise ClaudeError("unknown session: %s" % request.get("session"))
            return {"ok": True, "session": session.to_dict()}
        if cmd == "session.read":
            session = self.find_session(request.get("session"))
            if not session:
                raise ClaudeError("unknown session: %s" % request.get("session"))
            return {"ok": True, **session.read()}
        if cmd == "session.resume":
            params = dict(request)
            session_id = params.pop("session")
            params["resume"] = session_id
            session = self.start_session(params)
            return {"ok": True, "session": session.to_dict()}
        if cmd == "session.fork":
            params = dict(request)
            session_id = params.pop("session")
            params["resume"] = session_id
            params["fork"] = True
            session = self.start_session(params)
            return {"ok": True, "session": session.to_dict()}
        if cmd == "session.stop":
            session = self.find_session(request.get("session"))
            if not session:
                raise ClaudeError("unknown session: %s" % request.get("session"))
            session.stop()
            return {"ok": True, "session": session.to_dict()}
        if cmd == "session.set_mode":
            session = self.find_session(request.get("session"))
            if not session:
                raise ClaudeError("unknown session: %s" % request.get("session"))
            return {"ok": True, "result": session.set_permission_mode(request.get("mode")), "session": session.to_dict()}
        if cmd == "session.set_model":
            session = self.find_session(request.get("session"))
            if not session:
                raise ClaudeError("unknown session: %s" % request.get("session"))
            return {"ok": True, "result": session.set_model(request.get("model")), "session": session.to_dict()}
        if cmd == "session.control":
            session = self.find_session(request.get("session"))
            if not session:
                raise ClaudeError("unknown session: %s" % request.get("session"))
            params = request.get("params") or {}
            return {"ok": True, "result": session.control(request.get("subtype"), params)}
        if cmd == "session.interrupt":
            session = self.find_session(request.get("session"))
            if not session:
                raise ClaudeError("unknown session: %s" % request.get("session"))
            return {"ok": True, "result": session.interrupt(), "session": session.to_dict()}
        if cmd == "approvals.list":
            session = self.find_session(request.get("session")) if request.get("session") else None
            if session:
                items = session.pending_approvals()
            else:
                items = []
                with self.lock:
                    for value in {id(s): s for s in self.sessions.values()}.values():
                        items.extend(value.pending_approvals())
            return {"ok": True, "approvals": items}
        if cmd == "approvals.respond":
            session = self.find_session(request.get("session"))
            if not session:
                raise ClaudeError("unknown session: %s" % request.get("session"))
            result = session.respond(
                request.get("requestId"),
                request.get("decision") or "accept",
                request.get("updatedInput"),
                request.get("message"),
                request.get("result"),
            )
            return {"ok": True, "result": result, "session": session.to_dict()}
        if cmd == "send":
            return self.handle_send(request, wfile)
        raise ClaudeError("unknown command: %s" % cmd)

    def apply_send_options(self, session, request):
        approval = request.get("approval")
        explicit_mode = request.get("permissionMode")
        if approval in ("ask", "accept", "acceptForSession", "decline", "cancel"):
            session.approval = approval
            if not explicit_mode and session.permission_mode == "bypassPermissions":
                session.set_permission_mode("manual")
        elif approval == "bypass":
            session.approval = "bypass"
            if not explicit_mode and session.permission_mode != "bypassPermissions":
                session.set_permission_mode("bypassPermissions")
        if explicit_mode and explicit_mode != session.permission_mode:
            session.set_permission_mode(explicit_mode)
        model = request.get("model")
        if model and model != session.model:
            session.set_model(model)

    def handle_send(self, request, wfile):
        session = self._session_or_resume(request)
        if session.status not in ("stopped", "error"):
            self.apply_send_options(session, request)
        subscriber = Subscriber()
        no_wait = bool(request.get("noWait"))
        if no_wait:
            queued = session.submit(request.get("prompt") or "", None)
            line = {
                "type": "accepted",
                "sessionId": session.session_id or session.local_id,
                "localId": session.local_id,
                "queued": queued,
                "status": session.status,
            }
            wfile.write(request_line(line))
            wfile.flush()
            return None
        timeout = float(request.get("timeout") or 0)
        deadline = time.time() + timeout if timeout else None
        try:
            session.submit(request.get("prompt") or "", subscriber)
        except Exception as error:
            wfile.write(request_line({"type": "error", "error": str(error)}))
            wfile.flush()
            return None
        while True:
            remaining = None if deadline is None else max(0.0, deadline - time.time())
            if remaining is not None and remaining <= 0:
                subscriber.close()
                wfile.write(request_line({"type": "timeout", "sessionId": session.session_id}))
                wfile.flush()
                return None
            try:
                event = subscriber.get(remaining)
            except queue.Empty:
                subscriber.close()
                wfile.write(request_line({"type": "timeout", "sessionId": session.session_id}))
                wfile.flush()
                return None
            if event is None:
                wfile.write(request_line({"type": "error", "error": "session stream closed"}))
                wfile.flush()
                return None
            wfile.write(request_line(event))
            wfile.flush()
            if event.get("type") in ("result", "error"):
                return None

    def stop(self):
        with self.lock:
            if self.stopping:
                return
            self.stopping = True
        self.log("stopping daemon")
        with self.lock:
            sessions = list({id(s): s for s in self.sessions.values()}.values())
        for session in sessions:
            try:
                session.stop()
            except Exception:
                pass
        if self.server:
            try:
                self.server.shutdown()
            except Exception:
                pass
            try:
                self.server.server_close()
            except Exception:
                pass
        try:
            self.event_log.close()
        except Exception:
            pass
        try:
            info = self.home / "daemon.json"
            if info.exists():
                data = read_json(info) or {}
                if data.get("pid") == os.getpid():
                    info.unlink()
        except OSError:
            pass
        try:
            lock = self.home / "daemon.lock"
            if lock.exists():
                data = lock.read_text(encoding="utf-8").strip()
                if data == str(os.getpid()):
                    lock.unlink()
        except OSError:
            pass
        self.stop_event.set()
        self.log("daemon stopped")

    def serve(self):
        daemon_ref = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                try:
                    line = self.rfile.readline(MAX_LINE + 1)
                    if not line:
                        return
                    if len(line) > MAX_LINE:
                        raise ClaudeError("request too large")
                    request = json.loads(line.decode("utf-8"))
                    token = request.pop("token", "")
                    if not secrets.compare_digest(token, daemon_ref.token):
                        raise ClaudeError("invalid token")
                    result = daemon_ref.handle(request, self.wfile)
                    if result is not None:
                        self.wfile.write(request_line(result))
                        self.wfile.flush()
                except ClaudeError as error:
                    try:
                        self.wfile.write(request_line({"ok": False, "error": str(error)}))
                        self.wfile.flush()
                    except OSError:
                        pass
                except (ValueError, OSError) as error:
                    try:
                        self.wfile.write(request_line({"ok": False, "error": "%s: %s" % (type(error).__name__, error)}))
                        self.wfile.flush()
                    except OSError:
                        pass

        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.log("daemon listening on %s" % self.port)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        return self

    def info(self):
        return {
            "pid": os.getpid(),
            "port": self.port,
            "token": self.token,
            "version": self.version,
            "claudeVersion": self.claude_version,
            "startedAt": self.started_at,
            "home": str(self.home),
            "stateVersion": STATE_VERSION,
        }


# ---------- client side ----------

def daemon_info(home):
    return read_json(Path(home) / "daemon.json")


def request_daemon(home, payload, timeout=DEFAULT_TIMEOUT):
    info = daemon_info(home)
    if not info or not info.get("port"):
        raise ClaudeError("daemon is not running")
    payload = dict(payload)
    payload["token"] = info.get("token", "")
    with socket.create_connection(("127.0.0.1", int(info["port"])), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(request_line(payload))
        handle = sock.makefile("rb")
        line = handle.readline(MAX_LINE + 1)
    if not line:
        raise ClaudeError("daemon closed the connection")
    response = json.loads(line.decode("utf-8"))
    if not response.get("ok", False):
        raise ClaudeError(response.get("error") or "daemon error")
    return response


def stream_daemon(home, payload, timeout=DEFAULT_TIMEOUT):
    info = daemon_info(home)
    if not info or not info.get("port"):
        raise ClaudeError("daemon is not running")
    payload = dict(payload)
    payload["token"] = info.get("token", "")
    sock = socket.create_connection(("127.0.0.1", int(info["port"])), timeout=timeout)
    if timeout:
        sock.settimeout(timeout + 5)
    sock.sendall(request_line(payload))
    handle = sock.makefile("rb")
    try:
        while True:
            line = handle.readline(MAX_LINE + 1)
            if not line:
                break
            try:
                event = json.loads(line.decode("utf-8"))
            except ValueError:
                raise ClaudeError("invalid daemon response")
            if not event.get("ok", True) and event.get("error"):
                raise ClaudeError(event["error"])
            yield event
            if event.get("type") in ("result", "error", "timeout", "accepted"):
                break
    finally:
        try:
            handle.close()
        except OSError:
            pass
        try:
            sock.close()
        except OSError:
            pass


def ping(home):
    try:
        return request_daemon(home, {"cmd": "ping"}, timeout=3)
    except Exception:
        return None


def wait_pid_gone(pid, timeout=20):
    if not pid:
        return True
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(0.2)
    return not pid_alive(pid)


def ensure_daemon(home, claude_bin):
    info = daemon_info(home)
    if info and ping(home):
        return info
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    log = open(home / "daemon.log", "ab", buffering=0)
    secure_file(home / "daemon.log")
    kwargs = {}
    if os.name != "nt":
        kwargs["start_new_session"] = True
    subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "--home", str(home),
         "--claude-bin", claude_bin, "daemon", "run"],
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=log,
        cwd=str(home),
        **kwargs
    )
    deadline = time.time() + 30
    while time.time() < deadline:
        if ping(home):
            return daemon_info(home)
        time.sleep(0.2)
    raise ClaudeError("daemon did not start; see %s" % (home / "daemon.log"))


def acquire_lock(home):
    path = Path(home) / "daemon.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.write(fd, str(os.getpid()).encode("ascii"))
            return fd
        except FileExistsError:
            try:
                pid = int(path.read_text(encoding="utf-8").strip() or "0")
            except (OSError, ValueError):
                pid = 0
            if pid and pid_alive(pid):
                raise ClaudeError("another daemon is already running (pid %s)" % pid)
            try:
                path.unlink()
            except OSError:
                pass
    raise ClaudeError("cannot acquire daemon lock")


def run_daemon(home, claude_bin):
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    fd = acquire_lock(home)
    daemon = None
    try:
        daemon = Daemon(home, claude_bin, home / "daemon.log")

        def handle_signal(signum, frame):
            daemon.stop()

        for signum in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(signum, handle_signal)
            except (AttributeError, ValueError):
                pass
        daemon.serve()
        write_json(home / "daemon.json", daemon.info())
        daemon.log("daemon started pid=%s port=%s" % (os.getpid(), daemon.port))
        while not daemon.stop_event.wait(1):
            pass
    except Exception as error:
        try:
            with open(home / "daemon.log", "a", encoding="utf-8") as handle:
                handle.write("%s daemon error: %s\n" % (iso_now(), error))
        except OSError:
            pass
        if daemon:
            daemon.stop()
        raise
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            (home / "daemon.lock").unlink()
        except OSError:
            pass


# ---------- output ----------

def print_json(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def print_sessions(sessions):
    if not sessions:
        print("no sessions")
        return
    for session in sessions:
        active = session.get("activeTurn") or {}
        suffix = " turn=%s" % active.get("status") if active else ""
        print("%s  %-14s  %-24s  %s%s" % (
            (session.get("sessionId") or session.get("localId") or "")[:8],
            session.get("status", ""),
            compact(session.get("name") or session.get("cwd"), 24),
            compact(session.get("model") or "", 26),
            suffix,
        ))


def print_turns(data):
    session = data.get("session") or {}
    print("session: %s" % (session.get("sessionId") or session.get("localId")))
    print("cwd: %s" % session.get("cwd"))
    print("model: %s" % session.get("model"))
    for turn in data.get("turns") or []:
        print("\n--- turn %s %s ---" % (turn.get("id"), turn.get("status")))
        print("prompt: %s" % compact(turn.get("prompt"), 300))
        if turn.get("text"):
            print(turn.get("text"))
        for tool in turn.get("tools") or []:
            print("[tool] %s %s" % (tool.get("name"), compact(json.dumps(tool.get("input"), ensure_ascii=False), 240)))
        if turn.get("error"):
            print("[error] %s" % turn.get("error"))
        if turn.get("costUsd") is not None:
            print("[cost] %s" % turn.get("costUsd"))


def event_line(record):
    data = record.get("data") or {}
    detail = ""
    if record.get("type") == "turn.started":
        detail = compact(data.get("prompt"), 120)
    elif record.get("type") == "turn.completed":
        turn = data.get("turn") or {}
        detail = "%s %s" % (turn.get("status"), compact(turn.get("result"), 120))
    elif record.get("type") in ("approval", "control_request"):
        detail = "%s %s" % (data.get("subtype"), compact(data.get("request"), 160))
    elif record.get("type") == "session.init":
        detail = "%s %s" % (data.get("model"), data.get("cwd"))
    elif record.get("type") == "session.exit":
        detail = data.get("status")
    elif record.get("type") == "assistant.message":
        detail = compact(data.get("text"), 160)
    elif record.get("type") == "approval.resolved":
        detail = "%s %s" % (data.get("decision"), compact(data.get("response"), 120))
    return "%5s  %s  %-20s  %-12s  %s" % (
        record.get("seq"),
        record.get("ts", ""),
        record.get("type", ""),
        (record.get("sessionId") or "")[:8],
        detail,
    )


def read_events(home, after=0, limit=None, session=None):
    path = Path(home) / "events.jsonl"
    if not path.exists():
        return []
    result = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if record.get("seq", 0) <= after:
                    continue
                if session and record.get("sessionId") != session:
                    continue
                result.append(record)
                if limit and len(result) >= limit:
                    break
    except OSError:
        return []
    return result


# ---------- commands ----------

def cmd_daemon(args, home):
    if args.daemon_command == "run":
        run_daemon(home, args.claude_bin)
        return 0
    if args.daemon_command == "start":
        info = ensure_daemon(home, args.claude_bin)
        if args.json:
            print_json(info)
        else:
            print("claude daemon started pid=%s port=%s" % (info.get("pid"), info.get("port")))
        return 0
    if args.daemon_command == "stop":
        info = daemon_info(home)
        if not info:
            print("claude daemon is not running")
            return 1
        pid = info.get("pid")
        response = request_daemon(home, {"cmd": "stop"}, timeout=10)
        wait_pid_gone(pid)
        if args.json:
            print_json(response)
        else:
            print("claude daemon stopped")
        return 0
    if args.daemon_command == "restart":
        info = daemon_info(home)
        if info:
            pid = info.get("pid")
            try:
                request_daemon(home, {"cmd": "stop"}, timeout=10)
            except Exception:
                pass
            wait_pid_gone(pid)
        info = ensure_daemon(home, args.claude_bin)
        if args.json:
            print_json(info)
        else:
            print("claude daemon restarted pid=%s port=%s" % (info.get("pid"), info.get("port")))
        return 0
    if args.daemon_command == "status":
        info = daemon_info(home)
        if not info or not ping(home):
            if args.json:
                print_json({"running": False})
            else:
                print("claude daemon is not running")
            return 0
        response = request_daemon(home, {"cmd": "status"})
        if args.json:
            print_json(response)
        else:
            print("running pid=%s port=%s version=%s" % (response.get("pid"), response.get("port"), response.get("version")))
            print("claude: %s" % response.get("claudeVersion"))
            print("home: %s" % response.get("home"))
            print_sessions(response.get("sessions") or [])
        return 0
    if args.daemon_command == "logs":
        for name in ("daemon.log",):
            path = Path(home) / name
            if path.exists():
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
                print("=== %s ===" % name)
                print("\n".join(lines[-args.lines:]))
        return 0
    raise ClaudeError("unknown daemon command")


def session_params(args):
    params = {
        "cwd": args.cwd or os.getcwd(),
        "model": getattr(args, "model", None),
        "name": getattr(args, "name", None),
        "permissionMode": getattr(args, "permission_mode", None),
        "approval": getattr(args, "approval", None),
        "settingSources": getattr(args, "setting_sources", None),
        "effort": getattr(args, "effort", None),
        "maxTurns": getattr(args, "max_turns", None),
        "maxBudgetUsd": getattr(args, "max_budget_usd", None),
        "addDirs": getattr(args, "add_dir", None),
        "includePartial": not getattr(args, "no_partial", False),
    }
    return {key: value for key, value in params.items() if value is not None}


def cmd_session(args, home):
    if args.session_command == "start":
        ensure_daemon(home, args.claude_bin)
        response = request_daemon(home, {"cmd": "session.start", **session_params(args)})
        if args.json:
            print_json(response)
        else:
            session = response.get("session") or {}
            print("session: %s" % (session.get("sessionId") or session.get("localId")))
            print("local: %s" % session.get("localId"))
            print("cwd: %s" % session.get("cwd"))
            print("model: %s" % session.get("model"))
            print("permission: %s" % session.get("permissionMode"))
        return 0
    if args.session_command == "list":
        ensure_daemon(home, args.claude_bin)
        response = request_daemon(home, {"cmd": "session.list"})
        sessions = response.get("sessions") or []
        if args.json:
            print_json(response)
        else:
            print_sessions(sessions)
        return 0
    if args.session_command == "read":
        ensure_daemon(home, args.claude_bin)
        response = request_daemon(home, {"cmd": "session.read", "session": args.session})
        if args.json:
            print_json(response)
        else:
            print_turns(response)
        return 0
    if args.session_command == "status":
        ensure_daemon(home, args.claude_bin)
        response = request_daemon(home, {"cmd": "session.get", "session": args.session})
        if args.json:
            print_json(response)
        else:
            session = response.get("session") or {}
            print("session: %s" % (session.get("sessionId") or session.get("localId")))
            print("local: %s" % session.get("localId"))
            print("status: %s" % session.get("status"))
            print("cwd: %s" % session.get("cwd"))
            print("model: %s" % session.get("model"))
            print("pid: %s" % session.get("pid"))
            print("queued: %s" % session.get("queued"))
            pending = ", ".join(session.get("pendingApprovals") or [])
            print("pending approvals: %s" % (pending or "none"))
        return 0
    if args.session_command == "resume":
        ensure_daemon(home, args.claude_bin)
        params = session_params(args)
        params["session"] = args.session
        response = request_daemon(home, {"cmd": "session.resume", **params})
        if args.json:
            print_json(response)
        else:
            session = response.get("session") or {}
            print("session: %s" % (session.get("sessionId") or session.get("localId")))
            print("local: %s" % session.get("localId"))
            print("status: %s" % session.get("status"))
        return 0
    if args.session_command == "fork":
        ensure_daemon(home, args.claude_bin)
        params = session_params(args)
        params["session"] = args.session
        response = request_daemon(home, {"cmd": "session.fork", **params})
        if args.json:
            print_json(response)
        else:
            session = response.get("session") or {}
            print("forked session: %s" % (session.get("sessionId") or session.get("localId")))
            print("local: %s" % session.get("localId"))
            print("from: %s" % args.session)
        return 0
    if args.session_command == "stop":
        ensure_daemon(home, args.claude_bin)
        response = request_daemon(home, {"cmd": "session.stop", "session": args.session})
        if args.json:
            print_json(response)
        else:
            print("stopped session: %s" % args.session)
        return 0
    if args.session_command == "set-mode":
        ensure_daemon(home, args.claude_bin)
        response = request_daemon(home, {"cmd": "session.set_mode", "session": args.session, "mode": args.mode})
        if args.json:
            print_json(response)
        else:
            print("permission mode: %s" % args.mode)
        return 0
    if args.session_command == "set-model":
        ensure_daemon(home, args.claude_bin)
        response = request_daemon(home, {"cmd": "session.set_model", "session": args.session, "model": args.model})
        if args.json:
            print_json(response)
        else:
            print("model: %s" % args.model)
        return 0
    raise ClaudeError("unknown session command")


def cmd_send(args, home):
    prompt = args.prompt
    if args.prompt_file:
        prompt = Path(args.prompt_file).expanduser().read_text(encoding="utf-8")
    if not prompt or not prompt.strip():
        raise ClaudeError("send needs a prompt or --prompt-file")
    ensure_daemon(home, args.claude_bin)
    request = {
        "cmd": "send",
        "prompt": prompt,
        "session": args.session,
        "cwd": args.cwd or os.getcwd(),
        "model": args.model,
        "name": args.name,
        "permissionMode": args.permission_mode,
        "approval": args.approval,
        "settingSources": args.setting_sources,
        "effort": args.effort,
        "maxTurns": args.max_turns,
        "maxBudgetUsd": args.max_budget_usd,
        "addDirs": args.add_dir,
        "includePartial": not args.no_partial,
        "timeout": args.timeout,
        "noWait": args.no_wait,
    }
    request = {key: value for key, value in request.items() if value is not None}
    final = None
    printed_delta = False
    try:
        for event in stream_daemon(home, request, timeout=args.timeout or DEFAULT_TIMEOUT):
            kind = event.get("type")
            if kind in ("result", "accepted"):
                final = event
            elif kind == "timeout":
                final = {"status": "timeout", "sessionId": event.get("sessionId")}
            elif kind == "error":
                final = {"status": "error", "error": event.get("error")}
            if args.json:
                print(json.dumps(event, ensure_ascii=False), flush=True)
            elif kind == "delta":
                text = event.get("text") or ""
                if text:
                    printed_delta = True
                    if not args.quiet:
                        sys.stdout.write(text)
                        sys.stdout.flush()
            elif kind == "message":
                if not printed_delta and not args.quiet and event.get("text"):
                    pass
            elif kind == "tool":
                if not args.quiet:
                    print("[claude] tool %s %s" % (event.get("name"), compact(json.dumps(event.get("input"), ensure_ascii=False), 220)), file=sys.stderr)
            elif kind == "tool_result":
                if not args.quiet:
                    result = event.get("toolResult") or {}
                    print("[claude] tool result isError=%s" % result.get("isError"), file=sys.stderr)
            elif kind == "approval":
                record = event.get("request") or {}
                request_data = record.get("request") or {}
                if not args.quiet:
                    print("[claude] approval required id=%s tool=%s %s" % (
                        record.get("requestId"),
                        request_data.get("tool_name") or record.get("subtype"),
                        compact(json.dumps(request_data.get("input"), ensure_ascii=False), 220),
                    ), file=sys.stderr)
            elif kind == "control_request":
                if not args.quiet:
                    print("[claude] control request %s id=%s" % (event.get("request", {}).get("subtype"), event.get("request", {}).get("requestId")), file=sys.stderr)
            elif kind == "queued":
                if not args.quiet:
                    print("[claude] queued behind active turn (position %s)" % event.get("position"), file=sys.stderr)
            elif kind == "timeout":
                if not args.json:
                    print("[claude] timed out; turn continues", file=sys.stderr)
            elif kind == "error":
                if not args.json and not args.quiet:
                    print("[claude] error: %s" % event.get("error"), file=sys.stderr)
    except ClaudeError as error:
        if args.json:
            print(json.dumps({"type": "error", "error": str(error)}, ensure_ascii=False))
        else:
            print("[claude] error: %s" % error, file=sys.stderr)
        return 1
    if final is None:
        if args.json:
            print(json.dumps({"type": "error", "error": "no result"}, ensure_ascii=False))
        else:
            print("[claude] error: no result", file=sys.stderr)
        return 1
    if final.get("status") == "timeout" or final.get("type") == "timeout":
        return 124
    if args.no_wait or final.get("type") == "accepted":
        if not args.json:
            print("accepted session=%s status=%s" % (final.get("sessionId"), final.get("status")))
        return 0
    turn = final.get("turn") or {}
    status = final.get("status") or turn.get("status") or "completed"
    if not args.json and not args.quiet:
        print("\n[claude] %s session=%s turn=%s" % (status, (final.get("sessionId") or turn.get("sessionId") or ""), turn.get("id")), file=sys.stderr)
        if turn.get("costUsd") is not None:
            print("[claude] cost=%s" % turn.get("costUsd"), file=sys.stderr)
    if not args.json:
        if args.quiet:
            text = turn.get("text") or turn.get("result") or ""
            if text:
                sys.stdout.write(text)
                if not text.endswith("\n"):
                    sys.stdout.write("\n")
                sys.stdout.flush()
        elif not printed_delta:
            text = turn.get("text") or turn.get("result") or ""
            if text:
                sys.stdout.write(text)
                if not text.endswith("\n"):
                    sys.stdout.write("\n")
                sys.stdout.flush()
    if status == "completed":
        return 0
    if status == "interrupted":
        return 130
    return 1


def cmd_interrupt(args, home):
    ensure_daemon(home, args.claude_bin)
    response = request_daemon(home, {"cmd": "session.interrupt", "session": args.session})
    if args.json:
        print_json(response)
    else:
        print("interrupted session: %s" % args.session)
    return 0


def cmd_approvals(args, home):
    ensure_daemon(home, args.claude_bin)
    if args.approval_command == "list":
        response = request_daemon(home, {"cmd": "approvals.list", "session": args.session})
        items = response.get("approvals") or []
        if args.json:
            print_json(response)
        elif not items:
            print("no pending approvals")
        else:
            for item in items:
                request = item.get("request") or {}
                print("%s  session=%s  subtype=%s  tool=%s  input=%s" % (
                    item.get("requestId"),
                    (item.get("sessionId") or "")[:8],
                    item.get("subtype"),
                    request.get("tool_name") or "",
                    compact(json.dumps(request.get("input"), ensure_ascii=False), 240),
                ))
        return 0
    if args.approval_command == "respond":
        updated_input = json.loads(args.updated_input) if args.updated_input else None
        result_value = json.loads(args.result) if args.result else None
        response = request_daemon(home, {
            "cmd": "approvals.respond",
            "session": args.session,
            "requestId": args.request_id,
            "decision": args.decision,
            "updatedInput": updated_input,
            "message": args.message,
            "result": result_value,
        })
        if args.json:
            print_json(response)
        else:
            print("approval %s: %s" % (args.request_id, args.decision))
        return 0
    raise ClaudeError("unknown approvals command")


def cmd_events(args, home):
    after = args.after
    if args.follow and after is None:
        existing = read_events(home, after=0)
        after = existing[-1].get("seq", 0) if existing else 0
    after = after or 0
    if args.follow:
        try:
            while True:
                records = read_events(home, after=after, limit=args.limit, session=args.session)
                for record in records:
                    after = max(after, record.get("seq", after))
                    if args.json:
                        print(json.dumps(record, ensure_ascii=False), flush=True)
                    else:
                        print(event_line(record), flush=True)
                time.sleep(0.5)
        except KeyboardInterrupt:
            return 0
    records = read_events(home, after=after, limit=args.limit, session=args.session)
    if args.json:
        print_json(records)
    else:
        for record in records:
            print(event_line(record))
    return 0


def cmd_agents(args, home):
    cmd = [args.claude_bin, "agents", "--json"]
    if args.all:
        cmd.append("--all")
    if args.cwd:
        cmd.extend(["--cwd", args.cwd])
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, cwd=args.cwd or None)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ClaudeError("cannot run claude agents: %s" % error)
    if proc.returncode != 0:
        raise ClaudeError((proc.stderr or proc.stdout or "claude agents failed").strip())
    text = proc.stdout.strip()
    if args.json:
        print(text or "[]")
        return 0
    try:
        items = json.loads(text or "[]")
    except ValueError:
        print(text)
        return 0
    if not items:
        print("no active sessions")
        return 0
    for item in items:
        print("%s  %-10s  %-8s  %-24s  %s" % (
            (item.get("sessionId") or item.get("id") or "")[:8],
            item.get("kind", ""),
            item.get("state") or item.get("status") or "",
            compact(item.get("name") or item.get("cwd"), 24),
            compact(item.get("waitingFor") or "", 30),
        ))
    return 0


def cmd_control(args, home):
    ensure_daemon(home, args.claude_bin)
    params = json.loads(args.params) if args.params else {}
    response = request_daemon(home, {
        "cmd": "session.control",
        "session": args.session,
        "subtype": args.subtype,
        "params": params,
    })
    if args.json:
        print_json(response)
    else:
        print(json.dumps(response.get("result"), ensure_ascii=False, indent=2))
    return 0


# ---------- parser ----------

def add_common(parser, suppress=False):
    default = argparse.SUPPRESS if suppress else None

    def value(item):
        return argparse.SUPPRESS if suppress else item

    parser.add_argument("--home", default=default, help="state directory (default: CLAUDE_CONNECTOR_HOME or cache)")
    parser.add_argument("--json", action="store_true", default=value(False), help="emit JSON")
    parser.add_argument("--quiet", action="store_true", default=value(False), help="suppress progress output")
    parser.add_argument("--claude-bin", default=value(resolve_claude()), help="claude executable")


def add_session_options(parser, include_model=True):
    parser.add_argument("--cwd", default=None)
    if include_model:
        parser.add_argument("--model", default=None)
        parser.add_argument("--name", default=None)
    parser.add_argument("--permission-mode", default=None,
                        choices=("default", "acceptEdits", "plan", "bypassPermissions", "dontAsk", "auto", "manual"))
    parser.add_argument("--approval", default=None,
                        choices=("bypass", "ask", "accept", "acceptForSession", "decline", "cancel"))
    parser.add_argument("--setting-sources", default=None,
                        help="comma list: user,project,local (default all three)")
    parser.add_argument("--effort", default=None, choices=("low", "medium", "high", "xhigh", "max"))
    parser.add_argument("--max-turns", type=int, default=None)
    parser.add_argument("--max-budget-usd", type=float, default=None)
    parser.add_argument("--add-dir", action="append", default=None)
    parser.add_argument("--no-partial", action="store_true", help="do not emit token deltas")


def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    add_common(common, suppress=True)

    parser = argparse.ArgumentParser(prog="claude_session.py", description="Control Claude Code sessions over stream-json.")
    add_common(parser)
    parser.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    sub = parser.add_subparsers(dest="command", required=True)

    daemon = sub.add_parser("daemon", parents=[common], help="manage the background daemon")
    daemon_sub = daemon.add_subparsers(dest="daemon_command", required=True)
    for name in ("start", "stop", "restart", "status", "run"):
        item = daemon_sub.add_parser(name, parents=[common])
        if name == "run":
            item.set_defaults(hidden=True)
    logs = daemon_sub.add_parser("logs", parents=[common])
    logs.add_argument("-n", "--lines", type=int, default=60)

    session = sub.add_parser("session", parents=[common], help="manage Claude sessions")
    session_sub = session.add_subparsers(dest="session_command", required=True)
    start = session_sub.add_parser("start", parents=[common])
    add_session_options(start)
    list_cmd = session_sub.add_parser("list", parents=[common])
    read = session_sub.add_parser("read", parents=[common])
    read.add_argument("session")
    status = session_sub.add_parser("status", parents=[common])
    status.add_argument("session")
    resume = session_sub.add_parser("resume", parents=[common])
    resume.add_argument("session")
    add_session_options(resume)
    fork = session_sub.add_parser("fork", parents=[common])
    fork.add_argument("session")
    add_session_options(fork)
    stop = session_sub.add_parser("stop", parents=[common])
    stop.add_argument("session")
    set_mode = session_sub.add_parser("set-mode", parents=[common])
    set_mode.add_argument("session")
    set_mode.add_argument("mode", choices=("default", "acceptEdits", "plan", "bypassPermissions", "dontAsk", "auto", "manual"))
    set_model = session_sub.add_parser("set-model", parents=[common])
    set_model.add_argument("session")
    set_model.add_argument("model")

    send = sub.add_parser("send", parents=[common], help="send a prompt")
    send.add_argument("prompt", nargs="?")
    send.add_argument("--prompt-file")
    send.add_argument("--session")
    add_session_options(send)
    send.add_argument("--timeout", type=float, default=None)
    send.add_argument("--no-wait", action="store_true")

    interrupt = sub.add_parser("interrupt", parents=[common])
    interrupt.add_argument("session")

    approvals = sub.add_parser("approvals", parents=[common])
    approvals_sub = approvals.add_subparsers(dest="approval_command", required=True)
    approvals_list = approvals_sub.add_parser("list", parents=[common])
    approvals_list.add_argument("--session")
    approvals_respond = approvals_sub.add_parser("respond", parents=[common])
    approvals_respond.add_argument("request_id")
    approvals_respond.add_argument("--session", required=True)
    approvals_respond.add_argument("--decision", default="accept", choices=("accept", "acceptForSession", "decline", "cancel"))
    approvals_respond.add_argument("--updated-input", help="JSON input to send with allow")
    approvals_respond.add_argument("--message")
    approvals_respond.add_argument("--result", help="JSON response for non-tool requests")

    events = sub.add_parser("events", parents=[common])
    events.add_argument("--session")
    events.add_argument("--after", type=int, default=None)
    events.add_argument("--limit", type=int, default=None)
    events.add_argument("--follow", action="store_true")

    agents = sub.add_parser("agents", parents=[common], help="show active Claude sessions")
    agents.add_argument("--all", action="store_true")
    agents.add_argument("--cwd")

    control = sub.add_parser("control", parents=[common], help="send a raw control request")
    control.add_argument("session")
    control.add_argument("subtype")
    control.add_argument("--params", default="{}")

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    home = state_home(args.home)
    try:
        if args.command == "daemon":
            return cmd_daemon(args, home)
        if args.command == "session":
            return cmd_session(args, home)
        if args.command == "send":
            return cmd_send(args, home)
        if args.command == "interrupt":
            return cmd_interrupt(args, home)
        if args.command == "approvals":
            return cmd_approvals(args, home)
        if args.command == "events":
            return cmd_events(args, home)
        if args.command == "agents":
            return cmd_agents(args, home)
        if args.command == "control":
            return cmd_control(args, home)
    except (ClaudeError, OSError) as error:
        if getattr(args, "json", False):
            print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False))
        else:
            print("error: %s" % error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 2


if __name__ == "__main__":
    sys.exit(main())
