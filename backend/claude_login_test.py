import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from asset_studio import claude_auth


@unittest.skipUnless(os.name == "nt", "Windows command parsing")
class LoginTest(unittest.TestCase):
    def command(self):
        with patch.object(subprocess, "Popen") as start:
            self.assertTrue(claude_auth.open_login()["ok"])
        command = start.call_args.args[0]
        opts = start.call_args.kwargs
        self.assertEqual(opts["creationflags"], subprocess.CREATE_NEW_CONSOLE)
        self.assertIn(" /k ", command)
        opts["creationflags"] = subprocess.CREATE_NO_WINDOW
        return command.replace(" /k ", " /c ", 1), opts

    def test_windows_shim(self):
        with tempfile.TemporaryDirectory(prefix="Studio & Claude ! ") as folder:
            shim = Path(folder) / "claude.cmd"
            shim.write_text("@echo ARGS=%*\n")
            with patch.object(claude_auth, "_find_claude", return_value=str(shim)):
                cmd, opts = self.command()
            result = subprocess.run(cmd, **opts, capture_output=True, timeout=10)
            self.assertIn(b"ARGS=auth login --claudeai", result.stdout, result.stderr)


if __name__ == "__main__":
    unittest.main()
