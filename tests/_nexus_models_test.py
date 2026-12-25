"""Nexus model loading, cache, patch chain, node and routes helpers
(nexus_models.py, nexus_node.py, routes_nexus.py), with ComfyUI faked.

The fakes count every load, so this checks what gets loaded again and what
does not: changing a LoRA must not reload the model, a missing file must
not throw away the set that works, Sage and SLA must never both run.

    python tests/_nexus_models_test.py
"""

import json
import os
import shutil
import sys
import tempfile
import types

_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []
LOADS = {"model": 0, "clip": 0, "vae": 0, "lora": 0}
SENT = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (" " + detail if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


# ---------------------------------------------------------------------------
# fakes
# ---------------------------------------------------------------------------

class Model:
    def __init__(self, tags=(), patches=None):
        self.tags = list(tags)
        self.object_patches = dict(patches or {})

    def clone(self):
        return Model(self.tags, self.object_patches)

    def model_size(self):
        return 10


class Clip:
    def __init__(self, tags=()):
        self.tags = list(tags)
        self.patcher = Model()


class Vae:
    patcher = Model()

    def __init__(self, sd=None, metadata=None):
        LOADS["vae"] += 1

    def throw_exception_if_invalid(self):
        pass


def _install(root):
    dirs = {k: os.path.join(root, k) for k in
            ("diffusion_models", "text_encoders", "vae", "loras")}
    for d in dirs.values():
        os.makedirs(d, exist_ok=True)
    for folder, name in (("diffusion_models", "h3.safetensors"),
                         ("diffusion_models", "h3b.safetensors"),
                         ("text_encoders", "qwen.safetensors"),
                         ("vae", "video.safetensors"),
                         ("vae", "audio.safetensors"),
                         ("loras", "turbo.safetensors"),
                         ("loras", "style.safetensors")):
        open(os.path.join(dirs[folder], name), "w").close()

    fp = types.ModuleType("folder_paths")
    alias = {"unet": "diffusion_models", "clip": "text_encoders"}

    def get_folder_paths(name):
        name = alias.get(name, name)
        if name in dirs:
            return [dirs[name]]
        if name == "embeddings":
            return []
        raise KeyError(name)

    def get_full_path(kind, f):
        p = os.path.join(get_folder_paths(kind)[0], f)
        return p if os.path.exists(p) else None

    def get_filename_list(name):
        return sorted(os.listdir(get_folder_paths(name)[0]))

    fp.get_folder_paths = get_folder_paths
    fp.get_full_path = get_full_path
    fp.get_filename_list = get_filename_list
    sys.modules["folder_paths"] = fp

    torch = types.ModuleType("torch")
    torch.float8_e4m3fn = "f8e4"
    torch.float8_e5m2 = "f8e5"
    sys.modules["torch"] = torch

    comfy = types.ModuleType("comfy")
    sd = types.ModuleType("comfy.sd")

    def load_diffusion_model(path, model_options=None):
        LOADS["model"] += 1
        return Model(["model:" + os.path.basename(path),
                      "dtype:" + str((model_options or {}).get("dtype"))])

    def load_clip(ckpt_paths, embedding_directory, clip_type):
        LOADS["clip"] += 1
        return Clip(["clip:" + clip_type])

    def load_lora_for_models(model, clip, lora, sm, sc, lora_metadata=None):
        LOADS["lora"] += 1
        m = model.clone()
        m.tags.append("lora:%s@%s" % (lora, sm))
        c = None
        if clip is not None:
            c = Clip(clip.tags + ["lora:%s@%s" % (lora, sc)])
        return m, c

    sd.load_diffusion_model = load_diffusion_model
    sd.load_clip = load_clip
    sd.VAE = Vae
    sd.CLIPType = types.SimpleNamespace(MINIMAX="minimax")
    sd.load_lora_for_models = load_lora_for_models
    utils = types.ModuleType("comfy.utils")
    utils.load_torch_file = lambda path, safe_load=False, return_metadata=False: (
        (os.path.basename(path), {}) if return_metadata else os.path.basename(path))
    mm = types.ModuleType("comfy.memory_management")
    mm.RAM_CACHE_HEADROOM = 5
    comfy.sd, comfy.utils, comfy.memory_management = sd, utils, mm
    sys.modules.update({"comfy": comfy, "comfy.sd": sd, "comfy.utils": utils,
                        "comfy.memory_management": mm})

    psutil = types.ModuleType("psutil")
    psutil.virtual_memory = lambda: types.SimpleNamespace(total=1000)
    sys.modules["psutil"] = psutil

    server = types.ModuleType("server")
    server.PromptServer = types.SimpleNamespace(
        instance=types.SimpleNamespace(
            send_sync=lambda ev, data: SENT.append((ev, data))))
    sys.modules["server"] = server


class SigmaShift:
    FUNCTION = "patch"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"model": ("MODEL",),
                             "shift_video": ("FLOAT", {"default": 12.0}),
                             "shift_audio": ("FLOAT", {"default": 3.0})}}

    def patch(self, model, shift_video, shift_audio):
        m = model.clone()
        m.tags.append("shift:%s/%s" % (shift_video, shift_audio))
        return (m,)


