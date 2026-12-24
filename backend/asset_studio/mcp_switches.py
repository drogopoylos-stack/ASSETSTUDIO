"""Which MCP servers one project uses.

Every connected server puts its tool names into every chat, and again after each compaction: 126 names
and six instruction texts here, about 5,000 tokens, in chats that never call one. Turning a connector
off everywhere is too much — a video project needs it — so the choice is kept per project.

A connector is off by default in a project whose chats never called it. That is counted once, from the
saved chats (`count_use`), for the connectors known at that moment: one the user adds later starts on.
The user's own switches always win.

It is given to the CLI as `deniedMcpServers` in the session's own settings file. The user's Claude
settings are not touched, so `claude` in a terminal keeps every server.
"""
from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import threading
import time

from .config import DATA_DIR, claude_json, settings

_SEEN = DATA_DIR / "mcp" / "seen.json"
_LOCK = threading.Lock()
_OWN = {"studio"}                 # has its own switch in Settings


def _added() -> dict:
    """The servers the Studio itself adds to a chat (data/mcp/extra-servers.json)."""
    from . import extra_mcp
    try:
        return extra_mcp.servers() or {}
    except Exception:
        return {}


def _bare(project_id: str) -> str:
    from . import mission
    return project_id.removeprefix(mission.alt_prefix(project_id) or "")


def _chosen(setting: str, project_id: str) -> set[str]:
    table = settings.get(setting)
    names = table.get(_bare(project_id)) if isinstance(table, dict) else None
    return {n for n in names if isinstance(n, str) and n and n not in _OWN} if isinstance(names, list) else set()


