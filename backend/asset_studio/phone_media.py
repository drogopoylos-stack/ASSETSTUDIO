"""The pictures, videos and sounds a chat names, for the phone.

The phone cannot ask for a path. While a chat is read, each media file its text names gets an id, and
only such an id can be fetched. A name is looked for in the chat's own project and, unlike on the
desktop, in no other one.
"""
from __future__ import annotations

import hashlib
import re
import threading
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote

_KINDS = {"image": ("png", "jpg", "jpeg", "webp", "gif", "avif", "bmp"), "video": ("mp4", "webm", "mov", "m4v"),
          "audio": ("mp3", "wav", "ogg", "m4a", "flac")}
_KIND = {"." + e: k for k, es in _KINDS.items() for e in es}
_TYPE = {".mov": "video/mp4", ".m4v": "video/mp4", ".m4a": "audio/mp4", ".mp3": "audio/mpeg", ".jpg": "image/jpeg",
         ".wav": "audio/wav", ".ogg": "audio/ogg", ".flac": "audio/flac"}
_E = r"\.(?:" + "|".join(e for es in _KINDS.values() for e in es) + r")"
# In backticks or as a link a name may hold spaces; bare in a sentence it ends at the first one.
_FIND = re.compile(rf"`([^`\n]{{1,400}}{_E})`|\]\(<?([^)>\n]{{1,400}}{_E})>?\)"
                   rf"|(?:^|(?<=[\s(\"'*]))((?:[A-Za-z]:[\\/])?[\w./\\~%+@-]{{1,400}}{_E})(?![\w/\\])", re.I | re.M)
_MOST = 4000
_shown: "OrderedDict[str, tuple[str, str, float]]" = OrderedDict()
_lock = threading.Lock()


@lru_cache(maxsize=4000)
def _names(text: str) -> tuple[str, ...]:
    out = []
    for m in _FIND.finditer(text):
        name = (m[1] or m[2] or m[3]).strip()
        if "://" not in name and not name.startswith("//") and name not in out:       # nor a network share
            out.append(name)
    return tuple(out[:12])


def refs(paths, root: str, at: float) -> list[dict]:
    out = []
    for p in paths:
        kind = _KIND.get(Path(p).suffix.lower())
        if not kind or str(p).startswith(("\\\\", "//")):
            continue
        key = hashlib.sha256(f"{p}|{root}|{at}".encode("utf-8", "ignore")).hexdigest()[:24]
        with _lock:
            _shown[key] = (str(p), root, float(at or 0))
            _shown.move_to_end(key)
            while len(_shown) > _MOST:
                _shown.popitem(last=False)
        out.append({"id": key, "kind": kind, "name": re.split(r"[\\/]", str(p))[-1][:120]})
    return out


def find(text: str, root: str, at: float) -> list[dict]:
    return refs(_names(text), root, at) if text else []


def _locate(name: str, root: str) -> Path:
    from . import workspace
    # `out/shot%201.png`: agents write a link target as a web address.
    for text in dict.fromkeys((name, unquote(name))):
        p = Path(text)
        if p.is_absolute():
            return p.resolve()                    # gone or not: an older version of it may be kept
        hit = workspace._try_relative(p, [Path(root)]) or workspace._from_user_home(p) or workspace._best_by_name(Path(root), p)
        if hit:
            return hit
    raise FileNotFoundError(name)


def file(key: str, width: int = 0) -> tuple[Path, str]:
    """(file, media type), or FileNotFoundError."""
    from .routers import workspace as ws
    with _lock:
        ref = _shown.get(key)
    if not ref:
        raise FileNotFoundError(key)
    path = _locate(ref[0], ref[1])
    ext = path.suffix.lower()
    if _KIND.get(ext) is None or not path.is_file():
        raise FileNotFoundError(key)
    if width and _KIND[ext] == "image" and ext != ".gif":
        small = ws._thumb(path, max(200, min(width, 2048)))
        if small is not None:
            return small, "image/jpeg"
    return path, _TYPE.get(ext) or f"{_KIND[ext]}/{ext[1:]}"
