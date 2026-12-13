"""Pluggable AI coding-agent backends.

Claude Code is the primary agent — it writes a rich transcript that Mission
Control tails live. Other agents (OpenAI Codex, Gemini CLI, Cursor agent) are
optional: auto-detected on PATH and runnable headlessly inside a project folder.
The Studio doesn't bundle them; it detects what's installed and shows a one-line
install command for what's missing, so adding a new AI to the chat is trivial.

Adding a new agent = one entry in :data:`AGENTS` (id, name, detect, arg builder).
That's the whole "future-proof / install other AIs" surface.
"""
from __future__ import annotations

import shutil
from typing import Callable, Optional


def _claude_path() -> Optional[str]:
    # reuse the VSCode-extension-aware locator
    from . import cc_session
    return cc_session.find_claude()


def _which(*names: str) -> Callable[[], Optional[str]]:
    def f() -> Optional[str]:
        for n in names:
            p = shutil.which(n)
            if p:
                return p
        return None
    return f


# Each agent: how to detect it and how to build a one-shot headless command.
# ``streams`` = writes into a Claude-Code-style transcript the feed already tails.
AGENTS: list[dict] = [
    {
        "id": "claude",
        "name": "Claude Code",
        "color": "#d97757",
        "streams": True,
        "detect": _claude_path,
        "install_cmd": "npm install -g @anthropic-ai/claude-code",
        "install_url": "https://docs.claude.com/en/docs/claude-code",
        "note": "Primary agent — full live transcript, model/effort/permission controls.",
    },
    {
        "id": "codex",
        "name": "OpenAI Codex",
        "color": "#10a37f",
        "streams": True,    # through the Codex app-server: its own conversation, streamed into the feed
        "detect": None,     # replaced below - codex_app finds the .cmd shim first, and npm's folder
        "install_cmd": "npm install -g @openai/codex",
        "install_url": "https://developers.openai.com/codex/cli",
        "note": "OpenAI's coding agent: sign in with ChatGPT or an API key, pick any model it offers, "
                "and watch its commands, edits and subagents in the feed.",
    },
]

def _codex_detect() -> Optional[str]:
    try:
        from . import codex_app
        return codex_app.find_codex().get("shim") or None
    except Exception:
        return None


_BY_ID = {a["id"]: a for a in AGENTS}
_BY_ID["codex"]["detect"] = _codex_detect



def spec(agent_id: str) -> Optional[dict]:
    return _BY_ID.get(agent_id)


def detect(agent_id: str) -> Optional[str]:
    a = _BY_ID.get(agent_id)
    if not a:
        return None
    try:
        return a["detect"]()
    except Exception:
        return None


_LIST_TTL = None       # built on first use, so importing this module stays free


def invalidate() -> None:
    """Forget which CLIs are installed — called right after an install or an update."""
    if _LIST_TTL is not None:
        _LIST_TTL.drop()


def list_agents() -> list[dict]:
    """Which AI CLIs are installed, remembered for 30 seconds.

    Every entry runs a PATH search (`shutil.which`, which tries each folder of PATH against each
    extension) and Claude's own locator on top. Four parts of the window ask for this list, the
    workspace switch asks again, and it was measured at 796 ms during a switch and 355 ms while
    idle — for an answer that changes when you install something. An install calls `invalidate()`.
    """
    global _LIST_TTL
    if _LIST_TTL is None:
        from . import perf
        _LIST_TTL = perf.Ttl(30.0, limit=4)
    return _LIST_TTL.get("all", _list_agents_build)


