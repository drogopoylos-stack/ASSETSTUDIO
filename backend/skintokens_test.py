"""SkinTokens provider: availability, the worker command line, failure and cancel.

The fast tests use a fake worker run by this Python, so they need no GPU.
SKINTOKENS_REAL=1 also rigs the upstream example giraffe with the installed SkinTokens.
"""
import os
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

import trimesh

from asset_studio.models import AssetType, Job, StageType
from asset_studio.providers.base import JobContext
from asset_studio.providers.rig import skintokens
from asset_studio.providers.rig.skintokens import WEIGHTS, SkinTokensProvider, worker_env

FAKE_WORKER = textwrap.dedent('''
    import argparse, os, shutil, sys
    p = argparse.ArgumentParser()
    p.add_argument("--input"); p.add_argument("--output"); p.add_argument("--num_beams")
    p.add_argument("--temperature"); p.add_argument("--use_transfer", action="store_true")
    p.add_argument("--use_skeleton", action="store_true")
    p.add_argument("--use_postprocess", action="store_true")
    a = p.parse_args()
    mode = os.environ.get("FAKE_MODE", "ok")
    print("Loading model: x", flush=True)
    if mode == "fail":
        print("RuntimeError: CUDA out of memory", flush=True); sys.exit(1)
    if mode == "hang":
        import time
        for _ in range(600):
            print("working", flush=True); time.sleep(0.05)
    open(os.environ["FAKE_ARGS"], "w").write(repr(sys.argv[1:]))
    shutil.copy(a.input, a.output)
    print("[OK] Exported: " + a.output, flush=True)
''')


def fake_install(root: Path) -> Path:
    d = root / "SkinTokens"
    d.mkdir()
    (d / "demo.py").write_text("", encoding="utf-8")
    (d / ".venv" / "Scripts").mkdir(parents=True)
    (d / ".venv" / "Scripts" / "python.exe").write_bytes(b"")
    (d / ".venv" / "bin").mkdir(parents=True)
    (d / ".venv" / "bin" / "python").write_bytes(b"")
    for w in WEIGHTS:
        (d / w).parent.mkdir(parents=True, exist_ok=True)
        (d / w).write_bytes(b"x")
    (d / "models" / "Qwen3-0.6B").mkdir(parents=True)
    return d


def context(work: Path, mesh: Path, d: Path, params=None, canceled=lambda: False):
    return JobContext(
        Job(stage=StageType.rig, provider_id="skintokens", params=params or {}),
        [str(mesh)], [], work, {"tools": {"skintokens_dir": str(d)}}, lambda e: None, canceled,
    )


class SkinTokensTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.mesh = self.root / "box.glb"
        trimesh.creation.box().export(str(self.mesh))
        self.work = self.root / "job"
        self.work.mkdir()
        self.worker = self.root / "fake_worker.py"
        self.worker.write_text(FAKE_WORKER, encoding="utf-8")
        self.args_file = self.root / "args.txt"

    def tearDown(self):
        self.tmp.cleanup()

    def run_fake(self, mode="ok", canceled=lambda: False, params=None):
        d = fake_install(self.root)
        with patch.object(skintokens, "skintokens_python", lambda _d: Path(sys.executable)), \
                patch.object(skintokens, "WORKER", self.worker), \
                patch.dict(os.environ, {"FAKE_MODE": mode, "FAKE_ARGS": str(self.args_file)}), \
                patch.object(SkinTokensProvider, "_check", staticmethod(lambda _d: (True, ""))):
            return SkinTokensProvider().run(context(self.work, self.mesh, d, params, canceled))

    def test_not_installed_names_the_installer(self):
        ok, why = SkinTokensProvider._check(self.root / "nowhere")
        self.assertFalse(ok)
        self.assertIn("install_skintokens.py", why)

    def test_missing_weight_is_named(self):
        d = fake_install(self.root)
        (d / WEIGHTS[0]).unlink()
        ok, why = SkinTokensProvider._check(d)
        self.assertFalse(ok)
        self.assertIn("weights", why)

    def test_installed_folder_is_available(self):
        self.assertEqual(SkinTokensProvider._check(fake_install(self.root)), (True, ""))

    def test_env_has_no_proxy_or_pythonpath(self):
        with patch.dict(os.environ, {"https_proxy": "http://x", "PYTHONPATH": "y"}):
            env = worker_env(self.root)
        self.assertNotIn("https_proxy", env)
        self.assertNotIn("PYTHONPATH", env)

    def test_run_returns_a_rigged_model_asset(self):
        a = self.run_fake()[0]
        self.assertEqual(a.type, AssetType.model)
        self.assertTrue(a.path.endswith(".glb") and Path(a.path).exists())
        self.assertEqual(a.meta["engine"], "skintokens")
        self.assertTrue(a.meta["rigged"])
        self.assertIn("rig", a.tags)

    def test_default_flags_keep_the_texture(self):
        self.run_fake()
        args = self.args_file.read_text()
        self.assertIn("--use_transfer", args)
        self.assertNotIn("--use_skeleton", args)
        self.assertIn("'--num_beams', '10'", args)

    def test_flags_follow_the_params(self):
        self.run_fake(params={"use_transfer": False, "use_skeleton": True, "num_beams": 99})
        args = self.args_file.read_text()
        self.assertNotIn("--use_transfer", args)
        self.assertIn("--use_skeleton", args)
        self.assertIn("'--num_beams', '20'", args)      # clamped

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

    def test_registered(self):
        from asset_studio.providers.registry import get_provider
        self.assertIsInstance(get_provider("skintokens"), SkinTokensProvider)

    @unittest.skipUnless(os.environ.get("SKINTOKENS_REAL") == "1",
                         "set SKINTOKENS_REAL=1 for the GPU run")
    def test_real_run_on_the_example_giraffe(self):
        d = skintokens.DEFAULT_DIR
        ok, why = SkinTokensProvider._check(d)
        self.assertTrue(ok, why)
        a = SkinTokensProvider().run(context(self.work, d / "examples" / "giraffe.glb", d,
                                             {"num_beams": 4}))[0]
        print(f"\nreal run: {a.meta}")
        if os.environ.get("SKINTOKENS_KEEP"):
            import shutil
            shutil.copy2(a.path, os.environ["SKINTOKENS_KEEP"])
        self.assertGreater(a.meta["bones"] or 0, 5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
