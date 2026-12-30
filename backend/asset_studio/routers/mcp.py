"""The connector (MCP server) switches of one project, for the panel in the chat (mcp_switches.py)."""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from .. import mcp_switches

router = APIRouter(prefix="/api/mcp", tags=["mcp"])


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
