"""The Catalog by game: names, the walk over the games' folders, what counts as used, the trash.
Against a throwaway ASSET_STUDIO_DATA; no real project is read.

Run: backend/.venv/Scripts/python.exe backend/catalog_test.py
"""
import json, os, shutil, struct, sys, tempfile, time
from pathlib import Path
top = Path(tempfile.mkdtemp(prefix="cattest-")).resolve()
os.environ["ASSET_STUDIO_DATA"] = str(top / "data")
os.environ["USERPROFILE"] = os.environ["HOME"] = str(top / "home")     # no real notes are read
sys.path.insert(0, str(Path(__file__).resolve().parent))
from asset_studio import catalog_games, catalog_scan, db, library
from asset_studio.config import JOBS_DIR, settings
from asset_studio.models import Asset, AssetType, Job, JobStatus, StageType
from asset_studio.routers import catalog
from fastapi import FastAPI
from fastapi.testclient import TestClient

app = FastAPI(); app.include_router(catalog.router); c = TestClient(app)
catalog_scan.catalog_games.INSTALL_DIR = top / "install"
ok = 0
def check(cond, msg):
    global ok
    assert cond, msg
    ok += 1

def glb(path: Path, seed: str, meshes=1, generator="Khronos glTF Blender I/O v4") -> Path:
    doc = {"asset": {"generator": generator}, "accessors": [{"count": 30}],
           "meshes": [{"primitives": [{"indices": 0, "attributes": {}}]}] * meshes, "extras": seed}
    j = json.dumps(doc).encode(); j += b" " * (-len(j) % 4)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"glTF" + struct.pack("<II", 2, 20 + len(j)) + struct.pack("<II", len(j), 0x4E4F534A) + j)
    return path

G = top / "g"
for d in ("VEIL", "VEIL-wt/heroes", "Games/Volley-ULTRA", "Desktop/volley-ultra", "other"):
    (G / d).mkdir(parents=True)
scratch = top / "tmp"; scratch.mkdir()
settings.update({"workspace_roots": [str(G / "VEIL"), str(G / "Games/Volley-ULTRA"), str(G / "Desktop/volley-ultra")],
                 "catalog_scan_dirs": [str(scratch)]})

# --- names
g = catalog_games.Games()
check(set(g.roots) == {"VEIL", "Volley-ULTRA"} or set(g.roots) == {"VEIL", "volley-ultra"}, g.roots)
volley = next(n for n in g.roots if n != "VEIL")
check(g.for_path(G / "VEIL/public/a.glb") == "VEIL", "inside")
check(g.for_path(G / "VEIL-wt/heroes/x.glb") == "VEIL", "worktree")
check(g.for_path(scratch / "veil-knight/x.glb") == "VEIL", "scratch child")
check(g.for_path(G / "other/VEIL/x.glb") == "", "a folder of the same name elsewhere is not the game")
check(g.for_path(G / "VEILED/x.glb") == "", "a longer word is not a side folder")
owner = catalog_games.re.sub(r"[^A-Za-z0-9]", "-", str(G / "VEIL"))
check(g.for_owner(owner) == "VEIL" and g.for_owner("nobody") == "", "owner")
check(g.for_words("Volley ULTRA ball", []) == volley and g.for_words("x", ["volley"]) == volley, "words and tags")

# --- jobs' files
def made(name, *, age=30, job_kw=None, type=AssetType.image, body=None, **kw):
    job = Job(stage=StageType.image2d, provider_id="p", status=JobStatus.succeeded, label=name, **(job_kw or {}))
    d = Path(JOBS_DIR) / job.id; d.mkdir(parents=True)
    f = d / "out.png"; f.write_bytes(body or os.urandom(300))
    a = Asset(name=name, stage=job.stage, type=type, path=str(f), job_id=job.id, size_bytes=300,
              created_at=time.time() - age * 86400, **kw)
    db.save_job(job); db.save_asset(a)
    return a
