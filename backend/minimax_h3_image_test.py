"""MiniMax H3 Image graph and local ComfyUI contract tests, without network or GPU."""
import json
import math
import re
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import httpx

from asset_studio.models import Job, StageType
from asset_studio.providers.base import JobContext
from asset_studio.providers.image.minimax_h3_image import (
    ASPECTS, CANVAS_MULTIPLE, ENCODERS, MEGAPIXELS, MODEL, VAE,
    MiniMaxH3ImageProvider, build_graph, dimensions, wait_image,
)

_REAL_CLIENT = httpx.Client


@contextmanager
def offline(handler):
    transport = httpx.MockTransport(handler)

    def get(url, **kwargs):
        with _REAL_CLIENT(transport=transport) as http:
            return http.get(url, **kwargs)

    with patch("httpx.get", get), patch("httpx.Client", lambda *a, **kw: _REAL_CLIENT(*a, **{**kw, "transport": transport})):
        yield


def context(folder, params=None, inputs=(), canceled=lambda: False):
    return JobContext(
        Job(stage=StageType.image2d, provider_id="minimax-h3-image",
            params=params if params is not None else {"prompt": "A game asset", "seed": 7}),
        list(inputs), [], Path(folder), {"tools": {"comfyui_url": "http://comfy.test"}},
        lambda event: None, canceled,
    )


def object_info(encoders=ENCODERS):
    return {
        "MiniMaxH3ImageConditioning": {},
        "UNETLoader": {"input": {"required": {"unet_name": [[MODEL]]}}},
        "CLIPLoader": {"input": {"required": {"clip_name": [list(encoders)]}}},
        "VAELoader": {"input": {"required": {"vae_name": [[VAE]]}}},
    }


