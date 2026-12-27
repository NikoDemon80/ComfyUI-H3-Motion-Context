"""The live preview's own sums (nexus_preview.py): which frames it shows and
when, and that it never touches or stops a clip.

Needs Pillow and numpy. No ComfyUI, no torch.

    python tests/_live_preview_test.py
"""

import base64
import io
import os
import sys
import types

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
pkg = types.ModuleType("live_pkg")
pkg.__path__ = [HERE]
sys.modules["live_pkg"] = pkg

import live_pkg.nexus_preview as pv  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (" %s" % (detail,) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


class Video:
    ndim = 5

    def __init__(self, count):
        self.shape = (1, 24, count, 4, 8)


class Pair:
    is_nested = True

    def __init__(self, video):
        self.video = video

    def unbind(self):
        return [self.video, "sound"]


def frames(tokens):
    return np.stack([np.full((4, 8, 3), t, "uint8") for t in tokens])


def timing():
    check("latent frames start where H3 puts them",
          pv.token_starts(7) == [0, 1, 5, 9, 13, 17, 18, 22], pv.token_starts(7))
    check("37 latent frames are 124 clip frames", pv.token_starts(37)[-1] == 124)
    for hold in (5, 22, 39, 56):
        new = pv.new_tokens(37, hold)
        check("%d held frames are left out exactly" % hold, pv.token_starts(37)[new[0]] == hold)
    check("Geiru drop's frames are left out", pv.token_starts(37)[pv.new_tokens(37, 22, 17)[-1] + 1] == 107)
    check("a long clip is thinned out evenly", pv.spread(list(range(100)), 4) == [0, 25, 50, 75])
    check("a short one is shown whole", pv.spread([3, 4], 4) == [3, 4])


def loops():
    sent = []
    keep = pv.rough
    pv.rough = lambda video, tokens, fmt: frames(tokens)
    try:
        w = pv.Watch(lambda **k: sent.append(k), 22, 0)
        w.step(-1, None, 0, None, False)
        w.step(2, Pair(Video(37)), 8, None, False)
        k = sent[-1]
        check("one loop a step", len(sent) == 1 and (k["step"], k["total"], k["sharp"]) == (3, 8, False))
        check("it lasts as long as the new part", k["seconds"] == round(102 / 24, 4) and k["times"][0] == 0, k["seconds"])
        im = Image.open(io.BytesIO(base64.b64decode(k["sheet"])))
        check("every frame is in the sheet", im.size == (k["cols"] * k["width"], -(-len(k["times"]) // k["cols"]) * k["height"]), im.size)
        x, y = 1 * k["width"] + 5, 0 * k["height"] + 5
        check("in order", abs(im.getpixel((x, y))[0] - pv.new_tokens(37, 22)[1]) < 4)

        class Slow:
            device = None
        w.sharp = Slow()
        w._sharp = lambda video, tokens, fmt: (pv.time.sleep(0.02), frames(tokens))[1]
        w.step(3, Pair(Video(37)), 8, None, False)
        check("sharp shows a few frames", sent[-1]["sharp"] and len(sent[-1]["times"]) == pv.SHARP_MAX)
        w.step(4, Pair(Video(37)), 8, None, False)
        check("fewer when it takes too long", len(sent[-1]["times"]) == pv.SHARP_MAX // 2, len(sent[-1]["times"]))
    finally:
        pv.rough = keep


def harmless():
    calls = []

    class Guider:
        model_patcher = types.SimpleNamespace(model=types.SimpleNamespace(latent_format=None))
        conds = "theirs"

        def sample(self, noise, callback=None, seed=None):
            callback(0, Pair(Video(37)), "x", 8)
            return noise, seed

    def broken(**k):
        raise RuntimeError("nobody listens")
    keep = pv.rough
    pv.rough = lambda video, tokens, fmt: frames(tokens)
    try:
        w = pv.Watch(broken)
        g = w.guider(Guider())
        got = g.sample("noise", callback=lambda *a: calls.append(a), seed=7)
        check("the sampler's own callback still runs", len(calls) == 1 and calls[0][0] == 0)
        check("a preview that fails doesn't stop the clip", got == ("noise", 7) and w.off)
        check("the rest of the guider is untouched", g.conds == "theirs")
        check("a guider it can't read is handed back", w.guider("plain") == "plain")
    finally:
        pv.rough = keep


timing()
loops()
harmless()
print("\n%d failed: %s" % (len(FAILS), ", ".join(FAILS)) if FAILS else "\nall passed")
sys.exit(bool(FAILS))
