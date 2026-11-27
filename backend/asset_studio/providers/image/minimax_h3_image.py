"""Native MiniMax H3 text-to-image and multi-reference editing through local ComfyUI."""
from __future__ import annotations

import math
import time
import uuid

import httpx

from ...models import AssetType, ProviderKind, ProviderParam, StageType
from ...util import is_image
from ..base import Provider
from ..comfy_common import (
    ComfyUnloadMixin, collect_outputs, comfy_available, comfy_base, fetch, new_client_id,
    submit, upload_image,
)

MODEL = "minimax_h3_image_pruned_int8_convrot.safetensors"
ENCODERS = (
    "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
    "qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
)
VAE = "minimax_h3_image_vae_fp16.safetensors"
CANVAS_MULTIPLE = 32  # comfy_extras/nodes_minimax_h3.py:31
ASPECTS = ("1:1", "4:3", "3:4", "16:9", "9:16", "3:2", "2:3")
MEGAPIXELS = ("1", "4", "16")


def dimensions(aspect, megapixels):
    if aspect not in ASPECTS or str(megapixels) not in MEGAPIXELS:
        raise ValueError("Choose a supported aspect ratio and megapixel size.")
    a, b = map(int, aspect.split(":"))
    area = int(megapixels) * 1024 * 1024
    width = math.isqrt(area * a // b) // CANVAS_MULTIPLE * CANVAS_MULTIPLE
    height = math.isqrt(area * b // a) // CANVAS_MULTIPLE * CANVAS_MULTIPLE
    return width, height


def build_graph(prompt, width, height, seed, encoder, images=()):
    graph = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": MODEL, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": encoder, "type": "minimax", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": VAE}},
        "4": {"class_type": "MiniMaxH3ImageConditioning", "inputs": {"clip": ["2", 0], "vae": ["3", 0],
               "prompt": prompt, "width": width, "height": height}},
        "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}},
        "6": {"class_type": "KSampler", "inputs": {"model": ["1", 0], "positive": ["4", 0],
               "negative": ["5", 0], "latent_image": ["4", 1], "seed": seed, "steps": 6, "cfg": 1.0,
               "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
        "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["3", 0]}},
        "8": {"class_type": "SaveImage", "inputs": {"images": ["7", 0], "filename_prefix": "AssetStudio/MiniMaxH3Image"}},
    }
    for index, image in enumerate(images, 1):
        node_id = str(8 + index)
        graph[node_id] = {"class_type": "LoadImage", "inputs": {"image": image}}
        # _io.py:1210 uses finalize_prefix (:1091 joins with "."); execution.py:297
        # calls build_nested_inputs (_io.py:2108) to turn images.image_1 into images["image_1"].
        graph["4"]["inputs"][f"images.image_{index}"] = [node_id, 0]
    return graph


def _model_choices(info, node, field):
    return (info.get(node, {}).get("input", {}).get("required", {}).get(field) or [[]])[0]


def _encoder(info):
    choices = _model_choices(info, "CLIPLoader", "clip_name")
    for encoder in ENCODERS:
        if encoder in choices:
            return encoder
    raise RuntimeError(f"Missing MiniMax H3 Image model file: {ENCODERS[0]}")


def wait_image(http, base, prompt_id, ctx, timeout=1800):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if ctx.canceled():
            # Delete only our queued request; interrupt only if our request owns the sampler.
            http.post(f"{base}/queue", json={"delete": [prompt_id]})
            queue = http.get(f"{base}/queue").json()
            if any(len(row) > 1 and row[1] == prompt_id for row in queue.get("queue_running", [])):
                http.post(f"{base}/interrupt")
            raise RuntimeError("canceled")
        response = http.get(f"{base}/history/{prompt_id}")
        response.raise_for_status()
        entry = response.json().get(prompt_id)
        if entry:
            status = entry.get("status") or {}
            errors = [m[1] for m in (status.get("messages") or [])
                      if len(m) > 1 and m[0] == "execution_error" and isinstance(m[1], dict)]
            if status.get("status_str") == "error" or errors:
                detail = errors[0].get("exception_message") if errors else None
                raise RuntimeError(f"ComfyUI H3 Image generation failed: {detail or 'check the ComfyUI log'}")
            images, _ = collect_outputs(entry)
            if any(ref["type"] != "temp" for ref in images):
                return entry
            if status.get("completed"):
                raise RuntimeError("ComfyUI completed without an image output.")
        ctx.progress(0.3, "ComfyUI is generating an image")
        time.sleep(2)
    raise RuntimeError("H3 Image generation timed out after 30 minutes. Check the ComfyUI log.")


class MiniMaxH3ImageProvider(ComfyUnloadMixin, Provider):
    id = "minimax-h3-image"
    name = "MiniMax H3 Image (local ComfyUI)"
    stage = StageType.image2d
    kind = ProviderKind.local
    requires_key = False
    description = (
        "Text-to-image and multi-reference editing in 6 steps through local ComfyUI; "
        "the 20 GB int8 DiT fits whole on a 24 GB card (RTX 3090)."
    )
    license_note = "MiniMax H3 Image Community License; needs written permission above 1M USD annual revenue or for hosted third-party services."
    commercial_ok = None
    cost_hint = "local GPU; no API charge"
    homepage = "https://huggingface.co/Comfy-Org/MiniMax-H3-Image"
    params = [
        ProviderParam(name="prompt", label="Prompt", type="text", default="game asset",
                      description="For edits, image_1 is the picture to edit; refer to up to 4 inputs as <Picture 1>, <Picture 2>, etc."),
        ProviderParam(name="aspect", label="Aspect ratio", type="select", options=list(ASPECTS), default="1:1"),
        ProviderParam(name="megapixels", label="Megapixels", type="select", options=list(MEGAPIXELS), default="4",
                      description="4 MP is the template default. Tuned for ~2048x2048 area; poor at low resolution. 16 MP gives the best quality; on a 24 GB card it runs, but slowly."),
        ProviderParam(name="seed", label="Seed (-1 = random)", type="seed", default=-1),
    ]

    def is_available(self):
        try:
            base = comfy_base()
            ok, reason = comfy_available(base)
            if not ok:
                return ok, reason
            with httpx.Client(timeout=15) as http:
                response = http.get(f"{base}/object_info")
                response.raise_for_status()
                info = response.json()
            if "MiniMaxH3ImageConditioning" not in info:
                return False, "Update ComfyUI to a build with MiniMax-H3-Image support (Nov 2026 or later)."
            for node, field, model in (("UNETLoader", "unet_name", MODEL), ("VAELoader", "vae_name", VAE)):
                if model not in _model_choices(info, node, field):
                    return False, f"Missing MiniMax H3 Image model file: {model}"
            _encoder(info)
            return True, ""
        except Exception as e:
            return False, str(e)

    def run(self, ctx):
        prompt = str(ctx.param("prompt", "game asset")).strip()
        if not prompt:
            raise ValueError("Prompt must not be empty.")
        width, height = dimensions(str(ctx.param("aspect", "1:1")), str(ctx.param("megapixels", "4")))
        try:
            seed = int(ctx.param("seed", -1))
        except (TypeError, ValueError):
            seed = -1
        if seed < 0:
            seed = uuid.uuid4().int % (2**32)
        base = comfy_base(ctx)
        with httpx.Client(timeout=120) as http:
            response = http.get(f"{base}/object_info", timeout=15)
            response.raise_for_status()
            encoder = _encoder(response.json())
            paths = [path for path in ctx.inputs if is_image(path)][:4]
            images = [upload_image(http, base, path) for path in paths]
            graph = build_graph(prompt, width, height, seed, encoder, images)
            ctx.progress(0.1, "Submitting MiniMax H3 Image to ComfyUI")
            prompt_id = submit(http, base, graph, new_client_id())
            ctx.log(f"ComfyUI H3 Image request {prompt_id}; seed={seed}")
            entry = wait_image(http, base, prompt_id, ctx)
            refs, _ = collect_outputs(entry)
            ref = next(ref for ref in refs if ref["type"] != "temp")
            ctx.progress(0.95, "Saving image")
            data = fetch(http, base, ref)
        out = ctx.out_path(f"minimax-h3-image-{seed}.png")
        out.write_bytes(data)
        return [ctx.make_asset(
            path=out, type=AssetType.image, prompt=prompt, seed=seed,
            meta={"engine": "comfyui", "model": "MiniMax-H3-Image", "dit": MODEL, "encoder": encoder,
                  "vae": VAE, "width": width, "height": height, "steps": 6, "cfg": 1.0,
                  "sampler": "euler", "scheduler": "simple", "references": len(images), "server": base},
            license=self.license_note, commercial_ok=self.commercial_ok,
        )]
