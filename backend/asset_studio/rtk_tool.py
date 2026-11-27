"""RTK: shorter command output for agents, only where it cannot change what an agent decides.

WHY (2026-11-22): RTK (github.com/rtk-ai/rtk, the Apache-2.0 "oss" build) rewrites a shell command
so its output is compressed before the agent reads it: a test run shows the failures and a count of
the passes, `git push` one confirmation line instead of progress meters. On test, build and lint
output that is a real saving.

Its defaults go further than the owner's rule ("save tokens, but it must work perfectly") allows.
Measured on v1.2.1: `cat` becomes `rtk read`, `git status` stops at 15 files, `grep` at 25 matches
a file, `find` skips node_modules, `curl` and `jq` output is filtered, `git diff` loses context.
An agent that edits code from what it read must read it exactly. So the Studio does not hand RTK
every command: `should_compress()` lets through only the families whose long output is noise
(test runners, builds, type checks, linters, installs, git add/commit/push/pull/fetch, docker
listings), and only when every part of a chain is one of those or a `cd`. Anything with a pipe or
a redirection the agent wrote is left alone: the agent already chose what to keep.

RTK never hides a failure: it keeps the exit code, prints the failing tests in full, and says
where the complete output is kept (`rtk bypass <cmd>` runs anything unfiltered).

Installed by the Studio itself into ~/.local/bin, from the GitHub release, checksum-verified.
"""
from __future__ import annotations

import hashlib
import io
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path

VERSION = "v1.2.1"
ASSET = "rtk-oss-x86_64-pc-windows-msvc.zip"
BASE = f"https://github.com/rtk-ai/rtk/releases/download/{VERSION}/"
BIN_DIR = Path.home() / ".local" / "bin"

_state: dict = {"installing": False, "error": "", "checked": 0.0}

# ---------------------------------------------------------------------------- what RTK may touch

_NPM_SCRIPTS = {"build", "test", "lint", "typecheck", "type-check", "check", "tsc"}
_NPX_TOOLS = {"tsc", "vitest", "jest", "eslint", "prettier", "playwright", "next", "ng"}
_GIT_SUBS = {"add", "commit", "push", "pull", "fetch"}


def _head(tok: str) -> str:
    h = tok.replace("\\", "/").rsplit("/", 1)[-1].lower()
    for ext in (".exe", ".cmd", ".bat"):
        if h.endswith(ext):
            h = h[: -len(ext)]
    return h


def _segment_ok(toks: list) -> bool:
    """One simple command (no operators). True if it is `cd` or a family RTK may compress."""
    while toks and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[0]):      # FOO=1 pytest
        toks = toks[1:]
    if not toks:
        return False
    h, rest = _head(toks[0]), toks[1:]
    sub = rest[0].lower() if rest else ""
    if h == "cd":
        return True
    if h in ("pytest", "py.test", "tsc", "vitest", "jest", "eslint", "mypy", "golangci-lint"):
        return True
    if h == "ruff":
        return sub == "check"
    if h == "cargo":
        return sub in ("test", "build", "check", "clippy")
    if h == "go":
        return sub in ("test", "build", "vet")
    if h in ("npm", "pnpm", "yarn"):
        if sub in ("install", "i", "ci", "test"):
            return True
        return sub == "run" and len(rest) > 1 and rest[1].lower() in _NPM_SCRIPTS
    if h == "npx":
        tools = [t for t in rest if not t.startswith("-")]
        return bool(tools) and _head(tools[0]) in _NPX_TOOLS
    if h == "git":
        return sub in _GIT_SUBS
    if h == "docker":
        return sub in ("ps", "images", "build")
    if h in ("pip", "pip3"):
        return sub == "install"
    if h in ("python", "python3", "py"):
        return len(rest) >= 2 and rest[0] == "-m" and (rest[1] == "pytest" or (rest[1] == "pip" and len(rest) > 2 and rest[2] == "install"))
    if h in ("dotnet",):
        return sub in ("build", "test")
    if h in ("gradle", "gradlew", "mvn"):
        return True
    return False


