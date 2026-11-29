#!/usr/bin/env python3
"""AI office: receives Claude Code hook events on POST /event, streams them to the page over SSE.

Stdlib only. Binds 127.0.0.1. Run: python3 office/server.py [--port 4317]
"""
import json
import os
import queue
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 4317
HERE = os.path.dirname(os.path.abspath(__file__))
MAX_BODY = 1 << 20
STALE_SECONDS = 2 * 3600

lock = threading.Lock()
agents = {}   # key "session:agent_id|main" -> state dict
log = []      # recent events, newest last
clients = []  # one queue per SSE connection


def short(text, n=70):
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def describe(tool, inp):
    """One short line for what a tool call is doing. Keeps payloads (file contents, prompts) out of the page."""
    inp = inp if isinstance(inp, dict) else {}
    name = tool.split("__")[-1] if tool.startswith("mcp__") else tool
    if tool in ("Agent", "Task"):
        return f"giao việc → {inp.get('subagent_type') or 'general-purpose'}: {short(inp.get('description'), 50)}"
    if tool == "Bash":
        return "Bash · " + short(inp.get("description") or inp.get("command"), 60)
    for key in ("file_path", "notebook_path", "path"):
        if inp.get(key):
            return f"{name} · {os.path.basename(str(inp[key]).rstrip('/'))}"
    for key in ("pattern", "skill", "url", "query", "to"):
        if inp.get(key):
            return f"{name} · {short(inp[key], 50)}"
    return name


def reduce(ev):
    """Turn a raw hook payload into a small state change + optional message edge."""
    kind = ev.get("hook_event_name", "")
    session = str(ev.get("session_id", "?"))
    project = os.path.basename(str(ev.get("cwd", "")).rstrip("/")) or "?"
    agent_id = ev.get("agent_id")
    role = ev.get("agent_type") if agent_id else "main"
    key = f"{session}:{agent_id or 'main'}"
    main_key = f"{session}:main"
    out = {"t": time.time(), "kind": kind, "key": key, "role": role, "project": project}
    tool = ev.get("tool_name", "")
    inp = ev.get("tool_input") or {}

    if kind == "SessionStart":
        out.update(status="idle", action="mở phiên " + str(ev.get("source", "")))
    elif kind == "UserPromptSubmit" and str(ev.get("prompt", "")).lstrip().startswith("<"):
        out.update(status="working", action="nhận thông báo hệ thống")  # task notifications, not the user
    elif kind == "UserPromptSubmit":
        out.update(status="working", action="nhận việc: " + short(ev.get("prompt"), 60),
                   edge={"from": "user", "to": key, "label": short(ev.get("prompt"), 40)})
    elif kind == "PreToolUse":
        out.update(status="working", action=describe(tool, inp))
        if tool in ("Agent", "Task"):
            out["edge"] = {"from": key, "to_role": inp.get("subagent_type") or "general-purpose",
                           "label": short(inp.get("description"), 40)}
        elif tool == "SendMessage" and inp.get("to"):
            out["edge"] = {"from": key, "to_role": str(inp["to"]), "label": short(inp.get("message"), 40)}
    elif kind == "SubagentStart":
        out.update(status="working", action="bắt đầu")
    elif kind == "SubagentStop":
        out.update(status="done", action="xong, báo cáo",
                   edge={"from": key, "to": main_key, "label": "báo cáo"})
    elif kind == "Notification":
        out.update(status="waiting", action="chờ bạn: " + short(ev.get("message"), 50))
    elif kind == "Stop":
        out.update(status="idle", action="xong lượt")
    elif kind == "SessionEnd":
        out.update(status="gone", action="đóng phiên")
    else:
        out.update(status="working", action=kind)
    return out


def apply(out):
    with lock:
        if out["status"] == "gone":
            sess = out["key"].split(":")[0] + ":"
            for k in [k for k in agents if k.startswith(sess)]:
                del agents[k]
        else:
            agents[out["key"]] = {k: out[k] for k in ("key", "role", "project", "status", "action", "t")}
        log.append(out)
        del log[:-200]
        for q in list(clients):
            q.put(out)


def snapshot():
    now = time.time()
    with lock:
        for k in [k for k, a in agents.items() if now - a["t"] > STALE_SECONDS]:
            del agents[k]
        return {"kind": "snapshot", "agents": list(agents.values()), "log": log[-60:]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def parse_request(self):
        # Reject DNS-rebinding: a page on evil.example resolved to 127.0.0.1 still sends its own Host
        if not super().parse_request():
            return False
        if self.headers.get("Host") not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
            self.send_error(403)
            return False
        return True

    def do_POST(self):
        if self.path != "/event":
            return self.send_error(404)
        # JSON content type forces a CORS preflight, so other web pages cannot post fake events
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self.send_error(415)
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= MAX_BODY:
            return self.send_error(413)
        try:
            ev = json.loads(self.rfile.read(length))
            if not isinstance(ev, dict):
                raise ValueError
        except ValueError:
            return self.send_error(400)
        apply(reduce(ev))
        self.send_response(204)
        self.end_headers()

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/stream":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            q = queue.Queue()
            with lock:
                clients.append(q)
            try:
                self.wfile.write(f"data: {json.dumps(snapshot())}\n\n".encode())
                self.wfile.flush()
                while True:
                    try:
                        msg = f"data: {json.dumps(q.get(timeout=15))}\n\n"
                    except queue.Empty:
                        msg = ": ping\n\n"  # keeps the connection alive and detects closed tabs
                    self.wfile.write(msg.encode())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                with lock:
                    clients.remove(q)
        else:
            self.send_error(404)


def selftest():
    ev = {"hook_event_name": "PreToolUse", "session_id": "s1", "cwd": "/x/proj", "tool_name": "Agent",
          "tool_input": {"subagent_type": "dev", "description": "build it", "prompt": "SECRET"}}
    r = reduce(ev)
    assert r["key"] == "s1:main" and r["edge"]["to_role"] == "dev" and "SECRET" not in json.dumps(r)
    r = reduce({"hook_event_name": "PreToolUse", "session_id": "s1", "agent_id": "a1", "agent_type": "dev",
                "tool_name": "Read", "tool_input": {"file_path": "/a/b/c.py"}})
    assert r["key"] == "s1:a1" and r["role"] == "dev" and r["action"] == "Read · c.py"
    r = reduce({"hook_event_name": "SubagentStop", "session_id": "s1", "agent_id": "a1", "agent_type": "dev"})
    assert r["edge"]["to"] == "s1:main" and r["status"] == "done"
    print("selftest ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
        sys.exit()
    ThreadingHTTPServer.daemon_threads = True
    print(f"AI office: http://127.0.0.1:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
