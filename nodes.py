"""Hold previous-clip motion at the head of an H3 clip.

Wire it between a stock H3 conditioning node and the sampler:

    MiniMaxH3ImageToVideo / MiniMaxH3ReferenceToVideo (or the t2v path)
        -> H3 Motion Context      <- previous clip's latent, from Load Latent
        -> guider / sampler       <- this node's latent into latent_image

The previous clip's last frames are written straight into this clip's own
latent and locked with a noise mask of 0 (the masked hold). H3 feeds
mask-0 frames to the model clean at the condition timestep, the same way
it reads a keyframe, but inside the clip: no extra tokens and no redraw.
The sound is held the same way, from the first held frame to the
previous clip's real end, so it runs on unbroken across the join. The
held frames sit at the head of the delivered timeline, where the Trim
node removes them. Credit: Roycho (Geiru Context Suite), from seitanism
(MultiRef).

Version 1.0 retired the pinned hold, which pinned the run as extra
keyframes that the model redrew a little bright, and with it chaining
from decoded frames. The masked hold needs the previous clip's latent.

Geiru drop drops the previous clip's last 17 frames so they are made
again. H3's last frames come out a little degraded, and the motion at the
end of a clip winds down, which can slow down or stiffen the motion after
the join in the next clip. Credit: Roycho, Geiru Context Suite.
It is set here and only here: the node's geiru_drop output carries it to
Trim, which cuts the dropped frames, and to Save Latent, which records it
for H3 Chain Upscale.
"""

import gc
import logging
import os
import re
import stat

import folder_paths
import torch

try:
    from safetensors.torch import load_file as _st_load, save_file as _st_save
except ImportError:  # ComfyUI always ships safetensors; belt and braces
    _st_load = _st_save = None

from . import clip_record
from .layout_contract import ensure as _ensure_layout_contract
from .layout_contract import is_checked as _layout_checked
from .safe_paths import outside, tidy

_LOG = logging.getLogger("h3_motion_context")


def _ensure_layout_ok():
    """Prove ComfyUI still places an audio keyframe the way this pack
    needs, once.

    The voice reference is an audio keyframe placed with a fractional,
    negative anchor index so it ends exactly where the held sound starts.
    That is legal arithmetic in the layout, but no stock node produces
    one, so nothing upstream tests it. layout_contract.py checks it
    before the first render. See it for what is checked and why.

    Run on first use rather than at import: the pack sitting in
    custom_nodes changes nothing until you actually chain a clip.
    """
    _ensure_layout_contract("holding a clip")


FRAME_PER_TOKEN = (1, 4, 4, 4, 4)
FPS = 24  # H3's native rate; audio latents run at 40 Hz, hence FRAME_RESCALE 5/3
FRAME_RESCALE = 5.0 / 3.0
AUDIO_HZ = 40.0

# The only hold since 1.0. Still written into the latent's note (NOTE_KEY)
# because other packs read it there.
HOLD = "masked"
# Geiru Context's drop_last: the previous clip is treated as ending this
# many frames early. A whole 1, 4, 4, 4, 4 cycle (17 frames, 5 steps).
GEIRU_FRAMES = 17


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
    and 56 land on 2, 7, 12 and 17 steps.
    """
    k, covered = 0, 0
    while covered < n:
        covered += FRAME_PER_TOKEN[k % 5]
        k += 1
    return k if covered == n else None


def _voice_window(prev_frames, held_first, a_frames):
    """The previous clip's sound to give as a reference, ahead of the
    sound that is held.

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


