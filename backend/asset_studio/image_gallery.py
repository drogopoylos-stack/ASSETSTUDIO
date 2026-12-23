"""Index Codex outputs and Studio project copies. Only indexed images can be served."""
import hashlib
import os
import sqlite3
import threading
import time
from pathlib import Path

from . import workspace

_index = {}
_lock = threading.Lock()
_updated = 0.0
_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif"}


def _projects(home):
    # Codex stores the generating thread under generated_images/<thread id>.
    for db in sorted(home.glob("state_*.sqlite"), reverse=True):
        try:
            with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=.25) as conn:
                return {tid: cwd.removeprefix("\\\\?\\") for tid, cwd in conn.execute("select id, cwd from threads") if cwd}
        except sqlite3.Error:
            continue
    return {}


def scan(home, roots):
    items = {}
    copies = set()

    def add(folder, project, base, original):
        try:
            if not folder.is_dir() or not folder.resolve().is_relative_to(base.resolve()):
                return
            for path in folder.iterdir():
                if path.suffix.lower() not in _EXT or path.is_symlink() or not path.is_file():
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                if not stat.st_size:
                    continue
                key = (os.path.normcase(project), path.name, stat.st_size)
                if not original and key in copies:
                    continue
                copies.add(key)
                uid = hashlib.sha256(str(path).encode()).hexdigest()[:32]
                items[uid] = (path, dict(id=uid, project=project, name=path.name, time=stat.st_mtime))
        except OSError:
            pass

    images = home / "generated_images"
    projects = _projects(home)
    if images.is_dir():
        for folder in images.iterdir():
            if folder.is_dir() and not folder.is_symlink():
                add(folder, projects.get(folder.name, ""), images, True)
    for project in roots:
        root = Path(project)
        add(root / ".studio-uploads" / "codex", str(root), root, False)
    return items


def gallery():
    global _updated, _index
    with _lock:
        if not _updated or time.monotonic() - _updated > 12:
            home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").resolve()
            _index = scan(home, [r["path"] for r in workspace.roots()])
            _updated = time.monotonic()
    return sorted((row for _, row in _index.values()), key=lambda r: -r["time"])


def image_path(uid):
    if uid not in _index:
        gallery()
    entry = _index.get(uid)
    if entry:
        path = entry[0]
        if path.is_file() and not path.is_symlink() and path.resolve() == path.absolute():
            return path
    raise FileNotFoundError("Image unavailable")