by_input = made("one", job_kw={"inputs": [str(G / "VEIL/in.png")]})
for n in range(5):
    made(f"t{n}", target_game="VEIL", tags=["lost-prince"], age=1)
by_tag = made("two", tags=["lost-prince"])
nogame = made("three")
catalog_games.backfill()
check(db.get_asset(by_input.id).target_game == "VEIL", "game from the input path")
check(db.get_asset(by_tag.id).target_game == "VEIL", "game from the tag's company")
check(db.get_asset(nogame.id).target_game == "", "no guess without a reason")

# --- what keeps a file
mention = made("four"); (G / "VEIL/notes.md").write_text(f"bad example, do not copy: {mention.id}")
jobref = made("five"); (G / "Games/Volley-ULTRA/runs.json").write_text(json.dumps({"job": jobref.job_id}))
copied = made("six"); shutil.copy(copied.path, G / "VEIL/public.png")
named = made("SC02_SH03_v2"); (G / "VEIL/SC02_SH03_v2.jpg").write_bytes(b"re-encoded")
fed = made("seven"); made("eight", age=1, job_kw={"inputs": [fed.id]})
tagged = made("nine", tags=["bad-ref"])
memory = made("ten"); m = top / "home/.claude/projects/p/memory"; m.mkdir(parents=True); (m / "x.md").write_text(memory.id)
young = made("eleven", age=2)
check(catalog_scan.candidates() == [], "nothing is offered before a scan")

# --- models in the games
hero = glb(G / "VEIL/public/assets/enemies/ghoul.glb", "ghoul"); (hero.with_suffix(".blend")).write_bytes(b"BLENDER")
glb(G / "VEIL-wt/heroes/public/assets/enemies/ghoul.glb", "ghoul")
glb(G / "VEIL/public/assets/clip.glb", "clip", meshes=0)
glb(G / "VEIL/dist/assets/built.glb", "built")
sketch = glb(scratch / "veil-knight/work/p1.glb", "p1", generator="x")
lone = scratch / "veil-knight/only.blend"; lone.write_bytes(b"BLENDER lone")
stats = catalog_scan.scan()
linked = {a.name: a for a in db.linked_assets()}
check(set(linked) == {"ghoul", "p1", "only"}, linked.keys())
gh = linked["ghoul"]
check(gh.place == "game" and gh.path == str(hero) and gh.target_game == "VEIL" and gh.category == "enemy", gh)
check(gh.meta["copies"] == 1 and gh.meta["polys"] == 10 and gh.provider_id == "blender", gh.meta)
check(gh.meta["source_blend"].endswith("ghoul.blend"), "the .blend beside it is its source")
check(linked["p1"].place == "work" and linked["p1"].target_game == "VEIL", linked["p1"])

left = {a.id for a in catalog_scan.candidates()}
for a, why in ((mention, "named in a note"), (jobref, "job named in a json"), (copied, "same bytes in a game"),
               (named, "same name in a game"), (fed, "input of a job"), (tagged, "reference tag"),
               (memory, "in the agent's memory"), (young, "new")):
    check(a.id not in left, "kept: " + why)
check(left == {by_input.id, by_tag.id, nogame.id}, left)

cached = json.loads(catalog_scan.CACHE.read_text("utf-8"))["texts"]
check(str(G / "VEIL/notes.md") not in cached, "a text as new as the scan is read again")
os.utime(G / "VEIL/notes.md", (1e9, 1e9)); catalog_scan.scan()
check(str(G / "VEIL/notes.md") in json.loads(catalog_scan.CACHE.read_text("utf-8"))["texts"], "an old one is remembered")
check(mention.id not in {a.id for a in catalog_scan.candidates()}, "and still counts")