class Sage:
    FUNCTION = "patch"
    WORKS = True

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"model": ("MODEL",)}}

    def patch(self, model):
        m = model.clone()
        if Sage.WORKS:
            m.object_patches["blocks.0.attn.forward"] = 1
            m.object_patches["blocks.1.attn.forward"] = 1
        m.tags.append("sage")
        return (m,)


class Sparse:
    """Stands in for ComfyUI's BlockSparseAttention, with its real call
    shape: a v3 node (classmethod execute, no FUNCTION) whose method is a
    dynamic list passed as one dict, selection={"selection": ..., ...}."""

    METHODS = ["spark-attn", "sol-attn", "sla", "vsa"]

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"model": ("MODEL",),
                             "selection": ("COMFY_DYNAMICCOMBO_V3", {
                                 "options": [{"key": k, "inputs": {}}
                                             for k in cls.METHODS]}),
                             "start_percent": ("FLOAT", {"default": 0.2}),
                             "end_percent": ("FLOAT", {"default": 1.0})},
                "optional": {"dense_blocks": ("STRING", {"default": ""})}}

    @classmethod
    def execute(cls, model, selection, start_percent, end_percent,
                dense_blocks="", min_tokens=12288, extra_tokens=0,
                sink_conditioning="exact_kv_and_rows", verbose=False):
        mode = selection["selection"]
        extra = sorted(k for k in selection if k not in ("selection", "tau",
                                                         "keep_percent"))
        assert not extra, extra
        if mode == "sol-attn":
            assert "keep_percent" not in selection, selection
            val = selection.get("tau", 1.3)
        else:
            assert "tau" not in selection, selection
            val = selection["keep_percent"]
        m = model.clone()
        m.tags.append("sparse:%s/%s" % (mode, val))
        m.sparse_args = dict(start=start_percent, end=end_percent,
                             dense=dense_blocks, extra=extra_tokens,
                             sink=sink_conditioning)
        return types.SimpleNamespace(args=(m,))


class Backend:
    """Stands in for ComfyUI's ModelAttentionBackend."""
    FUNCTION = "patch"
    OPTIONS = ["pytorch attention", "sage attention", "comfy kitchen attention"]

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"model": ("MODEL",),
                             "attention": ("COMBO", {"options": list(cls.OPTIONS),
                                                     "default": cls.OPTIONS[0]})}}

    def patch(self, model, attention):
        m = model.clone()
        m.tags.append("backend:" + attention)
        return (m,)


def nodes_module(with_shift=True):
    n = types.ModuleType("nodes")
    n.NODE_CLASS_MAPPINGS = {
        "MiniMaxH3MemoryEfficientSageAttentionPatch": Sage,
        "BlockSparseAttention": Sparse,
        "ModelAttentionBackend": Backend,
    }
    if with_shift:
        n.NODE_CLASS_MAPPINGS["MiniMaxH3SigmaShift"] = SigmaShift
    sys.modules["nodes"] = n


def load_pkg():
    pkg = types.ModuleType("nxmod_pkg")
    pkg.__path__ = [_PKG_DIR]
    sys.modules["nxmod_pkg"] = pkg
    import nxmod_pkg.nexus_models as models
    import nxmod_pkg.nexus_node as node
    import nxmod_pkg.routes_nexus as routes
    return models, node, routes


def state(**kw):
    st = {"source_type": "diffusion", "model_file": "h3.safetensors",
          "clip_file": "qwen.safetensors", "vae_file": "video.safetensors",
          "vae_audio_file": "audio.safetensors",
          "loras": [{"name": "turbo.safetensors", "strength_model": 1.0,
                     "enabled": True}],
          "patches": {}}
    st.update(kw)
    return st


