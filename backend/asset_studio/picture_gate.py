"""The main chat opens a few pictures; more than that is a job for a cheaper agent.

WHY. A picture that a session opens stays in the conversation and is paid for again on every
request. The rule was written in CLAUDE.md, and one project's chat still opened 44 pictures in one
day (2026-12-24). A rule that has to hold is executed here, not only advised.

WHAT. A PreToolUse hook on Read (called from btw_hook.py). The main chat opens LIMIT different
pictures in WINDOW_S. The next one is refused, with the reason and what to do instead. A second
request for the SAME file goes through: the final choice stays with the main chat, and nothing can
get stuck. Subagents are never limited, and neither are the pictures the user attached.

Standard library only: the hook runs under the backend's Python without the app.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Optional

EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
LIMIT = 5
WINDOW_S = 30 * 60.0

REASON = (
    "Studio picture limit: this chat already opened {n} pictures in the last {m} minutes, and each one is "
    "paid for again on every request. Give the remaining pictures, ALL in one task, to ONE cheaper "
    "agent (subagent_type sonnet-5-6-low; studio-sonnet if the project says so). It opens them and "
    "answers with text only: one line per picture. Pictures that must be made or corrected go to GPT, "
    "which checks its own work. Finished pictures go on the project's review page, or on ONE sheet with "
    "a name under each: the user opens it, you give the path and read the choice as text. Only if the "
    "user asked you to look at this picture, or does not agree with the check: request this same file again."
)


def _settings(data_dir: Path) -> dict:
    try:
        d = json.loads((data_dir / "settings.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _subagent(payload: dict) -> bool:
    if payload.get("agent_id"):
        return True
    path = str(payload.get("transcript_path") or "").replace("\\", "/").lower()
    return "/subagents/" in path or path.rsplit("/", 1)[-1].startswith("agent-")


def refuse(payload: dict, data_dir: Path, now: Optional[float] = None) -> str:
    """Why this Read is refused, or "" to let it through."""
    if str(payload.get("tool_name") or "") != "Read" or _subagent(payload):
        return ""
    asked = payload.get("tool_input")
    name = str(asked.get("file_path") or "") if isinstance(asked, dict) else ""
    if Path(name).suffix.lower() not in EXTS or ".studio-uploads" in name:
        return ""
    conf = _settings(data_dir)
    limit = conf.get("cc_picture_limit", LIMIT)
    if not isinstance(limit, int) or limit <= 0:
        return ""                                   # 0 = off
    session = re.sub(r"[^\w-]", "_", str(payload.get("session_id") or ""))
    if not session:
        return ""
    now = time.time() if now is None else now
    key = os.path.normcase(os.path.abspath(os.path.join(str(payload.get("cwd") or "."), name)))
    folder = data_dir / "picture-gate"
    path = folder / f"{session}.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        opened = {k: t for k, t in state["opened"].items() if now - t < WINDOW_S}
        refused = {k: t for k, t in state["refused"].items() if now - t < WINDOW_S}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        opened, refused = {}, {}
    stop = key not in opened and key not in refused and len(opened) >= limit
    if stop:
        refused[key] = now
    else:
        refused.pop(key, None)
        opened[key] = now
    folder.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"opened": opened, "refused": refused}), encoding="utf-8")
    os.replace(tmp, path)
    return REASON.format(n=len(opened), m=int(WINDOW_S // 60)) if stop else ""
