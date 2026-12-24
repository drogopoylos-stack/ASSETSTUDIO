"""The pictures GPT draws for a Claude conversation, shown in its chat as they are drawn.

A Codex chat reports its own images (codex_app). A Claude conversation asks GPT from the shell
(`codex exec`, a wrapper script, a Python batch) or through the Studio's job queue, and the feed
showed only the command. So the pictures are read where they are recorded:

* Codex keeps a rollout file per run under ``~/.codex/sessions/<Y>/<M>/<D>``. It names the run's
  origin and folder, the moment the image tool was called, and each finished image with its file.
  That holds for any command that ended in Codex, however it was wrapped.
* A job-queue image on an OpenAI provider is already a delegation card (delegates.py).

A run belongs to a conversation when its image was drawn while one of that conversation's tool
calls was open, AND the run works inside the conversation's folder or that call names the run's
own folder. Time is never enough: two projects that draw at the same moment in ``D:\\tmp`` showed
each other's pictures (2026-12-24, eight pictures of one project in the chat of another). A picture whose
owner is not certain is shown nowhere.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path

from . import cli_agents, engines, mission, subagents

_CALL_TOOLS = ("Bash", "PowerShell", "Task", "Agent", "Workflow")
_BACKGROUND = re.compile(r"running in background|launched successfully|Workflow launched", re.I)
_IMAGE_TOOL = re.compile(r"image_gen__imagegen|\bimagegen\b|image_generation", re.I)
_BG_CAP = 7200.0        # a background call with no end notice is not believed for longer
_STALE = 600.0          # an open image call whose file has not moved for this long is dead
_SLACK = 5.0
_HISTORY_DAYS = 45

_parsed: dict[str, dict] = {}
_rollouts: dict[str, str] = {}      # thread id -> its rollout file
_indexed = [0.0]
_heads: dict[str, tuple[str, str]] = {}
_live_memo: dict[str, tuple[float, list]] = {}


def _codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def _plain(text: str) -> str:
    """Text in which a folder can be looked up: one kind of slash, no doubled ones, lower case."""
    out = re.sub(r"[\\/]+", "/", text).lower()
    return re.sub(r"(?<![\w.:/])/([a-z])/", r"\1:/", out)        # Git Bash: /d/tmp = d:/tmp


def _windows(entries: list, now: float) -> list[tuple[float, float, str, str]]:
    """(start, end, what the call says, its shell folder) of every call that could have drawn."""
    uses: dict[str, tuple[float, str, str]] = {}
    results: dict[str, tuple[str, float]] = {}
    notes: dict[str, tuple[str, str, str, float]] = {}
    for entry in entries:
        at = subagents._epoch(str(entry.get("timestamp") or ""))
        if not at:
            continue        # request copies repeat old messages with no time of their own
        content = (entry.get("message") or {}).get("content")
        if isinstance(content, str):
            cli_agents._notes_in(content, at, notes)
            continue
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "text":
                cli_agents._notes_in(str(block.get("text") or ""), at, notes)
            elif kind == "tool_use" and block.get("name") in _CALL_TOOLS:
                asked = block.get("input") or {}
                said = " ".join(str(asked.get(k) or "") for k in ("command", "prompt", "script"))
                uses[str(block.get("id"))] = (at, _plain(said), str(entry.get("cwd") or ""))
            elif kind == "tool_result":
                results[str(block.get("tool_use_id"))] = (cli_agents._text_of(block.get("content")), at)
    out = []
    for uid, (start, said, shell) in uses.items():
        result = results.get(uid)
        if result is None:
            end = min(now, start + _BG_CAP)
        elif _BACKGROUND.search(result[0][:300]):
            note = notes.get(uid)
            end = note[3] if note else min(now, start + _BG_CAP)
        else:
            end = result[1]
        out.append((start, end, said, shell))
    return out


def _parse(path: Path) -> dict:
    """One rollout: who ran it, the finished images and the image calls still open.

    A rollout only grows, and some are tens of megabytes. So each read starts where the last ended.
    """
    try:
        st = path.stat()
    except OSError:
        return {}
    out = _parsed.get(str(path))
    if out and out["size"] == st.st_size:
        out["mtime"] = st.st_mtime
        return out
    if not out or st.st_size < out["size"]:
        out = {"origin": "", "cwd": "", "images": [], "open": {}, "offset": 0}
    try:
        with open(path, "rb") as fh:
            fh.seek(out["offset"])
            for raw in fh:
                if not raw.endswith(b"\n"):
                    break                       # half a line: the next read takes it
                first = out["offset"] == 0
                out["offset"] += len(raw)
                if first:
                    meta = json.loads(raw).get("payload") or {}
                    out["origin"] = str(meta.get("originator") or "")
                    out["cwd"] = str(meta.get("cwd") or "")
                    continue
                if out["origin"] != "codex_exec":
                    break
                # Most lines are not about pictures, and some are megabytes: parse few of them.
                head = raw[:400]
                if not (b"imagegen" in raw or b"image_gen" in raw or b"tool_call_output" in head
                        or b"task_complete" in head or b"turn_aborted" in head):
                    continue
                try:
                    _take(json.loads(raw), out)
                except (ValueError, AttributeError):
                    continue
    except (OSError, ValueError, AttributeError):
        return {}
    out["size"], out["mtime"] = st.st_size, st.st_mtime
    if len(_parsed) >= 2000:
        _parsed.pop(next(iter(_parsed)), None)
    _parsed[str(path)] = out
    return out


def _take(row: dict, out: dict) -> None:
    body = row.get("payload") or {}
    at = subagents._epoch(str(row.get("timestamp") or ""))
    kind = body.get("type")
    if kind in ("custom_tool_call", "function_call"):
        text = str(body.get("name") or "") + " " + str(body.get("input") or body.get("arguments") or "")
        # A script that only LISTS the tools mentions the name without calling it.
        if "image_gen__imagegen(" in text or str(body.get("name") or "").startswith("image_gen"):
            out["open"][str(body.get("call_id") or "")] = at
    elif kind in ("custom_tool_call_output", "function_call_output"):
        # "Script running" = the code yielded and the picture is still being drawn.
        if "Script running" not in str(body.get("output"))[:600]:
            out["open"].pop(str(body.get("call_id") or ""), None)
    elif kind in ("task_complete", "turn_aborted"):
        out["open"].clear()
    elif kind == "item_completed":
        item = body.get("item") or {}
        if item.get("kind") == "image_gen.generation" or item.get("type") == "imageGeneration":
            failure = item.get("failure")
            out["images"].append({
                "id": str(item.get("id") or ""), "at": at,
                "path": str(item.get("savedPath") or ""),
                "prompt": str(item.get("revisedPrompt") or ""),
                "ok": item.get("status") == "completed" and failure in (None, "", "None")})


def _day_folders(days: int) -> list[Path]:
    today = date.today()
    return [_codex_home() / "sessions" / f"{d.year:04d}" / f"{d.month:02d}" / f"{d.day:02d}"
            for d in (today - timedelta(days=n) for n in range(days))]


def _scan(folder: Path) -> list:
    try:
        return list(os.scandir(folder))
    except OSError:
        return []


def _recent_runs(since: float):
    """Rollouts written after `since` - the ones that can have a picture on the way."""
    for folder in _day_folders(3):
        for f in _scan(folder):
            try:
                if f.name.endswith(".jsonl") and f.stat().st_mtime >= since:
                    yield Path(f.path)
            except OSError:
                continue


def _rollout_of(thread: str) -> str:
    """The run record of one thread (its name ends with the thread id)."""
    if thread not in _rollouts and time.time() - _indexed[0] > 5.0:
        _indexed[0] = time.time()
        for folder in _day_folders(_HISTORY_DAYS):
            for f in _scan(folder):
                if f.name.endswith(".jsonl"):
                    _rollouts[f.name[-42:-6]] = f.path
    return _rollouts.get(thread, "")


def _head(path: str) -> tuple[str, str]:
    """(origin, folder) of a run, from its first line only."""
    hit = _heads.get(path)
    if hit is None:
        try:
            with open(path, "rb") as fh:
                meta = json.loads(fh.readline()).get("payload") or {}
            hit = (str(meta.get("originator") or ""), str(meta.get("cwd") or ""))
        except (OSError, ValueError, AttributeError):
            return ("", "")
        _heads[path] = hit
    return hit


def _runs_with_images(windows: list, folder: str):
    """The rollouts that drew a picture during one of these tool calls.

    Codex keeps each run's pictures in ``generated_images/<thread id>``. A picture's own file time
    says when it was drawn, so only the runs of this conversation are read: the run records of two
    weeks are gigabytes.
    """
    since = min(w[0] for w in windows) - _SLACK
    for d in _scan(_codex_home() / "generated_images"):
        try:
            if not d.is_dir() or d.stat().st_mtime < since:
                continue
            times = [f.stat().st_mtime for f in os.scandir(d.path)]
        except OSError:
            continue
        # The file lands a little after the record of it, hence the wider end.
        hits = [t for t in times if any(a - _SLACK <= t <= b + 60.0 for a, b, *_ in windows)]
        if not hits:
            continue
        path = _rollout_of(d.name)
        if not path:
            continue
        origin, cwd = _head(path)
        if origin == "codex_exec" and any(_mine(t - 1.0, cwd, windows, folder) for t in hits):
            yield Path(path)


def _inside(child: str, parent: str) -> bool:
    if not child or not parent:
        return False
    c = os.path.normcase(os.path.abspath(child))
    p = os.path.normcase(os.path.abspath(parent))
    return c == p or c.startswith(p + os.sep)


def _elsewhere(cwd: str, folder: str) -> bool:
    """The run works in another open project, so it is that project's picture."""
    try:
        from . import workspace
        return any(_inside(cwd, r["path"]) and not _inside(folder, r["path"]) for r in workspace.roots())
    except Exception:
        return False


