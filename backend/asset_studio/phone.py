"""The Studio on your phone: a small, separate door with a lock.

THE MAIN PORT HAS NO LOGIN, so it must never face the network: whoever reaches it runs agents on this
PC. The phone therefore gets its own server on its own port, off until the user switches it on, and
that server knows only what a phone needs: list the chats, read one, send to one (words, a picture),
choose its agent and model, stop it, see the media and the changed files it names (phone_media.py), and be
told when it is done (phone_push.py). Nothing else of the Studio exists there, not even behind an error.

THE SECOND KIND OF VISITOR is another person's Studio that shares a to-do list with this one (together.py).
It knocks at /api/peer/ with a key of its own. A phone's key does not open that, and its key opens no chat.

PAIRING. Settings -> Phone makes a code. It works once, for five minutes, and a few wrong guesses kill
it. The phone trades it for a random key of its own, kept in an HttpOnly cookie; this PC keeps only the
key's SHA-256. Every Studio makes its own codes, so a phone can only reach the PC that paired it.
Removing a phone in Settings locks it out at its next request.

WHO CAN KNOCK. Private addresses: the home network and Tailscale (100.64.0.0/10). A port that a router
forwards by accident still answers nobody from the internet. The name in the Host header must be an IP,
this PC's own name, or the one public name the user switched on (phone_away.py). That stops a web page
from reaching in through a renamed domain.

WHAT IT DOES NOT PROTECT AGAINST. At home without the public address the page is plain HTTP, like every
address on a home network, so someone on the same Wi-Fi with the right tools could listen.

WHICH SETTINGS A MESSAGE USES. The same as the last one sent in that folder from the PC (note_send): a
send with another model or approval mode restarts the session with them, so a phone must not guess.
The phone may choose the agent, the model and the effort, from the lists this PC offers. The approval
mode is the PC's alone: a lost phone must not be able to take the brakes off.
"""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import os
import re
import secrets
import socket
import threading
import time
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import phone_media, phone_push, together
from .config import DATA_DIR, settings

WEB = Path(__file__).with_name("phone_web")
_DIR = DATA_DIR / "phone"
_DEVICES = _DIR / "devices.json"
_LAST = _DIR / "last_send.json"
COOKIE = "studio_phone"
KEY_DAYS = 180                                    # without use; a phone in use stays connected
CODE_LIFE = 300.0
CODE_TRIES = 8                      # wrong guesses, from anybody, before the code dies
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"      # nothing that reads like something else
MAX_BODY = 200_000
MAX_SOUND = 6_000_000                # three minutes of speech from any phone
MAX_PICTURE = 5_000_000              # the phone makes a photo smaller before it sends it
LANGUAGES = ("el", "en")
HOLD = 20.0                          # how long an open chat waits for something new

def own_words(text: str) -> str:
    """The message as the user typed it, without the label of one sent while the agent worked."""
    from .cc_session import BTW_PREFIX, STEER_PREFIX
    t = (text or "").strip()
    if t.startswith((STEER_PREFIX, BTW_PREFIX)):
        _, gap, rest = t.partition("\n\n")
        t = rest if gap else t
    return re.sub(r"^/btw\b[ \t]*", "", t, flags=re.I).strip()


def live_status() -> dict:
    """cc_session.live_status, with what each busy conversation does now, under its feed id:
    `work` {feed id: {agent, activity, elapsed, subagents}} and `agent_feeds` {feed id: {count}}."""
    from . import cc_session, engines, mission
    st = cc_session.live_status()
    if "work" in st:
        return st
    busy, helpers = st.get("statuses") or {}, st.get("running_agents") or {}
    feeds = {pid: (mission.alt_prefix(pid) or "claude--")[:-2] for pid in list(cc_session._live)}
    for eng in engines.ALL:
        if eng is not engines.CLAUDE:
            try:
                feeds.update({eng.feed_id(bare): eng.id for bare, _, _ in eng.live_rows()})
            except Exception:
                continue
    # The bare folder id is busy when ANY engine works there, so Claude is asked by itself.
    others = {engines.bare_folder(f) for f, a in feeds.items() if a != "claude" and busy.get(f)}
    work = {}
    for fid, agent in feeds.items():
        if not busy.get(fid):
            continue
        live = cc_session.live_state(fid)
        if agent == "claude" and fid in others and not live.get("working"):
            continue
        work[fid] = {"agent": agent, "activity": live.get("activity") or "Working", "elapsed": live.get("elapsed") or 0,
                     "subagents": helpers.get(fid, 0)}
    return {**st, "work": work, "agent_feeds": {f: {"count": helpers[f]} for f in feeds if helpers.get(f)}}


_lock = threading.RLock()
_code: dict = {"value": "", "until": 0.0, "wrong": 0}
_server: dict = {"srv": None, "thread": None, "error": ""}


# --- small files -----------------------------------------------------------------
def _load(path: Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, path)


# --- pairing -----------------------------------------------------------------------
def new_code() -> dict:
    """A fresh code; the one before it stops working."""
    with _lock:
        _code.update(value="".join(secrets.choice(ALPHABET) for _ in range(8)),
                     until=time.time() + CODE_LIFE, wrong=0)
        return {"code": _code["value"][:4] + "-" + _code["value"][4:], "seconds": int(CODE_LIFE)}