def should_compress(command: str) -> bool:
    """Pure. True only when EVERY part of the command is safe to shorten (see the module note)."""
    c = (command or "").strip()
    if not c or "\n" in c or "$(" in c or "`" in c:
        return False
    c = re.sub(r"\s2>&1(?=\s|$)", "", c)                 # "…build 2>&1" is still the same output
    try:
        lex = shlex.shlex(c, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        toks = list(lex)
    except ValueError:                                    # an unclosed quote: leave it alone
        return False
    segs, cur = [], []
    for t in toks:
        if t in ("&&", "||", ";"):
            segs.append(cur)
            cur = []
        elif t and set(t) <= set("|&;<>()"):              # a pipe, a redirect, a subshell
            return False
        else:
            cur.append(t)
    segs.append(cur)
    if not all(segs):
        return False
    real = [s for s in segs if _head(s[0]) != "cd"]
    return bool(real) and all(_segment_ok(s) for s in segs)


# ------------------------------------------------------------------------------- the executable

def exe() -> str:
    """The rtk.exe the Studio installed, else one on PATH, else ""."""
    p = BIN_DIR / ("rtk.exe" if os.name == "nt" else "rtk")
    if p.exists():
        return str(p)
    return shutil.which("rtk") or ""


def _download(url: str) -> bytes:
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "asset-studio"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def install() -> dict:
    """Fetch the oss build and its checksum file; refuse on any mismatch. Windows only."""
    if os.name != "nt":
        return {"ok": False, "error": "the Studio installs RTK on Windows only; use `brew install rtk` here"}
    try:
        data = _download(BASE + ASSET)
        sums = _download(BASE + "checksums.txt").decode("utf-8", "replace")
        want = next((ln.split()[0] for ln in sums.splitlines() if ln.strip().endswith(ASSET)), "")
        got = hashlib.sha256(data).hexdigest()
        if not want or want.lower() != got:
            return {"ok": False, "error": "checksum mismatch: the download was refused"}
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            name = next((n for n in z.namelist() if n.lower().endswith("rtk.exe")), "")
            if not name:
                return {"ok": False, "error": "rtk.exe is not in the archive"}
            BIN_DIR.mkdir(parents=True, exist_ok=True)
            tmp = BIN_DIR / "rtk.exe.part"
            tmp.write_bytes(z.read(name))
            os.replace(tmp, BIN_DIR / "rtk.exe")
        return {"ok": True, "path": str(BIN_DIR / "rtk.exe")}
    except Exception as e:                                    # noqa: BLE001
        return {"ok": False, "error": str(e)[:200]}


def ensure_async() -> None:
    """Install in the background if the switch is on and RTK is missing. Never blocks a send."""
    if exe() or _state["installing"]:
        return
    _state["installing"] = True
    _state["error"] = ""

    def run():
        try:
            r = install()
            _state["error"] = "" if r.get("ok") else r.get("error", "install failed")
        finally:
            _state["installing"] = False
    threading.Thread(target=run, name="rtk-install", daemon=True).start()


def version() -> str:
    e = exe()
    if not e:
        return ""
    try:
        r = subprocess.run([e, "--version"], capture_output=True, text=True, timeout=5)
        return (r.stdout or "").strip()
    except Exception:
        return ""


def saved() -> dict:
    """What RTK has saved on this PC, from its own counter (`rtk gain`)."""
    e = exe()
    if not e:
        return {}
    try:
        r = subprocess.run([e, "gain", "--format", "json"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=8)
        import json
        d = json.loads(r.stdout or "{}")
        s = d.get("summary") or d
        return {"commands": s.get("total_commands") or s.get("commands") or 0,
                "tokens_saved": s.get("total_saved") or s.get("tokens_saved") or 0,
                "pct": s.get("avg_savings_pct") or s.get("savings_pct") or 0}
    except Exception:
        return {}


def status() -> dict:
    e = exe()
    return {"installed": bool(e), "path": e, "version": version() if e else "",
            "installing": _state["installing"], "error": _state["error"],
            "saved": saved() if e else {}, "at": time.time()}
