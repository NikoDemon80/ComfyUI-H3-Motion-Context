"""One audio file that drives a whole Nexus chain.

You load a track, and say where in it clip 1 starts. For each clip Nexus
  - works out which part of the track the clip sits on, from the real
    lengths of the clips before it,
  - cuts that part from the track, held frames and Geiru drop included,
  - encodes it with H3's audio VAE and locks it in the clip's latent with a
    noise mask of 0, so H3 makes only the picture, to fit the sound,
  - puts the track's own sound on the finished clip, never the VAE's copy.

WHERE A CLIP SITS

Each clip starts before the previous one ends: `hold` frames earlier, and
with Geiru drop on another 17. So on the track clip k starts

    length(k-1) - hold - drop   frames after clip k-1 does

and its kept picture starts `hold` frames later. Clip 1 starts at the
track's Start. The rule is the upscale's own (upscale_plan.timeline_start).

Every cut is made from the original file at that clip's own place, so
nothing is handed from clip to clip and no error builds up down a chain.

The take a clip uses records the track and the place it was made for
(takes.json), so a movie can tell whether its clips still line up, whatever
the panel says by then.

numpy only; torch and comfy are imported inside the functions that need
them.
"""

import hashlib
import logging
import os
import re

from . import nexus_registry as reg
from . import upscale_plan as plan
from .safe_paths import open_media

log = logging.getLogger("h3_motion_context")

FPS = float(reg.FPS)
AUDIO_HZ = 40.0             # H3's sound steps a second
# The VAE hears this many steps of the track before a clip's part, and drops
# them again, so the first steps are not encoded from a cold start
LEAD_STEPS = 8
TAIL_SECONDS = 0.25         # and this much after it
PEAKS = 1600                # columns in the panel's waveform, at least
PEAKS_A_SECOND = 100        # and enough of them to look right zoomed in
PEAKS_MOST = 60000
# sample rates AAC, the sound of H.264 and H.265 files, can hold
AAC_RATES = (96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000,
             12000, 11025, 8000)
KBPS = 320                  # the track's AAC rate in the finished videos
PLAY_SUB = "h3_nexus_song"  # temp folder of the panel's playing copies
SAME_PLACE = 0.002          # seconds two places may differ and be the same


# ---------------------------------------------------------------------------
# the file
# ---------------------------------------------------------------------------

def clean(st):
    """The panel's track as {"name", "start", "end"}, or None when there is
    none. end is None for the end of the file."""
    st = st if isinstance(st, dict) else {}
    name = str(st.get("song") or "").strip()
    if not name:
        return None

    def sec(key):
        try:
            v = float(st.get(key) or 0.0)
        except (TypeError, ValueError, OverflowError):
            return 0.0
        return v if 0.0 < v < 1e6 else 0.0
    start, end = sec("song_start"), sec("song_end")
    return {"name": name, "start": start, "end": end if end > start else None}


def decode(name):
    """The whole track as (float32 (2, samples), sample rate)."""
    from .nexus_refs import input_path
    path = input_path(name)
    if not path:
        raise FileNotFoundError("[Nexus] The audio track is not in the input "
                                "folder any more: %s" % name)
    return decode_file(path)


def decode_file(path):
    """decode(), for any file."""
    import av
    import numpy as np
    chunks = []
    with open_media(path) as container:
        a = next((s for s in container.streams if s.type == "audio"), None)
        rate = int(a.codec_context.sample_rate or 0) if a is not None else 0
        if not rate:
            raise ValueError("[Nexus] %s has no sound in it."
                             % os.path.basename(path))
        if rate not in AAC_RATES:
            rate = 48000        # 192 kHz masters and the like
        rs = av.AudioResampler(format="fltp", layout="stereo", rate=rate)
        for frame in container.decode(a):
            chunks += [f.to_ndarray() for f in (rs.resample(frame) or [])]
        chunks += [f.to_ndarray() for f in (rs.resample(None) or [])]
    if not chunks:
        raise ValueError("[Nexus] %s has no sound in it."
                         % os.path.basename(path))
    return np.concatenate(chunks, axis=1).astype(np.float32, copy=False), rate


def cut(wave, rate, at, seconds):
    """The track from `at` for `seconds`, always exactly that long: silence
    before the track's start and after its end."""
    import numpy as np
    first = int(round(at * rate))
    n = int(round(seconds * rate))
    out = np.zeros((wave.shape[0], max(0, n)), np.float32)
    a, b = max(0, first), min(wave.shape[1], first + n)
    if b > a:
        out[:, a - first:b - first] = wave[:, a:b]
    return out