# ---------------------------------------------------------------------------
# checks
# ---------------------------------------------------------------------------

def adapt_checks(M):
    cfg = M.adapt({"loras": [{"name": "a", "enabled": False},
                             {"name": "  "}, "b.safetensors",
                             {"name": "c", "strength_model": "x"}],
                   "source_type": "nope"})
    check("adapt drops off and blank LoRAs",
          [l["name"] for l in cfg["loras"]] == ["b.safetensors", "c"])
    check("adapt mends a bad strength", cfg["loras"][1]["strength_model"] == 1.0)
    check("adapt mends a bad source", cfg["source"] == "diffusion")
    check("adapt of nothing is safe", M.adapt(None)["model"] == "")
    cfg = M.adapt(state(loras=[
        {"name": "missing", "strength_model": "0"},
        {"name": "missing", "strength_model": 0, "strength_clip": 0},
        {"name": "style.safetensors", "strength_model": 0, "strength_clip": 1},
        {"name": "turbo.safetensors", "strength_clip": 0}]))
    M.check_loras(cfg)
    check("only LoRAs with both strengths zero are dropped",
          [l["name"] for l in cfg["loras"]] == ["style.safetensors", "turbo.safetensors"])
    keys = M.file_keys(cfg)
    check("file keys follow active LoRA order without strengths",
          keys["loras"] == [M.file_keys(M.adapt(state(loras=[l["name"]])))["loras"][0]
                            for l in cfg["loras"]])
    fp = sys.modules["folder_paths"]
    try:
        sys.modules["folder_paths"] = None
        offline = M.file_keys(cfg)
        check("file keys are stable without ComfyUI",
              set(offline) == {"model", "clip", "vae", "audio_vae", "loras"}
              and offline == M.file_keys(cfg) and len(set(offline["loras"])) == 2)
    finally:
        sys.modules["folder_paths"] = fp