class MiniMaxH3ImageTests(unittest.TestCase):
    def test_text_to_image_graph(self):
        graph = build_graph("A game asset", 2048, 2048, 7, ENCODERS[0])
        nodes = {node["class_type"]: (node_id, node["inputs"]) for node_id, node in graph.items()}
        self.assertEqual(set(nodes), {"UNETLoader", "CLIPLoader", "VAELoader", "MiniMaxH3ImageConditioning",
                                    "ConditioningZeroOut", "KSampler", "VAEDecode", "SaveImage"})
        self.assertEqual(nodes["UNETLoader"][1], {"unet_name": MODEL, "weight_dtype": "default"})
        self.assertEqual(nodes["CLIPLoader"][1], {"clip_name": ENCODERS[0], "type": "minimax", "device": "default"})
        self.assertEqual(nodes["VAELoader"][1]["vae_name"], "minimax_h3_image_vae_fp16.safetensors")
        cond_id, cond = nodes["MiniMaxH3ImageConditioning"]
        self.assertEqual(cond, {"clip": [nodes["CLIPLoader"][0], 0], "vae": [nodes["VAELoader"][0], 0],
                                "prompt": "A game asset", "width": 2048, "height": 2048})
        sampler_id, sampler = nodes["KSampler"]
        self.assertEqual((sampler["steps"], sampler["cfg"], sampler["sampler_name"], sampler["scheduler"],
                          sampler["denoise"], sampler["seed"]), (6, 1.0, "euler", "simple", 1.0, 7))
        self.assertEqual(sampler["model"], [nodes["UNETLoader"][0], 0])
        self.assertEqual(sampler["positive"], [cond_id, 0])
        self.assertEqual(sampler["latent_image"], [cond_id, 1])
        self.assertEqual(sampler["negative"], [nodes["ConditioningZeroOut"][0], 0])
        self.assertEqual(nodes["ConditioningZeroOut"][1]["conditioning"], [cond_id, 0])
        self.assertEqual(nodes["VAEDecode"][1], {"samples": [sampler_id, 0], "vae": [nodes["VAELoader"][0], 0]})
        self.assertEqual(nodes["SaveImage"][1], {"images": [nodes["VAEDecode"][0], 0],
                                                 "filename_prefix": "AssetStudio/MiniMaxH3Image"})

    def test_two_reference_images_use_dotted_autogrow_keys(self):
        graph = build_graph("Edit <Picture 1> using <Picture 2>", 2048, 2048, 7,
                            ENCODERS[0], ("refs/first.png", "refs/second.png"))
        loads = {node_id: node for node_id, node in graph.items() if node["class_type"] == "LoadImage"}
        cond = next(node["inputs"] for node in graph.values() if node["class_type"] == "MiniMaxH3ImageConditioning")
        self.assertEqual(len(loads), 2)
        for index, name in enumerate(("refs/first.png", "refs/second.png"), 1):
            link = cond[f"images.image_{index}"]
            self.assertEqual(link[1], 0)
            self.assertEqual(loads[link[0]]["inputs"]["image"], name)
        self.assertNotIn("images", cond)

    def test_dimensions_round_down_to_canvas_grid(self):
        self.assertEqual(dimensions("1:1", "4"), (2048, 2048))
        self.assertEqual(dimensions("16:9", "4"), (2720, 1536))
        for aspect in ASPECTS:
            a, b = map(int, aspect.split(":"))
            for mp in MEGAPIXELS:
                with self.subTest(aspect=aspect, megapixels=mp):
                    width, height = dimensions(aspect, mp)
                    area = int(mp) * 1024 * 1024
                    self.assertEqual(width % CANVAS_MULTIPLE, 0)
                    self.assertEqual(height % CANVAS_MULTIPLE, 0)
                    self.assertLessEqual(width * height, area)
                    self.assertTrue(0 <= math.sqrt(area * a / b) - width < CANVAS_MULTIPLE)
                    self.assertTrue(0 <= math.sqrt(area * b / a) - height < CANVAS_MULTIPLE)

    def test_canvas_multiple_matches_comfyui_source(self):
        source = Path(__file__).resolve().parent.parent / "data/vendor/ComfyUI/comfy_extras/nodes_minimax_h3.py"
        if not source.is_file():
            self.skipTest("Local ComfyUI source is absent")
        match = re.search(r"^CANVAS_MULTIPLE\s*=\s*(\d+)", source.read_text(encoding="utf-8"), re.MULTILINE)
        self.assertIsNotNone(match)
        self.assertEqual(CANVAS_MULTIPLE, int(match.group(1)))

    def availability(self, info):
        def handle(request):
            if request.url.path == "/system_stats":
                return httpx.Response(200, json={})
            self.assertEqual(request.url.path, "/object_info")
            self.assertEqual(request.extensions["timeout"]["read"], 15)
            return httpx.Response(200, json=info)

        with offline(handle):
            return MiniMaxH3ImageProvider().is_available()

    def test_availability_missing_node_requires_update(self):
        info = object_info()
        del info["MiniMaxH3ImageConditioning"]
        self.assertEqual(self.availability(info),
                         (False, "Update ComfyUI to a build with MiniMax-H3-Image support (Nov 2026 or later)."))

    def test_availability_names_missing_dit_or_image_vae(self):
        for node, field, model in (("UNETLoader", "unet_name", MODEL), ("VAELoader", "vae_name", VAE)):
            with self.subTest(model=model):
                info = object_info()
                info[node]["input"]["required"][field] = [[]]
                self.assertEqual(self.availability(info), (False, f"Missing MiniMax H3 Image model file: {model}"))

    def test_availability_accepts_int8_encoder_fallback(self):
        self.assertEqual(self.availability(object_info((ENCODERS[1],))), (True, ""))

    def test_availability_names_missing_encoder(self):
        self.assertEqual(self.availability(object_info(())),
                         (False, f"Missing MiniMax H3 Image model file: {ENCODERS[0]}"))

    def test_unreachable_comfyui_never_raises(self):
        for failed_path in ("/system_stats", "/object_info"):
            with self.subTest(failed_path=failed_path):
                calls = []

                def handle(request):
                    calls.append(request.url.path)
                    if request.url.path == failed_path:
                        raise httpx.ConnectError("offline", request=request)
                    return httpx.Response(200, json={})

                with offline(handle):
                    ok, reason = MiniMaxH3ImageProvider().is_available()
                self.assertFalse(ok)
                self.assertTrue(reason)
                self.assertEqual(calls, ["/system_stats"] if failed_path == "/system_stats"
                                 else ["/system_stats", "/object_info"])

    def test_run_saves_one_image_and_metadata(self):
        for encoders in (ENCODERS, (ENCODERS[1],)):
            with self.subTest(encoders=encoders):
                submitted = []

                def handle(request):
                    if request.url.path == "/object_info":
                        return httpx.Response(200, json=object_info(encoders))
                    if request.url.path == "/prompt":
                        self.assertEqual(request.method, "POST")
                        submitted.append(json.loads(request.content))
                        return httpx.Response(200, json={"prompt_id": "p"})
                    if request.url.path == "/history/p":
                        return httpx.Response(200, json={"p": {"status": {"completed": True}, "outputs": {
                            "preview": {"images": [{"filename": "preview.png", "type": "temp"}]},
                            "8": {"images": [{"filename": "result.png", "subfolder": "AssetStudio", "type": "output"}]},
                        }}})
                    self.assertEqual(request.url.path, "/view")
                    self.assertEqual(dict(request.url.params), {"filename": "result.png", "subfolder": "AssetStudio", "type": "output"})
                    return httpx.Response(200, content=b"image-bytes")

                with tempfile.TemporaryDirectory() as folder, offline(handle):
                    assets = MiniMaxH3ImageProvider().run(context(folder))
                    self.assertEqual(len(assets), 1)
                    asset = assets[0]
                    self.assertEqual(asset.type.value, "image")
                    self.assertEqual(Path(asset.path).name, "minimax-h3-image-7.png")
                    self.assertEqual(Path(asset.path).read_bytes(), b"image-bytes")
                    self.assertEqual((asset.prompt, asset.seed), ("A game asset", 7))
                    self.assertEqual(asset.meta, {
                        "engine": "comfyui", "model": "MiniMax-H3-Image", "dit": MODEL, "encoder": encoders[0],
                        "vae": VAE, "width": 2048, "height": 2048, "steps": 6, "cfg": 1.0,
                        "sampler": "euler", "scheduler": "simple", "references": 0, "server": "http://comfy.test",
                    })
                    self.assertEqual(asset.license, MiniMaxH3ImageProvider.license_note)
                    self.assertIsNone(asset.commercial_ok)
                self.assertEqual(len(submitted), 1)
                self.assertTrue(submitted[0]["client_id"])
                clip = next(n for n in submitted[0]["prompt"].values() if n["class_type"] == "CLIPLoader")
                self.assertEqual(clip["inputs"]["clip_name"], encoders[0])

    def test_run_uploads_only_first_four_image_inputs_in_order(self):
        uploaded = []
        submitted = []

        def handle(request):
            if request.url.path == "/object_info":
                return httpx.Response(200, json=object_info())
            if request.url.path == "/upload/image":
                index = len(uploaded) + 1
                self.assertIn(f'filename="ref{index}.png"'.encode(), request.content)
                uploaded.append(index)
                return httpx.Response(200, json={"name": f"ref{index}.png", "subfolder": "refs"})
            if request.url.path == "/prompt":
                submitted.append(json.loads(request.content)["prompt"])
                return httpx.Response(200, json={"prompt_id": "p"})
            if request.url.path == "/history/p":
                return httpx.Response(200, json={"p": {"outputs": {"8": {"images": [{"filename": "edit.png"}]}}}})
            self.assertEqual(request.url.path, "/view")
            return httpx.Response(200, content=b"edited-image")

        with tempfile.TemporaryDirectory() as folder, offline(handle):
            paths = [str(Path(folder) / "mesh.glb")]
            for index in range(1, 6):
                path = Path(folder) / f"ref{index}.png"
                path.write_bytes(b"reference-image")
                paths.append(str(path))
            assets = MiniMaxH3ImageProvider().run(context(folder, inputs=paths))
            self.assertEqual(assets[0].meta["references"], 4)
        self.assertEqual(uploaded, [1, 2, 3, 4])
        graph = submitted[0]
        cond = next(n["inputs"] for n in graph.values() if n["class_type"] == "MiniMaxH3ImageConditioning")
        self.assertEqual((cond["width"], cond["height"]), (2048, 2048))
        for index in range(1, 5):
            self.assertEqual(graph[cond[f"images.image_{index}"][0]]["inputs"]["image"], f"refs/ref{index}.png")
        self.assertNotIn("images.image_5", cond)

    def test_run_surfaces_execution_error(self):
        def handle(request):
            if request.url.path == "/object_info":
                return httpx.Response(200, json=object_info())
            if request.url.path == "/prompt":
                return httpx.Response(200, json={"prompt_id": "p"})
            self.assertEqual(request.url.path, "/history/p")
            return httpx.Response(200, json={"p": {"status": {"status_str": "error", "messages": [
                ["execution_error", {"exception_message": "out of memory"}],
            ]}}})

        with tempfile.TemporaryDirectory() as folder, offline(handle):
            with self.assertRaisesRegex(RuntimeError, "out of memory"):
                MiniMaxH3ImageProvider().run(context(folder))

    def test_empty_prompt_is_rejected_before_http(self):
        def handle(request):
            self.fail("An empty prompt must not reach ComfyUI")

        with tempfile.TemporaryDirectory() as folder, offline(handle):
            with self.assertRaises(ValueError):
                MiniMaxH3ImageProvider().run(context(folder, {"prompt": "  "}))

    def test_cancel_deletes_our_prompt_and_interrupts_only_our_running_prompt(self):
        for running in ([], [[0, "someone-else"]], [[0, "p"]]):
            with self.subTest(running=running):
                calls = []

                def handle(request):
                    calls.append((request.method, request.url.path))
                    if request.method == "POST" and request.url.path == "/queue":
                        self.assertEqual(json.loads(request.content), {"delete": ["p"]})
                    return httpx.Response(200, json={"queue_running": running})

                with tempfile.TemporaryDirectory() as folder, offline(handle), httpx.Client() as http:
                    with self.assertRaisesRegex(RuntimeError, "canceled"):
                        wait_image(http, "http://comfy.test", "p", context(folder, canceled=lambda: True))
                expected = [("POST", "/queue"), ("GET", "/queue")]
                self.assertEqual(calls, expected + ([("POST", "/interrupt")] if running == [[0, "p"]] else []))

    def test_completed_without_saved_image_and_timeout(self):
        def handle(request):
            return httpx.Response(200, json={"p": {"status": {"completed": True}, "outputs": {
                "8": {"images": [{"filename": "preview.png", "type": "temp"}]},
            }}})

        with tempfile.TemporaryDirectory() as folder, offline(handle), httpx.Client() as http:
            with self.assertRaisesRegex(RuntimeError, "without an image output"):
                wait_image(http, "http://comfy.test", "p", context(folder))
            with self.assertRaisesRegex(RuntimeError, "timed out"):
                wait_image(http, "http://comfy.test", "p", context(folder), timeout=0)

    def test_provider_hands_comfyui_memory_back(self):
        bodies = []

        def handle(request):
            if request.url.path == "/system_stats":
                return httpx.Response(200, json={"devices": [{"vram_total": 16_000_000_000, "vram_free": 1_000_000_000}]})
            if request.url.path == "/queue":
                return httpx.Response(200, json={"queue_running": []})
            self.assertEqual((request.method, request.url.path), ("POST", "/free"))
            bodies.append(json.loads(request.content))
            return httpx.Response(200, json={})

        with offline(handle):
            MiniMaxH3ImageProvider().unload()
        self.assertEqual(bodies, [{"unload_models": True, "free_memory": True}])


if __name__ == "__main__":
    unittest.main()
