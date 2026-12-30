"""The phone's address outside the house, with the steps done for the user.

A phone on another network cannot see this PC, and a phone's browser gives no microphone to a page
without HTTPS. Both ways below give this PC one fixed https:// address, and the phone installs nothing:

  cloudflare  The fastest: Cloudflare has a server in most cities. A small Worker in the USER'S OWN free
              account holds the address (<name>.<account>.workers.dev) and passes each request through a
              private tunnel to this PC. No domain needed. Cloudflare decrypts and encrypts again on the
              way, as it does for every site behind it.
  tailscale   Tailscale Funnel. Its relays are fewer and further away. The
              encryption ends in the Tailscale program on this PC, so nobody on the way can read a chat.

The user signs in once, on their page. Everything else is here: install, links, start, and off again.
Nothing in this file belongs to one account: what a setup makes is kept in data/phone/, on this PC.

THE ADDRESS IS PUBLIC, the chats are not. Whoever opens it finds phone.py's lock: a code that exists
for five minutes when the user asks for one, then a random key per phone. Only the phone's port is
published, never the Studio's.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import tempfile
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Optional

from .config import DATA_DIR, settings

_NW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PORTS = (443, 8443, 10000)                 # the only ones Funnel can publish
KINDS = {"cloudflare": ("Cloudflare.cloudflared", "cloudflared"), "tailscale": ("Tailscale.Tailscale", "Tailscale")}
_CF = DATA_DIR / "phone" / "cloudflare"      # this tunnel's key, address and log
_LINK = re.compile(r"https://login\.tailscale\.com/\S+")

# step: off | install | installing | signin | approve | starting | ready | error
_state: dict = {"step": "off", "link": "", "host": "", "error": ""}
_lock = threading.RLock()
_run = 0                                   # a newer on() or off() ends the thread of an older one


def exe(kind: str = "tailscale") -> str:
    folders = [os.environ.get(k) for k in ("ProgramFiles", "ProgramFiles(x86)")]
    for f in filter(None, folders):
        here = os.path.join(f, *(("Tailscale", "tailscale.exe") if kind == "tailscale" else ("cloudflared", "cloudflared.exe")))
        if os.path.isfile(here):
            return here
    return shutil.which(kind if kind == "tailscale" else "cloudflared") or ""


def _call(*args: str, timeout: float = 15) -> tuple[int, str]:
    try:
        r = subprocess.run([exe(), *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           stdin=subprocess.DEVNULL, timeout=timeout, creationflags=_NW)
        return r.returncode, r.stdout if r.returncode == 0 else (r.stderr or r.stdout)
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)


def _json(*args: str) -> dict:
    code, text = _call(*args)
    try:
        d = json.loads(text) if code == 0 else {}
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _published(cfg: dict, name: str, target: str) -> Optional[int]:
    """The port on which our own server is public already."""
    for key, web in (cfg.get("Web") or {}).items():
        host, _, port = key.rpartition(":")
        root = ((web or {}).get("Handlers") or {}).get("/") or {}
        if host == name and str(root.get("Proxy") or "").rstrip("/").endswith(":" + target) \
                and (cfg.get("AllowFunnel") or {}).get(key):
            return int(port)
    return None


def _free_port(cfg: dict) -> Optional[int]:
    """A port the user does not serve something else on: that is theirs to keep."""
    used = {str(p) for p in (cfg.get("TCP") or {})} | {k.rpartition(":")[2] for k in (cfg.get("Web") or {})}
    return next((p for p in PORTS if str(p) not in used), None)


def _set(run: int, **kw) -> bool:
    """Write the state, unless this thread was replaced."""
    with _lock:
        if run != _run:
            return False
        _state.update({"link": "", "error": "", **kw})
        return True


def status() -> dict:
    with _lock:
        d = dict(_state)
    host = d.pop("host")
    d["url"] = "https://" + host if d["step"] == "ready" else ""
    d["kind"] = kind()
    return d


def kind() -> str:
    k = settings.get("phone_away")
    return k if k in KINDS else ""


def host() -> str:
    """The public name, while it is switched on. The phone's server answers to it and to no other."""
    return _state["host"] if kind() else ""


