"""Planning for H3 Chain Upscale: chain folders, clip state, the joined movie.

No torch, so all of it can be tested on its own (tests/_upscale_plan_test.py).

THE JOINED MOVIE

Each clip of the low-res chain starts `overlap` frames before the previous
one ends: its head is its own regenerated copy of the previous clip's
tail. After upscaling, the picture and the sound cut at different places
inside that overlap, and both are right:

    picture   drop the previous clip's tail, keep this clip's head. The
              head was faded from the previous clip's upscale into this
              one's, so it is the version that matches what follows.
    sound     keep the previous clip's tail, drop this clip's head. That
              is where Motion Context's Trim cuts the low-res chain, and
              this clip's first few hundredths of a second come in weak.

Both cuts remove `overlap` frames per join, so picture and sound end up
the same length and in sync.

At the sound cut, the previous clip's last FADE_MS fade into this clip's
sound over the same moment. Both clips hold real sound for that moment
(this clip's copy of the pin), so the fade runs forward through real
audio on both sides. Nothing is reversed or invented, which is what
VOV's Create Movie has to do when all it has is two finished files.
"""

import functools
import hashlib
import json
import os
import re
import struct
import time

import numpy as np

FPS = 24
FADE_MS = 20.0

SLOT = re.compile(r"_(\d{5})\.safetensors$")
CLIP_DIR = re.compile(r"^clip_(\d{5})$")

SCALES = ("1x", "1.5x", "2x", "3x", "4x", "Custom")
CUSTOM = "Custom"
# 1x skips the upscaler: the clip keeps its size and is only refined
# and, at 48 fps, smoothed
SAME_SIZE = 1.0
# how the clips of a folder fit together. chained: each clip carries on
# from the one before it, and its start is joined to that clip's end.
# separate: clips made on their own, each upscaled alone, and the movie
# puts them end to end with hard cuts.
CHAINED, SEPARATE = "chained", "separate"
JOINS = (CHAINED, SEPARATE)
# the upscaler goes up to 4x in one pass
CUSTOM_MIN, CUSTOM_MAX = 1.1, 4.0
PIN_LENGTHS = ("22", "5", "39", "56")
SOUND = ("chain audio", "silent")
# codec -> (CPU encoder, file extension). ProRes 422 HQ goes in a .mov
# with PCM sound; quality presets do not apply to it.
CODECS = {
    "H.264": ("libx264", "mp4"),
    "H.265": ("libx265", "mp4"),
    "ProRes": ("prores_ks", "mov"),
}
# crf, encoder preset, AAC kbps
QUALITY = {
    "draft": (23, "veryfast", 128),
    "standard": (18, "medium", 192),
    "master": (14, "slow", 320),
}
CURVES = ("smooth", "linear")


def parse_scale(label, custom=None):
    """The scale as a number. "Custom" takes custom_scale, 1.1 to 4."""
    if label not in SCALES:
        raise ValueError("scale must be one of %s, got %r"
                         % (", ".join(SCALES), label))
    if label != CUSTOM:
        return float(label[:-1])
    try:
        value = round(float(custom), 2)
    except (TypeError, ValueError):
        raise ValueError("scale is Custom, but custom_scale is %r" % (custom,))
    if not CUSTOM_MIN <= value <= CUSTOM_MAX:
        raise ValueError("custom_scale must be %g to %g, got %g"
                         % (CUSTOM_MIN, CUSTOM_MAX, value))
    return value


def scale_key(value):
    """How a scale is recorded with a clip: 2.0 is "2x", 2.25 is "2.25x".
    The same scale, picked from the list or typed as Custom, matches."""
    return "%gx" % value


# ===========================================================================
# folders
# ===========================================================================