def _shared(folder: Path) -> bool:
    """A folder every project uses (a drive, D:\\tmp, the home folder): it names nobody."""
    if len(folder.parts) < 3:
        return True
    me = os.path.normcase(str(folder))
    return any(me == os.path.normcase(str(p)) for base in (Path.home(), Path(tempfile.gettempdir()))
               for p in (base, *base.parents))


def _names(cwd: str, said: str, shell: str) -> bool:
    """The call names the run's folder or a folder above it, or its shell stood there."""
    if not cwd:
        return False
    run = Path(os.path.abspath(cwd))
    for folder in (run, *run.parents):
        if _shared(folder):
            return False
        if shell and os.path.normcase(os.path.abspath(shell)) == os.path.normcase(str(folder)):
            return True
        if re.search(re.escape(_plain(str(folder))) + r"(?![\w.-])", said):
            return True
    return False


def _mine(at: float, cwd: str, windows: list, folder: str) -> bool:
    inside = _inside(cwd, folder)
    if not inside and _elsewhere(cwd, folder):
        return False
    return any(start - _SLACK <= at <= end + _SLACK and (inside or _names(cwd, said, shell))
               for start, end, said, shell in windows)


def _folder_of(feed: str, entries: list) -> str:
    """The project's own folder. The shell of a long chat is often somewhere below it."""
    try:
        from . import workspace
        own = next((r["path"] for r in workspace.roots() if r.get("id") == feed), "")
        if own:
            return own
    except Exception:
        pass
    return next((str(e["cwd"]) for e in entries if e.get("cwd")), "")


