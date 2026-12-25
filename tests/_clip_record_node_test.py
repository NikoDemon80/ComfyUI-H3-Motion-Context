"""H3 Chain Upscale with clips that carry their conditioning and LoRAs.

Uses _upscale_node_test.py's fakes (real safetensors files, numpy
tensors, a refine that records what it was given). Removing and applying
LoRAs is replaced by a recorder here; tests/_clip_record_test.py checks
that part. Checks the node's own logic: each clip refined with its own
conditioning and LoRAs, the text encoder not asked for, LoRAs from the
clip or from the wire, old clips unchanged, and the record carried on to
a second pass.

    python tests/_clip_record_node_test.py
"""

import importlib.util
import json
import os
import struct
import sys
import tempfile
from unittest.mock import patch

import numpy as np

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "upscale_node_test", os.path.join(_TESTS_DIR, "_upscale_node_test.py"))
t = importlib.util.module_from_spec(spec)
sys.modules["upscale_node_test"] = t
spec.loader.exec_module(t)

APPLIED = []
STRIPPED = []


def record_clip(path, emb_value, loras=None, problem=None, cond=True):
    """Rewrite a saved clip the way Save Latent records it."""
    data = t.load(path)
    with open(path, "rb") as handle:
        size = struct.unpack("<Q", handle.read(8))[0]
        labels = json.loads(handle.read(size)).get("__metadata__") or {}
    cr = _clip_record()
    if cond:
        tensors, structure = cr.pack_conditioning(
            [[np.full((1, 3, 4), emb_value, np.float32),
              {"minimax_keyframes": [], "size": (64, 96)}]])
        data.update({k: t.T(v) for k, v in tensors.items()})
        labels[cr.COND_LABEL] = structure
    if loras is not None:
        labels.update(cr.lora_labels(loras, lambda name: None))
    if problem:
        labels[cr.LORAS_PROBLEM] = problem
    t.save(path, data, labels)


def _clip_record():
    s = importlib.util.spec_from_file_location(
        "clip_record_for_test", os.path.join(_TESTS_DIR, "..",
                                             "clip_record.py"))
    m = importlib.util.module_from_spec(s)
    s.loader.exec_module(m)
    return m


def check_replacements(up, node, base, outdir):
    args = dict(base, clip_index=1, output_folder="replacements", make_video=True)
    files = {("loras", "a.safetensors"): os.path.join(outdir, "a.safetensors"),
             ("latent_upscale_models", "u"): os.path.join(outdir, "u")}
    for path in files.values():
        with open(path, "wb") as handle:
            handle.write(b"old")

    def status():
        return up.chain_status("h3_context", output_folder="replacements")

    with patch.object(up.folder_paths, "get_full_path", create=True,
                      side_effect=lambda folder, name: files.get((folder, name))):
        node.run(**args)
        for path, why in zip(files.values(), ("loras", "upscaler")):
            count = len(t.kinds("refine"))
            node.run(**args)
            assert len(t.kinds("refine")) == count and status()["done"] == [1]
            # Replace the file, preserving size and mtime.
            st = os.stat(path)
            with open(path + ".new", "wb") as handle:
                handle.write(b"new")
            os.utime(path + ".new", ns=(st.st_atime_ns, st.st_mtime_ns))
            os.replace(path + ".new", path)
            state = status()["states"][0]
            assert state["state"] == "stale" and state["why"] == why, state
            node.run(**args)
            assert len(t.kinds("refine")) == count + 1 and status()["done"] == [1]

        args.update(scale="1x", lora_source="from the wire")
        node.run(**args)
        count = len(t.kinds("refine"))
        for path in files.values():
            os.remove(path)
        assert status()["done"] == [1]
        node.run(**args)
        assert len(t.kinds("refine")) == count
    print("weight replacements: status and reuse agree; unused files ignored")


