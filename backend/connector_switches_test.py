"""Which connectors a project uses, memory off, and engine notes on demand.
Runs on temp files; it sends nothing and never touches real settings."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
from asset_studio import cc_session as cc, extra_mcp, mcp_switches as m, mission  # noqa: E402

class Settings(dict):
    def update(self, patch):                       # merges, like the real one
        for k, v in patch.items():
            self[k] = {**self[k], **v} if isinstance(v, dict) and isinstance(self.get(k), dict) else v
        return self


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.settings = Settings()
        for p in (patch.object(m, "settings", self.settings), patch.object(m, "_SEEN", self.tmp / "seen.json"),
                  patch.object(m, "claude_json", lambda: self.tmp / "claude.json"),
                  patch.object(extra_mcp, "servers", lambda cwd="": {})):
            p.start()
            self.addCleanup(p.stop)


class Connectors(Base):
    def test_a_project_switches_one_off_and_on(self):
        (self.tmp / "claude.json").write_text(json.dumps({"mcpServers": {"flow": {}, "vids": {}}}))
        m.note_servers([{"name": "claude.ai Gmail"}, {"name": "studio"}, {"name": "flow"}])
        self.assertEqual([r["name"] for r in m.listing("p")["servers"]], ["claude.ai Gmail", "flow", "vids"])
        self.assertEqual(m.session_settings("p"), {})
        r = m.switch("p", "claude.ai Gmail", False)
        self.assertEqual([x["name"] for x in r["servers"] if not x["on"]], ["claude.ai Gmail"])
        self.assertEqual(m.session_settings("p"), {"deniedMcpServers": [{"serverName": "claude.ai Gmail"}]})
        self.assertEqual(m.session_settings("other"), {})
        m.switch("p", "claude.ai Gmail", True)
        self.assertEqual((m.off("p"), m.session_settings("p")), ([], {}))

    def test_unused_connectors_are_off_by_default(self):
        home = self.tmp / "projects"
        for project, tool in (("C--Vid", "mcp__flow__flow_wait"), ("C--Web", "Bash")):
            (home / project / "s" / "subagents").mkdir(parents=True)
            text = json.dumps({"message": {"content": [{"type": "tool_use", "name": tool}]}})
            offered = json.dumps({"names": ["mcp__vids__x"], "text": '"name": "mcp__claude_ai_Gmail__x"'})
            (home / project / "s" / "subagents" / "a.jsonl").write_text(text + "\n" + offered + "\n")
        self.assertEqual((m.count_use(), m.note()), ({}, ""))              # nothing known yet, nothing counted
        m.note_servers([{"name": "claude.ai Gmail"}, {"name": "flow"}, {"name": "vids"}, {"name": "studio"}])
        with patch.object(mission, "claude_projects_dir", lambda: home), patch.object(mission, "alt_homes", lambda: {}):
            m.count_use()
        self.assertEqual(m.off("c--Vid"), ["claude.ai Gmail", "vids"])
        self.assertEqual(m.off("C--Web"), m.off("brand-new"))
        self.assertEqual(m.off("C--Web"), ["claude.ai Gmail", "flow", "vids"])
        text = m.note()
        self.assertIn("Gmail, flow, vids", text)
        m.switch("C--Web", "vids", True)                                   # the user's switch wins, both ways
        m.switch("c--Vid", "flow", False)
        self.assertEqual((m.off("C--Web"), "flow" in m.off("c--Vid")), (["claude.ai Gmail", "flow"], True))
        m.switch("c--Vid", "flow", True)
        self.assertNotIn("flow", m.off("c--Vid"))
        m.note_servers([{"name": "brand new server"}])                     # added later: starts on
        self.assertNotIn("brand new server", m.off("C--Web"))
        self.assertEqual(m.note(), text)                                   # a switch never changes the prompt

    def test_a_check_shows_state_and_tools_but_no_keys(self):
        (self.tmp / "claude.json").write_text(json.dumps({"mcpServers": {"flow": {}}}))
        m.note_servers([{"name": "claude.ai Old"}])
        servers = [{"name": "claude.ai Gmail", "status": "connected", "tools": [{"name": "read"}, {"name": "send"}]},
                   {"name": "flow", "status": "failed", "error": "no such file", "config": {"env": {"KEY": "s3cret"}}},
                   {"name": "studio", "status": "connected"}]
        with patch.object(m, "_ask_claude", lambda: servers):
            r = m.check("p")
        rows = {s["name"]: s for s in r["servers"]}
        self.assertEqual(sorted(rows), ["claude.ai Gmail", "claude.ai Old", "flow"])
        self.assertEqual((rows["claude.ai Gmail"]["tools"], rows["claude.ai Gmail"]["source"]), (["read", "send"], "claudeai"))
        self.assertEqual((rows["flow"]["status"], rows["flow"]["error"], rows["flow"]["source"]), ("failed", "no such file", "pc"))
        self.assertEqual(rows["claude.ai Old"]["status"], "missing")
        self.assertNotIn("s3cret", json.dumps(r) + "".join(p.read_text() for p in self.tmp.rglob("info.json")))

        def broken():
            raise RuntimeError("Claude Code is not installed.")
        with patch.object(m, "_ask_claude", broken):                       # a failed check keeps what was known
            r = m.check("p")
        self.assertIn("not installed", r["error"])
        self.assertEqual(len(r["servers"]), 3)

    def test_the_link_between_agents_cannot_be_switched_off(self):
        self.assertFalse(m.switch("p", "studio", False)["ok"])
        self.settings["cc_mcp_off"] = {"p": ["studio", "vids"]}     # not even by hand
        self.assertEqual(m.off("p"), ["vids"])

    def test_only_a_switch_by_hand_restarts_a_chat(self):
        before = m.chosen_signature("p")
        m.note_servers([{"name": "flow"}])
        with patch.object(m, "_usage", lambda: {"names": ["flow"], "used": {}}):
            self.assertEqual(m.off("p"), ["flow"])                         # off by default...
            self.assertEqual(m.chosen_signature("p"), before)              # ...and no restart for it
            m.switch("p", "flow", True)
            self.assertNotEqual(m.chosen_signature("p"), before)

    def test_memory_off_is_the_clis_own_switch(self):
        with patch.object(cc, "settings", {"cc_memory": False}):
            self.assertEqual(cc.with_memory({})["CLAUDE_CODE_DISABLE_AUTO_MEMORY"], "1")
        with patch.object(cc, "settings", {"cc_memory": True}):
            self.assertEqual(cc.with_memory({"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}), {})

    def test_se_carries_the_engine_notes(self):
        with patch.object(cc, "_engine_subagent_notes", lambda cwd="": ["NOTE A", "NOTE B"]):
            got = cc.engine_on_demand_message("/SE build a sword", "C:/x")
            self.assertTrue(got.endswith("build a sword") and "NOTE A" in got and "NOTE B" in got)
            self.assertEqual(cc.engine_on_demand_message("/search it", "C:/x"), "/search it")
        with patch.object(cc, "_engine_subagent_notes", lambda cwd="": []):
            self.assertEqual(cc.engine_on_demand_message("/SE build", "C:/x"), "build")

    def test_a_session_waits_for_its_connectors(self):
        with patch.dict(os.environ):
            os.environ.pop("MCP_CONNECTION_NONBLOCKING", None)
            self.assertEqual(cc.session_env("p")["MCP_CONNECTION_NONBLOCKING"], "0")
            os.environ["MCP_CONNECTION_NONBLOCKING"] = "1"          # the user's own value wins
            self.assertEqual(cc.session_env("p")["MCP_CONNECTION_NONBLOCKING"], "1")


if __name__ == "__main__":
    unittest.main()
