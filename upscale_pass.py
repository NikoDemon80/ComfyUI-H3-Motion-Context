"""H3 Chain Upscale: upscale a finished low-res chain, clip by clip.

One node, one clip per run. For clip N of a chain saved by H3 Motion
Context Save Latent it:

    1. reads clip N's low-res latent from the chain folder
    2. upscales it in tiles sized from free VRAM        (disk_upscale.py)
    3. refines it in jointly stepped tiles, with clip N-1's finished
       upscale of the overlap held in its head, and noise that matches
       clip N-1 across the overlap                     (chain_upscale.py)
       (refine off: fades its head from clip N-1's upscale instead,
       upscale_join_blend.py)
    4. saves its own upscaled latent for clip N+1
    5. decodes it to PNG frames on disk and writes clip N's video, at 24
       fps, or at 48 with a made-up frame between each pair
       (frame_smooth.py)

Upscaling never joins the movie. The panel's movie button queues one run
with make_movie on, which joins every clip into one movie and upscales
nothing (upscale_plan.py has the cuts).

Everything lands in output_folder, or output/h3_chain_upscale/<chain
folder>/ when that is empty. Each clip keeps a small manifest, so a stopped run picks up where it stopped and a
finished clip is not redone unless something that changes it does.

Per-clip videos keep their whole length, tail included. The joined movie
drops each overlap once, in the right place for picture and for sound.

The pin length and the Geiru drop are read from the chain when Save
Latent recorded them; the Pin and Geiru drop settings are only the
fallback for chains saved without them.

The panel's buttons (web/h3_chain_upscale.js) drive clip_index: the main
button upscales every clip that needs it, in order, then makes the movie
once they are all done; "Clip N only" does the clip at clip_index only if
it needs it; "Redo clip" throws the clip at clip_index away and makes it
again.
"""

import functools
import hashlib
import json
import logging
import os
import random
import re
import threading
import shutil
import tempfile
import time

import comfy.model_management as mm
import folder_paths

from . import clip_record
from . import frame_smooth
from . import sharpen as sharpen_mod
from . import tile_plan
from . import upscale_plan as plan
from .chain_upscale import TOKEN_CEILING, refine_tiled
from .disk_upscale import (
    _decode_audio,
    _decode_video_to_disk,
    _frame_path,
    _saved_frames,
    upscale_list,
    upscale_video,
    write_mp4,
)
from .nodes import _st_load, _under_output, _under_root, _write_safetensors
from .frame_grid import steps_for_frames
from .sigma_tools import start_noise_sigmas
from .upscale_join_blend import blend_head
from .video_out import (
    PREVIEW_SUBDIR,
    CopyRefused,
    join_copies,
    gpu_encoders,
    gpu_for,
    grab_frame,
    make_preview,
    preview_name,
)

_LOG = logging.getLogger("h3_motion_context")

PREFIX = "h3_motion_context: chain upscale"
ROOT = "h3_chain_upscale"
EVENT = "h3mc.upscale"
PIXEL_FORMAT = "yuv420p"

# The refine's starting point when nothing else is set: 63% noise, 4 steps
# to clean. Tested on the low-res refine and on this one; 5 to 7 steps
# barely changed anything.
START_NOISE_DEFAULT = 63.0
UPSCALE_STEPS_DEFAULT = 4


# ===========================================================================
# folders and files
# ===========================================================================

def _chain_id(low):
    """The chain's folder under output/, the same however it was typed."""
    rel = os.path.relpath(low, folder_paths.get_output_directory())
    return os.path.normcase(rel).replace("\\", "/")


def _chain_paths(chain_folder, output_folder=""):
    """(low-res chain folder, upscale folder), both absolute.

    output_folder empty: output/h3_chain_upscale/<chain folder name>.
    Otherwise that folder, under output/. Either way the folder records
    which chain it holds, and a different chain is refused rather than
    mixed into it.
    """
    low = _under_output(chain_folder)
    if not low or not os.path.isdir(low):
        raise FileNotFoundError(
            "%s: %r is not a folder inside ComfyUI's output folder. Use the "
            "same latent_path as the chain's Save Latent node, for example "
            "h3_context, or another H3 Chain Upscale's output_folder."
            % (PREFIX, (chain_folder or "").strip()))
    out = folder_paths.get_output_directory()
    wanted = (output_folder or "").strip().strip('"').strip("'")
    if wanted:
        root = _under_root(out, wanted)
        if not root or os.path.normcase(root) == os.path.normcase(
                os.path.realpath(out)):
            raise ValueError(
                "%s: output_folder %r has to be a folder inside ComfyUI's "
                "output folder, for example renders/my_chain. Leave it "
                "empty for h3_chain_upscale/<chain folder>."
                % (PREFIX, wanted))
    else:
        root = os.path.join(out, ROOT, plan.upscale_folder_name(
            os.path.relpath(low, out)))
    owner = plan.read_json(os.path.join(root, "chain.json")).get("chain")
    if owner and owner != _chain_id(low):
        raise ValueError(
            "%s: %s already holds the upscale of the chain in %s. Pick "
            "another output_folder, or delete that one."
            % (PREFIX, root, owner))
    return low, root


def _movie_path(root, ext=None):
    """The joined movie. Without ext, the one last made (a .mov for
    ProRes), or the .mp4 when there is none yet."""
    if ext is None:
        named = (plan.read_json(os.path.join(root, "chain.json")).get(
            "movie") or {}).get("file")
        if named:
            return os.path.join(root, named)
        ext = "mp4"
    return os.path.join(root, os.path.basename(root) + "_upscaled." + ext)


def _manifest_path(root, index):
    return os.path.join(plan.clip_dir(root, index), "manifest.json")


def _frames_dir(root, index):
    return os.path.join(plan.clip_dir(root, index), "frames")


def _chain_record(root, low):
    """The chain's own record: which chain it is, its noise seed, and the
    last movie built.

    The seed is made once per chain and kept, so every clip's refine draws
    its overlap noise from the same timeline.
    """
    path = os.path.join(root, "chain.json")
    data = plan.read_json(path)
    if "seed" not in data or "chain" not in data:
        data.setdefault("seed", random.SystemRandom().randrange(1, 1 << 62))
        data["chain"] = _chain_id(low)
        os.makedirs(root, exist_ok=True)
        plan.write_json(path, data)
    return path, data


def _load_av(path):
    """(video [1,C,T,H,W], audio [1,32,2,T]) from a Motion Context latent."""
    data = _st_load(path)
    if "video" not in data or "audio" not in data:
        raise ValueError(
            "%s: %s is not a Motion Context latent (no video/audio streams)."
            % (PREFIX, path))
    # copy off the mmap so the file can be overwritten later on Windows
    video = data.pop("video").contiguous().clone()
    audio = data.pop("audio").contiguous().clone()
    if video.ndim == 4:
        video = video.unsqueeze(0)
    if audio.ndim == 3:
        audio = audio.unsqueeze(0)
    return video, audio


MP4_FIELDS = ("codec", "encode", "sound")
# recorded with a video only when it is 48 fps, so clips made at 24 before
# there was a choice still match
RATE_FIELDS = ("frame_rate", "smooth_model", "sharpen")


def rate_fields(frame_rate, smooth_model):
    """What a video records about its frame rate: nothing at 24, the rate
    and the model that made the in-between frames at 48."""
    if str(frame_rate) != "48":
        return {}
    return {"frame_rate": "48", "smooth_model": smooth_model}


def _timed(items, box, key):
    """The items, one at a time, adding the time spent getting each one
    (and everything before it in the line) to box[key]."""
    box.setdefault(key, 0.0)
    it = iter(items)
    while True:
        t0 = time.perf_counter()
        try:
            item = next(it)
        except StopIteration:
            box[key] += time.perf_counter() - t0
            return
        box[key] += time.perf_counter() - t0
        yield item


def _video_times(box, total):
    """box's running totals (each counts the stages before it too) as each
    stage's own seconds, and the encode as what is left of total."""
    order = [k for k in ("smooth", "sharpen") if k in box]
    own, before = {}, 0.0
    for k in order:
        own[k] = max(0.0, box[k] - before)
        before = box[k]
    own["encode"] = max(0.0, total - before)
    return own


def _clear_for_smooth():
    """Everything out of VRAM and RAM before the 48 fps model loads.
    Straight after a render the models fill both, and the frame model then
    runs many times slower (590s against 86s for one clip). The next clip
    loads its models again, which takes seconds."""
    from .vram import clear_for
    clear_for("48 fps")


def sharpen_field(amount):
    """What a video records about sharpening: the amount, "0.35", or
    nothing when it got none, so videos made before there was a choice
    still match."""
    text = sharpen_mod.label(amount)
    return {"sharpen": text} if text else {}


def _rate_of(made):
    """2 for a video made at 48 fps, 1 for 24."""
    return 2 if (made or {}).get("frame_rate") == "48" else 1


def _fps_of(made):
    return plan.FPS * _rate_of(made)

# Video encode settings, all shown on the node. ProRes uses none of them.
CRF_DEFAULT = 14
ENCODER_SPEEDS = ("veryfast", "faster", "fast", "medium", "slow", "slower",
                  "veryslow")
AUDIO_KBPS = ("128", "192", "256", "320")


def encode_label(codec, crf, encoder_speed, audio_kbps, gpu):
    """The encode settings as one line, the way each clip's video and the
    movie record them: "CRF 14, slow, 320k, GPU". ProRes has one quality
    and is always made on the CPU. GPU means the GPU switch was on; the
    two encoders make different files at the same CRF, so flipping it
    counts as a change."""
    if codec == "ProRes":
        return "422 HQ"
    return "CRF %d, %s, %sk, %s" % (int(crf), encoder_speed, audio_kbps,
                                    "GPU" if gpu else "CPU")


def _encode_from(data):
    """encode_label from the panel's settings, or None if any is missing
    or not a value the node takes."""
    try:
        crf = int(data.get("crf"))
    except (TypeError, ValueError):
        return None
    speed, kbps = data.get("encoder_speed"), str(data.get("audio_kbps"))
    gpu = data.get("gpu_encode")
    if not 0 <= crf <= 51 or speed not in ENCODER_SPEEDS \
            or kbps not in AUDIO_KBPS or not isinstance(gpu, bool):
        return None
    return encode_label(data.get("codec"), crf, speed, kbps, gpu)


def _mp4_key(data):
    """The panel's Video settings, as a run records them with each clip's
    video: codec, encode settings and sound, plus the Geiru drop when it is on,
    because the drop moves the keyframe the movie cuts the clip at. None
    if the panel sent none.

    The drop has to be here. Without it, every clip made with Geiru drop
    on looked as if it had been made with other Video settings and showed
    as needing its video made again, though nothing about it had changed.
    chain_status swaps in the drop the chain records, when it records one.
    """
    if not isinstance(data, dict):
        return None
    key = {"codec": data.get("codec"), "encode": _encode_from(data),
           "sound": data.get("sound")}
    if not all(isinstance(v, str) for v in key.values()):
        return None
    drop = GEIRU_DROP.get(str(data.get("geiru_drop_last")), 0)
    if drop:
        key["geiru_drop_last"] = drop
    rate = rate_fields(data.get("frame_rate"), data.get("smooth_model"))
    if rate and not isinstance(rate["smooth_model"], str):
        return None
    key.update(rate)
    key.update(sharpen_field(data.get("sharpen")))
    return key


def _panel_key(made):
    """A clip video's recorded settings without its audio track, which the
    panel does not send: a clip made for another part of the track is
    another take, so its upscale is out of date by its source anyway."""
    return {k: v for k, v in made.items() if k != "song"} if made else made


def _made_key(made):
    """The Video settings a movie or a clip video was made with, in the
    same shape as _mp4_key: codec, encode settings, sound, and the Geiru drop when
    it was on."""
    made = made or {}
    key = {f: made.get(f) for f in MP4_FIELDS}
    if made.get("geiru_drop_last"):
        key["geiru_drop_last"] = int(made["geiru_drop_last"])
    key.update(rate_fields(made.get("frame_rate"), made.get("smooth_model")))
    key.update(sharpen_field(made.get("sharpen")))
    return key


def _weight_stamp(folder, name):
    """The fingerprint of the file the loader would use, made without
    opening it. None when it cannot be found."""
    try:
        path = folder_paths.get_full_path(folder, name)
        return clip_record.weight_stamp(path) if path else None
    except (AttributeError, KeyError, OSError):
        return None


def _changed_weight(settings, lookup):
    """What changed since the clip was upscaled: "upscaler", "loras", or
    None. Clips upscaled before fingerprints were recorded still play; each
    new upscale records its own."""
    name = settings.get("upscale_model")
    if name and "upscale_stamp" in settings and (
            settings["upscale_stamp"] != lookup("latent_upscale_models", name)):
        return "upscaler"
    for name, stamp in settings.get("lora_stamps", {}).items():
        if stamp != lookup("loras", name):
            return "loras"
    return None


def _clip_state(root, found, index, mp4_key=None, video=True,
                separate=False, manifest=None, lookup=_weight_stamp):
    """One clip's state for the panel: (state, why, was).

    state is done, encode, stale, partial or new. why says what made a
    clip stale: lowres (its source clip was remade), previous (the clip
    before it was redone), unblended (it was upscaled before the clip
    before it) or unpinned (refined before the clip before it was pinned
    into its conditioning). encode means the upscale is current but the MP4 was made
    with another codec, encode settings or sound than mp4_key (was is the old one),
    or, with why decode, decoded without the lead-in. With separate (Joins
    set to separate) a clip is not joined to the one before it; why joins
    means it was upscaled with the other Joins setting.
    With video off a clip is done once its upscaled latent is, and MP4s
    are not looked at. Changes to recorded LoRA files or the upscaler
    make a clip stale; changes to wired inputs need a run to check.
    """
    m = manifest if manifest is not None else plan.read_json(
        _manifest_path(root, index))
    if video:
        finished = (m.get("mp4_done")
                    and os.path.isfile(plan.clip_mp4(root, index, manifest=m)))
    else:
        finished = (m.get("latent_done")
                    and os.path.isfile(plan.clip_latent(root, index)))
    if not finished:
        if m or os.path.isdir(_frames_dir(root, index)):
            return "partial", None, None
        return "new", None, None
    if m.get("source") != plan.stamp(found[index]):
        return "stale", "lowres", None
    made = m.get("settings") or {}
    changed = _changed_weight(made, lookup)
    if changed:
        return "stale", changed, None
    alone = made.get("joins") == plan.SEPARATE
    if index > 1 and alone != bool(separate):
        return "stale", "joins", None
    if index > 1 and not separate:
        if not m.get("blended"):
            return "stale", "unblended", None
        if m.get("previous") != plan.stamp(plan.clip_latent(root, index - 1)):
            return "stale", "previous", None
        if made.get("refine") and made.get("head") != HEAD_METHOD:
            return "stale", "unpinned", None
    if video and mp4_key is not None and _panel_key(
            m.get("mp4_key")) != mp4_key:
        return "encode", None, _panel_key(m.get("mp4_key"))
    if video and index > 1 and not separate \
            and m.get("decode") not in DECODE_OK:
        # decoded from a cold start: its first frames are a little bright
        return "encode", "decode", None
    return "done", None, None


