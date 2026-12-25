"""Asset catalog: list/filter, detail, edit metadata, serve files, summary."""
from __future__ import annotations

import mimetypes
import os
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .. import catalog_games, catalog_scan, db, library
from ..config import DATA_DIR
from ..models import Asset, AssetType, StageType

router = APIRouter(prefix="/api", tags=["catalog"])


def _safe(path: str) -> Path:
    p = Path(path).resolve()
    if DATA_DIR.resolve() not in p.parents and p != DATA_DIR.resolve():
        raise HTTPException(403, "path outside data dir")
    if not p.exists():
        raise HTTPException(404, "file not found")
    return p


def _asset_file(a: Asset) -> Path:
    """The asset's file, if it may be served: anything under the data dir, and a model the scan
    found in a game's folder. That row's path came from the walk, never from a request."""
    if a.place and Path(a.path).suffix.lower() in catalog_scan.MODEL_EXT:
        p = Path(a.path)
        if not p.is_file():
            raise HTTPException(404, "file not found")
        return p
    return _safe(a.path)


def _game(value: Optional[str]) -> Optional[str]:
    """No value = every game; "-" = the assets that belong to none."""
    return None if not value else "" if value == "-" else value


@router.get("/assets")
def list_assets(
    stage: Optional[str] = None,
    target_game: Optional[str] = None,
    tag: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = 500,
    offset: int = 0,
    category: Optional[str] = None,
    type: Optional[str] = None,
    kind: Optional[str] = None,
    place: Optional[str] = None,
):
    """`kind`: "models" or "media". `place`: "studio" (what the Studio made; also the default),
    "game" (in the game), "work" (sources and work files in a game's folders), "ready" (all but those) or "all"."""
    # category=unsorted asks for the shelf with no category; no category param means every shelf.
    cat = None if category is None or category == "" else library.normalize_category(category)
    return db.list_assets(stage=stage, target_game=_game(target_game), tag=tag, search=search, limit=limit,
                          offset=offset, category=cat, type=type or None, kind=kind, place=place)


@router.get("/catalog/categories")
def categories(type: Optional[str] = None, kind: Optional[str] = None, place: Optional[str] = None,
               target_game: Optional[str] = None):
    """The library shelves with how many assets each holds: the fixed ones first (also when
    empty, so the Catalog always offers them), then any shelf an agent invented, then unsorted."""
    counts = db.category_counts(type or None, kind, place, _game(target_game))
    out = [{"id": cid, "label": label, "count": counts.get(cid, 0)}
           for cid, label in library.CATEGORIES]
    known = {cid for cid, _ in library.CATEGORIES}
    for cid in sorted(c for c in counts if c and c not in known):
        out.append({"id": cid, "label": library.category_label(cid), "count": counts[cid]})
    out.append({"id": library.UNSORTED, "label": "Unsorted", "count": counts.get("", 0)})
    return {"categories": out, "total": sum(counts.values()),
            "folder": str(library.MODELS_DIR)}


@router.get("/catalog/games")
def games(kind: Optional[str] = None):
    """Every game that has assets, with how many: made in the Studio, in the game, work files."""
    return {"games": db.game_counts(kind), "scan": catalog_scan.status()}


class ScanBody(BaseModel):
    max_age_s: float = 0                 # do nothing when the last scan is younger than this


@router.post("/catalog/scan")
def start_scan(body: ScanBody):
    """Look through the games' folders for models, and for what is still in use. In the background."""
    return {"started": catalog_scan.start(body.max_age_s), "scan": catalog_scan.status()}


@router.get("/catalog/cleanup")
def cleanup():
    """What nothing uses: assets with no trace in any project, and jobs that ended with nothing."""
    rows = catalog_scan.candidates()
    jobs = catalog_scan.failed_jobs()
    return {"assets": rows, "bytes": sum(a.size_bytes for a in rows), "scan": catalog_scan.status(),
            "failed_jobs": [{"id": j.id, "label": j.label, "stage": j.stage, "status": j.status, "created_at": j.created_at,
                             "error": j.error_hint or j.error.strip().rsplit("\n", 1)[-1][:200]} for j in jobs]}


