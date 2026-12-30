"""Agent profiles: a subagent on an exact model at an exact effort, chosen by name.

WHY. Claude Code's Agent tool chooses a model FAMILY for one agent (sonnet / opus / haiku / fable),
never the version and never the effort. Both live only in an agent definition, and the CLI reads
definitions when a session starts. Asked for "an Opus 5.5 agent at xhigh", a session could only send
a general-purpose agent and hope: that agent inherits the parent's model and the effort of the turn
that sent it.

WHAT. Every Claude session the Studio starts gets one definition per (model, effort) through
`--agents <file>`: opus-5-5-xhigh, sonnet-5-5-high, fable-5-1-max, haiku-4-5, ... The CLI lists them
for the main agent, and `routing_note()` says how the names read, so the agent picks the profile
itself instead of asking. Each profile carries the core of Claude Code's own general-purpose prompt, so it
works like the general-purpose agent in everything except the model and the effort.

PROVED on CLI 2.1.291 (2026-10-08, data/tmp/agentprobe): an --agents file with model
"claude-opus-5-5" and effort "xhigh" ran the subagent on claude-opus-5-5 at xhigh. The CLI's own help
for the field names only low/medium/high/max, but xhigh is honoured. The subagent's transcript
records the effort on every line ("effort", "perTurnEffort"); subagents.py reads it, so the card
shows what the agent really ran at, not what it says about itself. A definition with neither field
inherits the parent's model and the effort of the turn; Haiku 4.5 has no effort at all.

THE MODELS come from the CLI's own catalog, read out of the installed binary once per version (0.2 s
on a 250 MB binary): the newest model of each family, with the efforts its capability list names. A
Claude Code that adds a model gives it profiles with no change here. A model this account was refused
on a real turn (model_access) is skipped for the next-newest of its family.
"""
from __future__ import annotations

import hashlib
import json
import mmap
import os
import re
import threading
from pathlib import Path
from typing import Optional

from .config import DATA_DIR, settings

FAMILIES = ("opus", "sonnet", "fable", "haiku")
EFFORT_ORDER = ("low", "medium", "high", "xhigh", "max")
# capability in the catalog -> the efforts it allows
_EFFORT_CAPS = (("effort", ("low", "medium", "high")), ("xhigh_effort", ("xhigh",)), ("max_effort", ("max",)))

# The prompt every profile runs on. Its first paragraph is Claude Code 2.1.291's built-in
# general-purpose agent prompt word for word (agent_profiles_test checks that the installed CLI still
# carries it); the guidelines are that prompt's rules that apply to any task, not only to research.
# It is kept short on purpose: the terminal view cannot read --agents from a file (cc_session
# _tui_args puts the same object inline on the command line), and 16 copies of a long prompt would
# not fit there.
PROFILE_PROMPT = (
    "You are an agent for Claude Code, Anthropic's official CLI for Claude. Given the user's message, "
    "you should use the tools available to complete the task. Complete the task fully—don't "
    "gold-plate, but don't leave it half-done. When you complete the task, respond with a concise "
    "report covering what was done and any key findings — the caller will relay this to the user, "
    "so it only needs the essentials.\n\n"
    "Guidelines:\n"
    "- Search broadly when you don't know where something lives; use Read when you know the path.\n"
    "- NEVER create files unless they're absolutely necessary for achieving your goal. ALWAYS prefer "
    "editing an existing file to creating a new one.\n"
    "- NEVER proactively create documentation files (*.md) or README files unless asked.\n"
    "- You are already the dedicated agent for this task. Do the work directly — do not re-delegate "
    "your entire assignment to another single subagent."
)

_ALL = list(EFFORT_ORDER)
# What the catalog said on CLI 2.1.291, with the 5.6 models of 2.1.354 added - the answer when
# neither the account's catalog nor the binary can be read.
FALLBACK: dict[str, dict] = {
    "claude-opus-5-6": {"name": "Opus 5.6", "efforts": _ALL},
    "claude-opus-5-5": {"name": "Opus 5.5", "efforts": _ALL},
    "claude-opus-5": {"name": "Opus 5", "efforts": _ALL},
    "claude-opus-4-8": {"name": "Opus 4.8", "efforts": _ALL},
    "claude-sonnet-5-6": {"name": "Sonnet 5.6", "efforts": _ALL},
    "claude-sonnet-5-5": {"name": "Sonnet 5.5", "efforts": _ALL},
    "claude-sonnet-5": {"name": "Sonnet 5", "efforts": _ALL},
    "claude-fable-5-2": {"name": "Fable 5.2", "efforts": _ALL},
    "claude-fable-5-1": {"name": "Fable 5.1", "efforts": _ALL},
    "claude-fable-5": {"name": "Fable 5", "efforts": _ALL},
    "claude-haiku-4-5": {"name": "Haiku 4.5", "efforts": []},
}

