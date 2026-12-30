"""Several Claude accounts on one PC, and which one the Studio uses.

The Claude CLI knows ONE login: the ``claudeAiOauth`` block of ``~/.claude/.credentials.json`` plus
the ``oauthAccount`` block of ``~/.claude.json``. `claude auth login` with a second account
overwrites the first, so going back meant the whole browser sign-in again.

Here each login is kept, and switching puts the chosen one back in those two places. Nothing else
moves: projects, chats, skills and settings belong to the PC, not to the account, so every account
sees the same ones. A separate CLAUDE_CONFIG_DIR per account would have split all of that.

Four rules, each one there because breaking it loses a login:

* THE LIVE LOGIN IS SAVED BEFORE IT IS REPLACED. The CLI rotates tokens, so the copy on disk is the
  only current one; a switch that cannot save it is refused.
* A NEW ACCOUNT SIGNS IN SOMEWHERE ELSE. `claude auth login` runs with a throwaway CLAUDE_CONFIG_DIR,
  so the login in use is never touched, and running agents do not notice.
* NO SWITCH WHILE CLAUDE WORKS, and idle sessions are closed first. A process that still holds the
  old login could otherwise refresh it and write it back over the new one.
* A SWITCH THAT THE CLI DOES NOT CONFIRM IS UNDONE.

ONE TASK ON ANOTHER ACCOUNT needs no switch. Each account can have a SECOND sign-in, for agents only,
in a Claude home of its own (``data/claude_agents/<id>``). The CLI refreshes that login by itself, so
it never competes with the login that a switch moves around. Every account has a fixed number, so
"account 2" is the same one before and after a switch.

Tokens are stored in the OS keychain (Windows Credential Manager); an agent sign-in is where the CLI
itself keeps it, in its own home. ``data/claude_accounts.json``
holds only what the list shows: email, organisation, plan. No token is ever returned by the API.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

from . import keychain
from .config import DATA_DIR, claude_home, claude_json

_META = DATA_DIR / "claude_accounts.json"
_LOGIN_ROOT = DATA_DIR / "claude_login"
_AGENT_ROOT = DATA_DIR / "claude_agents"
_LOCK = threading.RLock()
_CREDS_NAME = ".credentials.json"
_login: dict = {}                       # the sign-in in progress: {"dir", "proc", "at"}
_login_result: dict = {}                # how the last one ended
_synced: dict = {"stamp": None}         # the credentials file we last saved, by mtime + size


# ---------------------------------------------------------------------------- reading the login
def _creds_file() -> Path:
    return claude_home() / _CREDS_NAME


def _read_json(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _oauth(creds: dict) -> dict:
    o = creds.get("claudeAiOauth")
    return o if isinstance(o, dict) and o.get("accessToken") else {}


def _key(account: str, org: str) -> str:
    """One entry per account AND organisation: the same email can hold a personal Max plan and a
    Team seat, and those are two different allowances."""
    return hashlib.sha256(f"{account}|{org}".encode()).hexdigest()[:20] if account else ""


def id_of(oauth: dict, profile: Optional[dict] = None) -> str:
    """Whose login is this? Newer CLIs write the ids beside the token; older ones only in the
    profile. "" when it cannot be said - never a guess."""
    if not oauth.get("accessToken"):
        return ""
    if oauth.get("accountUuid"):
        return _key(str(oauth["accountUuid"]), str(oauth.get("organizationUuid") or ""))
    p = profile if profile is not None else (_read_json(claude_json()).get("oauthAccount") or {})
    return _key(str(p.get("accountUuid") or ""), str(p.get("organizationUuid") or ""))


def _live() -> tuple[str, dict, dict]:
    """(id, oauth, profile) of the login on disk. The CLI writes its two files one after the other,
    so for a moment the token is the new account's and the profile still the old one's: then the id
    is "" and nothing is saved, because saving would file one account's token under the other."""
    oauth = _oauth(_read_json(_creds_file()))
    profile = _read_json(claude_json()).get("oauthAccount") or {}
    acc = oauth.get("accountUuid")
    if acc and profile.get("accountUuid") and acc != profile["accountUuid"]:
        return "", oauth, profile
    return id_of(oauth, profile), oauth, profile


def current() -> dict:
    """The account in use, for the screens that show whose numbers they are."""
    aid, _, profile = _live()
    return {"id": aid, "email": str(profile.get("emailAddress") or "")}


