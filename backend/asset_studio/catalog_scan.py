"""What the games hold, and what is still in use: the Catalog's walk over the disk.

One pass over every game folder (catalog_games.py) answers two questions.

**Which models exist.** A model made in Blender, bought, or built by a script never passes through
a Studio job, so the Catalog did not know it. Each one found becomes a row that POINTS at the file:
``place`` "game" when it sits where the game loads it from, "work" for everything else (sources,
sandboxes, worktrees, scratch). The same bytes in twenty worktrees are one row. The Studio never
moves, renames or deletes a file it only points at.

**What the Studio's own files are used for.** Before anything may be called rubbish, the pass looks
for a reason to keep it: its id or its job's id in any text of any project, notes and skills
included (that is how good AND bad references are written down); a copy of its bytes or a file of
its name in a project; another job made from it; a reference tag. Only what has none of these, and
is more than a week old, is offered in the Clean-up list, and a person decides there.

Clean-up moves files to ``data/trash`` with their catalog row, so everything can come back.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Iterable, Optional

from . import catalog_games, db, engine_tags, fsutil, library
from .config import DATA_DIR, JOBS_DIR
from .models import Asset, AssetType, JobStatus, StageType

CACHE = DATA_DIR / "cache" / "catalog-scan.json"
TRASH = DATA_DIR / "trash"
MIN_AGE_S = 7 * 86400
REF_TAGS = {"good-ref", "bad-ref", "reference", "ref", "keep"}

MODEL_EXT = {".glb", ".gltf", ".vrm", ".fbx", ".obj", ".blend", ".stl", ".ply", ".usdz"}
_MEDIA_EXT = {".png", ".jpg", ".jpeg", ".webp", ".mp4", ".webm", ".mov", ".gif"}
_TEXT_EXT = {".md", ".json", ".jsonl", ".txt", ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".html", ".css",
             ".yml", ".yaml", ".csv", ".ps1", ".bat", ".sh", ".gd", ".tscn", ".tres", ".toml", ".log", ".xml"}
_SKIP = {"node_modules", ".git", ".pnpm-store", "dist", "build", "__pycache__", ".venv", "venv", "site-packages",
         "graphify-out", ".godot", "third_party", "vendor", "$recycle.bin", "system volume information"}
# Where a game loads its models from, and the folders inside those that still are not the game.
_GAME_DIRS = {"public", "assets", "static", "src", "godot", "res", "resources", "content"}
_WORK_DIRS = {"outputs", "output", "sandbox", ".shots", "shots", "tools", "docs", "test", "tests", "tmp", "work",
              "worktrees", "sources", "studio-review", "backup", "backups", "old", "review"}
_MAX_TEXT = 200_000_000
_EDGE = 65_536

_ID = re.compile(r"(?<![0-9a-f])[0-9a-f]{12}(?![0-9a-f])")
_WORD = re.compile(r"[A-Za-z0-9_\-]{8,}")
# A text cut into lower-case words, with bytes.translate and split and no pattern: a game's data
# files are gigabytes of numbers, and this is what the whole pass waits for. Names keep - and _;
# an id is looked for with those cut away too, so "ghoul-<id>.glb" names its asset.
_NAME_CUT = bytes(ord(chr(c).lower()) if c < 128 and (chr(c).isalnum() or chr(c) in "_-") else 32 for c in range(256))
_ID_CUT = _NAME_CUT.replace(b"_", b" ").replace(b"-", b" ")
_BIG_TEXT = 65_536                  # above this, a text with a twin in another worktree is read once

_lock = threading.Lock()
_state: dict[str, Any] = {"running": False, "error": ""}


# --- reading one file ------------------------------------------------------
def content_key(path, size: int) -> str:
    """The size with the first and last 64 KB: enough to tell two models apart, and a 100 MB file
    costs the same as a small one."""
    h = hashlib.sha1(str(size).encode())
    with open(path, "rb") as f:
        h.update(f.read(_EDGE))
        if size > 2 * _EDGE:
            f.seek(-_EDGE, os.SEEK_END)
            h.update(f.read(_EDGE))
    return h.hexdigest()


def gltf_meta(path) -> dict:
    """Meshes, triangles, clips and the tool that wrote it, from the glTF JSON alone. {} when the
    file cannot be read, which is not the same as a file with no mesh."""
    try:
        with open(path, "rb") as f:
            if str(path).lower().endswith(".gltf"):
                doc = json.loads(f.read(50_000_000))
            else:
                head = f.read(20)
                n, kind = struct.unpack_from("<II", head, 12)
                if head[:4] != b"glTF" or kind != 0x4E4F534A:
                    return {}
                doc = json.loads(f.read(n))
        acc = doc.get("accessors") or []
        tris = 0
        for mesh in doc.get("meshes") or []:
            for p in mesh.get("primitives") or []:
                i = p.get("indices", (p.get("attributes") or {}).get("POSITION"))
                if i is not None and p.get("mode", 4) == 4:
                    tris += acc[i].get("count", 0) // 3
        return {"meshes": len(doc.get("meshes") or []), "polys": tris,
                "anims": len(doc.get("animations") or []), "rigged": bool(doc.get("skins")),
                "generator": str((doc.get("asset") or {}).get("generator") or "")[:80]}
    except (OSError, ValueError, struct.error, IndexError, AttributeError, TypeError):
        return {}


def _place(folder: Path, path: Path, main: bool) -> str:
    parts = [p.lower() for p in path.relative_to(folder).parts[:-1]]
    if main and any(p in _GAME_DIRS for p in parts) and not any(p in _WORK_DIRS for p in parts):
        return "game"
    return "work"


def _category(folder: Path, path: Path) -> str:
    parents = path.relative_to(folder).parts[:-1]
    for seg in reversed(parents):
        cat = library.normalize_category(seg)
        if cat in dict(library.CATEGORIES):
            return cat
    subject, _ = engine_tags.guess_subject(path.stem, context=[" ".join(parents)])
    return subject if subject in dict(library.CATEGORIES) and subject != "other" else ""


# --- the walk --------------------------------------------------------------
def _notes() -> list[Path]:
    """Texts outside the games where a reference can be written down."""
    home = Path.home() / ".claude"
    out = [home / "skills", home / "agents", home / "CLAUDE.md", catalog_games.INSTALL_DIR / "skills",
           catalog_games.INSTALL_DIR / "docs", DATA_DIR / "autolearn", DATA_DIR / "asset-reviews", DATA_DIR / "prompts"]
    try:
        out += [p / "memory" for p in (home / "projects").iterdir()]
    except OSError:
        pass
    return [p for p in out if p.exists()]


def _files(folder: Path, skip: set[str]):
    if folder.is_file():
        yield folder, folder.stat()
        return
    stack = [str(folder)]
    while stack:
        try:
            entries = list(os.scandir(stack.pop()))
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    # C:/tmp can be a junction to D:/tmp; following it would walk the same files twice.
                    if e.name.lower() not in _SKIP and os.path.normcase(e.path) not in skip \
                            and not (e.stat(follow_symlinks=False).st_reparse_tag if os.name == "nt" else 0):
                        stack.append(e.path)
                elif e.is_file():
                    yield Path(e.path), e.stat()
            except OSError:
                continue


class _Known:
    """What a file could prove is in use: the ids, names and sizes of the Studio's own assets."""

    def __init__(self, assets: list[Asset]):
        self.ids: dict[str, set[str]] = {}
        self.words: dict[str, set[str]] = {}
        self.sizes: dict[int, list[tuple[str, str]]] = {}
        for a in assets:
            for i in (a.id, a.job_id):
                if i:
                    self.ids.setdefault(i, set()).add(a.id)
            job = db.get_job(a.job_id) if a.job_id else None
            for name in {Path(a.name).stem, (job.label if job else "").strip()}:
                # A name proves something only when nothing else would be called that.
                if len(name) >= 8 and _WORD.fullmatch(name) and re.search(r"\d|_", name):
                    self.words.setdefault(name.casefold(), set()).add(a.id)
            try:
                size = os.path.getsize(a.path)
                self.sizes.setdefault(size, []).append((a.id, content_key(a.path, size)))
            except OSError:
                pass
        self._words = {w.encode() for w in self.words}
        self._ids = {i.encode() for i in self.ids}

    def in_text(self, data: bytes) -> set[str]:
        hit: set[str] = set()
        for w in self._words.intersection(data.translate(_NAME_CUT).split()):
            hit |= self.words[w.decode()]
        for i in self._ids.intersection(data.translate(_ID_CUT).split()):
            hit |= self.ids[i.decode()]
        return hit


