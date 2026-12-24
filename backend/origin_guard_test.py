"""A web page from another site gets nothing from the Studio; this PC's own pages and agents do."""
import unittest

from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from asset_studio.origin_guard import OriginGuard, refused

PC = "127.0.0.1:8777"


class OriginGuardTests(unittest.TestCase):
    def test_who_may_call(self):
        import socket
        pc = socket.gethostname()
        for host, origin in ((PC, ""), (PC, "http://127.0.0.1:8777"), ("localhost:8777", "http://localhost:5173"),
                             (PC, "http://game.localhost:3000"), ("[::1]:8777", "http://[::1]:8777"),
                             ("192.168.1.20:8777", "http://192.168.1.20:8777"), (pc + ":8777", ""),
                             (pc + ".tail1.ts.net", "https://" + pc + ".tail1.ts.net")):
            self.assertEqual(refused(host, origin), "", (host, origin))

    def test_who_may_not(self):
        for host, origin in ((PC, "https://evil.example"), (PC, "null"), (PC, "http://127.0.0.1.evil.example"),
                             (PC, "http://localhost.evil.example"), (PC, "file://"), (PC, "http://192.168.1.99"),
                             (PC, "https://evil.example@127.0.0.1.evil.example"), (PC, "chrome-extension://abc"),
                             ("evil.example:8777", ""), ("evil.example:8777", "http://evil.example:8777"),
                             ("127.0.0.1.evil.example", "")):
            self.assertTrue(refused(host, origin), (host, origin))

    def test_over_the_wire(self):
        app = FastAPI()
        app.add_middleware(OriginGuard)
        hits = []

        @app.put("/x")
        def x():
            hits.append(1)
            return {"ok": True}

        @app.websocket("/ws")
        async def ws(s: WebSocket):
            await s.accept()
            await s.send_text("hi")
            await s.close()

        with TestClient(app, base_url="http://127.0.0.1:8777") as c:
            self.assertEqual(c.put("/x").status_code, 200)
            self.assertEqual(c.put("/x", headers={"origin": "https://evil.example"}).status_code, 403)
            self.assertEqual(c.options("/x", headers={"origin": "https://evil.example", "access-control-request-method": "PUT"}).status_code, 403)
            self.assertEqual(len(hits), 1)
            with c.websocket_connect("ws://127.0.0.1:8777/ws", headers={"origin": "http://localhost:5173"}) as s:
                self.assertEqual(s.receive_text(), "hi")
            with self.assertRaises(WebSocketDisconnect):
                with c.websocket_connect("ws://127.0.0.1:8777/ws", headers={"origin": "https://evil.example"}) as s:
                    s.receive_text()

    def test_the_real_app_uses_it(self):
        from asset_studio.main import app
        c = TestClient(app, base_url="http://127.0.0.1:8777")       # no "with": the app does not start
        ok = c.get("/api/health", headers={"origin": "http://localhost:5173"})
        self.assertEqual((ok.status_code, ok.headers.get("access-control-allow-origin")), (200, "http://localhost:5173"))
        bad = c.get("/api/health", headers={"origin": "https://evil.example"})
        self.assertEqual((bad.status_code, bad.headers.get("access-control-allow-origin")), (403, None))


if __name__ == "__main__":
    unittest.main()