def on(which: str, install: bool = False) -> None:
    global _run
    if kind() and kind() != which:
        off()
    settings.update({"phone_away": which})
    with _lock:
        _run += 1
        run = _run
    _set(run, step="starting", host="")
    threading.Thread(target=_go, args=(run, which, install), name="phone-away", daemon=True).start()


def pause() -> None:
    """The Studio closes. The choice stays, and the next start takes it up again."""
    global _run
    with _lock:
        _run += 1
        _state.update(step="off", link="", host="", error="")
    _end_tunnel()


def off() -> None:
    was = kind()
    pause()
    settings.update({"phone_away": ""})
    if was == "tailscale":
        unpublish()


def unpublish() -> None:
    from . import phone
    if not exe():
        return
    cfg = _json("funnel", "status", "--json")
    name = str((_json("status", "--json", "--peers=false").get("Self") or {}).get("DNSName") or "").rstrip(".").lower()
    port = _published(cfg, name, str(phone.port()))
    if port:
        _call("funnel", f"--https={port}", "off")


def _go(run: int, which: str, install: bool) -> None:
    try:
        if _missing(which):
            if not install:
                _set(run, step="install")
                return
            if not _install(run, which):
                return
        (_cloudflare if which == "cloudflare" else _tailscale)(run)
    except Exception as e:                 # a thread nobody waits for must still say what happened
        _set(run, step="error", error=str(e)[:300])


def _missing(which: str) -> list[tuple[str, str]]:
    """What this PC still needs: (winget package, its name). Cloudflare's sign-in program runs on Node."""
    need = [] if exe(which) else [KINDS[which]]
    if which == "cloudflare" and not _npx() and not _cf_saved():
        need.append(("OpenJS.NodeJS.LTS", "Node.js"))
    return need


def _install(run: int, which: str) -> bool:
    return all(_install_one(run, which, *one) for one in _missing(which))


