"""Tasks for another provider's agent, with local stand-ins for every provider."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from asset_studio import agents, cc_session as cc, claude_accounts, codex_app, delegation as d, mission

REAL_BANK = d._bank          # setUp puts a stand-in there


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

    def test_claude_gets_no_shell_and_other_names_are_refused(self):
        self.start(patch.object(agents, "detect", return_value="claude.exe"))
        self.start(patch.object(cc, "_resolve_node_shim", return_value=None))
        cli = self.start(patch.object(d, "_run_cli", return_value="ok"))
        self.done(self.ask(agent="Opus 5.6 high"))
        args = cli.call_args.args[0]
        self.assertEqual(args[args.index("--model") + 1], "claude-opus-5-6")
        self.assertEqual(args[args.index("--tools") + 1], "Read,Glob,Grep,Edit,Write")
        self.assertIn("--strict-mcp-config", args)
        self.live["folder"].sig = ("exe", self.root, "default", "plan")
        self.done(self.ask(agent="claude"))
        args = cli.call_args.args[0]
        self.assertEqual(args[args.index("--tools") + 1], "Read,Glob,Grep")
        cli.reset_mock()
        for other in ("rm -rf", "DeepSeek", "kimi"):        # Light has Claude and Codex only
            out = self.ask(agent=other)
            self.assertFalse(out["ok"])
            self.assertIn("Unknown agent", out["error"])
        cli.assert_not_called()

    def test_a_named_claude_account(self):
        for said, want in (("account2", (2, "claude")), ("Claude account 2", (2, "claude")), ("claude-account-1", (1, "claude")),
                           ("Account 2 opus 5.6 high", (2, "opus 5.6 high")), ("claude", (0, "claude")), ("GPT", (0, "GPT"))):
            self.assertEqual(d._account(said), want)
        self.start(patch.object(agents, "detect", return_value="claude.exe"))
        self.start(patch.object(cc, "_resolve_node_shim", return_value=None))
        cli = self.start(patch.object(d, "_run_cli", return_value="ok"))
        env = self.start(patch.object(claude_accounts, "agent_env", side_effect=lambda n, e: {**e, "CLAUDE_CONFIG_DIR": f"home-{n}"}))
        job = self.ask(agent="account 2 opus 5.6 high")
        out = self.done(job)
        self.assertEqual((out["ok"], out["account"], out["model"]), (True, 2, "claude-opus-5-6"))
        self.assertEqual(cli.call_args.args[2]["CLAUDE_CONFIG_DIR"], "home-2")
        self.assertEqual(d.state("folder")[job["job_id"]]["account"], 2)
        self.assertTrue(d._card("x", d.state("folder")[job["job_id"]])["description"].startswith("Claude account 2 "))
        self.assertNotIn("account", self.done(self.ask(agent="claude")))
        # a task has the same compaction limit as a chat, else it grows to the whole 1M window
        with patch.object(d.settings, "get", side_effect=lambda k, v=None: 400000 if k == "cc_compact_window" else v):
            self.done(self.ask(agent="claude"))
        self.assertEqual(cli.call_args.args[2]["CLAUDE_CODE_AUTO_COMPACT_WINDOW"], "400000")
        self.assertNotIn("home-", str(cli.call_args.args[2].get("CLAUDE_CONFIG_DIR")))
        self.assertIn("Claude models only", self.ask(agent="account2 gpt")["error"])
        cli.reset_mock()
        env.side_effect = ValueError("no valid sign-in")   # refused at once, and nothing runs instead
        self.assertEqual(self.ask(agent="account2")["error"], "no valid sign-in")
        cli.assert_not_called()

    def test_time_limit_and_stop(self):
        import os
        import sys
        self.start(patch.object(d, "RUN_S", .5))
        slow = [sys.executable, "-c", "import time,json; time.sleep(1.5); print(json.dumps({'type':'result','result':'done'}))"]
        run = lambda limit: d._run_cli(slow, self.root, dict(os.environ), "", d._Report({}), {}, d._Control(limit))
        with self.assertRaisesRegex(ValueError, "no time limit"):
            run(d.RUN_S)
        self.assertEqual(run(None), "done")

        real = d._run_cli
        hang = [sys.executable, "-c", "import time; time.sleep(60)"]
        self.start(patch.object(agents, "detect", return_value="claude.exe"))
        self.start(patch.object(cc, "_resolve_node_shim", return_value=None))
        self.start(patch.object(d, "_run_cli", side_effect=lambda args, *a: real(hang, *a)))
        job = self.ask(agent="claude", nolimit=True)
        self.assertTrue(d.state("folder")[job["job_id"]]["nolimit"])
        time.sleep(1)                                       # past the limit of a usual task
        self.assertTrue(d.request(d.register("folder", self.root), job_id=job["job_id"], wait=0)["running"])
        self.assertTrue(d.stop(job["job_id"])["ok"])
        self.assertIn("Stopped", self.done(job)["error"])
        self.assertEqual(d._card("x", d.state("folder")[job["job_id"]])["status"], "stopped")
        self.assertFalse(d.stop(job["job_id"])["ok"])

        with patch.object(d, "_slots", threading.BoundedSemaphore(1)) as places:
            places.acquire()                                # every place is taken: Stop works all the same
            job = self.ask(agent="claude")
            d.stop(job["job_id"])
            self.assertIn("Stopped", self.done(job)["error"])
            places.release()

    def test_shell_only_when_asked_and_only_from_a_chat_that_has_one(self):
        self.start(patch.object(agents, "detect", return_value="claude.exe"))
        self.start(patch.object(cc, "_resolve_node_shim", return_value=None))
        cli = self.start(patch.object(d, "_run_cli", return_value="ok"))
        job = self.ask(agent="claude", shell=True)
        self.done(job)
        args, prompt = cli.call_args.args[0], cli.call_args.args[3]
        self.assertIn("Bash", args[args.index("--tools") + 1])
        self.assertEqual(args[args.index("--permission-mode") + 1], "bypassPermissions")
        self.assertIn("never by name", prompt)
        self.assertTrue(d.state("folder")[job["job_id"]]["shell"])
        self.assertNotIn("--settings", args)            # no limit on the output of a command, unless the user set one
        with patch.object(d.settings, "get", side_effect=lambda k, v=None: 12000 if k == "cc_bash_output_chars" else v):
            self.done(self.ask(agent="claude", shell=True))
        args = cli.call_args.args[0]
        self.assertEqual(args[args.index("--settings") + 1], '{"bashOutputMaxChars": 12000}')
        self.done(self.ask(agent="claude"))
        self.assertNotIn("Bash", str(cli.call_args.args[0]))
        self.assertNotIn("bypassPermissions", cli.call_args.args[0])
        self.assertIn("Only a Claude task", self.ask(agent="codex", shell=True)["error"])
        for mode in ("plan", "default", "acceptEdits", "auto"):
            self.live["folder"].sig = ("exe", self.root, "default", mode)
            self.assertIn("no shell", self.ask(agent="claude", shell=True)["error"])
        self.live.clear()
        self.assertIn("no shell", self.ask(agent="claude", shell=True)["error"])

    def test_stop_ends_the_commands_of_a_shell_task(self):
        import os
        import sys
        import psutil
        pids = Path(self.root) / "pid"
        parent = ("import subprocess,sys,time;p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
                  f"open({str(pids)!r},'w').write(str(p.pid));time.sleep(60)")
        ctl = d._Control(None)
        t = threading.Thread(target=lambda: self.assertRaises(ValueError, d._run_cli, [sys.executable, "-c", parent], self.root,
                                                              dict(os.environ), "", d._Report({}), {"shell": True}, ctl))
        t.start()
        end = time.time() + 15
        while time.time() < end and not (pids.exists() and pids.read_text()):
            time.sleep(.05)
        child = psutil.Process(int(pids.read_text()))
        ctl.stop()
        t.join(15)
        self.assertFalse(t.is_alive())
        psutil.wait_procs([child], timeout=5)
        self.assertFalse(child.is_running())

    def test_codex_gets_the_limit_and_the_stop(self):
        def once(*a, timeout, on_stop, **k):
            self.seen, ev = timeout, threading.Event()
            on_stop(ev.set)
            return "[stopped]" if ev.wait(5) else "late"
        self.start(patch.object(codex_app, "run_once", side_effect=once))
        job = self.ask(nolimit=True)
        d.stop(job["job_id"])
        self.assertIn("Stopped", self.done(job)["error"])
        self.assertIsNone(self.seen)
        self.start(patch.object(codex_app, "run_once", return_value="[timed out]"))
        self.assertIn("no time limit", self.done(self.ask())["error"])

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
        for said, yes in (("βάλε το GPT να το ελέγξει", True), ("Ask Codex to check this", True), ("Ask DeepSeek to check this", False),
                          ("ζήτα από τον codex μια γνώμη", True), ("send this to account 2", True),
                          ("στείλε το στον λογαριασμό 2", True), ("fix the account page", False), ("fix the GPT page", False),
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

    def test_the_card_keeps_what_the_task_read(self):
        from asset_studio import spend
        job = {"agent": "claude", "model": "claude-opus-5-6", "cost": 3.0, "usage": {
            "input": 5, "cache_read": 9_000_000, "cache_write": 100_000, "output": 40_000}}
        with patch.object(spend, "record") as record, patch.object(cc, "_claude_billed", return_value=False):
            REAL_BANK("folder", job)
            self.assertEqual(record.call_args.args, ("folder", "claude-opus-5-6", 3.0, 40_000))
            self.assertEqual(job["usage"]["cache_read"], 9_000_000)
            REAL_BANK("folder", job)
            REAL_BANK("folder", json.loads(json.dumps(job)))       # the card as the next backend reads it
            self.assertEqual(record.call_count, 1, "the same tokens count once")

    def test_a_task_is_banked_once_over_a_restart_and_the_clean_up(self):
        from asset_studio import spend

        def answer(agent, model, effort, cwd, task, report, edit, job, ctl):
            job.update(cost=2.0, usage={"input": 1, "cache_read": 2, "cache_write": 3, "output": 4})
            return "done"
        self.start(patch.object(d, "_bank", REAL_BANK))
        self.start(patch.object(d, "_answer", side_effect=answer))
        self.start(patch.object(d, "KEEP", 2))
        self.start(patch.object(cc, "_claude_billed", return_value=False))
        record = self.start(patch.object(spend, "record"))
        first = self.ask(agent="claude")
        self.done(first)
        d._jobs.clear()                                     # a restart
        card = d.state("folder")[first["job_id"]]
        self.assertEqual((card["usage"]["output"], card["running"]), (4, False))
        self.done(first)                                    # asked again after it
        self.assertEqual(record.call_count, 1)
        for n in range(3):                                  # new tasks push the old card out
            self.done(self.ask(agent="claude"))
        self.assertNotIn(first["job_id"], d.state("folder"))
        self.assertEqual(record.call_count, 4)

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
