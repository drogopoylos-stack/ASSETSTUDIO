"""Two Studios with one list: how they meet, what crosses, and what the other person cannot reach.

The host is asset_studio.together behind the real phone server; the guest is a second copy of the same
module with its own folder, whose requests go straight into that server. No network, no user data.
Run: .venv/Scripts/python.exe together_test.py
"""
import importlib.util
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from asset_studio import phone, phone_push, together as host, workspace
from asset_studio.routers import together as routes
from phone_test import coming_from

spec = importlib.util.spec_from_file_location("asset_studio.together_guest", host.__file__)
guest = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = guest
spec.loader.exec_module(guest)
PNG = b"\x89PNG\r\n\x1a\n" + b"pixels"
WHERE = "192.168.1.5:8778"


class Together(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.up = True
        self.web = TestClient(coming_from(phone.app, "192.168.1.9"), base_url="http://" + WHERE)

        def ask(link, method, path, timeout=35, **kw):
            import httpx
            if not self.up:
                raise httpx.ConnectError("off")
            return self.web.request(method, "/api/peer/" + path, headers={"X-Studio-Phone": "1", "X-Studio-Peer": link.get("key", "")}, **kw)
        self.told = []
        for p in (patch.object(host, "_DIR", self.dir / "h"), patch.object(guest, "_DIR", self.dir / "g"),
                  patch.object(host, "address", lambda: (WHERE, False)), patch.object(guest, "address", lambda: ("", False)),
                  patch.object(guest, "_ask", ask), patch.object(guest, "_follow", lambda lid: None),
                  patch.object(guest, "_changed", lambda link: None), patch.object(phone.time, "sleep", lambda s: None),
                  patch.object(phone, "_DEVICES", self.dir / "devices.json"), patch.object(host, "HOLD", 0.1),
                  patch.object(phone_push, "tell", lambda note, *a, **k: self.told.append(note))):
            p.start()
            self.addCleanup(p.stop)
        for m in (host, guest):
            m._links.clear(); m._seen.clear(); m._error.clear()
            m._loaded = False
        host.rename("Maria"); guest.rename("Nikos")

    def met(self):
        g = guest.join(host.make_code()["code"])["id"]
        h = next(iter(host._links))
        return h, g

    def sync(self, g):
        guest._exchange(g, False)
        guest._exchange(g, False)

    # --- meeting
    def test_a_code_works_once_and_both_learn_the_name(self):
        code = host.make_code()["code"]
        self.assertRegex(code, r"^192\.168\.1\.5:8778/[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}$")
        self.assertNotIn(code[-14:].replace("-", ""), (host._DIR / "me.json").read_text())
        guest.join(" " + code.lower() + " ")
        self.assertEqual((host.state()["links"][0]["name"], guest.state()["links"][0]["name"]), ("Nikos", "Maria"))
        with self.assertRaises(guest.Refused):
            guest.join(code)

    def test_an_old_or_wrong_code_opens_nothing(self):
        code = host.make_code()["code"]
        with self.assertRaises(guest.Refused):
            guest.join(code[:-4] + "AAAA")
        now = time.time()
        with patch.object(host.time, "time", lambda: now + host.CODE_LIFE + 1), self.assertRaises(guest.Refused):
            guest.join(code)
        for bad in ("", "hello", "evil.example", "8.8.8.8/ABCD-EFGH-JKMN", "a@b.co/ABCD-EFGH-JKMN", "x/ABCD-EFGH-JKMN"):
            with self.assertRaises(guest.Refused, msg=bad):
                guest.join(bad)
        self.assertEqual(host._links, {})

    # --- the door
    def test_their_key_opens_the_list_and_nothing_else(self):
        h, g = self.met()
        key = {"X-Studio-Peer": guest._links[g]["key"], "X-Studio-Phone": "1"}
        self.assertNotIn(guest._links[g]["key"], (host._DIR / f"link-{h}.json").read_text())
        self.assertEqual(self.web.post("/api/peer/sync", json={}, headers=key).status_code, 200)
        for path in ("/api/chats", "/api/push", "/api/chats/x/changes", "/api/media/" + "0" * 24):
            self.assertEqual(self.web.get(path, headers=key).status_code, 401, path)
            self.assertEqual(self.web.get(path, headers=key, cookies={phone.COOKIE: key["X-Studio-Peer"]}).status_code, 401, path)
        k = phone.pair(phone.new_code()["code"], "", "")               # and a phone does not open the list
        r = self.web.post("/api/peer/sync", json={}, headers={"X-Studio-Phone": "1", "X-Studio-Peer": k}, cookies={phone.COOKIE: k})
        self.assertEqual(r.status_code, 401)

    # --- the list
    def test_tasks_go_both_ways_and_folders_stay_at_home(self):
        h, g = self.met()
        b = host.set_board(h, "", {"name": "Space game"}, r"C:\mine\space")
        host.set_task(h, "", {"text": "Make the ship faster", "board": b}, for_me=False)
        self.sync(g)
        s = guest.state()["links"][0]
        self.assertEqual([(x["name"], x["folder"]) for x in s["boards"]], [("Space game", "")])
        t = s["tasks"][0]
        self.assertEqual((t["text"], t["forMe"], t["mine"], t["fresh"], t["state"]), ("Make the ship faster", True, False, True, "open"))
        self.assertNotIn("mine", json.dumps(guest._links[g]["things"]))
        guest.set_board(g, b, {}, r"D:\other\ship")
        guest.set_task(g, "", {"text": "Draw the logo", "board": b}, for_me=False)
        guest.started(g, t["id"], {"path": r"D:\other\ship", "id": "x", "agent": "codex", "label": "GPT"})
        self.sync(g)
        s = host.state()["links"][0]
        self.assertEqual({(x["text"], x["forMe"], x["state"], x["agent"]) for x in s["tasks"]},
                         {("Make the ship faster", False, "doing", "GPT"), ("Draw the logo", True, "open", "")})
        self.assertNotIn("other", json.dumps(host._links[h]))
        for _ in range(50):                                              # each is told in a thread of its own
            if len(self.told) == 2:
                break
            threading.Event().wait(0.02)
        self.assertEqual({n["title"] for n in self.told}, {"Maria sent you a task", "Nikos sent you a task"})

    def test_two_changes_at_once_both_stay(self):
        h, g = self.met()
        tid = host.set_task(h, "", {"text": "one"}, for_me=False)
        self.sync(g)
        host.set_task(h, tid, {"text": "two"})
        guest.set_task(g, tid, {"state": "done"})
        self.sync(g)
        for m in (host, guest):
            t = m.state()["links"][0]["tasks"][0]
            self.assertEqual((t["text"], t["state"]), ("two", "done"))
        host.set_task(h, tid, {"text": "H"})                            # the same field: the same winner on both
        guest.set_task(g, tid, {"text": "G"})
        self.sync(g)
        self.assertEqual(host.state()["links"][0]["tasks"][0]["text"], guest.state()["links"][0]["tasks"][0]["text"])

    def test_what_is_written_while_they_are_away_arrives_later(self):
        h, g = self.met()
        self.up = False
        guest.set_task(g, "", {"text": "later"}, for_me=False)
        with self.assertRaises(Exception):
            guest._exchange(g, False)
        self.assertFalse(guest.state()["links"][0]["tasks"][0]["sent"])
        guest._links.clear(); guest._loaded = False                      # and a restart does not lose it
        self.up = True
        guest._load()
        self.sync(g)
        self.assertTrue(guest.state()["links"][0]["tasks"][0]["sent"])
        self.assertEqual(host.state()["links"][0]["tasks"][0]["text"], "later")

    def test_a_long_list_arrives_in_parts(self):
        h, g = self.met()
        for i in range(12):
            host.set_task(h, "", {"text": f"{i} " + "x" * 39_000}, for_me=False)
        with patch.object(host, "BATCH", 100_000):
            for _ in range(8):
                guest._exchange(g, False)
        self.assertEqual(len(guest.state()["links"][0]["tasks"]), 12)

    # --- pictures
    def test_pictures_cross_and_only_those_of_the_list(self):
        h, g = self.met()
        a, b = host.keep_picture(PNG), guest.keep_picture(PNG + b"2")
        host.set_task(h, "", {"pictures": [a]}, for_me=False)
        guest.set_task(g, "", {"pictures": [b]}, for_me=False)
        self.sync(g)
        self.assertEqual((guest.picture(a).read_bytes(), host.picture(b).read_bytes()), (PNG, PNG + b"2"))
        key = {"X-Studio-Peer": guest._links[g]["key"], "X-Studio-Phone": "1"}
        private = host.keep_picture(PNG + b"of another friend")
        self.assertEqual(self.web.get("/api/peer/picture/" + private, headers=key).status_code, 404)
        for name in ("../me.json", "..%2fme.json", "me.json"):
            self.assertIn(self.web.get("/api/peer/picture/" + name, headers=key).status_code, (401, 404))
        self.assertEqual(self.web.put("/api/peer/picture/" + "a" * 64 + ".png", content=PNG, headers=key).status_code, 409)
        for bad in (b"<svg onload=x>", b"MZ" + b"x" * 40, b"RIFF1234AVI "):
            with self.assertRaises(host.Refused):
                host.keep_picture(bad)

    # --- a friend whose Studio was changed to do harm
    def test_the_same_picture_twice_at_once(self):
        """On Windows the second writer cannot replace a file that somebody reads."""
        def late(tmp, path):
            path.write_bytes(PNG)                       # the first one arrived meanwhile
            raise PermissionError("in use")
        with patch.object(Path, "replace", late):
            name = host.keep_picture(PNG)
        self.assertEqual([f.name for f in (host._DIR / "files").iterdir()], [name])

    def test_a_task_for_nobody_is_for_the_other_one(self):
        h, g = self.met()
        host.set_task(h, "", {"text": "x"})
        self.sync(g)
        self.assertFalse(host.state()["links"][0]["tasks"][0]["forMe"])
        self.assertTrue(guest.state()["links"][0]["tasks"][0]["forMe"])

    def test_what_has_a_wrong_form_is_dropped(self):
        h, g = self.met()
        f = lambda **k: {n: [1, "guest", v] for n, v in k.items()}
        T = lambda i, kind="task", **k: {"id": f"{i:016x}", "kind": kind, "by": "host", "at": 1, "f": f(**k)}
        host.receive(h, [T(1, text="x" * (host.MAX_TEXT + 1)), T(2, text=5), T(3, kind="run", text="x"), {"id": "../../x", "kind": "task", "f": f(text="x")},
                         {"id": "a" * 16, "kind": "task", "f": {"text": ["9", "guest", "x"], "to": 3}}, None, "x", T(4, state="open"),
                         T(5, text="ok", state="run", pictures=["../../.env"], path="C:\\", to="me")])
        s = host.state()["links"][0]["tasks"]
        self.assertEqual([(t["text"], t["state"], t["pictures"], t["mine"]) for t in s], [("ok", "open", [], False)])
        self.assertEqual(set(host._links[h]["things"][f"{5:016x}"]["f"]), {"text"})

    # --- the end
    def test_either_can_leave(self):
        h, g = self.met()
        host.remove(h)
        guest._exchange(g, False)
        self.assertTrue(guest.state()["links"][0]["ended"])
        with self.assertRaises(guest.Refused):
            guest.set_task(g, "", {"text": "x"}, for_me=True)
        g2 = guest.join(host.make_code()["code"])["id"]
        guest._ask(guest._links[g2], "POST", "leave", 10, json={})
        self.assertTrue(host.state()["links"][0]["ended"])

    # --- this side
    def test_the_page_answers_this_pc_only(self):
        app = FastAPI()
        app.include_router(routes.router)
        at = lambda ip, name: TestClient(coming_from(app, ip), base_url="http://" + name)
        self.assertEqual(at("127.0.0.1", "127.0.0.1:8777").get("/api/together").status_code, 200)
        self.assertEqual(at("127.0.0.1", "127.0.0.1:8777").get("/api/together", headers={"Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(at("192.168.1.9", WHERE).get("/api/together").status_code, 403)

    def test_the_pictures_of_a_task_go_into_the_chosen_folder(self):
        h, g = self.met()
        tid = host.set_task(h, "", {"text": "x", "pictures": [host.keep_picture(PNG)]}, for_me=True)
        folder = self.dir / "game"
        folder.mkdir()
        with patch.object(workspace, "_check_create", Path):
            [p] = host.prepare(h, tid, str(folder))["pictures"]
        self.assertEqual((Path(p).read_bytes(), Path(p).parent.name), (PNG, ".studio-uploads"))


if __name__ == "__main__":
    unittest.main()
