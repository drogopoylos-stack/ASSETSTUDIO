"""Light moved from port 8778 to 8780. An install from before that holds the old number on disk.

Run from backend/:  python port_move_test.py
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, ".")

from asset_studio.config import Settings   # noqa: E402


class PortMove(unittest.TestCase):
    def load(self, data):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "settings.json"
            p.write_text(json.dumps(data), encoding="utf-8")
            s = Settings(p)
            return s.get("port"), s.get("theme"), json.loads(p.read_text(encoding="utf-8"))

    def test_old_port_moves_in_memory_and_on_disk(self):
        port, theme, disk = self.load({"port": 8778, "theme": "mine"})
        self.assertEqual((port, theme), (8780, "mine"))
        self.assertEqual(disk, {"port": 8780, "theme": "mine"})     # nothing else is written

    def test_another_port_stays(self):
        self.assertEqual(self.load({"port": 9001})[0], 9001)

    def test_no_port_gets_the_default(self):
        port, _, disk = self.load({"theme": "mine"})
        self.assertEqual((port, disk), (8780, {"theme": "mine"}))


if __name__ == "__main__":
    unittest.main()