def chain_clips(folder):
    """{clip number: latent path} for a chain folder.

    Two kinds of folder hold a chain:

        low-res     the numbered slots Save Latent writes. Same rule as
                    Load Latent: clip 2 is *_00002.safetensors, the newest
                    one wins if there are several, and auto-numbered saves
                    (trailing underscore) are never matched.
        upscale     another H3 Chain Upscale's output, for a second pass:
                    clip 2 is clip_00002/latent.safetensors. Only clips
                    whose upscale is finished and current count, so a clip
                    stopped partway, or one whose head was faded into a
                    clip that has since been redone, is not read.

    Numbered slots win if a folder somehow holds both.
    """
    return chain_kind(folder)[1]


def chain_kind(folder):
    """("lowres" | "upscale" | None, {clip number: latent path})."""
    if not folder or not os.path.isdir(folder):
        return None, {}
    names = os.listdir(folder)
    return _kind_from_names(folder, names, names)


def _kind_from_names(folder, files, dirs):
    found = _slot_clips(folder, files)
    if found:
        return "lowres", found
    found = _upscale_clips(folder, dirs)
    if found:
        return "upscale", found
    return None, {}


SKIP_DIRS = ("frames",)
LIST_DEPTH = 4


def list_chains(output_dir, depth=LIST_DEPTH):
    """Every chain under ComfyUI's output folder, for the panel's picker.

    [{"path": folder under output/ with forward slashes, "kind": lowres or
    upscale, "clips": clips 1..n}], sorted by path. Looks LIST_DEPTH
    folders deep and does not go inside an upscale's clip folders.
    """
    out = []
    root = os.path.realpath(output_dir)
    for here, dirs, files in os.walk(root):
        rel = os.path.relpath(here, root)
        level = 0 if rel == "." else rel.count(os.sep) + 1
        if rel != ".":
            kind, found = _kind_from_names(here, files, dirs)
            n = chain_length(found)
            if kind and n:
                out.append({"path": rel.replace(os.sep, "/"), "kind": kind,
                            "clips": n})
        dirs[:] = sorted(d for d in dirs
                         if d not in SKIP_DIRS and not CLIP_DIR.match(d))
        if level >= depth:
            dirs[:] = []
    return sorted(out, key=lambda c: c["path"].lower())


@functools.lru_cache(maxsize=1024)
def _frame_bytes(folder, inode, modified, interval):
    # The decoder writes each PNG under a temporary name and renames it,
    # which changes the folder's date, so a new frame clears this. Another
    # program could change a file without that, so 30 seconds is the limit.
    with os.scandir(folder) as entries:
        return sum(e.stat().st_size for e in entries if e.is_file())


