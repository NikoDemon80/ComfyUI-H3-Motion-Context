"""Upload a clip to the scene bar: a video of your own becomes a clip of the
chain, so the next clip continues from it like from one Nexus made.

plan()   what an uploaded file will become: how many frames, and whether
         there is more of it than one clip holds (the panel then lets you
         pick which part) or less (the clip is made shorter).
frames() the picked part at 24 fps, scaled to cover the clip's size and
         cropped to it from the middle.
import_clip()  run by the Nexus node as a queued job (kind "import"): the
         part is encoded with the clip's video and audio VAEs and saved
         as the chain's clip N, latent and take, the way make_clip saves
         one it made. Its description is the clip's prompt, so Story and
         the enhancer know what happens in it.

A clip continues from the previous clip's latent, not its video, which is
why the upload is encoded and not only copied.
"""

import logging
import math
import os
import time

from . import nexus_registry as reg
from . import nexus_view as view
from .safe_paths import open_media

log = logging.getLogger(__name__)

FPS = reg.FPS
# the shortest upload that still makes a clip: one 17-frame cycle and the
# 5 it starts with
SHORTEST = reg.FRAME_OFFSET + reg.FRAME_STEP
# What the conditioning is made from when the clip has no description.
UNDESCRIBED = "A continuous shot."


