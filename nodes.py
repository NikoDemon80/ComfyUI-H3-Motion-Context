"""Hold previous-clip motion at the head of an H3 clip.

Wire it between a stock H3 conditioning node and the sampler:

    MiniMaxH3ImageToVideo / MiniMaxH3ReferenceToVideo (or the t2v path)
        -> H3 Motion Context
        -> guider / sampler

The held run is taken straight from the previous clip's latent when one
is wired, or encoded from its frames in one VAE call when not. Either way
each latent step stays one latent step, so the motion between frames
lives inside the latent instead of being implied across separate stills.
The run sits at the head of the delivered timeline, where the Trim node
removes it, and the held audio goes on this clip's own timeline, ending
at the join.

There are two ways to hold it (the hold setting):

    masked    the default. The run is written into this clip's own latent
              and locked with a noise mask of 0. H3 feeds mask-0 frames to
              the model clean at the condition timestep, the same as a
              pinned keyframe, but inside the clip: no extra tokens and no
              redraw. The sound is held the same way, from the first held
              frame to the previous clip's real end. The latent has to go
              through this node into the sampler's latent_image.
              Credit: Roycho (Geiru Context Suite), from seitanism
              (MultiRef).
    pinned    the run is pinned as extra keyframe rows. They cost tokens,
              and the model redraws them in the clip's own head, a little
              bright, then continues from that redraw. The only hold for
              chaining from frames instead of a latent.

Geiru drop drops the previous clip's last 17 frames so they are made
again. H3's last frames come out a little degraded, and the motion at the
end of a clip winds down, which can slow down or stiffen the motion after
the join in the next clip. Credit: Roycho, Geiru Context Suite.
It is set here and only here: the node's geiru_drop output carries it to
Trim, which cuts the dropped frames, and to Save Latent, which records it
for H3 Chain Upscale.

The choices that used to be widgets and had one right answer are
constants now (ENCODE_MODE, ANCHOR_MODE, AUDIO_MODE, CROP below), with the
losing branches kept so the failure they cause can be reproduced.
"""

import gc
import logging
import os
import re

import comfy.utils
import folder_paths
import node_helpers
import torch

try:
    from safetensors.torch import load_file as _st_load, save_file as _st_save
except ImportError:  # ComfyUI always ships safetensors; belt and braces
    _st_load = _st_save = None

from . import clip_record
from .layout_contract import ensure as _ensure_layout_contract
from .level_match import level_match
from .layout_contract import is_checked as _layout_checked

try:
    import torchaudio
except ImportError:
    torchaudio = None

_LOG = logging.getLogger("h3_motion_context")


def _ensure_layout_ok():
    """Prove ComfyUI still places anchors the way this pack needs, once.

    This used to install two runtime patches. ComfyUI 0.34.0 does natively
    what they existed to do, so the node now builds plain keyframe dicts
    and only has to check that the arithmetic behind them still holds. See
    layout_contract.py for what is checked and why it is not free.

    Run on first use rather than at import, same as the patches were: the
    pack sitting in custom_nodes should change nothing at all until you
    actually chain a clip. The cost is that a failure shows up on the
    first render instead of in the startup log.
    """
    _ensure_layout_contract("pinning a clip")


FRAME_PER_TOKEN = (1, 4, 4, 4, 4)
FPS = 24  # H3's native rate; audio latents run at 40 Hz, hence FRAME_RESCALE 5/3
FRAME_RESCALE = 5.0 / 3.0
AUDIO_HZ = 40.0

# Run lengths the video VAE's downscale formula max(1, (n - 5) // 17 * 5 + 2)
# actually distinguishes. Anything between two grid points encodes to the same
# number of latent steps as the lower one, but the steps then cover the FIRST
# `covered` frames of the input rather than the last: encoding 10 frames yields
# the same 2 steps as encoding 5, representing frames [-10..-6] of the source
# clip instead of [-5..-1]. The pinned run would end five frames early and the
# delivered clip would continue from the wrong instant. So off-grid requests
# are snapped DOWN before slicing, keeping content and coverage in agreement.
# The grid is 17m+5 and continues upward; the node only offers up to 56,
# but the snap-down logic knows the higher points so an out-of-range
# request lands on the nearest real one instead of being clamped to 39.
VIDEO_RUN_GRID = (124, 107, 90, 73, 56, 39, 22, 5, 1)

# Settings that used to be widgets. Each had exactly one right answer, so
# offering the wrong one was noise. The losing branches are still in the
# code below: change a constant here to reproduce the failure they cause.
#
#   ENCODE_MODE   "video" encodes the pinned run in one VAE call, so the
#                 motion lives inside the latent. "frames" encodes each
#                 frame as its own still, costs twice the rows and left a
#                 visible seam in testing.
#   ANCHOR_MODE   "head" pins the run at the start of the clip, where the
#                 Trim node removes it. "before" places it at negative
#                 time so nothing needs trimming, but the coordinates
#                 collide with the text rows, which weakens the anchors
#                 and darkens the output.
#   AUDIO_MODE    "timeline" puts the pinned audio on this clip's own
#                 timeline so the model continues it. "ref" is the stock
#                 placement, which the model imitates instead: similar
#                 music, not the same recording, plus a tick at the join.
#   CROP          only ever applied when an aspect ratio changed between
#                 clips, which the resolution check now refuses outright.
ENCODE_MODE = "video"
ANCHOR_MODE = "head"
AUDIO_MODE = "timeline"
CROP = "disabled"

# The hold setting: pinned keyframes, or held inside the clip's latent
# with a noise mask of 0 (Roycho's method, from seitanism's MultiRef).
HOLD_MODES = ("pinned", "masked")
# Geiru Context's drop_last: the previous clip is treated as ending this
# many frames early. A whole 1, 4, 4, 4, 4 cycle (17 frames, 5 steps).
GEIRU_FRAMES = 17


def _output_linked(graph, unique_id, slot):
    """True when any node in the run takes output `slot` of node
    `unique_id` as an input."""
    for spec in (graph or {}).values():
        for value in ((spec or {}).get("inputs") or {}).values():
            if (isinstance(value, (list, tuple)) and len(value) == 2
                    and str(value[0]) == str(unique_id)
                    and isinstance(value[1], int) and value[1] == int(slot)):
                return True
    return False


def _drop_frames(geiru_drop):
    """Geiru drop as a frame count: 17 when on, 0 when off.

    Takes Motion Context's on/off switch, or the frame count its
    geiru_drop output carries to Trim and Save Latent (0 or 17).
    """
    if geiru_drop is None or geiru_drop is False:
        return 0
    if geiru_drop is True:
        return GEIRU_FRAMES
    value = int(geiru_drop)
    if value not in (0, GEIRU_FRAMES):
        raise ValueError("h3_motion_context: Geiru drop is 0 or %d frames, "
                         "got %d. Wire it from H3 Motion Context's "
                         "geiru_drop output." % (GEIRU_FRAMES, value))
    return value


def _pixel_frames(latent_t):
    """Pixel frames covered by latent_t latent steps."""
    return sum(FRAME_PER_TOKEN[k % 5] for k in range(latent_t))


def _step_offsets(latent_t):
    """Pixel-frame index at which each latent step begins."""
    out, acc = [], 0
    for k in range(latent_t):
        out.append(acc)
        acc += FRAME_PER_TOKEN[k % 5]
    return out


def _resize(image, width, height, crop):
    # image [B, H, W, C] -> [B, height, width, 3]; matches the stock helper
    samples = image[..., :3].movedim(-1, 1)
    samples = comfy.utils.common_upscale(samples, width, height, "lanczos", crop)
    return samples.movedim(1, -1)


def _encode_tail_audio(audio_vae, audio, seconds):
    """Encode the last `seconds` of a clip's audio with the H3 audio VAE.

    Returns ([1, 32, 2, T] latent, T) where T counts 40 Hz latent steps,
    matching what the layout calls ref_audio_t.
    """
    waveform = audio["waveform"]  # [B, C, L]
    sr = int(audio["sample_rate"])
    vae_sr = int(getattr(audio_vae, "audio_sample_rate", 32000))
    if sr != vae_sr:
        if torchaudio is None:
            raise RuntimeError(
                "h3_motion_context: context_audio is %d Hz but the VAE wants %d Hz "
                "and torchaudio is not available to resample." % (sr, vae_sr))
        waveform = torchaudio.functional.resample(waveform, sr, vae_sr)
    want = int(round(seconds * vae_sr))
    have = int(waveform.shape[-1])
    if have < want:
        _LOG.warning("h3_motion_context: context_audio is %.3fs, shorter than the "
                     "%.3fs of pinned video. Pinning what there is.",
                     have / vae_sr, seconds)
    else:
        waveform = waveform[..., have - want:]
    z = audio_vae.encode(waveform[:1].movedim(1, -1))  # [1, 32, 2, T]
    return z, int(z.shape[-1])


def _streams_from_latent(latent):
    """Unpack an H3 AV latent into its contained streams.

    NestedTensor.__getitem__ broadcasts the index into every contained
    tensor rather than selecting one, so samples[0] would strip the batch
    dimension off both streams. unbind() returns the pair.
    """
    samples = latent["samples"]
    if hasattr(samples, "unbind"):
        parts = list(samples.unbind())
    elif isinstance(samples, (tuple, list)):
        parts = list(samples)
    else:
        raise ValueError(
            "h3_motion_context: expected a MiniMax H3 AV latent (a nested "
            "video/audio pair), got %r" % type(samples))
    if not parts:
        raise ValueError("h3_motion_context: AV latent contains no streams")
    return parts


def _repack(samples, video, audio):
    """Put a video/audio pair back in the same container `samples` was."""
    if isinstance(samples, (list, tuple)):
        return [video, audio]
    import comfy.nested_tensor
    return comfy.nested_tensor.NestedTensor((video, audio))


