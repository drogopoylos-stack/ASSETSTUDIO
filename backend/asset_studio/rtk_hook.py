"""PreToolUse hook (Bash): let RTK shorten a command's output, only when that is safe.

Run by the Claude Code CLI with the tool call as JSON on stdin and the rtk.exe path as argv[1].
For a command `rtk_tool.should_compress` accepts, RTK's own Claude hook answers (it rewrites
`npm run build` to `rtk npm run build`); for anything else this prints nothing and the command
runs exactly as the agent wrote it. Any fault here also prints nothing: a hook that fails must
never change or block a command.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main() -> int:
    try:
        raw = sys.stdin.read()
        ev = json.loads(raw or "{}")
        if ev.get("tool_name") != "Bash" or len(sys.argv) < 2:
            return 0
        cmd = (ev.get("tool_input") or {}).get("command") or ""
        from rtk_tool import should_compress
        if not should_compress(cmd):
            return 0
        r = subprocess.run([sys.argv[1], "hook", "claude"], input=raw, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=5)
        out = (r.stdout or "").strip()
        if r.returncode == 0 and out.startswith("{") and "updatedInput" in out:
            sys.stdout.write(out)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