def drop_code() -> None:
    with _lock:
        _code.update(value="", until=0.0, wrong=0)


def pair(code: str, name: str, ip: str) -> Optional[str]:
    """The key for a new phone, or None. The code is gone after the first right answer."""
    given = re.sub(r"[^A-Z0-9]", "", (code or "").upper())
    with _lock:
        if not _code["value"] or time.time() > _code["until"]:
            drop_code()
            return None
        if not secrets.compare_digest(given, _code["value"]):
            _code["wrong"] += 1
            if _code["wrong"] >= CODE_TRIES:
                drop_code()
            return None
        drop_code()
        key = secrets.token_urlsafe(32)
        devices = _load(_DEVICES)
        now = time.time()
        devices[secrets.token_hex(6)] = {
            "name": re.sub(r"[^\w .()'-]", "", name or "")[:40].strip() or "Phone",
            "hash": hashlib.sha256(key.encode()).hexdigest(), "paired": now, "seen": now, "ip": ip}
        _save(_DEVICES, devices)
        return key


def stale(d: dict) -> bool:
    """Not used for so long that it needs a new code. Each use starts the time again: a person who is
    outside cannot make a code."""
    return time.time() - max(float(d.get("seen") or 0), float(d.get("paired") or 0)) > KEY_DAYS * 86400


def device_for(key: str, ip: str = "") -> Optional[dict]:
    if not key:
        return None
    h = hashlib.sha256(key.encode()).hexdigest()
    with _lock:
        devices = _load(_DEVICES)
        for did, d in devices.items():
            if secrets.compare_digest(str(d.get("hash") or ""), h):
                now = time.time()
                if stale(d):
                    return None
                renew = now - float(d.get("cookie") or d.get("paired") or 0) > 86400
                if renew or now - float(d.get("seen") or 0) > 60 or (ip and ip != d.get("ip")):
                    d.update(seen=now, ip=ip or d.get("ip"), **({"cookie": now} if renew else {}))
                    _save(_DEVICES, devices)
                return {"id": did, "name": d.get("name") or "Phone", "renew": renew}
    return None


def devices() -> list[dict]:
    return sorted(({"id": i, "name": d.get("name"), "paired": d.get("paired"), "seen": d.get("seen"), "ip": d.get("ip"),
                    "notify": bool(d.get("push"))}
                   for i, d in _load(_DEVICES).items()), key=lambda d: -(d["seen"] or 0))


def forget(device_id: str) -> bool:
    with _lock:
        all_ = _load(_DEVICES)
        if all_.pop(device_id, None) is None:
            return False
        _save(_DEVICES, all_)
        return True


# --- which settings a message uses ---------------------------------------------------
def note_send(project_id: str, agent: str, model: str, mode: str, effort: str) -> None:
    """cc_session.send calls this for every accepted message. Never raises."""
    try:
        key = project_id.lower() + "|" + agent
        row = {"model": model or "default", "mode": mode or "", "effort": effort or "default"}
        with _lock:
            d = _load(_LAST)
            if d.get(key) != row:
                d.pop(key, None)
                d[key] = row
                _save(_LAST, dict(list(d.items())[-400:]))
    except Exception:
        pass


def send_settings(project_id: str, agent: str) -> dict:
    from . import cc_session, session_modes
    mode = session_modes.get(project_id, agent)      # the one picked for this folder, on any device
    row = _load(_LAST).get(project_id.lower() + "|" + agent)
    if row:
        return {**row, "mode": mode or row["mode"]}
    live = cc_session._live.get(project_id if agent == "claude" else f"{agent}--{project_id}")
    sig = getattr(live, "sig", None)
    if isinstance(sig, tuple) and len(sig) > 5:
        return {"model": sig[2], "mode": mode or sig[3], "effort": sig[5]}
    prefs = settings.get("ui_prefs") or {}
    return {"model": prefs.get("cc-model-" + agent) or "default",
            "mode": mode,                             # "" = cc_session.send chooses, as for any device
            "effort": prefs.get("cc-effort-" + agent) or "default"}


# --- what the phone sees ----------------------------------------------------------------
_TAG = re.compile(r"<[^>\n]{1,80}>|\[Image: ")


def _projects() -> dict[str, dict]:
    """Every chat the phone may name, by its canonical id. An id that is not here does not exist."""
    from . import mission, workspace
    out: dict[str, dict] = {}
    for p in mission.overview().get("projects") or []:
        if p.get("exists") and p.get("path"):
            out.setdefault(workspace._claude_id(p["path"]), p)
    return out


# What the desktop calls them, and the artwork it draws (ExplorerAgents.tsx, CodexPanel.tsx).
_LOOK = {"claude": ("Claude", "#d97757", "claude"), "codex": ("GPT", "#10b981", "codex"),
         "deepseek-harness": ("DeepSeek", "#4d8dff", "deepseek")}
_FIXED = {"kimi": [("default", "Kimi K3"), ("kimi-k2-turbo-preview", "Kimi K2 Turbo")],
          "qwen": [("default", "Qwen3.8 Max"), ("qwen3-max", "Qwen3 Max"), ("qwen3-coder-plus", "Qwen3 Coder Plus"),
                   ("qwen3-max-preview", "Qwen3 Max Preview")]}
_EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultracode")
_EFFORT = {"default": "Default", "none": "Off", "xhigh": "X-High"}


def _agents() -> dict[str, dict]:
    """The agents that can hold a chat, by id."""
    from . import agents
    out = {}
    first = ("claude", "codex", "deepseek-harness")                 # the desktop's order
    for a in sorted(agents.list_agents(), key=lambda a: first.index(a["id"]) if a["id"] in first else 9):
        if a.get("streams"):
            name, color, icon = _LOOK.get(a["id"], (a["name"], a.get("color") or "#8b8b8b", "bot"))
            out[a["id"]] = {"id": a["id"], "name": name, "color": color, "icon": icon,
                            "ready": bool(a.get("available")) and not a.get("needs_key"), "efforts": a.get("efforts") or _EFFORTS,
                            "models": a.get("models") or []}
    return out


def _face(agent: str, known: dict[str, dict]) -> dict:
    a = known.get(agent) or {"name": agent.title(), "color": "#8b8b8b", "icon": "bot"}
    return {"id": agent, "name": a["name"], "color": a["color"], "icon": a["icon"]}


def _plain(text: str) -> str:
    return re.sub(r"\*\*|`|^#+ ", "", text)


def chats() -> list[dict]:
    """Every project, the last used first. One that works now is in use now. Each names its agents:
    all that work, or else the one that spoke last."""
    from . import cc_session, mission
    known, now = _agents(), time.time()
    live: dict[str, list] = {}
    for key, w in (live_status().get("work") or {}).items():
        agent = str(w.get("agent") or "claude")
        live.setdefault(key.removeprefix(agent + "--").lower(), []).append((agent, w))
    rows = []
    for pid, p in _projects().items():
        work = live.get(pid.lower()) or []
        last = str(p.get("last_summary") or "")
        row = {"id": pid, "name": p.get("name") or pid, "at": p.get("last_activity") or 0,
               "state": "working" if work else "asks" if p.get("awaiting_input") else "idle"}
        if work:
            row["at"] = now - min(float(w.get("elapsed") or 0) for _, w in work)
            row["agents"] = [{**_face(a, known), "asks": w.get("activity") == phone_push.WAITS, "doing": _clip(w.get("activity") or "Working", 90),
                              "elapsed": w.get("elapsed") or 0, "helpers": w.get("subagents") or 0}
                             for a, w in sorted(work, key=lambda x: float(x[1].get("elapsed") or 0))]
        else:
            spoke = mission.last_agent_for(p["path"])
            row["at"] = spoke.get("at") or row["at"]
            row["agents"] = [{**_face(spoke.get("agent") or "claude", known),
                              "doing": "" if _TAG.match(last) else _plain(last)[:140]}]
        rows.append(row)
    return sorted(rows, key=lambda r: (r["state"] != "working", -r["at"]))[:80]


def _chat(pid: str, agent: str = "") -> tuple[dict, str, str]:
    """(project, agent, feed id) of a chat, or 404. Without an agent: the one at work, or the last one."""
    from . import mission
    p = _projects().get(pid)
    if not p or (agent and agent not in _agents()):
        raise HTTPException(404, "This chat does not exist.")
    if not agent:
        spoke = mission.last_agent_for(p["path"])
        agent = (spoke.get("working") or [spoke.get("agent")])[0] or "claude"
    return p, agent, pid if agent == "claude" else f"{agent}--{pid}"


def _model_name(m: str) -> str:
    """claude-opus-5-6 -> Opus 5.6"""
    parts = m.removeprefix("claude-").split("-")
    return " ".join([parts[0].capitalize(), ".".join(parts[1:])]).strip()


def _models(agent: str) -> list[dict]:
    """What the desktop's chat box offers for this agent: `{id, name, efforts}`."""
    from . import cc_session, chat_providers, codex_app
    efforts = list((_agents().get(agent) or {}).get("efforts") or _EFFORTS)
    if agent == "codex":
        rows = [{"id": m["id"], "name": m["name"], "efforts": [e["id"] for e in m.get("efforts") or []],
                 "first": m.get("is_default")} for m in codex_app.models().get("models") or []]
        top = next((m for m in rows if m.pop("first")), None)
        for m in rows:
            m.pop("first", None)
        return [{"id": "default", "name": f"Default ({top['name']})" if top else "Default",
                 "efforts": top["efforts"] if top else []}, *rows]
    if agent == "claude":
        st = cc_session.status()
        no = st.get("model_access") or {}
        rows = [(m["id"], m["name"]) for m in st.get("picker") or []] or \
            [(m, _model_name(m)) for m in cc_session.MODELS]
        rows = [r for r in rows if r[0] not in no]
    elif agent in _FIXED:
        rows = _FIXED[agent]
    elif (_agents().get(agent) or {}).get("models"):
        rows = [tuple(m[:2]) for m in _agents()[agent]["models"]]
    else:
        p = chat_providers.get(agent) or {}
        short = lambda m: str(m).split("/")[-1]
        rows = [("default", f"Default ({short(p['default_model'])})" if p.get("default_model") else "Default"),
                *((m, short(m)) for m in p.get("models") or [])]
    return [{"id": i, "name": n, "efforts": efforts} for i, n in rows]