# An undated id only: "claude-haiku-4-5-20251001" is the same model under its dated name.
_ID = re.compile(rb'id:"(claude-(?:opus|sonnet|fable|haiku)-\d+(?:-\d{1,2})?)"')
_VER = re.compile(r"^claude-(opus|sonnet|fable|haiku)-(\d+)(?:-(\d{1,2}))?$")

_lock = threading.Lock()
_cat: dict = {"key": None, "models": None}


def enabled() -> bool:
    return bool(settings.get("cc_agent_profiles", True))


def _parse_binary(path: Path) -> dict[str, dict]:
    """Read the model entries out of the CLI binary: name and the efforts its capabilities allow."""
    out: dict[str, dict] = {}
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        for m in _ID.finditer(mm):
            mid = m.group(1).decode()
            if mid in out:
                continue
            seg = mm[m.start(): m.start() + 3000]
            nxt = seg.find(b'id:"claude-', 10)
            if nxt > 0:
                seg = seg[:nxt]
            caps_m = re.search(rb"capabilities:\[([^\]]*)\]", seg)
            if not caps_m:
                continue                              # a mention of the id, not its catalog entry
            caps = set(re.findall(rb'"([a-z_0-9]+)"', caps_m.group(1)))
            name_m = re.search(rb'display_name:"([^"]+)"', seg) or re.search(rb'\bname:"([^"]+)"', seg)
            efforts = [e for cap, es in _EFFORT_CAPS if cap.encode() in caps for e in es]
            out[mid] = {"name": name_m.group(1).decode() if name_m else mid,
                        "efforts": [e for e in EFFORT_ORDER if e in efforts]}
    return out


# THE ACCOUNT'S OWN CATALOG. From about CLI 2.1.347 the binary no longer holds `id:"claude-..."`
# entries, so `_parse_binary` found nothing in any installed version and every session ran on
# FALLBACK without a word - which is why Opus 5.6 could not appear by itself. The CLI now fetches the
# model list for the signed-in organization and keeps it at
# <config>/cache/model-catalog/<organization uuid>-<hash>-cc.json: every model with its name, its
# effort levels, and whether it is deprecated or disabled. That file is the truth for this account.
_ACCT: dict = {"key": None, "models": None}


def _account_org() -> str:
    for f in (_config_dir() / ".claude.json", Path.home() / ".claude.json"):
        try:
            acct = json.loads(f.read_text(encoding="utf-8")).get("oauthAccount") or {}
        except (OSError, ValueError, AttributeError):
            continue
        if acct.get("organizationUuid"):
            return str(acct["organizationUuid"])
    return ""


def _parse_account(data: dict) -> dict[str, dict]:
    cfg = (data.get("catalog") or {}).get("config") or {}
    out: dict[str, dict] = {}
    for m in cfg.get("models") or []:
        if not isinstance(m, dict):
            continue
        mid = re.sub(r"-\d{8}$", "", str(m.get("id") or ""))      # a dated id is the same model
        if not _VER.match(mid) or mid in out or m.get("disabled") or m.get("section") == "deprecated":
            continue
        levels = (m.get("runtime") or {}).get("effort_levels") or []
        out[mid] = {"name": str(m.get("name") or mid), "efforts": [e for e in EFFORT_ORDER if e in levels]}
    return out


def _account_catalog() -> Optional[dict[str, dict]]:
    """The signed-in organization's model list, newest fetch first; None when there is none."""
    files = sorted((_config_dir() / "cache" / "model-catalog").glob("*-cc.json"),
                   key=lambda f: f.stat().st_mtime if f.exists() else 0, reverse=True)
    if not files:
        return None
    org = _account_org()
    mine = [f for f in files if org and f.name.startswith(org + "-")]
    f = (mine or files)[0]
    try:
        st = f.stat()
        key = "%s|%d|%d" % (f, st.st_size, st.st_mtime_ns)
        if _ACCT["key"] == key:
            return _ACCT["models"]
        data = json.loads(f.read_text(encoding="utf-8"))
        models = _parse_account(data) or None
    except (OSError, ValueError):
        return None
    _ACCT.update(key=key, models=models)
    return models


