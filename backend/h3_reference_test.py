"""The H3 helper nodes: any frame rate must land on the 24 fps grid that MiniMax H3 assumes.

Needs PyTorch and PyAV, so run it with the ComfyUI interpreter:
  data/vendor/ComfyUI/.venv/Scripts/python.exe backend/h3_reference_test.py
"""
import sys
import tempfile
from fractions import Fraction
from pathlib import Path

import av
import numpy as np

sys.path.insert(0, str(Path(__file__).parent / "asset_studio" / "vendor" / "comfy_director"))
import h3_reference as h3  # noqa: E402

LEVELS = 75  # brightness steps per second


class Clip:
    def __init__(self, path):
        self.path = str(path)

    def get_stream_source(self):
        return self.path


def make(path, rate, seconds=3, width=640, height=360):
    """The brightness of each frame is its time, so a wrong speed is measurable."""
    with av.open(str(path), "w") as box:
        stream = box.add_stream("libx264", rate=rate, options={"qp": "0"})
        stream.width, stream.height, stream.pix_fmt = width, height, "yuv420p"
        stream.codec_context.time_base = Fraction(1, rate)
        for i in range(rate * seconds):
            level = round(25 + i / rate * LEVELS)
            frame = av.VideoFrame.from_ndarray(np.full((height, width, 3), level, np.uint8), format="rgb24")
            frame.pts = i
            box.mux(stream.encode(frame))
        box.mux(stream.encode(None))


def main():
    node = h3.H3ReferenceVideo()
    with tempfile.TemporaryDirectory() as folder:
        for rate in (12, 24, 25, 30, 60):
            make(Path(folder) / f"{rate}.mp4", rate)
        # The 24 fps clip is the ruler: it turns a decoded brightness back into a time.
        ruler = node.prepare(Clip(Path(folder) / "24.mp4"), 0, 362, False, 320)[0].mean((1, 2, 3)).numpy()
        assert len(ruler) == 72 and (np.diff(ruler) > 0).all()
        for rate in (12, 24, 25, 30, 60):
            path = Path(folder) / f"{rate}.mp4"
            for start in (0.0, 1.5):
                frames, sound, count = node.prepare(Clip(path), start, 362, True, 320)
                assert count == round((3 - start) * 24), (rate, start, count)
                assert tuple(frames.shape[1:]) == (180, 320, 3)
                assert sound is None  # a silent clip must not add an <Audio> tag
                seen = np.interp(frames.mean((1, 2, 3)).numpy(), ruler, np.arange(72) / 24)
                worst = abs(seen - (start + np.arange(count) / 24)).max()
                # one held source frame, plus the rounding of 8-bit video (one level)
                limit = (0 if rate == 24 else 1 / rate) + 1 / LEVELS
                assert worst <= limit, (rate, start, worst, limit)
            assert node.prepare(Clip(path), 0, 20, False, 320)[2] == 20
    print("h3_reference_test OK")


if __name__ == "__main__":
    main()