def cache_checks(M):
    cache = M.ModelCache()
    cfg = M.adapt(state())
    r = cache.get(cfg, need_audio_vae=True)
    check("first get loads every file once",
          LOADS["model"] == 1 and LOADS["clip"] == 1 and LOADS["vae"] == 2)
    check("first get reports reloaded and rebuilt", r["reloaded"] and r["rebuilt"])
    check("LoRA then Sigma Shift on the work model",
          r["model"].tags[-2:] == ["lora:turbo.safetensors@1.0", "shift:12.0/3.0"],
          str(r["model"].tags))
    check("raw model untouched by patching", cache.raw["model"].tags ==
          ["model:h3.safetensors", "dtype:None"])
    check("LoRA reached the text encoder too",
          "lora:turbo.safetensors@1.0" in r["clip"].tags)

    r = cache.get(cfg)
    check("same setup loads nothing", LOADS["model"] == 1 and LOADS["lora"] == 1
          and not r["reloaded"] and not r["rebuilt"])

    cfg2 = M.adapt(state(loras=[{"name": "turbo.safetensors", "strength_model": 0.5}]))
    r = cache.get(cfg2)
    check("LoRA change rebuilds without reloading",
          LOADS["model"] == 1 and LOADS["clip"] == 1 and r["rebuilt"]
          and not r["reloaded"])

    cfg3 = M.adapt(state(patches={"sigma_shift": {"custom": False,
                                                  "shift_video": 5.0}}))
    r = cache.get(cfg3)
    check("edited shifts are ignored while the switch is off",
          "shift:12.0/3.0" in r["model"].tags)
    cfg4 = M.adapt(state(patches={"sigma_shift": {"custom": True,
                                                  "shift_video": 5.0,
                                                  "shift_audio": 2.0}}))
    r = cache.get(cfg4)
    check("custom shifts are used when switched on",
          "shift:5.0/2.0" in r["model"].tags and LOADS["model"] == 1)

    cfg5 = M.adapt(state(patches={"attention": {"enabled": False}}))
    r = cache.get(cfg5)
    check("a speed patch change does not touch the cache",
          not r["rebuilt"] or "sage" not in r["model"].tags)
    check("speed patches never ride on the work model",
          "sage" not in r["model"].tags)

    kept = cache.raw_key
    bad = M.adapt(state(model_file="gone.safetensors"))
    try:
        cache.get(bad)
        ok = False
    except FileNotFoundError as e:
        ok = "gone.safetensors" in str(e)
    check("missing file is named", ok)
    check("missing file keeps the working set", cache.raw_key == kept
          and cache.raw is not None and LOADS["model"] == 1)

    r = cache.get(M.adapt(state(model_file="h3b.safetensors")))
    check("new model file reloads the set", LOADS["model"] == 2 and r["reloaded"])

    clip_loads = LOADS["clip"]
    cache.release_clip()
    check("release lets the text encoder go", cache.raw["clip"] is None
          and cache.work[1] is None and not cache.status()["text_encoder"])
    lora_reads = LOADS["lora"]
    r = cache.get(M.adapt(state(model_file="h3b.safetensors")), need_clip=False)
    check("a cached prompt after the text encoder left rebuilds nothing",
          not r["rebuilt"] and LOADS["lora"] == lora_reads and r["clip"] is None,
          str((r["rebuilt"], LOADS["lora"], lora_reads)))
    r = cache.get(M.adapt(state(model_file="h3b.safetensors")))
    check("text encoder comes back without reloading the set",
          LOADS["clip"] == clip_loads + 1 and LOADS["model"] == 2
          and r["clip"] is not None)

    loads = dict(LOADS)
    r = cache.get(M.adapt(state(model_file="h3b.safetensors",
                                vae_audio_file="")))
    check("changing only the audio VAE does not reload the diffusion model or text encoder",
          LOADS["model"] == loads["model"] and LOADS["clip"] == loads["clip"]
          and r["audio_vae"] is None, str((loads, dict(LOADS))))
    loads = dict(LOADS)
    v, a = cache.vaes(M.adapt(state(model_file="h3b.safetensors",
                                    vae_audio_file="")))
    check("vaes() hands back the loaded VAEs without loading anything",
          LOADS == loads and v is cache.raw["vae"])
    video, audio = cache.vaes(M.adapt(state()))
    check("vaes() adds just the missing audio VAE",
          video is v and audio is not None and LOADS["model"] == loads["model"]
          and LOADS["vae"] == loads["vae"] + 1, str(dict(LOADS)))

    for k, v in (("model_file", ""), ("clip_file", ""), ("vae_file", "")):
        try:
            M.preflight(M.adapt(state(**{k: v})), need_audio_vae=True)
            ok = False
        except ValueError:
            ok = True
        check("nothing picked for %s is refused" % k, ok)
    try:
        M.preflight(M.adapt(state(vae_audio_file="")), need_audio_vae=True)
        ok = False
    except ValueError:
        ok = True
    check("no audio VAE is refused when sound needs it", ok)
    try:
        M.preflight(M.adapt(state(source_type="gguf",
                                  model_file="h3.gguf")))
        ok = False
    except RuntimeError as e:
        ok = "ComfyUI-GGUF" in str(e)
    check("GGUF without its pack says so", ok)

    cache.clear()
    check("clear empties every tier", cache.raw is None and cache.work is None
          and cache.sample is None and not cache.status()["loaded"])


def retention_checks(M):
    cache = M.ModelCache()
    cfg = M.adapt(state())
    loads = dict(LOADS)
    pair = cache.vaes(cfg)
    check("standalone upscales retain both VAEs without diffusion or text",
          cache.vaes(cfg) == pair and LOADS == dict(loads, vae=loads["vae"] + 2)
          and cache.status()["loaded"] and not cache.status()["text_encoder"])
    ready = cache.get(cfg, need_clip=False)
    check("a full get adopts both standalone VAEs",
          pair == (ready["vae"], ready["audio_vae"]) and LOADS["vae"] == loads["vae"] + 2)
    ready = cache.get(M.adapt(state(model_file="h3b.safetensors")))
    check("changing model after a cached prompt loads and patches the encoder",
          ready["clip"] is not None and "lora:turbo.safetensors@1.0" in ready["clip"].tags)
    cache.release_clip()
    loads = dict(LOADS)
    no_audio = M.adapt(state(model_file="h3b.safetensors", vae_audio_file=""))
    ready = cache.get(no_audio)
    check("changing VAE after release reloads the encoder, not diffusion",
          ready["clip"] is not None and LOADS["clip"] == loads["clip"] + 1
          and LOADS["model"] == loads["model"])
    try:
        cache.get(no_audio, need_audio_vae=True)
        ok = False
    except ValueError:
        ok = True
    check("a raw hit still validates newly required audio", ok)


