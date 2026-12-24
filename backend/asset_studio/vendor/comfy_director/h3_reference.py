"""Two helpers for MiniMax H3 reference-to-video graphs.

H3 reads reference frames as 24 fps with no metadata, so a 30 or 60 fps clip plays slow and its
motion is cut early. The template's lightning switch also covers one LoRA only; the published
speed LoRAs each need their own sampler, schedule and flow shift.
"""
from __future__ import annotations

import av
import numpy as np
import torch

FPS = 24
FUSION = "minimax_h3_ref2v_turbo_fusion_{}step_v1.0_lite_r32_pruned_comfyui.safetensors"
PIKA_SIGMAS = "1.0, 0.972973, 0.923077, 0.8, 0.571429, 0.333333, 0.0"

# label -> (LoRA file, steps or fixed sigmas, sampler)
MODES = {
    "Best quality - 20 steps": (None, 20, "res_multistep"),
    "Strongest references - 25 steps": (None, 25, "res_multistep"),
    "Fast - Turbo Fusion 8 steps": (FUSION.format(8), 8, "euler"),
    "Fast - LightX2V 8 steps": ("minimax_h3_ref2v_turbo_8step_v1.1_768p_comfyui_bf16.safetensors", 8, "euler"),
    "Fast, better sound - Pika Flex 6 steps": ("pika_h3_flex_ref2va_v1_bf16.safetensors", PIKA_SIGMAS, "lcm"),
    "Draft - Turbo Fusion 4 steps": (FUSION.format(4), 4, "euler"),
}


def fit(width, height, longest):
    scale = min(1.0, longest / max(width, height))
    return max(2, round(width * scale / 2) * 2), max(2, round(height * scale / 2) * 2)


def read_frames(source, start, count, longest):
    """Decode one frame at a time, so a 4K clip never sits in RAM at full size."""
    frames = []
    with av.open(source) as box:
        if not box.streams.video:
            raise ValueError("This file has no video stream.")
        stream = box.streams.video[0]
        stream.thread_type = "AUTO"
        rate = float(stream.average_rate or FPS)
        if start > 1:
            box.seek(int((start - 1) * av.time_base), backward=True)
        first = float((stream.start_time or 0) * stream.time_base)
        previous = None
        shown_until = 0.0

        def convert(frame):
            size = fit(frame.width, frame.height, longest)
            image = frame.reformat(width=size[0], height=size[1], format="rgb24").to_ndarray()
            turns = int(round((frame.rotation or 0) / 90)) % 4
            return np.rot90(image, turns).copy() if turns else image

        for frame in box.decode(stream):
            now = float(frame.pts * stream.time_base) - first if frame.pts is not None else shown_until
            # Every grid time before this frame shows the frame that was already on screen.
            image = None
            while previous is not None and len(frames) < count and start + len(frames) / FPS < now - 1e-4:
                if image is None:
                    image = convert(previous)
                frames.append(image)
            if len(frames) >= count:
                break
            previous, shown_until = frame, now + 1 / rate
        if previous is not None and len(frames) < count:
            image = None
            while len(frames) < count and start + len(frames) / FPS < shown_until - 1e-4:
                if image is None:
                    image = convert(previous)
                frames.append(image)
    if not frames:
        raise ValueError(f"The clip has no picture after {start} seconds.")
    return torch.from_numpy(np.stack(frames)).float().div_(255.0)


def read_audio(source, start, seconds):
    with av.open(source) as box:
        if not box.streams.audio:
            return None
        stream = box.streams.audio[0]
        rate = stream.rate or 44100
        resampler = av.AudioResampler(format="fltp", layout="stereo", rate=rate)
        first = float((stream.start_time or 0) * (stream.time_base or 0))
        chunks, begin = [], None
        for frame in box.decode(stream):
            now = float(frame.time or 0) - first
            if now >= start + seconds:
                break
            if now + frame.samples / rate <= start:
                continue
            begin = now if begin is None else begin
            chunks += [f.to_ndarray() for f in resampler.resample(frame)]
        chunks += [f.to_ndarray() for f in resampler.resample(None)] if chunks else []
    if not chunks:
        return None
    wave = np.concatenate(chunks, axis=1)
    skip = max(0, round((start - begin) * rate))
    wave = wave[:, skip:skip + round(seconds * rate)]
    return {"waveform": torch.from_numpy(wave.copy()).unsqueeze(0), "sample_rate": rate} if wave.size else None


