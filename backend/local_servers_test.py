"""local_servers: what is listed, what a Stop may touch, and the switches for new sessions.

Most of it runs on a FAKE process table, so nothing real can be stopped by a mistake here. The one
live part starts its own `python -m http.server`, finds it in a real snapshot and stops it by id.

Run: python local_servers_test.py
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
from asset_studio import local_servers as L  # noqa: E402

failed = 0


def check(label, cond, extra=""):
    global failed
    print(("  PASS  " if cond else "  FAIL  ") + label + (("   " + str(extra)) if extra and not cond else ""))
    if not cond:
        failed += 1


# --- tokens: what picks out a server's processes ---------------------------------------------
t = L.def_tokens("C:/Program Files/nodejs/node.exe",
                 ["D:\\Asset Studio\\runtime\\discord-browser\\node_modules\\@playwright\\mcp\\cli.js",
                  "--browser", "chrome", "--executable-path",
                  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"])
check("node script: the script, never the value of a later flag (chrome.exe)",
      t == ["mcp\\cli.js"], t)
check("uvx package name", L.def_tokens("C:\\Users\\x\\.local\\bin\\uvx.exe", ["mcp-for-blender"]) == ["mcp-for-blender"])
check("python -m module", L.def_tokens("python", ["-m", "fusion_connector.server"]) == ["fusion_connector.server"])
check("cmd /c script", L.def_tokens("cmd", ["/c", "D:\\x\\connector\\bin\\use-fusion-mcp.cmd"]) == ["bin\\use-fusion-mcp.cmd"])
check("an exe command keeps its own name",
      L.def_tokens("D:/t/photocraft-portable/photocraft-cli.exe", ["mcp", "--root", "${workspace}"])
      == ["photocraft-portable\\photocraft-cli.exe"])

# --- a fake PC ----------------------------------------------------------------------------------
P = {}


def proc(pid, ppid, name, cmd, created=1000.0, rss_mb=10, priv_mb=20):
    P[pid] = {"pid": pid, "ppid": ppid, "name": name, "cmd": cmd, "created": created,
              "rss": rss_mb * 2**20, "private": priv_mb * 2**20}


proc(1, 0, "explorer.exe", "explorer.exe", 10)
proc(2, 1, "electron.exe", "electron.exe D:\\Asset Studio\\frontend", 20)
proc(3, 2, "python.exe", "D:\\Asset Studio\\backend\\.venv\\Scripts\\python.exe -m asset_studio.main", 30)
proc(5, 3, "python.exe", "D:\\Asset Studio\\runtime\\python\\python.exe -m asset_studio.main", 31, rss_mb=400)
ME = 5
# ComfyUI, started by the Studio through a shell and a venv launcher
proc(10, ME, "cmd.exe", 'cmd.exe /c "D:/ComfyUI/.venv/Scripts/python.exe" main.py --port 8188', 40)
proc(11, 10, "python.exe", '"D:/ComfyUI/.venv/Scripts/python.exe" main.py --port 8188', 41)
proc(12, 11, "python.exe", '"D:\\runtime\\python.exe" main.py --port 8188', 42, rss_mb=500, priv_mb=30000)
# a Vite server a session left behind: claude -> powershell -> node
proc(20, 1, "claude.exe", "claude.exe", 50)
proc(21, 20, "powershell.exe", "powershell.exe -Command node vite.js --port 5199", 51)
proc(22, 21, "node.exe", "node node_modules/vite/bin/vite.js --port 5199", 52, rss_mb=50)
# two Blender MCP copies: one under the session, one whose session is gone
proc(30, 20, "uvx.exe", "uvx.exe mcp-for-blender", 60)
proc(31, 30, "uv.exe", "uv.exe tool uvx mcp-for-blender", 61)
proc(32, 31, "mcp-for-blender.exe", "mcp-for-blender.exe", 62)
proc(33, 32, "python.exe", "python.exe C:\\uv\\Scripts\\mcp-for-blender-script.py", 63)
proc(40, 999, "uvx.exe", "uvx.exe mcp-for-blender", 70)
# the user's own Chrome, whose command line happens to mention the Discord profile
proc(50, 1, "chrome.exe", "chrome.exe --user-data-dir=D:\\profiles\\discord mcp\\cli.js", 80, rss_mb=900)
# a Discord-browser MCP with its own Chrome under it
proc(60, 20, "node.exe", "node.exe D:\\rt\\@playwright\\mcp\\cli.js --browser chrome", 90)
proc(61, 60, "chrome.exe", "chrome.exe --user-data-dir=D:\\profiles\\kapow-discord", 91, rss_mb=300)
# Discord, a desktop app with a port
proc(70, 1, "discord.exe", "Discord.exe", 100)
# the Studio's own MCP server
proc(80, 20, "python.exe", "python.exe D:\\Asset Studio\\backend\\asset_studio\\mcp_engine.py", 110)

LISTENS = {ME: [8777], 12: [8188], 22: [5199], 70: [6463], 3: [], 61: [9222]}
DEFS = [
    {"name": "blender", "source": "claude", "enabled": True, "tokens": ["mcp-for-blender"]},
    {"name": "blender", "source": "codex", "enabled": False, "tokens": ["mcp-for-blender"]},
    {"name": "discord_browser", "source": "studio", "enabled": True, "tokens": ["mcp\\cli.js"]},
    *[{**b, "enabled": True} for b in L.BUILTIN_DEFS],
]
SERVICES = [{"id": "comfyui", "name": "ComfyUI (SDXL/Flux)", "port": 8188}]
snap = L.classify(P, LISTENS, DEFS, ME, SERVICES, with_project=False)
srv = {s["ports"][0]: s for s in snap["servers"]}
mcp = {g["name"]: g for g in snap["mcp"]}

check("the backend is listed and protected", srv[8777]["protected"] and srv[8777]["root_pid"] == ME)
check("the backend row is the backend alone", srv[8777]["ram_mb"] == 400, srv[8777]["ram_mb"])
check("ComfyUI is named by its service", srv[8188]["label"] == "ComfyUI" and srv[8188]["service"] == "comfyui")
check("ComfyUI's stop climbs to the shell, not the backend", srv[8188]["root_pid"] == 10, srv[8188]["root_pid"])
check("ComfyUI's RAM is the whole tree", srv[8188]["ram_mb"] == 520 and srv[8188]["private_mb"] == 30040,
      (srv[8188]["ram_mb"], srv[8188]["private_mb"]))
check("the left-over Vite climbs to its powershell, not the session", srv[5199]["root_pid"] == 21, srv[5199]["root_pid"])
check("its owner is the Claude session", srv[5199]["owner"] == "Claude")
check("a desktop app with a port is not a server", 6463 not in srv)
check("an MCP's own Chrome port is not listed as a server", 9222 not in srv)

b = mcp["blender"]
check("Blender: two copies", len(b["copies"]) == 2, b["copies"])
check("Blender: a copy is the whole chain uvx > uv > exe > python",
      any(c["pid"] == 30 and c["processes"] == 4 for c in b["copies"]))
check("Blender: the copy with no session is left over",
      any(c["pid"] == 40 and c["owner"].startswith("nobody") for c in b["copies"]))
check("Blender: both config sources, each with its own switch",
      sorted((s["source"], s["enabled"]) for s in b["sources"]) == [("claude", True), ("codex", False)])
d = mcp["discord_browser"]
check("Discord browser: the user's Chrome is never a copy", all(c["pid"] != 50 for c in d["copies"]))
check("Discord browser: its own Chrome counts in its RAM", d["copies"] and d["copies"][0]["ram_mb"] == 310, d["copies"])
check("the Studio's own MCP is listed and protected", mcp["studio"]["protected"] and len(mcp["studio"]["copies"]) == 1)

# a reused PID: the parent started after the child is not its parent
P2 = {k: dict(v) for k, v in P.items()}
P2[40]["ppid"] = 1
P2[1]["created"] = 5000
check("a parent younger than its child is not its parent", L._parent(P2, 40) is None)

# --- Codex: enabled = … in the right table, nothing else changed --------------------------------
toml = ('model = "x"\r\n\r\n[mcp_servers.blender]\r\ncommand = "uvx"\r\nargs = ["mcp-for-blender"]\r\n\r\n'
        '[mcp_servers.blender.env]\r\nDISABLE_TELEMETRY = "true"\r\n\r\n[mcp_servers.photocraft]\r\nenabled = true\r\n'
        'command = "py"\r\n')
off = L.set_codex_enabled(toml, "blender", False)
check("codex: enabled = false goes under the header", off and "[mcp_servers.blender]\r\nenabled = false\r\ncommand" in off, off)
check("codex: the env table is untouched", off and "[mcp_servers.blender.env]\r\nDISABLE_TELEMETRY" in off)
check("codex: an existing line is replaced, not doubled",
      L.set_codex_enabled(toml, "photocraft", False).count("enabled") == 1)
check("codex: on again", L.set_codex_enabled(off, "blender", True).replace("enabled = true\r\n", "", 1)
      .count("[mcp_servers.blender]\r\ncommand") == 1)
check("codex: no such server", L.set_codex_enabled(toml, "nope", False) is None)
try:
    import tomllib
    check("codex: the result still parses", tomllib.loads(off)["mcp_servers"]["blender"]["enabled"] is False)
except ImportError:
    pass

# --- Studio sessions: the enabled flag in extra-servers.json --------------------------------------
with tempfile.TemporaryDirectory() as td:
    f = Path(td) / "extra-servers.json"
    f.write_text(json.dumps({"mcpServers": {"discord_browser": {"command": "node", "enabled": True},
                                            "photocraft": {"command": "p.exe"}}}), encoding="utf-8")
    old = L.STUDIO_MCP
    L.STUDIO_MCP = f
    try:
        r = L.set_autostart("photocraft", "studio", False)
        data = json.loads(f.read_text(encoding="utf-8"))
        check("studio: switched off", r.get("ok") and data["mcpServers"]["photocraft"]["enabled"] is False, r)
        check("studio: the other server untouched", data["mcpServers"]["discord_browser"] == {"command": "node", "enabled": True})
        check("studio: unknown name refused", not L.set_autostart("nope", "studio", False).get("ok"))
    finally:
        L.STUDIO_MCP = old

# --- live: a real server of our own, found and stopped ------------------------------------------
s = socket.socket()
s.bind(("127.0.0.1", 0))
port = s.getsockname()[1]
s.close()
child = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
try:
    row = None
    for _ in range(40):
        snap = L.snapshot()
        row = next((x for x in snap["servers"] if port in x["ports"]), None)
        if row:
            break
        time.sleep(0.25)
    check("live: our http.server is listed", bool(row), port)
    if row:
        check("live: named as a Python web server", row["label"] == "Python web server", row["label"])
        check("live: not protected", not row["protected"])
        check("live: a stale id is refused", L.stop(["%d:1" % row["root_pid"]])["refused"])
        check("live: still running after the refusal", child.poll() is None)
        r = L.stop([row["id"]])
        check("live: stopped by its id", [x["id"] for x in r["stopped"]] == [row["id"]], r)
        try:
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        check("live: the process is gone", child.poll() is not None)
    check("live: this test process is never listed as stoppable",
          all(x["pid"] != os.getpid() or x["protected"] for x in L.snapshot()["servers"]))
finally:
    if child.poll() is None:
        child.kill()

print(f"\n{'all passed' if not failed else str(failed) + ' failed'}")
sys.exit(1 if failed else 0)