def replacement_checks(M, root):
    cache = M.ModelCache()
    cfg = M.adapt(state())
    cache.get(cfg)
    for slot, folder in (("model", "diffusion_models"), ("clip", "text_encoders"),
                         ("vae", "vae"), ("audio_vae", "vae")):
        path = os.path.join(root, folder, cfg[slot])
        before = dict(cache.raw)
        keys = M.file_keys(cfg)
        st = os.stat(path)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1000000))
        ready = cache.get(cfg)
        check("same-name replacement reloads only " + slot,
              M.file_keys(cfg)[slot] != keys[slot] and ready["reloaded"]
              and [k for k in before if before[k] is not cache.raw[k]] == [slot])

    path = os.path.join(root, "loras", "turbo.safetensors")
    before = cache.raw
    st = os.stat(path)
    with open(path, "ab") as f:
        f.write(b"replacement")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    utils = sys.modules["comfy.utils"]
    original = utils.load_torch_file
    try:
        utils.load_torch_file = lambda *a, **kw: ("replacement", {})
        ready = cache.get(cfg)
    finally:
        utils.load_torch_file = original
    check("same-mtime LoRA replacement bypasses stale shared weights",
          cache.raw is before and not ready["reloaded"] and ready["rebuilt"]
          and "lora:replacement@1.0" in ready["model"].tags)
    work = cache.work
    for model in (cfg["model"], "h3b.safetensors"):
        try:
            cache.get(M.adapt(state(model_file=model, loras=["missing.safetensors"])))
            ok = False
        except FileNotFoundError as e:
            ok = "missing.safetensors" in str(e)
        check("missing LoRA preserves both tiers with " + model,
              ok and cache.raw is before and cache.work is work)


def stamp_checks(root):
    import nxmod_pkg.nexus_refs as refs
    sys.modules["folder_paths"].get_input_directory = lambda: root
    name = "input.png"
    path = os.path.join(root, name)
    open(path, "wb").close()
    ns = 1700000000000000000
    os.utime(path, ns=(ns, ns))
    first = refs.stamp(name)
    os.utime(path, ns=(ns, ns + 1000000))
    check("input stamps distinguish changes within a second",
          first != refs.stamp(name) and refs.stamp(name)[1] == os.stat(path).st_mtime_ns)
    check("RefMod stamp is optional without the pack", refs.refmod_stamp("example") is None)
    mapping = sys.modules["nodes"].NODE_CLASS_MAPPINGS
    mapping[refs.reg.REFMOD_LOADER] = types.SimpleNamespace(
        IS_CHANGED=lambda mod_1: (mod_1, "sidecar-stamp"))
    try:
        check("RefMod stamps use the loader's own file resolution",
              refs.refmod_stamp("example") == ("example", "sidecar-stamp"))
    finally:
        del mapping[refs.reg.REFMOD_LOADER]


