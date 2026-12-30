"""Feature toggles — what the Studio actually loads.

Every optional part of the app is one entry here with a stable id, and Settings →
Plugins flips it. Two kinds:

``tab``
    A top-bar tab. Turning it off hides it AND stops the page from being mounted —
    the pages are ``lazy()``-imported, so a disabled tab's JS chunk is never even
    fetched. That is the real cost saving, not just a hidden button.

``service``
    A background helper or a prompt overlay. Most of these already had a settings
    key of their own (``cc_graphify``, ``cc_autolearn``…); those entries carry
    ``setting`` and keep using it, so a toggle never has two sources of truth.

Adding a feature = one entry. Nothing else in the codebase needs to know.
"""
from __future__ import annotations

from typing import Any

from .config import settings

# Turning these off would lock the user out of the app (no file access, no way back
# into Settings), so they are always on and render without a switch.
CORE = {"workspace", "settings"}

PLUGINS: list[dict[str, Any]] = [
    {"id": 'workspace',
     "kind": 'tab',
     "group": 'Core',
     "label": 'Workspace',
     "desc": 'The file explorer, editor and the Claude chat that works inside a project.'},
    {"id": 'settings',
     "kind": 'tab',
     "group": 'Core',
     "label": 'Settings',
     "desc": 'This screen.'},
    {"id": 'mission',
     "kind": 'tab',
     "group": 'AI agents',
     "label": 'Mission Control',
     "desc": 'One live card per project: several agents working at the same time, each with its own feed.'},
    {"id": 'cc_agent_bridge',
     "kind": 'service',
     "group": 'Chat helpers',
     "setting": 'cc_agent_bridge',
     "label": 'Claude and GPT agents',
     "desc": 'Tell Claude how to call Codex agents, and Codex how to call Claude agents, from the shell. Used while "Tasks for other agents" is off.'},
    {"id": 'cc_delegate',
     "kind": 'service',
     "group": 'Chat helpers',
     "setting": 'cc_delegate',
     "label": 'Tasks for other agents',
     "desc": 'Say "give this to GPT" or "ask Claude": the agent of the chat starts that agent, you see its card, and the answer comes back to the chat. It can edit files only if the chat can.'},
    {"id": 'cc_agent_profiles',
     "kind": 'service',
     "group": 'Chat helpers',
     "setting": 'cc_agent_profiles',
     "label": 'Agents by model and effort',
     "desc": 'Lets you ask for "an Opus 5.6 agent at xhigh": every model and effort becomes a subagent the chat can start by name.'},
    {"id": 'workflows',
     "kind": 'tab',
     "group": 'AI agents',
     "label": 'Workflows',
     "desc": 'Live view of a Workflow run — every phase, every subagent, tokens and stalls.'},
    {"id": 'team',
     "kind": 'tab',
     "group": 'AI agents',
     "label": 'Team',
     "default": False,
     "desc": "A to-do list shared with another person's Studio: tasks with a prompt and pictures, both ways."},
    {"id": 'plans',
     "kind": 'tab',
     "group": 'AI agents',
     "label": 'Plans',
     "desc": 'Every plan an agent wrote in plan mode, with its build phases. Read it, then send it to build.'},
    {"id": 'dashboard',
     "kind": 'tab',
     "group": 'AI agents',
     "label": 'Dashboard',
     "desc": 'Sessions, usage, cost and plan limits.'},
    {"id": 'cc_streaming',
     "kind": 'service',
     "group": 'Chat helpers',
     "setting": 'cc_streaming',
     "label": 'Live streaming chat',
     "desc": 'Keep one agent process alive per project so answers stream in as they are written. Off = one process per message, which is slower to start and loses the live feed.'},
    {"id": 'cc_graphify',
     "kind": 'service',
     "group": 'Chat helpers',
     "setting": 'cc_graphify',
     "label": 'Graphify code graph',
     "desc": 'Build a queryable map of the project and tell the agent to read it instead of grepping the whole repo. The single biggest token saving on a large codebase.'},
    {"id": 'cc_memory',
     "kind": 'service',
     "group": 'Chat helpers',
     "setting": 'cc_memory',
     "label": 'Auto-memory',
     "desc": 'Give the agent the notes it saved about you and this project in earlier sessions.'},
    {"id": 'cc_1m',
     "kind": 'service',
     "group": 'Chat helpers',
     "setting": 'cc_1m',
     "label": '1M context window',
     "desc": "Ask for Claude's 1M-token window instead of 200k. Included on Max plans for Opus."},
    {"id": 'cc_fable_efficient',
     "kind": 'service',
     "group": 'Chat helpers',
     "setting": 'cc_fable_efficient',
     "label": 'Token economy',
     "desc": 'On Claude sessions, add a short instruction to act instead of re-surveying the repo, and to batch shell commands — commands run one at a time each re-send the whole conversation. Changes style only, never reasoning depth.'},
    {"id": 'cc_prompt_snapshot',
     "kind": 'service',
     "group": 'Chat helpers',
     "setting": 'cc_prompt_snapshot',
     "label": 'Reuse the system prompt',
     "desc": 'Record the system prompt once per conversation and replay it word for word, so the prompt cache keeps its prefix across resumes and day boundaries. The Studio still sends the new text on the one launch where you change a setting above. Needs CLI 2.1.257 or newer.'},
    {"id": 'voice_enabled',
     "kind": 'service',
     "group": 'Background services',
     "setting": 'voice_enabled',
     "label": 'Voice input',
     "desc": 'The microphone button in the chat box. Runs Whisper locally; the model is downloaded on first use and holds GPU memory while loaded.'},
    {"id": 'sweep_browser_windows',
     "kind": 'service',
     "group": 'Background services',
     "setting": 'sweep_browser_windows',
     "label": 'Stray-window sweeper',
     "desc": 'Move automation browser windows that open themselves off your main screen. Turn it off if you want test scripts to open in front of you.'},
    {"id": 'telemetry',
     "kind": 'service',
     "group": 'Background services',
     "setting": 'telemetry',
     "label": 'Telemetry',
     "default": False,
     "desc": 'Off by default. Nothing leaves this machine while it is off.'},
]

