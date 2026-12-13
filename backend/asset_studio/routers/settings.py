"""App settings + API-key management (keys live in the OS keychain, never on disk
in plaintext, and are never returned to the client — only their presence)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from .. import keychain
from ..config import settings

router = APIRouter(prefix="/api", tags=["settings"])

# key_name -> label/help shown in the UI
KNOWN_KEYS = {
    "openai": "OpenAI (Codex can sign in with an API key)",
    "anthropic": "Anthropic (Claude Code with an API key)",
}


@router.get("/settings/agent-notes")
def agent_notes(cwd: str = ""):
    """Every note a session is told, each with its own switch and the tokens it costs per turn."""
    from .. import cc_session
    return cc_session.agent_notes_catalog(cwd)



@router.get("/settings")
def get_settings():
    return settings.all()


class SettingsPatch(BaseModel):
    patch: dict[str, Any]


def _side_effects(patch: dict[str, Any]) -> None:
    """Make a toggle that was just turned ON actually work, now — not on the next restart.
    Shared by the settings and the plugins routes so both behave the same."""
    # Kick off the Studio-owned install right away (background; no-op if already present) so a
    # fresh PC doesn't sit there with Graphify on and never working.
    if patch.get("cc_graphify"):
        try:
            from .. import graphify_index
            graphify_index.ensure_installed()
        except Exception:
            pass
    # Same for the web tools: turning it on with nothing installed would be a switch that does
    # nothing, which is indistinguishable from a broken feature.
    if patch.get("cc_web_tools"):
        try:
            from .. import web_tools
            web_tools.ensure_installed()
        except Exception:
            pass
    # Picking an output style must find the file there — write the bundled ones if they're missing.
    if patch.get("cc_output_style"):
        try:
            from .. import output_styles
            output_styles.ensure_installed()
        except Exception:
            pass
    # The sweeper threads start at boot and re-read the setting every tick, so turning it OFF
    # takes effect at once. Turning it ON after a boot where it never started needs this.
    if patch.get("sweep_browser_windows"):
        try:
            from .. import window_sweeper
            window_sweeper.start()
        except Exception:
            pass
    # BOOST applied as a plain settings write (the Settings page, or any other caller) must move
    # the profile with it and save what it replaced — otherwise `boost: true` alone would turn on
    # the button and none of the economy behind it, which reads as a feature that does nothing.
    if "boost" in patch:
        try:
            from .. import boost
            boost.set_enabled(bool(patch["boost"]))
        except Exception:
            pass
    # REMOTE the same way: the switch alone is a stored boolean, and the watcher thread that
    # sends to the phone and reads the replies is what makes it mean anything.
    if "remote" in patch:
        try:
            from .. import remote
            remote.set_enabled(bool(patch["remote"]))
        except Exception:
            pass


@router.get("/boost")
def boost_status():
    """Everything the BOOST button shows: whether it is on, what it has saved, and what it moved."""
    from .. import boost
    return boost.status()


class BoostBody(BaseModel):
    on: bool


@router.put("/boost")
def set_boost(body: BoostBody):
    """The ON/OFF button. Saving and restoring the switches it touches happens in boost.py."""
    from .. import boost
    return boost.set_enabled(body.on)


class BoostPreview(BaseModel):
    text: str


@router.post("/boost/preview")
def boost_preview(body: BoostPreview):
    """What BOOST would do to THIS message, before it is sent — so the saving is visible and the
    rewrite is never something that happened to the user's words without them seeing it."""
    from .. import boost
    return boost.compress(body.text)


@router.post("/boost/forget")
def boost_forget():
    """Reset the running total, for a number that starts counting again."""
    from .. import boost
    return boost.forget()


# ---------------------------------------------------------------------------
# REMOTE - the Studio on your phone (see remote.py)
# ---------------------------------------------------------------------------

@router.get("/remote")
def remote_status():
    """Everything the REMOTE button shows. The bot token is never returned, only that one is set."""
    from .. import remote
    return remote.status()


class RemoteBody(BaseModel):
    on: bool


@router.put("/remote")
def set_remote(body: RemoteBody):
    """The ON/OFF button. The watcher thread lives in remote.py and survives a backend restart."""
    from .. import remote
    return remote.set_enabled(body.on)


class RemoteConfig(BaseModel):
    token: str = ""
    channel: str = ""
    images: bool | None = None
    min_turn_s: int = 0
    poll_s: int = 0


