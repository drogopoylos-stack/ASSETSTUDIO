"""nanobanana — Google Gemini image models, "Nano Banana" (text-to-image + image editing).

Calls the Gemini ``generateContent`` endpoint with ``responseModalities`` set to
``["IMAGE","TEXT"]`` so the model returns an inline PNG. When an input image is
provided it is attached as inline base64 data, turning the call into an image
edit ("nano-banana" style). Requires a Google AI Studio key stored under the
``gemini`` keychain id.
"""
from __future__ import annotations

from ...models import AssetType, ProviderKind, ProviderParam, StageType
from ..base import JobContext, Provider

# The 2.5 preview ids the old list led with are gone from the Gemini API (listed 2026-11-29).
_DEFAULT_MODEL = "gemini-nano-banana-2.1"
_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class NanoBananaProvider(Provider):
    id = "nanobanana"
    name = "Nano Banana (Google Gemini Image)"
    stage = StageType.image2d
    kind = ProviderKind.api
    requires_key = True
    key_name = "gemini"
    description = (
        "Google Gemini image generation/editing (Nano Banana 2.1, 2, Pro). Text-to-image, or "
        "edit an input image by passing one as the job input."
    )
    license_note = "Google Gemini image output — review Google's usage terms before monetizing."
    commercial_ok = None
    cost_hint = "~$0.04/img"
    homepage = "https://ai.google.dev/gemini-api/docs/image-generation"
    params = [
        ProviderParam(name="prompt", label="Prompt", type="text", default=""),
        ProviderParam(
            name="model", label="Model", type="select",
            options=[
                "gemini-nano-banana-2.1",
                "gemini-3.1-flash-image",
                "gemini-3.1-flash-lite-image",
                "gemini-3-pro-image",
                "nano-banana-pro-preview",
                "gemini-3.1-flash-image-preview",
                "gemini-3-pro-image-preview",
                "gemini-2.5-flash-image",
            ],
            default=_DEFAULT_MODEL,
            description="gemini-nano-banana-2.1 = Nano Banana 2.1 (newest) · "
                        "gemini-3.1-flash-image = Nano Banana 2 · "
                        "gemini-3.1-flash-lite-image = Nano Banana 2 Lite (cheapest) · "
                        "gemini-3-pro-image = Nano Banana Pro · "
                        "gemini-2.5-flash-image = the first Nano Banana. Any other model id the "
                        "key lists can be sent too. Image models need billing on the key's "
                        "Google project: the Free Tier allows 0 images.",
        ),
    ]

    def is_available(self) -> tuple[bool, str]:
        return super().is_available()

    def run(self, ctx: JobContext) -> list:
        import base64

        import httpx

        from ... import keychain

        key = keychain.get_key(self.key_name)
        if not key:
            raise RuntimeError("Add the Gemini API key in Settings → Providers.")

        prompt = str(ctx.param("prompt", ""))
        model = str(ctx.param("model", _DEFAULT_MODEL) or _DEFAULT_MODEL).strip()

        from ...util import is_image
        parts: list[dict] = [{"text": prompt}]
        imgs = [p for p in ctx.inputs if is_image(p)][:6]
        for src in imgs:
            ctx.log(f"reference image: {src}")
            img_b64 = base64.b64encode(open(src, "rb").read()).decode()
            parts.append({"inline_data": {"mime_type": "image/png", "data": img_b64}})

        body = {
            "contents": [{"parts": parts}],
            "generationConfig": {"responseModalities": ["IMAGE", "TEXT"]},
        }

        ctx.progress(0.2, "calling Gemini")
        url = _ENDPOINT.format(model=model)
        with httpx.Client(timeout=180) as client:
            resp = client.post(url, params={"key": key}, json=body)
        if resp.status_code != 200:
            # A Free Tier key lists every image model but may call none: Google answers 429 with
            # "free_tier ... limit: 0", which reads like a busy server rather than a billing switch.
            if resp.status_code == 429 and "free_tier" in resp.text and "limit: 0" in resp.text:
                raise RuntimeError(
                    f"Gemini says {model} is not on the Free Tier (limit 0). Turn on billing for "
                    "the key's project at https://aistudio.google.com/apikey, then try again.")
            raise RuntimeError(f"Gemini API error {resp.status_code}: {resp.text}")
        payload = resp.json()

        ctx.progress(0.7, "decoding image")
        candidates = payload.get("candidates") or []
        resp_parts = (candidates[0].get("content", {}).get("parts", []) if candidates else [])
        img_part = next(
            (p for p in resp_parts if (p.get("inline_data") or p.get("inlineData"))),
            None,
        )
        if img_part is None:
            raise RuntimeError(f"Gemini returned no image: {resp.text}")
        data = (img_part.get("inline_data") or img_part.get("inlineData"))["data"]

        out = ctx.out_path(f"{self.id}-{ctx.job.id}.png")
        out.write_bytes(base64.b64decode(data))
        ctx.add_cost(0.04)

        ctx.progress(0.95, "saving asset")
        return [
            ctx.make_asset(
                path=out, type=AssetType.image, prompt=prompt,
                meta={"engine": "gemini", "model": model, "edited": bool(imgs), "refs": len(imgs)},
                license=self.license_note, commercial_ok=self.commercial_ok,
            )
        ]
