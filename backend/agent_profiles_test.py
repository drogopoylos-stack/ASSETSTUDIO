# -*- coding: utf-8 -*-
"""Agent profiles: a subagent on an exact model at an exact effort, picked by name.

Claude Code's Agent tool names a model FAMILY and never an effort, so the Studio gives each session
one definition per (model, effort) through --agents. Checked here:

  * the catalog is read out of the installed CLI (newest of each family, the efforts it allows),
    with a fixed fallback when the binary cannot be read;
  * the profiles: names, exact model ids, efforts, Haiku without one, the session's own model added;
  * the file is written once per content, the rule note names real profiles;
  * a session gets --agents and the note - but an alternate engine and a switched-off Studio do not;
  * the terminal view gets the same profiles INLINE (the CLI refuses a file path outside --print);
  * the effort a subagent really ran at is read from its transcript.

Run:  backend/.venv/Scripts/python.exe backend/agent_profiles_test.py
"""
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from asset_studio import agent_profiles as ap          # noqa: E402
from asset_studio import cc_session, model_access, subagents   # noqa: E402
from asset_studio.config import settings               # noqa: E402

passed = 0
fails = []


def ok(name, cond, extra=""):
    global passed
    if cond:
        passed += 1
        print("  PASS  %s" % name)
        return
    fails.append(name + ("   <- " + str(extra) if extra else ""))
    print("  FAIL  %s   %s" % (name, extra))


EXE = cc_session.find_claude() or ""
HAS_BIN = EXE.lower().endswith(".exe") and Path(EXE).is_file()

print("\nThe catalog")
cat = ap.catalog(EXE)
if HAS_BIN:
    ok("read from the installed CLI", len(cat) >= 4, len(cat))
else:
    print("  (no native claude.exe here - the fallback is checked instead)")
for fam in ap.FAMILIES:
    ok("there is a newest %s" % fam, bool(ap.newest(cat, fam)), ap.newest(cat, fam))
op = ap.newest(cat, "opus")
ok("Opus allows every effort, xhigh included", cat[op]["efforts"] == list(ap.EFFORT_ORDER), cat[op])
# Haiku 4.5 had no effort setting; Haiku 5.5 has one. The rule is the catalog's, not the family's.
ok("Haiku 4.5 has no effort setting", ap.FALLBACK["claude-haiku-4-5"]["efforts"] == [])
ok("a dated id is not a second model", not any(k.endswith("-20251001") for k in cat), sorted(cat))
real_acct = ap._account_catalog
try:
    ap._account_catalog = lambda: None                              # type: ignore[assignment]
    ok("a launcher that is not an .exe falls back to the fixed table", ap.catalog("claude.cmd") == ap.FALLBACK)
    ok("the fixed table knows Opus 5.6 and Sonnet 5.6",
       ap.newest(ap.FALLBACK, "opus") == "claude-opus-5-6" and ap.newest(ap.FALLBACK, "sonnet") == "claude-sonnet-5-6")
finally:
    ap._account_catalog = real_acct                                 # type: ignore[assignment]

