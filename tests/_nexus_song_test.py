"""One audio track under a Nexus chain (nexus_song.py): where each clip
sits on the track, the cuts, the lock, and the track on the finished movie.
Needs numpy and PyAV. No torch, no ComfyUI.

    python tests/_nexus_song_test.py
"""

import json
import os
import struct
import sys
import tempfile
import types
from unittest.mock import patch

import av
import numpy as np

_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []
RATE = 44100


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name
          + (" " + str(detail) if detail != "" and not ok else ""))
    if not ok:
        FAILS.append(name)


def raises(kind, fn, *a, **k):
    try:
        fn(*a, **k)
    except kind as e:
        return str(e)
    return ""


class T(np.ndarray):
    """A numpy array with the few tensor methods the lock uses."""
    device = "cpu"

    def to(self, device=None, dtype=None):
        return self

    def unsqueeze(self, d):
        return np.expand_dims(self, d).view(T)


def t(a):
    return np.asarray(a, np.float32).view(T)


class Nested:
    def __init__(self, parts):
        self.parts = list(parts)

    def unbind(self):
        return self.parts


def install(root):
    pkg = types.ModuleType("nxsong_pkg")
    pkg.__path__ = [_PKG_DIR]
    sys.modules["nxsong_pkg"] = pkg
    fp = types.ModuleType("folder_paths")
    for kind in ("input", "output", "temp"):
        os.makedirs(os.path.join(root, kind))
        setattr(fp, "get_%s_directory" % kind,
                lambda kind=kind: os.path.join(root, kind))
    sys.modules["folder_paths"] = fp
    torch = types.ModuleType("torch")
    torch.float32 = np.float32
    torch.ones = lambda shape, dtype=None: t(np.ones(shape))
    torch.zeros = lambda shape, dtype=None: t(np.zeros(shape))
    torch.from_numpy = t
    sys.modules["torch"] = torch
    comfy = types.ModuleType("comfy")
    nt = types.ModuleType("comfy.nested_tensor")
    nt.NestedTensor = Nested
    comfy.nested_tensor = nt
    sys.modules["comfy"], sys.modules["comfy.nested_tensor"] = comfy, nt
    mc = types.ModuleType("nxsong_pkg.nodes")
    mc._streams_from_latent = lambda lat: list(
        lat["samples"].unbind() if hasattr(lat["samples"], "unbind")
        else lat["samples"])
    mc._repack = lambda samples, v, a: Nested((v, a))
    sys.modules["nxsong_pkg.nodes"] = mc


def track(seconds, rate=RATE):
    """Sound that is different everywhere, so a slice from the wrong place
    never matches: two slow sweeps, one a channel."""
    x = np.arange(int(seconds * rate)) / float(rate)
    return np.stack([0.5 * np.sin(2 * np.pi * (200 * x + 9 * x * x)),
                     0.5 * np.sin(2 * np.pi * (320 * x + 7 * x * x))]
                    ).astype(np.float32)


def write_audio(path, wave, codec, rate=RATE, fmt="fltp"):
    with av.open(path, "w") as c:
        s = c.add_stream(codec, rate=rate, layout="stereo")
        rs = av.AudioResampler(format=s.format, layout="stereo", rate=rate)
        f = av.AudioFrame.from_ndarray(np.ascontiguousarray(wave),
                                       format="fltp", layout="stereo")
        f.sample_rate = rate
        size = s.codec_context.frame_size or 1024
        fifo = av.AudioFifo()
        for g in rs.resample(f):
            fifo.write(g)
        for g in fifo.read_many(size) + [fifo.read(0, partial=True)]:
            if g is not None:
                c.mux(s.encode(g))
        c.mux(s.encode(None))


def latent_file(path, frames, hold, drop):
    """A clip file's header, which is all report() reads."""
    steps = (frames - 5) // 17 * 5 + 2
    head = json.dumps({"__metadata__": {"pin_frames": str(hold),
                                        "geiru_drop": str(drop)},
                       "video": {"dtype": "F32", "shape": [1, 24, steps, 4, 4],
                                 "data_offsets": [0, 0]}}).encode()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(struct.pack("<Q", len(head)) + head)


