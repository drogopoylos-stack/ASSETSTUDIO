"""Running now: the local servers and MCP helpers on this PC, their RAM, and Stop (local_servers.py)."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel

from .. import local_servers

router = APIRouter(prefix="/api/local-servers", tags=["local-servers"])


@router.get("")
def running_now():
    return local_servers.snapshot()


class StopBody(BaseModel):
    ids: list[str] = []
    servers: bool = True
    mcp: bool = True


@router.post("/stop")
def stop(body: StopBody):
    return local_servers.stop(body.ids, servers=body.servers, mcp=body.mcp)


class StopAllBody(BaseModel):
    servers: bool = True
    mcp: bool = True


@router.post("/stop-all")
def stop_all(body: Optional[StopAllBody] = None):
    b = body or StopAllBody()
    return local_servers.stop([], servers=b.servers, mcp=b.mcp, everything=True)


class AutostartBody(BaseModel):
    name: str
    source: str
    enabled: bool


@router.post("/autostart")
def autostart(body: AutostartBody):
    return local_servers.set_autostart(body.name, body.source, body.enabled)