def choices(pid: str, agent: str = "") -> dict:
    """What the phone can choose for this chat, and what its next message uses if it chooses nothing."""
    p, agent, _ = _chat(pid, agent)
    now, models = send_settings(pid, agent), _models(agent)
    if now["model"] not in [m["id"] for m in models]:         # chosen on the PC and no longer in the list
        models.append({"id": now["model"], "name": now["model"], "efforts": models[0]["efforts"]})
    ran = str(p.get("model") or "") if agent == "claude" else ""      # what "Default" was, last time
    return {"agent": agent, "agents": [_face(a, _agents()) for a, d in _agents().items() if d["ready"] or a == agent],
            "models": models, "model": now["model"], "effort": now["effort"],
            "ran": next((m["name"] for m in models if m["id"] == ran), ""),
            "names": {e: _EFFORT.get(e, e.capitalize()) for m in models for e in ["default", *m["efforts"]]}}


# The pictures of a message are paths on the PC in its text; the phone shows the pictures.
_PICS = re.compile(r"\s*Attached screenshot\(s\) — please Read these image files:\n((?:\s*\d+\. .+(?:\n|$))+)")
_PIC_LINE = re.compile(r"(?:^|\n)[^\n]*\.studio-uploads/[^\n]+\.(?:png|jpe?g|webp|gif)(?=\n|$)", re.I)


def _user_text(text: str) -> tuple[str, list[str]]:
    """(the words, the paths of the pictures sent with them)."""
    text = own_words(text)              # not the label of a message sent while the agent worked
    m = _PICS.search(text)
    if m:
        return (text[:m.start()] + text[m.end():]).strip(), [
            re.sub(r"^\s*\d+\. ", "", ln).strip() for ln in m[1].strip().split("\n")]
    return _PIC_LINE.sub("", text).strip(), [x.group().strip() for x in _PIC_LINE.finditer(text)]


_KEEP = {"user": ("text", "at", "btw"), "text": ("text", "at"), "question": ("text", "options", "at", "tool")}
_BAD = re.compile(r"error|exception|denied|not found|failed|cannot|no such", re.I)


def _clip(text, n: int) -> str:
    text = str(text or "").strip()
    return text if len(text) <= n else text[:n] + "…"


def _step(e: dict, root: str = "", whole: bool = False) -> dict:
    """One line of a step box, small enough for a phone, with the start of what a tap opens."""
    if e["kind"] == "agent":
        a = e.get("agent") or {}
        run, now = bool(a.get("running")), a.get("activity") or {}
        return {"title": "Agent", "what": _clip(a.get("description") or a.get("agent_type"), 160), "at": e.get("at"),
                "ok": None if run else a.get("status") != "failed", "out": _clip(a.get("result"), 700),
                "note": _clip(f"{now.get('tool') or ''} {now.get('detail') or ''}", 60) if run else ""}
    row = {"title": e.get("title") or e.get("tool") or "", "at": e.get("at"),
           "what": _clip(e.get("subtitle") or str(e.get("command") or "").split("\n")[0], 160),
           "cmd": _clip(e.get("command"), 500)}
    seen = e.get("imagePath") or (row["what"] if row["title"] in ("Read", "View image") else "")
    if seen:
        media = phone_media.refs([seen], root, e.get("at") or 0)
        if media:
            row["media"] = media
    diff = e.get("diff") or {}
    if diff:
        row.update(add=diff.get("added") or 0, rem=diff.get("removed") or 0,
                   diff=[{"t": h.get("t"), "s": str(h.get("s") or "")[:160]} for h in (diff.get("hunks") or [])[:None if whole else 24]])
    if e.get("ok") is False:
        row["ok"] = False
    return row


def _answer(step: dict, r: dict) -> None:
    lines = [ln.strip() for ln in str(r.get("text") or "").split("\n") if ln.strip()]
    step["ok"] = r.get("ok") is not False
    step["out"] = _clip(r.get("text"), 700)
    if not step["ok"]:
        step["err"] = _clip(([ln for ln in lines if _BAD.search(ln)] or lines or ["failed"])[-1], 160)
    elif lines:
        step["note"] = lines[0] if len(lines) == 1 and len(lines[0]) <= 40 else \
            f"{len(lines)} line" + ("s" if len(lines) > 1 else "")


def compact(lines: list[dict], root: str = "", whole: bool = False) -> list[dict]:
    """The Studio's compact chat: everything between two answers is one box of steps.

    Which output belongs to which step follows steps.ts: a run of N outputs answers the LAST N tools
    before it, in order. (Codex and DeepSeek record none for a Read.)"""
    rows: list[dict] = []
    box: Optional[dict] = None
    calls: list[dict] = []
    outs: list[dict] = []

    def settle() -> None:
        n = min(len(calls), len(outs))
        if n:
            for step, r in zip(calls[-n:], outs[-n:]):
                _answer(step, r)
        if outs:
            calls.clear()
            outs.clear()

    for e in lines:
        kind = e.get("kind")
        if kind == "result":
            outs.append(e)
            if box is not None:
                box["to"] = e.get("at") or box["to"]
            continue
        settle()
        if kind in _KEEP:
            calls.clear()
            box = None
            row = {"kind": kind, **{k: e[k] for k in _KEEP[kind] if e.get(k) not in (None, "")}}
            if kind == "user":
                row["text"], pics = _user_text(str(row.get("text") or ""))
                media = phone_media.refs(pics, root, 0)
            elif kind == "text":
                media = phone_media.find(str(row.get("text") or ""), root, row.get("at") or 0)
                if len(media) == 1 and re.fullmatch(r"\S+", row["text"].strip()):
                    row["text"] = ""                  # a generated picture arrives as nothing but its path
            else:
                media = []
            if media:
                row["media"] = media
            rows.append(row)
        elif kind in ("tool", "agent", "thinking"):
            if box is None:
                box = {"kind": "steps", "steps": [], "thought": 0, "from": e.get("at") or 0, "to": 0}
                rows.append(box)
            box["to"] = e.get("at") or box["to"]
            if kind == "thinking":
                box["thought"] += int(e.get("tokens") or 0)
                if str(e.get("text") or "").strip():
                    box["steps"].append({"say": _clip(e["text"], 4000), "at": e.get("at")})
                continue
            box["steps"].append(_step(e, root, whole))
            if kind == "tool":
                calls.append(box["steps"][-1])
    settle()
    return [r for r in rows if r["kind"] != "steps" or r["steps"] or r["thought"]]