def _preview(found, index, wanted):
    """Sizes and refine tiling for the panel, worked out without loading
    anything: the clip's shape comes from its file header.

    wanted holds the panel's scale, refine, token_budget, tile_overlap and
    min_tile_size. Returns {"from": [w, h], "to": [w, h]} plus, with
    refine on, "grid" [rows, cols], "tile" [w, h] and "tokens", or an
    "error" saying why the refine would not fit.
    """
    if not isinstance(wanted, dict) or index not in found:
        return None
    try:
        steps, h, w = plan.latent_video_shape(found[index])
        scale = plan.parse_scale(wanted.get("scale"),
                                 wanted.get("custom_scale"))
    except (OSError, ValueError):
        return None
    out_h, out_w = tile_plan.target_size(h, scale), tile_plan.target_size(
        w, scale)
    result = {"from": [w * 16, h * 16], "to": [out_w * 16, out_h * 16],
              "ceiling": tile_plan.TOKEN_CEILING}
    if not wanted.get("refine"):
        return result
    try:
        budget = int(wanted.get("token_budget"))
        overlap = int(wanted.get("tile_overlap"))
        smallest = int(wanted.get("min_tile_size"))
    except (TypeError, ValueError):
        return result
    if overlap % 32 or smallest % 32:
        result["error"] = "tile_overlap and min_tile_size must be multiples " \
                          "of 32"
        return result
    got = tile_plan.solve_grid(out_w * 16, out_h * 16, steps, overlap,
                               budget, smallest)
    if got is None:
        result["error"] = "no tiling up to 9x9 fits %d tokens; raise " \
                          "token_budget or lower min_tile_size" % budget
        return result
    rows, cols, tw, th, _, _ = got
    result.update({"grid": [rows, cols], "tile": [tw, th],
                   "tokens": tile_plan.tokens_per_forward(tw, th, steps)})
    return result


def _movie_joins(root, made, manifests):
    """Frames in the joined movie where each join lands, for the player's
    markers: the first frame of each clip after the first, counted at the
    movie's own frame rate. None when the movie's clips are not all on
    record."""
    if not made:
        return None
    rate = _rate_of(made)
    overlap = int(made.get("overlap") or 0)
    drop = int(made.get("geiru_drop_last") or 0)
    if made.get("joins") == plan.SEPARATE:
        overlap, drop = 0, 0
    counts = []
    for k in range(1, len(made.get("clips") or []) + 1):
        m = manifests[k - 1] if k <= len(manifests) else plan.read_json(
            _manifest_path(root, k))
        frames = m.get("frames")
        if not frames:
            return None
        counts.append(int(frames))
    try:
        spans = plan.picture_spans(counts, overlap, drop)
    except ValueError:
        return None
    joins, at = [], 0
    for first, end in spans[:-1]:
        at += (end - first) * rate
        joins.append(at)
    return joins


def _videos(root, manifests, out_rel):
    """What the player can play: the joined movie and each clip's MP4,
    as /view addresses (subfolder, filename) with a version that changes
    when the file does."""
    clips = {}
    for i, made in enumerate(manifests, start=1):
        path = plan.clip_video(root, i, manifest=made)
        stamp = plan.stamp(path)
        if stamp:
            clips[str(i)] = {"subfolder": "%s/clip_%05d" % (out_rel, i),
                             "filename": os.path.basename(path), "v": stamp,
                             "codec": (made.get("mp4_key") or {}).get(
                                 "codec"),
                             "encoder": made.get("encoder"),
                             "fps": _fps_of(made.get("mp4_key")),
                             "size": _size(path),
                             "saved": _saved_as(made, stamp)}
    movie = None
    path = _movie_path(root)
    stamp = plan.stamp(path)
    if stamp:
        record = plan.read_json(os.path.join(root, "chain.json"))
        made = record.get("movie") or {}
        movie = {"subfolder": out_rel, "filename": os.path.basename(path),
                 "v": stamp, "joins": _movie_joins(root, made, manifests),
                 "codec": made.get("codec"), "encoder": made.get("encoder"),
                 "fps": _fps_of(made), "size": _size(path),
                 "saved": _saved_as(record.get("movie_saved"), stamp,
                     whole=True)}
    return {"movie": movie, "clips": clips, "fps": plan.FPS}


def _size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def _movie_state(movie, changed, key, states, video):
    """Whether a movie exists and matches the clips as they are now:
    (state, ready, reasons).

    state is none, current or stale (the clips changed, or it was made with
    another codec, encode settings, sound or Geiru drop than the panel's). ready
    says Create movie can run; reasons say what stops it, in words for the
    button.
    """
    reasons = []
    if not video:
        reasons.append("Video is off, so there are no clip videos to join")
    elif not states:
        reasons.append("no clips in this chain yet")
    else:
        waiting = [s["clip"] for s in states if s["state"] in ("new",
                                                               "partial")]
        stale = [s["clip"] for s in states if s["state"] == "stale"]
        if waiting:
            reasons.append("not upscaled yet: clip %s"
                           % ", ".join(str(i) for i in waiting))
        if stale:
            reasons.append("out of date, upscale again: clip %s"
                           % ", ".join(str(i) for i in stale))
    if movie is None:
        return "none", not reasons, reasons
    current = not changed and not any(s["state"] == "stale" for s in states)
    if current and key is not None:
        current = _made_key(movie) == key
    return ("current" if current else "stale"), not reasons, reasons


def _copy_problem(root, manifests, codec, encode, rate=None, separate=False):
    """Why the movie cannot be made by copying the clip videos, or None.

    Copying needs every clip encoded with the movie's codec, settings and
    frame rate (rate, as rate_fields gives it), all on the same encoder
    (GPU or CPU), each with a keyframe where the movie cuts it. Clips
    encoded before that keyframe was added need their video made again
    (change the CRF and back, or redo them).
    """
    rate = rate or {}
    if not manifests:
        return "no clips"
    older, other = [], []
    last = len(manifests)
    for k, m in enumerate(manifests, start=1):
        made = m.get("mp4_key") or {}
        if (made.get("codec"), made.get("encode")) != (codec, encode) \
                and not (codec == "ProRes" and made.get("codec") == codec):
            other.append(k)
            continue
        if {f: made.get(f) for f in RATE_FIELDS if made.get(f)} != rate:
            other.append(k)
            continue
        try:
            frames = int(m.get("frames"))
            pin = int((m.get("settings") or {}).get("pin_length"))
            pin += int((m.get("mp4_key") or {}).get("geiru_drop_last") or 0)
        except (TypeError, ValueError):
            if k < last:
                older.append(k)
            continue
        # keyframes are counted in the video's own frames, twice as many
        # at 48 fps. A separate clip is copied whole, so it has to end on
        # one.
        if separate:
            need = {frames * _rate_of(made) - 1} if k < last else set()
        else:
            need = {(frames - pin) * _rate_of(made)} if k < last else set()
        have = m.get("keyframes")
        if have is None:            # clips from before every cut was keyed
            have = [m["cut_at"]] if m.get("cut_at") is not None else []
        if not need <= {int(c) for c in have}:
            older.append(k)
        if not os.path.isfile(plan.clip_video(root, k, manifest=m)):
            other.append(k)
    if other:
        return ("%s %s made with other Video settings"
                % (_clips_text(sorted(set(other))),
                   "was" if len(set(other)) == 1 else "were"))
    if older:
        return ("%s %s encoded without a keyframe where the movie cuts "
                "%s" % (_clips_text(older),
                        "was" if len(older) == 1 else "were",
                        "it" if len(older) == 1 else "them"))
    if len({m.get("encoder") for m in manifests}) > 1:
        return "the clips were encoded on both the GPU and the CPU"
    return None


def _clips_text(numbers):
    if len(numbers) == 1:
        return "clip %d" % numbers[0]
    return "clips %s and %d" % (", ".join(str(i) for i in numbers[:-1]),
                                numbers[-1])


def _movie_changed(root, n, movie):
    """Clips that are not in the movie as they are now: redone, or added,
    since it was made. Empty when there is no movie."""
    if movie is None:
        return []
    made = movie.get("clips") or []
    # a movie from the short-lived version that cut held joins late
    late = set(movie.get("cuts") or [])
    changed = []
    for k in range(1, max(n, len(made)) + 1):
        now = plan.stamp(plan.clip_latent(root, k)) if k <= n else None
        if k > len(made) or made[k - 1] != now or k in late:
            changed.append(k)
    return changed


def _preview_clip(preview, n):
    """The clip the preview is worked out from: the panel's selected clip,
    or clip 1 when that is not in the chain."""
    try:
        index = int((preview or {}).get("clip", 1))
    except (AttributeError, TypeError, ValueError):
        return 1
    return index if 1 <= index <= n else 1


def list_chains():
    """Every chain under ComfyUI's output folder, for the panel's picker."""
    return plan.list_chains(folder_paths.get_output_directory())


def chain_status(chain_folder, mp4_key=None, output_folder="", video=True,
                 preview=None, joins=None):
    """What the panel shows: clips in the chain, each one's state, movie.

    With mp4_key (the panel's codec, encode settings, sound and Geiru drop), a
    clip or movie encoded with other ones shows as needing re-encoding, and
    is not counted as done. The Geiru drop the chain records, when it
    records one, takes the place of the panel's. With video off
    (make_video), a clip is done once its upscaled latent is, and the movie
    is not looked at. Also says what kind of chain it is, where the upscale
    goes, how much disk the kept frames use and, with preview (the panel's
    size and refine settings), the output size and refine tiling. joins is
    the panel's Joins setting: separate clips have no pin or Geiru drop to
    agree on. unchained lists clips made on their own, so the panel can
    offer separate.
    """
    video = video is not False
    low, root = _chain_paths(chain_folder, output_folder)
    kind, found = plan.chain_kind(low)
    n = plan.chain_length(found)
    key = _mp4_key(mp4_key)
    separate = joins == plan.SEPARATE
    if separate:
        pin = pin_problem = drop_problem = None
        drop = 0
    else:
        pin, pin_problem = plan.chain_pin(kind, found, n)
        drop, drop_problem = plan.chain_drop(found, n)
    if key is not None and drop is not None:
        key.pop("geiru_drop_last", None)
        if drop:
            key["geiru_drop_last"] = drop
    out_rel = os.path.relpath(root, folder_paths.get_output_directory()
                              ).replace(os.sep, "/")
    # Fingerprints are remembered for this one panel refresh only. Nothing
    # is deleted on the strength of them: _drop_old_take checks again.
    lookup = functools.lru_cache(maxsize=None)(_weight_stamp)
    states, manifests = [], []
    for i in range(1, n + 1):
        manifest = plan.read_json(_manifest_path(root, i))
        state, why, was = _clip_state(root, found, i, key, video, separate,
                                      manifest, lookup)
        if why == "lowres" and _drop_old_take(root, found, i):
            manifest = {}
            state, why, was = "new", None, None
        manifests.append(manifest)
        made = (manifest.get("settings") or {}).get("protection")
        states.append({"clip": i, "state": state, "why": why, "was": was,
                       # refined with another pack's upscale protection
                       "protected": bool(made)})
    movie = os.path.isfile(_movie_path(root))
    movie_record = None
    if movie:
        movie_record = plan.read_json(os.path.join(root, "chain.json")).get(
            "movie") or {}
    changed = _movie_changed(root, n, movie_record)
    movie_state, movie_ready, movie_reasons = _movie_state(
        movie_record, changed, key, states, video)
    if separate and video and n > 1 and len(_sizes(found, n)) > 1:
        movie_reasons.append("the clips are different sizes, and one movie "
                             "needs one size. Save each clip to output "
                             "instead")
        movie_ready = False
    movie_was = None
    if movie and key is not None and video:
        made = _made_key(movie_record)
        if made != key:
            movie_was = made
    return {"clips": n,
            "done": [s["clip"] for s in states if s["state"] == "done"],
            "states": states,
            "movie": movie,
            "movie_was": movie_was,
            "movie_state": movie_state,
            "movie_ready": movie_ready,
            "movie_reasons": movie_reasons,
            "movie_changed": changed,
            "movie_copy_problem": (
                _copy_problem(root, manifests, key["codec"], key["encode"],
                              {f: key[f] for f in RATE_FIELDS if f in key},
                              separate)
                if key is not None and video and n else None),
            "video": video,
            "kind": kind,
            "pin": pin,
            # anything recorded in the chain that stops it being upscaled:
            # the panel shows it as "Can't upscale"
            "pin_error": pin_problem or drop_problem,
            "geiru_drop": drop,
            "joins": plan.SEPARATE if separate else plan.CHAINED,
            "unchained": plan.unchained_clips(kind, found, n),
            "thumbs": _thumb_versions(root, found, n),
            "output": out_rel,
            "videos": _videos(root, manifests, out_rel),
            "frames_bytes": plan.frames_bytes(root),
            "gpu": gpu_encoders(),
            "record": _record_summary(found, _preview_clip(preview, n)),
            # node classes that offer upscale protection, so the panel can
            # hand a protecting node's settings to its runs
            "guards": guard_classes(),
            "preview": _preview(found, _preview_clip(preview, n), preview)}


def _sizes(found, n):
    """The different frame sizes among a chain's clips."""
    sizes = set()
    for k in range(1, n + 1):
        try:
            sizes.add(plan.latent_video_shape(found[k])[1:])
        except (OSError, ValueError):
            pass
    return sizes


def _player_file(chain_folder, output_folder, which):
    """The movie (which "movie") or clip `which`'s video, found from the
    chain the way the panel sees it, never from a path the browser sent."""
    _, root = _chain_paths(chain_folder, output_folder)
    if which == "movie":
        path = _movie_path(root)
    else:
        path = plan.clip_video(root, int(which))
    if not os.path.isfile(path):
        raise FileNotFoundError("%s: no video yet for %s." % (PREFIX, which))
    return path