def snap_down(frames):
    """The longest clip length (17k+5) that fits in `frames`, or 0."""
    n = int(frames)
    if n < SHORTEST:
        return 0
    return reg.FRAME_OFFSET + ((n - reg.FRAME_OFFSET) // reg.FRAME_STEP) * reg.FRAME_STEP


def _steps(frames):
    """Latent steps for `frames` pixel frames (nodes._steps_for_frames,
    without importing torch): the video VAE's steps cover 1, 4, 4, 4, 4
    frames in turn. None when no whole number of steps covers them."""
    k, covered = 0, 0
    while covered < int(frames):
        covered += (1, 4, 4, 4, 4)[k % 5]
        k += 1
    return k if covered == int(frames) else None


def plan(path, frames, hold=0):
    """What `path` becomes as a clip of `frames` frames (the Clip length).
    {"length", "seconds", "have", "have_seconds", "longer", "shorter",
     "width", "height", "has_audio", "fps"}. Raises ValueError when the
    file is too short to be a clip, or too short to be continued from."""
    info = view.probe(path)
    duration = float(info.get("duration_s") or 0.0)
    if duration <= 0 and info.get("frames") and info.get("fps"):
        duration = info["frames"] / float(info["fps"])
    have = int(math.floor(duration * FPS + 1e-6))
    want = reg.snap_frames(int(frames))
    length = want if have >= want else snap_down(have)
    if not length:
        raise ValueError("This video is %.2fs. A clip needs at least %d frames "
                         "(%.2fs)." % (duration, SHORTEST, SHORTEST / FPS))
    hold = int(hold or 0)
    if hold:
        held, total = _steps(hold), _steps(length)
        if held and total and held * 2 >= total:
            raise ValueError(
                "This video is %.2fs. The next clip holds its last %d frames, "
                "so it has to be longer than %.2fs." % (
                    duration, hold, 2 * hold / FPS))
    return {"length": length, "seconds": round(length / FPS, 3),
            "have": have, "have_seconds": round(duration, 3),
            "longer": have > length, "shorter": length < want,
            "wanted": want, "width": info["width"], "height": info["height"],
            "fps": info["fps"], "has_audio": bool(info["has_audio"]),
            "rate": rate_change(info["fps"])}


def rate_change(fps):
    """How a video's frame rate becomes 24: "same", "decimate" (frames are
    dropped by their time, as Load Video (VHS) does at a forced rate) or
    "interpolate" (in-between frames are drawn first, then picked)."""
    try:
        fps = float(fps or 0)
    except (TypeError, ValueError):
        fps = 0.0
    if fps <= 0 or abs(fps - FPS) < 0.5:
        return "same"
    return "decimate" if fps > FPS else "interpolate"


def clamp_start(start, plan_):
    """The picked start, kept inside the file."""
    spare = max(0.0, plan_["have_seconds"] - plan_["seconds"])
    try:
        s = float(start or 0.0)
    except (TypeError, ValueError):
        s = 0.0
    if not math.isfinite(s):
        s = 0.0
    return round(min(max(0.0, s), spare), 4)


def cover_size(src_w, src_h, width, height):
    """The size `src` is scaled to so it covers width x height, keeping its
    shape. Even numbers, never under the target."""
    scale = max(width / float(src_w), height / float(src_h))
    w = max(width, int(math.ceil(src_w * scale)))
    h = max(height, int(math.ceil(src_h * scale)))
    return w + (w & 1), h + (h & 1)


def _window(path, start, seconds, width, height):
    """[(t, frame)] for every frame of the video from a frame before
    `start` to a frame after `start + seconds`, t in seconds from `start`,
    each frame uint8 [height, width, 3] scaled to cover the size and
    cropped from the middle."""
    out = []
    with open_media(path) as container:
        vs = next((s for s in container.streams if s.type == "video"), None)
        if vs is None:
            raise ValueError("This file has no picture in it.")
        tb = vs.time_base
        if start > 0 and tb:
            container.seek(int(start / tb), stream=vs, backward=True,
                           any_frame=False)
        size = None
        before = None
        for frame in container.decode(vs):
            if frame.pts is None or not tb:
                continue
            t = float(frame.pts * tb) - start
            if t > seconds:
                if out:
                    out.append((t, _fit(frame, size, width, height)))
                break
            if size is None:
                size = cover_size(frame.width, frame.height, width, height)
            if t < 0:
                before = frame           # only the last one before start
                continue
            if before is not None and not out and t > 0:
                bt = float(before.pts * tb) - start
                out.append((bt, _fit(before, size, width, height)))
            before = None
            out.append((t, _fit(frame, size, width, height)))
    if not out:
        raise ValueError("Could not read a frame from this video.")
    return out


def _fit(frame, size, width, height):
    pic = frame.reformat(width=size[0], height=size[1], format="rgb24",
                         interpolation="LANCZOS")
    arr = pic.to_ndarray()
    y0, x0 = (size[1] - height) // 2, (size[0] - width) // 2
    return arr[y0:y0 + height, x0:x0 + width]


def doubled(timed, run):
    """The frames with one drawn between each pair, and their times:
    run(list of frames) -> 2N frames for N (frame_smooth.smooth's
    contract, the last frame shown twice)."""
    times = [t for t, _ in timed]
    made = list(run([f for _, f in timed]))
    out = []
    for k, t in enumerate(times):
        step = (times[k + 1] - t) if k + 1 < len(times) else \
            (t - times[k - 1] if k else 1.0 / FPS)
        out.append((t, made[2 * k]))
        out.append((t + step / 2.0, made[2 * k + 1]))
    return out


def pick(timed, count):
    """`count` frames at 24 fps from [(t, frame)]: each slot takes the
    frame shown at its time, the latest one that has started. A quarter
    slot of slack covers containers that round time stamps to the
    millisecond; half a slot would be a coin toss at 48 fps, whose
    in-between frames sit exactly half a slot late. Faster videos lose
    frames, slower ones repeat them."""
    import numpy as np
    first = timed[0][1]
    out = np.empty((count,) + first.shape, np.uint8)
    k = 0
    for i in range(count):
        at = i / FPS + 0.25 / FPS
        while k + 1 < len(timed) and timed[k + 1][0] <= at:
            k += 1
        out[i] = timed[k][1]
    return out


def frames(path, start, count, width, height, fps=None, run=None):
    """`count` frames from `start` seconds at 24 fps, as uint8
    [count, height, width, 3]: each scaled to cover the size and cropped
    from the middle. A faster video is decimated by time stamp, as Load
    Video (VHS) does; a slower one, given run (a frame interpolation run,
    see doubled), is doubled until it reaches 24 fps first, and without
    run its frames repeat."""
    timed = _window(path, start, count / FPS, width, height)
    if run is not None and rate_change(fps) == "interpolate":
        rate = float(fps)
        while rate < FPS - 0.5 and len(timed) > 1:
            timed = doubled(timed, run)
            rate *= 2
    last = timed[-1][0]
    if last + 3.0 / FPS < (count - 1) / FPS:
        raise ValueError("This video gave %.2fs from %.2fs, not %.2fs."
                         % (max(last, 0.0), start, count / FPS))
    return pick(timed, count)


def sound(path, start, seconds):
    """(wave [2, n] float32, rate): the file's whole sound, or silence."""
    import numpy as np
    from .nexus_refs import decode_audio
    name = _input_name(path)
    got = decode_audio(name) if name else None
    if got is None or got.get("waveform") is None:
        rate = 48000
        return np.zeros((2, int(math.ceil((start + seconds + 1) * rate))),
                        np.float32), rate
    wave = got["waveform"][0].float().cpu().numpy()
    if wave.shape[0] == 1:
        wave = np.repeat(wave, 2, axis=0)
    return np.ascontiguousarray(wave[:2], dtype=np.float32), int(got["sample_rate"])


def _input_name(path):
    import folder_paths
    root = os.path.realpath(folder_paths.get_input_directory())
    real = os.path.realpath(path)
    if not real.startswith(root + os.sep):
        return ""
    return os.path.relpath(real, root).replace(os.sep, "/")


# Describe's frames: about two a second across the picked part, so the LLM
# sees what happens between the first frame and the last.
STRIP_PER_SECOND = 2.0
STRIP_FEWEST, STRIP_MOST = 6, 12


def strip_times(seconds, count=None):
    """When Describe's frames are taken, in seconds from the picked start:
    evenly from the first frame to the last, about two a second, 6 to 12."""
    seconds = max(0.0, float(seconds))
    if count is None:
        count = int(round(seconds * STRIP_PER_SECOND))
        count = max(STRIP_FEWEST, min(STRIP_MOST, count))
    end = max(0.0, seconds - 1.0 / FPS)
    if count <= 1:
        return [0.0]
    return [round(end * k / (count - 1), 3) for k in range(count)]


def strip_png(path, start, seconds, edge=512, count=None):
    """Describe's frames of the picked part (strip_times), in order, as PNG
    bytes each."""
    import io
    pics = []
    with open_media(path) as container:
        vs = next((s for s in container.streams if s.type == "video"), None)
        if vs is None:
            raise ValueError("This file has no picture in it.")
        tb = vs.time_base
        for offset in strip_times(seconds, count):
            at = start + offset
            if tb:
                container.seek(int(max(0.0, at) / tb), stream=vs,
                               backward=True, any_frame=False)
            pick = None
            for frame in container.decode(vs):
                t = float(frame.pts * tb) if frame.pts is not None and tb else 0.0
                pick = frame
                if t + 0.25 / FPS >= at:
                    break
            if pick is None:
                continue
            im = pick.to_image().convert("RGB")
            im.thumbnail((edge, edge))
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            pics.append(buf.getvalue())
    if not pics:
        raise ValueError("Could not read a frame from this video.")
    return pics


def import_clip(st, job, send=lambda **kw: None):
    """Make the chain's clip (job["clip"], or the panel's clip) from an
    uploaded video. Returns what make_clip returns."""
    import torch
    import comfy.nested_tensor
    from . import nexus_models as models
    from . import nexus_pipeline as pipeline
    from . import nexus_refs as refs
    from . import nexus_song as tracks
    from . import nodes as mc
    from . import work_dirs
    from .nexus_bridge import first

    t_start = time.perf_counter()
    s = pipeline.settings(st)
    clip = int(job.get("clip") or s["clip"])
    name = str(job.get("file") or "")
    path = refs.input_path(name)
    if not path:
        raise FileNotFoundError("[Nexus] The uploaded clip is not in the "
                                "input folder: %s" % name)
    p = plan(path, s["frames"])
    start = clamp_start(job.get("start"), p)
    note = str(job.get("note") or "").strip()
    width, height, length = s["width"], s["height"], p["length"]
    timings = {}

    def stage(name_, state, note_="", **extra):
        send(stage=name_, state=state, note=note_, **extra)

    t0 = time.perf_counter()
    stage("load", "live", "Reading the video")
    run = None
    if p["rate"] == "interpolate":
        from . import frame_smooth
        smooth = pipeline.upscale_settings(st)["smooth_model"] \
            or frame_smooth.model_list()[0]
        try:
            frame_smooth.check_model(smooth)
            stage("load", "live", "Drawing in-between frames (%s fps to 24)"
                  % p["fps"])

            def run(items, _name=smooth):
                return frame_smooth.smoothed(items, _name, "upload")
        except ValueError as error:
            log.warning("[Nexus] %s Its frames repeat to make 24 fps.", error)
    pixels = frames(path, start, length, width, height, p["fps"], run)
    wave, rate = sound(path, start, length / FPS)
    timings["read"] = time.perf_counter() - t0

    # The whole model set, as a run loads it: the text encoder captures the
    # conditioning below, and the next clip finds the rest loaded.
    cfg = models.adapt(st)
    t0 = time.perf_counter()
    stage("load", "live", "Loading models")
    ready = models.CACHE.get(cfg, need_clip=True, need_audio_vae=True)
    vae, audio_vae = ready["vae"], ready["audio_vae"]
    timings["load"] = time.perf_counter() - t0
    stage("load", "done", "%.1fs" % timings["load"])

    # Capture the conditioning a generated clip records: the description
    # through the text encoder, as Text mode encodes a prompt. H3 Chain
    # Upscale's refine reads it from the latent, as for any clip.
    t0 = time.perf_counter()
    stage("prompt", "live", "Capturing the conditioning")
    plain = pipeline.encode(
        dict(s, mode=reg.MODE_T2V, prompt=note or UNDESCRIBED,
             frames=length), ready, False)["positive"]
    timings["prompt"] = time.perf_counter() - t0
    stage("prompt", "done", "%.1fs" % timings["prompt"])

    t0 = time.perf_counter()
    stage("sample", "live", "Encoding the clip")
    images = torch.from_numpy(pixels).float().div_(255.0)
    got = first("VAEEncode", pixels=images, vae=vae)
    video = got["samples"] if isinstance(got, dict) else got
    if video.ndim == 4:
        video = video.unsqueeze(0)
    want = _steps(length)
    if want and int(video.shape[2]) != want:
        raise RuntimeError(
            "[Nexus] The video VAE gave %d steps for %d frames, not %d. "
            "Check that the VAE under Model is MiniMax H3's."
            % (int(video.shape[2]), length, want))
    audio = tracks.encode(audio_vae, wave, rate, start, length, first)
    latent = {"samples": comfy.nested_tensor.NestedTensor(
        (video.cpu(), audio.cpu()))}
    timings["sample"] = time.perf_counter() - t0
    stage("sample", "done", "%.1fs" % timings["sample"])

    root = view.output_dir()
    os.makedirs(root, exist_ok=True)
    with work_dirs.folder(root, ".nexus-") as staging:
        stage("save", "live", "Saving clip %d" % clip)
        saved = mc.MiniMaxH3MotionContextSaveLatent().save(
            latent, "%s/clip" % os.path.basename(staging), clip_index=clip,
            pin_frames=0, prompt=note, geiru_drop=0, conditioning=plain)
        latent_path = saved["result"][0]
        latent_name = os.path.basename(latent_path)
        stage("save", "done", latent_name)

        t0 = time.perf_counter()
        stage("decode", "live", "Writing the video")
        video_path = os.path.join(staging, "clip_%05d.mp4" % clip)
        part = tracks.audio(tracks.cut(wave, rate, start, length / FPS), rate)
        encoder = pipeline.write_clip_video(images, part, video_path,
                                            crf=s["lr_crf"])
        timings["decode"] = time.perf_counter() - t0
        stage("decode", "done", "%.0fs" % timings["decode"])
        take = view.publish_take(
            s["chain"], clip, latent_path, video_path,
            {"seed": None, "frames": length, "width": width,
             "height": height, "seconds": round(length / FPS, 2),
             "prompt": note[:240], "uploaded": os.path.basename(path),
             "from": start},
            out=pipeline.upscale_settings(st)["output"])

    take_path = os.path.join(view.takes_dir(s["chain"], clip),
                             "take_%03d.mp4" % take)
    sub, fname = view.where(take_path)
    result = {
        "clip": clip, "chain": s["chain"],
        "filename": fname, "subfolder": sub, "type": "output",
        "frames": length, "seconds": round(length / FPS, 2),
        "sampled": length, "held": 0, "geiru_drop": 0,
        "width": width, "height": height,
        "has_audio": p["has_audio"], "seed": None,
        "latent": latent_name, "protected": None,
        "take": take, "fps": FPS, "codec": "h264", "format": "mp4",
        "size_bytes": pipeline._size(take_path), "encoder": encoder,
        "uploaded": os.path.basename(path), "from": start,
        "timings": {k: round(v, 1) for k, v in timings.items()},
        "total": round(time.perf_counter() - t_start, 1),
    }
    log.info("[Nexus] Clip %d of %s: uploaded %s, %d frames from %.2fs "
             "(%dx%d), %.0fs in all.", clip, s["chain"],
             os.path.basename(path), length, start, width, height,
             result["total"])
    return result
