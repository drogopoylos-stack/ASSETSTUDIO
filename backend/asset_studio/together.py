"""Two Studios, one to-do list: tasks with a prompt and pictures, per project, in both directions.

HOW THEY MEET. One of the two makes a code: the address of their PC (the phone's own, phone_away.py) and a
secret that works once, within a day. The other pastes it. From then on the one who pasted (the guest)
asks the one who made it (the host): a request that waits until there is news, as the phone does. So only
the host needs an address, and nobody runs a server in the middle.

WHAT THE OTHER PERSON GETS. The tasks and pictures of this one connection. Their key opens /api/peer/ and
nothing else: no chats, no files, no list of your workspaces. Which folder a project is on this PC stays on
this PC. And a task is only text: it runs when the person here reads it and sends it to an agent.

HOW TWO COPIES STAY ONE. Both PCs keep everything, so either can be off. Every field of a task or project
carries (revision, who). The higher one wins, on both sides alike, so two people can change the text and
the state of one task at the same time and neither change is lost.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Optional

from .config import DATA_DIR

_DIR = DATA_DIR / "together"
CODE_LIFE = 86400.0
CODE_TRIES = 500                    # 31^12 codes: this only ends a flood
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
MAX_TEXT = 40_000
MAX_THINGS = 5000                   # tasks and projects in one connection
MAX_FILES = 800_000_000             # pictures of one connection
MAX_PICTURE = 5_000_000
BATCH = 400_000
HOLD = 20.0
STATES = ("open", "doing", "done")
_KINDS = {b"\x89PNG": "png", b"\xff\xd8\xff": "jpg", b"RIFF": "webp", b"GIF8": "gif"}
_ID, _FILE = re.compile(r"[0-9a-f]{16}"), re.compile(r"[0-9a-f]{64}\.(png|jpg|webp|gif)")

_lock = threading.RLock()
_links: dict[str, dict] = {}
_loaded = False
_seen: dict[str, float] = {}                      # link -> when the other side was last here
_error: dict[str, str] = {}
_threads: dict[str, threading.Thread] = {}
_off = threading.Event()


class Refused(ValueError):
    """Said to the person at the screen."""


# --- the two copies -------------------------------------------------------------------------------------
def _words(n: int):
    return lambda v: v if isinstance(v, str) and len(v) <= n else None


def _pictures(v: Any) -> Optional[list]:
    ok = isinstance(v, list) and len(v) <= 12 and all(isinstance(x, str) and _FILE.fullmatch(x) for x in v)
    return v if ok else None


def _one_of(*allowed):
    return lambda v: v if v in allowed else None


# What may cross, and in which form. Anything else from the other PC is dropped.
_FIELDS = {"board": {"name": _words(80), "gone": _one_of(True, False)},
           "task": {"text": _words(MAX_TEXT), "board": lambda v: v if v == "" or (isinstance(v, str) and _ID.fullmatch(v)) else None,
                    "to": _one_of("host", "guest"), "state": _one_of(*STATES), "agent": _words(40),
                    "pictures": _pictures, "gone": _one_of(True, False)}}


def merge(link: dict, things: list, sender: str) -> list[str]:
    """Take in what the other side sent. Returns the tasks that are new here."""
    new = []
    for t in things if isinstance(things, list) else []:
        if not isinstance(t, dict) or not isinstance(t.get("f"), dict) or t.get("kind") not in _FIELDS:
            continue
        tid, kind = t.get("id"), t["kind"]
        if not isinstance(tid, str) or not _ID.fullmatch(tid):
            continue
        mine = link["things"].get(tid)
        if mine is None:
            if len(link["things"]) >= MAX_THINGS:
                continue
            at = t.get("at")
            mine = {"id": tid, "kind": kind, "by": sender, "at": min(float(at), time.time()) if isinstance(at, (int, float)) else time.time(),
                    "f": {}, "s": 0}
        elif mine["kind"] != kind:
            continue
        for name, check in _FIELDS[kind].items():
            row = t["f"].get(name)
            if not (isinstance(row, list) and len(row) == 3 and type(row[0]) is int and 0 < row[0] < 1 << 40
                    and row[1] in ("host", "guest")):
                continue
            value = check(row[2])
            old = mine["f"].get(name)
            if value is not None and (old is None or (row[0], row[1]) > (old[0], old[1])):
                mine["f"][name] = [row[0], row[1], value]
        if tid not in link["things"] and ("text" if kind == "task" else "name") in mine["f"]:
            link["things"][tid] = mine
            if kind == "task":
                link["fresh"][tid] = time.time()
                new.append(tid)
    return new


def _edit(link: dict, tid: str, kind: str, values: dict) -> dict:
    """A change made here: each changed field one revision up, and the whole thing marked to be sent."""
    me, t = link["role"], link["things"].get(tid)
    if t is None:
        t = link["things"][tid] = {"id": tid, "kind": kind, "by": me, "at": time.time(), "f": {}, "s": 0}
    changed = False
    for k, v in values.items():
        v = _FIELDS[kind][k](v)
        if v is None:
            raise Refused("This is too long or has a wrong form.")
        old = t["f"].get(k)
        if old is None or old[2] != v:
            t["f"][k] = [(old[0] if old else 0) + 1, me, v]
            changed = True
    if changed:
        link["seq"] += 1
        t["s"] = link["seq"]
    return t


def _wire(t: dict) -> dict:
    return {k: t[k] for k in ("id", "kind", "by", "at", "f")}


def _since(link: dict, n: int) -> tuple[list[dict], int]:
    """Things changed here after change number `n`, as many as fit, and the number they reach."""
    out, size, top = [], 0, n
    for t in sorted((t for t in link["things"].values() if t["s"] > n), key=lambda t: t["s"]):
        size += len(json.dumps(t))
        if out and size > BATCH:
            return out, top
        out.append(_wire(t))
        top = t["s"]
    return out, link["seq"] if link["seq"] >= top else top


# --- disk -------------------------------------------------------------------------------------------------
def _write(path: Path, data: dict) -> None:
    from . import phone
    phone._save(path, data)


def _load() -> None:
    global _loaded
    with _lock:
        if _loaded:
            return
        from . import phone
        for f in _DIR.glob("link-*.json"):
            d = phone._load(f)
            if d.get("id") and isinstance(d.get("things"), dict):
                _links[d["id"]] = d
        _loaded = True


def _save(link: dict) -> None:
    if link["id"] in _links:
        _write(_DIR / f"link-{link['id']}.json", link)


def _me() -> dict:
    from . import phone
    return phone._load(_DIR / "me.json")


def _set_me(**values) -> None:
    with _lock:
        _write(_DIR / "me.json", {**_me(), **values})


def _link(lid: str) -> dict:
    _load()
    link = _links.get(lid)
    if not link:
        raise Refused("This connection does not exist any more.")
    return link


def _new_link(role: str, name: str, **more) -> dict:
    link = {"id": secrets.token_hex(8), "role": role, "name": clean_name(name) or "Friend", "created": time.time(), "seq": 0,
            "got": 0, "sent": 0, "ended": False, "things": {}, "folders": {}, "runs": {}, "fresh": {}, **more}
    with _lock:
        _links[link["id"]] = link
        _save(link)
    return link


# --- pictures: named by what is in them, so a wrong or changed file has no name --------------------------------
def picture_kind(data: bytes) -> str:
    kind = next((k for head, k in _KINDS.items() if data.startswith(head)), "")
    return "" if kind == "webp" and data[8:12] != b"WEBP" else kind


def keep_picture(data: bytes) -> str:
    kind = picture_kind(data)
    if not kind or len(data) > MAX_PICTURE:
        raise Refused("Use a PNG, JPG, WebP or GIF picture of at most 5 MB.")
    name = f"{hashlib.sha256(data).hexdigest()}.{kind}"
    path = _DIR / "files" / name
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{name}.{secrets.token_hex(4)}.tmp")
        tmp.write_bytes(data)
        try:
            tmp.replace(path)
        except PermissionError:              # Windows: the same picture came twice at once, and the first one is open
            tmp.unlink(missing_ok=True)
            if not path.is_file():
                raise
    return name


def picture(name: str) -> Path:
    path = _DIR / "files" / name
    if not _FILE.fullmatch(name) or not path.is_file():
        raise FileNotFoundError(name)
    return path


def _named(link: dict) -> set[str]:
    with _lock:
        return {p for t in link["things"].values() if t["kind"] == "task" and not _value(t, "gone")
                for p in _value(t, "pictures") or []}


def _missing(link: dict) -> list[str]:
    return sorted(p for p in _named(link) if not (_DIR / "files" / p).is_file())


def _room(link: dict) -> bool:
    size = 0
    for p in _named(link):
        try:
            size += (_DIR / "files" / p).stat().st_size
        except OSError:
            pass
    return size < MAX_FILES


# --- meeting ------------------------------------------------------------------------------------------------------
def clean_name(name: str) -> str:
    return re.sub(r"[^\w .()'-]", "", name or "")[:40].strip()


def address() -> tuple[str, bool]:
    """(where the other PC finds this one, from anywhere?)."""
    from . import phone, phone_away
    if not phone.running():
        return "", False
    if phone_away.host() and phone_away.status().get("step") == "ready":
        return phone_away.host(), True
    home = next((a for a in phone.addresses() if not a["away"]), None)
    return (f"{home['ip']}:{phone.port()}" if home else ""), False


def make_code() -> dict:
    where, _ = address()
    if not where:
        raise Refused("This PC has no address yet.")
    if not _me().get("name"):
        raise Refused("Write your name first.")
    code = "".join(secrets.choice(ALPHABET) for _ in range(12))
    until = time.time() + CODE_LIFE
    _set_me(code=hashlib.sha256(code.encode()).hexdigest(), until=until, wrong=0)
    return {"code": f"{where}/{code[:4]}-{code[4:8]}-{code[8:]}", "until": until}


def let_in(code: str, name: str) -> Optional[dict]:
    """The other PC gives the code: a key of its own for it, or None."""
    given = re.sub(r"[^A-Z0-9]", "", (code or "").upper())
    with _lock:
        me = _me()
        if not me.get("code") or time.time() > float(me.get("until") or 0):
            return None
        if not secrets.compare_digest(hashlib.sha256(given.encode()).hexdigest(), me["code"]):
            wrong = int(me.get("wrong") or 0) + 1
            _set_me(wrong=wrong, **({"code": ""} if wrong >= CODE_TRIES else {}))
            return None
        _set_me(code="")
        _load()
        key = secrets.token_urlsafe(32)
        _new_link("host", name, hash=hashlib.sha256(key.encode()).hexdigest())
        return {"key": key, "name": me.get("name") or "Friend"}


def link_for(key: str) -> Optional[str]:
    if not key:
        return None
    _load()
    h = hashlib.sha256(key.encode()).hexdigest()
    with _lock:
        return next((i for i, k in _links.items() if k["role"] == "host" and not k["ended"]
                     and secrets.compare_digest(k.get("hash") or "", h)), None)


def _base(where: str) -> str:
    from . import phone
    host = re.sub(r":\d+$", "", where)
    if re.fullmatch(r"[\d.]+", host):
        if not phone.private_ip(host):
            raise Refused("This code is not complete. Copy all of it.")
        return "http://" + where                    # the same home network, like the phone
    if not re.fullmatch(r"(?=.{4,200}$)([a-z0-9-]+\.)+[a-z]{2,}(:\d+)?", where):
        raise Refused("This code is not complete. Copy all of it.")
    return "https://" + where


def _ask(link: dict, method: str, path: str, timeout: float = 35, **kw):
    import httpx
    return httpx.request(method, _base(link["address"]) + "/api/peer/" + path, timeout=timeout, follow_redirects=False,
                         headers={"X-Studio-Phone": "1", "X-Studio-Peer": link.get("key", "")}, **kw)


def join(code: str) -> dict:
    import httpx
    m = re.fullmatch(r"(?:https?://)?([^/\s]+)/#?([A-Z0-9]{4}-?[A-Z0-9]{4}-?[A-Z0-9]{4})", (code or "").strip(), re.I)
    if not m:
        raise Refused("This code is not complete. Copy all of it.")
    name = _me().get("name")
    if not name:
        raise Refused("Write your name first.")
    where = m[1].lower()
    try:
        r = _ask({"address": where}, "POST", "pair", 20, json={"code": m[2], "name": name})
        d = r.json()
    except (httpx.HTTPError, ValueError):
        raise Refused("The other PC does not answer. It must be on, with the Studio open.")
    if r.status_code != 200 or not isinstance(d, dict) or not d.get("key"):
        raise Refused("This code is wrong, used or too old. Ask for a new one." if r.status_code == 403
                      else "The other PC does not answer. Its Studio may need the new version.")
    _load()
    link = _new_link("guest", str(d.get("name") or ""), key=str(d["key"]), address=where)
    _follow(link["id"])
    return {"id": link["id"]}


# --- the host's side of the talk ---------------------------------------------------------------------------------------
def receive(lid: str, things: list, name: str = "") -> list[str]:
    link = _link(lid)
    with _lock:
        before = json.dumps(link["things"]), link["name"]
        new = merge(link, things, "guest" if link["role"] == "host" else "host")
        link["name"] = clean_name(name) or link["name"]
        if (json.dumps(link["things"]), link["name"]) != before:
            _save(link)
    _tell(link, new)
    return new


def news(lid: str, since: int) -> dict:
    link = _link(lid)
    _seen[lid] = time.monotonic()
    with _lock:
        things, seq = _since(link, since)
    return {"things": things, "seq": seq, "name": _me().get("name") or "Friend", "want": _missing(link)[:20]}


def end(lid: str) -> None:
    """The other person left."""
    link = _link(lid)
    with _lock:
        link["ended"] = True
        _save(link)


def take_picture(lid: str, name: str, data: bytes) -> bool:
    """A picture from the other PC: only one that a task names, and only if it is what its name says."""
    link = _link(lid)
    if name not in _missing(link) or not _room(link) or f"{hashlib.sha256(data).hexdigest()}.{picture_kind(data)}" != name:
        return False
    keep_picture(data)
    return True


def give_picture(lid: str, name: str) -> Path:
    if name not in _named(_link(lid)):
        raise FileNotFoundError(name)
    return picture(name)


# --- the guest's side -----------------------------------------------------------------------------------------------------
def _exchange(lid: str, hold: bool) -> None:
    link = _link(lid)
    with _lock:
        out, reach = _since(link, link["sent"])
        got = link["got"]
    r = _ask(link, "POST", "sync", json={"things": out, "since": got, "hold": hold and not out, "name": _me().get("name") or ""})
    if r.status_code == 401:
        return end(lid)
    if r.status_code != 200:
        raise OSError(r.status_code)
    d = r.json()
    receive(lid, d.get("things") or [], str(d.get("name") or ""))
    with _lock:
        if reach > link["sent"] or int(d["seq"]) > link["got"]:
            link["sent"], link["got"] = max(link["sent"], reach), max(link["got"], int(d["seq"]))
            _save(link)
    _seen[lid] = time.monotonic()
    _error.pop(lid, None)
    for name in d.get("want") or []:
        if name in _named(link) and (_DIR / "files" / str(name)).is_file():
            _ask(link, "PUT", "picture/" + name, content=picture(name).read_bytes())
    for name in _missing(link)[:20]:
        p = _ask(link, "GET", "picture/" + name)
        if p.status_code == 200 and len(p.content) <= MAX_PICTURE:
            take_picture(lid, name, p.content)


def _run(lid: str) -> None:
    wait = 2.0
    while not _off.is_set() and lid in _links and not _links[lid]["ended"]:
        try:
            _exchange(lid, True)
            wait = 2.0
            _off.wait(0.05)
        except Refused:
            return
        except Exception:                        # their PC is off, or the network is away: ask again, ever slower
            _error[lid] = "offline"
            _off.wait(wait)
            wait = min(wait * 1.6, 45.0)


def _follow(lid: str) -> None:
    with _lock:
        t = _threads.get(lid)
        if t is None or not t.is_alive():
            _threads[lid] = threading.Thread(target=_run, args=(lid,), name="together-" + lid[:4], daemon=True)
            _threads[lid].start()


def _changed(link: dict) -> None:
    """A change made here goes out now. The host's waiting answer sees it by itself."""
    if link["role"] == "guest" and not link["ended"] and not _off.is_set():
        def once():
            try:
                _exchange(link["id"], False)
            except Exception:
                pass                             # the loop sends it when the other PC is back
        threading.Thread(target=once, daemon=True).start()