# ---------------------------------------------------------------------------- the saved logins
def _meta() -> dict:
    return _read_json(_META)


def _write_atomic(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        for i in range(20):             # Windows refuses the replace while a reader has it open
            try:
                os.replace(tmp, p)
                return
            except PermissionError:
                if i == 19:
                    raise
                time.sleep(0.1)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def _slot(aid: str) -> str:
    # Not the slot of the full Asset Studio on the same PC: to forget an account here must not remove it there.
    return f"light-claude-account-{aid}"


def _saved(aid: str) -> dict:
    try:
        d = json.loads(keychain.get_key(_slot(aid)) or "{}")
        return d if isinstance(d, dict) and d.get("accessToken") else {}
    except Exception:
        return {}


def _save(aid: str, oauth: dict, profile: dict) -> None:
    """Keep this login, and read it back: a token the keychain silently cut short is a lost login."""
    keychain.set_key(_slot(aid), json.dumps(oauth, separators=(",", ":")))
    if _saved(aid) != oauth:
        raise RuntimeError("the system keychain did not keep the login")
    meta = _meta()
    number = (meta.get(aid) or {}).get("n")
    meta[aid] = {**({"n": number} if number else {}), "email": profile.get("emailAddress") or "", "org": profile.get("organizationName") or "",
                 "plan": oauth.get("subscriptionType") or "", "profile": profile,
                 "expires": oauth.get("refreshTokenExpiresAt") or 0,
                 "added": (meta.get(aid) or {}).get("added") or time.time()}
    _write_atomic(_META, json.dumps(meta, indent=1))


def sync() -> str:
    """Save the login on disk if it changed since the last look; returns its id.

    Called by the usage poll and by the list, so an account is already kept before somebody signs
    in with another one in a terminal - and the kept token follows the CLI's own refreshes."""
    with _LOCK:
        try:
            st = _creds_file().stat()
            stamp = (str(_creds_file()), st.st_mtime_ns, st.st_size)
        except OSError:
            return ""
        aid, oauth, profile = _live()
        if aid and profile and stamp != _synced["stamp"]:
            try:
                if _saved(aid) != oauth or aid not in _meta():
                    _save(aid, oauth, profile)
                _synced["stamp"] = stamp
            except Exception:
                pass                    # the list still works; a switch checks this again and says so
        return aid


# ---------------------------------------------------------------------------- what is running
def _claude_sessions() -> list:
    """The live chats on the real Claude login. Kimi, Qwen and the rest run the same CLI with a home
    and a key of their own, so an account switch does not concern them."""
    from . import cc_session, mission
    return [(pid, lv) for pid, lv in list(cc_session._live.items()) if not mission.alt_prefix(pid)]


def busy() -> list[str]:
    """Folders where Claude works right now: a turn in progress, or a background agent still owed."""
    from . import cc_session, mission
    out = [pid for pid, _ in _claude_sessions()
           if cc_session.is_sending(pid) or cc_session._open_background(pid)]
    out += [pid for pid in list(cc_session._procs) if pid not in out and not mission.alt_prefix(pid)
            and cc_session.is_sending(pid)]
    return out


def _folder(project_id: str) -> str:
    try:
        from . import mission
        for r in mission.project_index():
            if str(r.get("id", "")).lower() == project_id.lower():
                return str(r.get("name") or project_id)
    except Exception:
        pass
    return project_id


def _close_idle() -> None:
    """End the idle Claude processes; the next message resumes the same chat on the new login. This is
    what the 15-minute reaper does to them anyway."""
    from . import cc_session
    for pid, lv in _claude_sessions():
        with cc_session._live_lock:
            if cc_session._live.get(pid) is not lv:
                continue
            cc_session._live.pop(pid, None)
        cc_session._kill_live(lv)


# ---------------------------------------------------------------------------- putting a login in place
class _JsonLock:
    """The lock the CLI itself takes on ~/.claude.json (a folder named <file>.lock), so our one edit
    and its frequent rewrites do not undo each other."""

    def __init__(self, p: Path):
        self.d = p.with_name(p.name + ".lock")

    def __enter__(self):
        end = time.time() + 8
        while True:
            try:
                self.d.mkdir()
                return self
            except FileExistsError:
                try:
                    if time.time() - self.d.stat().st_mtime > 15:     # its owner is gone
                        self.d.rmdir()
                        continue
                except OSError:
                    pass
                if time.time() > end:
                    raise RuntimeError("Claude Code is writing its settings. Try again in a moment.")
                time.sleep(0.1)

    def __exit__(self, *_):
        try:
            self.d.rmdir()
        except OSError:
            pass


def _install(oauth: dict, profile: dict) -> None:
    """Make this the login on disk. Every other key of both files is kept (MCP sign-ins, projects)."""
    cj = claude_json()
    with _JsonLock(cj):
        try:
            state = json.loads(cj.read_text(encoding="utf-8"))
        except FileNotFoundError:
            state = {}
        # Any other read error stops here: rewriting a file we could not read would erase it.
        cf = _creds_file()
        try:
            creds = json.loads(cf.read_text(encoding="utf-8"))
        except FileNotFoundError:
            creds = {}
        creds["claudeAiOauth"] = oauth
        _write_atomic(cf, json.dumps(creds, separators=(",", ":")))
        state["oauthAccount"] = profile
        _write_atomic(cj, json.dumps(state, indent=2, ensure_ascii=False))
    _synced["stamp"] = None


def _confirm(profile: dict) -> bool:
    """Ask the CLI who is signed in now. No answer at all (a slow PC) is not a "no"."""
    from . import claude_auth
    d = claude_auth._cli_status(force=True)
    if not d:
        return True
    if not d.get("loggedIn"):
        return False
    org = d.get("orgId")
    return not org or not profile.get("organizationUuid") or org == profile["organizationUuid"]


def _forget_caches() -> None:
    from . import claude_auth, model_access, usage
    usage.invalidate()
    claude_auth._cli_cache["data"] = None
    claude_auth.report_ok("switch")
    model_access.forget()               # which models are refused is a fact about ONE account


def switch(target: str) -> dict:
    with _LOCK:
        sync()
        now_id, oauth, profile = _live()
        if target == now_id and now_id:
            return listing()
        snap, info = _saved(target), _meta().get(target) or {}
        if not snap:
            return {"ok": False, "error": "This login is no longer saved. Sign in to the account again."}
        if _expired(info):
            return {"ok": False, "error": f"The saved login of {info.get('email') or 'this account'} has expired. "
                                          "Sign in to it again."}
        working = busy()
        if working:
            names = ", ".join(_folder(p) for p in working[:4])
            return {"ok": False, "busy": True,
                    "error": f"Claude works in: {names}. Switch when it is done. (Background work counts "
                             "for 15 minutes after its last sign of life.)"}
        if oauth:
            if not now_id:
                return {"ok": False, "error": "Claude Code is changing its login right now. Try again in a moment."}
            try:
                _save(now_id, oauth, profile)
            except Exception as e:
                return {"ok": False, "error": f"The current login could not be saved, so nothing was changed: {e}"}
        warm = _switch_cost()           # before the login changes: afterwards no chat is warm
        _close_idle()
        try:
            _install(snap, info.get("profile") or {})
            if not _confirm(info.get("profile") or {}):
                raise RuntimeError("Claude Code did not accept the saved login. Sign in to the account again.")
        except Exception as e:
            if oauth:
                try:
                    _install(oauth, profile)
                except Exception as e2:
                    return {"ok": False, "error": f"{e} The previous login could not be put back: {e2}"}
            _forget_caches()
            return {"ok": False, "error": str(e)}
        _forget_caches()
        sync()
        _log_switch(now_id, target, warm)
        return listing()


def forget(target: str) -> dict:
    """Drop a saved login from this PC. The one in use stays: that is what `claude auth logout` is for."""
    with _LOCK:
        if target == _live()[0]:
            return {"ok": False, "error": "This account is in use. Switch to another one first."}
        meta = _meta()
        if meta.pop(target, None) is not None:
            _write_atomic(_META, json.dumps(meta, indent=1))
        keychain.delete_key(_slot(target))
        if target and (_AGENT_ROOT / target).parent == _AGENT_ROOT:
            shutil.rmtree(_AGENT_ROOT / target, ignore_errors=True)
        return listing()


def _expired(info: dict) -> bool:
    try:
        exp = float(info.get("expires") or 0) / 1000.0
    except (TypeError, ValueError):
        return False
    return bool(exp) and exp < time.time()


def _log_switch(old: str, new: str, warm: dict) -> None:
    """The prompt cache belongs to ONE account, so after a switch every chat is sent in full once.
    Without a record nobody could say why a chat became expensive in the middle of the day."""
    try:
        with open(_META.with_name("claude_switches.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": round(time.time()), "from": old, "to": new, **warm}) + "\n")
    except OSError:
        pass