def preview_copy(chain_folder, output_folder, which, gpu=False):
    """A browser-friendly H.264 copy of the movie or a clip, for the
    player when the browser cannot show the real file (H.265, ProRes).
    Kept in ComfyUI's temp folder, made once per version of the file.
    Returns the /view address."""
    src = _player_file(chain_folder, output_folder, which)
    folder = os.path.join(folder_paths.get_temp_directory(), PREVIEW_SUBDIR)
    os.makedirs(folder, exist_ok=True)
    name = preview_name(src)
    make_preview(src, os.path.join(folder, name), gpu)
    return {"filename": name, "subfolder": PREVIEW_SUBDIR, "type": "temp"}


def frame_png(chain_folder, output_folder, which, frame):
    """One frame of the movie or a clip as PNG bytes, for dragging out of
    the player."""
    return grab_frame(_player_file(chain_folder, output_folder, which),
                      int(frame))


# Copies kept with "Save to output": in output/video, beside ComfyUI's
# own saved videos, numbered so nothing is ever overwritten
KEEP_FOLDER = "video"


def _saved_as(record, stamp, whole=False):
    """Where this exact video was saved, under output/, or None when it
    has not been saved (or was changed since). record is the clip's
    manifest, or with whole the chain record's movie_saved entry."""
    saved = (record or {}) if whole else (record or {}).get("saved")
    if not saved or saved.get("v") != stamp:
        return None
    path = os.path.join(folder_paths.get_output_directory(),
                        saved.get("file") or "")
    return saved.get("file") if os.path.isfile(path) else None


def _keep_name(low, which):
    """The start of a kept copy's name: the chain folder's own name and
    clip_03 or movie, made safe for a file name."""
    base = re.sub(r"[^\w.-]+", "_", os.path.basename(
        os.path.normpath(low))).strip("._") or "h3"
    return "%s_%s" % (base, "movie" if which == "movie"
                      else "clip%02d" % int(which))


def keep_copy(low, root, which):
    """Copy a clip's video (which: clip number) or the movie (which
    "movie") to output/video, as <chain>_clip03_00001.mp4 and on.
    Returns (path, fresh): a video that was already saved, unchanged, is
    not copied again, and fresh is False."""
    if which == "movie":
        path = _movie_path(root)
        record_path = os.path.join(root, "chain.json")
    else:
        path = plan.clip_video(root, int(which))
        record_path = _manifest_path(root, int(which))
    if not os.path.isfile(path):
        raise FileNotFoundError("%s: no video yet for %s." % (
            PREFIX, "the movie" if which == "movie" else "clip %d" % which))
    out = folder_paths.get_output_directory()
    record = plan.read_json(record_path)
    stamp = plan.stamp(path)
    entry = record.get("movie_saved" if which == "movie" else "saved")
    done = _saved_as(entry, stamp, whole=True)
    if done:
        # the record keeps forward slashes; give back the same path a fresh
        # copy gets
        return os.path.normpath(os.path.join(out, done)), False
    folder = os.path.join(out, KEEP_FOLDER)
    os.makedirs(folder, exist_ok=True)
    stem = _keep_name(low, which)
    ext = os.path.splitext(path)[1]
    taken = re.compile(r"^%s_(\d{5})%s$" % (re.escape(stem), re.escape(ext)),
                       re.IGNORECASE)
    number = 1 + max([int(m.group(1)) for m in
                      (taken.match(f) for f in os.listdir(folder)) if m]
                     or [0])
    dest = os.path.join(folder, "%s_%05d%s" % (stem, number, ext))
    partial = dest + ".partial"
    shutil.copyfile(path, partial)
    os.replace(partial, dest)
    record = plan.read_json(record_path)
    record["movie_saved" if which == "movie" else "saved"] = {
        "v": stamp,
        "file": os.path.relpath(dest, out).replace(os.sep, "/")}
    plan.write_json(record_path, record)
    return dest, True


# held while a clip's old upscale is judged and thrown away, and while a
# run checks the clip and clears it to start again, so the two never
# overlap
_SOURCE_LOCK = threading.Lock()


def _remove_tree(folder, action):
    """Deletes a folder. False when it was not there. When a file in it is
    locked (open in a player, say), the error names the folder and the step
    that failed, so the panel can show what to close and retry."""
    try:
        shutil.rmtree(folder)
        if os.path.lexists(folder):
            raise OSError("folder still exists")
    except OSError as error:
        if isinstance(error, FileNotFoundError) and not os.path.lexists(folder):
            return False
        raise OSError(
            "%s: %s failed: could not delete %s (%s). Close any files "
            "in use, check write permissions and retry."
            % (PREFIX, action, folder, error)) from error
    return True


def _drop_old_take(root, found, index):
    """A clip whose low-res take was remade since it was upscaled: delete
    its old upscale (latent, frames, video), so the old take is never
    played as this clip. Copies saved to output are not touched. Returns
    True when it was deleted."""
    with _SOURCE_LOCK:
        m = plan.read_json(_manifest_path(root, index))
        source = plan.stamp(found[index])
        if not m.get("source") or not source or m.get("source") == source:
            return False
        if not _remove_tree(plan.clip_dir(root, index),
                            "removing clip %d's old take" % index):
            return False
    _LOG.info("%s: clip %d has a new low-res take: its old upscale was "
              "deleted", PREFIX, index)
    return True


def redo_clip(chain_folder, clip_index, output_folder=""):
    """Throw a clip's upscale away so the next run makes it from scratch.

    Finished or stopped partway, all of it goes: latent, frames, MP4. The
    low-res chain is never touched. Returns False when there was nothing
    to throw away.
    """
    _, root = _chain_paths(chain_folder, output_folder)
    folder = plan.clip_dir(root, int(clip_index))
    with _SOURCE_LOCK:
        return _remove_tree(folder, "Redo clip %d" % int(clip_index))


def delete_movie(chain_folder, output_folder=""):
    """Delete the joined movie. The clips and their upscales stay, so the
    next Make movie joins them again; copies saved to output are not
    touched. Returns False when there was no movie."""
    _, root = _chain_paths(chain_folder, output_folder)
    record_path = os.path.join(root, "chain.json")
    with _SOURCE_LOCK:
        removed = False
        for path in {_movie_path(root), _movie_path(root, "mp4"),
                     _movie_path(root, "mov")}:
            try:
                os.remove(path)
                removed = True
            except FileNotFoundError:
                pass
            except OSError as error:
                raise OSError(
                    "%s: Delete movie failed: could not delete %s (%s). "
                    "Close any player showing it and retry."
                    % (PREFIX, path, error)) from error
        record = plan.read_json(record_path)
        had = [record.pop(k, None) is not None
               for k in ("movie", "movie_saved")]
        if any(had):
            plan.write_json(record_path, record)
    if removed:
        _LOG.info("%s: movie deleted from %s", PREFIX, root)
    return removed


def clear_frames(chain_folder, output_folder=""):
    """Delete every clip's PNG frames. Latents and MP4s stay."""
    _, root = _chain_paths(chain_folder, output_folder)
    removed = 0
    try:
        names = os.listdir(root)
    except FileNotFoundError:
        return 0
    for name in names:
        if plan.CLIP_DIR.fullmatch(name):
            frames = os.path.join(root, name, "frames")
            if _remove_tree(frames, "Clear frames (%d folders cleared)" % removed):
                removed += 1
    return removed


def _report(node, clip, clips, stage):
    _LOG.info("%s: clip %d of %d: %s", PREFIX, clip, clips, stage)
    try:
        from server import PromptServer
        try:
            from comfy_execution.utils import current_prompt_id
            prompt_id = current_prompt_id.get()
        except ImportError:
            prompt_id = None
        PromptServer.instance.send_sync(EVENT, {
            "node": str(node), "clip": int(clip), "clips": int(clips),
            "stage": stage, "prompt_id": prompt_id})
    except Exception:
        pass


# ===========================================================================
# what each clip recorded: conditioning and LoRAs (clip_record.py)
# ===========================================================================

def _cond_tensors(path):
    """The conditioning entries of a clip's file, copied off the file."""
    data = _st_load(path)
    try:
        return {k: v.clone() for k, v in data.items()
                if k.startswith(clip_record.COND_PREFIX)}
    finally:
        del data


def _clip_record(path):
    """What a clip carries: {"conditioning": the conditioning or None,
    "loras": the recorded LoRA entries or None when not recorded,
    "problem": why its LoRAs could not be recorded, or None}."""
    try:
        labels = plan.latent_labels(path)
    except (OSError, ValueError):
        labels = {}
    has_cond, loras, problem = clip_record.read_record(labels)
    cond = None
    if has_cond:
        cond = clip_record.unpack_conditioning(
            _cond_tensors(path), labels[clip_record.COND_LABEL])
    return {"conditioning": cond, "loras": loras, "problem": problem}


def _uses_clip_loras(record, lora_source):
    """True when this clip is refined with the LoRAs it recorded."""
    if lora_source != clip_record.FROM_CLIP or record is None:
        return False
    return record["loras"] is not None or bool(record["problem"])


def _model_key(model, record, lora_source):
    """The refine's model, for the clip's settings. With the clip's LoRAs
    that is the wired model without its LoRAs, plus the clip's list, so
    nothing is loaded just to check whether a clip is current."""
    if not _uses_clip_loras(record, lora_source) or record["problem"]:
        return _model_id(model)
    base, _ = clip_record.strip_loras(model)
    # the wired LoRAs are gone from the copy but can still be written into
    # its weights while the wired model is loaded, so leave those weights
    # out too
    return plan.fingerprint({"base": _model_id(
                                 base, skip=getattr(model, "patches", None)),
                             "loras": record["loras"]})


def _dense_join(model, head_frames):
    """With H3 Sparse Hold on the model, the model to refine this clip
    with: its dense join set from this clip's own held frames (none for a
    clip with no head), keeping Sparse Hold's dense_after. Sparse Hold's
    own hold_frames comes from the low-res run, which is not the clip being
    upscaled. Without Sparse Hold, the model as it is."""
    options = (getattr(model, "model_options", None) or {}).get(
        "transformer_options") or {}
    if "h3_motion_context_dense_after" not in options:
        return model
    from . import sparse_hold
    after = int(options[sparse_hold.AFTER_KEY])
    steps = sparse_hold.join_steps(int(head_frames), after)
    if options.get(sparse_hold.OPTION_KEY) == steps:
        return model
    m = model.clone()
    m.model_options.setdefault("transformer_options", {})[
        sparse_hold.OPTION_KEY] = steps
    if steps:
        _LOG.info("%s: Sparse Hold: the %d held frames and %d after them run "
                  "dense", PREFIX, int(head_frames), after)
    else:
        _LOG.info("%s: Sparse Hold: no held frames, plain sparse", PREFIX)
    return m


def _model_for_clip(model, record, lora_source, index):
    """The model the refine runs: the wired one, or, with LoRAs from the
    clip, a copy with its LoRAs swapped for the clip's."""
    if not _uses_clip_loras(record, lora_source):
        return model
    label = "clip %d" % index
    if record["problem"]:
        raise ValueError(
            "%s: %s's LoRAs could not be recorded when it was made (%s). Set "
            "LoRAs to 'from the wire' and wire them, or remake the clip."
            % (PREFIX, label, record["problem"]))
    # A model from Nexus says which LoRAs it carries. When they are the
    # clip's, at the clip's strengths, it is used as it is: stripping and
    # applying them again would re-patch the whole model for nothing.
    carried = getattr(model, "h3mc_loras", None)
    if carried is not None and carried == [(e["name"], float(e["strength"]))
                                           for e in record["loras"]]:
        _LOG.info("%s: %s: the model already carries the clip's LoRAs",
                  PREFIX, label)
        return model
    base, removed = clip_record.strip_loras(model)
    patched = clip_record.apply_loras(
        base, record["loras"],
        lambda name: folder_paths.get_full_path("loras", name), label)
    _LOG.info("%s: %s: %s, applied the clip's: %s", PREFIX, label,
              "removed the LoRAs on the wired model" if removed
              else "the wired model has no LoRAs",
              clip_record.lora_text([(e["name"], e["strength"])
                                     for e in record["loras"]]) or "none")
    return patched


def _record_summary(found, index):
    """What the panel says the selected clip carries, from its file header
    alone: {"clip", "conditioning": bool, "loras": text, or None when not
    recorded, "problem"}."""
    if index not in found:
        return None
    try:
        labels = plan.latent_labels(found[index])
    except (OSError, ValueError):
        return None
    has_cond, loras, problem = clip_record.read_record(labels)
    return {"clip": index, "conditioning": has_cond,
            "loras": None if loras is None else
            clip_record.lora_text([(e["name"], e["strength"])
                                   for e in loras]),
            "problem": problem,
            "protection": _protection_summary(labels, index)}


def _protection_summary(labels, index):
    """What the panel says about the clip's saved upscale protection
    settings: None when it saved none, else {"by": the node's name,
    "problem": why it cannot be read, or None}. The upscale workflow's
    node decides what is done with them."""
    record, problem = clip_record.read_guard(labels)
    if record is None and problem is None:
        return None
    if problem:
        return {"by": None, "problem": problem}
    return {"by": _guard_name(record["class"]), "problem": None}


def _asked(kwargs):
    """True when this run is meant to upscale: the panel queued it, or it
    follows Save Latent with Follow on. The same rule run() applies."""
    if kwargs.get("run_upscale"):
        return True
    latent_path = kwargs.get("latent_path")
    return bool(latent_path and _looks_like_latent(latent_path)
                and kwargs.get("follow_save_latent", True))


def _records_conditioning(kwargs):
    """True when the clip the node is about to run recorded its
    conditioning, read from its file header alone. Anything unclear: False,
    so the conditioning is asked for as before."""
    try:
        latent_path = kwargs.get("latent_path")
        if latent_path and _looks_like_latent(latent_path) \
                and kwargs.get("follow_save_latent", True):
            path = _under_output(latent_path)
        else:
            low, _ = _chain_paths(kwargs.get("chain_folder") or "",
                                  kwargs.get("output_folder") or "")
            _, found = plan.chain_kind(low)
            path = found.get(int(kwargs.get("clip_index") or 1))
        if not path:
            return False
        return clip_record.COND_LABEL in plan.latent_labels(path)
    except Exception:
        return False