def _read_text(p: Path, st, known: _Known, hit, twins: dict) -> Optional[list]:
    if hit and hit[0] == st.st_size and hit[1] == st.st_mtime:
        return hit                               # unchanged, so it cannot name anything newer
    try:
        twin = (p.name, st.st_size, content_key(p, st.st_size)) if st.st_size > _BIG_TEXT else None
        ids = twins.get(twin) if twin else None
        if ids is None:
            ids = sorted(known.in_text(p.read_bytes()))
            if twin:
                twins[twin] = ids
    except OSError:
        return None
    return [st.st_size, st.st_mtime, ids]


def _read_media(p: Path, st, hit) -> Optional[list]:
    if hit and hit[0] == st.st_size and hit[1] == st.st_mtime:
        return hit
    try:
        return [st.st_size, st.st_mtime, content_key(p, st.st_size),
                gltf_meta(p) if p.suffix.lower() in (".glb", ".gltf", ".vrm") else {}]
    except OSError:
        return None


def _walk(game: str, folder: Path, order: int, main: bool, skip: set[str], known: _Known, old: dict,
          twins: dict, readers: ThreadPoolExecutor) -> dict:
    """One folder: the models in it, and every asset of ours it mentions or holds a copy of."""
    out: dict = {"models": [], "texts": {}, "files": {}, "mentions": [], "copies": []}
    texts, media = [], []
    for p, st in _files(folder, skip):
        ext = p.suffix.lower()
        if ext in _TEXT_EXT:
            if st.st_size <= _MAX_TEXT:
                texts.append((p, readers.submit(_read_text, p, st, known, old["texts"].get(str(p)), twins)))
        elif ext in _MEDIA_EXT or ext in MODEL_EXT:
            out["mentions"] += [(i, str(p)) for i in known.words.get(p.stem.casefold(), ())]
            if ext in MODEL_EXT or st.st_size in known.sizes:
                media.append((p, readers.submit(_read_media, p, st, old["files"].get(str(p)))))
    for p, f in texts:
        row = f.result()
        if row:
            out["texts"][str(p)] = row
            out["mentions"] += [(i, str(p)) for i in row[2]]
    for p, f in media:
        row = f.result()
        if not row:
            continue
        path = str(p)
        size, mtime, key, meta = out["files"][path] = row
        same = [i for i, k in known.sizes.get(size, ()) if k == key]
        place = _place(folder, p, main)
        out["copies"] += [(i, path, place) for i in same]
        if p.suffix.lower() in MODEL_EXT and not same and meta.get("meshes") != 0:
            out["models"].append({"path": path, "size": size, "mtime": mtime, "key": key, "meta": meta, "game": game,
                                  "order": order, "place": place, "category": _category(folder, p)})
    return out


