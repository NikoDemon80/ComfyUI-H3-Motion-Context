"""Pictures, video, sound and RefMods for Nexus, from the input folder.

Ported from H3 Oasis's ref_media.py. The browser uploads to ComfyUI's
input folder and the panel keeps the returned name; this turns names into
what ComfyUI's H3 nodes take.

Reference video is decoded here rather than with LoadVideo:
  - only the frames the clip can use are read, the largest 17k+5 run at
    or below the clip's length, so a long video does not fill the RAM,
  - frames are picked at 24 fps by their time stamps. ComfyUI's Reference
    to Video node treats whatever it gets as 24 fps, so a 30 fps file fed
    straight in plays 25% slow,
  - the video's own sound comes out of the same file, already paired with
    it, so a video and its soundtrack cannot get out of step.

RefMods come from Luisacaotica's ComfyUI-MiniMaxH3Mod, when it is
installed, and are run through its own two nodes (Load H3 RefMods, Apply
H3 RefMod), so Nexus never reads a RefMod file itself.

torch, av and numpy are imported inside the functions that need them.
"""

import itertools
import logging
import os

from . import nexus_registry as reg
from . import nexus_video
from .nexus_bridge import call_node, has_node, node_class
from .safe_paths import open_media

log = logging.getLogger("h3_motion_context")

REF_FPS = 24.0
MIN_REF_FRAMES = 5
VIDEO_EXTS = (".mp4", ".webm", ".mkv", ".mov", ".m4v", ".avi", ".gif")


def input_path(name):
    """A name from the panel as a real file in the input folder, or None.
    Anything that would lead outside the input folder is refused."""
    import folder_paths
    fn = (name or "").strip().replace("\\", "/").lstrip("/")
    if not fn:
        return None
    root = os.path.realpath(folder_paths.get_input_directory())
    p = os.path.realpath(os.path.join(root, fn))
    if p != root and not p.startswith(root + os.sep):
        return None
    return p if os.path.isfile(p) else None


def stamp(name):
    """Size and nanosecond mtime of an input file, for cache keys: a picture
    replaced under the same name must not reuse the old encoding."""
    p = input_path(name)
    if not p:
        return None
    st = os.stat(p)
    return [st.st_size, st.st_mtime_ns]


def legal_ref_length(available, cap):
    """Largest 17k+5 run at or below both counts, 0 when there is none."""
    n = min(int(available), int(cap))
    if n < MIN_REF_FRAMES:
        return 0
    while n % 17 != 5:
        n -= 1
    return max(0, n)


def load_image(name):
    if not (name or "").strip():
        return None
    if not input_path(name):
        raise FileNotFoundError("[Nexus] Picture not found in the input "
                                "folder: %s" % name)
    img, _mask = call_node("LoadImage", image=name.strip())
    return img


def slots_reached(t, filled, target, fps=REF_FPS):
    """How many 24 fps slots are filled once a source frame at t seconds
    (counted from the video's first frame) is on screen: every slot whose
    time it has reached, with half a slot of slack. The slack matters:
    containers like MKV and WebM round time stamps to the millisecond, so a
    24 fps frame lands a hair before its slot and was skipped, and the
    frame after it filled two slots."""
    while filled < target and t + 0.5 / fps >= filled / fps:
        filled += 1
    return filled


def frames_near(container, vs, first):
    """(time of the video's first frame, its frames from the last keyframe
    before slot `first` on), so a part far into a long video is reached
    without decoding what comes before it."""
    frames = container.decode(vs)
    head = next(frames, None)
    if head is None or head.pts is None or not vs.time_base:
        raise ValueError("[Nexus] The video track has no time stamps.")
    start = float(head.pts * vs.time_base)
    want = start + (first - 0.5) / REF_FPS - 0.001
    container.seek(int(want / vs.time_base), stream=vs)
    frames = container.decode(vs)
    near = next(frames, None)
    if near is None or near.pts is None or float(near.pts * vs.time_base) > want:
        # some files land after the place asked for: read from the start
        container.seek(head.pts, stream=vs)
        return start, container.decode(vs)
    return start, itertools.chain([near], frames)