def chain_checks(M):
    cache = M.ModelCache()
    work = cache.get(M.adapt(state()), need_audio_vae=True)["model"]
    before = list(work.tags)
    m = cache.sampler_model(work, {})
    check("by default Comfy Kitchen runs and Sage does not",
          "backend:comfy kitchen attention" in m.tags and "sage" not in m.tags,
          str(m.tags))
    sage = {"attention": {"enabled": True}, "backend": {"enabled": False}}
    m = cache.sampler_model(work, sage)
    check("Sage when asked for", M._attn_patches(m) == 2 and "sage" in m.tags)
    check("sampler clone leaves the work model alone",
          work.tags == before and M._attn_patches(work) == 0)
    check("cache holds this run's clone", cache.sample is m)

    both = {"attention": {"enabled": True},
            "sparse": {"enabled": True, "tau": 1.1}}
    m = cache.sampler_model(work, both)
    check("Sage and Sparse both on: the later one (Sparse) wins",
          "sage" not in m.tags and any(t.startswith("sparse:") for t in m.tags),
          str(m.tags))
    check("Sparse runs as Sol-Attn by default, never the node's own vsa",
          "sparse:sol-attn/1.1" in m.tags, str(m.tags))
    check("Sparse gets the workflow's start, end, full blocks, extra and sink",
          getattr(m, "sparse_args", None) == dict(
              start=0.0, end=1.0, dense="0, 1, 47-49", extra=256,
              sink="exact_kv_and_rows"), str(getattr(m, "sparse_args", None)))
    check("Sparse wins, so Sage is not wanted", not M.sage_wanted(both))
    m = cache.sampler_model(work, {"attention": {"enabled": False},
                                   "sparse": {"enabled": True,
                                              "method": "sla"}})
    check("Sparse as SLA sends keep percent, not tau",
          "sparse:sla/10.0" in m.tags, str(m.tags))
    m = cache.sampler_model(work, {"attention": {"enabled": False},
                                   "sparse": {"enabled": True,
                                              "method": "vsa"}})
    spark = {"attention": {"enabled": False},
             "sparse": {"enabled": True, "method": "spark-attn"}}
    tags = cache.sampler_model(work, spark).tags
    check("Spark starts on its own keep percent, not SLA's",
          "sparse:spark-attn/20.0" in tags, str(tags))
    spark["sparse"].update(spark_keep=35.0, keep_percent=5.0)
    tags = cache.sampler_model(work, spark).tags
    check("Spark sends the keep percent set for it",
          "sparse:spark-attn/35.0" in tags, str(tags))
    Sparse.METHODS = ["sol-attn", "sla", "vsa"]
    try:
        cache.sampler_model(work, spark)
        said = ""
    except RuntimeError as e:
        said = str(e)
    check("Spark on an older ComfyUI stops and says what it needs",
          "spark-attn needs ComfyUI 0.48.0" in said, said)
    tags = cache.sampler_model(work, {"sparse": {"enabled": True}}).tags
    check("Sol-Attn still runs on an older ComfyUI",
          "sparse:sol-attn/1.3" in tags, str(tags))
    Sparse.METHODS = ["spark-attn", "sol-attn", "sla", "vsa"]
    check("vsa is not offered, so Sol-Attn runs",
          "sparse:sol-attn/1.3" in m.tags, str(m.tags))

    m = cache.sampler_model(work, {"attention": {"enabled": True}})
    check("Sage with the backend left on: the backend wins",
          "sage" not in m.tags and "backend:comfy kitchen attention" in m.tags)
    m = cache.sampler_model(work, {"backend": {"enabled": True,
                                               "attention": "pytorch attention"},
                                   "sparse": {"enabled": True}})
    tags = [t for t in m.tags if t.startswith(("backend:", "sparse:"))]
    check("PyTorch backend, then Sparse on top, in that order",
          tags == ["backend:pytorch attention", "sparse:sol-attn/1.3"], str(tags))
    m = cache.sampler_model(work, {"backend": {"enabled": True,
                                               "attention": "sage attention"}})
    check("a backend choice Nexus does not offer falls back to PyTorch",
          "backend:pytorch attention" in m.tags, str(m.tags))

    Sage.WORKS = False
    try:
        cache.sampler_model(work, sage)
        ok = False
    except RuntimeError as e:
        ok = "Sage" in str(e)
    Sage.WORKS = True
    check("Sage that patches nothing stops the run", ok)

    m = cache.sampler_model(work, {"chunk_feedforward": {"enabled": True}})
    check("a missing optional patch is skipped, not fatal",
          "sage" not in m.tags)

    nodes_module(with_shift=False)
    try:
        M.ModelCache().get(M.adapt(state(loras=[])), need_audio_vae=True)
        ok = False
    except RuntimeError as e:
        ok = "Update ComfyUI" in str(e)
    nodes_module()
    check("missing Sigma Shift stops with update advice", ok)


def node_checks(M, N):
    try:
        N.parse_ui("{nope")
        ok = False
    except ValueError:
        ok = True
    check("unreadable panel JSON is a clear error", ok)
    check("one hidden-text input only",
          list(N.MiniMaxH3MotionContextNexus.INPUT_TYPES()["optional"]) == ["nexus_ui"])
    check("registered under the agreed id",
          list(N.NODE_CLASS_MAPPINGS) == ["MiniMaxH3MotionContextNexus"]
          and N.NODE_DISPLAY_NAME_MAPPINGS["MiniMaxH3MotionContextNexus"]
          == "H3 Motion Context Nexus")

    # The run itself is checked in _nexus_pipeline_test.py; here only that
    # the node hands the panel's state to it and reports back by io_id.
    seen = []
    fake = types.ModuleType("nxmod_pkg.nexus_pipeline")

    def make_clip(st, graph=None, send=None):
        seen.append((st, graph))
        send(stage="sample", state="live", note="0 of 8")
        return {"clip": 1, "frames": 124}
    fake.make_clip = make_clip
    sys.modules["nxmod_pkg.nexus_pipeline"] = fake
    del SENT[:]
    ui = json.dumps({"io_id": "panel-1", "execState": state(),
                     "job": {"kind": "clip", "request_id": "request-1"}})
    out = N.MiniMaxH3MotionContextNexus().run(nexus_ui=ui, prompt={"1": {}})
    check("run returns an empty output", out == {"ui": {}, "result": ()})
    check("the pipeline gets the panel state and the workflow",
          seen and seen[0][0]["model_file"] == "h3.safetensors"
          and seen[0][1] == {"1": {}})
    evs = [d for ev, d in SENT if ev == N.EVENT]
    check("panel hears the stages, then the finished clip",
          [d.get("stage") for d in evs] == ["started", "sample", "clip"]
          and all(d["request_id"] == "request-1" for d in evs)
          and evs[-1]["result"] == {"clip": 1, "frames": 124}
          and all(d["io_id"] == "panel-1" for d in evs), str(evs))
    del SENT[:]
    N.MiniMaxH3MotionContextNexus().run(nexus_ui=json.dumps(
        {"execState": state()}))
    check("no io_id, nothing sent", not SENT)


