"""Writing and reading the pack's video files. No torch.

Used by H3 Chain Upscale and H3 Disk Decode, and by the Chain Upscale
panel's player. Torch-free on purpose, so all of it can be tested on its
own (tests/_video_out_test.py).

    write_video     PNG frames (or frames handed over as arrays) plus
                    sound into an MP4 (H.264, H.265) or a MOV (ProRes
                    422 HQ), at 24 or 48 fps, on the GPU when asked and
                    able, on the CPU otherwise, or when the GPU encoder
                    fails
    gpu_encoders    which NVIDIA encoders actually work on this machine
    make_preview    a small H.264 copy a browser can always play, for
                    files it cannot (H.265 on some setups, ProRes)
    grab_frame      one frame of a video file as PNG bytes

The browser preview copy follows Video Oasis Viewer's: built once per
file, keyed by the file's path, size and date, kept in ComfyUI's temp
folder, and only ever used by the player.
"""

import hashlib
import io
import logging
import os
import threading
from fractions import Fraction

import numpy as np

from .safe_paths import open_media
from PIL import Image

_LOG = logging.getLogger("h3_motion_context")

PREFIX = "h3_motion_context: video"
FPS = 24
# the frame rates a video can be written at: H3's own 24, or 48 with a
# made-up frame between each pair (frame_smooth.py)
RATES = (24, 48)
COLOR_PARAMS = "colorprim=bt709:transfer=bt709:colormatrix=bt709"
# The same BT.709 tags for the GPU encoders, which do not take x264's
# params: set on the encoder itself, they go into the file the same way,
# so a GPU clip is labelled like a CPU one and plays with the same colors.
GPU_COLOR_TAGS = {"color_primaries": "bt709", "color_trc": "bt709",
                  "colorspace": "bt709"}

# CPU encoder -> what the file needs around it
PRORES = "prores_ks"
GPU_ENCODERS = ("h264_nvenc", "hevc_nvenc")
CPU_ENCODERS = ("libx264", "libx265")


def _interrupt_check():
    """ComfyUI's Stop check, or a no-op outside ComfyUI."""
    try:
        import comfy.model_management as mm
        return mm.throw_exception_if_processing_interrupted
    except ImportError:
        return lambda: None


def _av():
    try:
        import av
        from av.video.reformatter import Colorspace
        return av, Colorspace
    except ImportError as error:
        raise RuntimeError(
            "%s: PyAV is not installed in ComfyUI's Python. Update ComfyUI "
            "or install its requirements." % PREFIX) from error


def _frame_threads(stream):
    """Let x264 and x265 thread across frames, not inside each frame.

    PyAV opens encoders with slice threading by default, which makes x264
    cut every frame into one strip per CPU thread (20 on a 20-thread CPU)
    and coded on its own. Each strip costs bits, and sliced threads also
    shorten the encoder's look-ahead, which is what spends bits where they
    show. Frame threading is x264's own default and keeps both. Set before
    the first frame, when the encoder opens."""
    try:
        stream.codec_context.thread_type = "FRAME"
    except Exception:  # an older PyAV without the setting: leave it
        pass


# ===========================================================================
# GPU encoders
# ===========================================================================

_GPU_CHECKED = {}
_GPU_LOCK = threading.Lock()


def gpu_encoders():
    """The NVIDIA encoders that really work here, checked once each.

    Being built into PyAV is not enough: the driver and the card have to
    take a frame. So each is tried on one small frame, and the answer is
    kept for the rest of the session.
    """
    with _GPU_LOCK:
        for name in GPU_ENCODERS:
            if name not in _GPU_CHECKED:
                _GPU_CHECKED[name] = _gpu_works(name)
        return [n for n in GPU_ENCODERS if _GPU_CHECKED[n]]


def _gpu_works(name):
    try:
        av, _ = _av()
        buf = io.BytesIO()
        with av.open(buf, mode="w", format="mp4") as out:
            stream = out.add_stream(name, rate=FPS)
            stream.width, stream.height, stream.pix_fmt = 256, 256, "yuv420p"
            frame = av.VideoFrame.from_ndarray(
                np.zeros((256, 256, 3), np.uint8), format="rgb24").reformat(
                    format="yuv420p")
            for packet in stream.encode(frame):
                out.mux(packet)
            for packet in stream.encode(None):
                out.mux(packet)
        return True
    except Exception:
        return False


