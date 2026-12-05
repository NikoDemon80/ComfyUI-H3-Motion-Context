"""Chain folders, clip state and the joined movie for H3 Chain Upscale.

Numpy only, no ComfyUI or torch.

    python tests/_upscale_plan_test.py
"""

import importlib.util
import json
import os
import struct
import tempfile
import time

import numpy as np

path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                    "upscale_plan.py")
spec = importlib.util.spec_from_file_location("upscale_plan", path)
plan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plan)

RATE = 32000
CLIP_LENGTHS = (73, 124, 175, 226, 277, 328, 379)


def touch(folder, name):
    p = os.path.join(folder, name)
    open(p, "wb").close()
    return p


def test_chain_folder_rules():
    with tempfile.TemporaryDirectory() as d:
        touch(d, "clip_00001.safetensors")
        touch(d, "clip_00002.safetensors")
        touch(d, "clip_00003_.safetensors")    # auto save, never a slot
        touch(d, "clip_00005.safetensors")     # after a gap
        touch(d, "notes.txt")
        found = plan.chain_clips(d)
        assert sorted(found) == [1, 2, 5], sorted(found)
        assert plan.chain_length(found) == 2
        time.sleep(0.02)
        newer = touch(d, "take2_00002.safetensors")
        assert plan.chain_clips(d)[2] == newer, "newest file must win"
    assert plan.chain_clips(os.path.join(d, "gone")) == {}


def test_upscale_folder_as_a_chain():
    with tempfile.TemporaryDirectory() as d:
        def clip(index, previous=None, done=True, blended=True):
            folder = plan.clip_dir(d, index)
            os.makedirs(folder, exist_ok=True)
            touch(folder, "latent.safetensors")
            plan.write_json(os.path.join(folder, "manifest.json"), {
                "latent_done": done, "blended": blended and index > 1,
                "previous": previous})

        clip(1)
        clip(2, plan.stamp(plan.clip_latent(d, 1)))
        clip(3, plan.stamp(plan.clip_latent(d, 2)))
        found = plan.chain_clips(d)
        assert found == {i: plan.clip_latent(d, i) for i in (1, 2, 3)}
        clip(3, "an older clip 2")
        assert sorted(plan.chain_clips(d)) == [1, 2], "stale head not read"
        clip(3, plan.stamp(plan.clip_latent(d, 2)), done=False)
        assert sorted(plan.chain_clips(d)) == [1, 2], "partial not read"
        clip(3, plan.stamp(plan.clip_latent(d, 2)), blended=False)
        assert sorted(plan.chain_clips(d)) == [1, 2], "unblended not read"
        touch(d, "clip_00001.safetensors")
        assert sorted(plan.chain_clips(d)) == [1], "numbered slots win"


def test_names_and_scales():
    assert plan.upscale_folder_name("h3_context") == "h3_context"
    assert plan.upscale_folder_name("shots\\ep1/take 2") == "shots_ep1_take_2"
    assert plan.upscale_folder_name("") == "chain"
    assert [plan.parse_scale(s, 2.5) for s in plan.SCALES] == \
        [1.0, 1.5, 2.0, 3.0, 4.0, 2.5]
    assert plan.parse_scale("Custom", "2.333") == 2.33
    assert plan.scale_key(plan.parse_scale("Custom", 2.0)) == \
        plan.scale_key(plan.parse_scale("2x")) == "2x", \
        "2x typed as Custom is the same scale as 2x picked"
    assert plan.scale_key(2.25) == "2.25x"
    for label, custom in (("5x", None), ("Custom", None), ("Custom", 4.5),
                          ("Custom", 1.0), ("Custom", "x")):
        try:
            plan.parse_scale(label, custom)
        except ValueError:
            pass
        else:
            raise AssertionError("bad scale accepted: %r %r"
                                 % (label, custom))


def test_clip_state():
    settings = {"scale": "2x", "refine": True}
    good = {"latent_done": True, "settings": settings, "source": "a",
            "previous": "p", "blended": True}
    assert plan.latent_valid(good, settings, "a", "p")
    assert not plan.latent_valid(good, {"scale": "3x"}, "a", "p")
    assert not plan.latent_valid(good, settings, "b", "p"), "low-res redone"
    assert not plan.latent_valid(good, settings, "a", "q"), "previous redone"
    assert not plan.latent_valid({}, settings, "a", "p")
    with tempfile.TemporaryDirectory() as d:
        mp4 = touch(d, "x.mp4")
        m = {"mp4_done": True, "mp4_key": {"codec": "H.264"}}
        assert plan.mp4_valid(m, {"codec": "H.264"}, mp4)
        assert not plan.mp4_valid(m, {"codec": "H.265"}, mp4)
        assert not plan.mp4_valid(m, {"codec": "H.264"}, mp4 + "x")


