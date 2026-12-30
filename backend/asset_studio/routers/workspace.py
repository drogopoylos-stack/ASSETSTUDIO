"""Workspace explorer/editor endpoints — VSCode-style file access for projects."""
from __future__ import annotations

import mimetypes
import os
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .. import workspace

router = APIRouter(prefix="/api/workspace", tags=["workspace"])


def _guard(fn, *a, **k):
    try:
        return fn(*a, **k)
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    except FileExistsError as e:
        raise HTTPException(409, str(e))
    except (IsADirectoryError, NotADirectoryError, ValueError) as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e))


@router.post("/discover")
def discover(body: dict | None = None):
    """Folders on this machine that look like projects and are not open yet; add them when asked.

    `{"add": true}` opens every one found (the first-run path does this by itself when nothing is
    open); without it this only lists them, so a person can pick."""
    from .. import workspace as _ws
    found = _ws.discover_projects()
    added = _ws.add_roots([f["path"] for f in found]) if (body or {}).get("add") else 0
    return {"found": found, "added": added}


@router.get("/roots")
def roots():
    return workspace.roots()


@router.get("/tree")
def tree(path: str = Query(...)):
    return _guard(workspace.list_dir, path)


@router.get("/file")
def file(path: str = Query(...)):
    return _guard(workspace.read_file, path)


@router.get("/stat")
def stat(path: str = Query(...)):
    return _guard(workspace.stat_file, path)


@router.get("/changes")
def changes(root: str = Query(""), since: int = 0):
    """Live filesystem change-feed for the explorer: ensures we're watching `root`
    and returns the global version + paths changed since the client's last version."""
    from .. import fswatch
    if root and workspace._within(Path(root), workspace._browse_roots()):
        fswatch.ensure_watching(str(Path(root).resolve()))
    return fswatch.changes_since(since, root)


@router.get("/search")
def search(root: str = Query(...), q: str = Query("", alias="q"), limit: int = 40):
    return _guard(workspace.search, root, q, limit)


@router.get("/raw")
def raw(path: str = Query(...), root: str = Query("")):
    # View-only byte serving (inline chat thumbnails). Uses the same resolver as reveal/open so a
    # bare filename, or a render that lives outside every project, still displays — matching what
    # the chat links already do. `run` stays strictly project-scoped via _locate().
    # `root` is the workspace the link came from: a bare name like "final.png" resolves inside its
    # OWN project instead of the first open project that happens to contain that name.
    rp = _guard(workspace._locate_for_view, path, root)
    mt = mimetypes.guess_type(rp.name)[0] or "application/octet-stream"
    # The URL is the path as WRITTEN, so two different files can share one. Without an explicit
    # policy the browser applies heuristic freshness and can keep showing the first image it
    # cached under that URL. "no-cache" only forces revalidation — a 304 still costs nothing.
    return FileResponse(rp, media_type=mt, headers={"Cache-Control": "no-cache"})


class WriteBody(BaseModel):
    path: str
    text: str = ""


@router.put("/file")
def write(body: WriteBody):
    return _guard(workspace.write_file, body.path, body.text)


class PathBody(BaseModel):
    path: str
    # the workspace the link came from; scopes a name several projects share
    root: str = ""


@router.post("/mkdir")
def mkdir(body: PathBody):
    return _guard(workspace.mkdir, body.path)


@router.post("/newfile")
def newfile(body: PathBody):
    return _guard(workspace.write_file, body.path, "")


@router.post("/delete")
def delete(body: PathBody):
    return _guard(workspace.delete, body.path)


class RenameBody(BaseModel):
    path: str
    name: str


@router.post("/rename")
def rename(body: RenameBody):
    return _guard(workspace.rename, body.path, body.name)


@router.post("/rename-root")
def rename_root(body: RenameBody):
    """Rename a PROJECT folder + migrate its Claude Code transcripts so the conversation
    context survives the rename (a bare rename would orphan ~/.claude/projects/<slug>)."""
    return _guard(workspace.rename_root, body.path, body.name)


class DestBody(BaseModel):
    path: str
    dest_dir: str