def read_frames(container, vs, target, first=0):
    """Up to `target` frames at 24 fps, as one uint8 array [N, H, W, 3]
    filled in place (no list of frames, no stacked copy). Frames are picked
    by their time stamps (slots_reached); a frame of another size is
    scaled to the first frame's. first: the slot to begin at. Slots are
    counted from the video's start, so a slot is the same frame whatever
    `first` is."""
    import numpy as np
    out, i, tb, start = None, 0, vs.time_base, None
    frames = container.decode(vs)
    if first:
        start, frames = frames_near(container, vs, first)
    for frame in frames:
        if i >= target:
            break
        t = float(frame.pts * tb) if (frame.pts is not None and tb) \
            else i / REF_FPS
        if start is None:
            start = t
        reach = slots_reached(t - start, first + i, first + target) - first
        if reach <= i:
            continue
        if out is None:
            out = np.empty((target, frame.height, frame.width, 3), np.uint8)
        if (frame.height, frame.width) != out.shape[1:3]:
            frame = frame.reformat(width=out.shape[2], height=out.shape[1])
        out[i:reach] = frame.to_ndarray(format="rgb24")
        i = reach
    if out is None:
        return np.empty((0, 1, 1, 3), np.uint8)
    return out[:i]


def decode_video(name, cap_frames, want_audio=True, first=None):
    """(IMAGE [N,H,W,3] at 24 fps, AUDIO dict or None). first: read exactly
    cap_frames from this 24 fps frame on (nexus_video.place worked both out)."""
    import av
    import numpy as np
    import torch

    path = input_path(name)
    if not path:
        raise FileNotFoundError("[Nexus] Reference video not found in the "
                                "input folder: %s" % name)
    with open_media(path) as container:
        vs = next((s for s in container.streams if s.type == "video"), None)
        if vs is None:
            raise ValueError("[Nexus] %s has no video in it."
                             % os.path.basename(path))
        src_fps = float(vs.average_rate) if vs.average_rate else (
            float(vs.base_rate) if vs.base_rate else REF_FPS)
        seconds = 0.0
        if container.duration:
            seconds = float(container.duration) / 1_000_000.0
        elif vs.frames and src_fps:
            seconds = vs.frames / src_fps
        est = int(seconds * REF_FPS) if seconds else int(
            (vs.frames or 0) * REF_FPS / (src_fps or REF_FPS))
        target = legal_ref_length(max(est, MIN_REF_FRAMES), cap_frames) \
            if first is None else cap_frames
        if target < MIN_REF_FRAMES:
            raise ValueError(
                "[Nexus] %s is %.2fs, under the %d frames a reference video "
                "needs." % (os.path.basename(path), seconds, MIN_REF_FRAMES))
        frames = read_frames(container, vs, target, first or 0)
        if len(frames) < target:
            snapped = legal_ref_length(len(frames), cap_frames)
            if snapped < MIN_REF_FRAMES:
                raise ValueError("[Nexus] %s gave only %d frames."
                                 % (os.path.basename(path), len(frames)))
            frames = frames[:snapped]
    # one float copy, divided in place: the 8-bit frames and the float
    # tensor are the only two copies held at once
    images = torch.from_numpy(frames).float().div_(255.0)
    log.info("[Nexus] Reference video %s: %d frames (source %.3f fps)",
             os.path.basename(path), images.shape[0], src_fps)
    audio = decode_audio(name, seconds=images.shape[0] / REF_FPS) \
        if want_audio else None
    return images, audio


def decode_audio(name, seconds=None):
    """A file's sound as ComfyUI's AUDIO dict, or None when it has none."""
    import av
    import numpy as np
    import torch

    path = input_path(name)
    if not path:
        raise FileNotFoundError("[Nexus] Sound file not found in the input "
                                "folder: %s" % name)
    with open_media(path) as container:
        a = next((s for s in container.streams if s.type == "audio"), None)
        if a is None:
            return None
        rate = int(a.codec_context.sample_rate or 0)
        if not rate:
            return None
        resampler = av.AudioResampler(format="fltp", layout="stereo",
                                      rate=rate)
        chunks, got = [], 0
        want = int(seconds * rate) if seconds else None
        for frame in container.decode(a):
            for out in (resampler.resample(frame) or []):
                arr = out.to_ndarray()
                chunks.append(arr)
                got += arr.shape[-1]
            if want is not None and got >= want:
                break
        for out in (resampler.resample(None) or []):
            chunks.append(out.to_ndarray())
    if not chunks:
        return None
    wave = np.concatenate(chunks, axis=-1)
    if want is not None and wave.shape[-1] > want:
        wave = wave[..., :want]
    return {"waveform": torch.from_numpy(
        np.ascontiguousarray(wave)).float().unsqueeze(0), "sample_rate": rate}


