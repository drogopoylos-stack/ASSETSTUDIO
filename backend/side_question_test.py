"""/ask: A QUESTION ON THE SIDE MUST NEVER TOUCH THE TURN THAT IS RUNNING.

The question goes to the running session as a control request, so nothing about the turn may change:
no busy state, no timer, no message. A chat with no running session is answered by a second CLI that
must end afterwards and must never become the live session. Codex gets a temporary fork.

Nothing here talks to a model: the session is a stand-in, the second CLI is a small script.
"""
import io
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

_tmp = tempfile.TemporaryDirectory()
os.environ["ASSET_STUDIO_DATA"] = _tmp.name
sys.path.insert(0, ".")
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from asset_studio import agents, cc_session as cc, codex_app      # noqa: E402
from asset_studio import side_question as sq                                      # noqa: E402

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  PASS  %s" % name)
    else:
        fail += 1
        print("  FAIL  %s  %s" % (name, extra))


class _Proc:
    """Answers a control request the way the CLI does, a moment later, through the live reader."""
    def __init__(self, reply=lambda req: {"response": {"response": "It is 42.", "synthetic": False}}):
        self.lines, self.reply, self.dead, self.stdin, self.pid = [], reply, None, self, 0

    def poll(self):
        return self.dead

    def flush(self):
        pass

    def write(self, data):
        ev = json.loads(data.decode("utf-8"))
        self.lines.append(ev)
        if ev["type"] == "control_cancel_request":
            return
        got = self.reply(ev["request"])
        if got is None:
            return
        out = {"type": "control_response", "response": {"subtype": "success", **got, "request_id": ev["request_id"]}}
        threading.Timer(0.05, lambda: sq.on_event(out)).start()


class _Live:
    def __init__(self, sid="s1", **kw):
        self.lock, self.alive, self.inbox, self.proc = threading.RLock(), True, "", _Proc(**kw)
        self.session_id, self.turn_active, self.last_write, self.last_result = sid, True, 111.0, 5.0


def live(pid="p1", **kw):
    v = _Live(**kw)
    cc._live[pid] = v
    return v


work = Path(_tmp.name) / "work"
work.mkdir()

print("The running session answers, and its turn does not change")
v = live()
r = sq.ask("p1", "  what is it?  ", rid="a1")
check("the answer comes back", r["ok"] and r["answer"] == "It is 42." and r["session"] == "s1", r)
check("the question is sent trimmed, as a side question",
      v.proc.lines[0]["request"] == {"subtype": "side_question", "question": "what is it?"}, v.proc.lines)
check("no turn started and no timer moved", (v.turn_active, v.last_write, v.last_result) == (True, 111.0, 5.0))
check("nothing is left open", not sq._waiting and not sq.busy("p1"))

print("The next question knows the earlier ones")
sq.ask("p1", "and the other?", rid="a2")
check("history goes along", v.proc.lines[1]["request"].get("history")
      == [{"question": "what is it?", "response": "It is 42."}], v.proc.lines[1])
check("bare /ask finds them", [i["question"] for i in sq.earlier("p1")["items"]] == ["what is it?", "and the other?"])
for n in range(25):
    sq.ask("p1", "q%d" % n)
check("at most 20 are kept", len(sq.earlier("p1")["items"]) == 20 and len(v.proc.lines[-1]["request"]["history"]) == 20)
check("another conversation has its own", sq.earlier("p1", session="s2")["items"] == [])
sq.clear("p1")
check("clear forgets them", sq.earlier("p1")["items"] == [])

print("A question can fail, and can be cancelled")
live(reply=lambda q: {"subtype": "error", "error": "Unsupported control request subtype: side_question"})
r = sq.ask("p1", "x")
check("an old CLI is named as the reason", not r["ok"] and "Update Claude Code" in r["error"], r)
live(reply=lambda q: {"response": {"response": None}})
check("an empty answer is an error", "No answer" in sq.ask("p1", "x")["error"])
check("an empty question says how to use it", "Usage: /ask" in sq.ask("p1", "  ")["error"])
check("a failed one is not kept", sq.earlier("p1")["items"] == [])
v = live(reply=lambda q: None)
got = {}
t = threading.Thread(target=lambda: got.update(sq.ask("p1", "slow", rid="c1")))
t.start()
time.sleep(0.3)
check("an open question keeps the session from the idle reaper", sq.busy("p1"))
sq.cancel("c1")
t.join(3)
check("cancel ends the wait", got.get("cancelled") is True, got)
check("cancel reaches the CLI", v.proc.lines[-1] == {"type": "control_cancel_request", "request_id": "c1"}, v.proc.lines)
n = len(v.proc.lines)
sq.cancel("c2")
check("a cancel that comes first wins", sq.ask("p1", "late", rid="c2").get("cancelled") and len(v.proc.lines) == n)
v = live(reply=lambda q: None)
threading.Timer(0.4, lambda: setattr(v.proc, "dead", 1)).start()
t0 = time.time()
r = sq.ask("p1", "x")
check("a session that ends does not leave the popup waiting", "stopped" in r["error"] and time.time() - t0 < 4, r)