def _usage() -> dict:
    try:
        d = json.loads(_SEEN.with_name("usage.json").read_text(encoding="utf-8"))
        return d if isinstance(d.get("names"), list) and isinstance(d.get("used"), dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def off(project_id: str) -> list[str]:
    usage = _usage()
    # The Studio and the CLI do not always agree on the case of the drive letter.
    unused = set(usage.get("names") or []) - set((usage.get("used") or {}).get(_bare(project_id).casefold()) or [])
    return sorted((unused - _OWN - _chosen("cc_mcp_on", project_id)) | _chosen("cc_mcp_off", project_id))


def chosen_signature(project_id: str) -> str:
    """Only what the user switched by hand: a change of this restarts the chat at its next message."""
    return "|".join(["+" + n for n in sorted(_chosen("cc_mcp_on", project_id))]
                    + ["-" + n for n in sorted(_chosen("cc_mcp_off", project_id))])


def note() -> str:
    """The same text in every project and after every switch: a changed system prompt re-sends the chat."""
    names = _usage().get("names")
    return ("Connectors (" + ", ".join(n.removeprefix("claude.ai ") for n in names) + ") can be off in a project. "
            "If you need one you do not have, it is only switched off here, not missing: tell the user to type "
            "/mcp in the chat box and turn it on. It works from the next message. Do not explain an installation.") if names else ""


def count_use(force: bool = False) -> dict:
    """Which project called which connector, from every saved chat. Reads gigabytes: once per PC."""
    from . import mission
    names = _names()
    if not names or (_usage() and not force):
        return _usage()
    by_tool = {re.sub(r"[^A-Za-z0-9_-]", "_", n).encode(): n for n in names}
    call = re.compile(rb'"name":\s*"mcp__(' + b"|".join(sorted(map(re.escape, by_tool), key=len, reverse=True)) + rb')__')
    used: dict[str, set] = {}
    for home in {mission.claude_projects_dir(), *(mission._alt_home(h) / "projects" for h in mission.alt_homes().values())}:
        for f in home.glob("*/**/*.jsonl"):
            found = used.setdefault(f.relative_to(home).parts[0].casefold(), set())
            try:
                with open(f, "rb") as fh:
                    for line in fh:
                        if b"mcp__" in line and b'"tool_use"' in line:
                            found.update(by_tool[t] for t in call.findall(line))
            except OSError:
                continue
    data = {"names": sorted(names), "used": {k: sorted(v) for k, v in sorted(used.items()) if v}}
    path = _SEEN.with_name("usage.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)
    return data


def start() -> None:
    """Count once, but only when a session has named the claude.ai connectors: a count without them
    would leave them on in every project for good."""
    if not _usage() and _seen():
        threading.Thread(target=count_use, name="connector-use", daemon=True).start()


def session_settings(project_id: str) -> dict:
    names = off(project_id)
    return {"deniedMcpServers": [{"serverName": n} for n in names]} if names else {}


def _seen() -> list[str]:
    try:
        raw = json.loads(_SEEN.read_text(encoding="utf-8"))
        return [n for n in raw if isinstance(n, str)] if isinstance(raw, list) else []
    except (OSError, ValueError):
        return []


def note_servers(servers) -> None:
    """The servers a session started with, from its first event. This is the only place that names the
    claude.ai connectors of the account."""
    names = {str(s.get("name")) for s in servers or [] if isinstance(s, dict) and s.get("name")} - _OWN
    with _LOCK:
        old = set(_seen())
        if names <= old:
            return
        try:
            _SEEN.parent.mkdir(parents=True, exist_ok=True)
            _SEEN.write_text(json.dumps(sorted(old | names)), encoding="utf-8")
        except OSError:
            pass
    start()


def _names() -> set[str]:
    names = set(_seen()) | set(_added())
    try:
        names |= set(json.loads(claude_json().read_text(encoding="utf-8")).get("mcpServers") or {})
    except (OSError, ValueError, AttributeError):
        pass
    return names - _OWN


def _info() -> dict:
    """What the last check found: {"at": when, "servers": {name: {status, error, source, tools}}}."""
    try:
        d = json.loads(_SEEN.with_name("info.json").read_text(encoding="utf-8"))
        return d if isinstance(d.get("servers"), dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def _built_in() -> list[dict]:
    """The Studio's own servers. Shown, never switched here: each has its switch in Settings."""
    from . import cc_session
    return [{"name": "studio", "on": cc_session._mcp_on()}]


def listing(project_id: str) -> dict:
    disabled, info, added = set(off(project_id)), _info(), _added()
    found, names = info.get("servers") or {}, _names()
    rows = []
    for n in sorted(names | disabled, key=str.lower):
        row = {"name": n, "on": n not in disabled, **(found.get(n) or {})}
        row["source"] = ("claudeai" if n.startswith("claude.ai ") else "studio" if n in added else "pc")
        rows.append(row)
    return {"ok": True, "servers": rows, "built_in": _built_in(), "checked_at": info.get("at") or 0}


# ------------------------------------------------------------------ is each one connected?
_CHECK = threading.Lock()
_CHECK_S = 14.0


def _ask_claude() -> list[dict]:
    """Claude Code's own `/mcp` list: a CLI that starts, connects, answers `mcp_status` and goes. No
    message is sent, so it costs no tokens; no conversation is made or touched."""
    from . import agents, cc_session
    exe = agents.detect("claude")
    if not exe:
        raise RuntimeError("Claude Code is not installed.")
    home = _SEEN.parent / "check"
    home.mkdir(parents=True, exist_ok=True)
    args = [exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--no-session-persistence"]
    added = _added()
    if added:
        cfg = home / "servers.json"
        cfg.write_text(json.dumps({"mcpServers": added}), encoding="utf-8")
        args += ["--mcp-config", str(cfg)]
    proc = subprocess.Popen(args, cwd=str(home), env=dict(os.environ), stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    lines: queue.Queue = queue.Queue()

    def read() -> None:
        for raw in proc.stdout:
            lines.put(raw)
        lines.put(None)

    def send(rid: str, subtype: str) -> None:
        proc.stdin.write((json.dumps({"type": "control_request", "request_id": rid,
                                      "request": {"subtype": subtype}}) + "\n").encode())
        proc.stdin.flush()

    threading.Thread(target=read, daemon=True).start()
    servers, end = None, time.monotonic() + _CHECK_S
    try:
        send("init", "initialize")
        send("s", "mcp_status")
        while time.monotonic() < end:
            try:
                raw = lines.get(timeout=max(0.05, end - time.monotonic()))
            except queue.Empty:
                break
            if raw is None:
                break
            try:
                r = json.loads(raw).get("response") or {}
            except (ValueError, AttributeError):
                continue
            if r.get("request_id") != "s":
                continue
            if r.get("subtype") != "success":
                raise RuntimeError(str(r.get("error") or "Claude Code could not list the connectors.")[:200])
            servers = (r.get("response") or {}).get("mcpServers") or []
            # The claude.ai ones join a moment after the local ones, so one early list is not all.
            if servers and time.monotonic() > end - _CHECK_S + 3 and not any(s.get("status") == "pending" for s in servers):
                break
            time.sleep(0.5)
            send("s", "mcp_status")
    except OSError:
        pass
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(4)
        except subprocess.TimeoutExpired:
            cc_session._force_kill_tree(proc.pid)
        if added:
            (home / "servers.json").unlink(missing_ok=True)      # it can hold keys
    if servers is None:
        raise RuntimeError("Claude Code did not answer. Try again.")
    return servers


def check(project_id: str) -> dict:
    """Ask again which connectors work, and what each can do. Only names and states are kept: a
    server's command, address and keys never leave Claude's own files."""
    asked = time.time()
    with _CHECK:
        if (_info().get("at") or 0) < asked:                    # else another chat's check just ended
            try:
                servers = _ask_claude()
            except (RuntimeError, OSError) as e:
                return {**listing(project_id), "error": str(e) or "The check failed."}
            found = {}
            for s in servers:
                name = str(s.get("name") or "")
                if name and name not in _OWN:
                    found[name] = {"status": str(s.get("status") or ""), "error": str(s.get("error") or "")[:300],
                                   "tools": [str(t.get("name")) for t in s.get("tools") or [] if isinstance(t, dict)]}
            note_servers(servers)
            for name in _names() - set(found):
                found[name] = {"status": "missing", "error": "", "tools": []}
            path = _SEEN.with_name("info.json")
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"at": time.time(), "servers": found}), encoding="utf-8")
            tmp.replace(path)
    return listing(project_id)


def switch(project_id: str, name: str, on: bool) -> dict:
    name = name.strip()
    if not name or name in _OWN or len(name) > 200:
        return {"ok": False, "error": "This server has its own switch in Settings."}
    with _LOCK:
        key = _bare(project_id)           # an empty list, not a removed key: settings.update merges
        settings.update({setting: {key: sorted(_chosen(setting, project_id) - {name} | ({name} if mine else set()))}
                         for setting, mine in (("cc_mcp_on", on), ("cc_mcp_off", not on))})
    return listing(project_id)