def test_join_problems():
    s = ["s1", "s2", "s3"]
    ok = [{"latent_done": True, "mp4_done": True},
          {"latent_done": True, "mp4_done": True, "blended": True,
           "previous": "s1"},
          {"latent_done": True, "mp4_done": True, "blended": True,
           "previous": "s2"}]
    assert plan.join_problems(ok, s) == ([], [])
    stale = [dict(m) for m in ok]
    stale[2]["previous"] = "old"
    assert plan.join_problems(stale, s) == ([], [3])
    lone = [dict(m) for m in ok]
    lone[1]["blended"] = False
    assert plan.join_problems(lone, s) == ([], [2])
    gone = [dict(m) for m in ok]
    gone[0]["mp4_done"] = False
    assert plan.join_problems(gone, s) == ([1], [])
    assert plan.join_problems(ok, ["s1", None, "s3"])[0] == [2]


def test_picture_spans():
    spans = plan.picture_spans([124, 124, 124], 22)
    assert spans == [(0, 102), (0, 102), (0, 124)]
    assert plan.picture_spans([124], 22) == [(0, 124)]
    try:
        plan.picture_spans([40], 22)
    except ValueError:
        pass
    else:
        raise AssertionError("too short accepted")


def tone(frames, freq, rate=RATE, start_frame=0):
    """A stereo tone on the chain timeline, so overlapping clips agree."""
    n = plan.samples_for(frames, rate)
    t0 = plan.samples_for(start_frame, rate)
    t = (np.arange(n) + t0) / float(rate)
    mono = np.sin(2 * np.pi * freq * t).astype(np.float32)
    return np.stack([mono, mono * 0.5])


def test_soundtrack_length_and_sync():
    for frames in CLIP_LENGTHS:
        for overlap in (5, 22, 39, 56):
            if overlap * 2 >= frames:
                continue
            counts = [frames] * 4
            waves = [np.zeros((2, plan.samples_for(f, RATE)), np.float32)
                     for f in counts]
            out = plan.chain_soundtrack(waves, counts, overlap, RATE)
            total = sum(e - s for s, e in plan.picture_spans(counts, overlap))
            assert out.shape == (2, plan.samples_for(total, RATE)), \
                (frames, overlap, out.shape)


def test_soundtrack_is_seamless_when_clips_agree():
    # every clip is a slice of one continuous signal, so the joined
    # soundtrack must be that signal unchanged, fade included
    frames, overlap = 124, 22
    counts = [frames] * 3
    starts = [0, frames - overlap, 2 * (frames - overlap)]
    waves = [tone(frames, 220.0, start_frame=s) for s in starts]
    out = plan.chain_soundtrack(waves, counts, overlap, RATE)
    total = sum(e - s for s, e in plan.picture_spans(counts, overlap))
    want = tone(total, 220.0)
    assert np.max(np.abs(out - want)) < 1e-3, np.max(np.abs(out - want))


def test_soundtrack_cuts_where_the_chain_continues():
    # clip 1 is all 1.0, clip 2 all 2.0: the movie must hold 1.0 up to
    # the end of clip 1 (less the fade) and 2.0 after it
    frames, overlap = 124, 22
    a = np.ones((2, plan.samples_for(frames, RATE)), np.float32)
    b = np.full((2, plan.samples_for(frames, RATE)), 2.0, np.float32)
    out = plan.chain_soundtrack([a, b], [frames, frames], overlap, RATE)
    end_a = plan.samples_for(frames, RATE)
    fade = int(round(plan.FADE_MS * RATE / 1000.0))
    assert np.all(out[:, :end_a - fade] == 1.0)
    assert np.all(out[:, end_a:] == 2.0)
    ramp = out[0, end_a - fade:end_a]
    assert np.all(np.diff(ramp) > 0) and 1.0 < ramp[0] < ramp[-1] < 2.0


def test_stereo_and_fit():
    mono = np.ones((1, 10), np.float32)
    assert plan.stereo(mono).shape == (2, 10)
    assert plan.stereo(np.ones((6, 10), np.float32)).shape == (2, 10)
    assert plan.fit_length(mono, 4).shape == (1, 4)
    padded = plan.fit_length(mono, 14)
    assert padded.shape == (1, 14) and padded[0, -1] == 0.0


def test_json_roundtrip():
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "m.json")
        assert plan.read_json(p) == {}
        plan.write_json(p, {"a": [1, 2]})
        assert plan.read_json(p) == {"a": [1, 2]}
        assert not os.path.exists(p + ".tmp")
        assert plan.stamp(p) and plan.stamp(p + "x") is None


