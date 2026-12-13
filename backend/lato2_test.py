"""LATO.2 provider: availability, the child-process contract, Z-up -> Y-up, failure and cancel.

The fast tests use a fake LATO.2 folder whose script writes a known OBJ, run by this Python, so
they need no GPU. LATO2_REAL=1 also runs the installed LATO.2 on its own example image.
"""
import os
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

import trimesh
from PIL import Image

from asset_studio.models import AssetType, Job, StageType
from asset_studio.providers.base import JobContext
from asset_studio.providers.threed import lato2
from asset_studio.providers.threed.lato2 import WEIGHTS, Lato2Provider, worker_env

FAKE_SCRIPT = textwrap.dedent('''
    import argparse, os, sys
    p = argparse.ArgumentParser()
    p.add_argument("--image_dir"); p.add_argument("--out_dir"); p.add_argument("--vert_num")
    p.add_argument("--seed"); p.add_argument("--ss_steps"); p.add_argument("--vflow_steps")
    p.add_argument("--cfg_strength"); p.add_argument("--dino_hub_dir")
    a = p.parse_args()
    mode = os.environ.get("FAKE_MODE", "ok")
    print("Image end-to-end inference starting...", flush=True)
    if mode == "fail":
        print("RuntimeError: CUDA out of memory", flush=True); sys.exit(1)
    if mode == "hang":
        import time
        for _ in range(600):
            print("working", flush=True); time.sleep(0.05)
    assert os.environ.get("ATTN_BACKEND") == "xformers"
    name = os.path.splitext(os.listdir(a.image_dir)[0])[0]
    # a tetrahedron, tallest along +Y, with faces wound both ways (as T-Flow gives them)
    obj = "v 0 0 0\\nv 0.5 0 0\\nv 0 0 0.5\\nv 0 0.7 0\\nf 1 2 3\\nf 1 3 4\\nf 1 4 2\\nf 2 4 3\\n"
    open(os.path.join(a.out_dir, name + "_pred.obj"), "w").write(obj)
    open(os.path.join(a.out_dir, name + "_pred_coords.obj"), "w").write(obj)
    print(f"done: 1 ok, 0 without topology, 0 failed in 1s -> {a.out_dir}", flush=True)
''')


def fake_lato(root: Path) -> Path:
    d = root / "LATO.2"
    (d / "scripts").mkdir(parents=True)
    (d / "scripts" / "image_e2e_inference.py").write_text(FAKE_SCRIPT, encoding="utf-8")
    (d / ".venv" / "Scripts").mkdir(parents=True)
    (d / ".venv" / "Scripts" / "python.exe").write_bytes(b"")
    (d / ".venv" / "bin").mkdir(parents=True)
    (d / ".venv" / "bin" / "python").write_bytes(b"")
    (d / "ckpt").mkdir()
    for w in WEIGHTS:
        (d / "ckpt" / w).write_bytes(b"x")
    return d


def context(work: Path, image: Path, lato_dir: Path, params=None, canceled=lambda: False):
    return JobContext(
        Job(stage=StageType.gen3d, provider_id="lato2", params=params or {"vert_num": 800}),
        [str(image)], [], work, {"tools": {"lato2_dir": str(lato_dir)}}, lambda e: None, canceled,
    )