def _switch_cost() -> dict:
    try:
        now = time.time()
        warm = [int(lv.ctx_tokens) for _, lv in _claude_sessions()
                if lv.ctx_tokens and lv.last_api and now - lv.last_api < float(lv.cache_ttl or 300.0)]
        return {"chats": len(warm), "tokens": sum(warm)}
    except Exception:
        return {"chats": 0, "tokens": 0}


def listing() -> dict:
    """Every saved account, the one in use first, each with the usage last seen on it."""
    from . import usage
    login = login_status()              # first: it may be the moment a new account arrives
    active = sync()
    rows = []
    for aid, m in _numbered().items():
        rows.append({"id": aid, "number": m["n"], "agent": _agent_ready(aid), "name": m.get("email") or "Claude account", "workspace": m.get("org") or "",
                     "plan": str(m.get("plan") or "").capitalize(), "active": aid == active,
                     "expired": aid != active and _expired(m), "usage": usage.last_known(aid)})
    rows.sort(key=lambda r: (not r["active"], r["name"].lower()))
    # `busy` looks through agent journals, so it is left out of the fast poll during a sign-in.
    return {"ok": True, "accounts": rows, "login": login,
            "warm": _switch_cost() if len(rows) > 1 and not login["pending"] else {"chats": 0, "tokens": 0},
            "busy": [] if login["pending"] or len(rows) < 2 else [_folder(p) for p in busy()]}


