"""The change feed tells a project about its own files only.

Run: python fswatch_test.py   (from backend/)
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ["ASSET_STUDIO_DATA"] = tempfile.mkdtemp(prefix="fswatch_")
from asset_studio import fswatch as f  # noqa: E402

bad = 0


def check(name, ok, extra=""):
    global bad
    bad += not ok
    print(("  ok   " if ok else "  FAIL ") + name + ("" if ok else "  <- %s" % (extra,)))


top = Path(tempfile.mkdtemp(prefix="fswatch_p_")).resolve()
one, two = top / "game", top / "game-2"
one.mkdir(), two.mkdir()
a, b, c = str(one / "a.py"), str(two / "b.py"), str(one / "Sub" / "c.py")
f._recent.clear()
f._recent.extend([(1, a), (2, b), (3, c), (3, a)])
f._version = 3
check("its own files, each once", f.changes_since(0, str(one)) == {"version": 3, "paths": [a, c]}, f.changes_since(0, str(one)))
check("not those of a folder whose name starts the same", f.changes_since(0, str(two))["paths"] == [b])
check("slashes and case do not matter", f.changes_since(0, str(one).replace("\\", "/").upper())["paths"] == [a, c])
check("the version moves for everybody", f.changes_since(1, str(two)) == {"version": 3, "paths": [b]})
check("the first poll only sets the baseline", f.changes_since(-1, str(one))["paths"] == [])
check("no root: all of them, as before", f.changes_since(0)["paths"] == [a, b, c])
print("\n%s" % ("ALL OK" if not bad else "%d FAILED" % bad))
sys.exit(bool(bad))
