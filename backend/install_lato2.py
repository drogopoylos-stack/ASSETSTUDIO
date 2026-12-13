"""Install LATO.2 (image -> clean low-poly mesh) for the Studio, natively on Windows.

Usage:  python install_lato2.py [--dir PATH] [--skip-test]

WHY THIS IS NOT THE UPSTREAM setup.sh. Upstream builds a conda env on Linux and compiles
flash-attn, nvdiffrast, CuMesh, FlexGEMM and o_voxel. The image-to-mesh path needs none of the
last four (o_voxel is imported only by the training dataset code), and every package it does need
has a Windows wheel for torch 2.6 + CUDA 12.4:

    spconv-cu124 2.3.8          sparse convolutions
    torch-scatter 2.1.2          (data.pyg.org)
    xformers 0.0.29.post2        sparse attention (ATTN_BACKEND=xformers instead of flash-attn)

Dense attention in the topology flow falls back to PyTorch SDPA by itself when flash-attn is
missing. So no CUDA toolkit and no compiler are needed.

WHAT IT DOES (safe to run again; each step is skipped when already done):
  1. clones LATO.2 at a pinned commit into backend/third_party/LATO.2 (or --dir)
  2. makes a Python 3.12 venv in <dir>/.venv (uv when present, else the py launcher)
  3. installs the packages above + the small pure-Python ones
  4. downloads the LATO.2 weights (Hugging Face 0x4c48/LATO.2) into <dir>/ckpt
  5. runs one example image end to end, which also fetches TRELLIS' sparse-structure stage,
     BiRefNet and DINOv2 into <dir>/ckpt, and proves the install works
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = "https://github.com/LoHhhha/LATO.2.git"
COMMIT = "650b48fb1257c83ec1358f0c9f1d95d5cb9c7468"   # 2026-11-19: image2mesh + v1.0+rl weights
DEFAULT_DIR = Path(__file__).resolve().parent / "third_party" / "LATO.2"
TORCH_INDEX = "https://download.pytorch.org/whl/cu124"
PYG_INDEX = "https://data.pyg.org/whl/torch-2.6.0+cu124.html"
PURE = ["numpy<2.3", "trimesh", "tqdm", "pillow", "huggingface_hub", "plyfile", "easydict",
        "safetensors", "transformers<5", "timm", "kornia", "einops", "psutil", "zstandard",
        "opencv-python-headless", "scipy"]


def say(msg: str) -> None:
    print(f"[lato2] {msg}", flush=True)


def run(cmd: list[str], cwd: Path | None = None, env: dict | None = None) -> None:
    say("$ " + " ".join(str(c) for c in cmd))
    subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, check=True)


def venv_python(d: Path) -> Path:
    return d / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def worker_env(d: Path) -> dict:
    """The environment every LATO.2 run gets (the provider uses the same values)."""
    env = dict(os.environ)
    env.update({
        "ATTN_BACKEND": "xformers", "SPARSE_ATTN_BACKEND": "xformers",
        "SPCONV_ALGO": "native", "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
        "HF_HUB_DISABLE_SYMLINKS_WARNING": "1", "TORCH_HOME": str(d / "ckpt" / "torch"),
    })
    return env


def ensure_repo(d: Path) -> None:
    if not (d / ".git").exists():
        d.parent.mkdir(parents=True, exist_ok=True)
        run(["git", "clone", REPO, d])
    run(["git", "-C", d, "fetch", "--quiet", "origin", COMMIT])
    run(["git", "-C", d, "checkout", "--quiet", COMMIT])


def ensure_venv(d: Path) -> Path:
    py = venv_python(d)
    if py.exists():
        return py
    uv = shutil.which("uv") or str(Path.home() / ".local" / "bin" / "uv.exe")
    if Path(uv).exists():
        run([uv, "venv", "--python", "3.12", "--seed", d / ".venv"])
    else:
        for v in ("3.12", "3.11", "3.10"):
            try:
                run(["py", f"-{v}", "-m", "venv", d / ".venv"])
                break
            except Exception:
                continue
    if not py.exists():
        raise SystemExit("No Python 3.10-3.12 found. Install uv (https://docs.astral.sh/uv/) "
                         "or Python 3.12, then run this again.")
    return py


def pip(py: Path, *args: str) -> None:
    uv = shutil.which("uv") or str(Path.home() / ".local" / "bin" / "uv.exe")
    if Path(uv).exists():
        run([uv, "pip", "install", "--python", py, *args])
    else:
        run([py, "-m", "pip", "install", *args])


def ensure_packages(py: Path) -> None:
    probe = "import torch, spconv.pytorch, torch_scatter, xformers.ops, trimesh, transformers, timm"
    if subprocess.run([str(py), "-c", probe], capture_output=True).returncode == 0:
        say("packages already installed")
        return
    pip(py, "torch==2.6.0", "torchvision==0.21.0", "xformers==0.0.29.post2",
        "--index-url", TORCH_INDEX)
    pip(py, "spconv-cu124==2.3.8")
    pip(py, "torch-scatter==2.1.2", "--find-links", PYG_INDEX, "--no-index")
    # torch from the CUDA index above stays: the plain index only fills in the rest.
    pip(py, *PURE)


def ensure_weights(py: Path, d: Path) -> None:
    need = ["vflow.pt", "vvae.pt", "tflow.pt", "tvae.pt", "voxel_encoder.pt"]
    if all((d / "ckpt" / n).exists() for n in need):
        say("LATO.2 weights already downloaded")
        return
    run([py, "scripts/ckpt_download.py", "--out_dir", d / "ckpt"], cwd=d, env=worker_env(d))


def smoke_test(py: Path, d: Path) -> None:
    out = d / "outputs" / "install_test"
    run([py, "scripts/image_e2e_inference.py", "--image_dir", "assets/example_image",
         "--out_dir", out, "--num_samples", "1", "--vert_num", "1000",
         "--dino_hub_dir", d / "ckpt" / "torch_hub"], cwd=d, env=worker_env(d))
    objs = list(out.glob("*_pred.obj"))
    if not objs:
        raise SystemExit(f"The test run made no mesh. Read the log above. Output folder: {out}")
    say(f"OK - test mesh: {objs[0]}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    ap.add_argument("--skip-test", action="store_true")
    a = ap.parse_args()
    d = a.dir.resolve()
    ensure_repo(d)
    py = ensure_venv(d)
    ensure_packages(py)
    ensure_weights(py, d)
    if not a.skip_test:
        smoke_test(py, d)
    say(f"LATO.2 is ready in {d}. In the Studio: 3D stage -> 'LATO.2 (local image -> low-poly mesh)'.")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as e:
        sys.exit(f"[lato2] step failed (exit {e.returncode}): {' '.join(map(str, e.cmd))}")
