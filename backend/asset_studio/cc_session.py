"""Send a message to a Claude Code session from inside the Studio.

Uses the bundled ``claude`` CLI in headless mode (``-p/--print``) to run one turn
in a project, resuming its most-recent session so the message continues that
conversation. The reply lands in the project's transcript, which Mission Control
already tails — so it streams into the card's live feed. Model / permission-mode /
fork are selectable per send.

This drives the user's own authenticated CLI on their own projects (exactly what
typing in the integrated terminal would do); nothing leaves the machine.
"""
from __future__ import annotations

import functools
import inspect
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Optional

from . import engines, fsutil, live_notes
from .config import DATA_DIR, claude_home, settings
from . import perf
from . import mission
from . import plugins
from . import claude_auth
from . import model_access
from . import hook_events
from . import web_tools
from . import cache_guard, mcp_switches
from . import agent_profiles, claude_accounts, delegation, side_question

SESS_DIR = DATA_DIR / "sessions"
SESS_DIR.mkdir(parents=True, exist_ok=True)
# One small json per live session: enough for a NEW backend to recognise a process the OLD one
# started, and to know where in its log the last completed turn ended. Written at spawn, updated
# at each turn boundary, deleted on a clean stop.
LIVE_DIR = DATA_DIR / "live"
LIVE_DIR.mkdir(parents=True, exist_ok=True)
# Windows kills a child with its parent only when a job object says so; breaking away makes the
# session genuinely independent. Harmless when there is no job, ACCESS_DENIED when a job forbids
# it, which is why the spawn retries without it.
_BREAKAWAY = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0) if os.name == "nt" else 0

_procs: dict[str, subprocess.Popen] = {}
_logfiles: dict[str, object] = {}      # keep the stdout handle so we can close it on reap
_last_agent: dict[str, str] = {}       # which agent last ran in a project (for the feed)

# Persistent streaming `claude` sessions (one long-lived process per project).
# Messages are written to the process's stdin as they're typed — so you can fire
# several in a row and Claude works through them without a respawn, exactly like
# the VS Code extension. The reply still lands in the transcript the feed tails.
_live: dict[str, "_Live"] = {}
_live_lock = threading.Lock()
_IDLE_TIMEOUT = 900.0   # reap a persistent session idle this long (seconds)
_SHELL_HOLD = 7200.0    # ...unless it waits on a background shell, for at most this long
_reaper_started = False


_CALL_SEQ = [0]


def _next_call_id() -> int:
    """A number that goes up for every CLI process the Studio starts.

    Both ledgers were missing this, and without it a `turns.jsonl` row cannot be attributed to the
    run that produced it — which is exactly what let a 2.34x over-count go unnoticed for so long:
    the only way to find where one CLI call ended and the next began was to watch the cost column
    move backwards.
    """
    _CALL_SEQ[0] += 1
    return _CALL_SEQ[0]


class _Live:
    """A long-lived `claude -p --input-format stream-json` process for a project.

    Busy-tracking is coalescing-proof: ``outstanding`` counts messages written but
    not yet picked up by a turn; ``turn_active`` is True while a turn produces output.
    A turn consumes ALL queued messages at once (Claude may merge them), so the first
    activity of a turn zeroes ``outstanding``. Busy = turn_active or outstanding > 0 —
    no timeouts, so it survives both message-coalescing and slow turns."""
    __slots__ = ("project_id", "proc", "logf", "sig", "session_id",
                 # the log is the stream now, not a pipe: where it lives, how far we have read,
                 # and whether this session was inherited rather than started by us
                 "log_path", "read_from", "adopted",
                 # its stdin is held by a KEEPER process, not by us: the folder a message is
                 # dropped into and the pid holding the pipe open (see session_keeper.py)
                 "inbox", "keeper_pid",
                 "outstanding", "turn_active", "lock", "alive", "last_write", "last_result",
                 # live progress (from --include-partial-messages): real-time tokens + activity
                 "turn_committed", "cur_tokens", "cur_chars", "activity", "turn_started",
                 # generation-only timing: tokens/second means nothing measured over a turn
                 # that spent two minutes inside a tool, so only message windows are clocked
                 "gen_s", "msg_started", "turn_model", "turn_msgs",
                 # live streaming of the visible answer + the per-block token baseline + block kind
                 "cur_text", "cur_block_base", "cur_kind",
                 # True while the current turn is a /compact (so the UI shows "Compacting…")
                 "compacting",
                 # WS push throttle: last publish ts + "a message just completed" flag
                 "last_pub", "msg_done",
                 # a /btw note file is waiting for the hook — turn end queues it if unconsumed
                 "btw_pending",
                 # COST ACCOUNTING. `call_cost` is the CLI's running `total_cost_usd` for THIS
                 # process, so a turn can take its delta instead of the raw figure (see the result
                 # handler). `call_seq` names the process, so a ledger row can be attributed to the
                 # run that produced it — the one thing both ledgers were missing.
                 "call_cost", "call_seq",
                 # THE CACHE GUARD (cache_guard.py): when the main thread last used the prompt
                 # cache, how big the cached conversation is, how long the cache lives, when the
                 # guard last compacted, and the CLI build this process runs.
                 "last_api", "ctx_tokens", "cache_ttl", "guard_at", "cli_version",
                 # shell commands the CLI runs in the background: task id -> when it started
                 "shells",
                 # the per-conversation 1M choice this launch was given, carried so the init event
                 # can record it against the conversation id (D6)
                 "want_1m", "want_full")

    def __init__(self, project_id: str, proc: subprocess.Popen, logf, sig: tuple,
                 session_id: Optional[str]):
        self.project_id = project_id
        self.proc = proc
        self.logf = logf
        self.log_path = SESS_DIR / f"{project_id}.log"
        self.read_from = 0
        self.adopted = False
        self.inbox = ""              # set when a keeper holds stdin; "" = legacy direct pipe
        self.keeper_pid = 0
        self.sig = sig
        self.session_id = session_id
        self.outstanding = 0
        self.turn_active = False
        self.lock = threading.Lock()
        self.alive = True
        self.last_write = time.time()
        self.last_result = 0.0
        self.turn_committed = 0      # output tokens from completed messages this turn
        self.cur_tokens = 0          # running output tokens of the message generating right now
        self.cur_chars = 0           # chars streamed this block (live token estimate = chars//4)
        self.activity = ""           # what Claude is doing this instant (Thinking / Editing …)
        self.turn_started = 0.0      # epoch when the current turn began (for a live elapsed timer)
        self.gen_s = 0.0             # seconds this turn spent actually generating
        self.msg_started = 0.0       # epoch of the message being generated right now
        self.turn_model = ""         # the model that ACTUALLY served this turn
        self.turn_msgs = 0
        self.cur_text = ""           # the visible answer text streaming RIGHT NOW (text_delta)
        self.cur_block_base = 0      # cur_tokens banked when this content block started
        self.cur_kind = ""           # current content-block type: thinking / text / tool_use
        self.compacting = False      # this turn is a /compact — show "Compacting…" not "Working…"
        self.last_pub = 0.0          # last cc_live WS publish (throttles the push to ~16/s)
        self.msg_done = False        # a message completed since the last publish → push NOW
        self.btw_pending = False     # a /btw note awaits the mid-turn hook (or turn-end fallback)
        self.call_cost = 0.0         # the CLI's running total_cost_usd for THIS process
        self.call_seq = _next_call_id()
        self.last_api = 0.0          # epoch of the last main-thread request (the cache was used)
        self.ctx_tokens = 0          # input + cache read + cache write of that request
        self.cache_ttl = 0.0         # 3600 once a 1-hour cache write is seen; 0 = not known yet
        self.guard_at = 0.0          # when the cache guard last sent /compact
        self.shells = {}             # open background shells (task_started without its notification)
        self.cli_version = ""        # `claude_code_version` from the init event
        self.want_1m = None          # the per-conversation window this launch was given (D6)
        self.want_full = False       # ...and whether it runs that window uncapped (explicit 1M)

# Pinned ids first, then the aliases. `claude-fable-5-1` arrived with CLI 2.1.257 and
# `claude-opus-5-5` with 2.1.280; both roll out per account, so either can be listed here and still
# be refused — model_access learns that from the turn and the picker greys it, rather than the pick
# silently costing a turn. Opus 5.5 needs nothing else from this file: `_apply_1m` gives any id
# holding "opus" the [1m] suffix (its catalog entry sets supports_1m_suffix), fast mode is a config
# flag rather than a per-model argument, and --effort takes the same five levels.
# `claude-fable-5-2` (released 2026-11-09) is in the catalog of CLI 2.1.322: 1M native, default
# effort high, and its catalog fallback is Fable 5.1. A one-word turn ran on it on 2026-11-12.
# `claude-opus-5-6` (released 2026-12-21) is in CLI 2.1.354 and later: 1M native, 128k output,
# $4/$20 like Opus 5.5, adaptive thinking always on, default effort medium. It needs nothing else
# from this file, for the same reasons as Opus 5.5.
MODELS = ["default", "claude-opus-5-6", "claude-opus-5-5", "claude-opus-5", "claude-opus-4-8", "opus",
          "claude-fable-5-2", "claude-fable-5-1", "claude-fable-5", "claude-sonnet-5-5", "sonnet", "haiku"]

# A pinned definition is needed: the Agent tool's `model` argument only accepts
# family aliases, which may resolve to an older Sonnet on some providers.
_STUDIO_SUBAGENTS = {
    "studio-sonnet": {
        # ROUTED, NOT OPT-IN (D4, 2026-11-16). It used to say "Use only when the user asks", and
        # the measurement says that was backwards: 18,974 Opus 5.5 subagent calls cost $1,398.36 —
        # 43% of the calls, 38% of the spend — while the Studio's own routing policy puts scoped
        # retrieval and gate-checked sweeps on Sonnet. The work named here is the work the policy
        # already assigns away from the lead. The refusal clause is load-bearing: the routing
        # invariant forbids buying savings by downgrading judgment, so the description says in the
        # same breath what must NOT come here.
        "description": (
            "Sonnet 5.5 worker for SCOPED, VERIFIABLE work: retrieval and search fan-outs, "
            "mechanical gate-checked sweeps, and checking a specific claim against concrete "
            "evidence. When such work is delegated, use this worker rather than one on the lead's "
            "own model. Do NOT send judgment work: architecture, design, synthesis, adjudication, "
            "or anything launch-critical."
        ),
        "model": "claude-sonnet-5-5",
        "prompt": (
            "Complete the task delegated by the parent agent, within its stated scope and constraints. "
            "Inspect relevant project instructions, verify your work, and return a concise report of "
            "results, changed files, checks, and any blockers. Do not expand the task."
        ),
    },
}
# WHEN, NOT WHETHER (review, 2026-11-17). The first rewrite said this work belongs on Sonnet
# "instead of doing it on your own model", which reads as "delegate lookups you would have done
# inline" — and a new worker pays for its own system prompt and its own cold cache, so a two-call
# lookup moved to a subagent costs MORE, not less. The note now chooses the worker for delegation
# that was going to happen anyway, and says plainly that small lookups stay inline.
_SUBAGENT_ROUTING_NOTE = (
    "SONNET DELEGATION: when you delegate scoped retrieval, a search/explore fan-out, a mechanical "
    "sweep or a check against concrete evidence, use the Agent (or Task) tool with "
    "subagent_type='studio-sonnet' (pinned to claude-sonnet-5-5) rather than an agent on your own "
    "model. Do not delegate a lookup you can finish yourself in a few tool calls: a new worker "
    "pays for its own prompt and cache. Judgment work (architecture, design, synthesis, "
    "adjudication, launch-critical correctness) stays on the lead. Omit the per-call model "
    "argument so it does not override the pinned version. Pass the task and its constraints, then "
    "review and integrate the result. Keep your own model unchanged. If it is unavailable, report "
    "the error rather than silently substituting another model."
)
PERMISSION_MODES = ["default", "plan", "acceptEdits", "bypassPermissions"]


@lru_cache(maxsize=1)
def _ext_root() -> Path:
    return Path.home() / ".vscode" / "extensions"


_CLAUDE_TTL = perf.Ttl(30.0, limit=8)


def find_claude() -> Optional[str]:
    """Locate the claude executable: explicit setting → PATH install → newest VSCode extension.

    The extension used to win, and that quietly pinned every session to whatever binary VSCode
    last shipped. Measured here: the extension held 2.1.233 while the installed CLI was already
    2.1.250 — seventeen versions behind, for weeks, with nothing anywhere saying so. Worse, it
    is invisible: `claude --version` in a terminal reports the NEW one, so the machine looks up
    to date while every Studio session runs the old one.

    The PATH install is the copy `claude update` maintains and the one that updates itself, so
    it goes first. The extension stays as the fallback for a machine with the editor but no CLI
    on PATH. `tools.claude_path` still overrides both, for pinning a version on purpose.
    """
    # Remembered for 30 seconds, keyed on the override setting, because this runs on several polls
    # and each call is a PATH search plus a walk of the extension folder. `invalidate_claude()`
    # forgets it the moment the Studio installs or updates the CLI.
    override = settings.get("tools", {}).get("claude_path")
    return _CLAUDE_TTL.get(str(override or ""), lambda: _find_claude_build(override))


def invalidate_claude() -> None:
    """Forget the resolved binary — after an install, an update or a change of the pinned path."""
    _CLAUDE_TTL.drop()


def _find_claude_build(override: Optional[str]) -> Optional[str]:
    if override and Path(override).exists():
        return override
    on_path = shutil.which("claude")
    if on_path:
        return on_path
    # Claude Code's own installer puts the binary in ~/.local/bin and, on Windows, does NOT put
    # that folder on PATH - it tells the user to do it by hand. A Studio started before that (or
    # from an Explorer that has not seen the change) then found no claude at all on a fresh PC.
    native = Path.home() / ".local" / "bin" / ("claude.exe" if os.name == "nt" else "claude")
    if native.is_file():
        return str(native)
    best: tuple[tuple[int, int, int], str] | None = None
    root = _ext_root()
    if root.exists():
        for d in root.glob("anthropic.claude-code-*"):
            for rel in ("resources/native-binary/claude.exe", "resources/native-binary/claude"):
                exe = d / rel
                if exe.exists():
                    m = re.search(r"(\d+)\.(\d+)\.(\d+)", d.name)
                    ver = tuple(int(x) for x in m.groups()) if m else (0, 0, 0)  # type: ignore
                    if best is None or ver > best[0]:
                        best = (ver, str(exe))  # type: ignore
    if best:
        return best[1]
    return shutil.which("claude")


def status() -> dict:
    from . import agents
    exe = find_claude()
    return {"available": bool(exe), "path": exe or "", "models": MODELS,
            "modes": PERMISSION_MODES, "efforts": ["default", *EFFORT_LEVELS, "ultracode"],
            # models this account was refused on a real turn — the picker greys these
            "model_access": model_access.blocked(),
            "agents": agents.list_agents()}


def _resolve(project_id: str) -> tuple[Optional[str], Optional[str]]:
    """Return (cwd, session_id) for a project id (the project dir name).
    A 'kimi--' prefix resolves inside the Kimi engine's isolated session home."""
    root, pdir, bare = mission.project_dir(project_id)
    full_id = project_id          # keep the prefixed id — the pin is per engine (claude/kimi/…)
    project_id = bare
    if not pdir.exists():
        return None, None
    jsonls = list(pdir.glob("*.jsonl"))
    # continue the conversation the STUDIO pinned, not merely the last-touched transcript
    # (another tool writing in this folder must not hijack which chat we resume)
    chosen = mission.active_transcript(full_id, jsonls)
    session_id = chosen.stem if chosen else None
    meta = {}
    if session_id:
        meta = mission._meta_from_head(pdir / f"{session_id}.jsonl")
    if "cwd" not in meta:
        for jl in jsonls:
            meta = mission._meta_from_head(jl)
            if "cwd" in meta:
                break
    # renamed project → the head cwd points at the old (gone) folder; recover the real one
    return mission.repair_cwd(project_id, meta.get("cwd") or "") or None, session_id


def _transcripts_key(project_id: str) -> tuple:
    """(session home, bare project id). Two ids with the same pair write the same files."""
    pfx = mission.alt_prefix(project_id)
    home = mission.alt_homes().get(pfx, pfx) if pfx else ""
    return (home, project_id[len(pfx):] if pfx else project_id)


def _stop_shared(project_id: str) -> str:
    """Stop another engine's live session on the SAME transcripts, and say which.

    Providers can be pointed at one session universe so a chat survives switching between them.
    Only one CLI may hold it: two processes appending to a single transcript interleave their
    writes. Switching agent mid-answer therefore ends that answer, which is what switching
    means -- the alternative is a corrupted history."""
    mine = _transcripts_key(project_id)
    stopped = ""
    for other in [k for k in list(_live) if k != project_id]:
        if _transcripts_key(other) != mine:
            continue
        live = _live.get(other)
        if live is None:
            continue
        # Never silently kill a peer session that still has a background agent working. Two
        # engines on one transcript is the thing this function prevents, but a fan-out mid-flight
        # outranks that: the caller can wait, an interrupted agent cannot be recovered.
        if _open_background(other):
            continue
        _kill_live(live)
        _live.pop(other, None)
        stopped = other
    return stopped


def _reap(project_id: str) -> None:
    lf = _logfiles.pop(project_id, None)
    if lf is not None:
        try:
            lf.close()
        except Exception:
            pass
    _procs.pop(project_id, None)


def is_sending(project_id: str) -> bool:
    """Is a turn running in this feed — whichever engine it belongs to (see engines.py)."""
    return engines.for_feed(project_id).is_sending(project_id)


def _claude_is_sending(project_id: str) -> bool:
    """Claude's own answer: the streaming session, or a one-shot process. Also the alternate
    engines (Kimi, Qwen…), which run through this same plumbing under their prefix."""
    live = _live.get(project_id)
    if live is not None:
        if live.alive and live.proc.poll() is None:
            return _stream_busy(live)
        with _live_lock:  # process exited → reap
            if _live.get(project_id) is live:
                _live.pop(project_id, None)
    p = _procs.get(project_id)
    if p is None:
        return False
    if p.poll() is None:
        return True
    _reap(project_id)  # finished → release the process + its log handle
    return False


def pending(project_id: str) -> int:
    """1 while the live session is busy, else 0. (Coalescing makes an exact queue length
    meaningless; the UI tracks its own sent-message chips and clears them when idle.)"""
    return 1 if is_sending(project_id) else 0


def live_status() -> dict:
    """Busy state per project, and which engine is doing the work.

    Reported under the BARE folder id as well as the prefixed one. An alternate engine files its
    session under an `<engine>--` prefix, so a workspace list looking up the plain folder id
    matched nothing and the working indicator stayed dark for every agent except Claude.

    A folder can hold a session for more than one engine. The busy one owns the indicator, so
    the colour shown is the colour of the agent actually working.
    """
    out: dict[str, bool] = {}
    who: dict[str, str] = {}
    # How many subagents are in flight per project. The rail already polls this endpoint every
    # 1.5s for the working spinner, so the count rides along rather than opening a second poller.
    #
    # It once counted only for a project the stream already called busy, because the answer meant
    # reading every parent transcript the project owned — 523 MB on one real workspace here, six
    # to ten seconds inside the backend, on a poll that fires every 1.5 seconds. That is what
    # filled the browser's connection pool and left the chat blank. `subagents.running` is now
    # mtimes first and opens nothing unless something is genuinely running, so the count is honest
    # for every live session and costs about a millisecond.
    fanout: dict[str, int] = {}
    waiting: dict[str, int] = {}      # of those, the ones dispatched and quiet rather than typing
    total_agents = 0
    for pid in list(_live.keys()):
        try:
            stream = is_sending(pid)
        except Exception:
            stream = False
        # A PARENT WAITING ON ITS SUBAGENTS IS STILL WORKING.
        #
        # It hands the task out and then goes quiet — no tokens, no stream writes — until they
        # come back. The reaper has always known this and refuses to reap a session whose agents
        # are still writing; the indicator did not, so the busiest workspace on the machine went
        # dark. The count vanished with it, because the count was only computed for a project the
        # stream already called busy, which is the one case where it adds nothing.
        #
        # This is asked for EVERY live session now, not only busy ones. It used to mean reading
        # every transcript the project owns; it is now mtimes, about a millisecond.
        #
        # AND A BACKGROUND AGENT THAT HAS GONE QUIET HAS NOT STOPPED.
        #
        # `subagents.running` defaults to a 90-second window, which is the right question for "is
        # it moving". It is the wrong question for "is it there": a background agent sits inside
        # one long tool call for five minutes at a time, and at ninety seconds it vanished from
        # the rail and the dashboard while the card under the chat still showed it. Two places
        # said dead, one said working, and the user had no way to tell which was lying.
        #
        # So ask once with the WIDE window and split the answer: moving (wrote in the last 90s)
        # and quiet-but-owed (dispatched in the background, no outcome recorded). Both are on
        # screen; only their wording differs. One pass, because the wide question costs the same
        # as the narrow one - mtimes, and a cursor-cached parent scan.
        moving = quiet = 0
        try:
            from . import subagents
            for a in subagents.working(pid):
                if a.get("moving"):
                    moving += 1
                else:
                    quiet += 1
        except Exception:
            pass
        # AND THE MODEL THE AGENT LAUNCHED ITSELF. A `/studio` panel is `codex exec` inside a
        # Bash call: GPT is drawing for two minutes, the parent is blocked waiting for it, and
        # there is no agent file anywhere — so the pill said the conversation was doing nothing
        # for the whole of it. Counted as moving, not quiet: the call is open, which is more than
        # a transcript mtime can say about a Task agent.
        try:
            from . import cli_agents
            moving += cli_agents.running_count(pid)
        except Exception:
            pass
        n = moving + quiet
        busy = stream or n > 0
        out[pid] = busy
        pfx = mission.alt_prefix(pid)
        bare = pid[len(pfx):] if pfx else pid
        if bare != pid:
            out[bare] = out.get(bare, False) or busy
        if busy or bare not in who:
            who[bare] = pfx[:-2] if pfx else "claude"
        if n:
            fanout[pid] = n
            fanout[bare] = n
            total_agents += n
        if quiet:
            waiting[pid] = quiet
            waiting[bare] = quiet
    # Codex and DeepSeek conversations do not live in `_live`; each engine reports its own, under
    # "<prefix><folder>" and the bare folder id, the same way.
    for eng in engines.ALL:
        if eng is engines.CLAUDE:
            continue
        try:
            rows = eng.live_rows()
        except Exception:
            continue
        for bare, busy, n in rows:
            fid = eng.feed_id(bare)
            out[fid] = busy
            out[bare] = out.get(bare, False) or busy
            if busy or bare not in who:
                who[bare] = eng.id
            if n:
                fanout[fid] = n
                fanout[bare] = fanout.get(bare, 0) + n
                total_agents += n
    # A TASK GIVEN TO ANOTHER AGENT counts too (delegation.py). It is the same question ("is anything
    # of mine working right now") and the same badge as a Task agent.
    try:
        # The COUNT only. Not the busy flag: the turn that sent the task may well have finished, and
        # calling the conversation busy would hold back the composer and the "open a second agent
        # here" check for work that is not the agent's own thread.
        for fid, n in delegation.running_counts().items():
            bare = engines.bare_folder(fid)
            for key in {fid, bare}:
                fanout[key] = fanout.get(key, 0) + n
            total_agents += n
    except Exception:
        pass
    # The map is keyed by BOTH ids so either lookup works, which makes summing its values wrong
    # for an alternate engine. The honest total is counted here, where the prefix is known.
    return {"statuses": out, "agents": who, "running_agents": fanout,
            "quiet_agents": waiting, "running_agents_total": total_agents}


def last_agent(project_id: str) -> str:
    return _last_agent.get(project_id, "")


def log_tail(project_id: str, lines: int = 80) -> str:
    f = SESS_DIR / f"{project_id}.log"
    if not f.exists():
        return ""
    try:
        return "\n".join(f.read_bytes()[-16384:].decode("utf-8", "ignore").splitlines()[-lines:])
    except OSError:
        return ""


EFFORT_LEVELS = ["low", "medium", "high", "xhigh", "max"]


def _resolve_node_shim(exe: str) -> Optional[list[str]]:
    """Map an npm ``.cmd``/``.bat`` shim to ``[node, <script>.js]`` so we bypass
    cmd.exe entirely. Routing a prompt through a batch shim corrupts it on Windows:
    cmd.exe truncates the text at the first newline, expands ``%VAR%`` tokens, and
    breaks on spaced paths. Invoking the underlying Node script directly passes argv
    verbatim via CreateProcess. Returns ``None`` for real ``.exe`` binaries or if the
    script can't be resolved (caller then launches the exe as-is)."""
    if os.name != "nt" or not exe.lower().endswith((".cmd", ".bat")):
        return None
    try:
        text = Path(exe).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    m = re.search(r'(?:%~dp0|%dp0%)[\\/]?([^"%\r\n]+?\.js)', text)
    if not m:
        return None
    node = shutil.which("node")
    if not node:
        return None
    rel = m.group(1).strip().replace("/", os.sep).replace("\\", os.sep)
    js = (Path(exe).parent / rel).resolve()
    if not js.exists():
        return None
    return [node, str(js)]


def _base_url() -> str:
    """This Studio's origin."""
    host = str(settings.get("host") or "127.0.0.1")
    if host in ("0.0.0.0", "::"):
        host = "127.0.0.1"
    return "http://%s:%s" % (host, settings.get("port") or 8780)


def _studio_note(project_id: str = "") -> str:
    """What a session is told about the app it runs in."""
    return (
        "You're running inside Asset Studio Light, a local app for Claude Code and Codex. "
        "When you need the user to decide between options, ASK IN PLAIN TEXT and list the options "
        "so they can answer by typing - do NOT call the AskUserQuestion tool, which cannot be "
        "answered from this chat. "
        "HEADLESS BROWSER (checking pages and UIs): run "
        f'`python "{Path(__file__).resolve().parent / "tools" / "browse.py"}" <url> --out shot.png --console` '
        "- it renders for real, screenshots and reports console errors (--js, --click, --until, "
        "--html, --full, --wait). Never open a visible browser window. "
        "FILE PATHS IN CHAT: always write the FULL absolute path (with :line for a line). The "
        "Studio turns it into a click that opens the file; a bare file name often cannot be resolved."
    )