def main():
    outdir = tempfile.mkdtemp()
    up = t.install(outdir)

    def strip(model):
        STRIPPED.append(model)
        return "base(%s)" % model, 2

    def apply(model, entries, find, label):
        APPLIED.append((label, [(e["name"], e["strength"]) for e in entries]))
        return "%s+%s" % (model, "+".join(e["name"] for e in entries))
    up.clip_record.strip_loras = strip
    up.clip_record.apply_loras = apply

    t.make_chain(outdir, 3)
    folder = os.path.join(outdir, "h3_context")
    clip = lambda i: os.path.join(folder, "clip_%05d.safetensors" % i)  # noqa
    record_clip(clip(1), 1.0, [("a.safetensors", 0.8)])
    record_clip(clip(2), 2.0, [("b.safetensors", 0.5),
                               ("a.safetensors", 1.0)])
    record_clip(clip(3), 3.0, problem="SomeLoraStack (node 4) looks like a "
                "LoRA loader, but its LoRAs could not be read")
    node = up.MiniMaxH3ChainUpscale()
    base = dict(vae="vae", chain_folder="h3_context", output_folder="",
                pin_length="22", upscale_model="u", scale="2x",
                custom_scale=2.0, refine=True, make_video=False,
                sound="chain audio", codec="H.264", crf=14,
                encoder_speed="slow", audio_kbps="320", keep_frames=True,
                gpu_encode=False, make_movie=False, run_upscale=True, token_budget=70000,
                tile_overlap=64, min_tile_size=256, blend_curve="smooth",
                sampler_name="euler", start_noise=63.0, upscale_steps=4,
                model="m", audio_vae="avae", unique_id="7")

    def refines():
        return [c for c in t.CALLS if c[0] == "refine"]

    # the text encoder is not asked for when the clip carries its own
    lazy = node.check_lazy_status(refine=True, run_upscale=True, model="m", conditioning=None,
                                  chain_folder="h3_context", clip_index=1,
                                  output_folder="")
    assert lazy == [], lazy
    # nothing wired at all: never asked for (ComfyUI stops the run if a
    # node asks for an input with no wire)
    lazy = node.check_lazy_status(refine=True, run_upscale=True, model="m",
                                  chain_folder="h3_context", clip_index=1,
                                  output_folder="")
    assert lazy == [], lazy
    print("lazy: a clip that carries its conditioning does not ask for one; "
          "an unwired input is never asked for")

    # clip 1 and 2: their own conditioning and LoRAs, nothing wired
    node.run(**dict(base, clip_index=1))
    node.run(**dict(base, clip_index=2))
    got = refines()
    assert float(got[0][7].a.flat[0]) == 1.0 and \
        float(got[1][7].a.flat[0]) == 2.0, "each clip's own conditioning"
    assert APPLIED == [("clip 1", [("a.safetensors", 0.8)]),
                       ("clip 2", [("b.safetensors", 0.5),
                                   ("a.safetensors", 1.0)])], APPLIED
    print("from the clip: each clip refined with its own conditioning and "
          "its own LoRAs, in order")

    # clip 3's LoRAs could not be recorded: refused from the clip, fine
    # from the wire
    try:
        node.run(**dict(base, clip_index=3))
    except ValueError as e:
        assert "clip 3's LoRAs could not be recorded" in str(e) and \
            "from the wire" in str(e), str(e)
    else:
        raise AssertionError("clip 3 should be refused from the clip")
    APPLIED.clear()
    node.run(**dict(base, clip_index=3, lora_source="from the wire"))
    assert APPLIED == [] and float(refines()[-1][7].a.flat[0]) == 3.0
    print("unreadable LoRAs: refused from the clip, naming why; from the "
          "wire uses the wired model, still with the clip's conditioning")

    # switching the source makes the clips out of date: their model changed
    st = up.chain_status("h3_context", None, video=False)
    assert [s["state"] for s in st["states"]] == ["done"] * 3, st["states"]
    count = len(refines())
    node.run(**dict(base, clip_index=1, lora_source="from the wire"))
    assert len(refines()) == count + 1, "a different model redoes the clip"
    print("LoRA source change: the clip is made again")

    # the record travels on to a second pass
    up_path = os.path.join(outdir, "h3_chain_upscale", "h3_context",
                           "clip_00002", "latent.safetensors")
    labels = up.plan.latent_labels(up_path)
    assert up.clip_record.COND_LABEL in labels and \
        "b 0.50, a 1.00" == labels[up.clip_record.LORAS_TEXT], labels
    assert any(k.startswith("cond.") for k in t.load(up_path))
    rec = up._clip_record(up_path)
    assert float(rec["conditioning"][0][0].a.flat[0]) == 2.0
    print("second pass: the upscale carries the clip's conditioning and "
          "LoRAs")

    # the panel's line for the selected clip
    st = up.chain_status("h3_context", None, video=False,
                         preview={"clip": 2, "scale": "2x"})
    assert st["record"] == {"clip": 2, "conditioning": True,
                            "loras": "b 0.50, a 1.00", "problem": None,
                            "protection": None}, \
        st["record"]
    check_replacements(up, node, base, outdir)

    # old clips: nothing recorded, wired conditioning and model as before
    outdir2 = tempfile.mkdtemp()
    sys.modules["folder_paths"].get_output_directory = lambda: outdir2
    t.make_chain(outdir2, 1)
    lazy = node.check_lazy_status(refine=True, run_upscale=True, model="m", conditioning=None,
                                  chain_folder="h3_context", clip_index=1,
                                  output_folder="")
    assert lazy == ["conditioning"], lazy
    # unwired, on a clip that needs it: not asked for, and run() says so
    lazy = node.check_lazy_status(refine=True, run_upscale=True, model="m",
                                  chain_folder="h3_context", clip_index=1,
                                  output_folder="")
    assert lazy == [], lazy
    try:
        node.run(**dict(base, clip_index=1))
    except ValueError as e:
        assert "did not record its conditioning" in str(e), str(e)
    else:
        raise AssertionError("an old clip with nothing wired was accepted")
    APPLIED.clear()
    STRIPPED.clear()
    node.run(**dict(base, clip_index=1, conditioning=[["wired", {}]]))
    assert refines()[-1][7] == "wired" and APPLIED == [] and \
        STRIPPED == [], "old clips use the wire as it is"
    print("old clips: the wired conditioning and model, exactly as before")
    print("clip record node test passed")


if __name__ == "__main__":
    main()