def _load() -> dict:
    try:
        d = json.loads(CACHE.read_text("utf-8"))
        if isinstance(d, dict) and d.get("v") == 1:
            return d
    except (OSError, ValueError):
        pass
    return {"v": 1, "files": {}, "texts": {}, "evidence": {}, "finished": 0}


def scan() -> dict:
    """The whole pass. A few minutes the first time; later passes read only what changed."""
    t0 = time.time()
    old = _load()
    games = catalog_games.Games()
    assets = db.list_assets(limit=1_000_000)
    known = _Known(assets)
    mains = {os.path.normcase(os.path.normpath(f)) for fs in games.roots.values() for f in fs}
    folders = [(g, p, os.path.normcase(str(p)) in mains) for g, p in games.folders()]
    walked = {os.path.normcase(str(p)) for _, p, _ in folders}
    walked |= {os.path.normcase(str(catalog_games.INSTALL_DIR)), os.path.normcase(str(DATA_DIR))}
    folders += [("", p, False) for p in catalog_games.scan_dirs()]
    folders += [("", p, False) for p in _notes()]

    twins: dict = {}
    # Two pools: the first time, nearly all the time goes to opening 100,000 small files one by one
    # (5-10 ms each here, the virus scanner's share), and that is waiting, not work.
    readers = ThreadPoolExecutor(16, thread_name_prefix="catalog-read")

    def one(args):
        order, (game, folder, main) = args
        return _walk(game, folder, order, main, walked - {os.path.normcase(str(folder))}, known, old, twins, readers)

    with readers, ThreadPoolExecutor(4) as pool:
        parts = list(pool.map(one, enumerate(folders)))

    files, texts, models = {}, {}, []
    mentions: dict[str, list[str]] = {}
    copies: dict[str, list[tuple[str, str]]] = {}
    for part in parts:
        files.update(part["files"])
        # Written since the assets were listed: it can name one this pass did not know, so the next
        # pass reads it again instead of trusting the answer.
        texts.update({k: v for k, v in part["texts"].items() if v[1] < t0 - 2})
        models += part["models"]
        for i, path in part["mentions"]:
            mentions.setdefault(i, []).append(path)
        for i, path, place in part["copies"]:
            copies.setdefault(i, []).append((path, place))

    evidence = {a.id: {"mentions": sorted(set(mentions.get(a.id, [])))[:6],
                       "copies": sorted({p for p, _ in copies.get(a.id, [])})[:6]} for a in assets}
    for a in assets:
        used = (evidence[a.id]["copies"] + evidence[a.id]["mentions"])[:6]
        in_game = any(place == "game" for _, place in copies.get(a.id, []))
        if a.meta.get("used_in", []) != used or bool(a.meta.get("in_game")) != in_game:
            fresh = db.get_asset(a.id)                       # it may have been edited meanwhile
            if fresh:
                fresh.meta.update(used_in=used, in_game=in_game)
                db.save_asset(fresh)
    counts = _link(models)
    res = {"v": 1, "files": files, "texts": texts, "evidence": evidence, "finished": time.time(),
           "stats": {**counts, "texts": len(texts), "seconds": round(time.time() - t0, 1)}}
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    tmp = CACHE.with_suffix(".part")
    tmp.write_text(json.dumps(res), "utf-8")
    fsutil.replace(tmp, CACHE)
    return res["stats"]