def start() -> None:
    _off.clear()
    _load()
    for lid, link in list(_links.items()):
        if link["role"] == "guest" and not link["ended"]:
            _follow(lid)


def stop() -> None:
    _off.set()


def _tell(link: dict, new: list[str]) -> None:
    mine = [t for t in new if _for(link["things"][t]) == link["role"]]
    if not mine:
        return
    from . import phone_push
    text = re.sub(r"\s+", " ", _value(link["things"][mine[-1]], "text") or "")[:160]
    note = {"title": f"{link['name']} sent you " + ("a task" if len(mine) == 1 else f"{len(mine)} tasks"), "body": text, "go": "/"}
    threading.Thread(target=phone_push.tell, args=(note,), daemon=True).start()


# --- what the page shows and does --------------------------------------------------------------------------------------------
def _value(t: dict, name: str) -> Any:
    row = t["f"].get(name)
    return row[2] if row else None


def _for(t: dict) -> str:
    """Who does this task. Nobody named: the one who did not write it."""
    return _value(t, "to") or ("guest" if t["by"] == "host" else "host")


def state() -> dict:
    _load()
    me, (where, anywhere) = _me(), address()
    out = []
    with _lock:
        for link in sorted(_links.values(), key=lambda k: k["created"]):
            role, now = link["role"], time.monotonic()
            tasks = [{"id": t["id"], "mine": t["by"] == role, "forMe": _for(t) == role, "at": t["at"],
                      "text": _value(t, "text") or "", "board": _value(t, "board") or "", "state": _value(t, "state") or "open",
                      "agent": _value(t, "agent") or "", "pictures": [{"id": p, "here": (_DIR / "files" / p).is_file()}
                                                                     for p in _value(t, "pictures") or []],
                      "sent": role == "host" or t["s"] <= link["sent"], "fresh": t["id"] in link["fresh"],
                      "run": link["runs"].get(t["id"])}
                     for t in link["things"].values() if t["kind"] == "task" and not _value(t, "gone")]
            out.append({"id": link["id"], "name": link["name"], "ended": link["ended"],
                        "online": not link["ended"] and link["id"] not in _error and now - _seen.get(link["id"], -99.0) < 30,
                        "boards": [{"id": t["id"], "name": _value(t, "name") or "Project", "folder": link["folders"].get(t["id"]) or ""}
                                   for t in sorted(link["things"].values(), key=lambda t: t["at"])
                                   if t["kind"] == "board" and not _value(t, "gone")],
                        "folder": link["folders"].get("") or "", "tasks": sorted(tasks, key=lambda t: -t["at"])})
    return {"name": me.get("name") or "", "address": where, "anywhere": anywhere, "links": out,
            "code_until": float(me.get("until") or 0) if me.get("code") else 0}


