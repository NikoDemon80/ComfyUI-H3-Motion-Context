"""What each clip carries for Chain Upscale (clip_record.py).

The conditioning round trip, the LoRAs read from a workflow, the record
in the clip's labels, and swapping LoRAs on a copy of the model. Numpy
stands in for torch, and small stand-ins for ComfyUI's model and LoRA
code, so this runs without ComfyUI or a GPU.

    python tests/_clip_record_test.py
"""

import importlib.util
import json
import logging
import os
import sys
import tempfile
import types

import numpy as np

_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def load(name):
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(_DIR, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cr = load("clip_record")
plan = load("upscale_plan")


def h3_like():
    rng = np.random.default_rng(0)
    return [[rng.random((1, 77, 64), dtype=np.float32), {
        "pooled_output": None,
        "attention_mask": rng.random((1, 77)) > 0.5,
        "minimax_refs": [{"latent": rng.random((1, 24, 1, 4, 4),
                                               dtype=np.float32),
                          "kind": "image", "index": 0}],
        "minimax_keyframes": [{"latent": rng.random((1, 24, 2, 4, 4),
                                                    dtype=np.float32),
                               "resolved_frame_index": 104,
                               "strength": 1.0}],
        "size": (544, 960),
        7: "an int key",
        "ratio": 0.1,
    }]]


def test_round_trip():
    cond = h3_like()
    tensors, structure = cr.pack_conditioning(cond)
    assert len(tensors) == 4 and all(k.startswith(cr.COND_PREFIX)
                                     for k in tensors), list(tensors)
    json.loads(structure)
    back = cr.unpack_conditioning(tensors, structure)
    assert plan.fingerprint(back) == plan.fingerprint(cond)
    d = back[0][1]
    assert d["size"] == (544, 960) and isinstance(d["size"], tuple)
    assert d[7] == "an int key" and d["pooled_output"] is None
    assert d["ratio"] == 0.1 and d["minimax_keyframes"][0][
        "resolved_frame_index"] == 104
    # the stored tensors are copies: changing the original changes nothing
    cond[0][0][0, 0, 0] = 99.0
    assert plan.fingerprint(back) != plan.fingerprint(cond)
    try:
        cr.unpack_conditioning({}, structure)
    except ValueError as e:
        assert "missing cond.0" in str(e), str(e)
    else:
        raise AssertionError("a missing tensor was not noticed")
    print("conditioning: %d tensors and the structure around them come back "
          "identical, tuples and int keys included" % len(tensors))


def test_refused():
    for bad, where in (
            ([[np.zeros(2), {"minimax_refs": [{"thing": object()}]}]],
             "[0][1]['minimax_refs'][0]['thing']"),
            ([[np.zeros(2), {(1, 2): "tuple key"}]], "[0][1]")):
        try:
            cr.pack_conditioning(bad)
        except ValueError as e:
            assert where in str(e), (where, str(e))
        else:
            raise AssertionError("not refused: " + where)
    print("refused: anything that is not a tensor or plain data, saying "
          "where it sits")


def node(kind, **inputs):
    return {"class_type": kind, "inputs": inputs}


def workflow():
    """UNET -> LoRA a (model only) -> LoRA b (model and clip) -> Sparse
    Hold -> guider -> sampler -> Save Latent. A LoRA on the text encoder
    only, and a scheduler fed the bare model, must not count."""
    return {
        "1": node("UNETLoader", unet_name="h3.safetensors"),
        "2": node("LoraLoaderModelOnly", model=["1", 0],
                  lora_name="style/a.safetensors", strength_model=0.8),
        "3": node("LoraLoader", model=["2", 0], clip=["11", 0],
                  lora_name="b.safetensors", strength_model=0.5,
                  strength_clip=1.0),
        "4": node("MiniMaxH3SparseHold", model=["3", 0], hold_frames=22),
        "5": node("CFGGuider", model=["4", 0], positive=["7", 0],
                  negative=["8", 0], cfg=1.0),
        "6": node("SamplerCustomAdvanced", guider=["5", 0],
                  noise=["12", 0], sampler=["13", 0], sigmas=["14", 0],
                  latent_image=["15", 0]),
        "7": node("CLIPTextEncode", clip=["10", 1], text="a"),
        "8": node("CLIPTextEncode", clip=["10", 1], text=""),
        "9": node("MiniMaxH3MotionContextSaveLatent", latent=["6", 0],
                  filename_prefix="h3_context/clip", clip_index=2),
        "10": node("LoraLoader", model=["1", 0], clip=["11", 0],
                   lora_name="text_only.safetensors", strength_model=1.0,
                   strength_clip=1.0),
        "11": node("CLIPLoader", clip_name="te.safetensors"),
        "12": node("RandomNoise", noise_seed=1),
        "13": node("KSamplerSelect", sampler_name="euler"),
        "14": node("BasicScheduler", model=["1", 0], steps=6),
        "15": node("EmptyLatent", width=544),
    }


def test_lora_walk():
    g = workflow()
    loras, problem = cr.lora_chain(g, "9")
    assert problem is None and loras == [("style/a.safetensors", 0.8),
                                         ("b.safetensors", 0.5)], loras
    assert cr.lora_text(loras) == "a 0.80, b 0.50"

    # a list-style loader: on, off and zero-strength entries
    g = workflow()
    g["2"] = node("Power Lora Loader (rgthree)", model=["1", 0],
                  clip=["11", 0],
                  lora_2={"on": False, "lora": "off.safetensors",
                          "strength": 1.0},
                  lora_1={"on": True, "lora": "first.safetensors",
                          "strength": 0.7},
                  lora_10={"on": True, "lora": "zero.safetensors",
                           "strength": 0.0},
                  lora_3={"on": True, "lora": "third.safetensors",
                          "strength": 0.4})
    loras, problem = cr.lora_chain(g, "9")
    assert loras == [("first.safetensors", 0.7), ("third.safetensors", 0.4),
                     ("b.safetensors", 0.5)], loras

    # a second sampler (a refine) on the same model: fine; on another: not
    g = workflow()
    g["16"] = node("KSampler", model=["4", 0], positive=["7", 0],
                   latent_image=["6", 0])
    g["9"]["inputs"]["latent"] = ["16", 0]
    assert cr.lora_chain(g, "9")[0] == [("style/a.safetensors", 0.8),
                                        ("b.safetensors", 0.5)]
    g["16"]["inputs"]["model"] = ["1", 0]
    loras, problem = cr.lora_chain(g, "9")
    assert loras is None and "different LoRAs" in problem, problem

    # loaders that cannot be read
    g = workflow()
    g["3"]["inputs"]["strength_model"] = ["20", 0]
    loras, problem = cr.lora_chain(g, "9")
    assert loras is None and "LoraLoader (node 3)" in problem, problem
    g = workflow()
    g["4"] = node("SomeLoraStack", model=["3", 0], stack=["21", 0])
    loras, problem = cr.lora_chain(g, "9")
    assert loras is None and "SomeLoraStack (node 4)" in problem, problem

    # LoRAs behind If/Else Switch nodes: only the side that is on counts
    def switched(first, second):
        g = workflow()
        g["30"] = node("ComfySwitchNode", switch=first, on_false=["1", 0],
                       on_true=["2", 0])
        g["3"]["inputs"]["model"] = ["30", 0]
        g["31"] = node("ComfySwitchNode", switch=second, on_false=["30", 0],
                       on_true=["3", 0])
        g["32"] = node("PrimitiveBoolean", value=True)
        g["4"]["inputs"]["model"] = ["31", 0]
        return cr.lora_chain(g, "9")
    a, b = ("style/a.safetensors", 0.8), ("b.safetensors", 0.5)
    assert switched(False, False) == ([], None), switched(False, False)
    assert switched(True, False) == ([a], None), switched(True, False)
    assert switched(False, True) == ([b], None), switched(False, True)
    assert switched(True, ["32", 0]) == ([a, b], None)
    loras, problem = switched(True, ["99", 0])
    assert loras is None and "ComfySwitchNode (node 31)" in problem, problem
    # any other node that picks between models: says so, never guesses
    g = workflow()
    g["33"] = node("Any Switch", any_01=["3", 0], any_02=["1", 0])
    g["4"]["inputs"]["model"] = ["33", 0]
    loras, problem = cr.lora_chain(g, "9")
    assert loras is None and "Any Switch (node 33)" in problem, problem

    # no LoRAs; no sampler; Save Latent missing
    g = workflow()
    g["5"]["inputs"]["model"] = ["1", 0]
    assert cr.lora_chain(g, "9") == ([], None)
    assert cr.lora_chain({"9": workflow()["9"]}, "9") == ([], None)
    assert cr.lora_chain(workflow(), "99")[0] is None
    print("LoRA walk: stock and list-style loaders in the order applied, "
          "text-encoder-only and scheduler models left out, unreadable or "
          "mixed LoRAs reported")


def test_labels():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "a.safetensors")
        with open(path, "wb") as f:
            f.write(b"x" * (3 * cr.FINGERPRINT_BYTES))
        fp = cr.file_fingerprint(path)
        labels = cr.lora_labels(
            [("a.safetensors", 0.8), ("gone.safetensors", 1.0)],
            lambda n: os.path.join(d, n))
        has_cond, loras, problem = cr.read_record(labels)
        assert not has_cond and problem is None
        assert loras == [{"name": "a.safetensors", "strength": 0.8,
                          "fingerprint": fp},
                         {"name": "gone.safetensors", "strength": 1.0,
                          "fingerprint": None}], loras
        assert labels[cr.LORAS_TEXT] == "a 0.80, gone 1.00"
        with open(path, "r+b") as f:
            f.seek(3 * cr.FINGERPRINT_BYTES - 10)
            f.write(b"y")
        assert cr.file_fingerprint(path) != fp, "end of file not hashed"
    assert cr.read_record({}) == (False, None, None)
    assert cr.read_record({cr.LORAS_LABEL: "[]", cr.COND_LABEL: "{}"}) == \
        (True, [], None)
    assert cr.read_record({cr.LORAS_LABEL: "{oops"})[2] == \
        "its LoRA record is damaged"
    print("labels: LoRAs with strengths and file fingerprints, read back; "
          "not recorded, none, and damaged told apart")


