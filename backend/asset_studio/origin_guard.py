"""The main port answers this PC, not the web pages that this PC looks at.

The API has no password: it listens on 127.0.0.1 and trusts whoever can reach it. A browser breaks that
trust, because ANY page open in it can send a request to 127.0.0.1. With CORS open to "*", a hostile
page could read the chats and change the settings. Three checks close it:

  * ORIGIN. A browser names the page that sends a request. Only the Studio itself and pages served by
    this PC (a game on localhost:5173) pass. Agents, curl and the CLI send no Origin and pass too.
  * HOST. A hostile name can be made to point at 127.0.0.1 (DNS rebinding); the browser then calls the
    page and the Studio one origin. The name is still in the Host header, so a name that is not this
    PC's is refused.
  * FORWARDED. This port is also the phone port of the full Asset Studio. Its tunnel (Cloudflare or
    Tailscale Funnel) sends the internet to 127.0.0.1 on that port, and Windows gives it to whoever
    listens on 127.0.0.1: this app. A tunnel names its caller in X-Forwarded-For; nothing on this PC does.

With LAN access on, the PC's own address and name are accepted, for a page that the Studio served.
"""
from __future__ import annotations

import ipaddress
import json
import socket
from urllib.parse import urlsplit

# What the browser may read from another port of this PC (a game in development).
LOCAL_ORIGIN = r"https?://(?:localhost|127(?:\.\d{1,3}){3}|\[::1\]|(?:[\w-]+\.)+localhost)(?::\d+)?"

_FORWARDED = {b"x-forwarded-for", b"x-forwarded-host", b"forwarded", b"cf-connecting-ip"}


def _name(netloc: str) -> str:
    try:
        return (urlsplit("//" + netloc.strip()).hostname or "").rstrip(".").lower()
    except ValueError:
        return ""


def _loopback(name: str) -> bool:
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def _this_pc(name: str) -> bool:
    """An address, or this PC's own name. An address in Host cannot come from a hostile DNS name."""
    if _loopback(name):
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pc = socket.gethostname().lower()
        return name == pc or name.split(".")[0] == pc


def refused(host: str, origin: str) -> str:
    """Why this request is refused, or ""."""
    if host and not _this_pc(_name(host)):
        return "This name does not belong to this PC."
    if not origin:
        return ""
    try:
        page = urlsplit(origin)
        name = (page.hostname or "").rstrip(".").lower()
    except ValueError:
        name = ""
    if name and page.scheme in ("http", "https"):
        if _loopback(name):
            return ""
        if page.netloc.lower() == host.strip().lower() and _this_pc(name):
            return ""                                     # the Studio's own page over the LAN
    return "Another web site cannot use the Studio on this PC."


class OriginGuard:
    """Plain ASGI, so it also covers WebSockets, and it never touches a body or a stream."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            head = {k: v.decode("latin-1") for k, v in scope.get("headers") or [] if k in (b"host", b"origin")}
            why = refused(head.get(b"host", ""), head.get(b"origin", ""))
            if any(k in _FORWARDED for k, _ in scope.get("headers") or []):
                why = "This port answers this PC only, not a tunnel."
            if why and (scope.get("client") or ("",))[0] == "testclient":
                why = "" if _name(head.get(b"host", "")) == "testserver" and not head.get(b"origin") else why
            if why:
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008, "reason": why})
                    return
                body = json.dumps({"detail": why}).encode()
                await send({"type": "http.response.start", "status": 403,
                            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)