def _link(models: list[dict]) -> dict:
    """Bring the rows that point into the games up to date with what the walk found."""
    unique: dict[str, dict] = {}
    for m in sorted(models, key=lambda m: (m["place"] != "game", m["order"], len(m["path"]), m["path"])):
        first = unique.setdefault(m["key"], m)
        first["copies"] = first.get("copies", -1) + 1
    # A .blend beside the .glb it was exported to is that model's source, not a second model.
    by_stem = {os.path.splitext(m["path"])[0].casefold(): m for m in unique.values()
               if not m["path"].lower().endswith(".blend")}
    listed = []
    for m in unique.values():
        twin = by_stem.get(os.path.splitext(m["path"])[0].casefold())
        if twin is not None and twin is not m and m["path"].lower().endswith(".blend"):
            twin["blend"] = m["path"]
        else:
            listed.append(m)

    rows = db.linked_assets()
    by_path = {os.path.normcase(a.path): a for a in rows}
    by_key = {a.meta.get("key"): a for a in rows}
    seen: set[str] = set()
    added = 0
    for m in listed:
        a = by_path.get(os.path.normcase(m["path"]))
        if a is None:
            a = by_key.get(m["key"])
        if a is not None and a.id in seen:
            a = None
        meta = {**m["meta"], "key": m["key"], "copies": m["copies"]}
        if m.get("blend"):
            meta["source_blend"] = m["blend"]
        if a is None:
            made_in = "blender" if m["path"].lower().endswith(".blend") or "blender" in m["meta"].get("generator", "").lower() else ""
            a = Asset(id=hashlib.sha1(os.path.normcase(m["path"]).encode()).hexdigest()[:12], name=Path(m["path"]).stem,
                      stage=StageType.gen3d, type=AssetType.model, path=m["path"], size_bytes=m["size"], meta=meta,
                      target_game=m["game"], provider_id=made_in, created_at=m["mtime"], category=m["category"], place=m["place"])
            db.save_asset(a)
            added += 1
        else:
            before = a.model_dump()
            if a.meta.get("key") != m["key"]:
                a.preview_path, a.created_at = None, m["mtime"]      # re-exported: the old picture is wrong
            a.path, a.size_bytes, a.meta = m["path"], m["size"], meta
            if a.place != "hidden":
                a.place = m["place"]
            if a.model_dump() != before:
                db.save_asset(a)
        seen.add(a.id)
    gone = 0
    for a in rows:
        # A drive that is not plugged in is not a deleted model.
        if a.id not in seen and Path(Path(a.path).anchor).exists():
            db.delete_asset(a.id)
            gone += 1
    return {"models": len(listed), "added": added, "removed": gone, "copies": len(models) - len(unique)}


