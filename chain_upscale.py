"""Tiled refine of an upscaled chain clip, with chain noise built in.

Used by H3 Chain Upscale (upscale_pass.py). Not a node of its own.

WHAT IT DOES

Re-samples an already upscaled H3 clip in tiles, so a 1280x1280 clip fits
in memory, and gives every clip of a chain matching noise in the frames
it shares with the clip before it.

    tiles      worked out automatically from token_budget: the fewest
               equal tiles whose single forward fits the budget, split
               along the long side first. Nothing to set by hand.
    joint      every tile takes ONE step, the tiles are merged back into
               one picture, then the next step starts from that merged
               picture. The tiles never get the chance to drift apart,
               so there is no seam between them to hide.
    noise      one noise pattern for the whole clip, cut per tile, so
               tiles agree where they overlap. The pattern comes from the
               chain timeline (see chain_noise.py): the first
               overlap_frames of clip N get exactly the noise the last
               overlap_frames of clip N-1 got, so both upscales draw
               nearly the same detail in the frames the join fades across.
    audio      carried through untouched. The refine does not re-sample
               sound.
    pinned     for every clip after the first, the caller adds the
               previous clip's finished upscale of the frames the two share
               to the conditioning as pinned keyframes, the way Motion
               Context pins a low-res clip. The model reads that detail
               clean and refines this clip to continue it. Pinned steps
               cost tokens like any other, so they are counted when the
               tiles are worked out.

CREDIT

The grid solver, the shared noise field and the joint stepping are
ported from Comfyui-MMH3-UltimateUpscale by bbaudio-2025 (MIT License),
in the form found in a fork of it that added auto tiling and joint
steps. The keyframe cropping and reference clean-up come from the same
source.
"""

import logging
import math

import torch

import comfy.model_management
import comfy.nested_tensor
import comfy.samplers
import comfy.utils
import latent_preview

from .chain_noise import ChainNoise
from .tile_plan import (  # noqa: F401  (TOKEN_CEILING is re-exported)
    TOKEN_CEILING,
    solve_grid,
    tokens_per_forward,
)

_LOG = logging.getLogger("h3_motion_context")



# ===========================================================================
# grid
# ===========================================================================

def axis_tiles(size, tile, overlap):
    """Origins, lengths and per-seam overlaps along one axis (latent cells)."""
    if size <= tile:
        return [0], [size], [0]
    step = tile - overlap
    n = math.ceil((size - overlap) / step)
    if (n - 1) * step + tile < size:
        n += 1
    starts = [i * step for i in range(n)]
    lens = [min(tile, size - s) for s in starts]
    ovl = [0] * n
    for i in range(1, n):
        ovl[i] = max(0, starts[i - 1] + lens[i - 1] - starts[i])
    return starts, lens, ovl


def feather(tr, tc, ovh, ovw, top, left, bottom, right, device):
    """1 inside the tile, raised-cosine ramp to 0 on edges with a neighbour."""
    def ramp(n, rising):
        i = torch.arange(n, device=device, dtype=torch.float32)
        w = 0.5 * (1.0 - torch.cos(math.pi * i / n))
        return w if rising else torch.flip(w, (0,))

    m = torch.ones((tr, tc), device=device, dtype=torch.float32)
    if left and ovw > 0:
        m[:, :ovw] *= ramp(min(ovw, tc), True)[None, :]
    if right and ovw > 0:
        m[:, -ovw:] *= ramp(min(ovw, tc), False)[None, :]
    if top and ovh > 0:
        m[:ovh, :] *= ramp(min(ovh, tr), True)[:, None]
    if bottom and ovh > 0:
        m[-ovh:, :] *= ramp(min(ovh, tr), False)[:, None]
    return m


# ===========================================================================
# conditioning
# ===========================================================================

