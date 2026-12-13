---
name: gemini-image-generation
description: Use when generating or editing images with Google Gemini's API ("Nano Banana" / Nano Banana Pro) — model ids, the generateContent image endpoint, and reference images.
metadata:
  category: backend
  updated: 2026-11-29
  confidence: verified (model ids rotate)
  source: https://ai.google.dev/gemini-api/docs/image-generation
disable-model-invocation: true
---

# Google Gemini Image Generation ("Nano Banana")

Google's image models in the Gemini API, nicknamed **"Nano Banana"** (listed from the API 2026-11-29):
- **`gemini-nano-banana-2.1`** — Nano Banana 2.1 (newest; the Studio's default).
- **`gemini-3.1-flash-image`** — Nano Banana 2 (fast). **`gemini-3.1-flash-lite-image`** — the cheapest.
- **`gemini-3-pro-image`** — Nano Banana **Pro** (highest quality). `nano-banana-pro-preview`,
  `gemini-3-pro-image-preview`, `gemini-3.1-flash-image-preview` are the preview names.
- **`gemini-2.5-flash-image`** — the first Nano Banana. The 2.5 / 2.0 *preview* ids are gone (404).

List what a key can call: `GET https://generativelanguage.googleapis.com/v1beta/models?key=KEY`.

⚠️ **A Free Tier key lists every image model but can call none of them**: the answer is 429 with
`generate_content_free_tier_requests, limit: 0`. That is a billing switch on the key's Google
project, not a busy server — turn on billing in AI Studio. (503 "high demand" IS a busy server.)

In the Studio: provider `nanobanana`, stage `image2d`, `params.model` = any id above
(`POST /api/jobs`, with `owner` so the job shows as your delegated work).

## Endpoint
`POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key=API_KEY`

You MUST request the IMAGE modality, and attach any reference images inline (base64):
```json
{
  "contents": [{ "parts": [
    { "text": "your prompt" },
    { "inline_data": { "mime_type": "image/png", "data": "<base64>" } }
  ]}],
  "generationConfig": { "responseModalities": ["IMAGE", "TEXT"] }
}
```
- **Text → image:** just the `text` part.
- **Edit / references:** append one or more `inline_data` parts (multiple images → blend/condition).

## Read the result (note the camelCase trap)
The image returns inline; the key may be `inline_data` OR `inlineData`:
```python
parts = resp.json()["candidates"][0]["content"]["parts"]
img = next(p for p in parts if p.get("inline_data") or p.get("inlineData"))
png = base64.b64decode((img.get("inline_data") or img["inlineData"])["data"])
```

## Minimal Python
```python
import base64, httpx
url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
parts = [{"text": prompt}] + [
    {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(open(p, "rb").read()).decode()}}
    for p in refs
]
r = httpx.post(url, params={"key": key},
    json={"contents": [{"parts": parts}], "generationConfig": {"responseModalities": ["IMAGE", "TEXT"]}},
    timeout=180)
```
Cost ≈ $0.04/image. Key from Google AI Studio. (Pairs with the `openai-image-generation` skill.)
