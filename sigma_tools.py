"""H3 Start Noise: the sigmas for a refine pass.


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
"""

import logging

_LOG = logging.getLogger("h3_motion_context")

# The model's noise curve is read from a fine "simple" schedule this long.
CURVE_STEPS = 1000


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


NODE_CLASS_MAPPINGS = {
    "MiniMaxH3StartNoise": MiniMaxH3StartNoise,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "MiniMaxH3StartNoise": "H3 Start Noise",
}