class H3ReferenceVideo:
    """Any video file, ready for the ref_video inputs of MiniMax H3."""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "video": ("VIDEO",),
            "start_seconds": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 36000.0, "step": 0.1}),
            "length": ("INT", {"default": 124, "min": 5, "max": 362,
                               "tooltip": "Frames at 24 fps. Connect the length of the new video: H3 ignores the rest."}),
            "use_sound": ("BOOLEAN", {"default": False,
                                      "tooltip": "Also use the sound of the clip. It becomes <Audio 1>, <Audio 2>..."}),
            "longest_side": ("INT", {"default": 1344, "min": 256, "max": 2048, "step": 32,
                                     "tooltip": "Lower it to save time. H3 does not use more than about 1344."}),
        }}

    RETURN_TYPES = ("IMAGE", "AUDIO", "INT")
    RETURN_NAMES = ("frames_24fps", "sound", "frame_count")
    FUNCTION = "prepare"
    CATEGORY = "Asset Studio/MiniMax H3"
    DESCRIPTION = "Converts any clip to the 24 fps that MiniMax H3 expects, and trims and downsizes it."

    def prepare(self, video, start_seconds, length, use_sound, longest_side):
        def source():
            data = video.get_stream_source()
            if hasattr(data, "seek"):
                data.seek(0)
            return data
        frames = read_frames(source(), start_seconds, length, longest_side)
        # None is the "not connected" value of ref_video_audio, so a silent clip adds no <Audio> tag.
        sound = read_audio(source(), start_seconds, frames.shape[0] / FPS) if use_sound else None
        return frames, sound, frames.shape[0]


class H3QualityMode:
    """One menu for the LoRA, step count, sampler and flow shift that belong together."""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"model": ("MODEL",), "mode": (list(MODES), {"default": next(iter(MODES))})}}

    RETURN_TYPES = ("MODEL", "SAMPLER", "SIGMAS")
    RETURN_NAMES = ("model", "sampler", "sigmas")
    FUNCTION = "apply"
    CATEGORY = "Asset Studio/MiniMax H3"
    DESCRIPTION = "Selects a matching LoRA, sampler and schedule for the Ref2VA model."

    def apply(self, model, mode):
        from comfy_extras import nodes_custom_sampler as sampling
        from comfy_extras.nodes_minimax_h3 import MiniMaxH3SigmaShift
        from nodes import LoraLoaderModelOnly

        lora, schedule, sampler = MODES[mode]
        if lora:
            model = LoraLoaderModelOnly().load_lora_model_only(model, lora, 1.0)[0]
        if isinstance(schedule, str):
            sigmas = sampling.ManualSigmas.execute(schedule).result[0]
        else:
            if lora:
                model = MiniMaxH3SigmaShift.execute(model, 12.0, 3.0).result[0]
            sigmas = sampling.BasicScheduler.execute(model, "simple", schedule, 1.0).result[0]
        return model, sampling.KSamplerSelect.execute(sampler).result[0], sigmas


NODE_CLASS_MAPPINGS = {"AssetStudioH3ReferenceVideo": H3ReferenceVideo, "AssetStudioH3QualityMode": H3QualityMode}
NODE_DISPLAY_NAME_MAPPINGS = {
    "AssetStudioH3ReferenceVideo": "H3 Reference Video (any fps to 24)",
    "AssetStudioH3QualityMode": "H3 Quality / Speed",
}