def start(max_age_s: float = 0) -> bool:
    """Scan in the background, unless one runs or the last is fresh enough."""
    with _lock:
        if _state["running"] or (max_age_s and time.time() - finished() < max_age_s):
            return False
        _state.update(running=True, error="")

    # A process of its own, at low priority: gigabytes of text in this one would hold up every chat
    # that streams through it.
    flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS if os.name == "nt" else 0

    def run():
        try:
            r = subprocess.run([sys.executable, "-m", "asset_studio.catalog_scan"], cwd=Path(__file__).resolve().parents[1],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=flags)
            if r.returncode:
                _state["error"] = (r.stderr.strip().splitlines() or ["the scan stopped"])[-1][:300]
            else:
                _state["finished"] = time.time()
            print(f"[catalog] scan: {_state['error'] or r.stdout.strip()}")
        except OSError as e:
            _state["error"] = str(e)
        finally:
            _state["running"] = False

    threading.Thread(target=run, name="catalog-scan", daemon=True).start()
    return True


def finished() -> float:
    if "finished" not in _state:
        _state["finished"] = float(_load().get("finished") or 0)
    return _state["finished"]


def status() -> dict:
    return {"running": _state["running"], "error": _state["error"], "finished": finished()}


# --- clean-up --------------------------------------------------------------
def _used_by_jobs(assets: list[Asset]) -> set[str]:
    by_id: dict[str, set[str]] = {}
    for a in assets:
        for i in (a.id, a.job_id):
            if i:
                by_id.setdefault(i, set()).add(a.id)
    used = {a.parent_id for a in assets if a.parent_id}
    for job in db.list_jobs(limit=1_000_000):
        for i in _ID.findall(json.dumps([job.inputs, job.params], default=str)):
            if i != job.id:
                used |= by_id.get(i, set())
    return used


def candidates() -> list[Asset]:
    """The Studio's own files that nothing points at. Empty until a scan has finished, because no
    evidence and no search look the same."""
    data = _load()
    if not data.get("finished"):
        return []
    evidence = data["evidence"]
    assets = db.list_assets(limit=1_000_000)
    used = _used_by_jobs(assets)
    out = []
    for a in assets:
        ev = evidence.get(a.id)
        if ev is None or ev["mentions"] or ev["copies"] or a.id in used:
            continue
        if REF_TAGS & {t.casefold() for t in a.tags} or a.meta.get("kept") or time.time() - a.created_at < MIN_AGE_S:
            continue
        out.append(a)
    return out


def _job_files(job_id: str) -> bool:
    return any(files for _, _, files in os.walk(Path(JOBS_DIR) / job_id))