def frames_bytes(root):
    """Disk used by the PNG frames of every clip in an upscale folder."""
    total = 0
    if not os.path.isdir(root):
        return 0
    interval = int(time.monotonic() // 30)
    for name in os.listdir(root):
        if not CLIP_DIR.match(name):
            continue
        frames = os.path.join(root, name, "frames")
        try:
            st = os.stat(frames)
            total += _frame_bytes(frames, st.st_ino, st.st_mtime_ns, interval)
        except (FileNotFoundError, NotADirectoryError):
            continue  # frames may go away during a poll
    return total


def _upscale_clips(folder, names):
    found = {}
    for name in names:
        m = CLIP_DIR.match(name)
        if not m or int(m.group(1)) < 1:
            continue
        index = int(m.group(1))
        latent = clip_latent(folder, index)
        manifest = read_json(os.path.join(folder, name, "manifest.json"))
        if not manifest.get("latent_done") or stamp(latent) is None:
            continue
        separate = (manifest.get("settings") or {}).get("joins") == SEPARATE
        if index > 1 and not separate and (
                not manifest.get("blended")
                or manifest.get("previous")
                != stamp(clip_latent(folder, index - 1))):
            continue
        found[index] = latent
    return found


def _slot_clips(folder, names):
    found = {}
    for name in names:
        m = SLOT.search(name)
        if not m:
            continue
        index = int(m.group(1))
        if index < 1:
            continue
        path = os.path.join(folder, name)
        if index not in found or \
                os.path.getmtime(path) > os.path.getmtime(found[index]):
            found[index] = path
    return found


def chain_length(found):
    """Clips 1..n with no gap. Clips after a gap are not part of the chain."""
    n = 0
    while n + 1 in found:
        n += 1
    return n


def upscale_folder_name(rel_chain_folder):
    """Folder name for a chain's upscale, from its path under output/."""
    name = re.sub(r"[\\/:]+", "_", (rel_chain_folder or "").strip("\\/ "))
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    return name or "chain"


def clip_dir(root, index):
    return os.path.join(root, "clip_%05d" % int(index))


def clip_latent(root, index):
    return os.path.join(clip_dir(root, index), "latent.safetensors")


def clip_video(root, index, ext=None, manifest=None):
    """A clip's own video file. Without ext, the one its manifest names
    (clip_00001.mov for ProRes), or the .mp4 when there is none yet."""
    if ext is None:
        if manifest is None:
            manifest = read_json(os.path.join(clip_dir(root, index),
                                              "manifest.json"))
        named = manifest.get("file")
        if named:
            return os.path.join(clip_dir(root, index), named)
        ext = "mp4"
    return os.path.join(clip_dir(root, index),
                        "clip_%05d.%s" % (int(index), ext))


# the name every caller used before ProRes, kept so they all still work
clip_mp4 = clip_video


def stamp(path):
    """Identity of a file on disk, or None if it is not there."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return "%d:%d" % (st.st_size, st.st_mtime_ns)


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


def write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, sort_keys=True)
    os.replace(tmp, path)


# ===========================================================================
# the chain timeline
# ===========================================================================

HEADER_LIMIT = 100 * 1024 * 1024


def latent_video_steps(path):
    """Latent steps in a saved clip's video stream.

    Read from the safetensors header alone, so a long chain is measured
    without loading any clip.
    """
    return latent_video_shape(path)[0]


def _header(path):
    """A safetensors file's header: tensor shapes and its metadata."""
    with open(path, "rb") as handle:
        raw = handle.read(8)
        if len(raw) != 8:
            raise ValueError("%s is not a safetensors file" % path)
        size = struct.unpack("<Q", raw)[0]
        if size > HEADER_LIMIT:
            raise ValueError("%s is not a safetensors file" % path)
        return json.loads(handle.read(size).decode("utf-8"))


def latent_video_shape(path):
    """(steps, height, width) of a saved clip's video latent, from its
    header alone. Height and width are in latent cells (16 px each)."""
    header = _header(path)
    shape = (header.get("video") or {}).get("shape")
    if not shape or len(shape) not in (4, 5):
        raise ValueError("%s has no video stream" % path)
    return int(shape[-3]), int(shape[-2]), int(shape[-1])


_DTYPES = {"F32": np.float32, "F16": np.float16, "BF16": "bf16"}


def latent_first_step(path):
    """Frame 0 of a saved clip's video latent, [channels, H, W] float32.

    Read straight from the file, only the bytes for that one latent step,
    so even a large upscaled clip costs a few hundred KB. No torch.
    """
    with open(path, "rb") as handle:
        size = struct.unpack("<Q", handle.read(8))[0]
        if size > HEADER_LIMIT:
            raise ValueError("%s is not a safetensors file" % path)
        info = (json.loads(handle.read(size).decode("utf-8"))
                .get("video") or {})
        shape, dtype = info.get("shape"), _DTYPES.get(info.get("dtype"))
        if not shape or len(shape) not in (4, 5) or dtype is None:
            raise ValueError("%s: no readable video stream" % path)
        c, t, h, w = (int(x) for x in shape[-4:])
        item = 4 if dtype is np.float32 else 2
        plane = h * w * item
        start = 8 + size + int(info["data_offsets"][0])
        out = np.empty((c, h, w), dtype=np.float32)
        for k in range(c):
            # channel k's frame 0 starts k whole channels in
            handle.seek(start + k * t * plane)
            raw = handle.read(plane)
            if len(raw) != plane:
                raise ValueError("%s is cut short" % path)
            if dtype == "bf16":
                bits = np.frombuffer(raw, dtype="<u2").astype(np.uint32) << 16
                out[k] = bits.view(np.float32).reshape(h, w)
            else:
                out[k] = np.frombuffer(raw, dtype=np.dtype(dtype).newbyteorder(
                    "<")).astype(np.float32).reshape(h, w)
    return out


def preview_rgb(step, factors, bias):
    """A latent step as rough RGB, the way ComfyUI's live sampler preview
    does it: a fixed table mixes the channels into red, green and blue.
    Returns uint8 [H, W, 3]."""
    table = np.asarray(factors, dtype=np.float32)            # [C, 3]
    rgb = np.einsum("chw,cr->hwr", step[:table.shape[0]], table)
    rgb += np.asarray(bias, dtype=np.float32)[None, None, :]
    return (((rgb + 1.0) / 2.0).clip(0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)


PIN_LENGTHS_INT = (5, 22, 39, 56)
# Geiru drop_last, in frames: off or one whole 1, 4, 4, 4, 4 cycle
GEIRU_DROPS_INT = (0, 17)


# Labels a clip's file carries that an upscale copies into its own latent,
# so a second pass reads them too.
CARRIED_LABELS = ("pin_frames", "prompt", "geiru_drop", "conditioning",
                  "loras", "loras_text", "loras_problem", "upscale_guard")


def latent_labels(path):
    """The text labels stored in a saved clip's file header."""
    return dict(_header(path).get("__metadata__") or {})


def latent_prompt(path):
    """The prompt Save Latent recorded for a clip, or None."""
    return latent_labels(path).get("prompt")


def _label_int(path, name):
    value = latent_labels(path).get(name)
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def latent_pin(path):
    """The pin length Save Latent recorded in a low-res clip's file, or
    None when it was saved without one (trim_frames not wired, or saved
    before the pack recorded it)."""
    return _label_int(path, "pin_frames")


def latent_drop(path):
    """The Geiru drop Save Latent recorded in a clip's file (0 or 17), or
    None when it was saved without one (geiru_drop not wired, or made
    with another pack). An upscale carries it into its own latents."""
    return _label_int(path, "geiru_drop")


def chain_pin(kind, found, n):
    """(pin frames, problem) for a chain, read from the chain itself.

    low-res     each clip from 2 on records the pin of the join into it
                (clip 1 records 0, having no join)
    upscale     each clip's saved settings hold the pin its pass used
    Clips saved before the pin was recorded are skipped: every join has
    to use the same pin, so the clips that do record it speak for the
    chain. (None, None) when no clip records it, so the panel's Pin
    setting decides; (None, problem) when recorded values disagree or are
    not a pin length. A chain of one clip has no join and needs no pin.
    """
    if n < 2:
        return None, None
    values = []
    for index in range(1 if kind == "upscale" else 2, n + 1):
        try:
            if kind == "upscale":
                manifest = read_json(os.path.join(
                    os.path.dirname(found[index]), "manifest.json"))
                value = (manifest.get("settings") or {}).get("pin_length")
            else:
                value = latent_pin(found[index])
        except (OSError, ValueError):
            value = None
        values.append(value)
        if kind != "upscale" and value is not None and int(value) == 0:
            return None, ("clip %d records no pin: it was made without "
                          "context, so it does not continue clip %d. Remake "
                          "it from clip %d, or start a new chain there."
                          % (index, index - 1, index - 1))
    known = sorted({int(v) for v in values if v is not None})
    if len(known) > 1:
        return None, ("the chain mixes pin lengths (%s). Every join of a "
                      "chain needs the same Motion Context context_length."
                      % ", ".join(str(v) for v in known))
    if known and known[0] not in PIN_LENGTHS_INT:
        return None, ("the chain records a %d frame pin, which is not a "
                      "Motion Context context_length." % known[0])
    if known:
        return known[0], None
    return None, None


def unchained_clips(kind, found, n):
    """Clips from 2 on that record a pin of 0: made on their own, not
    carried on from the clip before them. Such a folder can only be
    upscaled with Joins set to separate."""
    if kind != "lowres":
        return []
    out = []
    for index in range(2, n + 1):
        try:
            value = latent_pin(found[index])
        except (OSError, ValueError):
            value = None
        if value is not None and int(value) == 0:
            out.append(index)
    return out


def chain_drop(found, n):
    """(Geiru drop frames, problem) for a chain, read from the chain itself.

    Each clip from 2 on records the drop of the join into it, in its file
    (Save Latent's geiru_drop input; an upscale carries it into its own
    latents, so a second pass reads it the same way). Clip 1 has no join,
    so it is not read once there is a clip 2. Clips saved without it are
    skipped, the way pins are. (None, None) when no clip records it, so
    the panel's Geiru drop setting decides; (None, problem) when recorded
    values disagree or are not 0 or 17.

    A chain of one clip has no join yet, but its clip records the switch
    all the same, and every clip of a chain uses the same one. So it is
    read from clip 1: that places clip 1's movie cut where clip 2 will
    need it, while the chain is still being made.
    """
    if n < 1:
        return None, None
    if n == 1:
        try:
            value = latent_drop(found[1])
        except (OSError, ValueError):
            value = None
        if value is not None and int(value) not in GEIRU_DROPS_INT:
            return None, ("clip 1 records a Geiru drop of %d frames; it can "
                          "only be off or 17." % int(value))
        return (None if value is None else int(value)), None
    values = []
    for index in range(2, n + 1):
        try:
            values.append(latent_drop(found[index]))
        except (OSError, ValueError):
            values.append(None)
    known = sorted({int(v) for v in values if v is not None})
    if len(known) > 1:
        on = [i for i, v in enumerate(values, start=2) if v]
        off = [i for i, v in enumerate(values, start=2)
               if v is not None and not v]
        return None, (
            "the chain mixes Geiru drop on and off: %s made with it on, %s "
            "with it off. Each clip's setting decides where it carries on "
            "from the clip before, so the joins would not line up. Keep "
            "Geiru drop on for every clip of a chain, the last one "
            "included; the upscaled movie keeps the last clip's ending "
            "anyway. Remake %s with it on."
            % (_clip_list(on), _clip_list(off), _clip_list(off)))
    if known and known[0] not in GEIRU_DROPS_INT:
        return None, ("the chain records a Geiru drop of %d frames; it can "
                      "only be off or 17." % known[0])
    if known:
        return known[0], None
    return None, None


def _clip_list(numbers):
    """"clip 3", "clips 2 and 4", "clips 2, 3 and 5"."""
    numbers = [str(n) for n in numbers]
    if len(numbers) == 1:
        return "clip " + numbers[0]
    return "clips %s and %s" % (", ".join(numbers[:-1]), numbers[-1])


def timeline_start(earlier_steps, overlap_steps, drop_steps=0):
    """Timeline step where a clip starts, from the lengths of the clips
    before it.

    Each clip starts `overlap_steps` before the one ahead of it ends, so
    clips of any length line up: the first overlap_steps of this clip sit
    at the same timeline steps as the last overlap_steps of the previous
    one. With Geiru's drop_last the held steps sit `drop_steps` before the
    previous clip's end, and the steps after them are thrown away.
    """
    start = 0
    drop = int(drop_steps)
    for k, steps in enumerate(earlier_steps):
        if int(overlap_steps) * 2 + drop >= int(steps):
            raise ValueError(
                "clip %d has %d latent steps, too short for a %d step "
                "overlap" % (k + 1, int(steps), int(overlap_steps) + drop))
        start += int(steps) - int(overlap_steps) - drop
    return start


# ===========================================================================
# fingerprints
# ===========================================================================

def fingerprint(value, head=None):
    """A short id for a value, stable from one run to the next.

    Tensors and arrays count by shape and content (only the first `head`
    values each when head is set). Dicts, lists and plain values count by
    content. Functions and classes count by name. Any other object counts
    by its type only, never by its address in memory, which changes every
    run.
    """
    digest = hashlib.sha1()
    _feed(digest, value, head)
    return digest.hexdigest()


def _feed(digest, value, head):
    if value is None or isinstance(value, (bool, int, float, str, bytes)):
        digest.update(("%s:%r;" % (type(value).__name__, value)).encode())
        return
    if isinstance(value, dict):
        digest.update(b"{")
        for key in sorted(value, key=repr):
            _feed(digest, key, head)
            _feed(digest, value[key], head)
        digest.update(b"}")
        return
    if isinstance(value, (list, tuple)):
        digest.update(b"[")
        for item in value:
            _feed(digest, item, head)
        digest.update(b"]")
        return
    inner = getattr(value, "tensors", None)
    if isinstance(inner, (list, tuple)):
        _feed(digest, list(inner), head)
        return
    data = _array_bytes(value, head)
    if data is not None:
        digest.update(("array%s;" % (tuple(value.shape),)).encode())
        digest.update(data)
        return
    name = getattr(value, "__qualname__", None)
    if callable(value) and isinstance(name, str):
        digest.update(("fn:%s.%s;" % (getattr(value, "__module__", ""),
                                      name)).encode())
        return
    digest.update(("obj:%s.%s;" % (type(value).__module__,
                                   type(value).__qualname__)).encode())


def _array_bytes(value, head):
    if not (hasattr(value, "shape") and hasattr(value, "dtype")):
        return None
    try:
        x = value
        if hasattr(x, "detach"):
            x = x.detach()
        if head is not None:
            x = x.reshape(-1)[:int(head)]
        if hasattr(x, "float"):
            x = x.float()
        if hasattr(x, "cpu"):
            x = x.cpu()
        if hasattr(x, "numpy"):
            x = x.numpy()
        return np.ascontiguousarray(np.asarray(x)).tobytes()
    except Exception:
        return ("unreadable %s" % (value.dtype,)).encode()


# ===========================================================================
# clip state
# ===========================================================================

def latent_valid(manifest, settings, source, previous):
    """True when the saved upscale still matches what would be made now.

    `previous` is the stamp of the previous clip's upscaled latent, or None
    when there is none. If the previous clip was redone, its stamp changed,
    so this clip's blended head is stale and has to be redone too.
    """
    return bool(manifest.get("latent_done")
                and manifest.get("settings") == settings
                and manifest.get("source") == source
                and manifest.get("previous") == previous)


def mp4_valid(manifest, mp4_key, mp4_path):
    return bool(manifest.get("mp4_done")
                and manifest.get("mp4_key") == mp4_key
                and os.path.isfile(mp4_path))


def join_problems(manifests, stamps, separate=False):
    """Why the chain cannot be joined yet, as clip numbers per reason.

    manifests[k] and stamps[k] are clip k+1's manifest and latent stamp.
    Separate clips are not joined to each other, so only the missing ones
    count.
    """
    missing, unblended = [], []
    for k, m in enumerate(manifests):
        index = k + 1
        if not m.get("latent_done") or not m.get("mp4_done") \
                or stamps[k] is None:
            missing.append(index)
        elif index > 1 and not separate and (not m.get("blended")
                            or m.get("previous") != stamps[k - 1]):
            unblended.append(index)
    return missing, unblended


# ===========================================================================
# the joined movie
# ===========================================================================

def picture_spans(frame_counts, overlap, drop=0):
    """(first, end) frames each clip contributes to the movie.

    drop is Geiru Context's drop_last: every clip but the last also loses
    its last `drop` frames, which the next clip never continued from."""
    spans = []
    last = len(frame_counts) - 1
    drop = int(drop)
    for k, frames in enumerate(frame_counts):
        if overlap * 2 + drop >= frames:
            raise ValueError("a %d frame clip is too short for a %d frame "
                             "overlap" % (frames, overlap + drop))
        spans.append((0, frames - overlap - drop if k < last else frames))
    return spans


def samples_for(frames, rate, fps=FPS):
    return int(round(frames / float(fps) * rate))


def fit_length(wave, n):
    """Cut or zero-pad (channels, samples) to exactly n samples."""
    have = int(wave.shape[1])
    if have >= n:
        return wave[:, :n]
    pad = np.zeros((wave.shape[0], n - have), dtype=wave.dtype)
    return np.concatenate([wave, pad], axis=1)


def chain_soundtrack(waves, frame_counts, overlap, rate, fade_ms=FADE_MS,
                     drop=0):
    """One soundtrack for the joined movie, cut where the chain was made to
    continue.

    waves[k] is clip k+1's own sound, (channels, samples), already exactly
    frame_counts[k] / FPS long. Every clip after the first loses its first
    `overlap` frames of sound; the previous clip's last fade_ms fade into
    this clip's sound at the same moment. With Geiru's drop_last, every
    clip but the last first loses its last `drop` frames of sound, the
    stretch the next clip never continued from. Returns (channels,
    samples) as long as the picture.
    """
    if len(waves) != len(frame_counts) or not waves:
        raise ValueError("one sound per clip")
    cut = samples_for(overlap, rate)
    tail = samples_for(int(drop), rate)
    fade = max(1, int(round(fade_ms * rate / 1000.0)))
    if fade > cut:
        raise ValueError("fade longer than the overlap")
    t = (np.arange(fade, dtype=np.float32) + 0.5) / fade
    rise = (0.5 - 0.5 * np.cos(np.pi * t)).astype(np.float32)
    pieces = []
    current = np.array(waves[0], dtype=np.float32, copy=True)
    for k in range(1, len(waves)):
        incoming = np.asarray(waves[k], dtype=np.float32)
        if tail:
            current = current[:, :max(0, current.shape[1] - tail)]
        if current.shape[0] != incoming.shape[0]:
            raise ValueError("clips have different channel counts")
        if current.shape[1] < fade:
            raise ValueError("clip %d sound is shorter than the fade" % k)
        # the moment current ends is `cut` samples into the incoming clip
        same = incoming[:, cut - fade:cut]
        current[:, -fade:] = (current[:, -fade:] * (1.0 - rise)[None, :]
                              + same * rise[None, :])
        pieces.append(current)
        current = np.array(incoming[:, cut:], dtype=np.float32, copy=True)
    pieces.append(current)
    total = sum(e - s for s, e in picture_spans(frame_counts, overlap,
                                                 drop))
    return fit_length(np.concatenate(pieces, axis=1),
                      samples_for(total, rate))


def separate_soundtrack(waves, frame_counts, rate):
    """One soundtrack for separate clips put end to end: each clip's own
    sound, cut or padded to its picture, with no fade between them."""
    if len(waves) != len(frame_counts) or not waves:
        raise ValueError("one sound per clip")
    pieces, done = [], 0
    for wave, frames in zip(waves, frame_counts):
        end = samples_for(done + int(frames), rate)
        pieces.append(fit_length(np.asarray(wave, dtype=np.float32),
                                 end - samples_for(done, rate)))
        done += int(frames)
    return np.concatenate(pieces, axis=1)


def stereo(wave):
    """(channels, samples) as exactly two channels."""
    if wave.shape[0] == 1:
        return np.concatenate([wave, wave], axis=0)
    return wave[:2]