_HEARD = {}     # (path, size, time) -> whether the file has sound


def has_sound(name):
    """Whether an input file has any sound in it. False when it's gone."""
    path = input_path(name)
    if not path:
        return False
    key = (path, *stamp(name))
    if key not in _HEARD:
        if len(_HEARD) > 500:
            _HEARD.clear()
        try:
            with open_media(path) as c:
                _HEARD[key] = any(s.type == "audio" and s.codec_context.sample_rate
                                  for s in c.streams)
        except (OSError, ValueError):
            return False
    return _HEARD[key]


def video_sounds(videos):
    """The number H3 gives each reference video's own sound, 0 for a video
    without one. H3 counts these before the sound files: with one video that
    is heard, your first sound file is <Audio 2>. videos: the ones that are
    on, in order."""
    out, n = [], 0
    for v in videos:
        heard = v.get("use_audio") is not False and has_sound(v["name"])
        n += heard
        out.append(n if heard else 0)
    return out


def soundtracks(refs):
    """How many <Audio N> numbers clean_refs()'s videos take."""
    return max(video_sounds(refs["ref_videos"]), default=0)


def _name(item):
    if isinstance(item, dict):
        return (item.get("name") or "").strip()
    return str(item or "").strip()


def clean_refs(st):
    """The panel's reference lists, tidied and cut to the node's limits.
    References switched off in the panel are left out, so the ones that
    are on are numbered 1, 2, 3 in the order the panel shows them."""
    lim = reg.REF_LIMITS
    out = {}
    for key, kind in (("ref_images", "images"), ("ref_videos", "videos"),
                      ("ref_audios", "audios")):
        items = []
        for item in (st.get(key) or []):
            n = _name(item)
            if not n or (isinstance(item, dict) and item.get("enabled") is False):
                continue
            entry = {"name": n}
            if key == "ref_videos":
                entry["use_audio"] = not (isinstance(item, dict)
                                          and item.get("use_audio") is False)
            items.append(entry)
        out[key] = items[:lim[kind]]
    # the video track comes after them (nexus_video.prepare checks for room)
    track = nexus_video.clean(st)
    if track:
        out["ref_videos"].append(track)
    size = st.get("ref_image_size") or "match"
    out["ref_image_size"] = size if size in reg.REF_SIZES else "match"
    lo, hi, px = reg.REF_PX
    try:
        px = int(st.get("ref_image_px") or px)
    except (TypeError, ValueError, OverflowError):
        pass
    out["ref_image_px"] = min(hi, max(lo, int(px / 32 + 0.5) * 32))
    return out


def shrunk_size(w, h, px):
    """(width, height) of a picture brought down to a short side of px, in
    steps of 32 and with its shape kept. None when it is no bigger."""
    if min(w, h) <= px:
        return None
    scale = px / min(w, h)
    return tuple(max(32, round(v * scale / 32) * 32) for v in (w, h))


def shrink(image, px):
    """One picture [1, H, W, C] at most px on its short side, scaled the
    way ComfyUI's H3 node scales references. Never enlarged."""
    size = shrunk_size(image.shape[2], image.shape[1], px)
    if size is None:
        return image
    import comfy.utils
    return comfy.utils.common_upscale(image[..., :3].movedim(-1, 1), size[0], size[1],
                                      "lanczos", "disabled").movedim(1, -1)


