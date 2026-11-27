"""Source control for a workspace or a worktree — status, commit, push, pull.

Scope on purpose: this is not a git client. It is the four things you want without leaving the
Studio — see what changed, write it down, send it up, take what is there. Anything with a real
chance of losing work (rebase, reset, force push, history rewriting) stays out; those belong in a
terminal where you can see exactly what you are agreeing to, and the Studio has one of those.

Two rules the whole module keeps:

* **Nothing here is implicit.** Every call is something you pressed. Push in particular is
  outward-facing and irreversible-ish, so it never rides along with anything else.
* **Refuse rather than improvise.** No upstream, no identity configured, nothing staged, a
  diverged branch — each returns a sentence explaining the situation instead of guessing which
  repair you meant.

Every call is a short subprocess and every route that uses it is sync, so it runs in FastAPI's
threadpool, never on the event loop.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

_TIMEOUT = 20.0
_NET_TIMEOUT = 180.0          # a push over a slow line is not a hang


def _git(path: str, args: list[str], timeout: float = _TIMEOUT) -> tuple[bool, str]:
    """Run git in `path`. Returns (ok, stdout-or-stderr). Never raises, never prompts.

    GIT_TERMINAL_PROMPT=0 matters more than it looks: without it a push to a repo needing
    credentials blocks forever on a prompt nobody can see, and the request just hangs.
    """
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}
    try:
        # UTF-8 explicitly: git writes commit messages and paths in UTF-8, and `text=True` alone
        # decodes with the Windows code page — "Sugar Shot — candy" came out "Sugar Shot â€" candy".
        r = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout, env=env)
    except FileNotFoundError:
        return False, "git is not installed, or not on PATH"
    except subprocess.TimeoutExpired:
        return False, f"git {args[0]} timed out"
    except Exception as e:                                  # noqa: BLE001
        return False, str(e)
    out = (r.stdout or "").strip()
    err = (r.stderr or "").strip()
    if r.returncode != 0:
        return False, err or out or f"git exited {r.returncode}"
    return True, out


_XY = {"M": "modified", "A": "added", "D": "deleted", "R": "renamed", "C": "copied", "U": "conflict"}


def status(path: str) -> dict:
    """Everything the panel needs, in one pass."""
    if not Path(path).exists():
        return {"ok": False, "error": "That folder is not there."}
    # `rev-parse HEAD` is the WRONG probe: a repository with no commits yet — a fresh `git init`,
    # or a clone of an empty repo — has an unborn HEAD and fails it, so a perfectly real repo
    # reported as "not a repository". `--git-dir` answers for the repo itself, and
    # `branch --show-current` names an unborn branch happily (and returns empty when detached).
    ok, _gd = _git(path, ["rev-parse", "--git-dir"])
    if not ok:
        return {"ok": False, "is_repo": False,
                "error": "This folder is not a git repository."}
    _, branch = _git(path, ["branch", "--show-current"])
    detached = not branch
    if detached:
        _, short = _git(path, ["rev-parse", "--short", "HEAD"])
        branch = f"detached at {short}" if short else "HEAD"

    ok, porcelain = _git(path, ["status", "--porcelain=v1", "--untracked-files=all"])
    files, staged, unstaged, untracked, conflicts = [], 0, 0, 0, 0
    for line in (porcelain.splitlines() if ok else []):
        if len(line) < 3:
            continue
        x, y, name = line[0], line[1], line[3:].strip()
        if x == "?" and y == "?":
            untracked += 1
            files.append({"path": name, "state": "untracked", "staged": False})
            continue
        if "U" in (x, y):
            conflicts += 1
            files.append({"path": name, "state": "conflict", "staged": False})
            continue
        if x != " ":
            staged += 1
        if y != " ":
            unstaged += 1
        files.append({"path": name, "staged": x != " ",
                      "state": _XY.get(x if x != " " else y, "changed")})

    ok_up, upstream = _git(path, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"])
    ahead = behind = 0
    if ok_up and upstream:
        ok_c, counts = _git(path, ["rev-list", "--left-right", "--count", f"{upstream}...HEAD"])
        if ok_c:
            parts = counts.split()
            if len(parts) == 2:
                behind, ahead = int(parts[0]), int(parts[1])

    # `_git` returns the ERROR TEXT in the same slot as the output, so every one of these has to
    # honour the ok flag. Ignoring it put "fatal: your current branch 'main' does not have any
    # commits yet" into last_commit.hash — and, far worse, put "git exited 1" into user.name,
    # which made an unconfigured identity read as configured and let commit() proceed.
    ok_r, remote = _git(path, ["remote", "get-url", "origin"])
    remote = remote if ok_r else ""
    ok_l, last = _git(path, ["log", "-1", "--format=%h\x1f%s\x1f%cr\x1f%an"])
    h, subj, when, who = ((last.split("\x1f") + ["", "", "", ""])[:4] if ok_l else ("", "", "", ""))
    ok_n, name_cfg = _git(path, ["config", "user.name"])
    ok_m, mail_cfg = _git(path, ["config", "user.email"])
    name_cfg = name_cfg if ok_n else ""
    mail_cfg = mail_cfg if ok_m else ""

    return {
        "ok": True, "is_repo": True, "branch": branch,
        "detached": detached,
        # No commits yet. Worth naming: push, pull and "what changed since" all mean something
        # different before the first commit, and the panel should say so rather than look broken.
        "unborn": not bool(h),
        "upstream": upstream if ok_up else "",
        "ahead": ahead, "behind": behind,
        "remote": remote, "host": _host_of(remote),
        "files": files[:400], "truncated": max(0, len(files) - 400),
        "staged": staged, "unstaged": unstaged, "untracked": untracked, "conflicts": conflicts,
        "clean": not files,
        "last_commit": {"hash": h, "subject": subj, "when": when, "author": who} if h else None,
        "identity": {"name": name_cfg, "email": mail_cfg,
                     "ok": bool(name_cfg and mail_cfg)},
    }


def _host_of(remote: str) -> str:
    if not remote:
        return ""
    m = re.search(r"(?:@|//)([^/:]+)", remote)
    return m.group(1) if m else ""


def commit(path: str, message: str, all_changes: bool = True) -> dict:
    """Stage and commit. Refuses on an empty message, no identity, or nothing to record."""
    msg = (message or "").strip()
    if not msg:
        return {"ok": False, "error": "Write a commit message first."}
    st = status(path)
    if not st.get("ok"):
        return st
    if not st["identity"]["ok"]:
        return {"ok": False, "error":
                "git does not know who you are yet. Set it once:\n"
                '  git config --global user.name "Your Name"\n'
                '  git config --global user.email "you@example.com"'}
    if st["conflicts"]:
        return {"ok": False, "error":
                f"{st['conflicts']} file(s) still have merge conflicts. Resolve them first — "
                "committing now would record the conflict markers."}
    if all_changes:
        ok, out = _git(path, ["add", "-A"])
        if not ok:
            return {"ok": False, "error": out}
    ok, staged_now = _git(path, ["diff", "--cached", "--name-only"])
    if not ok or not staged_now.strip():
        return {"ok": False, "error": "Nothing to commit — no changes are staged."}
    ok, out = _git(path, ["commit", "-m", msg])
    if not ok:
        return {"ok": False, "error": out}
    _, h = _git(path, ["rev-parse", "--short", "HEAD"])
    return {"ok": True, "hash": h, "files": len(staged_now.splitlines()), "message": out}


def push(path: str, set_upstream: bool = True) -> dict:
    """Send this branch to its remote. Never forced, never to a branch you did not ask for."""
    st = status(path)
    if not st.get("ok"):
        return st
    if st["detached"]:
        return {"ok": False, "error": "HEAD is detached — there is no branch to push."}
    if not st["remote"]:
        return {"ok": False, "no_remote": True,
                "error": "This repository has no `origin` remote yet, so there is nowhere to "
                         "push. Create one on GitHub first."}
    if st["behind"] and st["ahead"]:
        return {"ok": False, "error":
                f"The branch has diverged — {st['ahead']} commit(s) here, {st['behind']} there. "
                "Pull first, sort out the merge, then push."}
    args = ["push"]
    if not st["upstream"] and set_upstream:
        args += ["--set-upstream", "origin", st["branch"]]
    ok, out = _git(path, args, timeout=_NET_TIMEOUT)
    if not ok:
        return {"ok": False, "error": out}
    return {"ok": True, "message": out or f"pushed {st['branch']}", "branch": st["branch"]}


def pull(path: str) -> dict:
    """Fast-forward only. A pull that would need a merge commit stops and says so, rather than
    creating one you did not ask for in a workspace an agent is editing.

    Uncommitted changes no longer block it (2026-11-22). The workspaces here are nearly never
    clean — an agent is always mid-edit — so "commit first" meant the button never worked. A
    fast-forward cannot lose local work: git itself refuses, and names the files, when an
    incoming commit touches a file you changed or would overwrite an untracked one. That refusal
    is the safety; the clean-tree rule only duplicated it, far more bluntly."""
    st = status(path)
    if not st.get("ok"):
        return st
    if not st["upstream"]:
        return {"ok": False, "error": "This branch has no upstream yet — push it first."}
    if st["conflicts"]:
        return {"ok": False, "error": f"{st['conflicts']} file(s) have merge conflicts. Resolve them first."}
    ok, out = _git(path, ["pull", "--ff-only"], timeout=_NET_TIMEOUT)
    if not ok:
        if "would be overwritten" in out:
            files = [ln.strip() for ln in out.splitlines() if ln.startswith(("\t", "    "))]
            return {"ok": False, "files": files, "error":
                    "The pull stopped: the incoming commits change files that you also changed here"
                    + (" (" + ", ".join(files[:6]) + ("…" if len(files) > 6 else "") + ")" if files else "")
                    + ". Nothing was changed. Commit those files first, then pull again."}
        if "Not possible to fast-forward" in out or "diverg" in out:
            return {"ok": False, "error":
                    f"The branch has diverged: {st['ahead']} commit(s) here, {st['behind']} there. "
                    "A fast-forward is not possible. Merge or rebase in a terminal."}
        return {"ok": False, "error": out}
    return {"ok": True, "message": out or "Already up to date."}


# --- fetch, branches, history ------------------------------------------------

def fetch(path: str) -> dict:
    """Ask every remote what it has. Changes no file and no local branch: only the
    remote-tracking refs (origin/main …), which is what "behind" is counted against. Without it
    "behind" is whatever it was at the last pull, and 0 behind can be days out of date."""
    ok, gd = _git(path, ["rev-parse", "--git-dir"])
    if not ok:
        return {"ok": False, "error": "This folder is not a git repository."}
    ok_r, remotes = _git(path, ["remote"])
    if not ok_r or not remotes.strip():
        return {"ok": False, "no_remote": True, "error": "This repository has no remote to fetch from."}
    ok, out = _git(path, ["fetch", "--all", "--prune", "--quiet"], timeout=60.0)
    if not ok:
        return {"ok": False, "error": out}
    st = status(path)
    return {"ok": True, "message": "Fetched.", "ahead": st.get("ahead", 0), "behind": st.get("behind", 0),
            "fetched_at": _fetched_at(path)}


def _fetched_at(path: str) -> float:
    """When this repository last talked to its remote: the time of .git/FETCH_HEAD, or 0."""
    ok, gd = _git(path, ["rev-parse", "--git-common-dir"])
    if not ok:
        return 0.0
    p = Path(gd if os.path.isabs(gd) else os.path.join(path, gd)) / "FETCH_HEAD"
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _track(s: str) -> tuple[int, int, bool]:
    """'[ahead 2, behind 3]' -> (2, 3, False); '[gone]' -> (0, 0, True)."""
    a = re.search(r"ahead (\d+)", s or "")
    b = re.search(r"behind (\d+)", s or "")
    return (int(a.group(1)) if a else 0, int(b.group(1)) if b else 0, "gone" in (s or ""))


def branch_list(path: str, limit: int = 120) -> dict:
    """Local branches with their remote and how far apart they are, newest first; then the
    remote branches that have no local copy yet. One git call for all of them."""
    ok, gd = _git(path, ["rev-parse", "--git-dir"])
    if not ok:
        return {"ok": False, "error": "This folder is not a git repository.", "local": [], "remote": []}
    fmt = "%1f".join(["%(refname)", "%(refname:short)", "%(upstream:short)", "%(upstream:track)",
                      "%(committerdate:relative)", "%(committerdate:unix)", "%(subject)",
                      "%(objectname:short)", "%(HEAD)", "%(authorname)"])
    ok, out = _git(path, ["for-each-ref", "--sort=-committerdate", f"--format={fmt}",
                          "refs/heads", "refs/remotes"])
    if not ok:
        return {"ok": False, "error": out, "local": [], "remote": []}
    # A branch checked out in another worktree cannot be switched to here; say where it is.
    taken: dict = {}
    ok_w, wt = _git(path, ["worktree", "list", "--porcelain"])
    cur_path = ""
    for line in (wt.splitlines() if ok_w else []):
        if line.startswith("worktree "):
            cur_path = line[9:].strip()
        elif line.startswith("branch refs/heads/"):
            taken[line[18:].strip()] = cur_path
    ok_t, top = _git(path, ["rev-parse", "--show-toplevel"])
    here = os.path.normcase(os.path.normpath(top)) if ok_t else ""
    local, remote, tracked = [], [], set()
    for line in out.splitlines():
        f = (line.split("\x1f") + [""] * 10)[:10]
        ref, short, up, track, when, ts, subj, sha, head, who = f
        if ref.startswith("refs/heads/"):
            a, b, gone = _track(track)
            if up:
                tracked.add(up)
            where = taken.get(short, "")
            other = where and os.path.normcase(os.path.normpath(where)) != here
            local.append({"name": short, "upstream": up, "ahead": a, "behind": b, "gone": gone,
                          "when": when, "ts": int(ts or 0), "subject": subj, "sha": sha,
                          "author": who, "current": head == "*",
                          "worktree": where if other else ""})
        elif ref.startswith("refs/remotes/") and not ref.endswith("/HEAD"):
            remote.append({"name": short, "when": when, "ts": int(ts or 0), "subject": subj,
                           "sha": sha, "author": who})
    local = local[:limit]
    remote = [r for r in remote if r["name"] not in tracked][:limit]
    return {"ok": True, "local": local, "remote": remote, "fetched_at": _fetched_at(path)}


def history(path: str, n: int = 30) -> dict:
    """The last commits of this branch, each marked if it is not on the remote yet; and the
    commits on the remote that a pull would bring in."""
    ok, gd = _git(path, ["rev-parse", "--git-dir"])
    if not ok:
        return {"ok": False, "error": "This folder is not a git repository.", "commits": [], "incoming": []}
    fmt = "%h%x1f%s%x1f%cr%x1f%an%x1f%D%x1f%ct"

    def parse(out: str) -> list:
        rows = []
        for line in out.splitlines():
            h, s, w, a, refs, ts = (line.split("\x1f") + [""] * 6)[:6]
            rows.append({"hash": h, "subject": s, "when": w, "author": a, "ts": int(ts or 0),
                         "refs": [r.strip() for r in refs.split(",") if r.strip()]})
        return rows

    ok, out = _git(path, ["log", f"-n{int(n)}", f"--format={fmt}"])
    commits = parse(out) if ok else []
    ok_u, up = _git(path, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"])
    incoming, unpushed = [], set()
    if ok_u and up:
        ok_i, inc = _git(path, ["log", f"-n{int(n)}", f"--format={fmt}", f"HEAD..{up}"])
        incoming = parse(inc) if ok_i else []
        ok_p, outp = _git(path, ["rev-list", "--abbrev-commit", f"{up}..HEAD"])
        unpushed = set(outp.split()) if ok_p else set()
    for c in commits:
        c["unpushed"] = bool(unpushed) and any(c["hash"].startswith(u) or u.startswith(c["hash"]) for u in unpushed)
    return {"ok": True, "upstream": up if ok_u else "", "commits": commits, "incoming": incoming}


_BRANCH_RE = re.compile(r"^(?!/)(?!.*\.\.)(?!.*//)(?!.*@\{)[A-Za-z0-9._/-]+(?<![./])$")


def switch(path: str, branch: str) -> dict:
    """Check out another branch. Refused with uncommitted changes: in a workspace an agent edits,
    a switch would carry its half-done work onto a branch nobody meant it for."""
    name = (branch or "").strip()
    if not name or not _BRANCH_RE.match(name):
        return {"ok": False, "error": f"'{name}' is not a valid branch name."}
    st = status(path)
    if not st.get("ok"):
        return st
    if not st["clean"]:
        n = st["staged"] + st["unstaged"] + st["untracked"]
        return {"ok": False, "error":
                f"There are {n} uncommitted change(s) here. Commit them first: a switch would carry "
                "them onto the other branch."}
    ok_l, _ = _git(path, ["show-ref", "--verify", "--quiet", f"refs/heads/{name}"])
    if ok_l:
        ok, out = _git(path, ["switch", name])
    else:
        ok_r, _ = _git(path, ["show-ref", "--verify", "--quiet", f"refs/remotes/{name}"])
        if not ok_r:
            return {"ok": False, "error": f"There is no branch '{name}'."}
        ok, out = _git(path, ["switch", "--track", name])
    if not ok:
        return {"ok": False, "error": out}
    _, now = _git(path, ["branch", "--show-current"])
    return {"ok": True, "branch": now, "message": f"Now on {now}."}


def create_branch(path: str, name: str) -> dict:
    """A new branch from here, and switch to it. Uncommitted changes come along, which is the
    point: "this work should be on its own branch" is the usual reason to make one."""
    n = (name or "").strip()
    if not n or not _BRANCH_RE.match(n):
        return {"ok": False, "error": f"'{n}' is not a valid branch name."}
    ok, gd = _git(path, ["rev-parse", "--git-dir"])
    if not ok:
        return {"ok": False, "error": "This folder is not a git repository."}
    ok_l, _ = _git(path, ["show-ref", "--verify", "--quiet", f"refs/heads/{n}"])
    if ok_l:
        return {"ok": False, "error": f"A branch '{n}' already exists. Switch to it instead."}
    ok, out = _git(path, ["switch", "-c", n])
    if not ok:
        return {"ok": False, "error": out}
    return {"ok": True, "branch": n, "message": f"Created {n} and switched to it."}


# --- every workspace at once ------------------------------------------------

def quick(path: str) -> dict:
    """One repository in one `git status`: branch, upstream, ahead/behind, changed files.
    `--porcelain=v2 --branch` carries all of it; the full status() costs nine calls."""
    ok, out = _git(path, ["status", "--porcelain=v2", "--branch", "--untracked-files=normal"])
    if not ok:
        return {"is_repo": False}
    r = {"is_repo": True, "branch": "", "upstream": "", "ahead": 0, "behind": 0, "changed": 0,
         "conflicts": 0, "detached": False}
    for line in out.splitlines():
        if line.startswith("# branch.head "):
            h = line[14:].strip()
            r["detached"] = h == "(detached)"
            r["branch"] = "detached" if r["detached"] else h
        elif line.startswith("# branch.upstream "):
            r["upstream"] = line[18:].strip()
        elif line.startswith("# branch.ab "):
            m = re.match(r"\+(\d+) -(\d+)", line[12:].strip())
            if m:
                r["ahead"], r["behind"] = int(m.group(1)), int(m.group(2))
        elif line and not line.startswith("#"):
            r["changed"] += 1
            if line.startswith("u "):
                r["conflicts"] += 1
    ok_t, top = _git(path, ["rev-parse", "--show-toplevel"])
    r["top"] = os.path.normpath(top) if ok_t else os.path.normpath(path)
    ok_l, last = _git(path, ["log", "-1", "--format=%cr%x1f%s%x1f%ct"])
    if ok_l and last:
        w, s, ts = (last.split("\x1f") + ["", "", ""])[:3]
        r["last"] = {"when": w, "subject": s, "ts": int(ts or 0)}
    ok_r, remote = _git(path, ["remote", "get-url", "origin"])
    r["remote"] = remote if ok_r else ""
    r["host"] = _host_of(r["remote"])
    r["fetched_at"] = _fetched_at(path)
    return r


def overview(roots: list, fetch_first: bool = False) -> dict:
    """Every workspace that is a git repository, one row per repository (a workspace that is a
    subfolder of another's repo joins that row). With `fetch_first`, every repo with a remote is
    fetched first, eight at a time, so "behind" is true right now."""
    from concurrent.futures import ThreadPoolExecutor
    paths = [r.get("path", "") for r in roots if r.get("path")]
    names = {r.get("path", ""): r.get("name", "") for r in roots}
    with ThreadPoolExecutor(max_workers=min(16, max(1, len(paths)))) as pool:
        infos = list(pool.map(quick, paths))
    repos: dict = {}
    for p, i in zip(paths, infos):
        if not i.get("is_repo"):
            continue
        key = os.path.normcase(i["top"])
        row = repos.get(key)
        if row:
            row["workspaces"].append({"name": names.get(p, ""), "path": p})
            continue
        repos[key] = {**i, "path": i["top"], "name": os.path.basename(i["top"]) or i["top"],
                      "workspaces": [{"name": names.get(p, ""), "path": p}]}
    fetched = errors = 0
    if fetch_first:
        targets = [r for r in repos.values() if r.get("remote")]
        with ThreadPoolExecutor(max_workers=8) as pool:
            res = list(pool.map(lambda r: _git(r["path"], ["fetch", "--all", "--prune", "--quiet"], timeout=45.0), targets))
        for r, (ok, out) in zip(targets, res):
            if ok:
                fetched += 1
            else:
                errors += 1
                r["fetch_error"] = out[:300]
        with ThreadPoolExecutor(max_workers=16) as pool:
            again = list(pool.map(quick, [r["path"] for r in targets]))
        for r, i in zip(targets, again):
            if i.get("is_repo"):
                r.update({k: i[k] for k in ("branch", "upstream", "ahead", "behind", "changed",
                                            "conflicts", "fetched_at") if k in i})
    rows = sorted(repos.values(), key=lambda r: (-(r["behind"] > 0), -(r["ahead"] > 0), r["name"].lower()))
    return {"ok": True, "repos": rows, "fetched": fetched, "fetch_errors": errors}


def pull_all(paths: list) -> dict:
    """Fast-forward every given repository that is behind and has nothing of its own to merge.
    Each one goes through pull(), so each keeps every refusal pull() has."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=6) as pool:
        res = list(pool.map(pull, paths))
    out = [{"path": p, **r} for p, r in zip(paths, res)]
    return {"ok": True, "results": out, "pulled": sum(1 for r in out if r.get("ok")),
            "refused": sum(1 for r in out if not r.get("ok"))}


# --- GitHub ---------------------------------------------------------------

def gh_available() -> bool:
    return bool(shutil.which("gh"))


def gh_account() -> dict:
    """Who `gh` is signed in as. Read-only, and it never opens a browser."""
    if not gh_available():
        return {"ok": False, "installed": False,
                "error": "The GitHub CLI (gh) is not installed."}
    try:
        r = subprocess.run(["gh", "api", "user", "--jq", ".login"],
                           capture_output=True, text=True, timeout=_TIMEOUT,
                           env={**os.environ, "GH_PROMPT_DISABLED": "1"})
    except Exception as e:                                  # noqa: BLE001
        return {"ok": False, "installed": True, "error": str(e)}
    if r.returncode != 0:
        return {"ok": False, "installed": True, "authenticated": False,
                "error": "gh is installed but not signed in. Run `gh auth login` once."}
    return {"ok": True, "installed": True, "authenticated": True,
            "login": (r.stdout or "").strip()}


def gh_create_repo(path: str, name: str, private: bool = True, push_now: bool = False) -> dict:
    """Make a GitHub repo for this folder and wire it up as `origin`.

    `push_now` is separate and defaults to OFF: creating somewhere to push and actually
    publishing your code are two different decisions, and only one of them is hard to undo.
    """
    acct = gh_account()
    if not acct.get("ok"):
        return acct
    repo = (name or Path(path).name).strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
        return {"ok": False, "error": f"'{repo}' is not a valid repository name."}
    st = status(path)
    if not st.get("ok"):
        return st
    if st["remote"]:
        return {"ok": False, "error": f"This folder already has an origin: {st['remote']}"}
    args = ["gh", "repo", "create", repo, "--source", str(Path(path).resolve()),
            "--private" if private else "--public"]
    if push_now:
        args.append("--push")
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=_NET_TIMEOUT,
                           env={**os.environ, "GH_PROMPT_DISABLED": "1"})
    except Exception as e:                                  # noqa: BLE001
        return {"ok": False, "error": str(e)}
    if r.returncode != 0:
        return {"ok": False, "error": (r.stderr or r.stdout or "gh failed").strip()}
    _, remote = _git(path, ["remote", "get-url", "origin"])
    return {"ok": True, "remote": remote, "pushed": push_now,
            "message": (r.stdout or r.stderr or "").strip()}