def gpu_for(cpu_encoder):
    """The GPU encoder standing in for a CPU one, or None."""
    return {"libx264": "h264_nvenc",
            "libx265": "hevc_nvenc"}.get(cpu_encoder)


# ===========================================================================
# writing
# ===========================================================================

def write_video(frames, waveform, sample_rate, path, codec="libx264",
                crf=16, preset="slow", pixel_format="yuv420p",
                audio_bitrate=192, gpu=False, info=None, keyframes=(),
                fps=FPS):
    """Encode frames, in order, into a video at fps (24 or 48).

    frames is either an iterable, or a function returning a fresh one;
    only the second can be retried, so only then is the GPU used. Each
    frame is a PNG path or an RGB uint8 array [H, W, 3]. codec is the CPU encoder: libx264, libx265 or prores_ks (ProRes
    422 HQ into a .mov, with PCM sound, quality settings not used).
    waveform is a float32 (2, samples) array or None for silent video.

    With gpu on, H.264 and H.265 go to NVENC when it works here; if it
    fails partway, the file is made again on the CPU. info, a dict, gets
    "encoder" set to what was used. keyframes are frame numbers (from 0)
    that start a fresh, self-contained stretch of video, so the file can
    be cut there without re-encoding. Returns the number of frames written.
    """
    fresh = frames if callable(frames) else None
    gpu_name = gpu_for(codec) if gpu and fresh is not None else None
    if gpu_name and gpu_name not in gpu_encoders():
        gpu_name = None
    if gpu_name:
        try:
            written = _write(fresh(), waveform, sample_rate, path, codec,
                             crf, preset, pixel_format, audio_bitrate,
                             gpu_name, keyframes, fps)
            if info is not None:
                info["encoder"] = gpu_name
            _LOG.info("%s: %s encoded on %s, %s", PREFIX,
                      os.path.basename(path), gpu_name,
                      _quality_text(codec, crf, None))
            return written
        except ValueError:
            raise
        except Exception as error:  # driver or card trouble: CPU instead
            _LOG.warning("%s: GPU encode failed (%r), making it again on "
                         "the CPU", PREFIX, error)
    written = _write(fresh() if fresh else frames, waveform, sample_rate,
                     path, codec, crf, preset, pixel_format, audio_bitrate,
                     None, keyframes, fps)
    if info is not None:
        info["encoder"] = codec
    _LOG.info("%s: %s encoded on %s, %s", PREFIX, os.path.basename(path),
              codec, _quality_text(codec, crf, preset))
    return written


def _quality_text(codec, crf, preset):
    """What an encode was asked for, for the log."""
    if codec == PRORES:
        return "ProRes 422 HQ"
    text = "CRF %d" % int(crf)
    if int(crf) <= 0:
        text += " (lossless)"
    if preset:
        text += ", %s" % preset
    return text


# Disk Decode and older callers know it by this name
write_mp4 = write_video


def _rate(fps):
    fps = int(fps)
    if fps not in RATES:
        raise ValueError("%s: frame rate must be one of %s, got %d."
                         % (PREFIX, ", ".join(str(r) for r in RATES), fps))
    return fps


def _rgb(frame):
    """A frame as an RGB uint8 array: a PNG path is read from disk."""
    if isinstance(frame, (str, bytes, os.PathLike)):
        with Image.open(frame) as image:
            return np.asarray(image.convert("RGB"))
    array = np.asarray(frame)
    if array.ndim != 3 or array.shape[2] != 3 or array.dtype != np.uint8:
        raise ValueError("%s: a frame must be RGB uint8 [H, W, 3], got %s "
                         "%s." % (PREFIX, array.dtype, tuple(array.shape)))
    return array


