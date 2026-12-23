"""SkinTokens / TokenRig — local automatic rigging (skeleton + skin weights) on this PC's GPU.

SkinTokens (MIT, github.com/VAST-AI-Research/SkinTokens) is the successor of UniRig. One
autoregressive model writes the whole rig of a mesh as one token sequence: the bone hierarchy and
the skin weights. The result is a GLB with an armature and weights, ready for Blender, Unity,
Unreal or three.js.

It runs in its OWN Python environment (torch 2.7 + CUDA 12.8, bpy), made by
``python backend/install_skintokens.py`` in backend/third_party/SkinTokens (or tools.skintokens_dir).
The backend never imports it: each job starts ``backend/skintokens_worker.py`` as a child process,
so its packages cannot clash with the Studio's and its ~14 GB of VRAM is free again the moment the
job ends. The job is kind=local, so the queue runs it one at a time with ComfyUI.
"""
from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path

from ...config import BACKEND_DIR
from ...models import AssetType, ProviderKind, ProviderParam, StageType
from ..base import JobContext, Provider

DEFAULT_DIR = BACKEND_DIR / "third_party" / "SkinTokens"
WORKER = BACKEND_DIR / "skintokens_worker.py"
WEIGHTS = ("experiments/articulation_xl_quantization_256_token_4/grpo_1400.ckpt",
           "experiments/skin_vae_2_10_32768/last.ckpt")
INSTALL_HINT = ("Run  python backend\\install_skintokens.py  "
                "(about 10 GB on disk; no compiler needed; GPU with 14 GB VRAM or more).")
NATIVE_IN = {".glb", ".obj", ".fbx"}
TIMEOUT_S = 1800

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def skintokens_dir(tool_value: str | None = None) -> Path:
    return Path(tool_value).expanduser() if tool_value else DEFAULT_DIR


