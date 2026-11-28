"""Noise schedule tools: H3 Sigmas Tail and H3 Start Noise.

H3 START NOISE

A refine pass adds noise back onto a finished clip and cleans it again.
How much it changes the clip depends on how much noise it starts from.
The usual way to set that is BasicScheduler into SplitSigmas, keeping the
last step or two, but then the start is wherever the schedule happens to
have a level: with 8 steps at H3's sigma shift of 12 the levels run 100,
99, 97, 95, 92, 88, 80, 63 and then clean, so the last 1 step starts at
63%, the last 2 at 80%, and nothing in between is reachable. Changing the
main pass's step count moves them all.

H3 Start Noise takes the start as a percent, and the number of steps from
there to clean as its own setting. Two or more steps are spaced along the
model's own noise curve, the way the "simple" scheduler spaces any
schedule, so there is no scheduler to pick. Chain Upscale's refine uses
the same code. Tested: 63% with 4 steps; 5 to 7 steps barely changed
anything.

    model -> H3 Start Noise -> SamplerCustomAdvanced, sigmas
    (with noise added, on the finished latent)

H3 SIGMAS TAIL

EXPERIMENTAL

Every chained clip comes out a few percent crisper than the frames it was
pinned from, at every join, and on a face that reads as aging. FastH3's
schedule makes one large final step, from about 0.63 straight to zero,
and that last step settles nearly all of the fine detail. Starting it
from a slightly noisier point removes the extra crispness.

H3 Sigmas Tail reshapes only the last few noise levels before zero. The
first level, every level before the tail, and the final zero stay where
they are. Within the tail, each level is moved as a fraction of the
level just before the tail:

    new = anchor * (old / anchor) ** (1 / (1 + strength))

Positive strength lifts the tail toward the anchor, so less of the
schedule is spent at the lowest noise and the last step to zero is
larger. Negative strength does the opposite. Order is always kept, and
0.0 returns the schedule unchanged. The console shows the levels before
and after.

Tested: tail_steps 3, strength 0.5 stopped the per-join sharpening on
locked-off chains with a calm background, and kept faces from aging over
six clips. A busy, high-contrast background still crisps up slowly.

    BasicScheduler -> H3 Sigmas Tail -> SamplerCustomAdvanced, sigmas
"""

import logging

_LOG = logging.getLogger("h3_motion_context")

# The model's noise curve is read from a fine "simple" schedule this long.
CURVE_STEPS = 1000


def values_of(sigmas):
    return [float(v) for v in sigmas]


def same_kind(values, ref):
    """A schedule tensor like the one that came in."""
    if hasattr(ref, "new_tensor"):
        return ref.new_tensor(values)
    return values


def describe(values):
    return ", ".join("%.4f" % v for v in values)


def noise_steps(curve, start_noise, steps, prefix="h3_motion_context"):
    """Noise levels from start_noise (percent of the model's top noise)
    down to 0 in the given number of steps.

    curve is the model's own schedule, finely spaced and falling to 0,
    the "simple" schedule with its sigma shift in it. Steps are spaced
    evenly along it, the way "simple" spaces any schedule, so with two or
    more steps the levels follow the model's own curve and no scheduler
    has to be picked. With one step the curve does not matter: it goes
    straight from the start to clean.
    """
    curve = [float(x) for x in curve]
    pct = float(start_noise)
    run = int(steps)
    if not 0.0 < pct <= 100.0:
        raise ValueError("%s: Start noise is %g%%. Use 5 to 100."
                         % (prefix, pct))
    if run < 1:
        raise ValueError("%s: steps must be 1 or more." % prefix)
    if len(curve) < 2 or curve[-1] != 0.0:
        raise ValueError("%s: the model's noise schedule does not end at "
                         "0." % prefix)
    start = curve[0] * pct / 100.0
    # where the curve reaches the start, then even steps on to its end
    i0 = next(i for i, v in enumerate(curve) if v <= start)
    last = len(curve) - 1
    picks = [round(i0 + (last - i0) * k / run) for k in range(run + 1)]
    levels = [start] + [curve[i] for i in picks[1:]]
    # strictly falling: a level the curve repeats would be a step that does
    # nothing
    for k in range(1, len(levels) - 1):
        if levels[k] >= levels[k - 1]:
            raise ValueError("%s: %d steps from %g%% noise are too many for "
                             "the model's schedule. Use fewer."
                             % (prefix, run, pct))
    return levels