def clean_refs(cond):
    """Make reference block metadata agree with the latents they carry.

    The layout reserves rows from the metadata and the model fills them
    from the real latents; if those disagree, sampling crashes with a row
    count mismatch. Visual blocks without a latent are dropped.
    """
    out = []
    for tensor, d in cond:
        nd = dict(d)
        refs = nd.get("minimax_refs")
        if refs:
            fixed = []
            for blk in refs:
                nb = dict(blk)
                lt = nb.get("latent")
                if lt is None:
                    if nb.get("kind") in ("image", "video", "video_audio"):
                        continue
                    fixed.append(nb)
                    continue
                nb["latent_h"] = int(lt.shape[3])
                nb["latent_w"] = int(lt.shape[4])
                if nb.get("kind") in ("video", "video_audio"):
                    nb["latent_t"] = int(lt.shape[2])
                fixed.append(nb)
            nd["minimax_refs"] = fixed
        out.append([tensor, nd])
    return out


def crop_keyframes(cond, src_h, src_w, r0, c0, tr, tc):
    """Cut every keyframe's picture down to this tile (resizing it first if
    it was made at a different size)."""
    out = []
    for tensor, d in cond:
        nd = dict(d)
        kfs = nd.get("minimax_keyframes")
        if kfs:
            cut = []
            for kf in kfs:
                nk = dict(kf)
                lt = kf.get("latent")
                if lt is not None:
                    if lt.shape[3] != src_h or lt.shape[4] != src_w:
                        b, c, t, h, w = lt.shape
                        lt = torch.nn.functional.interpolate(
                            lt.to(torch.float32).reshape(b * t, c, h, w),
                            size=(src_h, src_w), mode="bilinear",
                            align_corners=False).reshape(b, c, t, src_h, src_w)
                    nk["latent"] = lt[:, :, :, r0:r0 + tr, c0:c0 + tc].contiguous()
                cut.append(nk)
            nd["minimax_keyframes"] = cut
        out.append([tensor, nd])
    return out


# ===========================================================================
# sampling
# ===========================================================================

class _GivenNoise:
    """Hands back a noise tensor made earlier."""

    def __init__(self, seed, noise):
        self.seed = seed
        self._noise = noise

    def generate_noise(self, input_latent):
        return self._noise


class _NoNoise:
    """Zero noise: every step after the first continues from the picture."""

    def __init__(self, seed):
        self.seed = seed

    def generate_noise(self, input_latent):
        t = input_latent["samples"]
        return comfy.nested_tensor.NestedTensor(
            tuple(torch.zeros_like(x) for x in t.tensors))


def _guider(model, cond, negative, cfg):
    g = comfy.samplers.CFGGuider(model)
    if negative is not None:
        g.set_conds(cond, negative)
        g.set_cfg(cfg)
    else:
        g.inner_set_conds({"positive": cond})
    return g


def _sample(piece, cond, model, noise, sampler, sigmas, negative, cfg):
    latent = dict(piece)
    guider = _guider(model, cond, negative, cfg)
    x0 = {}
    callback = latent_preview.prepare_callback(
        guider.model_patcher, sigmas.shape[-1] - 1, x0)
    out = guider.sample(
        noise.generate_noise(latent), latent["samples"], sampler, sigmas,
        denoise_mask=latent.get("noise_mask"), callback=callback,
        disable_pbar=not comfy.utils.PROGRESS_BAR_ENABLED, seed=noise.seed)
    return out.to(comfy.model_management.intermediate_device())


def keyframe_steps(cond):
    """Latent steps the conditioning's pinned keyframes add to every
    forward: each one's own time length."""
    most = 0
    for _, d in cond:
        total = 0
        for kf in d.get("minimax_keyframes") or []:
            lt = kf.get("latent")
            if lt is not None and getattr(lt, "ndim", 0) == 5:
                total += int(lt.shape[2])
        most = max(most, total)
    return most