def load_reference_set(refs, cap_frames):
    """Reference names to the inputs of ComfyUI's Reference to Video node.
    Each video adds one entry to both the video list and its soundtrack
    list (None when silent or muted), so the two always line up."""
    images = [load_image(i["name"]) for i in refs.get("ref_images") or []]
    size = refs.get("ref_image_size", "match")
    if size == "size":
        # the node only knows match and max: it gets pictures that are
        # already small enough, and max leaves them as they are
        images = [shrink(im, refs["ref_image_px"]) for im in images]
        size = "max"
    videos, tracks = [], []
    for item in refs.get("ref_videos") or []:
        frames, audio = decode_video(item["name"], item.get("count", cap_frames),
                                     want_audio=item.get("use_audio", True),
                                     first=item.get("first"))
        videos.append(frames)
        tracks.append(audio if item.get("use_audio", True) else None)
    audios = []
    for item in refs.get("ref_audios") or []:
        a = decode_audio(item["name"])
        if a is None:
            raise ValueError("[Nexus] %s has no sound in it." % item["name"])
        audios.append(a)
    return {"ref_images": images, "ref_videos": videos,
            "ref_video_audios": tracks, "ref_audios": audios,
            "ref_image_size": size}


# ---------------------------------------------------------------------------
# RefMods
# ---------------------------------------------------------------------------

def refmods_installed():
    return has_node(reg.REFMOD_LOADER) and has_node(reg.REFMOD_APPLY)


def refmod_stamp(name):
    """The loader's cache token for one panel name, or None if unavailable.

    MiniMaxH3Mod's IS_CHANGED handles its own search order, legacy JSON
    sidecars and missing files without loading the weights.
    """
    if not name:
        return None
    try:
        return node_class(reg.REFMOD_LOADER).IS_CHANGED(mod_1=name)
    except (ImportError, AttributeError, RuntimeError, TypeError, ValueError, OSError):
        return None


def refmod_names():
    """RefMod files the pack can see, or [] when it is not installed."""
    if not refmods_installed():
        return []
    try:
        decl = node_class(reg.REFMOD_LOADER).INPUT_TYPES()["required"]["mod_1"]
        names = list(decl[0]) if isinstance(decl[0], (list, tuple)) else \
            list((decl[1] or {}).get("options") or [])
    except Exception as e:
        log.warning("[Nexus] Could not list RefMods: %r", e)
        return []
    return [n for n in names if n and n != "(none)"]


def clean_refmods(rows):
    """Panel rows to [{"name", "strength", "copies"}], blanks and zero
    strengths left out, at most the pack's eight slots."""
    out = []
    for r in rows or []:
        if not isinstance(r, dict) or r.get("enabled") is False:
            continue
        name = (r.get("name") or "").strip()
        if not name or name == "(none)":
            continue
        try:
            strength = min(1.0, max(0.0, float(r.get("strength", 1.0))))
        except (TypeError, ValueError):
            strength = 1.0
        try:
            copies = min(reg.REFMOD_COPIES_MAX, max(1, int(r.get("copies", 1))))
        except (TypeError, ValueError):
            copies = 1
        if strength > 0.0:
            out.append({"name": name, "strength": strength, "copies": copies})
    return out[:reg.REFMOD_SLOTS]


def loader_kwargs(rows):
    """The Load H3 RefMods inputs for these rows; unused slots stay at the
    node's own defaults."""
    kw = {}
    for i, r in enumerate(rows, start=1):
        kw["mod_%d" % i] = r["name"]
        kw["strength_%d" % i] = r["strength"]
        kw["copies_%d" % i] = r["copies"]
    return kw


def apply_refmods(conditioning, rows):
    """The conditioning with the RefMods appended, through the pack's own
    nodes. No rows: the conditioning unchanged."""
    if not rows:
        return conditioning
    if not refmods_installed():
        raise RuntimeError("[Nexus] RefMods are picked, but the MiniMax H3 "
                           "RefMod pack (ComfyUI-MiniMaxH3Mod) is not "
                           "installed.")
    mods = call_node(reg.REFMOD_LOADER, **loader_kwargs(rows))[0]
    out = call_node(reg.REFMOD_APPLY, conditioning=conditioning, mods=mods)[0]
    log.info("[Nexus] RefMods: %s", ", ".join(
        "%s %.2f%s" % (r["name"], r["strength"],
                       " x%d" % r["copies"] if r["copies"] > 1 else "")
        for r in rows))
    return out
