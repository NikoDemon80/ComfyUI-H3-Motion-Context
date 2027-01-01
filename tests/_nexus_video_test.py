"""One video under a whole Nexus chain (nexus_video.py): which frames each
clip gets, worked out and read back from real files.
Needs numpy and PyAV. No torch, no ComfyUI.

    python tests/_nexus_video_test.py
"""

import json
import os
import struct
import sys
import tempfile
import types
from fractions import Fraction
from unittest.mock import patch

import av
import numpy as np

_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []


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
    """A numpy array with the few tensor methods decode_video uses."""
    def float(self):
        return self.astype(np.float32).view(T)

    def div_(self, by):
        self /= by
        return self


def install(root):
    pkg = types.ModuleType("nxvid_pkg")
    pkg.__path__ = [_PKG_DIR]
    sys.modules["nxvid_pkg"] = pkg
    fp = types.ModuleType("folder_paths")
    for kind in ("input", "output", "temp"):
        os.makedirs(os.path.join(root, kind))
        setattr(fp, "get_%s_directory" % kind,
                lambda kind=kind: os.path.join(root, kind))
    sys.modules["folder_paths"] = fp
    torch = types.ModuleType("torch")
    torch.from_numpy = lambda a: np.asarray(a).view(T)
    torch.is_tensor = lambda a: False
    sys.modules["torch"] = torch


W, H, BITS = 96, 32, 12


def picture(k):
    """Frame number k as black and white bars, so a read frame says which
    one it is after any codec."""
    pic = np.zeros((H, W, 3), np.uint8)
    for b in range(BITS):
        if k >> b & 1:
            pic[:, b * 8:b * 8 + 8] = 255
    return pic