def _install_one(run: int, which: str, package: str, name: str) -> bool:
    if not _set(run, step="installing"):
        return False
    try:
        r = subprocess.run(["winget", "install", "--id", package, "--exact", "--source", "winget",
                            "--silent", "--accept-package-agreements", "--accept-source-agreements"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           stdin=subprocess.DEVNULL, timeout=900, creationflags=_NW)
        why = ((r.stdout or r.stderr or "").strip().splitlines() or [""])[-1]
    except (OSError, subprocess.SubprocessError) as e:
        why = str(e)
    if (package, name) not in _missing(which):
        return True
    _set(run, step="error", error=f"{name} did not install. Install it yourself, then try again. {why[:160]}")
    return False


# --- Cloudflare ----------------------------------------------------------------------------
_tunnel: Optional[subprocess.Popen] = None


_WORKER = """// Asset Studio Light on a phone: one address, passed on to the Studio on the PC that made it.
// The Studio checks the phone. This only carries the request there, through a private tunnel.
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    url.protocol = "http:";                       // the tunnel itself is encrypted
    const headers = new Headers(request.headers);
    headers.set("X-Forwarded-For", request.headers.get("CF-Connecting-IP") || "");
    const has = !["GET", "HEAD"].includes(request.method);
    if (has && !(Number(request.headers.get("Content-Length")) <= 6000000)) return new Response("Too long.", { status: 413 });
    try {
      return await env.STUDIO.fetch(new Request(url, {
        method: request.method, headers, redirect: "manual", body: has ? await request.arrayBuffer() : undefined }));
    } catch (e) {
      return new Response(JSON.stringify({ error: "The PC is off, asleep or not connected." }),
        { status: 502, headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } });
    }
  },
};
"""
# What the sign-in page asks for: who the account is, Workers, and tunnels with their private services.
_SCOPES = ("account:read", "user:read", "workers_scripts:write", "connectivity:admin")


def _npx() -> str:
    here = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs" / "npx.cmd"
    return shutil.which("npx") or (str(here) if here.is_file() else "")


def _wrangler(home: str, *args: str, **kw) -> subprocess.Popen:
    """Cloudflare's own sign-in program. `home` keeps this sign-in apart from one the user has: it looks
    in the home folder first, then in the settings folder."""
    env = {**os.environ, "USERPROFILE": home, "HOME": home, "XDG_CONFIG_HOME": home, "WRANGLER_SEND_METRICS": "false", "CI": "", "NO_COLOR": "1"}
    env["PATH"] = str(Path(_npx()).parent) + os.pathsep + env.get("PATH", "")
    return subprocess.Popen([_npx(), "-y", "wrangler@4", *args], cwd=home, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                            errors="replace", creationflags=_NW, **kw)


def _kill_tree(p: subprocess.Popen) -> None:
    import psutil
    try:
        me = psutil.Process(p.pid)
        for c in [*me.children(recursive=True), me]:
            c.kill()
    except psutil.Error:
        pass


def _cf_login(run: int, home: str) -> str:
    """Cloudflare's page in the user's browser; then the key it gave, for the few calls of the setup."""
    p = _wrangler(home, "login", "--browser=false", "--scopes", *_SCOPES)
    seen: dict = {"link": "", "last": ""}

    def read() -> None:
        for line in p.stdout or ():
            m = re.search(r"https://dash\.cloudflare\.com/oauth2\S+", line)
            if m and not seen["link"]:
                seen["link"] = m.group(0)
                webbrowser.open(seen["link"])          # from here, so the browser starts in the user's own home
            elif line.strip():
                seen["last"] = line.strip()
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        while run == _run and p.poll() is None:
            _set(run, step="signin" if seen["link"] else "starting", link=seen["link"])
            time.sleep(0.5)
    finally:
        if p.poll() is None:
            _kill_tree(p)
    reader.join(3)
    if run != _run:
        return ""
    if p.returncode:
        raise RuntimeError("The Cloudflare sign-in did not finish. " + seen["last"][:160])
    out = _wrangler(home, "auth", "token").communicate(timeout=60)[0]
    key = next((ln.strip() for ln in reversed(out.splitlines()) if re.fullmatch(r"[\w.\-]{30,}", ln.strip())), "")
    if not key:
        raise RuntimeError("Cloudflare gave no key.")
    return key


def _cf_api(key: str, method: str, path: str, body=None, kind: str = "application/json"):
    data = None if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
    req = urllib.request.Request("https://api.cloudflare.com/client/v4" + path, data, method=method,
                                 headers={"Authorization": "Bearer " + key, "Content-Type": kind})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r).get("result")
    except urllib.error.HTTPError as e:
        if e.code == 404 and method == "GET":
            return None
        try:
            why = json.load(e)["errors"][0]["message"]
        except (ValueError, LookupError, TypeError):
            why = f"error {e.code}"
        raise RuntimeError("Cloudflare: " + str(why)[:240]) from None


def _random(n: int) -> str:
    return "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(n))


def _cf_saved() -> dict:
    try:
        d = json.loads((_CF / "address.json").read_text(encoding="utf-8"))
        return d if d.get("host") and d.get("tunnel_key") else {}
    except (OSError, ValueError):
        return {}


