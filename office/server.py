#!/usr/bin/env python3
"""AI office: receives Claude Code hook events on POST /event, streams them to the page over SSE.

Stdlib only. Binds 127.0.0.1. Run: python3 office/server.py [--port 4317]
"""
import itertools
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import projects as project_list

PORT = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 4317
HERE = os.path.dirname(os.path.abspath(__file__))
MAX_BODY = 1 << 20
STALE_SECONDS = 2 * 3600

lock = threading.Lock()
agents = {}   # key "session:agent_id|main" -> state dict
log = []      # recent events, newest last
clients = []  # one queue per SSE connection
models = {}   # session -> main model, from SessionStart


def transcript_model(path):
    """Model of a session that started before the office did: the last one named in its transcript."""
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 400_000))
            found = re.findall(rb'"model":"(claude-[^"]+)"', f.read())
        return found[-1].decode() if found else None
    except OSError:
        return None


def agent_model(cwd, role):
    """Model named in the agent's frontmatter (project's own file wins), None for inherit/unknown."""
    if role == "agy":
        return os.environ.get("AGY_MODEL", "gemini-4-neon-medium")  # same default as handoff_to_agy.py
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", role or ""):
        return None
    for base in (os.path.join(cwd, ".claude", "agents"), os.path.expanduser("~/.claude/agents")):
        try:
            with open(os.path.join(base, role + ".md")) as f:
                head = f.read(4000).split("---")
        except OSError:
            continue
        m = re.search(r"^model:\s*(\S+)", head[1] if len(head) > 2 else "", re.M)
        return m.group(1) if m and m.group(1) != "inherit" else None
    return None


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
    cwd = str(ev.get("cwd", "")).rstrip("/")
    # a worktree (<repo>/.worktrees/<name>) belongs to its repo's project
    project = os.path.basename(cwd.split("/.worktrees/")[0]) or "?"
    agent_id = ev.get("agent_id")
    role = ev.get("agent_type") if agent_id else "main"
    key = f"{session}:{agent_id or 'main'}"
    main_key = f"{session}:main"
    out = {"t": time.time(), "kind": kind, "key": key, "role": role, "project": project}
    tool = ev.get("tool_name", "")
    inp = ev.get("tool_input") or {}

    if kind == "SessionStart" and ev.get("model"):
        models[session] = str(ev["model"])
    elif session not in models and ev.get("transcript_path"):
        models[session] = transcript_model(str(ev["transcript_path"]))
    out["model"] = models.get(session) if role == "main" else (agent_model(str(ev.get("cwd", "")), role) or models.get(session))
    if role == "agy" and ev.get("model"):
        out["model"] = str(ev["model"])  # agy's own hook names the model it is running

    if kind == "SessionStart":
        out.update(status="idle", action="mở phiên " + str(ev.get("source", "")), with_="")
    elif kind == "UserPromptSubmit" and str(ev.get("prompt", "")).lstrip().startswith("<"):
        out.update(status="working", action="nhận thông báo hệ thống")  # task notifications, not the user
    elif kind == "UserPromptSubmit":
        out.update(status="working", action="nhận việc: " + short(ev.get("prompt"), 60), with_="Giám đốc",
                   edge={"from": "user", "to": key, "label": short(ev.get("prompt"), 40)})
    elif kind == "PreToolUse":
        out.update(status="working", action=describe(tool, inp))
        if tool in ("Agent", "Task"):
            out["edge"] = {"from": key, "to_role": inp.get("subagent_type") or "general-purpose",
                           "label": short(inp.get("description"), 40)}
            out["with_"] = out["edge"]["to_role"]
        elif tool == "SendMessage" and inp.get("to"):
            out["edge"] = {"from": key, "to_role": str(inp["to"]), "label": short(inp.get("message"), 40)}
            out["with_"] = str(inp["to"])
    elif kind == "SubagentStart":
        out.update(status="working", action="bắt đầu", with_="main")
    elif kind == "SubagentStop":
        out.update(status="done", action="xong, báo cáo", with_="main",
                   edge={"from": key, "to": main_key, "label": "báo cáo"})
    elif kind == "Notification":
        out.update(status="waiting", action="chờ bạn: " + short(ev.get("message"), 50))
    elif kind == "Stop":
        out.update(status="idle", action="xong lượt", with_="")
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
            prev = agents.get(out["key"], {})
            # "with" = who this agent is talking to; kept until an event changes it
            out["with"] = out.pop("with_") if "with_" in out else prev.get("with", "")
            agents[out["key"]] = {k: out.get(k) for k in ("key", "role", "project", "status", "action", "t", "model", "with")}
        log.append(out)
        del log[:-200]
        for q in list(clients):
            q.put(out)


_projects = {"t": 0, "data": []}
_projects_lock = threading.Lock()  # separate, so a slow `gh` never blocks hook events


def cached_projects():
    """git + gh take a second or two, so refresh at most every 5 minutes."""
    with _projects_lock:
        if time.time() - _projects["t"] > 300:
            _projects.update(t=time.time(), data=project_list.collect())
        return _projects["data"]