# GEMINI CLI MODELS. The chat offered Claude's model list for the Gemini CLI, so a pick sent
# `gemini -m claude-opus-…` and the CLI refused it. The list is the Gemini API's own answer for
# the key in Settings > API keys (text models only), kept for an hour; with no key, or with no
# network, a short fixed list. An id that is not listed can still be typed in and sent.
_GEMINI_FALLBACK = [
    ["gemini-3.1-pro-preview", "Gemini 3.1 Pro (preview)"],
    ["gemini-3.8-flash", "Gemini 3.8 Flash"],
    ["gemini-3.5-flash", "Gemini 3.5 Flash"],
    ["gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite"],
    ["gemini-2.5-pro", "Gemini 2.5 Pro"],
]
# Ids with these words are not chat models: images, speech, embeddings, realtime audio, robots.
_GEMINI_SKIP = ("image", "tts", "embedding", "live", "audio", "robotics", "computer-use",
                "transcribe", "omni", "aqa", "nano-banana")
def _list_agents_build() -> list[dict]:
    out = []
    for a in AGENTS:
        try:
            path = a["detect"]()
        except Exception:
            path = None
        out.append({
            "id": a["id"], "name": a["name"], "color": a["color"],
            "available": bool(path), "path": path or "",
            "streams": a["streams"], "note": a.get("note", ""), "custom": False,
            "install_cmd": a["install_cmd"], "install_url": a["install_url"],
        })
    return out


# Codex reasoning-effort values its CLI accepts (-c model_reasoning_effort=...).
# The levels current Codex models list (see codex_app.fit_effort). xhigh and max used to be
# folded down to high here, so the terminal and the one-shot runs never got the effort the chat
# box showed.
_CODEX_EFFORTS = {"none", "minimal", "low", "medium", "high", "xhigh", "max"}


def _codex_effort(effort: str) -> str:
    """Map the shared effort vocabulary onto Codex's reasoning levels ('' = leave default)."""
    e = (effort or "default").lower()
    if e in _CODEX_EFFORTS:
        return e
    if e == "ultracode":
        return "max"
    return ""


def _codex_approval(mode: str) -> list[str]:
    """Map an approval/permission choice onto Codex sandbox + approval flags."""
    m = (mode or "").lower()
    if m in ("read-only", "readonly", "plan"):
        return ["-s", "read-only"]
    if m in ("yolo", "bypasspermissions", "danger-full-access"):
        return ["--dangerously-bypass-approvals-and-sandbox"]
    # Default: edit files in the workspace, low friction. This is `--full-auto`'s replacement —
    # the codex CLI now warns "`--full-auto` is deprecated; use `--sandbox workspace-write`".
    return ["-s", "workspace-write"]


def build_args(agent_id: str, exe: str, message: str, cwd: str,
               model: str = "default", effort: str = "default",
               permission_mode: str = "default") -> list[str]:
    """Build a headless one-shot command for a *non-claude* agent.

    Claude's command is built in :mod:`cc_session` (it has resume/effort/etc).
    Codex gets the same controls the chat exposes: model, reasoning effort, and an
    approval/sandbox mode.
    """
    if agent_id == "codex":
        args = [exe, "exec"]
        if model and model != "default":
            args += ["-m", model]
        eff = _codex_effort(effort)
        if eff:
            args += ["-c", f'model_reasoning_effort="{eff}"']
        args += _codex_approval(permission_mode)  # sandbox/approval (default: workspace-write)
        # Codex refuses to start outside a Git repo ("Not inside a trusted directory and
        # --skip-git-repo-check was not specified"), which would break every Studio project
        # folder that isn't a repo. Harmless inside one — it still uses git when present.
        args += ["--skip-git-repo-check", "-C", cwd, message]
        return args
    if agent_id == "gemini":
        args = [exe]
        if model and model != "default":
            args += ["-m", model]
        # -y = auto-approve tool calls. --skip-trust: headless Gemini refuses any folder not
        # trusted in an interactive session ("not running in a trusted directory").
        args += ["-y", "--skip-trust", "-p", message]
        return args
    if agent_id == "cursor":
        args = [exe, "-p", message, "--force"]
        if model and model != "default":
            args += ["-m", model]
        return args
    # unknown → best effort: pass the prompt as the sole arg
    return [exe, message]