def refine_tiled(model, conditioning, sampler, sigmas, video, audio,
                 chain_seed, clip_index, timeline_start, overlap_steps,
                 token_budget, tile_overlap, min_tile_size, negative=None,
                 cfg=1.0, held=None, protection=None):
    """Re-sample an upscaled clip in jointly stepped tiles. Returns video.

    video is [1,C,T,H,W], audio [1,32,2,T]. The audio rides along frozen
    and comes back untouched. timeline_start is the chain timeline step
    this clip starts at (upscale_plan.timeline_start). Keyframes on the
    conditioning are cut down to each tile, and their steps are counted
    in the token budget.

    held, when given, is latent steps [1,C,k,H,W] (the previous clip's
    finished upscale of the overlap) written into this clip's first k steps
    and locked with a noise mask of 0. H3's own inpaint path hands mask-0
    frames to the model 99.9% clean at its condition timestep, the same as
    a pinned keyframe, but inside the clip, so they cost no extra tokens.
    They are written back clean after every step, so they come out exact.

    protection, when given with held, is another pack's guard for the held
    steps (see UPSCALE_BADGE in upscale_pass.py). It is asked two things and
    does the rest itself: start(model, held) returns the model to sample with
    and the held steps to show the model while sampling; tile(model, mask,
    step, r0, c0, tr, tc) returns the model and the video noise mask for
    one tile's step. The real held steps always go back into the output.
    """
    prefix = "h3_motion_context: chain upscale"
    if video.shape[0] != 1:
        raise ValueError("%s: one clip at a time (batch 1)" % prefix)
    if int(tile_overlap) % 32 or int(min_tile_size) % 32:
        raise ValueError("%s: tile_overlap and min_tile_size must be "
                         "multiples of 32" % prefix)
    _, c, t, h, w = (int(x) for x in video.shape)
    if overlap_steps * 2 >= t:
        raise ValueError("%s: %d latent steps is too short for the pin"
                         % (prefix, t))

    k_held = 0
    if held is not None:
        k_held = int(held.shape[2])
        if tuple(held.shape[:2]) != (1, c) or \
                tuple(held.shape[3:]) != (h, w) or not 0 < k_held < t:
            raise ValueError(
                "%s: the held head is shaped %s, this clip %s. They have to "
                "match apart from length." % (prefix, tuple(held.shape),
                                              tuple(video.shape)))
        held = held.to(device=video.device, dtype=video.dtype)

    cond = clean_refs(conditioning)
    pinned_steps = keyframe_steps(cond)
    t_tokens = t + pinned_steps
    got = solve_grid(w * 16, h * 16, t_tokens, int(tile_overlap),
                     int(token_budget), int(min_tile_size))
    if got is None:
        raise ValueError(
            "%s: no grid up to 9x9 fits %d tokens on a %dx%dpx clip of %d "
            "latent steps (%d pinned). Raise token_budget or lower "
            "min_tile_size." % (prefix, int(token_budget), w * 16, h * 16,
                                t_tokens, pinned_steps))
    gr, gc, tw_px, th_px, ow_px, oh_px = got
    rows, trows, rovl = axis_tiles(h, th_px // 16, oh_px // 16)
    cols, tcols, covl = axis_tiles(w, tw_px // 16, ow_px // 16)
    odd = [x * 16 for x in tcols + trows if x % 2]
    if odd:
        raise ValueError("%s: tile side %s is not a multiple of 32px"
                         % (prefix, ", ".join("%dpx" % v for v in odd)))

    dev = video.device
    nr, nc = len(rows), len(cols)
    tiles = []
    for i in range(nr):
        for j in range(nc):
            r0, c0, tr, tc = rows[i], cols[j], trows[i], tcols[j]
            m = feather(tr, tc, rovl[i] or oh_px // 16, covl[j] or ow_px // 16,
                        top=i > 0, left=j > 0, bottom=i < nr - 1,
                        right=j < nc - 1, device=dev)
            tiles.append({"r0": r0, "c0": c0, "tr": tr, "tc": tc,
                          "cond": crop_keyframes(cond, h, w, r0, c0, tr, tc),
                          "mask": m[None, None, None]})

    chain = ChainNoise(chain_seed, clip_index, timeline_start, overlap_steps)
    nv_full = chain._video(video)
    na_full = chain._audio(audio)
    steps = max(1, len(sigmas) - 1)
    _LOG.info("%s: refine %dx%dpx, %d latent steps (+%d pinned), %dx%d "
              "tiles of %dx%dpx (overlap w=%d h=%d), %d tokens per forward "
              "(budget %d), %d step(s) stepped together", prefix, w * 16,
              h * 16, t, pinned_steps, gr, gc, tw_px, th_px, ow_px, oh_px,
              tokens_per_forward(tw_px, th_px, t_tokens), int(token_budget),
              steps)
    if k_held:
        _LOG.info("%s: latent steps 0..%d held from the previous clip's "
                  "upscale with a noise mask of 0, no extra tokens", prefix,
                  k_held - 1)

    # H3MC-HOOK: another pack's upscale protection (upscale_pass.py,
    # UPSCALE_BADGE). start() runs before the held steps are written into x,
    # and `shown` (not `held`) is what goes into x while sampling.
    guard = protection if k_held else None
    shown = held
    if guard is not None:
        # what the model sees in the held steps while sampling; the output
        # gets the real ones back below
        model, shown = guard.start(model, held)
        shown = shown.to(device=video.device, dtype=video.dtype)
    x = video
    if k_held:
        x = video.clone()
        x[:, :, :k_held] = shown
    frozen = torch.zeros((1, 32, 2, int(audio.shape[-1])),
                         device=audio.device, dtype=audio.dtype)
    zero = _NoNoise(chain.seed)
    for step in range(len(sigmas) - 1):
        pair = sigmas[step:step + 2]
        acc = torch.zeros_like(x, dtype=torch.float32)
        wsum = torch.zeros((1, 1, 1, h, w), device=dev, dtype=torch.float32)
        for td in tiles:
            r0, c0, tr, tc = td["r0"], td["c0"], td["tr"], td["tc"]
            xt = x[:, :, :, r0:r0 + tr, c0:c0 + tc].contiguous()
            if k_held:
                # full latent shape, 0 on the held steps
                mv = torch.ones((1, c, t, tr, tc), device=dev,
                                dtype=torch.float32)
                mv[:, :, :k_held] = 0.0
            else:
                mv = torch.ones((1, 1, 1, tr, tc), device=dev,
                                dtype=torch.float32)
            # H3MC-HOOK: tile() runs before `piece` is built, so the mask it
            # returns is the one the sampler gets, and tile_model is what
            # _sample uses.
            tile_model = model
            if guard is not None:
                tile_model, mv = guard.tile(model, mv, step, r0, c0, tr, tc)
            piece = {
                "samples": comfy.nested_tensor.NestedTensor((xt, audio)),
                "noise_mask": comfy.nested_tensor.NestedTensor((mv, frozen)),
            }
            if step == 0:
                nv = nv_full[:, :, :, r0:r0 + tr, c0:c0 + tc].contiguous()
                n = _GivenNoise(chain.seed, comfy.nested_tensor.NestedTensor(
                    (nv, na_full)))
            else:
                n = zero
            out = _sample(piece, td["cond"], tile_model, n, sampler, pair,
                          negative, cfg)
            ot = out.tensors[0].to(device=dev, dtype=torch.float32)
            acc[:, :, :, r0:r0 + tr, c0:c0 + tc] += ot * td["mask"]
            wsum[:, :, :, r0:r0 + tr, c0:c0 + tc] += td["mask"][:, :, 0]
        x = (acc / wsum.clamp(min=1e-8)).to(dtype=video.dtype)
        if k_held:
            # back to clean, so the next step and the output see the real
            # frames, not whatever noise the step left on them
            x[:, :, :k_held] = shown

    # H3MC-HOOK: the real held steps go back into the output, so nothing
    # the protection showed the model is left in the saved clip.
    if guard is not None:
        x[:, :, :k_held] = held      # the real held steps, exact
    if hasattr(model, "clone_base_uuid"):
        # off the graphics card while this copy is still alive: the caller
        # throws the copy away, and a copy dropped while loaded leaves its
        # weights on the card for good. In Nexus on 24 and 32 GB the RAM
        # copy stays
        from .vram import let_go
        let_go(model)
    return x