def skintokens_python(d: Path) -> Path:
    return d / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def worker_env(d: Path) -> dict:
    """Same values as install_skintokens.worker_env."""
    env = dict(os.environ)
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
                "XFORMERS_IGNORE_FLASH_VERSION_CHECK": "1",
                "HF_HUB_DISABLE_SYMLINKS_WARNING": "1", "NO_COLOR": "1"})
    for k in ("PYTHONPATH", "VIRTUAL_ENV", "http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
        env.pop(k, None)
    return env


def _bone_count(glb: Path) -> int | None:
    """Joints of the first skin in a GLB (its JSON chunk), or None when it cannot be read."""
    try:
        import json
        import struct
        head = glb.read_bytes()[:20 + 64 * 1024 * 1024]
        n = struct.unpack("<I", head[12:16])[0]
        skins = json.loads(head[20:20 + n]).get("skins") or []
        return len(skins[0].get("joints", [])) if skins else None
    except Exception:
        return None


class SkinTokensProvider(Provider):
    id = "skintokens"
    name = "SkinTokens (local auto-rigging)"
    stage = StageType.rig
    kind = ProviderKind.local
    requires_key = False
    key_name = None
    cost_hint = "free"
    commercial_ok = True
    description = ("Local auto-rigging on your GPU: one model predicts the skeleton AND the skin "
                   "weights of a mesh and exports a rigged GLB. The successor of UniRig, with "
                   "much cleaner weights. Needs 14 GB VRAM or more; about 1-3 minutes a model.")
    license_note = ("SkinTokens code and weights: MIT. The Qwen3-0.6B config it loads is "
                    "Apache-2.0. Check terms before you ship.")
    homepage = "https://github.com/VAST-AI-Research/SkinTokens"
    params = [
        ProviderParam(name="use_transfer", label="Keep original texture and scale", type="bool",
                      default=True),
        ProviderParam(name="use_skeleton", label="Skin only (the mesh already has a skeleton)",
                      type="bool", default=False),
        ProviderParam(name="use_postprocess", label="Voxel clean-up of the skin weights",
                      type="bool", default=False),
        ProviderParam(name="num_beams", label="Beams (more = better, slower)", type="int",
                      default=10, min=1, max=20, step=1),
        ProviderParam(name="temperature", label="Temperature", type="float",
                      default=1.0, min=0.1, max=2.0, step=0.1),
    ]

    def _dir(self) -> Path:
        from ...config import settings
        return skintokens_dir((settings.get("tools") or {}).get("skintokens_dir") or "")

    @staticmethod
    def _check(d: Path) -> tuple[bool, str]:
        if not (d / "demo.py").exists():
            return False, f"SkinTokens is not installed. {INSTALL_HINT}"
        if not skintokens_python(d).exists():
            return False, f"SkinTokens has no Python environment in {d / '.venv'}. {INSTALL_HINT}"
        missing = [w for w in WEIGHTS if not (d / w).exists()]
        if missing or not (d / "models" / "Qwen3-0.6B").exists():
            return False, f"SkinTokens weights are missing. {INSTALL_HINT}"
        return True, ""

    def is_available(self) -> tuple[bool, str]:
        return self._check(self._dir())

    def run(self, ctx: JobContext) -> list:
        mesh = ctx.first_mesh()
        if not mesh:
            raise RuntimeError("SkinTokens needs an input 3D model (.glb/.obj/.fbx; one character "
                               "or creature).")
        t0 = time.time()
        d = skintokens_dir(ctx.tool("skintokens_dir", "") or "")
        ok, why = self._check(d)
        if not ok:
            raise RuntimeError(why)

        src = Path(mesh).resolve()
        if src.suffix.lower() not in NATIVE_IN:   # gltf, ply, stl ... -> a GLB the model reads
            import trimesh
            conv = ctx.out_path(f"{src.stem}.in.glb")
            trimesh.load(str(src), force="scene").export(str(conv))
            src = conv.resolve()

        stem = re.sub(r"[^A-Za-z0-9_-]+", "_", src.stem)[:40] or "model"
        out = ctx.out_path(f"{stem}.skintokens.glb").resolve()
        cmd = [str(skintokens_python(d)), str(WORKER), "--input", str(src), "--output", str(out),
               "--num_beams", str(max(1, min(20, int(ctx.param("num_beams", 10))))),
               "--temperature", str(float(ctx.param("temperature", 1.0)))]
        for flag in ("use_transfer", "use_skeleton", "use_postprocess"):
            if bool(ctx.param(flag, flag == "use_transfer")):
                cmd.append(f"--{flag}")
        ctx.progress(0.05, "starting SkinTokens")
        ctx.log("$ " + " ".join(cmd))
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        proc = subprocess.Popen(cmd, cwd=str(d), env=worker_env(d), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace", creationflags=flags)
        tail: list[str] = []
        steps = (("Loading model", 0.15, "loading the model"), ("bpy_server is ready", 0.1,
                 "Blender helper ready"), ("it/s", 0.5, "predicting skeleton and skin"),
                 ("[OK] Exported", 0.9, "rig written"))
        assert proc.stdout is not None
        try:
            for raw in proc.stdout:
                if ctx.canceled():
                    proc.kill()
                    raise RuntimeError("canceled")
                if time.time() - t0 > TIMEOUT_S:
                    proc.kill()
                    raise RuntimeError(f"SkinTokens timed out after {TIMEOUT_S} s.")
                line = _ANSI.sub("", raw).rstrip()
                if not line or ("%|" in line and "100%" not in line and "it/s" not in line):
                    continue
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
            try:
                proc.wait(10)   # let Windows free the working folder before the caller cleans up
            except Exception:
                pass
        if code != 0 or not out.exists():
            hint = next((t for t in reversed(tail) if "Error" in t or "error" in t
                         or t.startswith("[worker]")), "")
            raise RuntimeError(f"SkinTokens made no rig (exit {code}). {hint}".strip())

        ctx.progress(0.95, "saving rigged model")
        bones = _bone_count(out)
        parent = ctx.input_assets[0].id if ctx.input_assets else None
        return [ctx.make_asset(
            path=out, type=AssetType.model, name=out.name, parent_id=parent,
            meta={"engine": "skintokens", "rigged": True, "of_model": Path(mesh).name,
                  "bones": bones, "num_beams": int(ctx.param("num_beams", 10)),
                  "seconds": round(time.time() - t0, 1)},
            license=self.license_note, commercial_ok=True,
            tags=["skintokens", "rig", "auto-rig"],
        )]
