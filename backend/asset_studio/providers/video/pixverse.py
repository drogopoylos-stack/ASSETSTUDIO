"""PixVerse video through the PixVerse Platform API (platform.pixverse.ai); the key stays on the backend.

Mode follows the inputs: no image = text-to-video, one image = image-to-video, two images =
first-and-last-frame. API reference: https://docs.platform.pixverse.ai/llms.txt
"""
from __future__ import annotations

import mimetypes
import random
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

import httpx

from ... import keychain
from ...models import ProviderKind, ProviderParam, StageType
from ..base import Provider, is_image
from .common import save_video_asset

BASE = "https://app-api.pixverse.ai"
MODELS = ["v6", "v6-max", "c1", "v5.6", "v5.5", "v5"]
QUALITIES = ["360p", "540p", "720p", "1080p"]
RATIOS = ["16:9", "9:16", "1:1", "4:3", "3:4", "2:3", "3:2", "21:9"]
TRANSITION_MODELS = {"c1", "v6", "v5.6", "v5"}
MULTI_CLIP_MODELS = {"v6", "v5.5"}
AUDIO_MODELS = {"v6", "v6-max", "c1", "v5.6", "v5.5"}
# Per-second Credit rates from "PixVerse API Pricing" (225 Credits = USD 1): (audio off, audio on).
PER_SECOND = {
    "v6": {"360p": (5, 7), "540p": (7, 9), "720p": (9, 12), "1080p": (18, 23)},
    "v6-max": {"360p": (6, 9), "540p": (9, 11), "720p": (11, 15), "1080p": (22, 28)},
    "c1": {"360p": (6, 8), "540p": (8, 10), "720p": (10, 13), "1080p": (19, 24)},
}
CREDITS_PER_USD = 225
STATUS_DONE, STATUS_RUNNING, STATUS_MODERATED, STATUS_FAILED = 1, 5, 7, 8


def allowed_durations(model):
    if model in ("v6", "v6-max", "c1"):
        return list(range(1, 16))
    if model in ("v5.5", "v5.6"):
        return [5, 8, 10]
    return [5, 8]


def estimate_credits(model, quality, duration, audio):
    rates = PER_SECOND.get(model, {}).get(quality)
    return rates[1 if audio else 0] * duration if rates else None


def api_error(body, what):
    err = body.get("Error") or {}
    allowed = (err.get("Param") or {}).get("AllowedValues")
    detail = err.get("Message") or body.get("ErrMsg") or "unknown error"
    extra = f" Allowed values: {', '.join(map(str, allowed))}." if allowed else ""
    return RuntimeError(f"PixVerse {what} failed (ErrCode {body.get('ErrCode')}): {detail}{extra}")


