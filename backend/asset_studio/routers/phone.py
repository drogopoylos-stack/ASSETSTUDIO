"""Settings -> Phone: switch the phone door on, make a code, remove a phone. For this PC only."""
from __future__ import annotations

from typing import Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from .. import phone, phone_away
from ..config import settings


def _this_pc(request: Request) -> None:
    """A code is a key to this PC. The API answers any web page (CORS is open), and the old LAN option
    can put it on the network, so these routes ask who is calling."""
    origin = request.headers.get("origin")          # "null" is a sandboxed page: foreign too
    host = request.client.host if request.client else ""
    named = urlparse("//" + request.headers.get("host", "")).hostname
    here = ("127.0.0.1", "localhost")
    if (origin and urlparse(origin).hostname not in here) or named not in here or not host.startswith("127."):
        raise HTTPException(403, "Only the Studio on this PC can do this.")


router = APIRouter(prefix="/api/phone", tags=["phone"], dependencies=[Depends(_this_pc)])


class SwitchBody(BaseModel):
    on: bool


@router.get("")
def status():
    return phone.status()


@router.post("")
def switch(body: SwitchBody):
    phone.switch(body.on)
    return phone.status()


class AwakeBody(BaseModel):
    mode: Literal["work", "always", "off"]


@router.post("/awake")
def awake(body: AwakeBody):
    settings.update({"phone_awake": body.mode})
    return phone.status()


class AwayBody(BaseModel):
    kind: Literal["", "cloudflare", "tailscale"]
    install: bool = False


@router.post("/away")
def away(body: AwayBody):
    """The address outside the house. `install` comes only from the button that says so."""
    if not body.kind:
        phone_away.off()
    elif not phone.running():
        raise HTTPException(409, "Switch phone access on first.")
    else:
        phone_away.on(body.kind, body.install)
    return phone.status()


@router.post("/code")
def code():
    if not phone.running():
        raise HTTPException(409, "Switch phone access on first.")
    return phone.new_code()


@router.delete("/devices/{device_id}")
def forget(device_id: str):
    phone.forget(device_id)
    return phone.status()
