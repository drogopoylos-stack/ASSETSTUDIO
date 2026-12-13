"""One workbench, two engines: the buttons that were Claude's own.

Every check here is a bug that was reported or found while fixing one — a control that worked on a
Claude pane and did nothing (or something WRONG) on another engine's pane:

  * Checkpoints: `_proj_root` compared the workspace's id with the project index's id as STRINGS.
    The workspace lowercases the drive letter, the index keeps the CLI's casing, so on Windows the
    two never met and every pre-turn snapshot silently failed — for every engine, since the feature
    existed. `data/checkpoints/` held no project directory at all.
  * Checkpoints were only ever taken inside the Claude branch and, separately, the Codex one.
    `_snapshot_before_turn` is now the one door.
  * Phases: the last whole-list phase call has to be found even when it is further back than the
    feed's byte budget.
  * Skills: the panel read `~/.claude/skills` and said so. The library follows the engine now.

Reads settings; writes nothing except one temporary checkpoint store and one temporary transcript
it cleans up.
Run from backend/:  python engine_parity_test.py
"""
import io
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, ".")
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from asset_studio import cc_session, checkpoints, mission, skills, workspace   # noqa: E402

ok = fail = 0


def check(label, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  PASS  " + label)
    else:
        fail += 1
        print("  FAIL  " + label + "   " + str(extra))


# A folder the workspace really has open, so this reads the same on any PC. It used to be one
# machine's id, and four checks below failed everywhere else for no reason but that.
_open = [r["id"] for r in (workspace.roots() or []) if r.get("id")]
SLUG = _open[0] if _open else "d--UserFiles-Desktop-kapow-Asset-Studio"

print("Checkpoints find the folder, whichever way the id is spelled")
# The three spellings the app actually produces for one folder: the workspace's id, Mission
# Control's and a Codex feed id.
spellings = [SLUG, SLUG[0].upper() + SLUG[1:], "codex--" + SLUG]
roots = {}
for pid in spellings:
    roots[pid] = checkpoints._proj_root(pid)
    check("resolves: " + pid, bool(roots[pid]), checkpoints._proj_root(pid))
found = {str(v).lower() for v in roots.values() if v}
check("all three name the SAME folder", len(found) == 1, found)
dirs = {checkpoints._dir(pid).name.lower() for pid in spellings}
check("and one snapshot directory", len(dirs) == 1, dirs)
check("the store is keyed by the bare folder, not the feed",
      "codex--" not in checkpoints._dir("codex--" + SLUG).name,
      checkpoints._dir("codex--" + SLUG).name)

print()
print("The pre-turn snapshot is taken at one door, for every engine")
# The call site, not a call: taking a real snapshot walks the whole project. What matters is that
# it sits ABOVE the per-engine dispatch in `send`, so no engine can return past it.
src = open("asset_studio/cc_session.py", encoding="utf-8").read()
snapshot_at = src.index("_snapshot_before_turn(project_id, message, engine")
# Every engine but Claude now leaves `send` at ONE line: the adapter call (engines.py). Claude's
# turn is the rest of the function, so "above the dispatch" covers every engine.
dispatch_at = src.index("eng.start_turn(", src.index("def send("))
check("the snapshot runs before the engine dispatch", snapshot_at < dispatch_at)
check("there is one dispatch, not a branch per engine", 'if agent == "codex":' not in src)
check("the old per-engine call sites are gone",
      src.count("threading.Thread(target=checkpoints.create") == 1,
      src.count("threading.Thread(target=checkpoints.create"))
check("it is labelled with the engine that is about to write", '"agent": agent or ""' in src)
check("the money guard is above the dispatch too (it used to be dead for both)",
      src.index("over = spend.over_cap()", src.index("def send(")) < dispatch_at)
check("checkpoints record the engine", checkpoints.create.__code__.co_varnames[:4] == ("project_id", "label", "kind", "agent"),
      checkpoints.create.__code__.co_varnames[:4])

print()
print("Phases: the whole-list phase tool")
check("Claude's TodoWrite", mission._phases_from_block(
    [{"type": "tool_use", "name": "TodoWrite",
      "input": {"todos": [{"content": "a", "status": "completed"}]}}]) is not None)
check("a message with no phase tool is not a phase list",
      mission._phases_from_block([{"type": "text", "text": "hi"}]) is None)
check("the constant lists it", "TodoWrite" in mission._PHASE_LIST_TOOLS, mission._PHASE_LIST_TOOLS)
check("the feed renders TodoWrite as a Phases card",
      mission._tool_event({"type": "tool_use", "name": "TodoWrite",
                           "input": {"todos": [{"content": "x", "status": "pending"}]}}, "00:00:00")
      .get("title") == "Phases")

# A long conversation: the plan has to be found even though the last phase call is further behind
# the end of the transcript than the feed's tail reaches.
with tempfile.TemporaryDirectory(prefix="parity-phases-") as tmp:
    big = Path(tmp) / "long.jsonl"
    call = {"message": {"role": "assistant", "content": [
        {"type": "tool_use", "name": "TodoWrite",
         "input": {"todos": [{"content": "deep", "status": "in_progress"}]}}]}}
    filler = {"message": {"role": "assistant", "content": [{"type": "text", "text": "x" * 4000}]}}
    big.write_text("\n".join([json.dumps(call)] + [json.dumps(filler)] * 300) + "\n", encoding="utf-8")
    rows, _iso = mission._last_phase_call(big)
    check("the deep scan finds the last phase call", bool(rows) and rows[0]["content"] == "deep", rows)
    tail_rows = []
    for o in mission._tail_entries_cached(big, 512):
        r = mission._phases_from_block((o.get("message") or {}).get("content"))
        if r:
            tail_rows = r
    check("(the 512 KB tail alone did not — that is why the scan exists)", not tail_rows, tail_rows)

print()
print("Skills: the library follows the engine")
claude_roots = dict((s, d) for s, d in skills._roots_for(SLUG, "claude"))
shared = skills._claude_home() / "skills"
check("Claude reads its own home", "personal" in claude_roots, list(claude_roots))
# Codex reads the shared library too, now. It has no skill loader, so the Studio lists the enabled
# ones in the thread's standing instructions (codex_app._skills_note) - the panel and its switches
# therefore mean the same thing on a Codex pane as on a Claude one.
codex_roots = dict((sc, d) for sc, d in skills._roots_for("codex--" + SLUG, "codex"))
check("Codex reads the shared library, and this project's own",
      "shared" in codex_roots and "project-codex" in codex_roots, list(codex_roots))
check("...and the shared folder is the SAME one Claude loads from",
      str(codex_roots.get("shared")) == str(shared), (codex_roots.get("shared"), shared))
check("a toggle finds the file by walking those roots, not by assuming ~/.claude/skills/<id>",
      "_find_skill_md" in skills.set_skill.__code__.co_names
      or "_find_skill_md" in open("asset_studio/skills.py", encoding="utf-8").read())
# The panel's own switch is the frontmatter flag the engine reads.
check("the flag is the one Claude honours (disable-model-invocation)",
      "disable-model-invocation" in open("asset_studio/skills.py", encoding="utf-8").read())

print()
print("Rewind names the engine that owns the conversation")
rsrc = open("asset_studio/cc_session.py", encoding="utf-8").read()
from asset_studio import engines
check("a Claude feed id resends through the Claude engine",
      'resend_agent = engines.for_feed(project_id).id' in rsrc
      and engines.for_feed(SLUG).id == "claude")
check("and the resends use it, not the word claude",
      rsrc.count("agent=resend_agent") == 2, rsrc.count("agent=resend_agent"))
# RESET, not cancel: cancel only stops a running turn, and an edit is made while idle — which left
# the idle process remembering the messages the edit removed.
from unittest.mock import patch as _patch
IDLE = "d--parity-no-such-project"
idle_live = object()
cc_session._live[IDLE] = idle_live
with _patch.object(cc_session, "_kill_live") as _kill:
    engines.for_feed(IDLE).reset(IDLE)
check("the idle Claude process is closed so the truncated file is re-read",
      "engines.for_feed(project_id).reset(project_id)" in rsrc
      and IDLE not in cc_session._live and _kill.call_args.args[0] is idle_live)

print()
print("The turn ledger is read and written under the same key")
check("turns.for_project is asked for the feed id in the feed builder",
      "_turns.for_project(project_id)" in open("asset_studio/mission.py", encoding="utf-8").read())

print("\n  %d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