def catalog(exe: str = "") -> dict[str, dict]:
    """The models this account can use: the CLI's own account catalog when it has one; otherwise the
    installed binary, cached per binary (path, size, mtime) in memory and on disk; otherwise FALLBACK."""
    acct = _account_catalog()
    if acct:
        return acct
    p = Path(exe) if exe else None
    try:
        st = p.stat() if p and p.suffix.lower() == ".exe" else None
    except OSError:
        st = None
    if st is None:
        return dict(FALLBACK)
    key = "%s|%d|%d" % (str(p).lower(), st.st_size, int(st.st_mtime))
    with _lock:
        if _cat["key"] == key and _cat["models"]:
            return _cat["models"]
        cache = DATA_DIR / "agent_profiles" / "catalog.json"
        models: Optional[dict] = None
        try:
            saved = json.loads(cache.read_text(encoding="utf-8"))
            if saved.get("key") == key and saved.get("models"):
                models = saved["models"]
        except (OSError, ValueError):
            pass
        if models is None:
            try:
                models = _parse_binary(p) or None
            except (OSError, ValueError):
                models = None
            if models:
                try:
                    cache.parent.mkdir(parents=True, exist_ok=True)
                    tmp = cache.with_suffix(".tmp")
                    tmp.write_text(json.dumps({"key": key, "models": models}, indent=1), encoding="utf-8")
                    os.replace(tmp, cache)
                except OSError:
                    pass
        _cat.update(key=key, models=models or dict(FALLBACK))
        return _cat["models"]


def _blocked(mid: str) -> bool:
    try:
        from . import model_access
        return model_access.is_blocked(mid)
    except Exception:
        return False


def newest(models: dict[str, dict], family: str) -> Optional[str]:
    """The newest model of a family that this account was not refused on."""
    best: Optional[tuple] = None
    for mid in models:
        m = _VER.match(mid)
        if not m or m.group(1) != family or _blocked(mid):
            continue
        v = (int(m.group(2)), int(m.group(3) or 0))
        if best is None or v > best[0]:
            best = (v, mid)
    return best[1] if best else None


def profile_name(mid: str, effort: str = "") -> str:
    base = mid[len("claude-"):] if mid.startswith("claude-") else mid
    return base + ("-" + effort if effort else "")


def build(session_model: str = "", exe: str = "") -> dict[str, dict]:
    """The --agents object: the newest model of each family, plus the session's own pinned model,
    each at every effort it supports (one plain profile for a model with none)."""
    models = catalog(exe)
    picked: list[str] = [m for m in (newest(models, f) for f in FAMILIES) if m]
    own = (session_model or "").split("[")[0].strip()
    if own in models and own not in picked:
        picked.append(own)
    defs: dict[str, dict] = {}
    for mid in picked:
        info = models[mid]
        name = info.get("name") or mid
        efforts = info.get("efforts") or []
        for eff in (efforts or [""]):
            d = {"description": (f"{mid}, {eff} effort." if eff else f"{mid}, no effort setting."),
                 "prompt": PROFILE_PROMPT,
                 "model": mid}
            if eff:
                d["effort"] = eff
            defs[profile_name(mid, eff)] = d
    return defs


def profiles_file(defs: dict[str, dict]) -> Path:
    """Write the object once per content (the name is its hash) and return the path for --agents."""
    raw = json.dumps(defs, indent=1, sort_keys=True)
    out = DATA_DIR / "agent_profiles" / ("agents-%s.json" % hashlib.sha1(raw.encode()).hexdigest()[:12])
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp")
        tmp.write_text(raw, encoding="utf-8")
        os.replace(tmp, out)
    return out


def routing_note(defs: dict[str, dict]) -> str:
    """The one rule the main agent needs: how the names read, and to use them without asking."""
    names = list(defs)
    # One example per family, at a different effort each, so the pattern reads at a glance:
    # opus-5-5-xhigh, sonnet-5-5-high, fable-5-1-max, haiku-4-5.
    eg: list[str] = []
    used: set[str] = set()
    for suf in ("xhigh", "high", "max"):
        for n in names:
            base = n[: -len(suf) - 1]
            if n.endswith("-" + suf) and base not in used:
                eg.append(n)
                used.add(base)
                break
    eg += [n for n in names if not any(n.endswith("-" + e) for e in EFFORT_ORDER)][:1]
    eg = eg or names[:3]
    return ("AGENT PROFILES: subagent types <model>-<effort> (" + ", ".join(eg)
            + ", ... see the Agent tool) run exactly that model and effort. When the user names a model or "
            "effort for agents, use the matching profile as subagent_type (Workflow: agentType) without asking. "
            "No version = newest; no model = your own. The model parameter cannot set effort. No exact match: "
            "nearest, and say which.")


def _config_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or (Path.home() / ".claude"))
