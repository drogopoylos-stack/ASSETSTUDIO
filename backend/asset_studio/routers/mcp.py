"""GET /api/mcp/catalog — the Studio engine as MCP tools, for the stdio server in mcp_engine.py.

The server asks once per session, with the session's folder, and gets back exactly the tools
whose notes that session would get (see mcp_catalog). Nothing here runs a tool: each call goes
to the ordinary endpoint, so the MCP tools and the curl calls are the same calls.
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel

from .. import mcp_catalog, mcp_switches
from ..config import settings

router = APIRouter(prefix="/api/mcp", tags=["mcp"])


@router.get("/catalog")
def catalog(request: Request, cwd: str = "") -> dict:
    if settings.get("cc_mcp", True) is False:
        return {"ok": True, "instructions": "", "tools": [], "off": True}
    return mcp_catalog.catalog(request.app, cwd)


class ServerSwitch(BaseModel):
    project_id: str
    name: str
    on: bool


@router.get("/servers")
def servers(project_id: str) -> dict:
    """The connectors of the Claude chats in one project, and which of them it uses."""
    return mcp_switches.listing(project_id)


@router.post("/servers/check")
def check_servers(project_id: str) -> dict:
    """Which connectors work right now. Starts Claude Code for a few seconds; no message, no tokens."""
    return mcp_switches.check(project_id)


@router.post("/servers")
def switch_server(body: ServerSwitch) -> dict:
    return mcp_switches.switch(body.project_id, body.name, body.on)
