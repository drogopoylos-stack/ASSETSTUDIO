"""Local, incremental provenance for review. Never send transcripts to an agent."""
import json
import os
import re
import threading
from pathlib import Path
from functools import lru_cache

from . import mission, workspace

_LOCK = threading.Lock()


def _reported(text):
    # Only explicit output records, never command arguments or arbitrary path mentions.
    if isinstance(text, list):
        text = "\n".join(str(b.get("text", "")) for b in text if isinstance(b, dict))
    if not isinstance(text, str):
        return
    for line in text.splitlines():
        match = re.fullmatch(r"(?i)\s*(?:saved|rendered|exported|generated|wrote)(?: (?:image|model|audio|video))?(?: to)?\s*[:=]?\s+(.{1,1024})", line)
        if match:
            yield match[1].strip(" \"'"), "Reported output"


def _events(row, pending):
    item = row.get("item") or {}
    if isinstance(item, dict) and item.get("status") == "completed":
        if item.get("type") == "commandExecution" and item.get("exitCode") == 0:
            yield from _reported(item.get("aggregatedOutput"))
        if item.get("type") == "imageGeneration":
            yield item.get("studioRel") or item.get("studioPath"), "Generated"
        if item.get("type") == "fileChange":
            for change in item.get("changes", []):
                if (change.get("kind") or {}).get("type") != "delete":
                    yield change.get("path"), "Edited"
    message = row.get("message") or {}
    if not isinstance(message, dict):
        return
    for part in message.get("content") or []:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "tool_use" and part.get("name") in {"Write", "Edit", "MultiEdit"}:
            pending[part["id"]] = (part["input"].get("file_path"), part["name"])
        if part.get("type") == "tool_use" and (part.get("name") == "Bash" or str(part.get("name")).startswith("mcp__")):
            pending[part["id"]] = (None, "output")
        if part.get("type") == "tool_result":
            link = pending.pop(part.get("tool_use_id"), None)
            if link and not part.get("is_error"):
                if link[1] == "output":
                    yield from _reported(part.get("content"))
                else:
                    yield link[0], "Wrote" if link[1] == "Write" else "Edited"


@lru_cache(maxsize=384)
def _cursor(path, root):
    return {"offset": 0, "mtime": 0, "pending": {}, "files": {}}


def _scan(path, root, extensions):
    state = _cursor(path, root)
    stat = path.stat()
    if stat.st_size < state["offset"] or (stat.st_size == state["offset"] and stat.st_mtime_ns != state["mtime"]):
        state.update(offset=0, pending={}, files={})
    if stat.st_size == state["offset"]:
        return state["files"]
    with path.open("rb") as stream:
        stream.seek(state["offset"])
        for line in stream:
            if not line.endswith(b"\n"):
                break
            state["offset"] += len(line)
            if not any(t in line for t in (b'"tool_use"', b'"tool_result"', b'"fileChange"', b'"commandExecution"', b'"imageGeneration"')):
                continue
            try:
                row = json.loads(line)
                if row.get("cwd") and os.path.normcase(os.path.normpath(row["cwd"])) != os.path.normcase(str(root)):
                    continue
                for target, label in _events(row, state["pending"]):
                    if not target or Path(target).suffix.lower()[1:] not in extensions:
                        continue
                    file = (root / target).resolve().relative_to(root)
                    state["files"][os.path.normcase(str(file))] = label
            except (KeyError, AttributeError, ValueError, OSError, TypeError):
                continue
    state["mtime"] = stat.st_mtime_ns
    return state["files"]


def _logs(root):
    pid = workspace._claude_id(str(root))
    for prefix in ["", *mission.alt_homes()]:
        parent, folder, _ = mission.project_dir(prefix + pid)
        if folder.is_dir() and folder.resolve().parent == parent.resolve():
            for path in folder.rglob("*.jsonl"):
                if not path.is_symlink() and path.resolve().is_relative_to(folder.resolve()):
                    yield prefix.removesuffix("--") or "claude", path
    from . import codex_app
    for session in codex_app.sessions(pid):
        yield "codex", codex_app._log_path(session["id"])


@lru_cache(maxsize=8)
def _index(root):
    return {"files": {}, "busy": False, "signature": None}


def sources(root, extensions):
    # The first scan can span gigabytes. Return immediately and pick it up on the next poll.
    index = _index(root)
    with _LOCK:
        if not index["busy"]:
            index["busy"] = True
            def refresh():
                try:
                    logs = []
                    for provider, path in _logs(root):
                        try:
                            logs.append((provider, path, path.stat().st_mtime_ns))
                        except OSError:
                            continue
                    if logs == index["signature"]:
                        return
                    files = {}
                    for provider, path, _ in sorted(logs, key=lambda x:x[2]):
                        try:
                            for key, action in _scan(path, root, extensions).items():
                                files.setdefault(key, {})[provider] = action
                        except OSError:
                            continue
                    index.update(files=files, signature=logs)
                finally:
                    index["busy"] = False
            threading.Thread(target=refresh, daemon=True).start()
    return index["files"], index["signature"] is None