# H3MC-HOOK: a note other packs can read off the latent, saying what Motion
# Context did with it. A latent without it works the same.
#
#   from Load Latent      chain_folder, folder, clip_index, shot
#   from Motion Context   hold (always "masked" since 1.0), held ([first
#                         step, step count] or None), context (True when a
#                         previous clip was held), geiru_drop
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
                               "Video, Image to Video or Text to Video).",
                }),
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
                               "its end. The sound under the held frames is "
                               "always locked in; anything longer than that "
                               "is also given as a reference from just "
                               "before the clip, so voices heard earlier "
                               "carry on (try 120 or more for several "
                               "speakers). 0, or no longer than the held "
                               "frames, adds nothing. Longer costs a little "
                               "time and VRAM."}),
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
                    "tooltip": "How gently the carried sound hands over to "
                               "the new sound. Stops pops on noisy sound "
                               "like water or wind. 12 is the default, 0 "
                               "switches at once. Only works with Geiru "
                               "drop on; with it off there is no room and "
                               "the sound switches at once."}),
            },
            "optional": {
                "context_latent": ("LATENT", {
                    "tooltip": "The previous clip's latent, from Load Latent. "
                               "Empty on the first clip, which then runs "
                               "as a normal clip. Must be the same size as "
                               "this clip."}),
            },
            # the run's own list of nodes, read only to check that the
            # latent output is wired to something
            "hidden": {"graph": "DYNPROMPT", "unique_id": "UNIQUE_ID"},
        }

    RETURN_TYPES = ("CONDITIONING", "INT", "LATENT", "INT")
    RETURN_NAMES = ("conditioning", "trim_frames", "latent", "geiru_drop")
    OUTPUT_TOOLTIPS = (
        "Into the guider or sampler.",
        "How many frames were carried over. Wire it into Trim, Save Latent's "
        "pin_frames, and Sparse Hold if you use it.",
        "Into the sampler's latent_image, in place of the empty latent. It "
        "carries the held frames.",
        "The Geiru drop setting (17 when on, 0 when off). Wire it into Trim "
        "and Save Latent.",
    )
    FUNCTION = "apply"
    CATEGORY = "conditioning/minimax"
    DESCRIPTION = ("Carries the end of the previous clip, picture and sound, "
                   "into the start of this one, so the new clip picks up the "
                   "real motion. Goes between your H3 conditioning node and "
                   "the sampler.")

    def apply(self, conditioning, latent, context_length,
              audio_context_length=18, geiru_drop=False, sound_release=12,
              context_latent=None, graph=None, unique_id=None):
        drop = _drop_frames(geiru_drop)
        if context_latent is None:
            return (conditioning, 0,
                    _with_note(latent, hold=HOLD, held=None, context=False,
                               geiru_drop=drop), drop)
        graph = clip_record.live_graph(graph)
        if str(unique_id) in graph \
                and not clip_record.output_linked(graph, unique_id, 2):
            # the held frames travel in the latent output. With it unwired
            # the sampler gets the empty latent, and the chain loses its
            # join with no error anywhere.
            raise ValueError(
                "h3_motion_context: this node's latent output is not wired. "
                "It carries the previous clip's held frames: wire it into "
                "the sampler's latent_image, in place of the empty latent.")
        return self._hold(conditioning, latent, context_length,
                          audio_context_length, drop, context_latent,
                          sound_release) + (drop,)

    @staticmethod
    def _keep_keyframes(conditioning, frames, frame_count):
        """The keyframes already on the conditioning that survive the hold.

        A last_frame anchor, or an Add Guide anchor past the held head, is
        a legitimate companion to a chained head: the held frames decide
        how the clip starts, the anchor decides what happens where it
        sits. Anchors inside the held head are dropped, because those
        frames are already decided, and so is incoming sound-only
        keyframe, because the held sound decides how this clip's sound
        starts. An anchor past this clip's end is a wiring error.
        Returns (conditioning, picture anchors dropped, sound dropped).
        """
        out, dropped, dropped_audio = [], [], 0
        for emb, extra in conditioning:
            d = dict(extra)
            kept = []
            for kf in d.get("minimax_keyframes") or []:
                p = kf.get("resolved_frame_index", 0)
                if p >= frame_count:
                    raise ValueError(
                        "h3_motion_context: the conditioning carries a "
                        "keyframe anchored at frame %s, but this clip is "
                        "only %d frames. Wire the conditioning and the "
                        "latent from the same node." % (p, frame_count))
                if "audio_latent" in kf and "latent" not in kf:
                    dropped_audio += 1
                    continue
                if p < frames:
                    dropped.append(p)
                    continue
                kept.append(dict(kf))
            d["minimax_keyframes"] = kept
            out.append([emb, d])
        return out, dropped, dropped_audio

    def _hold(self, conditioning, latent, context_length,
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
                  sound from before the held part, as an audio keyframe
                  that ends exactly where the held sound starts, at this
                  clip's audio step 0. Voices heard earlier in the
                  previous clip are then heard again. Otherwise no audio
                  keyframe.
        release   the held sound ends where H3's own sound starts. A hard
                  switch there popped on a raging river: H3 cannot pick up
                  the exact noise from a cold start. So the last
                  sound_release held steps are let go gradually, the mask
                  rising from 0 towards 1, and H3 hands over smoothly. The
                  release never reaches back past the join (the held
                  frames' end), so the sound across the join stays exact.

        Credit: Roycho (Geiru Context Suite), from seitanism (MultiRef).
        """
        import comfy.nested_tensor

        _ensure_layout_ok()
        noted = context_latent
        full_video, full_audio = _streams_from_latent(context_latent)[:2]
        full_steps = int(full_video.shape[-3])
        context_latent, _ = _drop_tail(context_latent, drop)
        frames = int(context_length)
        steps = _steps_for_frames(frames)
        if steps is None:
            raise ValueError("h3_motion_context: %d frames is not a whole "
                             "number of latent steps" % frames)

        video, audio = _streams_from_latent(latent)[:2]
        prev_video = _streams_from_latent(context_latent)[0]
        unbatched = video.ndim == 4
        v = video.unsqueeze(0) if unbatched else video
        p = prev_video.unsqueeze(0) if prev_video.ndim == 4 else prev_video
        total, prev_total = int(v.shape[2]), int(p.shape[2])
        if tuple(p.shape[3:]) != tuple(v.shape[3:]):
            # a latent cannot be resized, and a resolution change
            # mid-chain is nearly always a mistake, so say so plainly
            raise ValueError(
                "h3_motion_context: context_latent is %dx%d but this clip "
                "is %dx%d. A latent cannot be resized, so the previous clip "
                "has to be regenerated at this resolution, or the chain "
                "restarted here."
                % (int(p.shape[4]) * 16, int(p.shape[3]) * 16,
                   int(v.shape[4]) * 16, int(v.shape[3]) * 16))
        if int(p.shape[1]) != int(v.shape[1]):
            raise ValueError(
                "h3_motion_context: context_latent has %d channels, this "
                "clip has %d. That is not an H3 video latent from the same "
                "model." % (int(p.shape[1]), int(v.shape[1])))
        start = prev_total - steps
        if start < 0 or start % 5:
            raise ValueError("h3_motion_context: the previous clip's last %d "
                             "steps do not start a 1, 4, 4, 4, 4 cycle. Use "
                             "a clip length from the sync list (141 is "
                             "17n+5 and a multiple of 3)." % steps)
        if steps * 2 >= total:
            raise ValueError("h3_motion_context: a %d step clip is too short "
                             "to hold %d steps" % (total, steps))

        out, dropped, dropped_audio = self._keep_keyframes(
            conditioning, frames, _pixel_frames(total))
        if dropped:
            _LOG.warning(
                "h3_motion_context: dropped %d keyframe anchor(s) at "
                "frame(s) %s: the held head already decides frames 0..%d. "
                "A last_frame anchor is kept.",
                len(dropped), sorted(set(dropped)), frames - 1)
        if dropped_audio:
            _LOG.warning("h3_motion_context: dropped %d audio keyframe(s) "
                         "that came in on the conditioning: the held sound "
                         "decides how this clip's sound starts",
                         dropped_audio)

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
        if a_steps < 1:
            raise ValueError("h3_motion_context: the previous clip's sound is "
                             "too short: it ends at audio step %d, before the "
                             "held part starts at step %d"
                             % (int(pa.shape[-1]), first))
        if a_steps * 2 >= int(a.shape[-1]):
            need = _pixel_frames(total)
            while int(round(FRAME_RESCALE * need)) <= a_steps * 2:
                need += 17
            raise ValueError("h3_motion_context: this clip is too short. At "
                             "%d frames it cannot hold %d frames of the "
                             "previous clip's sound%s. Make it %d frames or "
                             "longer."
                             % (_pixel_frames(total), held_frames,
                                " (%d held and %d of Geiru drop)"
                                % (frames, held_frames - frames)
                                if held_frames > frames else "", need))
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
            _LOG.info("h3_motion_context: sound release cut to %d of %d "
                      "steps: it may not reach back past the join (audio "
                      "step %d)%s", release, int(sound_release), join,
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
        # apply(). held is [first step, step count]: which latent steps are
        # the previous clip's.
        result = _with_note(result, noted, hold=HOLD, held=[0, steps],
                            context=True, geiru_drop=drop)
        _LOG.info("h3_motion_context: latent steps 0..%d = frames 0..%d "
                  "held from the previous clip (its steps %d..%d of %d, "
                  "Geiru drop %d) with a noise mask of 0; sound: audio steps "
                  "0..%d held from the previous clip's audio steps %d..%d "
                  "(to its end, released over its last %d); %s",
                  steps - 1, frames - 1, start, prev_total - 1, full_steps,
                  drop, a_steps - 1, first, first + a_steps - 1, release,
                  ("voices: its audio steps %d..%d (%.2fs) as a reference "
                   "just before the clip" % (
                       window[0], window[1] - 1, voice_steps / AUDIO_HZ))
                  if window else
                  "no voice reference (audio_context_length %d reaches no "
                  "further back than the held sound)"
                  % int(audio_context_length))
        return (out, frames, result)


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
             geiru_drop=None, last_clip=False):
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


def _under_root(root, path, default=""):
    """Resolve `path` inside `root`. None if it would escape.

    Absolute paths are allowed only when they already live under root.
    Relative paths join onto root. Compared case-insensitively where the
    filesystem is (normcase), so D:\\Temp and D:\\TEMP are the same root.
    """
    given, root = root, os.path.realpath(root)
    p = (path or "").strip().strip('"').strip("'") or default
    if not p or outside(p, root, given):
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


def _latent_folder(path, *, missing_ok=False):
    """Resolve an explicit output subfolder, never a file's parent."""
    if (not isinstance(path, str) or not path.strip()
            or path != path.strip().strip('"').strip("'")
            or ".." in re.split(r"[/\\]", path)
            or path.rstrip("/\\").lower().endswith(".safetensors")):
        raise ValueError("Choose an explicit Load folder under output.")
    c = _under_output(path)
    root = os.path.realpath(folder_paths.get_output_directory())
    if not c or os.path.normcase(c) == os.path.normcase(root):
        raise ValueError("Choose a subfolder inside output, not output itself.")
    try:
        info = os.stat(c)
    except FileNotFoundError:
        if missing_ok:
            return None
        raise ValueError("Load folder does not exist.") from None
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError("Load must point to a folder, not a single file.")
    return c


def _clip_slot_exists(latent_path, clip_index=1):
    # Only a genuinely absent directory/slot means "make clip 1". Failed
    # listings, broken links and other I/O errors must stop the controller.
    folder = _latent_folder(latent_path, missing_ok=True)
    if folder is None:
        return False
    endings = ("_%05d.safetensors" % clip_index, "_clip%03d.safetensors" % clip_index)
    for name in os.listdir(folder):
        if name.endswith(endings):
            if not stat.S_ISREG(os.stat(os.path.join(folder, name)).st_mode):
                raise ValueError("The saved clip is not a regular file.")
            return True
    return False


_CHAIN_SLOT_FILE = re.compile(
    r"(?:_\d{5}|_\d{5}_|_clip\d{3})\.safetensors(?:\.tmp)?$"
)


def _clear_clip_slots(latent_path, *, missing_ok=True):
    """Delete numbered chain slots. Custom filenames are left alone."""
    # Nexus can clear takes even when no slots have been saved yet.
    folder = _latent_folder(latent_path, missing_ok=missing_ok)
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
    """Register the Chain node's slot check, preview and confirmed Clear."""
    try:
        from aiohttp import web
        from server import PromptServer
    except ImportError:
        return
    server = getattr(PromptServer, "instance", None)
    if server is None or getattr(register_chain_routes, "_done", False):
        return

    from .csrf_guard import require_same_origin

    async def target(request):
        data = await request.json()
        if not isinstance(data, dict) or data.get("folder") != "output":
            raise ValueError("Select output on Load Latent.")
        return data

    @server.routes.post("/h3_motion_context/slot_exists")
    @require_same_origin
    async def _slot_exists_route(request):
        try:
            data = await target(request)
            exists = _clip_slot_exists(data.get("latent_path"),
                                       int(data.get("clip_index", 1)))
        except (ValueError, TypeError, OSError) as exc:
            return web.json_response({"error": tidy(exc)}, status=400)
        return web.json_response({"exists": exists})

    @server.routes.post("/h3_motion_context/clear_target")
    @server.routes.post("/h3_motion_context/clear_latents")
    @require_same_origin
    async def _clear_latents_route(request):
        try:
            data = await target(request)
            folder = _latent_folder(data.get("latent_path"))
            root = os.path.realpath(folder_paths.get_output_directory())
            name = os.path.relpath(folder, root)
            if request.path.endswith("/clear_target"):
                return web.json_response({"target": name})
            if data.get("confirm") != name:
                raise ValueError("Confirm the exact Load folder before clearing.")
            queue = getattr(server, "prompt_queue", None)
            if queue is None:
                return web.json_response({"error": "Queue unavailable."}, status=503)
            # ComfyUI's PromptQueue uses an RLock. Keep the idle check
            # and deletion together so a worker cannot start in between.
            with queue.mutex:
                if queue.get_tasks_remaining():
                    return web.json_response(
                        {"error": "Wait until the render queue is idle."}, status=409)
                n = _clear_clip_slots(folder, missing_ok=False)
        except (ValueError, TypeError, OSError) as exc:
            return web.json_response({"error": tidy(exc)}, status=400)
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
            "hidden": {"graph": "DYNPROMPT", "unique_id": "UNIQUE_ID"},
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
             unique_id=None, loras=None):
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
        # loras is for callers that apply LoRAs themselves (Nexus), as
        # [(file name, strength)] in the order applied. Not a node input:
        # in a graph the LoRAs are read from the workflow instead.
        if loras is not None:
            labels.update(clip_record.lora_labels(
                list(loras), lambda name: folder_paths.get_full_path("loras",
                                                                     name)))
            lora_note = (", LoRAs: %s" % labels[clip_record.LORAS_TEXT]
                         if loras else ", no LoRAs")
        else:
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
        graph = clip_record.live_graph(graph)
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
    Execute is a no-op; the buttons and HTTP routes do the work.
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