def changes(rows: list[dict]) -> list[dict]:
    """The files these rows edited, each once, in the order of their last edit."""
    files: dict[str, dict] = {}
    for r in rows:
        for s in r.get("steps") or []:
            if s.get("diff") is None or s.get("ok") is False:
                continue
            path = str(s.get("what") or "").replace("\\", "/")
            f = files.pop(path, None) or {"path": path, "add": 0, "rem": 0, "new": s["title"] == "Write", "edits": []}
            f["add"] += s["add"]
            f["rem"] += s["rem"]
            f["edits"].append(s["diff"])
            files[path] = f
    return list(files.values())[::-1]


def _since_you(rows: list[dict]) -> list[dict]:
    """The rows after your last message: one task. A note while it works (/btw) does not start another."""
    asked = [i for i, r in enumerate(rows) if r["kind"] == "user" and not r.get("btw")]
    return rows[asked[-1] + 1:] if asked else rows


def review(pid: str, agent: str = "", everything: bool = False) -> dict:
    from . import mission
    p, agent, fid = _chat(pid, agent)
    rows = compact(mission.project_feed(fid, 1000).get("lines") or [], p["path"], whole=True)
    files, room = changes(rows if everything else _since_you(rows)), 6000
    for f in files:
        kept = []
        for d in f["edits"]:                         # a phone is not the place for ten thousand lines
            if room > 0:
                kept.append(d)
            room -= len(d)
        f["cut"], f["edits"] = len(f["edits"]) - len(kept), kept
    return {"files": files}


def feed(pid: str, limit: int, agent: str = "") -> dict:
    from . import cc_session, mission
    p, agent, fid = _chat(pid, agent)
    limit = max(20, min(limit, 1000))
    d = mission.project_feed(fid, limit)
    rows = compact(d.get("lines") or [], p["path"])
    done = changes(_since_you(rows))
    live = {}
    if agent == "codex":
        work = next((w for k, w in (live_status().get("work") or {}).items() if k.lower() == fid.lower()), {})
        live = {"activity": work.get("activity"), "elapsed": work.get("elapsed")}
    elif d.get("working"):
        live = cc_session.live_state(fid)
    return {"name": p.get("name"), "agent": agent, "face": _face(agent, _agents()), "working": bool(d.get("working")), "rows": rows,
            "changed": [len(done), sum(f["add"] for f in done), sum(f["rem"] for f in done)] if done else None,
            # Fewer rows than asked is not yet the beginning: the reader also stops at a file size.
            "more": len(d.get("lines") or []) >= limit * 0.4 and limit < 1000,
            "doing": str(live.get("activity") or "")[:120], "elapsed": live.get("elapsed") or 0,
            "typing": str(live.get("text") or "")[-6000:] if live.get("kind") == "text" else ""}


# --- the server the phone talks to ----------------------------------------------------------
_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                               "media-src 'self'; worker-src 'self'; connect-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'none'; "
                               "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
}
_TAILNET = ipaddress.ip_network("100.64.0.0/10")


def private_ip(text: str) -> bool:
    try:
        ip = ipaddress.ip_address((text or "").split("%")[0])
    except ValueError:
        return False
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_loopback or ip.is_link_local or (ip.is_private and not ip.is_unspecified) \
        or (ip.version == 4 and ip in _TAILNET)


def _away(request: Request) -> bool:
    """Through the public address: Tailscale on this PC hands it over, with the name kept."""
    from . import phone_away
    name = phone_away.host()
    return bool(name) and request.headers.get("host", "").lower() == name \
        and bool(request.client) and request.client.host == "127.0.0.1"


def _ip(request: Request) -> str:
    if _away(request):
        return (request.headers.get("x-forwarded-for") or "").split(",")[-1].strip()[:45] or "away"
    return request.client.host if request.client else ""


def _host_ok(host: str) -> bool:
    name = re.sub(r":\d+$", "", (host or "").strip().lower()).strip("[]")
    own = socket.gethostname().lower()
    return private_ip(name) or name in ("localhost", own, own + ".local")


app = FastAPI(title="Studio phone", docs_url=None, redoc_url=None, openapi_url=None)