def _drop_tail(context_latent, drop_frames):
    """The previous clip's latent without its last drop_frames frames,
    picture and sound, as if it had ended there. drop_frames is a whole
    1, 4, 4, 4, 4 cycle (17 frames, 5 steps). Returns (latent, steps
    dropped)."""
    drop_steps = int(drop_frames) // 17 * 5
    if not drop_steps:
        return context_latent, 0
    parts = _streams_from_latent(context_latent)
    if len(parts) < 2:
        raise ValueError(
            "h3_motion_context: context_latent has no audio stream. Wire the "
            "sampler output of an H3 AV graph, not a video-only latent.")
    video, audio = parts[0], parts[1]
    vt = int(video.shape[-3])
    keep = vt - drop_steps
    if keep < 1:
        raise ValueError("h3_motion_context: the previous clip has %d latent "
                         "steps, too few for a Geiru drop of %d frames"
                         % (vt, int(drop_frames)))
    frames = _pixel_frames(keep)
    # H3 sizes the sound to the nearest audio step for a frame count
    a_keep = int(round(FRAME_RESCALE * frames))
    if a_keep > int(audio.shape[-1]):
        raise ValueError("h3_motion_context: the previous clip's sound is "
                         "shorter than its picture")
    video = video[..., :keep, :, :]
    audio = audio[..., :a_keep]
    result = dict(context_latent)
    result["samples"] = _repack(context_latent["samples"], video, audio)
    result.pop("noise_mask", None)
    return result, drop_steps


def _video_from_latent(latent):
    """Pull the video stream out of an H3 AV latent."""
    video = _streams_from_latent(latent)[0]
    if video.ndim == 4:  # unbatched [C,T,H,W]
        video = video.unsqueeze(0)
    if video.ndim != 5:
        raise ValueError("h3_motion_context: expected video latent [B,C,T,H,W], "
                         "got shape %s" % (tuple(video.shape),))
    return video


def _steps_for_frames(n):
    """Latent steps covering exactly n pixel frames from cycle position 0.

    Returns None when no whole number of steps covers n. The video VAE's
    steps alternate 1, 4, 4, 4, 4 pixel frames, so only certain totals are
    reachable: 1, 5, 9, ... and of the windows this node offers, 5, 22, 39
    and 56 land on 2, 7, 12 and 17 steps. The 1-frame window does not,
    because the last step of a clip spans 4 frames, not 1.
    """
    k, covered = 0, 0
    while covered < n:
        covered += FRAME_PER_TOKEN[k % 5]
        k += 1
    return k if covered == n else None


def _video_tail_from_latent(latent, n):
    """Slice the last n pixel frames of video straight out of a generated
    H3 latent, skipping the h264 decode and the VAE encode.

    Returns (blocks, offsets, covered) in the same shape the encode path
    produces, so everything downstream is unchanged.

    This is only sound because the tail window always starts at cycle
    position 0. A clip is 17g+5 frames, which is 5g+2 latent steps; the
    windows are 2, 7, 12 and 17 steps; and 5g+2 minus any of those is a
    multiple of 5. So the sliced run has the same 1, 4, 4, 4, 4 phase as a
    freshly encoded one and _step_offsets applies unchanged. Asserted
    below rather than assumed, because if it ever stopped holding the
    pinned content would silently disagree with the positions written for
    it and the join would land at the wrong instant.
    """
    video = _video_from_latent(latent)
    total = int(video.shape[2])
    steps = _steps_for_frames(n)
    if steps is None:
        raise ValueError(
            "h3_motion_context: a %d frame window is not a whole number of "
            "latent steps, so it cannot be sliced from a latent. Use 5, 22, "
            "39 or 56, or unwire context_latent to encode pixels." % n)
    if steps > total:
        raise ValueError(
            "h3_motion_context: asked for %d latent steps, context_latent "
            "has %d." % (steps, total))
    start = total - steps
    if start % 5 != 0:
        raise RuntimeError(
            "h3_motion_context: the %d step tail of a %d step latent starts "
            "at cycle position %d, not 0, so its frame spans would not match "
            "the positions written for them. Clip lengths are meant to make "
            "this impossible; refusing rather than rendering a shifted join."
            % (steps, total, start % 5))
    covered = _pixel_frames(steps)
    if covered != n:
        raise RuntimeError(
            "h3_motion_context: %d steps cover %d frames, expected %d."
            % (steps, covered, n))
    blocks = [video[:1, :, start + k:start + k + 1].clone()
              for k in range(steps)]
    return blocks, _step_offsets(steps), covered


def _voice_window(prev_frames, held_first, a_frames):
    """Masked hold: the previous clip's sound to give as a reference, ahead
    of the sound that is held.

    prev_frames is the previous clip's length in frames, held_first the
    audio step where the held sound starts, a_frames audio_context_length.
    The model hears the last a_frames of the previous clip: the held part
    is locked in the latent, the rest, before it, is this window. Returns
    (first, end) audio steps of the previous clip, end being held_first,
    or None when audio_context_length reaches no further back than the
    held sound.
    """
    a_frames = int(a_frames)
    if a_frames <= 0:
        return None
    first = max(0, int(round(FRAME_RESCALE * (int(prev_frames) - a_frames))))
    if first >= int(held_first):
        return None
    return first, int(held_first)


def _audio_tail_from_latent(latent, a_frames):
    """Slice the last `a_frames` worth of audio steps straight out of a
    generated H3 latent, skipping the decode -> re-encode round trip.

    Returns (tail latent [1, C, 2, rt], rt, overhang) where rt counts
    40 Hz latent steps and overhang is the signed fraction of a step by
    which the clip's audio grid overshoots its last pixel frame.

    H3 rounds the audio grid to the NEAREST step, not up, so overhang is
    negative for a third of legal clip lengths. 5/3 of a frame count
    lands on .0, .333 or .667 and never on .5, so there are exactly three
    cases:

        frames % 3 == 0   243 wants 405.00, allocates 405, overhang    0
        frames % 3 == 1   124 wants 206.67, allocates 207, overhang +1/3
        frames % 3 == 2   260 wants 433.33, allocates 433, overhang -1/3

    A positive overhang means the latent's final step reaches past the
    last frame, a negative one means it stops short. Either way the
    caller compensates the placement with it, so the pinned content lands
    where its samples actually sit. The decoded-audio path never sees
    this because match_tail cuts at the frame.
    """
    parts = _streams_from_latent(latent)
    if len(parts) < 2:
        raise ValueError(
            "h3_motion_context: context_latent has no audio stream. Wire the "
            "sampler output of an H3 AV graph, not a video-only latent.")
    video, audio = parts[0], parts[1]
    if video.ndim == 4:
        video = video.unsqueeze(0)
    if audio.ndim == 3:  # unbatched [C,2,T]
        audio = audio.unsqueeze(0)
    if audio.ndim != 4:
        raise ValueError("h3_motion_context: expected audio latent [B,C,2,T], "
                         "got shape %s" % (tuple(audio.shape),))
    total_t = int(audio.shape[-1])
    frames = _pixel_frames(int(video.shape[2]))
    overhang = total_t - FRAME_RESCALE * frames
    # legal values are exactly 0, +1/3 and -1/3; the band is the widest
    # one that admits all three and still rejects a grid that is out by a
    # whole step or more
    if not (-0.5 < overhang < 0.5):
        _LOG.warning(
            "h3_motion_context: context_latent audio grid is unexpected "
            "(%d steps for %d frames); assuming no overhang.", total_t, frames)
        overhang = 0.0
    rt = int(round(a_frames / float(FPS) * AUDIO_HZ))
    if rt > total_t:
        _LOG.warning("h3_motion_context: asked for %d audio steps, the latent "
                     "has %d. Pinning all of it.", rt, total_t)
        rt = total_t
    if rt < 1:
        raise ValueError("h3_motion_context: audio window is empty")
    tail = audio[:1, ..., total_t - rt:].clone()
    return tail, rt, float(overhang)


# H3MC-HOOK: a note other packs can read off the latent, saying what Motion
# Context did with it. A latent without it works the same.
#
#   from Load Latent      chain_folder, folder, clip_index, shot
#   from Motion Context   hold, held ([first step, step count] or None),
#                         context (True when a previous clip was held),
#                         geiru_drop
#   from another pack     upscale_guard (see UPSCALE_GUARD below)
#
# Other packs depend on these names: keep them. Search the pack for
# H3MC-HOOK to find every place another pack can plug in.
NOTE_KEY = "h3mc"

# H3MC-HOOK: a node that protects H3 Chain Upscale's refine puts its record
# in the note under this key during the low-res pass:
#     {"class": its node class name, "settings": {its settings by name}}
# Save Latent writes it into the clip's file. When the same node is in the
# upscale run, Chain Upscale hands it back to that node with the clip, and
# the node decides how it combines with its settings in that run
# (upscale_pass.py, UPSCALE_BADGE). Recorded when switched off too.
UPSCALE_GUARD = clip_record.GUARD_LABEL


def _with_note(latent, source=None, **fields):
    """A copy of the latent dict carrying NOTE_KEY: source's note (the one
    Load Latent wrote on the previous clip) plus fields."""
    note = {}
    if isinstance(source, dict) and isinstance(source.get(NOTE_KEY), dict):
        note.update(source[NOTE_KEY])
    note.update(fields)
    if not isinstance(latent, dict):
        return latent
    out = dict(latent)
    out[NOTE_KEY] = note
    return out