class PixVerseProvider(Provider):
    id = "pixverse"
    name = "PixVerse (cloud API)"
    stage = StageType.video
    kind = ProviderKind.api
    requires_key = True
    key_name = "pixverse"
    description = ("PixVerse V6 / C1 / V5.x video. No input image = text-to-video; one image = image-to-video; "
                   "two images = first and last frame. Uses PixVerse API Credits.")
    license_note = "PixVerse API terms apply (platform.pixverse.ai). API Credits are separate from the consumer-app plan."
    cost_hint = "paid API Credits; v6 720p = 9 Credits/s (12 with audio); 225 Credits = USD 1"
    homepage = "https://docs.platform.pixverse.ai/"
    params = [
        ProviderParam(name="prompt", label="Scene / motion prompt", type="text", default="", group="Prompt"),
        ProviderParam(name="model", label="Model", type="select", options=MODELS, default="v6", group="Video",
                      description="v6 / v6-max / c1: 1-15 s. v5.5 / v5.6: 5, 8 or 10 s. v5: 5 or 8 s. "
                                  "First-and-last-frame supports c1, v6, v5.6 and v5."),
        ProviderParam(name="duration", label="Duration (seconds)", type="int", default=5, min=1, max=15, group="Video"),
        ProviderParam(name="quality", label="Quality", type="select", options=QUALITIES, default="720p", group="Video"),
        ProviderParam(name="aspect_ratio", label="Aspect ratio (text-to-video only)", type="select", options=RATIOS,
                      default="16:9", group="Video",
                      description="With an input image, the video follows the image's shape."),
        ProviderParam(name="audio", label="Generate audio", type="bool", default=False, group="Video",
                      description="Native audio on v6, v6-max, c1, v5.6 and v5.5. Costs more Credits."),
        ProviderParam(name="multi_clip", label="Multi-shot (v6 / v5.5)", type="bool", default=False, group="Video",
                      description="Several connected shots in one clip. Not for first-and-last-frame."),
        ProviderParam(name="seed", label="Seed (-1 = random)", type="seed", default=-1, group="Video"),
    ]

    def run(self, ctx):
        key = keychain.get_key(self.key_name)
        if not key:
            raise RuntimeError("Add your PixVerse API key in Settings > API keys to use PixVerse.")
        prompt = str(ctx.param("prompt", "")).strip()
        if not prompt:
            raise ValueError("Write a video prompt before clicking Generate.")
        model = str(ctx.param("model", "v6"))
        quality = str(ctx.param("quality", "720p"))
        ratio = str(ctx.param("aspect_ratio", "16:9"))
        duration = int(ctx.param("duration", 5))
        audio = bool(ctx.param("audio", False))
        multi = bool(ctx.param("multi_clip", False))
        seed = int(ctx.param("seed", -1))
        if model not in MODELS or quality not in QUALITIES or ratio not in RATIOS:
            raise ValueError("Choose a supported model, quality and aspect ratio.")
        if duration not in allowed_durations(model):
            raise ValueError(f"PixVerse {model} supports these durations: "
                             f"{', '.join(map(str, allowed_durations(model)))} s.")
        if seed == -1:
            seed = random.randrange(2**31)
        if not 0 <= seed < 2**31:
            raise ValueError("Seed must be -1 (random) or a nonnegative 32-bit integer.")
        images = [p for p in ctx.inputs if is_image(p)][:2]
        mode = ("transition" if len(images) == 2 else "image") if images else "text"
        if mode == "transition" and model not in TRANSITION_MODELS:
            raise ValueError("First-and-last-frame needs model c1, v6, v5.6 or v5.")
        if multi and (model not in MULTI_CLIP_MODELS or mode == "transition"):
            raise ValueError("Multi-shot works only with v6 or v5.5, and not with first-and-last-frame.")

        payload = {"model": model, "prompt": prompt, "duration": duration, "quality": quality, "seed": seed}
        if audio and model in AUDIO_MODELS:
            payload["generate_audio_switch"] = True
        if multi:
            payload["generate_multi_clip_switch"] = True

        with httpx.Client(timeout=120) as http:
            def call(method, path, what, **kw):
                # A new trace id per request, as the API asks; it is logged for support tickets.
                trace = str(uuid.uuid4())
                headers = {"API-KEY": key, "Ai-trace-id": trace}
                response = http.request(method, BASE + path, headers=headers, **kw)
                try:
                    body = response.json()
                except ValueError:
                    response.raise_for_status()
                    raise RuntimeError(f"PixVerse {what} returned no JSON (HTTP {response.status_code}).")
                if body.get("ErrCode") != 0:
                    ctx.log(f"PixVerse {what} trace id {trace}")
                    raise api_error(body, what)
                return body.get("Resp") or {}, trace

            def upload(path):
                path = Path(path)
                if path.stat().st_size >= 20 * 1024 * 1024:
                    raise ValueError("PixVerse input images must be smaller than 20 MB.")
                mime = mimetypes.guess_type(path.name)[0] or "image/png"
                if mime not in ("image/png", "image/jpeg", "image/webp"):
                    raise ValueError("PixVerse accepts PNG, JPEG and WebP input images.")
                with path.open("rb") as fh:
                    resp, _ = call("POST", "/openapi/v2/image/upload", "image upload",
                                   files={"image": (path.name, fh, mime)})
                return int(resp["img_id"])

            if mode == "text":
                payload["aspect_ratio"] = ratio
                path = "/openapi/v2/video/text/generate"
            else:
                ctx.progress(0.05, "Uploading input image(s) to PixVerse")
                ids = [upload(p) for p in images]
                if mode == "image":
                    payload["img_id"] = ids[0]
                    path = "/openapi/v2/video/img/generate"
                else:
                    payload["first_frame_img"], payload["last_frame_img"] = ids
                    path = "/openapi/v2/video/transition/generate"
            if ctx.canceled():
                raise RuntimeError("canceled")
            estimate = estimate_credits(model, quality, duration, audio)
            ctx.progress(0.1, f"Submitting to PixVerse {model} ({mode}-to-video"
                              + (f", about {estimate} Credits)" if estimate else ")"))
            resp, trace = call("POST", path, "generation", json=payload)
            video_id = int(resp["video_id"])
            credits = resp.get("credits")
            if credits is not None:
                ctx.add_cost(float(credits) / CREDITS_PER_USD)
            ctx.log(f"PixVerse video_id {video_id}; trace id {trace}; credits {credits}; seed {seed}")

            deadline = time.monotonic() + 1800
            result = {}
            while time.monotonic() < deadline:
                if ctx.canceled():
                    # The API has no cancel call: the task finishes on PixVerse and its Credits are spent.
                    ctx.log(f"Canceled locally; PixVerse task {video_id} keeps running on the server.")
                    raise RuntimeError("canceled")
                result, _ = call("GET", f"/openapi/v2/video/result/{video_id}", "status check")
                status = result.get("status")
                if status == STATUS_DONE:
                    break
                if status == STATUS_MODERATED:
                    raise RuntimeError("PixVerse content moderation rejected this request. Change the prompt or image.")
                if status == STATUS_FAILED:
                    raise RuntimeError(f"PixVerse generation failed (video_id {video_id}). "
                                       "Failed tasks are normally refunded; check the Billing ledger.")
                ctx.progress(0.5, f"PixVerse is generating the video (video_id {video_id})")
                time.sleep(4)
            else:
                raise RuntimeError(f"PixVerse did not finish in 30 minutes (video_id {video_id}).")

            url = str(result.get("url") or "")
            if urlparse(url).scheme != "https":
                raise RuntimeError("PixVerse returned no downloadable video URL.")
            ctx.progress(0.95, "Downloading video")
            # The API key is never sent to the download host.
            output = http.get(url, follow_redirects=True, timeout=300)
            output.raise_for_status()

        out = ctx.out_path(f"pixverse-{model}-{video_id}.mp4")
        out.write_bytes(output.content)
        return save_video_asset(ctx, out, prompt, seed, {
            "engine": "pixverse", "model": model, "mode": mode, "video_id": video_id,
            "duration": result.get("duration", duration), "quality": quality,
            "width": result.get("outputWidth"), "height": result.get("outputHeight"),
            "aspect_ratio": result.get("aspect_ratio") or (ratio if mode == "text" else None),
            "audio": bool(result.get("has_audio", audio)), "multi_clip": multi,
            "credits": result.get("credits", credits)}, self.license_note)
