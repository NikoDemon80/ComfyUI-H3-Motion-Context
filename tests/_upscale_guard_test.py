"""Another pack's upscale protection (the H3MC-HOOK places).

The note Load Latent and Motion Context put on the latent, Save Latent
recording a protection record from it, and H3 Chain Upscale protecting
each clip the way it was made: from the clip's own record first, then
from a node offering protection in the run itself, else not at all.

Uses the fakes of _geiru_drop_test.py (nodes.py) and _upscale_node_test.py
(Chain Upscale). A fake protecting node stands in for another pack's.
Numpy only, no ComfyUI or torch. Run from the pack folder:

    python tests/_upscale_guard_test.py
"""

import importlib.util
import json
import os
import sys
import tempfile
import types

import numpy as np

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))


def _load(name, file):
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(_TESTS_DIR, file))
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


gd = _load("geiru_drop_test", "_geiru_drop_test.py")
un = _load("upscale_node_test", "_upscale_node_test.py")
T = un.T


# ===========================================================================
# a fake protecting node, as another pack would write it
# ===========================================================================

GUARDS = []


class FakeProtection:
    def __init__(self, settings):
        self.settings = settings
        self.active = True
        self.source_clip = int(settings["source_clip"])

    def key(self):
        return {"source_clip": self.source_clip,
                "strength": self.settings["strength"]}

    def for_upscale(self, source_video, clip_index):
        GUARDS.append((clip_index, self.source_clip,
                       float(source_video.a.flat[0])))
        return ("guard", clip_index, self.settings["strength"],
                self.source_clip)


class FakeGuardNode:
    """Combines the way Roycho's adapter does: on/off and the settings from
    the upscale run, source_clip from the clip's saved settings, and a clip
    saved fully off stays off."""

    @classmethod
    def h3mc_upscale_guard(cls, settings, recorded=None):
        if settings.get("mode") != "on":
            return None
        if recorded is not None and recorded.get("mode") == "off":
            return None
        merged = dict(settings)
        if recorded is not None:
            merged["source_clip"] = recorded["source_clip"]
        return FakeProtection(merged)


class OldBadge:
    @classmethod
    def h3mc_upscale_guard(cls, settings):
        return FakeProtection(dict(settings))


class NoBadge:
    pass


def install_comfy_nodes():
    m = types.ModuleType("nodes")
    m.NODE_CLASS_MAPPINGS = {"FakeGuardNode": FakeGuardNode,
                             "NoBadge": NoBadge, "OldBadge": OldBadge}
    m.NODE_DISPLAY_NAME_MAPPINGS = {"FakeGuardNode": "Fake Guard"}
    sys.modules["nodes"] = m


def record(mode, source=1, strength=1.0, cls="FakeGuardNode"):
    return {"class": cls, "settings": {"mode": mode, "source_clip": source,
                                       "strength": strength}}


# ===========================================================================
# nodes.py: the note, the masked default and Save Latent's record
# ===========================================================================