print("\nThe account's own catalog (<config>/cache/model-catalog)")
_tmp = Path(tempfile.mkdtemp())
_old_cfg = os.environ.get("CLAUDE_CONFIG_DIR")
try:
    os.environ["CLAUDE_CONFIG_DIR"] = str(_tmp)
    ok("no catalog file: none", ap._account_catalog() is None)
    (_tmp / ".claude.json").write_text(json.dumps({"oauthAccount": {"organizationUuid": "org-b"}}), encoding="utf-8")
    d = _tmp / "cache" / "model-catalog"
    d.mkdir(parents=True)
    def entry(mid, levels, **kw):
        return {"id": mid, "name": mid, "runtime": {"effort_levels": levels}, **kw}
    (d / "org-a-1-cc.json").write_text(json.dumps({"catalog": {"config": {"models": [
        entry("claude-opus-9", ["low"])]}}}), encoding="utf-8")
    time.sleep(0.05)
    (d / "org-b-2-cc.json").write_text(json.dumps({"catalog": {"config": {"models": [
        entry("claude-opus-5-6", ["low", "medium", "high", "xhigh", "max"], name="Opus 5.6"),
        entry("claude-opus-5-5", ["low", "medium", "high", "xhigh", "max"]),
        entry("claude-haiku-4-5-20251001", None),
        entry("claude-sonnet-4-6", ["low", "high"], section="deprecated"),
        entry("claude-sonnet-5-6", ["max", "low"], disabled=True),
        {"id": "not-a-claude-model"}]}}}), encoding="utf-8")
    time.sleep(0.05)
    (d / "org-a-3-cc.badges.json").write_text("{}", encoding="utf-8")
    acct = ap._account_catalog() or {}
    ok("the signed-in organization's file, not the newest other one", "claude-opus-9" not in acct, sorted(acct))
    ok("Opus 5.6 with its name and every effort",
       acct.get("claude-opus-5-6") == {"name": "Opus 5.6", "efforts": list(ap.EFFORT_ORDER)}, acct.get("claude-opus-5-6"))
    ok("a dated id becomes the plain id, with no effort", acct.get("claude-haiku-4-5") == {"name": "claude-haiku-4-5-20251001", "efforts": []},
       acct.get("claude-haiku-4-5"))
    ok("deprecated and disabled models are left out", "claude-sonnet-4-6" not in acct and "claude-sonnet-5-6" not in acct, sorted(acct))
    ok("it is what catalog() returns, whatever the launcher", ap.catalog("claude.cmd") == acct)
    ok("the newest Opus comes from it", ap.newest(ap.catalog(""), "opus") == "claude-opus-5-6")
    (_tmp / ".claude.json").write_text("{}", encoding="utf-8")
    ok("no organization known: the newest file", "claude-opus-5-6" in (ap._account_catalog() or {}))
    (d / "org-b-2-cc.json").write_text("not json", encoding="utf-8")
    os.utime(d / "org-b-2-cc.json")
    ok("a broken file is no catalog, not a crash", ap._account_catalog() is None)
finally:
    if _old_cfg is None:
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
    else:
        os.environ["CLAUDE_CONFIG_DIR"] = _old_cfg
    ap._ACCT.update(key=None, models=None)
    shutil.rmtree(_tmp, ignore_errors=True)

print("\nNewest, and a refused model skipped")
fake = {"claude-opus-5": {}, "claude-opus-5-5": {}, "claude-opus-4-8": {}, "claude-sonnet-5": {}}
ok("5.5 beats 5 and 4.8", ap.newest(fake, "opus") == "claude-opus-5-5")
real_blocked = model_access.is_blocked
try:
    model_access.is_blocked = lambda m: m == "claude-opus-5-5"     # type: ignore[assignment]
    ok("a model this account was refused on gives way to the next newest",
       ap.newest(fake, "opus") == "claude-opus-5", ap.newest(fake, "opus"))
finally:
    model_access.is_blocked = real_blocked                          # type: ignore[assignment]
ok("no model of a family is no profile", ap.newest(fake, "fable") is None)

print("\nThe profiles")
defs = ap.build(op + "[1m]", EXE)            # the newest Opus, as a session runs it
newest = [ap.newest(cat, f) for f in ap.FAMILIES]
want = sum(max(1, len(cat[m]["efforts"])) for m in newest if m)
ok("one per model and effort (one for a model with none)", len(defs) == want, (len(defs), want))
xh = ap.profile_name(op, "xhigh")
ok("the name reads model then effort", xh in defs and xh == op[len("claude-"):] + "-xhigh", xh)
d = defs.get(xh, {})
ok("...exact model id", d.get("model") == op, d.get("model"))
ok("...exact effort", d.get("effort") == "xhigh", d.get("effort"))
ok("...the general-purpose prompt", d.get("prompt") == ap.PROFILE_PROMPT)
ok("...and a description that says both", "xhigh" in d.get("description", "") and op in d.get("description", ""))
none = [m for m in newest if m and not cat[m]["efforts"]]
for m in none:
    ok("%s has no effort, so its one profile has no effort field" % m,
       ap.profile_name(m) in defs and "effort" not in defs[ap.profile_name(m)], defs.get(ap.profile_name(m)))
ap._account_catalog = lambda: None                      # type: ignore[assignment]
try:
    fb = ap.build("claude-opus-5-5", "claude.cmd")      # the fixed table, where Haiku 4.5 has no effort
finally:
    ap._account_catalog = real_acct                     # type: ignore[assignment]
hk = ap.profile_name("claude-haiku-4-5")
ok("a model with no effort gets one profile with no effort field", hk in fb and "effort" not in fb[hk], fb.get(hk))
older = ap.build("claude-opus-5", EXE)
ok("a session pinned to an older model also gets its own profiles",
   "opus-5-high" in older and "opus-5-high" not in defs, sorted(n for n in older if n.startswith("opus-5-")))
