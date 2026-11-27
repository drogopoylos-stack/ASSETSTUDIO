"""What runs on this PC for the Studio and its agents, what each part costs in RAM, and a Stop.

WHY. A PC with 33 GB showed 29.5 GB in use, and the answer took a dozen shell commands: ComfyUI
had held 32 GB for three days, a Vite server an agent started was still up, and fifty MCP helpers
(Blender, DaVinci, Fusion, PhotoCraft) sat behind sessions nobody was using. Every Claude session
starts one copy of each MCP server named in `~/.claude.json`, every Codex thread its own, and the
old copies stay. Nothing in the Studio showed any of it.

TWO KINDS, ONE SNAPSHOT.

* A LOCAL SERVER is a process LISTENING on a port, if it is a runtime (python, node, ollama…) or
  runs from the Studio's folder. Desktop apps that open a port for themselves (Discord, Battle.net,
  Resolve) are not servers in this sense and are not listed: stopping them is the user's call, in
  the app.
* An MCP HELPER is a process tree started from an MCP server definition. The definitions come from
  the three places that start them: `~/.claude.json` (every Claude session), the Studio's
  `data/mcp/extra-servers.json` (Studio sessions) and `~/.codex/config.toml` (Codex). A process
  matches a definition by the distinctive parts of its command line; the topmost match is the copy,
  and everything under it is that copy's RAM.

WHAT IS NEVER STOPPED: this backend and every process above it (the Electron window, its launcher).
The Studio's own MCP server (`mcp_engine.py`) is listed so its RAM is visible, but protected: a
session without it loses the Studio's tools.

A STOP NAMES A PROCESS BY PID AND START TIME. The list is a few seconds old when the button is
pressed, and Windows reuses PIDs; a PID whose start time no longer matches is refused, never killed.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Optional

from .config import DATA_DIR
from . import fsutil

try:
    import tomllib
except Exception:  # pragma: no cover - Python < 3.11
    tomllib = None  # type: ignore[assignment]

CLAUDE_JSON = Path.home() / ".claude.json"
CODEX_TOML = Path.home() / ".codex" / "config.toml"
STUDIO_MCP = DATA_DIR / "mcp" / "extra-servers.json"
# A Claude user-scope server switched off here: its definition, kept so it can be put back.
PAUSED_CLAUDE = DATA_DIR / "mcp" / "paused-claude-servers.json"

_LOCK = threading.Lock()

# A listener with one of these names is a server; anything else listening is a desktop app.
RUNTIMES = {"python.exe", "pythonw.exe", "node.exe", "bun.exe", "deno.exe", "uv.exe", "java.exe",
            "javaw.exe", "ruby.exe", "php.exe", "dotnet.exe", "ollama.exe", "ollama_llama_server.exe",
            "llama-server.exe", "python", "node", "ollama"}
# Process names that only start the real one. A stop climbs through them, so a `cmd /c vite`
# or a venv launcher does not stay behind after the server is gone.
WRAPPERS = {"cmd.exe", "bash.exe", "sh.exe", "powershell.exe", "pwsh.exe", "uv.exe", "uvx.exe",
            "conhost.exe"}
# Where the climb ends: a session, a shell window of the user, the desktop.
OWNERS = {"claude.exe": "Claude", "codex.exe": "Codex", "explorer.exe": "you",
          "windowsterminal.exe": "you", "electron.exe": "Asset Studio"}
# Never part of an MCP copy's match, whatever its command line says: the user's apps and the sessions.
NEVER_MATCH = {"chrome.exe", "msedge.exe", "firefox.exe", "claude.exe", "codex.exe", "electron.exe",
               "explorer.exe", "resolve.exe", "blender.exe", "discord.exe"}
LOOPBACK = {"127.0.0.1", "0.0.0.0", "::", "::1", "localhost"}

LABELS = {"davinci-resolve": "DaVinci Resolve", "use-fusion": "Fusion (DaVinci)", "blender": "Blender",
          "photocraft": "PhotoCraft", "discord_browser": "Discord browser", "discord-browser": "Discord browser",
          "node_repl": "Codex node REPL", "cua_repl": "Codex computer use", "studio": "Studio engine tools"}
# Started by something other than the three config files, but worth seeing.
BUILTIN_DEFS = [
    {"name": "studio", "source": "studio-core", "tokens": ["asset_studio\\mcp_engine.py"], "protected": True},
    {"name": "cua_repl", "source": "codex-plugin", "tokens": ["cua-repl"]},
]
_GENERIC = {"python", "python.exe", "python3", "pythonw.exe", "py", "py.exe", "cmd", "cmd.exe", "node",
            "node.exe", "npx", "npx.cmd", "uvx", "uvx.exe", "uv", "uv.exe", "bash", "bash.exe", "sh",
            "powershell", "powershell.exe", "pwsh", "pwsh.exe", "call", "run", "tool", "start"}
_PATHLIKE = re.compile(r"[\\/]|\.(py|js|mjs|cjs|cmd|bat|exe|ps1)$", re.I)


def _norm(s: str) -> str:
    return (s or "").replace("/", "\\").lower()


# --- MCP server definitions ------------------------------------------------------------------

def def_tokens(command: str, args: list) -> list[str]:
    """The parts of a server's command line that pick out ITS processes and nobody else's.

    A path keeps its last two parts (`davinci-resolve-mcp\\src\\server.py` would be too long to
    survive a venv launcher, `server.py` alone would match half the PC). A package after a generic
    runner (`uvx mcp-for-blender`) and a module after `-m` are kept whole. Flags, `${workspace}`
    and short words are dropped."""
    out: list[str] = []
    parts = [str(command or "")] + [str(a) for a in (args or [])]
    runner_generic = _norm(parts[0]).rsplit("\\", 1)[-1] in _GENERIC
    first_positional = True
    after_m = False
    for i, raw in enumerate(parts):
        t = raw.strip().strip('"')
        if not t or "${" in t:
            continue
        if t == "-m":
            after_m = True
            continue
        if t.startswith("-"):
            # A flag's value is somebody else's path: `--executable-path …\chrome.exe` would match
            # every Chrome on the PC. The server's own name comes before its options.
            if out:
                break
            continue
        if t.startswith("/") and len(t) <= 3:
            continue
        n = _norm(t)
        base = n.rsplit("\\", 1)[-1]
        if base in _GENERIC:
            continue
        tok = ""
        if after_m:
            tok, after_m = n, False
        elif _PATHLIKE.search(t) and not n.startswith(("http:", "https:", "file:")):
            segs = [p for p in n.split("\\") if p and p != "."]
            tok = "\\".join(segs[-2:]) if len(segs) > 1 else segs[-1] if segs else ""
        elif i > 0 and runner_generic and first_positional:
            tok = n
        if i > 0:
            first_positional = False
        if tok and len(tok) >= 6 and tok not in out:
            out.append(tok)
    return out


def _read_json(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def _codex_servers() -> dict:
    if not CODEX_TOML.is_file() or tomllib is None:
        return {}
    try:
        return tomllib.loads(CODEX_TOML.read_text(encoding="utf-8")).get("mcp_servers") or {}
    except Exception:
        return {}


def load_defs() -> list[dict]:
    defs: list[dict] = []
    for name, s in ((_read_json(CLAUDE_JSON).get("mcpServers") or {}).items()):
        if isinstance(s, dict) and s.get("command"):
            defs.append({"name": name, "source": "claude", "enabled": True,
                         "tokens": def_tokens(s.get("command"), s.get("args") or [])})
    for name, s in (_read_json(PAUSED_CLAUDE).items()):
        if isinstance(s, dict) and s.get("command"):
            defs.append({"name": name, "source": "claude", "enabled": False,
                         "tokens": def_tokens(s.get("command"), s.get("args") or [])})
    for name, s in ((_read_json(STUDIO_MCP).get("mcpServers") or {}).items()):
        if name != "studio" and isinstance(s, dict) and s.get("command"):
            defs.append({"name": name, "source": "studio", "enabled": s.get("enabled") is not False,
                         "tokens": def_tokens(s.get("command"), s.get("args") or [])})
    for name, s in _codex_servers().items():
        if isinstance(s, dict) and s.get("command"):
            defs.append({"name": name, "source": "codex", "enabled": s.get("enabled") is not False,
                         "tokens": def_tokens(s.get("command"), s.get("args") or [])})
    for b in BUILTIN_DEFS:
        defs.append({**b, "enabled": True})
    return defs


def _key(name: str) -> str:
    return name.lower().replace("_", "-")


# --- the process table -----------------------------------------------------------------------

def cmd_names(defs: list) -> set[str]:
    """The process names whose command line is worth reading. Reading one costs a cross-process
    read on Windows, and 300 of them took 1.4 s; svchost and friends never match anything."""
    names = set(RUNTIMES) | set(WRAPPERS)
    for d in defs:
        for t in d.get("tokens") or []:
            base = t.rsplit("\\", 1)[-1]
            if base.endswith(".exe"):
                names.add(base)
    return names


def take_snapshot(names: Optional[set] = None) -> tuple[dict, dict]:
    """({pid: row}, {pid: [ports]}) for this moment. Rows a process refuses to describe (another
    user's, a protected system one) keep what was readable; they are never stopped anyway.
    `names`: read the command line only for these process names (None: for all)."""
    import psutil

    procs: dict[int, dict] = {}
    for p in psutil.process_iter(["pid", "ppid", "name", "create_time"]):
        info = p.info
        try:
            mi = p.memory_info()
            rss, priv = int(mi.rss), int(getattr(mi, "private", 0) or getattr(mi, "vms", 0))
        except Exception:
            rss = priv = 0
        cmd: list = []
        if names is None or (info.get("name") or "").lower() in names:
            try:
                cmd = p.cmdline() or []
            except Exception:
                cmd = []
        procs[info["pid"]] = {
            "pid": info["pid"], "ppid": info.get("ppid") or 0, "name": (info.get("name") or "").lower(),
            "cmd": " ".join(cmd) if isinstance(cmd, list) else str(cmd),
            "created": float(info.get("create_time") or 0.0), "rss": rss, "private": priv,
        }
    listens: dict[int, list[int]] = {}
    try:
        for c in psutil.net_connections(kind="tcp"):
            if c.status == psutil.CONN_LISTEN and c.pid and c.laddr and c.laddr.ip in LOOPBACK:
                ports = listens.setdefault(c.pid, [])
                if c.laddr.port not in ports:
                    ports.append(c.laddr.port)
    except Exception:
        pass
    return procs, listens


def _children(procs: dict) -> dict[int, list[int]]:
    kids: dict[int, list[int]] = {}
    for pid, r in procs.items():
        if r["ppid"] in procs and r["ppid"] != pid:
            kids.setdefault(r["ppid"], []).append(pid)
    return kids


def _tree(pid: int, kids: dict) -> list[int]:
    out, stack, seen = [], [pid], set()
    while stack:
        x = stack.pop()
        if x in seen:
            continue
        seen.add(x)
        out.append(x)
        stack.extend(kids.get(x, []))
    return out


def _parent(procs: dict, pid: int) -> Optional[dict]:
    r = procs.get(pid)
    if not r:
        return None
    p = procs.get(r["ppid"])
    # A parent that started AFTER its child is a reused PID, not the parent.
    if p and p["created"] and r["created"] and p["created"] > r["created"] + 1:
        return None
    return p


def _ancestors(procs: dict, pid: int) -> list[int]:
    out, seen = [], {pid}
    p = _parent(procs, pid)
    while p and p["pid"] not in seen and len(out) < 64:
        out.append(p["pid"])
        seen.add(p["pid"])
        p = _parent(procs, p["pid"])
    return out


def _owner(procs: dict, pid: int) -> tuple[str, int]:
    """Who started this: the first session, shell window or desktop above it."""
    for a in _ancestors(procs, pid):
        n = procs[a]["name"]
        if n in OWNERS:
            return OWNERS[n], a
        if a == os.getpid():
            return "Asset Studio", a
    return "", 0


def _same_launch(parent: dict, child: dict) -> bool:
    """A venv launcher and the interpreter it starts carry the same arguments."""
    def tail(r):
        c = _norm(r["cmd"])
        return c.split(".exe", 1)[-1].strip(' "') if ".exe" in c else c
    return parent["name"] == child["name"] and tail(parent) == tail(child) and tail(child) != ""


def _stop_root(procs: dict, kids: dict, pid: int, protected: set) -> int:
    """Climb from a listener through the wrappers that exist only to start it."""
    cur = pid
    for _ in range(8):
        p = _parent(procs, cur)
        if not p or p["pid"] in protected:
            break
        live_kids = [k for k in kids.get(p["pid"], []) if procs[k]["name"] != "conhost.exe"]
        only_this = live_kids == [cur]
        wrapper = p["name"] in WRAPPERS or "npx-cli.js" in _norm(p["cmd"]) or _same_launch(p, procs[cur])
        if not (wrapper and only_this):
            break
        cur = p["pid"]
    return cur


def _short(cmd: str, n: int = 140) -> str:
    c = re.sub(r"\s+", " ", cmd or "").strip()
    return c if len(c) <= n else c[: n - 1] + "…"


def _server_label(r: dict, ports: list, services: list) -> tuple[str, str]:
    """(label, managed service id) for a listener."""
    for s in services:
        if s.get("port") and s["port"] in ports:
            return s["name"].split(" (")[0], s["id"]
    c = _norm(r["cmd"])
    if r["pid"] == os.getpid():
        return "Asset Studio backend", ""
    if "asset_studio.main" in c or "asset_studio\\main" in c:
        return "Another Asset Studio backend", ""
    if "comfyui" in c:
        return "ComfyUI", ""
    if "vite" in c:
        return ("Vite preview" if " preview" in c else "Vite dev server"), ""
    for k, v in (("next", "Next.js server"), ("webpack", "Webpack dev server"), ("http.server", "Python web server"),
                 ("uvicorn", "Uvicorn server"), ("ollama", "Ollama"), ("llama-server", "llama.cpp server")):
        if k in c:
            return v, ""
    return r["name"].replace(".exe", "") + " server", ""


def _project_of(r: dict) -> str:
    import psutil
    try:
        return psutil.Process(r["pid"]).cwd()
    except Exception:
        m = re.search(r"([a-z]:\\[^\"]*?)\\node_modules\\", _norm(r["cmd"]))
        return m.group(1) if m else ""


def classify(procs: dict, listens: dict, defs: list, me: int, services: Optional[list] = None,
             with_project: bool = True) -> dict:
    """The snapshot as the panel shows it. Pure over its inputs, so it can be tested."""
    kids = _children(procs)
    protected = {me, *_ancestors(procs, me)}
    mb = lambda pids, k: round(sum(procs[p][k] for p in pids if p in procs) / 2**20)  # noqa: E731

    # MCP: every process that matches a definition, then the topmost match per definition.
    by_name: dict[str, dict] = {}
    claimed: set[int] = set()
    for d in defs:
        g = by_name.setdefault(_key(d["name"]), {"name": d["name"], "label": LABELS.get(d["name"]) or LABELS.get(_key(d["name"])) or d["name"],
                                                 "sources": [], "copies": [], "protected": False, "_tokens": []})
        if d.get("protected"):
            g["protected"] = True
        if d["source"] in ("claude", "studio", "codex"):
            g["sources"].append({"source": d["source"], "enabled": bool(d.get("enabled", True))})
        g["_tokens"].extend(t for t in d.get("tokens") or [] if t not in g["_tokens"])
    for key, g in by_name.items():
        toks = g.pop("_tokens")
        if not toks:
            continue
        hit = {pid for pid, r in procs.items()
               if r["name"] not in NEVER_MATCH and pid not in protected
               and any(t in _norm(r["cmd"]) for t in toks)}
        roots = [pid for pid in hit if not (procs[pid]["ppid"] in hit and _parent(procs, pid))]
        for root in sorted(roots, key=lambda x: procs[x]["created"]):
            tree = [p for p in _tree(root, kids) if p not in claimed]
            claimed.update(tree)
            who, opid = _owner(procs, root)
            project = ""
            if with_project and who == "Claude" and opid:
                project = _project_of(procs[opid])
            g["copies"].append({"id": f"{root}:{int(procs[root]['created'])}", "pid": root, "processes": len(tree),
                                "owner": who or "nobody (left over)", "owner_pid": opid, "project": project,
                                "started": procs[root]["created"], "ram_mb": mb(tree, "rss"),
                                "private_mb": mb(tree, "private")})
    mcp = []
    for g in by_name.values():
        g["ram_mb"] = sum(c["ram_mb"] for c in g["copies"])
        g["private_mb"] = sum(c["private_mb"] for c in g["copies"])
        mcp.append(g)
    mcp.sort(key=lambda g: (-g["ram_mb"], g["label"].lower()))

    servers = []
    for pid, ports in listens.items():
        r = procs.get(pid)
        if not r or not ports or pid in claimed or pid in (0, 4):
            continue
        in_studio = "asset studio" in r["cmd"].lower()
        if r["name"] not in RUNTIMES and not in_studio:
            continue
        label, sid = _server_label(r, ports, services or [])
        guard = pid in protected
        root = pid if guard else _stop_root(procs, kids, pid, protected)
        # The Studio's own row is the backend alone: its children are the sessions, ComfyUI and the
        # helpers, each counted in its own row.
        tree = [pid] if guard else [p for p in _tree(root, kids) if p not in claimed]
        who, _ = _owner(procs, root)
        servers.append({"id": f"{root}:{int(procs[root]['created'])}", "pid": pid, "root_pid": root,
                        "ports": sorted(ports), "label": label, "service": sid,
                        "command": _short(r["cmd"]), "project": _project_of(r) if with_project and not guard else "",
                        "owner": who or "", "started": r["created"],
                        "ram_mb": mb(tree, "rss"), "private_mb": mb(tree, "private"), "processes": len(tree),
                        "protected": guard,
                        "why": "This is the Studio itself. Restart it from Settings." if guard else ""})
    servers.sort(key=lambda s: (s["protected"], -s["ram_mb"]))
    return {"servers": servers, "mcp": mcp}


def _services() -> list[dict]:
    try:
        from .services import manager
        return [{"id": s.id, "name": s.name, "port": s.port} for s in manager.specs()]
    except Exception:
        return []


def snapshot() -> dict:
    import psutil

    defs = load_defs()
    procs, listens = take_snapshot(cmd_names(defs))
    out = classify(procs, listens, defs, os.getpid(), _services())
    vm = psutil.virtual_memory()
    out["ram"] = {"used_gb": round((vm.total - vm.available) / 2**30, 1), "total_gb": round(vm.total / 2**30, 1),
                  "percent": vm.percent}
    out["at"] = time.time()
    return out


# --- stopping ----------------------------------------------------------------------------------

def _kill_tree(pid: int) -> bool:
    import psutil
    try:
        root = psutil.Process(pid)
        kids = root.children(recursive=True)
    except Exception:
        return False
    for p in [*kids, root]:
        try:
            p.kill()
        except Exception:
            pass
    psutil.wait_procs([*kids, root], timeout=5)
    return True


def stop(ids: list[str], *, servers: bool = True, mcp: bool = True, everything: bool = False) -> dict:
    """Stop the named entries, or every stoppable one with `everything`. Each id is checked against a
    FRESH snapshot (pid AND start time), so a stale list cannot stop a process that reused a PID."""
    with _LOCK:
        defs = load_defs()
        snap = classify(*take_snapshot(cmd_names(defs)), defs, os.getpid(), _services(), with_project=False)
        want = set(ids or [])
        stopped, refused = [], []
        if servers:
            for s in snap["servers"]:
                if not (everything or s["id"] in want):
                    continue
                want.discard(s["id"])
                if s["protected"]:
                    if not everything:
                        refused.append({"id": s["id"], "why": s["why"]})
                    continue
                ok = False
                if s["service"]:
                    try:
                        from .services import manager
                        manager.stop(s["service"])
                        ok = True
                    except Exception:
                        ok = False
                ok = _kill_tree(s["root_pid"]) or ok
                (stopped if ok else refused).append({"id": s["id"], "label": s["label"], "ram_mb": s["ram_mb"],
                                                      **({} if ok else {"why": "Windows refused"})})
        if mcp:
            for g in snap["mcp"]:
                for c in g["copies"]:
                    if not (everything or c["id"] in want or f"mcp:{_key(g['name'])}" in want):
                        continue
                    want.discard(c["id"])
                    if g["protected"]:
                        if not everything:
                            refused.append({"id": c["id"], "why": f"{g['label']} carries the Studio's own tools."})
                        continue
                    ok = _kill_tree(c["pid"])
                    (stopped if ok else refused).append({"id": c["id"], "label": g["label"], "ram_mb": c["ram_mb"],
                                                          **({} if ok else {"why": "Windows refused"})})
                want.discard(f"mcp:{_key(g['name'])}")
        for gone in want:
            refused.append({"id": gone, "why": "Not running any more, or the process number now belongs to another program."})
    return {"stopped": stopped, "refused": refused, "freed_mb": sum(s["ram_mb"] for s in stopped)}


# --- start in new sessions ---------------------------------------------------------------------

def set_codex_enabled(text: str, name: str, enabled: bool) -> Optional[str]:
    """`text` with `enabled = …` set in `[mcp_servers.<name>]`, or None if there is no such table.
    A text edit, not a TOML rewrite: the rest of the user's config stays byte for byte."""
    lines = text.splitlines(keepends=True)
    hdr = re.compile(r'^\s*\[\s*mcp_servers\s*\.\s*(?:"%s"|\'%s\'|%s)\s*\]\s*(#.*)?$'
                     % (re.escape(name), re.escape(name), re.escape(name)))
    start = next((i for i, l in enumerate(lines) if hdr.match(l.rstrip("\r\n"))), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
    nl = "\r\n" if lines[start].endswith("\r\n") else "\n"
    val = "true" if enabled else "false"
    for i in range(start + 1, end):
        if re.match(r"^\s*enabled\s*=", lines[i]):
            lines[i] = f"enabled = {val}{nl}"
            return "".join(lines)
    lines.insert(start + 1, f"enabled = {val}{nl}")
    return "".join(lines)


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".studio-tmp")
    tmp.write_text(text, encoding="utf-8", newline="")
    fsutil.replace(tmp, path)


def _claude_cli(args: list[str]) -> tuple[bool, str]:
    from .cc_session import find_claude
    exe = find_claude()
    if not exe:
        return False, "The claude CLI was not found."
    try:
        r = subprocess.run([exe, *args], capture_output=True, text=True, timeout=60,
                           stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:
        return False, str(e)
    return r.returncode == 0, (r.stderr or r.stdout or "").strip()[-400:]


def set_autostart(name: str, source: str, enabled: bool) -> dict:
    """Start this MCP server in NEW sessions, or not. Running copies are not touched (Stop does that);
    a session that is open keeps the servers it started with."""
    with _LOCK:
        if source == "studio":
            data = _read_json(STUDIO_MCP)
            srv = (data.get("mcpServers") or {}).get(name)
            if not isinstance(srv, dict):
                return {"ok": False, "error": f"{name} is not in {STUDIO_MCP.name}"}
            srv["enabled"] = bool(enabled)
            _write_atomic(STUDIO_MCP, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
            return {"ok": True}
        if source == "codex":
            try:
                text = CODEX_TOML.read_text(encoding="utf-8")
            except OSError as e:
                return {"ok": False, "error": str(e)}
            new = set_codex_enabled(text, name, enabled)
            if new is None:
                return {"ok": False, "error": f"[mcp_servers.{name}] is not in {CODEX_TOML}"}
            if new != text:
                _write_atomic(CODEX_TOML, new)
            return {"ok": True}
        if source == "claude":
            # Through the CLI, not a file edit: every running Claude process rewrites ~/.claude.json
            # and the CLI is the one writer that merges with them instead of racing them.
            paused = _read_json(PAUSED_CLAUDE)
            if not enabled:
                cur = (_read_json(CLAUDE_JSON).get("mcpServers") or {}).get(name)
                if not isinstance(cur, dict):
                    return {"ok": name in paused}
                paused[name] = cur
                PAUSED_CLAUDE.parent.mkdir(parents=True, exist_ok=True)
                _write_atomic(PAUSED_CLAUDE, json.dumps(paused, indent=2, ensure_ascii=False) + "\n")
                ok, msg = _claude_cli(["mcp", "remove", name, "-s", "user"])
                return {"ok": ok, **({} if ok else {"error": msg})}
            spec = paused.get(name)
            if not isinstance(spec, dict):
                return {"ok": False, "error": f"No saved definition for {name}."}
            ok, msg = _claude_cli(["mcp", "add-json", name, json.dumps(spec), "-s", "user"])
            if ok:
                paused.pop(name, None)
                _write_atomic(PAUSED_CLAUDE, json.dumps(paused, indent=2, ensure_ascii=False) + "\n")
            return {"ok": ok, **({} if ok else {"error": msg})}
        return {"ok": False, "error": f"unknown source {source}"}