def numbers(frames):
    """The frame number in each picture of [N, H, W, 3]."""
    bars = np.asarray(frames)[:, H // 2, 4:BITS * 8:8, 1] > 127
    return [int(sum(1 << b for b in range(BITS) if row[b])) for row in bars]


def video(path, frames, rate=24, gop=48, codec="libx264", pix="yuv420p",
          sound=False, begin=0):
    with av.open(path, "w") as c:
        s = c.add_stream(codec, rate=Fraction(rate).limit_denominator(1001))
        s.width, s.height, s.pix_fmt = W, H, pix
        s.codec_context.gop_size = gop
        a = c.add_stream("aac", rate=48000, layout="stereo") if sound else None
        for k in range(frames):
            f = av.VideoFrame.from_ndarray(picture(k), format="rgb24")
            f.pts, f.time_base = k + begin, 1 / s.codec_context.framerate
            for p in s.encode(f):
                c.mux(p)
        for p in s.encode():
            c.mux(p)
        if a is not None:       # sound that runs on for 2 s after the picture
            n = int((frames / float(rate) + 2) * 48000) // 1024
            for k in range(n):
                f = av.AudioFrame.from_ndarray(
                    np.full((2, 1024), .1, np.float32), "fltp", "stereo")
                f.sample_rate, f.pts = 48000, k * 1024
                for p in a.encode(f):
                    c.mux(p)
            for p in a.encode():
                c.mux(p)


def row(clip, frames, hold, drop, **more):
    return dict({"clip": clip, "frames": frames, "hold": hold if clip > 1 else 0,
                 "drop": drop}, **more)


def spans(V, lengths, hold, drop, start=0, total=10 ** 6):
    """[(first, count)] of every clip of a chain, each placed the way a run
    does it: from the clips that are made so far."""
    rows, out = [], []
    for k, frames in enumerate(lengths, start=1):
        out.append(V.place(start, total, rows, k, frames,
                           hold if k > 1 else 0, drop if k > 1 else 0))
        rows.append(row(k, frames, hold, drop))
    return out


def span_checks(V):
    # clip lengths, hold, Geiru drop, Start, video length -> (first, count)
    table = [
        ("one clip", [124], 22, 0, 0, 240, [(0, 124)]),
        ("the example in the docs", [124, 124, 124], 22, 0, 0, 999,
         [(0, 124), (102, 124), (204, 124)]),
        ("with Geiru drop", [124, 124, 124], 22, 17, 0, 999,
         [(0, 124), (85, 124), (170, 124)]),
        ("with Start", [124, 124], 22, 0, 36, 999, [(36, 124), (138, 124)]),
        ("every clip its own length", [175, 90, 141, 73], 39, 17, 5, 999,
         [(5, 175), (124, 90), (158, 141), (243, 73)]),
        ("the smallest and largest hold", [73, 73], 5, 0, 0, 999,
         [(0, 73), (68, 73)]),
        ("", [124, 124], 56, 17, 0, 999, [(0, 124), (51, 124)]),
        ("a video that ends with clip 2", [124, 124], 22, 0, 0, 226,
         [(0, 124), (102, 124)]),
        ("one frame short: the last clip's reference is 17k+5 of what is left",
         [124, 124], 22, 0, 0, 225, [(0, 124), (102, 107)]),
        ("a video shorter than clip 1", [124], 22, 0, 0, 100, [(0, 90)]),
    ]
    for name, lengths, hold, drop, start, total, want in table:
        got = spans(V, lengths, hold, drop, start, total)
        check("frames: %s %s hold %d drop %d" % (name, lengths, hold, drop),
              got == want, got)
    for hold in (5, 22, 39, 56):
        for drop in (0, 17):
            lengths = [175, 141, 192, 124, 226]
            got = spans(V, lengths, hold, drop, 7)
            kept = []
            for k, (first, count) in enumerate(got):
                a = first + (hold if k else 0)
                kept += range(a, first + count - drop)
            check("hold %d, drop %d: the kept frames run on, none twice, none "
                  "left out" % (hold, drop),
                  kept == list(range(7, 7 + len(kept))) and len(kept) > 400)
    err = raises(ValueError, spans, V, [124, 124], 22, 0, 0, 128)
    check("no new frame left for clip 2: refused, and says what to do",
          "Clip 1 reaches the end" in err and "nothing left for clip 2" in err, err)
    check("17 new frames are enough", spans(V, [124, 124], 22, 0, 0, 141)[1] == (102, 39))
    rows = [row(1, 124, 22, 17), row(2, 124, 22, 17)]
    check("with Geiru drop, a clip that only makes the clip before's last 17 "
          "again is refused", "nothing left for clip 3" in raises(
              ValueError, V.place, 0, 225, rows, 3, 124, 22, 17))
    check("and the first length with more than that isn't",
          V.place(0, 226, rows, 3, 124, 22, 17) == (170, 56))
    check("Start past the end", "Start (20.00s)" in raises(
        ValueError, V.place, 480, 240, [], 1, 124, 0, 0))
    err = raises(FileNotFoundError, V.place, 0, 999, [row(1, 124, 0, 0)], 3, 124, 22, 0)
    check("a gap in the chain is named", "on the video track: clip 2 is not in "
          "the chain" in err, err)
    made = [row(k, 124, 22, 0) for k in (1, 2, 3)]
    check("a clip made again keeps its place, whatever comes after it",
          V.place(0, 999, made, 2, 124, 22, 0) == (102, 124))
    made[1]["frames"] = 90
    check("a clip made again 34 frames shorter moves the next one 34 earlier",
          V.place(0, 999, made, 3, 124, 22, 0) == (170, 124))


def read_checks(V, R, root):
    """The pictures themselves, against one read of the whole video."""
    def whole(path):
        with av.open(path) as c:
            return numbers(R.read_frames(c, c.streams.video[0], 5000))

    files = [("%g fps" % fps, "r%g.mp4" % fps, fps, {})
             for fps in (12, 23.976, 24, 25, 29.97, 30, 48, 50, 59.94, 60)]
    files += [("MKV", "m.mkv", 24, {}),
              ("one keyframe in the whole file", "g.mp4", 30, {"gop": 9999}),
              ("sound longer than the picture", "s.mp4", 24, {"sound": True}),
              ("a video that starts late", "l.mkv", 24, {"begin": 50}),
              ("AVI", "a.avi", 24, {"codec": "mpeg4", "gop": 12}),
              ("GIF", "a.gif", 10, {"codec": "gif", "pix": "rgb8"})]
    lengths, hold, drop, start = [90, 73, 107, 73], 22, 17, 9
    for name, file, fps, how in files:
        path = os.path.join(root, "input", file)
        video(path, int(round(11 * fps)), fps, **how)
        all_, total = whole(path), V.length(path)
        check("%s: length() is how many frames a full read gives" % name,
              total == len(all_), (total, len(all_)))
        parts = []
        for first, count in spans(V, lengths, hold, drop, start, total):
            got, sound = R.decode_video(file, count, want_audio=False, first=first)
            parts.append(numbers(np.asarray(got) * 255))
            if parts[-1] != all_[first:first + count]:
                check("%s: frames %d on" % (name, first), False, parts[-1][:8])
        check("%s: every clip's part is that part of the video" % name,
              [len(p) for p in parts] == lengths)
        check("%s: held frames are the ones the clip before ended on" % name,
              all(b[:hold] == a[len(a) - drop - hold:len(a) - drop]
                  for a, b in zip(parts, parts[1:])))
        kept = parts[0][:-drop] + [f for p in parts[1:] for f in p[hold:-drop]]
        check("%s: the kept frames in a row are the video, uncut" % name,
              kept == all_[start:start + len(kept)])
    check("24 fps: source frame n is frame n", whole(
        os.path.join(root, "input", "r24.mp4"))[:200] == list(range(200)))

    # a part far into a long video is not reached by reading all of it
    path = os.path.join(root, "input", "long.mp4")
    video(path, 3000, 24, gop=24)
    seen = []
    with av.open(path) as c:
        vs = c.streams.video[0]

        class Counted:
            def decode(self, s):
                for f in c.decode(s):
                    seen.append(1)
                    yield f

            def seek(self, *a, **k):
                return c.seek(*a, **k)
        got = numbers(R.read_frames(Counted(), vs, 124, 2800))
    check("124 frames from 2800 of 3000 decode only those and what is before "
          "them up to a keyframe", got == list(range(2800, 2924))
          and len(seen) <= 124 + 24 + 2, len(seen))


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


def chain_checks(V, R, P, S, view, root):
    """The panel's state to the H3 node's inputs, down a real chain folder."""
    def state(**more):
        return dict({"mode": "ref", "chain_folder": "v", "user_prompt": "x",
                     "context_length": 22, "frames": 90, "clip_index": 1,
                     "video_track": "s.mp4", "video_start": 0.5}, **more)
    weights = {"clip": 1, "vae": 2, "audio_vae": 3, "loras": []}

    def run(clip, frames=90, **more):
        """(what the take keeps, the frames H3's node is given, the prompt
        key) of one clip."""
        s = P.settings(state(clip_index=clip, frames=frames, **more))
        kept = V.prepare(s)
        got = R.load_reference_set(s["refs"], s["frames"])
        check("clip %d: one track entry, no sound" % clip,
              got["ref_video_audios"][-1] is None)
        lat = os.path.join(root, "stage", "clip_%05d.safetensors" % clip)
        latent_file(lat, frames, s["hold"] if clip > 1 else 0, 0)
        mp4 = lat[:-12] + ".mp4"
        open(mp4, "wb").close()
        view.publish_take("v", clip, lat, mp4, kept)
        return kept, numbers(got["ref_videos"][-1] * 255), \
            P.cond_key(s, {"loras": []}, clip > 1, weights)

    a, b, c = run(1), run(2), run(3, 73)
    check("three clips get 12 to 101, 80 to 169, 148 to 220",
          [x[1] for x in (a, b, c)] == [list(range(12, 102)), list(range(80, 170)),
                                        list(range(148, 221))])
    check("each clip encodes its own prompt, and a new seed doesn't",
          len({a[2], b[2], c[2]}) == 3 and run(3, 73, seed=5)[2] == c[2])
    places = [(r["video"], r["video_first"]) for r in S.report("v")]
    check("takes keep the video and the place",
          places == [("s.mp4", 12), ("s.mp4", 80), ("s.mp4", 148)], places)
    run(2, 107)
    s = P.settings(state(clip_index=3, frames=73))
    check("after clip 2 is made 17 frames longer, clip 3 belongs 17 later",
          V.prepare(s)["video_first"] == 165
          and S.report("v")[2]["video_first"] == 148)

    own = [{"name": "r24.mp4", "use_audio": True}, {"name": "r30.mp4", "enabled": False}]
    s = P.settings(state(ref_videos=own))
    V.prepare(s)
    check("your own reference videos come first and are read as before",
          [v["name"] for v in s["refs"]["ref_videos"]] == ["r24.mp4", "s.mp4"]
          and "first" not in s["refs"]["ref_videos"][0])
    check("no room for a fourth video", "Switch one off" in raises(
        ValueError, V.prepare, P.settings(state(ref_videos=["a", "b", "c"]))))
    check("other modes leave it alone", V.prepare(
        P.settings(state(mode="t2v", video_track="gone.mp4"))) == {})
    check("a missing file is named", "gone.mp4" in raises(
        FileNotFoundError, V.prepare, P.settings(state(video_track="gone.mp4"))))
    open(os.path.join(root, "output", "x.mp4"), "wb").close()
    check("no way out of the input folder", raises(
        FileNotFoundError, V.info, "../output/x.mp4") != "")

    import nxvid_pkg.nexus_enhance as E
    told = E.reference_inventory(state(ref_videos=own))
    check("the enhancer is told its number", "<Video 2> video clip: the video "
          "this whole film follows" in told and "<Video 3>" not in told, told)

    # a workflow from before: nothing in it, nothing done
    old = state(ref_videos=own)
    del old["video_track"], old["video_start"]
    s = P.settings(old)
    check("an old workflow: the same references, no track, nothing recorded",
          s["refs"]["ref_videos"] == [{"name": "r24.mp4", "use_audio": True}]
          and V.prepare(s) == {} and V.listed(old) == own)
    args = []
    with patch.object(R, "read_frames", lambda c, vs, n, first=0:
                      args.append((n, first)) or np.zeros((n, 2, 2, 3), np.uint8)):
        R.decode_video("r24.mp4", 124, want_audio=False)
        R.decode_video("r24.mp4", 500, want_audio=False)
    check("and a reference video is read from its start at the old length",
          args == [(124, 0), (260, 0)], args)


def main(root):
    install(root)
    import nxvid_pkg.nexus_video as V
    import nxvid_pkg.nexus_refs as R
    import nxvid_pkg.nexus_pipeline as P
    import nxvid_pkg.nexus_song as S
    import nxvid_pkg.nexus_view as view
    span_checks(V)
    read_checks(V, R, root)
    chain_checks(V, R, P, S, view, root)
    print()
    print("FAILED: %s" % ", ".join(FAILS) if FAILS
          else "All Nexus video track checks pass.")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        main(folder)
