"""Tells a phone in a pocket that an agent finished or asks something, and keeps the PC awake for it.

HOW A MESSAGE TRAVELS. The phone's browser names an address at Apple, Google, Mozilla or Microsoft. The
text is encrypted for that one phone (RFC 8291), so they carry it but cannot read it. The key that signs
for this Studio (RFC 8292) is made here, at the first use, and stays in data/phone.

WHAT COUNTS AS FINISHED. The rules of useTurnEndNotifier.ts: a chat that was at work and is still there,
at rest. One that vanished was cleaned up, not finished. Rest must hold for two looks, because an agent
that goes on by itself is at rest for a moment between two turns.

THE PC SLEEPS BY ITS OWN CLOCK, not by what agents do, and a sleeping PC answers no phone. While phone
access is on, a working agent holds it awake (settings "phone_awake": work, always, off).
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import struct
import threading
import time
from typing import Optional
from urllib.parse import urlparse

from .config import settings

LOOK = 2.0
WAITS = "Waiting for your answer"            # codex_app.live_state, while an approval is open
AWAKE = ("work", "always", "off")
_HOSTS = re.compile(r"(^|\.)(fcm\.googleapis\.com|push\.apple\.com|push\.services\.mozilla\.com|notify\.windows\.com)$")
_stop: Optional[threading.Event] = None
_watching: dict[str, tuple[str, float]] = {}      # phone -> (chat on its screen, when)
_hushed: dict[str, float] = {}                    # chats the user stopped himself


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _raw(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# --- the two standards ------------------------------------------------------------------------
def available() -> bool:
    try:
        import cryptography  # noqa: F401
        return True
    except ImportError:                      # an update that did not install the new package yet
        return False


def _point(key) -> bytes:
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    return key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


def _own_key():
    from cryptography.hazmat.primitives import serialization as s
    from cryptography.hazmat.primitives.asymmetric import ec
    from . import phone
    path = phone._DEVICES.with_name("push.json")
    with phone._lock:
        pem = phone._load(path).get("key")
        if pem:
            return s.load_pem_private_key(pem.encode(), None)
        key = ec.generate_private_key(ec.SECP256R1())
        phone._save(path, {"key": key.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()).decode()})
        return key


def public_key() -> str:
    return _b64(_point(_own_key()))


def encrypt(text: bytes, phone_key: bytes, phone_secret: bytes, once=None, salt: bytes = b"") -> bytes:
    """RFC 8291. `once` and `salt` are new for every message; only the test names them."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    once, salt = once or ec.generate_private_key(ec.SECP256R1()), salt or secrets.token_bytes(16)
    mine = _point(once)
    shared = once.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), phone_key))
    mix = lambda salt_, secret, info, n: HKDF(hashes.SHA256(), n, salt_, info).derive(secret)
    secret = mix(phone_secret, shared, b"WebPush: info\0" + phone_key + mine, 32)
    box = AESGCM(mix(salt, secret, b"Content-Encoding: aes128gcm\0", 16))
    return salt + struct.pack(">IB", 4096, len(mine)) + mine + box.encrypt(
        mix(salt, secret, b"Content-Encoding: nonce\0", 12), text + b"\x02", None)


