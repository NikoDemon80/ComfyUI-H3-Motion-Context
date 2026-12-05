"""Scene cut scores for a video, to set 48 fps cut detection from real clips.

At 48 fps a hard cut inside a clip is held, not blended (frame_smooth.py).
Each pair of frames gets two scores, both 0 to 1, 1 for the same picture:

    layout   how well the picture's shapes line up, brightness taken out
    color    how much of the color spread is shared, brightness taken out

This prints the pairs that score lowest, marks the ones the current
settings call a cut, and says where the settings sit. Run it on a 24 fps
clip with a known hard cut and on one with strobes or flashes; the cuts
should be marked and the flashes should not.

Needs PyAV, numpy and Pillow (ComfyUI ships all three). No ComfyUI, torch
or GPU.

    python tests/cut_probe.py clip.mp4
    python tests/cut_probe.py frames_folder
"""

import importlib.util
import os
import sys

import numpy as np

path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                    "frame_smooth.py")
spec = importlib.util.spec_from_file_location("frame_smooth", path)
fs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fs)

SHOWN = 12


def frames(source):
    if os.path.isdir(source):
        from PIL import Image
        for name in sorted(os.listdir(source)):
            if name.lower().endswith(".png"):
                with Image.open(os.path.join(source, name)) as image:
                    yield np.asarray(image.convert("RGB"))
        return
    import av
    with av.open(source) as container:
        for frame in container.decode(video=0):
            yield frame.to_ndarray(format="rgb24")


def main(source):
    rows = []
    previous = None
    for index, frame in enumerate(frames(source)):
        now = fs.signature(frame)
        if previous is not None:
            layout, color = fs.compare(previous, now)
            flat = min(previous[1], now[1]) < fs.CUT_FLAT
            rows.append((index, layout, color, flat,
                         fs.is_cut(previous, now)))
        previous = now
    if not rows:
        print("fewer than two frames in %s" % source)
        return
    print("%s: %d frames" % (os.path.basename(source.rstrip("\\/")),
                             len(rows) + 1))
    print("settings: a cut is layout under %.2f, or layout under %.2f with "
          "color under %.2f" % (fs.CUT_LAYOUT_ALONE, fs.CUT_LAYOUT,
                                fs.CUT_COLOR))
    print("")
    print("lowest layout scores (frame = first frame after the pair):")
    print("  frame   layout   color")
    for index, layout, color, flat, cut in sorted(
            rows, key=lambda r: r[1])[:SHOWN]:
        note = "  CUT" if cut else ("  flat, never a cut" if flat else "")
        print("  %5d   %6.3f   %5.3f%s" % (index + 1, layout, color, note))
    cuts = [r[0] + 1 for r in rows if r[4]]
    print("")
    print("cuts held at 48 fps: %s" % (", ".join(map(str, cuts)) or "none"))
    layouts = sorted(r[1] for r in rows if not r[4])
    if layouts:
        print("every other pair: layout %.3f lowest, %.3f typical"
              % (layouts[0], layouts[len(layouts) // 2]))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)
    main(sys.argv[1])
