"""H3 Chain Upscale: 1x, separate clips, and copies saved to output/video.

Uses _upscale_node_test.py's fakes. Checks the node's own logic:

- 1x skips the upscaler, keeps the size, and still refines and smooths
- a folder of clips made on their own (Save Latent with no pin) is
  refused as a chain, offered as separate, and upscaled clip by clip
  with nothing read from the clip before
- the separate movie puts every clip end to end, whole, with hard cuts
- separate clips of different sizes make no movie, and say why
- switching Joins marks clips 2 on out of date, never clip 1
- Save to output copies a clip or the movie to output/video with a new
  number, once per version, and save_copies does it on every run

Numpy only, no ComfyUI or torch.

    python tests/_separate_test.py
"""

import importlib.util
import os
import sys
import tempfile

import numpy as np

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "upscale_node_test", os.path.join(_TESTS_DIR, "_upscale_node_test.py"))
t = importlib.util.module_from_spec(spec)
sys.modules["upscale_node_test"] = t
spec.loader.exec_module(t)

MODEL = "rife_v4.26_heavy.safetensors"


def calls(kind, since=0):
    return [c for c in t.CALLS[since:] if c[0] == kind]


def main():
    outdir = tempfile.mkdtemp()
    up = t.install(outdir)
    node = up.MiniMaxH3ChainUpscale()
    # three clips made on their own: Save Latent records a pin of 0
    frames = t.make_chain(outdir, 3, pins=["0", "0", "0"])
    root = os.path.join(outdir, "h3_chain_upscale", "h3_context")

    base = dict(vae="vae", chain_folder="h3_context", output_folder="",
                pin_length="22", upscale_model="u", scale="2x",
                custom_scale=2.0, refine=True, make_video=True,
                sound="chain audio", codec="H.264", crf=14,
                encoder_speed="slow", audio_kbps="320", keep_frames=True,
                gpu_encode=False, make_movie=False, run_upscale=True,
                token_budget=70000, tile_overlap=64, min_tile_size=256,
                blend_curve="smooth", sampler_name="euler", start_noise=63.0,
                upscale_steps=4, model="m", conditioning=[["c", {}]],
                audio_vae="avae", unique_id="7")

    def run(index, **kw):
        args = dict(base, clip_index=index)
        args.update(kw)
        return node.run(**args)

    key = {"codec": "H.264", "crf": 14, "encoder_speed": "slow",
           "audio_kbps": "320", "gpu_encode": False, "sound": "chain audio"}

    # chained: refused, with the way out named; the panel is offered it
    st = up.chain_status("h3_context", key)
    assert st["pin_error"] and st["unchained"] == [2, 3], st
    try:
        run(2)
    except ValueError as e:
        assert "Joins to separate" in str(e), str(e)
    else:
        raise AssertionError("clips with no pin were joined")
    st = up.chain_status("h3_context", key, joins="separate")
    assert not st["pin_error"] and st["joins"] == "separate", st
    assert st["geiru_drop"] == 0 and st["pin"] is None
    print("no pin: refused as a chain, offered as separate clips")

    # separate: every clip alone, like a first clip
    mark = len(t.CALLS)
    for i in (1, 2, 3):
        run(i, joins="separate")
    refines = calls("refine", mark)
    assert [(c[1], c[4], c[6]) for c in refines] == [
        (1, 0, None), (2, 0, None), (3, 0, None)], refines
    assert not calls("blend", mark), "nothing is faded in"
    decodes = calls("decode", mark)
    assert [c[3] for c in decodes] == [None] * 3, "no lead-in"
    for i in (1, 2, 3):
        m = up.plan.read_json(os.path.join(root, "clip_%05d" % i,
                                           "manifest.json"))
        assert m["previous"] is None and not m["blended"], m
        assert m["decode"] == up.DECODE_METHOD, m["decode"]
        assert m["keyframes"] == [frames - 1] and m["cut_at"] is None, m
        assert ("joins" in m["settings"]) == (i > 1), m["settings"]
    st = up.chain_status("h3_context", key, joins="separate")
    assert st["done"] == [1, 2, 3] and st["movie_ready"], st
    assert st["movie_copy_problem"] is None, st["movie_copy_problem"]
    # the panel's Geiru drop setting means nothing to separate clips
    st = up.chain_status("h3_context", dict(key, geiru_drop_last="17"),
                         joins="separate")
    assert st["done"] == [1, 2, 3], st["states"]
    print("separate: each clip refined alone, no head, no lead-in, ends "
          "on a keyframe")

    # the movie: each clip whole, end to end
    out = run(1, joins="separate", make_movie=True)
    movie = os.path.basename(out["result"][0])
    assert t.COPIES[-1] == [("clip_00001.mp4", 0, None),
                            ("clip_00002.mp4", 0, None),
                            ("clip_00003.mp4", 0, None)], t.COPIES[-1]
    assert calls("mp4")[-1][2] == frames * 3, calls("mp4")[-1]
    st = up.chain_status("h3_context", key, joins="separate")
    assert st["movie_state"] == "current", st["movie_state"]
    assert st["videos"]["movie"]["joins"] == [frames, frames * 2], \
        st["videos"]["movie"]["joins"]
    print("separate movie: %d frames, hard cuts at %s" % (
        frames * 3, st["videos"]["movie"]["joins"]))

    # back to chained: clips 2 and 3 are out of date, clip 1 is not
    st = up.chain_status("h3_context", key)
    assert [s["state"] for s in st["states"]] == ["done", "stale", "stale"], \
        st["states"]
    assert [s["why"] for s in st["states"]][1:] == ["joins", "joins"]
    print("Joins switched: clips 2 and 3 out of date, clip 1 kept")

    # Save to output: a numbered copy in output/video, once per version
    low = os.path.join(outdir, "h3_context")
    path, fresh = up.keep_copy(low, root, 2)
    assert fresh and os.path.basename(path) == "h3_context_clip02_00001.mp4"
    assert os.path.dirname(path) == os.path.join(outdir, "video")
    assert up.keep_copy(low, root, 2) == (path, False), "saved once"
    st = up.chain_status("h3_context", key, joins="separate")
    assert st["videos"]["clips"]["2"]["saved"] == \
        "video/h3_context_clip02_00001.mp4", st["videos"]["clips"]["2"]
    assert st["videos"]["clips"]["1"]["saved"] is None
    # a new take of clip 2 overwrites its video: saved again, next number
    os.remove(up.plan.clip_latent(root, 2))
    run(2, joins="separate", start_noise=50.0)
    st = up.chain_status("h3_context", key, joins="separate")
    assert st["videos"]["clips"]["2"]["saved"] is None, "a new version"
    path2, fresh = up.keep_copy(low, root, 2)
    assert fresh and path2.endswith("h3_context_clip02_00002.mp4"), path2
    assert os.path.isfile(path), "the first copy is never overwritten"
    mpath, fresh = up.keep_copy(low, root, "movie")
    assert fresh and mpath.endswith("h3_context_movie_00001.mp4"), mpath
    print("save to output: %s, then %s; the first copy kept" % (
        os.path.basename(path), os.path.basename(path2)))

    # save_copies: every run keeps one, without asking twice
    t.make_chain(outdir, 1, name="single")
    run(1, chain_folder="single", save_copies=True)
    run(1, chain_folder="single", save_copies=True)
    kept = sorted(f for f in os.listdir(os.path.join(outdir, "video"))
                  if f.startswith("single_"))
    assert kept == ["single_clip01_00001.mp4"], kept
    # the next take into the same slot: a new copy beside the first
    t.make_chain(outdir, 1, steps=42, name="single")
    # the panel sees the new take: the old upscale is deleted, so the
    # player can't show it as this clip. The saved copy stays.
    sroot = os.path.join(outdir, "h3_chain_upscale", "single")
    assert os.path.isdir(up.plan.clip_dir(sroot, 1))
    st = up.chain_status("single", key)
    assert st["states"][0]["state"] == "new", st["states"]
    assert st["videos"]["clips"] == {}, st["videos"]["clips"]
    assert not os.path.exists(up.plan.clip_dir(sroot, 1))
    assert os.path.isfile(os.path.join(outdir, "video",
                                       "single_clip01_00001.mp4"))
    print("new low-res take: old upscale deleted, saved copy kept")
    run(1, chain_folder="single", save_copies=True)
    kept = sorted(f for f in os.listdir(os.path.join(outdir, "video"))
                  if f.startswith("single_"))
    assert kept == ["single_clip01_00001.mp4",
                    "single_clip01_00002.mp4"], kept
    print("save_copies: each new take of a single clip kept: %s" % kept)

    # 1x: no upscaler, same size, still refined and smoothed at 48
    mark = len(t.CALLS)
    t.make_chain(outdir, 1, name="detail")
    run(1, chain_folder="detail", scale="1x", frame_rate="48",
        smooth_model=MODEL)
    assert not calls("upscale", mark), calls("upscale", mark)
    assert calls("refine", mark), "1x still refines"
    droot = os.path.join(outdir, "h3_chain_upscale", "detail")
    shape = up.plan.latent_video_shape(up.plan.clip_latent(droot, 1))
    assert shape[1:] == (4, 6), shape
    m = up.plan.read_json(os.path.join(droot, "clip_00001",
                                       "manifest.json"))
    assert m["settings"]["scale"] == "1x" and \
        m["settings"]["upscale_model"] is None, m["settings"]
    assert calls("mp4", mark)[-1][2] == frames * 2, calls("mp4", mark)
    st = up.chain_status("detail", dict(key, frame_rate="48",
                                        smooth_model=MODEL),
                         preview={"clip": 1, "scale": "1x"})
    assert st["preview"]["from"] == st["preview"]["to"], st["preview"]
    # changing the upscale model does nothing at 1x
    mark = len(t.CALLS)
    run(1, chain_folder="detail", scale="1x", frame_rate="48",
        smooth_model=MODEL, upscale_model="other")
    assert not calls("refine", mark), "the model is not used at 1x"
    print("1x: upscaler skipped, %dx%d kept, refined and smoothed to %d "
          "frames" % (shape[2] * 16, shape[1] * 16, frames * 2))

    # separate clips of different sizes: no movie, and why
    big = t.make_chain(outdir, 2, pins=["0", "0"], name="mixed")
    path = os.path.join(outdir, "mixed", "clip_00002.safetensors")
    t.save(path, {"video": t.T(np.full((1, 24, 37, 6, 6), 2, np.float32)),
                  "audio": t.T(np.full((1, 32, 2, 251), 2, np.float32))},
           {"pin_frames": "0"})
    for i in (1, 2):
        run(i, chain_folder="mixed", joins="separate")
    st = up.chain_status("mixed", key, joins="separate")
    assert not st["movie_ready"] and "different sizes" in \
        st["movie_reasons"][-1], st["movie_reasons"]
    try:
        run(1, chain_folder="mixed", joins="separate", make_movie=True)
    except ValueError as e:
        assert "different sizes" in str(e) and "192x192: clip 2" in str(e), str(e)
    else:
        raise AssertionError("clips of two sizes were joined")
    assert big == frames
    print("different sizes: no movie, each clip can still be saved")
    # Sparse Hold on the model: Chain Upscale sets the dense join for each
    # clip from that clip's own held frames, not the low-res hold_frames
    import ast
    import types
    src = open(os.path.join(t._PKG_DIR, "nodes.py")).read()
    keep = [n for n in ast.parse(src).body
            if (isinstance(n, ast.FunctionDef) and n.name == "_steps_for_frames")
            or (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "")
                == "FRAME_PER_TOKEN")]
    fake_nodes = types.ModuleType("h3up_pkg.nodes")
    exec(compile(ast.Module(body=keep, type_ignores=[]), "nodes.py", "exec"),
         fake_nodes.__dict__)
    sys.modules["h3up_pkg.nodes"] = fake_nodes
    from h3up_pkg import sparse_hold

    class Model:
        def __init__(self, options):
            self.model_options = {"transformer_options": dict(options)}

        def clone(self):
            return Model(self.model_options["transformer_options"])

    low_res = Model({sparse_hold.OPTION_KEY: sparse_hold.join_steps(0, 24),
                     sparse_hold.AFTER_KEY: 24})
    plain = Model({})
    assert up._dense_join(plain, 39) is plain, "no Sparse Hold: untouched"
    first = up._dense_join(low_res, 0)
    assert first.model_options["transformer_options"][
        sparse_hold.OPTION_KEY] == 0
    later = up._dense_join(low_res, 39)
    want = sparse_hold.join_steps(39, 24)
    assert later.model_options["transformer_options"][
        sparse_hold.OPTION_KEY] == want and want > 12, want
    assert low_res.model_options["transformer_options"][
        sparse_hold.OPTION_KEY] == 0, "the wired model is not changed"
    # in a run: clip 1 gets no head, clip 2 its pin plus the Geiru drop
    seen = []
    real = up._dense_join
    up._dense_join = lambda m, frames: (seen.append(frames), m)[1]
    t.make_chain(outdir, 2, name="sparse")
    run(1, chain_folder="sparse", geiru_drop_last="17")
    run(2, chain_folder="sparse", geiru_drop_last="17")
    up._dense_join = real
    assert seen == [0, 22 + 17], seen
    print("Sparse Hold: clip 1 plain sparse, clip 2 dense over its %d held "
          "frames and 24 after (%d latent steps)" % (seen[1], want))
    print("separate test passed")


if __name__ == "__main__":
    main()