# ---------------------------------------------------------------------------- adding one
def _drop(folder: Path) -> None:
    """Remove a throwaway login folder. It held a token, so only ever our own, and always."""
    if folder.parent == _LOGIN_ROOT:
        shutil.rmtree(folder, ignore_errors=True)


def add(agent_for: str = "") -> dict:
    """Open the browser sign-in for one more account, away from the login in use.

    `agent_for` is a saved account: the sign-in then becomes its login for agents, and nothing else."""
    from . import claude_auth
    with _LOCK:
        sync()                          # the one in use is kept before anything else happens
        if agent_for and agent_for not in _meta():
            return {"ok": False, "error": "This account is no longer saved. Add it again first."}
        cancel_add()
        _login_result.clear()
        for old in (_LOGIN_ROOT.iterdir() if _LOGIN_ROOT.is_dir() else []):
            _drop(old)                  # left by a backend that stopped mid-login
        folder = _LOGIN_ROOT / uuid.uuid4().hex[:12]
        folder.mkdir(parents=True)
        r = claude_auth.open_login(config_dir=str(folder))
        proc = r.pop("proc", None)
        if not r.get("ok"):
            _drop(folder)
            return r
        _login.update(dir=folder, proc=proc, at=time.time(), agent=agent_for)
        return {"ok": True, "login": {"pending": True}}


def cancel_add() -> dict:
    with _LOCK:
        proc, folder = _login.get("proc"), _login.get("dir")
        _login.clear()
        if proc is not None and proc.poll() is None:
            from . import cc_session
            cc_session._force_kill_tree(proc.pid)       # our own console window, by its PID
        if folder:
            _drop(folder)
        return {"ok": True}


def login_status() -> dict:
    """The sign-in in progress, finished off here the moment its login appears."""
    with _LOCK:
        folder = _login.get("dir")
        if not folder:
            return {"pending": False, **_login_result}
        oauth = _oauth(_read_json(folder / _CREDS_NAME))
        profile = _read_json(folder / ".claude.json").get("oauthAccount") or {}
        aid = id_of(oauth, profile)
        want = _login.get("agent")
        if aid and profile.get("emailAddress"):
            return _finish_agent(want, aid, folder, profile) if want else _finish_add(aid, oauth, profile)
        proc = _login.get("proc")
        if (proc is not None and proc.poll() is not None) or time.time() - _login["at"] > 900:
            cancel_add()
            _login_result.update(success=False, error="The sign-in window closed before the sign-in was complete.")
            return {"pending": False, **_login_result}
        return {"pending": True, **({"agent": _numbered()[want]["n"]} if want in _meta() else {})}