def nodes_part(outdir):
    gd.install_common(outdir)
    gd.stub_module("comfy.utils")
    gd.stub_module("node_helpers")
    gd.stub_module("torch")
    saved = {}

    def st_save(tensors, path, metadata=None):
        saved[path[:-4] if path.endswith(".tmp") else path] = dict(
            metadata or {})
        open(path, "wb").close()
    gd.stub_module("safetensors")
    gd.stub_module("safetensors.torch", load_file=lambda p: {},
                   save_file=st_save)
    pkg = types.ModuleType("h3ug_pkg")
    pkg.__path__ = [os.path.dirname(_TESTS_DIR)]
    sys.modules["h3ug_pkg"] = pkg
    gd.stub_module("h3ug_pkg.layout_contract", ensure=lambda *a: None,
                   is_checked=lambda: True)
    import h3ug_pkg.nodes as nodes

    assert nodes.NOTE_KEY == "h3mc" and nodes.UPSCALE_GUARD == "upscale_guard"
    spec = nodes.MiniMaxH3MotionContext.INPUT_TYPES()
    assert "hold" not in spec["required"], "the hold setting is retired"
    assert list(spec["optional"]) == ["context_latent"], spec["optional"]
    assert nodes.HOLD == "masked"

    # the first clip: no previous clip, the note still says what happened
    mc = nodes.MiniMaxH3MotionContext()
    out = mc.apply("cond", {"samples": "s"}, "22", geiru_drop=True)
    note = out[2]["h3mc"]
    assert note == {"hold": "masked", "held": None, "context": False,
                    "geiru_drop": 17}, note

    # Save Latent records the protection record from the note
    sl = nodes.MiniMaxH3MotionContextSaveLatent()
    lat = {"samples": [T(np.zeros((1, 24, 37, 2, 2))),
                       T(np.zeros((1, 32, 2, 207)))]}
    path = sl.save(dict(lat, h3mc={"upscale_guard": record("on", 2)}),
                   "h3_context/clip", 2)["result"][0]
    stored = json.loads(saved[path]["upscale_guard"])
    assert stored == record("on", 2), stored
    # off for this clip is recorded too
    path = sl.save(dict(lat, h3mc={"upscale_guard": record("off")}),
                   "h3_context/clip", 3)["result"][0]
    assert json.loads(saved[path]["upscale_guard"])["settings"]["mode"] \
        == "off"
    # no record, no note: nothing recorded
    for latent in (dict(lat, h3mc={"hold": "masked"}), lat):
        path = sl.save(latent, "h3_context/clip", 4)["result"][0]
        assert "upscale_guard" not in saved[path], saved[path]
    # a malformed record stops the save before anything is written
    saved.clear()
    for bad in ({"class": "", "settings": {}}, {"class": "X"},
                {"class": "X", "settings": {"t": object()}}, "text"):
        try:
            sl.save(dict(lat, h3mc={"upscale_guard": bad}),
                    "h3_context/clip", 5)
        except ValueError as error:
            assert "upscale_guard" in str(error), str(error)
        else:
            raise AssertionError("accepted %r" % (bad,))
    assert not saved, "nothing written for a malformed record"

    # with its latent output unwired the hold stops before anything runs;
    # wired, or with no run to check, it goes on (into _hold, which the
    # fakes here cannot run; the smoke test runs it end to end)
    unwired = {"5": {"class_type": "MiniMaxH3MotionContext", "inputs": {}},
               "6": {"class_type": "Sampler", "inputs": {"positive":
                                                         ["5", 0]}}}
    try:
        mc.apply("cond", {"samples": "s"}, "22",
                 context_latent={"samples": "p"}, graph=unwired,
                 unique_id="5")
    except ValueError as error:
        assert "latent output is not wired" in str(error), str(error)
    else:
        raise AssertionError("the hold ran with its output unwired")
    wired = dict(unwired, **{"7": {"class_type": "Adapter",
                                   "inputs": {"latent": ["5", 2]}}})
    linked = nodes.clip_record.output_linked
    assert linked(wired, "5", 2)
    assert not linked(unwired, "5", 2)

    # a loop's later rounds run on copies ComfyUI only knows in its live
    # list: wired copies go on, unwired ones still stop
    class Live:
        def __init__(self, queued, made):
            self.all = dict(queued, **made)

        def all_node_ids(self):
            return set(self.all)

        def get_node(self, node_id):
            return self.all[node_id]
    copy = {"1.0.5": {"class_type": "MiniMaxH3MotionContext", "inputs": {}}}
    good = Live(wired, dict(copy, **{"1.0.7": {
        "class_type": "Sampler", "inputs": {"latent_image": ["1.0.5", 2]}}}))
    bad = Live(wired, copy)
    hold = mc._hold
    mc._hold = lambda *a: ("held", 5, "latent")
    try:
        for graph, node_id in ((good, "1.0.5"), (good, "5"), (wired, "5"),
                               (wired, None), (None, "5")):
            assert mc.apply("cond", {"samples": "s"}, "22",
                            context_latent={"samples": "p"}, graph=graph,
                            unique_id=node_id)[0] == "held", node_id
        try:
            mc.apply("cond", {"samples": "s"}, "22",
                     context_latent={"samples": "p"}, graph=bad,
                     unique_id="1.0.5")
        except ValueError as error:
            assert "latent output is not wired" in str(error), str(error)
        else:
            raise AssertionError("an unwired copy ran in a loop")
    finally:
        mc._hold = hold

    # Save Latent reads a loop copy's LoRAs too
    looped = Live({"2": {"class_type": "UNETLoader", "inputs": {}}}, {
        "1.0.3": {"class_type": "LoraLoaderModelOnly", "inputs": {
            "model": ["2", 0], "lora_name": "a.safetensors",
            "strength_model": 0.5}},
        "1.0.4": {"class_type": "KSampler", "inputs": {
            "model": ["1.0.3", 0], "latent_image": ["1.0.5", 2]}},
        "1.0.8": {"class_type": "MiniMaxH3MotionContextSaveLatent",
                  "inputs": {"latent": ["1.0.4", 0]}}})
    labels = {}
    nodes.folder_paths.get_full_path = lambda kind, name: None
    assert sl._record_loras(looped, "1.0.8", labels) == ", LoRAs: a 0.50", \
        labels
    assert nodes.clip_record.LORAS_PROBLEM not in labels, labels
    for cls in (nodes.MiniMaxH3MotionContext,
                nodes.MiniMaxH3MotionContextSaveLatent):
        assert cls.INPUT_TYPES()["hidden"]["graph"] == "DYNPROMPT"

    # Load Latent names the chain folder only when it is a folder
    folder = os.path.join(outdir, "h3_context")
    os.makedirs(folder, exist_ok=True)
    one = os.path.join(folder, "clip_00001.safetensors")
    open(one, "wb").close()

    class Stream:
        def contiguous(self):
            return self

        def clone(self):
            return self
    nodes._st_load = lambda p: {"video": Stream(), "audio": Stream()}
    load = nodes.MiniMaxH3MotionContextLoadLatent()
    note = load.load("h3_context", 1)[0]["h3mc"]
    assert note["chain_folder"] == "h3_context" and note["shot"] == 2, note
    note = load.load("h3_context/clip_00001.safetensors", 1)[0]["h3mc"]
    assert note["chain_folder"] is None, note
    print("nodes: h3mc note on the latent says masked, no hold setting, Save Latent "
          "records the protection record (off too) and refuses a bad one; "
          "the hold stops with its output unwired, in a loop's copies too; "
          "their LoRAs are recorded; a single file is "
          "not named as a chain folder")