class MiniMaxH3MotionContext:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "conditioning": ("CONDITIONING", {
                    "tooltip": "From your H3 conditioning node (Reference to "
                               "Video, Image to Video or Text to Video)."}),
                "vae": ("VAE", {
                    "tooltip": "The H3 video VAE. Only used when the previous "
                               "clip comes in as frames instead of a "
                               "latent."}),
                "latent": ("LATENT", {
                    "tooltip": "The empty latent for this clip, the one you "
                               "would normally wire into the sampler."}),
                "context_length": (["22", "5", "39", "56"], {
                    "default": "22",
                    "tooltip": "How many frames of the previous clip to "
                               "carry over. 22 joins almost seamlessly. 39 "
                               "and 56 carry more motion. These frames are "
                               "trimmed off the finished clip, so longer "
                               "costs render time."}),
                "audio_context_length": ("INT", {
                    "default": 18, "min": 0, "max": 240,
                    "tooltip": "How much of the previous clip's sound the "
                               "model hears, in frames, counted back from "
                               "its end. Masked hold: the sound under the "
                               "held frames is always locked in; anything "
                               "longer than that is also given as a "
                               "reference from just before the clip, so "
                               "voices heard earlier carry on (try 120 or "
                               "more for several speakers). 0, or no longer "
                               "than the held frames, adds nothing. Longer "
                               "costs a little time and VRAM. Pinned hold: "
                               "18 is the best balance; longer muffles the "
                               "sound a little more at each join, shorter "
                               "lets music wander; 0 matches "
                               "context_length."}),
                # ComfyUI stores widget values by position, so a saved
                # workflow keeps the hold it was saved with. Only new nodes
                # get this default.
                "hold": (list(HOLD_MODES), {
                    "default": "masked",
                    "tooltip": "How the previous clip's frames are carried "
                               "over. masked: the default. The frames are "
                               "placed straight into this clip and locked, "
                               "so nothing is redrawn and it costs no extra "
                               "time. It needs context_latent wired, and "
                               "this node's latent output wired into the "
                               "sampler's latent_image instead of the empty "
                               "latent. pinned: the frames are pinned as "
                               "extra keyframes and redrawn; the only hold "
                               "for chaining from frames. Masked hold is "
                               "Roycho's method, from seitanism's "
                               "MultiRef."}),
                "geiru_drop": ("BOOLEAN", {
                    "default": False, "label_on": "on", "label_off": "off",
                    "tooltip": "On: drops the previous clip's last 17 frames "
                               "so they are made again. H3's last frames "
                               "come out a little degraded, and the motion "
                               "at the end of a clip winds down, which can "
                               "slow down or stiffen the motion after the "
                               "join in the next clip. The "
                               "context_length frames just before the "
                               "dropped ones are carried over. Trim "
                               "and Chain Upscale follow this setting "
                               "through the geiru_drop output. Keep it the "
                               "same for every clip of a chain, the last one "
                               "included. From Roycho's Geiru Context."}),
                "sound_release": ("INT", {
                    "default": 12, "min": 0, "max": 64, "step": 1,
                    "tooltip": "Masked hold only. How gently the carried "
                               "sound hands over to the new sound. Stops "
                               "pops on noisy sound like water or wind. 12 "
                               "is the default, 0 switches at once. Only "
                               "works with Geiru drop on; with it off there "
                               "is no room and the sound switches at once."}),
            },
            "optional": {
                "context_frames": ("IMAGE", {
                    "tooltip": "The previous clip's frames, if you chain from "
                               "frames instead of a latent. Pinned hold "
                               "only. Ignored when context_latent is "
                               "wired."}),
                "context_latent": ("LATENT", {
                    "tooltip": "The previous clip's latent, from Load Latent. "
                               "The best way to chain: picture and sound "
                               "come straight from it with no quality lost. "
                               "Must be the same size as this clip."}),
                "audio_vae": ("VAE", {
                    "tooltip": "The H3 audio VAE. Only needed with "
                               "context_audio."}),
                "context_audio": ("AUDIO", {
                    "tooltip": "The previous clip's sound, if you chain from "
                               "frames. Ignored when context_latent is "
                               "wired."}),
            },
            # the run's own list of nodes, read only to check that masked
            # hold's latent output is wired to something
            "hidden": {"graph": "PROMPT", "unique_id": "UNIQUE_ID"},
        }

    # New outputs go last: saved graphs link outputs by position.
    RETURN_TYPES = ("CONDITIONING", "INT", "LATENT", "INT")
    RETURN_NAMES = ("conditioning", "trim_frames", "latent", "geiru_drop")
    OUTPUT_TOOLTIPS = (
        "Into the guider or sampler.",
        "How many frames were carried over. Wire it into Trim, Save Latent's "
        "pin_frames, and Join Match or Sparse Hold if you use them.",
        "Masked hold: wire this into the sampler's latent_image, it carries "
        "the held frames. Pinned hold: the latent input, unchanged.",
        "The Geiru drop setting (17 when on, 0 when off). Wire it into Trim "
        "and Save Latent.",
    )
    FUNCTION = "apply"
    CATEGORY = "conditioning/minimax"
    DESCRIPTION = ("Carries the end of the previous clip, picture and sound, "
                   "into the start of this one, so the new clip picks up the "
                   "real motion. Goes between your H3 conditioning node and "
                   "the sampler.")

    def apply(self, conditioning, vae, latent, context_length,
              audio_context_length=18, hold="masked", geiru_drop=False,
              sound_release=12, context_frames=None, context_latent=None, audio_vae=None,
              context_audio=None, graph=None, unique_id=None):
        drop = _drop_frames(geiru_drop)
        if context_latent is None and context_frames is None:
            return (conditioning, 0,
                    _with_note(latent, hold=hold, held=None, context=False,
                               geiru_drop=drop), drop)
        if hold not in HOLD_MODES:
            raise ValueError("h3_motion_context: hold must be one of %s, got "
                             "%r" % (", ".join(HOLD_MODES), hold))

        if hold == "masked":
            if context_latent is None:
                raise ValueError(
                    "h3_motion_context: masked hold needs context_latent "
                    "(the previous clip's latent from Load Latent). Frames "
                    "cannot be held this way; use pinned for them.")
            if graph and unique_id is not None \
                    and not _output_linked(graph, unique_id, 2):
                # masked hold carries the frames in the latent output. With
                # it unwired the sampler gets the empty latent, and the
                # chain loses its join with no error anywhere. Workflows
                # saved before 0.8 have no hold setting and load as masked.
                raise ValueError(
                    "h3_motion_context: hold is masked, but this node's "
                    "latent output is not wired. Masked hold carries the "
                    "previous clip in that output: wire it into the "
                    "sampler's latent_image (in place of the empty latent), "
                    "or set hold to pinned.")
            return self._masked(conditioning, vae, latent, context_length,
                                audio_context_length, drop, context_latent,
                                sound_release) + (drop,)

        noted = context_latent
        if drop:
            if context_latent is not None:
                context_latent, _ = _drop_tail(context_latent, drop)
            else:
                context_frames, context_audio = self._drop_pixels(
                    context_frames, context_audio, drop)
        cond, trim = self._pin(conditioning, vae, latent, context_length,
                               audio_context_length, context_frames,
                               context_latent, audio_vae, context_audio)
        return (cond, trim,
                _with_note(latent, noted, hold=hold, held=None,
                           context=True, geiru_drop=drop), drop)

    @staticmethod
    def _drop_pixels(frames, audio, drop):
        """Geiru drop on the decoded path: the previous clip's last `drop`
        frames and the matching sound come off before the tail is taken."""
        total = int(frames.shape[0])
        if drop >= total:
            raise ValueError("h3_motion_context: the previous clip has %d "
                             "frames, too few for a Geiru drop of %d"
                             % (total, drop))
        frames = frames[:total - drop]
        if audio is not None:
            sr = int(audio["sample_rate"])
            waveform = audio["waveform"]
            # cut at the frame, measured from the start, so H3's audio grid
            # overhang at the old end does not carry over
            want = int(round((total - drop) / float(FPS) * sr))
            audio = {"waveform": waveform[..., :want], "sample_rate": sr}
        return frames, audio

    def _masked(self, conditioning, vae, latent, context_length,
                audio_context_length, drop, context_latent, sound_release=0):
        """Hold the previous clip's frames inside this clip's latent.

        picture   the previous clip's context_length frames (after the Geiru
                  drop) are written into this clip's first latent steps and
                  locked with a noise mask of 0. No picture keyframes.
        sound     the previous clip's sound from the first held frame to its
                  REAL end (past the Geiru drop) is written into this clip's
                  first audio steps and locked the same way, so it runs on
                  unbroken while this clip's own picture starts. This
                  matched Geiru Context exactly (0.000 difference on clip
                  2's sound latent).
        voices    an audio_context_length longer than the held sound gives
                  the model the rest as a reference: the previous clip's
                  sound from before the held part, pinned as an audio
                  keyframe that ends exactly where the held sound starts,
                  at this clip's audio step 0. Voices heard earlier in the
                  previous clip are then heard again. Otherwise no audio
                  keyframe.
        release   the held sound ends where H3's own sound starts. A hard
                  switch there popped on a raging river: H3 cannot pick up
                  the exact noise from a cold start. So the last
                  sound_release held steps are let go gradually, the mask
                  rising from 0 towards 1, and H3 hands over smoothly. The
                  release never reaches back past the join (the held
                  frames' end), so the sound across the join stays exact.

        Everything else Motion Context checks, and any keyframes on the
        incoming conditioning past the head, go through the pinned path
        first; its picture and sound keyframes are then taken back out.
        Credit: Roycho (Geiru Context Suite), from seitanism (MultiRef).
        """
        import comfy.nested_tensor

        noted = context_latent
        full_video, full_audio = _streams_from_latent(context_latent)[:2]
        full_steps = int(full_video.shape[-3])
        context_latent, _ = _drop_tail(context_latent, drop)
        frames = int(context_length)
        steps = _steps_for_frames(frames)
        if steps is None:
            raise ValueError("h3_motion_context: %d frames is not a whole "
                             "number of latent steps" % frames)

        cond, trim = self._pin(conditioning, vae, latent, str(frames),
                               audio_context_length, None, context_latent,
                               None, None)
        if trim != frames:
            raise RuntimeError("h3_motion_context: the pinned path trims %d "
                               "frames, the masked hold holds %d"
                               % (trim, frames))
        out, removed, removed_audio = [], 0, 0
        for emb, extra in cond:
            d = dict(extra)
            kept = []
            for kf in d.get("minimax_keyframes") or []:
                if "latent" in kf and "audio_latent" not in kf \
                        and kf.get("resolved_frame_index", 0) < frames:
                    removed += 1
                    continue
                if "audio_latent" in kf and "latent" not in kf:
                    removed_audio += 1
                    continue
                kept.append(kf)
            d["minimax_keyframes"] = kept
            out.append([emb, d])
        # the pinned path adds one audio keyframe per conditioning entry,
        # its own; any more were already on the conditioning
        theirs = removed_audio - len(cond)
        if theirs > 0:
            _LOG.warning("h3_motion_context: masked hold dropped %d audio "
                         "keyframe(s) that came in on the conditioning: the "
                         "held sound decides how this clip's sound starts",
                         theirs)

        video, audio = _streams_from_latent(latent)[:2]
        prev_video = _streams_from_latent(context_latent)[0]
        unbatched = video.ndim == 4
        v = video.unsqueeze(0) if unbatched else video
        p = prev_video.unsqueeze(0) if prev_video.ndim == 4 else prev_video
        total, prev_total = int(v.shape[2]), int(p.shape[2])
        start = prev_total - steps
        if start < 0 or start % 5:
            raise ValueError("h3_motion_context: the previous clip's last %d "
                             "steps do not start a 1, 4, 4, 4, 4 cycle. Use "
                             "a clip length from the sync list (141 is "
                             "17n+5 and a multiple of 3)." % steps)
        if tuple(p.shape[1:2]) != tuple(v.shape[1:2]) or \
                tuple(p.shape[3:]) != tuple(v.shape[3:]):
            raise ValueError("h3_motion_context: the previous clip is %s, "
                             "this one %s" % (tuple(p.shape), tuple(v.shape)))
        if steps * 2 >= total:
            raise ValueError("h3_motion_context: a %d step clip is too short "
                             "to hold %d steps" % (total, steps))

        held = v.clone()
        held[:, :, :steps] = p[:, :, start:].to(device=v.device,
                                                 dtype=v.dtype)
        vmask = torch.ones(tuple(held.shape), dtype=torch.float32)
        vmask[:, :, :steps] = 0.0

        # sound from the first held frame to the previous clip's real end,
        # on H3's audio grid, 5/3 of a step per frame
        a = audio.unsqueeze(0) if audio.ndim == 3 else audio
        amask = torch.ones(tuple(a.shape), dtype=torch.float32)
        pa = full_audio.unsqueeze(0) if full_audio.ndim == 3 else full_audio
        held_frames = _pixel_frames(full_steps) - _pixel_frames(start)
        first = int(round(FRAME_RESCALE * _pixel_frames(start)))
        a_steps = int(round(FRAME_RESCALE * held_frames))
        a_steps = min(a_steps, int(pa.shape[-1]) - first)
        if a_steps < 1 or first + a_steps > int(pa.shape[-1]) or \
                a_steps * 2 >= int(a.shape[-1]):
            raise ValueError("h3_motion_context: the previous clip's sound is "
                             "too short to hold %d audio steps from step %d"
                             % (a_steps, first))
        if tuple(pa.shape[1:-1]) != tuple(a.shape[1:-1]):
            raise ValueError("h3_motion_context: the previous clip's sound is "
                             "%s, this one %s"
                             % (tuple(pa.shape), tuple(a.shape)))
        a = a.clone()
        a[..., :a_steps] = pa[:1, ..., first:first + a_steps].to(
            device=a.device, dtype=a.dtype)
        amask[..., :a_steps] = 0.0
        # let the held sound go over its last steps, never before the join
        join = int(round(FRAME_RESCALE * frames))
        release = max(0, min(int(sound_release), a_steps - join))
        for k in range(release):
            amask[..., a_steps - release + k] = (k + 1.0) / (release + 1.0)
        if int(sound_release) > 0 and release < int(sound_release):
            _LOG.info("h3_motion_context: masked hold, sound release cut to "
                      "%d of %d steps: it may not reach back past the join "
                      "(audio step %d)%s", release, int(sound_release), join,
                      "; with Geiru drop off the held sound ends at the "
                      "join, so it switches at once" if not release else "")
        audio = a.squeeze(0) if audio.ndim == 3 else a
        if unbatched:
            held = held.squeeze(0)

        # voices: the sound from before the held part, as a reference that
        # ends where the held sound starts
        window = _voice_window(_pixel_frames(full_steps), first,
                               audio_context_length)
        voice_steps = 0
        if window is not None:
            v_first, v_end = window
            voice_steps = v_end - v_first
            voice = {"resolved_frame_index": -voice_steps / FRAME_RESCALE,
                     "audio_latent": pa[:1, ..., v_first:v_end].clone()}
            out = [[emb, dict(d, minimax_keyframes=list(
                        d.get("minimax_keyframes") or []) + [voice])]
                   for emb, d in out]

        result = dict(latent)
        result["samples"] = _repack(latent["samples"], held, audio)
        # the sampler unpacks a nested mask the same way it unpacks the
        # nested latent, video first
        result["noise_mask"] = comfy.nested_tensor.NestedTensor(
            (vmask, amask))
        # H3MC-HOOK: the latent output carries the note on every return of
        # apply() (first clip, pinned, masked). held is [first step, step
        # count]: which latent steps are the previous clip's.
        result = _with_note(result, noted, hold="masked", held=[0, steps],
                            context=True, geiru_drop=drop)
        _LOG.info("h3_motion_context: masked hold, latent steps 0..%d = "
                  "frames 0..%d held from the previous clip (its steps "
                  "%d..%d of %d, Geiru drop %d) with a noise mask of 0, %d "
                  "picture keyframe(s) not pinned; sound: audio steps 0..%d "
                  "held from the previous clip's audio steps %d..%d (to its "
                  "end, released over its last %d); %s",
                  steps - 1, frames - 1, start, prev_total - 1, full_steps,
                  drop, removed, a_steps - 1, first, first + a_steps - 1,
                  release,
                  ("voices: its audio steps %d..%d (%.2fs) pinned as a "
                   "reference just before the clip" % (
                       window[0], window[1] - 1, voice_steps / AUDIO_HZ))
                  if window else
                  "no voice reference (audio_context_length %d reaches no "
                  "further back than the held sound)"
                  % int(audio_context_length))
        return (out, trim, result)

    def _pin(self, conditioning, vae, latent, context_length,
             audio_context_length=18, context_frames=None,
             context_latent=None, audio_vae=None, context_audio=None):
        """The pinned hold. Returns (conditioning, trim_frames)."""
        if context_latent is None and context_frames is None:
            return (conditioning, 0)
        encode_mode, anchor_mode = ENCODE_MODE, ANCHOR_MODE
        audio_mode, crop = AUDIO_MODE, CROP
        context_length = int(context_length)
        _ensure_layout_ok()

        video = _video_from_latent(latent)
        latent_t = int(video.shape[2])
        width = int(video.shape[4]) * 16
        height = int(video.shape[3]) * 16
        frame_count = _pixel_frames(latent_t)

        # Decide where the pinned VIDEO comes from before anything else,
        # because it decides how many frames are even available. Slicing it
        # out of the previous clip's latent removes an h264 decode and a
        # VAE encode from the path, and the blocks come out bit-identical
        # to what the model produced rather than a reconstruction of it.
        # A wired latent supplies the picture as well as the sound: the
        # pinned blocks are then exactly the steps the model produced,
        # with no h264 decode, no resize and no VAE round trip to shift
        # color or contrast. Frames are the path when no latent is wired.
        if context_latent is not None:
            src_video = _video_from_latent(context_latent)
            src_w = int(src_video.shape[4]) * 16
            src_h = int(src_video.shape[3]) * 16
            if src_w != width or src_h != height:
                # a latent cannot be resized. Falling back to frames here
                # would quietly take the lossy path on a graph the user
                # thinks is fine, and a resolution change mid-chain is
                # nearly always a mistake, so say so instead.
                raise ValueError(
                    "h3_motion_context: context_latent is %dx%d but this "
                    "clip is %dx%d. A latent cannot be resized, so the "
                    "previous clip has to be regenerated at this "
                    "resolution, or the chain restarted here."
                    % (src_w, src_h, width, height))
            if int(src_video.shape[1]) != int(video.shape[1]):
                raise ValueError(
                    "h3_motion_context: context_latent has %d channels, "
                    "this clip has %d. That is not an H3 video latent from "
                    "the same model."
                    % (int(src_video.shape[1]), int(video.shape[1])))
            available = _pixel_frames(int(src_video.shape[2]))
            video_src = "latent"
        else:
            available = int(context_frames.shape[0])
            video_src = "pixels"

        n = min(int(context_length), available)
        if n < 1:
            raise ValueError("h3_motion_context: no frames available to pin")
        if n < context_length:
            _LOG.warning("h3_motion_context: only %d frames available, pinning %d",
                         available, n)

        if encode_mode == "video":
            # snap down to the VAE grid BEFORE slicing, so the frames encoded
            # are exactly the frames the latent steps will cover (see
            # VIDEO_RUN_GRID). Slicing the last n and letting the VAE keep the
            # first `covered` of them would pin a run ending before the clip
            # does, and the join would jump by the difference.
            run = next(g for g in VIDEO_RUN_GRID if g <= n)
            if run != n:
                _LOG.warning(
                    "h3_motion_context: %d frames is off the VAE grid; pinning "
                    "the last %d instead (usable runs: 1, 5, 22, 39, 56)", n, run)
            n = run

        if n >= frame_count:
            raise ValueError(
                "h3_motion_context: asked to pin %d frames into a %d frame clip. "
                "The pinned run must be a small fraction of the timeline."
                % (n, frame_count))

        if video_src == "latent" and _steps_for_frames(n) is None:
            # every window the node offers is a whole number of steps, so
            # reaching this means the grid moved underneath us
            raise RuntimeError(
                "h3_motion_context: a %d frame window is not a whole number "
                "of latent steps. VIDEO_RUN_GRID no longer matches the "
                "VAE; refusing rather than rendering a shifted join." % n)

        if video_src == "latent":
            blocks, offsets, covered = _video_tail_from_latent(
                context_latent, n)
            span = covered
        else:
            # the LAST n frames of the incoming clip become the pinned run
            tail = _resize(context_frames[available - n:], width, height, crop)

        if video_src == "pixels" and encode_mode == "video":
            # one call; the VAE reads the batch axis as time and compresses
            enc = vae.encode(tail)
            if getattr(enc, "ndim", 0) != 5:
                raise ValueError(
                    "h3_motion_context: video-mode encode returned shape %s, "
                    "expected [B,C,T,H,W]. The H3 video VAE may have "
                    "changed upstream; refusing to run."
                    % (tuple(getattr(enc, "shape", ())),))
            steps = int(enc.shape[2])
            offsets = _step_offsets(steps)
            covered = _pixel_frames(steps)
            if covered != n:
                # n was snapped to the grid above, so a mismatch here means
                # the VAE's downscale formula changed underneath us and the
                # pinned content no longer lines up with the positions we
                # would write. Refuse rather than render a shifted join.
                raise RuntimeError(
                    "h3_motion_context: %d frames encoded to %d latent steps "
                    "covering %d frames; the VAE grid no longer matches "
                    "VIDEO_RUN_GRID. Upstream VAE change, refusing to run."
                    % (n, steps, covered))
            blocks = [enc[:, :, k:k + 1] for k in range(steps)]
            span = covered
        elif video_src == "pixels":
            blocks, offsets = [], []
            for i in range(n):
                blocks.append(vae.encode(tail[i:i + 1]))
                offsets.append(i)
            span = n

        if anchor_mode == "before":
            indices = [o - span for o in offsets]
        else:
            indices = list(offsets)

        keyframes = []
        for p, blk in zip(indices, blocks):
            # Straight to stock. `resolved_frame_index` is the real pixel
            # frame the block sits at, which ComfyUI 0.34.0 accepts for any
            # value, so there is nothing to smuggle and nothing to rewrite
            # afterwards. One keyframe per latent step rather than a single
            # multi-step block: `indices` already carries each step's real
            # offset, which keeps the encode_mode=frames path (offsets
            # 0..n-1, one still each) on exactly the same code. Stock lays
            # a 1-step latent at cursor + FRAME_RESCALE * index either way,
            # so the two forms produce identical rows.
            keyframes.append({
                "resolved_frame_index": p,
                "latent": blk,
            })

        ref_audio_t = 0
        audio_ref = None
        audio_kf = None
        audio_end_frame = None
        a_frames = 0
        audio_src = "off"
        if context_latent is not None or context_audio is not None:
            # the audio window is independent of the video one: audio cond
            # rows cost rows but never cost delivered frames
            a_frames = int(audio_context_length) or span
            if context_latent is not None:
                if context_audio is not None:
                    _LOG.info("h3_motion_context: both context_latent and "
                              "context_audio wired; using the latent (skips "
                              "one VAE round trip).")
                audio_latent, ref_audio_t, overhang = _audio_tail_from_latent(
                    context_latent, a_frames)
                audio_src = "latent"
            else:
                if audio_vae is None:
                    raise ValueError(
                        "h3_motion_context: context_audio supplied without "
                        "audio_vae. Wire the H3 audio VAE, or wire "
                        "context_latent instead.")
                audio_latent, ref_audio_t = _encode_tail_audio(
                    audio_vae, context_audio, a_frames / float(FPS))
                overhang = 0.0  # decoded audio was match_tail-cut at the frame
                audio_src = "vae"
            if audio_mode == "timeline":
                # end-align the audio window with the pinned video: both are
                # the tail of clip A, so both must end at the same instant
                # of the new timeline, frame `span` in head mode (where
                # A's last frame sits), frame 0 in before mode. On the
                # latent path the sliced content overshoots A's last
                # frame by `overhang` of a step, signed, because H3
                # rounds its audio grid to the nearest step and so falls
                # short as often as it reaches past. The end coordinate
                # moves by exactly that much, and a keyframe index is a
                # plain multiplier so it takes a fractional frame.
                end_frame = float(span if anchor_mode == "head" else 0)
                end_frame += overhang / FRAME_RESCALE
                # then snap the window onto the target's own audio grid.
                # The end coordinate is FRAME_RESCALE * end_frame, and
                # FRAME_RESCALE is 5/3, so unless that product happens to
                # be a whole number the pinned rows land between the
                # integer coordinates the target's audio rows occupy. A
                # third of a step is 8.3 ms, which is the size of the
                # constant late offset measured on chained clips. Whether
                # it lands on or off the grid depends on the window
                # length, the path, and the clip's own grid overhang, so
                # it cycles rather than staying put. Rounding the end
                # coordinate to the nearest integer costs at most a third
                # of a step of placement and puts the pinned content on
                # the same grid as the sound being generated from it.
                end_coord = round(FRAME_RESCALE * end_frame)
                end_frame = end_coord / FRAME_RESCALE
                # Stock places a keyframe's audio window STARTING at
                # FRAME_RESCALE * index past the target origin and running
                # forward. We need it to END at the join, so the index is
                # the start of a window `ref_audio_t` steps wide:
                #
                #   start coord = FRAME_RESCALE * end_frame - ref_audio_t
                #   index       = end_frame - ref_audio_t / FRAME_RESCALE
                #
                # which is fractional, and negative whenever the window is
                # longer than the pinned head, which it normally is. Both
                # are legal arithmetic in the layout and neither is
                # reachable through the stock Add Guide node, so
                # layout_contract checks them before the first render.
                audio_kf = {
                    "resolved_frame_index": (end_frame
                                             - ref_audio_t / FRAME_RESCALE),
                    "audio_latent": audio_latent,
                }
                audio_end_frame = end_frame
            else:
                # stock reference placement: the window sits in its own
                # span ahead of the target, which is what makes the model
                # imitate the sound rather than continue it. Kept as the
                # comparison the timeline mode is measured against.
                audio_ref = {
                    "kind": "audio",
                    "ref_audio_t": ref_audio_t,
                    "audio_latent": audio_latent,
                }

        # MERGE with any keyframes already on the conditioning instead of
        # replacing them. A last_frame anchor from the upstream node, or an
        # Add Guide anchor, is a legitimate companion to a chained head: the
        # pinned run decides how the clip starts, the anchor decides where
        # it ends. They need no special handling now that every keyframe
        # carries its real index, ours included, and stock compensates all
        # of them for references the same way.
        #
        # Anchors inside the pinned head are dropped: the pinned run
        # already decides those frames, and a second cond block at the
        # same coordinate would fight it.
        head_end = span if anchor_mode == "head" else 0
        tail_kfs = [audio_kf] if audio_kf is not None else []
        out = []
        dropped = []
        for emb, extra in conditioning:
            d = extra.copy()
            prior = d.get("minimax_keyframes") or []
            kept = []
            for kf in prior:
                p = kf.get("resolved_frame_index", 0)
                if p >= frame_count:
                    raise ValueError(
                        "h3_motion_context: the conditioning carries a "
                        "keyframe anchored at frame %s, but this clip is "
                        "only %d frames. Wire the conditioning and the "
                        "latent from the same node." % (p, frame_count))
                if p < head_end:
                    dropped.append(p)
                    continue
                kept.append(dict(kf))
            d["minimax_keyframes"] = kept + keyframes + tail_kfs
            out.append([emb, d])
        if dropped:
            _LOG.warning(
                "h3_motion_context: dropped %d keyframe anchor(s) at "
                "frame(s) %s: the pinned head already decides frames "
                "0..%d. A last_frame anchor is kept.",
                len(dropped), sorted(set(dropped)), head_end - 1)

        if audio_ref is not None:
            out = node_helpers.conditioning_set_values(
                out, {"minimax_refs": [audio_ref]}, append=True)

        trim = span if anchor_mode == "head" else 0
        _LOG.info("h3_motion_context: video from %s, %s/%s, %d frames -> %d "
                  "cond blocks at indices %d..%d, %d frame clip at %dx%d, "
                  "trim %d, audio %s",
                  video_src, encode_mode, anchor_mode, n, len(blocks),
                  indices[0], indices[-1], frame_count, width, height, trim,
                  ("%d frames -> %d latent steps (%.3fs) from %s, %s"
                   % (a_frames, ref_audio_t, ref_audio_t / AUDIO_HZ, audio_src,
                      "on the timeline ending at frame %.3f" % audio_end_frame
                      if audio_end_frame is not None
                      else "stock ref placement"))
                  if ref_audio_t else "off")
        return (out, trim)


