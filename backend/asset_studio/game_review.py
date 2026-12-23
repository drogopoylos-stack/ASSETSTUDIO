"""Read-only inventory of game production files. Decisions never move source files."""
import hashlib
import json
import os
import threading
from pathlib import Path
from .config import DATA_DIR, settings

_KINDS = {ext: group for group, extensions in {
    "Models": "glb gltf fbx obj ply stl blend usd usdz",
    "Art": "png webp jpg jpeg gif avif",
    "Audio": "wav mp3 ogg flac m4a aac",
    "Video": "mp4 webm mov",
}.items() for ext in extensions.split()}
_SKIP = {"node_modules", "dist", "build", "target", "intermediate", "library", "temp", "cache",
         "binaries", "saved", "venv", "__pycache__", "vendor", "data/tools", "data/cache"}
_DIR = DATA_DIR / "asset-reviews"
_LOCK = threading.Lock()


def _db(root):
    key = hashlib.sha256(os.path.normcase(str(root)).encode()).hexdigest()
    return _DIR / (key + ".json")


def agent_note(cwd, message):
    if not cwd or message.lstrip().startswith("/") or not settings.get("game_dashboard", True):
        return ""
    root = Path(cwd).resolve()
    if not _read(root)["manual"]:
        return ""
    return ("\n\n[Asset Studio manual asset review] For this request only, stage new images, models, "
            "audio and video in studio-review/ with unique names. Never overwrite or integrate "
            "an asset until its current version is approved. Report pending files to the user. "
            "Read the decisions in " + str(_db(root)) + " (relative path: [mtime_ns-size, status]). "
            "Missing or stale decisions are pending. Do not edit the decisions.")


def _read(root):
    try:
        return json.loads(_db(root).read_text("utf8"))
    except FileNotFoundError:
        return {"manual":False, "decisions":{}}


def _version(path):
    stat = path.stat()
    return f"{stat.st_mtime_ns}-{stat.st_size}"


def decide(root, manual=None, file=None, version=None, decision=None, provider=None):
    if not settings.get("game_dashboard", True):
        raise PermissionError("Dashboard disabled")
    with _LOCK:
        state = _read(root)
        if manual is not None:
            state["manual"] = manual
        if file:
            key = file
            if file.startswith("@gallery/"):
                from . import image_gallery
                uid = file.split("/")[1]
                if not any(row["id"] == uid and _same_root(root, row["project"]) and
                           file == "@gallery/" + uid + "/" + row["name"] for row in image_gallery.gallery()):
                    raise ValueError("This image is not in this project.")
                path = image_gallery.image_path(uid)
            else:
                path = (root / file).resolve()
                if not path.is_relative_to(root):
                    raise ValueError("Outside this project")
                key = path.relative_to(root).as_posix()
            if (path.suffix[1:].lower() not in _KINDS or not path.is_file() or version != _version(path)):
                raise ValueError("File changed. Refresh and review the new version.")
            if provider is not None:
                if len(provider)>80 or not provider.replace("-", "").replace("_", "").isalnum() and provider:
                    raise ValueError("Invalid agent")
                links = state.setdefault("links", {})
                if provider:
                    links[key] = [version, provider]
                else:
                    links.pop(key, None)
            if decision is not None:
                if decision not in ("approved", "rejected", "pending"):
                    raise ValueError("Invalid review decision")
                state["decisions"][key] = [version, decision]
        target = _db(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(state),encoding="utf8")
        tmp.replace(target)
    return {"ok":True}


def _same_root(root, path):
    return bool(path) and os.path.normcase(os.path.normpath(path)) == os.path.normcase(str(root))


