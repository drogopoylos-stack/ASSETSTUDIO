"""Pictures stay in the chat they belong to, and a chat does not fill up with them.

  1. gpt_images      a GPT run is shown only where a call names its folder, never by time alone
  2. delegates       a queue job without an owner goes to the chat whose command calls the queue
  3. picture_gate    the main chat opens five pictures, then the rest go to a cheaper agent

Run: .venv/Scripts/python.exe picture_owner_test.py     (no provider, no backend)
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ["ASSET_STUDIO_DATA"] = tempfile.mkdtemp(prefix="picture_owner_")
from asset_studio import cc_session, delegates, engines, gpt_images as g, picture_gate as gate, workspace  # noqa: E402

bad = 0


def check(name, ok):
    global bad
    bad += not ok
    print(("  ok   " if ok else "  FAIL ") + name)


def call(uid, at, command, cwd, tool="Bash", key="command"):
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(at))
    return {"timestamp": stamp, "cwd": cwd, "message": {"content": [
        {"type": "tool_use", "id": uid, "name": tool, "input": {key: command}}]}}


now = time.time()
workspace.roots = lambda: [{"id": "novel", "path": "G:\\novel"}, {"id": "game", "path": "G:\\GAME"}]
novel = [call("a", now - 60, "python tools/gpt_image.py x -o assets/x.png", "G:\\novel"),
         call("b", now - 60, "codex exec -C D:/tmp/novel-s09 - < brief.txt", "G:\\novel")]
game = [call("c", now - 60, "W=/d/tmp/game-art/ref; cd $W; codex exec - < brief.txt", "G:\\GAME"),
        call("d", now - 60, "Draw the foes in D:\\tmp\\game-foes with codex", "G:\\GAME", "Agent", "prompt")]


def mine(entries, feed, cwd):
    return g._mine(now - 30, cwd, g._windows(entries, now), g._folder_of(feed, entries))


print("[1] GPT pictures")
check("the project's own folder", mine(novel, "novel", "G:\\novel\\assets\\gptimg_1"))
check("a scratch folder the command names", mine(novel, "novel", "D:\\tmp\\novel-s09"))
check("not a run of another project at the same moment", not mine(novel, "novel", "D:\\tmp\\game-art\\ref"))
check("the other project gets it (Git Bash path)", mine(game, "game", "D:\\tmp\\game-art\\ref"))
check("a subagent's run, named in its task", mine(game, "game", "D:\\tmp\\game-foes\\hound"))
check("not a folder whose name only starts the same", not mine(novel, "novel", "D:\\tmp\\novel-s09-other"))
check("not a run in the shared D:\\tmp itself", not mine(
    [call("e", now - 60, "codex exec -C D:/tmp - < b", "D:\\tmp")], "novel", "D:\\tmp"))
check("not inside another open project", not mine(
    [call("f", now - 60, "ls G:/GAME; codex exec", "G:\\novel")], "novel", "G:\\GAME\\art"))
check("not before the call", not g._mine(now - 900, "G:\\novel\\a", g._windows(novel, now), "G:\\novel"))

print("[2] Queue jobs")
chats = {"novel": novel, "game": game}
cc_session.live_status = lambda *a, **k: {"statuses": {k: "working" for k in chats}}
engines.bare_folder = lambda feed: feed
engines.busy_feeds = lambda folder: [folder]
engines.native = lambda feed: False
g._transcript = lambda feed: chats[feed]
check("no command calls the queue: nobody", delegates.owner_for() == "")
del chats["novel"]
check("the only working chat is not enough", delegates.owner_for() == "")
chats["novel"] = novel + [call("g", now - 5, "curl -s -X POST http://127.0.0.1:8777/api/jobs -d @x", "G:\\novel")]
check("the chat whose command calls it", delegates.owner_for() == "novel")
check("an owner in the request wins", delegates.owner_for("game") == "game")
check("a person pressing Generate: nobody", delegates.owner_for("", "", True) == "")

print("[3] Picture limit")
data = Path(tempfile.mkdtemp(prefix="gate_")) / "data"
(data / "btw").mkdir(parents=True)


def read(name, **more):
    return {"tool_name": "Read", "session_id": "s1", "cwd": "D:\\x", "tool_input": {"file_path": name}, **more}


for i in range(5):
    check(f"picture {i + 1} opens", gate.refuse(read(f"D:\\x\\{i}.png"), data, now) == "")
check("a picture already open does not count again", gate.refuse(read("D:/x/0.png"), data, now) == "")
check("picture 6 is refused with a reason", "sonnet-5-6-low" in gate.refuse(read("D:\\x\\6.png"), data, now))
check("the same one again goes through", gate.refuse(read("D:\\x\\6.png"), data, now) == "")
check("text files are not touched", gate.refuse(read("D:\\x\\a.txt"), data, now) == "")
check("the user's own attachment opens", gate.refuse(read("D:\\x\\.studio-uploads\\p.png"), data, now) == "")
check("a subagent has no limit", gate.refuse(read("D:\\x\\8.png", agent_id="a1"), data, now) == "")
check("another chat has its own count", gate.refuse(read("D:\\x\\8.png", session_id="s2"), data, now) == "")
check("half an hour later it opens again", gate.refuse(read("D:\\x\\9.png"), data, now + 1900) == "")
hook = Path(__file__).parent / "asset_studio" / "btw_hook.py"


def run(name):
    out = subprocess.run([sys.executable, str(hook), str(data / "btw" / "x.note")], capture_output=True,
                         input=json.dumps(read(name, session_id="s3", hook_event_name="PreToolUse")).encode()).stdout
    return json.loads(out)["hookSpecificOutput"].get("permissionDecision") if out.strip() else None


check("the real hook denies the sixth", [run(f"D:\\x\\{i}.png") for i in range(6)] == [None] * 5 + ["deny"])
(data / "settings.json").write_text('{"cc_picture_limit": 0}')
check("0 switches it off", gate.refuse(read("D:\\x\\77.png", session_id="s3"), data, now) == "")

print("FAILED" if bad else "picture_owner_test OK")
sys.exit(bool(bad))