def _signed(endpoint: str) -> str:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    key, u = _own_key(), urlparse(endpoint)
    # The standard wants a contact address here. This one belongs to nobody, on purpose.
    claims = {"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": "mailto:noreply@example.com"}
    body = _b64(b'{"typ":"JWT","alg":"ES256"}') + "." + _b64(json.dumps(claims).encode())
    r, s = decode_dss_signature(key.sign(body.encode(), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={body}.{_b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={_b64(_point(key))}"


def post(sub: dict, note: dict) -> int:
    """The status the push service answered with. 404 and 410 = the phone took its address back."""
    import httpx
    data = encrypt(json.dumps(note, ensure_ascii=False).encode()[:3500], _raw(sub["p256dh"]), _raw(sub["auth"]))
    topic = hashlib.sha256(str(note.get("go")).encode()).hexdigest()[:24]       # a newer one replaces it on the way
    r = httpx.post(sub["endpoint"], content=data, timeout=15, follow_redirects=False, headers={
        "Authorization": _signed(sub["endpoint"]), "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream", "TTL": "43200", "Urgency": "high", "Topic": topic})
    return r.status_code


# --- which phones ---------------------------------------------------------------------------------
def problem(sub: dict) -> str:
    """Why this is not a push address. This PC must not be sent to any other server."""
    u = urlparse(str(sub.get("endpoint") or ""))
    try:
        keys = _raw(sub["p256dh"]), _raw(sub["auth"])
        port = u.port
    except (KeyError, ValueError, TypeError):
        return "The keys are not right."
    if u.scheme != "https" or port not in (None, 443) or u.username or not _HOSTS.search(u.hostname or ""):
        return "This push service is not known."
    return "" if len(keys[0]) == 65 and keys[0][0] == 4 and len(keys[1]) == 16 else "The keys are not right."


def subscribe(device: str, sub: Optional[dict], quiet: bool = False) -> None:
    from . import phone
    with phone._lock:
        d = phone._load(phone._DEVICES)
        if device in d:
            if sub:
                d[device]["push"] = {**{k: sub[k] for k in ("endpoint", "p256dh", "auth")}, "quiet": bool(quiet)}
            else:
                d[device].pop("push", None)
            phone._save(phone._DEVICES, d)


def state(device: str) -> dict:
    from . import phone
    mine = (phone._load(phone._DEVICES).get(device) or {}).get("push") or {}
    ok = available()
    return {"ok": ok, "key": public_key() if ok else "", "on": bool(mine), "quiet": bool(mine.get("quiet")),
            "endpoint": mine.get("endpoint") or ""}


def looking(device: str, fid: str) -> None:
    _watching[device] = (fid.lower(), time.monotonic())


def hush(fid: str) -> None:
    _hushed[fid.lower()] = time.monotonic()


def _hands_on_pc() -> bool:
    """Somebody used the keyboard or mouse of this PC in the last minute and a half."""
    if os.name != "nt":
        return False
    import ctypes

    class Last(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint), ("tick", ctypes.c_uint)]
    x = Last(ctypes.sizeof(Last), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(x)):
        return False
    return ((ctypes.windll.kernel32.GetTickCount() - x.tick) & 0xFFFFFFFF) < 90_000


def tell(note: dict, fid: str = "", only: str = "") -> int:
    """Send to every phone that asked for it and does not have this chat on its screen."""
    from . import phone
    sent = 0
    for did, d in phone._load(phone._DEVICES).items():
        sub = d.get("push")
        if not sub or (only and did != only) or phone.stale(d):
            continue
        chat, at = _watching.get(did, ("", 0.0))
        if fid and chat == fid.lower() and time.monotonic() - at < 4:
            continue
        if fid and sub.get("quiet") and _hands_on_pc():
            continue
        try:
            code = post(sub, note)
        except Exception:
            continue
        if code in (404, 410):
            subscribe(did, None)
        sent += code in (200, 201, 202)
    return sent


# --- what happened ------------------------------------------------------------------------------------
class Turns:
    """Compares two looks at live_status. `see` returns [(chat id, agent, "done" | "asks")]."""

    def __init__(self) -> None:
        self.busy: dict[str, str] = {}
        self.rest: set[str] = set()
        self.asked: set[str] = set()

    def see(self, st: dict) -> list[tuple[str, str, str]]:
        work = {k.lower(): w for k, w in (st.get("work") or {}).items()}
        there = {k.lower() for k in st.get("statuses") or {}}
        helped = {k.lower() for k, f in (st.get("agent_feeds") or {}).items() if f.get("count")}
        out = []
        for k, agent in list(self.busy.items()):
            if k in work or k in helped:
                self.rest.discard(k)
            elif k not in there:
                self.busy.pop(k)
                self.rest.discard(k)
            elif k not in self.rest:
                self.rest.add(k)
            else:
                self.busy.pop(k)
                self.rest.discard(k)
                out.append((k, agent, "done"))
        asks = {k for k, w in work.items() if w.get("activity") == WAITS}
        out += [(k, str(work[k].get("agent") or "claude"), "asks") for k in asks - self.asked]
        self.asked = asks
        self.busy.update({k: str(w.get("agent") or "claude") for k, w in work.items()})
        return out


def note_for(key: str, agent: str, what: str) -> Optional[dict]:
    from . import phone
    bare = key.removeprefix(agent + "--")
    pid = next((p for p in phone._projects() if p.lower() == bare), "")
    if not pid:
        return None
    name, said, d = phone._face(agent, phone._agents())["name"], "", {}
    try:
        d = phone.feed(pid, 60, agent)
        rows = [r for r in d["rows"] if r["kind"] in ("text", "question") and r.get("text")]
        if rows:
            said = phone._clip(re.sub(r"\s+", " ", phone._plain(rows[-1]["text"])), 180)
            if rows[-1]["kind"] == "question" or said.endswith("?"):
                what = "asks"
    except Exception:
        pass
    return {"title": d.get("name") or bare, "body": f"{name} {'asks' if what == 'asks' else 'finished'}" + (f": {said}" if said else "."),
            "go": f"/c/{pid}/{agent}"}


# --- the watcher ---------------------------------------------------------------------------------------
def _hold(awake: bool) -> None:
    """For this thread only: Windows forgets it when the thread ends. The screen may still go dark."""
    if os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | (0x1 if awake else 0))


def _watch(stop: threading.Event) -> None:
    from . import phone
    turns, held = Turns(), False
    while not stop.wait(LOOK):
        try:
            st = phone.live_status()
            mode = settings.get("phone_awake") or "work"
            want = mode == "always" or (mode == "work" and any((st.get("statuses") or {}).values()))
            if want != held:
                _hold(want)
                held = want
            for key, agent, what in turns.see(st):
                if time.monotonic() - _hushed.pop(key, -99.0) < 20:
                    continue
                if any(d.get("push") for d in phone._load(phone._DEVICES).values()):
                    note = note_for(key, agent, what)
                    if note:
                        # Not here: a slow push service must not hold up the next look.
                        threading.Thread(target=tell, args=(note, key), daemon=True).start()
        except Exception:
            continue
    if held:
        _hold(False)


def start() -> None:
    global _stop
    if _stop is None or _stop.is_set():
        _stop = threading.Event()
        threading.Thread(target=_watch, args=(_stop,), name="phone-push", daemon=True).start()


def stop() -> None:
    if _stop:
        _stop.set()