# --- lists: a caller that asks for nothing special never sees the games' own files
check(all(not a["place"] for a in c.get("/api/assets").json()), "default list")
check(len(c.get("/api/assets", params={"kind": "models", "place": "all"}).json()) == 3, "models")
check([a["name"] for a in c.get("/api/assets", params={"kind": "models", "place": "game", "target_game": "VEIL"}).json()] == ["ghoul"], "in the game")
check(c.get("/api/assets", params={"kind": "media", "target_game": "-", "limit": 1}).json()[0]["target_game"] == "", "no game")
row = next(x for x in c.get("/api/catalog/games", params={"kind": "models"}).json()["games"] if x["id"] == "VEIL")
check((row["total"], row["game"], row["work"], row["studio"]) == (3, 1, 2, 0), row)
check(c.get(f"/api/assets/{gh.id}/file").content == hero.read_bytes(), "a linked model is served")

# --- edits live through a scan, and a rename in the Catalog does not touch the game's file
c.patch(f"/api/assets/{gh.id}", json={"name": "Ghoul king", "category": "creature"})
hero2 = hero.with_name("ghoul_v2.glb"); hero.rename(hero2); hero.with_suffix(".blend").unlink()
shutil.rmtree(G / "VEIL-wt/heroes/public")
catalog_scan.scan()
now = db.get_asset(gh.id)
check(now and now.name == "Ghoul king" and now.category == "creature" and now.path == str(hero2), now)

# --- the trash
c.delete(f"/api/assets/{gh.id}", params={"delete_file": True})
check(hero2.is_file() and db.get_asset(gh.id).place == "hidden", "a game's file is never deleted")
catalog_scan.scan(); check(db.get_asset(gh.id).place == "hidden", "and it stays off the list")
body = Path(nogame.path).read_bytes()
check(c.post("/api/catalog/trash", json={"ids": [nogame.id]}).json()["removed"] == 1, "trash")
check(not Path(nogame.path).exists() and db.get_asset(nogame.id) is None, "moved away")
check(not Path(nogame.path).parent.exists(), "its empty job folder went too")
check([t["id"] for t in c.get("/api/catalog/trash").json()["items"]] == [nogame.id], "listed")
c.post("/api/catalog/trash/restore", json={"ids": [nogame.id]})
check(Path(nogame.path).read_bytes() == body and db.get_asset(nogame.id), "back where it was")
catalog_scan.scan(); check(nogame.id not in {a.id for a in catalog_scan.candidates()}, "not offered again")
c.delete(f"/api/assets/{by_tag.id}", params={"delete_file": True})
check(c.delete("/api/catalog/trash").json()["freed"] > 0 and c.get("/api/catalog/trash").json()["items"] == [], "emptied")

# --- jobs that ended with nothing
bad = Job(stage=StageType.gen3d, provider_id="p", status=JobStatus.failed, error="boom"); db.save_job(bad)
half = Job(stage=StageType.gen3d, provider_id="p", status=JobStatus.failed); db.save_job(half)
(Path(JOBS_DIR) / half.id).mkdir(); (Path(JOBS_DIR) / half.id / "partial.glb").write_bytes(b"x")
check([j["id"] for j in c.get("/api/catalog/cleanup").json()["failed_jobs"]] == [bad.id], "a job with a file is not offered")
check(c.post("/api/catalog/cleanup/jobs").json()["removed"] == 1 and db.get_job(bad.id) is None and db.get_job(half.id), "cleared")

# --- pictures
import io
from PIL import Image
b = io.BytesIO(); Image.new("RGB", (900, 900), "red").save(b, "PNG")
p1 = linked["p1"]
r = c.put(f"/api/assets/{p1.id}/preview", content=b.getvalue()).json()
check(Image.open(r["preview_path"]).size == (512, 512) and c.get(f"/api/assets/{p1.id}/preview").status_code == 200, r)
check(c.put(f"/api/assets/{p1.id}/preview", content=b"nope").status_code == 400, "not a picture")
print(f"{ok} passed, 0 failed")
db._conn.close()
shutil.rmtree(top, ignore_errors=True)