# Model fingerprint: this many weight tensors, first MODEL_HEAD values each.
MODEL_SAMPLES = 8
MODEL_HEAD = 4096


def _model_id(model, skip=None):
    """Which model the refine runs: a few base weights plus any LoRAs.

    Only weights no LoRA touches are sampled. ComfyUI writes a LoRA into
    its weights when the model loads, so a patched weight reads one way
    before loading and another after, and would make a finished clip look
    out of date for no reason. LoRAs count through their own list instead:
    which weights, how strong, and their content. skip: more weight names
    to leave out (the wired model's LoRAs, when they were taken off).
    """
    inner = getattr(model, "model", None)
    if inner is None or not hasattr(inner, "state_dict"):
        return plan.fingerprint(model)
    patches = getattr(model, "patches", None) or {}
    weights = inner.state_dict()
    skip = skip or {}
    keys = sorted(k for k in weights if k not in patches and k not in skip)
    if len(keys) > MODEL_SAMPLES:
        keys = [keys[round(i * (len(keys) - 1) / (MODEL_SAMPLES - 1))]
                for i in range(MODEL_SAMPLES)]
    return plan.fingerprint({
        "class": type(inner).__name__,
        "weights": {k: weights[k] for k in keys},
        "count": len(weights),
        "loras": {k: [_patch_entry(e) for e in v]
                  for k, v in patches.items()},
    }, head=MODEL_HEAD)


def _patch_entry(entry):
    """One LoRA patch, with its tensors in reach of the fingerprint.

    Newer ComfyUI wraps a LoRA's tensors in an adapter object; the
    fingerprint would only see that object's type, so take its weights.
    """
    if not isinstance(entry, (list, tuple)):
        return entry
    return [getattr(part, "weights", part) for part in entry]


def _sampler_names():
    """ComfyUI's samplers, as KSamplerSelect lists them."""
    try:
        import comfy.samplers
        return list(comfy.samplers.KSampler.SAMPLERS)
    except Exception:        # outside ComfyUI, for the tests
        return ["euler"]


def _build_sampler(name):
    """The sampler KSamplerSelect would hand over for this name."""
    import comfy.samplers
    return comfy.samplers.sampler_object(name)


def _sampler_id(sampler):
    if not hasattr(sampler, "sampler_function"):
        return plan.fingerprint(sampler)
    return plan.fingerprint({
        "class": type(sampler).__name__,
        "function": sampler.sampler_function,
        "extra": getattr(sampler, "extra_options", None),
        "inpaint": getattr(sampler, "inpaint_options", None),
    })


# Thumbnails: frame 0 of every clip, for the panel's clip strip.
THUMBS = "thumbs"
THUMB_HEIGHT = 96
THUMB_CELLS = 40        # widest latent decoded for one, in 16 px cells
THUMB_STEPS = 2         # latent steps decoded: frame 0 plus the next four


def _thumb_path(root, index):
    return os.path.join(root, THUMBS, "clip_%05d.jpg" % int(index))


def _thumb_record_path(root):
    return os.path.join(root, THUMBS, "thumbs.json")


def _sharp_thumb(root, found, index):
    """True when the VAE-decoded thumbnail on disk is of the clip as it is
    now."""
    record = plan.read_json(_thumb_record_path(root))
    return (record.get(str(index)) == plan.stamp(found[index])
            and os.path.isfile(_thumb_path(root, index)))


def _thumb_versions(root, found, n):
    """{clip: version} for the panel. Every clip has a picture: the sharp
    thumbnail once a run has made it, the latent preview before that. The
    version changes with either, so the browser fetches it again."""
    record = plan.read_json(_thumb_record_path(root))
    out = {}
    for i in range(1, n + 1):
        stamp = plan.stamp(found[i])
        sharp = (record.get(str(i)) == stamp
                 and os.path.isfile(_thumb_path(root, i)))
        out[str(i)] = "%s:%s" % (stamp, "s" if sharp else "p")
    return out


_RGB_TABLE = []
_PREVIEWS = {}
PREVIEW_CACHE = 256


def _rgb_table():
    """ComfyUI's own color table for H3 latents, from the live sampler
    preview. Read from ComfyUI, not copied; None if it is not there."""
    if not _RGB_TABLE:
        try:
            from comfy.latent_formats import MiniMaxH3Video
            fmt = MiniMaxH3Video()
            _RGB_TABLE.append((fmt.latent_rgb_factors,
                               fmt.latent_rgb_factors_bias or [0, 0, 0]))
        except Exception as error:
            _LOG.warning("%s: no H3 preview colors in this ComfyUI (%s); "
                         "clip pictures wait for a run", PREFIX, error)
            _RGB_TABLE.append(None)
    return _RGB_TABLE[0]


def _jpeg(array_or_image):
    import io

    from PIL import Image
    image = array_or_image
    if not isinstance(image, Image.Image):
        image = Image.fromarray(image)
    if image.height != THUMB_HEIGHT:
        width = max(1, int(round(image.width * THUMB_HEIGHT
                                 / float(image.height))))
        image = image.resize((width, THUMB_HEIGHT), Image.BILINEAR)
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


def thumb_bytes(chain_folder, output_folder, index):
    """JPEG bytes of a clip's frame 0 for the panel, or None.

    The sharp thumbnail a run decoded, while it is current. Otherwise frame
    0 of the clip's latent colored with ComfyUI's preview table: rough,
    but there at once, with no VAE and nothing written to disk.
    """
    low, root = _chain_paths(chain_folder, output_folder)
    _, found = plan.chain_kind(low)
    index = int(index)
    if index not in found:
        return None
    if _sharp_thumb(root, found, index):
        with open(_thumb_path(root, index), "rb") as handle:
            return handle.read()
    key = (found[index], plan.stamp(found[index]))
    if key not in _PREVIEWS:
        table = _rgb_table()
        if table is None:
            return None
        rgb = plan.preview_rgb(plan.latent_first_step(found[index]), *table)
        if len(_PREVIEWS) >= PREVIEW_CACHE:
            _PREVIEWS.clear()
        _PREVIEWS[key] = _jpeg(rgb)
    return _PREVIEWS[key]


def _first_frame(vae, path, folder):
    """Frame 0 of a saved clip as a small RGB PIL image.

    Only the first latent steps are decoded, shrunk first when the clip
    is large, through the same decoder H3 Disk Decode uses.
    """
    from PIL import Image

    video, _ = _load_av(path)
    video = video[:, :, :THUMB_STEPS].contiguous()
    w = int(video.shape[4])
    if w > THUMB_CELLS:
        import torch
        h = int(video.shape[3])
        nw = THUMB_CELLS
        nh = max(2, int(round(h * nw / float(w) / 2.0)) * 2)
        b, c, t = (int(x) for x in video.shape[:3])
        video = torch.nn.functional.interpolate(
            video.float().reshape(b, c * t, h, w), size=(nh, nw),
            mode="bilinear", align_corners=False).reshape(
                b, c, t, nh, nw).to(video.dtype)
    _decode_video_to_disk(vae, video, folder, 0)
    with Image.open(_frame_path(folder, 0)) as image:
        image = image.convert("RGB")
        width = max(1, int(round(image.width * THUMB_HEIGHT
                                 / float(image.height))))
        return image.resize((width, THUMB_HEIGHT))


def make_thumbs(vae, root, found, n, report):
    """Make frame 0 thumbnails for every clip that has none, or whose
    source clip changed since. Cheap: a couple of latent steps, small.

    Thumbnails are only for the panel, so one that cannot be made is
    logged and skipped, and the run carries on.
    """
    record_path = _thumb_record_path(root)
    record = plan.read_json(record_path)
    todo = [i for i in range(1, n + 1)
            if record.get(str(i)) != plan.stamp(found[i])
            or not os.path.isfile(_thumb_path(root, i))]
    if not todo:
        return
    os.makedirs(os.path.join(root, THUMBS), exist_ok=True)
    report("making clip thumbnails")
    for i in todo:
        folder = tempfile.mkdtemp(prefix="thumb_", dir=os.path.join(
            root, THUMBS))
        try:
            image = _first_frame(vae, found[i], folder)
            tmp = _thumb_path(root, i) + ".tmp"
            image.save(tmp, format="JPEG", quality=85)
            os.replace(tmp, _thumb_path(root, i))
            record[str(i)] = plan.stamp(found[i])
        except Exception as error:  # cosmetic only, never stops a run
            _LOG.warning("%s: no thumbnail for clip %d: %s", PREFIX, i,
                         error)
            break
        finally:
            shutil.rmtree(folder, ignore_errors=True)
    plan.write_json(record_path, record)
    mm.soft_empty_cache()


def _looks_like_latent(text):
    """A file path ending in .safetensors, as Save Latent's latent_path
    is. Anything else came from somewhere else."""
    text = str(text or "").strip()
    return ("\n" not in text and len(text) < 1024
            and text.lower().endswith(".safetensors"))


# How a clip after the first is decoded: with the previous clip's latent
# steps just before the overlap in front of it, as a lead-in. The video VAE
# builds each frame from the frames before it, so a clip decoded from a cold
# start comes out about 5% brighter for its first few frames, which shows
# at every join. With the lead-in its first frames decode the way the
# previous clip's same frames did. LEAD_STEPS is one whole 1, 4, 4, 4, 4
# cycle, so this clip's own steps keep their places in the cycle.
DECODE_METHOD = "lead-in"
# also current: decoded with the lead-in and the first-own-frame leveling
# that the pinned join needed. With the masked hold that leveling moved
# frames by about 0.3%, so those clips need no new decode.
DECODE_OK = (DECODE_METHOD, "lead-in-leveled")
LEAD_STEPS = 5


def _lead_in(root, index, video, overlap_steps, drop_steps=0):
    """The previous clip's upscaled latent steps that come just before the
    overlap, or None (first clip, no previous upscale, sizes differ).
    drop_steps: Geiru's drop_last, the steps after the overlap."""
    if index < 2:
        return None
    path = plan.clip_latent(root, index - 1)
    if not os.path.isfile(path):
        return None
    prev, _ = _load_av(path)
    start = (int(prev.shape[2]) - int(overlap_steps) - int(drop_steps)
             - LEAD_STEPS)
    if start < 0 or start % 5 or tuple(prev.shape[3:]) != tuple(
            video.shape[3:]) or prev.shape[1] != video.shape[1]:
        _LOG.warning("%s: clip %d is decoded without a lead-in from clip %d "
                     "(the two do not line up), so its first frames may come "
                     "out a little brighter", PREFIX, index, index - 1)
        return None
    return prev[:, :, start:start + LEAD_STEPS].clone()


def _decode_clip(vae, root, index, video, frames_dir, overlap_steps,
                 drop_steps=0, lead=True):
    """Decode a clip to PNG frames on disk, with the lead-in for every clip
    after the first (lead False: none, for a separate clip). Returns
    (frames written, lead-in used)."""
    lead = _lead_in(root, index, video, overlap_steps, drop_steps) \
        if lead else None
    frames = _decode_video_to_disk(vae, video, frames_dir, 0, lead=lead)
    return frames, lead is not None


# How a clip's head is joined to the clip before it. A clip refined with
# another method shows as out of date, so changing this redoes the joins.
HEAD_METHOD = "masked-held"
# H3MC-HOOK: another pack's guard for the held head during the refine, for
# example Geiru Motion Context Adapter (Roycho's Geiru Context Suite). Any
# node class with this classmethod offers it (the badge):
#
#     h3mc_upscale_guard(settings, recorded=None) -> protection, or None
#
# settings are the node's settings by name, as they are in this upscale
# run. recorded is what the same node saved with the clip during the
# low-res pass (Save Latent stores its upscale_guard note, see
# nodes.UPSCALE_GUARD), or None for a clip made without it. The node
# decides how the two combine. The protection has active, source_clip,
# key() and for_upscale(source clip's upscaled video, clip index), which
# returns the guard refine_tiled calls (chain_upscale.py).
#
# The node has to be in the upscale run: wired or not, handed over by the
# panel, or in a whole-workflow or API run. With none there, nothing is
# protected, whatever the clips recorded. Nothing is wired, and no other
# pack's node is named here.
UPSCALE_BADGE = "h3mc_upscale_guard"
FRAME_PER_TOKEN = (1, 4, 4, 4, 4)

# Geiru Context's drop_last: the low-res chain held the previous clip's
# frames from this far before its end, not its last frames, and threw the
# frames after them away. 17 frames is one whole 1, 4, 4, 4, 4 cycle of 5
# latent steps. Read from the chain when Save Latent recorded it; the
# geiru_drop_last setting is the fallback. Credit: Roycho, Geiru Context
# Suite.
GEIRU_DROP = {"off": 0, "17": 17}


def geiru_drop_steps(frames):
    """Latent steps in a Geiru drop_last of `frames` frames."""
    return int(frames) // 17 * 5


def previous_head(previous, overlap_steps, drop_steps=0):
    """The previous clip's latent steps that this clip's head copies, to
    hold at the start of this clip: its last overlap_steps, or with
    Geiru's drop_last the overlap_steps just before the last drop_steps.
    Credit: Roycho (Geiru Context Suite) found that H3 feeds mask-0 frames
    to the model clean, like a pin, at no token cost.
    """
    steps = int(overlap_steps)
    total = int(previous.shape[2])
    start = total - steps - int(drop_steps)
    if steps < 1 or start < 0 or start % 5:
        raise ValueError(
            "%s: the previous clip's held %d latent steps start at cycle "
            "position %d, not 0, so they cannot be held where they belong."
            % (PREFIX, steps, start % 5 if start >= 0 else -1))
    return previous[:1, :, start:start + steps].clone()


def _node_classes():
    """ComfyUI's node classes and display names, or empty outside
    ComfyUI."""
    try:
        import nodes as comfy_nodes
        return (comfy_nodes.NODE_CLASS_MAPPINGS,
                comfy_nodes.NODE_DISPLAY_NAME_MAPPINGS)
    except Exception:
        return {}, {}


def _guard_class(name):
    """The node class called `name` when it has the badge, or None."""
    cls = _node_classes()[0].get(name)
    if cls is None or not callable(getattr(cls, UPSCALE_BADGE, None)):
        return None
    return cls


def _guard_name(name):
    """A node class's name as ComfyUI shows it."""
    return _node_classes()[1].get(name) or name


