"""/ask: a question on the side, answered from the conversation while the agent keeps working.

The same feature as Claude Code's own /btw, over the CLI's own request. The session the Studio
already talks to takes `control_request {subtype: side_question, question, history}` on its stdin at
any moment - in the middle of a tool call, while it writes, or idle - and answers with a
`control_response`. Measured on 2.1.347: 1.0 to 1.6 s during a 25 s command. The main turn is not
touched, the transcript gets no line, and the helper has no tools.

No session running (an idle chat the reaper closed, a chat not opened since a restart, or an older
conversation shown beside a running one): a second CLI opens the same conversation with
--no-session-persistence, answers, and goes. It never becomes the live session, so it cannot
replace one that works.

Codex has no such request. `codex_app.side_question` asks a temporary fork of the thread instead.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
import time
import uuid
from pathlib import Path

from .config import DATA_DIR

KEEP = 20               # exchanges the next question can see, and that can be reopened (as the CLI)
SESSIONS = 8            # conversations of one project whose exchanges are kept
TIMEOUT = 180.0
_DIR = DATA_DIR / "btw-side"
_lock = threading.RLock()
_waiting: dict[str, dict] = {}          # request id -> its answer, its state, and how to stop it


class Cancelled(Exception):
    pass


# ------------------------------------------------------------------ waiting for an answer
def _register(rid: str, feed: str) -> dict:
    with _lock:
        for old in [k for k, v in _waiting.items() if v["ev"].is_set() and time.time() - v["at"] > 600]:
            _waiting.pop(old)           # a cancel that came after its question had ended
        w = _waiting.setdefault(rid, {"ev": threading.Event(), "answer": "", "error": "",
                                      "stopped": False, "at": time.time()})
        w["feed"] = feed
        return w


def busy(feed: str) -> bool:
    """A question is open on this session, so it is not idle (the reaper asks)."""
    with _lock:
        return any(w.get("feed") == feed and not w["ev"].is_set() for w in _waiting.values())


def on_event(ev: dict) -> None:
    """A `control_response` line from any session. Ids that are not ours are ignored."""
    r = ev.get("response") or {}
    with _lock:
        w = _waiting.get(str(r.get("request_id") or ""))
    if w is None or w["ev"].is_set():
        return
    if r.get("subtype") == "success":
        w["answer"] = str((r.get("response") or {}).get("response") or "").strip()
        if not w["answer"]:
            w["error"] = "No answer came back. Ask again, or ask in the main chat."
    else:
        w["error"] = str(r.get("error") or "The side question failed.")
        w["stopped"] = r.get("error_code") == "side_question_cancelled"
    w["ev"].set()


def _wait(w: dict, gone, timeout: float = TIMEOUT) -> str:
    end = time.time() + timeout
    while not w["ev"].wait(0.25):
        if gone():
            if w["ev"].wait(0.5):       # its last line can still be on the way
                break
            raise RuntimeError("The session stopped before it answered. Ask again.")
        if time.time() > end:
            raise RuntimeError("No answer after %d seconds. Ask again." % timeout)
    if w["stopped"]:
        raise Cancelled()
    if w["error"]:
        err = w["error"]
        if "unsupported control request" in err.lower():
            err = "This Claude Code version has no side questions. Update Claude Code, then ask again."
        raise RuntimeError(err)
    return w["answer"]


def _request(rid: str, question: str, history: list) -> bytes:
    req: dict = {"subtype": "side_question", "question": question}
    if history:
        req["history"] = history
    return (json.dumps({"type": "control_request", "request_id": rid, "request": req},
                       ensure_ascii=False) + "\n").encode("utf-8")


def _cancel_line(rid: str) -> bytes:
    return (json.dumps({"type": "control_cancel_request", "request_id": rid}) + "\n").encode("utf-8")


def cancel(rid: str) -> dict:
    """Stop waiting, and tell whoever is answering to stop too."""
    w = _register(rid, "")              # a cancel can arrive before its question does
    stop = w.get("stop")
    w["stopped"] = True
    w["ev"].set()
    if stop:
        try:
            stop()
        except Exception:  # noqa: BLE001 - the popup is closed either way
            pass
    return {"ok": True}


# ------------------------------------------------------------------ who answers
def _ask_live(live, w: dict, rid: str, question: str, history: list) -> str:
    from . import cc_session
    w["stop"] = lambda: cc_session.write_control(live, _cancel_line(rid))
    if not cc_session.write_control(live, _request(rid, question, history)):
        raise RuntimeError("The session stopped. Ask again.")
    return _wait(w, lambda: not live.alive or live.proc.poll() is not None)


def _ask_copy(w: dict, rid: str, question: str, history: list, args: list, cwd: str, env: dict) -> str:
    """A second CLI on the same conversation. It saves nothing and ends with its stdin."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(args + ["--no-session-persistence"], cwd=cwd, env=env, creationflags=flags,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    tail: list[str] = []

    def read() -> None:
        for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("{"):
                if line:
                    tail.append(line[:300])
                    del tail[:-3]
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "control_response":
                on_event(ev)

    threading.Thread(target=read, daemon=True).start()
    try:
        proc.stdin.write(_request(rid, question, history))
        proc.stdin.flush()
        try:
            return _wait(w, lambda: proc.poll() is not None)
        except RuntimeError as e:
            raise RuntimeError(tail[-1] if (tail and proc.poll() is not None) else str(e)) from None
    except OSError:
        raise RuntimeError(tail[-1] if tail else "Claude could not open this conversation.") from None
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(4)
        except subprocess.TimeoutExpired:
            from . import cc_session
            cc_session._force_kill_tree(proc.pid)