def write_header(path, header):
    raw = json.dumps(header).encode()
    with open(path, "wb") as handle:
        handle.write(struct.pack("<Q", len(raw)) + raw)


def test_latent_video_steps():
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "a.safetensors")
        write_header(p, {"video": {"shape": [1, 24, 52, 4, 6]},
                         "audio": {"shape": [1, 32, 2, 292]}})
        assert plan.latent_video_steps(p) == 52
        write_header(p, {"video": {"shape": [24, 37, 4, 6]}})
        assert plan.latent_video_steps(p) == 37, "unbatched"
        write_header(p, {"audio": {"shape": [1, 32, 2, 292]}})
        for bad in (p, os.path.join(d, "empty")):
            open(os.path.join(d, "empty"), "wb").close()
            try:
                plan.latent_video_steps(bad)
            except ValueError:
                pass
            else:
                raise AssertionError("accepted %s" % bad)


def test_chain_kind_list_and_frames():
    with tempfile.TemporaryDirectory() as d:
        low = os.path.join(d, "h3_context")
        os.makedirs(low)
        write_header(os.path.join(low, "clip_00001.safetensors"),
                     {"video": {"shape": [1, 24, 37, 34, 60]}})
        write_header(os.path.join(low, "clip_00002.safetensors"),
                     {"video": {"shape": [1, 24, 37, 34, 60]}})
        assert plan.latent_video_shape(
            os.path.join(low, "clip_00001.safetensors")) == (37, 34, 60)
        up = os.path.join(d, "renders", "pass1")
        os.makedirs(os.path.join(up, "clip_00001", "frames"))
        write_header(plan.clip_latent(up, 1),
                     {"video": {"shape": [1, 24, 37, 68, 120]}})
        plan.write_json(os.path.join(up, "clip_00001", "manifest.json"),
                        {"latent_done": True})
        with open(os.path.join(up, "clip_00001", "frames", "00000000.png"),
                  "wb") as handle:
            handle.write(b"x" * 1000)
        assert plan.chain_kind(low)[0] == "lowres"
        assert plan.chain_kind(up)[0] == "upscale"
        assert plan.chain_kind(d) == (None, {})
        found = plan.list_chains(d)
        assert found == [
            {"path": "h3_context", "kind": "lowres", "clips": 2},
            {"path": "renders/pass1", "kind": "upscale", "clips": 1}], found
        assert plan.list_chains(d, depth=1) == [found[0]], "depth limit"
        assert plan.frames_bytes(up) == 1000
        assert plan.frames_bytes(os.path.join(d, "gone")) == 0


def test_recorded_pin():
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "clip_00002.safetensors")
        write_header(p, {"video": {"shape": [1, 24, 37, 4, 6]},
                         "__metadata__": {"format": "h3_motion_context_av_v1",
                                          "pin_frames": "22"}})
        assert plan.latent_pin(p) == 22
        assert plan.latent_video_shape(p) == (37, 4, 6), "metadata ignored"
        write_header(p, {"video": {"shape": [1, 24, 37, 4, 6]}})
        assert plan.latent_pin(p) is None


def write_tensor(path, name, array, dtype):
    """A one-tensor safetensors file, written by hand."""
    if dtype == "BF16":
        bits = np.ascontiguousarray(array, dtype=np.float32).view(np.uint32)
        data = (bits >> 16).astype("<u2").tobytes()
    else:
        np_type = {"F32": "<f4", "F16": "<f2"}[dtype]
        data = np.ascontiguousarray(array).astype(np_type).tobytes()
    header = {name: {"dtype": dtype, "shape": list(array.shape),
                     "data_offsets": [0, len(data)]},
              "__metadata__": {"format": "test"}}
    raw = json.dumps(header).encode()
    with open(path, "wb") as handle:
        handle.write(struct.pack("<Q", len(raw)) + raw + data)


def test_frame_zero_from_the_file():
    rng = np.random.default_rng(3)
    video = rng.standard_normal((1, 24, 7, 4, 6)).astype(np.float32)
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "clip_00001.safetensors")
        for dtype, tol in (("F32", 0.0), ("F16", 2e-3), ("BF16", 2e-2)):
            write_tensor(p, "video", video, dtype)
            got = plan.latent_first_step(p)
            assert got.shape == (24, 4, 6) and got.dtype == np.float32
            assert np.max(np.abs(got - video[0, :, 0])) <= tol + 1e-6, dtype
        write_tensor(p, "audio", video, "F32")
        try:
            plan.latent_first_step(p)
        except ValueError:
            pass
        else:
            raise AssertionError("a file with no video was read")
    factors = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]] + [[0.0, 0.0, 0.0]] * 22
    step = np.zeros((24, 2, 3), np.float32)
    step[0] = 1.0
    step[1] = -1.0
    rgb = plan.preview_rgb(step, factors, [0.0, 0.0, 0.0])
    assert rgb.shape == (2, 3, 3) and rgb.dtype == np.uint8
    assert tuple(rgb[0, 0]) == (255, 0, 128), tuple(rgb[0, 0])