def route_checks(R):
    check("int control",
          R.widget_spec("n", ("INT", {"default": 3, "min": 0}))["type"] == "int")
    check("combo control", R.widget_spec("m", (["a", "b"],))["options"] == ["a", "b"])
    w = R.widget_spec("attention", ("COMBO", {"options": ["pytorch attention",
                                                          "comfy kitchen attention"],
                                              "default": "pytorch attention"}))
    check("newer COMBO-style list reads too",
          w and w["type"] == "combo" and w["options"][1] == "comfy kitchen attention",
          str(w))
    check("a wired input gets no control", R.widget_spec("model", ("MODEL",)) is None)
    try:
        R.patch_schema("KSampler")
        ok = False
    except ValueError:
        ok = True
    check("schema refuses nodes outside the chain", ok)
    reg_spec = R.reg.client_spec()
    sp = next(p for p in reg_spec["model_patches"] if p["id"] == "sparse")
    check("Sparse settings come from Nexus, not read from the node",
          not sp["live_schema"] and sp["param_meta"]["method"]["options"]
          == ["sol-attn", "spark-attn", "sla"], str(sp["param_meta"].get("method")))
    check("each method shows its own setting, Extra all but Spark's",
          sp["param_meta"]["tau"]["when"] == {"method": "sol-attn"}
          and sp["param_meta"]["spark_keep"]["when"] == {"method": "spark-attn"}
          and sp["param_meta"]["keep_percent"]["when"] == {"method": "sla"}
          and sp["param_meta"]["extra_tokens"]["when"]
          == {"method": ["sol-attn", "sla"]})
    check("Sol-Attn is the default", sp["params"]["method"] == "sol-attn")
    entry = next(p for p in R.reg.MODEL_PATCHES if p["id"] == "sparse")
    import nxmod_pkg.nexus_models as nm
    nm.offered(reg_spec["model_patches"])
    check("Spark is offered when ComfyUI has it",
          "spark-attn" in sp["param_meta"]["method"]["options"])
    for methods in (["sol-attn", "sla"], None):
        real, Sparse.METHODS = Sparse.METHODS, methods
        old = R.reg.client_spec()
        nm.offered(old["model_patches"])
        Sparse.METHODS = real
        op = next(p for p in old["model_patches"] if p["id"] == "sparse")
        check("and not on an older ComfyUI, or one it cannot read",
              op["param_meta"]["method"]["options"] == ["sol-attn", "sla"]
              and op["allowed"]["method"] == ["sol-attn", "sla"], str(op["allowed"]))
    check("the registry itself is not changed",
          "spark-attn" in entry["param_meta"]["method"]["options"])
    packed = nm.pack_dynamic(entry, {"method": "sla", "tau": 2.0,
                                    "keep_percent": 20.0, "end_percent": 1.0})
    check("pack_dynamic folds the method into one selection value",
          packed == {"selection": {"selection": "sla", "keep_percent": 20.0},
                     "end_percent": 1.0}, str(packed))
    s = R.patch_schema("ModelAttentionBackend")
    w = s["params"][0] if s["params"] else {}
    check("backend offers only PyTorch and Comfy Kitchen, starting on Kitchen",
          w.get("options") == ["pytorch attention", "comfy kitchen attention"]
          and w.get("default") == "comfy kitchen attention", str(w))
    Backend.OPTIONS = ["pytorch attention"]
    s = R.patch_schema("ModelAttentionBackend")
    w = s["params"][0] if s["params"] else {}
    Backend.OPTIONS = ["pytorch attention", "sage attention",
                       "comfy kitchen attention"]
    check("no Kitchen in this ComfyUI: PyTorch is offered and picked",
          w.get("options") == ["pytorch attention"]
          and w.get("default") == "pytorch attention", str(w))
    s = R.patch_schema("MiniMaxChunkFeedForward")
    check("schema of a missing node says not installed", s["installed"] is False)
    lists = R.model_lists()
    check("model lists split by folder",
          lists["diffusion"] == ["h3.safetensors", "h3b.safetensors"]
          and lists["clip"] == ["qwen.safetensors"]
          and "turbo.safetensors" in lists["loras"])