def _job_cards(feed: str) -> list[dict]:
    try:
        from . import delegates
        return [c for c in delegates.cards(feed) if str(c.get("agent_type") or "").startswith("openai")]
    except Exception:
        return []


def events(feed: str, entries: list) -> list[dict]:
    """The finished pictures of this stretch of the conversation, as feed rows, oldest first."""
    if engines.native(feed) or not entries:
        return []
    now = time.time()
    windows = _windows(entries, now)
    folder = _folder_of(feed, entries)
    found: list[tuple[float, str, str, bool]] = []
    if windows:
        for path in _runs_with_images(windows, folder):
            run = _parse(path)
            if run.get("origin") != "codex_exec":
                continue
            for image in run["images"]:
                if _mine(image["at"], run["cwd"], windows, folder):
                    found.append((image["at"], image["path"], image["prompt"], image["ok"]))
    for card in _job_cards(feed):
        if not card.get("running") and card.get("output_file"):
            found.append((float(card.get("ts") or 0) + card.get("ms", 0) / 1000.0,
                          card["output_file"], str(card.get("prompt") or ""), True))
    rows = []
    for at, image, prompt, ok in sorted(found):
        shown = bool(ok and image and Path(image).is_file())
        rows.append({"kind": "tool", "tool": "ImageGen", "title": "Generate image", "icon": "tool",
                     "ts": time.strftime("%H:%M:%S", time.gmtime(at)), "at": at,
                     "subtitle": prompt[:220], "ok": shown, **({"imagePath": image} if shown else {})})
    return rows


def _transcript(feed: str) -> list:
    """The end of the conversation this chat shows (the pinned one, else the newest)."""
    root, pdir, _ = mission.project_dir(feed)
    pdir = pdir.resolve()
    files = list(pdir.glob("*.jsonl")) if root.resolve() in pdir.parents else []
    return subagents._entries(mission.active_transcript(feed, files), 400) if files else []


def calling(feed: str, what: re.Pattern) -> bool:
    """Is a tool call that names this open in the conversation right now?"""
    if engines.native(feed):
        return False
    try:
        now = time.time()
        return any(end >= now - 1.0 and what.search(said)
                   for _, end, said, _ in _windows(_transcript(feed), now))
    except Exception:
        return False


def live(feed: str) -> list[dict]:
    """The pictures being drawn for this conversation right now."""
    if engines.native(feed):
        return []
    now = time.time()
    hit = _live_memo.get(feed)
    if hit and now - hit[0] < 1.2:
        return hit[1]
    out: list[dict] = []
    try:
        for card in _job_cards(feed):
            if card.get("running"):
                out.append({"id": card["agent_id"], "elapsed": card.get("ms", 0) / 1000.0})
        entries = _transcript(feed)
        windows = [w for w in _windows(entries, now) if w[1] >= now - _SLACK]
        if windows:
            folder = _folder_of(feed, entries)
            for path in _recent_runs(now - _STALE):
                run = _parse(path)
                if run.get("origin") != "codex_exec" or now - run["mtime"] > _STALE:
                    continue
                for call, started in run["open"].items():
                    if _mine(started, run["cwd"], windows, folder):
                        out.append({"id": f"{path.stem}:{call}", "elapsed": round(now - started, 1)})
    except Exception:
        pass
    _live_memo[feed] = (now, out)
    return out