class _Zip(GZipMiddleware):
    """Text only: a video is small already, and a phone asks for it in parts, which zip would break."""
    async def __call__(self, scope, receive, send) -> None:
        await (self.app if "/media/" in scope.get("path", "") else super().__call__)(scope, receive, send)


app.add_middleware(_Zip, minimum_size=800)      # a phone reads this over mobile data


@app.middleware("http")
async def _guard(request: Request, call_next):
    ip = _ip(request)
    no = None
    if not _away(request) and (not private_ip(ip) or not _host_ok(request.headers.get("host", ""))):
        no = (403, "Not allowed.")
    elif request.method not in ("GET", "HEAD"):
        size = request.headers.get("content-length", "")
        path = request.url.path
        most = MAX_SOUND if path == "/api/voice" else MAX_PICTURE if path.endswith("/picture") or path.startswith("/api/peer/picture/") \
            else 2 * together.BATCH if path == "/api/peer/sync" else MAX_BODY
        if not size.isdigit() or int(size) > most:
            no = (413, "Too long.")
        elif request.headers.get("x-studio-phone") != "1":     # a header no foreign page can add
            no = (403, "Not allowed.")
    if no is None and request.url.path.startswith("/api/peer/"):
        if request.url.path != "/api/peer/pair":
            request.state.link = together.link_for(request.headers.get("x-studio-peer", ""))
            no = None if request.state.link else (401, "Not connected.")
    elif no is None and request.url.path.startswith("/api/") and request.url.path != "/api/pair":
        # Off the loop: it reads a file.
        import anyio
        who = await anyio.to_thread.run_sync(device_for, request.cookies.get(COOKIE, ""), ip)
        if who is None:
            no = (401, "Connect this phone first.")
        request.state.device = who
    res = JSONResponse({"error": no[1]}, no[0]) if no else await call_next(request)
    if no is None and (getattr(request.state, "device", None) or {}).get("renew"):
        _keep(res, request.cookies[COOKIE], request)       # once a day: the browser's own copy must not run out
    for k, v in _HEADERS.items():
        if k != "Cache-Control" or "/media/" not in request.url.path or res.status_code >= 400:
            res.headers[k] = v
    return res


class PairBody(BaseModel):
    code: str = Field(max_length=40)
    name: str = Field("", max_length=80)


class TextBody(BaseModel):
    text: str = Field("", max_length=60_000)
    agent: str = Field("", max_length=60)
    model: str = Field("", max_length=200)           # empty = what the PC last used
    effort: str = Field("", max_length=40)
    pictures: list[str] = Field(default_factory=list, max_length=8)
    new: bool = False                                # start a new conversation in this folder
    about: str = Field("", max_length=20_000)        # this message answers that permission request


def _keep(res, key: str, request: Request) -> None:
    res.set_cookie(COOKIE, key, max_age=KEY_DAYS * 86400, httponly=True, samesite="strict", path="/",
                   secure=_away(request))


@app.post("/api/pair")
def _pair(body: PairBody, request: Request):
    key = pair(body.code, body.name, _ip(request))
    if not key:
        time.sleep(0.7)
        raise HTTPException(403, "This code is wrong or too old. Make a new one in Settings.")
    res = JSONResponse({"ok": True})
    _keep(res, key, request)
    return res


@app.get("/api/chats")
def _chats():
    return {"pc": socket.gethostname(), "now": time.time(), "chats": chats()}


def _mark(x) -> str:
    return hashlib.sha1(json.dumps(x, default=str).encode()).hexdigest()[:16]


@app.get("/api/chats/{pid}")
async def _feed(pid: str, request: Request, limit: int = 200, have: str = "", seen: str = "", agent: str = ""):
    """The chat, live. The phone names what it shows (`seen`) and the answer waits until that is out of
    date, so a new step is on the phone one trip after it happens instead of at the next question.
    `have` names the rows it holds: they are sent only when they changed."""
    import anyio
    end = time.monotonic() + HOLD
    while True:
        d = await anyio.to_thread.run_sync(feed, pid, limit, agent)
        d["v"] = _mark(d["rows"])
        d["seen"] = _mark([d["v"], d["working"], d["doing"], d["typing"], d["name"], d["agent"]])
        phone_push.looking(request.state.device["id"], pid if d["agent"] == "claude" else f"{d['agent']}--{pid}")
        if d["seen"] != seen or time.monotonic() > end or await request.is_disconnected():
            break
        await asyncio.sleep(0.3 if d["working"] else 1.0)
    if have == d["v"]:
        del d["rows"]
    d["now"] = time.time()
    return d


@app.get("/api/chats/{pid}/choices")
def _choices(pid: str, agent: str = ""):
    return choices(pid, agent)


_PICTURE = re.compile(r"paste-\d+\.jpg")


@app.post("/api/chats/{pid}/picture")
async def _picture(pid: str, request: Request):
    """One photo, where the desktop puts a pasted picture. The phone gets its name back, not its path."""
    import anyio
    from . import workspace
    p, _, _ = await anyio.to_thread.run_sync(_chat, pid)
    data = await request.body()
    if data[:3] != b"\xff\xd8\xff":
        raise HTTPException(415, "This is not a picture the PC can use.")
    r = await anyio.to_thread.run_sync(workspace.save_upload, p["path"], data, ".jpg")
    return {"name": Path(r["path"]).name}