@router.post("/catalog/cleanup/jobs")
def clear_jobs():
    return {"removed": catalog_scan.clear_failed_jobs()}


class IdsBody(BaseModel):
    ids: list[str]


@router.get("/catalog/trash")
def trash_list():
    items = catalog_scan.trashed()
    return {"items": items, "bytes": sum(t["size_bytes"] for t in items), "folder": str(catalog_scan.TRASH)}


@router.post("/catalog/trash")
def trash(body: IdsBody):
    """Move assets to data/trash. A model inside a game only leaves the list; its file stays."""
    return {"removed": catalog_scan.trash(body.ids)}


@router.post("/catalog/trash/restore")
def trash_restore(body: IdsBody):
    return {"restored": catalog_scan.restore(body.ids)}


@router.delete("/catalog/trash")
def trash_empty():
    """Delete the trash for good."""
    return {"freed": catalog_scan.empty_trash()}


@router.get("/catalog/summary")
def summary():
    return db.stats_summary()


@router.get("/assets/{asset_id}", response_model=Asset)
def get_asset(asset_id: str):
    a = db.get_asset(asset_id)
    if not a:
        raise HTTPException(404, "asset not found")
    return a


class AssetPatch(BaseModel):
    tags: Optional[list[str]] = None
    target_game: Optional[str] = None
    license: Optional[str] = None
    commercial_ok: Optional[bool] = None
    name: Optional[str] = None
    category: Optional[str] = None       # a shelf id; "" or "unsorted" takes it off its shelf


@router.patch("/assets/{asset_id}", response_model=Asset)
def patch_asset(asset_id: str, patch: AssetPatch):
    a = db.get_asset(asset_id)
    if not a:
        raise HTTPException(404, "asset not found")
    data = a.model_dump()
    for k, v in patch.model_dump(exclude_none=True).items():
        data[k] = v
    if patch.category is not None:
        data["category"] = library.normalize_category(patch.category)
    updated = Asset.model_validate(data)
    # A new shelf or name moves the model file to match (library.py). A model outside the
    # library (an import from your own folder) is filed now, by copy.
    if updated.type == AssetType.model and (
            updated.category != a.category or updated.name != a.name or not library.in_library(a.path)):
        updated = library.file_asset(updated)
    db.save_asset(updated)
    return updated


@router.delete("/assets/{asset_id}")
def delete_asset(asset_id: str, delete_file: bool = False):
    a = db.get_asset(asset_id)
    if not a:
        raise HTTPException(404, "asset not found")
    if delete_file or a.place:
        catalog_scan.trash([asset_id])           # the file goes to data/trash, not away
        return {"ok": True}
    db.delete_asset(asset_id)
    return {"ok": True}


@router.get("/assets/{asset_id}/file")
def asset_file(asset_id: str):
    a = db.get_asset(asset_id)
    if not a:
        raise HTTPException(404, "asset not found")
    p = _asset_file(a)
    mt = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    return FileResponse(p, media_type=mt, filename=p.name)


@router.get("/assets/{asset_id}/preview")
def asset_preview(asset_id: str):
    a = db.get_asset(asset_id)
    if not a:
        raise HTTPException(404, "asset not found")
    target = a.preview_path or a.path
    p = _safe(target)
    mt = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    return FileResponse(p, media_type=mt)


def _set_preview(a: Asset, png: Path) -> Asset:
    a.preview_path = str(png.resolve())
    return db.save_asset(a)