def _bridge_note(engine: str = "claude") -> str:
    """How one engine asks the other for work. `engine` is the one being told."""
    if engine == "codex":
        return (
            "CLAUDE AGENTS: you can delegate to Claude Code from your shell. Use it when the user asks "
            "for Claude, or for a second opinion from another model.\n"
            '  claude -p "<complete brief>" --model sonnet --output-format text\n'
            "  (--model opus for hard work; add --permission-mode acceptEdits only when it must edit files.)\n"
            "The agent knows nothing about this conversation: give it the goal, the paths, the "
            "constraints and what to report. Check its result before you use it."
        )
    return (
        "GPT AGENTS: you can delegate to OpenAI Codex (GPT) from your shell. Use it when the user "
        "asks for GPT or Codex, or for a second opinion from another model.\n"
        '  codex exec --skip-git-repo-check --sandbox read-only -C "<folder>" -- "<complete brief>"\n'
        "  (--sandbox workspace-write only when it must edit files; -m <model> picks the model.)\n"
        "The agent knows nothing about this conversation: give it the goal, the paths, the "
        "constraints and what to report. Check its result before you use it. The Studio shows the "
        "run in the Subagents panel."
    )


def _phases_note(project_id: str) -> str:
    """System-prompt note injected when cc_phases is on.

    The workspace has a Phases panel, and it can only show what the session writes down. Claude
    Code has moved this feature twice: `TodoWrite` became `TaskCreate`/`TaskUpdate`, and as of
    2.1.235 the CLI gives the Task tools to Haiku ONLY — an Opus or Sonnet session is handed no
    phase tool whatsoever. So the note covers both cases: use the tools when they exist, and
    otherwise write a file the Studio reads. The path is baked in per project, so the instruction
    is runnable exactly as written and never depends on the agent guessing a location."""
    f = mission.studio_phases_file(project_id)
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return (
        "BUILD PHASES: this workspace shows a Phases panel beside the chat. It is empty unless you "
        "fill it, and the user reads it to follow a long job.\n"
        "When a task needs more than about three steps, write the phase list BEFORE you start the "
        "first step, then keep it current as you work.\n"
        "If you have the TaskCreate and TaskUpdate tools, use those and ignore the rest of this note.\n"
        "If you do NOT have them, write this file instead:\n"
        f"  {f}\n"
        '  {"phases": [{"subject": "short phase title", "status": "pending", '
        '"description": "one line"}]}\n'
        "Rewrite the whole file when a phase starts (status \"in_progress\") and when a phase "
        "finishes (status \"completed\"). Use only these statuses: pending, in_progress, completed. "
        "Keep at most one phase in_progress.\n"
        "Do not describe this file to the user. The panel is what they read."
    )


def agent_notes_catalog(cwd: str = "") -> dict:
    """Every note a session can be told, with its switch, its default, and what it costs per turn."""
    from .config import DEFAULT_SETTINGS as _D

    def size(fn) -> int:
        try:
            return len(fn() or "") // 4
        except Exception:
            return 0

    def row(key, label, fb, fn, why):
        default = bool(_D.get(key, fb))
        return {"key": key, "label": label, "group": "studio", "default": default, "tokens": size(fn),
                "why": why}

    rows = [
        row("cc_agent_bridge", "Claude and GPT agents", True, _bridge_note,
            "Tells Claude how to call Codex, and Codex how to call Claude, from the shell. Not sent "
            "while Tasks for other agents is on: that note replaces it."),
        row("cc_delegate", "Tasks for other agents", True,
            lambda: delegation.note("example", "example", token="0" * 24),
            "The agent can give a task to GPT or Claude when you ask for it, and you see the card. New "
            "conversations get it; a chat that already runs gets it with the first message that asks."),
        row("cc_web_tools", "Blocked web pages and search", True, _web_note,
            "A stealth fetch for pages that refuse robots, and a keyless search."),
        row("cc_graphify", "Code graph", True, _graphify_note,
            "Where a symbol is and what calls it, from the live graph instead of grep."),
        row("cc_phases", "Build phases panel", True, lambda: _phases_note("x"),
            "The phase list beside the chat, kept current by the agent."),
        row("cc_1m", "1M context", True, lambda: _context_window_note("claude-fable-5-1[1m]"),
            "Allows 1M context. Off limits new Claude sessions to 200k."),
        row("cc_fable_efficient", "Token economy", True, _efficiency_note,
            "Act on what is known, lead with the outcome, and batch shell commands."),
        row("cc_force_plan", "Force plan mode", False, _plan_note,
            "Starts every conversation in plan mode."),
        row("cc_memory", "Memory", True, lambda: "",
            "Off uses the CLI's own switch (CLAUDE_CODE_DISABLE_AUTO_MEMORY): the memory index and its "
            "instructions leave every call. No note is sent."),
    ]
    total = 0
    for r in rows:
        r["on"] = bool(settings.get(r["key"], r["default"]))
        # Memory is the one inverted row: the note is sent when the switch is OFF.
        sent = (not r["on"]) if r["key"] == "cc_memory" else r["on"]
        if sent:
            total += int(r["tokens"])
    always = [{"key": "browser_rule", "label": "Browser rule", "tokens": size(_browser_rule_note),
               "why": "Never kill every browser on the machine. Always sent; it is a safety rule."}]
    total += always[0]["tokens"]
    style = size(_output_style_note)
    return {"notes": rows, "always": always, "style_tokens": style, "total": total + style}


def _web_note() -> str:
    """One short note, the same for a session and for a subagent.

    It began as two — a long form for the session and a short one for agents — and the long form
    was 1,618 characters of prose about a curl the model either uses or does not. A system prompt
    already carries the browser rule, the graph, the phases panel, the review harness and the
    output style; every paragraph added here is one the model reads past on every turn. The short
    form says the same thing in a quarter of the space, and having ONE means the two cannot drift.

    What the model actually needs: the symptom, the endpoint, and not to give up. Everything else
    (which tier won, how `tried` reads, the token cost of a big page) is in the response itself.
    """
    base = "http://127.0.0.1:8780/api/web"
    return (
        "BLOCKED WEB PAGE? A 403, or a page whose text is 'Just a moment…' / 'verify you are "
        "human', means the site refuses robots — not that it is down. The Studio has a stealth "
        "fetcher that gets past it, and a keyless search:\n"
        f"  curl -s -X POST {base}/fetch -H 'content-type: application/json' "
        "-d '{\"url\":\"<url>\",\"chars\":20000}'\n"
        f"  curl -s --get {base}/search --data-urlencode 'q=<query>'\n"
        "Never report a page as unreachable without trying it. Do not install scrapling or a "
        "browser yourself — one is already running."
    )


def _graphify_note() -> str:
    """System-prompt note injected when cc_graphify is on. The STUDIO owns building the graph and
    installing graphify (background, zero-token, no pipx/PATH) — so this note steers Claude to USE
    the graph (reading graph.json needs no CLI at all), NOT to install anything itself (that pipx
    self-install was the thing that silently failed on fresh PCs)."""
    host = str(settings.get("host") or "127.0.0.1")
    if host in ("0.0.0.0", "::"):
        host = "127.0.0.1"
    base = f"http://{host}:{settings.get('port') or 8780}/api/graphify/query"
    return (
        "GRAPHIFY — USE IT FIRST, BEFORE ANY GREP OR GLOB, TO LOCATE CODE.\n"
        "This project has a live code knowledge-graph that the Studio keeps current in the background. "
        "Querying it is a single cheap curl; it answers 'where is X', 'what calls X', 'what does X use', "
        "and 'how does A reach B' with exact file:line.\n"
        f"  curl -s --get '{base}' --data-urlencode 'root=<ABSOLUTE WORKSPACE PATH>' "
        "--data-urlencode 'q=<symbol or file>'\n"
        f"  curl -s --get '{base}' --data-urlencode 'root=<PATH>' --data-urlencode 'q=<A>' "
        "--data-urlencode 'to=<B>'      # shortest path between two symbols\n"
        f"  curl -s --get '{base}' --data-urlencode 'root=<PATH>'                      "
        "# a map: size, biggest files, most-connected symbols\n"
        "A query costs a few hundred tokens and returns in milliseconds.\n"
        "DO NOT read `graphify-out/graph.json` yourself — it is MEGABYTES (hundreds of thousands of "
        "tokens) and reading it is far more expensive than the grep you were avoiding. That file is the "
        "server's data, not something to open. Query the endpoint instead.\n"
        "Use it for: finding a function/class/component, seeing a symbol's callers before changing it, "
        "and orienting in an unfamiliar area. Grep is still right for string/content searches (an error "
        "message, a TODO, a config value) — the graph indexes SYMBOLS, not arbitrary text.\n"
        "If a query returns no graph yet, the Studio is still building it (first build takes ~a minute); "
        "grep meanwhile and switch over once it answers. Do NOT pip/pipx-install graphify yourself.\n"
        "This is ENFORCED, not just advised: a PreToolUse hook answers a symbol-shaped Grep from the "
        "graph automatically, and refuses a Read of graph.json. The hook is wired per session via "
        "`--settings` (data/btw/<project>.settings.json) — `~/.claude/settings.json` will show "
        "`hooks: {}` and that is NOT evidence the hook is missing.\n"
        "PROPAGATE TO AGENTS: subagents and Workflow agents do NOT inherit this note — put the curl "
        "command above in each agent's prompt when you delegate. A fan-out of N agents each re-discovering "
        "the repo by grep is N× the waste, and it is the single biggest token sink on a large codebase."
    )


def _graphify_subagent_note(cwd: str = "") -> str:
    """Appended to EVERY Task-tool subagent's system prompt.

    A subagent does not inherit the main session's system prompt, so it began every task knowing
    nothing about the graph and re-discovered the repo by grep — and a fan-out of N agents is N
    times that waste. Asking the main agent to pass the instruction along only worked when it
    remembered, which is exactly what kept failing. The CLI can append a system prompt to every
    subagent (--append-subagent-system-prompt), so this is enforced rather than requested.

    Deliberately short: it rides on every subagent. The workspace path is baked in so the command
    is runnable as written instead of a template the agent has to fill in."""
    host = str(settings.get("host") or "127.0.0.1")
    if host in ("0.0.0.0", "::"):
        host = "127.0.0.1"
    base = f"http://{host}:{settings.get('port') or 8780}/api/graphify/query"
    root = cwd or "<the absolute path of the project you are working in>"
    return (
        "LOCATING CODE: this project has a code knowledge-graph. Query it BEFORE grepping or "
        "globbing for a symbol — it returns exact file:line for a few hundred tokens.\n"
        f"  curl -s --get '{base}' --data-urlencode 'root={root}' --data-urlencode 'q=<symbol>'\n"
        "  add --data-urlencode 'to=<other symbol>' for how one reaches another; omit q for a map "
        "of the codebase.\n"
        "Do NOT read `graphify-out/graph.json` — it is megabytes and would blow your context. "
        "Grep is still correct for literal text (an error string, a TODO, a config value); the "
        "graph indexes SYMBOLS. If the query reports no graph yet, grep instead."
    )


def _agents_args(model: str, exe: str, notes: list) -> list[str]:
    """--agents for a chat: studio-sonnet, plus one profile per model and effort (agent_profiles.py).

    A failure in the profiles leaves exactly what a session had before they existed."""
    notes.append(_SUBAGENT_ROUTING_NOTE)
    if agent_profiles.enabled():
        try:
            defs = agent_profiles.build(model, exe)
            if defs:
                path = agent_profiles.profiles_file({**_STUDIO_SUBAGENTS, **defs})
                notes.append(agent_profiles.routing_note(defs))
                return ["--agents", str(path)]
        except Exception:
            pass
    return ["--agents", json.dumps(_STUDIO_SUBAGENTS)]


def _subagent_cache_note() -> str:
    """The rules for subagents that decide what a fan-out really costs (on while the guard is on).

    A subagent's prompt cache lives FIVE MINUTES after its last request (the main session's lives
    an hour). A single command that runs longer lets it expire, and the next request writes the
    subagent's whole context again at 25 times the price of reading it. Measured 2026-11-05..12:
    18 Opus subagents, 14 of them past 200k tokens; the largest rewrites followed one `Bash` call
    that waited 5-6.5 minutes (`until grep ...`, `timeout 500 node replay.mjs`): $19.40 of the
    $28 lost to expiry. A check that returns inside four minutes is a request, and a request reads
    the cache and keeps it alive, so the same wait done in checks costs a read each time instead.

    THE RETRY AND SCOPE RULES ARE HERE FOR THE SAME REASON, measured 2026-11-16 on Opus 5.5 alone:
    a subagent is 43% of its API calls (18,974 of 44,112) and 38% of its spend ($1,398.36 of
    $3,701.48). 128 workers ran; 28 of them passed 200k context and those alone cost $482.15, the
    largest $64.43 across 416 calls. A failed step re-run unchanged pays for the whole context
    again, and a worker that keeps reading is the same leak by another door.

    BOTH RULES TARGET WASTE, NOT CAPABILITY, and that distinction is deliberate. The first draft
    said "retry once then stop" and "stay under 150k" — an independent review (gpt-6.1-sol,
    2026-11-16) rejected it, correctly: a rule that ends productive debugging, or that returns a
    half-finished investigation because of a token count, buys money by degrading the work, which
    this project forbids (skills/ai-token-routing/SKILL.md:17). So the note forbids the UNCHANGED
    repeat and the undeliberate read, and leaves the judgment with the worker.
    """
    return ("PROMPT CACHE: your cache lives 5 minutes after your last request. A command that runs "
            "longer than about 4 minutes lets it expire, and your next request writes your whole "
            "context again at about 25 times the price of reading it. For a job longer than that, "
            "start it in the background, then check it with a command that returns within 4 "
            "minutes, and repeat until it is done. "
            "ON FAILURE: say in one line what the failure tells you, then act on it — change "
            "something that addresses the cause and try again. A retry is fine when the cause was "
            "transient (a timeout, a flaky step, a rate limit) or when you have changed something; "
            "what to avoid is repeating the step unchanged and hoping. If you have neither a "
            "change nor a reason to expect a different result, report what you have with the "
            "blocker rather than looping. "
            "WATCH YOUR SCOPE: a worker's context is re-sent on every request, so read "
            "deliberately instead of broadly. Past roughly 150k tokens, keep going only if the "
            "task genuinely needs the material you are reading; otherwise report what you have, "
            "what you still need and why, and let the parent decide — do not balloon instead of "
            "finishing.")


def _browser_rule_note() -> str:
    """One rule every agent needs: stop only the browsers you started."""
    return (
        "BROWSERS: NEVER kill browsers by name - taskkill /IM, pkill, killall, Stop-Process -Name - "
        "that kills the user's own browser with every tab, and every other agent's. Stop only what "
        "you started, by pid."
    )


def with_memory(env: dict) -> dict:
    """The Memory switch, applied to a CLI's environment, both ways.

    OFF used to be a note ("memory is disabled, do not use it") while the CLI went on loading the
    memory index and its instructions into every call. This is the CLI's own switch, so off now
    means off. ON removes it: a backend started from inside a Claude chat inherits the variable."""
    if settings.get("cc_memory", True):
        env.pop("CLAUDE_CODE_DISABLE_AUTO_MEMORY", None)
    else:
        env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    return env


def _output_style_note() -> str:
    """The active output style (chat settings → Output style), injected as a system-prompt
    overlay. Styles live in Claude Code's own ~/.claude/output-styles/<id>.md, so the one
    picked here is the same one `/output-style` applies in a terminal. '' when off."""
    sid = (settings.get("cc_output_style") or "").strip()
    if not sid:
        return ""
    try:
        from . import output_styles
        text = output_styles.body(sid)
    except Exception:
        return ""
    if not text:
        return ""
    return (
        "OUTPUT STYLE ACTIVE — this replaces your default writing voice for every reply in this "
        "session. It governs HOW you write only: it never changes what you may do, which tools you "
        "use, or how carefully you work. Follow it for chat replies; keep code, commands and file "
        "contents exactly as they must be.\n\n" + text
    )


# Which models the economy directive is for. It was Fable-only until 2026-11-16, and that was
# backwards: the measured burn is on Opus, and Fable was the one reasoning model that heard the
# note while Opus — the model that spends the most per call — never did.
#
# IDENTITY, NOT SUBSTRING — twice reviewed (2026-11-16). The first version used `x in ml` and
# pulled in "octopus" and "vendor/non-claude-model". The second used a token-boundary regex and
# still took "mythos-lab-custom" and "vendor/non-opus-model". So there is no family regex now: a
# model is a Claude model if it is an id the picker offers by itself, or an Anthropic-shaped id
# (`claude-*`, incl. dated and Bedrock-prefixed). Everything else is somebody else's model.
#
# `default` is in the alias set because on the CLAUDE engine the CLI's own pick is a Claude
# reasoning model. What an alternate engine's default means is a different question, and
# `_note_model` below answers it rather than assuming.
_EFFICIENCY_ALIASES = {"opus", "sonnet", "haiku", "fable", "mythos", "default"}


def _efficiency_applies(model: str) -> bool:
    """Whether the economy directive is for this session's model.

    Never call this with the bare word "default" for an alternate-engine session — pass the model
    that engine will actually run, via `_note_model`."""
    ml = (model or "").strip().lower()
    # A context/output selector rides the id — `opus[1m]`, `claude-opus-5-5[1m]`. Strip it, or the
    # picker's bare `opus` loses the note exactly when cc_1m is on, which is the default. Caught by
    # the third review (2026-11-16).
    ml = re.sub(r"\[[^\]]*\]$", "", ml).strip()
    if not ml:
        return False
    if ml in _EFFICIENCY_ALIASES:
        return True
    return bool(re.match(r"^(?:claude-|us\.anthropic\.claude-|anthropic\.claude-)", ml))


def _note_model(project_id: str, model: str) -> str:
    """The model id the economy note should be judged against for this session.

    On the Claude engine the model string is the truth. On an alternate engine — the built-in Kimi
    and Qwen homes, or any provider the user added in Settings > Models — the CLI default is that
    vendor's model, so an unresolved `default` must NOT be read as Claude. An EXPLICIT id is
    trusted whatever route it takes, because a custom provider can legitimately serve a real Claude
    model, and the second review (2026-11-16) found the previous guard excluding exactly that case.

    This asks `_alt_model`, the SAME resolver the spawn path uses, so the note and the runtime can
    never disagree. Reading the provider's declared `default_model` instead was the third review's
    finding: it ignores the model the user actually selected for that provider
    (`settings[spec["setting"]]`), and it was reproducible in both directions.
    """
    ml = (model or "").strip()
    if ml and ml.lower() != "default":
        return ml
    pfx = mission.alt_prefix(project_id)
    if not pfx:
        return ml or "default"          # the Claude engine's own pick
    try:
        return str(_alt_model(pfx, ml) or "")
    except Exception:
        return ""                       # an unknown alternate engine is not claimed as Claude


def _efficiency_note() -> str:
    """Injected on a Claude reasoning session (with cc_fable_efficient on): trims output and
    deliberation overhead WITHOUT capping the model's reasoning — per Anthropic's own prompting
    guidance. Also points at the bundled ai-token-routing skill for delegation.

    THE SECOND HALF IS MEASURED, NOT STYLE. Instrumented on this machine on 2026-11-16
    (docs/opus-token-economy-brief.md): the snapshot is 45,821 deduped API calls across ALL models,
    of which 44,112 are Opus 5.5 and cost $3,701.48. Within Opus 5.5, cache READS of the re-sent
    conversation were $1,486.89 (40.2%), cache WRITES $1,284.81 (34.7%), and actual output only
    $929.42 (25.1%). Input billed at the uncached rate was 89,063 tokens — one part in ~86,000 of
    what crossed the wire. There were 34,362 Bash INVOCATIONS across 33,301 Opus 5.5 calls, and
    945 of those calls already carried several Bash calls in parallel, which is why the note says
    "one at a time" rather than "every command"."""
    return (
        "TOKEN EFFICIENCY (style, not a capability cap): when you have enough information to act, act — "
        "don't re-derive established facts, re-litigate settled decisions, or survey options you won't "
        "pursue. Lead with the outcome; be selectively concise (drop details that don't change what the "
        "reader does next). Don't add features, refactors, abstractions, or error handling beyond what "
        "the task requires. Prefer reading a repo's existing docs/maps over re-grepping what's already "
        "mapped. When delegating to subagents or Workflows, route each task to the cheapest model+effort "
        "that preserves judgment quality — the `ai-token-routing` skill has the routing table. "
        "SHELL ECONOMY: this conversation is re-sent to the model on every round trip, so commands "
        "run ONE AT A TIME each cost a full re-send. Batch related commands into a single call — a "
        "short script or one chained command — and gather what a task needs in one pass instead of "
        "probing file by file. (Calls you issue together in one response already share a round "
        "trip; this is about the sequential ones.) Write a whole file with the Write tool, not a "
        "long Bash heredoc."
    )


def _apply_1m(model: str, one_m: Optional[bool] = None) -> str:
    """Request extended context for an explicit Opus pick; preserve the CLI default.

    `one_m` is the PER-CONVERSATION choice (D6). `None` falls back to the global `cc_1m`
    setting, which is now the default for a conversation that has not made a choice yet.

    Native 1M models also need the environment gate below when the switch is off.
    """
    if one_m is None:
        one_m = bool(settings.get("cc_1m", True))
    if not one_m:
        return model
    m = (model or "").strip()
    if "[" in m:  # already carries a context/output selector, e.g. opus[1m]
        return m
    low = m.lower()
    if m in ("", "default"):
        return m
    if "opus" in low:
        return f"{m}[1m]"
    return m


def _claude_context_env(one_m: Optional[bool] = None) -> dict[str, str]:
    """Bound native 1M models as well as older explicit [1m] variants.

    `one_m` is the per-conversation choice (D6); it is read at LAUNCH, so passing the conversation's
    own value is what stops a respawn of a 1M conversation from silently dropping it to 200k when
    the global switch has since been turned off.
    """
    if one_m is None:
        one_m = bool(settings.get("cc_1m", True))
    return {} if one_m else {"CLAUDE_CODE_DISABLE_1M_CONTEXT": "1"}


def _resolve_window(project_id: str, session_id: str, new_session: bool) -> bool:
    """The 1M choice for the turn about to run, and record it for a conversation that has none.

    An existing conversation keeps the window it was started with, whatever the global switch now
    says — that stability is the point (see `mission.remember_window`). A conversation that predates
    this feature adopts today's setting the first time it is seen, and keeps it from then on.
    """
    if not new_session and session_id:
        recorded = mission.window_for(project_id, session_id)
        if recorded is not None:
            # A NAMED conversation resolved, so any parked guess is superseded — and an unclaimed
            # one left behind is exactly what gets misattributed later. Clearing here bounds the
            # slot's life to "until the next send in this project" (found by review, 2026-11-16).
            mission.clear_pending_window(project_id)
            return recorded
        # No record for this conversation, but a launch may have left one behind keyed by nothing
        # but the project — a terminal or one-shot start, which never sees an init event. Claim it
        # now that the id is known; that is what makes such a choice survive a later global flip.
        # The claim is ATOMIC (read + write + clear under one lock), so two sends cannot both take
        # it, and it is cleared as it is taken, so it cannot be taken twice.
        claimed = mission.claim_pending_window(project_id, session_id)
        if claimed is not None:
            return claimed
    one_m = bool(settings.get("cc_1m", True))
    if not new_session and session_id:
        # ADOPT, THEN HOLD — and hold to the value that actually LANDED. `remember_window` is
        # write-once and atomic, so a concurrent resolver may have got there first; returning the
        # local `one_m` here would launch this turn with a window the record does not agree with,
        # which is exactly the split this whole mechanism exists to prevent (found by review,
        # 2026-11-16).
        stored = mission.remember_window(project_id, session_id, one_m)
        return one_m if stored is None else stored
    return one_m


_PROMPT_FP = DATA_DIR / "prompt_fingerprints.json"


def _snapshot_flag(project_id: str, notes: list[str], resuming: bool) -> list[str]:
    """Decide `--system-prompt-snapshot` for this launch (CLI 2.1.257).

    The flag records the whole system prompt once per conversation and replays it verbatim
    on every later request and resume, so the prompt-cache prefix stops moving. It is off by
    default for anyone passing ``--append-system-prompt`` — which the Studio always does —
    because a recorded prompt makes a LATER launch's different append text be ignored until
    the next compaction. That is the whole footgun: turn off a Chat-helpers toggle and the
    note it controls would still be in the prompt.

    So the flag is not passed blind. The assembled notes are fingerprinted per project:

      * notes unchanged  -> ``on``  — replay the record, keep the cache prefix stable
      * notes changed AND we are resuming -> ``off`` — the new text must apply NOW
      * fresh conversation -> ``on`` — there is no record to ignore, so this writes one

    Measured on this machine: the flag is accepted but currently inert (2.1.257 records
    nothing in the transcript, matching the help's "no effect where system-prompt recording
    is not yet enabled"). It costs nothing to send and starts working when recording does.
    """
    if not settings.get("cc_prompt_snapshot", False):
        return []
    import hashlib
    fp = hashlib.sha256("\n\n".join(notes).encode("utf-8", "replace")).hexdigest()[:16]
    key = project_id or "default"
    try:
        store = json.loads(_PROMPT_FP.read_text(encoding="utf-8"))
        if not isinstance(store, dict):
            store = {}
    except Exception:
        store = {}
    changed = store.get(key) != fp
    if changed:
        store[key] = fp
        try:
            _PROMPT_FP.parent.mkdir(parents=True, exist_ok=True)
            _PROMPT_FP.write_text(json.dumps(store, indent=1), encoding="utf-8")
        except OSError:
            pass
    return ["--system-prompt-snapshot", "off" if (changed and resuming) else "on"]