# ---------- tasks: run `claude -p` in a project from the page ----------
tasks = {}  # id -> dict; "proc" is internal and never sent to the page
task_lock = threading.Lock()
task_ids = itertools.count(int(time.time() * 1000))
ROLES = {"ba", "dev", "reviewer", "tester", "techlead", "marketing"}
PERMISSION = os.environ.get("OFFICE_PERMISSION", "acceptEdits")  # headless runs cannot ask; anything not allowed is denied


def project_dir(name):
    d = project_list.ROOT / str(name)
    ok = re.fullmatch(r"[\w. -]{1,100}", str(name)) and not str(name).startswith(".") and d.resolve().parent == project_list.ROOT.resolve()
    return d if ok and (d / ".git").exists() else None


def run_task(t, resume=None):
    cmd = ["claude", "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", PERMISSION]
    if resume:
        cmd += ["--resume", resume]
    elif t["agent"] in ROLES:
        cmd += ["--agent", t["agent"]]
    prompt = t["prompt"] if resume or t["agent"] in ROLES else "/team " + t["prompt"]
    t.update(status="running", result="", error="", denied=[], t=time.time())
    try:
        t["proc"] = p = subprocess.Popen(cmd + ["--", prompt], cwd=t["dir"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    except OSError as e:
        t.update(status="error", error=str(e))
        return
    threading.Thread(target=watch_task, args=(t, p), daemon=True).start()


def watch_task(t, p):
    for line in p.stdout:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        t["session"] = ev.get("session_id") or t.get("session")
        if ev.get("type") == "result":
            t["result"] = str(ev.get("result") or "")[:20000]
            t["error"] = "; ".join(map(str, ev.get("errors") or []))[:500] if ev.get("is_error") else ""
            t["denied"] = [str(d.get("tool_name")) for d in ev.get("permission_denials") or []][:10]
    p.wait()
    if t.get("proc") is not p:  # a newer run (reply after Stop) owns this task now
        return
    t["t"] = time.time()
    if t["status"] != "stopped":
        t["status"] = "error" if t["error"] or p.returncode else "done"


def start_task(body):
    d = project_dir(body.get("project"))
    prompt = str(body.get("prompt") or "").strip()[:20000]
    if not d or not prompt:
        return None
    with task_lock:
        old = tasks.get(str(body.get("resume") or ""))
    if old:  # a reply continues the same session, so the director can approve a DR the team stopped on
        if old["status"] == "running" or not old.get("session") or old["proc"].poll() is None:
            return None
        old["prompt"] = prompt
        run_task(old, resume=old["session"])
        return old
    t = {"id": str(next(task_ids)), "project": d.name, "dir": str(d), "agent": str(body.get("agent") or "team"),
         "prompt": prompt, "session": None, "started": time.time()}
    with task_lock:
        tasks[t["id"]] = t
        for k in [k for k in sorted(tasks)[:-30] if tasks[k]["status"] != "running"]:
            del tasks[k]
    run_task(t)
    return t


def task_list():
    with task_lock:
        items = list(tasks.values())
    return [{k: v for k, v in t.items() if k not in ("proc", "dir")} for t in sorted(items, key=lambda t: -t["started"])]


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

    def reply(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def task_post(self, ev):
        if self.path == "/task":
            t = start_task(ev)
            return (200, {"id": t["id"]}) if t else (400, {"error": "Chọn dự án có sẵn trên máy và nhập việc cần giao."})
        t = tasks.get(self.path.split("/")[2])
        if t and t["status"] == "running":
            t["status"] = "stopped"
            t["proc"].terminate()
        return 200, {}

    def do_POST(self):
        if self.path not in ("/event", "/task") and not re.fullmatch(r"/task/\d+/stop", self.path):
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
        if self.path != "/event":
            return self.reply(*self.task_post(ev))
        apply(reduce(ev))
        self.send_response(204)
        self.end_headers()

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            # same page as the phone artifact; the artifact host adds this skeleton itself
            with open(os.path.join(HERE, "app.html"), "rb") as f:
                body = (b'<!doctype html><html lang="vi"><head><meta charset="utf-8"><meta name="viewport" '
                        b'content="width=device-width,initial-scale=1,viewport-fit=cover"></head><body>' + f.read() + b"</body></html>")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/tasks":
            self.reply(200, task_list())
        elif self.path == "/projects":
            body = json.dumps(cached_projects(), ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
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
    assert reduce({"hook_event_name": "Stop", "session_id": "s2", "cwd": "/p/tt/.worktrees/issue-47"})["project"] == "tt"
    assert agent_model("/nope", "../etc") is None and agent_model("/nope", "agy").startswith("gemini-")
    apply(reduce(ev)); assert agents["s1:main"]["with"] == "dev"
    assert project_dir("../etc") is None and project_dir("nope-xyz") is None and start_task({"project": "..", "prompt": "x"}) is None
    print("selftest ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
        sys.exit()
    ThreadingHTTPServer.daemon_threads = True
    print(f"AI office: http://127.0.0.1:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