def _write(frame_paths, waveform, sample_rate, path, codec, crf, preset,
           pixel_format, audio_bitrate, gpu_name, keyframes=(), fps=FPS):
    av, Colorspace = _av()
    fps = _rate(fps)
    keyframes = {int(k) for k in keyframes or ()}
    picture_i = _picture_i(av)
    interrupted = _interrupt_check()
    prores = codec == PRORES
    if prores:
        pixel_format = "yuv422p10le"
    paths = iter(frame_paths)
    try:
        first_frame = _rgb(next(paths))
    except StopIteration:
        raise ValueError("%s: no frames to encode." % PREFIX)
    height, width = int(first_frame.shape[0]), int(first_frame.shape[1])

    ext = os.path.splitext(path)[1].lstrip(".").lower() or "mp4"
    temp_path = path + ".partial"
    container = av.open(temp_path, mode="w", format=ext)
    written = 0
    try:
        stream = container.add_stream(gpu_name or codec, rate=Fraction(fps, 1))
        stream.width = width
        stream.height = height
        stream.pix_fmt = pixel_format
        if prores:
            stream.options = {"profile": "3"}          # 422 HQ
        elif gpu_name:
            if int(crf) <= 0:
                # NVENC reads cq 0 as "no target, pick one", not lossless,
                # so CRF 0 asks for its real lossless mode instead
                options = {"preset": "p5", "tune": "lossless",
                           "forced-idr": "1"}
            else:
                # constant quality: every frame at the CRF's level, with no
                # bitrate target to hold it back. In vbr with cq, NVENC
                # spent fewer bits than x264 at a lower setting.
                options = {"preset": "p5", "tune": "hq", "rc": "constqp",
                           "qp": str(int(crf)), "forced-idr": "1"}
            stream.options = dict(options, **GPU_COLOR_TAGS)
            if keyframes:
                # no B-frames, so a copy can cut at any keyframe cleanly.
                # Not yet tested with them on, as the CPU encoders are.
                stream.options = dict(stream.options, bf="0")
            stream.bit_rate = 0
        else:
            options = {"crf": str(int(crf)), "preset": preset,
                       "forced-idr": "1"}
            key = "x265-params" if codec == "libx265" else "x264-params"
            options[key] = COLOR_PARAMS + (
                ":log-level=warning" if codec == "libx265" else "")
            if codec == "libx265":
                # B-frames stay on. A forced keyframe is an IDR that starts
                # a closed group: no frame after it is shown before it, and
                # none before it leans on anything after, so a copy can cut
                # there. x264 closes its groups by default; x265 opens them
                # unless told, so it is told, on every file, so clips with
                # and without cuts still match and can be joined.
                options[key] += ":open-gop=0"
            stream.options = options
            _frame_threads(stream)
        if codec == "libx265" or gpu_name == "hevc_nvenc":
            # hvc1 is the tag Apple players and browsers look for
            stream.codec_tag = "hvc1"
        audio_stream = None
        if waveform is not None:
            audio_stream = _add_sound_stream(container, sample_rate,
                                             audio_bitrate, prores)

        def encode(array):
            if array.shape[:2] != (height, width):
                raise ValueError(
                    "%s: frame %d is %dx%d, the first frame is %dx%d."
                    % (PREFIX, written + 1, array.shape[1], array.shape[0],
                       width, height))
            frame = av.VideoFrame.from_ndarray(array, format="rgb24")
            frame = frame.reformat(format=pixel_format,
                                   dst_colorspace=Colorspace.ITU709)
            frame.pts = written
            frame.time_base = Fraction(1, fps)
            if written in keyframes and not prores:
                frame.pict_type = picture_i    # every ProRes frame is one
            container.mux(stream.encode(frame))

        encode(first_frame)
        del first_frame
        written = 1
        for item in paths:
            interrupted()
            encode(_rgb(item))
            written += 1
        container.mux(stream.encode(None))

        if audio_stream is not None:
            _write_sound(av, container, audio_stream, waveform, sample_rate,
                         prores)
    except BaseException:
        container.close()
        try:
            os.remove(temp_path)
        except OSError:
            pass
        raise
    container.close()
    os.replace(temp_path, path)
    return written


def _picture_i(av):
    try:
        from av.video.frame import PictureType
        return PictureType.I
    except ImportError:          # older PyAV takes the letter
        return "I"