def test_timeline_start():
    assert plan.timeline_start([], 7) == 0
    assert plan.timeline_start([37, 37], 7) == 60
    # 175, 124 frames then this clip: 52 - 7 + 37 - 7
    assert plan.timeline_start([52, 37], 7) == 75
    try:
        plan.timeline_start([37, 12], 7)
    except ValueError:
        pass
    else:
        raise AssertionError("too short accepted")


class Thing:
    pass


def test_fingerprint():
    a = {"x": np.arange(5, dtype=np.float32), "y": [1, "b", None]}
    b = {"y": [1, "b", None], "x": np.arange(5, dtype=np.float32)}
    assert plan.fingerprint(a) == plan.fingerprint(b), "key order"
    c = dict(a, x=np.arange(5, dtype=np.float32) + 1)
    assert plan.fingerprint(a) != plan.fingerprint(c), "content"
    assert plan.fingerprint(np.zeros(4)) != plan.fingerprint(np.zeros(5))
    # objects count by type, never by memory address
    assert plan.fingerprint(Thing()) == plan.fingerprint(Thing())
    assert plan.fingerprint(test_fingerprint) != plan.fingerprint(
        test_timeline_start), "functions by name"
    big = np.arange(100, dtype=np.float32)
    tail_changed = big.copy()
    tail_changed[-1] = -1
    assert plan.fingerprint(big, head=10) == \
        plan.fingerprint(tail_changed, head=10)
    assert plan.fingerprint(big) != plan.fingerprint(tail_changed)


def test_separate_clips():
    # clips made on their own record a pin of 0, and are found
    with tempfile.TemporaryDirectory() as d:
        meta = {"format": "h3_motion_context_av_v1"}
        for i, pin in ((1, "0"), (2, "22"), (3, "0"), (4, None)):
            m = dict(meta)
            if pin is not None:
                m["pin_frames"] = pin
            write_header(os.path.join(d, "clip_%05d.safetensors" % i),
                         {"video": {"shape": [1, 24, 37, 4, 6]},
                          "__metadata__": m})
        kind, found = plan.chain_kind(d)
        assert plan.unchained_clips(kind, found, 4) == [3]
        assert plan.unchained_clips("upscale", found, 4) == []
        assert plan.chain_pin(kind, found, 4)[1], "chained refuses clip 3"
    # an upscale of separate clips is read by a second pass, unblended
    with tempfile.TemporaryDirectory() as d:
        for i in (1, 2):
            folder = plan.clip_dir(d, i)
            os.makedirs(folder)
            touch(folder, "latent.safetensors")
            plan.write_json(os.path.join(folder, "manifest.json"), {
                "latent_done": True, "blended": False, "previous": None,
                "settings": {"joins": plan.SEPARATE} if i > 1 else {}})
        assert sorted(plan.chain_clips(d)) == [1, 2]
    # nothing to blend: only missing clips stop the movie
    s = ["s1", "s2"]
    ms = [{"latent_done": True, "mp4_done": True},
          {"latent_done": True, "mp4_done": True, "blended": False}]
    assert plan.join_problems(ms, s) == ([], [2])
    assert plan.join_problems(ms, s, separate=True) == ([], [])
    # the soundtrack: each clip's own sound end to end, as long as the
    # picture, cut exactly at each clip's first frame
    counts = (73, 124, 49)
    waves = [np.full((2, plan.samples_for(f, RATE) + extra), k + 1.0,
                     np.float32)
             for k, (f, extra) in enumerate(zip(counts, (0, 50, -30)))]
    out = plan.separate_soundtrack(waves, counts, RATE)
    assert out.shape == (2, plan.samples_for(sum(counts), RATE))
    at = 0
    for k, f in enumerate(counts):
        end = plan.samples_for(at + f, RATE)
        part = out[:, plan.samples_for(at, RATE):end]
        if k == 2:
            # clip 3's sound was 30 samples short: padded with silence
            assert (part[:, :-30] == 3).all() and (part[:, -30:] == 0).all()
        else:
            assert (part == k + 1).all(), k
        at += f
    assert plan.parse_scale("1x") == plan.SAME_SIZE == 1.0
    assert plan.scale_key(1.0) == "1x"


if __name__ == "__main__":
    for name, value in list(globals().items()):
        if name.startswith("test_"):
            value()
            print("ok", name)
    print("upscale plan test passed")