def video_file(path, frames, sound, rate, vo):
    pics = [np.full((32, 32, 3), (k * 5) % 250, np.uint8)
            for k in range(frames)]
    vo.write_video(pics, sound, rate, path, "libx264", 20, "veryfast",
                   audio_bitrate=320)


def lag(a, b, reach=3000):
    """How many samples b is late against a, by best match, and how alike
    they are there."""
    n = min(len(a), len(b))
    a, b = a[:n], b[:n]
    size = 1 << (2 * n - 1).bit_length()
    c = np.fft.irfft(np.conj(np.fft.rfft(a, size)) * np.fft.rfft(b, size), size)
    near = np.concatenate([c[-reach:], c[:reach + 1]])
    at = int(near.argmax()) - reach
    return at, float(near.max() / (np.linalg.norm(a) * np.linalg.norm(b)))


def timeline_checks(S, plan):
    for hold in (5, 22, 39, 56):
        for drop in (0, 17):
            lengths = [175, 141, 192, 226]
            rows = [{"clip": k + 1, "frames": f, "hold": hold if k else 0,
                     "drop": drop, "song": None, "at": None, "end": None,
                     "last": False} for k, f in enumerate(lengths)]
            steps = [(f - 5) // 17 * 5 + 2 for f in lengths]
            want = [S.frames_of(plan.timeline_start(
                steps[:k], (hold - 5) // 17 * 5 + 2, drop // 17 * 5))
                for k in range(5)]
            got = [S.offset(rows, k + 1, hold, drop) for k in range(5)]
            check("hold %d, Geiru drop %d: clips sit where the upscale's own "
                  "timeline puts them" % (hold, drop), got == want, (got, want))
    rows = [{"clip": 1, "frames": 124, "hold": 0, "drop": 17, "song": None,
             "at": None, "end": None, "last": False}]
    check("124 frames, hold 22: clip 2 hears frame 85 on with Geiru drop, "
          "102 on without", S.offset(rows, 2, 22, 17) == 85
          and S.offset(rows, 2, 22, 0) == 102)
    song = {"name": "x", "start": 10.0, "end": None}
    p = S.place(song, rows, 2, 124, 22, 17, 60.0)
    check("Start moves the whole chain", abs(p["at"] - (10 + 85 / 24.0)) < 1e-9
          and not p["last"])
    check("a clip that reaches the end is the last one",
          S.place(song, rows, 2, 124, 22, 17, 18.0)["last"])
    check("not while a later clip is in the chain", not S.place(
        song, rows + [dict(rows[0], clip=2, hold=22)] +
        [dict(rows[0], clip=3, hold=22)], 2, 124, 22, 17, 18.0)["last"])
    err = raises(ValueError, S.place, song, rows, 2, 124, 22, 17, 15.0)
    check("nothing left for another clip is refused, saying what to do",
          "nothing left for clip 2" in err and "make clip 1 again" in err, err)
    err = raises(ValueError, S.place, song, [dict(rows[0], last=True)], 2, 124,
                 22, 17, 60.0)
    check("carrying on from a clip that kept its ending is refused",
          "kept its ending" in err, err)
    err = raises(FileNotFoundError, S.place, song, rows, 4, 124, 22, 17, 60.0)
    check("a gap in the chain is named", "clip 2 is not in the chain" in err,
          err)
    check("Start past the end is refused", "past its end" in raises(
        ValueError, S.place, dict(song, start=70.0), [], 1, 124, 0, 0, 60.0))
    # the last clip choices offered for 60 s: both end 10 frames after it
    at16, at17 = 85 * 15, 85 * 16
    check("60 s of track: clip 16 at 175 or clip 17 at 90 end 0.4 s past it",
          (at16 + 175, at17 + 90) == (1450, 1450) and at16 + 124 == 1399)


def file_checks(S, root):
    wave = track(12)
    inp = os.path.join(root, "input")
    write_audio(os.path.join(inp, "a.wav"), wave, "pcm_s16le")
    write_audio(os.path.join(inp, "a.flac"), wave, "flac")
    write_audio(os.path.join(inp, "a.mp3"), wave, "libmp3lame")
    write_audio(os.path.join(inp, "a.m4a"), wave, "aac")
    for name in ("a.wav", "a.flac", "a.mp3", "a.m4a"):
        got, rate = S.decode(name)
        late, like = lag(wave[0], got[0])
        check("%s decodes in place" % name, rate == RATE and abs(late) <= 1200
              and like > 0.98, (rate, late, like))
    hi = track(2, 48000)
    write_audio(os.path.join(inp, "hi.wav"), np.repeat(hi, 4, axis=1),
                "pcm_s16le", 192000)
    check("a rate AAC cannot hold becomes 48000", S.decode("hi.wav")[1] == 48000)
    got, rate = S.decode("a.wav")
    c = S.cut(got, rate, 3.0, 2.0)
    check("a cut is exact to the sample", c.shape == (2, 2 * RATE)
          and np.array_equal(c, got[:, 3 * RATE:5 * RATE]))
    c = S.cut(got, rate, -0.5, 1.0)
    check("before the track is silence", not c[:, :RATE // 2].any()
          and np.array_equal(c[:, RATE // 2:], got[:, :RATE // 2]))
    c = S.cut(S.until(got, rate, 4.0), rate, 3.5, 1.0)
    check("past End is silence, at full length", c.shape[1] == RATE
          and not c[:, RATE // 2:].any() and c[:, :RATE // 2].any())
    d = S.info("a.mp3")
    play = os.path.join(root, "temp", d["play"]["subfolder"],
                        d["play"]["filename"])
    check("the panel gets the length, the waveform and a WAV to play",
          abs(d["duration"] - S.decode("a.mp3")[0].shape[1] / RATE) < 1e-9
          and len(d["peaks"]) == S.PEAKS and max(d["peaks"]) == 1.0
          and os.path.getsize(play) > 12 * RATE * 4)
    json.dumps(d)
    check("a missing file is named", "gone.mp3" in raises(
        FileNotFoundError, S.decode, "gone.mp3"))
    check("no way out of the input folder", raises(
        FileNotFoundError, S.decode, "../output/x.mp3") != "")
    check("no track, nothing to do", S.clean({}) is None
          and S.clean({"song": " "}) is None and S.prepare({"song": None})
          is None)
    check("End before Start means the end of the file",
          S.clean({"song": "a", "song_start": 5, "song_end": 3})["end"] is None
          and S.clean({"song": "a", "song_start": float("nan")})["start"] == 0)


def lock_checks(S):
    heard = []

    def first(node, audio=None, vae=None):
        w = audio["waveform"][0]
        heard.append(w)
        # 40 steps a second, each holding the mean time of its samples
        n = int(round(w.shape[1] / RATE * 40))
        idx = np.arange(n, dtype=np.float32)
        return {"samples": t(np.broadcast_to(idx, (1, 32, 2, n)))}
    got, rate = S.decode("a.wav")
    for frames in (73, 124, 141, 175):
        z = S.encode("vae", got, rate, 2.0, frames, first)
        check("%d frames: H3's own sound length, the lead-in cut off" % frames,
              z.shape == (1, 32, 2, int(round(frames * 5 / 3.0)))
              and float(z[0, 0, 0, 0]) == S.LEAD_STEPS, z.shape)
        check("%d frames: the clip's first step starts exactly at its place"
              % frames, np.array_equal(heard[-1][:, int(0.2 * RATE):][:, :99],
                                       got[:, 2 * RATE:2 * RATE + 99]))
    err = raises(RuntimeError, S.encode, "vae", got, rate, 2.0, 124,
                 lambda *a, **k: {"samples": t(np.zeros((1, 64, 99)))})
    check("the wrong audio VAE is named", "Audio VAE" in err, err)
    video = t(np.random.rand(1, 24, 37, 4, 4))
    vmask = t(np.ones(video.shape))
    vmask[:, :, :7] = 0
    amask = t(np.ones((1, 32, 2, 207)))
    lat = {"samples": Nested((video, t(np.zeros((1, 32, 2, 207))))),
           "noise_mask": Nested((vmask, amask)), "h3mc": {"hold": "masked"}}
    z = S.encode("vae", got, rate, 2.0, 124, first)
    out = S.lock(lat, z)
    v, a = out["samples"].unbind()
    mv, ma = out["noise_mask"].unbind()
    check("the whole sound is the track, locked", np.array_equal(a, z)
          and not ma.any() and ma.shape == a.shape)
    check("the held frames stay held, the rest of the picture stays free",
          v is video and np.array_equal(mv, vmask))
    check("Motion Context's note stays on the latent",
          out["h3mc"] == {"hold": "masked"})
    out = S.lock({"samples": Nested((video, t(np.zeros((1, 32, 2, 207)))))}, z)
    check("clip 1, with no mask yet: all of the picture is made",
          out["noise_mask"].unbind()[0].all())
    check("a track of the wrong length never reaches the sampler",
          raises(RuntimeError, S.lock, lat, z[..., :-1]) != "")


def movie_checks(S, view, root):
    """A real chain over a real track, through the real chain movie."""
    import nxsong_pkg.video_out as vo
    chain = "song_chain"
    wave, rate = S.decode("a.wav")
    lengths, hold, drop, start = [73, 90, 73], 5, 17, 1.25

    def make(end=None, shift=0.0, lengths=lengths, song="a.wav"):
        for k, frames in enumerate(lengths, start=1):
            base = os.path.join(root, "stage")
            os.makedirs(base, exist_ok=True)
            lat = os.path.join(base, "clip_%05d.safetensors" % k)
            latent_file(lat, frames, hold if k > 1 else 0, drop)
            rows = S.report(chain)
            s = {"song": S.clean({"song": song, "song_start": start,
                                  "song_end": end}), "chain": chain,
                 "clip": k, "frames": frames, "hold": hold, "geiru": True}
            rows = [r for r in rows if r["clip"] <= k]
            with patch.object(S, "report", lambda c: rows):
                tr = S.prepare(s)
            meta = S.record(tr)
            if k == 2:
                meta["song_at"] += shift
            h = hold if k > 1 else 0
            kept = frames - h - (0 if tr["last"] else drop)
            snd = S.cut(tr["wave"], rate, tr["at"] + h / 24.0, kept / 24.0)
            vid = os.path.join(base, "clip_%05d.mp4" % k)
            video_file(vid, kept, snd, rate, vo)
            view.save_join(view.join_path(vid), snd[:, :int(.02 * rate)])
            view.publish_take(chain, k, lat, vid, meta)

    make()
    rows = S.report(chain)
    check("takes record the track and each clip's place",
          [r["frames"] for r in rows] == lengths
          and [round(r["at"], 4) for r in rows] ==
          [round(start + x / 24.0, 4) for x in (0, 51, 119)]
          and all(r["song"] == "a.wav" and not r["last"] for r in rows), rows)
    info = view.chain_movie(chain, gpu=False)
    total = 56 + 68 + 51
    got = view._decode_audio(info["path"], "stereo", rate)
    want = S.cut(wave, rate, start, total / 24.0)
    late, like = lag(want[0], got[0])
    check("chain movie: one unbroken piece of the track, in place",
          info["frames"] == total and abs(late) <= 1100 and like > 0.995,
          (info["frames"], late, like))
    shifted = got[:, late:] if late >= 0 else got
    # every part of the movie matches its own part of the track: no drift
    bits = [float(np.corrcoef(want[0][i:i + 8000], shifted[0][i:i + 8000])
                  [0, 1]) for i in range(0, want.shape[1] - 12000, 8000)]
    check("no drift and no join from start to end", min(bits) > 0.99, bits)
    s2, r2 = S.movie_sound(S.report(chain))
    check("the upscaled movie's piece runs to the last clip's very end",
          r2 == rate and s2.shape[1] == int(round((119 + 73) / 24.0 * rate)))
    cs = S.clip_sound(chain, 2)
    check("an upscaled clip gets its whole part, held frames and tail included",
          np.array_equal(cs[0], S.cut(wave, rate, start + 51 / 24.0,
                                      90 / 24.0)) and "a.wav" in cs[2])
    with patch.object(view, "_copy_concat", side_effect=OSError("no copy")):
        info = view.chain_movie(chain, gpu=False)
    got = view._decode_audio(info["path"], "stereo", rate)
    check("the same when the clips have to be encoded again",
          info["how"] == "encoded" and lag(want[0], got[0])[1] > 0.995)
    ending = view.end_path(view.clip_video(chain, 3))
    video_file(ending + ".mp4", 17, S.cut(wave, rate, 0, 17 / 24.0), rate, vo)
    os.replace(ending + ".mp4", ending)
    info = view.chain_movie(chain, gpu=False)
    got = view._decode_audio(info["path"], "stereo", rate)
    more = S.cut(wave, rate, start, (total + 17) / 24.0)
    check("a last clip's kept ending plays with the track running on",
          info["frames"] == total + 17 and lag(more[0], got[0])[1] > 0.995
          and got.shape[1] >= int((total + 16) / 24.0 * rate),
          (info["frames"], got.shape))
    os.remove(ending)
    info = view.chain_movie(chain, use_audio=False, gpu=False)
    check("a silent movie stays silent",
          view._decode_audio(info["path"], "stereo", rate) is None)

    make(end=start + (119 + 60) / 24.0)
    rows = S.report(chain)
    check("a clip that reaches End keeps its ending",
          [r["last"] for r in rows] == [False, False, True], rows)
    info = view.chain_movie(chain, gpu=False)
    got = view._decode_audio(info["path"], "stereo", rate)
    tail = got[:, int((total + 17 - 6) / 24.0 * rate):]
    check("and the movie is silent after End", info["frames"] == total + 17
          and np.abs(tail).max() < 0.02, (info["frames"], np.abs(tail).max()))

    make(shift=0.5)
    err = raises(ValueError, view.chain_movie, chain, True, False)
    check("a clip made for another part of the track is refused by name",
          err.startswith("Clip 2 was made for another part"), err)
    make()
    latent_file(os.path.join(root, "stage", "clip_00002.safetensors"), 73,
                hold, drop)
    view.publish_take(chain, 2, os.path.join(
        root, "stage", "clip_00002.safetensors"), view.clip_video(chain, 2),
        {"song": "a.wav", "song_at": start + 51 / 24.0})
    err = raises(ValueError, S.movie_sound, S.report(chain))
    check("an earlier clip's new length names the clips after it",
          err.startswith("Clip 3 was"), err)
    view.publish_take(chain, 1, os.path.join(
        root, "stage", "clip_00001.safetensors"), view.clip_video(chain, 1), {})
    check("a chain with a clip made without the track keeps the clips' own "
          "sound", S.movie_sound(S.report(chain)) is None
          and S.clip_sound(chain, 1) is None)


def main(root):
    install(root)
    import nxsong_pkg.nexus_song as S
    import nxsong_pkg.nexus_view as view
    import nxsong_pkg.upscale_plan as plan
    timeline_checks(S, plan)
    file_checks(S, root)
    lock_checks(S)
    movie_checks(S, view, root)
    print()
    print("FAILED: %s" % ", ".join(FAILS) if FAILS
          else "All Nexus song checks pass.")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        main(folder)