class MiniMaxH3MotionContextTrim:
    """Drop the held head off a decoded clip, picture and sound together.

    The held frames occupy the start of the delivered timeline, so they
    have to come off before concatenating. Trimming only the images would
    leave the audio a full trim_frames longer than the video, and muxing
    those puts the whole soundtrack ahead of the picture by trim_frames/24
    seconds. At 5 frames that is 208ms, silent on ambience but squarely
    offbeat on anything with a pulse.

    So this takes both streams and removes the same span from each: whole
    frames from the images, the matching number of samples from the
    waveform. Wire trim_frames from the motion context node so the count
    follows whatever the encoder actually produced.

    With Geiru drop on (geiru_drop wired from Motion Context) the clip's
    last 17 frames come off as well, picture and sound. The next clip was
    made from the frames before them, so this clip ends where the next
    one's held frames end, and the next one carries on from there. This
    node cannot tell which clip is last, so the last clip of a movie loses
    its last 17 frames too, unless last_clip is turned on for it. That
    only keeps this clip's ending: how the clip starts, and Geiru drop
    itself, stay as Motion Context set them.

    The tail needs the same treatment for a different reason. H3's audio
    latent runs at 40 Hz against 24 fps picture, and FRAME_RESCALE is 5/3,
    so the grid rarely lands on a frame boundary. It rounds to the
    NEAREST step, which means a clip ships either about 8.3 ms more sound
    than picture or about 8.3 ms less, depending on its length:

        frames % 3 == 0   243 wants 405.00 steps, gets 405, exact
        frames % 3 == 1   124 wants 206.67 steps, gets 207, sound is long
        frames % 3 == 2   260 wants 433.33 steps, gets 433, sound is short

    Either way the error compounds. Concatenate two clips and the second
    seam is out by 16.7 ms, three and it is 25 ms, and it grows without
    bound down a chain. It reads as a faint dampening at the first join
    and a short click at later ones. Matching the tail to exactly
    frames/fps stops it accumulating: a long tail is truncated, a short
    one is zero-padded. The padded samples are sound the model never
    generated, so silence is the only honest fill.
    """

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE", {
                    "tooltip": "This clip's decoded frames."}),
                "trim_frames": ("INT", {
                    "default": 0, "min": 0, "max": 4096,
                    "tooltip": "Wire from Motion Context's trim_frames."}),
            },
            "optional": {
                "audio": ("AUDIO", {
                    "tooltip": "This clip's decoded sound, trimmed with the "
                               "picture so they stay in sync. Leave empty "
                               "for silent clips."}),
                "fps": ("FLOAT", {
                    "default": 24.0, "min": 1.0, "max": 240.0, "step": 0.001,
                    "tooltip": "The clip's frame rate. Must match Create "
                               "Video. H3 is 24."}),
                "level_first_frame": ("BOOLEAN", {
                    "default": True,
                    "tooltip": "Pinned hold only. H3 makes the first new "
                               "frame after the join about 5% too bright, so "
                               "it flashes. This evens that one frame out to "
                               "match the next. Can be off with masked "
                               "hold."}),
                "match_tail": ("BOOLEAN", {
                    "default": True,
                    "tooltip": "Makes the sound exactly as long as the "
                               "picture. H3's sound runs a few milliseconds "
                               "long or short on every clip, which adds up "
                               "across a chain. Leave on."}),
                # An input only, never a widget: the setting lives on
                # Motion Context, so the two cannot disagree.
                "geiru_drop": ("INT", {
                    "forceInput": True,
                    "tooltip": "Wire from Motion Context's geiru_drop. When "
                               "on, this clip's last 17 frames are cut too, "
                               "because the next clip carries on from "
                               "before them."}),
                "last_clip": ("BOOLEAN", {
                    "default": False,
                    "label_on": "keep its ending",
                    "label_off": "no",
                    "tooltip": "Turn on for the last clip of a chain only. "
                               "With Geiru drop on, its last 17 frames are "
                               "kept, picture and sound, since no clip comes "
                               "after it. Only this clip's ending changes: "
                               "leave Geiru drop on in Motion Context. Does "
                               "nothing with Geiru drop off."}),
            },
        }

    RETURN_TYPES = ("IMAGE", "AUDIO")
    RETURN_NAMES = ("images", "audio")
    FUNCTION = "trim"
    CATEGORY = "conditioning/minimax"
    DESCRIPTION = ("Cuts the carried-over frames off the front of a decoded "
                   "clip, picture and sound together, so the clips line up "
                   "when joined.")

    def trim(self, images, trim_frames, audio=None, fps=24.0, match_tail=True,
             level_first_frame=True, geiru_drop=None, last_clip=False):
        n = max(0, int(trim_frames))
        drop = _drop_frames(geiru_drop)
        if drop and last_clip:
            # no clip carries on from before this clip's end, so its ending
            # stays; Geiru drop still decided how the clip started
            _LOG.info("h3_motion_context: last clip, so its last %d frames "
                      "are kept", drop)
            drop = 0
        total = int(images.shape[0])
        if n + drop >= total:
            raise ValueError(
                "h3_motion_context: asked to trim %d frames from the start "
                "and %d from the end of a %d frame clip" % (n, drop, total))
        end = total - drop
        out_images = images[n:end] if (n or drop) else images
        if n and level_first_frame and end - n >= 2:
            out_images = self._level_first(out_images)
        frames_left = end - n

        out_audio = audio
        if audio is not None:
            waveform = audio["waveform"]
            sr = int(audio["sample_rate"])
            seconds = n / float(fps)
            cut = int(round(seconds * sr))
            length = int(waveform.shape[-1])
            if cut >= length:
                raise ValueError(
                    "h3_motion_context: trimming %.3fs from %.3fs of audio would "
                    "leave nothing. Check that fps matches the clip."
                    % (seconds, length / sr))
            waveform = waveform[..., cut:]

            want = int(round(frames_left / float(fps) * sr))
            if drop:
                # cut at the frame, measured from the head, so the end lands
                # exactly where the picture ends whatever H3's audio grid did
                have = int(waveform.shape[-1])
                waveform = waveform[..., :want]
                _LOG.info("h3_motion_context: Geiru drop, last %d frames "
                          "cut (%d audio samples)", drop,
                          max(0, have - int(waveform.shape[-1])))

            if match_tail:
                have = int(waveform.shape[-1])
                if have > want:
                    over = have - want
                    waveform = waveform[..., :want]
                    _LOG.info("h3_motion_context: tail trimmed %d samples "
                              "(%.2fms) so audio matches %d frames exactly",
                              over, over / sr * 1000.0, frames_left)
                elif have < want:
                    # H3 rounds to the nearest audio step, so a third of
                    # clip lengths ship slightly LESS sound than picture
                    # rather than more. The missing samples are sound
                    # that was never generated, so zero is the honest
                    # fill; anything else would fabricate or attenuate
                    # real content to hide a seam. Leaving it short
                    # instead drifts every later clip earlier, and unlike
                    # the long case that error compounds down the chain.
                    # This also restores what the vae path assumes when
                    # it sets overhang to 0.
                    missing = want - have
                    waveform = torch.nn.functional.pad(waveform,
                                                       (0, missing))
                    _LOG.info("h3_motion_context: tail padded %d zero "
                              "samples (%.2fms) so audio matches %d "
                              "frames exactly",
                              missing, missing / sr * 1000.0, frames_left)

            out_audio = {"waveform": waveform, "sample_rate": sr}
            _LOG.info("h3_motion_context: %d frames / %.4fs picture, %.4fs sound, "
                      "drift %.2fms",
                      frames_left, frames_left / float(fps),
                      int(waveform.shape[-1]) / sr,
                      abs(frames_left / float(fps) - int(waveform.shape[-1]) / sr) * 1000.0)
        elif n:
            _LOG.info("h3_motion_context: trimmed %d leading frames, %d remain. "
                      "No audio wired; if this clip has sound, mux it through "
                      "this node or it will run %.3fs ahead of the picture.",
                      n, frames_left, n / float(fps))

        return (out_images, out_audio)

    @staticmethod
    def _level_first(images):
        """The first kept frame at the brightness and color of the next.

        It is the first frame H3 made itself, and it comes out at the
        level of its too-bright redraw of the pinned frames (see
        level_match.py)."""
        first = images[0].detach().float().cpu().numpy()
        after = images[1].detach().float().cpu().numpy()
        fixed, gain = level_match(first, after, top=1.0)
        out = images.clone()
        out[0] = torch.from_numpy(fixed).to(device=images.device,
                                             dtype=images.dtype)
        _LOG.info("h3_motion_context: first frame after the trim leveled to "
                  "the next, gain R %.3f G %.3f B %.3f", *gain)
        return out