def failed_jobs() -> list:
    """Jobs that ended with nothing: failed or canceled, no output, no file left on disk."""
    return [j for j in db.list_jobs(limit=1_000_000)
            if j.status in (JobStatus.failed, JobStatus.canceled) and not j.outputs and not _job_files(j.id)]


def clear_failed_jobs() -> int:
    jobs = failed_jobs()
    TRASH.mkdir(parents=True, exist_ok=True)
    with open(TRASH / "jobs.jsonl", "a", encoding="utf-8") as f:
        for j in jobs:
            f.write(j.model_dump_json() + "\n")
    for j in jobs:
        db.delete_job(j.id)
        _drop_empty(Path(JOBS_DIR) / j.id)
    return len(jobs)


def _drop_empty(folder: Path) -> None:
    for d, _, _ in sorted(os.walk(folder), key=lambda x: -len(x[0])):
        try:
            os.rmdir(d)                                      # refuses a folder that holds anything
        except OSError:
            pass


def trash(ids: Iterable[str]) -> int:
    """Take assets out of the Catalog. A file the Studio holds goes to data/trash with its row; a
    model inside a game is only taken off the list, its file is not touched."""
    n = 0
    for i in ids:
        a = db.get_asset(i)
        if a is None:
            continue
        if a.place:
            a.place = "hidden"
            db.save_asset(a)
            n += 1
            continue
        box = TRASH / a.id
        box.mkdir(parents=True, exist_ok=True)
        # A multi-file model (.gltf/.obj) has a folder of its own on its library shelf.
        src = Path(a.path)
        unit = src.parent if library.in_library(a.path) and src.parent.name.endswith(f"-{a.id}") else src
        moves = []
        for p in dict.fromkeys([unit, *([Path(a.preview_path)] if a.preview_path else [])]):
            if not p.exists() or DATA_DIR not in p.resolve().parents:
                continue
            moves.append([str(p), str(box / p.name)])
        # The row is written first: a crash half-way leaves a record of where everything was.
        (box / "asset.json").write_text(json.dumps({"asset": a.model_dump(mode="json"), "moves": moves,
                                                    "at": time.time()}), "utf-8")
        for frm, to in moves:
            shutil.move(frm, to)
        db.delete_asset(a.id)
        if DATA_DIR in src.resolve().parents:
            _drop_empty(src.parent if unit is src else unit.parent)
        n += 1
    return n


def trashed() -> list[dict]:
    out = []
    for f in TRASH.glob("*/asset.json"):
        try:
            d = json.loads(f.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        size = sum(x.stat().st_size for x in f.parent.rglob("*") if x.is_file())
        a = d["asset"]
        moved = {frm: to for frm, to in d["moves"]}
        out.append({"id": a["id"], "name": a["name"], "type": a["type"], "target_game": a["target_game"], "at": d["at"],
                    "size_bytes": size, "preview": moved.get(a.get("preview_path") or "", "")})
    return sorted(out, key=lambda x: -x["at"])


def restore(ids: Optional[Iterable[str]] = None) -> int:
    n = 0
    for i in ([t["id"] for t in trashed()] if ids is None else ids):
        box = TRASH / Path(i).name
        try:
            d = json.loads((box / "asset.json").read_text("utf-8"))
        except (OSError, ValueError):
            continue
        for frm, to in d["moves"]:
            if Path(to).exists() and not Path(frm).exists():
                Path(frm).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(to, frm)
        a = Asset.model_validate(d["asset"])
        a.meta["kept"] = True                                # someone wanted it back: not offered again
        db.save_asset(a)
        shutil.rmtree(box, ignore_errors=True)
        n += 1
    return n


def empty_trash() -> int:
    """Delete what the trash holds, for good. Only ever from the button that says so."""
    freed = sum(t["size_bytes"] for t in trashed())
    for f in list(TRASH.glob("*/asset.json")):
        shutil.rmtree(f.parent, ignore_errors=True)
    return freed


if __name__ == "__main__":
    print(json.dumps(scan()))
