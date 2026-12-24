"""Tasks for another provider's agent, with local stand-ins for every provider."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from asset_studio import agents, cc_session as cc, codex_app, delegation as d, mission


class DelegationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        home = Path(tmp.name) / "store"
        for key, value in (("_DIR", home), ("_HOSTS_FILE", home / "hosts.json"), ("_jobs", {}), ("_hosts", {})):
            self.start(patch.object(d, key, value))
        self.start(patch.object(d, "active", return_value="s"))
        self.start(patch.object(d, "_bank"))
        self.live = {"folder": SimpleNamespace(sig=("exe", self.root, "default", "bypassPermissions"), session_id="s")}
        self.start(patch.object(cc, "_live", self.live))

    def start(self, p):
        self.addCleanup(p.stop)
        return p.start()

    def ask(self, feed="folder", **kw):
        return d.request(d.register(feed, self.root), task=kw.pop("task", "check it"), **{"agent": "codex", **kw})

    def done(self, job, feed="folder"):
        out = d.request(d.register(feed, self.root), job_id=job["job_id"], wait=5)
        self.assertFalse(out["running"])
        return out

    def test_names_people_use(self):
        for said, want in ((("GPT", "", ""), ("codex", "default", "default")),
                           (("Opus 5.6 high", "", ""), ("claude", "claude-opus-5-6", "high")),
                           (("gpt-6.2-sol", "", "low"), ("codex", "gpt-6.2-sol", "low")),
                           (("codex", "GPT-6.2 Sol High", ""), ("codex", "gpt-6.2-sol", "high")),
                           (("DeepSeek", "", ""), ("deepseek", "default", "default")),
                           (("claude", "sonnet", "max"), ("claude", "sonnet", "max"))):
            self.assertEqual(d._choose(*said), want)
        with self.assertRaises(ValueError):
            d._choose("codex", "", "huge")

    def test_answer_goes_back_and_is_kept(self):
        run = self.start(patch.object(codex_app, "run_once", return_value="all good"))
        out = self.done(self.ask())
        self.assertEqual((out["ok"], out["text"], out["can_edit"]), (True, "all good", True))
        self.assertTrue(run.call_args.kwargs["work"] and run.call_args.kwargs["strict"])
        self.assertIn("check it", run.call_args.args[1])
        self.assertNotIn("task", out)                       # the agent wrote it; each poll stays in its chat
        d._jobs.clear()                                     # a restart
        card, = d.state("folder").values()
        self.assertEqual((card["text"], card["running"]), ("all good", False))
        self.assertFalse(d.state("folder", "another"))
        self.assertFalse(d.state("codex--folder"))

    def test_access_follows_the_chat(self):
        run = self.start(patch.object(codex_app, "run_once", return_value="ok"))
        for mode, edit in (("plan", False), ("default", False), ("acceptEdits", True)):
            self.live["folder"].sig = ("exe", self.root, "default", mode)
            self.assertEqual(self.done(self.ask())["can_edit"], edit)
            self.assertEqual(run.call_args.kwargs["work"], edit)
        self.live.clear()
        self.assertFalse(self.done(self.ask())["can_edit"])
        self.start(patch.object(codex_app, "_CONVS", {"folder": SimpleNamespace(mode="read-only")}))
        self.start(patch.object(d, "_answer", return_value="ok"))
        self.assertFalse(self.done(self.ask("codex--folder", agent="claude"), "codex--folder")["can_edit"])

    def test_claude_and_deepseek_get_no_shell_and_the_right_door(self):
        from asset_studio import deepseek_session as ds
        self.start(patch.object(agents, "detect", return_value="claude.exe"))
        self.start(patch.object(cc, "_resolve_node_shim", return_value=None))
        self.start(patch.object(mission, "_alt_home", side_effect=lambda n: Path(self.root) / n))
        cli = self.start(patch.object(d, "_run_cli", return_value="ok"))
        self.done(self.ask(agent="Opus 5.6 high"))
        args = cli.call_args.args[0]
        self.assertEqual(args[args.index("--model") + 1], "claude-opus-5-6")
        self.assertEqual(args[args.index("--tools") + 1], "Read,Glob,Grep,Edit,Write")
        self.assertIn("--strict-mcp-config", args)
        self.live["folder"].sig = ("exe", self.root, "default", "plan")
        with patch.object(ds, "route", return_value={"via": "river", "key": "rv_secret", "base_url": "https://river"}):
            self.done(self.ask(agent="deepseek"))
            args, _, env = cli.call_args.args[:3]
            self.assertEqual(args[args.index("--tools") + 1], "Read,Glob,Grep")
            self.assertTrue(env["ANTHROPIC_BASE_URL"].endswith("/api/bridge/studio-deepseek"))
            self.assertNotIn("rv_secret", str(env) + str(args))
            self.assertEqual(d.bridge_provider()["key"], "rv_secret")
        with patch.object(ds, "route", return_value={"via": "deepseek", "key": "", "base_url": None}):
            self.assertIn("API key", self.ask(agent="deepseek")["error"])
        self.assertFalse(self.ask(agent="rm -rf")["ok"])

    def test_tokens(self):
        self.start(patch.object(codex_app, "run_once", return_value="ok"))
        self.assertFalse(d.request("wrong", "codex", "x")["ok"])
        self.assertFalse(d.request("", "codex", "x")["ok"])
        job = self.ask()
        self.assertFalse(d.request(d.register("other", self.root), job_id=job["job_id"])["ok"])
        token = d.register("folder", self.root)
        d._hosts.clear()                                    # a restart: the prompt of a chat stays true
        self.assertEqual(d.register("folder", self.root), token)
        with patch.object(d, "enabled", return_value=False):
            self.assertFalse(d.request(token, "codex", "x")["ok"])
            self.assertEqual(d.note("folder", self.root), "")

    def test_failures_are_on_the_card(self):
        self.start(patch.object(codex_app, "run_once", return_value="[Codex is not signed in.]"))
        out = self.done(self.ask())
        self.assertEqual((out["ok"], out["error"]), (False, "Codex is not signed in."))
        self.assertFalse(self.ask(task=" ")["ok"])

    def test_lists_and_pane(self):
        go = threading.Event()
        self.addCleanup(go.set)

        def answer(cwd, prompt, *a, report, **k):
            report.rows("c", [{"kind": "tool", "title": "Shell", "command": "dir"}])
            report.rows("c", [{"kind": "tool", "title": "Shell", "command": "dir"}, {"kind": "result", "text": "a.txt"}])
            go.wait(5)
            return "done"
        self.start(patch.object(codex_app, "run_once", side_effect=answer))
        job = self.ask()
        self.assertTrue(job["running"])
        self.assertEqual(d.running_counts(), {"folder": 1})
        st = cc.live_status()
        self.assertEqual(st["running_agents"]["folder"], 1)
        rows = d.merge("folder", {"agents": [{"ts": "2020-01-01T00:00:00Z"}], "running": 2, "open": 2})
        self.assertEqual((rows["running"], rows["agents"][0]["agent_id"]), (3, "team-" + job["job_id"]))
        go.set()
        self.done(job)
        self.assertFalse(d.running_counts())
        pane = d.detail("folder", "team-" + job["job_id"])
        self.assertEqual([x["kind"] for x in pane["lines"]], ["user", "tool", "result", "text"])
        self.assertIsNone(d.detail("folder", "job-1"))
        self.assertFalse(d.detail("other", "team-" + job["job_id"])["ok"])

    def test_hint_only_for_a_chat_without_the_note(self):
        for said, yes in (("βάλε το GPT να το ελέγξει", True), ("Ask DeepSeek to check this", True),
                          ("ζήτα από τον codex μια γνώμη", True), ("fix the GPT page", False),
                          ("give this to an opus agent", False), ("/compact ask gpt", False)):
            d._hosts.clear()
            d._HOSTS_FILE.unlink(missing_ok=True)
            got = d.hint("folder", self.root, said)
            self.assertEqual(bool(got), yes, said)
            self.assertEqual(d.without_hint(said + got), said)
        self.assertTrue(d.hint("codex--folder", self.root, "give this to an opus agent"))
        self.assertFalse(d.hint("codex--folder", self.root, "give this to an opus agent"))   # it has it now

    def test_chat_is_told_once_and_the_same(self):
        one = d.note("folder", self.root)
        self.assertEqual(one, d.note("folder", self.root))
        self.assertIn("/api/delegate", one)
        self.assertLess(len(one) // 4, 330)
        self.assertIn("/api/delegate", codex_app._thread_params(self.root, "full", "default", "folder")["developerInstructions"])
        self.assertNotIn("/api/delegate", str(codex_app._thread_params(self.root, "read-only", "default")))

    def test_cli_stream(self):
        import sys
        code = ("import json,sys\nt=sys.stdin.read()\n"
                "print('noise')\n"
                "print(json.dumps({'type':'assistant','message':{'content':[{'type':'tool_use','name':'Read','input':{'file_path':'a.py'}},{'type':'text','text':'looking'}]}}))\n"
                "print(json.dumps({'type':'result','result':'got '+t,'is_error':'bad' in t,'usage':{'output_tokens':7},'total_cost_usd':0.5}))")
        import os
        job = {}
        rep = d._Report(job)
        self.assertEqual(d._run_cli([sys.executable, "-c", code], self.root, dict(os.environ), "hi", rep, job), "got hi")
        self.assertEqual((job["tokens"], job["cost"], [s["kind"] for s in job["steps"]]), (7, 0.5, ["tool", "text"]))
        with self.assertRaises(ValueError):
            d._run_cli([sys.executable, "-c", code], self.root, dict(os.environ), "bad", rep, job)


if __name__ == "__main__":
    unittest.main()