def _add_sound_stream(container, sample_rate, audio_bitrate, pcm):
    if pcm:
        return container.add_stream("pcm_s16le", rate=sample_rate,
                                    layout="stereo")
    stream = container.add_stream("aac", rate=sample_rate, layout="stereo")
    stream.bit_rate = int(audio_bitrate) * 1000
    return stream


def _write_sound(av, container, audio_stream, waveform, sample_rate, pcm):
    wave = np.ascontiguousarray(np.asarray(waveform, dtype=np.float32))
    if wave.ndim != 2 or wave.shape[0] != 2:
        raise ValueError("%s: sound must be stereo, got %s"
                         % (PREFIX, tuple(wave.shape)))
    packed = np.ascontiguousarray(wave.T).reshape(1, -1)
    audio_frame = av.AudioFrame.from_ndarray(packed, format="flt",
                                             layout="stereo")
    audio_frame.sample_rate = sample_rate
    audio_frame.pts = 0
    frames = [audio_frame]
    if pcm:
        resampler = av.AudioResampler(format="s16", layout="stereo",
                                      rate=sample_rate)
        frames = list(resampler.resample(audio_frame) or [])
        try:
            frames += list(resampler.resample(None) or [])
        except Exception:
            pass
    for f in frames:
        container.mux(audio_stream.encode(f))
    container.mux(audio_stream.encode(None))


# ===========================================================================
# joining by copying: no decode, no second compression
# ===========================================================================

class CopyRefused(ValueError):
    """The clip videos cannot be joined by copying; the reason says why.
    The caller makes the movie the slow way instead."""


