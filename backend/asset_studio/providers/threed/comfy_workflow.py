"""Generic ComfyUI 3D provider — runs the new free local image→3D models.

Drives TripoSplat (3D Gaussian splats), Hunyuan3D 2.1, TRELLIS.2, TripoSG, SF3D and
friends through your ComfyUI. The studio doesn't bundle the weights — install the
model's ComfyUI custom node + weights once, export its workflow (Save → API Format),
save it under data/comfy_workflows/<preset>.json, and run it here. The input image,
%seed% and %prompt% are injected wherever you place those tokens, and %faces% and
%texture_size% where a workflow lets them be chosen (the shipped Pixal3D / TRELLIS.2 one does).
"""
from __future__ import annotations

import json
import random
from pathlib import Path

from ...models import AssetType, ProviderKind, ProviderParam, StageType
from ..base import JobContext, Provider
from ..comfy_common import (
    CATALOG_BY_ID, ComfyUnloadMixin, catalog_for, collect_outputs, comfy_available, comfy_base,
    fetch, inject, load_preset_workflow, new_client_id, submit, upload_image, wait,
    WORKFLOWS_DIR,
)

_PRESETS = [c["id"] for c in catalog_for(("3d", "splat"))] + ["custom (paste workflow)"]


class ComfyWorkflow3DProvider(ComfyUnloadMixin, Provider):
    id = "comfyui-3d"
    name = "ComfyUI 3D (TripoSplat / Hunyuan3D / TRELLIS / TripoSG…)"
    stage = StageType.gen3d
    kind = ProviderKind.local
    requires_key = False
    description = ("Image→3D via your ComfyUI: TripoSplat (Gaussian splats), Hunyuan3D 2.1, TRELLIS.2, "
                   "TripoSG, Stable Fast 3D and more. Install the model's ComfyUI node, save its workflow "
                   "(API format) as data/comfy_workflows/<preset>.json, and run it here.")
    license_note = "Depends on the model you run (see the preset's homepage)."
    cost_hint = "free (local GPU)"
    homepage = "https://github.com/MrForExample/ComfyUI-3D-Pack"
    params = [
        ProviderParam(name="preset", label="3D model / preset", type="select", options=_PRESETS,
                      default=_PRESETS[0], group="Model",
                      description="Each needs its ComfyUI node + a saved workflow. TripoSplat & TripoSR are the most 8GB-friendly."),
        ProviderParam(name="prompt", label="Prompt (if your workflow uses one)", type="text", default="", group="Prompt"),
        ProviderParam(name="seed", label="Seed (-1 = random)", type="seed", default=-1, group="Sampler"),
        ProviderParam(name="faces", label="Target faces", type="int", default=700000, min=5000, max=2000000,
                      group="Mesh", description="Pixal3D / TRELLIS.2: faces after decimation. Fewer = lighter game asset."),
        ProviderParam(name="texture_size", label="Texture size", type="select", options=["1024", "2048", "4096"],
                      default="4096", group="Mesh", description="Pixal3D / TRELLIS.2: baked texture resolution."),
        # TRELLIS.2 / Pixal3D knobs, the same ones StableGen's TRELLIS.2 panel shows. They are set on
        # the workflow's own nodes, found by class (see _tune_trellis), so a re-exported or user
        # workflow with the same native nodes takes them too. Other presets ignore them.
        ProviderParam(name="precision", label="Model precision", type="select",
                      options=["auto", "bf16", "int8"], default="auto", group="TRELLIS.2 / Pixal3D",
                      description="bf16 = the full model (10-11 GB; fits a 24 GB card such as the RTX 3090). "
                                  "int8 = the half-size model made for 16 GB cards. auto = bf16 when its file "
                                  "is installed in ComfyUI, else int8."),
        ProviderParam(name="resolution", label="Shape resolution", type="select",
                      options=["1024", "1280", "1536", "1792", "2048"], default="1536", group="TRELLIS.2 / Pixal3D",
                      description="Voxel resolution of the cascade upsample stage. Higher = more detail, more VRAM "
                                  "and time. 2048 needs a 24 GB card."),
        ProviderParam(name="structure_steps", label="Structure steps", type="int", default=12, min=4, max=50,
                      group="TRELLIS.2 / Pixal3D", description="Sparse structure stage."),
        ProviderParam(name="structure_guidance", label="Structure guidance", type="float", default=7.5,
                      min=1, max=15, step=0.5, group="TRELLIS.2 / Pixal3D"),
        ProviderParam(name="shape_steps", label="Shape steps", type="int", default=20, min=4, max=50,
                      group="TRELLIS.2 / Pixal3D", description="Shape stage at 512."),
        ProviderParam(name="refine_steps", label="Refine steps", type="int", default=12, min=4, max=50,
                      group="TRELLIS.2 / Pixal3D", description="Shape stage at the shape resolution above."),
        ProviderParam(name="shape_guidance", label="Shape guidance", type="float", default=7.5,
                      min=1, max=15, step=0.5, group="TRELLIS.2 / Pixal3D", description="Both shape stages."),
        ProviderParam(name="texture_steps", label="Texture steps", type="int", default=12, min=4, max=50,
                      group="TRELLIS.2 / Pixal3D"),
        ProviderParam(name="remove_background", label="Remove background (BiRefNet)", type="bool", default=True,
                      group="TRELLIS.2 / Pixal3D", description="Off = use the image's own alpha."),
        ProviderParam(name="remesh_resolution", label="Remesh resolution", type="select",
                      options=["512", "768", "1024", "1536"], default="768", group="TRELLIS.2 / Pixal3D",
                      description="Voxel grid of the clean remesh before decimation. Higher keeps thin parts."),
        ProviderParam(name="workflow", label="Workflow JSON (custom / preset override)", type="text",
                      default="", group="Advanced",
                      description="Paste a ComfyUI workflow exported as API Format. Overrides the preset."),
    ]

    def is_available(self) -> tuple[bool, str]:
        return comfy_available(comfy_base())

    def _resolve_workflow(self, ctx: JobContext, preset: str) -> dict:
        raw = str(ctx.param("workflow", "")).strip()
        if raw:
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as e:
                raise RuntimeError(f"Workflow JSON is invalid: {e}")
            return data.get("prompt", data) if isinstance(data, dict) else data
        if preset == "custom (paste workflow)":
            raise RuntimeError("Paste an exported ComfyUI workflow (Save → API Format) in the Workflow JSON field.")
        wf = load_preset_workflow(preset)
        if wf:
            return wf
        cat = CATALOG_BY_ID.get(preset, {})
        raise RuntimeError(
            f"No saved workflow for '{cat.get('name', preset)}'. In ComfyUI install its node "
            f"({cat.get('node', '?')}) + weights, build the workflow, Save → API Format, and put it at "
            f"{WORKFLOWS_DIR / (preset + '.json')}. Homepage: {cat.get('homepage', '')}")

    def run(self, ctx: JobContext) -> list:
        import httpx
        base = comfy_base(ctx)
        preset = str(ctx.param("preset", _PRESETS[0]))
        graph = self._resolve_workflow(ctx, preset)
        seed = int(ctx.param("seed", -1))
        if seed < 0:
            seed = random.randint(0, 2**31 - 1)
        mapping = {"%seed%": seed, "%prompt%": str(ctx.param("prompt", "")),
                   "%faces%": int(ctx.param("faces", 700000)),
                   "%texture_size%": int(ctx.param("texture_size", "4096"))}
        ctx.progress(0.05, "preparing workflow")
        with httpx.Client(timeout=180.0) as http:
            img = ctx.first_image()
            if img:
                try:
                    mapping["%image%"] = upload_image(http, base, img)
                except Exception as e:
                    ctx.log(f"image upload failed: {e}")
            g = inject(graph, mapping)
            tuned = _tune_trellis(g, ctx, _unet_files(http, base))
            if tuned:
                ctx.log("TRELLIS.2 settings: " + ", ".join(tuned))
            ctx.progress(0.15, "submitting to ComfyUI")
            pid = submit(http, base, g, new_client_id())
            entry = wait(http, base, pid, ctx, timeout=2400)  # 3D can take a while (Pixal3D at 4K: minutes)
            imgs, files = collect_outputs(entry)
            if files:
                ref = files[-1]
                ext = Path(ref["filename"]).suffix.lower() or ".glb"
                data = fetch(http, base, ref)
                out = ctx.out_path(f"comfyui3d-{ctx.job.id}{ext}")
                out.write_bytes(data)
            elif imgs:
                # workflow only produced a render — save it but flag the missing mesh export
                ctx.log("No mesh/splat file in outputs — add a Save GLB/PLY node to export the 3D asset.")
                data = fetch(http, base, imgs[-1])
                out = ctx.out_path(f"comfyui3d-{ctx.job.id}.png")
                out.write_bytes(data)
                return [ctx.make_asset(path=out, type=AssetType.image, prompt=str(ctx.param("prompt", "")),
                                       seed=seed, meta={"engine": "comfyui", "preset": preset, "note": "render only (no mesh export)"})]
            else:
                raise RuntimeError("ComfyUI produced no output. Check your workflow's Save node.")

        # render a quick preview for real 3D files (best-effort; splats may not rasterize)
        ctx.progress(0.95, "rendering preview")
        preview = None
        try:
            from ...render.software_render import render_views
            frames = render_views(out, n=1, size=384)
            if frames:
                ppath = ctx.out_path(f"comfyui3d-{ctx.job.id}.preview.png")
                frames[0].save(ppath, "PNG")
                preview = str(ppath)
        except Exception as e:
            ctx.log(f"preview render skipped: {e}")

        return [ctx.make_asset(path=out, type=AssetType.model, seed=seed, preview_path=preview,
                               meta={"engine": "comfyui", "preset": preset, "server": base,
                                     **({"settings": tuned} if tuned else {})})]