@app.post("/api/chats/{pid}/send")
def _send(pid: str, body: TextBody):
    from . import cc_session
    text = body.text.strip()
    if not text and not body.pictures:
        raise HTTPException(400, "Write a message first.")
    p, agent, fid = _chat(pid, body.agent)
    if body.about:
        # "Allow" answers the oldest request that waits, and that may not be the one on the phone any more.
        from . import codex_app
        waits = codex_app._approval_events(codex_app.bare(fid)) if agent == "codex" else []
        if not waits or waits[0]["text"] != body.about:
            raise HTTPException(409, "This request does not wait any more.")
    if body.new and fid.lower() in {k.lower() for k in live_status().get("work") or {}}:
        raise HTTPException(409, "An agent works in this workspace. Stop it first, or wait until it is done.")
    s = dict(send_settings(pid, agent))
    if body.model or body.effort:
        can = {m["id"]: m["efforts"] for m in choices(pid, agent)["models"]}
        model, effort = body.model or s["model"], body.effort or s["effort"]
        if model not in can or (body.effort and effort not in ("default", s["effort"], *can[model])):
            raise HTTPException(400, "This model is not in the list any more. Choose another one.")
        s.update(model=model, effort=effort)
    folder = Path(p["path"]) / ".studio-uploads"
    pictures = [folder / n for n in body.pictures if _PICTURE.fullmatch(n)]
    if len(pictures) != len(body.pictures) or not all(f.is_file() for f in pictures):
        raise HTTPException(400, "A picture is not on the PC. Add it again.")
    r = cc_session.send(pid, text, s["model"], s["mode"], effort=s["effort"], agent=agent, path=p["path"],
                        images=[str(f) for f in pictures] or None, new_session=body.new)
    return {"ok": True, "at": time.time()} if r.get("ok") else JSONResponse(
        {"error": str(r.get("error") or "The message was not sent.")[:400]}, 409)


@app.post("/api/chats/{pid}/stop")
def _stop(pid: str, agent: str = ""):
    from .routers.mission import cancel_send
    _, agent, fid = _chat(pid, agent)
    phone_push.hush(fid)
    cancel_send(pid, agent)             # named, so another agent at work in the same folder goes on
    return {"ok": True}


@app.get("/api/chats/{pid}/changes")
def _changes(pid: str, agent: str = "", everything: bool = False):
    return review(pid, agent, everything)


@app.get("/api/media/{key}")
def _media(key: str, w: int = 0):
    try:
        path, kind = phone_media.file(key, w)
    except (OSError, ValueError):
        raise HTTPException(404, "This file is not on the PC any more.")
    return FileResponse(path, media_type=kind, headers={"Cache-Control": "private, max-age=3600"})


class PushBody(BaseModel):
    endpoint: str = Field("", max_length=1200)       # empty = stop
    p256dh: str = Field("", max_length=200)
    auth: str = Field("", max_length=60)
    quiet: bool = False
    test: bool = False


@app.get("/api/push")
def _push_state(request: Request):
    return phone_push.state(request.state.device["id"])


@app.post("/api/push")
def _push(body: PushBody, request: Request):
    me = request.state.device["id"]
    sub = body.model_dump(include={"endpoint", "p256dh", "auth"}) if body.endpoint else None
    if sub and phone_push.problem(sub):
        raise HTTPException(400, phone_push.problem(sub))
    phone_push.subscribe(me, sub, body.quiet)
    if sub and body.test and not phone_push.tell({"title": "Asset Studio", "body": "Notifications work.", "go": "/"}, only=me):
        phone_push.subscribe(me, None)
        raise HTTPException(502, "The push service did not take the message. Try again.")
    return phone_push.state(me)


@app.post("/api/voice")
async def _voice(request: Request, lang: str = "en"):
    """Speech to text, written in the language that was spoken, with the engine that Settings names.
    An empty clip only wakes the model, while the user is still talking."""
    import anyio
    from . import voice
    if lang not in LANGUAGES:
        raise HTTPException(400, "Greek or English.")
    sound = await request.body()
    if not sound:
        if str(settings.get("voice_engine") or "local").lower() != "groq" and voice.is_installed():
            voice.ensure_worker()
        return {"text": ""}
    kind = ".mp4" if "mp4" in request.headers.get("content-type", "") else ".webm"
    r = await anyio.to_thread.run_sync(voice.transcribe, sound, "phone" + kind, "transcribe")
    if not r or r.get("error"):
        return JSONResponse({"error": str((r or {}).get("error") or "This clip did not work.")[:300]}, 422)
    return {"text": r["text"]}


# --- another person's Studio ---------------------------------------------------------------------
class SyncBody(BaseModel):
    things: list = Field(default_factory=list, max_length=together.MAX_THINGS)
    since: int = Field(0, ge=0)
    hold: bool = False
    name: str = Field("", max_length=80)


@app.post("/api/peer/pair")
def _peer_pair(body: PairBody):
    r = together.let_in(body.code, body.name)
    if not r:
        time.sleep(0.7)
        raise HTTPException(403, "This code is wrong or too old.")
    return r


