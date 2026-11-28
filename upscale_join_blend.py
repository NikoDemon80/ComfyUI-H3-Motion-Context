"""Close the join a second, separate upscale pass reopens.

Used by H3 Chain Upscale. Not a node of its own.

WHY THIS EXISTS

A chain made at low resolution joins cleanly: each clip continues from
the pinned tail of the one before it. Upscaling breaks that. Every clip
goes through its own upscale pass, and each pass invents its own fine
detail and nudges color and contrast a little. Neither pass sees the
other, so the join cuts from clip A as A's upscaler imagined it to clip B
as B's upscaler imagined it, and the change shows.

The low-res overlap is what makes this fixable. Clip B's first frames
are its regenerated copy of clip A's last frames, and the pin comes back
at about 0.997 correlation, so after upscaling both clips hold a
near-identical rendering of the same moments. Those overlap frames are
the only place both clips exist, so the crossfade happens there: across
the overlap this fades from A's upscaled tail to B's own upscale, and
everything after the overlap is left alone.

In the joined movie, clip A's copy of the overlap is dropped and B's
blended head is shown (see upscale_plan.py).

WHY IT IS DONE IN LATENT STEPS

H3 packs picture frames into latent steps in a repeating 1,4,4,4,4
pattern, so 22 frames is 7 steps, not 22 rows. The blend weight for each
step is taken from the middle of the frames it covers. The previous
clip's last steps have to cover the same frame counts as this clip's
first steps, which holds for every length on the sync list (73, 124,
175, 226, 277, 328, 379) and is checked anyway.
"""

from .refine_blend import FRAME_PER_TOKEN, nearest_valid, steps_for_frames

PREFIX = "h3_motion_context: chain upscale"


def step_lengths(total_steps):
    """Pixel frames covered by each latent step, in order."""
    return [FRAME_PER_TOKEN[k % 5] for k in range(int(total_steps))]


def overlap_weights(head_lengths, overlap, curve):
    """How much of THIS clip each overlap step takes (0 = all previous)."""
    out, frame = [], 0
    for size in head_lengths:
        x = (frame + size / 2.0) / float(overlap)
        x = 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)
        if curve == "smooth":
            x = x * x * (3.0 - 2.0 * x)
        out.append(x)
        frame += size
    return out


def blend_head(c_vid, p_vid, overlap, curve):
    """Fade this clip's head from the previous clip's upscaled tail.

    Both are [1,C,T,H,W] video latents at the same size. Returns
    (blended video, per-step weights). Used with refine off; with refine
    on, the refine holds the previous clip's frames itself (a noise mask
    of 0, see chain_upscale.refine_tiled) and nothing is blended.
    """
    overlap = int(overlap)
    head_steps = steps_for_frames(overlap)
    if head_steps is None:
        raise ValueError(
            "%s: %d frames is not a whole number of latent steps. Use the "
            "Motion Context context_length (5, 22, 39, 56). Nearest that "
            "are: %s." % (PREFIX, overlap,
                          ", ".join(str(x) for x in nearest_valid(overlap))))
    total = int(c_vid.shape[2])
    lengths = step_lengths(total)
    if head_steps * 2 >= total:
        raise ValueError(
            "%s: this clip has %d latent steps, too short for a %d frame "
            "overlap" % (PREFIX, total, overlap))
    if tuple(p_vid.shape[:2]) != tuple(c_vid.shape[:2]) or \
            tuple(p_vid.shape[3:]) != tuple(c_vid.shape[3:]):
        raise ValueError(
            "%s: the previous clip's upscale is shaped %s and this one %s. "
            "They must match apart from length, so every clip of a chain "
            "needs the same scale." % (PREFIX, tuple(p_vid.shape),
                                       tuple(c_vid.shape)))
    p_total = int(p_vid.shape[2])
    p_tail = step_lengths(p_total)[p_total - head_steps:]
    if p_total < head_steps or p_tail != lengths[:head_steps]:
        raise ValueError(
            "%s: the previous clip's last %d frames do not fall on the same "
            "latent steps as this clip's first %d. Use a length from the "
            "sync list: 73, 124, 175, 226, 277, 328, 379."
            % (PREFIX, overlap, overlap))
    tail = p_vid[:, :, p_total - head_steps:].to(
        device=c_vid.device, dtype=c_vid.dtype)
    w = overlap_weights(lengths[:head_steps], overlap, curve)
    out = c_vid.clone()
    for k, wk in enumerate(w):
        out[:, :, k] = (1.0 - wk) * tail[:, :, k] + wk * c_vid[:, :, k]
    return out, w
