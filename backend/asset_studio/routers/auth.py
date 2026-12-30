"""Claude Code login state + in-app re-login (browser) when auth fails with a 401."""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from .. import claude_accounts, claude_auth

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/claude")
def claude_status():
    """Current Claude login state — `needs_login` drives the re-login popup."""
    return claude_auth.status()


@router.post("/claude/login")
def claude_login():
    """Open Claude Code in a terminal so the user can (re)authenticate in the browser."""
    return claude_auth.open_login()


@router.post("/claude/recheck")
def claude_recheck():
    """Re-verify auth (after the user logs in) and return the refreshed status."""
    return claude_auth.recheck()


@router.get("/claude/limits")
def claude_limits():
    """Live usage-limit buckets (5h session / weekly / per-model e.g. Fable) — for the top bar."""
    return claude_auth.usage_limits()


# --- several accounts (claude_accounts.py). Plain `def`: each may run the CLI or touch the keychain,
# so they belong on the worker threads, never on the event loop.
class AccountBody(BaseModel):
    account: str


@router.get("/claude/accounts")
def claude_account_list():
    """Every account saved on this PC, which one is in use, and the sign-in in progress if any."""
    return claude_accounts.listing()


@router.post("/claude/accounts/switch")
def claude_account_switch(body: AccountBody):
    """Use another saved account, in every workspace. Refused while Claude works."""
    return claude_accounts.switch(body.account)


@router.post("/claude/accounts/add")
def claude_account_add():
    """Sign in to one more account in the browser. The one in use stays in use."""
    return claude_accounts.add()


@router.post("/claude/accounts/agent")
def claude_account_agent(body: AccountBody):
    """Sign in to a saved account once more, for tasks that a chat sends to it by number."""
    return claude_accounts.add(agent_for=body.account)


@router.post("/claude/accounts/add/cancel")
def claude_account_add_cancel():
    return claude_accounts.cancel_add()


@router.post("/claude/accounts/forget")
def claude_account_forget(body: AccountBody):
    """Remove a saved login from this PC. The account itself is not changed."""
    return claude_accounts.forget(body.account)