def _cf_setup(key: str) -> dict:
    """Make the tunnel, the private service behind it and the Worker in front, once per PC.

    The names have a random part: nobody finds the address by guessing, and two PCs of one user do not
    collide. Only the tunnel's own key stays on this PC."""
    from . import phone
    accounts = _cf_api(key, "GET", "/accounts") or []
    if not accounts:
        raise RuntimeError("This Cloudflare sign-in has no account.")
    acc = "/accounts/" + accounts[0]["id"]
    name = "studio-" + _random(8)
    sub = (_cf_api(key, "GET", acc + "/workers/subdomain") or {}).get("subdomain")
    if not sub:                                        # a new account has none; the user can rename it later
        sub = _cf_api(key, "PUT", acc + "/workers/subdomain", {"subdomain": "s" + _random(11)})["subdomain"]
    tunnel = _cf_api(key, "POST", acc + "/cfd_tunnel", {"name": name, "config_src": "cloudflare"})["id"]
    tunnel_key = _cf_api(key, "GET", f"{acc}/cfd_tunnel/{tunnel}/token")
    service = _cf_api(key, "POST", acc + "/connectivity/directory/services", {
        "name": name, "type": "http", "http_port": phone.port(),
        "host": {"ipv4": "127.0.0.1", "network": {"tunnel_id": tunnel}}})["service_id"]
    meta = {"main_module": "worker.js", "compatibility_date": "2026-09-01",
            "bindings": [{"type": "vpc_service", "name": "STUDIO", "service_id": service}]}
    edge = "studio" + _random(16)
    form = "".join(f'--{edge}\r\nContent-Disposition: form-data; name="{field}"{file}\r\nContent-Type: {ctype}\r\n\r\n{text}\r\n'
                   for field, file, ctype, text in (
                       ("metadata", "", "application/json", json.dumps(meta)),
                       ("worker.js", '; filename="worker.js"', "application/javascript+module", _WORKER)))
    _cf_api(key, "PUT", f"{acc}/workers/scripts/{name}", (form + f"--{edge}--\r\n").encode(),
            "multipart/form-data; boundary=" + edge)
    _cf_api(key, "POST", f"{acc}/workers/scripts/{name}/subdomain", {"enabled": True, "previews_enabled": False})
    d = {"host": f"{name}.{sub}.workers.dev", "tunnel_key": tunnel_key, "tunnel": tunnel, "service": service,
         "port": phone.port()}
    _CF.mkdir(parents=True, exist_ok=True)
    (_CF / "address.json").write_text(json.dumps(d), encoding="utf-8")
    return d


def _end_tunnel() -> None:
    """Ours only: the one started here, or the one a killed backend left (its number and start time)."""
    global _tunnel
    import psutil
    p, _tunnel = _tunnel, None
    try:                                  # wait for the end: until then it holds its log file
        if p is not None and p.poll() is None:
            p.kill()
            p.wait(5)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        d = json.loads((_CF / "running.json").read_text(encoding="utf-8"))
        old = psutil.Process(int(d["pid"]))
        if abs(old.create_time() - float(d["at"])) < 1 and old.name().lower().startswith("cloudflared"):
            old.kill()
            old.wait(5)
    except (OSError, ValueError, KeyError, psutil.Error):
        pass
    try:
        (_CF / "running.json").unlink(missing_ok=True)
    except OSError:
        pass