class Patcher:
    """Shaped like ComfyUI's ModelPatcher, as far as LoRAs go."""

    def __init__(self, patches=None):
        self.patches = dict(patches or {})
        self.patches_uuid = "original"
        self.applied = []

    def clone(self):
        n = Patcher(self.patches)
        n.patches_uuid = self.patches_uuid
        n.applied = list(self.applied)
        return n


def test_swap():
    wired = Patcher({"w1": ["lora on the wire"], "w2": ["lora"]})
    base, removed = cr.strip_loras(wired)
    assert removed == 2 and base.patches == {} and \
        base.patches_uuid != "original"
    assert wired.patches == {"w1": ["lora on the wire"], "w2": ["lora"]} \
        and wired.patches_uuid == "original", "the wired model changed"

    class Odd:
        def clone(self):
            return Odd()
    try:
        cr.strip_loras(Odd())
    except RuntimeError as e:
        assert "from the wire" in str(e), str(e)
    else:
        raise AssertionError("a model without LoRA patches was not refused")

    loaded = []
    comfy = types.ModuleType("comfy")
    sd = types.ModuleType("comfy.sd")
    utils = types.ModuleType("comfy.utils")

    def load_torch_file(path, safe_load=False):
        loaded.append(os.path.basename(path))
        return {"file": os.path.basename(path)}

    def load_lora_for_models(model, clip, lora, strength, strength_clip):
        assert clip is None and strength_clip == 0
        out = model.clone()
        out.applied.append((lora["file"], strength))
        return out, None
    sd.load_lora_for_models = load_lora_for_models
    utils.load_torch_file = load_torch_file
    comfy.sd, comfy.utils = sd, utils
    sys.modules.update({"comfy": comfy, "comfy.sd": sd,
                        "comfy.utils": utils})

    with tempfile.TemporaryDirectory() as d:
        for name in ("a.safetensors", "b.safetensors"):
            with open(os.path.join(d, name), "wb") as f:
                f.write(name.encode())
        find = lambda n: os.path.join(d, n)   # noqa: E731
        entries = [{"name": "b.safetensors", "strength": 0.5,
                    "fingerprint": cr.file_fingerprint(find("b.safetensors"))},
                   {"name": "a.safetensors", "strength": 0.8,
                    "fingerprint": "not the same"}]
        warnings = []
        handler = logging.Handler()
        handler.emit = lambda r: warnings.append(r.getMessage())
        logging.getLogger("h3_motion_context").addHandler(handler)
        try:
            out = cr.apply_loras(base, entries, find, "clip 3")
            again = cr.apply_loras(base, entries, find, "clip 4")
        finally:
            logging.getLogger("h3_motion_context").removeHandler(handler)
        assert out.applied == [("b.safetensors", 0.5),
                               ("a.safetensors", 0.8)], out.applied
        assert again.applied == out.applied and base.applied == []
        assert loaded == ["b.safetensors", "a.safetensors"], \
            "each LoRA file read once: %s" % loaded
        assert len(warnings) == 2 and "a.safetensors has changed" in \
            warnings[0], warnings
        path = find("a.safetensors")
        st = os.stat(path)
        key = (path, st.st_mtime)  # also used by Nexus
        before = cr._LORA_FILES[key]
        with open(path, "ab") as handle:
            handle.write(b"replacement")
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
        after = cr.lora_file(path)
        assert after is not before and cr._LORA_FILES[key] is after
        assert cr.lora_file(path) is after and len(loaded) == 3
        try:
            cr.apply_loras(base, [{"name": "gone.safetensors",
                                   "strength": 1.0}], find, "clip 5")
        except ValueError as e:
            assert "clip 5" in str(e) and "gone.safetensors" in str(e)
        else:
            raise AssertionError("a missing LoRA was not refused")
    print("swap: LoRAs removed from a copy, the wired model untouched, the "
          "clip's applied in order at their strengths, each file read once, "
          "a changed file warned about, a missing one refused")


def main():
    test_round_trip()
    test_refused()
    test_lora_walk()
    test_labels()
    test_swap()
    print("clip record test passed")


if __name__ == "__main__":
    main()