def until(wave, rate, end):
    """The track with everything after `end` left out (None: all of it)."""
    return wave if end is None else wave[:, :max(0, int(round(end * rate)))]


def info(name):
    """What the panel draws and plays: {"name", "duration", "rate", "peaks",
    "play"}. peaks are 0 to 1, one a column. play is the /view address of a
    WAV copy in ComfyUI's temp folder: a browser jumps to the exact sample in
    a WAV, but only roughly in some MP3s, and Start has to be what you hear."""
    from .nexus_refs import input_path
    path = input_path(name)
    if not path:
        decode(name)        # says it's gone
    return look(path, name)


def look(path, name):
    """info(), for any file."""
    import numpy as np
    wave, rate = decode_file(path)
    st = os.stat(path)
    n = wave.shape[1]
    mono = np.abs(wave).max(axis=0)
    cols = min(n, PEAKS_MOST, max(PEAKS, int(n / float(rate) * PEAKS_A_SECOND)))
    edges = (np.arange(cols) * n // cols).astype(np.int64)
    peaks = np.maximum.reduceat(mono, edges)
    top = float(peaks.max()) or 1.0
    key = hashlib.sha1(("%s|%s" % (path, [st.st_size, st.st_mtime_ns]))
                       .encode("utf-8")).hexdigest()[:16]
    return {"name": name, "duration": n / float(rate), "rate": rate,
            "peaks": [round(float(p) / top, 3) for p in peaks],
            "play": _play_copy(wave, rate, key)}


def write_wav(path, wave, rate):
    """(2, samples) as a 16-bit WAV."""
    import wave as wavfile
    import numpy as np
    part = "%s.%d.part" % (path, os.getpid())
    pcm = (np.clip(wave.T, -1.0, 1.0) * 32767.0).round().astype("<i2")
    with wavfile.open(part, "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(pcm.tobytes())
    os.replace(part, path)


def _play_copy(wave, rate, key):
    import folder_paths
    folder = os.path.join(folder_paths.get_temp_directory(), PLAY_SUB)
    os.makedirs(folder, exist_ok=True)
    name = "song_%s.wav" % key
    path = os.path.join(folder, name)
    if not os.path.isfile(path):
        write_wav(path, wave, rate)
    return {"filename": name, "subfolder": PLAY_SUB, "type": "temp"}


# ---------------------------------------------------------------------------
# the chain on the track
# ---------------------------------------------------------------------------

_SLOT = re.compile(r"_(\d{5})\.safetensors$")


def frames_of(steps):
    """Frames in a clip of this many latent steps (1, 4, 4, 4, 4 a cycle)."""
    return sum((1, 4, 4, 4, 4)[k % 5] for k in range(int(steps)))


def report(chain):
    """The chain's clips from clip 1 up to the first gap, for the panel and
    for placing the next one: [{"clip", "frames", "hold", "drop", "song",
    "at", "end", "last"}]. frames is the sampled length, hold and drop are the join
    into that clip. song and at say which track the take in use was made for
    and where it starts on it, both None for a clip made without one; end is
    the End marker then (None: the file's end), and last says the clip was
    made as the track's last, with its ending kept. video and video_first are
    the same for the video track (nexus_video). Read from file headers
    only."""
    from . import nexus_view as view
    folder = os.path.join(view.output_dir(), *reg.chain_rel(chain).split("/"))
    found = plan.chain_clips(folder)
    rows = []
    for k in range(1, plan.chain_length(found) + 1):
        path = found[k]
        try:
            frames = frames_of(plan.latent_video_steps(path))
            hold = plan.latent_pin(path) or 0
            drop = plan.latent_drop(path) or 0
        except (OSError, ValueError):
            break
        idx = view._index(view.takes_dir(chain, k))
        take = next((t for t in idx["takes"] if t["take"] == idx["picked"]),
                    {})
        song = take.get("song") or None
        rows.append({"clip": k, "frames": frames, "hold": hold, "drop": drop,
                     "song": song, "at": take.get("song_at") if song else None,
                     "end": (take.get("song_end") or None) if song else None,
                     "last": bool(take.get("song_last")) if song else False,
                     "video": take.get("video") or None,
                     "video_first": take.get("video_first")})
    return rows


def offset(rows, clip, hold, drop, what="audio track"):
    """Frames from clip 1's start to the start of clip `clip`. rows is
    report(); hold and drop are the join into `clip`, the ones into earlier
    clips are in their own rows."""
    if clip <= 1:
        return 0
    have = {r["clip"]: r for r in rows}
    missing = [k for k in range(1, clip) if k not in have]
    if missing:
        raise FileNotFoundError(
            "[Nexus] Clip %d cannot be placed on the %s: clip %d is "
            "not in the chain." % (clip, what, missing[0]))
    at = 0
    for k in range(2, clip + 1):
        h, d = (hold, drop) if k == clip else (have[k]["hold"],
                                               have[k]["drop"])
        at += have[k - 1]["frames"] - int(h) - int(d)
    return at


def place(song, rows, clip, frames, hold, drop, duration):
    """Where a clip sits: {"at": seconds its first sampled frame is at,
    "end": where the track stops, "last": True when the clip reaches it and
    no later clip is in the chain, so its ending can be kept}. Refuses a clip
    that would start after the track is covered."""
    end = duration if song["end"] is None else min(song["end"], duration)
    if song["start"] >= end:
        raise ValueError("[Nexus] The audio track's Start (%.2fs) is past its "
                         "end (%.2fs)." % (song["start"], end))
    at = song["start"] + offset(rows, clip, hold, drop) / FPS
    if clip > 1:
        before = next(r for r in rows if r["clip"] == clip - 1)
        done = song["start"] + (offset(rows, clip - 1, before["hold"],
                                       before["drop"])
                                + before["frames"]) / FPS
        if done >= end - 1e-6:
            raise ValueError(
                "[Nexus] Clip %d already reaches the end of the audio track, "
                "so there is nothing left for clip %d. To go further, move End "
                "or take the track off, then make clip %d again."
                % (clip - 1, clip, clip - 1))
        if before["last"] and drop:
            raise ValueError(
                "[Nexus] Clip %d was made as the last clip of the audio "
                "track, so it kept its ending. Make it again before going on "
                "to clip %d." % (clip - 1, clip))
    last = at + frames / FPS >= end - 1e-6 and not any(
        r["clip"] > clip for r in rows)
    return {"at": at, "end": end, "last": last}


def prepare(s):
    """The track under the clip these settings make, or None: place()'s
    answer plus the sound itself ("wave", "rate", with nothing after End) and
    "key", its part of the clip's fingerprint. s is
    nexus_pipeline.settings()."""
    from .nexus_refs import stamp
    song = s.get("song")
    if not song:
        return None
    wave, rate = decode(song["name"])
    chaining = s["clip"] > 1
    out = place(song, report(s["chain"]), s["clip"], s["frames"],
                s["hold"] if chaining else 0,
                reg.GEIRU_FRAMES if chaining and s["geiru"] else 0,
                wave.shape[1] / float(rate))
    out.update(name=song["name"], marker=song["end"], rate=rate,
               wave=until(wave, rate, song["end"]),
               key=[song["name"], stamp(song["name"]), round(out["at"], 6),
                    song["end"]])
    log.info("[Nexus] Clip %d: %s from %.3fs to %.3fs%s", s["clip"],
             os.path.basename(song["name"]), out["at"],
             out["at"] + s["frames"] / FPS,
             ", the end of the track" if out["last"] else "")
    return out


def record(track):
    """What a take keeps about the track it was made for (takes.json)."""
    return {"song": track["name"], "song_at": round(track["at"], 6),
            "song_end": track["marker"] or 0.0,
            "song_last": bool(track["last"])} if track else {}


# ---------------------------------------------------------------------------
# into the clip
# ---------------------------------------------------------------------------

def sound_steps(frames):
    """H3's sound length for a clip, in steps: the nearest to 5/3 a frame."""
    return int(round(frames * AUDIO_HZ / FPS))


def audio(wave, rate):
    """(2, samples) as ComfyUI's AUDIO."""
    import numpy as np
    import torch
    return {"waveform": torch.from_numpy(
        np.ascontiguousarray(wave)).unsqueeze(0), "sample_rate": int(rate)}


def encode(audio_vae, wave, rate, at, frames, first):
    """The track under one clip as H3 sound, [1, 32, 2, steps]. `first` is
    nexus_bridge.first. The VAE also hears a little of the track on either
    side, which is cut off again, so the clip's own steps are encoded the
    way they are in the middle of the track."""
    steps = sound_steps(frames)
    lead = LEAD_STEPS / AUDIO_HZ
    part = cut(wave, rate, at - lead, lead + steps / AUDIO_HZ + TAIL_SECONDS)
    got = first("VAEEncodeAudio", audio=audio(part, rate), vae=audio_vae)
    got = got["samples"] if isinstance(got, dict) else got
    if len(got.shape) != 4 or int(got.shape[-1]) < LEAD_STEPS + steps:
        raise RuntimeError(
            "[Nexus] The audio VAE gave %s for %d sound steps. Check that the "
            "Audio VAE under Model is MiniMax H3's."
            % (tuple(got.shape), LEAD_STEPS + steps))
    return got[..., LEAD_STEPS:LEAD_STEPS + steps]


def lock(latent, sound):
    """The clip's latent with `sound` as its whole sound, locked. The
    picture and its mask stay as they are, so the held frames stay held."""
    import comfy.nested_tensor
    import torch
    from . import nodes as mc
    video, old = mc._streams_from_latent(latent)[:2]
    want = tuple(old.shape)
    if tuple(sound.shape[-len(want):]) != want:
        raise RuntimeError("[Nexus] The encoded track is %s, this clip's "
                           "sound is %s." % (tuple(sound.shape), want))
    sound = sound.reshape(want).to(device=old.device, dtype=old.dtype)
    mask = latent.get("noise_mask")
    if mask is None:
        seen = torch.ones(tuple(video.shape), dtype=torch.float32)
    else:
        seen = mc._streams_from_latent({"samples": mask})[0]
    out = dict(latent)
    out["samples"] = mc._repack(latent["samples"], video, sound)
    out["noise_mask"] = comfy.nested_tensor.NestedTensor(
        (seen, torch.zeros(want, dtype=torch.float32)))
    return out


# ---------------------------------------------------------------------------
# onto the movies
# ---------------------------------------------------------------------------

def _names(clips):
    if len(clips) == 1:
        return "Clip %d" % clips[0]
    return "Clips %s and %d" % (", ".join(map(str, clips[:-1])), clips[-1])


def chain_song(rows):
    """{"name", "at", "end"} when one unbroken piece of one track fits every clip,
    None when a clip was made without a track (the movie then keeps each
    clip's own sound). Clips that no longer line up are refused, naming
    them."""
    if not rows or any(r["song"] is None or r["at"] is None for r in rows):
        return None
    name, start = rows[0]["song"], rows[0]["at"]
    off = [r["clip"] for r in rows
           if r["song"] != name or abs(
               r["at"] - start - offset(rows, r["clip"], r["hold"],
                                        r["drop"]) / FPS) > SAME_PLACE]
    if off:
        raise ValueError(
            "%s %s made for another part of the audio track than where %s now. "
            "An earlier clip's length, the track or Start changed. Make %s "
            "again." % (_names(off), "was" if len(off) == 1 else "were",
                        "it sits" if len(off) == 1 else "they sit",
                        "it" if len(off) == 1 else "them"))
    return {"name": name, "at": start, "end": rows[-1]["end"]}


def movie_sound(rows, frames=None):
    """(sound (2, samples), rate) for a movie of the whole chain (rows is
    report()), `frames` long at 24 fps, in one unbroken piece; None when the chain has no track
    of its own. frames None: up to the last clip's very end, as the upscaled
    movie runs. Read from what the clips recorded, not from the panel."""
    found = chain_song(rows)
    if found is None:
        return None
    if frames is None:
        r = rows[-1]
        frames = offset(rows, r["clip"], r["hold"], r["drop"]) + r["frames"]
    wave, rate = decode(found["name"])
    return cut(until(wave, rate, found["end"]), rate, found["at"],
               frames / FPS), rate


def clip_sound(chain, clip):
    """(sound, rate, label) for one clip at its whole sampled length, held
    frames and tail included, or None when it was made without a track. The
    label names the track and the place, for the upscale's record."""
    from .nexus_refs import stamp
    row = next((r for r in report(chain) if r["clip"] == clip), None)
    if row is None or row["song"] is None or row["at"] is None:
        return None
    wave, rate = decode(row["song"])
    return (cut(until(wave, rate, row["end"]), rate, row["at"],
                row["frames"] / FPS), rate, "%s %s at %.4f to %s" % (
                    row["song"], stamp(row["song"]), row["at"],
                    "its end" if row["end"] is None else "%.4f" % row["end"]))