def _recorded_settings(path, index):
    """(node class, settings) the clip saved with it during the low-res
    pass, or (None, None) when it saved none. A damaged record stops the
    run."""
    try:
        labels = plan.latent_labels(path)
    except (OSError, ValueError):
        return None, None
    record, problem = clip_record.read_guard(labels)
    if problem:
        raise ValueError("%s: clip %d: %s. Remake the clip." % (
            PREFIX, index, problem))
    if record is None:
        return None, None
    return record["class"], dict(record["settings"])


def _call_badge(cls, name, settings, recorded):
    """The node's protection for one clip. A node whose badge does not
    take the clip's record yet stops the run, naming it."""
    badge = getattr(cls, UPSCALE_BADGE)
    try:
        import inspect
        takes = "recorded" in inspect.signature(badge).parameters
    except (TypeError, ValueError):
        takes = True
    if not takes:
        raise ValueError(
            "%s: %s offers upscale protection the older way, without the "
            "clip's saved settings. Update that pack, or bypass the node."
            % (PREFIX, _guard_name(name)))
    return badge(settings, recorded=recorded)


def _is_link(value):
    return isinstance(value, (list, tuple)) and len(value) == 2 \
        and isinstance(value[1], int)


# The panel queues only Chain Upscale and the nodes that feed it, so a
# protecting node elsewhere in the workflow is not in its run. The panel
# hands such nodes' settings over on Chain Upscale's own entry in the run,
# under this name, as JSON text: [{"id", "class_type", "inputs"}]. They are
# never run, only read.
PANEL_GUARDS = "h3mc_guards"


def _guard_nodes(graph, unique_id=None):
    """(node id, node entry) for every node in the run, plus the protecting
    nodes the panel handed over on Chain Upscale's entry."""
    nodes = sorted((graph or {}).items())
    own = (graph or {}).get(str(unique_id)) if unique_id is not None \
        else None
    text = ((own or {}).get("inputs") or {}).get(PANEL_GUARDS)
    if isinstance(text, str) and text:
        try:
            handed = json.loads(text)
        except ValueError:
            raise ValueError("%s: the panel's list of protecting nodes is "
                             "damaged. Reload the page and run again."
                             % PREFIX)
        for entry in handed if isinstance(handed, list) else []:
            if isinstance(entry, dict):
                nodes.append((str(entry.get("id")), entry))
    return nodes


def guard_classes():
    """Installed node classes that offer upscale protection, for the
    panel."""
    return sorted(name for name in _node_classes()[0]
                  if _guard_class(name) is not None)


def _clip_protection(path, index, graph, unique_id=None):
    """Clip `index`'s upscale protection, or None. Only a node with the
    badge in this run protects: the run itself (bypassed and muted nodes
    are already left out of it, and API runs are covered) or the nodes the
    panel handed over. It gets its settings as they are now, by name (one
    wired from another node is left out), and the clip's saved settings
    when the same node saved them. Two nodes protecting at once stop the
    run."""
    saved_by, saved = _recorded_settings(path, index)
    offered = []
    for node_id, spec in _guard_nodes(graph, unique_id):
        name = (spec or {}).get("class_type")
        cls = _guard_class(name) if name else None
        if cls is None:
            continue
        settings = {k: v for k, v in (spec.get("inputs") or {}).items()
                    if not _is_link(v)}
        protection = _call_badge(cls, name, settings,
                                 saved if saved_by == name else None)
        if protection is not None:
            offered.append((node_id, name, protection))
    if len(offered) > 1:
        raise ValueError(
            "%s: more than one node in this workflow offers to protect the "
            "upscale (%s). Keep one, or bypass the others." % (
                PREFIX, ", ".join("%s, node %s" % (_guard_name(n), i)
                                  for i, n, _ in offered)))
    if not offered:
        return None
    node_id, name, protection = offered[0]
    _LOG.info("%s: clip %d: upscale protection from %s (node %s)%s", PREFIX,
              index, _guard_name(name), node_id,
              ", with the settings the clip saved" if saved_by == name
              else "")
    return protection


def _protection_key(protection, index):
    """What the protection changes about clip `index`'s refine, for the
    clip's settings record, or None when it changes nothing: none, switched
    off, or the clip is the source clip or before it."""
    if protection is None or not getattr(protection, "active", False):
        return None
    if int(index) <= int(protection.source_clip):
        return None
    return protection.key()


def _protection_guard(protection, root, index):
    """The guard refine_tiled calls for clip `index`, or None. The source
    clip's finished upscale is read from this upscale folder and handed to
    the protection, so nothing has to be wired or typed for it."""
    if _protection_key(protection, index) is None:
        return None
    source = int(protection.source_clip)
    path = plan.clip_latent(root, source)
    if not os.path.isfile(path):
        raise FileNotFoundError(
            "%s: this clip's upscale protection works from clip %d's "
            "upscale, which is not made yet. Upscale clip %d first, then "
            "clip %d again." % (PREFIX, source, source, index))
    video, _ = _load_av(path)
    return protection.for_upscale(video, index)


def _held_window(previous, drop_steps):
    """The previous clip without Geiru's dropped last steps, so its last
    steps are the ones this clip's head copies."""
    drop = int(drop_steps)
    return previous[:, :, :int(previous.shape[2]) - drop] if drop \
        else previous


def drop_head_keyframes(conditioning, overlap_steps):
    """The conditioning without keyframes inside the held head: those
    frames are held as they are, so a keyframe there only costs tokens.
    Later keyframes stay."""
    at = sum(FRAME_PER_TOKEN[k % 5] for k in range(int(overlap_steps)))
    out = []
    for emb, extra in conditioning:
        d = dict(extra)
        if d.get("minimax_keyframes"):
            d["minimax_keyframes"] = [
                dict(kf) for kf in d["minimax_keyframes"]
                if kf.get("resolved_frame_index", 0) >= at]
        out.append([emb, d])
    return out


def followed_clip(latent_path):
    """(chain folder under output/, clip number) from the file Save Latent
    just wrote. Only a numbered chain slot is part of a chain."""
    path = _under_output(latent_path)
    if not path or not os.path.isfile(path):
        raise FileNotFoundError(
            "%s: latent_path %r is not a saved file inside ComfyUI's output "
            "folder. Wire it from H3 Motion Context Save Latent."
            % (PREFIX, latent_path))
    m = plan.SLOT.search(os.path.basename(path))
    if not m or int(m.group(1)) < 1:
        raise ValueError(
            "%s: %s is not a chain slot. Save Latent at clip_index 0 numbers "
            "its files by run, not by clip, so they are not part of a "
            "chain; give Save Latent a clip_index of 1 or more."
            % (PREFIX, os.path.basename(path)))
    folder = os.path.relpath(os.path.dirname(path),
                             folder_paths.get_output_directory())
    return folder.replace(os.sep, "/"), int(m.group(1))


def _audio_id(soundtrack):
    wave = soundtrack["waveform"]
    digest = hashlib.sha1()
    digest.update(str(tuple(wave.shape)).encode())
    digest.update(str(int(soundtrack["sample_rate"])).encode())
    digest.update(wave.float().cpu().numpy().tobytes())
    return digest.hexdigest()


# ===========================================================================
# the node
# ===========================================================================

