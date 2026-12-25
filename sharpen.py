"""Sharpen: contrast adaptive sharpening (AMD FidelityFX FSR 1's RCAS).

Each pixel is pushed away from the average of its four neighbours (up,
down, left, right). How far depends on the neighbours: a soft edge gets
crisper, an edge that is already crisp is left nearly alone, a straight
ramp and a flat area do not change at all, and the push is held back
before anything would clip to white or black. A fixed limit keeps halos
small at any amount.

Like FSR's own RCAS with its noise option on: where a pixel stands out from
all four neighbours on its own (grain, a compression speck), it is
sharpened only half as much, so noise is not made louder.

amount is 0 to 1. 1 is RCAS at its strongest (FSR's sharpness 0); 0.35 is
about FSR's sharpness 1.5. 0 changes nothing.

Numpy only, no torch, so it can be tested on its own
(tests/_sharpen_test.py). A frame is worked on in horizontal bands, one per
CPU core up to BANDS, which gives exactly the same picture as one pass.

The method is AMD's, published under the MIT licence in ffx_fsr1.h
(FsrRcasF); this is a fresh numpy version of it.
"""

import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np

AMOUNT_MIN, AMOUNT_MAX = 0.0, 1.0
AMOUNT_DEFAULT = 0.35
# RCAS never lets the four neighbours count for more than this each,
# against 1 for the pixel itself, so it cannot ring
LIMIT = 0.25 - 1.0 / 16.0
_EPS = 1e-6
BANDS = 8
MIN_BAND_ROWS = 64


def clean_amount(amount):
    """amount as a float from 0 to 1; anything unreadable is 0."""
    try:
        a = float(amount)
    except (TypeError, ValueError):
        return 0.0
    if not np.isfinite(a):
        return 0.0
    return min(AMOUNT_MAX, max(AMOUNT_MIN, a))


def label(amount):
    """How a video records the sharpening it got: "0.35". Empty for none,
    so videos made before there was sharpening still match."""
    a = clean_amount(amount)
    return "%.2f" % a if a > 0 else ""


def _luma(x):
    # FSR's cheap luma: half blue, half red, all green
    return x[..., 2] * 0.5 + x[..., 0] * 0.5 + x[..., 1]


def _rcas(img, a):
    """RCAS on one uint8 RGB array, amount a above 0. Written to reuse
    its working arrays: a 1728x960 frame is about 25 million numbers."""
    e = img.astype(np.float32)
    e *= 1.0 / 255.0
    p = np.pad(e, ((1, 1), (1, 1), (0, 0)), mode="edge")
    b, h = p[:-2, 1:-1], p[2:, 1:-1]    # up, down
    d, f = p[1:-1, :-2], p[1:-1, 2:]    # left, right
    mn4 = np.minimum(b, d)
    np.minimum(mn4, f, out=mn4)
    np.minimum(mn4, h, out=mn4)
    mx4 = np.maximum(b, d)
    np.maximum(mx4, f, out=mx4)
    np.maximum(mx4, h, out=mx4)
    # how far the pixel may move: -mn4 / (4 mx4) towards black and
    # (1 - mx4) / (4 mn4 - 4) towards white, per colour; the tightest
    # colour decides
    lo = np.maximum(mx4, _EPS / 4.0)
    lo *= 4.0
    np.divide(mn4, lo, out=lo)
    np.negative(lo, out=lo)
    hi = mn4 * 4.0
    hi -= 4.0
    np.minimum(hi, -_EPS, out=hi)
    np.subtract(1.0, mx4, out=mx4)
    np.divide(mx4, hi, out=hi)
    np.maximum(lo, hi, out=lo)
    lobe = lo.max(axis=2)
    np.minimum(lobe, 0.0, out=lobe)
    np.maximum(lobe, -LIMIT, out=lobe)
    lobe *= a
    # noise: a pixel unlike all four neighbours is grain, sharpened less
    bl, dl, el, fl, hl = _luma(b), _luma(d), _luma(e), _luma(f), _luma(h)
    top = np.maximum(bl, dl)
    bot = np.minimum(bl, dl)
    for x in (el, fl, hl):
        np.maximum(top, x, out=top)
        np.minimum(bot, x, out=bot)
    top -= bot
    np.maximum(top, _EPS, out=top)
    nz = bl
    nz += dl
    nz += fl
    nz += hl
    nz *= 0.25
    nz -= el
    np.abs(nz, out=nz)
    nz /= top
    np.clip(nz, 0.0, 1.0, out=nz)
    nz *= -0.5
    nz += 1.0
    lobe *= nz
    lobe = lobe[..., None]
    out = b + d
    out += f
    out += h
    out *= lobe
    out += e
    den = lobe * 4.0
    den += 1.0
    out /= den
    np.clip(out, 0.0, 1.0, out=out)
    out *= 255.0
    out += 0.5
    return out.astype(np.uint8)


_POOL = None


def _pool():
    global _POOL
    if _POOL is None:
        _POOL = ThreadPoolExecutor(max_workers=max(1, min(BANDS, os.cpu_count() or 1)),
                                   thread_name_prefix="h3mc-sharpen")
    return _POOL


def rcas(image, amount):
    """One RGB uint8 frame [H, W, 3], sharpened. amount 0 returns it as it
    is."""
    a = clean_amount(amount)
    img = np.asarray(image)
    if img.ndim != 3 or img.shape[2] != 3 or img.dtype != np.uint8:
        raise ValueError("sharpen: a frame must be RGB uint8 [H, W, 3], got "
                         "%s %s." % (img.dtype, tuple(img.shape)))
    if a <= 0:
        return img
    rows = img.shape[0]
    n = max(1, min(BANDS, os.cpu_count() or 1, rows // MIN_BAND_ROWS))
    if n == 1:
        return _rcas(img, a)
    # each band carries one row above and below, so its edge pixels see
    # their real neighbours, and drops them again after
    cuts = np.linspace(0, rows, n + 1).astype(int)

    def band(i):
        lo, hi = int(cuts[i]), int(cuts[i + 1])
        a0, b0 = max(0, lo - 1), min(rows, hi + 1)
        part = _rcas(img[a0:b0], a)
        return part[lo - a0:part.shape[0] - (b0 - hi)]
    return np.concatenate(list(_pool().map(band, range(n))), axis=0)


def _rgb(frame):
    """A frame as an RGB uint8 array: a PNG path is read from disk."""
    if isinstance(frame, (str, bytes, os.PathLike)):
        from PIL import Image
        with Image.open(frame) as image:
            return np.asarray(image.convert("RGB"))
    return np.asarray(frame)


def sharpened(frames, amount):
    """The frames (arrays or PNG paths), each sharpened, one at a time.
    amount 0 hands them back untouched."""
    a = clean_amount(amount)
    if a <= 0:
        return frames
    return (rcas(_rgb(frame), a) for frame in frames)