def inventory(root, history=False):
    if not settings.get("game_dashboard", True):
        raise PermissionError("Dashboard disabled")
    state = _read(root)
    assets = []
    indexing = False
    if history:
        from . import review_sources, image_gallery
        links, indexing = review_sources.sources(root, _KINDS)
    visited = 0
    partial = False
    for folder, dirs, names in os.walk(root):
        base = Path(folder)
        rel = base.relative_to(root).as_posix()
        if not base.resolve().is_relative_to(root):
            dirs.clear()
            continue
        def keep(name):
            item = base / name
            return (not item.is_symlink() and not getattr(item, "is_junction", lambda:False)()
                    and (name == ".studio-uploads" or not name.startswith("."))
                    and name.lower() not in _SKIP and (rel+"/"+name).lower() not in _SKIP)
        dirs[:] = [d for d in dirs if keep(d)] if rel != ".studio-uploads" else [d for d in dirs if d=="codex" and keep(d)]
        dirs.sort(key=lambda d: (d.lower()!="studio-review",d.lower() not in {"studio-review","assets","content","renders","models","audio","outputs",".studio-uploads"},d))
        visited += 1 + len(names)
        if visited > 30000:
            partial = True
            break
        for name in names:
            path = base / name
            kind = _KINDS.get(path.suffix[1:].lower())
            if not kind or name.startswith(".") or rel == ".studio-uploads":
                continue
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                stat = path.stat()
                if not stat.st_size:
                    continue
                key = path.relative_to(root).as_posix()
                version = f"{stat.st_mtime_ns}-{stat.st_size}"
                saved, decision = state["decisions"].get(key, [None,None])
                status = decision if saved==version else ("pending" if state["manual"] else "approved")
                assets.append(dict(file=key, path=str(path), kind=kind, version=version,
                                   modified=int(stat.st_mtime*1000), status=status))
            except OSError:
                continue
    if history:
        # Include known outputs even when a large project hit the general scan budget.
        found = {os.path.normcase(os.path.normpath(a["file"])) for a in assets}
        for relative in set(links).union(state.get("links", {})):
            if os.path.normcase(os.path.normpath(relative)) in found or relative.startswith("@gallery/"):
                continue
            try:
                path = (root / relative).resolve()
                if not path.is_relative_to(root) or not path.is_file():
                    continue
                key = path.relative_to(root).as_posix()
                if any(x.startswith(".") for x in Path(key).parts) and not key.startswith(".studio-uploads/codex/"):
                    continue
                kind = _KINDS.get(path.suffix[1:].lower())
                if not kind or not path.stat().st_size:
                    continue
                version = _version(path)
                saved, decision = state["decisions"].get(key, [None, None])
                status = decision if saved == version else ("pending" if state["manual"] else "approved")
                assets.append(dict(file=key, path=str(path), kind=kind, version=version,
                                   modified=int(path.stat().st_mtime*1000), status=status))
                found.add(os.path.normcase(os.path.normpath(key)))
            except (OSError,ValueError):
                continue
        copies = set()
        for asset in assets:
            key = asset["file"]
            asset["sources"] = dict(links.get(os.path.normcase(os.path.normpath(key)), {}))
            if key.startswith(".studio-uploads/codex/"):
                asset["sources"]["codex"] = "Generated"
                copies.add((Path(key).name, asset["version"].split("-")[-1]))
        for row in image_gallery.gallery():
            if not _same_root(root, row["project"]):
                continue
            try:
                path = image_gallery.image_path(row["id"])
                version = _version(path)
            except OSError:
                continue
            if (row["name"], version.split("-")[-1]) in copies:
                continue
            key = "@gallery/" + row["id"] + "/" + row["name"]
            saved, decision = state["decisions"].get(key, [None, None])
            status = decision if saved == version else ("pending" if state["manual"] else "approved")
            assets.append(dict(file=key, path=str(path), kind="Art", version=version,
                               modified=int(row["time"]*1000), status=status,
                               sources={"codex":"Generated"}, galleryId=row["id"]))
        for asset in assets:
            saved, provider = state.get("links", {}).get(asset["file"], [None,None])
            if saved == asset["version"]:
                asset["sources"][provider] = "Assigned"
    assets.sort(key=lambda f:-f["modified"])
    return dict(manual=state["manual"], assets=assets, partial=partial, indexing=indexing)
