"""The phone door: who gets in, what they reach, and which settings a message from the phone uses.

No agent runs and no real chat is read: the Studio's side is faked.
Run: .venv/Scripts/python.exe phone_test.py
"""
import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from asset_studio import agents, cc_session, codex_app, mission, phone, phone_away, phone_media, phone_push, voice, workspace
from asset_studio.routers import phone as phone_router
from asset_studio.workspace import _claude_id

HOME = r"C:\Games\Test game"
PID = _claude_id(HOME)
POST = {"X-Studio-Phone": "1"}
AWAY = "studio-ab12cd.example.com"


def coming_from(app, ip):
    """The same app, asked from another address."""
    async def asked(scope, receive, send):
        await app({**scope, "client": (ip, 5000)}, receive, send)
    return asked


class Phone(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        self.sent, self.work = [], {}

        def send(pid, text, model="default", mode="acceptEdits", **k):
            self.sent.append((pid, text, model, mode, k))
            return {"ok": True}
        over = {"projects": [{"id": "x", "path": HOME, "name": "Test game", "exists": True, "last_activity": 5,
                              "awaiting_input": True, "last_summary": "Which colour?"}]}
        for p in (patch.object(phone, "_DEVICES", d / "devices.json"), patch.object(phone, "_LAST", d / "last.json"),
                  patch.object(mission, "overview", lambda: over),
                  patch.object(mission, "last_agent_for", lambda path: {"agent": "claude", "working": []}),
                  patch.object(mission, "project_feed", lambda pid, limit: {"working": False, "lines": [
                      {"kind": "user", "text": "hi"}, {"kind": "thinking", "text": "secret"},
                      {"kind": "tool", "title": "Read", "result": "file body", "command": "cat .env"}]}),
                  patch.object(cc_session, "live_status", lambda: {"work": self.work}),
                  patch.object(cc_session, "status", lambda: {"model_access": {"claude-old": {}}, "picker": [
                      {"id": i, "name": n} for i, n in (("default", "Default"), ("claude-opus-5-6", "Opus 5.6"), ("claude-old", "Old"))]}),
                  patch.object(codex_app, "models", lambda: {"models": [
                      {"id": "gpt-a", "name": "GPT-A", "efforts": [{"id": "low"}], "is_default": True}]}),
                  patch.object(agents, "list_agents", lambda: [
                      {"id": i, "name": i.title(), "available": ok, "streams": s} for i, ok, s in
                      (("claude", True, True), ("codex", True, True), ("kimi", False, True), ("gemini", True, False))]),
                  patch.object(cc_session, "send", send), patch.object(phone.time, "sleep", lambda s: None)):
            p.start()
            self.addCleanup(p.stop)
        phone.drop_code()
        self.prefs = {}                      # never the user's own settings file
        fake = type("S", (), {"get": lambda _, k, d=None: self.prefs.get(k, d), "update": lambda _, d: self.prefs.update(d)})()
        for p in (patch.object(phone_away, "settings", fake), patch.object(phone_away, "_CF", d / "cf")):
            p.start()
            self.addCleanup(p.stop)

    def web(self, ip="192.168.1.9", host="192.168.1.5:8778"):
        return TestClient(coming_from(phone.app, ip), base_url="http://" + host)

    def paired(self):
        c = self.web()
        r = c.post("/api/pair", json={"code": phone.new_code()["code"], "name": "My phone"}, headers=POST)
        self.assertEqual(r.status_code, 200)
        return c, r

    # --- the code
    def test_a_code_works_once(self):
        code = phone.new_code()["code"]
        self.assertRegex(code, r"^[A-Z2-9]{4}-[A-Z2-9]{4}$")
        self.assertTrue(phone.pair(code.lower(), "", ""))
        self.assertIsNone(phone.pair(code, "", ""))

    def test_an_old_code_is_dead(self):
        code = phone.new_code()["code"]
        now = time.time()
        with patch.object(phone.time, "time", lambda: now + phone.CODE_LIFE + 1):
            self.assertIsNone(phone.pair(code, "", ""))

    def test_wrong_guesses_kill_the_code(self):
        code = phone.new_code()["code"]
        for _ in range(phone.CODE_TRIES):
            self.assertIsNone(phone.pair("AAAAAAAA", "", ""))
        self.assertIsNone(phone.pair(code, "", ""))

    def test_no_code_means_nobody_pairs(self):
        self.assertIsNone(phone.pair("", "", ""))

    # --- the key
    def test_only_a_hash_is_kept_and_a_removed_phone_is_out(self):
        c, r = self.paired()
        cookie = r.headers["set-cookie"]
        for word in ("HttpOnly", "SameSite=strict"):
            self.assertIn(word, cookie)
        key = c.cookies[phone.COOKIE]
        self.assertNotIn(key, phone._DEVICES.read_text())
        self.assertEqual(c.get("/api/chats").status_code, 200)
        self.assertTrue(phone.forget(phone.devices()[0]["id"]))
        self.assertEqual(c.get("/api/chats").status_code, 401)

    def test_a_phone_in_use_never_needs_a_new_code(self):
        c, _ = self.paired()
        self.assertNotIn("set-cookie", c.get("/api/chats").headers)
        def later(**days):
            d = json.loads(phone._DEVICES.read_text())
            for v in d.values():
                v.update({k: time.time() - n * 86400 for k, n in days.items()})
            phone._DEVICES.write_text(json.dumps(d))
        later(paired=900, seen=2, cookie=2)
        r = c.get("/api/chats")
        self.assertEqual(r.status_code, 200)
        self.assertIn(f"Max-Age={phone.KEY_DAYS * 86400}", r.headers["set-cookie"])     # the phone's copy starts again
        self.assertIn("HttpOnly", r.headers["set-cookie"])
        self.assertNotIn("set-cookie", c.get("/api/chats").headers)
        later(paired=900, seen=phone.KEY_DAYS + 1)
        self.assertEqual(c.get("/api/chats").status_code, 401)                          # forgotten in a drawer

    def test_nothing_without_a_key(self):
        c = self.web()
        self.assertEqual(c.get("/api/chats").status_code, 401)
        self.assertEqual(c.get(f"/api/chats/{PID}").status_code, 401)
        self.assertEqual(c.post(f"/api/chats/{PID}/send", json={"text": "x"}, headers=POST).status_code, 401)
        self.assertEqual(self.sent, [])

    # --- the door
    def test_only_private_addresses(self):
        for ip, ok in (("192.168.1.9", 1), ("10.0.0.4", 1), ("172.20.1.1", 1), ("100.101.1.2", 1), ("127.0.0.1", 1),
                       ("8.8.8.8", 0), ("100.128.0.1", 0), ("0.0.0.0", 0), ("", 0), ("::ffff:8.8.8.8", 0)):
            self.assertEqual(phone.private_ip(ip), bool(ok), ip)
        self.assertEqual(self.web(ip="8.8.8.8").get("/").status_code, 403)

    def test_a_foreign_name_is_refused(self):
        self.assertEqual(self.web(host="evil.example:8778").get("/").status_code, 403)
        self.assertEqual(self.web().get("/").status_code, 200)

    def test_a_post_needs_the_header_and_a_sane_size(self):
        c, _ = self.paired()
        self.assertEqual(c.post(f"/api/chats/{PID}/send", json={"text": "x"}).status_code, 403)
        big = {"text": "x" * (phone.MAX_BODY + 1)}
        self.assertEqual(c.post(f"/api/chats/{PID}/send", json=big, headers=POST).status_code, 413)
        self.assertEqual(self.sent, [])

    def test_the_public_address_works_only_while_it_is_on(self):
        c = self.web(ip="127.0.0.1", host=AWAY)
        with patch.dict(phone_away._state, host=AWAY):
            self.assertEqual(c.get("/").status_code, 403)
            self.prefs["phone_away"] = "cloudflare"
            self.assertEqual(c.get("/").status_code, 200)
            self.assertEqual(c.get("/api/chats").status_code, 401)                    # still locked
            self.assertEqual(self.web(ip="127.0.0.1", host="other.example.com").get("/").status_code, 403)
            self.assertEqual(self.web(ip="8.8.8.8", host=AWAY).get("/").status_code, 403)  # not through the tunnel
            r = c.post("/api/pair", json={"code": phone.new_code()["code"]},
                       headers={**POST, "X-Forwarded-For": "6.6.6.6, 9.9.9.9"})
        self.assertIn("Secure", r.headers["set-cookie"])
        self.assertEqual(phone.devices()[0]["ip"], "9.9.9.9")       # the last hop wrote it; the first is a claim

    def test_the_door_leads_to_these_rooms_only(self):
        api = sorted(r.path for r in phone.app.routes if r.path.startswith("/api"))
        self.assertEqual(api, ["/api/chats", "/api/chats/{pid}", "/api/chats/{pid}/changes", "/api/chats/{pid}/choices", "/api/chats/{pid}/picture",
                               "/api/chats/{pid}/send", "/api/chats/{pid}/stop", "/api/media/{key}", "/api/pair",
                               "/api/peer/leave", "/api/peer/pair", "/api/peer/picture/{name}", "/api/peer/picture/{name}", "/api/peer/sync",
                               "/api/push", "/api/push", "/api/voice"])
        c, _ = self.paired()
        for path in ("/api/settings", "/api/phone", "/api/keys", "/phone.py", "/..%2fphone.py", "/docs"):
            self.assertEqual(c.get(path).status_code, 404, path)

    # --- chats
    def test_the_list_and_a_chat(self):
        c, _ = self.paired()
        row = c.get("/api/chats").json()["chats"][0]
        self.assertEqual((row["id"], row["state"]), (PID, "asks"))
        d = c.get(f"/api/chats/{PID}").json()
        self.assertEqual([x["kind"] for x in d["rows"]], ["user", "steps"])
        self.assertEqual(d["rows"][1]["steps"][0]["say"], "secret")   # its words between two steps, in full
        self.assertEqual(c.get("/api/chats/C--Windows").status_code, 404)

    def test_the_last_used_is_on_top_and_every_agent_at_work_has_a_line(self):
        other = r"C:\Games\Other"
        oid = _claude_id(other)
        over = {"projects": [{"path": h, "name": h[-4:], "exists": True, "awaiting_input": h == HOME} for h in (HOME, other)]}
        spoke = {HOME: 10, other: 50}
        with patch.object(mission, "overview", lambda: over), patch.object(
                mission, "last_agent_for", lambda path: {"agent": "codex", "at": spoke[path], "working": []}):
            rows = phone.chats()
            self.assertEqual([r["id"] for r in rows], [oid, PID])            # a question does not jump the queue
            self.assertEqual([(a["name"], a["icon"]) for a in rows[0]["agents"]], [("GPT", "codex")])
            self.work = {PID.upper(): {"agent": "claude", "activity": "Edit", "elapsed": 90, "subagents": 2},
                         "codex--" + PID: {"agent": "codex", "activity": "Draw", "elapsed": 9}}
            rows = phone.chats()
        self.assertEqual((rows[0]["id"], rows[0]["state"]), (PID, "working"))
        self.assertEqual([(a["id"], a["doing"], a["helpers"]) for a in rows[0]["agents"]], [("codex", "Draw", 0), ("claude", "Edit", 2)])

    def test_the_phone_chooses_agent_model_and_effort_from_the_list(self):
        c, _ = self.paired()
        phone.note_send(PID, "claude", "default", "plan", "high")
        d = c.get(f"/api/chats/{PID}/choices").json()
        self.assertEqual(([a["id"] for a in d["agents"]], [m["id"] for m in d["models"]]),
                         (["claude", "codex"], ["default", "claude-opus-5-6"]))       # nothing it cannot use
        self.assertEqual((d["model"], d["effort"]), ("default", "high"))
        send = lambda **k: c.post(f"/api/chats/{PID}/send", json={"text": "go", **k}, headers=POST).status_code
        self.assertEqual(send(model="claude-opus-5-6", effort="max", mode="bypassPermissions", permission_mode="x"), 200)
        _, _, model, mode, k = self.sent[-1]
        self.assertEqual((model, mode, k["effort"], k["agent"]), ("claude-opus-5-6", "plan", "max", "claude"))  # the mode is the PC's
        self.assertEqual(send(agent="codex", model="gpt-a", effort="low"), 200)
        self.assertEqual((self.sent[-1][0], self.sent[-1][4]["agent"]), (PID, "codex"))
        n = len(self.sent)
        for bad in ({"model": "--evil"}, {"model": "claude-old"}, {"effort": "ultra"}, {"agent": "codex", "effort": "max"}):
            self.assertEqual(send(**bad), 400, bad)
        self.assertEqual((send(agent="gemini"), send(agent="../x")), (404, 404))
        self.assertEqual(len(self.sent), n)

    def test_a_picture_goes_to_the_project_and_with_the_message(self):
        c, _ = self.paired()
        with tempfile.TemporaryDirectory() as home:
            over = {"projects": [{"path": home, "name": "t", "exists": True}]}
            pid = _claude_id(home)
            with patch.object(mission, "overview", lambda: over), patch.object(workspace, "_check_create", Path):
                up = lambda b: c.post(f"/api/chats/{pid}/picture", content=b, headers={**POST, "Content-Type": "image/jpeg"})
                self.assertEqual(up(b"<script>").status_code, 415)
                self.assertEqual(up(b"\xff\xd8\xff" + b"x" * phone.MAX_PICTURE).status_code, 413)
                name = up(b"\xff\xd8\xff" + b"x" * phone.MAX_BODY).json()["name"]
                send = lambda *n: c.post(f"/api/chats/{pid}/send", json={"pictures": n}, headers=POST).status_code
                self.assertEqual(send(name), 200)
                self.assertEqual([Path(f).name for f in self.sent[-1][4]["images"]], [name])
                self.assertEqual((send("../../.env"), send("paste-1.jpg"), send()), (400, 400, 400))

    def test_a_picture_in_a_message_is_not_a_path_in_its_words(self):
        said = "Look\n\nAttached screenshot(s) — please Read these image files:\n  1. C:\\a b.png\n  2. C:\\c.png"
        self.assertEqual(phone._user_text(said), ("Look", ["C:\\a b.png", "C:\\c.png"]))
        self.assertEqual(phone._user_text("Look\n\n.studio-uploads/paste-1.jpg"), ("Look", [".studio-uploads/paste-1.jpg"]))
        self.assertEqual(phone._user_text("Fix a.png please"), ("Fix a.png please", []))

    # --- media
    def test_media_names_in_a_text(self):
        for text, names in (("See `C:\\a b\\x.png` and out/clip.mp4.", ["C:\\a b\\x.png", "out/clip.mp4"]),
                            ("[the shot](renders/final 2.webp)", ["renders/final 2.webp"]), ("C:\\x\\y.PNG", ["C:\\x\\y.PNG"]),
                            ("https://a.b/c.png and notes.txt and a.pngx", []), ("Σώθηκε: εικόνα.jpg", ["εικόνα.jpg"])):
            self.assertEqual(list(phone_media._names(text)), names, text)
        self.assertEqual(phone_media.refs(["\\\\server\\share\\a.png", "//server/a.png", "a.env"], "", 0), [])

    def test_only_media_a_chat_names_can_be_fetched(self):
        c, _ = self.paired()
        with tempfile.TemporaryDirectory() as home:
            Path(home, "clip.mp4").write_bytes(b"0123456789" * 500)
            Path(home, "secret.txt").write_text("no")
            with patch.object(mission, "project_feed", lambda pid, limit: {"lines": [
                    {"kind": "text", "at": 7, "text": f"Done: `{home}\\clip.mp4` and `{home}\\secret.txt` and `{home}\\gone.png`"}]}):
                got = c.get(f"/api/chats/{PID}").json()["rows"][0]["media"]
            self.assertEqual([(m["name"], m["kind"]) for m in got], [("clip.mp4", "video"), ("gone.png", "image")])
            r = c.get("/api/media/" + got[0]["id"], headers={"Range": "bytes=10-19", "Accept-Encoding": "gzip"})
            self.assertEqual((r.status_code, r.content, r.headers["content-type"]), (206, b"0123456789", "video/mp4"))
            self.assertNotIn("content-encoding", r.headers)
            self.assertIn("private", r.headers["cache-control"])
            self.assertEqual(c.get("/api/media/" + got[1]["id"]).status_code, 404)
            self.assertEqual(c.get("/api/media/" + "0" * 24).status_code, 404)
            self.assertEqual(self.web().get("/api/media/" + got[0]["id"]).status_code, 401)

    # --- files, a new chat, a permission
    def test_android_can_install_the_page_as_an_app(self):
        """Chrome wants a 512 px icon; a name in the manifest that is not served would stop the install."""
        from PIL import Image
        web = self.web()
        app = web.get("/manifest.webmanifest").json()
        self.assertEqual(app["display"], "standalone")
        for i in app["icons"]:
            r = web.get(i["src"])
            self.assertEqual((r.status_code, r.headers["content-type"]), (200, "image/png"))
            self.assertEqual("%dx%d" % Image.open(io.BytesIO(r.content)).size, i["sizes"])
        self.assertTrue(any(i["sizes"] == "512x512" and "purpose" not in i for i in app["icons"]))

    def test_the_changed_files_of_the_last_task(self):
        E = lambda path, ok=True: [{"kind": "tool", "title": "Edit", "subtitle": path, "diff": {
            "added": 2, "removed": 1, "hunks": [{"t": "add", "s": "x"}] * 40}}, {"kind": "result", "text": "r", "ok": ok}]
        lines = [{"kind": "user", "text": "one"}, *E("old.py"), {"kind": "user", "text": "two"}, *E("a.py"), *E("b.py"),
                 {"kind": "user", "text": "psst", "btw": True}, *E("a.py"), *E("failed.py", False)]
        c, _ = self.paired()
        with patch.object(mission, "project_feed", lambda pid, limit: {"lines": lines}):
            self.assertEqual(c.get(f"/api/chats/{PID}").json()["changed"], [2, 6, 3])
            files = c.get(f"/api/chats/{PID}/changes").json()["files"]
            every = c.get(f"/api/chats/{PID}/changes?everything=true").json()["files"]
        self.assertEqual([(f["path"], f["add"], len(f["edits"]), len(f["edits"][0])) for f in files], [("a.py", 4, 2, 40), ("b.py", 2, 1, 40)])
        self.assertEqual([f["path"] for f in every], ["a.py", "b.py", "old.py"])

    def test_a_new_chat_does_not_stop_an_agent_at_work(self):
        c, _ = self.paired()
        send = lambda: c.post(f"/api/chats/{PID}/send", json={"text": "go", "new": True}, headers=POST).status_code
        self.assertEqual((send(), self.sent[-1][4]["new_session"]), (200, True))
        self.work = {PID: {"agent": "claude"}}
        self.assertEqual((send(), len(self.sent)), (409, 1))

    def test_allow_answers_only_the_request_it_was_shown_for(self):
        c, _ = self.paired()
        waits = [{"text": "Run: npm test"}]
        say = lambda about: c.post(f"/api/chats/{PID}/send", json={"text": "Allow", "agent": "codex", "about": about}, headers=POST).status_code
        with patch.object(codex_app, "_approval_events", lambda pid: waits):
            self.assertEqual(say("Run: npm test"), 200)
            waits[0] = {"text": "Run: rm -rf /"}
            self.assertEqual(say("Run: npm test"), 409)
            waits.clear()
            self.assertEqual(say("Run: npm test"), 409)
        self.assertEqual(len(self.sent), 1)

    # --- notifications
    def test_the_encryption_is_the_standards_own_example(self):
        from cryptography.hazmat.primitives.asymmetric import ec
        raw = phone_push._raw
        once = ec.derive_private_key(int.from_bytes(raw("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"), ec.SECP256R1())
        out = phone_push.encrypt(b"When I grow up, I want to be a watermelon",
                                 raw("BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"),
                                 raw("BTBZMqHH6r4Tts7J_aSIgg"), once, raw("DGv6ra1nlYgDCS1FRnbzlw"))
        self.assertEqual(phone_push._b64(out), "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLoc"
                         "InmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")

    def test_a_phone_subscribes_and_only_to_a_push_service(self):
        c, _ = self.paired()
        good = {"endpoint": "https://fcm.googleapis.com/fcm/send/x", "p256dh": phone_push._b64(b"\x04" + b"k" * 64), "auth": phone_push._b64(b"a" * 16)}
        with patch.object(phone_push, "post", return_value=201) as out:
            for bad in ("http://fcm.googleapis.com/x", "https://evil.example/x", "https://127.0.0.1/x", "https://fcm.googleapis.com.evil.example/x",
                        "https://xfcm.googleapis.com/x", "https://fcm.googleapis.com:8443/x", "https://a@fcm.googleapis.com/x"):
                self.assertEqual(c.post("/api/push", json={**good, "endpoint": bad}, headers=POST).status_code, 400, bad)
            out.assert_not_called()
            r = c.post("/api/push", json={**good, "test": True}, headers=POST).json()
            self.assertEqual((r["on"], out.call_count), (True, 1))
            did = phone.devices()[0]["id"]
            self.assertEqual(phone_push.tell({"go": "/"}, PID), 1)
            phone_push.looking(did, PID)                                       # the chat is on its screen
            self.assertEqual(phone_push.tell({"go": "/"}, PID), 0)
            out.return_value = 410                                             # the phone took its address back
            phone_push.tell({"go": "/"}, "other")
        self.assertFalse(phone.devices()[0]["notify"])

    def test_finished_means_at_rest_for_two_looks_and_still_there(self):
        t = phone_push.Turns()
        work = lambda **w: {"work": {k: {"agent": k.split("--")[0], **v} for k, v in w.items()}, "statuses": {k: True for k in w}}
        rest = {"work": {}, "statuses": {"codex--x": False, "claude--y": False}}
        self.assertEqual(t.see(work(**{"codex--x": {}})), [])
        self.assertEqual(t.see(rest), [])
        self.assertEqual(t.see(work(**{"codex--x": {}})), [])                  # it went on by itself
        self.assertEqual(t.see(rest) + t.see(rest), [("codex--x", "codex", "done")])
        self.assertEqual(t.see(rest), [])
        t.see(work(**{"codex--x": {}}))
        self.assertEqual(t.see({"work": {}, "statuses": {}}) + t.see(rest) + t.see(rest), [])        # vanished
        asks = work(**{"codex--x": {"activity": phone_push.WAITS}})
        self.assertEqual(t.see(asks) + t.see(asks), [("codex--x", "codex", "asks")])                 # once
        helped = {**rest, "agent_feeds": {"codex--x": {"count": 1}}}
        self.assertEqual(t.see(helped) + t.see(helped) + t.see(helped), [])                          # its helpers still work

    def test_a_note_names_the_chat_and_what_was_said(self):
        with patch.object(mission, "project_feed", lambda pid, limit: {"lines": [{"kind": "text", "text": "All **done**.\nSee it."}]}):
            n = phone_push.note_for("codex--" + PID.lower(), "codex", "done")
        self.assertEqual(n, {"title": "Test game", "body": "GPT finished: All done. See it.", "go": f"/c/{PID}/codex"})
        self.assertIsNone(phone_push.note_for("codex--nowhere", "codex", "done"))

    def test_an_open_chat_waits_for_news(self):
        c, _ = self.paired()
        d = c.get(f"/api/chats/{PID}").json()
        ask = f"/api/chats/{PID}?have={d['v']}&seen={d['seen']}"
        with patch.object(phone, "HOLD", 0.2):
            quiet = c.get(ask).json()
        self.assertEqual((quiet["seen"], "rows" in quiet), (d["seen"], False))
        news = {"on": False}
        with patch.object(mission, "project_feed", lambda pid, limit: {
                "working": True, "lines": [{"kind": "user", "text": "hi"}] + [{"kind": "text", "text": "new"}] * news["on"]}), \
                patch.object(cc_session, "live_state", lambda pid: {}):
            d = c.get(f"/api/chats/{PID}").json()
            threading.Timer(0.5, lambda: news.update(on=True)).start()
            t = time.monotonic()
            got = c.get(f"/api/chats/{PID}?have={d['v']}&seen={d['seen']}").json()
        self.assertEqual(got["rows"][-1]["text"], "new")
        self.assertTrue(0.4 < time.monotonic() - t < 1.5)

    def test_the_steps_between_two_answers_are_one_box(self):
        T = lambda n, **k: {"kind": "tool", "title": n, **k}
        R = lambda t, ok=True: {"kind": "result", "text": t, "ok": ok}
        rows = phone.compact([{"kind": "user", "text": "go"}, {"kind": "thinking", "tokens": 7}, T("Grep"), T("Glob"), R("a"), R("b"),
                              T("Read"), T("Bash"), R("x\nKeyError: 'q'\ny", False), {"kind": "text", "text": "done"}, T("Edit")])
        self.assertEqual([x["kind"] for x in rows], ["user", "steps", "text", "steps"])
        grep, glob, read, bash = rows[1]["steps"]
        self.assertEqual((grep["note"], glob["note"], rows[1]["thought"]), ("a", "b", 7))
        self.assertNotIn("ok", read)                                # its output was never recorded
        self.assertEqual((bash["ok"], bash["err"]), (False, "KeyError: 'q'"))

    def test_speech_is_written_in_the_language_spoken(self):
        c, _ = self.paired()
        with patch.object(voice, "is_installed", lambda: True), patch.object(voice, "ensure_worker"), \
                patch.object(voice, "transcribe", return_value={"text": "Καλημέρα"}) as heard:
            sound = b"x" * (phone.MAX_BODY + 9)
            r = c.post("/api/voice?lang=el", content=sound, headers={**POST, "Content-Type": "audio/mp4"})
            self.assertEqual(r.json(), {"text": "Καλημέρα"})
            heard.assert_called_once_with(sound, "phone.mp4", "transcribe")
            self.assertEqual(c.post("/api/voice?lang=xx", content=b"x", headers=POST).status_code, 400)
        self.assertEqual(self.web().post("/api/voice", content=b"x", headers=POST).status_code, 401)

    # --- the address outside
    def test_cloudflare_makes_everything_in_the_account_that_signed_in(self):
        asked = []

        def api(key, method, path, body=None, kind=""):
            asked.append((key, method, path.replace("/accounts/acc1", "")))
            if path == "/accounts":
                return [{"id": "acc1"}]
            if path.endswith("/workers/subdomain") and method == "PUT":
                return body
            if path.endswith("/cfd_tunnel"):
                return {"id": "tun1"}
            if path.endswith("/token"):
                return "tunnel-only-key"
            if path.endswith("/services"):
                self.assertEqual((body["host"]["ipv4"], body["http_port"]), ("127.0.0.1", phone.port()))
                self.assertEqual(body["host"]["network"], {"tunnel_id": "tun1"})
                return {"service_id": "svc1"}
            if method == "PUT":
                self.assertIn(b'"service_id": "svc1"', body)
        with patch.object(phone_away, "_cf_api", api):
            d = phone_away._cf_setup("wide-key")
        self.assertRegex(d["host"], r"^studio-[a-z0-9]{8}\.s[a-z0-9]{11}\.workers\.dev$")
        self.assertEqual({k for k, _, _ in asked}, {"wide-key"})
        self.assertEqual(phone_away._cf_saved(), d)                 # the next start asks nobody
        self.assertNotIn("wide-key", (phone_away._CF / "address.json").read_text())

    def test_no_account_is_written_in_the_code(self):
        for f in (phone_away.__file__, phone.__file__, phone_router.__file__):
            self.assertNotRegex(Path(f).read_text(encoding="utf-8"), r"\b[0-9a-f]{32}\b|[a-z0-9]{6,}\.workers\.dev")

    def test_tailscale_leaves_the_users_other_ports_alone(self):
        mine = {"TCP": {"443": {}}, "Web": {"pc.x.ts.net:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:3000"}}}},
                "AllowFunnel": {"pc.x.ts.net:443": True}}
        self.assertIsNone(phone_away._published(mine, "pc.x.ts.net", "8778"))
        self.assertEqual(phone_away._free_port(mine), 8443)
        mine["Web"]["pc.x.ts.net:443"]["Handlers"]["/"]["Proxy"] = "http://127.0.0.1:8778"
        self.assertEqual(phone_away._published(mine, "pc.x.ts.net", "8778"), 443)

    def test_a_message_uses_the_settings_the_pc_last_used(self):
        c, _ = self.paired()
        phone.note_send(PID.upper(), "claude", "claude-opus-5-6", "plan", "high")
        self.assertEqual(c.post(f"/api/chats/{PID}/send", json={"text": " go "}, headers=POST).status_code, 200)
        pid, text, model, mode, k = self.sent[0]
        self.assertEqual((pid, text, model, mode, k["effort"], k["path"]),
                         (PID, "go", "claude-opus-5-6", "plan", "high", HOME))

    def test_a_refused_message_says_why(self):
        c, _ = self.paired()
        with patch.object(cc_session, "send", lambda *a, **k: {"ok": False, "error": "Install it first."}):
            r = c.post(f"/api/chats/{PID}/send", json={"text": "x"}, headers=POST)
        self.assertEqual((r.status_code, r.json()["error"]), (409, "Install it first."))

    def test_stop_stops_the_agent_of_this_chat(self):
        c, _ = self.paired()
        for agent, want in (("claude", (PID, "claude")), ("codex", (PID, "codex")), ("deepseek-harness", (PID, "deepseek-harness"))):
            with patch.object(mission, "last_agent_for", lambda path: {"agent": agent, "working": [agent]}), \
                    patch("asset_studio.routers.mission.cancel_send") as cancel:
                self.assertEqual(c.post(f"/api/chats/{PID}/stop", json={}, headers=POST).status_code, 200)
            cancel.assert_called_once_with(*want)

    # --- the Settings side answers this PC only
    def test_codes_are_for_this_pc_only(self):
        app = FastAPI()
        app.include_router(phone_router.router)
        def ask(ip="127.0.0.1", host="127.0.0.1:8777", **h):
            return TestClient(coming_from(app, ip), base_url="http://" + host).post("/api/phone/code", headers=h).status_code
        with patch.object(phone, "running", lambda: True):
            self.assertEqual(ask(), 200)
            self.assertEqual(ask(origin="http://127.0.0.1:8777"), 200)
            self.assertEqual(ask(origin="https://evil.example"), 403)
            self.assertEqual(ask(origin="null"), 403)
            self.assertEqual(ask(host="evil.example:8777"), 403)
            self.assertEqual(ask(ip="192.168.1.9", host="192.168.1.5:8777"), 403)


if __name__ == "__main__":
    unittest.main()