def _under_root(root, path, default=""):
    """Resolve `path` inside `root`. None if it would escape.

    Absolute paths are allowed only when they already live under root.
    Relative paths join onto root. Compared case-insensitively where the
    filesystem is (normcase), so D:\\Temp and D:\\TEMP are the same root.
    """
    root = os.path.realpath(root)
    p = (path or "").strip().strip('"').strip("'") or default
    if not p:
        return None
    resolved = os.path.realpath(p if os.path.isabs(p) else os.path.join(root, p))
    r, c = os.path.normcase(root), os.path.normcase(resolved)
    if c != r and not c.startswith(r.rstrip(os.sep) + os.sep):
        return None
    return resolved


def _under_output(path):
    """Resolve `path` inside ComfyUI's output folder. None if it would escape.

    This is what keeps latent_path from becoming an arbitrary file read or a
    delete-anywhere on Clear.
    """
    return _under_root(folder_paths.get_output_directory(), path, "h3_context")


LATENT_FOLDERS = ("output", "input")


def _resolve_input_latent(path):
    """A latent FILE inside ComfyUI's input folder (uploaded via /upload/image).

    Input mode never picks slots from a folder: the uploader names the exact
    file, so there is nothing to choose between.
    """
    c = _under_root(folder_paths.get_input_directory(), path)
    if not c:
        raise FileNotFoundError(
            "h3_motion_context: path must name a file inside the ComfyUI "
            "input folder.")
    if not os.path.isfile(c):
        raise FileNotFoundError(
            "h3_motion_context: no latent file %r in the ComfyUI input "
            "folder." % (path or "").strip())
    return c