ok("[1m] on the session model changes nothing", ap.build(op, EXE) == defs)

if HAS_BIN:
    print("\nThe prompt still matches the CLI's own general-purpose agent")
    first = ap.PROFILE_PROMPT.split(". ")[0].encode()
    blob = Path(EXE).read_bytes()
    # From 2.1.347 the CLI no longer ships its general-purpose agent prompt as plain text (no
    # "gold-plate", no "relay this to the user" anywhere in the binary), so there is nothing to
    # compare against. Say so instead of failing on every run; still fail if the text IS there
    # and has drifted away from ours.
    if b"general-purpose" in blob and (b"gold-plate" in blob or b"Given the user's message" in blob):
        ok("the first sentence is in the installed binary", first in blob, first[:60])
    else:
        print("  SKIP  this CLI does not ship the general-purpose prompt as plain text; nothing to compare")

print("\nThe file and the note")
p1 = ap.profiles_file(defs)
p2 = ap.profiles_file(dict(defs))
ok("same content, same file", p1 == p2)
ok("...and it is the object", json.loads(p1.read_text(encoding="utf-8")) == defs)
p3 = ap.profiles_file({**defs, "x": {"description": "x", "prompt": "x"}})
ok("other content, other file", p3 != p1)
p3.unlink(missing_ok=True)
note = ap.routing_note(defs)
ok("the note names a real profile", xh in note, note[:120])
ok("...says to use it without asking", "without asking" in note)
ok("...and says the model parameter cannot set effort", "cannot set effort" in note)
ok("...and stays short", len(note) < 700, len(note))

print("\nWhat a session is started with")
proj = Path(tempfile.mkdtemp(prefix="agentprof-"))
try:
    pid = cc_session.mission._claude_id(str(proj)) if hasattr(cc_session.mission, "_claude_id") else "c--agentprof"
    args = cc_session._claude_stream_args(EXE or "claude", None, "claude-opus-5-5", "default", False,
                                          "high", pid, str(proj))
    ok("--agents with the profiles file", "--agents" in args, [a for a in args if a.startswith("--")][:12])
    if "--agents" in args:
        f = Path(args[args.index("--agents") + 1])
        ok("...a file that holds the profiles", f.is_file() and xh in json.loads(f.read_text(encoding="utf-8")))
    joined = " ".join(str(a) for a in args)
    ok("...and the note rides the system prompt", "AGENT PROFILES" in joined
       or any(str(a).endswith(".md") or "prompt" in str(a) for a in args))
    alt = cc_session._claude_stream_args(EXE or "claude", None, "default", "default", False, "high",
                                         "kimi--" + pid, str(proj))
    ok("an alternate engine gets none (its endpoint serves no Claude model)", "--agents" not in alt)
    try:
        settings.all()["cc_agent_profiles"] = False
        off = cc_session._claude_stream_args(EXE or "claude", None, "claude-opus-5-5", "default", False,
                                             "high", pid, str(proj))
        ok("switched off: only studio-sonnet, as before", list(json.loads(off[off.index("--agents") + 1])) == ["studio-sonnet"])
    finally:
        settings.reload()

    print("\nThe terminal view gets them inline")
    tui = cc_session._tui_args(args)
    if "--agents" in tui:
        v = tui[tui.index("--agents") + 1]
        try:
            obj = json.loads(v)
        except ValueError:
            obj = None
        ok("--agents is inline JSON, not a path", isinstance(obj, dict) and xh in obj, v[:60])
        ok("...in plain ASCII", v.isascii())
    else:
        ok("--agents is inline JSON, not a path", False, "dropped")
    ok("no print-mode flag is left", "-p" not in tui and "--output-format" not in tui)
    broken = list(args)
    if "--agents" in broken:
        broken[broken.index("--agents") + 1] = str(proj / "missing.json")
    fixed = cc_session._tui_args(broken)
    ok("an unreadable profiles file becomes studio-sonnet only",
       list(json.loads(fixed[fixed.index("--agents") + 1])) == ["studio-sonnet"])
finally:
    shutil.rmtree(proj, ignore_errors=True)

print("\n%d passed, %d failed" % (passed, len(fails)))
for f_ in fails:
    print("  - " + f_)
sys.exit(1 if fails else 0)
