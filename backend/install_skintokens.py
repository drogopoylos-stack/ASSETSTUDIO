"""Install SkinTokens / TokenRig (automatic rigging: skeleton + skin weights) for the Studio.

Usage:  python install_skintokens.py [--dir PATH] [--skip-test]

SkinTokens (MIT, github.com/VAST-AI-Research/SkinTokens) is the successor of UniRig. One model
writes the whole rig of a mesh: a bone hierarchy plus the skin weights. It needs an NVIDIA GPU
with 14 GB or more of VRAM (the RTX 3090 is enough).

WHY THIS IS NOT THE UPSTREAM README. Upstream asks for flash-attn, which has no Windows wheel.
TokenRig only calls ``flash_attn_func(q, k, v)`` (no mask, no causal flag), which is plain
attention. Step 4 below writes a small ``flash_attn`` package into the environment that answers
with PyTorch SDPA. Upstream code stays untouched. No CUDA toolkit and no compiler are needed.

WHAT IT DOES (safe to run again; each step is skipped when already done):
  1. clones SkinTokens at a pinned commit into backend/third_party/SkinTokens (or --dir)
  2. makes a Python 3.11 venv in <dir>/.venv (uv; ``bpy`` needs 3.11)
  3. installs torch 2.7.0 (CUDA 12.8) and the upstream requirements.txt
  4. adds the flash_attn stand-in (SDPA) and switches the Qwen3 backbone from flash_attention_2
     to sdpa (two one-word edits in the checkout)
  5. downloads the TokenRig and FSQ-CVAE weights and the Qwen3-0.6B config (Hugging Face)
  6. rigs the example giraffe end to end, which proves the install works
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = "https://github.com/VAST-AI-Research/SkinTokens.git"
COMMIT = "273b691d35989d71cd17ff2895fdc735097b92d1"   # main, 2026-05-12
DEFAULT_DIR = Path(__file__).resolve().parent / "third_party" / "SkinTokens"
TORCH_INDEX = "https://download.pytorch.org/whl/cu128"
WEIGHTS = ("experiments/articulation_xl_quantization_256_token_4/grpo_1400.ckpt",
           "experiments/skin_vae_2_10_32768/last.ckpt")

SHIM_INIT = '"""Stand-in for flash-attn on Windows (written by install_skintokens.py)."""\n'
SHIM_API = '''"""flash_attn_func with PyTorch SDPA. Same shapes as flash-attn 2: (B, L, H, D) in and out."""
import torch.nn.functional as F


def flash_attn_func(q, k, v, dropout_p=0.0, softmax_scale=None, causal=False, **_ignored):
    q, k, v = (t.permute(0, 2, 1, 3) for t in (q, k, v))        # (B, H, L, D)
    if k.shape[1] != q.shape[1]:                                # grouped-query attention
        rep = q.shape[1] // k.shape[1]
        k, v = k.repeat_interleave(rep, dim=1), v.repeat_interleave(rep, dim=1)
    out = F.scaled_dot_product_attention(q, k, v, dropout_p=dropout_p, is_causal=causal,
                                         scale=softmax_scale)
    return out.permute(0, 2, 1, 3)
'''


def say(msg: str) -> None:
    print(f"[skintokens] {msg}", flush=True)


def run(cmd: list, cwd: Path | None = None, env: dict | None = None) -> None:
    say("$ " + " ".join(str(c) for c in cmd))
    subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, check=True)


def venv_python(d: Path) -> Path:
    return d / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def worker_env(d: Path) -> dict:
    """The environment every SkinTokens run gets (the provider uses the same values)."""
    env = dict(os.environ)
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
                "XFORMERS_IGNORE_FLASH_VERSION_CHECK": "1",
                "HF_HUB_DISABLE_SYMLINKS_WARNING": "1", "NO_COLOR": "1"})
    for k in ("PYTHONPATH", "VIRTUAL_ENV", "http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
        env.pop(k, None)     # upstream: "make sure the proxy variables are unset"
    return env


def uv_path() -> str | None:
    uv = shutil.which("uv") or str(Path.home() / ".local" / "bin" / "uv.exe")
    return uv if Path(uv).exists() else None


def ensure_repo(d: Path) -> None:
    if not (d / ".git").exists():
        d.parent.mkdir(parents=True, exist_ok=True)
        run(["git", "clone", "--depth", "1", REPO, d])
    run(["git", "-C", d, "fetch", "--quiet", "--depth", "1", "origin", COMMIT])
    run(["git", "-C", d, "checkout", "--quiet", COMMIT])


# Upstream asks transformers for "flash_attention_2" on the Qwen3 backbone. Without flash-attn that
# fails, and PyTorch SDPA gives the same result. Two one-word edits, made after every checkout.
PATCHES = (
    ("src/model/tokenrig.py", 'attn_implementation="flash_attention_2"',
     'attn_implementation="sdpa"'),
    ("src/server/spec.py", '_attn_implementation="flash_attention_2"',
     '_attn_implementation="sdpa"'),
)


def ensure_patches(d: Path) -> None:
    for rel, old, new in PATCHES:
        f = d / rel
        text = f.read_text(encoding="utf-8")
        if old in text:
            f.write_text(text.replace(old, new), encoding="utf-8", newline="")
            say(f"patched {rel}: flash_attention_2 -> sdpa")


def ensure_venv(d: Path) -> Path:
    py = venv_python(d)
    if py.exists():
        return py
    uv = uv_path()
    if uv:
        run([uv, "venv", "--python", "3.11", "--seed", d / ".venv"])
    else:
        try:
            run(["py", "-3.11", "-m", "venv", d / ".venv"])
        except Exception:
            pass
    if not py.exists():
        raise SystemExit("No Python 3.11 found. Install uv (https://docs.astral.sh/uv/) "
                         "or Python 3.11, then run this again.")
    return py


def pip(py: Path, *args: str) -> None:
    uv = uv_path()
    if uv:
        run([uv, "pip", "install", "--python", py, *args])
    else:
        run([py, "-m", "pip", "install", *args])


def ensure_packages(py: Path, d: Path) -> None:
    probe = "import torch, bpy, open3d, trimesh, scipy, transformers, lightning, gradio, bottle, tornado"
    if subprocess.run([str(py), "-c", probe], capture_output=True,
                      env=worker_env(d)).returncode == 0:
        say("packages already installed")
        return
    pip(py, "torch==2.7.0", "torchvision==0.22.0", "--index-url", TORCH_INDEX)
    # torch from the CUDA index stays: the plain index only fills in the rest.
    # scipy and requests are imported by upstream but missing from its requirements.txt.
    # diffusers 0.35.x: later releases removed models.normalization.LayerNorm, which it imports.
    pip(py, "-r", d / "requirements.txt", "scipy", "requests", "diffusers==0.35.2")


def ensure_shim(py: Path) -> None:
    out = subprocess.run([str(py), "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])"],
                         capture_output=True, text=True, check=True)
    pkg = Path(out.stdout.strip()) / "flash_attn"
    probe = subprocess.run([str(py), "-c", "import flash_attn.flash_attn_interface"],
                           capture_output=True)
    if probe.returncode == 0:
        say("flash_attn is available")
        return
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text(SHIM_INIT, encoding="utf-8")
    (pkg / "flash_attn_interface.py").write_text(SHIM_API, encoding="utf-8")
    say(f"wrote the flash_attn stand-in (SDPA) to {pkg}")


def ensure_weights(py: Path, d: Path) -> None:
    if all((d / w).exists() for w in WEIGHTS) and (d / "models" / "Qwen3-0.6B").exists():
        say("SkinTokens weights already downloaded")
        return
    run([py, "download.py", "--model"], cwd=d, env=worker_env(d))


def smoke_test(py: Path, d: Path) -> None:
    out = d / "outputs" / "install_test" / "giraffe.glb"
    out.parent.mkdir(parents=True, exist_ok=True)
    worker = Path(__file__).resolve().parent / "skintokens_worker.py"
    run([py, worker, "--input", d / "examples" / "giraffe.glb", "--output", out],
        cwd=d, env=worker_env(d))
    if not out.exists():
        raise SystemExit(f"The test run made no rig. Read the log above. Output folder: {out.parent}")
    say(f"OK - test rig: {out}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    ap.add_argument("--skip-test", action="store_true")
    a = ap.parse_args()
    d = a.dir.resolve()
    ensure_repo(d)
    ensure_patches(d)
    py = ensure_venv(d)
    ensure_packages(py, d)
    ensure_shim(py)
    ensure_weights(py, d)
    if not a.skip_test:
        smoke_test(py, d)
    say(f"SkinTokens is ready in {d}. In the Studio: Rig stage -> 'SkinTokens (TokenRig)'.")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as e:
        sys.exit(f"[skintokens] step failed (exit {e.returncode}): {' '.join(map(str, e.cmd))}")