def patch_rule_checks(M):
    e = {"id": "x", "default_enabled": False}
    check("a missing, null or 0 patch switch means the registry default",
          M.patch_on(e, {}) is False and M.patch_on(e, {"x": {"enabled": None}}) is False
          and M.patch_on(e, {"x": {"enabled": 0}}) is False and M.patch_on(e, {"x": {"enabled": True}}) is True)
    try:
        M.check_loras({"loras": [{"name": "gone.safetensors"}]})
        ok = False
    except FileNotFoundError as err:
        ok = "gone.safetensors" in str(err)
    check("a missing LoRA is named", ok)
    M.check_loras({"loras": [{"name": "turbo.safetensors"}]})


def free_memory_checks(R):
    import nxmod_pkg.nexus_models as M
    cleared = []
    pipeline = sys.modules["nxmod_pkg.nexus_pipeline"]
    pipeline.clear_cond = lambda: cleared.append("prompts")
    pipeline.clear_stages = lambda: cleared.append("stages")
    M.CACHE.raw, M.CACHE.raw_key = {"model": "m"}, "k"
    check("Free memory is refused while a render runs",
          R.free_memory(True) is None and M.CACHE.raw is not None and not cleared)
    status = R.free_memory(False)
    check("Free memory drops the set, cached prompts and sampling stages",
          M.CACHE.raw is None and status["loaded"] is False
          and cleared == ["prompts", "stages"], str(status))
    cfg = M.adapt(state())
    pair = M.CACHE.vaes(cfg)
    status = R.free_memory(False)
    check("Free memory clears standalone VAEs too",
          not status["loaded"] and M.CACHE.vaes(cfg) != pair)
    M.CACHE.clear()


def hash_checks(R, root):
    import hashlib
    path = os.path.join(root, "loras", "turbo.safetensors")
    with open(path, "wb") as f:
        f.write(b"x" * (3 << 20))
    want = hashlib.sha256(b"x" * (3 << 20)).hexdigest()
    store = os.path.join(root, "user")
    check("LoRA hash matches", R.lora_sha256("turbo.safetensors", store) == want)
    check("hash is remembered on disk",
          os.path.isfile(os.path.join(store, R.HASH_FILE)))
    R._HASHES.clear()
    real = R.hashlib.sha256
    R.hashlib.sha256 = lambda: (_ for _ in ()).throw(AssertionError("re-read"))
    try:
        ok = R.lora_sha256("turbo.safetensors", store) == want
    except AssertionError:
        ok = False
    R.hashlib.sha256 = real
    check("remembered hash is reused after a restart", ok)
    with open(path, "ab") as f:
        f.write(b"y")
    os.utime(path, (1, 1))
    check("a changed file is hashed again",
          R.lora_sha256("turbo.safetensors", store)
          == hashlib.sha256(b"x" * (3 << 20) + b"y").hexdigest())
    check("a missing LoRA gives None", R.lora_sha256("nope.safetensors") is None)
    check("a path outside the loras folder gives None",
          R.lora_sha256("../vae/video.safetensors") is None)


def main():
    root = tempfile.mkdtemp(prefix="nexus_models_")
    try:
        _install(root)
        nodes_module()
        M, N, R = load_pkg()
        adapt_checks(M)
        cache_checks(M)
        retention_checks(M)
        replacement_checks(M, root)
        stamp_checks(root)
        chain_checks(M)
        node_checks(M, N)
        route_checks(R)
        free_memory_checks(R)
        patch_rule_checks(M)
        hash_checks(R, root)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print()
    print("FAILED: %s" % ", ".join(FAILS) if FAILS else "All Nexus model checks pass.")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