_BY_ID = {p["id"]: p for p in PLUGINS}


def _tab_state() -> dict[str, bool]:
    st = settings.get("plugins") or {}
    return st if isinstance(st, dict) else {}


def enabled(pid: str) -> bool:
    """Is this feature on? Unknown ids read as on, so a plugin added by a newer build
    never disappears because an older settings file has not heard of it."""
    p = _BY_ID.get(pid)
    if not p:
        return True
    if pid in CORE:
        return True
    default = bool(p.get("default", True))
    if p["kind"] == "service":
        return bool(settings.get(str(p["setting"]), default))
    return bool(_tab_state().get(pid, default))


def enabled_tabs() -> list[str]:
    return [p["id"] for p in PLUGINS if p["kind"] == "tab" and enabled(p["id"])]


def list_plugins() -> list[dict]:
    out = []
    for p in PLUGINS:
        out.append({
            "id": p["id"], "kind": p["kind"], "group": p["group"], "label": p["label"],
            "desc": p.get("desc", ""), "core": p["id"] in CORE,
            "enabled": enabled(p["id"]),
            "setting": p.get("setting", ""),
        })
    return out


def set_enabled(patch: dict[str, bool]) -> dict[str, Any]:
    """Apply a {plugin_id: bool} patch. Tabs go into ``settings["plugins"]``; services
    write the settings key they already own. Returns the settings patch that was applied
    so the caller can run the same side effects a normal settings write would."""
    tabs: dict[str, bool] = {}
    applied: dict[str, Any] = {}
    for pid, val in (patch or {}).items():
        p = _BY_ID.get(pid)
        if not p or pid in CORE:
            continue      # unknown, or core — refuse to lock the user out
        if p["kind"] == "service":
            applied[str(p["setting"])] = bool(val)
        else:
            tabs[pid] = bool(val)
    if tabs:
        applied["plugins"] = {**_tab_state(), **tabs}
    if applied:
        settings.update(applied)
    return applied