print("No running session: a second CLI answers and goes")
fake = Path(_tmp.name) / "cli.py"
fake.write_text("""import json, sys, pathlib
sys.stdin.reconfigure(encoding="utf-8")
pathlib.Path(sys.argv[1]).write_text(json.dumps(sys.argv[2:]))
print("warning: something on stderr", flush=True)
for line in sys.stdin:
    ev = json.loads(line)
    print(json.dumps({"type": "system", "subtype": "init"}), flush=True)
    print(json.dumps({"type": "control_response", "response": {"subtype": "success", "request_id": ev["request_id"],
          "response": {"response": "copy: " + ev["request"]["question"]}}}), flush=True)
""", encoding="utf-8")
argv = Path(_tmp.name) / "argv.json"
asked = {}


def args_for(exe, sid, *rest):
    asked["sid"] = sid
    return [sys.executable, str(fake), str(argv)]


cc._live.clear()
with patch.object(agents, "detect", return_value="claude"), patch.object(cc, "_claude_stream_args", args_for), \
        patch.object(cc, "_resolve", return_value=(str(work), "old-session")), \
        patch.object(cc, "session_env", return_value=dict(os.environ)):
    r = sq.ask("p2", "héllo ‘quoted’")
    check("it answers from the saved conversation", r["ok"] and r["answer"] == "copy: héllo ‘quoted’"
          and asked["sid"] == "old-session", r)
    check("it saves nothing", "--no-session-persistence" in json.loads(argv.read_text()))
    check("it never becomes the live session", not cc._live)
    live("p2", sid="now")
    r = sq.ask("p2", "older chat", session="older")
    check("an older chat beside a running one is not answered by the running one",
          r["answer"] == "copy: older chat" and asked["sid"] == "older", r)
    cc._live.clear()
    fake.write_text("print('Error: No conversation found with session ID')\n", encoding="utf-8")
    r = sq.ask("p2", "x")
    check("a CLI that cannot open it says why", "No conversation found" in r["error"], r)
with patch.object(cc, "_resolve", return_value=("", None)):
    check("an empty chat says so", "no messages yet" in sq.ask("p3", "x")["error"])
check("an agent without the feature says so", "cannot answer side questions" in sq.ask("p3", "x", agent="gemini")["error"])

print("Codex answers from a temporary fork")


class _Srv:
    def __init__(self, answer="from the fork"):
        self.calls, self.answer = [], answer

    def request(self, method, params, timeout=0):
        self.calls.append((method, params))
        if method == "thread/fork":
            return {"thread": {"id": "fork-1"}, "model": "gpt-x"}
        if method == "turn/start":
            if self.answer:
                w = codex_app._WAITERS["fork-1"]
                w["texts"].append(self.answer)
                w["ev"].set()
            return {"turn": {"id": "turn-1"}}
        return {}


def codex(srv, **kw):
    with patch.object(codex_app, "server", return_value=srv), patch.object(codex_app, "_read_account", return_value={}), \
            patch.object(codex_app, "ready_to_chat", return_value=True), patch.object(codex_app, "fit_effort", return_value="low"):
        return codex_app.side_question("demo", "main-thread", "why?", [{"question": "q", "response": "a"}], "r1", str(work), **kw)


s = _Srv()
r = codex(s)
fork, turn = s.calls[0][1], s.calls[1][1]
check("the answer comes back", r == {"answer": "from the fork"}, r)
check("the fork is temporary, read-only and asks nothing", fork["threadId"] == "main-thread" and fork["ephemeral"]
      and fork["sandbox"] == "read-only" and fork["approvalPolicy"] == "never", fork)
check("only the fork gets a turn", turn["threadId"] == "fork-1")
check("the earlier one goes along", "Earlier side question: q" in json.dumps(turn["input"]))
s = _Srv(answer="")
r = codex(s, timeout=0.2)
check("no answer in time stops the fork", "in time" in r["error"] and s.calls[-1][0] == "turn/interrupt", (r, s.calls[-1]))
check("nothing is left open", not codex_app._SIDE and not codex_app._WAITERS)

print("\n%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