def start_noise_sigmas(model, start_noise, steps, prefix="h3_motion_context"):
    """The sigmas, from the model's own noise curve (its sigma shift is in
    it, because it is worked out from the model passed in)."""
    import torch
    import comfy.samplers
    curve = comfy.samplers.calculate_sigmas(
        model.get_model_object("model_sampling"), "simple",
        CURVE_STEPS).cpu()
    levels = noise_steps(curve.tolist(), start_noise, steps, prefix)
    _LOG.info("%s: starts at %g%% noise, %d step(s) to clean: %s",
              prefix, float(start_noise), int(steps), describe(levels))
    return torch.tensor(levels, dtype=curve.dtype)


class MiniMaxH3StartNoise:
    """Sigmas for a refine pass: a start noise in percent, and a step count
    to clean."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": ("MODEL", {
                    "tooltip": "The model the refine uses."}),
                "start_noise": ("FLOAT", {
                    "default": 63.0, "min": 5.0, "max": 100.0, "step": 1.0,
                    "round": False,
                    "tooltip": "How much the refine changes the clip, in "
                               "percent. Lower only sharpens; higher redraws "
                               "more, but faces and small things can change. "
                               "63 is the tested setting."}),
                "steps": ("INT", {
                    "default": 4, "min": 1, "max": 20,
                    "tooltip": "Steps to finish. 4 with 63% noise is the "
                               "tested setting; more barely changes "
                               "anything."}),
            },
        }

    RETURN_TYPES = ("SIGMAS",)
    RETURN_NAMES = ("sigmas",)
    FUNCTION = "build"
    CATEGORY = "sampling/custom_sampling/sigmas"
    DESCRIPTION = ("Settings for a refine pass: where it starts and how many "
                   "steps it takes. Replaces BasicScheduler and Split Sigmas "
                   "for the refine. Use with noise added.")

    def build(self, model, start_noise, steps):
        return (start_noise_sigmas(model, start_noise, steps,
                                   "h3_motion_context: start noise"),)


class MiniMaxH3SigmasTail:
    """Reshape only the lowest noise levels before the final zero."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "sigmas": ("SIGMAS", {
                    "tooltip": "The schedule from your scheduler."}),
                "tail_steps": ("INT", {
                    "default": 3, "min": 1, "max": 20,
                    "tooltip": "How many of the last noise levels to adjust. "
                               "3 on 8-step models, 1 on 6-step models."}),
                "strength": ("FLOAT", {
                    "default": 0.5, "min": -0.9, "max": 3.0, "step": 0.05,
                    "round": False,
                    "tooltip": "Above 0 adds less fine detail at the end. "
                               "0.5 is the tested setting. 0 changes "
                               "nothing."}),
            },
        }

    RETURN_TYPES = ("SIGMAS",)
    RETURN_NAMES = ("sigmas",)
    FUNCTION = "apply"
    CATEGORY = "sampling/custom_sampling/sigmas"
    DESCRIPTION = ("Experimental. Adjusts only the last few noise levels, so "
                   "each chained clip does not come out a little crisper "
                   "than the one before.")

    def apply(self, sigmas, tail_steps, strength):
        v = values_of(sigmas)
        if abs(strength) < 1e-9:
            return (sigmas,)
        # The levels to reshape: the last tail_steps above zero. The final
        # level is normally exactly 0 and is never touched.
        end = len(v) - 1 if v and v[-1] == 0.0 else len(v)
        start = max(1, end - int(tail_steps))
        if start >= end:
            _LOG.warning("h3_motion_context: sigmas tail: schedule too short "
                         "to reshape, passing it through")
            return (sigmas,)
        anchor = v[start - 1]
        if anchor <= 0:
            return (sigmas,)
        p = 1.0 / (1.0 + float(strength))
        out = list(v)
        for i in range(start, end):
            r = max(v[i], 0.0) / anchor
            out[i] = anchor * (r ** p)
        # keep strictly decreasing, in case of a flat stretch
        for i in range(start, end):
            if out[i] >= out[i - 1]:
                out[i] = out[i - 1] * 0.999
        _LOG.info("h3_motion_context: sigmas tail: reshaped the last %d "
                  "levels before zero at strength %.2f: %s -> %s",
                  end - start, strength, describe(v[start:end]),
                  describe(out[start:end]))
        return (same_kind(out, sigmas),)


NODE_CLASS_MAPPINGS = {
    "MiniMaxH3StartNoise": MiniMaxH3StartNoise,
    "MiniMaxH3SigmasTail": MiniMaxH3SigmasTail,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "MiniMaxH3StartNoise": "H3 Start Noise",
    "MiniMaxH3SigmasTail": "H3 Sigmas Tail (experimental)",
}