@router.put("/assets/{asset_id}/preview", response_model=Asset)
async def put_preview(asset_id: str, request: Request):
    """The Catalog draws a model that has no picture once, and keeps the picture here."""
    import io
    from PIL import Image
    a = db.get_asset(asset_id)
    if not a:
        raise HTTPException(404, "asset not found")
    data = await request.body()
    if len(data) > 8_000_000:
        raise HTTPException(413, "picture too large")
    try:
        with Image.open(io.BytesIO(data)) as im:
            im = im.convert("RGBA")
            im.thumbnail((512, 512))
            library.PREVIEWS_DIR.mkdir(parents=True, exist_ok=True)
            out = library.PREVIEWS_DIR / f"{a.id}.png"
            im.save(out, "PNG")
    except (OSError, ValueError):
        raise HTTPException(400, "not a picture")
    return _set_preview(a, out)


@router.post("/assets/{asset_id}/preview/blender", response_model=Asset)
def render_blend_preview(asset_id: str):
    """The picture of a .blend, which no browser can open: Blender draws it."""
    a = db.get_asset(asset_id)
    if not a:
        raise HTTPException(404, "asset not found")
    try:
        return _set_preview(a, library.blend_preview(_asset_file(a), a.id))
    except RuntimeError as e:
        raise HTTPException(503, str(e))


@router.get("/file")
def serve_file(path: str = Query(...)):
    """Serve any file under the data dir (previews, turntables, job outputs)."""
    p = _safe(path)
    mt = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    return FileResponse(p, media_type=mt)


# ---------------------------------------------------------------------------
# The model library (library.py): the folder every generated 3D model is filed in.
# ---------------------------------------------------------------------------
class RevealBody(BaseModel):
    asset_id: Optional[str] = None
    category: Optional[str] = None


@router.post("/library/reveal")
def reveal_library(body: RevealBody):
    """Open the library in Explorer: an asset's file selected, a shelf, or the whole library."""
    import subprocess
    if body.asset_id:
        a = db.get_asset(body.asset_id)
        if not a or not a.path or not Path(a.path).exists():
            raise HTTPException(404, "asset file not found")
        target, select = Path(a.path), True
    else:
        target, select = library.shelf_dir(body.category or ""), False
        target.mkdir(parents=True, exist_ok=True)
    try:
        if os.name == "nt":
            if select:
                subprocess.Popen(["explorer", "/select,", str(target)])
            else:
                os.startfile(str(target))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(target.parent if select else target)])
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"could not open file explorer: {e}")
    return {"ok": True, "path": str(target)}


class ImportBody(BaseModel):
    path: str
    name: str = ""
    category: str = ""
    preview_path: Optional[str] = None
    tags: list[str] = []
    prompt: str = ""
    target_game: str = ""
    license: str = ""
    commercial_ok: Optional[bool] = None


@router.post("/library/import", response_model=Asset)
def import_model(body: ImportBody):
    """Add a 3D model made outside a Studio job (Blender, a download, an older run) to the
    library and the Catalog. The file is COPIED onto its shelf; the original stays where it is."""
    from ..util import is_mesh, mesh_info
    src = Path(body.path)
    if not src.is_file():
        raise HTTPException(404, f"file not found: {body.path}")
    if not is_mesh(str(src)):
        raise HTTPException(400, "not a 3D model file")
    meta: dict[str, Any] = {"imported_from": str(src)}
    try:
        meta.update(mesh_info(str(src)))
    except Exception:
        pass
    asset = Asset(
        name=body.name.strip() or src.stem, stage=StageType.gen3d, type=AssetType.model,
        path=str(src.resolve()), preview_path=body.preview_path, size_bytes=src.stat().st_size,
        meta=meta, tags=body.tags, target_game=body.target_game, provider_id="import",
        prompt=body.prompt, license=body.license, commercial_ok=body.commercial_ok,
        category=library.normalize_category(body.category))
    catalog_games.assign(asset)
    filed = library.file_asset(asset)
    if not library.in_library(filed.path):
        raise HTTPException(500, "could not copy the model into the library")
    db.save_asset(filed)
    return filed
