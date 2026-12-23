"""Run SkinTokens (TokenRig) on one mesh. Started by the Studio inside the SkinTokens venv.

    <skintokens>/.venv/Scripts/python.exe skintokens_worker.py --input a.glb --output rig.glb
        [--top_k 5 --top_p 0.95 --temperature 1.0 --repetition_penalty 2.0 --num_beams 10]
        [--use_skeleton] [--use_transfer] [--use_postprocess]
    (current folder = the SkinTokens checkout)

It does what ``demo.py --input ... --output ...`` does, with one change that matters for safety:
upstream starts its Blender helper (bpy_server.py) on ``0.0.0.0``, and that helper reads pickled
objects from every request. This worker starts the same helper on 127.0.0.1 only, so no other PC
on the network can reach it. The helper port stays 59876 because the data loader has it built in.
"""
from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

LAUNCH_BPY = (
    "import bottle\n"
    "_run = bottle.run\n"
    "bottle.run = lambda *a, **k: _run(*a, **{**k, 'host': '127.0.0.1'})\n"
    "from src.server.bpy_server import run\n"
    "run()\n"
)


def port_free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--top_k", type=int, default=5)
    ap.add_argument("--top_p", type=float, default=0.95)
    ap.add_argument("--temperature", type=float, default=1.0)
    ap.add_argument("--repetition_penalty", type=float, default=2.0)
    ap.add_argument("--num_beams", type=int, default=10)
    ap.add_argument("--use_skeleton", action="store_true")
    ap.add_argument("--use_transfer", action="store_true")
    ap.add_argument("--use_postprocess", action="store_true")
    ap.add_argument("--model_ckpt", default=None)
    ap.add_argument("--hf_path", default=None)
    args = ap.parse_args()

    repo = Path.cwd()
    if not (repo / "demo.py").exists():
        print("[worker] run this from the SkinTokens folder", flush=True)
        return 2
    sys.path.insert(0, str(repo))
    os.environ.setdefault("XFORMERS_IGNORE_FLASH_VERSION_CHECK", "1")

    from src.server.spec import BPY_PORT
    if not port_free(BPY_PORT):
        print(f"[worker] port {BPY_PORT} is in use (another SkinTokens run?). Try again later.",
              flush=True)
        return 3

    import demo   # upstream demo.py; it only starts things under __main__
    if not args.model_ckpt:
        args.model_ckpt = demo.MODEL_CKPTS[0]

    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    server = subprocess.Popen([sys.executable, "-c", LAUNCH_BPY], cwd=str(repo),
                              creationflags=flags)
    try:
        t0 = time.time()
        while port_free(BPY_PORT):
            if server.poll() is not None or time.time() - t0 > 90:
                print("[worker] the Blender helper did not start", flush=True)
                return 4
            time.sleep(0.5)
        demo.wait_for_bpy_server()
        demo.run_cli(args)
    finally:
        server.terminate()
        try:
            server.wait(10)
        except Exception:
            server.kill()
    out = Path(args.output)
    print(f"[worker] done: {out}" if out.exists() else "[worker] no output file", flush=True)
    return 0 if out.exists() else 1


if __name__ == "__main__":
    sys.exit(main())
