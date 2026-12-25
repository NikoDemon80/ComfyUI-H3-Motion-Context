"""H3 Chain Upscale at 48 fps, end to end with fakes.

Uses _upscale_node_test.py's fakes: upscale, refine, decode and encode
record what they were asked to do, and the 48 fps smoothing is a fake
that puts a marker between each pair. Checks the node's own logic: twice
the frames per clip, the movie's cut twice as far in, the quick movie
still copied, clips at another rate re-encoded and not upscaled again,
the movie the slow way when clips are mixed, and a missing model refused.

Numpy only, no ComfyUI or torch.

    python tests/_frame_rate_node_test.py
"""

import importlib.util
import os
import sys
import tempfile

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "upscale_node_test", os.path.join(_TESTS_DIR, "_upscale_node_test.py"))
t = importlib.util.module_from_spec(spec)
sys.modules["upscale_node_test"] = t
spec.loader.exec_module(t)

MODEL = "rife_v4.26_heavy.safetensors"


def mp4s(name):
    return [c for c in t.CALLS if c[0] == "mp4" and c[1] == name]


def main():
    outdir = tempfile.mkdtemp()
    up = t.install(outdir)
    node = up.MiniMaxH3ChainUpscale()
    frames = t.make_chain(outdir, 3)
    assert frames == 124
    root = os.path.join(outdir, "h3_chain_upscale", "h3_context")

    base = dict(vae="vae", chain_folder="h3_context", output_folder="",
                pin_length="22", upscale_model="u", scale="2x",
                custom_scale=2.0, refine=True, make_video=True,
                sound="chain audio", codec="H.264", crf=14,
                encoder_speed="slow", audio_kbps="320", keep_frames=True,
                gpu_encode=False, make_movie=False, run_upscale=True, token_budget=70000,
                tile_overlap=64, min_tile_size=256, blend_curve="smooth",
                sampler_name="euler", start_noise=63.0, upscale_steps=4,
                model="m", conditioning=[["c", {}]], audio_vae="avae",
                unique_id="7", frame_rate="48", smooth_model=MODEL)

    def run(index, **kw):
        args = dict(base, clip_index=index)
        args.update(kw)
        return node.run(**args)

    def key(**kw):
        k = {"codec": "H.264", "crf": 14, "encoder_speed": "slow",
             "audio_kbps": "320", "gpu_encode": False,
             "sound": "chain audio", "frame_rate": "48",
             "smooth_model": MODEL}
        k.update(kw)
        if k.get("frame_rate") != "48":
            k.pop("smooth_model", None)
        return k

    cut = frames - 22                          # 102: no Geiru drop

    # every clip at 48: twice the frames, the cut keyframe twice as far in
    for i in (1, 2, 3):
        run(i)
    for i in (1, 2, 3):
        name = "clip_%05d.mp4" % i
        assert [c[2] for c in mp4s(name)] == [frames * 2], mp4s(name)
        seen = [f for f in t.FPS_SEEN if f[0] == name]
        assert seen == [(name, 48, [cut * 2])], seen
        m = up.plan.read_json(os.path.join(root, "clip_%05d" % i,
                                           "manifest.json"))
        assert m["frames"] == frames, "frames on disk stay 24 fps"
        assert m["fps"] == 48 and m["cut_at"] == cut and \
            m["keyframes"] == [cut * 2], m
        assert m["mp4_key"]["frame_rate"] == "48" and \
            m["mp4_key"]["smooth_model"] == MODEL, m["mp4_key"]
    assert t.SMOOTHED == [MODEL] * 3, t.SMOOTHED
    assert t.LABELS == ["clip 1", "clip 2", "clip 3"], t.LABELS
    decodes = len([c for c in t.CALLS if c[0] == "decode"])
    print("clips at 48: %d frames each, cut keyframe at %d, frames on disk "
          "still 24" % (frames * 2, cut * 2))

    st = up.chain_status("h3_context", key())
    assert st["done"] == [1, 2, 3] and st["movie_ready"], st
    assert st["movie_copy_problem"] is None, st["movie_copy_problem"]
    assert {v["fps"] for v in st["videos"]["clips"].values()} == {48}

    # the quick movie still copies, cut twice as far in
    out = up.MiniMaxH3ChainUpscale().run(**dict(base, clip_index=1,
                                                make_movie=True))
    movie = os.path.basename(out["result"][0])
    assert t.COPIES[-1] == [("clip_00001.mp4", 0, cut * 2),
                            ("clip_00002.mp4", 0, cut * 2),
                            ("clip_00003.mp4", 0, None)], t.COPIES[-1]
    total = cut * 2 + frames
    assert mp4s(movie)[-1][2] == total * 2 and \
        mp4s(movie)[-1][4] == "copy", mp4s(movie)
    assert (movie, 48, "copy") in t.FPS_SEEN
    st = up.chain_status("h3_context", key())
    assert st["movie_state"] == "current", st["movie_state"]
    assert st["videos"]["movie"]["fps"] == 48
    assert st["videos"]["movie"]["joins"] == [cut * 2, cut * 4], \
        st["videos"]["movie"]["joins"]
    print("movie at 48: copied in seconds, %d frames, same length as the "
          "%d frame 24 fps movie, joins marked at %s" % (
              total * 2, total, st["videos"]["movie"]["joins"]))

    # back to 24: re-encode only, nothing upscaled or refined again
    st = up.chain_status("h3_context", key(frame_rate="24"))
    assert [s["state"] for s in st["states"]] == ["encode"] * 3, st["states"]
    assert st["movie_state"] == "stale", st["movie_state"]
    assert st["states"][0]["was"]["frame_rate"] == "48"
    refines = len([c for c in t.CALLS if c[0] == "refine"])
    run(2, frame_rate="24")
    assert len([c for c in t.CALLS if c[0] == "refine"]) == refines, \
        "a frame rate change must not refine again"
    again = [c for c in t.CALLS if c[0] == "decode"][decodes:]
    assert all(c[1] == c[2] for c in again), \
        "frames were kept, so no frame is decoded again: %s" % again
    assert t.FPS_SEEN[-1] == ("clip_00002.mp4", 24, [cut]), t.FPS_SEEN[-1]
    assert [c[2] for c in mp4s("clip_00002.mp4")][-1] == frames
    print("rate change: clip 2 re-encoded at 24 from its kept frames, "
          "not upscaled again")

    # the 48 fps movie is still current: clip 2's upscale did not change,
    # only its own video, and the movie was copied from the 48 fps one
    st = up.chain_status("h3_context", key())
    assert st["movie_state"] == "current", st["movie_state"]
    # mixed clips, movie asked at 48: made the slow way, smoothed across
    # the joins in one long run
    os.remove(os.path.join(root, movie))
    st = up.chain_status("h3_context", key())
    assert st["movie_ready"] and "clip 2 was made with other Video " \
        "settings" == st["movie_copy_problem"], st["movie_copy_problem"]
    before = len(t.SMOOTHED)
    up.MiniMaxH3ChainUpscale().run(**dict(base, clip_index=1,
                                          make_movie=True))
    assert t.SMOOTHED[before:] == [MODEL], t.SMOOTHED[before:]
    assert t.LABELS[-1] == "movie", t.LABELS
    assert mp4s(movie)[-1][2] == total * 2 and \
        mp4s(movie)[-1][4] == "libx264", mp4s(movie)[-1]
    assert t.FPS_SEEN[-1][:2] == (movie, 48), t.FPS_SEEN[-1]
    print("mixed rates: the 48 fps movie made the slow way, %d frames"
          % (total * 2))

    # with Geiru drop the cut moves, and doubles too
    run(2, geiru_drop_last="17")
    assert t.FPS_SEEN[-1] == ("clip_00002.mp4", 48,
                              [(frames - 22 - 17) * 2]), t.FPS_SEEN[-1]
    print("Geiru drop at 48: cut keyframe at %d" % ((frames - 39) * 2))

    # a missing model stops the run before anything is made
    count = len(t.CALLS)
    try:
        run(1, smooth_model="missing.safetensors")
    except ValueError as e:
        assert "missing.safetensors" in str(e), str(e)
    else:
        raise AssertionError("a missing model was not refused")
    assert len(t.CALLS) == count, "nothing should run with no model"
    # at 24 the model is not needed at all
    run(1, frame_rate="24", smooth_model="missing.safetensors")
    print("missing model: refused at 48 before anything runs, not needed "
          "at 24")

    # the panel's settings: 24 records nothing, 48 the rate and model
    assert "frame_rate" not in up._mp4_key(key(frame_rate="24"))
    assert up._mp4_key(key())["smooth_model"] == MODEL
    assert up._mp4_key(dict(key(), smooth_model=None)) is None

    # sharpening: recorded with each clip's video, and changing it only
    # makes the video again from the kept frames
    import json
    sharp = len(t.SHARPENED)
    run(3, sharpen=0.35)
    assert t.SHARPENED[sharp:] == ["0.35"], t.SHARPENED[sharp:]
    with open(up._manifest_path(root, 3)) as f:
        made = json.load(f)["mp4_key"]
    assert made.get("sharpen") == "0.35", made
    sharp_key = dict(key(), sharpen="0.35")
    assert up._mp4_key(sharp_key)["sharpen"] == "0.35"
    assert "sharpen" not in up._mp4_key(dict(key(), sharpen=0))
    assert up.chain_status("h3_context", sharp_key)["states"][2]["state"] == "done"
    st = up.chain_status("h3_context", key())
    assert st["states"][2]["state"] == "encode", st["states"][2]
    refines = len([c for c in t.CALLS if c[0] == "refine"])
    sharp = len(t.SHARPENED)
    run(3, sharpen=0)
    assert len([c for c in t.CALLS if c[0] == "refine"]) == refines, \
        "a sharpen change must not refine again"
    assert t.SHARPENED[sharp:] == [], "off: the frames are not sharpened"
    with open(up._manifest_path(root, 3)) as f:
        assert "sharpen" not in json.load(f)["mp4_key"]
    print("sharpen: recorded with the clip's video; changing it re-encodes "
          "from the kept frames, nothing upscaled again")

    # separate clips at 48, movie made the slow way (clip 2 at 24, so it
    # cannot be copied): each clip through the model on its own, so the
    # cut between two clips is never blended
    for i in (1, 2, 3):
        run(i, joins="separate", frame_rate="24" if i == 2 else "48")
    smoothed, labels = len(t.SMOOTHED), len(t.LABELS)
    up.MiniMaxH3ChainUpscale().run(**dict(base, clip_index=1,
                                          make_movie=True, joins="separate"))
    assert t.SMOOTHED[smoothed:] == [MODEL] * 3, t.SMOOTHED[smoothed:]
    assert t.LABELS[labels:] == ["movie, clip %d" % i for i in (1, 2, 3)], \
        t.LABELS[labels:]
    assert mp4s(movie)[-1][2] == frames * 3 * 2, mp4s(movie)[-1]
    print("separate at 48: each clip smoothed on its own, %d frames"
          % (frames * 3 * 2))
    print("frame rate test passed")


if __name__ == "__main__":
    main()