def rename(name: str) -> None:
    name = clean_name(name)
    if not name:
        raise Refused("Write your name.")
    _set_me(name=name)


def remove(lid: str) -> None:
    link = _link(lid)
    if link["role"] == "guest" and not link["ended"]:
        def bye():
            try:
                _ask(link, "POST", "leave", 10, json={})
            except Exception:
                pass
        threading.Thread(target=bye, daemon=True).start()
    with _lock:
        _links.pop(lid, None)
        (_DIR / f"link-{lid}.json").unlink(missing_ok=True)
        used = set().union(*(_named(k) for k in _links.values())) if _links else set()
        for f in (_DIR / "files").glob("*"):
            if f.name not in used and time.time() - f.stat().st_mtime > 3600:
                f.unlink(missing_ok=True)


def _open(lid: str) -> dict:
    link = _link(lid)
    if link["ended"]:
        raise Refused(f"{link['name']} ended this connection.")
    return link


def set_board(lid: str, bid: str, values: dict, folder: Optional[str] = None) -> str:
    """Make or change a project. Its folder on this PC is kept here only. "" is "no project"."""
    link = _open(lid)
    with _lock:
        if bid and bid not in link["things"]:
            raise Refused("This project does not exist any more.")
        if not bid and values:
            bid = secrets.token_hex(8)
        if "name" in values:
            values = {**values, "name": values["name"].strip()}
            if not values["name"]:
                raise Refused("Give the project a name.")
        if values:
            _edit(link, bid, "board", values)
        if folder is not None:
            link["folders"][bid] = folder
        _save(link)
    if values:
        _changed(link)
    return bid