class MiniMaxH3ChainUpscale:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": ("MODEL", {
                    "lazy": True,
                    "tooltip": "The H3 model, for the refine. Not used when "
                               "Refine is off."}),
                "vae": ("VAE", {
                    "tooltip": "The H3 video VAE. The standard one fits large "
                               "upscales on small cards."}),
                "chain_folder": ("STRING", {
                    "default": "h3_context",
                    "tooltip": "The chain to upscale: the folder Save Latent "
                               "wrote to, or another upscale's output folder "
                               "for a second pass. Never changed."}),
                "output_folder": ("STRING", {
                    "default": "",
                    "tooltip": "Where the upscale goes, under ComfyUI's "
                               "output folder. Empty: h3_chain_upscale/"
                               "<chain name>. One chain per folder."}),
                "clip_index": ("INT", {
                    "default": 1, "min": 1, "max": 9999, "step": 1,
                    "tooltip": "The clip to upscale. The panel sets this."}),
                "follow_save_latent": ("BOOLEAN", {
                    "default": True, "label_on": "on", "label_off": "off",
                    "tooltip": "Only matters with Save Latent wired into "
                               "latent_path. On: each clip is upscaled right "
                               "after it is made. Off: making clips upscales "
                               "nothing; use the panel buttons."}),
                "pin_length": (list(plan.PIN_LENGTHS), {
                    "default": "22",
                    "tooltip": "Only used when the chain did not record it. "
                               "Set it to the context_length the chain was "
                               "made with."}),
                "upscale_model": (upscale_list(), {
                    "tooltip": "The H3 latent upscaler, from "
                               "models/latent_upscale_models."}),
                "scale": (list(plan.SCALES), {
                    "default": "2x",
                    "tooltip": "How much bigger. Rounds to the nearest 32 "
                               "pixels. Every clip in a chain must use the "
                               "same scale. 1x keeps the size and skips the "
                               "upscale model: only the refine and the "
                               "frame rate are applied."}),
                "custom_scale": ("FLOAT", {
                    "default": 2.0, "min": plan.CUSTOM_MIN,
                    "max": plan.CUSTOM_MAX, "step": 0.05,
                    "tooltip": "The scale when Scale is Custom, 1.1x to 4x. "
                               "For more than 4x, upscale the upscale in a "
                               "second pass."}),
                "refine": ("BOOLEAN", {
                    "default": True, "label_on": "on", "label_off": "off",
                    "tooltip": "Redraws fine detail after the upscale. Off "
                               "is faster but softer."}),
                "sampler_name": (_sampler_names(), {
                    "default": "euler",
                    "tooltip": "The sampler the refine uses."}),
                "start_noise": ("FLOAT", {
                    "default": START_NOISE_DEFAULT, "min": 5.0, "max": 100.0,
                    "step": 1.0, "round": False,
                    "tooltip": "How much the refine changes the clip, in "
                               "percent. Lower only sharpens; higher redraws "
                               "more detail, but faces and small things can "
                               "change. 63 with 4 steps is the tested "
                               "setting."}),
                "upscale_steps": ("INT", {
                    "default": UPSCALE_STEPS_DEFAULT, "min": 1, "max": 20,
                    "tooltip": "Steps the refine takes. More settles a heavy "
                               "refine and helps tiles match, but each step "
                               "is another pass over every tile."}),
                "make_video": ("BOOLEAN", {
                    "default": True, "label_on": "on", "label_off": "off",
                    "tooltip": "Off: makes the upscaled latents only, for a "
                               "second upscale pass to read. No frames, clip "
                               "videos or movie."}),
                "sound": (list(plan.SOUND), {
                    "default": "chain audio",
                    "tooltip": "chain audio: the low-res chain's own sound, "
                               "needs audio_vae. silent: no sound. A wired "
                               "soundtrack replaces the movie's sound either "
                               "way."}),
                "codec": (list(plan.CODECS), {
                    "default": "H.264",
                    "tooltip": "H.264 plays almost everywhere. H.265 makes "
                               "smaller files but encodes slower. ProRes "
                               "makes a large, near lossless .mov for "
                               "editing software and ignores CRF, Speed and "
                               "Audio."}),
                "crf": ("INT", {
                    "default": CRF_DEFAULT, "min": 0, "max": 51,
                    "tooltip": "Picture quality. Lower is better and makes "
                               "bigger files. 10 to 14 for files you will "
                               "process further. 16 to 18 for a final movie: "
                               "it looks the same at a fraction of the size. "
                               "23 is a quick draft. Avoid 0: huge files that "
                               "many players will not play."}),
                "encoder_speed": (list(ENCODER_SPEEDS), {
                    "default": "slow",
                    "tooltip": "CPU encoding only. Slower makes smaller "
                               "files at the same quality. The picture "
                               "barely changes."}),
                "audio_kbps": (list(AUDIO_KBPS), {
                    "default": "320",
                    "tooltip": "Sound quality. 192 is fine for sharing, 320 "
                               "is the best."}),
                "keep_frames": ("BOOLEAN", {
                    "default": True, "label_on": "keep", "label_off": "delete",
                    "tooltip": "Keep the PNG frames after the videos are "
                               "made. Deleting saves disk space, but "
                               "changing a Video setting later means "
                               "decoding again."}),
                "gpu_encode": ("BOOLEAN", {
                    "default": True, "label_on": "on", "label_off": "off",
                    "tooltip": "Encode on an NVIDIA card when possible. Much "
                               "faster on big upscales. Falls back to the "
                               "CPU if it fails. Switching it re-encodes the "
                               "clips."}),
                "make_movie": ("BOOLEAN", {
                    "default": False,
                    "tooltip": "Set by the panel's movie button for the one "
                               "run that joins the movie. Leave it off."}),
                "token_budget": ("INT", {
                    "default": 70000, "min": 4096, "max": 1000000,
                    "step": 1024,
                    "tooltip": "Advanced. How much the refine works on at "
                               "once. Higher means fewer, bigger tiles and "
                               "more VRAM. Above about %d INT8 models "
                               "crash." % TOKEN_CEILING}),
                "tile_overlap": ("INT", {
                    "default": 64, "min": 0, "max": 1024, "step": 32,
                    "tooltip": "Advanced. How much refine tiles overlap, in "
                               "pixels. Must be a multiple of 32."}),
                "min_tile_size": ("INT", {
                    "default": 256, "min": 64, "max": 4096, "step": 32,
                    "tooltip": "Advanced. The smallest refine tile, in "
                               "pixels."}),
                "blend_curve": (list(plan.CURVES), {
                    "default": "smooth",
                    "tooltip": "Refine off only. Shape of the fade into the "
                               "previous clip. smooth eases in and out."}),
                "geiru_drop_last": (list(GEIRU_DROP), {
                    "default": "off",
                    "tooltip": "Read from the chain when it records it. Set "
                               "it by hand only for chains that do not, such "
                               "as ones made with Roycho's Geiru Context: 17 "
                               "if the chain used drop_last 17, off "
                               "otherwise."}),
                "frame_rate": (list(frame_smooth.RATES), {
                    "default": "24",
                    "tooltip": "24: H3's own frames. 48: a frame interpolation "
                               "model draws a frame between each pair, for "
                               "smoother motion. Same length, same sound. "
                               "Changing it re-encodes the clips; nothing is "
                               "upscaled again."}),
                "smooth_model": (frame_smooth.model_list(), {
                    "tooltip": "48 fps only. The RIFE or FILM model that draws "
                               "the in-between frames, from "
                               "models/frame_interpolation."}),
                "lora_source": (list(clip_record.LORA_SOURCES), {
                    "default": clip_record.FROM_CLIP,
                    "tooltip": "from the clip: each clip is refined with the "
                               "LoRAs and strengths it was made with, read "
                               "from its file. Any LoRAs on the model wire "
                               "are left out. from the wire: the wired model "
                               "is used as it is. Clips that recorded no "
                               "LoRAs always use the wired model."}),
                "run_upscale": ("BOOLEAN", {
                    "default": False,
                    "tooltip": "Set by the panel on its own runs. Leave it "
                               "off: a run of the whole workflow then never "
                               "upscales unless this node follows Save "
                               "Latent. Tools that queue through ComfyUI's "
                               "API set it on."}),
                "joins": (list(plan.JOINS), {
                    "default": plan.CHAINED,
                    "tooltip": "chained: each clip carries on from the one "
                               "before it, and the upscale joins them "
                               "seamlessly. separate: clips made on their "
                               "own (Save Latent with no pin) are each "
                               "upscaled alone, and the movie puts them end "
                               "to end with hard cuts."}),
                "save_copies": ("BOOLEAN", {
                    "default": False, "label_on": "on", "label_off": "off",
                    "tooltip": "On: every clip video and movie this node "
                               "makes is also copied to output/video with "
                               "a numbered name, so later runs never "
                               "overwrite it."}),
            },
            "optional": {
                "conditioning": ("CONDITIONING", {
                    "lazy": True,
                    "tooltip": "Only for clips that did not record their own "
                               "(Save Latent's conditioning input). Plain "
                               "Reference to Video conditioning, the same as "
                               "the low-res pass, not the Motion Context "
                               "output. Use H3 Chain Prompt so each clip "
                               "gets its own prompt."}),
                "audio_vae": ("VAE", {
                    "tooltip": "The H3 audio VAE. Needed for chain audio."}),
                "soundtrack": ("AUDIO", {
                    "tooltip": "An audio file to use as the movie's sound "
                               "instead of the chain's. Cut or padded to "
                               "fit. Clip videos keep their own sound."}),
                "latent_path": ("STRING", {
                    "forceInput": True,
                    "tooltip": "To make and upscale clips in one workflow: "
                               "wire Save Latent's latent_path here. Each "
                               "clip is then upscaled right after it is "
                               "saved."}),
                # last: saved workflows keep their widget values in order
                "sharpen": ("FLOAT", {
                    "default": 0.0, "min": sharpen_mod.AMOUNT_MIN,
                    "max": sharpen_mod.AMOUNT_MAX, "step": 0.05,
                    "tooltip": "Sharpens the finished frames of each clip "
                               "video and the movie (RCAS, contrast "
                               "adaptive), after 48 fps. 0 is off, 1 the "
                               "strongest. The frames on disk stay as they "
                               "are, so changing it only remakes the "
                               "videos."}),
            },
            # H3MC-HOOK: graph is the run's own list of nodes, read only to
            # find a node offering upscale protection (see UPSCALE_BADGE)
            "hidden": {"unique_id": "UNIQUE_ID", "graph": "PROMPT"},
        }

    RETURN_TYPES = ("STRING", "VIDEO")
    RETURN_NAMES = ("video_path", "video")
    OUTPUT_TOOLTIPS = (
        "This clip's video, or the movie on a movie run. With Video off, "
        "this clip's upscaled latent.",
        "The same video, for nodes that take VIDEO. Empty with Video off.",
    )
    FUNCTION = "run"
    OUTPUT_NODE = True
    CATEGORY = "latent/minimax"
    DESCRIPTION = (
        "Upscales a finished low-res chain one clip per run, "
        "with seamless joins. Use the panel to run clips and make the "
        "movie.")

    @classmethod
    def VALIDATE_INPUTS(cls, smooth_model):
        # smooth_model is only used at 48 fps, where frame_smooth.check_model
        # refuses a missing model by name. Without this, ComfyUI rejects a
        # workflow saved with a model this machine does not have, even at
        # 24 fps where it is never used.
        return True

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        # the work depends on files on disk, which the node checks itself
        return float("NaN")

    def check_lazy_status(self, refine=True, make_movie=False, model=None,
                          **kwargs):
        if not refine or make_movie or not _asked(kwargs):
            return []
        need = ["model"] if model is None else []
        # the conditioning, and the text encoder behind it, only when it is
        # wired at all, and the clip about to run did not record its own.
        # ComfyUI hands this check an input that is wired but not worked
        # out yet as None, and leaves out one that is not wired; asking for
        # one that is not wired stops the run with ComfyUI's own error, so
        # run() says what is missing instead.
        if "conditioning" in kwargs and kwargs["conditioning"] is None \
                and not _records_conditioning(kwargs):
            need.append("conditioning")
        return need

    def run(self, vae, chain_folder, output_folder, clip_index, pin_length,
            upscale_model, scale, custom_scale, refine, make_video, sound,
            codec, crf, encoder_speed, audio_kbps, keep_frames, gpu_encode,
            make_movie,
            token_budget, tile_overlap, min_tile_size, blend_curve,
            geiru_drop_last="off", frame_rate="24",
            smooth_model=frame_smooth.DEFAULT_MODEL, sampler_name="euler",
            start_noise=START_NOISE_DEFAULT,
            upscale_steps=UPSCALE_STEPS_DEFAULT, follow_save_latent=True,
            lora_source=clip_record.FROM_CLIP, run_upscale=False,
            joins=plan.CHAINED, save_copies=False, model=None, conditioning=None,
            audio_vae=None, soundtrack=None, latent_path=None,
            sharpen=0.0, clip_sound=None, unique_id=None, graph=None):
        # clip_sound is for callers that know the clip's own audio track
        # (Nexus): (sound (2, samples), sample rate, label) for the whole
        # clip, used in its video instead of decoding the chain audio. Not a
        # node input. The label says which track and where, and is recorded
        # with the video, so another one makes the video again.
        from comfy_api.input_impl import VideoFromFile

        if latent_path and not _looks_like_latent(latent_path):
            # a bypassed Save Latent passes its first text input, the
            # prompt, through to latent_path. The panel stops following a
            # bypassed Save Latent, so its own chain and clip stand.
            _LOG.info("%s: latent_path is not a saved latent (Save Latent "
                      "bypassed?), using the panel's chain and clip", PREFIX)
            latent_path = None
        if latent_path and not follow_save_latent:
            # Follow is off and this run came with Save Latent's path, so it
            # is the low-res chain being made, not an upscale the panel
            # asked for (the panel queues without that wire): do nothing
            _LOG.info("%s: Follow Save Latent is off, so the clip Save Latent "
                      "just saved is not upscaled. Use the panel's buttons "
                      "to upscale.", PREFIX)
            return {"ui": {"text": ["Follow Save Latent is off: nothing "
                                    "upscaled."]},
                    "result": ("", None)}
        if not latent_path and not run_upscale:
            # queued with the rest of the workflow (a Chain node run, or
            # ComfyUI's Run button), not by the panel and not following
            # Save Latent: nobody asked for an upscale
            _LOG.info("%s: not asked to upscale, skipped. Use the panel's "
                      "buttons, or wire Save Latent's latent_path in and turn "
                      "Follow on.", PREFIX)
            return {"ui": {"text": ["Not asked to upscale: skipped."]},
                    "result": ("", None)}
        if latent_path and not make_movie:
            # following Save Latent in the same run: the clip just saved
            # decides the chain and the clip, whatever the widgets say
            chain_folder, clip_index = followed_clip(latent_path)
            _LOG.info("%s: following Save Latent: %s, clip %d", PREFIX,
                      chain_folder, clip_index)
        low, root = _chain_paths(chain_folder, output_folder)
        kind, found = plan.chain_kind(low)
        n = plan.chain_length(found)
        index = int(clip_index)
        if n == 0:
            raise FileNotFoundError(
                "%s: no clips in %s. A low-res chain holds "
                "*_00001.safetensors and on; an upscale folder holds "
                "clip_00001/latent.safetensors and on, counted once each "
                "clip's upscale is finished." % (PREFIX, low))
        if index > n:
            raise ValueError(
                "%s: the chain in %s has clips 1 to %d, no clip %d."
                % (PREFIX, low, n, index))
        separate = joins == plan.SEPARATE
        # the pin recorded in the chain wins; pin_length is the fallback
        # for chains saved without one. Separate clips share no pin.
        recorded, problem = (None, None) if separate else plan.chain_pin(
            kind, found, n)
        if problem:
            alone = plan.unchained_clips(kind, found, n)
            if alone:
                problem += (" Or, if the clips were made on their own, set "
                            "Joins to separate to upscale each one alone.")
            raise ValueError("%s: %s" % (PREFIX, problem))
        overlap = recorded if recorded is not None else int(pin_length)
        if recorded is not None and recorded != int(pin_length):
            _LOG.info("%s: using the %d frame pin recorded in the chain, "
                      "not the %s frame Pin setting", PREFIX, recorded,
                      pin_length)
        overlap_steps = steps_for_frames(overlap)
        if overlap_steps is None:
            raise ValueError("%s: pin_length must be 5, 22, 39 or 56."
                             % PREFIX)
        # the same for the Geiru drop: the chain's record wins, the
        # geiru_drop_last setting is the fallback
        recorded_drop, problem = (0, None) if separate else plan.chain_drop(
            found, n)
        if problem:
            raise ValueError("%s: %s" % (PREFIX, problem))
        setting_drop = 0 if separate else GEIRU_DROP.get(
            str(geiru_drop_last), 0)
        drop = recorded_drop if recorded_drop is not None else setting_drop
        if recorded_drop is not None and recorded_drop != setting_drop:
            _LOG.info("%s: using the Geiru drop recorded in the chain (%s), "
                      "not the Geiru drop setting (%s)", PREFIX,
                      recorded_drop or "off", geiru_drop_last)
        drop_steps = geiru_drop_steps(drop)
        if drop:
            _LOG.info("%s: Geiru drop_last %d: each clip's head is the "
                      "previous clip's frames from %d before its end",
                      PREFIX, drop, drop)
        scale_f = plan.parse_scale(scale, custom_scale)
        if (make_video or make_movie) and sound == "chain audio" \
                and audio_vae is None:
            raise ValueError(
                "%s: sound is chain audio but audio_vae is not wired. Wire "
                "the H3 audio VAE, or set sound to silent." % PREFIX)
        clip_rec = _clip_record(found[index]) if refine and not make_movie \
            else None
        if refine and not make_movie:
            if model is None:
                raise ValueError(
                    "%s: refine is on, so model needs wiring. Or turn refine "
                    "off." % PREFIX)
            if clip_rec["conditioning"] is not None:
                conditioning = clip_rec["conditioning"]
                _LOG.info("%s: clip %d is refined with the conditioning it "
                          "recorded", PREFIX, index)
            elif conditioning is None:
                raise ValueError(
                    "%s: clip %d did not record its conditioning, so it "
                    "needs conditioning wired. Or turn refine off. Clips made "
                    "with Save Latent's conditioning input wired carry their "
                    "own." % (PREFIX, index))
        sampler = sigmas = None
        if refine and not make_movie:
            sampler = _build_sampler(sampler_name)
            sigmas = start_noise_sigmas(model, start_noise, upscale_steps,
                                        PREFIX)
        if codec not in plan.CODECS:
            raise ValueError("%s: unknown codec." % PREFIX)
        encode = _encode_from({"codec": codec, "crf": crf,
                               "encoder_speed": encoder_speed,
                               "audio_kbps": audio_kbps,
                               "gpu_encode": bool(gpu_encode)})
        if encode is None:
            raise ValueError("%s: CRF must be 0 to 51, with a listed Speed "
                             "and Audio." % PREFIX)
        crf, audio_kbps = int(crf), int(audio_kbps)
        mult = frame_smooth.multiplier(frame_rate)
        rate_key = rate_fields(frame_rate, smooth_model)
        rate_key.update(sharpen_field(sharpen))
        if mult > 1 and (make_video or make_movie):
            frame_smooth.check_model(smooth_model)

        os.makedirs(root, exist_ok=True)
        record_path, record = _chain_record(root, low)
        make_thumbs(vae, root, found, n, lambda stage: _report(
            unique_id, index, n, stage))
        seed = int(record["seed"])

        if make_movie:
            # the Create movie button: join the chain, upscale nothing
            def report_movie(stage):
                _report(unique_id, n, n, stage)
            lookup = functools.lru_cache(maxsize=None)(_weight_stamp)
            stale = [i for i in range(1, n + 1)
                     if _clip_state(root, found, i,
                                    separate=separate, lookup=lookup)[0] == "stale"]
            if stale:
                raise ValueError(
                    "%s: the movie cannot be made yet. Clips out of date, "
                    "upscale them again: %s."
                    % (PREFIX, ", ".join(str(i) for i in stale)))
            movie = self._join(root, record_path, n, overlap, vae, audio_vae,
                               sound, soundtrack, codec, encode, crf,
                               encoder_speed, audio_kbps, keep_frames,
                               gpu_encode, report_movie, drop, rate_key,
                               separate)
            if save_copies:
                saved, _ = keep_copy(low, root, "movie")
                _LOG.info("%s: movie copied to %s", PREFIX, saved)
            report_movie("done")
            return {"ui": {"text": [movie]},
                    "result": (movie, VideoFromFile(movie))}

        settings = {
            "upscale_model": upscale_model, "scale": plan.scale_key(scale_f),
            "pin_length": overlap, "blend_curve": blend_curve,
            "refine": bool(refine), "seed": seed,
        }
        start = 0
        # a separate clip is upscaled as if it were the first: nothing from
        # the clip before it is read
        joined = index > 1 and not separate
        # another pack's protection for this clip's refine (UPSCALE_BADGE)
        protection = None
        if index > 1 and separate:
            # made alone: a clip made joined to the one before it, or the
            # other way round, is out of date
            settings["joins"] = plan.SEPARATE
        if scale_f == plan.SAME_SIZE:
            # the upscaler is not used, so changing it changes nothing
            settings["upscale_model"] = None
        elif upscale_model:
            settings["upscale_stamp"] = _weight_stamp(
                "latent_upscale_models", upscale_model)
        if refine:
            # The clip's recorded fingerprints describe the low-res run,
            # not the files used now. Include today's files in the exact
            # settings compared by latent_valid and checked by the panel.
            if _uses_clip_loras(clip_rec, lora_source) and clip_rec["loras"]:
                settings["lora_stamps"] = {
                    entry["name"]: _weight_stamp("loras", entry["name"])
                    for entry in clip_rec["loras"]}
            # where this clip sits on the chain timeline, from the real
            # length of every clip before it, so clips of mixed lengths
            # still share noise across each overlap
            try:
                start = 0 if separate else plan.timeline_start(
                    [plan.latent_video_steps(found[k])
                     for k in range(1, index)], overlap_steps, drop_steps)
            except (OSError, ValueError) as error:
                raise ValueError("%s: could not place clip %d on the chain "
                                 "timeline: %s" % (PREFIX, index, error))
            settings.update({
                "sigmas": [round(float(s), 6)
                           for s in sigmas.flatten().tolist()],
                "token_budget": int(token_budget),
                "tile_overlap": int(tile_overlap),
                "min_tile_size": int(min_tile_size),
                "timeline_start": start,
                # a different model, LoRA, sampler, prompt or reference
                # changes the refine, so the clip is made again
                "model": _model_key(model, clip_rec, lora_source),
                "sampler": _sampler_id(sampler),
                "conditioning": plan.fingerprint(conditioning),
            })
            if joined:
                # refined with the clip before it pinned in the
                # conditioning; clips refined any other way are out of date
                settings["head"] = HEAD_METHOD
                protection = _clip_protection(found[index], index, graph,
                                              unique_id)
                wanted = _protection_key(protection, index)
                if wanted is not None:
                    # a clip refined with different protection settings,
                    # or none, is out of date
                    settings["protection"] = wanted
                if drop:
                    # held from a different place in the previous clip
                    settings["geiru_drop_last"] = drop
        preset = encoder_speed
        encoder, ext = plan.CODECS[codec]
        mp4_key = {"codec": codec, "encode": encode, "sound": sound}
        if drop:
            # the keyframe for the movie's cut moves with it
            mp4_key["geiru_drop_last"] = drop
        mp4_key.update(rate_key)
        if clip_sound is not None and sound == "chain audio":
            mp4_key["song"] = clip_sound[2]

        cdir = plan.clip_dir(root, index)
        os.makedirs(cdir, exist_ok=True)
        manifest_path = _manifest_path(root, index)
        source = plan.stamp(found[index])
        prev_latent = plan.clip_latent(root, index - 1) if joined else None
        previous = plan.stamp(prev_latent) if prev_latent else None
        latent_path = plan.clip_latent(root, index)
        frames_dir = _frames_dir(root, index)
        mp4_path = plan.clip_video(root, index, ext)

        def report(stage):
            _report(unique_id, index, n, stage)

        with _SOURCE_LOCK:
            manifest = plan.read_json(manifest_path)
            reuse = plan.latent_valid(manifest, settings, source, previous) \
                and os.path.isfile(latent_path)
            if not reuse:
                os.makedirs(plan.clip_dir(root, index), exist_ok=True)
                _remove_tree(frames_dir, "clearing obsolete frames")
                for stale in (plan.clip_video(root, index), mp4_path,
                              latent_path):
                    if os.path.isfile(stale):
                        os.remove(stale)
                manifest = {}
                plan.write_json(manifest_path, manifest)
        if reuse:
            report("upscale already done, reusing it")
            video, audio = _load_av(latent_path)
        else:
            report("loading the source clip")
            video, audio = _load_av(found[index])
            if scale_f == plan.SAME_SIZE:
                _LOG.info("%s: 1x: the clip keeps its size, the upscale "
                          "model is skipped", PREFIX)
            else:
                report("upscaling %s" % scale)
                video = upscale_video(video, upscale_model, scale_f)
            p_vid = None
            if previous is not None:
                p_vid, _ = _load_av(prev_latent)
            if refine:
                report("refining")
                # with the clip before it upscaled, its finished upscale of
                # the frames the two share is written into this clip's head
                # and held with a noise mask of 0. H3 reads mask-0 frames
                # clean, like a pin, so the refine continues their detail,
                # and the clip's own frames are made right next to the real
                # ones instead of next to a redraw of them
                cond = conditioning
                head = None
                if p_vid is not None:
                    head = previous_head(p_vid, overlap_steps, drop_steps)
                    cond = drop_head_keyframes(conditioning, overlap_steps)
                # H3MC-HOOK: the guard is handed to refine_tiled as
                # protection=, and the "protection" entry in `settings`
                # above makes a clip refined with different protection get
                # remade.
                guard = None
                if head is not None:
                    guard = _protection_guard(protection, root, index)
                video = refine_tiled(
                    _dense_join(
                        _model_for_clip(model, clip_rec, lora_source, index),
                        overlap + drop if head is not None else 0),
                    cond, sampler, sigmas, video, audio,
                    seed, index, start, overlap_steps, token_budget,
                    tile_overlap, min_tile_size, held=head,
                    protection=guard)
                del guard
                del cond, head
            blended = False
            if p_vid is not None and refine:
                del p_vid
                blended = True
                _LOG.info("%s: clip %d's first %d frames are clip %d's, "
                          "held through the refine", PREFIX, index, overlap,
                          index - 1)
            elif p_vid is not None:
                # without the refine nothing was pinned: fade the head
                report("fading the head into clip %d" % (index - 1))
                video, weights = blend_head(
                    video, _held_window(p_vid, drop_steps), overlap,
                    blend_curve)
                del p_vid
                blended = True
                _LOG.info("%s: head faded from clip %d over %d frames: %s",
                          PREFIX, index - 1, overlap,
                          " ".join("%.2f" % x for x in weights))
            elif joined:
                _LOG.warning(
                    "%s: clip %d has not been upscaled, so clip %d's head "
                    "is not faded into it. Upscale clip %d, then this clip "
                    "again, before making the movie.",
                    PREFIX, index - 1, index, index - 1)
            # carry the source clip's pin, prompt and Geiru drop, so a
            # second pass and H3 Chain Prompt read them from this upscale
            try:
                carried = {k: v for k, v in plan.latent_labels(
                    found[index]).items() if k in plan.CARRIED_LABELS}
            except (OSError, ValueError):
                carried = {}
            tensors = {"video": video.cpu().contiguous(),
                       "audio": audio.cpu().contiguous()}
            if clip_record.COND_LABEL in carried:
                # the clip's conditioning travels on, for a second pass
                tensors.update(_cond_tensors(found[index]))
            _write_safetensors(latent_path, tensors, carried)
            manifest = {
                "latent_done": True, "settings": settings, "source": source,
                "previous": previous, "blended": blended,
            }
            plan.write_json(manifest_path, manifest)
            mm.soft_empty_cache()

        if not make_video:
            del video
            report("done, latent only")
            return {"ui": {"text": [latent_path]},
                    "result": (latent_path, None)}

        cold = joined and manifest.get("decode") not in DECODE_OK
        if cold:
            # frames decoded before the lead-in are brighter at the start
            _remove_tree(frames_dir, "clearing cold-start frames")
        if cold or not plan.mp4_valid(manifest, mp4_key, mp4_path):
            report("decoding to disk")
            # everything out of VRAM and RAM before the decode: with the
            # refine model kept, even only in RAM, the VAE ran several times
            # slower (172s for one clip). Loading the models again for the
            # next clip costs seconds
            from .vram import clear_for
            clear_for("the decode")
            os.makedirs(frames_dir, exist_ok=True)
            t_decode = time.perf_counter()
            frames, led = _decode_clip(
                vae, root, index, video, frames_dir, overlap_steps,
                drop_steps, lead=joined)
            t_decode = time.perf_counter() - t_decode
            if led:
                _LOG.info("%s: clip %d decoded with clip %d's last steps "
                          "before the overlap as a lead-in", PREFIX, index,
                          index - 1)
            mm.soft_empty_cache()
            wave, rate = None, 0
            if sound == "chain audio" and clip_sound is not None:
                wave, rate = clip_sound[0], int(clip_sound[1])
                wave = plan.fit_length(plan.stereo(wave),
                                       plan.samples_for(frames, rate))
            elif sound == "chain audio":
                decoded, rate = _decode_audio(audio_vae, audio, 0, frames)
                wave = decoded.numpy()
            report("writing the clip video" if mult == 1 else
                   "writing the clip video at 48 fps")
            old = plan.clip_video(root, index)
            info = {}
            # a keyframe where the movie will cut this clip, so the movie
            # can copy the clip's video instead of decoding it again. At
            # 48 fps the frame before the cut is followed by the made-up
            # frame between it and the next clip's first frame, which this
            # clip already holds: its frame at the cut is the next clip's
            # head. So the cut is simply twice as far in.
            cut_at = int(frames) - overlap - drop
            keys = [cut_at * mult] if cut_at > 0 else []
            if separate:
                # put end to end in the movie, so it ends on a keyframe:
                # the movie can then copy all of it
                cut_at = None
                keys = [int(frames) * mult - 1]

            # how long each step of the video takes, for the log: 48 fps,
            # sharpening, and the encode. The frames flow through one at a
            # time, so each step's clock runs while it waits for the one
            # before; _video_times takes that off. Reading the PNG frames
            # from disk counts in whichever step comes first.
            times = {}

            def clip_frames():
                times.clear()
                pics = (_frame_path(frames_dir, i) for i in range(frames))
                if mult > 1:
                    pics = _timed(frame_smooth.smoothed(
                        pics, smooth_model, "clip %d" % index), times,
                        "smooth")
                # after 48 fps, so the made-up frames are sharpened too
                if rate_key.get("sharpen"):
                    pics = _timed(sharpen_mod.sharpened(
                        pics, rate_key["sharpen"]), times, "sharpen")
                return pics
            if mult > 1:
                _LOG.info("%s: clip %d to 48 fps with %s: %d to %d frames",
                          PREFIX, index, smooth_model, frames, frames * mult)
                _clear_for_smooth()
            t_video = time.perf_counter()
            written = write_mp4(clip_frames, wave, rate, mp4_path, encoder,
                                crf, preset, PIXEL_FORMAT, audio_kbps,
                                gpu=gpu_encode, info=info, keyframes=keys,
                                fps=plan.FPS * mult)
            if written != frames * mult:
                raise RuntimeError("%s: clip %d's video got %d frames, "
                                   "expected %d." % (PREFIX, index, written,
                                                     frames * mult))
            own = _video_times(times, time.perf_counter() - t_video)
            parts = ["decode %.1fs" % t_decode]
            if "smooth" in own:
                parts.append("48 fps with %s %.1fs" % (smooth_model, own["smooth"]))
            if "sharpen" in own:
                parts.append("sharpen %s %.1fs" % (rate_key["sharpen"], own["sharpen"]))
            parts.append("encode on %s %.1fs" % (info.get("encoder") or encoder, own["encode"]))
            first = ("48 fps" if "smooth" in own else
                     "sharpen" if "sharpen" in own else "encode")
            _LOG.info("%s: clip %d video, %d frames: %s (reading the frames "
                      "from disk is in %s)", PREFIX, index, written,
                      ", ".join(parts), first)
            if os.path.normcase(old) != os.path.normcase(mp4_path) \
                    and os.path.isfile(old):
                os.remove(old)      # the same clip in its old container
            manifest.update({"mp4_done": True, "mp4_key": mp4_key,
                             "frames": int(frames),
                             "file": os.path.basename(mp4_path),
                             "encoder": info.get("encoder"),
                             "cut_at": cut_at,
                             "keyframes": keys,
                             "fps": plan.FPS * mult,
                             # without a lead-in (nothing upscaled before
                             # it) it stays marked cold, to be decoded again
                             "decode": (DECODE_METHOD
                                        if led or not joined else "cold")})
            plan.write_json(manifest_path, manifest)
            if not keep_frames:
                shutil.rmtree(frames_dir, ignore_errors=True)
        del video
        if save_copies:
            saved, fresh = keep_copy(low, root, index)
            _LOG.info("%s: clip %d %s %s", PREFIX, index,
                      "copied to" if fresh else "already saved as", saved)

        report("done")
        return {"ui": {"text": [mp4_path]},
                "result": (mp4_path, VideoFromFile(mp4_path))}

    def _join(self, root, record_path, n, overlap, vae, audio_vae, sound,
              soundtrack, codec, encode, crf, preset, audio_kbps, keep_frames,
              gpu_encode, report,
              drop=0, rate_key=None, separate=False):
        """Join every clip into one movie. Refuses, saying which clips and
        why, when they are not all upscaled and current. rate_key is
        rate_fields' record of the frame rate: empty for 24 fps. Separate
        clips are put end to end whole, with hard cuts."""
        rate_key = dict(rate_key or {})
        mult = _rate_of(rate_key)
        manifests = [plan.read_json(_manifest_path(root, k))
                     for k in range(1, n + 1)]
        stamps = [plan.stamp(plan.clip_latent(root, k))
                  for k in range(1, n + 1)]
        if separate:
            overlap, drop = 0, 0
        missing, unblended = plan.join_problems(manifests, stamps, separate)
        if missing or unblended:
            parts = []
            if missing:
                parts.append("not upscaled yet: %s"
                             % ", ".join(str(i) for i in missing))
            if unblended:
                parts.append("upscaled before the clip ahead of them, so "
                             "their heads need redoing: %s"
                             % ", ".join(str(i) for i in unblended))
            raise ValueError("%s: the movie cannot be made yet. Clips %s."
                             % (PREFIX, "; ".join(parts)))

        frame_counts = [int(m["frames"]) for m in manifests]
        if separate:
            sizes = {}
            for k in range(1, n + 1):
                _, h, w = plan.latent_video_shape(plan.clip_latent(root, k))
                sizes.setdefault((w * 16, h * 16), []).append(k)
            if len(sizes) > 1:
                raise ValueError(
                    "%s: the movie cannot be made: the clips are different "
                    "sizes (%s). One movie needs one size. Save each clip "
                    "to output instead." % (PREFIX, "; ".join(
                        "%dx%d: %s" % (w, h, _clips_text(ks))
                        for (w, h), ks in sorted(sizes.items()))))
        encoder, ext = plan.CODECS[codec]
        movie_key = {
            "clips": stamps, "overlap": overlap, "codec": codec,
            "encode": encode, "sound": sound,
            "soundtrack": _audio_id(soundtrack) if soundtrack else None,
        }
        if drop:
            movie_key["geiru_drop_last"] = drop
        if separate:
            movie_key["joins"] = plan.SEPARATE
        movie_key.update(rate_key)
        movie_path = _movie_path(root, ext)
        record = plan.read_json(record_path)
        made = dict(record.get("movie") or {})
        for extra in ("file", "encoder", "how"):
            made.pop(extra, None)
        if made == movie_key and os.path.isfile(movie_path):
            report("joined movie already up to date")
            return movie_path

        spans = plan.picture_spans(frame_counts, overlap, drop)
        total = sum(end - first for first, end in spans)
        wave, rate = None, 0
        if soundtrack is not None:
            rate = int(soundtrack["sample_rate"])
            raw = plan.stereo(
                soundtrack["waveform"][0].float().cpu().numpy())
            want = plan.samples_for(total, rate)
            if abs(int(raw.shape[1]) - want) > rate:
                _LOG.warning("%s: soundtrack is %.2fs, the movie %.2fs; "
                             "cut or padded with silence to fit",
                             PREFIX, raw.shape[1] / float(rate),
                             total / float(plan.FPS))
            wave = plan.fit_length(raw, want)
        elif sound == "chain audio":
            report("assembling the chain soundtrack")
            waves = []
            for k in range(n):
                _, audio = _load_av(plan.clip_latent(root, k + 1))
                decoded, rate = _decode_audio(audio_vae, audio, 0,
                                              frame_counts[k])
                waves.append(decoded.numpy())
            wave = plan.separate_soundtrack(waves, frame_counts, rate) \
                if separate else plan.chain_soundtrack(
                    waves, frame_counts, overlap, rate, drop=drop)

        mtimes = {}

        def frames():
            mtimes.clear()
            pics = smooth_frames()
            if mult > 1:
                pics = _timed(pics, mtimes, "smooth")
            if rate_key.get("sharpen"):
                pics = _timed(sharpen_mod.sharpened(pics, rate_key["sharpen"]),
                              mtimes, "sharpen")
            return pics

        def smooth_frames():
            if mult == 1:
                return clip_frames()
            if separate:
                # each clip through the model on its own, the way its own
                # video was made, so the cut between two clips stays hard
                # (the copy path gives the same movie)
                return (frame for k in range(n)
                        for frame in frame_smooth.smoothed(
                            clip_frames([k]), rate_key["smooth_model"],
                            "movie, clip %d" % (k + 1)))
            # one long run through the model, so the frame between each
            # clip's last kept frame and the next clip's first is made too
            return frame_smooth.smoothed(clip_frames(),
                                         rate_key["smooth_model"], "movie")

        def clip_frames(only=None):
            for k in (range(n) if only is None else only):
                index = k + 1
                folder = _frames_dir(root, index)
                if _saved_frames(folder, frame_counts[k]) < spans[k][1]:
                    report("decoding clip %d again for the movie" % index)
                    os.makedirs(folder, exist_ok=True)
                    video, _ = _load_av(plan.clip_latent(root, index))
                    _decode_clip(vae, root, index, video, folder,
                                 steps_for_frames(overlap) or 0,
                                 geiru_drop_steps(drop),
                                 lead=not separate)
                    del video
                    mm.soft_empty_cache()
                report("joining: clip %d of %d" % (index, n))
                for i in range(*spans[k]):
                    yield _frame_path(folder, i)
                # each frame is encoded before the next is asked for, so
                # this clip is in the movie now. On the CPU its frames can
                # go at once; a GPU encode keeps them until the end in case
                # it fails and has to start again on the CPU.
                if drop_as_we_go:
                    shutil.rmtree(folder, ignore_errors=True)

        on_gpu = bool(gpu_encode) and gpu_for(encoder) in gpu_encoders()
        drop_as_we_go = not keep_frames and not on_gpu
        old = _movie_path(root)
        info = {}
        written = None
        problem = _copy_problem(root, manifests, codec, encode, rate_key,
                                separate)
        if problem is None:
            # quick: copy each clip's video between its cuts, no decoding
            report("joining: copying the clip videos")
            parts = [(plan.clip_video(root, k + 1), spans[k][0],
                      spans[k][1] if k < n - 1 and not separate else None)
                     for k in range(n)]
            parts = [(clip, first * mult, None if end is None else end * mult)
                     for clip, first, end in parts]
            try:
                written = join_copies(parts, wave, rate, movie_path,
                                      audio_kbps, pcm=codec == "ProRes",
                                      fps=plan.FPS * mult)
                info["encoder"] = manifests[0].get("encoder")
                info["how"] = "copied"
            except CopyRefused as error:
                problem = str(error)
        if written is None:
            _LOG.info("%s: making the movie from frames: %s", PREFIX,
                      problem)
            if mult > 1:
                _clear_for_smooth()
            # frames is passed as a function, so a GPU encode that fails
            # partway can start again on the CPU from the first frame
            t_movie = time.perf_counter()
            written = write_mp4(frames, wave, rate, movie_path, encoder, crf,
                                preset, PIXEL_FORMAT, audio_kbps,
                                gpu=gpu_encode, info=info,
                                fps=plan.FPS * mult)
            info["how"] = "encoded"
            own = _video_times(mtimes, time.perf_counter() - t_movie)
            parts = []
            if "smooth" in own:
                parts.append("48 fps %.1fs" % own["smooth"])
            if "sharpen" in own:
                parts.append("sharpen %s %.1fs" % (rate_key["sharpen"], own["sharpen"]))
            parts.append("encode %.1fs" % own["encode"])
            _LOG.info("%s: movie, %d frames: %s (the first step includes "
                      "reading the frames, and decoding any clip whose "
                      "frames were not kept)", PREFIX, written, ", ".join(parts))
        if written != total * mult:
            raise RuntimeError("%s: the movie got %d frames, expected %d."
                               % (PREFIX, written, total * mult))
        if not keep_frames:
            for k in range(1, n + 1):
                shutil.rmtree(_frames_dir(root, k), ignore_errors=True)
        if os.path.normcase(old) != os.path.normcase(movie_path) \
                and os.path.isfile(old):
            os.remove(old)          # the movie in its old container
        record["movie"] = dict(movie_key, file=os.path.basename(movie_path),
                               encoder=info.get("encoder"),
                               how=info.get("how"))
        plan.write_json(record_path, record)
        _LOG.info("%s: joined %d clips, %d frames at %d fps, into %s",
                  PREFIX, n, total * mult, plan.FPS * mult, movie_path)
        return movie_path


