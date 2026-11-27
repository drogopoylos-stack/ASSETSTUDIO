"""Source control over HTTP.

Status is a GET. Everything that CHANGES something is a POST with an explicit body, so nothing
here can happen because a page polled. Push especially: it leaves this machine, and it only ever
runs because someone pressed the button that says so.

Every handler is sync — each shells out to git, and a push over a slow line takes seconds — so
FastAPI runs them in the threadpool and never on the event loop.
"""
from __future__ import annotations

import os

from fastapi import APIRouter, Query
from pydantic import BaseModel

from .. import gitops

router = APIRouter(prefix="/api/git", tags=["git"])


@router.get("/status")
def status(path: str = Query(...)):
    """Branch, what changed, how far ahead or behind, the remote, and who git thinks you are."""
    return gitops.status(path)


@router.get("/github")
def github():
    """Whether the GitHub CLI is installed and signed in, and as whom. Read-only."""
    return gitops.gh_account()


class CommitBody(BaseModel):
    path: str
    message: str
    all_changes: bool = True


@router.post("/commit")
def commit(body: CommitBody):
    return gitops.commit(body.path, body.message, body.all_changes)


class PathBody(BaseModel):
    path: str


@router.post("/push")
def push(body: PathBody):
    """Send this branch up. Never forced; a diverged branch is refused, not resolved."""
    return gitops.push(body.path)


@router.post("/pull")
def pull(body: PathBody):
    """Fast-forward only, and only with a clean tree."""
    return gitops.pull(body.path)


@router.post("/fetch")
def fetch(body: PathBody):
    """Ask the remote what it has. Changes no file and no local branch."""
    return gitops.fetch(body.path)


@router.get("/branches")
def branches(path: str = Query(...)):
    """Local branches with their remote and ahead/behind, then remote-only branches."""
    return gitops.branch_list(path)


@router.get("/history")
def history(path: str = Query(...), n: int = Query(30)):
    """This branch's last commits (unpushed ones marked) and what a pull would bring in."""
    return gitops.history(path, max(1, min(200, n)))


class BranchBody(BaseModel):
    path: str
    branch: str


@router.post("/switch")
def switch(body: BranchBody):
    """Check out another branch; refused with uncommitted changes."""
    return gitops.switch(body.path, body.branch)


@router.post("/branch")
def new_branch(body: BranchBody):
    """Make a branch here and switch to it."""
    return gitops.create_branch(body.path, body.branch)


@router.get("/overview")
def overview(fetch: bool = Query(False)):
    """Every open workspace that is a git repository, one row per repository."""
    from .. import workspace
    return gitops.overview(workspace.roots(), fetch_first=fetch)


class PathsBody(BaseModel):
    paths: list[str]


@router.post("/pull-all")
def pull_all(body: PathsBody):
    """Fast-forward each of these repositories; each keeps every refusal a single pull has.
    Only paths that are open workspaces' repositories are accepted."""
    from .. import workspace
    known = {os.path.normcase(r["path"]) for r in gitops.overview(workspace.roots())["repos"]}
    paths = [p for p in body.paths if os.path.normcase(os.path.normpath(p)) in known]
    return gitops.pull_all(paths)


class CreateRepoBody(BaseModel):
    path: str
    name: str = ""
    private: bool = True
    # Separate from creating it, and off by default: making somewhere to push and actually
    # publishing your code are two decisions, and only one of them is hard to take back.
    push: bool = False


@router.post("/github/create")
def github_create(body: CreateRepoBody):
    return gitops.gh_create_repo(body.path, body.name, body.private, body.push)