@router.post("/move")
def move(body: DestBody):
    return _guard(workspace.move, body.path, body.dest_dir)


@router.post("/copy")
def copy(body: DestBody):
    return _guard(workspace.copy, body.path, body.dest_dir)


@router.get("/resolve")
def resolve_path(path: str = Query(...), root: str = Query(""), strict: bool = False):
    """Where a chat link actually points, without opening anything — for "copy full path".
    Same resolver as the thumbnail and reveal, so all three agree on which file is meant.

    `strict`: only "is this exact file there", with no search by name."""
    if strict:
        got = _exact(path)
        if got:
            return {"path": got}
        raise HTTPException(status_code=404, detail="not there")
    return {"path": str(_guard(workspace._locate_for_view, path, root))}


def _exact(path: str) -> str:
    """The exact file or folder, or "". Absolute, or from the user's own folder
    (`Downloads/KAPOW-3d/vlad-boots.png`). Never a search: a stat or two."""
    try:
        p = Path(os.path.expandvars(os.path.expanduser(str(path or "").strip())))
        if p.is_absolute():
            # A folder too: "1-shots" under the folder a message names is a link to that folder.
            return str(p.resolve()) if p.exists() else ""
        mine = workspace._from_user_home(p)
        return str(mine) if mine is not None else ""
    except Exception:
        return ""


class FirstBody(BaseModel):
    paths: list[str] = []
    # Folders to look in by NAME when no exact place exists: a file the agent moved later
    # (KAPOW-3d/vlad-boots.png -> KAPOW-3d/v1-old/vlad-boots.png). Bounded, see `_under`.
    under: list[str] = []
    name: str = ""


def _under(dirs: list, name: str) -> str:
    """`name` inside these folders, at most 3 levels down and 4000 entries in all, newest first
    when several match. "" when it is not there."""
    want = Path(str(name or "").replace("\\", "/")).name.lower()
    if not want:
        return ""
    seen = 0
    hits: list = []
    for d in dirs[:8]:
        got = _exact(d)
        if not got or not Path(got).is_dir():
            continue
        base = Path(got)
        depth0 = len(base.parts)
        for dp, ds, fs in os.walk(base):
            ds[:] = [x for x in ds if x not in ("node_modules", ".git", ".venv", "__pycache__")]
            if len(Path(dp).parts) - depth0 >= 3:
                ds[:] = []
            seen += len(fs) + len(ds)
            for f in fs + ds:
                if f.lower() == want:
                    hits.append(Path(dp) / f)
            if seen > 4000:
                break
        if hits or seen > 4000:
            break
    if not hits:
        return ""
    try:
        return str(max(hits, key=lambda p: p.stat().st_mtime).resolve())
    except OSError:
        return str(hits[0])


@router.post("/first")
def first_existing(body: FirstBody):
    """The first of these places that exists, for a name written in a chat answer.

    The chat knows several places a bare `vlad-boots.png` can be: the folders the message names,
    the files and folders the chat's own tool calls touched. One call with all of them, instead of
    one call per place: a long chat asked hundreds of times and filled the backend's threads."""
    for p in (body.paths or [])[:48]:
        got = _exact(p)
        if got:
            return {"path": got, "index": (body.paths or []).index(p)}
    if body.under and body.name:
        got = _under(body.under, body.name)
        if got:
            return {"path": got, "index": -1}
    raise HTTPException(status_code=404, detail="none of them is there")


@router.post("/reveal")
def reveal(body: PathBody):
    return _guard(workspace.reveal, body.path, body.root)


@router.post("/open-browser")
def open_browser(body: PathBody):
    """Serve the file/folder over http and open it in Chrome (or the default browser)."""
    return _guard(workspace.open_in_browser, body.path)


class UrlBody(BaseModel):
    url: str


@router.post("/open-url")
def open_url(body: UrlBody):
    """Open a local URL (a running dev server) in the browser."""
    return _guard(workspace.open_browser_url, body.url)


