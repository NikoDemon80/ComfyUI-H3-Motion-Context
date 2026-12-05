"""48 fps: the stitching around ComfyUI's frame interpolation nodes.

ComfyUI's model is replaced with a fake that draws each in-between frame
as the average of its two neighbors, so this checks the pack's own work:
short runs stitched into exactly what one long run gives, 2N frames for
N, the contract check, the quiet console, and reading ComfyUI's nodes.

Numpy only, no ComfyUI, torch or GPU.

    python tests/_frame_smooth_test.py
"""

import importlib.util
import os
import sys
import tempfile
import types

import numpy as np
from PIL import Image

path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                    "frame_smooth.py")
spec = importlib.util.spec_from_file_location("frame_smooth", path)
fs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fs)

H, W = 6, 8
RUNS = []


def frame(i):
    return np.full((H, W, 3), (i * 7) % 250, np.uint8)


def fake_run(frames):
    """What Run Frame Interpolation Model does with multiplier 2: each
    frame, then one halfway to the next; nothing after the last."""
    RUNS.append(len(frames))
    out = []
    for a, b in zip(frames, frames[1:]):
        out.append(a)
        out.append(((a.astype(np.uint16) + b) // 2).astype(np.uint8))
    out.append(frames[-1])
    return out


def one_long_run(n):
    """The reference: the whole clip through the model at once, then the
    last frame shown twice."""
    out = fake_run([frame(i) for i in range(n)])
    return out + [out[-1]]


def test_stitching():
    for n in (1, 2, 3, 7, 16, 17, 33, 124):
        for pairs in (1, 2, 5, 16, 64):
            want = one_long_run(n)
            RUNS.clear()
            got = list(fs.smooth((frame(i) for i in range(n)), fake_run,
                                 pairs=pairs))
            assert len(got) == 2 * n, (n, pairs, len(got))
            assert all(np.array_equal(a, b) for a, b in zip(got, want)), \
                (n, pairs)
            assert max(RUNS + [0]) <= pairs + 1, (RUNS, pairs)
    print("stitching: short runs give exactly one long run, 2N frames for "
          "N, the last frame shown twice")


def scene(seed, palette, shift=0, h=90, w=160):
    """A made-up shot: soft shapes in a palette, moved `shift` px right."""
    rng = np.random.default_rng(seed)
    coarse = rng.random((h // 10 + 2, w // 10 + 4))
    big = np.kron(coarse, np.ones((10, 10)))[:h, shift:shift + w]
    base = np.array(palette[0], np.float32)
    top = np.array(palette[1], np.float32)
    img = base + big[..., None] * (top - base)
    return np.clip(img, 0, 255).astype(np.uint8)


RED = ((40, 10, 10), (230, 120, 60))
BLUE = ((10, 20, 50), (90, 170, 240))


def test_cut_detection():
    sig = fs.signature
    a = scene(1, RED)
    checks = [
        ("hard cut to another set", scene(2, BLUE), True),
        ("hard cut, same set and colors", scene(3, RED), True),
        ("camera moves 4 px", scene(1, RED, shift=4), False),
        ("strobe: twice as bright", np.clip(a.astype(np.float32) * 2.0, 0,
                                            255).astype(np.uint8), False),
        ("colored light", np.clip(a * np.array([0.6, 1.0, 1.6]), 0,
                                  255).astype(np.uint8), False),
        ("white flash", np.full_like(a, 250), False),
        ("fade to black", (a * 0.05).astype(np.uint8), False),
    ]
    for name, b, want in checks:
        got = fs.is_cut(sig(a), sig(b))
        layout, color = fs.compare(sig(a), sig(b))
        assert got == want, (name, layout, color)
    print("cut detection: a new shot is a cut, same set included; motion, "
          "a strobe, colored light, a flash and a fade are not")


def reference(frames, cuts):
    """What smooth must give: each frame, then a blend of it and the next,
    or the frame again where the next starts a new scene; the last frame
    twice."""
    out = []
    for i in range(len(frames) - 1):
        a, b = frames[i], frames[i + 1]
        out.append(a)
        out.append(a if i + 1 in cuts else
                   ((a.astype(np.uint16) + b) // 2).astype(np.uint8))
    return out + [frames[-1], frames[-1]]


def test_cut_stitching():
    for n_a, n_b in ((10, 10), (1, 5), (5, 1), (8, 9)):
        frames = [scene(1, RED, shift=i % 3) for i in range(n_a)] + \
            [scene(2, BLUE, shift=i % 3) for i in range(n_b)]
        want = reference(frames, {n_a})
        for pairs in (1, 2, 3, 9, 64):
            RUNS.clear()
            seen = []

            def watching(fr):
                # which source frames each pair sent to the model joins
                for x, y in zip(fr, fr[1:]):
                    seen.append((ids[id(x)], ids[id(y)]))
                return fake_run(fr)
            ids = {id(f): k for k, f in enumerate(frames)}
            cuts = []
            got = list(fs.smooth(iter(frames), watching, pairs=pairs,
                                 cuts=cuts))
            assert cuts == [n_a], (n_a, n_b, pairs, cuts)
            assert len(got) == 2 * len(frames), (len(got), len(frames))
            assert all(np.array_equal(x, y) for x, y in zip(got, want)), \
                (n_a, n_b, pairs)
            assert not [p for p in seen if p[0] < n_a <= p[1]], \
                "a pair across the cut went to the model"
    print("cut stitching: the frame before a cut shown twice, the pair "
          "never sent to the model, 2N frames, at every run length")


def test_paths():
    with tempfile.TemporaryDirectory() as d:
        paths = []
        for i in range(9):
            p = os.path.join(d, "%08d.png" % i)
            Image.fromarray(frame(i)).save(p)
            paths.append(p)
        got = list(fs.smooth(paths, fake_run, pairs=4))
    want = one_long_run(9)
    assert len(got) == 18 and all(np.array_equal(a, b)
                                  for a, b in zip(got, want))
    print("PNG paths: read a few at a time, same result as arrays")


def test_lazy():
    """Frames are pulled only as each run needs them, so a clip never sits
    in RAM whole."""
    pulled = []

    def source():
        for i in range(40):
            pulled.append(i)
            yield frame(i)
    out = fs.smooth(source(), fake_run, pairs=4)
    first = [next(out) for _ in range(8)]
    assert len(first) == 8 and max(pulled) <= 8, pulled
    print("lazy: 8 frames out after reading %d of 40" % (max(pulled) + 1))


def test_run_length():
    assert fs.run_length(48, 64) == fs.MAX_RUN
    assert fs.run_length(8192, 8192) == fs.MIN_RUN
    k = fs.run_length(1280, 1280)
    k4 = fs.run_length(2160, 3840)
    assert fs.MIN_RUN < k4 < k < fs.MAX_RUN, (k4, k)
    for h, w, pairs in ((1280, 1280, k), (2160, 3840, k4)):
        assert 3 * pairs * h * w * 3 * 4 <= fs.RUN_BYTES
    print("run length: %d pairs at 1280x1280, %d at 4K, never under %d "
          "or over %d" % (k, k4, fs.MIN_RUN, fs.MAX_RUN))


def test_contract():
    def short(frames):
        return fake_run(frames)[:-1]

    def wrong_size(frames):
        out = fake_run(frames)
        out[1] = np.zeros((H + 2, W, 3), np.uint8)
        return out
    for bad, needle in ((short, "returned 6 frames for 4"),
                        (wrong_size, "frame for a")):
        try:
            list(fs.smooth((frame(i) for i in range(4)), bad, pairs=8))
        except RuntimeError as e:
            assert needle in str(e) and "Frame rate to 24" in str(e), str(e)
        else:
            raise AssertionError("contract not checked: " + needle)
    print("contract: a changed ComfyUI node stops the run, saying so")


def test_quiet():
    real = sys.stderr
    with fs._quiet():
        assert sys.stderr is not real
        print("hidden", file=sys.stderr)
    assert sys.stderr is real
    try:
        with fs._quiet():
            raise KeyError("boom")
    except KeyError:
        pass
    assert sys.stderr is real, "stderr not restored after a failure"
    print("quiet: the console bar is hidden, stderr always comes back")


def test_multiplier():
    assert fs.multiplier("24") == 1 and fs.multiplier("48") == 2
    assert fs.multiplier(48) == 2
    try:
        fs.multiplier("60")
    except ValueError:
        pass
    else:
        raise AssertionError("60 accepted")
    print("multiplier: 24 is 1, 48 is 2, others refused")


class NodeOutput:
    """Shaped like comfy_api's io.NodeOutput."""

    def __init__(self, *args):
        self.args = args

    @property
    def result(self):
        return self.args if self.args else None


def install_comfy(models, loader_sig="good", runner_sig="good"):
    fs._NODES.clear()
    fs._LOADED.clear()
    fp = types.ModuleType("folder_paths")
    fp.get_filename_list = lambda kind: list(models) \
        if kind == "frame_interpolation" else []
    sys.modules["folder_paths"] = fp

    class Loader:
        calls = []

        if loader_sig == "good":
            @classmethod
            def execute(cls, model_name):
                cls.calls.append(model_name)
                return NodeOutput("patcher:" + model_name)
        else:
            @classmethod
            def execute(cls, name, precision):
                return None

    class Runner:
        if runner_sig == "good":
            @classmethod
            def execute(cls, interp_model, images, multiplier):
                return NodeOutput(images)
        else:
            @classmethod
            def execute(cls, interp_model, images):
                return NodeOutput(images)

    pkg = types.ModuleType("comfy_extras")
    mod = types.ModuleType("comfy_extras.nodes_frame_interpolation")
    mod.FrameInterpolationModelLoader = Loader
    mod.FrameInterpolate = Runner
    pkg.nodes_frame_interpolation = mod
    sys.modules["comfy_extras"] = pkg
    sys.modules["comfy_extras.nodes_frame_interpolation"] = mod
    return Loader


def test_models():
    install_comfy(["film_net_fp16.safetensors", fs.DEFAULT_MODEL,
                   "rife_v4.25.safetensors"])
    names = fs.model_list()
    assert names[0] == fs.DEFAULT_MODEL and len(names) == 3, names
    fs.check_model("rife_v4.25.safetensors")
    for bad in ("nope.safetensors", fs.NO_MODELS):
        try:
            fs.check_model(bad)
        except ValueError as e:
            assert "models/frame_interpolation" in str(e), str(e)
        else:
            raise AssertionError("missing model accepted: " + bad)
    install_comfy([])
    assert fs.model_list() == [fs.NO_MODELS]
    print("models: the default listed first, a missing one refused, a "
          "placeholder when the folder is empty")


def test_comfy_nodes():
    loader = install_comfy([fs.DEFAULT_MODEL])
    a = fs._load(fs.DEFAULT_MODEL)
    b = fs._load(fs.DEFAULT_MODEL)
    assert a == b == "patcher:" + fs.DEFAULT_MODEL and loader.calls == [
        fs.DEFAULT_MODEL], "loaded once, through ComfyUI's own loader"
    assert fs._first_output(NodeOutput(5)) == 5
    assert fs._first_output((6,)) == 6
    for loader_sig, runner_sig, needle in (
            ("bad", "good", "FrameInterpolationModelLoader.execute takes"),
            ("good", "bad", "FrameInterpolate.execute takes")):
        install_comfy([fs.DEFAULT_MODEL], loader_sig, runner_sig)
        try:
            fs._nodes()
        except RuntimeError as e:
            assert needle in str(e) and "have changed" in str(e), str(e)
        else:
            raise AssertionError("changed node accepted: " + needle)
    sys.modules.pop("comfy_extras", None)
    sys.modules["comfy_extras.nodes_frame_interpolation"] = None
    fs._NODES.clear()
    try:
        fs._nodes()
    except RuntimeError as e:
        assert "0.20.1" in str(e), str(e)
    else:
        raise AssertionError("missing nodes accepted")
    sys.modules.pop("comfy_extras.nodes_frame_interpolation", None)
    print("ComfyUI nodes: loaded through ComfyUI's loader once, changed or "
          "missing nodes refused, both output shapes read")


def main():
    test_stitching()
    test_cut_detection()
    test_cut_stitching()
    test_paths()
    test_lazy()
    test_run_length()
    test_contract()
    test_quiet()
    test_multiplier()
    test_models()
    test_comfy_nodes()
    print("frame smooth test passed")


if __name__ == "__main__":
    main()
