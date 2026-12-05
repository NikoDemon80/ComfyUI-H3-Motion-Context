"""48 fps: a made-up frame between every pair, from ComfyUI's own models.

H3 makes 24 fps. A frame interpolation model (RIFE or FILM, in
models/frame_interpolation) can draw the frame halfway between each pair,
which doubles the frame rate. ComfyUI ships both, with two nodes: Load
Frame Interpolation Model and Run Frame Interpolation Model
(comfy_extras/nodes_frame_interpolation.py, ComfyUI 0.20.1 and newer).
This module calls those two nodes' own code. No RIFE or FILM code lives
in this pack, and nothing in ComfyUI is changed.

Run Frame Interpolation Model wants every frame of a clip in RAM at once,
before and after, as float32: about 56 GB for 957 frames at 1280x1280.
So it is handed short, overlapping runs of frames instead. A run of K+1
frames comes back as 2K+1; each run starts on the frame the one before
ended on, and that shared frame is kept once. The result is exactly what
one run over the whole clip gives, with a few frames in RAM at a time.

The model makes nothing after the last frame, so N frames come back as
2N - 1. The last frame is shown twice, which makes it 2N: twice the
frames at twice the rate is the same length, so the sound stays in sync.

A hard cut inside a clip would get one frame that blends two scenes. So
each pair is compared first, on small copies with brightness taken out
(a strobe or flash is not a cut). At a cut the pair never goes to the
model: the frame before the cut is shown twice instead. The count is the
same either way.

Torch is only imported when frames are actually smoothed, so the
stitching can be tested on its own (tests/_frame_smooth_test.py).
"""

import contextlib
import inspect
import logging
import os
import sys

import numpy as np

_LOG = logging.getLogger("h3_motion_context")

PREFIX = "h3_motion_context: 48 fps"
FOLDER = "frame_interpolation"
RATES = ("24", "48")
DEFAULT_MODEL = "rife_v4.26_heavy.safetensors"
NO_MODELS = "(no models in models/frame_interpolation)"

# RAM for one run of frames, before and after, as float32. A run is never
# shorter than MIN_RUN pairs, so a very large frame still makes progress,
# and never longer than MAX_RUN.
RUN_BYTES = 1536 * 1024 * 1024
MIN_RUN = 2
MAX_RUN = 64


def multiplier(rate):
    """2 for "48", 1 for "24"."""
    rate = str(rate)
    if rate not in RATES:
        raise ValueError("%s: frame rate must be 24 or 48, got %r."
                         % (PREFIX, rate))
    return 2 if rate == "48" else 1


def model_list():
    """The models in models/frame_interpolation, the default first. A
    single placeholder when there are none, so the setting still loads."""
    try:
        import folder_paths
        names = list(folder_paths.get_filename_list(FOLDER))
    except Exception:          # an older ComfyUI without the folder
        names = []
    if not names:
        return [NO_MODELS]
    if DEFAULT_MODEL in names:
        names.remove(DEFAULT_MODEL)
        names.insert(0, DEFAULT_MODEL)
    return names


def check_model(name):
    """Refuse, saying why, when the chosen model is not there."""
    if name == NO_MODELS or name not in model_list():
        raise ValueError(
            "%s: no frame interpolation model %r. Put a RIFE or FILM model "
            "(for example %s) in ComfyUI/models/%s, or set Frame rate to 24."
            % (PREFIX, name, DEFAULT_MODEL, FOLDER))


