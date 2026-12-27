"""MCP server for Skydive-mini: let coding agents (Claude Code, Codex,
Cursor, ...) drive the desktop through the same safety system as the GUI.

Dependency-free JSON-RPC 2.0 over stdio (the MCP transport). Tasks run
in a worker thread so `stop` and `task_status` stay responsive while a
task is running. Every action goes through `agent.run_agent` /
`actions.execute_command`, so the safety gate, guide/dry-run modes,
double-ESC and typed-text scrubbing all apply exactly as in the GUI.
Sensitive actions (card numbers, credentials, payments, sending email)
are refused: there is no confirmer on this path, and a missing answer
counts as "no".

Run with:  python agent.py --mcp
"""

from __future__ import annotations

import base64
import io
import json
import sys
import threading
import time
import uuid

import agent
import actions
import updates

PROTOCOL_VERSION = "2024-11-05"

_TOOLS = [
    {
        "name": "run_task",
        "description": "Start a desktop task in the background and return a "
                       "task_id. The agent observes the screen and acts "
                       "through the safety gate. Poll task_status for the "
                       "outcome, or call stop to cancel.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": {"type": "string",
                         "description": "What to do, e.g. 'open Notepad and type hello'"},
                "mode": {"type": "string", "enum": ["background", "drive", "guide"],
                         "default": "background",
                         "description": "background: act; drive: your physical input stops it; guide: show only, never act"},
                "dry_run": {"type": "boolean", "default": False,
                            "description": "Show what would happen without acting"},
                "max_steps": {"type": "integer", "default": 30},
            },
            "required": ["task"],
        },
    },
    {
        "name": "task_status",
        "description": "Get the status and recent activity of a task started with run_task.",
        "inputSchema": {
            "type": "object",
            "properties": {"task_id": {"type": "string"}},
            "required": ["task_id"],
        },
    },
    {
        "name": "stop",
        "description": "Stop a running task (by task_id) or all running tasks.",
        "inputSchema": {
            "type": "object",
            "properties": {"task_id": {"type": "string"}},
        },
    },
    {
        "name": "observe",
        "description": "Capture the current screen and return it as an image, plus the foreground window title.",
        "inputSchema": {
            "type": "object",
            "properties": {"max_width": {"type": "integer", "default": 768}},
        },
    },
    {
        "name": "instant",
        "description": "Run an instant command with no model call (scroll, next tab, zoom, open, type, press, again). Returns whether it matched.",
        "inputSchema": {
            "type": "object",
            "properties": {"command": {"type": "string"}},
            "required": ["command"],
        },
    },
    {
        "name": "status",
        "description": "Current configuration: model, inference mode, version.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


class _MCPOverlay:
    """Headless overlay: collects statuses instead of drawing a HUD."""

    def __init__(self):
        self.stop_event = threading.Event()
        self.statuses: list = []
        self._lock = threading.Lock()

    def post_status(self, text: str, severity: str | None = None) -> None:
        with self._lock:
            self.statuses.append((time.monotonic(), text, severity))

    def request_stop(self) -> None:
        self.stop_event.set()

    def overlay_bounds(self):
        return None


class _Task:
    def __init__(self, task_id: str, task: str, overlay: _MCPOverlay):
        self.id = task_id
        self.task = task
        self.overlay = overlay
        self.thread: threading.Thread | None = None
        self.done = threading.Event()
        self.outcome = "running"


_TASKS: dict = {}
_TASKS_LOCK = threading.Lock()


def _start_task(task: str, mode: str, dry_run: bool, max_steps: int) -> str:
    task_id = uuid.uuid4().hex[:12]
    overlay = _MCPOverlay()
    record = _Task(task_id, task, overlay)

    def run():
        try:
            args = agent.make_args(task, dry_run=dry_run, mode=mode)
            args.max_steps = max_steps
            args.speak = False
            args.confirmer = None  # sensitive actions are refused, never auto-approved
            agent.run_agent(args, overlay)
            record.outcome = "stopped" if overlay.stop_event.is_set() else "done"
        except Exception as exc:  # noqa: BLE001
            record.outcome = f"error: {exc}"
            overlay.post_status(f"agent crashed: {exc}", severity="error")
        finally:
            record.done.set()

    record.thread = threading.Thread(target=run, daemon=True,
                                     name=f"mcp-task-{task_id}")
    with _TASKS_LOCK:
        _TASKS[task_id] = record
    record.thread.start()
    return task_id


def _call_tool(name: str, args: dict) -> dict:
    """Execute one tool. Returns an MCP tool result dict."""
    def text_result(text: str, is_error: bool = False) -> dict:
        return {"content": [{"type": "text", "text": text}],
                "isError": is_error}

    if name == "run_task":
        task_id = _start_task(str(args.get("task") or ""),
                              str(args.get("mode") or "background"),
                              bool(args.get("dry_run", False)),
                              int(args.get("max_steps") or 30))
        return text_result(f"Task {task_id} started.")
    if name == "task_status":
        with _TASKS_LOCK:
            record = _TASKS.get(str(args.get("task_id") or ""))
        if record is None:
            return text_result(f"No such task: {args.get('task_id')}", True)
        with record.overlay._lock:
            recent = [text for _t, text, _s in record.overlay.statuses[-10:]]
        return text_result(json.dumps({
            "task_id": record.id, "task": record.task,
            "status": record.outcome if record.done.is_set() else "running",
            "recent": recent}, indent=2))
    if name == "stop":
        task_id = args.get("task_id")
        with _TASKS_LOCK:
            targets = ([_TASKS[task_id]] if task_id and task_id in _TASKS
                       else list(_TASKS.values()))
        for record in targets:
            if not record.done.is_set():
                record.overlay.request_stop()
        return text_result(f"Stop requested for {len(targets)} task(s).")
    if name == "observe":
        try:
            img, _origin = agent.capture_screen(int(args.get("max_width") or 768))
            buf = io.BytesIO()
            img.save(buf, format="PNG", compress_level=1)
            title, _monitor = agent._foreground_window()
            return {"content": [
                {"type": "text", "text": f"Foreground window: {title or '(none)'}"},
                {"type": "image",
                 "data": base64.b64encode(buf.getvalue()).decode(),
                 "mimeType": "image/png"}]}
        except Exception as exc:  # noqa: BLE001
            return text_result(f"Capture failed: {exc}", True)
    if name == "instant":
        overlay = _MCPOverlay()
        ctx = actions.Context(dry_run=bool(args.get("dry_run", False)),
                              confirmer=None)
        actions.set_context(ctx)
        try:
            matched = agent.run_instant_task(str(args.get("command") or ""),
                                             ctx, overlay)
        except Exception as exc:  # noqa: BLE001
            return text_result(f"Instant command failed: {exc}", True)
        if not matched:
            return text_result("No instant match — this needs the model "
                               "(use run_task).", True)
        with overlay._lock:
            last = overlay.statuses[-1][1] if overlay.statuses else ""
        return text_result(f"Instant command ran: {last}")
    if name == "status":
        import preferences
        cfg = preferences.read()
        return text_result(json.dumps({
            "version": updates.VERSION,
            "model": cfg.get("model") or "(automatic)",
            "inference": cfg.get("inference", "http"),
            "base_url": cfg.get("base_url", ""),
            "whisper_model": cfg.get("whisper_model", "small"),
            "running_tasks": sum(1 for r in _TASKS.values()
                                 if not r.done.is_set())}, indent=2))
    return text_result(f"Unknown tool: {name}", True)


def handle_request(req: dict):
    """Handle one JSON-RPC request. Returns a response dict, or None for
    notifications (which get no reply)."""
    if not isinstance(req, dict) or "method" not in req:
        return {"jsonrpc": "2.0", "id": req.get("id") if isinstance(req, dict) else None,
                "error": {"code": -32600, "message": "Invalid Request"}}
    method = req.get("method")
    req_id = req.get("id")
    is_notification = "id" not in req
    if method == "notifications/initialized":
        return None
    if method == "initialize":
        if is_notification:
            return None
        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "skydive-mini", "version": updates.VERSION}}}
    if method == "ping":
        return None if is_notification else {"jsonrpc": "2.0", "id": req_id,
                                             "result": {}}
    if method == "tools/list":
        return None if is_notification else {"jsonrpc": "2.0", "id": req_id,
                                             "result": {"tools": _TOOLS}}
    if method == "tools/call":
        params = req.get("params") or {}
        try:
            result = _call_tool(params.get("name") or "",
                                params.get("arguments") or {})
        except Exception as exc:  # noqa: BLE001
            result = {"content": [{"type": "text", "text": f"Tool error: {exc}"}],
                      "isError": True}
        return None if is_notification else {"jsonrpc": "2.0", "id": req_id,
                                             "result": result}
    if is_notification:
        return None
    return {"jsonrpc": "2.0", "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"}}


def serve() -> None:
    """Read newline-delimited JSON-RPC from stdin, write responses to stdout."""
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        try:
            response = handle_request(req)
        except Exception as exc:  # noqa: BLE001 - never kill the server
            response = {"jsonrpc": "2.0", "id": None,
                        "error": {"code": -32603, "message": str(exc)}}
        if response is not None:
            sys.stdout.write(json.dumps(response) + "\n")
            sys.stdout.flush()