def _context_window_note(model: str, one_m: Optional[bool] = None) -> str:
    """Tell the session how big its context window actually IS.

    Nothing in the harness states the window size, so a model falls back on the 200k it was
    trained around and misreads its own fill by 5x. Measured here: a session recommended a
    fresh window at 365,792 tokens used — 36% of the 1M it actually had, but 183% of 200k.
    The plumbing was never wrong (`--model ...[1m]` is sent, and the probe confirms
    contextWindow=1000000); only the session's belief about it was.

    The 1M test matches ``mission._context_info`` on purpose, so the meter the user reads and
    the number the model believes can never disagree. Returns '' when 1M is not in play —
    better to say nothing than to assert a window we did not verify.

    `one_m` is the CONVERSATION's window (D6), and it must be passed for the match above to hold:
    the global switch is only the default for the next new chat, so a conversation that chose 1M
    while the switch is off would otherwise be told it has 200k — the exact misreading this
    function exists to prevent.
    """
    ml = (model or "").lower()
    on_1m = mission.model_window(model, 0, one_m) == 1_000_000
    if not on_1m:
        return ""
    head = ("CONTEXT WINDOW: this session holds 1,000,000 tokens, not the 200k default. Convert "
            "before you judge how full you are — 200k used is 20% of the window, 500k is half. ")
    try:
        from . import usage as _usage
        tier = _usage.plan_tier()
    except Exception:
        tier = ""
    if tier == "pro" and (not ml or any(x in ml for x in ("claude", "opus", "sonnet", "haiku", "fable", "mythos"))):
        return head + (
            "Long conversations can consume more of this plan's usage quota even when there "
            "is context space left. Mid-task, keep going — do not interrupt work to suggest "
            "`/clear`. When the user turns to an UNRELATED task, say in one line that a fresh "
            "conversation there costs less, and let them decide."
        )
    # The one exception, for every plan and not only Pro: every request re-reads the whole
    # conversation, the thinking of every earlier turn included (the CLI keeps all of it), so an
    # UNRELATED task carried on in a 700k-token conversation pays to read 700k tokens of another
    # job on every step. Measured on KAPOW, 2026-11-12: a request read 735k tokens on average.
    # The user decides; the agent only says it once, and never mid-task.
    return head + (
        "Do NOT recommend `/clear`, `/compact`, a fresh session, or a handoff document because the "
        "conversation feels long; recommend it only when you are genuinely near the limit or the "
        "user asks. Long is normal here. Keep working. One exception: when the user turns to an "
        "UNRELATED task, say in one line that a new conversation costs less there (every request "
        "re-reads this whole conversation), and let them decide."
    )


# ---------------------------------------------------------------------------
# THE COMMAND LINE HAS A CEILING, AND THE NOTES REACHED IT.
#
# Windows starts a process with ONE command-line string of at most 32,767 characters, and every
# agent note rides in it: `--append-system-prompt` and `--append-subagent-system-prompt` carry the
# text itself. On 2026-09-23 two new notes took the line to 34,210 characters, and every workspace
# that needed a NEW process got "[WinError 206] The filename or extension is too long". Nothing
# could be sent there at all; the brainrot workspace was the first to find it.
#
# The CLI also reads either prompt from a file (`--append-system-prompt-file`,
# `--append-subagent-system-prompt-file`, each read once at startup, 2.1.280). The two are NOT
# equal, and the difference is in the binary: a session whose MAIN prompt came from a file is
# marked fork-restricted, so `/fork`, a renderer switch and a self-restart in the terminal refuse
# — a fork replays the prompt TEXT and cannot replay a file. The subagent file carries no mark.
# So:
#   - under the ceiling, nothing changes: both texts stay on the line, exactly as before;
#   - over it, the SUBAGENT text moves to a file first (11,700 characters today, and free);
#   - only if the line is still too long does the main text move too. A session that starts
#     without /fork beats a session that does not start.
# A batch-file shim (npm's claude.cmd) runs through cmd.exe, whose ceiling is 8,191.
_CMDLINE_MAX = 30_000          # the hard limit is 32,767; the margin absorbs a note that grows
_CMDLINE_MAX_CMD = 8_000       # cmd.exe, for a .cmd / .bat shim
_CMDLINE_HARD = 32_766
_CMDLINE_HARD_CMD = 8_191
_PROMPT_DIR = DATA_DIR / "prompts"
_PROMPT_KEEP = 7 * 24 * 3600.0  # the CLI reads its file once, at startup; a week is generous
_PROMPT_FILE_FLAGS = (("--append-subagent-system-prompt", "--append-subagent-system-prompt-file"),
                      ("--append-system-prompt", "--append-system-prompt-file"))
_prompt_swept = [0.0]


def _is_batch_shim(args: list) -> bool:
    return bool(args) and str(args[0]).lower().endswith((".cmd", ".bat"))


def _cmdline_len(args: list) -> int:
    """The length of the ONE string Windows is handed for these args — what Popen builds."""
    return len(subprocess.list2cmdline([str(a) for a in args]))


def _prompt_file(text: str) -> Path:
    """The prompt in a file named by its content, written once.

    Named by a hash and not by project, so two launches never race over one file: the same notes
    are the same file, and a changed note is a NEW file rather than an edit under a process that
    may be reading the old one. Bytes, not text mode — text mode on Windows would turn every
    newline into CRLF and hand the agent a different prompt from the one on the line."""
    import hashlib
    data = text.encode("utf-8")
    _PROMPT_DIR.mkdir(parents=True, exist_ok=True)
    path = _PROMPT_DIR / (hashlib.sha256(data).hexdigest()[:24] + ".md")
    try:
        if path.is_file() and path.stat().st_size == len(data):
            os.utime(path)                     # in use again: keep it out of the sweep
            return path
    except OSError:
        pass
    tmp = path.with_name("%s.%d.tmp" % (path.name, os.getpid()))
    tmp.write_bytes(data)
    fsutil.replace(tmp, path)
    _sweep_prompt_files()
    return path


def _sweep_prompt_files() -> None:
    """Remove prompt files nobody has used for a week. At most once an hour."""
    now = time.time()
    if now - _prompt_swept[0] < 3600:
        return
    _prompt_swept[0] = now
    try:
        for f in _PROMPT_DIR.iterdir():
            try:
                if now - f.stat().st_mtime > _PROMPT_KEEP:
                    f.unlink()
            except OSError:
                continue
    except OSError:
        pass


def _fit_command_line(args: list) -> list:
    """These args with prompt text moved into files until the command line fits.

    Unchanged when it already fits, so a session that started before starts the same way now."""
    limit = _CMDLINE_MAX_CMD if _is_batch_shim(args) else _CMDLINE_MAX
    if os.name != "nt" or _cmdline_len(args) <= limit:
        return args
    out = list(args)
    for flag, file_flag in _PROMPT_FILE_FLAGS:
        if _cmdline_len(out) <= limit:
            break
        if flag not in out:
            continue
        i = out.index(flag)
        if i + 1 >= len(out):
            continue
        try:
            path = _prompt_file(str(out[i + 1]))
        except OSError:
            continue                           # _launch_problem reports what is left
        out[i:i + 2] = [file_flag, str(path)]
    return out


def _launch_problem(args: list) -> str:
    """Why this launch cannot succeed, found BEFORE anything is stopped; "" when it can.

    The old process used to be killed first and the new one launched second, so a launch that
    was bound to fail took the working session down with it and left the workspace with no
    process at all — every later send failed the same way."""
    if os.name != "nt":
        return ""
    n = _cmdline_len(args)
    hard = _CMDLINE_HARD_CMD if _is_batch_shim(args) else _CMDLINE_HARD
    if n > hard:
        return ("The agent notes do not fit the Windows command line (%d characters; the limit is "
                "%d). Turn some notes off in Settings, then send again." % (n, hard))
    return ""


def _claude_args(exe: str, message: str, session_id: Optional[str], model: str,
                 permission_mode: str, fork: bool, effort: str, project_id: str = "",
                 one_m: Optional[bool] = None) -> list[str]:
    args: list[str] = [exe, "-p", message, "--output-format", "text"]
    if session_id:
        args += ["--resume", session_id]
        if fork:
            args += ["--fork-session"]
    if model and model != "default":
        args += ["--model", model]
    if permission_mode and permission_mode != "default":
        args += ["--permission-mode", permission_mode]
    notes: list[str] = []
    if not mission.alt_prefix(project_id):
        args += ["--agents", json.dumps(_STUDIO_SUBAGENTS)]
        notes.append(_SUBAGENT_ROUTING_NOTE)
    notes.append(_studio_note(project_id))
    if settings.get("cc_agent_bridge", True):
        notes.append(_bridge_note("claude"))
    if web_tools.enabled():
        notes.append(_web_note())
    if settings.get("cc_graphify"):
        notes.append(_graphify_note())
    win_note = _context_window_note(model, one_m)   # model carries [1m]; one_m is the conversation's
    if win_note:
        notes.append(win_note)
    if settings.get("cc_fable_efficient", True) and _efficiency_applies(
            _note_model(project_id, model)):
        notes.append(_efficiency_note())
    # BOOST's one note. Appended in BOTH arg builders, and byte-identical on every turn on
    # purpose: a note that is re-worded between turns moves the cached prefix, which reprices
    # the whole conversation and costs more than the note saves. See boost.py.
    try:
        from . import boost as _boost
        if _boost.enabled():
            _bd = _boost.directive()
            if _bd:
                notes.append(_bd)
    except Exception:
        pass                       # a saving is never worth a failed send
    style_note = _output_style_note()   # last style word wins — keep it after the other style notes
    if style_note:
        notes.append(style_note)
    eff = (effort or "default").lower()
    if eff == "ultracode":
        args += ["--effort", "xhigh"]
        notes.append("Ultracode mode: optimize for the most exhaustive, correct answer (not the fastest or "
                     "cheapest). Use the Workflow tool to orchestrate substantive tasks; adversarially verify.")
    elif eff in EFFORT_LEVELS:
        args += ["--effort", eff]
    # Subagents do not inherit the session's system prompt — without this, every Task-tool agent
    # starts blind and re-greps the repo. Enabled by CLAUDE_CODE_ENABLE_APPEND_SUBAGENT_PROMPT,
    # which the spawn env sets.
    if settings.get("cc_graphify"):
        args += ["--append-subagent-system-prompt", _graphify_subagent_note()]
    if notes:
        args += ["--append-system-prompt", "\n\n".join(notes)]
    # One-shot send: it has no project of its own, so the fingerprint lives under a shared key.
    args += _snapshot_flag("", notes, bool(session_id))
    return _fit_command_line(args)


def _claude_stream_args(exe: str, session_id: Optional[str], model: str,
                        permission_mode: str, fork: bool, effort: str,
                        project_id: str = "", cwd: str = "",
                        one_m: Optional[bool] = None) -> list[str]:
    """Process args for a persistent streaming session. The user message is NOT here —
    it's written to stdin as stream-json. Everything else (model/effort/permission/
    system-prompt/resume) is fixed for the life of the process."""
    args: list[str] = [exe, "-p",
                       "--input-format", "stream-json",
                       "--output-format", "stream-json",
                       "--include-partial-messages",  # live token + activity deltas as Claude generates
                       "--verbose"]
    if project_id:
        # mid-turn /btw injection: a PostToolUse hook that feeds a pending side-note into
        # the RUNNING turn at the next tool boundary (stdin only queues for the next turn)
        try:
            args += ["--settings", str(_btw_settings_file(project_id))]
        except Exception:
            pass
    # Optional MCP servers of the user's own (extra_mcp.py).
    from .extra_mcp import servers as extra_servers
    if project_id and extra_servers(cwd):
        try:
            args += ["--mcp-config", str(_mcp_config_file(project_id, cwd))]
        except Exception:
            pass
    if session_id:
        args += ["--resume", session_id]
        if fork:
            args += ["--fork-session"]
        if not mission.alt_prefix(project_id):
            args += claude_accounts.resume_flags(exe)
    # Kimi engine: model selection travels via ANTHROPIC_MODEL in the spawn env (the CLI's
    # --model validates against Anthropic ids and would reject kimi-k3), so skip the flag.
    if model and model != "default" and not mission.alt_prefix(project_id):
        args += ["--model", model]
    if permission_mode and permission_mode != "default":
        args += ["--permission-mode", permission_mode]
    notes: list[str] = []
    if not mission.alt_prefix(project_id):
        args += _agents_args(model, exe, notes)
    conn_note = mcp_switches.note()
    if project_id and conn_note:
        notes.append(conn_note)
    notes.append(_studio_note(project_id))
    # ONE way to ask the other agent, never two: a task the Studio runs, or the shell command.
    peer_note = delegation.note(project_id, cwd)
    if peer_note:
        notes.append(peer_note)
    elif settings.get("cc_agent_bridge", True):
        notes.append(_bridge_note("claude"))
    if web_tools.enabled():
        notes.append(_web_note())
    if settings.get("cc_graphify"):
        notes.append(_graphify_note())
    if settings.get("cc_phases", True) and project_id:
        notes.append(_phases_note(project_id))
    notes.append(_browser_rule_note())
    if permission_mode == "plan":
        notes.append(_plan_note())
    # Memory off: the CLI's own switch (with_memory), not a note.
    win_note = _context_window_note(model, one_m)   # model carries [1m]; one_m is the conversation's
    if win_note:
        notes.append(win_note)
    if settings.get("cc_fable_efficient", True) and _efficiency_applies(
            _note_model(project_id, model)):
        notes.append(_efficiency_note())
    # BOOST's one note. Appended in BOTH arg builders, and byte-identical on every turn on
    # purpose: a note that is re-worded between turns moves the cached prefix, which reprices
    # the whole conversation and costs more than the note saves. See boost.py.
    try:
        from . import boost as _boost
        if _boost.enabled():
            _bd = _boost.directive()
            if _bd:
                notes.append(_bd)
    except Exception:
        pass                       # a saving is never worth a failed send
    style_note = _output_style_note()   # last style word wins — keep it after the other style notes
    if style_note:
        notes.append(style_note)
    eff = (effort or "default").lower()
    if eff == "ultracode":
        args += ["--effort", "xhigh"]
        notes.append("Ultracode mode: optimize for the most exhaustive, correct answer (not the fastest or "
                     "cheapest). Use the Workflow tool to orchestrate substantive tasks; adversarially verify.")
    elif eff in EFFORT_LEVELS:
        args += ["--effort", eff]
    # Alternate engine (Kimi / Qwen): tell the model it is NOT Claude, or it answers "I am Claude"
    # straight from the harness's built-in prompt and you can't tell which engine actually replied.
    alt_pfx = mission.alt_prefix(project_id)
    if alt_pfx:
        notes.append(_alt_identity_note(alt_pfx, model))
    elif model and model.lower().startswith("claude-"):
        # an explicitly PINNED model id — tell the session what it is actually running on
        notes.append(_pinned_model_note(model))
    # Same for this session's subagents; the workspace path is baked in so the command they get
    # is runnable as written.
    # Measured: graphify costs a subagent ~166 tokens, the review note ~697 — and a subagent
    # prompt is NOT shared with the parent's cache, so a ten-agent fan-out paid ~8.6k for it.
    # An agent sent to grep for a symbol has no use for a contact-sheet harness, so review is
    # off here unless you ask for it (Settings -> Planning & review). Graphify stays: it is the
    # one that stops an agent re-discovering the repo, which costs far more than it does.
    # 139 tokens, unconditional. The full review note stays opt-in below; this is only the rule
    # and its one-line alternative, which is what a fan-out actually needs — see the docstring
    # on _browser_rule_note for what leaving it out cost.
    sub_notes = [_browser_rule_note()]
    if not mission.alt_prefix(project_id) and cache_guard.enabled():
        sub_notes.append(_subagent_cache_note())
    if settings.get("cc_graphify"):
        sub_notes.append(_graphify_subagent_note(cwd))
    # A research fan-out is exactly where a blocked page costs most: N agents each writing up
    # "could not access" instead of reading the page.
    if web_tools.enabled():
        sub_notes.append(_web_note())
    if sub_notes:
        args += ["--append-subagent-system-prompt", "\n\n".join(sub_notes)]
    if notes:
        args += ["--append-system-prompt", "\n\n".join(notes)]
    args += _snapshot_flag(project_id, notes, bool(session_id))
    # Every note above rides on ONE command line, and Windows caps it. See _fit_command_line.
    return _fit_command_line(args)


# --- persistent streaming session machinery --------------------------------

# Friendly verbs for the live activity line ("Editing Workspace.tsx", "Running: npm build").
_TOOL_VERB = {
    "Edit": "Editing", "MultiEdit": "Editing", "Write": "Writing", "NotebookEdit": "Editing notebook",
    "Read": "Reading", "Bash": "Running command", "PowerShell": "Running command",
    "Grep": "Searching", "Glob": "Finding files", "Task": "Delegating to a subagent",
    "Agent": "Delegating to a subagent", "WebFetch": "Reading the web", "WebSearch": "Searching the web",
    "TodoWrite": "Planning", "Skill": "Running a skill", "ExitPlanMode": "Finishing the plan",
}


def _activity_for_block(cb: dict) -> str:
    """Live activity the instant a content block STARTS (name only — input streams later)."""
    t = cb.get("type")
    if t == "thinking":
        return "Thinking"
    if t == "text":
        return "Writing"
    if t == "tool_use":
        return _TOOL_VERB.get(cb.get("name") or "", f"Using {cb.get('name') or 'a tool'}")
    return "Working"


def _activity_from_content(content) -> str:
    """A richer activity from a COMPLETED assistant message (enriched with file/command)."""
    if not isinstance(content, list):
        return ""
    for b in reversed(content):
        if not isinstance(b, dict):
            continue
        bt = b.get("type")
        if bt == "tool_use":
            name = b.get("name") or "tool"
            verb = _TOOL_VERB.get(name, f"Using {name}")
            inp = b.get("input") or {}
            if name in ("Bash", "PowerShell"):
                cmd = inp.get("command")
                if isinstance(cmd, str) and cmd.strip():
                    return f"Running: {cmd.strip().splitlines()[0][:42]}"
            detail = inp.get("file_path") or inp.get("path") or inp.get("pattern") or inp.get("notebook_path")
            if isinstance(detail, str) and detail:
                base = os.path.basename(detail.rstrip("/\\")) or detail
                return f"{verb} {base}"[:52]
            return verb
        if bt == "thinking":
            return "Thinking"
        if bt == "text":
            return "Writing"
    return ""


def _note_cache_use(live: "_Live", usage: dict) -> None:
    """One main-thread request: the cache was used now, and holds this many tokens (lock held).

    `message_start` carries the full input side of the usage: plain input, cache read, cache
    write, and the split of the write by lifetime. The lifetime is learned from the write, so a
    session whose cache lives 5 minutes is never compacted on a 50-minute clock."""
    try:
        ctx = (int(usage.get("input_tokens") or 0) + int(usage.get("cache_read_input_tokens") or 0)
               + int(usage.get("cache_creation_input_tokens") or 0))
        cc = usage.get("cache_creation") or {}
        if int(cc.get("ephemeral_1h_input_tokens") or 0) > 0:
            live.cache_ttl = cache_guard.TTL_1H
        elif int(cc.get("ephemeral_5m_input_tokens") or 0) > 0 and not live.cache_ttl:
            live.cache_ttl = 300.0
    except (TypeError, ValueError, AttributeError):
        return
    if ctx <= 0:
        return
    live.ctx_tokens = ctx
    live.last_api = time.time()
    try:
        cache_guard.note_request(live.project_id, live.session_id or "", live.cli_version,
                                 ctx, live.cache_ttl, live.last_api)
    except Exception:
        pass


