"""Several Claude accounts: which one is kept, which one is used, and whose usage is shown.

Runs in a temp Claude home with a fake keychain and a fake CLI answer. It never touches the real login."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

_TMP = tempfile.TemporaryDirectory(prefix="studio-accounts-")
HOME = Path(_TMP.name) / "home"
HOME.mkdir()
os.environ["CLAUDE_CONFIG_DIR"] = str(HOME)
sys.path.insert(0, str(Path(__file__).parent))

from asset_studio import cache_guard, cc_session, claude_accounts as ca, claude_auth, config, keychain, mission, model_access, usage  # noqa: E402

CREDS, STATE = HOME / ".credentials.json", HOME / ".claude.json"
SOON = int((time.time() + 86400 * 20) * 1000)


def login(n, expires=SOON):
    return ({"accessToken": f"tok-{n}", "refreshToken": f"ref-{n}", "refreshTokenExpiresAt": expires,
             "subscriptionType": "max", "accountUuid": f"acc-{n}", "organizationUuid": f"org-{n}"},
            {"accountUuid": f"acc-{n}", "organizationUuid": f"org-{n}", "emailAddress": f"{n}@example.com",
             "organizationName": f"{n} org"})


def put(folder, n, **kw):
    o, p = login(n, **kw)
    (folder / ".credentials.json").write_text(json.dumps({"claudeAiOauth": o, "mcpOAuth": {"keep": 1}}))
    (folder / ".claude.json").write_text(json.dumps({"oauthAccount": p, "projects": {"c:/x": {"é": 1}}}), encoding="utf-8")


def live():
    return json.loads(CREDS.read_text())["claudeAiOauth"]["accessToken"]


class Proc:
    pid = 0
    code = None

    def poll(self):
        return self.code


class Accounts(unittest.TestCase):
    def setUp(self):
        put(HOME, "one")
        self.assertEqual(config.claude_json(), STATE)      # or this test would edit the real file
        self.assertEqual(ca._creds_file(), CREDS)
        root = Path(tempfile.mkdtemp(dir=_TMP.name))
        self.vault = {}
        self.cli = {}
        patches = [
            patch.object(ca, "_META", root / "accounts.json"), patch.object(ca, "_LOGIN_ROOT", root / "login"),
            patch.object(ca, "_AGENT_ROOT", root / "agents"),
            patch.object(keychain, "set_key", self.vault.__setitem__), patch.object(keychain, "get_key", self.vault.get),
            patch.object(keychain, "delete_key", lambda k: self.vault.pop(k, None)),
            patch.object(claude_auth, "_cli_status", lambda force=False: self.cli),
            patch.object(model_access, "forget", lambda model="": None),
            patch.object(usage, "_GOOD_F", root / "usage.json"),
            patch.dict(cc_session._live, clear=True), patch.dict(cc_session._procs, clear=True),
        ]
        self.warm = []
        patches.append(patch.object(ca, "_switch_cost", lambda: {"chats": len(self.warm), "tokens": sum(r["tokens"] for r in self.warm)}))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        ca._synced["stamp"] = None
        ca._login.clear()
        ca._login_result.clear()
        usage._GOOD.clear()
        usage._RETRY_AFTER.clear()
        usage._GOOD_LOADED[0] = False
        usage._CACHE.update(ts=0.0, data=None, id="")

    def two(self):
        """Both accounts saved, "two" in use."""
        a = ca.sync()
        put(HOME, "two")
        return a, ca.sync()

    def test_an_outside_login_keeps_the_first_account(self):
        a, b = self.two()
        rows = ca.listing()["accounts"]
        self.assertEqual([(r["name"], r["active"]) for r in rows], [("two@example.com", True), ("one@example.com", False)])
        self.assertNotEqual(a, b)
        for text in (json.dumps(ca.listing()), ca._META.read_text()):
            self.assertNotIn("tok-", text)
            self.assertNotIn("ref-", text)

    def test_switch_moves_the_login_and_nothing_else(self):
        a, b = self.two()
        self.warm = [{"project_id": "p", "tokens": 210000}]
        self.assertEqual(ca.listing()["warm"], {"chats": 1, "tokens": 210000})
        o, p = login("two")
        o["accessToken"] = "tok-two-refreshed"             # the CLI refreshed it a moment ago
        CREDS.write_text(json.dumps({"claudeAiOauth": o, "mcpOAuth": {"keep": 1}}))
        r = ca.switch(a)
        self.assertTrue(r["ok"], r)
        self.assertEqual(live(), "tok-one")
        row = json.loads(ca._META.with_name("claude_switches.jsonl").read_text())
        self.assertEqual((row["from"], row["to"], row["chats"], row["tokens"]), (b, a, 1, 210000))
        self.assertEqual(json.loads(CREDS.read_text())["mcpOAuth"], {"keep": 1})
        state = json.loads(STATE.read_text(encoding="utf-8"))
        self.assertEqual(state["oauthAccount"]["emailAddress"], "one@example.com")
        self.assertEqual(state["projects"], {"c:/x": {"é": 1}})
        self.assertFalse((HOME / ".claude.json.lock").exists())
        self.assertTrue(ca.switch(b)["ok"])
        self.assertEqual(live(), "tok-two-refreshed")      # the newest token came back, not the first

    def test_switch_waits_for_work(self):
        a, _ = self.two()
        with patch.object(ca, "busy", return_value=["p"]), patch.object(ca, "_folder", return_value="kappow"):
            r = ca.switch(a)
        self.assertFalse(r["ok"])
        self.assertIn("kappow", r["error"])
        self.assertEqual(live(), "tok-two")

    def test_busy_counts_claude_only(self):
        cc_session._live.update({"p": object(), "alt": object(), "idle": object()})
        with patch.object(mission, "alt_prefix", lambda p: "kimi--" if p == "alt" else ""), \
                patch.object(cc_session, "is_sending", lambda p: p in ("p", "alt")), \
                patch.object(cc_session, "_open_background", lambda p: []):
            self.assertEqual(ca.busy(), ["p"])

    def test_idle_sessions_close_and_other_engines_stay(self):
        a, _ = self.two()
        mine, alt = object(), object()
        cc_session._live.update({"p": mine, "alt": alt})
        killed = []
        with patch.object(mission, "alt_prefix", lambda p: "kimi--" if p == "alt" else ""), \
                patch.object(cc_session, "is_sending", lambda p: False), \
                patch.object(cc_session, "_open_background", lambda p: []), \
                patch.object(cc_session, "_kill_live", killed.append):
            self.assertTrue(ca.switch(a)["ok"])
        self.assertEqual(killed, [mine])
        self.assertEqual(list(cc_session._live), ["alt"])

    def test_a_refused_login_is_undone(self):
        a, _ = self.two()
        self.cli.update(loggedIn=False)
        r = ca.switch(a)
        self.assertFalse(r["ok"])
        self.assertEqual(live(), "tok-two")
        self.assertEqual(ca.current()["email"], "two@example.com")
        self.cli.update(loggedIn=True, orgId="org-two")    # signed in, but as somebody else
        self.assertFalse(ca.switch(a)["ok"])
        self.assertEqual(live(), "tok-two")

    def test_no_switch_when_the_current_login_cannot_be_kept(self):
        a, _ = self.two()
        with patch.object(keychain, "set_key", lambda k, v: None):
            self.vault.pop(ca._slot(ca.current()["id"]))
            r = ca.switch(a)
        self.assertFalse(r["ok"])
        self.assertEqual(live(), "tok-two")

    def test_half_written_login_is_not_saved(self):
        ca.sync()
        o, _ = login("two")
        CREDS.write_text(json.dumps({"claudeAiOauth": o}))   # the profile still says "one"
        self.assertEqual(ca.sync(), "")
        self.assertEqual(len(ca._meta()), 1)

    def test_expired_login_is_refused(self):
        put(HOME, "one", expires=1000)
        a, _ = self.two()
        self.assertTrue(next(r for r in ca.listing()["accounts"] if r["id"] == a)["expired"])
        self.assertIn("expired", ca.switch(a)["error"])
        self.assertEqual(live(), "tok-two")

    def test_unreadable_settings_are_never_rewritten(self):
        a, _ = self.two()
        state = STATE.read_bytes()
        real = ca._live
        STATE.write_text("{ half")
        with patch.object(ca, "_live", lambda: (ca._key("acc-two", "org-two"), *login("two"))):
            self.assertFalse(ca.switch(a)["ok"])
        self.assertEqual(STATE.read_text(), "{ half")
        self.assertEqual(live(), "tok-two")
        STATE.write_bytes(state)
        self.assertEqual(real()[0], ca._key("acc-two", "org-two"))

    def start_add(self):
        self.proc = Proc()
        with patch.object(claude_auth, "open_login", lambda config_dir="": {"ok": True, "proc": self.proc}):
            self.assertTrue(ca.add()["ok"])
        return ca._login["dir"]

    def test_add_leaves_the_login_in_use_alone(self):
        folder = self.start_add()
        self.assertTrue(ca.listing()["login"]["pending"])
        put(folder, "two")
        r = ca.listing()
        self.assertEqual((r["login"]["success"], r["login"]["same"]), (True, False))
        self.assertEqual(len(r["accounts"]), 2)
        self.assertEqual(live(), "tok-one")
        self.assertFalse(folder.exists())

    def test_add_the_same_account_renews_it(self):
        ca.sync()
        folder = self.start_add()
        put(folder, "one")
        d = json.loads((folder / ".credentials.json").read_text())
        d["claudeAiOauth"]["accessToken"] = "tok-one-new"
        (folder / ".credentials.json").write_text(json.dumps(d))
        self.assertTrue(ca.login_status()["same"])
        self.assertEqual(live(), "tok-one-new")
        self.assertEqual(len(ca._meta()), 1)

    def test_closed_window_and_cancel(self):
        folder = self.start_add()
        self.proc.code = 1
        self.assertIn("closed", ca.login_status()["error"])
        self.assertFalse(folder.exists())
        folder = self.start_add()
        self.proc.code = 0
        ca.cancel_add()
        self.assertFalse(folder.exists())
        self.assertFalse(ca.login_status()["pending"])

    def sign_agent(self, aid, who):
        with patch.object(claude_auth, "open_login", lambda config_dir="": {"ok": True, "proc": Proc()}):
            self.assertTrue(ca.add(agent_for=aid)["ok"])
        folder = ca._login["dir"]
        self.assertTrue(ca.login_status()["agent"])        # still open, and it says for which account
        put(folder, who)
        r = ca.login_status()
        self.assertFalse(folder.exists())
        return r

    def test_numbers_stay_after_a_switch(self):
        a, b = self.two()
        want = {a: 1, b: 2}
        self.assertEqual({r["id"]: r["number"] for r in ca.listing()["accounts"]}, want)
        self.assertTrue(ca.switch(a)["ok"])
        self.assertEqual({r["id"]: r["number"] for r in ca.listing()["accounts"]}, want)
        ca.forget(b)
        put(HOME, "three")
        ca.sync()
        self.assertEqual(sorted(r["number"] for r in ca.listing()["accounts"]), [1, 2])

    def test_a_task_uses_its_own_account_and_login(self):
        a, b = self.two()
        with self.assertRaisesRegex(ValueError, "no valid sign-in"):
            ca.agent_env(1, {})
        with self.assertRaisesRegex(ValueError, "no Claude account 7"):
            ca.agent_env(7, {})
        (HOME / "CLAUDE.md").write_text("my rules")
        self.addCleanup((HOME / "CLAUDE.md").unlink)
        self.assertEqual(self.sign_agent(a, "one")["agent"], 1)
        self.assertEqual(live(), "tok-two")                # the login in use did not move
        self.assertEqual({r["number"]: r["agent"] for r in ca.listing()["accounts"]}, {1: True, 2: False})
        env = ca.agent_env(1, {"PATH": "x", "ANTHROPIC_API_KEY": "k", "CLAUDE_CODE_OAUTH_TOKEN": "t",
                               "ANTHROPIC_BASE_URL": "u", "CLAUDE_CONFIG_DIR": str(HOME)})
        home = Path(env.pop("CLAUDE_CONFIG_DIR"))
        self.assertEqual((env, home), ({"PATH": "x"}, ca._AGENT_ROOT / a))
        self.assertEqual((home / "CLAUDE.md").read_text(), "my rules")
        self.assertNotIn("tok-", json.dumps(ca.listing()))
        ca.forget(a)
        self.assertFalse(home.exists())

    def test_agent_sign_in_refuses_the_wrong_account_and_an_old_login(self):
        a, b = self.two()
        r = self.sign_agent(a, "two")
        self.assertFalse(r["success"])
        self.assertIn("two@example.com", r["error"])
        self.assertFalse(ca._agent_ready(a))
        self.sign_agent(a, "one")
        self.assertTrue(ca._agent_ready(a))
        put(ca._AGENT_ROOT / a, "two")                     # somebody signed in there with another account
        self.assertFalse(ca._agent_ready(a))
        put(ca._AGENT_ROOT / a, "one", expires=1000)
        self.assertFalse(ca._agent_ready(a))
        self.assertFalse(ca.add(agent_for="gone")["ok"])

    def test_forget(self):
        a, b = self.two()
        self.assertFalse(ca.forget(b)["ok"])
        self.assertEqual(len(ca.forget(a)["accounts"]), 1)
        self.assertNotIn(ca._slot(a), self.vault)

    def test_resume_flag_needs_two_accounts_and_a_cli_that_has_it(self):
        ca.sync()
        self.assertEqual(ca.resume_flags(sys.executable), [])
        self.two()
        self.assertEqual(ca.resume_flags(sys.executable), [])          # python has no such flag
        ca._flag_cache[(sys.executable, os.stat(sys.executable).st_mtime_ns)] = True
        self.assertEqual(ca.resume_flags(sys.executable), ["--allow-account-switch"])
        ca._flag_cache.clear()

    # ------------------------------------------------------------ whose usage
    class Answer:
        def __init__(self, code, pct=0, resets="2099-01-01T00:00:00+00:00"):
            self.status_code, self.headers = code, {}
            self.body = {"five_hour": {"utilization": pct, "resets_at": resets}}

        def json(self):
            return self.body

    def read(self, answer):
        with patch.object(usage.httpx, "get", return_value=answer):
            return usage.compute(force=True)

    def test_usage_never_shows_another_account(self):
        self.assertEqual(self.read(self.Answer(200, 94))["account"]["email"], "one@example.com")
        put(HOME, "two")
        d = self.read(self.Answer(429))
        self.assertFalse(d["available"])                   # it used to be the 94 % of "one"
        self.assertEqual(d["windows"], [])
        rows = {r["name"]: r["usage"] for r in ca.listing()["accounts"]}
        self.assertEqual(rows["one@example.com"]["windows"][0]["percent"], 94)
        self.assertIsNone(rows["two@example.com"])
        put(HOME, "one")                                   # the 429 of "two" does not hold "one" back
        self.assertFalse(self.read(self.Answer(200, 95))["stale"])
        d = self.read(self.Answer(429))
        self.assertEqual((d["stale"], d["windows"][0]["percent"]), (True, 95))
        self.assertTrue(d["as_of"])

    def test_a_reset_window_is_not_last_known(self):
        self.read(self.Answer(200, 80, "2020-01-01T00:00:00+00:00"))
        self.assertFalse(self.read(self.Answer(429))["available"])
        self.assertEqual(usage.last_known(ca.current()["id"])["windows"], [])

    def test_usage_survives_a_restart_and_ignores_the_old_file(self):
        self.read(self.Answer(200, 40))
        usage._GOOD.clear()
        usage._GOOD_LOADED[0] = False
        self.assertEqual(self.read(self.Answer(429))["windows"][0]["percent"], 40)
        usage._GOOD_F.write_text(json.dumps({"available": True, "windows": [{"percent": 94}]}))
        usage._GOOD.clear()
        usage._GOOD_LOADED[0] = False
        usage._RETRY_AFTER.clear()
        self.assertFalse(self.read(self.Answer(429))["available"])


if __name__ == "__main__":
    unittest.main()
