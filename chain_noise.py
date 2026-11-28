"""Give the overlap the same noise in both clips of an upscale pass.

Used by the refine in H3 Chain Upscale. Not a node of its own.

WHY THIS EXISTS

A separate upscale pass invents fine detail, and that detail grows out of
the noise the sampler starts from. Clip 1's last frames and clip 2's
first frames show the same moments (the low-res pin made sure of that),
but each upscale gets its own unrelated noise, so each one invents its
own version of the small things: a person far away, clothes on a rack.
The join fades from one version to the other, and on small moving
details that fade is visible as a morph.

Same picture in, same noise, same model should give nearly the same
detail out. So this makes the noise for the overlap identical in both
clips.

HOW

The chain is treated as one long timeline. Each clip starts
(previous clip's length - overlap) further along than the one before.
The noise for every latent step is made from the chain seed plus that
step's position on the timeline, not its position inside the clip. Clip
1's last overlap steps and clip 2's first overlap steps sit at the same
timeline positions, so they get the same noise. Everywhere else every
clip gets different noise, as usual.

The caller works out where a clip starts from the real lengths of the
clips before it (upscale_plan.timeline_start), so clips of different
lengths line up too.

The upscale pass does not re-sample sound, so the audio half gets
ordinary noise from the chain seed and clip number.
"""

import logging

import torch

_LOG = logging.getLogger("h3_motion_context")

_MASK = (1 << 63) - 1
_GOLDEN = 0x9E3779B97F4A7C15


def _step_seed(chain_seed, absolute_step, salt=0):
    return (int(chain_seed) * 6364136223846793005
            + (int(absolute_step) + 1) * _GOLDEN + salt) & _MASK


class ChainNoise:
    """Noise for one clip, laid on the chain timeline."""

    def __init__(self, chain_seed, clip_index, start_step, overlap_steps):
        self.seed = int(chain_seed)
        self.clip_index = int(clip_index)
        self.start_step = int(start_step)
        self.overlap_steps = int(overlap_steps)

    def _video(self, video):
        b, c, t, h, w = (int(x) for x in video.shape)
        start = self.start_step
        rows = []
        for k in range(t):
            g = torch.Generator(device="cpu")
            g.manual_seed(_step_seed(self.seed, start + k))
            rows.append(torch.randn((b, c, h, w), generator=g,
                                    dtype=torch.float32))
        _LOG.info("h3_motion_context: chain noise: clip %d, timeline steps "
                  "%d-%d, first %d shared with the previous clip's %d it copies",
                  self.clip_index, start, start + t - 1, self.overlap_steps,
                  self.overlap_steps)
        return torch.stack(rows, dim=2)

    def _audio(self, audio):
        g = torch.Generator(device="cpu")
        g.manual_seed(_step_seed(self.seed, self.clip_index, salt=0xA0D10))
        return torch.randn(tuple(audio.shape), generator=g,
                           dtype=torch.float32)