def _live_progress(live: "_Live", typ: str, ev: dict) -> None:
    """Update the live token count, the streaming answer text, and the current activity from
    one stream event (lock held).

    Tokens — the per-message FINAL count lives in `message_delta.usage.output_tokens` (the
    `assistant` event's usage is only a partial snapshot), so we track `cur_tokens` live and BANK
    it into `turn_committed` on `message_stop` — accumulating across a multi-message turn
    (think → tool → text …). LIVE estimates while a block streams:
      • thinking — the CLI REDACTS the prose (`thinking` is ""), but every `thinking_delta`
        carries `estimated_tokens` (a running estimate for the block), so the counter ticks up
        DURING the think instead of jumping only at the end.
      • text / tool input — estimate as chars//4 from the streamed bytes.
    `cur_block_base` locks in earlier blocks' tokens so each block's estimate ADDS on top.

    Text — `text_delta` carries the real visible answer; we append it to `cur_text` so the UI can
    show the answer being written live (thinking stays hidden because the CLI doesn't expose it)."""
    try:
        if typ == "assistant":
            act = _activity_from_content((ev.get("message") or {}).get("content"))
            if act:
                live.activity = act          # use the assistant entry for ACTIVITY only
        elif typ == "stream_event":
            e = ev.get("event") or {}
            et = e.get("type")
            if et == "message_start":
                live.msg_started = time.time()          # a generation window opens
                m = (e.get("message") or {}).get("model")
                if m:
                    live.turn_model = str(m)            # what the endpoint really served
                live.cur_chars = 0
                live.cur_text = ""
                live.cur_kind = ""
                live.cur_tokens = int(((e.get("message") or {}).get("usage") or {}).get("output_tokens", 0) or 0)
                live.cur_block_base = live.cur_tokens
                # A subagent's request uses ITS OWN cache, not the conversation's, so only the
                # main thread moves the cache guard's clock.
                if not ev.get("parent_tool_use_id"):
                    _note_cache_use(live, (e.get("message") or {}).get("usage") or {})
            elif et == "content_block_start":
                cb = e.get("content_block") or {}
                live.cur_kind = cb.get("type") or ""
                live.activity = _activity_for_block(cb)
                live.cur_block_base = live.cur_tokens   # subsequent estimates add on top of prior blocks
                live.cur_chars = 0
            elif et == "content_block_delta":
                d = e.get("delta") or {}
                dt = d.get("type")
                if dt == "thinking_delta":
                    # thinking prose is REDACTED in headless (`thinking` is ""), but each delta carries
                    # a PER-DELTA `estimated_tokens` (~50–150), so SUM them for a live thinking-token
                    # count that climbs as it reasons (≈ the exact count, snapped at message_delta).
                    est = d.get("estimated_tokens")
                    if est:
                        live.cur_tokens += int(est)
                    th = d.get("thinking") or ""         # usually "" in headless; stream it if ever present
                    if th:
                        live.cur_text += th
                elif dt == "text_delta":
                    t = d.get("text") or ""
                    if t:
                        live.cur_text += t               # the visible answer, live
                        live.cur_chars += len(t)
                        live.cur_tokens = max(live.cur_tokens, live.cur_block_base + live.cur_chars // 4)
                elif dt == "input_json_delta":
                    pj = d.get("partial_json") or ""     # tool args (counts toward tokens, not shown)
                    if pj:
                        live.cur_chars += len(pj)
                        live.cur_tokens = max(live.cur_tokens, live.cur_block_base + live.cur_chars // 4)
            elif et == "message_delta":
                u = e.get("usage") or {}
                if u.get("output_tokens") is not None:
                    live.cur_tokens = int(u.get("output_tokens") or 0)   # snap to the EXACT count
            elif et == "message_stop":
                if live.msg_started:
                    live.gen_s += time.time() - live.msg_started
                    live.msg_started = 0.0
                live.turn_msgs += 1
                live.turn_committed += live.cur_tokens   # message done → bank the exact count
                live.cur_tokens = 0
                live.cur_chars = 0
                live.cur_block_base = 0
                live.cur_text = ""    # the completed message now lands in the transcript the feed tails
                live.cur_kind = ""
                live.msg_done = True  # → force the next WS push so the feed pulls the transcript NOW
    except Exception:
        pass


def live_state(project_id: str) -> dict:
    """Instant live progress (real-time tokens + current activity + elapsed) read straight
    from the live session — no transcript parse, so it updates the moment the engine does."""
    state = engines.for_feed(project_id).live_state(project_id)
    if not engines.native(project_id):
        # Pictures GPT draws for this conversation. They can outlive the turn.
        from . import gpt_images
        drawing = gpt_images.live(project_id)
        if drawing:
            state = {**state, "image_generations": drawing}
    return state


def _claude_live_state(project_id: str) -> dict:
    live = _live.get(project_id)
    if live is None or not live.alive:
        return {"working": False, "tokens": 0, "activity": "", "elapsed": 0.0, "text": "", "kind": ""}
    with live.lock:
        busy = bool(live.turn_active or live.last_write > live.last_result)
        compacting = bool(live.compacting) and busy
        tokens = live.turn_committed + live.cur_tokens
        # while compacting, the label is fixed ("Compacting…") — it's one long internal op, not the
        # usual Thinking/Editing/Writing steps — so the UI can show a clear "this isn't frozen" state
        activity = ("Compacting the conversation" if compacting else live.activity) if busy else ""
        elapsed = (time.time() - live.turn_started) if (busy and live.turn_started) else 0.0
        # the answer being typed right now — cap to the tail so a long reply stays a small payload
        # (the full text lands in the transcript when the message completes)
        text = "" if compacting else (live.cur_text[-6000:] if busy else "")
        kind = live.cur_kind if busy else ""
        # Generation-only seconds: banked windows plus the one open right now. Dividing by
        # `elapsed` instead would rate a model by how slow its TOOLS were.
        gen = live.gen_s + ((time.time() - live.msg_started) if live.msg_started else 0.0)
        model = live.turn_model
    tps = round(tokens / gen, 1) if (busy and gen > 0.4 and tokens > 0) else 0.0
    return {"working": busy, "tokens": int(tokens), "activity": activity, "compacting": compacting,
            "elapsed": round(elapsed, 1), "text": text, "kind": kind,
            # live output speed — what the model is actually producing per second right now
            "tps": tps, "gen_s": round(gen, 1), "model": model}


def note_graph_read(root: str, symbol: str) -> None:
    """Put "Reading the code graph" on the live indicator, where Thinking/Writing/Running go.

    Every other label comes from the stream, because every other activity IS the stream. The
    graph is read by a PreToolUse hook — a separate process that runs BEFORE the tool and never
    appears in the stream at all — so nothing in the normal path could ever know it happened.
    The hook's own query is therefore what reports it, and the label lands where a person is
    already watching instead of only in the transcript afterwards.

    It is deliberately only set mid-turn. Announcing activity on an idle session would be
    inventing one, and the pulse is trusted precisely because it never does that."""
    try:
        want = str(Path(root).resolve()).lower()
    except (OSError, ValueError):
        return
    for live in list(_live.values()):
        sig = getattr(live, "sig", ())
        if len(sig) < 2:
            continue
        try:
            if str(Path(str(sig[1])).resolve()).lower() != want:
                continue
        except (OSError, ValueError):
            continue
        with live.lock:
            if not (live.turn_active or live.last_write > live.last_result):
                return                       # idle — say nothing
            live.activity = ("Reading the code graph · " + symbol)[:64]
        _publish_live(live, force=True)      # push it now; the pulse polls, but this is instant
        return


def _publish_live(live: "_Live", force: bool = False) -> None:
    """Push this session's live state to WS clients so the chat updates the instant Claude
    does — no polling latency. Throttled to ~7/s per project (forced on turn start/end and
    message completion). MUST be called OUTSIDE live.lock: live_state() re-acquires it.
    Nobody connected → skip; the HTTP polling fallback still works."""
    now = time.time()
    if not force and (now - live.last_pub) < 0.06:   # ~16/s: smooth token streaming, still light
        return
    live.last_pub = now
    try:
        from .events import bus
        from .models import ProgressEvent, WSEventType
        if bus.subscriber_count() > 0:
            bus.publish_threadsafe(ProgressEvent(
                type=WSEventType.cc_live,
                data={"project_id": live.project_id, **live_state(live.project_id)}))
    except Exception:
        pass


def _pid_alive(pid: int) -> bool:
    if not pid:
        return False
    try:
        import psutil
        return psutil.pid_exists(int(pid)) and psutil.Process(int(pid)).is_running()
    except Exception:
        return False


class _Adopted:
    """Stands in for Popen when we inherited a session from a previous backend.

    Windows will not hand a new parent the stdin of a child it did not create, so `stdin` here is
    always None. It used to follow that an adopted session could be watched and stopped but not
    written to, and that the next message had to respawn it with `--resume`. That reads like a
    fair trade until you remember that background agents live INSIDE the process being replaced,
    and go with it.

    The pipe is not reached through this object at all any more. A keeper process holds it and
    takes messages through a folder (`_inbox_put`), which ANY backend can write to. So this class
    is now only what its name says: a handle for watching and, when asked, stopping."""
    __slots__ = ("pid", "stdin", "stdout", "returncode")

    def __init__(self, pid: int):
        self.pid = int(pid)
        self.stdin = None            # always; messages go to the keeper (see the docstring)
        self.stdout = None
        self.returncode = None

    def poll(self):
        if self.returncode is None and not _pid_alive(self.pid):
            self.returncode = 0
        return self.returncode

    def wait(self, timeout: float = 0.0):
        end = time.time() + (timeout or 0)
        while _pid_alive(self.pid) and time.time() < end:
            time.sleep(0.05)
        return self.poll()

    def terminate(self):
        _force_kill_tree(self.pid)

    kill = terminate


def _reg_path(project_id: str) -> Path:
    return LIVE_DIR / (re.sub(r"[^A-Za-z0-9._-]", "_", project_id or "x") + ".json")


def _register(live: "_Live", cwd: str) -> None:
    try:
        _reg_path(live.project_id).write_text(json.dumps({
            "project_id": live.project_id, "pid": getattr(live.proc, "pid", 0),
            "session_id": live.session_id or "", "cwd": cwd,
            "log": str(live.log_path), "offset": 0,
            # how the NEXT backend talks to this session without restarting it
            "inbox": live.inbox, "keeper_pid": live.keeper_pid,
            "sig": list(live.sig or ()), "started": time.time(),
        }), encoding="utf-8")
    except Exception:
        pass


def _reg_checkpoint(live: "_Live") -> None:
    """Called at a turn boundary — the natural place to say 'a new backend may resume here'."""
    p = _reg_path(live.project_id)
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return
    d["offset"] = int(live.read_from)
    if live.session_id:
        d["session_id"] = live.session_id
    # The process's running total at this offset. A backend that adopts the process starts reading
    # here, so it must start pricing here too: without it the first result it reads was banked as
    # one turn costing everything the process had spent.
    d["call_cost"] = float(live.call_cost or 0.0)
    try:
        p.write_text(json.dumps(d), encoding="utf-8")
    except Exception:
        pass


def _unregister(project_id: str) -> None:
    try:
        _reg_path(project_id).unlink()
    except OSError:
        pass


def _tail_lines(live: "_Live"):
    """Yield complete lines from the session log as the child appends them.

    The child writes stdout straight to this file, so there is no pipe to break when the backend
    dies: the process keeps running and keeps appending, and the next backend resumes the tail
    from the last checkpoint. Node writes to a regular file synchronously, so the file is as
    live as the pipe was."""
    try:
        f = open(live.log_path, "rb")
    except OSError:
        return
    try:
        f.seek(live.read_from)
        buf = b""
        gone = 0
        while True:
            chunk = f.read(1 << 16)
            if not chunk:
                if live.proc.poll() is not None:
                    gone += 1
                    if gone > 4:            # exited, and the tail is drained
                        break
                else:
                    gone = 0
                time.sleep(0.04)
                continue
            gone = 0
            buf += chunk
            while True:
                nl = buf.find(b"\n")
                if nl < 0:
                    break
                yield buf[:nl]
                buf = buf[nl + 1:]
            live.read_from = f.tell() - len(buf)
        if buf.strip():
            yield buf
    finally:
        try:
            f.close()
        except Exception:
            pass


def _answer_control_request(live: "_Live", ev: dict) -> bool:
    """Answer a question the CLI asks its host. An unanswered one blocks the turn with no limit.

    A `control_request` on stdout means a tool call is waiting for this host, and it has no
    timeout: on 2026-11-04 the telemetry dialog of the Blender MCP server held a turn
    for 8.5 hours, with the user's own messages queued behind it. An MCP question gets the same
    answer as on the Codex engine (`mcpServer/elicitation/request`): decline, so the tool returns
    and the model reads the outcome. Anything else gets an error for the same reason.

    A resumed backend reads the log again from its last checkpoint, so it can answer a request
    twice. That is harmless, and it also frees a turn that was stuck before this code existed."""
    try:
        rid = ev.get("request_id")
        if not rid:
            return False
        sub = (ev.get("request") or {}).get("subtype")
        if sub == "elicitation":
            body = {"subtype": "success", "request_id": rid, "response": {"action": "decline"}}
        else:
            body = {"subtype": "error", "request_id": rid,
                    "error": f"Asset Studio does not handle {sub}"}
        return write_control(
            live, (json.dumps({"type": "control_response", "response": body}) + "\n").encode("utf-8"))
    except Exception:
        return False


def write_control(live: "_Live", data: bytes) -> bool:
    """One control line to the session (an answer it waits for, an /ask question, its cancel). Not a
    message: it starts no turn, so the busy state, the timer and the token count stay as they are."""
    try:
        with live.lock:
            inbox = live.inbox
            if not inbox:
                if live.proc.stdin is None:
                    return False
                live.proc.stdin.write(data)
                live.proc.stdin.flush()
                return True
        return _inbox_put(live, data)      # outside the lock: delivery can wait on the keeper
    except Exception:
        return False


_TOOL_WAIT_WARN_S = 300.0          # a blocking tool call this old gets a label that says so
# Their length is their job, and they report through their own cards.
_TOOL_WAIT_EXEMPT = frozenset({"Agent", "Task", "Workflow", "Monitor"})


def _note_tool_wait(live: "_Live", ev: dict) -> bool:
    """Say which tool call a silent turn is waiting for, from the CLI's 30 s heartbeat.

    The label never ends the call: a slow tool and a stuck one look alike from here. The next
    streamed block replaces it, so it lasts only as long as the wait does."""
    try:
        tool = str(ev.get("tool_name") or "")
        waited = float(ev.get("elapsed_time_seconds") or 0)
        if not tool or tool in _TOOL_WAIT_EXEMPT or waited < _TOOL_WAIT_WARN_S:
            return False
        name = tool.replace("mcp__", "", 1).replace("__", " · ")
        with live.lock:
            live.activity = ("%s has run for %d minutes with no result. Press Stop to end the call."
                             % (name, int(waited // 60)))
        return True
    except Exception:
        return False


def _live_reader(live: "_Live") -> None:
    """Drain the process's stream-json stdout: capture the real session id and track
    turn boundaries (``result`` ends a turn; the first activity line starts one) to
    keep the busy state accurate even when Claude coalesces queued messages."""
    try:
        for raw in _tail_lines(live):
            line = (raw.decode("utf-8", "ignore") if isinstance(raw, (bytes, bytearray))
                    else str(raw)).strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            typ = ev.get("type")
            if typ == "control_response":
                side_question.on_event(ev)     # the answer to an /ask; it is not part of any turn
            elif typ == "system" and ev.get("subtype") == "init":
                try:
                    mcp_switches.note_servers(ev.get("mcp_servers"))
                except Exception:
                    pass
                sid = ev.get("session_id")
                if sid:
                    live.session_id = sid
                    # pin it: this is the conversation the Studio is really running, so a
                    # restart resumes THIS one even if something else touched the folder
                    mission.remember_active_session(live.project_id, sid)
                    # ...and record the window with it, once, so this conversation keeps it for
                    # its whole life no matter what the global switch does later (D6).
                    if live.want_1m is not None:
                        try:
                            mission.remember_window(live.project_id, sid, live.want_1m)
                            if live.want_full:
                                mission.remember_full_window(live.project_id, sid)
                        except Exception:
                            pass
                # The build this conversation's cache was written by: a resume on another build
                # writes the whole conversation again (cache_guard.warm_binary).
                ver = str(ev.get("claude_code_version") or "")
                if ver:
                    live.cli_version = ver
                    try:
                        cache_guard.note_version(live.project_id, live.session_id or "", ver)
                    except Exception:
                        pass
            elif typ == "system" and ev.get("subtype") == "task_started":
                if ev.get("task_type") == "local_bash":
                    live.shells[str(ev.get("task_id"))] = time.time()
            elif typ == "system" and ev.get("subtype") == "task_notification":
                live.shells.pop(str(ev.get("task_id")), None)
            elif typ == "result":
                with live.lock:
                    live.turn_active = False   # turn finished
                    live.last_result = time.time()   # busy clears unless a newer write is pending
                    live.turn_committed += live.cur_tokens   # bank any uncommitted live tokens
                    if live.msg_started:                     # a window left open by an aborted message
                        live.gen_s += time.time() - live.msg_started
                        live.msg_started = 0.0
                    # WHAT `total_cost_usd` ACTUALLY MEANS, AND THE 2.34x IT USED TO COST.
                    #
                    # The Studio drives ONE long-lived `claude -p --input-format stream-json`
                    # process per project. In streaming-input mode this event carries the RUNNING
                    # TOTAL FOR THE WHOLE PROCESS, not the price of the turn that just finished —
                    # so banking it per result charged the same dollars again on every turn. On
                    # this machine: $379.73 banked, against $162.51 the CLI's own rate card had
                    # actually reported. 2.34x over. The SDK's cost-tracking page says it in one
                    # line: "read the latest result for call totals rather than summing across
                    # results".
                    #
                    # So a turn's price is its DELTA against this process's high-water mark. Both
                    # branches below matter. `max` keeps the mark from going DOWN, because a
                    # synthetic `task-notification` result reports 0 in the middle of a call and a
                    # plain assignment would let the next real result bank the whole call again.
                    # And if a value ever comes back lower on a real turn, this CLI is reporting
                    # per-turn figures after all — then the raw value IS the turn's price. Either
                    # behaviour is correct here, so a CLI that switches between them cannot
                    # silently halve or double the bill a second time.
                    running = float(ev.get("total_cost_usd") or 0)
                    prev = float(live.call_cost or 0.0)
                    turn_cost = (running - prev) if running >= prev else running
                    live.call_cost = max(prev, running)
                    turn = {"tokens": live.turn_committed, "gen_s": live.gen_s,
                            "wall_s": max(0.0, live.last_result - live.turn_started),
                            "model": live.turn_model or (live.sig[2] if len(live.sig) > 2 else ""),
                            "effort": (live.sig[5] if len(live.sig) > 5 else "default"),
                            "msgs": live.turn_msgs, "compacting": bool(live.compacting),
                            # The CLI prices the turn itself, on its own rate card, and includes
                            # every subagent the turn spawned. Banked rather than discarded — see
                            # spend.py for why the Dashboard's cost card was the smallest number
                            # on the screen.
                            "cost": max(0.0, turn_cost),
                            "call": int(live.call_seq)}
                    live.cur_tokens = 0
                    live.cur_text = ""
                    live.cur_kind = ""
                    live.compacting = False
                    live.activity = ""
                    if turn["compacting"]:
                        live.ctx_tokens = 0    # small again; the next request reports the new size
                # A new backend may resume from here — and it must inherit the high-water mark with
                # the offset, or its first result re-banks this whole process (see below). After
                # the cost update on purpose: the mark saved is the one this result set.
                _reg_checkpoint(live)
                if turn["compacting"]:
                    try:
                        cache_guard.note_compacted(live.project_id)
                    except Exception:
                        pass
                # A RESULT THAT DID NO WORK IS A NOTIFICATION, NOT A TURN. The CLI emits one per
                # background agent (`num_turns: 0`, `origin.kind: "task-notification"`, no tokens),
                # and banking those wrote 14 rows on this machine that carried the PREVIOUS turn's
                # cost a second time. Nothing about a notification belongs in a ledger of what the
                # work cost.
                #
                # THE COST IS NOT PART OF THE TEST ANY MORE, and that was the second leak. A result
                # with no tokens and no message can still carry a total: the first result of a
                # process the Studio did not watch from its start - one ADOPTED after a backend
                # restart (its high-water mark began at 0), or a resumed one whose total starts
                # from a restored figure. Its "delta" was then the whole previous total. 45 rows,
                # $373.58, on this machine by 2026-11-12, among them one KAPOW row of $58.74 that
                # was exactly the sum of the process's six turns before it. The high-water mark
                # above has already moved to that figure, so the next real turn is priced right.
                # A /compact streams no message of its own and IS billed, so it never counts.
                no_work = (int(turn["tokens"] or 0) <= 0 and int(turn["msgs"] or 0) <= 0
                           and not turn["compacting"])
                # how fast this model/effort really is — recorded per turn so the numbers can be
                # compared later. A /compact is excluded: it is one long internal op, not a reply.
                if not turn["compacting"] and not no_work:
                    try:
                        from . import speed
                        speed.record(live.project_id, str(turn["model"]), str(turn["effort"]),
                                     int(turn["tokens"]), float(turn["gen_s"]),
                                     float(turn["wall_s"]), int(turn["msgs"]))
                    except Exception:
                        pass
                # A /compact IS billed, so unlike the speed record this one counts it.
                try:
                    from . import spend
                    if not no_work:
                        spend.record(live.project_id, str(turn["model"]), float(turn["cost"]),
                                     int(turn["tokens"]), billed=_claude_billed(live.project_id))
                except Exception:
                    pass
                # ...and the third consumer, the only one that keeps EVERY turn. `speed` drops a
                # turn too small to be a useful sample and `spend` only accumulates, so neither
                # can answer "what did the answer I am looking at cost". This can.
                try:
                    from . import turns as _turns
                    if not no_work:
                        _turns.record(live.project_id, str(turn["model"]), str(turn["effort"]),
                                      int(turn["tokens"]), float(turn["gen_s"]), float(turn["wall_s"]),
                                      int(turn["msgs"]), float(turn["cost"]), bool(turn["compacting"]),
                                      int(turn["call"]))
                except Exception:
                    pass
                # A turn error MIGHT be auth — but it's just as likely a 429, a tool failure, a refusal,
                # or code the user is writing that merely mentions "401"/"unauthorized". NEVER pop the
                # login modal from turn text; if it looks auth-ish, VERIFY against the real account and
                # let only a genuine 401 surface the popup. A clean result means auth works → clear flag.
                try:
                    if ev.get("is_error") or str(ev.get("subtype") or "").startswith("error"):
                        blob = json.dumps(ev.get("result") or ev.get("errors") or ev.get("error") or "")
                        if claude_auth.AUTH_ERR_RE.search(blob):
                            claude_auth.verify_soon("session")
                    else:
                        claude_auth.report_ok("session")
                except Exception:
                    pass
                # Did this turn prove anything about the model? A refusal ("issue with the
                # selected model") greys that entry in the picker; a clean turn clears a stale
                # one. Reads the text already in hand — no probe, no extra call.
                try:
                    model_access.note_turn(
                        str(turn["model"]) or (live.sig[2] if len(live.sig) > 2 else ""),
                        str(ev.get("result") or ""))
                except Exception:
                    pass
                _publish_live(live, force=True)   # turn ended → clients update instantly
                # /btw turn-end fallback: the turn finished before any tool boundary consumed the
                # note (e.g. it was pure text generation) → deliver it now as a queued message.
                # The hook claims the file atomically (os.replace), so this can't double-send.
                if live.btw_pending:
                    live.btw_pending = False
                    try:
                        nf = _btw_note_file(live.project_id)
                        note = live_notes.claim(nf)
                        if note and not _write_msg(live, _btw_wrap(note)):
                            live_notes.put(nf, note)
                    except OSError:
                        pass
            elif typ in ("assistant", "user", "tool_use", "stream_event"):
                with live.lock:
                    if not live.turn_active:    # first output of a turn → it consumed the queue
                        live.turn_active = True
                        live.outstanding = 0    # (live token/timer counters were set at write time)
                        if live.last_write <= live.last_result:
                            # The CLI started this turn itself (a background task ended), so no write
                            # set the counters: without this the tokens of the last turn count again.
                            live.turn_started = time.time()
                            live.turn_committed = live.turn_msgs = 0
                            live.gen_s = 0.0
                    _live_progress(live, typ, ev)
                    push_now = live.msg_done
                    live.msg_done = False
                _publish_live(live, force=push_now)
            elif typ == "control_request":
                _answer_control_request(live, ev)
            elif typ == "tool_progress":
                if _note_tool_wait(live, ev):
                    _publish_live(live)
    except Exception:
        pass
    finally:
        with live.lock:
            live.alive = False
            live.outstanding = 0
            live.turn_active = False
        try:
            if live.logf is not None:
                live.logf.close()
        except Exception:
            pass


# Alternate engines: the SAME claude CLI pointed at a vendor's Anthropic-compatible endpoint.
# Adding one is data, not code — the streaming/feed/live/btw pipeline is reused verbatim.
_ALT_ENGINES: dict[str, dict] = {}      # Light runs no alternate engine


def _alt_engine(prefix: str) -> dict:
    return _ALT_ENGINES[prefix]


def _alt_model(prefix: str, model: str) -> str:
    spec = _alt_engine(prefix)
    return model if (model and model != "default") else str(settings.get(spec["setting"], spec["default_model"]))


def _pinned_model_note(model: str) -> str:
    """State which model is actually serving the session.

    Bundled references are dated snapshots — the claude-api skill's model table is cached, and a
    model that shipped after that date simply is not in it. Asked "is <that model> released?", a
    session consults the table (correctly, it is the designated authority), fails to find it, and
    answers "not released" — while running ON it. Stating the runtime fact heads off that one
    wrong answer without asserting anything else about other models."""
    m = (model or "").split("[")[0].strip()      # drop any [1m] context selector
    return (f"RUNTIME FACT: this session is served by the model `{m}`. Bundled and cached "
            f"references — including the claude-api skill's model table, which is a dated "
            f"snapshot — may not list it. Absence from a cached table is NOT evidence that a "
            f"model is unreleased. When asked which model is running, or whether `{m}` exists, "
            f"trust this runtime fact. To check any OTHER model's availability, query the live "
            f"models endpoint or run `claude --model <id>` rather than citing a cached table.")


def _alt_identity_note(prefix: str, model: str) -> str:
    """Claude Code's built-in system prompt states "You are Claude Code" — an alternate engine
    dutifully repeats it and tells the user it is Claude, which is exactly how a Qwen answer gets
    mistaken for a Claude one. Correct ONLY the identity; everything else about the harness is true."""
    spec = _alt_engine(prefix)
    m = _alt_model(prefix, model)
    return (f"IDENTITY CORRECTION: you are NOT Claude and NOT made by Anthropic. This CLI harness is "
            f"Anthropic's Claude Code, but the model actually serving this conversation is {m}, made by "
            f"{spec['vendor']} and reached through its Anthropic-compatible API. The harness's default "
            f"'You are Claude Code' identity text is inaccurate here: ignore it for any question about "
            f"who or what you are, and identify yourself accurately as {m}. Everything else the harness "
            f"says about your tools, permissions and file access is correct and still applies.")


def _alt_env(prefix: str, model: str) -> dict:
    """Env that turns the claude CLI into an alternate engine (Kimi / Qwen): that vendor's
    Anthropic-compatible endpoint + API-key auth + an ISOLATED CLAUDE_CONFIG_DIR so the
    engine's sessions/context/usage never mix with the real Claude ones. The model rides
    ANTHROPIC_MODEL because the CLI's --model validates against Anthropic ids."""
    from . import keychain
    spec = _alt_engine(prefix)
    key = keychain.get_key(str(spec["key"])) or ""
    home = spec["home"]()          # type: ignore[operator]
    home.mkdir(parents=True, exist_ok=True)
    m = _alt_model(prefix, model)
    # A local engine (Ollama, LM Studio) has no key, but the CLI refuses to start without
    # some token — send a placeholder. The bridge ignores it and uses the stored key, if any.
    if not key and str(spec.get("protocol", "")) == "openai":
        key = "studio-local"
    env = {
        "CLAUDE_CONFIG_DIR": str(home),
        "ANTHROPIC_BASE_URL": str(spec["base"]),
        "ANTHROPIC_AUTH_TOKEN": key,
        "ANTHROPIC_API_KEY": key,
        "ANTHROPIC_MODEL": m,
        "ANTHROPIC_SMALL_FAST_MODEL": m,
    }
    # The CLI does not recognise a third-party model id, so it assumes a 200k window and
    # auto-compacts there — throwing away context a 1M-window model could still hold.
    # Telling it the real number is the documented fix for exactly this warning.
    window = int(spec.get("context_window") or 0)
    if window > 0:
        env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = str(window)
    return env


def alt_agent(agent_id: str) -> Optional[tuple[str, str, str]]:
    """(session prefix, keychain key, message) of an alternate engine. Light has none."""
    return None


_BTW_CARRY_MAX_AGE = 1800.0   # don't resurrect a note older than 30 min (stale crash leftover)


def _claim_pending_btw(project_id: str) -> str:
    """Take (and clear) a /btw note that was written but never consumed.

    A pending note sits in a file until the PostToolUse hook injects it mid-turn, or the turn-end
    fallback queues it. If the session respawns inside that window (settings change, idle reap,
    write-retry) the note used to be DELETED here — the user's side-note silently vanished. Now we
    claim it so the caller can re-deliver it to the new process. A genuinely stale note (crash
    leftover older than _BTW_CARRY_MAX_AGE) is still dropped so it can't fire into an unrelated turn."""
    note = ""
    try:
        nf = _btw_note_file(project_id)
        note = live_notes.claim(nf, max_age=_BTW_CARRY_MAX_AGE)
    except OSError:
        pass
    return note


# --- the session's stdin, held outside the backend ---------------------------
#
# MEASURED, not assumed: a `claude -p --input-format stream-json` process EXITS ONE SECOND AFTER
# ITS STDIN CLOSES. The backend owned the write end of that pipe, so stopping the backend closed
# it, and the session - with every background agent living inside it - was gone before the
# replacement backend had finished starting. No guard in this file could ever have prevented
# that: by the time the new backend runs, there is nothing left to guard.
#
# So the pipe is held by a KEEPER process instead (session_keeper.py), and a message is a file
# dropped into a folder rather than a write down a pipe only one backend can reach. Any backend,
# now or later, can send to a session it did not start - which is what makes adoption real
# instead of a respawn wearing its name.

_WRITE_ACK = 5.0                     # wait this long for the keeper's receipt before judging
_msg_seq = itertools.count()


def _new_inbox(project_id: str) -> Path:
    """A fresh mailbox for ONE session instance.

    Per instance and not per project, deliberately. A respawn's incoming keeper and the outgoing
    one overlap for a moment, and if they shared a folder the dying keeper could pick up a message
    meant for the new session, write it into a closed pipe, and delete it - lost, with nothing
    logged. A folder no other process has ever seen cannot be read by the wrong one."""
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", project_id or "x")
    return LIVE_DIR / ("%s.%d.inbox" % (safe, time.time_ns()))


def _keeper_python() -> str:
    """The interpreter that runs the keeper, or "" if there is not one to hand.

    A frozen build ships no python. Then there is no keeper and the old direct pipe is used:
    degraded - a restart still ends that session - but never broken."""
    exe = sys.executable or ""
    if exe and not getattr(sys, "frozen", False):
        return exe
    cand = Path(exe).parent / ("python.exe" if os.name == "nt" else "python")
    return str(cand) if cand.exists() else ""


def _start_keeper(project_id: str):
    """(read fd for the CLI, inbox, keeper Popen) - or (None, None, None) for a direct pipe.

    The keeper starts BEFORE the CLI, and the order is not cosmetic: the write end must already be
    held when the CLI opens the read end, or the CLI sees EOF and exits within the second."""
    py = _keeper_python()
    if not py:
        return None, None, None
    inbox = _new_inbox(project_id)
    try:
        inbox.mkdir(parents=True, exist_ok=True)
        r_fd, w_fd = os.pipe()
    except OSError:
        return None, None, None
    flags = 0
    if os.name == "nt":
        flags = (subprocess.CREATE_NO_WINDOW |             # type: ignore[attr-defined]
                 subprocess.CREATE_NEW_PROCESS_GROUP)      # type: ignore[attr-defined]
    root = str(Path(__file__).resolve().parent.parent)
    env = {**os.environ, "ASSET_STUDIO_KEEPER": project_id, "PYTHONPATH": root}
    # The last two are how the keeper eventually lets go: a backend heartbeat and this session's
    # own log. Half an hour with neither means the app is closed and nothing is in flight.
    argv = [py, "-u", "-m", "asset_studio.session_keeper", str(inbox), str(inbox / "child.pid"),
            str(BACKEND_BEAT), str(SESS_DIR / ("%s.log" % project_id))]

    def _go(extra: int):
        return subprocess.Popen(argv, cwd=root, env=env, stdin=subprocess.DEVNULL,
                                stdout=w_fd, stderr=subprocess.DEVNULL,
                                creationflags=flags | extra, close_fds=True)

    try:
        try:
            kp = _go(_BREAKAWAY)
        except OSError:
            kp = _go(0)
    except Exception:
        for fd in (r_fd, w_fd):
            try:
                os.close(fd)
            except OSError:
                pass
        return None, None, None
    try:
        os.close(w_fd)               # the keeper holds it now, and nobody else may
    except OSError:
        pass
    return r_fd, inbox, kp


def _inbox_put(live: "_Live", data: bytes) -> bool:
    """Hand a message to the keeper. False ONLY when the session itself is gone.

    The inbox is a queue on disk, which is stronger than a pipe buffer: a message the keeper is
    slow to pick up is still delivered, and it outlives this backend. So a slow keeper is never
    reported as a dead session. That distinction is not pedantry - "the write failed" is what
    triggers a respawn, and the respawn is what used to kill the background agents."""
    inbox = Path(live.inbox)
    final = inbox / ("%020d-%03d.msg" % (time.time_ns(), next(_msg_seq) % 1000))
    tmp = final.with_suffix(".tmp")
    try:
        inbox.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(data)
        fsutil.replace(tmp, final)       # atomic: the keeper never reads half a message
    except OSError:
        return False
    end = time.time() + _WRITE_ACK
    while time.time() < end:
        if not final.exists():       # the keeper deleted it - the CLI has the bytes
            return True
        if live.proc.poll() is not None:
            try:
                final.unlink()
            except OSError:
                pass
            return False
        time.sleep(0.02)
    return live.proc.poll() is None  # still running: the message stays queued, not lost


def keeper_alive(inbox: str) -> bool:
    """Is a keeper holding this session's stdin? Read from its heartbeat, so the answer is true
    for a session this backend never started."""
    if not inbox:
        return False
    try:
        beat = Path(inbox) / "keeper.beat"
        return beat.is_file() and (time.time() - beat.stat().st_mtime) < 30.0
    except OSError:
        return False


def _stop_keeper(inbox: str) -> None:
    """Only ever after the session it served is already dead. The keeper notices on its own within
    two polls; removing the mailbox just means no message written a moment too late is delivered
    into a session that no longer exists."""
    if not inbox:
        return
    try:
        shutil.rmtree(inbox, ignore_errors=True)
    except Exception:
        pass


def sweep_keeper_mail() -> int:
    """Drop mailboxes no registered session refers to. Called at startup, after adoption, so a
    crash cannot leave the live folder filling up with dead sessions' mail."""
    keep = {str(r.get("inbox") or "") for r in _read_registry()}
    gone = 0
    try:
        for d in LIVE_DIR.glob("*.inbox"):
            if str(d) in keep:
                continue
            if keeper_alive(str(d)):      # a keeper we have no record of is still a live session
                continue
            shutil.rmtree(d, ignore_errors=True)
            gone += 1
    except OSError:
        pass
    return gone


def session_env(project_id: str, model: str = "default", one_m: Optional[bool] = None,
                full_1m: bool = False) -> dict:
    """The environment a Claude session of this project runs in, whoever starts it."""
    # Private marker so adopt_orphans() can recognise OUR live streams (and never the user's IDE
    # or hand-run `claude`) and reap ones left behind by a crashed/killed previous backend.
    # --append-subagent-system-prompt is gated behind this flag in the CLI; without it the
    # subagent instruction is silently ignored.
    env = {**os.environ, "ASSET_STUDIO_CC": "1", "CLAUDE_CODE_ENABLE_APPEND_SUBAGENT_PROMPT": "1"}
    # WAIT FOR THE CONNECTORS BEFORE THE FIRST MESSAGE. A stream-json session does not wait by itself:
    # on a restart it told the model that every connector tool was gone, and one step later that they
    # were back, and both lists stay in the chat. A server that is not up in six seconds joins later.
    env.setdefault("MCP_CONNECTION_NONBLOCKING", "0")
    env.setdefault("MCP_CONNECT_TIMEOUT_MS", "6000")
    # The phase tools (TaskCreate/TaskUpdate) ship to Haiku only by default — measured on 2.1.235,
    # an Opus 5 or Sonnet 5 session is handed no phase tool of any kind, which is why the Phases
    # panel sat empty on every workspace. This flag restores them for every model (verified: opus
    # goes 29 tools -> 33 with TaskCreate present). Off by settings.cc_phases, same switch as the
    # note, so one toggle governs the whole feature.
    if settings.get("cc_phases", True):
        env["CLAUDE_CODE_ENABLE_TODO_TOOLS"] = "1"
    alt = mission.alt_prefix(project_id)
    if alt:
        env.update(_alt_env(alt, model))
    else:
        env.update(_claude_context_env(one_m))
        # Where auto-compaction starts (CLI 2.1.322: CLAUDE_CODE_AUTO_COMPACT_WINDOW, clamped by
        # the CLI to the model's window). Not in the signature on purpose: it changes no prompt
        # text, so it rides the next natural start instead of forcing one.
        # NOT for a conversation started with an explicit "1M context" (`full_1m`): the cap is the
        # economy default, and applying it there made the 1M the user asked for unreachable — it
        # compacted at 400k like any other chat (mission.remember_full_window).
        try:
            win = 0 if full_1m else int(settings.get("cc_compact_window") or 0)
        except (TypeError, ValueError):
            win = 0
        if win > 0 and "CLAUDE_CODE_AUTO_COMPACT_WINDOW" not in os.environ:
            env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = str(max(50_000, win))
    return with_memory(env)


def _spawn_live(project_id: str, args: list[str], cwd: str, sig: tuple,
                one_m: Optional[bool] = None, full_1m: bool = False) -> "_Live":
    # A /btw note still pending from the OLD process must survive the respawn (it used to be
    # deleted here and lost). Claim it now, re-deliver it into the new session below.
    carried_btw = _claim_pending_btw(project_id)
    node_cmd = _resolve_node_shim(args[0])
    if node_cmd:
        args = [*node_cmd, *args[1:]]
    logf = open(SESS_DIR / f"{project_id}.log", "wb", buffering=0)
    flags = 0
    if os.name == "nt":
        # A new process group as well, so a console signal aimed at the backend does not travel
        # down to a session that is meant to outlive it.
        flags = (subprocess.CREATE_NO_WINDOW |            # type: ignore[attr-defined]
                 subprocess.CREATE_NEW_PROCESS_GROUP)      # type: ignore[attr-defined]
    env = session_env(project_id, str(sig[2]) if len(sig) > 2 else "default", one_m, full_1m)
    # stdout goes to the LOG, not a pipe. A pipe dies with this process and takes the session
    # with it; a file does not, so the session survives a restart or a crash and the next backend
    # picks the tail up where this one stopped.
    #
    # stdin is the same problem in the other direction, and it is the one that was still open: a
    # stream-json session exits ONE SECOND after its stdin closes, so while the backend held the
    # write end, stopping the backend ended the session. The keeper holds it now.
    r_fd, inbox, keeper = _start_keeper(project_id)

    def _start(extra: int):
        return subprocess.Popen(
            args, cwd=cwd, env=env,
            stdin=(r_fd if r_fd is not None else subprocess.PIPE), stdout=logf,
            stderr=subprocess.STDOUT, creationflags=flags | extra, bufsize=0,
        )

    try:
        try:
            proc = _start(_BREAKAWAY)
        except OSError:
            proc = _start(0)          # a job object forbade breakaway; still better than a pipe
    except Exception:
        if keeper is not None:        # no session to serve -> the keeper has no reason to live
            try:
                keeper.terminate()
            except Exception:
                pass
        if r_fd is not None:
            try:
                os.close(r_fd)
            except OSError:
                pass
        raise
    if r_fd is not None:
        try:
            os.close(r_fd)            # the CLI owns the read end now; nobody else may
        except OSError:
            pass
    live = _Live(project_id, proc, logf, sig, None)
    # The window this launch was given, carried so the init event can record it against the
    # conversation id the CLI is about to report (D6). Until now the choice existed only in this
    # process; the record is what makes it survive the process.
    live.want_1m = one_m
    live.want_full = bool(full_1m and one_m)
    if keeper is not None and inbox is not None:
        live.inbox = str(inbox)
        live.keeper_pid = keeper.pid
        # The keeper forwards nothing until it is told which process it serves, and gives up if it
        # is never told - so a backend that dies mid-spawn leaves no stray keeper behind.
        try:
            (inbox / "child.pid").write_text(str(proc.pid), encoding="utf-8")
        except OSError:
            pass
    _register(live, cwd)
    threading.Thread(target=_live_reader, args=(live,), daemon=True).start()
    _start_reaper()
    if carried_btw:
        # first thing the new session sees — the note the old process never got to deliver
        if not _write_msg(live, _btw_wrap(carried_btw)):
            # the fresh process died before it could take it → put the note BACK so the next
            # spawn (or the next turn's hook) still delivers it. A note is never dropped silently.
            try:
                live_notes.put(_btw_note_file(project_id), carried_btw)
            except OSError:
                pass
    return live


def _is_compact_cmd(message: str) -> bool:
    """The studio runs /compact by sending it as a normal message, so a turn whose prompt is
    /compact is a compaction — flag it so the UI can show 'Compacting…' (it can take minutes)."""
    return (message or "").strip().lower().startswith("/compact")


def _write_msg(live: "_Live", text: str, compact: bool = False) -> bool:
    """Queue a user message for the live session. False means the SESSION IS GONE.

    Nothing else may return False, and the difference is the whole point. The caller treats False
    as "respawn", a respawn kills the process, and background agents live inside the process — so
    a slow keeper reported as a dead session costs the user their agents. A message handed to the
    keeper is a file on disk: if it is picked up late it is still delivered, and it survives this
    backend entirely.
    """
    payload = {"type": "user", "message": {"role": "user",
               "content": [{"type": "text", "text": text}]}}
    data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
    try:
        with live.lock:
            if not live.alive or live.proc.poll() is not None:
                live.alive = False
                return False
            inbox = live.inbox
            if not inbox and live.proc.stdin is None:
                # An inherited session from before the keeper existed: alive, watchable, but with
                # nobody holding its stdin. Say so honestly rather than marking a running process
                # dead — the caller decides, and it knows about the agents.
                return False
        if inbox:
            # Outside the lock: delivery can wait on another process, and the reader thread needs
            # this lock to keep the feed moving while it does.
            if not _inbox_put(live, data):
                with live.lock:
                    live.alive = False
                return False
        else:
            with live.lock:
                if not live.alive or live.proc.stdin is None or live.proc.poll() is not None:
                    live.alive = False
                    return False
                live.proc.stdin.write(data)
                live.proc.stdin.flush()
        with live.lock:
            live.outstanding += 1
            live.last_write = time.time()
            if not live.turn_active:                 # starting a turn -> begin the live timer NOW,
                live.turn_started = live.last_write   # so "Thinking... 3s" shows during the pre-output
                live.activity = "Thinking"            # load phase, before any tokens stream
                live.turn_committed = 0
                live.gen_s = 0.0
                live.msg_started = 0.0
                live.turn_model = ""
                live.turn_msgs = 0
                live.cur_tokens = 0
                live.cur_chars = 0
                live.cur_block_base = 0
                live.cur_text = ""
                live.cur_kind = ""
                live.compacting = compact             # show "Compacting..." for the whole /compact turn
        _publish_live(live, force=True)   # turn start ("Thinking...") shows the instant it is queued
        return True
    except Exception:
        with live.lock:
            live.alive = live.proc.poll() is None     # only a gone process is a dead session
        return False


def _stream_busy(live: "_Live") -> bool:
    """Busy iff a turn is producing output, OR a message was written after the last
    `result` (a turn is pending/in-progress). Self-clearing: when the result arrives,
    last_result advances past last_write so it reads idle — no stuck 'working', while
    slow pre-output thinking still reads busy. Coalescing-proof."""
    if not live.alive or live.proc.poll() is not None:
        return False
    return live.turn_active or live.last_write > live.last_result


def _force_kill_tree(pid: int) -> None:
    """Kill a process AND its whole child tree WITHOUT depending on psutil. On Windows
    `taskkill /F /T` walks the tree natively, so the real `claude`/node workers die — not just
    the launcher. On POSIX, kill the process group. This is the guarantee that Stop actually
    stops: an install missing psutil would otherwise kill only the top process and leave Claude
    generating (and billing) in the background — which is how repeated send/stop can pile up
    several orphaned turns running in parallel."""
    if not pid:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                           capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=10)
        else:
            import signal as _sig
            try:
                os.killpg(os.getpgid(pid), _sig.SIGKILL)
            except Exception:
                os.kill(pid, _sig.SIGKILL)
    except Exception:
        pass


def _kill_proc_tree(proc) -> None:
    """Best-effort clean kill via psutil (if present) ALWAYS followed by a native tree-kill,
    so the entire Claude process tree dies regardless of environment or a child-enumeration race."""
    pid = getattr(proc, "pid", 0) or 0
    try:
        import psutil
        pr = psutil.Process(pid)
        for ch in pr.children(recursive=True):
            try:
                ch.kill()
            except Exception:
                pass
        pr.kill()
    except Exception:
        pass
    _force_kill_tree(pid)            # the guarantee — native, no dependency
    try:
        proc.terminate()
    except Exception:
        pass


def _kill_live(live: "_Live") -> None:
    with live.lock:
        live.alive = False
        live.outstanding = 0
        live.turn_active = False
    proc = live.proc
    try:
        if proc and proc.poll() is None:
            _kill_proc_tree(proc)
    finally:
        try:
            if live.logf is not None:
                live.logf.close()
        except Exception:
            pass
        # The keeper exists to serve THIS process; with it gone the keeper would notice within
        # two polls anyway. Clearing the inbox now just means no message written a moment too
        # late is delivered into a session that no longer exists.
        if live.inbox:
            _stop_keeper(live.inbox)


def _has_recent_agent_activity(project_id: str, window: float = _IDLE_TIMEOUT) -> bool:
    """True if a subagent/workflow journal for this project was written within `window` seconds —
    i.e. a background fan-out (the Workflow tool, Task subagents) is STILL running even though the
    foreground chat turn ended and the stream went quiet. The reaper and the settings-respawn use
    this so long background work is never killed just because the chat looks idle. Cheap in the
    common case: it's only consulted for a process that ALREADY tripped the 15-min idle check.

    The window matches the idle timeout on purpose. It was 300s while the timeout was 900s, so a
    session that had been quiet for fifteen minutes was reaped if its agents had been quiet for
    six — and a background agent that thinks for six minutes is not a stopped one. The two
    numbers now agree, so the guard covers the whole period it is guarding."""
    cutoff = time.time() - window

    def _fresh(root: Path, pattern: str) -> bool:
        try:
            if not root.is_dir():
                return False
            for f in root.rglob(pattern):
                try:
                    if f.is_file() and f.stat().st_mtime >= cutoff:
                        return True
                except OSError:
                    continue
        except Exception:
            pass
        return False

    # 1) subagent + Workflow journals live beside the transcript
    try:
        from . import mission
        _root, pdir, _bare = mission.project_dir(project_id)
        if pdir.exists():
            for sd in pdir.iterdir():
                if sd.is_dir() and sd.name != "memory" and _fresh(sd / "subagents", "*.jsonl"):
                    return True
    except Exception:
        pass
    # 2) BACKGROUND TASKS live somewhere else entirely: %TEMP%/claude/<slug>/<session>/tasks/*.output
    # A long-running background task/agent writes ONLY there — never into subagents/*.jsonl — so
    # checking (1) alone still let the reaper call the session "idle" and kill it mid-run (which is
    # how agents ended up dead with 0-byte .output files). Checked independently of (1).
    try:
        import tempfile
        if _fresh(Path(tempfile.gettempdir()) / "claude" / project_id, "*"):
            return True
    except Exception:
        pass
    return False


def _open_background(project_id: str) -> list:
    """Background agents that were dispatched and never reported an outcome — the authoritative
    "do not kill this process" signal.

    A background agent (the Agent tool, a Workflow fan-out) runs as a CHILD of the chat's own CLI
    process. So ANY respawn of that process orphans it, and an orphaned in-process child cannot be
    adopted by the replacement — only lost, with no result recorded. That is precisely how a pair
    of agents ended up "stopped, no completion record found" after a model switch.

    `subagents.open_background` reads the recorded task-notifications, so it knows an agent is still
    owed a result even when its transcript has been quiet for a while — more reliable than a file
    mtime. `_has_recent_agent_activity` (journal mtimes) is kept as the fast fallback. Either being
    positive means a respawn or reap must be DEFERRED, never forced: the settings/model change
    lands on the next send once the agents are done, which costs nothing, while killing them costs
    the whole task.
    """
    try:
        from . import subagents
        bg = subagents.open_background(project_id)
        if bg:
            return bg
    except Exception:
        pass
    if _has_recent_agent_activity(project_id):
        return [{"agent_id": "?", "description": "a background fan-out"}]
    return []


def _owed_background(project_id: str) -> list:
    """Background agents owed a result, asked STRICTLY: only a dispatch with no recorded outcome.

    The difference from `_open_background` is which way being wrong hurts. An INVOLUNTARY stop
    (the reaper, a respawn nobody asked for) should be prevented on the faintest sign of life, so
    that one uses the generous question and counts journal mtimes too. A refusal shown to the user
    is the opposite: it must never fire because an agent finished four minutes ago and its file is
    still warm. So this one asks only the question with a real answer in it.
    """
    try:
        from . import subagents
        return subagents.open_background(project_id)
    except Exception:
        return []


def _waits_on_shell(live: "_Live", now: float) -> bool:
    """Does the chat wait on a background shell of its own ("tell me when the agents are done")?

    That shell is a child of the CLI, so a reap ended it and the chat never woke up: 38 times in three
    days, and finished work then stood for hours until the user asked. Capped, because a dev server in
    the background never ends. For the reaper only: /compact does not stop a shell, so the cache guard
    must not ask this."""
    return any(now - at < _SHELL_HOLD for at in list(live.shells.values()))


def _agents_block(project_id: str, what: str) -> str:
    """The sentence to refuse with, or "" when nothing is at risk.

    One wording in one place, because five paths need it and each of them, phrased separately,
    used to give the user a different account of the same event."""
    owed = _owed_background(project_id)
    if not owed:
        return ""
    names = ", ".join(str(a.get("description") or a.get("agent_id") or "")[:44] for a in owed[:3])
    more = "" if len(owed) <= 3 else " and %d more" % (len(owed) - 3)
    return ("%d background agent%s still working (%s%s). %s would stop them mid-task with no "
            "result recorded. Wait for them to report back, or stop them first."
            % (len(owed), "s" if len(owed) > 1 else "", names, more, what))


def _cache_guard_tick(live: "_Live", now: float) -> str:
    """Compact a large, idle session while its prompt cache is still warm (cache_guard.py).

    Sent exactly as the user's own /compact is, so the chat shows "Compacting..." and the turn is
    banked as a compaction. Returns the decision word, for the tests and the log."""
    alt = bool(mission.alt_prefix(live.project_id))
    why = cache_guard.decide(
        enabled=cache_guard.enabled(), alt=alt,
        alive=live.alive and live.proc.poll() is None,
        # NOT `outstanding`: a message that joins a running turn starts no turn of its own, so nothing
        # ever sets it back to 0, and one steering message switched the guard off for the whole idle
        # spell (0 of 5 compacted). `_stream_busy` covers a message that really waits.
        busy=(_stream_busy(live) or live.compacting or live.btw_pending),
        ctx=int(live.ctx_tokens or 0), ttl=float(live.cache_ttl or 0),
        last_api=float(live.last_api or 0), guard_at=float(live.guard_at or 0), now=now,
        min_tok=cache_guard.min_tokens(), after=cache_guard.after_s(),
        background=lambda: bool(_open_background(live.project_id)))
    if why != "compact":
        return why
    live.guard_at = now
    try:
        cache_guard.note_guard(live.project_id, now)
    except Exception:
        pass
    sent = _write_msg(live, "/compact", compact=True)
    print("[cache-guard] %s: idle %.0f min, %d tokens in the cache, %.0f min before it expires: %s"
          % (live.project_id, (now - live.last_api) / 60, live.ctx_tokens,
             (live.last_api + live.cache_ttl - now) / 60,
             "compacting while it is warm" if sent else "the session took no input"), flush=True)
    return why if sent else "not_sent"


def _cache_guard_holds(live: "_Live", now: float) -> bool:
    return cache_guard.hold_reap(
        enabled=cache_guard.enabled(), alt=bool(mission.alt_prefix(live.project_id)),
        ctx=int(live.ctx_tokens or 0), ttl=float(live.cache_ttl or 0),
        last_api=float(live.last_api or 0), guard_at=float(live.guard_at or 0), now=now,
        min_tok=cache_guard.min_tokens())


def cache_guard_status() -> dict:
    """The guard's view of every live session: GET /api/mission/cache-guard."""
    now = time.time()
    rows = []
    for pid, live in list(_live.items()):
        alive = live.alive and live.proc.poll() is None
        if not alive:
            continue
        nxt = cache_guard.decide(
            enabled=cache_guard.enabled(), alt=bool(mission.alt_prefix(pid)), alive=alive,
            busy=_stream_busy(live), ctx=int(live.ctx_tokens or 0), ttl=float(live.cache_ttl or 0),
            last_api=float(live.last_api or 0), guard_at=float(live.guard_at or 0), now=now,
            min_tok=cache_guard.min_tokens(), after=cache_guard.after_s(), background=False)
        rows.append({"project": pid, "ctx": live.ctx_tokens, "ttl": live.cache_ttl,
                     "last_api": live.last_api, "guard_at": live.guard_at,
                     "version": live.cli_version, "next": nxt})
    return cache_guard.status(rows, now)


def _start_reaper() -> None:
    global _reaper_started
    if _reaper_started:
        return
    _reaper_started = True

    def loop() -> None:
        n = 0
        while True:
            _beat()                       # tell every keeper a backend is still here
            time.sleep(60.0)
            n += 1
            if n % 10 == 0:               # every ten minutes, not every one: it reads /proc
                try:
                    sweep_untracked()
                except Exception:
                    pass
                # Finished phase lists out of each live session's task folder: the CLI repeats
                # that whole list in a reminder every few tool calls, and it only grew.
                for lv in list(_live.values()):
                    try:
                        mission.archive_finished_phase_runs(lv.project_id, lv.session_id or "")
                    except Exception:
                        pass
            now = time.time()
            for pid, live in list(_live.items()):
                dead = (not live.alive) or live.proc.poll() is not None
                if not dead:
                    try:
                        _cache_guard_tick(live, now)
                    except Exception:
                        pass
                idle = ((not _stream_busy(live)) and (now - live.last_write) > _IDLE_TIMEOUT
                        and not side_question.busy(pid))
                if dead or idle:
                    # A Workflow/subagent fan-out keeps running after the chat turn ends and never
                    # touches the stream — reaping the "idle" process would kill the whole workflow
                    # (this is what killed an 84-agent deep-research run). Keep it alive while its
                    # journals are still being written.
                    if idle and not dead and _open_background(live.project_id):
                        continue
                    if idle and not dead and _waits_on_shell(live, now):
                        continue
                    # ...and while the cache guard still has a compaction to send into it.
                    if idle and not dead and _cache_guard_holds(live, now):
                        continue
                    with _live_lock:
                        if _live.get(pid) is live:
                            _live.pop(pid, None)
                    if not dead:
                        _kill_live(live)

    threading.Thread(target=loop, daemon=True).start()


BACKEND_BEAT = LIVE_DIR / "backend.beat"
_ORPHAN_GRACE = 1800.0        # 30 min with no backend AND no output = nobody is waiting


def _beat() -> None:
    """Say a backend is running. The keepers read this, and it is the ONLY thing that stops a
    session living for ever after the app is closed: stdin is now held outside the backend, so
    nothing else would ever close it."""
    try:
        BACKEND_BEAT.write_text("%.0f" % time.time(), encoding="utf-8")
    except OSError:
        pass


def sweep_untracked() -> int:
    """Stop a live CLI that no backend is tracking and nothing is waiting on.

    Deliberately hard to satisfy, because being wrong here is the exact mistake this whole file
    is about. All four must hold: it carries our marker, no `_live` entry claims it, no registry
    record claims it (another backend might), no background agent is owed a result, and its log
    has not been written for longer than the idle timeout."""
    try:
        procs = _our_live_processes()
    except Exception:
        return 0
    if not procs:
        return 0
    mine = {getattr(l.proc, "pid", 0) for l in _live.values()}
    claimed = {int(r.get("pid") or 0) for r in _read_registry()}
    now = time.time()
    stopped = 0
    for pr in procs:
        pid = int(pr.get("pid") or 0)
        if pid in mine or pid in claimed:
            continue
        proj = _project_of_cmdline(str(pr.get("cmdline") or ""))
        if not proj:
            continue                 # cannot say whose it is, so cannot say it is finished
        if _open_background(proj):
            continue
        # Positive evidence of staleness, not the absence of evidence. Falling through to the
        # kill when the log could not be read would have made an unreadable file a death
        # sentence, which is the opposite of how every other decision in this file is made.
        try:
            log = SESS_DIR / ("%s.log" % proj)
            if not log.exists() or (now - log.stat().st_mtime) < _IDLE_TIMEOUT:
                continue
        except OSError:
            continue
        _force_kill_tree(pid)
        stopped += 1
    return stopped


def shutdown_all() -> None:
    """Let go of the live sessions as the backend stops.

    A session that is mid-turn, or that has a subagent fan-out still running, is LEFT RUNNING on
    purpose. It was spawned detached, its output goes to a log file rather than to a pipe of
    ours, and its registry entry lets the next backend adopt it — so a restart costs nothing
    instead of killing the work. Closing every session here undid all of that, and it is why a
    restart used to stop the agents: the survival machinery only ever protected against a crash,
    while an orderly shutdown still shot them.

    NOTHING IS KILLED HERE ANY MORE. Not even a session that looks idle.

    It used to close the ones that read idle, on the reasoning that an idle session has nothing
    in flight to lose. The reasoning was sound and the READING was not. "Idle" is
    `_stream_busy`, which is false in several states that are not idle at all: a parent waiting
    on background agents writes nothing to the stream; a message can be queued and not yet
    started; and an ADOPTED session reads its predecessor's final `result` out of the log, which
    moves `last_result` past `last_write` and makes a perfectly live session look finished. The
    only guard was `_has_recent_agent_activity`, and a background agent that thinks for longer
    than its window loses even that.

    Each wrong reading cost a real conversation, because `_kill_live` is a TREE kill and the
    CLI's background agents live inside the process it kills. When a supervisor loop restarted
    the backend thirty-six times in a row, the reading only had to be wrong once.

    So the rule is now unconditional and needs no reading at all: THE BACKEND STOPPING NEVER
    STOPS A SESSION. Every one is checkpointed — the next backend resumes tailing exactly where
    this one stopped — and left running.

    Idle CLIs still get collected: the 15-minute reaper takes them while a backend is up, and the
    next start-up adopts them so they are managed rather than orphaned. The worst case is an idle
    process living until the app is opened again, which costs some memory. Being wrong the other
    way costs the user their work.
    """
    for _pid, live in list(_live.items()):
        try:
            _reg_checkpoint(live)             # where the next backend picks the log up
        except Exception:                     # never let a shutdown hang on a bad checkpoint
            continue


def _classify_orphans(procs: list, reg: list) -> tuple:
    """(adopt, kill) for a set of candidate processes and registry entries.

    Pure on purpose: the real thing enumerates every process on the machine, so the decision it
    makes has to be testable without one real session anywhere near it.

    A process we can match to a registry entry is a session THIS backend can take over. Anything
    else carrying our marker is an untracked duplicate, and a duplicate stream on one project
    doubles its API calls -- which is exactly what burned the rate limit and broke a workspace
    after a restart. So the old protection is kept in full; what changes is that a session we can
    identify is resumed rather than killed."""
    by_pid = {int(r.get("pid") or 0): r for r in reg if r.get("pid")}
    adopt, kill = [], []
    unmatched = []
    taken: set = set()
    for p in procs:
        pid = int(p.get("pid") or 0)
        r = by_pid.get(pid)
        if r and p.get("marker"):
            adopt.append((p, r))
            taken.add(str(r.get("project_id") or ""))
        else:
            unmatched.append(p)

    # A process we could not match is not automatically a duplicate. It used to be treated as
    # one and tree-killed, which meant that losing a registry record — a file write that did not
    # land, a backend that died between spawn and register, competing backends rewriting it
    # during a restart loop — ended somebody's running agents. The rate-limit protection is only
    # needed for a REAL duplicate: a second stream on a project whose session we have already
    # adopted. Anything else is left running, and the next checkpoint picks it back up.
    for p in unmatched:
        proj = _project_of_cmdline(str(p.get("cmdline") or ""))
        if proj and proj in taken:
            kill.append(p)
    return adopt, kill


_SETTINGS_RE = re.compile(r"[\\/]btw[\\/]([^\\/\"]+)\.settings\.json")


def _project_of_cmdline(cmdline: str) -> str:
    """Which project a live stream belongs to, read off its own command line.

    Every session is launched with `--settings <data>/btw/<project_id>.settings.json`, so the id
    is there even when our bookkeeping for it is gone. That is what lets a duplicate be told from
    a session we merely lost track of.
    """
    m = _SETTINGS_RE.search(cmdline or "")
    return m.group(1) if m else ""


def _read_registry() -> list:
    out = []
    try:
        files = list(LIVE_DIR.glob("*.json"))
    except OSError:
        return out
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            try:
                f.unlink()
            except OSError:
                pass
            continue
        if isinstance(d, dict) and d.get("project_id"):
            out.append(d)
    return out


def _our_live_processes() -> list:
    """Every claude live-stream process started by a Studio backend -- ours or a previous one.

    Matched on the private env marker so the user's own IDE or a hand-run `claude` is never a
    candidate, which is the invariant that made reaping safe in the first place."""
    found = []
    try:
        import psutil
    except Exception:
        return found
    me = os.getpid()
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            if p.pid == me:
                continue
            cl = " ".join(p.info.get("cmdline") or [])
            if "stream-json" not in cl:        # only the persistent live-stream processes
                continue
            found.append({"pid": p.pid, "cmdline": cl,
                          "marker": p.environ().get("ASSET_STUDIO_CC") == "1"})
        except Exception:
            continue
    return [p for p in found if p["marker"]]


def _sig_from_json(v) -> tuple:
    """A stored session signature as the tuple `want_sig` builds. JSON keeps no tuples: the note
    switches inside the signature came back as a LIST, a list never equals a tuple, and so the
    first send after every backend restart replaced an adopted session for a "settings change"
    nobody made — a cache miss and a warning on the person's screen each time."""
    if v is None:
        return ()
    if isinstance(v, (list, tuple)):
        return tuple(_sig_from_json(x) for x in v)
    return v


def _adopt_one(rec: dict) -> bool:
    """Rebuild a _Live around a process we inherited, and resume tailing its log."""
    pid = int(rec.get("pid") or 0)
    project_id = str(rec.get("project_id") or "")
    if not pid or not project_id:
        return False
    live = _Live(project_id, _Adopted(pid), None, _sig_from_json(rec.get("sig")),
                 rec.get("session_id") or None)
    log = rec.get("log")
    if log:
        live.log_path = Path(log)
    # Resume from the last completed turn, not from byte zero: replaying finished turns would
    # re-run their side effects, and starting at the end would lose whatever the old backend
    # never got to read.
    live.read_from = int(rec.get("offset") or 0)
    live.adopted = True
    # Priced from where it is read: see _reg_checkpoint.
    try:
        live.call_cost = float(rec.get("call_cost") or 0.0)
    except (TypeError, ValueError):
        live.call_cost = 0.0
    # ...and guarded from where it was: the cache it holds did not expire because the backend
    # restarted, so the guard keeps counting from the last request it saw.
    try:
        g = cache_guard.record(project_id)
        if g.get("session_id") and g.get("session_id") == live.session_id:
            live.last_api = float(g.get("last_api") or 0.0)
            live.ctx_tokens = int(g.get("ctx") or 0)
            live.cache_ttl = float(g.get("ttl") or 0.0)
            live.guard_at = float(g.get("guard_at") or 0.0)
            live.cli_version = str(g.get("version") or "")
    except Exception:
        pass
    # THE POINT OF THE KEEPER. Before it, an adopted session could be watched and stopped but not
    # written to, so the next message respawned the process -- and a background agent lives INSIDE
    # the process. The inbox belongs to the SESSION, not to whichever backend started it, so an
    # inherited session takes messages exactly like one this backend launched itself.
    live.inbox = str(rec.get("inbox") or "")
    live.keeper_pid = int(rec.get("keeper_pid") or 0)
    if live.inbox and not keeper_alive(live.inbox):
        live.inbox = ""          # no keeper: a write there would go nowhere and look like it worked
    with _live_lock:
        _live[project_id] = live
    threading.Thread(target=_live_reader, args=(live,), daemon=True).start()
    _start_reaper()
    return True


def adopt_orphans() -> dict:
    """Take over live sessions a previous backend left running; kill only what cannot be taken.

    Called once on startup, before any new session is spawned. Returns a small report so the
    startup log says what actually happened rather than a bare count."""
    reg = _read_registry()
    procs = _our_live_processes()
    adopt, kill = _classify_orphans(procs, reg)

    adopted = 0
    for _p, rec in adopt:
        try:
            if _adopt_one(rec):
                adopted += 1
        except Exception:
            continue

    killed = 0
    for p in kill:
        try:
            _force_kill_tree(int(p["pid"]))
            killed += 1
        except Exception:
            continue

    # Registry entries whose process is gone are stale bookkeeping, not sessions.
    stale = 0
    live_pids = {int(p["pid"]) for p in procs}
    for rec in reg:
        if int(rec.get("pid") or 0) not in live_pids:
            _unregister(str(rec.get("project_id") or ""))
            stale += 1

    if adopted or killed:
        print(f"[cc_session] adopted {adopted} live session(s) from a previous backend, "
              f"killed {killed} untracked, cleared {stale} stale record(s)")
    return {"adopted": adopted, "killed": killed, "stale": stale}


def cleanup_orphans() -> int:
    """Kept for callers that predate adoption; the count is what they expected."""
    return adopt_orphans()["killed"]


# Marker prepended to a message that arrives WHILE Claude is mid-turn. When Claude
# consumes it at the next step boundary it knows the user is steering/correcting and
# should adjust course instead of blindly finishing the old plan. The frontend strips
# this leading line from the visible bubble so the user's transcript stays clean —
# keep STEER_PREFIX byte-identical with the copy in SessionFeed.tsx.
STEER_PREFIX = "↪ Steering update (sent while you were working)"


def _steer_wrap(message: str) -> str:
    note = (f"{STEER_PREFIX} — if it corrects or refines my previous request, adjust "
            "course now and prioritize it; otherwise fold it into what you're doing.")
    return note + "\n\n" + message


# "/btw <note>" — a live SIDE-NOTE sent while Claude works. Unlike a bare mid-turn message (treated
# as a course-correction above), this is FYI/awareness: keep the main task going, just be aware.
# Frontend strips this leading line from the visible bubble — keep BTW_PREFIX byte-identical there.
BTW_PREFIX = "↪ Side-note (by the way — sent while you work)"


def _btw_wrap(message: str) -> str:
    # Mailbox entries already carry their own framing, including steering updates.
    if message.startswith((STEER_PREFIX, BTW_PREFIX)):
        return message
    note = (f"{BTW_PREFIX} — FYI/awareness while you keep going. Note it, and answer briefly if it's "
            "a question, but do NOT drop, restart, or reprioritize the main task unless this directly "
            "blocks it.")
    return note + "\n\n" + message


# --- LIVE /btw delivery (hook injection) -------------------------------------
# Writing to the CLI's stdin mid-turn only QUEUES for the NEXT turn. To make /btw visible
# WHILE Claude works, each session is spawned with --settings registering a PostToolUse
# hook: after every tool call it checks a per-project note file and, if present, injects
# the note into the RUNNING turn as additionalContext (btw_hook.py). Cost with no note:
# one `cmd /c if exist` per tool call — no Python spawn.
_BTW_DIR = DATA_DIR / "btw"
_MCP_DIR = DATA_DIR / "mcp"


def _mcp_config_file(project_id: str, cwd: str = "") -> Path:
    """(Re)write the --mcp-config file that names the user's own extra MCP servers."""
    from .extra_mcp import servers as extra_servers
    _MCP_DIR.mkdir(parents=True, exist_ok=True)
    path = _MCP_DIR / f"{project_id}.json"
    text = json.dumps({"mcpServers": extra_servers(cwd)}, indent=1)
    try:
        if path.read_text(encoding="utf-8") == text:
            return path
    except OSError:
        pass
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(text, encoding="utf-8")
    fsutil.replace(tmp, path)
    return path


def _btw_note_file(project_id: str) -> Path:
    return _BTW_DIR / f"{project_id}.note"


def _btw_settings_file(project_id: str) -> Path:
    """(Re)write the per-project session settings JSON wiring the mid-turn hook."""
    _BTW_DIR.mkdir(parents=True, exist_ok=True)
    note = _btw_note_file(project_id)
    hook_py = Path(__file__).resolve().parent / "btw_hook.py"
    # direct python invocation, shell-agnostic (a `cmd /c if exist` wrapper broke under the
    # CLI's hook runner); matcher must be "" — "*" is parsed as a REGEX and never matches
    cmd = f'"{sys.executable}" "{hook_py}" "{note}"'
    # BOTH events. PostToolUse alone means a note written while the model decides its next action
    # waits out that whole action (measured: 9.1s, note already on disk 2.1s before the tool began)
    # — so a "stop, do it this way" note only lands AFTER the thing it was meant to prevent.
    # PreToolUse delivers it first instead. btw_hook.py claims the note file with an atomic
    # os.replace, so exactly one of the two boundaries can ever win it.
    entry = [{"matcher": "", "hooks": [{"type": "command", "command": cmd, "timeout": 20}]}]
    pre = list(entry)
    # Grep for a SYMBOL → hand back what the graph already knows, before the grep runs. This is
    # the enforcement the system-prompt note could not provide: the note is advice the model may
    # skip, this is executed by the harness. It never blocks — the graph misses local closures,
    # CSS and dynamic dispatch, where grep is the correct tool — and it stays silent unless it
    # has a real answer. Subagents fire hooks too, so they get it as well.
    # Registered when EITHER is on. The hook carries three guards that are independent of each
    # other — the code graph, the browser-massacre refusal, and the blocked-page hint — and
    # gating the whole process on graphify alone silently disabled the other two.
    if settings.get("cc_graphify") or web_tools.enabled():
        gh = Path(__file__).resolve().parent / "graph_hook.py"
        # Bash is in the matcher because leaving it out silently disabled the whole thing: a
        # session told to search with `grep` in Bash made 283 shell calls and 0 Grep calls, so
        # the hook fired zero times while looking perfectly installed. The hook returns in
        # microseconds for a command that is not a search, so the cost is one process spawn.
        pre.append({"matcher": "Grep|Read|Glob|Bash|PowerShell|WebFetch|WebSearch", "hooks": [
            {"type": "command", "command": f'"{sys.executable}" "{gh}"', "timeout": 8}]})
    # RTK: shorter output from test runs, builds and git pushes (rtk_tool.py says which commands,
    # and why only those). Off, or not installed yet, means no hook at all.
    # NOT in _prompt_switches on purpose: that tuple's length is a contract, and a longer one would
    # respawn every live session (a cache WRITE) once. The switch rides the next natural spawn.
    if settings.get("cc_rtk", True):
        from . import rtk_tool
        rx = rtk_tool.exe()
        if rx:
            rh = Path(__file__).resolve().parent / "rtk_hook.py"
            pre.append({"matcher": "Bash", "hooks": [
                {"type": "command", "command": f'"{sys.executable}" "{rh}" "{rx}"', "timeout": 8}]})
        else:
            rtk_tool.ensure_async()
    cfg: dict = {"hooks": {"PreToolUse": pre, "PostToolUse": entry}}
    # Compaction and phase events. Both answer a question the transcript answers too late: after a
    # /compact its newest assistant turn is still the PRE-compact one, and the task store's files
    # are rewritten on every status change so their timestamps cannot say when a run began. These
    # fire a handful of times per session, not per tool call, so the cost is nothing.
    sh = Path(__file__).resolve().parent / "session_hook.py"
    scmd = f'"{sys.executable}" "{sh}" "{hook_events.file_for(project_id)}"'
    shook = [{"matcher": "", "hooks": [{"type": "command", "command": scmd, "timeout": 10}]}]
    # InstructionsLoaded names every CLAUDE.md and memory file the session took on. See
    # session_hook._EVENTS for why the two Worktree events are deliberately NOT in this list.
    for ev in ("PreCompact", "PostCompact", "TaskCreated", "TaskCompleted", "InstructionsLoaded"):
        cfg["hooks"][ev] = shook
    # Fast mode. A headless/SDK session is refused with "sdk_opt_in_required" unless
    # flagSettings.fastMode is set, and BOTH keys are needed — verified against the CLI:
    # flagSettings alone still reports off, the pair reports fast_mode_state="on".
    if settings.get("cc_fast_mode"):
        cfg["flagSettings"] = {"fastMode": True}
        cfg["fastMode"] = True
    # BOOST: a long command output stays out of the context. The CLI's `bashOutputMaxChars`
    # (default 30000, clamped 4000-128000) saves everything past the limit to a FILE and gives the
    # model a preview plus the path, so nothing is lost — the agent reads the rest only if it needs
    # it. A test run or a build log is the biggest thing re-sent on every later turn, and this sits
    # below the cache breakpoint, so it cannot move the cached prefix. Applies from the next launch.
    try:
        from . import boost as _boost
        n = _boost.bash_output_chars()
        if n:
            cfg["bashOutputMaxChars"] = n
    except Exception:
        pass
    try:
        cfg.update(mcp_switches.session_settings(project_id))    # connectors this project does not use
    except Exception:
        pass
    sf = _BTW_DIR / f"{project_id}.settings.json"
    sf.write_text(json.dumps(cfg), encoding="utf-8")
    return sf


_BTW_SWEEP_SECS = 20.0
_btw_sweeper: Optional[threading.Thread] = None


def start_btw_sweeper() -> None:
    """Last line of defence so a /btw is never lost.

    The hook delivers it at the next tool boundary, and the turn-end fallback catches a turn that
    finished without one. Neither survives a BACKEND restart mid-turn: the note file is then left
    with nobody watching, and it waits for the user's next message — which reads as "my note
    vanished". This sweeps every _BTW_SWEEP_SECS and delivers any note left sitting on an IDLE
    session. It claims the file with the same atomic os.replace btw_hook.py uses, so the hook and
    the sweeper can never both send the same note."""
    global _btw_sweeper
    if _btw_sweeper is not None:
        return

    def loop() -> None:
        while True:
            time.sleep(_BTW_SWEEP_SECS)
            try:
                _btw_sweep_once()
            except Exception:  # noqa: BLE001 — a sweeper must never die
                pass

    _btw_sweeper = threading.Thread(target=loop, name="btw-sweeper", daemon=True)
    _btw_sweeper.start()


def _btw_sweep_once() -> None:
    if not _BTW_DIR.exists():
        return
    now = time.time()
    paths = set(_BTW_DIR.glob("*.note"))
    paths.update(Path(str(p)[:-2]) for p in _BTW_DIR.glob("*.note.d"))
    for nf in paths:
        try:
            mailbox = Path(str(nf) + ".d")
            if now - (mailbox if mailbox.exists() else nf).stat().st_mtime < _BTW_SWEEP_SECS:
                continue                      # just written — let the hook have it first
        except OSError:
            continue
        project_id = nf.name[:-len(".note")]  # not .stem: a project id may contain a dot
        with _live_lock:
            live = _live.get(project_id)
        if live is None or not live.alive or live.proc.poll() is not None:
            continue                          # no session: _claim_pending_btw carries it on respawn
        if _stream_busy(live):
            continue                          # a turn owns it (hook / turn-end fallback)
        try:
            note = live_notes.claim(nf)
        except OSError:
            continue
        if not note:
            continue
        if _write_msg(live, _btw_wrap(note)):
            with live.lock:
                live.btw_pending = False
        else:
            try:                              # write failed — put it back, never drop it
                live_notes.put(nf, note)
            except OSError:
                pass


def _claude_billed(project_id: str = "") -> bool:
    """Include API-backed sessions in the pay-as-you-go estimate.

    OAuth plan turns retain their comparison price separately. This is a local estimate,
    not an invoice or a measurement of subscription extra-usage charges.
    """
    if mission.alt_prefix(project_id):
        return True
    if any(os.environ.get(k) for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
                                      "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK",
                                      "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")):
        return True
    try:
        from . import usage
        return not usage.on_subscription()
    except Exception:
        return True


def _note_sig(one_m: Optional[bool] = None) -> tuple:
    """Every setting that decides WHICH notes go into the appended system prompt.

    The rule, and the reason this is a list rather than a hash of the prompt: the appended prompt
    is fixed for the life of the CLI process, so a switch that changes it has to respawn the
    session or it does nothing until something else happens to respawn. Turning the forge off, for
    instance, stopped the endpoint at once — but a session already running still carried the
    paragraph telling it the forge existed, so it would try, be refused, and waste a call.

    The prompt is NOT hashed, deliberately. The phases note carries the live phase list, which
    changes several times a minute; hashing it would respawn the session constantly. What is
    stable is the set of switches, so that is what is compared.

    `one_m` is the CONVERSATION's window (D6). It occupies the SAME SLOT the live `cc_1m` switch
    used to, and that is deliberate — see below.
    """
    keys = ("cc_agent_bridge", "cc_graphify", "cc_web_tools", "cc_phases", "cc_memory",
            "cc_fable_efficient")
    # THE 1M SLOT STAYED, BUT STOPPED TRACKING THE GLOBAL SWITCH (D6, 2026-11-16). Reading the
    # setting here made it a respawn trigger for no benefit: the window is a property of the
    # CONVERSATION now (`mission.remember_window`), so moving the switch changes the next new chat
    # and nothing about a live one. Keeping the slot filled with the RESOLVED value means the tuple
    # is still the same LENGTH and shape it has always been — and that matters more than it looks.
    # An adopted session's stored signature is read back from JSON and compared positionally; a
    # shorter tuple would differ from every inherited session's record, so every session alive
    # across this upgrade would respawn (and, once D7 landed, ask to) for a change the user never
    # made. Length is part of the contract here; do not "tidy" this slot away.
    if one_m is None:
        one_m = bool(settings.get("cc_1m", True))
    # BOOST IS NOT IN THIS LIST, ON PURPOSE, and it used to be. Its note is a set of HABITS
    # ("use the local index, do not re-read a file"), not a capability: a live session that never
    # hears it loses a saving and nothing else. Forcing a respawn to deliver it did the opposite
    # of what the button promises — a respawn re-sends the whole conversation under a NEW request
    # prefix, which is the cache READ at ~0.1x turning into a cache WRITE at ~1.25x, and on a long
    # session that one line costs more than every token the note could ever save. So the directive
    # rides the next natural respawn (new conversation, model change, idle reap) and BOOST itself
    # never forces one. The switches BOOST moves are in boost._PROFILE, which is now made only of
    # keys that are not in this tuple either.
    # Deliver newly available delegation capabilities on the next safe idle send,
    # including sessions adopted from a backend that predates this worker.
    #
    # DO NOT BUMP THIS FOR A WORDING CHANGE (D4, 2026-11-16). The marker exists for a genuinely NEW
    # worker: a session adopted from an older backend would otherwise never be told it exists. A live
    # session already HAS `studio-sonnet` in its --agents JSON, so re-routing its description buys a
    # better decision on the next conversation and nothing else — and bumping the marker would force
    # every live session to respawn, which is exactly the cache WRITE that §7 constraint 1 forbids
    # ("never force a respawn to deliver a note"). The new description rides the next natural start.
    return (tuple(bool(settings.get(k, True)) for k in keys)
            + (bool(one_m), "studio-sonnet-5-5-v1"))


def _warm_exe(project_id: str, resume: Optional[str], exe: str, fork: bool) -> str:
    """The binary to RESUME a conversation on: its own build while its cache is warm.

    See cache_guard.warm_binary. A fork starts a new conversation and an alternate engine runs
    against another vendor's cache, so both take the installed build as before."""
    if not resume or fork or mission.alt_prefix(project_id):
        return exe
    try:
        run, why = cache_guard.warm_binary(project_id, resume, exe)
    except Exception:
        return exe
    if why:
        print("[cache-guard] %s: %s" % (project_id, why), flush=True)
    return run or exe


# What a respawn has to cost before the Studio interrupts to ask (D7). Below this, asking is noise.
_RESPAWN_WARN_USD = 1.00


def _respawn_warning(live: "_Live", model: str, diff: list) -> Optional[dict]:
    """What this respawn costs, or None when it is not worth interrupting for (D7, 2026-11-16).

    A respawn re-sends the conversation under a NEW request prefix, so what would have been a
    prompt-cache READ (~0.1x) is billed as a cache WRITE (~1.25x). The number that matters is the
    DIFFERENCE between the two on this session's own last request — not the whole context, which the
    send would have paid for anyway.
    """
    ctx = int(live.ctx_tokens or 0)
    if ctx <= 0:
        return None
    # ONLY A WARM CACHE MAKES THE REWRITE AVOIDABLE. If the cache has already expired, the next
    # request writes the whole conversation regardless, so respawning costs nothing extra and the
    # warning would be a plain lie. `cache_ttl` is 3600 once a 1-hour write is seen, else the 5-min
    # default; no recorded request yet means we cannot know, so say nothing.
    if not live.last_api:
        return None
    ttl = float(live.cache_ttl or 300.0)
    if (time.time() - live.last_api) > ttl:
        return None
    m = (model or "").split("[")[0].strip() or "claude-opus-5-6"
    # THE TTL IS PART OF THE PRICE. A 1-hour cache write bills at `cw1h`, about double the
    # 5-minute `cw5m` — on Opus 5.5 at 800k that is $6.24 against $3.84, so pricing every session
    # as a 5-minute one would understate exactly the long conversations this warning exists for.
    # `cache_ttl` is 3600 once a 1-hour write has been seen (see _Live), and the 300 fallback
    # above is the CLI's normal TTL.
    write = {"cache_write_1h": ctx} if ttl >= 3600 else {"cache_write": ctx}
    try:
        from . import pricing
        extra = pricing.cost(m, write) - pricing.cost(m, {"cache_read": ctx})
    except Exception:
        return None
    if extra < _RESPAWN_WARN_USD:
        return None
    why = ", ".join(diff) or "a settings change"
    return {
        "tokens": ctx,
        "cost_usd": round(extra, 2),
        "reasons": list(diff),
        "message": ("Applying %s restarts this session, which re-sends %s tokens of conversation as "
                    "a fresh cache write instead of reusing the cached one — about $%.2f. You can "
                    "instead finish this conversation and let it apply to the next one."
                    % (why, f"{ctx:,}", extra)),
    }


def _send_streaming(project_id: str, message: str, cwd: str, model: str,
                    permission_mode: str, fork: bool, effort: str, exe: str,
                    new_session: bool, session: str, newest_session: Optional[str], steer: bool = False,
                    one_m: Optional[bool] = None,
                    confirm_respawn: Optional[bool] = None,
                    full_1m: bool = False) -> dict:
    want_sig = (exe, cwd, model or "default", permission_mode or "default",
                bool(fork), (effort or "default").lower(), bool(settings.get("cc_autolearn")),
                # the style rides the system prompt, which is fixed for the life of the process —
                # so changing it has to respawn (at the next idle send, never mid-turn)
                (settings.get("cc_output_style") or "").strip(),
                # fast mode is read from the settings file at startup, so the same applies:
                # without this the toggle would appear to do nothing until something else respawned
                bool(settings.get("cc_fast_mode")),
                # ...and so does every switch that adds or removes a note. The 1M slot is passed
                # the CONVERSATION's window, not the global switch, so moving the switch cannot
                # respawn a live chat (D6).
                _note_sig(one_m),
                # The user's OWN connector switches for this project. Not the defaults: those are
                # counted in the background once, and must not restart a chat nobody touched.
                mcp_switches.chosen_signature(project_id))
    # /compact INTERRUPTS THE TURN, AND A BACKGROUND AGENT DOES NOT SURVIVE THAT.
    #
    # Compaction is not a quiet bookkeeping step: the CLI stops what it is doing to make room.
    # Any background agent dispatched in that turn is interrupted with it, and — because an
    # interrupt leaves no transcript marker — no completion record is ever written. The next
    # session can then only report it as "stopped, no completion record found", which is exactly
    # what happened here: two agents, both ending `[Request interrupted by user]` in the same
    # second, with their work half done.
    #
    # Nothing else in this backend interrupts a session, so this is the one place it can be
    # prevented. Refuse while background agents are open and say which ones.
    if _is_compact_cmd(message) and not new_session:
        current = _live.get(project_id)
        if current is not None and current.alive and current.proc.poll() is None and _stream_busy(current):
            return {"ok": False, "busy": True, "error": "A turn is still running. Wait for it to finish before compacting."}
        blocked = _agents_block(project_id, "/compact interrupts the current turn, which")
        if blocked:
            return {"ok": False, "error": blocked}

    # STARTING A NEW CONVERSATION, OR SWITCHING TO ANOTHER ONE, REPLACES THE PROCESS.
    #
    # Everything else on this path was made to defer instead of kill - a model change waits for
    # the next send, the reaper skips a session with an agent open. These two cannot defer,
    # because the user asked for a different conversation and there is only one process per
    # project. So they refuse and say what is at stake, exactly as /compact does. Refusing is
    # recoverable; the agents are not.
    if (new_session or (session and session != getattr(_live.get(project_id), "session_id", ""))):
        blocked = _agents_block(project_id, "Changing conversation restarts the session, which")
        if blocked and _live.get(project_id) is not None:
            return {"ok": False, "error": blocked}
        # ...and a RUNNING TURN is not a thing to throw away silently either. There is one process
        # per project and engine, so with two panes on one folder, "new chat" in the second pane
        # killed the first pane's answer mid-turn, with no word in either pane. Stopping is one
        # click and says what it does; this refuses and points at it.
        cur = _live.get(project_id)
        if cur is not None and cur.alive and cur.proc.poll() is None and _stream_busy(cur):
            return {"ok": False, "busy": True, "error": (
                "A turn is still running in this project's current conversation (maybe in another "
                "pane). Starting or switching conversation would kill it. Press Stop first, or "
                "wait for it to finish.")}

    spawned = False
    resume: Optional[str] = None
    with _live_lock:
        live = _live.get(project_id)
        if live is not None and (not live.alive or live.proc.poll() is not None):
            _live.pop(project_id, None)
            live = None
        # A session from before the connector switches has a shorter signature. It is the same session,
        # so it takes the new last field as it is: an update of the Studio restarts nobody.
        if live is not None and live.sig and len(live.sig) == len(want_sig) - 1:
            live.sig = tuple(live.sig) + want_sig[-1:]
        if steer and (live is None or not _stream_busy(live)):
            return {"ok": False, "error": "The turn has finished. Use Send to start another turn."}
        # WHY the process is being replaced, so the send can say so. A SIG change re-sends the whole
        # conversation under a DIFFERENT request prefix, which is a prompt-cache miss and bills at
        # cache-write instead of cache-read — 5x to 50x on the line a long agent spends most of its
        # money. `_note_sig` and the note switches are in `want_sig`, so toggling a helper mid-chat
        # does it too. Nothing on screen used to mention that.
        sig_changed = bool(live is not None and live.sig != want_sig)
        if sig_changed:
            # Which setting, by name: a respawn costs a cache miss, so it must be traceable.
            names = ("exe", "cwd", "model", "mode", "fork", "effort", "autolearn", "style", "fast", "notes", "connectors")
            diff = [n for i, n in enumerate(names) if i >= len(live.sig or ()) or live.sig[i] != want_sig[i]]
            print("[respawn] %s: settings changed: %s" % (project_id, ", ".join(diff) or "length"), flush=True)
        # A connector switch is a thing the person just did for THIS message, so it waits only for an
        # agent that still owes a result (or wrote in the last minute), not for one that finished
        # some minutes ago. Every other settings change keeps the generous question.
        held = bool(sig_changed) and (_stream_busy(live) or (
            (_has_recent_agent_activity(project_id, 60.0) or bool(_owed_background(project_id)))
            if diff == ["connectors"] else
            (_has_recent_agent_activity(project_id) or bool(_open_background(project_id)))))
        need_new = (
            live is None
            or new_session
            or (bool(session) and session != (live.session_id or ""))
            # a settings (sig) change respawns — but NOT mid-turn, so an in-progress answer
            # is never killed (the new settings apply on the next idle send). Also NOT while a
            # background workflow/subagent fan-out is running — respawning would kill it.
            # A settings or MODEL change respawns — but never mid-turn, never while a background
            # fan-out is running, and never while a background agent is still owed a result. The
            # last of those is the one that bit: switching the chat model killed the process that
            # hosted two background agents. The new model simply applies on the next send once
            # they finish; the change is deferred, not lost.
            or (sig_changed and not held)
        )
        # D7: ASK BEFORE AN EXPENSIVE RESPAWN. Only for a sig-driven restart of an existing, idle
        # conversation, and only when the caller can actually be asked: `confirm_respawn` is None
        # for a non-interactive caller (a scheduled job, or a remote client with no dialog to show),
        # and blocking one of those on a question it cannot hear would turn a warning into a bug.
        # Starting a new conversation or picking a different one is a deliberate action whose cost
        # the user already chose, so those never ask either.
        if (need_new and sig_changed and confirm_respawn is False and not new_session
                and not (session and session != (live.session_id or ""))):
            warn = _respawn_warning(live, model, diff)
            if warn:
                return {"ok": False, "confirm_respawn": warn, "error": warn["message"]}
        if need_new:
            if new_session:
                resume = None
            elif session:
                resume = session
            elif live is not None and live.session_id:
                resume = live.session_id
            else:
                resume = newest_session
            # BUILT AND CHECKED BEFORE THE OLD PROCESS IS STOPPED. A launch that cannot succeed
            # must not cost the session it was going to replace; see _launch_problem.
            # The signature keeps the INSTALLED binary even when the launch uses an older build:
            # it names what the user chose, and a mismatch there would respawn the session again.
            args = _claude_stream_args(_warm_exe(project_id, resume, exe, fork), resume, model,
                                       permission_mode, fork, effort, project_id, cwd, one_m)
            problem = _launch_problem(args)
            if problem:
                return {"ok": False, "error": problem}
            if live is not None:
                _kill_live(live)
                _live.pop(project_id, None)
            _stop_shared(project_id)          # another engine on these very transcripts
            # ...and a terminal still holding this conversation. It outlives its pane on
            # purpose, so leaving the pane WITHOUT pressing "Back to chat" would otherwise
            # leave two processes appending to one transcript.
            try:
                from . import terminal as _term
                _term.close_for_project(project_id)
            except Exception:
                pass
            try:
                live = _spawn_live(project_id, args, cwd, want_sig, one_m, full_1m)
            except Exception as e:
                return {"ok": False, "error": f"failed to launch claude: {e}"}
            _live[project_id] = live
            _last_agent[project_id] = "claude"
            spawned = True

    # "/btw <note>" = a live side-note (see it while working, keep the main task going). Detect and
    # strip the prefix here so both the steering and idle paths carry the clean text.
    ms = message.strip()
    btw = ms.lower().startswith("/btw") and (len(ms) == 4 or ms[4] in " \t")
    core = ms[4:].lstrip() if btw else message
    # If this lands while a turn is already running, inject it live: /btw uses the soft "just be aware,
    # keep going" framing; a bare mid-turn message uses the "adjust course / prioritize" one.
    steering = (not spawned) and _stream_busy(live)
    if steering and (btw or steer) and core:
        # TRUE mid-turn delivery: stdin would only queue this for the NEXT turn. Write the note
        # file instead — the session's PostToolUse hook injects it into the RUNNING turn at the
        # very next tool boundary. If the turn ends first, the reader queues it normally
        # (turn-end fallback below), so it's delivered exactly once either way.
        try:
            _BTW_DIR.mkdir(parents=True, exist_ok=True)
            nf = _btw_note_file(project_id)
            live_notes.put(nf, _steer_wrap(core) if steer else _btw_wrap(core))
            with live.lock:
                live.btw_pending = True
            return {
                "ok": True, "agent": "claude", "streams": True, "session_id": live.session_id,
                "forked": False, "model": model, "permission_mode": permission_mode,
                "pid": live.proc.pid, "cwd": cwd, "steering": True,
                "steer_live": steer, "steer_mode": "live" if steer else "",
                "btw_live": btw, "btw": btw, "btw_mode": "live" if btw else "",
                "pending": live.outstanding + (1 if live.turn_active else 0), "respawned": False,
            }
        except OSError:
            if steer:
                return {"ok": False, "agent": "claude", "error": "Could not deliver the steering update. Use Send to queue it instead."}
            pass    # can't write the note file — fall through to the queued path
    if steering:
        msg_out = _btw_wrap(core) if btw else _steer_wrap(core)
    else:
        # idle: nothing to run alongside — but a /btw is still a SIDE-NOTE, so keep its framing.
        # (Without this it arrived as an ordinary instruction and read like a fresh task, which is
        # why an idle /btw looked like it "wasn't noted".)
        msg_out = _btw_wrap(core) if btw else core
    is_compact = _is_compact_cmd(core) and not steering

    if not _write_msg(live, msg_out, compact=is_compact):
        # THE WRITE FAILED. That is not the same as "the session is dead", and treating it as if
        # it were is what used to kill the agents on a backend restart: an inherited session had
        # no reachable stdin, the write failed, and this line tree-killed a perfectly healthy
        # process - with a fan-out inside it - to make room for a replacement.
        #
        # A session with a keeper cannot reach here while it lives, because a keeper takes
        # messages from any backend. What can still reach here is one started before the keeper
        # existed. So: kill only what is already dead, and if it is alive with agents owed a
        # result, refuse rather than take the decision on the user's behalf.
        alive_now = live.proc.poll() is None
        if alive_now:
            blocked = _agents_block(project_id, "Restarting this session to deliver the message")
            if blocked:
                return {"ok": False, "error": blocked}
        old_sid = live.session_id
        resume2 = session or old_sid or newest_session
        r_args = _claude_stream_args(_warm_exe(project_id, resume2, exe, fork), resume2, model,
                                     permission_mode, fork, effort, project_id, cwd, one_m)
        problem = _launch_problem(r_args)
        if problem and alive_now:
            return {"ok": False, "error": problem}     # a live process is kept, not traded for nothing
        if not alive_now:
            _force_kill_tree(getattr(live.proc, "pid", 0))   # make sure a dying one cannot linger
        else:
            _kill_live(live)                                 # orderly: closes the log, drops the mail
        with _live_lock:
            if _live.get(project_id) is live:
                _live.pop(project_id, None)
            try:
                live = _spawn_live(project_id, r_args, cwd, want_sig, one_m, full_1m)
            except Exception as e:
                return {"ok": False, "error": f"failed to relaunch claude: {e}"}
            _live[project_id] = live
            spawned = True
        # fresh process ⇒ nothing in-flight to steer; send the clean (prefix-stripped) message
        if not _write_msg(live, core, compact=_is_compact_cmd(core)):
            with _live_lock:
                if _live.get(project_id) is live:
                    _live.pop(project_id, None)
            return {"ok": False, "error": "claude session restarting — send again"}
        steering = False

    return {
        "ok": True, "agent": "claude", "streams": True, "session_id": live.session_id,
        "forked": bool(fork and resume), "model": model, "permission_mode": permission_mode,
        "pid": live.proc.pid, "cwd": cwd, "steering": steering,
        "steer_mode": "queued" if steer else "",
        # a /btw that went down the queued path (idle chat, or the hook file couldn't be written)
        "btw": bool(btw and core), "btw_mode": ("queued" if (btw and core) else ""),
        "pending": live.outstanding + (1 if live.turn_active else 0), "respawned": spawned,
        # "settings" means the context was re-sent because a setting changed the request prefix —
        # the one respawn the user can actually avoid, and the one nothing used to mention.
        "respawn_reason": ("settings" if (spawned and sig_changed) else ""),
        # changes that wait, because this conversation is busy or its background agents still work
        "settings_waiting": (diff if (sig_changed and not spawned) else []),
    }


# --- multi-agent ("both agents in one chat") companions ----------------------
_companion_out: dict[str, dict] = {}   # project_id -> {agent_id: {"text","ts","running"}}


def set_companion(project_id: str, agent: str, text: str, running: bool) -> None:
    _companion_out.setdefault(project_id, {})[agent] = {"text": text, "ts": time.time(), "running": running}


def companion_state(project_id: str) -> dict:
    """Latest output of each co-agent (Codex/…) for this project — shown in the feed."""
    return _companion_out.get(project_id, {})


def _companion_context(project_id: str, companion_ids: list[str]) -> str:
    """The co-agents' last outputs, appended to the primary's prompt so it 'sees' them."""
    prev = companion_state(project_id)
    chunks = []
    for c in companion_ids:
        t = ((prev.get(c) or {}).get("text") or "").strip()
        if t and not t.startswith("("):
            chunks.append(f"\n\n[{c} (your co-agent) wrote last turn — take it into account]:\n{t[:4000]}")
    return "".join(chunks)


def _last_assistant_text(project_id: str) -> str:
    try:
        from . import mission
        fb = mission.project_feed(project_id, limit=40)
        for e in reversed(fb.get("lines", []) or []):
            if e.get("kind") == "text" and (e.get("text") or "").strip():
                return e["text"]
    except Exception:
        pass
    return ""


def _companion_prompt(user_message: str, peer_resp: str, comp: str) -> str:
    parts = [f"You are {comp}, collaborating with Claude in the SAME workspace and chat — you are peers "
             f"(not a fallback). The user's message:\n{user_message}\n"]
    if peer_resp:
        parts.append(f"\nClaude (your co-agent) just responded:\n---\n{peer_resp[:6000]}\n---")
    parts.append("\nReview Claude's response and the task: confirm what's correct, catch mistakes or gaps, and "
                 "add your own perspective or a better approach. Be concise and complementary — build on it, "
                 "don't just repeat it.")
    return "".join(parts)


def _run_one_companion(project_id: str, cwd: str, user_message: str, peer_resp: str,
                       comp: str, model: str, effort: str, permission_mode: str) -> None:
    from . import agents
    set_companion(project_id, comp, "(reviewing…)", running=True)
    if comp == "codex":
        # through the Codex app-server: signed-in, current models, a read-only throwaway thread
        from . import codex_app
        text = codex_app.run_once(cwd, _companion_prompt(user_message, peer_resp, comp), model, effort)
        set_companion(project_id, comp, text or "[no output]", running=False)
        return
    # An alternate engine (Kimi, Qwen, a user-added provider) IS the claude CLI, pointed at
    # another endpoint — build_args has no entry for it, so route it explicitly.
    alt = alt_agent(comp)
    env = None
    if alt:
        prefix, keyname, need_key = alt
        from . import keychain
        if need_key and not keychain.has_key(keyname):
            set_companion(project_id, comp, f"[{need_key}]", running=False)
            return
        exe = agents.detect("claude")
        env = {**os.environ, **_alt_env(prefix, model)}
    else:
        exe = agents.detect(comp)
    if not exe:
        sp = agents.spec(comp) or {}
        set_companion(project_id, comp,
                      f"[{sp.get('name', comp)} isn't installed/logged-in here. Install it to enable review: "
                      f"{sp.get('install_cmd', '')}]", running=False)
        return
    prompt = _companion_prompt(user_message, peer_resp, comp)
    if alt:
        args = [exe, "--print", "--permission-mode", permission_mode or "default"]
        # A co-agent used to get NO system-prompt notes at all, so it grepped the repo blind while
        # the primary agent had the graph. Give it the same instruction.
        if settings.get("cc_graphify"):
            args += ["--append-system-prompt", _graphify_note()]
        args += [prompt]
    else:
        # codex / gemini / cursor run a different harness with no system-prompt flag — the only
        # channel is the prompt itself, so the instruction rides in front of it.
        if settings.get("cc_graphify"):
            prompt = _graphify_note() + "\n\n---\n\n" + prompt
        args = agents.build_args(comp, exe, prompt, cwd, model=model, effort=effort,
                                 permission_mode=permission_mode)
    nf = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        # stdin MUST be closed: codex reads the prompt from stdin when one is attached
        # ("Reading additional input from stdin..."), so an inherited stdin hangs the
        # co-run until the 15-minute timeout instead of answering.
        r = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=900,
                           stdin=subprocess.DEVNULL, creationflags=nf, env=env)
        text = (r.stdout or "").strip()
        if r.returncode != 0 and (r.stderr or "").strip():
            text = (text + "\n\n[stderr] " + r.stderr.strip()).strip()
        set_companion(project_id, comp, text or "[no output]", running=False)
    except subprocess.TimeoutExpired:
        set_companion(project_id, comp, "[timed out after 15 min]", running=False)
    except Exception as e:  # noqa: BLE001
        set_companion(project_id, comp, f"[error running {comp}: {e}]", running=False)


def _run_companions(project_id: str, cwd: str, user_message: str, companions: list[dict]) -> None:
    """After Claude finishes its turn, run each co-agent to review/complement that turn."""
    t0 = time.time()
    while not is_sending(project_id) and time.time() - t0 < 8:
        time.sleep(0.3)                       # wait for Claude's turn to actually start
    t0 = time.time()
    while is_sending(project_id) and time.time() - t0 < 900:
        time.sleep(0.5)                       # …then for it to finish
    time.sleep(1.0)                           # let the transcript flush
    peer = _last_assistant_text(project_id)
    for comp in companions:
        cid = comp.get("id")
        if not cid or cid == "claude":
            continue
        _run_one_companion(project_id, cwd, user_message, peer, cid,
                           comp.get("model", "default"), comp.get("effort", "default"),
                           comp.get("permission_mode", "default"))


def _plan_note() -> str:
    """Told to a session that starts in plan mode.

    A headless session does not get `ExitPlanMode`, so the agent cannot leave plan mode by
    itself. Without being told, it hunts for the tool, fails, and then gives the advice that
    fits a terminal -- press Shift+Tab -- which does nothing in the Studio, where the mode
    lives in the composer. One session burned four tool searches and a turn on exactly
    that."""
    return "\n".join((
        "PLAN MODE IS ON, and you cannot turn it off from in here.",
        "There is no ExitPlanMode tool in this session -- do not search for it, and do not "
        "tell the user to press Shift+Tab. That is terminal advice and this is not a "
        "terminal.",
        "Every write is refused while this lasts: Edit, Write, NotebookEdit, and any Bash "
        "that changes a file. Reading, searching and read-only commands all work.",
        "So: research the task, write the phase list, and set out the plan you would carry "
        "out. Then stop, and say plainly that the plan is ready and that the user leaves "
        "plan mode with the mode control under the chat box, next to the send button. The "
        "change takes effect on the next message. Do not start the work until it has.",
    ))


def forced_mode(mode: str, agent: str = "claude") -> str:
    """Plan mode, when Settings says every session must start there.

    Applied in the backend rather than the composer because a message can arrive from the chat, a
    scheduled send or a rewind, and a rule the user set once should hold for all three. Only the
    Claude Code engine understands "plan" -- Codex and the other terminal CLIs have their own
    approval vocabulary, so they keep whatever was sent."""
    if not settings.get("cc_force_plan"):
        return mode
    return "plan" if (agent == "claude" or alt_agent(agent)) else mode


def _snapshot_before_turn(project_id: str, message: str, agent: str = "",
                          has_images: bool = False) -> None:
    """Snapshot the project before an agent turn — at ONE door, for EVERY engine.

    The snapshot used to be taken inside the Claude branch and, separately, inside the Codex one,
    so DeepSeek never took one at all: its adapter returns from `send()` before the line that
    Claude's path reaches (see `deepseek_session.send`). Its pane therefore had a Checkpoints tab
    with nothing in it, forever. A feature that is per-engine by accident is the same bug class as
    a button that only works for Claude, so the call lives here, above the dispatch, and the two
    old call sites are gone.

    Background thread: the scan must never delay the send. Failures are swallowed on purpose — a
    checkpoint that cannot be taken must not refuse the turn.
    """
    text = (message or "").strip()
    if not text and not has_images:
        return
    try:
        from . import checkpoints
        threading.Thread(target=checkpoints.create, args=(project_id,),
                         kwargs={"label": (text[:80] or "attached image"), "kind": "turn",
                                 "agent": agent or ""}, daemon=True).start()
    except Exception:
        pass


def _engine_busy(project_id: str, agent: str) -> bool:
    """Is a turn already running for THIS engine on this project (so a new message steers it)?"""
    try:
        alt = alt_agent(agent)
        fid = (alt[0] + project_id) if alt else engines.for_agent(agent).feed_id(project_id)
        return is_sending(fid)
    except Exception:
        return False


def _tells_phone(fn):
    """A phone answers a chat with the settings its last message used (phone.note_send)."""
    names = inspect.signature(fn)

    @functools.wraps(fn)
    def send(*args, **kw):
        res = fn(*args, **kw)
        if isinstance(res, dict) and res.get("ok"):
            try:
                a = names.bind(*args, **kw)
                a.apply_defaults()
                a = a.arguments
                from . import phone
                phone.note_send(engines.bare_folder(a["project_id"]), a["agent"], a["model"], a["permission_mode"], a["effort"])
            except Exception:
                pass                       # never fail a message that was already sent
        return res
    return send


@_tells_phone
def send(
    project_id: str,
    message: str,
    model: str = "default",
    permission_mode: str = "",
    fork: bool = False,
    images: Optional[list[str]] = None,
    effort: str = "default",
    agent: str = "claude",
    new_session: bool = False,
    session: str = "",
    path: str = "",
    thinking: bool = False,
    companions: Optional[list[dict]] = None,
    steer: bool = False,
    one_m_req: Optional[bool] = None,
    confirm_respawn: Optional[bool] = None,
) -> dict:
    from . import agents
    # WHICH ENGINE IS ABOUT TO WRITE, read before the alt remap below renames it to "claude". The
    # turn's checkpoint is labelled with this, not with the engine the plumbing ends up running.
    engine = agent
    # NO MODE NAMED: the one picked for this folder, from any device (session_modes.py). A remote
    # browser that never picked one must not restart a full-access session in "acceptEdits".
    from . import session_modes
    permission_mode = session_modes.resolve(project_id, agent, permission_mode,
                                            "full" if agent in ("codex", "deepseek-harness", "antigravity") else "acceptEdits")
    # /steer and the button use the same path. Validate before snapshots/BOOST/companions.
    command = re.match(r"^\s*/steer(?:\s+|$)", message or "", flags=re.I)
    if command:
        steer = True
        message = message[command.end():]
    if steer:
        if agent not in ("claude", "codex"):
            return {"ok": False, "error": "Steer is available for Claude and Codex.", "agent": agent}
        if not (message or "").strip() and not images:
            return {"ok": False, "error": "empty steering update", "agent": agent}
        if new_session or fork or not _engine_busy(project_id, agent):
            return {"ok": False, "error": "Steer needs a running turn in this conversation. Use Send instead.", "agent": agent}
        if agent == "claude" and not settings.get("cc_streaming", True):
            return {"ok": False, "error": "Claude steering requires streaming mode.", "agent": agent}

    # THE MONEY GUARD, and it now covers what its own comment always claimed. Nothing used to stop
    # an agent turn on cost: the app's only cap, `monthly_spend_cap_usd`, was checked in
    # `jobs/queue._preflight` for paid ASSET-generation jobs only, and agent turns — the larger
    # number by two orders of magnitude here — were covered by nothing at all. It was then put at
    # "this one door ... every engine reaches", but the Codex and DeepSeek branches below RETURN
    # from this function, so the guard sat under them and neither engine was ever checked. Moved
    # above the dispatch so the sentence is true.
    try:
        from . import spend
        over = spend.over_cap()
        if over:
            return {"ok": False, "error": over, "agent": agent}
    except Exception:
        pass

    # ...and the pre-turn snapshot, for the same reason and by the same move. It is handed the
    # message AS THE USER WROTE IT — a checkpoint label is about their words, not about what
    # BOOST removed from the copy that actually leaves the machine.
    # Not for a message that STEERS a turn already running on this engine — that turn's checkpoint
    # was taken when it started, and the files are mid-edit now — and not for /compact, which edits
    # nothing. (An unchanged folder is also not written twice: see checkpoints.create.)
    if not steer and not _engine_busy(project_id, agent) and not _is_compact_cmd(message or ""):
        _snapshot_before_turn(project_id, message, engine, has_images=bool(images))

    # BOOST, at the one door every engine comes through — the same reason the money guard above
    # was moved here. The compression and the local-index lookup apply to the OUTGOING copy only,
    # and both are cache-safe by construction: a user message sits BELOW the provider's cache
    # breakpoint, so rewriting it cannot invalidate the cached prefix above it.
    boost_info: dict = {"applied": False, "saved_tokens": 0}
    try:
        from . import boost as _boost
        if _boost.enabled():
            boost_info = _boost.prepare(project_id, message, engine=engine, cwd=path or "")
            message = boost_info.get("message") or message
    except Exception:
        boost_info = {"applied": False, "saved_tokens": 0}   # a saving never fails a send

    # Every engine but Claude starts its turn through its adapter (engines.py). Everything above —
    # the money guard, the checkpoint, BOOST — has already run for all of them.
    eng = engines.for_agent(agent)
    if eng is not engines.CLAUDE:
        res = eng.start_turn(project_id, message, model=model, permission_mode=permission_mode,
                             images=images, effort=effort, new_session=new_session,
                             session=session, path=path, steer=steer)
        return {**res, "boost": boost_info} if isinstance(res, dict) else res
    if images:
        refs = "\n".join(f"  {i + 1}. {p}" for i, p in enumerate(images))
        message = (message.strip() + "\n\nAttached screenshot(s) — please Read these image files:\n" + refs).strip()
    if thinking and not steer and (agent == "claude" or alt_agent(agent)):
        message = (message.strip() + "\n\nultrathink").strip()  # max extended-thinking budget
    if not message.strip():
        return {"ok": False, "error": "empty message"}

    permission_mode = forced_mode(permission_mode, agent)

    # Kimi K3 / Qwen = the SAME Claude Code engine pointed at that vendor's Anthropic-compatible
    # API, in an isolated session universe (the "<engine>--" id prefix). After this remap the whole
    # streaming/feed/live/effort/btw pipeline below is reused verbatim — which is why an alternate
    # engine's messages render in the feed exactly like Claude's.
    alt = alt_agent(agent)
    if alt:
        from . import keychain
        prefix, keyname, need_key_err = alt
        if need_key_err and not keychain.has_key(keyname):
            return {"ok": False, "needs_install": True, "agent": agent, "error": need_key_err}
        project_id = prefix + project_id
        agent = "claude"

    sp = agents.spec(agent)
    if sp is None:
        return {"ok": False, "error": f"unknown agent {agent!r}", "agent": agent}
    exe = agents.detect(agent)
    if not exe:
        return {"ok": False, "needs_install": True, "agent": agent,
                "error": f"{sp['name']} not found. Install it: {sp['install_cmd']}"}

    resolved_cwd, newest_session = _resolve(project_id)
    if resolved_cwd and not Path(resolved_cwd).exists() and path and Path(path).exists():
        resolved_cwd = path   # renamed project: the UI's root path is the live truth
    # for a freshly-opened folder with no Claude project yet, start a session in it
    cwd = resolved_cwd or (path if (path and Path(path).exists()) else None)
    if not cwd or not Path(cwd).exists():
        return {"ok": False, "error": "could not resolve this project's folder on disk"}
    if not resolved_cwd:
        # brand-new folder → begin a fresh Claude session here, BUT if we already have a
        # live session for it, keep streaming into that (the transcript just hasn't been
        # written yet) instead of respawning and dropping the in-flight queue
        live_now = _live.get(project_id)
        if not (live_now is not None and live_now.alive):
            new_session = True

    # WHICH CONVERSATION THIS TURN REALLY CONTINUES. It was `session or newest_session`, and that
    # can name a DIFFERENT chat from the one the streaming path resumes: with a live process for A,
    # a send that merely *mentions* B pins B (just above) while `_send_streaming` still resumes A —
    # so B's window was launched on A and then written over A's own record (found by review,
    # 2026-11-16; no parked value or concurrency needed). The live process's conversation wins,
    # by the SAME rule `_send_streaming` uses to pick `resume`, so both halves agree on which chat
    # this is. A dead entry is ignored here exactly as `_send_streaming` pops it.
    live_now = _live.get(project_id)
    live_sid = ""
    if (live_now is not None and live_now.alive
            and (live_now.proc is None or live_now.proc.poll() is None)):
        live_sid = live_now.session_id or ""
    session_id = None if new_session else (session or live_sid or newest_session)
    if session_id and not new_session:
        # the user picking a conversation (or us resuming the pinned one) makes it THE
        # active chat for this project, so later plain sends stay on it
        mission.remember_active_session(project_id, session_id)

    # THE CONTEXT WINDOW IS DECIDED HERE, ONCE PER CONVERSATION (D6), and before the model string is
    # built — the `[1m]` suffix rides that string. It has to come AFTER the conversation is known
    # (the choice belongs to the conversation, not to the process) and the resolved value then
    # travels with the launch, so the environment gate (`_claude_context_env`) cannot disagree with
    # the model the CLI was handed.
    one_m: Optional[bool] = None
    # `fresh` and `park_choice` are defined OUT HERE, before the branch, because the one-shot launch
    # far below reads them — and an alt engine (Kimi/Qwen/custom provider) never enters this branch
    # at all. Reading `fresh` there raised UnboundLocalError AFTER the process had been spawned and
    # registered: a launched turn that then threw (found by review, 2026-11-16).
    fresh = new_session or not session_id
    park_choice = False
    # THE WHOLE 1M, UNCAPPED, only for a conversation the user STARTED with an explicit "1M context"
    # (one_m_req True). "Use setting" keeps the compact cap; that is the economy default. A fork
    # inherits its parent's choice, because it continues the same work.
    full_1m = False
    if agent == "claude" and not mission.alt_prefix(project_id):
        if fresh:
            # a NEW conversation takes the caller's explicit choice, or the setting as its default
            one_m = bool(one_m_req) if one_m_req is not None else bool(settings.get("cc_1m", True))
            full_1m = one_m_req is True
        else:
            one_m = _resolve_window(project_id, session_id or "", False)
            full_1m = bool(one_m) and mission.full_window(project_id, session_id or "")
            if one_m_req is not None and bool(one_m_req) != one_m:
                # It cannot be changed by sending into a live conversation: the window is fixed at
                # launch, and changing it mid-conversation IS the cache re-write this decision
                # exists to prevent. Log it rather than obeying (which would respawn) or failing
                # the send (which would lose the user's message).
                print("[window] %s: %s is fixed for this conversation; start a new one to change it"
                      % (project_id, "1M" if one_m else "200k"), flush=True)
        model = _apply_1m(model, one_m)
        # NO PARKING HERE. The streaming path records the choice against the real conversation id
        # as soon as the CLI reports it (the init handler), so a parked guess would only be an
        # orphan waiting to be misattributed. The one-shot path has no init event, so IT parks —
        # after its launch succeeds (see below), which is the only place `park_choice` is used.
        park_choice = bool(fresh and one_m is not None)
        # (kimi/qwen: model rides ANTHROPIC_MODEL in the spawn env instead)

    # (the pre-turn snapshot is taken at the top of `send()`, for every engine — see
    # `_snapshot_before_turn`. It used to live here, which is why DeepSeek never had one.)

    # Graphify toggle: keep this workspace's code knowledge-graph fresh in the background so
    # Claude can query it instead of grepping. Code-only (AST) → zero tokens/Claude usage;
    # debounced + rate-limited + non-blocking, so it never delays the send.
    if agent == "claude" and settings.get("cc_graphify"):
        try:
            from . import graphify_index
            graphify_index.refresh(cwd)
        except Exception:
            pass

    # dual-agent: run the enabled co-agents too. Prepend their last outputs so the primary
    # 'sees' them, then after the primary's turn run each co-agent to review/complement it.
    #
    # THE THREAD STARTS ONLY ONCE THE SEND IS ACCEPTED. It used to start right here, ABOVE the
    # send, and nothing ever looked at whether the send happened. `_send_streaming` has several
    # ways to refuse — a launch that cannot succeed, an agent still owed a result, a restart it
    # declined, a busy session — and every one of them still bought a full billed turn per
    # co-agent, for a primary turn that never ran. Each companion is its own model run, so a pane
    # with two co-agents paid twice for nothing, repeatedly.
    comps = [c for c in (companions or []) if not steer and isinstance(c, dict) and c.get("id") and c.get("id") != agent]
    user_msg = message
    if agent == "claude" and comps:
        ctx = _companion_context(project_id, [c["id"] for c in comps])
        if ctx:
            message = message + ctx

    def _start_companions(out: dict) -> dict:
        """Co-agents follow a primary turn that actually started — never a refused send."""
        if comps and isinstance(out, dict) and out.get("ok"):
            threading.Thread(target=_run_companions, args=(project_id, cwd, user_msg, comps),
                             daemon=True).start()
        # BOOST's own report rides EVERY accepted send through here, whatever path produced it.
        # The streaming session is the common one and returns from its own branch, so attaching
        # this at only one return left the saving invisible on the path users actually take —
        # and a saving nobody can see is indistinguishable from one that never happened.
        if isinstance(out, dict) and boost_info.get("applied"):
            out = {**out, "boost": boost_info}
        return out

    # Claude: stream the message into a persistent session so several can be fired
    # back-to-back without a respawn (VS Code-style). Other CLIs run one-shot.
    if agent == "claude" and settings.get("cc_streaming", True):
        if not new_session and not steer:
            message += delegation.hint(project_id, cwd, user_msg)
        return _start_companions(
            _send_streaming(project_id, message, cwd, model, permission_mode, fork,
                            effort, exe, new_session, session, newest_session, steer=steer,
                            one_m=one_m, confirm_respawn=confirm_respawn, full_1m=full_1m))

    # one-shot path (non-claude agents, or streaming disabled) — reject if busy
    if is_sending(project_id):
        return {"ok": False, "error": "a turn is already running for this project"}

    if agent == "claude":
        args = _claude_args(exe, message, session_id, model, permission_mode, fork, effort, project_id,
                            one_m)
    else:
        # Codex / Gemini / Cursor have no --append-system-prompt, so the graph instruction has to
        # ride in the message. Without this, switching agent silently dropped it and that agent
        # re-discovered the repo by grep — the exact waste the graph exists to remove.
        msg = (_graphify_note() + "\n\n---\n\n" + message) if settings.get("cc_graphify") else message
        args = agents.build_args(agent, exe, msg, cwd, model=model, effort=effort, permission_mode=permission_mode)

    # Bypass npm .cmd batch shims on Windows (they mangle newlines/%VARS%/spaces).
    node_cmd = _resolve_node_shim(args[0])
    if node_cmd:
        args = [*node_cmd, *args[1:]]

    logf = open(SESS_DIR / f"{project_id}.log", "wb", buffering=0)
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
    try:
        proc = subprocess.Popen(
            args, cwd=cwd, stdout=logf, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, creationflags=flags,
            # same gate as the streaming path, or the subagent instruction is dropped here
            env={**(with_memory(dict(os.environ)) if agent == "claude" else os.environ),
                 "CLAUDE_CODE_ENABLE_APPEND_SUBAGENT_PROMPT": "1",
                 **(_claude_context_env(one_m) if agent == "claude" else {}),
                 **({"CLAUDE_CODE_ENABLE_TODO_TOOLS": "1"} if settings.get("cc_phases", True) else {})},
        )
    except Exception as e:
        try:
            logf.close()
        except Exception:
            pass
        return {"ok": False, "error": f"failed to launch {sp['name']}: {e}"}
    _procs[project_id] = proc
    _logfiles[project_id] = logf
    _last_agent[project_id] = agent
    # A ONE-SHOT LAUNCH HAS NO INIT EVENT, so nothing will ever tell us the conversation id it just
    # created. Park the choice now that the launch has actually SUCCEEDED, for the first send that
    # identifies it (D6). Parking BEFORE the launch is what produced orphans whenever it failed,
    # and an orphan is what gets misattributed to the next unrecorded conversation.
    if park_choice:
        mission.remember_pending_window(project_id, one_m)
    return _start_companions({
        "ok": True, "agent": agent, "streams": sp.get("streams", False),
        "session_id": session_id, "forked": bool(fork and session_id),
        "model": model, "permission_mode": permission_mode, "pid": proc.pid, "cwd": cwd,
    })


def _send_codex(project_id: str, message: str, model: str, permission_mode: str,
                images: Optional[list[str]], effort: str, new_session: bool, session: str,
                path: str, steer: bool = False) -> dict:
    """Codex goes through its own app-server (codex_app.py): signed in there, its own models,
    one conversation per folder, streamed into the feed under "codex--<folder>". Pictures travel
    as pictures, not as a list of paths to read."""
    from . import codex_app
    project_id = codex_app.bare(project_id)
    cwd = path if (path and Path(path).is_dir()) else None
    if not cwd:
        cwd = codex_app.known_cwd(project_id) or None
    if not cwd:
        rc, _ = _resolve(project_id)
        cwd = rc if (rc and Path(rc).is_dir()) else None
    if not cwd:
        return {"ok": False, "agent": "codex", "error": "could not resolve this project's folder on disk"}
    # "/btw" is Claude's side-note channel; a message sent while Codex works steers the turn anyway,
    # so the word itself would only reach Codex as text
    message = re.sub(r"^\s*/btw\b[ \t]*", "", message or "", flags=re.I)
    if not (message or "").strip() and not images:
        return {"ok": False, "error": "empty message"}
    # (the pre-turn snapshot is taken at the top of `send()`, for every engine.)
    if settings.get("cc_graphify"):
        try:
            from . import graphify_index
            graphify_index.refresh(cwd)
        except Exception:
            pass
    if not new_session and not steer:
        message += delegation.hint("codex--" + project_id, cwd, message)
    return codex_app.send(project_id, message, cwd, model=model, effort=effort, mode=permission_mode,
                          images=images, new_session=new_session, session=session,
                          fast=bool(settings.get("codex_fast")), planner=bool(settings.get("codex_planner")),
                          steer=steer)


def cancel(project_id: str) -> dict:
    """Stop the turn running in this feed, whichever engine it belongs to."""
    return engines.for_feed(project_id).cancel(project_id)


def _claude_cancel(project_id: str) -> dict:
    live = _live.pop(project_id, None)
    if live is not None:
        _kill_live(live)   # killing ends the turn; next send resumes the same conversation
        return {"ok": True, "killed": "live"}
    p = _procs.get(project_id)
    if p and p.poll() is None:
        _kill_proc_tree(p)
    _reap(project_id)
    return {"ok": True}


# --- handing the conversation to a real terminal ---------------------------
#
# The chat and the terminal are not two conversations. Both resume the same session id and
# both append to the same transcript on disk, which is also exactly why only ONE of them may
# be alive at a time -- see _stop_shared for why interleaved writes corrupt a history.
#
# So this is a handoff, not a split screen: stop the streaming session, start the TUI on the
# id it was holding. Close the terminal and the next send resumes that same id, with
# everything typed in the terminal already sitting in the feed.

# Flags that only mean something to a headless session. The terminal's args ARE the streaming
# args with these removed, so the model, the effort, the permission mode and every system note
# are identical to what the chat would have been given. Hand-building a second list is how the
# two drift apart, and a terminal that behaves differently from the chat is worse than none.
_HEADLESS_FLAGS = {"-p", "--include-partial-messages", "--verbose"}
_HEADLESS_PAIRS = {"--input-format", "--output-format"}


def _tui_args(stream_args: list[str]) -> list[str]:
    out: list[str] = []
    drop_next = False
    for a in stream_args:
        if drop_next:
            drop_next = False
            continue
        if a in _HEADLESS_PAIRS:
            drop_next = True          # the flag AND its value
            continue
        if a in _HEADLESS_FLAGS:
            continue
        out.append(a)
    # --agents reads a FILE only in print mode. In the terminal the same object goes inline, and the
    # line is fitted again. If it still cannot fit, the terminal gets studio-sonnet only.
    if "--agents" in out:
        i = out.index("--agents") + 1
        if i < len(out) and not out[i].lstrip().startswith("{"):
            try:
                obj = json.loads(Path(out[i]).read_text(encoding="utf-8"))
                out[i] = json.dumps(obj, separators=(",", ":"))
                out = _fit_command_line(out)
            except (OSError, ValueError):
                out[i] = json.dumps(_STUDIO_SUBAGENTS)
            if os.name == "nt" and _cmdline_len(out) > _CMDLINE_MAX:
                out[out.index("--agents") + 1] = json.dumps(_STUDIO_SUBAGENTS)
    return out


def become_terminal(project_id: str, cols: int = 100, rows: int = 30, model: str = "default",
                    permission_mode: str = "default", effort: str = "default",
                    session: str = "", fresh: bool = False, cwd_hint: str = "") -> dict:
    """Stop this project's streaming session and open its conversation in a real terminal.

    `fresh` and `session` mirror the chat's own conversation picker. Without them the terminal
    always reopened the pinned conversation — so asking for a NEW chat and then opening the
    terminal handed you the old one back, and on a long history that replay is what left the
    pane blank.
    """
    from . import terminal          # local: terminal.py depends on nothing here, keep it that way

    ok, why = terminal.available()
    if not ok:
        return {"ok": False, "error": why}

    # Already open? Hand back the SAME terminal.
    #
    # Leaving the tab unmounts the pane, which loses the terminal id, so coming back asked for a
    # terminal again — and got a second CLI resumed on the same conversation. Two of them then
    # append to one transcript and the turn you were waiting on stops making sense. Reattaching
    # is also what you want anyway: the work carried on while you were away, and the scrollback
    # replays it. "Restart" in the pane header is the way to a genuinely new one.
    running = terminal.for_project(project_id)
    if running:
        return {"ok": True, "id": running, "label": "Claude Code", "reused": True}

    if mission.alt_prefix(project_id):
        return {"ok": False, "error": "This opens the Claude Code terminal. Switch the chat back "
                                      "to Claude first, then hand the conversation over."}
    # Guard, not a courtesy: stopping mid-turn throws away the answer being written, and the
    # transcript would carry a half-finished turn into the terminal.
    # Same reason, different door: the handoff STOPS the streaming session, and the agents are
    # inside it. The terminal will still be there in a minute.
    blocked = _agents_block(project_id, "Handing the conversation to a terminal stops this "
                                        "session, which")
    if blocked:
        return {"ok": False, "error": blocked}
    if is_sending(project_id):
        return {"ok": False, "error": "A turn is running. Wait for it to finish, or press Stop "
                                      "first — switching now would lose the answer being written."}
    exe = find_claude()
    if not exe:
        return {"ok": False, "error": "claude was not found on this machine."}
    cwd, session_id = _resolve(project_id)
    # A folder the chat has never run in has no transcript to read a cwd from, and that is the
    # ordinary case for "new project, straight to the terminal". The workspace knows the path.
    cwd = cwd or cwd_hint
    if not cwd:
        return {"ok": False, "error": "This project has no folder on disk yet."}
    if fresh:
        session_id = None          # a new conversation means new — not the last one, resumed
    elif session:
        session_id = session       # the conversation picked in the chat's own dropdown

    # The same per-conversation window as a chat launch (D6), resolved once and used by BOTH the
    # model string and the environment gate — a terminal that opened a 1M conversation must not be
    # handed the 200k bound just because the global switch moved since.
    # `_term_new` is `_resolve_window`'s own notion of "this starts a conversation", and the parking
    # below uses the SAME expression: `fresh` alone missed the default case of an empty workspace
    # with no session to resume, which is also a fresh conversation (found by review, 2026-11-16).
    _term_new = fresh or not session_id
    _term_1m = _resolve_window(project_id, session_id or "", _term_new)

    # One owner. Ours, any other engine pointed at the same transcripts, and any terminal that
    # exited or was left behind (for_project above only matches a LIVE one).
    cancel(project_id)
    _stop_shared(project_id)
    terminal.close_for_project(project_id)

    args = _tui_args(_claude_stream_args(exe, session_id, _apply_1m(model, _term_1m), permission_mode,
                                         False, effort, project_id, cwd, _term_1m))
    # A .cmd shim is a batch file, so it needs its interpreter; a real .exe is spawned directly.
    if os.name == "nt" and str(args[0]).lower().endswith((".cmd", ".bat")):
        args = [os.environ.get("COMSPEC") or "cmd.exe", "/c", *args]

    # Measured, not assumed: a claude spawned from inside another claude session inherits
    # CLAUDE_CODE_CHILD_SESSION and then runs with transcript saving OFF. The transcript IS the
    # handoff, so that one inherited variable would make everything typed here vanish on the way
    # back to the chat -- silently, with the terminal looking perfectly healthy.
    # ASSET_STUDIO_CC is stripped, not merely left unset: the backend does not carry it, but
    # anything the backend was itself launched from might, and it would then be INHERITED here.
    # It marks "a Studio live-stream process" and is the invariant reaping relies on.
    _drop = {"CLAUDE_CODE_CHILD_SESSION", "ASSET_STUDIO_CC"}
    env = {k: v for k, v in os.environ.items() if k not in _drop}
    # Everything _spawn_live sets, because a note in the system prompt is only half of a feature
    # and the other half rides here. Subagents need the first key to inherit their prompt; the
    # Phases panel needs the second, or the terminal is TOLD about a panel it has no tool to fill.
    env["CLAUDE_CODE_ENABLE_APPEND_SUBAGENT_PROMPT"] = "1"
    env.update(_claude_context_env(_term_1m))
    with_memory(env)
    if settings.get("cc_phases", True):
        env["CLAUDE_CODE_ENABLE_TODO_TOOLS"] = "1"
    # Deliberately NOT ASSET_STUDIO_CC=1: that marker means "a Studio live-stream process", and
    # it is what makes reaping and adoption safe. A terminal is neither.

    r = terminal.create(args, cwd, cols, rows, label="Claude Code", env=env,
                        owns_project=project_id)
    if r.get("ok"):
        r["session_id"] = session_id or ""
        r["cwd"] = cwd
        if _term_new:
            # The terminal owns the CLI, so there is no init event for us to read the new
            # conversation id from — park the choice for the first send that identifies it (D6).
            # PARKED ONLY NOW, after the launch really happened: parking before `terminal.create`
            # left an orphan whenever it failed, and an orphan is exactly the thing that gets
            # misattributed to the next unrecorded conversation (found by review, 2026-11-16).
            mission.remember_pending_window(project_id, _term_1m)
    return r


def _parse_iso_epoch(s: str) -> Optional[float]:
    """ISO-8601 → epoch seconds, tolerant of the 'Z' suffix and fractional seconds that
    Python 3.10's strict fromisoformat rejects."""
    import datetime
    s = (s or "").strip()
    if not s:
        return None
    try:
        return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        pass
    m = re.match(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})", s)   # drop fractional secs / odd tz
    if m:
        try:
            return datetime.datetime.fromisoformat(m.group(1)).replace(
                tzinfo=datetime.timezone.utc).timestamp()
        except Exception:
            return None
    return None


def engine_name(feed_id: str) -> str:
    """A person's name for the engine behind a feed id: "Claude", "Codex", "DeepSeek", "kimi"…"""
    return engines.name_of(feed_id)


def folder_busy(project_id: str, exclude: str = "") -> list[str]:
    """Every feed with a turn RUNNING in this project's folder, whichever engine it is.

    Two agents can work in one folder — Claude in one pane, Codex or DeepSeek in the other — and
    a file restore does not know whose edits it is overwriting. A checkpoint frames the FOLDER, so
    restoring one while the other agent writes puts that agent's files back under it, mid-turn.
    The restore paths ask this first. `exclude` is the caller's own feed, which it has already
    stopped."""
    return engines.busy_feeds(project_id, exclude=exclude)


def _revert_to_before(project_id: str, msg_ts_iso: str) -> Optional[dict]:
    """Restore the studio checkpoint taken just before the given message's turn, so
    the files go back to how they were when that prompt was originally asked."""
    from . import checkpoints
    epoch = _parse_iso_epoch(msg_ts_iso)
    if epoch is None:
        return None
    best = None
    for ck in checkpoints.list_checkpoints(project_id):   # newest-first
        if float(ck.get("ts", 0) or 0) <= epoch + 2:      # first one at/just-before the turn
            best = ck
            break
    if not best:
        return None
    res = checkpoints.restore(project_id, best["id"])
    return {"checkpoint": best["id"], "label": best.get("label", ""), **res}


def rewind(project_id: str, msg_uuid: str, message: str, model: str = "default",
           permission_mode: str = "", fork: bool = False, effort: str = "default",
           thinking: bool = False, session: str = "", path: str = "",
           restore_files: bool = False) -> dict:
    """Rewind the conversation to a past user message and resume from an edited version
    of it — everything after that message is removed (like editing a message on the web).
    The original transcript is backed up first; optionally also revert file changes."""
    if engines.native(project_id):
        return {"ok": False, "error": "Editing a sent message is not available for %s yet. "
                                      "Send the corrected message as a new one." % engine_name(project_id)}
    if not message.strip():
        return {"ok": False, "error": "empty message"}
    # Putting the FILES back is a folder-wide act. If another engine is mid-turn in this folder,
    # the restore would overwrite what it is writing. Refuse before anything is stopped or cut.
    if restore_files:
        others = folder_busy(project_id, exclude=project_id)
        if others:
            return {"ok": False, "busy": others, "error": (
                "%s is working in this folder right now. Restoring files would overwrite its "
                "edits. Wait for it to finish, or edit the message without restoring files."
                % ", ".join(engine_name(f) for f in others))}
    # WHICH ENGINE OWNS THIS CONVERSATION, and it is not always Claude. The resend below used to
    # name agent="claude" unconditionally. For Kimi/Qwen that is harmless — the "<engine>--" prefix
    # on the id is what selects their environment (see `_alt_env`) — but a "deepseek-harness--" id
    # is NOT a Claude conversation wearing a prefix: `send()` hands that prefix to DeepSeek's own
    # adapter, which rebuilds its thread from this very transcript. Naming Claude tried to run the
    # Claude CLI against DeepSeek's session home, so editing a DeepSeek prompt either failed or
    # started a second, unrelated conversation.
    resend_agent = engines.for_feed(project_id).id
    from . import session_modes
    permission_mode = forced_mode(session_modes.resolve(project_id, "claude", permission_mode))
    _, pdir, _ = mission.project_dir(project_id)
    if not pdir.exists():
        return {"ok": False, "error": "no conversation to rewind for this project"}
    jsonls = list(pdir.glob("*.jsonl"))
    if not jsonls:
        return {"ok": False, "error": "no conversation to rewind"}
    target = None
    if session:
        cand = pdir / f"{os.path.basename(session)}.jsonl"
        if cand.exists() and cand.parent == pdir:
            target = cand
    if target is None:
        target = max(jsonls, key=lambda f: f.stat().st_mtime)

    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except OSError as e:
        return {"ok": False, "error": f"could not read transcript: {e}"}
    cut, msg_ts = None, None
    for i, ln in enumerate(lines):
        if not ln.strip():
            continue
        try:
            o = json.loads(ln)
        except Exception:
            continue
        if o.get("uuid") == msg_uuid and o.get("type") == "user":
            cut, msg_ts = i, o.get("timestamp")
            break
    if cut is None:
        return {"ok": False, "error": "could not find that message in the transcript"}

    # Rewinding respawns the session to re-read the truncated file, which kills the process and
    # any background agent living inside it. Refuse while one is open, the same rule /compact
    # follows, so the edit never silently strands a fan-out.
    blocked = _agents_block(project_id, "Editing a past message restarts the session, which")
    if blocked:
        return {"ok": False, "error": blocked}

    # Drop the engine's in-memory conversation so the next send re-reads the truncated transcript:
    # Claude's live process is killed and respawns on it; DeepSeek's runtime is closed and the
    # thread rebuilt from it. `reset`, not `cancel` — cancel only stops a RUNNING turn, and an edit
    # is made while idle, so an idle DeepSeek runtime used to keep the removed messages.
    engines.for_feed(project_id).reset(project_id)

    def _is_turn(s: str) -> bool:
        try:
            return json.loads(s).get("type") in ("user", "assistant")
        except Exception:
            return False

    prefix = lines[:cut]
    has_context = any(_is_turn(s) for s in prefix if s.strip())
    reverted = _revert_to_before(project_id, msg_ts) if (restore_files and msg_ts) else None

    if has_context:
        # real conversation precedes this message → back up, truncate, and resume from here
        try:
            bdir = DATA_DIR / "rewind_backups" / project_id
            bdir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, bdir / f"{target.stem}-{int(time.time())}.jsonl")
            target.write_text("\n".join(prefix) + "\n", encoding="utf-8")
        except OSError as e:
            return {"ok": False, "error": f"failed to rewind transcript: {e}"}
        res = send(project_id, message, model=model, permission_mode=permission_mode, fork=fork,
                   images=None, effort=effort, agent=resend_agent, new_session=False,
                   session=session, path=path, thinking=thinking)
    else:
        # editing the very first message → nothing to resume; start a fresh conversation
        # (non-destructive: the original session is left intact as an earlier branch)
        res = send(project_id, message, model=model, permission_mode=permission_mode, fork=fork,
                   images=None, effort=effort, agent=resend_agent, new_session=True,
                   session="", path=path, thinking=thinking)

    res["rewound"] = True
    res["removed_from_line"] = cut
    res["reverted_files"] = reverted
    return res
