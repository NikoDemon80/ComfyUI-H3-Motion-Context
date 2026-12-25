"""Checks for sharpen.py (RCAS). Numpy only, no ComfyUI or torch.

Run: python tests/_sharpen_test.py
"""

import importlib.util
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "sharpen", os.path.join(HERE, "..", "sharpen.py"))
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)

FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  " + str(detail)))
    if not ok:
        FAILS.append(name)


def blurred_step(width=64, rows=32):
    """A soft edge: dark to light over a few pixels, the way a blurry
    upscale draws a crisp one."""
    x = np.arange(width, dtype=np.float32)
    row = 40 + 160 / (1 + np.exp(-(x - width / 2) / 1.0))
    img = np.repeat(np.repeat(row[None, :, None], rows, 0), 3, 2)
    return (img + 0.5).astype(np.uint8)


def main():
    soft = blurred_step()
    out = S.rcas(soft, 0.35)
    mid = soft.shape[1] // 2
    # crisper: the dark side of the edge gets darker, the light side lighter
    knees = lambda im: (int(soft[8, mid - 2, 0]) - int(im[8, mid - 2, 0]),
                        int(im[8, mid + 1, 0]) - int(soft[8, mid + 1, 0]))
    check("a soft edge gets crisper on both sides",
          min(knees(out)) > 0, knees(out))
    stronger = S.rcas(soft, 1.0)
    check("more amount, crisper still",
          min(knees(stronger)) >= max(knees(out)), (knees(out), knees(stronger)))
    check("never clips to white or black", out.min() > 0 and out.max() < 255
          and stronger.min() > 0 and stronger.max() < 255)
    check("overshoot stays small (at most 8 levels past the edge's ends)",
          int(stronger.max()) - int(soft.max()) <= 8
          and int(soft.min()) - int(stronger.min()) <= 8,
          (soft.min(), soft.max(), stronger.min(), stronger.max()))

    flat = np.full((40, 40, 3), 128, np.uint8)
    check("a flat area does not change", (S.rcas(flat, 1.0) == flat).all())
    ramp = np.repeat(np.repeat(np.arange(40, 200, 4, dtype=np.uint8)[None, :, None], 20, 0), 3, 2)
    inner = (slice(None), slice(1, -1))
    check("a straight ramp does not change",
          np.abs(S.rcas(ramp, 1.0)[inner].astype(int) - ramp[inner]).max() <= 1)
    check("amount 0 hands the frame back as it is", S.rcas(soft, 0) is soft)
    check("amounts are kept 0 to 1, junk is 0",
          (S.clean_amount(-1), S.clean_amount(3), S.clean_amount("x"),
           S.clean_amount(float("nan"))) == (0.0, 1.0, 0.0, 0.0))
    check("a video records its amount, nothing for none",
          (S.label(0.35), S.label(0), S.label(None)) == ("0.35", "", ""))

    rng = np.random.default_rng(1)
    big = (rng.random((300, 200, 3)) * 255).astype(np.uint8)
    one = S._rcas(big, 0.35)
    check("bands give exactly the one-pass picture",
          (S.rcas(big, 0.35) == one).all())
    check("shape and type kept", one.shape == big.shape and one.dtype == np.uint8)

    # grain: a lone bright pixel gets half the push. At full strength the
    # whole push would take it from 140 to white; held back it gains 24
    speck = np.full((20, 20, 3), 100, np.uint8)
    speck[10, 10] = 140
    grown = int(S.rcas(speck, 1.0)[10, 10, 0]) - 140
    check("a lone speck is held back", 0 < grown <= 30, grown)

    try:
        S.rcas(np.zeros((4, 4), np.uint8), 0.5)
        ok = False
    except ValueError:
        ok = True
    check("a frame that is not RGB uint8 is refused", ok)
    frames = list(S.sharpened([soft, soft], 0.35))
    check("sharpened() does every frame", len(frames) == 2
          and (frames[0] == out).all())
    same = [soft]
    check("sharpened() at 0 hands the frames back", S.sharpened(same, 0) is same)

    if FAILS:
        print("%d failed" % len(FAILS))
        sys.exit(1)
    print("All sharpen checks pass.")


if __name__ == "__main__":
    main()