def set_task(lid: str, tid: str, values: dict, for_me: Optional[bool] = None) -> str:
    link = _open(lid)
    if for_me is not None:
        values["to"] = link["role"] if for_me else ("guest" if link["role"] == "host" else "host")
    for p in values.get("pictures") or []:
        picture(p)
    with _lock:
        if tid and (tid not in link["things"] or link["things"][tid]["kind"] != "task"):
            raise Refused("This task does not exist any more.")
        if not tid:
            if len(link["things"]) >= MAX_THINGS:
                raise Refused("This list is full. Remove old tasks.")
            if not (values.get("text") or "").strip() and not values.get("pictures"):
                raise Refused("Write the task first.")
            values = {"text": "", "board": "", "state": "open", "pictures": [], **values}
        if values.get("board") and values["board"] not in link["things"]:
            raise Refused("This project does not exist any more.")
        if values.get("state") == "open":
            values["agent"] = ""
            link["runs"].pop(tid, None)
        tid = tid or secrets.token_hex(8)
        _edit(link, tid, "task", values)
        _save(link)
    _changed(link)
    return tid


def seen(lid: str) -> None:
    link = _link(lid)
    with _lock:
        if link["fresh"]:
            link["fresh"] = {}
            _save(link)


def prepare(lid: str, tid: str, folder: str) -> dict:
    """The pictures of a task, copied into the folder its agent works in: it may not read outside it."""
    from . import workspace
    link = _link(lid)
    t = link["things"].get(tid)
    if not t:
        raise Refused("This task does not exist any more.")
    paths = []
    for p in _value(t, "pictures") or []:
        try:
            f = picture(p)
        except FileNotFoundError:
            raise Refused("A picture is still on its way. Try again in a moment.")
        try:
            paths.append(workspace.save_upload(folder, f.read_bytes(), f.suffix)["path"])
        except OSError:
            raise Refused("This folder does not take the pictures.")
        time.sleep(0.002)                        # save_upload names a file by the millisecond
    return {"pictures": paths}


def started(lid: str, tid: str, run: dict) -> None:
    """The task went to an agent here. The other side sees which agent, not where."""
    link = _link(lid)
    with _lock:
        if tid in link["things"]:
            link["runs"][tid] = {k: str(run.get(k) or "") for k in ("path", "id", "agent")}
            link["folders"][_value(link["things"][tid], "board") or ""] = str(run.get("path") or "")
    if not link["ended"]:
        set_task(lid, tid, {"state": "doing", "agent": str(run.get("label") or "An agent")[:40]})