def _cloudflare(run: int) -> None:
    global _tunnel
    import psutil
    d = _cf_saved()
    if not d:
        with tempfile.TemporaryDirectory(prefix="studio-cf-", ignore_cleanup_errors=True) as home:
            key = _cf_login(run, home)
            if not key:
                return
            _set(run, step="starting")
            try:
                d = _cf_setup(key)
            finally:                              # the wide key ends here; the tunnel has its own
                try:
                    _wrangler(home, "logout").communicate(timeout=60)
                except (OSError, subprocess.SubprocessError):
                    pass
    _set(run, step="starting")
    _CF.mkdir(parents=True, exist_ok=True)
    # An empty settings file: one the user has for other tunnels must not steer this one.
    (_CF / "config.yml").write_text("{}", encoding="utf-8")
    wait = 2.0
    while run == _run:
        _end_tunnel()
        for old in _CF.glob("tunnel*.log"):
            try:
                old.unlink()
            except OSError:                   # still held: the new name below does not care
                pass
        log = _CF / f"tunnel-{_random(6)}.log"
        with _lock:
            if run != _run:
                return
            _tunnel = p = subprocess.Popen(
                [exe("cloudflare"), "tunnel", "--config", str(_CF / "config.yml"), "--no-autoupdate",
                 "--logfile", str(log), "run"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, creationflags=_NW,
                env={**os.environ, "TUNNEL_TOKEN": d["tunnel_key"]})     # not on the command line, where all can read it
        try:
            (_CF / "running.json").write_text(json.dumps({"pid": p.pid, "at": psutil.Process(p.pid).create_time()}))
        except psutil.Error:
            pass
        up = False
        _set(run, step="starting", host=d["host"])
        while run == _run and p.poll() is None:
            if not up and "Registered tunnel connection" in _tail(log) and _answers(d["host"]):
                up, wait = True, 2.0
                _set(run, step="ready")
            time.sleep(2 if up else 1)
        if run == _run:
            why = [ln for ln in _tail(log).splitlines() if '"error"' in ln or " ERR " in ln]
            _set(run, step="error", error="The connection to Cloudflare stopped. Trying again. " + (why or [""])[-1][-160:])
            time.sleep(wait)
            wait = min(60, wait * 2)


def _answers(host: str) -> bool:
    """The whole way works, from the internet back to this PC. A new address waits for its certificate."""
    try:
        req = urllib.request.Request(f"https://{host}/icon.png", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as r:
            return r.status == 200
    except (OSError, ValueError):
        return False


def _tail(path: Path) -> str:
    try:
        return path.read_bytes()[-20000:].decode("utf-8", "replace")
    except OSError:
        return ""


# --- Tailscale -------------------------------------------------------------------------------
def _tailscale(run: int) -> None:
    from . import phone
    asked: Optional[subprocess.Popen] = None
    pub: Optional[subprocess.Popen] = None
    seen: dict = {"link": "", "last": ""}
    silent = 0
    try:
        while run == _run:
            st = _json("status", "--json", "--peers=false")
            state = st.get("BackendState") or ""
            if state in ("NeedsLogin", "Stopped", "NoState"):
                if asked is None or asked.poll() is not None:
                    asked = subprocess.Popen([exe(), "up"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                             stderr=subprocess.DEVNULL, creationflags=_NW)
                link = str(st.get("AuthURL") or "")
                link = link if _LINK.fullmatch(link) else ""
                _set(run, step="signin" if link else "starting", link=link)
            elif state == "NeedsMachineAuth":
                _set(run, step="error", error="Your Tailscale network must approve this PC first, on its admin page.")
            elif state == "Running":
                silent = 0
                name = str((st.get("Self") or {}).get("DNSName") or "").rstrip(".").lower()
                cfg = _json("funnel", "status", "--json")
                port = _published(cfg, name, str(phone.port()))
                if name and port:
                    _set(run, step="ready", host=name + ("" if port == 443 else f":{port}"))
                elif pub is None or pub.poll() is not None:
                    if pub is not None and not seen["link"] and seen["last"]:
                        _set(run, step="error", error=seen["last"][:300])
                    port = _free_port(cfg)
                    if port is None:
                        _set(run, step="error", error="Tailscale already publishes other things on all its ports.")
                        return
                    seen.update(last="")
                    pub = subprocess.Popen([exe(), "funnel", "--bg", "--yes", f"--https={port}", str(phone.port())],
                                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                           text=True, encoding="utf-8", errors="replace", creationflags=_NW)
                    threading.Thread(target=_read, args=(pub, seen), daemon=True).start()
                elif seen["link"]:
                    _set(run, step="approve", link=seen["link"])
            else:
                silent += 1
                if silent > 15:
                    _set(run, step="error", error="Tailscale does not answer. Open Tailscale from the Start menu.")
            time.sleep(20 if _state["step"] == "ready" else 2)
    finally:
        for p in (asked, pub):
            if p is not None and p.poll() is None:
                p.kill()


def _read(p: subprocess.Popen, seen: dict) -> None:
    for line in p.stdout or ():
        m = _LINK.search(line)
        if m:
            seen["link"] = m.group(0)
        elif line.strip():
            seen["last"] = line.strip()
