"""RTK in the Studio: which commands it may shorten, and the hook end to end with the real rtk.exe.

The rule under test is the owner's: save tokens, but work perfectly. A command whose output an
agent edits from (a read, a search, a diff, a status) must reach the agent exactly as written.

Run: backend/.venv/Scripts/python.exe backend/rtk_test.py
"""
import json
import os
import subprocess
import sys

os.environ["ASSET_STUDIO_SECONDARY"] = "1"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from asset_studio import rtk_tool  # noqa: E402

passed = failed = 0


def check(name, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1
        print("  PASS  " + name)
    else:
        failed += 1
        print("  FAIL  " + name + (("  :: " + str(extra)) if extra else ""))


YES = ["npm run build", "npm run build 2>&1", "cd /c/x && npm run build", "npx tsc --noEmit -p .",
       "pytest -q", "python -m pytest tests", "FOO=1 pytest -q", "cargo test", "go test ./...",
       "git add -A && git commit -m 'a | b; c'", "git push origin main", "git pull", "git fetch --all",
       "npm install", "npm ci", "pip install requests", "docker ps", "npx vitest run", "ruff check ."]
NO = ["cat file.txt", "head -50 x", "tail -20 log", "grep -rn foo .", "rg foo", "ls -la", "find . -name x",
      "tree", "git status", "git diff", "git log -5", "git show HEAD", "curl -s http://127.0.0.1:8777/api/x",
      "jq . x", "wc -l x", "npm run build | tail -5", "npm run build > out.txt", "npm run dev",
      "cd /c/x && git status && npm run build", "echo $(npm run build)", "npm run build\nrm -rf x",
      "node script.js", "gh pr list", "git commit -m 'unclosed", "cd /c/x", ""]
for c in YES:
    check(f"shortened: {c!r}", rtk_tool.should_compress(c))
for c in NO:
    check(f"left exact: {c!r}", not rtk_tool.should_compress(c))

# End to end, through the hook script, with the real binary when it is installed.
exe = rtk_tool.exe()
hook = os.path.join(os.path.dirname(os.path.abspath(__file__)), "asset_studio", "rtk_hook.py")


def run_hook(command, tool="Bash"):
    ev = {"session_id": "t", "hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {"command": command}}
    r = subprocess.run([sys.executable, hook, exe or "rtk-missing"], input=json.dumps(ev),
                       capture_output=True, text=True, timeout=20)
    return r.returncode, (r.stdout or "").strip()


if exe:
    code, out = run_hook("npm run build")
    got = json.loads(out)["hookSpecificOutput"]["updatedInput"]["command"] if out else ""
    check("hook: a build is rewritten to rtk", code == 0 and got == "rtk npm run build", out)
    check("hook: it does not grant a permission", "permissionDecision\"" not in out.replace("permissionDecisionReason", ""), out)
    code, out = run_hook("git status")
    check("hook: git status passes through untouched (no output)", code == 0 and out == "", out)
    code, out = run_hook("cat README.md")
    check("hook: a file read passes through untouched", code == 0 and out == "", out)
    code, out = run_hook("npm run build", tool="PowerShell")
    check("hook: only the Bash tool is touched", code == 0 and out == "", out)
else:
    print("  skipped: rtk.exe is not installed")
code, out = (lambda: (subprocess.run([sys.executable, hook, "C:/nowhere/rtk.exe"],
            input=json.dumps({"tool_name": "Bash", "tool_input": {"command": "npm run build"}}),
            capture_output=True, text=True, timeout=20)))(), None
check("hook: a missing rtk.exe changes nothing and exits 0", code.returncode == 0 and (code.stdout or "") == "", code.stdout)

print("\n  %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