def _resolve_latent_path(path, clip_index=0, folder="output"):
    """Turn the loader's path input into a concrete file under output/.

    Accepts a path relative to ComfyUI's output folder, an absolute path
    that already lives there, or a directory in either form. For a
    directory, clip_index must be a positive slot: clip 1 is
    *_00001.safetensors. Auto-mode files carry a trailing underscore
    (*_00001_.safetensors) and are never matched, because their numbers
    count runs and could hold a reject. clip_index 0 is handled by the
    Load node itself (no file, first clip). folder="input" reads one file
    from the input folder instead; see _resolve_input_latent.
    """
    if folder == "input":
        return _resolve_input_latent(path)
    if folder != "output":
        raise ValueError("h3_motion_context: folder must be one of %s, got %r."
                         % (", ".join(LATENT_FOLDERS), folder))
    c = _under_output(path)
    if not c:
        raise FileNotFoundError(
            "h3_motion_context: path must stay inside the ComfyUI output folder.")
    if os.path.isfile(c):
        return c
    if os.path.isdir(c):
        idx = int(clip_index)
        if idx <= 0:
            raise FileNotFoundError(
                "h3_motion_context: clip_index 0 does not load a file.")
        # indexed slots use the natural name: clip 2 lives in
        # *_00002.safetensors. Auto-mode files carry a trailing
        # underscore (*_00002_.safetensors) and are deliberately
        # NOT matched: their numbers count runs, not clips, so a
        # reject could be sitting in any of them.
        endings = ("_%05d.safetensors" % idx,
                   "_clip%03d.safetensors" % idx)  # older versions
        files = [os.path.join(c, f) for f in os.listdir(c)
                 if f.endswith(endings)]
        if not files:
            near = [f for f in os.listdir(c)
                    if f.endswith("_%05d_.safetensors" % idx)]
            hint = ""
            if near:
                hint = (" Found %s, which is an auto-numbered save "
                        "(trailing underscore = numbered by RUN, so "
                        "it may be a reject). If it really is clip "
                        "%d, rename it to drop the trailing "
                        "underscore: %s" %
                        (near[0], idx,
                         near[0].replace("_%05d_" % idx,
                                         "_%05d" % idx)))
            raise FileNotFoundError(
                "h3_motion_context: no saved latent for clip %d "
                "(no *_%05d.safetensors in %s).%s"
                % (idx, idx, c, hint))
        return max(files, key=os.path.getmtime)
    raise FileNotFoundError(
        "h3_motion_context: %r is neither a file nor a folder under the "
        "ComfyUI output directory." % ((path or "").strip() or "h3_context"))


