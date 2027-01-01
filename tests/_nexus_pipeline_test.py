"""Nexus making a clip (nexus_pipeline.py), with ComfyUI and the Motion
Context nodes faked. Checks the order of the steps and what each one is
handed: settings, prompt reuse, the hold, Sparse Hold, the plugins,
the save and its record, the trim. No torch.

    python tests/_nexus_pipeline_test.py
"""

import os
import sys
import tempfile
import types
from pathlib import Path
from unittest.mock import Mock, patch

_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []
CALLS = []
QUALITY = []       # the CRF of every clip video written


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (" " + detail if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


class Img:
    """Stands in for an IMAGE batch [N, H, W, 3]."""

    def __init__(self, n, h=480, w=864):
        self.shape = (n, h, w, 3)

    def __getitem__(self, k):
        return Img(len(range(*k.indices(self.shape[0]))))


# ---------------------------------------------------------------------------
# fakes for the Motion Context nodes (nodes.py)
# ---------------------------------------------------------------------------

class Load:
    have = {1}

    def load(self, latent_path, clip_index=0, stock_format=False,
             folder="output"):
        CALLS.append(("load", latent_path, clip_index))
        if clip_index not in Load.have:
            raise FileNotFoundError("no slot")
        return ({"samples": ["prev"], "h3mc": {"chain_folder": latent_path,
                                               "shot": clip_index + 1}},
                clip_index, clip_index + 1)


class Hold:
    def apply(self, conditioning, latent, context_length,
              audio_context_length=18, geiru_drop=False, sound_release=12,
              context_latent=None, graph=None, unique_id=None):
        drop = 17 if geiru_drop else 0
        CALLS.append(("hold", context_length, audio_context_length,
                      geiru_drop, sound_release, context_latent is not None))
        if context_latent is None:
            return (conditioning, 0, dict(latent, note="first"), drop)
        return (conditioning + ["held"], int(context_length),
                dict(latent, note="held"), drop)


class Save:
    def save(self, latent, filename_prefix, clip_index=0, pin_frames=None,
             prompt=None, geiru_drop=None, conditioning=None, graph=None,
             unique_id=None, loras=None):
        CALLS.append(("save", filename_prefix, clip_index, pin_frames, prompt,
                      geiru_drop, conditioning, loras, latent.get("sampled"),
                      (latent.get("h3mc") or {}).get("upscale_guard")))
        root = Path(sys.modules["folder_paths"].get_output_directory())
        path = root / ("%s_%05d.safetensors" % (filename_prefix, clip_index))
        path.write_text(prompt, encoding="utf-8")
        return {"ui": {}, "result": (str(path),)}


class Trim:
    def trim(self, images, trim_frames, audio=None, fps=24.0, match_tail=True,
             geiru_drop=None, last_clip=False):
        CALLS.append(("trim", trim_frames, geiru_drop, fps))
        if last_clip:
            CALLS.append(("keeps its ending",))
            geiru_drop = 0
        n = images.shape[0] - trim_frames - (geiru_drop or 0)
        return (Img(n), audio)


def install(output):
    pkg = types.ModuleType("nxpipe_pkg")
    pkg.__path__ = [_PKG_DIR]
    sys.modules["nxpipe_pkg"] = pkg
    mc = types.ModuleType("nxpipe_pkg.nodes")
    mc.MiniMaxH3MotionContextLoadLatent = Load
    mc.MiniMaxH3MotionContext = Hold
    mc.MiniMaxH3MotionContextSaveLatent = Save
    mc.MiniMaxH3MotionContextTrim = Trim
    mc._resolve_latent_path = lambda path, clip_index=0, folder="output": (
        os.path.join(output, path, "clip_%05d.safetensors" % clip_index))
    sys.modules["nxpipe_pkg.nodes"] = mc
    sh = types.ModuleType("nxpipe_pkg.sparse_hold")

    class SparseHold:
        def apply(self, model, hold_frames=22, dense_after=24):
            CALLS.append(("sparse_hold", hold_frames, dense_after))
            return (model + "+dense",)
    sh.MiniMaxH3SparseHold = SparseHold
    sh.SPARSE_ON_MODEL = [True]
    sh.find_sparse_patches = lambda opts: ["patch"] if sh.SPARSE_ON_MODEL[0] else []
    sys.modules["nxpipe_pkg.sparse_hold"] = sh
    sg = types.ModuleType("nxpipe_pkg.sigma_tools")
    sg.start_noise_sigmas = lambda model, noise, steps, prefix="": (
        CALLS.append(("start_noise", model, noise, steps)) or "tail:%s/%s" % (noise, steps))
    sys.modules["nxpipe_pkg.sigma_tools"] = sg

    up = types.ModuleType("nxpipe_pkg.upscale_pass")

    class ChainUpscale:
        def run(self, **kw):
            CALLS.append(("upscale", kw))
            return {"ui": {}, "result": ("/out/h3_chain_upscale/h3_context/"
                                         "clip_%05d/clip_%05d.mp4"
                                         % (kw["clip_index"], kw["clip_index"]),
                                         None)}
    up.MiniMaxH3ChainUpscale = ChainUpscale
    sys.modules["nxpipe_pkg.upscale_pass"] = up

    class Adapter:
        # as the real one (Geiru Context Suite, Dec 2026): a Nexus plugin;
        # adapt is a plain instance method, returning (model, latent), and
        # writes its record into the latent's h3mc note. Its settings and
        # plugin description, as it lists them.
        FUNCTION = "adapt"
        NEXUS_PLUGIN = {
            "version": 1, "name": "Geiru protection",
            "icon": "M8 1.8l5 2v4c0 3.2-2.2 5.4-5 6.4-2.8-1-5-3.2-5-6.4v-4z",
            "order": ["degradation_protection", "source_clip",
                      "keystone_attention", "head_chunks", "block_mode",
                      "blocks", "context_noise", "context_noise_fade",
                      "capstone"],
            "always_on": ["geiru_protection"],
            "lock_when": {"blocks": {"block_mode": ["lighting blocks"]}},
            "touches": ["attention", "noise", "latent", "upscale_head"],
        }

        @classmethod
        def INPUT_TYPES(cls):
            return {"required": {
                "geiru_protection": ("BOOLEAN", {"default": True}),
                "degradation_protection": (["Motion Context", "MC and Upscale",
                                            "Upscale Only"],
                                           {"default": "MC and Upscale"}),
                "source_clip": ("INT", {"default": 1, "min": 1, "max": 99999}),
                "keystone_attention": ("FLOAT", {"default": 10.0, "min": 1.0,
                                                 "max": 100000.0, "step": 0.01}),
                "block_mode": (["lighting blocks", "custom blocks"],
                               {"default": "lighting blocks"}),
                "blocks": ("STRING", {"default": "31-33, 36-44, 47"}),
                "head_chunks": ("INT", {"default": 0, "min": 0, "max": 64}),
                "context_noise": ("FLOAT", {"default": 0.8, "min": 0.0,
                                            "max": 1.0, "step": 0.05}),
                "context_noise_fade": (["linear", "ease"], {"default": "linear"}),
                "capstone": (["off"] + [str(i) for i in range(51)],
                             {"default": "off"})},
                "optional": {"model": ("MODEL", {"lazy": True}),
                             "latent": ("LATENT", {"lazy": True})},
                "hidden": {"graph": "PROMPT", "unique_id": "UNIQUE_ID"}}

        @classmethod
        def h3mc_upscale_guard(cls, settings, recorded=None):
            return None

        def adapt(self, model=None, latent=None, **settings):
            CALLS.append(("adapt", dict(settings)))
            note = dict(latent.get("h3mc") or {}) if isinstance(latent, dict) else {}
            note["upscale_guard"] = {"class": "GeiruMotionContextAdapter",
                                     "settings": dict(settings)}
            return (model + "+geiru", dict(latent, protected=True, h3mc=note))
    class Tint:
        # a second plugin: touches attention like Geiru, no upscale guard
        FUNCTION = "go"
        NEXUS_PLUGIN = {"name": "Another tint", "touches": ["attention"]}

        @classmethod
        def INPUT_TYPES(cls):
            return {"required": {"model": ("MODEL",), "latent": ("LATENT",),
                                 "amount": ("FLOAT", {"default": 0.5,
                                                      "min": 0.0, "max": 1.0})}}

        def go(self, model, latent, amount):
            CALLS.append(("tint", amount))
            return (model + "+tint", latent, "extra output")

    class Broken:
        # breaks the spec: needs an image wire, and an unknown touch
        FUNCTION = "go"
        NEXUS_PLUGIN = {"name": "Broken one", "touches": ["sound"]}

        @classmethod
        def INPUT_TYPES(cls):
            return {"required": {"model": ("MODEL",), "latent": ("LATENT",),
                                 "picture": ("IMAGE",)}}

        def go(self, **kw):
            CALLS.append(("broken",))
            return (None, None)

    class Guard2:
        # another upscale guard
        FUNCTION = "go"
        NEXUS_PLUGIN = {"name": "Zed guard", "touches": ["upscale_head"]}

        @classmethod
        def INPUT_TYPES(cls):
            return {"required": {"model": ("MODEL",), "latent": ("LATENT",)}}

        @classmethod
        def h3mc_upscale_guard(cls, settings, recorded=None):
            return None

        def go(self, model, latent):
            return (model, latent)

    class NotPlugin:
        FUNCTION = "go"

    nodes = types.ModuleType("nodes")
    nodes.NODE_CLASS_MAPPINGS = {"GeiruMotionContextAdapter": Adapter,
                                 "TintPlugin": Tint, "BrokenPlugin": Broken,
                                 "GuardTwo": Guard2, "Plain": NotPlugin}
    sys.modules["nodes"] = nodes
    fp = types.ModuleType("folder_paths")
    fp.get_output_directory = lambda: output
    fp.get_input_directory = lambda: "/in"
    fp.get_full_path = lambda kind, name: None if str(name).startswith("missing") else "/models/%s/%s" % (kind, name)
    sys.modules["folder_paths"] = fp


class Cache:
    def __init__(self):
        self.calls = []

    def get(self, cfg, need_clip=True, need_audio_vae=False):
        self.calls.append(("get", need_clip, need_audio_vae))
        return {"model": "work", "clip": "clip" if need_clip else None,
                "vae": "vae", "audio_vae": "avae",
                "reloaded": False, "rebuilt": False}

    def sampler_model(self, work, patches):
        self.calls.append(("sampler_model", dict(patches)))
        return work + "+speed"

    def drop_sample(self, memory=None):
        self.calls.append(("drop_sample",) if memory is None
                          else ("drop_sample", memory))

    def release_clip(self):
        self.calls.append(("release_clip",))

    def vaes(self, cfg):
        self.calls.append(("vaes",))
        return "vae", "avae"

    def status(self):
        return {}


def wire(P, M, R):
    P.models.CACHE = Cache()
    P.models.set_fits_in_ram = lambda ready: True

    def call_node(name, **kw):
        CALLS.append(("node", name, {k: v for k, v in kw.items()
                                     if k not in ("clip", "vae", "audio_vae")}))
        if name in ("MiniMaxH3ImageToVideo", "MiniMaxH3ReferenceToVideo"):
            return (["cond:" + kw["prompt"]], {"samples": "empty"})
        if name == "SamplerCustomAdvanced":
            if str(kw.get("sigmas", "")).startswith("tail:"):
                return ({"samples": "refined", "from": kw["latent_image"]}, None)
            return ({"samples": "sampled", "sampled": True}, None)
        if name == "LTXVSeparateAVLatent":
            av = kw["av_latent"]["samples"]
            return ("video<%s>" % av, "audio<%s>" % av)
        if name == "LTXVConcatAVLatent":
            return ({"samples": "%s+%s" % (kw["video_latent"], kw["audio_latent"]),
                     "sampled": True},)
        if name in ("GeiruMotionContextAdapter", "TintPlugin", "GuardTwo"):
            # the real bridge, so a plugin is called the way ComfyUI
            # calls it (an instance, made first)
            import nxpipe_pkg.nexus_bridge as bridge
            return bridge.call_node(name, **kw)
        if name == "VAEDecode":
            return (Img(124 if kw["samples"] else 0),)
        if name == "VAEDecodeAudio":
            return ({"waveform": None, "sample_rate": 48000},)
        return ("<%s>" % name,)
    P.call_node = call_node
    P.first = lambda name, **kw: call_node(name, **kw)[0]

    def video_file(images, audio, path, crf=None):
        QUALITY.append(crf)
        CALLS.append(("video", path, images.shape[0]))
        Path(path).write_bytes(b"video")
        return "libx264"

    # Exercise the real publication transaction with tiny stand-in files.
    publish = P.view.publish_take

    def publish_take(chain, clip, latent, video, meta, out=""):
        CALLS.append(("take", chain, clip, latent, video, meta["seed"],
                      meta["frames"], out))
        return publish(chain, clip, latent, video, meta, out=out)

    P.write_clip_video = video_file
    P.view.publish_take = publish_take
    R.load_image = lambda name: "IMG:" + name
    R.stamp = lambda name: [1, 1] if name else None
    R.load_reference_set = lambda refs, cap: {
        "ref_images": ["IMG:" + i["name"] for i in refs["ref_images"]],
        "ref_videos": [], "ref_video_audios": [], "ref_audios": [],
        "ref_image_size": refs["ref_image_size"]}
    R.apply_refmods = lambda cond, rows: cond + ["refmods:%d" % len(rows)]
    P.clear_cond()


def base(**kw):
    st = {"mode": "t2v", "user_prompt": "a knight walks",
          "model_file": "h3.safetensors", "clip_file": "qwen.safetensors",
          "vae_file": "v.safetensors", "vae_audio_file": "a.safetensors",
          "loras": [{"name": "turbo.safetensors", "strength_model": 0.8,
                     "trigger_words": "turbo style"},
                    {"name": "off.safetensors", "enabled": False,
                     "trigger_words": "never"}],
          "frames": 124, "width": 860, "height": 480, "steps": 8, "seed": 5,
          "chain_folder": "h3_context", "clip_index": 1,
          "context_length": 22, "audio_context_length": 18,
          "sound_release": 12, "geiru_drop": False, "patches": {},
          "lr_refine": False}
    st.update(kw)
    return st


def of(kind):
    return [c for c in CALLS if c[0] == kind]


def nodes_named(name):
    return [c[2] for c in CALLS if c[0] == "node" and c[1] == name]


def settings_checks(P):
    check("memory class passes through, anything else is auto",
          P.upscale_settings({"memory": "32"})["memory"] == "32"
          and P.upscale_settings({"memory": "12"})["memory"] == "auto"
          and P.upscale_settings({})["memory"] == "auto")
    s = P.settings(base(frames=130, width=860, context_length=30,
                        chain_folder="../../etc/my chain!",
                        ref_images=[{"name": "a.png"}] * 12,
                        refmods=[{"name": "hangar", "strength": 3, "copies": 40},
                                 {"name": "(none)"}, {"name": "x", "strength": 0}]))
    check("prompt gets the trigger words of LoRAs that are on",
          s["prompt"] == "turbo style, a knight walks", s["prompt"])
    s2 = P.settings(base(loras=[{"name": "b.safetensors", "trigger_words": "aaa", "strength_model": 0, "strength_clip": 0},
                                {"name": "(none)", "trigger_words": "none"},
                                {"name": "b.safetensors", "trigger_words": "bbb", "strength_model": 0.8}]))
    check("no trigger from an inactive LoRA row, even with the same file active",
          s2["prompt"] == "bbb, a knight walks", s2["prompt"])
    check("length snaps up to the grid", s["frames"] == 141)
    check("width snaps to 32", s["width"] == 864)
    check("carry-over snaps down to a hold window", s["hold"] == 22)
    check("chain folder cannot climb out and is tidied",
          s["chain"] == "etc/my_chain_", s["chain"])
    check("pictures cut to the node's 9",
          len(s["refs"]["ref_images"]) == 9)
    check("RefMods tidied: clamped, blanks and zero strength left out",
          s["refmods"] == [{"name": "hangar", "strength": 1.0, "copies": 10}],
          str(s["refmods"]))
    check("empty chain name falls back to h3_context",
          P.settings(base(chain_folder=" "))["chain"] == "h3_context")
    e = base(user_prompt="idea", enhanced="full prompt")
    check("your prompt is rendered unless the enhanced one is picked",
          P.settings(e)["prompt"].endswith("idea"))
    check("the enhanced prompt is rendered when picked",
          P.settings(dict(e, use_enhanced=True))["prompt"].endswith("full prompt"))
    check("an empty enhanced prompt falls back to yours",
          P.settings(dict(e, use_enhanced=True, enhanced=" "))["prompt"].endswith("idea"))
    check("a synced prompt is the one rendered",
          P.settings(dict(e, use_enhanced=True, sync_prompt="clip 2"))["prompt"].endswith("clip 2")
          and P.settings(dict(e, sync_prompt=None))["prompt"].endswith("idea"))
    for text, says in (("full prompt", "Set Render with to Enhanced"), ("", "Write what happens")):
        why = ""
        try:
            P.make_clip(base(user_prompt=" ", enhanced=text, **({} if text else {"loras": []})))
        except ValueError as err:
            why = str(err)
        check("an empty prompt says what to do", "Your prompt is empty" in why and says in why, why)


def key_checks(P, M):
    st = base()
    cfg = M.adapt(st)
    k = P.cond_key(P.settings(st), cfg, False)
    check("a new seed keeps the prompt key",
          k == P.cond_key(P.settings(base(seed=99, steps=20)), cfg, False))
    check("a new prompt changes it",
          k != P.cond_key(P.settings(base(user_prompt="x")), cfg, False))
    check("a new length changes it",
          k != P.cond_key(P.settings(base(frames=175)), cfg, False))
    i2v = base(mode="i2v", start_image="s.png", end_image="e.png")
    a = P.cond_key(P.settings(i2v), cfg, True)
    b = P.cond_key(P.settings(dict(i2v, start_image="other.png")), cfg, True)
    check("continuing: the first frame is not part of the key", a == b)
    ref = base(mode="ref", ref_images=[{"name": "k.png"}])
    a = P.cond_key(P.settings(ref), cfg, False)
    b = P.cond_key(P.settings(dict(ref, refmods=[{"name": "m"}])), cfg, False)
    check("RefMods are applied after the cache, not part of the key", a == b)
    s = P.settings(st)
    weights = M.file_keys(cfg)
    main, _ = P.stage_keys(s, cfg, k, weights, None)
    for part in ("model", "clip", "vae", "audio_vae", "loras"):
        changed = dict(weights)
        changed[part] = ["replacement"] if part == "loras" else "replacement"
        cond = P.cond_key(s, cfg, False, changed)
        check("same-name %s replacement invalidates the right caches" % part,
              (cond == k) == (part == "model")
              and P.stage_keys(s, cfg, cond, changed, None)[0] != main)
    model_only = dict(cfg, loras=[dict(cfg["loras"][0], strength_clip=0)])
    changed = dict(weights, loras=["replacement"])
    cond = P.cond_key(s, model_only, False, weights)
    check("model-only LoRA replacement keeps prompt but invalidates sampling",
          cond == P.cond_key(s, model_only, False, changed)
          and P.stage_keys(s, model_only, cond, weights, None) !=
          P.stage_keys(s, model_only, cond, changed, None))


GEIRU_DEFAULTS = {"geiru_protection": True,
                  "degradation_protection": "MC and Upscale", "source_clip": 1,
                  "keystone_attention": 10.0, "block_mode": "lighting blocks",
                  "blocks": "31-33, 36-44, 47", "head_chunks": 0,
                  "context_noise": 0.8, "context_noise_fade": "linear",
                  "capstone": "off"}


def adapter_checks(P):
    guard = {"upscale_guard": {"class": "G", "settings": {}}}
    src = {"samples": 1, "h3mc": dict(guard, hold="masked")}
    lost = P.keep_note(src, {"samples": 2})
    check("a lost note is put back on the finished latent",
          lost["h3mc"] == src["h3mc"] and lost["samples"] == 2)
    kept = {"samples": 2, "h3mc": {"hold": "masked", "held": [0, 7]}}
    merged = P.keep_note(src, kept)
    check("a partial note gets the missing record, its own keys win",
          merged["h3mc"]["upscale_guard"] == guard["upscale_guard"]
          and merged["h3mc"]["held"] == [0, 7])
    same = {"samples": 2, "h3mc": dict(src["h3mc"])}
    check("a whole note is left as it is", P.keep_note(src, same) is same)
    check("no note to keep, nothing changes",
          P.keep_note({"samples": 1}, kept) is kept)
    DEF = GEIRU_DEFAULTS
    G = "GeiruMotionContextAdapter"
    import nxpipe_pkg.nexus_plugins as NP
    found = {p["node"]: p for p in NP.find()}
    check("plugins found by their NEXUS_PLUGIN, nothing else",
          sorted(found) == ["BrokenPlugin", "GeiruMotionContextAdapter",
                            "GuardTwo", "TintPlugin"], str(sorted(found)))
    check("plugins run in name order",
          [p["name"] for p in NP.find()] == ["Another tint", "Broken one",
                                             "Geiru protection", "Zed guard"])
    check("Geiru's description read as written",
          found[G]["always_on"] == ["geiru_protection"]
          and found[G]["lock_when"] == {"blocks": {"block_mode":
                                                   ["lighting blocks"]}}
          and found[G]["touches"] == ["attention", "noise", "latent",
                                      "upscale_head"]
          and found[G]["guard"] and not found[G]["problem"])
    bad = found["BrokenPlugin"]["problem"]
    check("a plugin that breaks the spec says how",
          "Broken one can't run as a Nexus plugin" in bad and "sound" in bad
          and "picture input needs a IMAGE wire" in bad, bad)
    check("an upscale guard without upscale_head in touches is refused",
          "does not list upscale_head" in NP.describe("X", type(
              "X", (), {"NEXUS_PLUGIN": {"name": "X", "touches": ["noise"]},
                        "FUNCTION": "go", "go": lambda self: None,
                        "h3mc_upscale_guard": classmethod(lambda c, s: None),
                        "INPUT_TYPES": classmethod(lambda c: {"required": {
                            "model": ("MODEL",), "latent": ("LATENT",)}})}))
          ["problem"])
    check("a newer spec version is refused, naming it",
          "spec version 2" in NP.describe("Y", type("Y", (), {
              "NEXUS_PLUGIN": {"name": "Y", "version": 2,
                               "touches": ["noise"]},
              "FUNCTION": "go", "go": lambda self: None,
              "INPUT_TYPES": classmethod(lambda c: {"required": {
                  "model": ("MODEL",), "latent": ("LATENT",)}})}))["problem"])
    check("an icon that is not a plain SVG path is dropped",
          NP.describe("Z", type("Z", (), {"NEXUS_PLUGIN": {
              "name": "Z", "touches": ["noise"],
              "icon": "M1 1\"/><script>x</script>"},
              "FUNCTION": "go", "go": lambda self: None,
              "INPUT_TYPES": classmethod(lambda c: {"required": {
                  "model": ("MODEL",), "latent": ("LATENT",)}})}))["icon"] == "")

    st = {"plugins": {G: {"on": True, "values": {
        "degradation_protection": "Upscale Only", "capstone": 12,
        "source_clip": "500000", "keystone_attention": 0.2, "head_chunks": 99,
        "block_mode": "custom blocks", "blocks": "10-12",
        "context_noise_fade": "wobble", "junk": 1, "model": "x"}}}}
    on = NP.active(st)
    values = on[0][1] if on else None
    check("plugin settings checked against the node's own inputs",
          values == dict(DEF, degradation_protection="Upscale Only",
                         source_clip=99999, keystone_attention=1.0,
                         head_chunks=64, block_mode="custom blocks",
                         blocks="10-12"),
          str(values))
    st["plugins"][G]["values"]["geiru_protection"] = False
    check("an always_on switch is always on, even if saved as off",
          NP.active(st)[0][1]["geiru_protection"] is True)
    st["plugins"][G]["values"]["capstone"] = "12"
    check("capstone is text: \"12\" is kept",
          NP.active(st)[0][1]["capstone"] == "12")
    st["plugins"][G]["values"]["block_mode"] = "lighting blocks"
    check("a locked setting runs at its default",
          NP.active(st)[0][1]["blocks"] == "31-33, 36-44, 47")
    st["plugins"][G]["values"]["block_mode"] = "custom blocks"
    check("plugin off, nothing runs",
          NP.active({"plugins": {G: {"on": False}}}) == [])
    check("never set, the node's defaults",
          NP.active({"plugins": {G: {"on": True}}})[0][1] == DEF)
    try:
        NP.active({"plugins": {"BrokenPlugin": {"on": True}}})
        err = ""
    except RuntimeError as e:
        err = str(e)
    check("a broken plugin switched on stops the run", "Switch it off" in err)
    try:
        NP.active({"plugins": {G: {"on": True}, "GuardTwo": {"on": True}}})
        err = ""
    except RuntimeError as e:
        err = str(e)
    check("two upscale guards on together stop the run",
          "both guard the upscale" in err, err)
    both = NP.active({"plugins": {G: {"on": True}, "TintPlugin": {"on": True},
                                  "Gone": {"on": True}}})
    check("two plugins that both touch attention run, in name order; a "
          "missing one is skipped",
          [i["node"] for i, _ in both] == ["TintPlugin", G])
    check("the clash is named",
          NP.clashes([i for i, _ in both]) == [("Another tint",
                                                "Geiru protection",
                                                ["attention"])])
    g = P.upscale_graph(st, {"3": {"class_type": "KSampler", "inputs": {}},
                             "9": {"class_type": G, "inputs": {}}})
    check("the upscale gets the plugins that are on with the panel's "
          "settings, and no workflow copy",
          sorted(g) == ["3", "nexus_plugin_0"]
          and g["nexus_plugin_0"]["class_type"] == G
          and g["nexus_plugin_0"]["inputs"]["capstone"] == "12")
    check("no plugin on, nothing handed to the upscale",
          sorted(P.upscale_graph({}, {"3": {}})) == ["3"])
    try:
        P.no_plugin_node({"9": {"class_type": G}})
        err = ""
    except ValueError as e:
        err = str(e)
    check("a plugin's node in the workflow stops the run, named",
          "Remove the Geiru protection node" in err, err)
    check("stage keys follow the plugin settings",
          P.plugin_keys(st) != P.plugin_keys({}) and P.plugin_keys({}) == [])


def run_checks(P, R):
    try:
        P.make_clip(base(loras=[{"name": "missing_style.safetensors"}]), graph={})
        err = ""
    except FileNotFoundError as e:
        err = str(e)
    check("a LoRA with no file stops the run and is named",
          "missing_style.safetensors" in err, err)
    del CALLS[:]
    res = P.make_clip(base(), graph={})
    enc = nodes_named("MiniMaxH3ImageToVideo")
    check("clip 1: Image to Video with the snapped size and length",
          enc and enc[0]["width"] == 864 and enc[0]["length"] == 124
          and "first_frame" not in enc[0])
    check("clip 1: nothing loaded from the chain", not of("load"))
    hold = of("hold")
    check("clip 1: hold called with no previous clip, settings passed",
          hold == [("hold", "22", 18, False, 12, False)], str(hold))
    s = nodes_named("RandomNoise")
    check("seed reaches the noise", s and s[0]["noise_seed"] == 5)
    sch = nodes_named("BasicScheduler")
    check("steps and scheduler reach the scheduler",
          sch and sch[0]["steps"] == 8 and sch[0]["scheduler"] == "simple")
    save = of("save")
    check("staged clip 1 with its record",
          save and save[0][2:6] == (1, 0, "turbo style, a knight walks", 0)
          and save[0][7] == [("turbo.safetensors", 0.8)] and save[0][8],
          str(save))
    check("the record keeps the plain prompt conditioning",
          save and save[0][6] == ["cond:turbo style, a knight walks"])
    check("trimmed with the hold and drop, at 24 fps",
          of("trim") == [("trim", 0, 0, 24.0)])
    root = Path(P.view.output_dir())
    live = root / "Nexus/h3_context"
    take = of("take")[0]
    latent, video = map(Path, take[3:5])
    check("both files staged outside Nexus; staging cleaned on success",
          latent.parent == video.parent and latent.parent.parent == root
          and latent.parent != root / "Nexus" and not latent.parent.exists()
          and of("video") == [("video", str(video), 124)], str(take))
    check("published latent, video and take with the clip's metadata",
          take[1:3] == ("h3_context", 1) and take[5:] == (5, 124, "")
          and (live / "clip_00001.safetensors").read_text() == save[0][4]
          and (live / "video/clip_00001.mp4").read_bytes() == b"video")
    check("result describes the clip and points the viewer at the take",
          res["clip"] == 1 and res["frames"] == 124 and res["held"] == 0
          and res["take"] == 1 and res["filename"] == "take_001.mp4"
          and res["latent"] == "clip_00001.safetensors" and res["size_bytes"] == 5
          and res["subfolder"] == "Nexus/h3_context/video/takes/clip_00001",
          str((res["filename"], res["subfolder"])))
    check("text encoder loaded for the first encode",
          P.models.CACHE.calls[0] == ("get", True, True))
    check("no plugin on, no protection", not of("adapt")
          and res["protected"] == [])

    del CALLS[:]
    P.models.CACHE.calls = []
    P.make_clip(base(seed=6), graph={})
    check("new seed: prompt reused, text encoder not loaded",
          not nodes_named("MiniMaxH3ImageToVideo")
          and P.models.CACHE.calls[0] == ("get", False, True))

    del CALLS[:]
    patches = {"sparse": {"enabled": True}, "attention": {"enabled": True}}
    res = P.make_clip(base(clip_index=2, geiru_drop=True, frames=175,
                           mode="i2v", start_image="s.png", end_image="e.png",
                           patches=patches, dense_after=12,
                           plugins={"GeiruMotionContextAdapter": {
                               "on": True, "values": {
                                   "degradation_protection": "MC and Upscale"}},
                               "TintPlugin": {"on": True,
                                              "values": {"amount": 2}}}),
                      graph={})
    check("clip 2: clip 1 loaded from the chain",
          of("load") == [("load", "Nexus/h3_context", 1)])
    check("clip 2: hold gets the previous clip and Geiru drop",
          of("hold") == [("hold", "22", 18, True, 12, True)], str(of("hold")))
    enc = nodes_named("MiniMaxH3ImageToVideo")
    check("clip 2 First / Last: first frame left out, last frame kept",
          enc and "first_frame" not in enc[0]
          and enc[0].get("last_frame") == "IMG:e.png")
    check("Sparse on (it wins over Sage): Sparse Hold on the join",
          of("sparse_hold") == [("sparse_hold", 22, 12)])
    check("plugins protect with the panel's settings, in name order",
          of("adapt") == [("adapt", GEIRU_DEFAULTS)]
          and of("tint") == [("tint", 1.0)]
          and res["protected"] == ["Another tint", "Geiru protection"],
          str(res["protected"]))
    g = nodes_named("BasicGuider")
    check("sampler gets the speed, dense-join and plugin model",
          g and g[0]["model"] == "work+speed+dense+tint+geiru", str(g))
    check("sampler gets the held conditioning",
          g and g[0]["conditioning"][-1] == "held")
    save = of("save")
    check("record: carry-over 22, Geiru drop 17, plain conditioning",
          save and save[0][3] == 22 and save[0][5] == 17
          and save[0][6][-1] != "held")
    check("the adapter's upscale_guard record reaches Save Latent, even "
          "though this test's sampler drops the note",
          save and save[0][9] == {"class": "GeiruMotionContextAdapter",
                                  "settings": GEIRU_DEFAULTS}, str(save))
    check("trim takes off the hold and the drop",
          of("trim") == [("trim", 22, 17, 24.0)]
          and res["frames"] == 124 - 22 - 17)

    del CALLS[:]
    P.make_clip(base(clip_index=2, patches={"sparse": {"enabled": False}}),
                graph={})
    check("Sparse off: no Sparse Hold", not of("sparse_hold"))
    del CALLS[:]
    P.make_clip(base(clip_index=1, patches={"sparse": {"enabled": True}}),
                graph={})
    check("clip 1 under Sparse: no join, no Sparse Hold", not of("sparse_hold"))
    sys.modules["nxpipe_pkg.sparse_hold"].SPARSE_ON_MODEL[0] = False
    try:
        P.make_clip(base(clip_index=2, patches={"sparse": {"enabled": True}}),
                    graph={})
        ok = False
    except RuntimeError as e:
        ok = "Sparse Attention is on but is not on the model" in str(e)
    sys.modules["nxpipe_pkg.sparse_hold"].SPARSE_ON_MODEL[0] = True
    check("Sparse on but missing from the model: a clear Nexus error", ok)
    check("the sampling clone is dropped on sparse setup failure",
          P.models.CACHE.calls[-1] == ("drop_sample",))

    del CALLS[:]
    res = P.make_clip(base(mode="ref", ref_images=[{"name": "k.png"}],
                           refmods=[{"name": "hangar", "strength": 0.9}]),
                      graph={})
    enc = nodes_named("MiniMaxH3ReferenceToVideo")
    check("Reference: pictures numbered for the node",
          enc and enc[0]["ref_images"] == {"ref_image_1": "IMG:k.png"})
    voice = [{"n": 1, "name": "Ana", "file": "ana.wav", "path": "ana.wav"}]
    with patch.object(P.voices, "sent", lambda st: voice), \
            patch.object(P.voices, "load", lambda v: "SOUND:" + v["file"]):
        for _ in range(2):
            P.make_clip(base(mode="ref", ref_images=[{"name": "k.png"}]), graph={})
        heard = nodes_named("MiniMaxH3ReferenceToVideo")[1:]
        voice = [dict(voice[0], file="new.wav")]
        P.make_clip(base(mode="ref", ref_images=[{"name": "k.png"}]), graph={})
    check("Reference: a saved voice goes to H3 as a sound",
          len(heard) == 1 and heard[0]["ref_audios"] == {"ref_audio_1": "SOUND:ana.wav"})
    check("Reference: a new recording is encoded again",
          nodes_named("MiniMaxH3ReferenceToVideo")[-1]["ref_audios"] == {"ref_audio_1": "SOUND:new.wav"})
    save = of("save")
    check("Reference: RefMods applied, and kept in the record",
          save and save[0][6][-1] == "refmods:1")

    try:
        P.make_clip(base(clip_index=5), graph={})
        ok = False
    except FileNotFoundError as e:
        ok = "Clip 4" in str(e) and "clip 5" in str(e)
    check("a missing previous clip says which one", ok)
    try:
        P.make_clip(base(user_prompt="", loras=[]), graph={})
        ok = False
    except ValueError:
        ok = True
    check("an empty prompt is refused", ok)
    try:
        P.make_clip(base(mode="i2v"), graph={})
        ok = False
    except ValueError as e:
        ok = "first or a last frame" in str(e)
    check("First / Last with no frames on clip 1 is refused", ok)


def publication_checks(P):
    """Failure or cancellation must not publish half of a new clip."""
    root = Path(P.view.output_dir())
    chain = "nested/staging_test"
    st = base(clip_index=2, chain_folder=chain, up_output="finals")
    first = P.first

    def with_audio(name, **kw):
        if name == "VAEDecodeAudio":
            return {"waveform": [Mock()], "sample_rate": 48000}
        return first(name, **kw)

    with patch.object(P, "first", with_audio), \
            patch.object(P.view, "join_sound", return_value=[[0.25]]):
        P.make_clip(st)
    video = Path(P.view.clip_video(chain, 2))
    join = Path(P.view.join_path(video))
    check("the optional join is published with the take and the output folder",
          join.is_file() and of("take")[-1][-1] == "finals"
          and P.view.list_takes(chain, 2)["takes"][0]["has_join"])

    def snapshot():
        return {p.relative_to(root): p.read_bytes()
                for p in (root / P.reg.chain_rel(chain)).rglob("*") if p.is_file()}

    ending = Path(P.view.end_path(video))
    del CALLS[:]
    P.make_clip(dict(st, geiru_drop=True))
    check("Geiru drop: the 17 frames it cuts are kept beside the clip",
          ending.is_file() and [c[2] for c in of("video")][1:] == [17]
          and not list(video.parent.glob("*.part.mp4")), of("video"))
    whole = P.write_clip_video

    def no_ending(images, audio, path, **kw):
        if path.endswith(".part.mp4"):
            raise OSError("disk full")
        return whole(images, audio, path, **kw)

    with patch.object(P, "write_clip_video", no_ending):
        P.make_clip(dict(st, geiru_drop=True))
    check("an ending that cannot be written costs only the ending",
          video.is_file() and not ending.exists())
    P.make_clip(dict(st, geiru_drop=True))
    del CALLS[:]
    with patch.object(P, "first", with_audio), \
            patch.object(P.view, "join_sound", return_value=[[0.25]]):
        P.make_clip(st)
    check("without Geiru drop there is none, and the one before it goes",
          not ending.exists() and len(of("video")) == 1)

    before = snapshot()
    for target, name, failure in (
            (P, "write_clip_video", KeyboardInterrupt()),
            (P.view, "_write_json", OSError("index unavailable"))):
        del CALLS[:]
        with patch.object(target, name, side_effect=failure):
            try:
                P.make_clip(dict(st, user_prompt="new version"))
                raised = False
            except (KeyboardInterrupt, OSError) as exc:
                raised = exc is failure
        staging = (root / of("save")[0][1]).parent
        check("%s failure propagates, leaves the take intact and cleans staging" % name,
              raised and snapshot() == before and not staging.exists()
              and bool(of("take")) == (name == "_write_json"))
    P.make_clip(st)
    check("a new take without join clears only the live join",
          not join.exists() and P.view.list_takes(chain, 2)["takes"][0]["has_join"])


def sampling_checks(P):
    """ComfyUI's samplers and schedulers, with the ones other packs add."""
    reg = P.reg
    # a real ComfyUI may be importable here: keep it out for this one
    real = sys.modules.get("comfy.samplers")
    sys.modules["comfy.samplers"] = None
    try:
        check("lists outside ComfyUI: ours", reg.sampling_lists() == (list(reg.SAMPLERS), list(reg.SCHEDULERS)))
    finally:
        if real is None:
            del sys.modules["comfy.samplers"]
        else:
            sys.modules["comfy.samplers"] = real
    comfy, cs = types.ModuleType("comfy"), types.ModuleType("comfy.samplers")
    comfy.samplers = cs
    cs.SAMPLER_NAMES = ["euler", "heun", "res_multistep", "res_2m"]
    cs.SCHEDULER_NAMES = ["simple", "beta", "kl_optimal"]
    with patch.dict(sys.modules, {"comfy": comfy, "comfy.samplers": cs}):
        check("ours first, then the rest", reg.sampling_lists() == (
            ["res_multistep", "euler", "heun", "res_2m"], ["simple", "beta", "kl_optimal"]), reg.sampling_lists())
        why = reg.sampling_problem("euler", "beta57")
        check("missing scheduler named", "scheduler beta57" in why, why)
        cs.SCHEDULER_NAMES.append("beta57")
        check("one a pack adds later is there", not reg.sampling_problem("res_2m", "beta57")
              and "beta57" in reg.sampling_lists()[1])

        def stops(**kw):
            try:
                P.check_sampling(P.settings(base(**kw)))
            except ValueError as e:
                return str(e)
            return ""
        check("a run stops on a missing one", "bong_tangent" in stops(scheduler="bong_tangent")
              and "sampler res_9" in stops(sampler_name="res_9"))
        check("custom sigmas need no scheduler", not stops(
            scheduler="bong_tangent", custom_sigmas=True, sigmas="1, 0.5, 0"))


def sigma_checks(P, make):
    """The custom sigmas list, in place of the steps and the scheduler."""
    read = P.reg.read_sigmas
    check("sigmas: commas, spaces, brackets and new lines",
          read("[1.0, .9; 0.5\n1e-1 0]") == [1.0, 0.9, 0.5, 0.1, 0.0])
    check("sigmas: a missing 0 is added", read("1, 0.5") == [1.0, 0.5, 0.0])

    def why(text):
        try:
            read(text)
        except ValueError as e:
            return str(e)
        return ""
    for text, part in (("1, x2, 0", "'x2' is not a number"), ("1, nan", "'nan'"),
                       ("1.2, 0", "1.2 is above 1"), ("1, -0.1", "-0.1 is below 0"),
                       ("1, 0.5, 0.7", "0.7 comes after 0.5"), ("1, 1, 0", "1 comes after 1"),
                       ("1, 0, 0", "0 comes after 0"), ("", "empty"), ("0", "empty"),
                       (" ".join("%.4f" % (1 - i / 300) for i in range(299)), "more than the 200")):
        check("sigmas: refused, %s" % part, part in why(text), why(text))

    s = P.settings(base(steps=20, custom_sigmas=False, sigmas="1, 0.5, 0"))
    check("sigmas off: the list is ignored", s["sigmas"] is None and s["steps"] == 20)
    s = P.settings(base(steps=20, custom_sigmas=True, sigmas="1, 0.5, 0"))
    check("sigmas on: the list decides the steps", s["steps"] == 2)
    P.clear_stages()
    stages = []
    with patch.object(P, "_sigma_tensor", lambda v: ("list", tuple(v))):
        del CALLS[:]
        on = lambda text, **kw: base(seed=5, custom_sigmas=True, sigmas=text, lr_refine=True, **kw)
        make(on("1, 0.5"), graph=None, send=lambda **kw: stages.append(kw))
        used = [c[2]["sigmas"] for c in CALLS if c[1] == "SamplerCustomAdvanced"]
        check("sigmas: the main pass gets the list, the refine keeps its own",
              used[0] == ("list", (1.0, 0.5, 0.0)) and used[1].startswith("tail:")
              and not nodes_named("BasicScheduler"), str(used))
        check("sigmas: the progress counts the list's steps",
              any(k.get("stage") == "sample" and k.get("total") == 2 for k in stages))
        del CALLS[:]
        make(on("1 0.5 0", steps=7, scheduler="beta"), graph=None)
        check("sigmas: the same list again is reused, whatever Steps says",
              not nodes_named("SamplerCustomAdvanced"))
        make(on("1, 0.6, 0"), graph=None)
        check("sigmas: another list samples again", len(nodes_named("SamplerCustomAdvanced")) == 2)
    del CALLS[:]
    try:
        make(on("1, 2"), graph=None)
        said = ""
    except ValueError as e:
        said = str(e)
    check("sigmas: a bad list stops before anything runs",
          "2 is above 1" in said and not CALLS, said)
    P.run_upscale(on("1, 2", scale="1x"))
    check("sigmas: an upscale doesn't mind the list", bool(of("upscale")))


def between_steps_checks(P):
    """ComfyUI's clean-up between nodes, which Nexus's own steps need too."""
    order = []
    names = lambda: [c[1] for c in CALLS if c[0] == "clean"
                     or c[1] == "SamplerCustomAdvanced"
                     or c[1] == "MiniMaxH3ImageToVideo"]
    encode, sample = "MiniMaxH3ImageToVideo", "SamplerCustomAdvanced"
    with patch.object(P.vram, "between_steps",
                      lambda why="": CALLS.append(("clean", why))):
        del CALLS[:]
        P.clear_cond()
        P.make_clip(base(user_prompt="clean up", lr_refine=True), graph=None)
        check("cleaned up after the prompt and between the two passes",
              names() == [encode, "sampling", sample, "the low-res refine", sample],
              str(names()))
        del CALLS[:]
        P.make_clip(base(user_prompt="clean up"), graph=None)
        check("refine off: cleaned up before sampling only",
              names() == ["sampling", sample], str(names()))

    check("no Dynamic VRAM, or no ComfyUI: nothing to do",
          P.vram.between_steps("sampling") is False)
    mod = lambda name, **kw: vars(m := types.ModuleType(name)).update(kw) or m
    pins = {"card": {"active": True}}
    dyn = types.SimpleNamespace(is_dynamic=lambda: True, load_device="card",
                                model=types.SimpleNamespace(dynamic_pins=pins))
    plain = types.SimpleNamespace(is_dynamic=lambda: False)
    memory = mod("comfy.memory_management", aimdo_enabled=True)

    def buffers():
        order.append("buffers")
        raise RuntimeError("no")
    mm = mod("comfy.model_management", reset_cast_buffers=buffers,
             loaded_models=lambda: [dyn, None, plain],
             cleanup_ephemeral_models=lambda: order.append("ephemeral"))
    mp = mod("comfy.model_prefetch",
             cleanup_prefetch_queues=lambda: order.append("graph"))
    vbar = mod("comfy_aimdo.model_vbar", vbars_reset_watermark_limits=lambda:
               order.append("limits %s" % pins["card"]["active"]))
    fakes = {"comfy": mod("comfy", memory_management=memory, model_management=mm,
                          model_prefetch=mp),
             "comfy.memory_management": memory, "comfy.model_management": mm,
             "comfy.model_prefetch": mp, "comfy_aimdo": mod("comfy_aimdo", model_vbar=vbar),
             "comfy_aimdo.model_vbar": vbar}
    with patch.dict(sys.modules, fakes), patch.object(P.vram._LOG, "warning") as said:
        ran = P.vram.between_steps("sampling")
        check("the same clean-ups in ComfyUI's order, one failing doesn't stop the rest",
              ran and order == ["graph", "buffers", "limits False", "ephemeral"]
              and said.call_count == 1, str(order))
        memory.aimdo_enabled = False
        del order[:]
        check("Dynamic VRAM off: left alone",
              P.vram.between_steps() is False and not order)


def memory_checks(P):
    cache = P.models.CACHE
    with patch.object(P.models, "set_fits_in_ram", return_value=False) as fits:
        cache.calls.clear()
        P.make_clip(base(user_prompt="low RAM"))
        check("low RAM: release clears the run's text encoder reference",
              fits.call_args.args[0]["clip"] is None and ("release_clip",) in cache.calls)
    for name, operation in (("clip", P.make_clip), ("upscale", P.run_upscale)):
        cache.calls.clear()
        with patch.object(cache, "sampler_model", side_effect=RuntimeError("patch failed")):
            try:
                operation(base(scale="1x"))
                raised = False
            except RuntimeError as exc:
                raised = str(exc) == "patch failed"
        check("failed clone setup drops the clone for %s" % name,
              raised and cache.calls[-1] == ("drop_sample",))
        cache.calls.clear()
        P.clear_stages()
        operation(base(scale="1x", memory="32", seed=4242))
        check("a %s that went well keeps to the memory class" % name,
              ("drop_sample", "32") in cache.calls, cache.calls)


def refs_checks(R):
    rows = R.clean_refmods([{"name": "a", "strength": 0.5, "copies": 2},
                            {"name": "b", "enabled": False}] +
                           [{"name": "m%d" % i} for i in range(12)])
    check("RefMods: off rows left out, at most 8",
          len(rows) == 8 and rows[0] == {"name": "a", "strength": 0.5,
                                         "copies": 2})
    kw = R.loader_kwargs(rows[:2])
    check("RefMods go into Load H3 RefMods slots 1, 2, ...",
          kw == {"mod_1": "a", "strength_1": 0.5, "copies_1": 2,
                 "mod_2": "m0", "strength_2": 1.0, "copies_2": 1}, str(kw))
    check("reference video length: largest 17k+5 within both",
          R.legal_ref_length(500, 124) == 124
          and R.legal_ref_length(100, 175) == 90
          and R.legal_ref_length(3, 124) == 0)
    r = R.clean_refs({"ref_videos": [{"name": "v.mp4", "use_audio": False},
                                     "w.mp4", {"name": ""}],
                      "ref_image_size": "huge"})
    r2 = R.clean_refs({"ref_images": [{"name": "a.png", "enabled": False}, {"name": "b.png"}, {"name": "c.png", "enabled": True}],
                       "ref_videos": [{"name": "v.mp4", "enabled": False}]})
    check("references switched off are not sent; the rest keep their order",
          [i["name"] for i in r2["ref_images"]] == ["b.png", "c.png"] and r2["ref_videos"] == [], str(r2))
    check("RefMods switched off are not used",
          [m["name"] for m in R.clean_refmods([{"name": "x", "enabled": False}, {"name": "y"}])] == ["y"])
    check("video entries keep their sound switch; bad size falls back",
          r["ref_videos"] == [{"name": "v.mp4", "use_audio": False},
                              {"name": "w.mp4", "use_audio": True}]
          and r["ref_image_size"] == "match", str(r))
    px = lambda v: R.clean_refs({"ref_image_size": "size", "ref_image_px": v})["ref_image_px"]
    check("reference size: in steps of 32 and inside the limits",
          [px(v) for v in (1024, 1000, "768", 10, 99999, None, "x", float("inf"))]
          == [1024, 992, 768, 256, 2048, 1024, 1024, 1024])
    check("reference size: the shape is kept, and nothing is enlarged",
          R.shrunk_size(3840, 2160, 1024) == (1824, 1024)
          and R.shrunk_size(2000, 3000, 768) == (768, 1152)
          and R.shrunk_size(1024, 1024, 1024) is None and R.shrunk_size(500, 900, 768) is None)
    seen = []
    with patch.object(R, "load_image", lambda name: name), \
            patch.object(R, "shrink", lambda im, px: seen.append((im, px)) or im + " small"):
        got = [R.load_reference_set(R.clean_refs(
            {"ref_images": ["a.png"], "ref_image_size": v, "ref_image_px": 768}), 24)
            for v in ("match", "size", "max")]
    check("only Size shrinks, and the H3 node is told max",
          seen == [("a.png", 768)] and [(g["ref_images"], g["ref_image_size"]) for g in got]
          == [(["a.png"], "match"), (["a.png small"], "max"), (["a.png"], "max")], got)
    root = sys.modules["folder_paths"].get_output_directory()
    open(os.path.join(root, "ok.png"), "w").close()
    sys.modules["folder_paths"].get_input_directory = lambda: root
    check("input files resolve", R.input_path("ok.png") is not None)
    check("names that climb out of the input folder are refused",
          R.input_path("../../etc/passwd") is None)
    sys.modules["folder_paths"].get_input_directory = lambda: "/in"

    def pick(times, target):
        """Which source frame fills each 24 fps slot, the way decode_video
        walks a video."""
        out, i, start = [], 0, None
        for k, t in enumerate(times):
            if i >= target:
                break
            start = t if start is None else start
            reach = R.slots_reached(t - start, i, target)
            out += [k] * (reach - i)
            i = reach
        return out
    ms = [int(k * 1000 / 24) / 1000.0 for k in range(60)]
    check("24 fps with millisecond time stamps: every frame once, in order",
          pick(ms, 48) == list(range(48)), str(pick(ms, 48)[:12]))
    late = [2.5 + k / 24.0 for k in range(60)]
    check("a video that does not start at 0 does not repeat its first frame",
          pick(late, 24) == list(range(24)), str(pick(late, 24)[:8]))
    p30 = pick([k / 30.0 for k in range(150)], 90)
    check("30 fps becomes 24: one frame in five left out, none repeated",
          len(p30) == 90 and len(set(p30)) == 90 and p30[-1] < 115, str(p30[:12]))
    try:
        import av
        import numpy as np
        mkv = os.path.join(root, "ref.mkv")
        with av.open(mkv, "w") as c:
            s = c.add_stream("libx264", rate=24)
            s.width, s.height, s.pix_fmt = 32, 16, "yuv444p"
            for k in range(30):
                pic = np.zeros((16, 32, 3), np.uint8)
                pic[:, :, 0] = k * 8
                for pk in s.encode(av.VideoFrame.from_ndarray(pic, format="rgb24")):
                    c.mux(pk)
            for pk in s.encode():
                c.mux(pk)
        with av.open(mkv) as c:
            got = R.read_frames(c, c.streams.video[0], 24)
        reds = [int(round(float(f[:, :, 0].mean()) / 8)) for f in got]
        check("a 24 fps MKV (millisecond time stamps) reads every frame once, in order, into one array",
              got.dtype == np.uint8 and got.shape == (24, 16, 32, 3) and reds == list(range(24)), str(reds))
    except ImportError:
        print("SKIP reference MKV check: PyAV or numpy missing")
    p12 = pick([k / 12.0 for k in range(60)], 40)
    check("12 fps becomes 24: no frame left out, none shown more than twice",
          len(p12) == 40 and sorted(set(p12)) == list(range(p12[-1] + 1))
          and max(p12.count(k) for k in set(p12)) == 2, str(p12[:8]))


def plan_checks(P):
    st = {"scale": "1.5x", "token_budget": 50176}
    d = P.refine_plan(576, 864, 141, st)
    check("tile plan: the logged clip is one tile of 46,494 tokens",
          d.get("to") == [864, 1312] and d.get("grid") == [1, 1]
          and d.get("tokens") == 46494 and d.get("steps") == 42, str(d))
    check("tile plan: card memory is tokens plus the weights",
          abs(d["gb"] - round(46494 * 100 * 1024 / 1024 ** 3 + 1.5, 1)) < 1e-9, str(d))
    d = P.refine_plan(672, 1024, 192, {"scale": "2x", "token_budget": 50176})
    check("tile plan: a big upscale splits into tiles within the budget",
          d.get("grid") and d["grid"][0] * d["grid"][1] > 1
          and d["tokens"] <= 50176, str(d))
    d = P.refine_plan(576, 864, 142, st)
    check("tile plan: a length H3 does not make is named", "142" in d.get("error", ""), str(d))
    d = P.refine_plan(672, 1024, 192, {"scale": "4x", "token_budget": 4096})
    check("tile plan: no tiling is explained", "Tile budget" in d.get("error", ""), str(d))


def stage_checks(P, make):
    """Stage results kept between runs, like ComfyUI's node outputs."""
    P.clear_stages()
    samplings = lambda: [c[2] for c in of("node") if c[1] == "SamplerCustomAdvanced"]
    stages = []
    send = lambda **kw: stages.append((kw.get("stage"), kw.get("state"), kw.get("note")))

    del CALLS[:]
    make(base(seed=77), graph=None)
    check("stages: a first run samples", len(samplings()) == 1)
    del CALLS[:]
    del stages[:]
    res = make(base(seed=77), graph=None, send=send)
    check("stages: the same run again samples nothing",
          samplings() == [] and ("sample", "done", "reused") in stages
          and of("save") and of("video") and res["take"], str(stages))
    del CALLS[:]
    make(base(seed=77, lr_refine=True), graph=None)
    sp = samplings()
    check("stages: refine switched on runs only the refine",
          len(sp) == 1 and str(sp[0]["sigmas"]).startswith("tail:"), str(sp))
    del CALLS[:]
    make(base(seed=77, lr_refine=True), graph=None)
    check("stages: the refined clip again samples nothing", samplings() == [])
    del CALLS[:]
    make(base(seed=77, lr_refine=True, lr_refine_steps=2), graph=None)
    sp = samplings()
    check("stages: new refine steps run only the refine",
          len(sp) == 1 and str(sp[0]["sigmas"]).startswith("tail:"), str(sp))
    del CALLS[:]
    make(base(seed=77, lr_refine=False), graph=None)
    check("stages: refine switched off reuses the main pass", samplings() == [])
    del CALLS[:]
    make(base(seed=78), graph=None)
    check("stages: a new seed samples again", len(samplings()) == 1)
    del CALLS[:]
    make(base(seed=77, user_prompt="a knight runs"), graph=None)
    check("stages: a new prompt samples again", len(samplings()) == 1)

    # chained: the previous clip's file is part of the fingerprint
    chain = "stage_test"
    folder = Path(P.view.output_dir()) / P.reg.chain_rel(chain)
    folder.mkdir(parents=True)
    prev = folder / "clip_00001.safetensors"
    prev.write_bytes(b"take one")
    st = base(seed=77, chain_folder=chain, clip_index=2,
              plugins={"GeiruMotionContextAdapter": {"on": True}},
              geiru_drop=True, mode="ref", ref_images=[{"name": "k.png"}],
              refmods=[{"name": "hangar"}], lr_refine=True)
    del CALLS[:]
    make(st)
    record = of("save")[0][2:]
    P.clear_cond()
    P.models.CACHE.calls.clear()
    del CALLS[:]
    with patch.object(P.refs, "apply_refmods", side_effect=AssertionError):
        res = make(st)
    check("stages: full hit loads only VAEs even after prompt eviction",
          P.models.CACHE.calls == [("vaes",)] and not samplings()
          and not of("load") and not of("hold") and not of("adapt")
          and not nodes_named("MiniMaxH3ReferenceToVideo"))
    check("stages: full hit preserves RefMods, pre-hold conditioning and Geiru",
          of("save")[0][2:] == record and record[4][-1] == "refmods:1"
          and record[-1] and res["protected"] and res["held"] == 22
          and res["geiru_drop"] == 17)
    prev.write_bytes(b"take two, remade")
    del CALLS[:]
    make(st)
    check("stages: clip 1 remade, clip 2 samples again", len(samplings()) == 2)
    del CALLS[:]
    with patch.object(P.refs, "refmod_stamp", return_value="new weights"):
        make(st)
    check("stages: same-name RefMod replacement resamples without re-encoding",
          len(samplings()) == 2 and not nodes_named("MiniMaxH3ReferenceToVideo"))
    with patch.object(Load, "have", {1, 2}):
        third = dict(st, clip_index=3, lr_refine=False)
        make(third)
        del CALLS[:]
        make(third)
        check("stages: unchanged Geiru source allows reuse", not samplings())
        prev.write_bytes(b"changed keystone")
        make(third)
        check("stages: changed Geiru source invalidates clip 3 with unchanged clip 2",
              len(samplings()) == 1)
    P.clear_stages()


def song_checks(P, make):
    """An audio track under the chain (nexus_song.py; its own math and
    sound are in _nexus_song_test.py): what reaches each step."""
    S = P.tracks

    class Wave:                                             # 20 s at 1000 Hz
        shape = (2, 20 * 1000)

        def __getitem__(self, k):
            return self
    wave = Wave()
    rows = []
    sounds = []

    def video(images, audio, path, kbps=0, crf=0):
        CALLS.append(("video", audio["waveform"], kbps))
        Path(path).write_bytes(b"video")

    def cut(w, rate, at, seconds):
        sounds.append((round(at, 4), round(seconds, 4)))
        return "cut"
    st = base(seed=91, song="a.mp3", song_start=2.0, song_end=0,
              chain_folder="song_test", geiru_drop=True, lr_refine=True)
    with patch.object(S, "decode", lambda name: (wave, 1000)), \
            patch.object(S, "report", lambda chain: list(rows)), \
            patch.object(S, "cut", cut), \
            patch.object(S, "audio", lambda w, r: {"waveform": None,
                                                   "sample_rate": r}), \
            patch.object(S, "encode", lambda vae, w, r, at, frames, first: (
                CALLS.append(("encode", vae, round(at, 4), frames))
                or "track")), \
            patch.object(S, "lock", lambda lat, snd: dict(lat, locked=snd)), \
            patch.object(P, "write_clip_video", video):
        P.clear_stages()
        del CALLS[:]
        res = make(st)
        check("song: clip 1's part is encoded from Start, with the audio VAE",
              of("encode") == [("encode", "avae", 2.0, 124)], of("encode"))
        sam = nodes_named("SamplerCustomAdvanced")
        check("song: the sampler gets the clip with the track locked in",
              sam[0]["latent_image"].get("locked") == "track")
        check("song: nothing reaches back and nothing is released",
              of("hold")[0][2] == 0 and of("hold")[0][4] == 0, of("hold"))
        check("song: the VAE's copy of the sound is never decoded; the clip "
              "gets the track itself, at 320k",
              not nodes_named("VAEDecodeAudio")
              and sounds == [(2.0, round(124 / 24, 4))]
              and of("video")[0][2] == 320, str(sounds))
        take = P.view._index(P.view.takes_dir("song_test", 1))["takes"][-1]
        check("song: the take records the track and the clip's place",
              take["song"] == "a.mp3" and take["song_at"] == 2.0
              and take["song_last"] is False, str(take))
        del CALLS[:]
        make(st)
        check("song: the same again samples nothing",
              not nodes_named("SamplerCustomAdvanced"))
        make(dict(st, song_start=2.5))
        check("song: a new Start samples again",
              len(nodes_named("SamplerCustomAdvanced")) == 2)
        rows[:] = [{"clip": 1, "frames": 124, "hold": 0, "drop": 17,
                    "song": "a.mp3", "at": 2.0, "end": None, "last": False}]
        del CALLS[:]
        res = make(dict(st, clip_index=2))
        check("song: clip 2 hears the track from its first held frame",
              of("encode")[0][2] == round(2 + 85 / 24, 4), of("encode"))
        check("song: not the last clip, so Geiru drop comes off",
              res["frames"] == 124 - 22 - 17 and not of("keeps its ending"))
        del CALLS[:]
        res = make(dict(st, clip_index=2, song_end=9.0))
        check("song: the clip that reaches End keeps its last 17 frames",
              res["frames"] == 124 - 22 and of("keeps its ending")
              and of("save")[0][5] == 17, str(res["frames"]))
        try:
            make(dict(st, clip_index=2, song_end=6.0))
            err = ""
        except ValueError as e:
            err = str(e)
        check("song: a clip past End is refused before anything loads",
              "nothing left for clip 2" in err, err)
    with patch.object(S, "movie_sound", lambda rows: ("wave", 44100)), \
            patch.object(S, "clip_sound",
                         lambda chain, clip: ("own", 44100, "label %d" % clip)), \
            patch.object(S, "audio", lambda w, r: (w, r)):
        del CALLS[:]
        P.run_upscale(base(scale="1x", refine=False), clip=2)
        kw = of("upscale")[0][1]
        check("song: an upscaled clip is handed its own part of the track",
              kw["clip_sound"] == ("own", 44100, "label 2")
              and kw["soundtrack"] is None)
        del CALLS[:]
        P.run_upscale(base(scale="1x"), movie=True)
        kw = of("upscale")[0][1]
        check("song: the upscaled movie is handed one unbroken piece",
              kw["soundtrack"] == ("wave", 44100) and kw["clip_sound"] is None)
    P.clear_stages()


def preview_checks(P, make):
    """The live preview watches both passes, and never changes a run."""
    P.clear_stages()
    import nxpipe_pkg.nexus_preview as pv
    seen = []

    class Watch:
        def __init__(self, show, trim, drop):
            seen.append(("made", trim, drop))
            self.show = show

        def ready(self, model):
            seen.append(("ready", model))

        def guider(self, guider, refine=False):
            seen.append(("guider", refine))
            self.show(step=1)
            return guider

        def close(self):
            seen.append(("closed",))
    real, pv.Watch = pv.Watch, Watch
    said = []
    send = lambda **kw: said.append(kw)
    try:
        make(base(lr_refine=True), graph=None, send=send)
        check("no live preview unless it's switched on", not seen)
        make(base(lr_refine=True, live_preview=True), graph=None, send=send)
        check("switching it on samples nothing again", not seen, str(seen))
        P.clear_stages()
        make(base(lr_refine=True, live_preview=True, clip_index=2), graph=None, send=send)
        check("it watches the main pass and the refine, then lets go",
              [e[0] for e in seen] == ["made", "ready", "guider", "guider", "closed"]
              and seen[0][1] > 0 and [e[1] for e in seen[2:4]] == [False, True], str(seen))
        check("and its loops reach the panel", any(k.get("stage") == "preview" and k.get("step") == 1 for k in said))
    finally:
        pv.Watch = real
    P.clear_stages()
    del CALLS[:]
    make(base(lr_refine=False, live_preview=True), graph=None)
    check("a model it can't read is sampled all the same",
          len([c for c in of("node") if c[1] == "SamplerCustomAdvanced"]) == 1)
    P.clear_stages()
    del CALLS[:]


def lowres_refine_checks(P):
    s = P.settings({})
    check("low-res refine is on by default at 63% and 4 steps",
          s["lr_refine"] and s["lr_start_noise"] == 63.0 and s["lr_refine_steps"] == 4)
    s = P.settings({"lr_refine_steps": 99, "lr_start_noise": 1})
    check("low-res refine settings are pulled back into range",
          s["lr_refine_steps"] == 20 and s["lr_start_noise"] == 5.0, str(s))
    check("low-res quality: 16, or what's set, in range", s["lr_crf"] == 16
          and P.settings({"lr_crf": 11})["lr_crf"] == 11 and P.settings({"lr_crf": 99})["lr_crf"] == 51)
    P.make_clip(base(lr_crf=11, crf=30))
    check("low-res quality reaches the clip's video, not the upscale's", QUALITY[-1] == 11, QUALITY[-1])
    del CALLS[:]
    stages = []
    P.make_clip(base(lr_refine=True, lr_start_noise=55, lr_refine_steps=3),
                graph=None, send=lambda **kw: stages.append((kw.get("stage"), kw.get("state"))))
    samp = [c for c in of("node") if c[1] == "SamplerCustomAdvanced"]
    check("low-res refine: a second pass from Start Noise's sigmas",
          len(samp) == 2 and samp[1][2]["sigmas"] == "tail:55.0/3"
          and samp[1][2]["latent_image"].get("samples") == "sampled"
          and samp[1][2]["noise"] == samp[0][2]["noise"]
          and samp[1][2]["guider"] == samp[0][2]["guider"], str(samp[1:] and samp[1][2]))
    check("low-res refine sigmas come from the model it samples with",
          of("start_noise") and of("start_noise")[0][2:] == (55.0, 3))
    cat = [c for c in of("node") if c[1] == "LTXVConcatAVLatent"]
    check("low-res refine: refined picture kept with the main pass's sound",
          cat and cat[0][2] == {"video_latent": "video<refined>",
                                "audio_latent": "audio<sampled>"}, str(cat))
    check("low-res refine reports its own stage",
          ("refine", "live") in stages and ("refine", "done") in stages
          and ("sample", "done") in stages)
    del CALLS[:]
    P.make_clip(base(), graph=None, send=lambda **kw: None)
    check("low-res refine off: one pass",
          len([c for c in of("node") if c[1] == "SamplerCustomAdvanced"]) == 1)


def upscale_checks(P):
    u = P.upscale_settings({})
    check("upscale defaults: 2x, refine 63% / 4 steps, H.264 CRF 14",
          u["scale"] == "2x" and u["refine"] and u["start_noise"] == 63.0
          and u["upscale_steps"] == 4 and u["codec"] == "H.264"
          and u["crf"] == 14 and u["frame_rate"] == "24", str(u))
    u = P.upscale_settings({"scale": "9x", "custom_scale": 40, "crf": 99,
                            "start_noise": 1, "codec": "AV1",
                            "refine": False, "frame_rate": "60"})
    check("upscale settings out of range are pulled back",
          u["scale"] == "2x" and u["custom_scale"] == 4.0 and u["crf"] == 51
          and u["start_noise"] == 5.0 and u["codec"] == "H.264"
          and u["refine"] is False and u["frame_rate"] == "24", str(u))

    P.gpu_encode = lambda codec: codec == "H.264"
    st = base(clip_index=3, upscale_model="up2x.safetensors",
              patches={"sparse": {"enabled": True}}, dense_after=12,
              start_noise=50, upscale_steps=6)
    del CALLS[:]
    P.models.CACHE.calls = []
    r = P.run_upscale(st, graph={"g": 1}, unique_id="7", clip=2)
    kw = (of("upscale") or [(None, {})])[0][1]
    check("upscale runs Chain Upscale on the chain's clip 2",
          kw.get("chain_folder") == "Nexus/h3_context" and kw.get("clip_index") == 2
          and kw.get("make_movie") is False and kw.get("run_upscale") is True
          and kw.get("follow_save_latent") is False and kw.get("latent_path") is None,
          str({k: kw.get(k) for k in ("chain_folder", "clip_index", "make_movie")}))
    check("upscale: settings that have one right choice are set by Nexus",
          kw.get("sound") == "chain audio" and kw.get("audio_kbps") == "320"
          and kw.get("sampler_name") == "euler" and kw.get("joins") == "chained"
          and kw.get("lora_source") == "from the clip"
          and kw.get("save_copies") is False and kw.get("make_video") is True
          and kw.get("output_folder") == "Nexus/h3_context/upscale"
          and kw.get("sharpen") == 0.0
          and kw.get("tile_overlap") == 64)
    check("upscale: the panel's choices reach it",
          kw.get("upscale_model") == "up2x.safetensors" and kw.get("scale") == "2x"
          and kw.get("start_noise") == 50.0 and kw.get("upscale_steps") == 6
          and kw.get("gpu_encode") is True and kw.get("pin_length") == "22")
    check("sharpen: the amount when on, kept 0.05 to 1, 0 when off",
          P.upscale_settings(dict(st, sharpen=True, sharpen_amount=0.5))["sharpen"] == 0.5
          and P.upscale_settings(dict(st, sharpen=True, sharpen_amount=7))["sharpen"] == 1.0
          and P.upscale_settings(dict(st, sharpen=False, sharpen_amount=0.5))["sharpen"] == 0.0
          and P.upscale_settings(dict(st, sharpen="yes"))["sharpen"] == 0.0)
    check("upscale output folder: under output/Nexus, cleaned",
          P.upscale_settings(dict(st, up_output="finals/../scene 1"))["output"]
          == "finals/scene_1"
          and P.reg.upscale_rel("h3_context", "finals/scene_1")
          == "Nexus/finals/scene_1")
    check("upscale: refine model is the speed-patched model with Sparse Hold",
          kw.get("model") == "work+speed+dense" and of("sparse_hold"),
          str(kw.get("model")))
    check("upscale: no text encoder loaded, audio VAE for the sound",
          P.models.CACHE.calls[0] == ("get", False, True)
          and kw.get("audio_vae") == "avae" and kw.get("vae") == "vae")
    check("upscale: graph and node id passed, no plugin when none is on",
          kw.get("graph") == {"g": 1} and kw.get("unique_id") == "7")
    del CALLS[:]
    P.run_upscale(dict(st, plugins={"GeiruMotionContextAdapter": {
        "on": True, "values": {"capstone": "5"}}}),
                  graph={"g": 1}, unique_id="7", clip=2)
    kw2 = (of("upscale") or [(None, {})])[0][1]
    check("upscale: Geiru on, the plugin handed over with the panel's "
          "settings",
          (kw2.get("graph") or {}).get("nexus_plugin_0", {}).get("inputs", {})
          .get("capstone") == "5")
    check("upscale result names the clip and its video",
          r["kind"] == "upscale" and r["clip"] == 2
          and r["path"] == "clip_00002.mp4", str(r))

    del CALLS[:]
    P.models.CACHE.calls = []
    r = P.run_upscale(base(upscale_model="u", codec="ProRes"), clip=None,
                      movie=True)
    kw = of("upscale")[0][1]
    check("movie: nothing refined, no model, joins the movie",
          kw["make_movie"] is True and kw["model"] is None
          and kw["gpu_encode"] is False and r["kind"] == "movie")
    check("movie: only the two VAEs are loaded, never the diffusion model",
          ("vaes",) in P.models.CACHE.calls and not any(c[0] == "get" for c in P.models.CACHE.calls)
          and kw["vae"] == "vae" and kw["audio_vae"] == "avae", str(P.models.CACHE.calls))
    try:
        P.run_upscale(base(), clip=1)
        ok = False
    except ValueError as e:
        ok = "upscale model" in str(e)
    check("upscale with no upscale model is refused", ok)
    del CALLS[:]
    P.run_upscale(base(scale="1x", refine=False), clip=1)
    kw = of("upscale")[0][1]
    check("1x needs no upscale model; refine off needs no model",
          kw["scale"] == "1x" and kw["model"] is None and kw["refine"] is False)
    del CALLS[:]
    r = P.run_upscale(base(scale="1x", refine=False), clip=None)
    check("upscale with no clip number does clip 1 instead of crashing",
          of("upscale")[0][1]["clip_index"] == 1 and r["clip"] == 1, str(r))
    import nxpipe_pkg.frame_smooth as fs
    real = fs.model_list
    fs.model_list = lambda: [fs.NO_MODELS]
    P.models.CACHE.calls = []
    try:
        P.run_upscale(base(scale="1x", refine=False, frame_rate="48"), clip=1)
        err = ""
    except ValueError as e:
        err = str(e)
    finally:
        fs.model_list = real
    check("48 fps with no frame model is refused before anything loads",
          "frame interpolation" in err and P.models.CACHE.calls == [], err)


def node_checks(P):
    import nxpipe_pkg.nexus_node as N
    seen = []
    P.run_upscale = lambda st, graph=None, unique_id=None, clip=None, movie=False, send=None: (
        seen.append((clip, movie, unique_id)) or {"kind": "movie" if movie else "upscale"})
    P.make_clip = lambda st, graph=None, send=None: seen.append("clip") or {}
    sent = []
    N.send = lambda io, payload: sent.append(payload["stage"])
    import json as _j
    import nxpipe_pkg.nexus_llm as L
    stops = []
    L.stop = lambda: stops.append(1)
    node = N.MiniMaxH3MotionContextNexus()
    node.run(_j.dumps({"io_id": "a", "job": {"kind": "upscale", "clip": 4}, "execState": {}}), unique_id="9")
    node.run(_j.dumps({"io_id": "a", "job": {"kind": "movie"}, "execState": {}}), unique_id="9")
    node.run(_j.dumps({"io_id": "a", "execState": {}}), unique_id="9")
    node.run(_j.dumps({"io_id": "a", "execState": {"job": {"kind": "movie"}}}), unique_id="9")
    check("the node runs the job the panel queued",
          seen == [(4, False, "9"), (None, True, "9"), "clip", "clip"], str(seen))
    check("a job inside the saved state is never run",
          seen[-1] == "clip", str(seen))
    check("each job reports done under its own name",
          sent == ["started", "upscale", "started", "movie",
                   "started", "clip", "started", "clip"], str(sent))
    check("the enhancer's LLM is stopped before every run", len(stops) == 4)
    del seen[:], sent[:], stops[:]
    node.run(_j.dumps({"io_id": "b", "queued_by": "a", "execState": {}}), unique_id="9")
    check("a node another panel did not queue for steps aside",
          seen == [] and sent == ["skipped"] and stops == [], str((seen, sent)))
    node.run(_j.dumps({"io_id": "a", "queued_by": "a", "execState": {}}), unique_id="9")
    check("the panel that queued runs", seen == ["clip"], str(seen))


def main(output):
    install(output)
    import nxpipe_pkg.nexus_pipeline as P
    make = P.make_clip

    def fresh(*a, **k):
        # the older checks each expect a full run
        P.clear_stages()
        return make(*a, **k)
    P.make_clip = fresh
    import nxpipe_pkg.nexus_models as M
    import nxpipe_pkg.nexus_refs as R
    refs_checks(R)
    wire(P, M, R)
    settings_checks(P)
    sampling_checks(P)
    key_checks(P, M)
    adapter_checks(P)
    run_checks(P, R)
    publication_checks(P)
    memory_checks(P)
    between_steps_checks(P)
    sigma_checks(P, make)
    preview_checks(P, make)
    lowres_refine_checks(P)
    stage_checks(P, make)
    song_checks(P, make)
    plan_checks(P)
    upscale_checks(P)
    node_checks(P)
    print()
    print("FAILED: %s" % ", ".join(FAILS) if FAILS else "All Nexus pipeline checks pass.")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as output:
        main(output)