def run_length(height, width):
    """Pairs of frames per run, sized so one run stays near RUN_BYTES.

    A run of K pairs holds K+1 frames going in and 2K+1 coming out."""
    frame = int(height) * int(width) * 3 * 4
    return max(MIN_RUN, min(MAX_RUN, RUN_BYTES // max(1, 3 * frame)))


def _rgb(frame):
    if isinstance(frame, (str, bytes, os.PathLike)):
        from PIL import Image
        with Image.open(frame) as image:
            return np.asarray(image.convert("RGB"))
    return np.asarray(frame)


# ===========================================================================
# scene cuts: a hard cut inside a clip is held, not blended
# ===========================================================================

# A frame is shrunk to CUT_WIDTH px wide before it is compared, so the
# check costs a fraction of a millisecond. A pair is a scene cut when the
# picture's layout no longer lines up at all (CUT_LAYOUT_ALONE, a cut
# between two shots of the same set), or lines up poorly (CUT_LAYOUT) AND
# its colors have changed too (CUT_COLOR). Brightness is taken out of
# both, so a strobe or flash on the same scene is not a cut. Provisional
# values, to be set from real H3 clips with tests/cut_probe.py.
CUT_WIDTH = 64
CUT_LAYOUT_ALONE = 0.25
CUT_LAYOUT = 0.5
CUT_COLOR = 0.5
# a frame this flat (a fade to black, a white flash) has no layout to
# compare, so it is never called a cut
CUT_FLAT = 0.02
LUMA = np.array([0.299, 0.587, 0.114], np.float32)


def signature(frame):
    """What a frame is compared by: its layout with brightness and
    contrast taken out, its spread of brightness, and its spread of
    colors with brightness taken out."""
    from PIL import Image
    image = Image.fromarray(np.asarray(frame, np.uint8))
    h = max(8, int(round(CUT_WIDTH * image.height / float(image.width))))
    small = np.asarray(image.resize((CUT_WIDTH, h), Image.BILINEAR),
                       np.float32) / 255.0
    luma = small @ LUMA
    spread = float(luma.std())
    layout = (luma - luma.mean()) / max(spread, 1e-3)
    total = small.sum(axis=2) + 1e-3
    colors, _, _ = np.histogram2d(
        (small[..., 0] / total).ravel(), (small[..., 1] / total).ravel(),
        bins=8, range=[[0.0, 1.0], [0.0, 1.0]])
    colors /= max(colors.sum(), 1.0)
    return layout, spread, colors


def compare(a, b):
    """(layout match, color match) between two signatures, each 0 to 1,
    1 for the same picture."""
    layout = float(np.mean(a[0] * b[0]))
    color = float(np.minimum(a[2], b[2]).sum())
    return layout, color


def is_cut(a, b):
    """True when signature b starts a new scene after signature a."""
    if a[1] < CUT_FLAT or b[1] < CUT_FLAT:
        return False
    layout, color = compare(a, b)
    return layout < CUT_LAYOUT_ALONE or (layout < CUT_LAYOUT
                                         and color < CUT_COLOR)


# ===========================================================================
# stitching: torch-free
# ===========================================================================

def smooth(frames, run, pairs=None, cuts=None):
    """Every frame with a made-up one after it: 2N frames for N.

    frames is an iterable of RGB uint8 arrays [H, W, 3] or PNG paths.
    run(list of K+1 arrays) returns the 2K+1 frames ComfyUI's model makes
    for them, the originals in place. pairs is how many pairs go into one
    run, sized from the frame when not given. Yields uint8 arrays, a few
    in RAM at a time.

    At a scene cut the pair is never handed to the model: the frame
    before the cut is shown twice instead of a blend of two scenes. The
    count is the same either way. cuts, a list, gets the number of each
    frame that starts a new scene.
    """
    it = iter(frames)
    try:
        first = _rgb(next(it))
    except StopIteration:
        return
    if pairs is None:
        pairs = run_length(first.shape[0], first.shape[1])
    pairs = max(1, int(pairs))
    held = [first]
    mark = signature(first)
    index = 0
    for item in it:
        frame = _rgb(item)
        index += 1
        now = signature(frame)
        if is_cut(mark, now):
            # finish the run at the frame before the cut, then hold that
            # frame in place of an in-between
            for out in _run(run, held):
                yield out
            yield held[-1]
            if cuts is not None:
                cuts.append(index)
            held = [frame]
        else:
            held.append(frame)
            if len(held) == pairs + 1:
                out = _run(run, held)
                # the run's last frame starts the next run, so it is not
                # given out yet
                for f in out[:-1]:
                    yield f
                held = [held[-1]]
        mark = now
    out = _run(run, held)
    for f in out:
        yield f
    # nothing comes after the last frame: show it twice, so the clip is
    # exactly twice as many frames and stays as long as its sound
    yield out[-1]


def _run(run, held):
    """The run for these frames, checked; one frame needs no run."""
    if len(held) == 1:
        return [held[0]]
    return _checked(run(held), held)


def _checked(out, given):
    """The pack's contract with Run Frame Interpolation Model: K+1 frames
    in, 2K+1 out, the same size. Anything else means ComfyUI changed it,
    and a video made from it would be wrong, so the run stops."""
    out = list(out)
    want = 2 * len(given) - 1
    if len(out) != want:
        raise RuntimeError(
            "%s: ComfyUI's Run Frame Interpolation Model returned %d frames "
            "for %d. This pack expects %d (one between each pair), so "
            "ComfyUI has changed how it works. Set Frame rate to 24, and "
            "update this pack." % (PREFIX, len(out), len(given), want))
    size = tuple(given[0].shape)
    for frame in out:
        if tuple(np.shape(frame)) != size:
            raise RuntimeError(
                "%s: ComfyUI's Run Frame Interpolation Model returned a "
                "%s frame for a %s one. Set Frame rate to 24, and update "
                "this pack." % (PREFIX, tuple(np.shape(frame)), size))
    return out


# ===========================================================================
# ComfyUI's own frame interpolation nodes
# ===========================================================================

_NODES = []
_LOADED = {}


def _nodes():
    """(Load Frame Interpolation Model, Run Frame Interpolation Model), as
    ComfyUI defines them, checked once. Refuses, saying what moved, when
    they are missing or no longer take what this pack hands them."""
    if _NODES:
        return _NODES[0]
    try:
        from comfy_extras import nodes_frame_interpolation as fi
    except ImportError as error:
        raise RuntimeError(
            "%s: this ComfyUI has no frame interpolation nodes (added in "
            "ComfyUI 0.20.1). Update ComfyUI, or set Frame rate to 24."
            % PREFIX) from error
    loader = getattr(fi, "FrameInterpolationModelLoader", None)
    runner = getattr(fi, "FrameInterpolate", None)
    problems = []
    for cls, name, wanted in (
            (loader, "FrameInterpolationModelLoader", ("model_name",)),
            (runner, "FrameInterpolate",
             ("interp_model", "images", "multiplier"))):
        execute = getattr(cls, "execute", None)
        if execute is None:
            problems.append("%s.execute is missing" % name)
            continue
        try:
            params = tuple(inspect.signature(execute).parameters)
        except (TypeError, ValueError):
            params = ()
        if params[-len(wanted):] != wanted:
            problems.append("%s.execute takes %s, not %s"
                            % (name, ", ".join(params) or "nothing",
                               ", ".join(wanted)))
    if problems:
        raise RuntimeError(
            "%s: ComfyUI's frame interpolation nodes have changed (%s). Set "
            "Frame rate to 24, and update this pack."
            % (PREFIX, "; ".join(problems)))
    _NODES.append((loader, runner))
    return _NODES[0]


def _first_output(result):
    """The first output of a node's execute. Newer nodes hand back an
    io.NodeOutput; older ones a tuple."""
    for name in ("result", "args", "outputs"):
        value = getattr(result, name, None)
        if isinstance(value, (list, tuple)) and value:
            return value[0]
    if isinstance(result, (list, tuple)) and result:
        return result[0]
    if isinstance(result, dict) and result.get("result"):
        return result["result"][0]
    raise RuntimeError(
        "%s: could not read what ComfyUI's frame interpolation node "
        "returned (%s). Set Frame rate to 24, and update this pack."
        % (PREFIX, type(result).__name__))


def _load(name):
    """The model, loaded by ComfyUI's own loader, once per model."""
    check_model(name)
    if name not in _LOADED:
        loader, _ = _nodes()
        _LOADED.clear()          # one model at a time
        _LOADED[name] = _first_output(loader.execute(name))
    return _LOADED[name]


@contextlib.contextmanager
def _quiet():
    """Hide the console progress bar Run Frame Interpolation Model prints
    on every run. It writes to stderr, so stderr goes nowhere while it
    runs and comes straight back after, even when the run fails. A
    failure is raised, not printed, so it still stops the node with its
    reason, and ComfyUI's own log lines are unaffected."""
    with open(os.devnull, "w") as sink:
        saved = sys.stderr
        sys.stderr = sink
        try:
            yield
        finally:
            sys.stderr = saved


def comfy_run(name):
    """A run function for smooth(), backed by ComfyUI's own nodes."""
    _, runner = _nodes()
    model = _load(name)

    def run(frames):
        import torch

        try:
            import comfy.model_management as mm
            mm.throw_exception_if_processing_interrupted()
        except ImportError:
            pass
        images = torch.from_numpy(np.stack(frames)).float().div_(255.0)
        with _quiet():
            out = _first_output(runner.execute(model, images, 2))
        out = out.float().clamp_(0.0, 1.0).mul_(255.0).add_(0.5)
        out = out.to(device="cpu", dtype=torch.uint8).numpy()
        del images
        return [out[k] for k in range(out.shape[0])]
    return run


def smoothed(frames, name, label="clip"):
    """frames at 48 fps, with ComfyUI's model `name`: 2N frames for N.
    Scene cuts are held, and logged under label."""
    cuts = []
    for frame in smooth(frames, comfy_run(name), cuts=cuts):
        yield frame
    if cuts:
        _LOG.info("%s: %s: %d scene cut%s held, not blended, at frame%s %s",
                  PREFIX, label, len(cuts), "" if len(cuts) == 1 else "s",
                  "" if len(cuts) == 1 else "s",
                  ", ".join(str(c + 1) for c in cuts))
