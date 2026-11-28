"""Bring one frame's brightness and color to a reference, area by area.

Used by the Motion Context Trim node and by H3 Chain Upscale.

WHY THIS EXISTS

When H3 continues a clip, it redraws the pinned frames from the clip
before about 5% brighter than they were, and its first frame of its own
is still at that brighter level. From the frame after that it is back to
normal. Measured on a 2-clip chain, low-res, average brightness 0-255:

    clip 1 last frame          120.8
    clip 2 frame 21 (pinned)   126.5
    clip 2 frame 22 (own)      126.9
    clip 2 frame 23 (own)      120.2

Trim drops the pinned frames, so frame 22 lands right at the join: one
bright frame between two normal ones. The upscale inherits the same frame.

Only the frame's levels are wrong. Its picture and motion are right, so
nothing is cut, blended or redrawn: the frame is scaled to the reference's
brightness and color. The gap is not quite even (about 4% on a wall, 6%
on a lit subject), so the scaling is worked out per area on a coarse grid
and smoothed, which follows those differences without following the
small moves between two neighboring frames.
"""

import numpy as np
from PIL import Image

CELLS = 12            # grid cells along the longer side
GAIN_RANGE = (0.8, 1.25)


def _shrink(channel, size):
    return np.asarray(Image.fromarray(channel.astype(np.float32), "F")
                      .resize(size, Image.BOX), dtype=np.float64)


def _grow(channel, size):
    return np.asarray(Image.fromarray(channel.astype(np.float32), "F")
                      .resize(size, Image.BILINEAR), dtype=np.float64)


def _smooth(grid):
    """3 x 3 average, edges repeated, so neighbouring cells agree."""
    padded = np.pad(grid, 1, mode="edge")
    out = np.zeros_like(grid)
    for dy in range(3):
        for dx in range(3):
            out += padded[dy:dy + grid.shape[0], dx:dx + grid.shape[1]]
    return out / 9.0


def level_gains(frame, reference, cells=CELLS):
    """Per-channel gain grids (small) that take frame to reference.

    frame and reference are H x W x C arrays on the same scale.
    Returns (gains [h, w, C], (w, h)).
    """
    frame = np.asarray(frame, dtype=np.float64)
    reference = np.asarray(reference, dtype=np.float64)
    if frame.shape != reference.shape:
        raise ValueError("frame is %s, reference %s"
                         % (frame.shape, reference.shape))
    height, width = frame.shape[:2]
    step = max(height, width) / float(cells)
    small = (max(1, int(round(width / step))), max(1, int(round(height / step))))
    eps = 1e-3 * max(1.0, float(reference.max()))
    gains = []
    for c in range(frame.shape[2]):
        have = _shrink(frame[..., c], small)
        want = _shrink(reference[..., c], small)
        gain = _smooth((want + eps) / (have + eps))
        gains.append(np.clip(gain, *GAIN_RANGE))
    return np.stack(gains, axis=-1), small


def level_match(frame, reference, top=255.0, cells=CELLS):
    """frame scaled area by area to the reference's brightness and color.

    Returns (leveled frame as float64 in 0..top, average gain per channel).
    """
    frame = np.asarray(frame, dtype=np.float64)
    gains, _ = level_gains(frame, reference, cells)
    height, width = frame.shape[:2]
    out = np.empty_like(frame)
    for c in range(frame.shape[2]):
        out[..., c] = frame[..., c] * _grow(gains[..., c], (width, height))
    return np.clip(out, 0.0, top), gains.reshape(-1, gains.shape[-1]).mean(0)