# ===========================================================================
# routes for the panel
# ===========================================================================

def register_upscale_routes():
    """The Chain Upscale panel's routes: POST status, chains, redo,
    clear_frames and preview; GET thumb and frame."""
    try:
        from aiohttp import web
        from server import PromptServer
    except ImportError:
        return
    server = getattr(PromptServer, "instance", None)
    if server is None or getattr(register_upscale_routes, "_done", False):
        return

    import asyncio

    from .csrf_guard import require_same_origin

    async def _off_loop(work, *args):
        # file reads, GPU checks and preview copies run beside ComfyUI's
        # server, so the page never stalls on them
        return await asyncio.get_running_loop().run_in_executor(
            None, work, *args)

    async def _handle(request, action):
        data = await request.json()
        folder = data.get("chain_folder") or "h3_context"
        output = data.get("output_folder") or ""
        if not isinstance(output, str):
            output = ""
        try:
            return web.json_response(
                await _off_loop(action, folder, output, data))
        except (OSError, ValueError) as error:
            return web.json_response({"error": str(error)}, status=400)

    @server.routes.post("/h3_motion_context/upscale_status")
    @require_same_origin
    async def _status_route(request):
        return await _handle(request, lambda f, o, d: chain_status(
            f, d.get("mp4"), o, d.get("video") is not False,
            d.get("preview"), d.get("joins")))

    @server.routes.get("/h3_motion_context/upscale_thumb")
    async def _thumb_route(request):
        # read only, like ComfyUI's own /view; paths stay inside output/
        q = request.rel_url.query
        try:
            body = await _off_loop(thumb_bytes,
                                   q.get("chain_folder") or "h3_context",
                                   q.get("output_folder") or "",
                                   int(q.get("clip") or 1))
        except (OSError, ValueError, ImportError) as error:
            return web.json_response({"error": str(error)}, status=400)
        if body is None:
            return web.Response(status=404)
        return web.Response(body=body, content_type="image/jpeg",
                            headers={"Cache-Control": "max-age=86400"})

    @server.routes.post("/h3_motion_context/upscale_chains")
    @require_same_origin
    async def _chains_route(request):
        try:
            return web.json_response({"chains": await _off_loop(list_chains)})
        except OSError as error:
            return web.json_response({"error": str(error)}, status=400)

    @server.routes.post("/h3_motion_context/upscale_redo")
    @require_same_origin
    async def _redo_route(request):
        return await _handle(request, lambda f, o, d: {
            "reset": redo_clip(f, int(d.get("clip_index") or 1), o)})

    @server.routes.post("/h3_motion_context/upscale_delete_movie")
    @require_same_origin
    async def _delete_movie_route(request):
        return await _handle(request, lambda f, o, d: {
            "deleted": delete_movie(f, o)})

    @server.routes.post("/h3_motion_context/upscale_clear_frames")
    @require_same_origin
    async def _clear_route(request):
        return await _handle(request, lambda f, o, d: {
            "removed": clear_frames(f, o)})

    @server.routes.post("/h3_motion_context/upscale_preview")
    @require_same_origin
    async def _preview_route(request):
        return await _handle(request, lambda f, o, d: preview_copy(
            f, o, d.get("which") or "movie", bool(d.get("gpu"))))

    @server.routes.post("/h3_motion_context/upscale_save_copy")
    @require_same_origin
    async def _save_copy_route(request):
        def save(f, o, d):
            low, root = _chain_paths(f, o)
            which = d.get("which") or "movie"
            path, fresh = keep_copy(low, root, which if which == "movie"
                                    else int(which))
            return {"saved": os.path.relpath(
                path, folder_paths.get_output_directory()).replace(
                    os.sep, "/"), "fresh": fresh}
        return await _handle(request, save)

    @server.routes.get("/h3_motion_context/upscale_frame")
    async def _frame_route(request):
        # read only, like /view: the frame dragged out of the player. The
        # filename part of the address is only the name the drop gets.
        q = request.rel_url.query
        try:
            body = await _off_loop(frame_png,
                                   q.get("chain_folder") or "h3_context",
                                   q.get("output_folder") or "",
                                   q.get("which") or "movie",
                                   int(q.get("frame") or 0))
        except (OSError, ValueError, ImportError) as error:
            return web.json_response({"error": str(error)}, status=400)
        return web.Response(body=body, content_type="image/png")

    register_upscale_routes._done = True