# ===========================================================================
# Chain Upscale: per clip record, the run's node as fallback, none
# ===========================================================================

def set_guard(path, rec):
    """Rewrite a clip's file with a protection record, as Save Latent
    would."""
    data = un.load(path)
    with open(path, "rb") as handle:
        import struct
        size = struct.unpack("<Q", handle.read(8))[0]
        labels = json.loads(handle.read(size)).get("__metadata__") or {}
    labels["upscale_guard"] = json.dumps(rec, sort_keys=True)
    un.save(path, data, labels)


def node(mode="on", source=1, strength=1.0, cls="FakeGuardNode",
         node_id="9"):
    return {node_id: {"class_type": cls,
                      "inputs": {"mode": mode, "source_clip": source,
                                 "strength": strength}}}


def upscale_part(outdir):
    up = un.install(outdir)
    install_comfy_nodes()
    seen = []
    real_refine = up.refine_tiled

    def refine(*a, **k):
        seen.append((a[7], k.get("protection")))
        return real_refine(*a, **k)
    up.refine_tiled = refine
    chain_node = up.MiniMaxH3ChainUpscale()
    base = dict(un_base(), output_folder="")

    def run(index, graph=None, chain="h3_context", **kw):
        args = dict(base, clip_index=index, chain_folder=chain, graph=graph)
        args.update(kw)
        return chain_node.run(**args)

    def strengths():
        return [(i, p[2], p[3]) for i, p in seen if p is not None]

    # a chain whose clips saved: 2 from clip 1, 3 fully off (a cut), 4
    # from clip 3
    un.make_chain(outdir, 4)
    folder = os.path.join(outdir, "h3_context")
    clip = lambda i: os.path.join(folder, "clip_%05d.safetensors" % i)  # noqa
    set_guard(clip(2), record("on", 1))
    set_guard(clip(3), record("off"))
    set_guard(clip(4), record("on", 3))

    # the upscale run's node decides the settings, each clip's saved
    # source clip is kept, and a clip saved fully off stays off
    for i in (1, 2, 3, 4):
        run(i, graph=node(strength=5.0, source=1))
    assert [s[0] for s in seen] == [1, 2, 3, 4], seen
    assert strengths() == [(2, 5.0, 1), (4, 5.0, 3)], strengths()
    assert [(g[0], g[1]) for g in GUARDS] == [(2, 1), (4, 3)], GUARDS
    st = up.chain_status("h3_context", video=False)
    assert [s["protected"] for s in st["states"]] == [
        False, True, False, True], st["states"]
    assert all(s["state"] == "done" for s in st["states"]), st["states"]
    rec = lambda i: up.chain_status(  # noqa
        "h3_context", video=False, preview={"clip": i})["record"][
            "protection"]
    assert rec(1) is None
    assert rec(2) == {"by": "Fake Guard", "problem": None}, rec(2)
    assert st["guards"] == ["FakeGuardNode", "OldBadge"], st["guards"]
    print("chain upscale: the upscale run's node sets the protection, each "
          "clip keeps the source clip it saved, a clip saved off stays off")

    # the same run again: nothing redone
    seen.clear()
    for i in (1, 2, 3, 4):
        run(i, graph=node(strength=5.0))
    assert seen == [], "a current clip must not be refined again"

    # its settings changed at upscale time: the protected clips are remade
    for i in (1, 2, 3, 4):
        run(i, graph=node(strength=2.0))
    assert strengths() == [(2, 2.0, 1), (4, 2.0, 3)], strengths()
    assert [s[0] for s in seen] == [2, 3, 4], seen
    # switched off, or not in the run at all: no protection, and the
    # protected clips are remade without it
    for graph in (node(mode="off"), None):
        seen.clear()
        for i in (1, 2, 3, 4):
            run(i, graph=graph)
        assert all(p is None for _, p in seen), seen
    print("chain upscale: changing the node's settings at upscale time "
          "remakes the protected clips; off or no node means no protection")

    # clips that saved nothing take the node's own source clip; a clip
    # saved by another node is treated the same
    un.make_chain(outdir, 3, name="plain")
    set_guard(os.path.join(outdir, "plain", "clip_00003.safetensors"),
              record("on", 2, cls="GoneNode"))
    seen.clear()
    for i in (1, 2, 3):
        run(i, graph=node(strength=5.0, source=1), chain="plain")
    assert strengths() == [(2, 5.0, 1), (3, 5.0, 1)], strengths()
    p = up.chain_status("plain", video=False, preview={"clip": 3})[
        "record"]["protection"]
    assert p == {"by": "GoneNode", "problem": None}, p

    # a panel run: the node is handed over on Chain Upscale's own entry
    path = os.path.join(outdir, "plain", "clip_00002.safetensors")
    handed = {"7": {"class_type": "MiniMaxH3ChainUpscale", "inputs": {
        "h3mc_guards": json.dumps([{"id": "9", "class_type": "FakeGuardNode",
                                    "inputs": node()["9"]["inputs"]}])}}}
    assert up._clip_protection(path, 2, handed, "7") is not None
    assert up._clip_protection(path, 2, handed, "8") is None, \
        "only Chain Upscale's own entry"
    # a setting wired from another node is left out
    wired = node()
    wired["9"]["inputs"]["strength"] = ["4", 0]
    got = up._clip_protection(path, 2, wired)
    assert "strength" not in got.settings, got.settings
    # a node with no badge: no protection
    assert up._clip_protection(path, 2, node(cls="NoBadge")) is None
    # two nodes protecting at once stop the run
    try:
        up._clip_protection(path, 2, dict(node(), **node(node_id="10")))
    except ValueError as error:
        assert "more than one node" in str(error), str(error)
    else:
        raise AssertionError("two protecting nodes were accepted")
    # a node whose badge does not take the clip's settings yet stops it
    try:
        up._clip_protection(path, 2, node(cls="OldBadge"))
    except ValueError as error:
        assert "older way" in str(error), str(error)
    else:
        raise AssertionError("an old badge was accepted")
    print("chain upscale: clips that saved nothing use the node's own "
          "source clip; the panel hands the node over; two nodes or an old "
          "badge stop the run")

    # LoRAs from the clip: the base model's key leaves out the weights the
    # wired LoRA writes into while loaded, so loading it changes nothing
    class Inner:
        def __init__(self):
            self.w = {"a": np.zeros(4), "b": np.ones(4)}

        def state_dict(self):
            return self.w

    class Model:
        def __init__(self, inner, patches):
            self.model, self.patches = inner, patches

        def clone(self):
            return Model(self.model, dict(self.patches))
    inner = Inner()
    wired_model = Model(inner, {"a": [("lora", 1.0)]})
    clip_rec = {"loras": [{"name": "x", "strength": 1.0}], "problem": None}
    before = up._model_key(wired_model, clip_rec, "from the clip")
    inner.w["a"] = np.full(4, 9.0)          # the LoRA written in on load
    assert up._model_key(wired_model, clip_rec, "from the clip") == before
    print("chain upscale: LoRAs from the clip keep a finished clip current "
          "while the wired LoRA is loaded")


def un_base():
    return dict(vae="vae", pin_length="22", upscale_model="u", scale="2x",
                custom_scale=2.0, refine=True, make_video=False,
                sound="chain audio", codec="H.264", crf=14,
                encoder_speed="slow", audio_kbps="320", keep_frames=True,
                gpu_encode=False, make_movie=False, run_upscale=True,
                token_budget=70000, tile_overlap=64, min_tile_size=256,
                blend_curve="smooth", sampler_name="euler", start_noise=63.0,
                upscale_steps=4, model="m", conditioning=[["c", {}]],
                audio_vae="avae", unique_id="7")


def main():
    nodes_part(tempfile.mkdtemp())
    upscale_part(tempfile.mkdtemp())
    print("upscale guard test passed")


if __name__ == "__main__":
    main()