@router.get("/entries")
def entries(path: str = Query(...)):
    """Every page in this project that could be the app, best first — for the localhost menu.
    One project often holds several games; this is how you pick a different one."""
    return {"entries": _guard(workspace.find_entries, path)}


class DevBody(BaseModel):
    path: str          # the PROJECT folder (not the page)


@router.post("/dev-server")
def dev_server_start(body: DevBody):
    """Start the project's own dev server (npm run dev) and return the URL it printed.
    This is what makes the localhost button show the CURRENT source instead of a stale build."""
    from .. import dev_server
    from pathlib import Path
    p = _guard(workspace._check_browse, body.path)
    return dev_server.start(Path(p))


@router.post("/dev-server/stop")
def dev_server_stop(body: DevBody):
    from .. import dev_server
    from pathlib import Path
    p = _guard(workspace._check_browse, body.path)
    return {"stopped": dev_server.stop(Path(p))}


@router.get("/preview-url")
def preview_url(path: str = Query(...)):
    """Localhost URL for the in-app HTML preview iframe (serves the file's folder over http)."""
    return _guard(workspace.preview_url, path)


@router.post("/run")
def run(body: PathBody):
    """Launch a file the right way for its type (html→serve+open, scripts→console, exe/bat→run)."""
    return _guard(workspace.run, body.path)


@router.post("/open")
def open_file(body: PathBody):
    """Open a chat-referenced file in the OS default app (image viewer, etc.) — works out-of-project."""
    return _guard(workspace.open_file, body.path, body.root)


class ImportBody(BaseModel):
    src: str
    dest_dir: str


@router.post("/import")
def import_external(body: ImportBody):
    return _guard(workspace.import_external, body.src, body.dest_dir)


@router.post("/upload-file")
async def upload_file(dest_dir: str = Form(...), file: UploadFile = File(...)):
    data = await file.read()
    return _guard(workspace.upload_file, dest_dir, file.filename or "file", data)


class NewProjectBody(BaseModel):
    parent: str
    name: str


@router.post("/new-project")
def new_project(body: NewProjectBody):
    return _guard(workspace.new_project, body.parent, body.name)


@router.post("/add-root")
def add_root(body: PathBody):
    """Open an existing folder in the workspace."""
    return _guard(workspace.add_root, body.path)


@router.post("/remove-root")
def remove_root(body: PathBody):
    return _guard(workspace.remove_root, body.path)


@router.post("/upload-image")
async def upload_image(project_path: str = Form(...), file: UploadFile = File(...)):
    data = await file.read()
    ext = Path(file.filename or "paste.png").suffix or ".png"
    return _guard(workspace.save_upload, project_path, data, ext)


_THUMB_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}


def _thumb(rp: Path, w: int) -> Path | None:
    """A small JPEG of a raster image, made once and kept by path + size + mtime + width.

    The chat shows every picture as a 176 px preview, but /raw sent the whole file: a 1920x1080
    agent screenshot is 1.8 MB, and a chat with twenty of them made the browser fetch and decode
    36 MB before the previews appeared. The preview is now ~30 KB. None = serve the original."""
    if rp.suffix.lower() not in _THUMB_EXT:
        return None
    try:
        import hashlib
        from ..config import DATA_DIR
        st = rp.stat()
        if st.st_size < 96 * 1024:
            return None                      # already small: the original is the cheapest answer
        key = hashlib.sha1(f"{rp}|{st.st_size}|{st.st_mtime_ns}|{w}".encode("utf-8", "ignore")).hexdigest()[:24]
        out = DATA_DIR / "cache" / "thumbs" / f"{key}.jpg"
        if out.exists():
            return out
        from PIL import Image
        with Image.open(rp) as im:
            im.seek(0)
            im.thumbnail((w, w * 4))
            if im.mode not in ("RGB", "L"):
                bg = Image.new("RGB", im.size, (24, 24, 27))
                rgba = im.convert("RGBA")
                bg.paste(rgba, mask=rgba.split()[-1])
                im = bg
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(".tmp")
            im.save(tmp, "JPEG", quality=82, optimize=True)
            os.replace(tmp, out)
        return out
    except Exception:
        return None