@app.post("/api/peer/sync")
async def _peer_sync(body: SyncBody, request: Request):
    import anyio
    lid, end = request.state.link, time.monotonic() + together.HOLD
    if body.things or body.name:
        await anyio.to_thread.run_sync(together.receive, lid, body.things, body.name)
    while True:
        try:
            d = await anyio.to_thread.run_sync(together.news, lid, body.since)
        except together.Refused:                             # removed here while the other side waited
            raise HTTPException(401, "Not connected.")
        if not body.hold or d["things"] or d["want"] or time.monotonic() > end or await request.is_disconnected():
            return d
        await asyncio.sleep(0.4)


@app.put("/api/peer/picture/{name}")
async def _peer_put(name: str, request: Request):
    import anyio
    if not await anyio.to_thread.run_sync(together.take_picture, request.state.link, name, await request.body()):
        raise HTTPException(409, "Not wanted.")
    return {"ok": True}


@app.get("/api/peer/picture/{name}")
def _peer_get(name: str, request: Request):
    try:
        return FileResponse(together.give_picture(request.state.link, name))
    except FileNotFoundError:
        raise HTTPException(404)


@app.post("/api/peer/leave")
def _peer_leave(request: Request):
    together.end(request.state.link)
    return {"ok": True}


_FILES = {"": "index.html", "phone.js": "phone.js", "phone.css": "phone.css", "icon.png": "icon.png",
          "manifest.webmanifest": "manifest.webmanifest",
          **{f: f for f in ("claude.svg", "codex.svg", "deepseek.svg", "bot.svg", "sw.js", "icon-512.png", "icon-mask.png")}}


@app.get("/{name}")
@app.get("/")
def _page(name: str = ""):
    if name not in _FILES:
        raise HTTPException(404)
    kind = {"svg": "image/svg+xml", "js": "text/javascript"}.get(name.rpartition(".")[2])      # never from the registry
    return FileResponse(WEB / _FILES[name], media_type=kind)


# --- on and off -------------------------------------------------------------------------------
def port() -> int:
    return int(os.environ.get("ASSET_STUDIO_PHONE_PORT") or settings.get("phone_port", 8778) or 8778)


_VIRTUAL = re.compile(r"vethernet|docker|wsl|virtualbox|vmware|hyper-v|loopback|bluetooth|warp|npcap", re.I)


def addresses() -> list[dict]:
    """Where a phone can find this PC, best first: the network with the internet connection, the other
    real networks, then Tailscale, which also works outside the house."""
    import psutil
    main = ""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))              # sends nothing; asks Windows which way is out
            main = s.getsockname()[0]
    except OSError:
        pass
    up = psutil.net_if_stats()
    out = []
    for name, addrs in psutil.net_if_addrs().items():
        if _VIRTUAL.search(name) or not (up.get(name) and up[name].isup):
            continue
        for a in addrs:
            if a.family != socket.AF_INET or not private_ip(a.address) or a.address.startswith(("127.", "169.254.")):
                continue
            away = ipaddress.ip_address(a.address) in _TAILNET
            out.append({"ip": a.address, "network": name, "away": away, "url": f"http://{a.address}:{port()}",
                        "_rank": 2 if away else 0 if a.address == main else 1})
    return [{k: v for k, v in a.items() if k != "_rank"} for a in sorted(out, key=lambda a: a["_rank"])]


def running() -> bool:
    t, s = _server["thread"], _server["srv"]
    return bool(t and t.is_alive() and s and s.started)


def start() -> None:
    phone_push.start()
    with _lock:
        if _server["thread"] and _server["thread"].is_alive():
            return
        _server["error"] = ""
        _server["thread"] = threading.Thread(target=_serve, name="phone", daemon=True)
        _server["thread"].start()


def _serve() -> None:
    import uvicorn
    sock = None
    # A backend that restarts can meet its predecessor still holding the port, so try for a while.
    for _ in range(40):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name == "nt":              # without it Windows lets two programs share one port
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("0.0.0.0", port()))
            break
        except OSError as e:
            sock.close()
            sock = None
            _server["error"] = f"Port {port()} is in use by another program ({e.errno})."
            time.sleep(0.5)
            if not settings.get("phone_access"):
                return
    if sock is None:
        return
    srv = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, server_header=False,
                                        lifespan="off", ws="none", limit_concurrency=100, proxy_headers=False,
                                        timeout_graceful_shutdown=2))
    _server.update(srv=srv, error="")
    try:
        srv.run(sockets=[sock])
    except Exception as e:
        _server["error"] = str(e)[:200]
    finally:
        sock.close()


def stop() -> None:
    drop_code()
    phone_push.stop()
    srv, t = _server["srv"], _server["thread"]
    if srv:
        srv.should_exit = True
    if t and t is not threading.current_thread():
        t.join(4)
    _server.update(srv=None, thread=None)


def switch(on: bool) -> None:
    settings.update({"phone_access": bool(on)})
    if not on:
        from . import phone_away
        phone_away.off()                 # first the public address, then the server behind it
        stop()
        return
    start()
    end = time.time() + 3
    while time.time() < end and not running() and not _server["error"]:
        time.sleep(0.05)


def status() -> dict:
    from . import phone_away
    on = bool(settings.get("phone_access"))
    return {"on": on, "awake": settings.get("phone_awake") or "work", "running": running(), "error": _server["error"], "port": port(),
            "addresses": addresses() if on else [], "devices": devices(), "away": phone_away.status(),
            "code_live": bool(_code["value"] and time.time() < _code["until"])}