def _latent_folder(path):
    """Directory that holds this chain's slot files, or None.

    Refuses anything outside ComfyUI's output folder so Clear cannot
    delete numbered safetensors elsewhere on disk.
    """
    c = _under_output(path)
    if not c:
        return None
    if os.path.isdir(c):
        return c
    if os.path.isfile(c):
        return os.path.dirname(c)
    return None


def _clip_slot_exists(latent_path, clip_index=1):
    try:
        _resolve_latent_path(latent_path, int(clip_index))
        return True
    except FileNotFoundError:
        return False


_CHAIN_SLOT_FILE = re.compile(
    r"(?:_\d{5}|_\d{5}_|_clip\d{3})\.safetensors(?:\.tmp)?$"
)


def _clear_clip_slots(latent_path):
    """Delete numbered chain slots. Custom filenames are left alone."""
    folder = _latent_folder(latent_path)
    if not folder:
        return 0
    removed = 0
    for name in os.listdir(folder):
        if not _CHAIN_SLOT_FILE.search(name):
            continue
        fp = os.path.join(folder, name)
        try:
            os.remove(fp)
        except OSError:
            gc.collect()
            os.remove(fp)
        removed += 1
    if removed:
        _LOG.info("h3_motion_context: cleared %d chain slot(s) from %s",
                  removed, folder)
    return removed


def register_chain_routes():
    """POST slot_exists / clear_latents for the Chain node's start and Clear."""
    try:
        from aiohttp import web
        from server import PromptServer
    except ImportError:
        return
    server = getattr(PromptServer, "instance", None)
    if server is None or getattr(register_chain_routes, "_done", False):
        return

    from .csrf_guard import require_same_origin

    @server.routes.post("/h3_motion_context/slot_exists")
    @require_same_origin
    async def _slot_exists_route(request):
        data = await request.json()
        exists = _clip_slot_exists(data.get("latent_path") or "h3_context",
                                   int(data.get("clip_index") or 1))
        return web.json_response({"exists": exists})

    @server.routes.post("/h3_motion_context/clear_latents")
    @require_same_origin
    async def _clear_latents_route(request):
        data = await request.json()
        n = _clear_clip_slots(data.get("latent_path") or "h3_context")
        return web.json_response({"removed": n})

    register_chain_routes._done = True


def _write_safetensors(path, tensors, metadata=None):
    # safetensors load_file memory-maps on Windows. Overwriting a mapped
    # slot (re-roll, or Load 0 aimed at the file Save is about to replace)
    # fails with os error 1224. Write a sibling temp file and replace.
    # metadata: extra labels stored in the file's header, as text.
    labels = {"format": "h3_motion_context_av_v1"}
    labels.update({str(k): str(v) for k, v in (metadata or {}).items()})
    tmp = path + ".tmp"
    try:
        _st_save(tensors, tmp, metadata=labels)
        try:
            os.replace(tmp, path)
        except OSError:
            gc.collect()
            os.replace(tmp, path)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


class MiniMaxH3MotionContextSaveLatent:
    """Save an H3 AV latent to disk so the NEXT run can load it.

    Wiring the sampler's output straight into context_latent is a cycle:
    the sampler would be consuming its own result. The latent that motion
    context needs is the PREVIOUS clip's, which lives in the previous run,
    so it has to cross runs through disk, the same way the frames and
    audio already do. Stock Save/Load Latent can't serialize H3's nested
    video/audio pair; this saves the two streams side by side.
    """

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "latent": ("LATENT", {
                    "tooltip": "The sampler's output, the same one you "
                               "decode."}),
                "filename_prefix": ("STRING", {
                    "default": "h3_context/clip",
                    "tooltip": "Folder and name under ComfyUI's output "
                               "folder. Keep every clip of a chain in one "
                               "folder."}),
                "clip_index": ("INT", {
                    "default": 1, "min": 0, "max": 9999, "step": 1,
                    "tooltip": "Which clip of the chain this is, starting at "
                               "1. Re-rolling a clip overwrites its own "
                               "file. The Chain node sets this. 0 saves a "
                               "new file every run, outside any chain."}),
            },
            "optional": {
                # Optional and last on purpose: saved workflows load
                # unchanged. Inputs only, never widgets.
                "pin_frames": ("INT", {
                    "forceInput": True,
                    "tooltip": "Wire from Motion Context's trim_frames. "
                               "Recorded so Chain Upscale knows the "
                               "carried-over length."}),
                "prompt": ("STRING", {
                    "forceInput": True,
                    "tooltip": "Wire in this clip's prompt text. Recorded so "
                               "Chain Prompt can give the upscale the right "
                               "prompt for every clip."}),
                "geiru_drop": ("INT", {
                    "forceInput": True,
                    "tooltip": "Wire from Motion Context's geiru_drop. "
                               "Recorded so Chain Upscale matches it."}),
                "conditioning": ("CONDITIONING", {
                    "tooltip": "Wire the plain Reference to Video "
                               "conditioning, not Motion Context's output. "
                               "Saved with the clip, so Chain Upscale "
                               "refines it with exactly this prompt and these "
                               "references, without a text encoder."}),
            },
            "hidden": {"graph": "PROMPT", "unique_id": "UNIQUE_ID"},
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("latent_path",)
    FUNCTION = "save"
    OUTPUT_NODE = True
    CATEGORY = "conditioning/minimax"
    DESCRIPTION = ("Saves this clip so the next one can continue from it. "
                   "Also records the carried-over length, the Geiru drop, "
                   "the prompt, the LoRAs, any upscale protection and, "
                   "when wired, the conditioning, for Chain Upscale.")

    def save(self, latent, filename_prefix, clip_index=0, pin_frames=None,
             prompt=None, geiru_drop=None, conditioning=None, graph=None,
             unique_id=None):
        if _st_save is None:
            raise RuntimeError("h3_motion_context: safetensors is not "
                               "available; cannot save latents.")
        parts = _streams_from_latent(latent)
        if len(parts) < 2:
            raise ValueError(
                "h3_motion_context: latent has no audio stream; wire the "
                "sampler output of an H3 AV graph.")
        video = parts[0].cpu().contiguous()
        audio = parts[1].cpu().contiguous()
        folder, filename, counter, _, _ = folder_paths.get_save_image_path(
            filename_prefix, folder_paths.get_output_directory())
        if int(clip_index) > 0:
            # fixed slot with the natural name: clip 2 -> *_00002. A
            # re-roll of this clip overwrites its own save, so rejects
            # never accumulate or get loaded later. Auto mode (below)
            # keeps a trailing underscore, which is what excludes its
            # run-numbered files from indexed loading.
            path = os.path.join(folder, "%s_%05d.safetensors"
                                % (filename, int(clip_index)))
        else:
            path = os.path.join(folder, "%s_%05d_.safetensors"
                                % (filename, counter))
        labels = {}
        if pin_frames is not None:
            if int(pin_frames) < 0:
                raise ValueError("h3_motion_context: pin_frames is %d; wire "
                                 "it from H3 Motion Context's trim_frames."
                                 % int(pin_frames))
            labels["pin_frames"] = int(pin_frames)
        if prompt is not None:
            labels["prompt"] = str(prompt)
        if geiru_drop is not None:
            labels["geiru_drop"] = _drop_frames(geiru_drop)
        # H3MC-HOOK: another pack's upscale protection for this clip, from
        # the note on the sampler's latent, so Chain Upscale protects this
        # clip the way it was made. Refuses a malformed record before
        # anything is written.
        guard = clip_record.guard_text(latent.get(NOTE_KEY)
                                       if isinstance(latent, dict) else None)
        if guard is not None:
            labels[clip_record.GUARD_LABEL] = guard
        tensors = {"video": video, "audio": audio}
        if conditioning is not None:
            # refuses, saying where, before anything is written
            cond_tensors, structure = clip_record.pack_conditioning(
                conditioning)
            tensors.update(cond_tensors)
            labels[clip_record.COND_LABEL] = structure
        lora_note = self._record_loras(graph, unique_id, labels)
        _write_safetensors(path, tensors, labels)
        if conditioning is not None:
            self._check_conditioning(path, conditioning, labels)
        _LOG.info("h3_motion_context: saved AV latent to %s (video %s, "
                  "audio %s%s%s%s%s%s%s)", path, tuple(video.shape),
                  tuple(audio.shape),
                  "" if guard is None else ", upscale protection recorded",
                  "" if pin_frames is None
                  else ", pin %d frames" % int(pin_frames),
                  "" if prompt is None else ", prompt recorded",
                  "" if geiru_drop is None
                  else ", Geiru drop %d" % labels["geiru_drop"],
                  "" if conditioning is None else ", conditioning recorded",
                  lora_note)
        # report the file like stock Save Latent's ui.latents, so an HTTP
        # client can find it in /history and fetch it through /view
        subfolder = os.path.relpath(os.path.dirname(path),
                                    folder_paths.get_output_directory())
        subfolder = "" if subfolder == "." else subfolder.replace(os.sep, "/")
        return {"ui": {"latents": [{"filename": os.path.basename(path),
                                    "subfolder": subfolder,
                                    "type": "output"}]},
                "result": (path,)}


    @staticmethod
    def _record_loras(graph, unique_id, labels):
        """Record the LoRAs on the samplers' model, read from the workflow
        being run. One that cannot be read is recorded as a problem and
        warned about, never stops the save: Chain Upscale refuses that
        clip only if asked to use the clip's LoRAs."""
        if not graph or unique_id is None:
            return ""
        loras, problem = clip_record.lora_chain(graph, unique_id)
        if problem:
            labels[clip_record.LORAS_PROBLEM] = problem
            _LOG.warning("h3_motion_context: LoRAs not recorded: %s. Chain "
                         "Upscale can still use the LoRAs on its own wire.",
                         problem)
            return ", LoRAs not recorded"
        labels.update(clip_record.lora_labels(
            loras, lambda name: folder_paths.get_full_path("loras", name)))
        return (", LoRAs: %s" % labels[clip_record.LORAS_TEXT]
                if loras else ", no LoRAs")

    @staticmethod
    def _check_conditioning(path, conditioning, labels):
        """Read the conditioning back from the file just written and check
        it is the same. If not, the clip is saved again without it and the
        run stops, so no clip carries a conditioning that is not its own."""
        from .upscale_plan import fingerprint
        data = _st_load(path)
        try:
            stored = {k: v.clone() for k, v in data.items()
                      if k.startswith(clip_record.COND_PREFIX)}
            restored = clip_record.unpack_conditioning(
                stored, labels[clip_record.COND_LABEL])
            same = fingerprint(restored) == fingerprint(conditioning)
            video, audio = data["video"].clone(), data["audio"].clone()
        finally:
            del data
            gc.collect()
        if same:
            return
        labels.pop(clip_record.COND_LABEL, None)
        _write_safetensors(path, {"video": video, "audio": audio}, labels)
        raise RuntimeError(
            "h3_motion_context: the conditioning read back from %s is not "
            "the one saved, so ComfyUI's conditioning has changed in a way "
            "this pack cannot store. The clip was saved without it. Unwire "
            "Save Latent's conditioning and wire it into Chain Upscale "
            "instead, and update this pack." % path)