def _finish_add(aid: str, oauth: dict, profile: dict) -> dict:
    email = profile["emailAddress"]
    try:
        live_id = _live()[0]
        if aid == live_id or not _oauth(_read_json(_creds_file())):
            # The same account signed in again, or nobody was signed in: this IS the login to use.
            _install(oauth, profile)
            _forget_caches()
        _save(aid, oauth, profile)
        same = aid == live_id
        _login_result.update(success=True, error="", id=aid, email=email, same=same)
    except Exception as e:
        _login_result.update(success=False, error=f"The new login could not be saved: {e}")
    # The window closes by itself after a successful login; give it no reason to be killed mid-write.
    folder = _login.get("dir")
    _login.clear()
    if folder:
        _drop(folder)
    return {"pending": False, **_login_result}


# ---------------------------------------------------------------------------- an account for one task
# Any of these in the environment wins over the login of a Claude home, and the task would then run
# on another account without a word.
_AUTH_ENV = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
             "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")


def _numbered() -> dict:
    """The saved accounts, each with its number: oldest first, and kept for as long as it is saved."""
    with _LOCK:
        meta = _meta()
        new = sorted((a for a, m in meta.items() if not m.get("n")), key=lambda a: meta[a].get("added") or 0)
        for aid in new:
            used = {m.get("n") for m in meta.values()}
            meta[aid]["n"] = next(i for i in range(1, len(meta) + 1) if i not in used)
        if new:
            _write_atomic(_META, json.dumps(meta, indent=1))
        return meta


def _agent_ready(aid: str) -> bool:
    """Is there a sign-in for agents, and is it still THIS account's?"""
    home = _AGENT_ROOT / aid
    oauth = _oauth(_read_json(home / _CREDS_NAME))
    profile = _read_json(home / ".claude.json").get("oauthAccount") or {}
    return id_of(oauth, profile) == aid and not _expired({"expires": oauth.get("refreshTokenExpiresAt")})


def _finish_agent(want: str, aid: str, folder: Path, profile: dict) -> dict:
    email, info = profile["emailAddress"], _numbered().get(want) or {}
    try:
        if not info:
            raise RuntimeError("the account was removed")
        if aid != want:
            raise RuntimeError(f"the browser signed in to {email}, and account {info['n']} is {info.get('email')}. "
                               "Change the account on the browser page, then try again")
        home = _AGENT_ROOT / want
        state = {**_read_json(home / ".claude.json"), **_read_json(folder / ".claude.json")}
        _write_atomic(home / ".claude.json", json.dumps(state, indent=2, ensure_ascii=False))
        _write_atomic(home / _CREDS_NAME, (folder / _CREDS_NAME).read_text(encoding="utf-8"))
        _login_result.update(success=True, error="", id=aid, email=email, agent=info["n"])
    except Exception as e:
        _login_result.update(success=False, error=f"The sign-in for agents was not saved: {e}.")
    _login.clear()
    _drop(folder)
    return {"pending": False, **_login_result}


def agent_env(number: int, env: dict) -> dict:
    """`env` for one Claude run on account `number`. Raises with the reason when that account cannot be
    used: a task never moves to another account by itself."""
    aid, info = next(((a, m) for a, m in _numbered().items() if m["n"] == number), ("", {}))
    if not aid:
        raise ValueError(f"There is no Claude account {number}. The numbers are in Settings -> Coding agents.")
    if not _agent_ready(aid):
        raise ValueError(f"Claude account {number} ({info.get('email')}) has no valid sign-in for agents. "
                         "Click \"Sign in for agents\" beside it in Settings -> Coding agents.")
    home = _AGENT_ROOT / aid
    try:                                # the user's own instructions, as every other Claude agent has them
        shutil.copyfile(claude_home() / "CLAUDE.md", home / "CLAUDE.md")
    except FileNotFoundError:
        (home / "CLAUDE.md").unlink(missing_ok=True)
    return {**{k: v for k, v in env.items() if k.upper() not in _AUTH_ENV}, "CLAUDE_CONFIG_DIR": str(home)}


# ---------------------------------------------------------------------------- resuming across accounts
_flag_cache: dict = {}


def resume_flags(exe: str) -> list[str]:
    """`--allow-account-switch` lets a chat started on one account continue on another. Only with two
    saved accounts, and only on a CLI that has the flag: an older one stops at an unknown option."""
    if len(_meta()) < 2:
        return []
    try:
        stamp = (exe, os.stat(exe).st_mtime_ns)
    except OSError:
        return []
    if stamp not in _flag_cache:
        try:
            r = subprocess.run([exe, "--help"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            _flag_cache[stamp] = "--allow-account-switch" in (r.stdout or "")
        except Exception:
            return []
    return ["--allow-account-switch"] if _flag_cache[stamp] else []
