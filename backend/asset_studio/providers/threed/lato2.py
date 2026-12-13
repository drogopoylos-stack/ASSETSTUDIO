"""LATO.2 — local image -> clean low-poly mesh (vertex flow + topology flow), on this PC's GPU.

LATO.2 (MIT, github.com/LoHhhha/LATO.2) does not march cubes over a density field like TripoSR,
TRELLIS or Hunyuan3D. It generates the VERTICES first, at a vertex count you choose (200-5000), and
then predicts which of them connect. The result is an artist-like mesh: a few thousand triangles,
edges on the silhouette, no remesh or decimate step. It has no texture; paint or texture it after.

It runs in its OWN Python environment (torch 2.6 + CUDA 12.4, spconv, xformers), made by
``python backend/install_lato2.py`` in backend/third_party/LATO.2 (or tools.lato2_dir). The backend
never imports it: each job starts the upstream ``scripts/image_e2e_inference.py`` as a child
process, so its packages cannot clash with the Studio's, and its ~8 GB of VRAM is free again the
moment the job ends. The job is kind=local, so the queue runs it one at a time with ComfyUI.

The output OBJ is Y-up in [-0.5, 0.5]. Its faces are re-wound outward (see run), it is written as a
GLB with a preview, and returned as a ``model`` asset, which the library files into the Catalog.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from ...config import BACKEND_DIR
from ...models import AssetType, ProviderKind, ProviderParam, StageType
from ..base import JobContext, Provider

DEFAULT_DIR = BACKEND_DIR / "third_party" / "LATO.2"
WEIGHTS = ("vflow.pt", "vvae.pt", "tflow.pt", "tvae.pt", "voxel_encoder.pt")
INSTALL_HINT = "Run  python backend\\install_lato2.py  (about 12 GB on disk; no compiler needed)."


def lato_dir(tool_value: str | None = None) -> Path:
    return Path(tool_value).expanduser() if tool_value else DEFAULT_DIR


def lato_python(d: Path) -> Path:
    return d / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def worker_env(d: Path) -> dict:
    """Same values as install_lato2.worker_env: xformers replaces flash-attn on Windows."""
    env = dict(os.environ)
    env.update({
        "ATTN_BACKEND": "xformers", "SPARSE_ATTN_BACKEND": "xformers",
        "SPCONV_ALGO": "native", "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
        "HF_HUB_DISABLE_SYMLINKS_WARNING": "1", "TORCH_HOME": str(d / "ckpt" / "torch"),
        "NO_COLOR": "1",
    })
    env.pop("PYTHONPATH", None)
    env.pop("VIRTUAL_ENV", None)
    return env


_ANSI = re.compile(r"\x1b\[[0-9;]*m")


class Lato2Provider(Provider):
    id = "lato2"
    name = "LATO.2 (local image → low-poly mesh)"
    stage = StageType.gen3d
    kind = ProviderKind.local
    requires_key = False
    cost_hint = "free"
    commercial_ok = True
    description = ("Local image → 3D on your GPU with a mesh an artist would make: you choose the "
                   "vertex count, LATO.2 places the vertices and then predicts the topology. "
                   "Clean low-poly, no texture. ~8 GB VRAM, about 20-60 s a model.")
    license_note = ("LATO.2 code and weights: MIT. Its structure stage uses TRELLIS-image-large "
                    "(MIT) and BiRefNet (MIT). Check terms before you ship.")
    homepage = "https://github.com/LoHhhha/LATO.2"
    params = [
        ProviderParam(name="vert_num", label="Vertex count (target)", type="int",
                      default=2000, min=200, max=5000, step=100),
        ProviderParam(name="seed", label="Seed", type="seed", default=42),
        ProviderParam(name="flat_shading", label="Flat (faceted) shading", type="bool",
                      default=True),
        ProviderParam(name="ss_steps", label="Structure steps", type="int",
                      default=25, min=10, max=50, step=1),
        ProviderParam(name="vflow_steps", label="Vertex steps", type="int",
                      default=24, min=10, max=50, step=1),
        ProviderParam(name="cfg_strength", label="Image guidance", type="float",
                      default=3.0, min=1.0, max=8.0, step=0.5),
    ]

    def _dir(self) -> Path:
        from ...config import settings
        return lato_dir((settings.get("tools") or {}).get("lato2_dir") or "")

    @staticmethod
    def _check(d: Path) -> tuple[bool, str]:
        if not (d / "scripts" / "image_e2e_inference.py").exists():
            return False, f"LATO.2 is not installed. {INSTALL_HINT}"
        if not lato_python(d).exists():
            return False, f"LATO.2 has no Python environment in {d / '.venv'}. {INSTALL_HINT}"
        missing = [w for w in WEIGHTS if not (d / "ckpt" / w).exists()]
        if missing:
            return False, f"LATO.2 weights missing ({', '.join(missing)}). {INSTALL_HINT}"
        return True, ""

    def is_available(self) -> tuple[bool, str]:
        return self._check(self._dir())

    def run(self, ctx: JobContext) -> list:
        import trimesh

        image = ctx.first_image()
        if not image:
            raise RuntimeError("LATO.2 needs an input image (one object; the background is removed).")
        t0 = time.time()
        d = lato_dir(ctx.tool("lato2_dir", "") or "")
        ok, why = self._check(d)
        if not ok:
            raise RuntimeError(why)

        stem = re.sub(r"[^A-Za-z0-9_-]+", "_", Path(image).stem)[:40] or "input"
        in_dir = ctx.out_path("lato2_in")
        out_dir = ctx.out_path("lato2_out")
        in_dir.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(image, in_dir / f"{stem}{Path(image).suffix.lower() or '.png'}")

        vert_num = max(200, min(5000, int(ctx.param("vert_num", 2000))))
        seed = int(ctx.param("seed", 42) or 42)
        cmd = [str(lato_python(d)), "scripts/image_e2e_inference.py",
               "--image_dir", str(in_dir), "--out_dir", str(out_dir),
               "--vert_num", str(vert_num), "--seed", str(seed),
               "--ss_steps", str(int(ctx.param("ss_steps", 25))),
               "--vflow_steps", str(int(ctx.param("vflow_steps", 24))),
               "--cfg_strength", str(float(ctx.param("cfg_strength", 3.0))),
               "--dino_hub_dir", str(d / "ckpt" / "torch_hub")]
        ctx.progress(0.05, "starting LATO.2")
        ctx.log("$ " + " ".join(cmd))
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        proc = subprocess.Popen(cmd, cwd=str(d), env=worker_env(d), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace", creationflags=flags)
        tail: list[str] = []
        steps = (("Image end-to-end", 0.1, "loading models"), ("loaded background", 0.3,
                 "models loaded"), ("vert_num=", 0.35, "generating structure, vertices, topology"),
                 ("done:", 0.85, "mesh generated"))
        assert proc.stdout is not None
        try:
            for raw in proc.stdout:   # text mode turns tqdm's \r redraws into lines
                if ctx.canceled():
                    proc.kill()
                    raise RuntimeError("canceled")
                line = _ANSI.sub("", raw).rstrip()
                if not line or ("%|" in line and "100%" not in line):
                    continue   # a progress-bar redraw: no news for the job log
                tail = (tail + [line])[-40:]
                ctx.log(line)
                for key, frac, label in steps:
                    if key in line:
                        ctx.progress(frac, label)
            code = proc.wait()
        finally:
            proc.stdout.close()
            if proc.poll() is None:
                proc.kill()
        objs = sorted(out_dir.glob("*_pred.obj"))
        objs = [o for o in objs if not o.name.endswith("_coords.obj")]
        if code != 0 or not objs:
            hint = next((t for t in reversed(tail) if "Error" in t or "error" in t), "")
            raise RuntimeError(f"LATO.2 made no mesh (exit {code}). {hint}".strip())

        ctx.progress(0.9, "writing GLB")
        # The OBJ is already Y-up (glTF's up), in [-0.5, 0.5]: no turn needed.
        mesh = trimesh.load(str(objs[0]), force="mesh", process=False)
        # T-Flow predicts WHICH vertices connect, not which way a face points: about half the
        # faces come out inward (measured: 2633 of 3833 shared edges disagree). fix_winding makes
        # each surface agree with itself (32 left, at non-manifold edges); fix_inversion turns
        # each body outward. The material is double-sided for those few and for the holes.
        trimesh.repair.fix_winding(mesh)
        trimesh.repair.fix_inversion(mesh, multibody=True)
        verts, faces = int(len(mesh.vertices)), int(len(mesh.faces))
        shaded = mesh.copy()
        if bool(ctx.param("flat_shading", True)):
            shaded.unmerge_vertices()
        shaded.visual = trimesh.visual.TextureVisuals(material=trimesh.visual.material.PBRMaterial(
            name="lato2", baseColorFactor=[200, 200, 205, 255], metallicFactor=0.0,
            roughnessFactor=0.8, doubleSided=True))
        out = ctx.out_path(f"lato2-{ctx.job.id}.glb")
        shaded.export(str(out))

        preview = None
        try:
            from ...render.software_render import render_views
            frames = render_views(out, n=1, size=384)
            ppath = ctx.out_path(f"lato2-{ctx.job.id}.preview.png")
            frames[0].save(ppath, "PNG")
            preview = str(ppath)
        except Exception as e:  # a preview is a nicety, the model is the result
            ctx.log(f"preview failed: {e}")

        parent = ctx.input_assets[0].id if ctx.input_assets else None
        return [ctx.make_asset(
            path=out, type=AssetType.model, preview_path=preview, parent_id=parent, seed=seed,
            meta={"engine": "lato2", "vert_num_target": vert_num, "verts": verts,
                  "polys": faces, "flat_shading": bool(ctx.param("flat_shading", True)),
                  "seconds": round(time.time() - t0, 1)},
            license=self.license_note, commercial_ok=True,
            tags=["lato2", "image-to-3d", "low-poly"],
        )]