# ===========================================================================
# the prompt for the clip being upscaled
# ===========================================================================

def _output_linked(graph, unique_id, slot):
    """True when any node in the queued graph takes this node's output
    `slot` as an input."""
    for spec in (graph or {}).values():
        for value in (spec.get("inputs") or {}).values():
            if (isinstance(value, (list, tuple)) and len(value) == 2
                    and str(value[0]) == str(unique_id)
                    and int(value[1]) == int(slot)):
                return True
    return False


def chain_prompt_path(chain_folder, clip_index):
    """The clip file the prompt is read from."""
    low = _under_output(chain_folder)
    if not low or not os.path.isdir(low):
        raise FileNotFoundError(
            "%s: %r is not a chain folder inside ComfyUI's output folder."
            % (PROMPT_PREFIX, (chain_folder or "").strip()))
    _, found = plan.chain_kind(low)
    index = int(clip_index)
    if index not in found:
        raise ValueError("%s: the chain in %s has no clip %d."
                         % (PROMPT_PREFIX, low, index))
    return found[index]


PROMPT_PREFIX = "h3_motion_context: chain prompt"


class MiniMaxH3ChainPrompt:
    """The prompt the clip being upscaled was made with.

    Save Latent records each clip's prompt when its `prompt` input is
    wired. This hands it back for the clip H3 Chain Upscale is about to
    run: the Chain Upscale panel sets chain_folder and clip_index on every
    H3 Chain Prompt in the workflow before each run, so the prompt cannot
    fall out of step with the clip.

    For chains saved without prompts, use clip_index to pick from your own
    list and leave the prompt output unwired. A clip with no recorded
    prompt is refused only when the prompt output is wired, since that is
    the only case where a missing prompt would reach the refine.
    """

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "chain_folder": ("STRING", {
                    "default": "h3_context",
                    "tooltip": "Set by the Chain Upscale panel. No need to "
                               "change it."}),
                "clip_index": ("INT", {
                    "default": 1, "min": 1, "max": 9999, "step": 1,
                    "tooltip": "Set by the Chain Upscale panel. No need to "
                               "change it."}),
            },
            "hidden": {"graph": "PROMPT", "unique_id": "UNIQUE_ID"},
        }

    RETURN_TYPES = ("STRING", "INT")
    RETURN_NAMES = ("prompt", "clip_index")
    OUTPUT_TOOLTIPS = (
        "This clip's prompt, as Save Latent recorded it. Into your text "
        "encoder, then Reference to Video, then Chain Upscale.",
        "The clip being upscaled. For chains saved without prompts, use it "
        "to pick your own.",
    )
    FUNCTION = "run"
    CATEGORY = "latent/minimax"
    DESCRIPTION = (
        "Gives Chain Upscale the prompt each clip was made with, read from "
        "the clip's file. The panel keeps it on the right clip.")

    @classmethod
    def IS_CHANGED(cls, chain_folder, clip_index, **kwargs):
        try:
            path = chain_prompt_path(chain_folder, clip_index)
            return "%s:%s" % (path, plan.stamp(path))
        except (OSError, ValueError):
            return float("NaN")

    def run(self, chain_folder, clip_index, graph=None, unique_id=None):
        index = int(clip_index)
        path = chain_prompt_path(chain_folder, index)
        prompt = plan.latent_prompt(path)
        if prompt is None:
            if _output_linked(graph, unique_id, 0):
                raise ValueError(
                    "%s: clip %d records no prompt (%s). Wire the prompt "
                    "into Save Latent's prompt input when making a chain. "
                    "For this chain, pick the prompt yourself with this "
                    "node's clip_index output and leave its prompt output "
                    "unwired." % (PROMPT_PREFIX, index, path))
            prompt = ""
        _LOG.info("%s: clip %d, %s", PROMPT_PREFIX, index,
                  "recorded prompt" if prompt else "no recorded prompt")
        return (prompt, index)


NODE_CLASS_MAPPINGS = {
    "MiniMaxH3ChainUpscale": MiniMaxH3ChainUpscale,
    "MiniMaxH3ChainPrompt": MiniMaxH3ChainPrompt,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "MiniMaxH3ChainUpscale": "H3 Chain Upscale",
    "MiniMaxH3ChainPrompt": "H3 Chain Prompt",
}