def _scan(path, fps=FPS):
    """What a clip's video is and where its frames sit, without decoding:
    (description, ticks per frame, first timestamp,
    [(display frame, decode order, is keyframe)]). The video has to be on
    the fps grid."""
    av, _ = _av()
    name = os.path.basename(path)
    with open_media(path) as container:
        streams = [s for s in container.streams if s.type == "video"]
        if len(streams) != 1:
            raise CopyRefused("%s has %d video streams" % (name, len(streams)))
        v = streams[0]
        cc = v.codec_context
        tb = v.time_base
        step = 1 / (tb * fps)
        if step != int(step):
            raise CopyRefused("%s is not on a %d fps grid" % (name, fps))
        step = int(step)
        rows = [(p.pts, p.is_keyframe) for p in container.demux(v)
                if p.size and p.pts is not None]
        about = (cc.name, cc.width, cc.height,
                 cc.format.name if cc.format else None,
                 bytes(cc.extradata or b""), tb)
    if not rows:
        raise CopyRefused("%s has no video" % name)
    first = min(r[0] for r in rows)
    frames = []
    for order, (pts, key) in enumerate(rows):
        shift = pts - first
        if shift % step:
            raise CopyRefused("%s has a frame off the %d fps grid"
                              % (name, fps))
        frames.append((shift // step, order, key))
    return about, step, first, frames


def join_copies(parts, waveform, sample_rate, path, audio_bitrate=192,
                pcm=False, fps=FPS):
    """Join clip videos into one movie by copying their compressed video,
    with new sound. parts is [(clip video, first, end)]: the frames from
    first up to end are kept, end None meaning to the last frame. A clip
    is cut at keyframes write_video forced, so nothing is decoded or
    compressed again. Every clip has to be at fps, and the movie is too.

    Raises CopyRefused, before anything is written, when the clips do not
    allow it: different codecs, sizes or encoder settings, or no keyframe
    where a clip has to be cut. Returns the number of frames in the movie.
    """
    av, _ = _av()
    fps = _rate(fps)
    scans = []
    for part in parts:
        clip, first, end = part
        about, step, zero, frames = _scan(clip, fps)
        name = os.path.basename(clip)
        if scans and about != scans[0][1]:
            raise CopyRefused("%s was encoded differently from %s"
                              % (name, os.path.basename(scans[0][0])))
        shown = sorted(f[0] for f in frames)
        if shown != list(range(len(shown))):
            raise CopyRefused("%s has missing or doubled frames" % name)
        first = int(first or 0)
        end = len(frames) if end is None else int(end)
        if not 0 <= first < end <= len(frames):
            raise CopyRefused("%s has %d frames, frames %d to %d are wanted"
                              % (name, len(frames), first + 1, end))
        at = {f[0]: f for f in frames}
        for cut in (first, end):
            # a cut inside the clip has to land on a keyframe, so what is
            # kept never leans on a frame that is dropped
            if 0 < cut < len(frames) and not at[cut][2]:
                raise CopyRefused("%s has no keyframe at frame %d, where "
                                  "the movie cuts it" % (name, cut + 1))
        last = part is parts[-1]
        if end == len(frames) and not last and not at[end - 1][2]:
            # a clip that runs to its own end has to finish on a keyframe:
            # otherwise its last frames can still be waiting to be shown
            # when the next clip's first keyframe arrives, and come out
            # after it
            raise CopyRefused("%s does not end on a keyframe, so it cannot "
                              "be followed by another clip without "
                              "re-encoding" % name)
        kept = sorted(f[1] for f in frames if first <= f[0] < end)
        if kept != list(range(kept[0], kept[0] + len(kept))):
            raise CopyRefused("%s cannot be cut at frames %d to %d without "
                              "re-encoding" % (name, first + 1, end))
        scans.append((clip, about, step, zero, first, end, kept[0], frames))

    # decode order runs ahead of display order by at most `delay` frames;
    # one delay for the whole movie keeps the timestamps in order
    delay = max(0, max(max(f[1] - sc[6] - (f[0] - sc[4]) for f in sc[7]
                           if sc[4] <= f[0] < sc[5]) for sc in scans))
    step = scans[0][2]
    hevc = scans[0][1][0] == "hevc"

    ext = os.path.splitext(path)[1].lstrip(".").lower() or "mp4"
    temp_path = path + ".partial"
    out = av.open(temp_path, mode="w", format=ext)
    total = 0
    try:
        with open_media(scans[0][0]) as c0:
            template = [s for s in c0.streams if s.type == "video"][0]
            try:
                ov = out.add_stream_from_template(template)
            except AttributeError:          # older PyAV
                ov = out.add_stream(template=template)
        ov.time_base = scans[0][1][5]
        if hevc:
            # hvc1 is the tag Apple players and browsers look for
            ov.codec_tag = "hvc1"
        audio_stream = None
        if waveform is not None:
            audio_stream = _add_sound_stream(out, sample_rate,
                                             audio_bitrate, pcm)
        order = 0
        interrupted = _interrupt_check()
        for clip, about, _, zero, first, end, _, frames in scans:
            interrupted()
            with open_media(clip) as c:
                v = [s for s in c.streams if s.type == "video"][0]
                for packet in c.demux(v):
                    if not packet.size or packet.pts is None:
                        continue
                    shown = (packet.pts - zero) // step
                    if not first <= shown < end:
                        continue
                    packet.pts = (total + shown - first) * step
                    packet.dts = (order - delay) * step
                    packet.stream = ov
                    out.mux(packet)
                    order += 1
            total += end - first
        if audio_stream is not None:
            _write_sound(av, out, audio_stream, waveform, sample_rate, pcm)
    except BaseException:
        out.close()
        try:
            os.remove(temp_path)
        except OSError:
            pass
        raise
    out.close()
    os.replace(temp_path, path)
    return total


# ===========================================================================
# browser preview copies
# ===========================================================================

PREVIEW_SUBDIR = "h3_preview"
_PREVIEW_LOCK = threading.Lock()


def preview_name(src):
    """Name of src's preview copy: changes whenever src does."""
    st = os.stat(src)
    key = "%s|%d|%d" % (os.path.realpath(src), st.st_size, st.st_mtime_ns)
    return "preview_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16] \
        + ".mp4"


def make_preview(src, dst, gpu=False):
    """Make dst, an H.264 + AAC copy of src at the same size and frame
    count, unless it is already there. One at a time, so two requests for
    the same file do not both make it. Only the player uses it."""
    with _PREVIEW_LOCK:
        if os.path.isfile(dst):
            return dst
        part = dst[:-4] + ".part.mp4"
        try:
            name = "h264_nvenc" if gpu and "h264_nvenc" in gpu_encoders() \
                else None
            try:
                _reencode(src, part, name)
            except Exception:
                if not name:
                    raise
                _LOG.warning("%s: GPU preview copy failed, using the CPU",
                             PREFIX)
                _reencode(src, part, None)
            os.replace(part, dst)
        except Exception:
            try:
                if os.path.exists(part):
                    os.remove(part)
            except OSError:
                pass
            raise
    return dst


def _reencode(src, dst, gpu_name):
    """Whole-file re-encode to H.264 yuv420p + AAC, one tick per frame.

    Decoded frames keep the source's time base, so they are restamped in
    the encoder's own (Video Oasis Viewer found that stamping 0, 1, 2 on
    frames still in the source time base collapses them onto one instant).
    """
    av, _ = _av()
    with open_media(src) as inn:
        v_in = next((s for s in inn.streams if s.type == "video"), None)
        a_in = next((s for s in inn.streams if s.type == "audio"), None)
        if v_in is None:
            raise ValueError("%s: %s has no video." % (PREFIX, src))
        rate = v_in.average_rate or v_in.base_rate or FPS
        fps = Fraction(rate).limit_denominator(1001)
        tb = Fraction(1, int(round(float(fps))) or FPS)
        width = int(v_in.codec_context.width)
        height = int(v_in.codec_context.height)
        with av.open(dst, mode="w") as out:
            v_out = out.add_stream(gpu_name or "libx264", rate=fps)
            v_out.width, v_out.height, v_out.pix_fmt = width, height, \
                "yuv420p"
            v_out.time_base = tb
            if gpu_name:
                v_out.options = {"preset": "p4", "rc": "vbr", "cq": "23"}
            else:
                v_out.options = {"crf": "23", "preset": "veryfast"}
                _frame_threads(v_out)
            a_out = resampler = None
            if a_in is not None:
                a_rate = int(a_in.codec_context.sample_rate or 48000)
                a_out = out.add_stream("aac", rate=a_rate, layout="stereo")
                resampler = av.AudioResampler(format="fltp", layout="stereo",
                                              rate=a_rate)
            frames = a_pts = 0
            streams = [v_in] + ([a_in] if a_in is not None else [])
            for packet in inn.demux(*streams):
                for frame in packet.decode():
                    if packet.stream.type == "video":
                        f = frame.reformat(width=width, height=height,
                                           format="yuv420p")
                        f.pts, f.time_base = frames, tb
                        frames += 1
                        for pkt in v_out.encode(f):
                            out.mux(pkt)
                    elif a_out is not None:
                        for f in (resampler.resample(frame) or []):
                            f.pts = a_pts
                            a_pts += f.samples
                            for pkt in a_out.encode(f):
                                out.mux(pkt)
            for pkt in v_out.encode(None):
                out.mux(pkt)
            if a_out is not None:
                for pkt in a_out.encode(None):
                    out.mux(pkt)
    if not frames:
        raise ValueError("%s: no frames in %s." % (PREFIX, src))
    return frames


# ===========================================================================
# one frame
# ===========================================================================

def grab_frame(path, index):
    """Frame `index` (from 0) of a video file as PNG bytes. Past the end
    gives the last frame."""
    av, _ = _av()
    with open_media(path) as container:
        vs = next((s for s in container.streams if s.type == "video"), None)
        if vs is None:
            raise ValueError("%s: %s has no video." % (PREFIX, path))
        rate = float(vs.average_rate or vs.base_rate or FPS)
        target = max(0, int(index)) / rate
        try:
            container.seek(int(target * 1000000), backward=True,
                           any_frame=False)
        except Exception:
            pass
        best = None
        for frame in container.decode(vs):
            best = frame
            t = frame.time
            if t is not None and t >= target - 0.5 / rate:
                break
        if best is None:
            raise ValueError("%s: no frames in %s." % (PREFIX, path))
        buf = io.BytesIO()
        best.to_image().save(buf, format="PNG")
        return buf.getvalue()