def _ask_codex(project_id: str, sid: str, question: str, earlier_ones: list, rid: str, path: str) -> dict:
    from . import codex_app
    return codex_app.side_question(project_id, sid, question, earlier_ones, rid, path)


def ask(project_id: str, question: str, rid: str = "", agent: str = "claude", model: str = "default",
        effort: str = "default", permission_mode: str = "default", session: str = "", path: str = "") -> dict:
    from . import agents, cc_session, mission
    question = (question or "").strip()
    if not question:
        return {"ok": False, "error": "Usage: /ask <your question>"}
    rid = rid or "btw-" + uuid.uuid4().hex
    started = time.time()
    try:
        if agent == "codex":
            from . import codex_app
            feed = "codex--" + codex_app.bare(project_id)
            w = _register(rid, feed)
            if w["stopped"]:
                raise Cancelled()
            sid = codex_app.thread_of(project_id, session)
            if not sid:
                raise RuntimeError("This chat has no messages yet, so there is nothing to ask about.")
            w["stop"] = lambda: codex_app.side_cancel(rid)
            got = _ask_codex(project_id, sid, question, history(feed, sid), rid, path)
            if w["stopped"] or got.get("cancelled"):
                raise Cancelled()
            if not got.get("answer"):
                raise RuntimeError(got.get("error") or "Codex gave no answer.")
            return _done(feed, sid, rid, question, got["answer"], started)
        alt = cc_session.alt_agent(agent)
        if agent != "claude" and not alt:
            name = (agents.spec(agent) or {}).get("name") or agent
            raise RuntimeError(f"{name} cannot answer side questions. /ask works with Claude, Codex and "
                               "the engines that run on Claude Code.")
        feed = (alt[0] + project_id.removeprefix(alt[0])) if alt else project_id
        w = _register(rid, feed)
        if w["stopped"]:
            raise Cancelled()
        live = cc_session._live.get(feed)
        if live is not None and live.alive and live.proc.poll() is None and (
                not session or session == (live.session_id or session)):
            sid = live.session_id or session or cc_session._resolve(feed)[1] or ""
            return _done(feed, sid, rid, question, _ask_live(live, w, rid, question, history(feed, sid)), started)
        cwd, newest = cc_session._resolve(feed)
        if not (cwd and Path(cwd).is_dir()):
            cwd = path if (path and Path(path).is_dir()) else ""
        sid = session or newest or ""
        if not sid or not cwd:
            raise RuntimeError("This chat has no messages yet, so there is nothing to ask about.")
        exe = agents.detect("claude")
        if not exe:
            raise RuntimeError("Claude Code is not installed.")
        one_m = None if alt else cc_session._resolve_window(feed, sid, False)
        if not alt:
            model = cc_session._apply_1m(model, one_m)
        args = cc_session._claude_stream_args(exe, sid, model, cc_session.forced_mode(permission_mode, agent),
                                              False, effort, feed, cwd, one_m)
        env = cc_session.session_env(feed, model, one_m)
        env.pop("ASSET_STUDIO_CC", None)     # that marker names a live chat; this copy is not one
        answer = _ask_copy(w, rid, question, history(feed, sid), args, cwd, env)
        return _done(feed, sid, rid, question, answer, started)
    except Cancelled:
        return {"ok": False, "cancelled": True, "id": rid, "error": "Cancelled"}
    except Exception as e:  # noqa: BLE001 - shown in the popup
        return {"ok": False, "id": rid, "error": str(e) or type(e).__name__}
    finally:
        with _lock:
            _waiting.pop(rid, None)


# ------------------------------------------------------------------ the earlier ones
def _file(feed: str) -> Path:
    return _DIR / (hashlib.sha256(os.path.normcase(feed).encode("utf-8")).hexdigest()[:32] + ".json")


def _load(feed: str) -> dict:
    try:
        d = json.loads(_file(feed).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(feed: str, d: dict) -> None:
    f = _file(feed)
    if not d:
        f.unlink(missing_ok=True)
        return
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, f)


def history(feed: str, sid: str) -> list:
    """The earlier exchanges as the CLI takes them, so "and the other one?" has something to mean."""
    with _lock:
        return [{"question": r["question"], "response": r["answer"]} for r in _load(feed).get(sid, [])][-KEEP:]


def _done(feed: str, sid: str, rid: str, question: str, answer: str, started: float) -> dict:
    row = {"id": rid, "question": question, "answer": answer, "at": started,
           "seconds": round(time.time() - started, 1)}
    with _lock:
        d = _load(feed)
        rows = (d.pop(sid, []) + [row])[-KEEP:]
        d[sid] = rows                                   # newest conversation last
        for old in list(d)[:-SESSIONS]:
            d.pop(old)
        try:
            _save(feed, d)
        except OSError:
            pass                                        # the answer matters more than its copy
    return {"ok": True, "session": sid, **row}


def _where(project_id: str, agent: str, session: str) -> tuple[str, str]:
    from . import cc_session
    if agent == "codex":
        from . import codex_app
        return "codex--" + codex_app.bare(project_id), codex_app.thread_of(project_id, session)
    alt = cc_session.alt_agent(agent)
    feed = (alt[0] + project_id.removeprefix(alt[0])) if alt else project_id
    live = cc_session._live.get(feed)
    return feed, session or (live.session_id if live is not None else "") or cc_session._resolve(feed)[1] or ""


def earlier(project_id: str, agent: str = "claude", session: str = "") -> dict:
    feed, sid = _where(project_id, agent, session)
    with _lock:
        return {"session": sid, "items": _load(feed).get(sid, []) if sid else []}


def clear(project_id: str, agent: str = "claude", session: str = "") -> dict:
    feed, sid = _where(project_id, agent, session)
    with _lock:
        d = _load(feed)
        if d.pop(sid, None) is not None:
            _save(feed, d)
    return {"ok": True}