class Lato2Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.image = self.root / "crate.png"
        Image.new("RGB", (64, 64), (180, 120, 60)).save(self.image)
        self.work = self.root / "job"
        self.work.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def run_fake(self, mode="ok", canceled=lambda: False, params=None):
        d = fake_lato(self.root)
        with patch.object(lato2, "lato_python", lambda _d: Path(sys.executable)), \
                patch.dict(os.environ, {"FAKE_MODE": mode}), \
                patch.object(Lato2Provider, "_check", staticmethod(lambda _d: (True, ""))):
            return Lato2Provider().run(context(self.work, self.image, d, params, canceled))

    def test_not_installed_names_the_installer(self):
        ok, why = Lato2Provider._check(self.root / "nowhere")
        self.assertFalse(ok)
        self.assertIn("install_lato2.py", why)

    def test_missing_weight_is_named(self):
        d = fake_lato(self.root)
        (d / "ckpt" / "tflow.pt").unlink()
        ok, why = Lato2Provider._check(d)
        self.assertFalse(ok)
        self.assertIn("tflow.pt", why)

    def test_installed_folder_is_available(self):
        self.assertEqual(Lato2Provider._check(fake_lato(self.root)), (True, ""))

    def test_env_uses_xformers_not_flash_attn(self):
        env = worker_env(self.root)
        self.assertEqual(env["ATTN_BACKEND"], "xformers")
        self.assertEqual(env["SPARSE_ATTN_BACKEND"], "xformers")
        self.assertNotIn("PYTHONPATH", env)

    def test_run_returns_a_y_up_model_with_counts(self):
        assets = self.run_fake()
        self.assertEqual(len(assets), 1)
        a = assets[0]
        self.assertEqual(a.type, AssetType.model)
        self.assertTrue(a.path.endswith(".glb") and Path(a.path).exists())
        self.assertEqual(a.meta["engine"], "lato2")
        self.assertEqual((a.meta["verts"], a.meta["polys"]), (4, 4))
        self.assertEqual(a.meta["vert_num_target"], 800)
        self.assertIn("low-poly", a.tags)
        mesh = trimesh.load(a.path, force="mesh")
        # the OBJ is already Y-up: its tallest point (0, 0.7, 0) stays on +Y
        self.assertAlmostEqual(float(mesh.bounds[1][1]), 0.7, places=4)
        self.assertAlmostEqual(float(mesh.bounds[1][2]), 0.5, places=4)

    def test_faces_are_rewound_outward_and_double_sided(self):
        a = self.run_fake(params={"vert_num": 800, "flat_shading": False})[0]
        mesh = trimesh.load(a.path, force="mesh")
        self.assertTrue(mesh.is_winding_consistent)
        self.assertGreater(float(mesh.volume), 0)          # outward, not inside out
        self.assertTrue(mesh.visual.material.doubleSided)

    def test_flat_shading_off_keeps_shared_vertices(self):
        a = self.run_fake(params={"vert_num": 800, "flat_shading": False})[0]
        self.assertEqual(len(trimesh.load(a.path, force="mesh").vertices), 4)

    def test_vertex_count_is_clamped(self):
        a = self.run_fake(params={"vert_num": 99999})[0]
        self.assertEqual(a.meta["vert_num_target"], 5000)

    def test_failure_reports_the_error_line(self):
        with self.assertRaises(RuntimeError) as cm:
            self.run_fake(mode="fail")
        self.assertIn("out of memory", str(cm.exception))

    def test_cancel_kills_the_child(self):
        calls = {"n": 0}

        def canceled():
            calls["n"] += 1
            return calls["n"] > 3
        with self.assertRaises(RuntimeError) as cm:
            self.run_fake(mode="hang", canceled=canceled)
        self.assertIn("canceled", str(cm.exception))

    def test_registered_and_listed(self):
        from asset_studio.providers.comfy_common import CATALOG
        from asset_studio.providers.registry import get_provider
        self.assertIsInstance(get_provider("lato2"), Lato2Provider)
        self.assertTrue(any(c["id"] == "lato2" for c in CATALOG))

    @unittest.skipUnless(os.environ.get("LATO2_REAL") == "1", "set LATO2_REAL=1 for the GPU run")
    def test_real_run_on_the_example_image(self):
        d = lato2.DEFAULT_DIR
        ok, why = Lato2Provider._check(d)
        self.assertTrue(ok, why)
        image = sorted((d / "assets" / "example_image").iterdir())[0]
        a = Lato2Provider().run(context(self.work, image, d, {"vert_num": 1500}))[0]
        print(f"\nreal run: {a.meta}")
        if os.environ.get("LATO2_KEEP"):   # a folder to keep the GLB and preview in, to look at
            import shutil
            for f in (a.path, a.preview_path):
                if f:
                    shutil.copy2(f, os.environ["LATO2_KEEP"])
        self.assertGreater(a.meta["polys"], 100)


if __name__ == "__main__":
    unittest.main(verbosity=2)
