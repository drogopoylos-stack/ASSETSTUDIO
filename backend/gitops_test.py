"""Source control on real, throwaway repositories: fetch, branches, history, switch, and the pull
that is now allowed with uncommitted changes — proved never to touch them.

Run: backend/.venv/Scripts/python.exe backend/gitops_test.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

os.environ["ASSET_STUDIO_SECONDARY"] = "1"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from asset_studio import gitops as G  # noqa: E402

passed = failed = 0


def check(name, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1
        print("  PASS  " + name)
    else:
        failed += 1
        print("  FAIL  " + name + (("  :: " + str(extra)) if extra else ""))


def git(cwd, *args):
    r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr)
    return r.stdout.strip()


def write(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


tmp = tempfile.mkdtemp(prefix="gitops-test-")
try:
    remote = os.path.join(tmp, "remote.git")
    a = os.path.join(tmp, "a")          # the workspace
    b = os.path.join(tmp, "b")          # someone else, pushing to the same remote
    subprocess.run(["git", "init", "--bare", "-b", "main", remote], capture_output=True, check=True)
    for d in (a, b):
        subprocess.run(["git", "clone", remote, d], capture_output=True, check=True)
        git(d, "config", "user.name", "T")
        git(d, "config", "user.email", "t@example.com")
        git(d, "config", "core.autocrlf", "false")
    write(os.path.join(a, "game.js"), "v1\n")
    write(os.path.join(a, "notes.md"), "n1\n")
    git(a, "add", "-A"); git(a, "commit", "-m", "first"); git(a, "push", "-u", "origin", "main")
    git(b, "pull")

    # b pushes two commits that a does not know about yet
    write(os.path.join(b, "game.js"), "v2\n"); git(b, "commit", "-am", "game v2")
    write(os.path.join(b, "level.js"), "L\n"); git(b, "add", "-A"); git(b, "commit", "-m", "add level")
    git(b, "push")

    check("before a fetch, 'behind' is stale (the old problem)", G.status(a)["behind"] == 0)
    f = G.fetch(a)
    check("fetch succeeds and now sees 2 behind", f["ok"] and f["behind"] == 2, f)
    check("fetch records when it happened", f["fetched_at"] > 0, f)

    h = G.history(a)
    check("history lists the 2 incoming commits, newest first",
          [c["subject"] for c in h["incoming"]] == ["add level", "game v2"], h["incoming"])

    q = G.quick(a)
    check("quick() reads branch, upstream and behind in one status",
          q["branch"] == "main" and q["upstream"] == "origin/main" and q["behind"] == 2, q)

    # an uncommitted change to a file the pull also changes: refused, and the change survives
    write(os.path.join(a, "game.js"), "MY WORK\n")
    r = G.pull(a)
    check("a pull that would overwrite my change is refused", not r["ok"] and "game.js" in r["error"], r)
    check("...and my change is untouched", read(os.path.join(a, "game.js")) == "MY WORK\n")
    check("...and nothing was pulled", G.status(a)["behind"] == 2)

    # an uncommitted change to a file the pull does NOT touch: the pull goes through
    write(os.path.join(a, "game.js"), "v1\n")                     # back to the committed text
    write(os.path.join(a, "notes.md"), "my notes\n")
    r = G.pull(a)
    check("a pull with an unrelated uncommitted change goes through", r["ok"], r)
    check("...my change is still there", read(os.path.join(a, "notes.md")) == "my notes\n")
    check("...and the incoming files arrived", read(os.path.join(a, "game.js")) == "v2\n"
          and os.path.exists(os.path.join(a, "level.js")))

    # a diverged branch: never a merge commit
    git(a, "commit", "-am", "my notes")
    write(os.path.join(b, "level.js"), "L2\n"); git(b, "commit", "-am", "level 2"); git(b, "push")
    G.fetch(a)
    r = G.pull(a)
    check("a diverged branch is refused, never merged", not r["ok"] and "diverged" in r["error"], r)

    # branches
    git(b, "switch", "-c", "feature/x"); git(b, "push", "-u", "origin", "feature/x")
    G.fetch(a)
    bl = G.branch_list(a)
    cur = [x for x in bl["local"] if x["current"]]
    check("the current branch is marked, with ahead 1 / behind 1",
          cur and cur[0]["name"] == "main" and cur[0]["ahead"] == 1 and cur[0]["behind"] == 1, cur)
    check("a branch only on the remote is listed", any(x["name"] == "origin/feature/x" for x in bl["remote"]), bl["remote"])

    write(os.path.join(a, "notes.md"), "dirty\n")
    r = G.switch(a, "origin/feature/x")
    check("switch is refused with uncommitted changes", not r["ok"] and "uncommitted" in r["error"], r)
    git(a, "checkout", "--", "notes.md")
    r = G.switch(a, "origin/feature/x")
    check("switch to a remote branch makes a local one that follows it", r["ok"] and r["branch"] == "feature/x", r)
    check("...which now counts as tracked, not remote-only",
          not any(x["name"] == "origin/feature/x" for x in G.branch_list(a)["remote"]))

    write(os.path.join(a, "wip.js"), "w\n")
    r = G.create_branch(a, "my-work")
    check("a new branch takes the uncommitted work along", r["ok"] and os.path.exists(os.path.join(a, "wip.js")), r)
    check("a bad branch name is refused", not G.create_branch(a, "bad..name")["ok"])
    check("an existing branch name is refused", not G.create_branch(a, "main")["ok"])

    o = G.overview([{"path": a, "name": "a"}, {"path": os.path.join(a, "sub") if os.path.isdir(os.path.join(a, "sub")) else a, "name": "a2"},
                    {"path": tmp, "name": "not a repo"}])
    check("overview: one row per repository, a non-repo left out",
          len(o["repos"]) == 1 and len(o["repos"][0]["workspaces"]) == 2, o)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n  %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