class MiniMaxH3MotionContextLoadLatent:
    """Load a saved H3 AV latent for the context_latent input.

    clip_index means exactly what it says: set it to the clip you want to
    CONTINUE FROM, and that clip's slot is loaded. Generating clip 2 from
    clip 1: Load node 1, Save node 2. Use H3 Motion Context Chain to
    advance the pair and queue: Approve walks forward, Run/Re-roll stays
    on the current slot (use it instead of ComfyUI's Run), Chain is
    Approve on a loop (at 0/1 with no clip 1 yet it generates that
    first), Reset sets Load 0 / Save 1, Clear latents deletes numbered
    slots. All three nodes must sit in the same canvas group.

    At 0 there is no previous clip: the loader returns nothing and Motion
    Context passes the conditioning through. First clip of a chain is
    Load 0 / Save 1, then Load 1 / Save 2, and so on.

    By default the output is ONLY for the Motion Context node's
    context_latent input. It is not a decodable latent, so do not wire it
    into VAE decode. Turn on stock_format for a standard H3 AV latent that
    stock nodes accept instead.

    It also hands out the chain position as plain numbers, for anything
    else in the graph that needs it (a per-shot prompt switch, say):
    clip_index is the clip being continued from, shot is the clip being
    generated. Both are read from the clip_index widget, which the Chain
    buttons write before every run, so they follow Approve, Chain,
    Run/Re-roll and a manual jump back to an earlier clip. Take the number
    from these outputs rather than converting clip_index into an input:
    the Chain buttons write to the widget, and a converted widget is no
    longer there for them to write to.
    """

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "latent_path": ("STRING", {
                    "default": "h3_context",
                    "tooltip": "The chain folder, or one saved file, under "
                               "ComfyUI's output folder. Use the same folder "
                               "as Save Latent."}),
                "clip_index": ("INT", {
                    "default": 0, "min": 0, "max": 9999, "step": 1,
                    "tooltip": "The clip to continue from. 0 on the first "
                               "clip, which loads nothing. The Chain node "
                               "sets this."}),
            },
            "optional": {
                # Optional and last on purpose. ComfyUI stores widget
                # values by position, so new widgets go at the end.
                "stock_format": ("BOOLEAN", {
                    "default": False,
                    "tooltip": "Off: only for Motion Context's "
                               "context_latent. On: a standard H3 latent "
                               "that stock nodes accept, like samplers and "
                               "Separate AV Latent."}),
                "folder": (list(LATENT_FOLDERS), {
                    "default": "output",
                    "tooltip": "output: the normal chain folder. input: one "
                               "file in ComfyUI's input folder, for example "
                               "uploaded by another tool."}),
            },
        }

    # New outputs go after LATENT. Saved graphs link outputs by position,
    # so LATENT has to stay first and keep its name.
    RETURN_TYPES = ("LATENT", "INT", "INT")
    RETURN_NAMES = ("LATENT", "clip_index", "shot")
    OUTPUT_TOOLTIPS = (
        "Into Motion Context's context_latent. Empty on the first clip.",
        "The clip being continued from. 0 on the first clip.",
        "The clip being made, starting at 1. Use it to pick per-shot prompts "
        "or settings.",
    )
    FUNCTION = "load"
    CATEGORY = "conditioning/minimax"
    DESCRIPTION = ("Loads the previous clip for Motion Context. Also outputs "
                   "the chain position, for picking per-shot prompts.")

    @classmethod
    def IS_CHANGED(cls, latent_path, clip_index=0, stock_format=False,
                   folder="output"):
        # the path string stays constant while the file behind it changes
        # (an overwritten slot), so cache on the resolved file identity
        # instead, otherwise ComfyUI would happily serve a stale latent
        # forever. Index 0 never reads a file.
        if int(clip_index) <= 0:
            return "disabled"
        try:
            p = _resolve_latent_path(latent_path, clip_index, folder)
            return "%s:%d:owned" % (p, os.stat(p).st_mtime_ns) + (
                ":stock" if stock_format else "")
        except Exception:
            return float("NaN")  # unresolvable: never cache

    def load(self, latent_path, clip_index=0, stock_format=False,
             folder="output"):
        index = max(0, int(clip_index))
        shot = index + 1
        if index <= 0:
            return (None, index, shot)
        if _st_load is None:
            raise RuntimeError("h3_motion_context: safetensors is not "
                               "available; cannot load latents.")
        path = _resolve_latent_path(latent_path, clip_index, folder)
        data = _st_load(path)
        if "video" not in data or "audio" not in data:
            raise ValueError(
                "h3_motion_context: %s is not an h3_motion_context latent "
                "(missing video/audio streams). Was it saved by the stock "
                "Save Latent node instead?" % path)
        # copy off the mmap so a later Save can overwrite this slot on Windows
        video = data.pop("video").contiguous().clone()
        audio = data.pop("audio").contiguous().clone()
        _LOG.info("h3_motion_context: loaded AV latent from %s", path)
        # H3MC-HOOK: where the chain lives and which clip this is, carried
        # on the latent for packs that read it (see NOTE_KEY), so they can
        # load other clips of the chain with no folder typed. Only a chain
        # folder is a chain: a single file (or the input folder, which
        # holds single files) gives chain_folder None, because loading
        # "clip N" from a file hands back that same file whatever N is.
        chain = _under_output(latent_path) if folder == "output" else None
        note = {"chain_folder": latent_path
                if chain and os.path.isdir(chain) else None,
                "folder": folder, "clip_index": index, "shot": shot}
        if stock_format:
            # opted in: the standard nested AV latent stock nodes expect
            import comfy.nested_tensor
            return ({"samples": comfy.nested_tensor.NestedTensor(
                (video, audio)), NOTE_KEY: note}, index, shot)
        # a plain list, not a NestedTensor: only this repo's context_latent
        # input accepts it, which is the point. It cannot be mistaken for
        # a decodable latent without failing loudly downstream.
        return ({"samples": [video, audio], NOTE_KEY: note}, index, shot)


class MiniMaxH3MotionContextChain:
    """Approve, Run/Re-roll, auto-chain, reset indices, or clear slots.

    Load, Save, and this node must sit in the same canvas group or the
    buttons do nothing. Chain is Approve on a loop. At Load 0 / Save 1
    with no clip 1 on disk it generates that first clip instead of
    advancing into a missing file. segments > 0 stops Chain after that
    many clips; 0 keeps going until Stop. Reset only sets 0/1. Clear
    latents deletes numbered chain slots, not custom filenames.
    Execute is a no-op; the buttons and two HTTP routes do the work.
    """

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "segments": ("INT", {
                    "default": 0, "min": 0, "max": 9999, "step": 1,
                    "tooltip": "How many clips Chain makes before stopping. "
                               "0 keeps going until you click Stop."
                }),
            },
        }

    RETURN_TYPES = ()
    FUNCTION = "noop"
    OUTPUT_NODE = True
    CATEGORY = "conditioning/minimax"
    DESCRIPTION = ("Buttons that move a chain forward one clip at a time. "
                   "Load, Save and this node must sit in the same group.")

    def noop(self, segments=0):
        return ()


NODE_CLASS_MAPPINGS = {
    "MiniMaxH3MotionContext": MiniMaxH3MotionContext,
    "MiniMaxH3MotionContextTrim": MiniMaxH3MotionContextTrim,
    "MiniMaxH3MotionContextSaveLatent": MiniMaxH3MotionContextSaveLatent,
    "MiniMaxH3MotionContextLoadLatent": MiniMaxH3MotionContextLoadLatent,
    "MiniMaxH3MotionContextChain": MiniMaxH3MotionContextChain,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "MiniMaxH3MotionContext": "H3 Motion Context",
    "MiniMaxH3MotionContextTrim": "H3 Motion Context Trim",
    "MiniMaxH3MotionContextSaveLatent": "H3 Motion Context Save Latent",
    "MiniMaxH3MotionContextLoadLatent": "H3 Motion Context Load Latent",
    "MiniMaxH3MotionContextChain": "H3 Motion Context Chain",
}