@router.put("/remote/config")
def remote_config(body: RemoteConfig):
    """Store the Discord bot token and channel id, after checking that both work."""
    from .. import remote
    return remote.configure(body.token, body.channel, body.images, body.min_turn_s, body.poll_s)


@router.post("/remote/test")
def remote_test():
    """Send one message to the phone now, so it is proved before the user walks away."""
    from .. import remote
    return remote.test()


@router.post("/remote/forget")
def remote_forget():
    """Reset the counters and the reply-routing table. The token and channel are kept."""
    from .. import remote
    return remote.forget()


@router.put("/settings")
def update_settings(body: SettingsPatch):
    result = settings.update(body.patch)
    _side_effects(body.patch)
    return result


@router.get("/plugins")
def list_plugins():
    """Every optional part of the Studio and whether it is on. A disabled tab is not
    mounted at all, so its code is never even downloaded."""
    from .. import plugins
    return {"plugins": plugins.list_plugins()}


class PluginPatch(BaseModel):
    patch: dict[str, bool]


@router.put("/plugins")
def update_plugins(body: PluginPatch):
    from .. import plugins
    applied = plugins.set_enabled(body.patch)
    _side_effects(applied)          # a helper turned on here must start working immediately
    return {"plugins": plugins.list_plugins(), "applied": applied}


@router.get("/output-styles")
def list_output_styles():
    """Installed output styles (~/.claude/output-styles/*.md) + the active one, for the chat
    toggle. Drop a new .md in that folder and it shows up here — no code change needed."""
    from .. import output_styles
    return {"active": (settings.get("cc_output_style") or "").strip(),
            "styles": output_styles.list_styles()}


@router.get("/graphify/query")
def graphify_query(root: str, q: str = "", to: str = "", limit: int = 12, path: str = "",
                   scan: int = 1, via: str = ""):
    """Ask the code graph a question and get an answer small enough to work with.

    This exists because reading graph.json is ~475k tokens on a real project — half a context
    window — so the graph was technically available and practically unusable. A query costs a
    few hundred tokens: where a symbol is, what it uses, what uses it, or a path between two."""
    from .. import graphify_index
    res = graphify_index.query(root, q=q, to=to, limit=limit, path=path, scan=bool(scan))
    # via=hook means the graph hook asked, on the model's behalf, before a search ran. Only then
    # does this touch the live indicator — a query you or the UI made is not the model working,
    # and labelling it as such would make the pulse lie.
    if via == "hook" and q and res.get("matches"):
        try:
            from .. import cc_session
            cc_session.note_graph_read(root, q)
        except Exception:
            pass          # the answer matters; the label is a nicety
    return res


@router.get("/graphify/status")
def graphify_status():
    """Is graphify usable, and is a background install running / did it fail — for the toggle UI."""
    from .. import graphify_index
    return graphify_index.install_status()


@router.get("/rtk/status")
def rtk_status():
    """Is RTK installed (and installing now if the switch is on and it is missing), and what has
    it saved — for the switch beside Graphify. Sync: it runs `rtk gain`, never on the event loop."""
    from .. import rtk_tool
    if settings.get("cc_rtk", True):
        rtk_tool.ensure_async()
    return rtk_tool.status()


class GraphifyPrebuild(BaseModel):
    path: str


@router.post("/graphify/prebuild")
def graphify_prebuild(body: GraphifyPrebuild):
    """Pre-build a workspace's code graph the moment it's OPENED (before the first message), so the
    graph is ready to use. No-op unless the Graphify toggle is on; installs graphify if missing;
    fire-and-forget (returns instantly, builds in the background, rate-limited per workspace)."""
    if not settings.get("cc_graphify"):
        return {"scheduled": False}
    from .. import graphify_index
    return {"scheduled": bool(graphify_index.refresh(body.path))}


@router.get("/keys")
def list_keys():
    names = dict(KNOWN_KEYS)
    return {
        "backend": keychain.backend_name(),
        "keys": [{"name": n, "label": label, "present": keychain.has_key(n)}
                 for n, label in names.items()],
    }


class KeyBody(BaseModel):
    value: str


@router.put("/keys/{name}")
def set_key(name: str, body: KeyBody):
    keychain.set_key(name, body.value)
    from .. import agents
    agents.invalidate()
    return {"ok": True, "present": keychain.has_key(name)}


@router.delete("/keys/{name}")
def delete_key(name: str):
    keychain.delete_key(name)
    return {"ok": True, "present": keychain.has_key(name)}