# ---------------------------------------------------------------------------
# TRELLIS.2 / Pixal3D tuning
# ---------------------------------------------------------------------------
def _unet_files(http, base: str) -> list[str]:
    """The diffusion model files ComfyUI can load, so `auto` precision picks what is installed."""
    try:
        info = http.get(f"{base}/object_info/UNETLoader", timeout=15).json()
        return list(info["UNETLoader"]["input"]["required"]["unet_name"][0])
    except Exception:
        return []


def _src(node: dict, key: str):
    v = (node.get("inputs") or {}).get(key)
    return v[0] if isinstance(v, list) and v else None


def _tune_trellis(g: dict, ctx: JobContext, unets: list[str]) -> list[str]:
    """Apply the TRELLIS.2 / Pixal3D params to a native-node workflow. Returns what was set.

    Nodes are found by CLASS and by what feeds them, never by id: the four KSamplers are told
    apart by the node their latent comes from (structure, 512 shape, upsampled shape, texture).
    A workflow with no Trellis2 nodes is left exactly as it was."""
    nodes = {k: v for k, v in g.items() if isinstance(v, dict) and "class_type" in v}
    if not any(v["class_type"].startswith("Trellis2") for v in nodes.values()):
        return []
    done: list[str] = []
    cls = lambda k: (nodes.get(k) or {}).get("class_type", "")  # noqa: E731

    def setp(node: dict, key: str, val, label: str):
        if key in node.get("inputs", {}) and not isinstance(node["inputs"][key], list):
            node["inputs"][key] = val
            done.append(f"{label}={val}")

    stage_of = {"EmptyTrellis2LatentStructure": "structure", "Trellis2ShapeStage": "shape",
                "Trellis2UpsampleStage": "refine", "Trellis2TextureStage": "texture"}
    steps = {"structure": int(ctx.param("structure_steps", 12)), "shape": int(ctx.param("shape_steps", 20)),
             "refine": int(ctx.param("refine_steps", 12)), "texture": int(ctx.param("texture_steps", 12))}
    cfgs = {"structure": float(ctx.param("structure_guidance", 7.5)),
            "shape": float(ctx.param("shape_guidance", 7.5)), "refine": float(ctx.param("shape_guidance", 7.5))}
    for n in nodes.values():
        c = n["class_type"]
        if c == "KSampler":
            stage = stage_of.get(cls(_src(n, "latent_image")))
            if stage:
                setp(n, "steps", steps[stage], f"{stage}_steps")
                if stage in cfgs:          # the texture sampler runs at cfg 1 by design
                    setp(n, "cfg", cfgs[stage], f"{stage}_cfg")
        elif c == "Trellis2UpsampleStage":
            setp(n, "target_resolution", int(ctx.param("resolution", "1536")), "resolution")
        elif c == "RemeshMesh":
            setp(n, "resolution", int(ctx.param("remesh_resolution", "768")), "remesh")
        elif c == "UNETLoader":
            name = str(n["inputs"].get("unet_name", ""))
            want = str(ctx.param("precision", "auto")).lower()
            if "_int8_convrot" in name or "_bf16" in name:
                stem = name.replace("_int8_convrot", "").replace("_bf16", "").removesuffix(".safetensors")
                bf16, int8 = f"{stem}_bf16.safetensors", f"{stem}_int8_convrot.safetensors"
                pick = (bf16 if bf16 in unets else int8) if want == "auto" else (bf16 if want == "bf16" else int8)
                if unets and pick not in unets:
                    raise RuntimeError(
                        f"{pick} is not in ComfyUI's models/diffusion_models. Download it from "
                        f"https://huggingface.co/Comfy-Org/{'Pixal3D' if 'pixal' in stem else 'TRELLIS.2'}"
                        f"/tree/main/diffusion_models, or set Model precision to auto.")
                if pick != name:
                    n["inputs"]["unet_name"] = pick
                done.append(f"model={pick}")
    # background removal: the switch that chooses between the raw image and RemoveBackground
    rb = bool(ctx.param("remove_background", True))
    for n in nodes.values():
        if n["class_type"] == "ComfySwitchNode" and "RemoveBackground" in (cls(_src(n, "on_true")), cls(_src(n, "on_false"))):
            on_true_is_rb = cls(_src(n, "on_true")) == "RemoveBackground"
            setp(n, "switch", rb if on_true_is_rb else not rb, "remove_background")
            done[-1] = f"remove_background={rb}"
    return done
