"""Model loading for H3 Motion Context Nexus: files, LoRAs, patches, cache.

Ported from H3 Oasis (stage_load_h3.py and the cache tiers in nodes_h3.py)
and narrowed to H3's one model slot. The rules it keeps:

  - every loader CLONES before patching, so a cached raw model stays
    untouched and can be patched again differently,
  - a file that is selected but cannot be found fails by name, before
    the model set already in memory is thrown away,
  - one model set is resident at a time, because most cards cannot
    hold two.

Cache tiers
-----------
  raw      the files as loaded: model, text encoder, video VAE, audio VAE.
           Keyed by file identity and weight type. Can also hold just the
           VAEs. Changing a LoRA or a patch never reloads these.
  work     raw model and text encoder with the LoRAs and Sigma Shift
           applied. Rebuilt when a LoRA or Sigma Shift changes.
  sample   a clone of the work model with the speed patches (Sage, Sparse
           Attention, Chunk FeedForward) applied, made fresh for every run. Kept so
           it is dropped before its parent: the other way round, ComfyUI
           logs a memory leak on the H3 model.

Speed patches are not cached on purpose. They bind onto the clone they
are given, and a cached binding is how a Sage miss used to stick for a
whole session.

torch, comfy and folder_paths are imported inside the functions that
need them, so the cache logic can be tested without ComfyUI.
"""

import gc
import hashlib
import json
import logging
import os

from . import nexus_registry as reg
from .nexus_bridge import first, has_node, node_class

log = logging.getLogger("h3_motion_context")


def _key(*parts):
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str)
                        .encode()).hexdigest()


# ---------------------------------------------------------------------------
# What the panel sent, as the loader wants it
# ---------------------------------------------------------------------------

def adapt(st):
    """The model part of the panel's state, cleaned up.

    The only place that knows the panel's key names for models, so a rename
    in the browser touches one function here. LoRAs that are switched off,
    have no file or have both strengths zero cannot change a cache key.
    """
    st = st if isinstance(st, dict) else {}
    loras = []
    for l in (st.get("loras") or []):
        if isinstance(l, str):
            l = {"name": l}
        if not isinstance(l, dict) or l.get("enabled") is False:
            continue
        name = (l.get("name") or "").strip()
        if not name or name == "(none)":
            continue
        try:
            sm = float(l.get("strength_model", 1.0))
        except (TypeError, ValueError):
            sm = 1.0
        try:
            sc = float(l.get("strength_clip", sm))
        except (TypeError, ValueError):
            sc = sm
        if sm == 0.0 and sc == 0.0:
            continue
        loras.append({"name": name, "strength_model": sm,
                      "strength_clip": sc})
    source = st.get("source_type") or reg.SOURCE_DIFFUSION
    if source not in reg.SOURCES:
        source = reg.SOURCE_DIFFUSION
    return {
        "source": source,
        "model": (st.get("model_file") or "").strip(),
        "clip": (st.get("clip_file") or "").strip(),
        "vae": (st.get("vae_file") or "").strip(),
        "audio_vae": (st.get("vae_audio_file") or "").strip(),
        "loras": loras,
        "patches": dict(st.get("patches") or {}),
    }


# ---------------------------------------------------------------------------
# Finding files
# ---------------------------------------------------------------------------

def _find_in(filename, *folder_names):
    import folder_paths
    for name in folder_names:
        try:
            dirs = folder_paths.get_folder_paths(name)
        except Exception:
            continue
        for base in dirs:
            p = os.path.join(base, filename.replace("/", os.sep))
            if os.path.isfile(p):
                return p
    return None


def _model_path(f):
    return _find_in(f, "unet", "diffusion_models")


def _clip_path(f):
    return _find_in(f, "text_encoders", "clip")


def _vae_path(f):
    import folder_paths
    return folder_paths.get_full_path("vae", f)


def _lora_path(f):
    import folder_paths
    return folder_paths.get_full_path("loras", f)


def _identity(path):
    """A quick fingerprint of a weights file, made without reading it. It
    changes when the file is replaced, even by one with the same name, or
    when a link points somewhere else."""
    st = os.stat(path)
    return (os.path.normcase(os.path.realpath(path)), st.st_size,
            st.st_mtime_ns, st.st_ctime_ns, st.st_dev, st.st_ino)


def _file_key(name, resolve):
    if not name:
        return None
    try:
        path = resolve(name)
        stamp = _identity(path) if path else None
    except (ImportError, AttributeError, KeyError, OSError):
        # Key building also runs with partial ComfyUI mocks and for unused
        # slots. Preflight, not a cache lookup, reports missing selections.
        stamp = None
    return _key(name, stamp)


def _vae_keys(cfg):
    return {p: _file_key(cfg[p], _vae_path) for p in ("vae", "audio_vae")}


def file_keys(cfg):
    """Opaque file identities for an adapted config, without loading weights.

    Blank slots are None; unresolved files still key by name. LoRA keys
    follow cfg["loras"] in order and do not include their strengths.
    """
    return {"model": _file_key(cfg["model"], _model_path),
            "clip": _file_key(cfg["clip"], _clip_path),
            **_vae_keys(cfg),
            "loras": [_file_key(l["name"], _lora_path) for l in cfg["loras"]]}


def check_loras(cfg):
    """Raise, naming it, when a LoRA the run would use has no file."""
    for l in cfg["loras"]:
        if not _lora_path(l["name"]):
            raise FileNotFoundError(
                "[Nexus] LoRA not found: %s. Pick it again under LoRAs, "
                "switch its row off, or remove it." % l["name"])


def _check_vaes(cfg, need_audio_vae=False):
    if not cfg["vae"]:
        raise ValueError("[Nexus] No video VAE is selected (Model).")
    if not _vae_path(cfg["vae"]):
        raise FileNotFoundError("[Nexus] Video VAE not found: %s" % cfg["vae"])
    if cfg["audio_vae"]:
        if not _vae_path(cfg["audio_vae"]):
            raise FileNotFoundError(
                "[Nexus] Audio VAE not found: %s" % cfg["audio_vae"])
    elif need_audio_vae:
        raise ValueError("[Nexus] No audio VAE is selected (Model). H3 makes "
                         "sound with every clip and needs it to decode.")


def preflight(cfg, need_audio_vae=False, need_clip=True):
    """Find every file this run needs and raise if one is missing.

    Runs while the old model set is still cached. Most load failures are a
    missing or renamed file, and those can be found without loading
    anything, so a typo no longer costs the set that was working.
    """
    if not cfg["model"]:
        raise ValueError("[Nexus] No diffusion model is selected (Model).")
    if cfg["model"].lower().endswith(".gguf") or cfg["source"] == "gguf":
        if not has_node("UnetLoaderGGUF"):
            raise RuntimeError("[Nexus] A GGUF model needs ComfyUI-GGUF, "
                               "which is not installed.")
    if not _model_path(cfg["model"]):
        raise FileNotFoundError(
            "[Nexus] Diffusion model not found: %s" % cfg["model"])
    if need_clip:
        if not cfg["clip"]:
            raise ValueError("[Nexus] No text encoder is selected (Model).")
        if cfg["clip"].lower().endswith(".gguf"):
            if not has_node("CLIPLoaderGGUF"):
                raise RuntimeError("[Nexus] A GGUF text encoder needs "
                                   "ComfyUI-GGUF, which is not installed.")
        if not _clip_path(cfg["clip"]):
            raise FileNotFoundError(
                "[Nexus] Text encoder not found: %s" % cfg["clip"])
    _check_vaes(cfg, need_audio_vae)
    check_loras(cfg)


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

def _gguf(class_name, **kwargs):
    return first(class_name, **kwargs)


def load_model(cfg):
    import comfy.sd
    f = cfg["model"]
    if cfg["source"] == "gguf" or f.lower().endswith(".gguf"):
        return _gguf("UnetLoaderGGUF", unet_name=f)
    path = _model_path(f)
    if not path:
        raise FileNotFoundError("[Nexus] Diffusion model not found: %s" % f)
    return comfy.sd.load_diffusion_model(path)


def load_clip(cfg):
    """The text encoder, as CLIPType MINIMAX. A missing MINIMAX type means
    this ComfyUI predates H3, which is worth saying in so many words."""
    import comfy.sd
    import folder_paths
    f = cfg["clip"]
    if not f:
        raise ValueError("[Nexus] No text encoder is selected (Model).")
    if f.lower().endswith(".gguf"):
        return _gguf("CLIPLoaderGGUF", clip_name=f, type="minimax")
    path = _clip_path(f)
    if not path:
        raise FileNotFoundError("[Nexus] Text encoder not found: %s" % f)
    kind = getattr(comfy.sd.CLIPType, "MINIMAX", None)
    if kind is None:
        raise RuntimeError("[Nexus] This ComfyUI has no MiniMax text "
                           "encoder type. Update ComfyUI.")
    return comfy.sd.load_clip(
        ckpt_paths=[path],
        embedding_directory=folder_paths.get_folder_paths("embeddings"),
        clip_type=kind)


def load_vae(f, label):
    import comfy.sd
    import comfy.utils
    path = _vae_path(f)
    if not path:
        raise FileNotFoundError("[Nexus] %s VAE not found: %s" % (label, f))
    sd, meta = comfy.utils.load_torch_file(path, return_metadata=True)
    vae = comfy.sd.VAE(sd=sd, metadata=meta)
    vae.throw_exception_if_invalid()
    return vae


def part_keys(cfg, files=None):
    """What decides each loaded file: the diffusion model by its file and
    kind, the others by their file."""
    if files is None:
        files = file_keys(cfg)
    return {"model": _key("model", cfg["source"], files["model"]),
            "clip": files["clip"], "vae": files["vae"],
            "audio_vae": files["audio_vae"]}


def load_raw(cfg, need_clip=True):
    """Load the files. The audio VAE loads whenever one is picked: it is
    small, and loading it only on demand would make a sound setting reload
    the whole set."""
    return {
        "model": load_model(cfg),
        "clip": load_clip(cfg) if need_clip else None,
        "vae": load_vae(cfg["vae"], "Video"),
        "audio_vae": load_vae(cfg["audio_vae"], "Audio")
        if cfg["audio_vae"] else None,
    }


def set_fits_in_ram(loaded):
    """Whether the whole set, text encoder included, fits in system RAM.

    Below this line the caller drops the text encoder after each prompt
    encode and loads it again on the next new prompt. That reads it once,
    in order, instead of the system paging it in and out against the
    diffusion model for the rest of the run.
    """
    import comfy.memory_management
    import psutil
    parts = [loaded.get("model")] + [
        getattr(o, "patcher", None)
        for o in (loaded.get("clip"), loaded.get("vae"),
                  loaded.get("audio_vae")) if o is not None]
    size = sum(p.model_size() for p in parts if p is not None)
    return (size + comfy.memory_management.RAM_CACHE_HEADROOM
            <= psutil.virtual_memory().total)


# ---------------------------------------------------------------------------
# LoRAs
# ---------------------------------------------------------------------------

_LORA_STAMPS = {}


def _lora_file(path):
    """Verify hits in Chain Upscale's shared (path, float mtime) cache.

    A replacement can preserve that key. Keep only stamps, not a second
    copy of the weights, and re-read an entry we cannot vouch for.
    """
    from . import clip_record
    cache = clip_record._LORA_FILES
    key = (path, os.path.getmtime(path))
    stamp = _identity(path)
    if key in cache and _LORA_STAMPS.get(key) != (stamp, id(cache[key])):
        cache.pop(key)
    loaded = clip_record.lora_file(path)
    for old in list(_LORA_STAMPS):
        if old not in cache:
            del _LORA_STAMPS[old]
    _LORA_STAMPS[key] = (stamp, id(loaded))
    return loaded


def apply_loras(model, clip, loras):
    """The LoRA stack, top to bottom. load_lora_for_models clones first.
    With no text encoder loaded (its prompt was cached) only the model side
    is patched. A file removed after preflight must not cache a partial stack."""
    if not loras:
        return model, clip
    import comfy.sd
    for l in loras:
        sm = float(l["strength_model"])
        sc = float(l["strength_clip"]) if clip is not None else 0.0
        if sm == 0.0 and sc == 0.0:
            continue
        path = _lora_path(l["name"])
        if not path:
            raise FileNotFoundError("[Nexus] LoRA not found: %s" % l["name"])
        sd, meta = _lora_file(path)
        model, clip = comfy.sd.load_lora_for_models(
            model, clip, sd, sm, sc, lora_metadata=meta)
        log.info("[Nexus] LoRA: %s (model %s, text %s)", l["name"], sm, sc)
    return model, clip


# ---------------------------------------------------------------------------
# Model patch chain
# ---------------------------------------------------------------------------

def split_chain(chain=reg.MODEL_PATCHES):
    """(sticky, speed): sticky patches ride on the cached work model,
    speed patches are applied fresh to a clone every run."""
    sticky, speed = [], []
    for e in chain:
        (sticky if e.get("required") or e.get("customizable")
         else speed).append(e)
    return sticky, speed


def patch_on(entry, overrides):
    """Whether this patch will run, given the panel's values."""
    if entry.get("required") or entry.get("customizable"):
        return True
    ov = (overrides or {}).get(entry.get("id") or "") or {}
    v = ov.get("enabled")
    # anything but true or false (missing, null, 0) means the registry's
    # default, the same as the panel shows
    return v if isinstance(v, bool) else entry.get("default_enabled", True) is not False


_SAID = set()      # notes already logged, so each is said once


def resolve_exclusive(chain, overrides):
    """When two patches that cannot run together are both on, the later one
    in the chain keeps its place. The panel already prevents this; this
    catches a hand-edited workflow."""
    out = {k: dict(v) for k, v in dict(overrides or {}).items()
           if isinstance(v, dict)}
    chain = list(chain)
    index = {e.get("id"): i for i, e in enumerate(chain) if e.get("id")}
    for i, entry in enumerate(chain):
        pid = entry.get("id")
        if not pid or not patch_on(entry, out):
            continue
        later = [chain[j].get("label") or o
                 for o in (entry.get("exclusive_with") or ())
                 for j in [index.get(o)]
                 if j is not None and j > i and patch_on(chain[j], out)]
        if later:
            ov = dict(out.get(pid) or {})
            ov["enabled"] = False
            out[pid] = ov
            note = "[Nexus] %s: off (cannot run with %s)." % (
                entry.get("label") or pid, ", ".join(later))
            if note not in _SAID:
                _SAID.add(note)
                log.info(note)
    return out


def schedule(name, steps, shift):
    """A scheduler's sigmas for the custom sigmas box, from ComfyUI's own
    schedulers on H3's noise curve. No model needs to be loaded: the curve
    is decided by the video shift alone."""
    import comfy.model_sampling
    import comfy.samplers
    curve = comfy.model_sampling.ModelSamplingDiscreteFlow()
    curve.set_parameters(shift=float(shift))
    return [round(float(v), 5)
            for v in comfy.samplers.calculate_sigmas(curve, name, int(steps))]


def _attn_patches(model):
    patches = getattr(model, "object_patches", None) or {}
    return sum(1 for k in patches if str(k).endswith(".attn.forward"))


def pack_dynamic(entry, params):
    """Pack a "dynamic" setting the way the node wants it. ComfyUI's Model
    Sparse Attention takes its method and that method's own setting as one
    value, selection={"selection": "sol-attn", "tau": 1.3}. Settings that
    belong to a method not picked are left out."""
    dyn = entry.get("dynamic")
    if not dyn:
        return params
    params = dict(params)
    fields = dyn.get("fields") or {}
    choice = params.pop(dyn["key"], None)
    if choice not in fields:
        choice = next(iter(fields))
    packed = {"selection": choice}
    for theirs, ours in fields[choice].items():
        if ours in params:
            packed[theirs] = params[ours]
    for names in fields.values():
        for ours in names.values():
            params.pop(ours, None)
    params[dyn["input"]] = packed
    return params


def missing_choices(entry):
    """{choice: the ComfyUI version that brought it} for the choices of a
    "dynamic" setting the installed node does not have."""
    dyn = entry.get("dynamic") or {}
    since = dyn.get("since") or {}
    if not since or not has_node(entry["node"]):
        return {}
    try:
        spec = node_class(entry["node"]).INPUT_TYPES()
        decl = {**(spec.get("required") or {}),
                **(spec.get("optional") or {})}[dyn["input"]]
        have = {o["key"] for o in decl[1]["options"]}
    except Exception as e:
        log.warning("[Nexus] %s: could not read its %s list: %r",
                    entry.get("label"), dyn.get("key"), e)
        have = set()
    return {c: v for c, v in since.items() if c not in have}


def offered(patches):
    """The panel's patch list (reg.client_spec) without the choices this
    ComfyUI does not have."""
    entries = {e["id"]: e for e in reg.MODEL_PATCHES}
    for p in patches:
        gone = missing_choices(entries[p["id"]])
        if not gone:
            continue
        key = entries[p["id"]]["dynamic"]["key"]
        meta = dict(p["param_meta"][key])
        meta["options"] = [o for o in meta["options"] if o not in gone]
        p["param_meta"] = {**p["param_meta"], key: meta}
        p["allowed"][key] = [o for o in p["allowed"][key] if o not in gone]
    return patches


def apply_patches(model, chain, overrides=None):
    """Walk the chain in order. A missing or failing speed patch is logged
    and skipped (the run is slower, not wrong). A missing or failing
    required patch stops the run: without Sigma Shift H3 renders visibly
    wrong with no other sign. Never edits the model it was given."""
    overrides = resolve_exclusive(chain, overrides)
    m = model
    for entry in chain:
        pid = entry.get("id") or entry.get("node")
        node = entry.get("node")
        label = entry.get("label") or pid
        required = bool(entry.get("required"))
        customizable = bool(entry.get("customizable"))
        ov = dict(overrides.get(pid) or {})
        use_custom = bool(ov.pop("custom", False))
        enabled = patch_on(entry, overrides)
        ov.pop("enabled", None)
        if required or customizable:
            enabled = True
        if customizable and not use_custom:
            ov = {}
        if not enabled:
            continue
        if not has_node(node):
            msg = "[Nexus] %s: node '%s' is not installed" % (label, node)
            if required:
                raise RuntimeError(msg + ". It ships with ComfyUI's H3 "
                                   "support, so this ComfyUI is too old for "
                                   "H3. Update ComfyUI.")
            log.warning("%s. Skipped; the run is slower, not wrong.", msg)
            continue
        params = dict(entry.get("params") or {})
        params.update(ov)
        for k, choices in (entry.get("allowed") or {}).items():
            if k in params and params[k] not in choices:
                log.warning("[Nexus] %s: %s %r is not offered here, using "
                            "%r.", label, k, params[k], choices[0])
                params[k] = choices[0]
        dyn = entry.get("dynamic") or {}
        choice = params.get(dyn.get("key"))
        version = (dyn.get("since") or {}).get(choice)
        if version and choice in missing_choices(entry):
            raise RuntimeError(
                "[Nexus] %s: %s needs ComfyUI %s or newer. Update ComfyUI, or "
                "pick another method under Speed and memory."
                % (label, choice, version))
        params = pack_dynamic(entry, params)
        try:
            before = _attn_patches(m)
            m = first(node, model=m, **params)
            log.info("[Nexus] %s applied%s", label,
                     (" (%s)." % ", ".join("%s=%s" % kv
                                           for kv in sorted(params.items())))
                     if params else ".")
            if (node == "MiniMaxH3MemoryEfficientSageAttentionPatch"
                    and _attn_patches(m) <= before):
                log.error("[Nexus] Sage returned without patching attention."
                          " Sampling will use the stock path.")
        except Exception as e:
            if required:
                raise RuntimeError("[Nexus] %s failed and is required: %r"
                                   % (label, e)) from e
            log.exception("[Nexus] %s skipped: %s", label, e)
    return m


def sage_wanted(overrides):
    """Whether the panel asked for Sage, after the exclusive rule."""
    _, speed = split_chain()
    ov = resolve_exclusive(speed, overrides)
    for e in speed:
        if e.get("node") == "MiniMaxH3MemoryEfficientSageAttentionPatch":
            return patch_on(e, ov)
    return False


# ---------------------------------------------------------------------------
# The cache
# ---------------------------------------------------------------------------

def _unload(model):
    from .vram import unload_now
    unload_now(model)


def _fill_vaes(raw, cfg):
    if raw.get("vae") is None:
        raw["vae"] = load_vae(cfg["vae"], "Video")
    if cfg["audio_vae"] == cfg["vae"]:
        raw["audio_vae"] = raw["vae"]
    elif raw.get("audio_vae") is None:
        raw["audio_vae"] = load_vae(cfg["audio_vae"], "Audio") \
            if cfg["audio_vae"] else None


class ModelCache:
    """One resident model set, its LoRA/Sigma Shift layer, and this run's
    speed-patched clone."""

    def __init__(self):
        self.raw_key = None
        self.raw = None
        self.work_key = None
        self.work = None          # (model, clip)
        self.work_parts = None    # what work_key is made of, less the clip
        self.part_keys = {}       # which file each part of raw was loaded from
        self.sample = None

    # dropping, always child first. Each copy is unloaded while still alive:
    # one dropped while loaded leaves its weights on the graphics card for
    # good (ComfyUI's "Potential memory leak" warning)
    def drop_sample(self, memory=None):
        """memory: the panel's memory class after a run that went well; on
        24 and 32 GB the model then stays in RAM. None: out of RAM too."""
        if self.sample is not None:
            if memory is None:
                _unload(self.sample)
            else:
                from .vram import let_go
                let_go(self.sample, memory)
            self.sample = None
            gc.collect()

    def drop_work(self):
        self.drop_sample()
        if self.work is not None:
            _unload(self.work[0] if isinstance(self.work, tuple) else self.work)
            self.work = None
            self.work_key = None
            gc.collect()

    def clear(self):
        self.drop_work()
        self.raw = None
        self.raw_key = None
        self.part_keys = {}
        gc.collect()

    def _retained(self, want):
        return {p: self.raw[p] for p in want
                if self.raw is not None and p in self.raw
                and self.part_keys.get(p) == want[p]}

    def vaes(self, cfg):
        """(video VAE, audio VAE) for joining or upscaling without refine.

        Share the raw slots with get(), even before a diffusion model has
        ever loaded. A VAE-only set counts as loaded for Free memory and
        clear() drops it just like a full set.
        """
        want = _vae_keys(cfg)
        keep = self._retained(want)
        if len(keep) != len(want):
            _check_vaes(cfg)
            _fill_vaes(keep, cfg)
            if self.raw is None:
                self.raw = {"model": None, "clip": None}
            self.raw.update(keep)
            self.part_keys.update(want)
            self.raw_key = None  # get() must recheck the complete selection
        return self.raw["vae"], self.raw["audio_vae"]

    def status(self):
        """What is loaded right now, for the panel."""
        return {"loaded": self.raw is not None,
                "text_encoder": bool(self.raw and self.raw.get("clip")),
                "audio_vae": bool(self.raw and self.raw.get("audio_vae"))}

    # getting a ready set
    def get(self, cfg, need_clip=True, need_audio_vae=False):
        """Model set ready to sample with, loading only what changed.

        Returns {"model", "clip", "vae", "audio_vae", "reloaded",
        "rebuilt"}: model and clip carry the LoRAs and Sigma Shift;
        reloaded and rebuilt say which tiers had to be made again.
        """
        files = file_keys(cfg)
        want = part_keys(cfg, files)
        rk = _key("raw", want)
        reloaded = rebuilt = False
        if (rk != self.raw_key or (need_clip and self.raw.get("clip") is None)
                or (need_audio_vae and not cfg["audio_vae"])):
            preflight(cfg, need_audio_vae=need_audio_vae, need_clip=need_clip)
        else:
            check_loras(cfg)
        if rk != self.raw_key:
            # Each file is kept apart: changing a VAE or the text encoder
            # loads that file only, never the diffusion model again.
            raw = self._retained(want)
            self.clear()          # what changed leaves memory before its new copy loads
            if raw.get("model") is None:
                raw["model"] = load_model(cfg)
            if raw.get("clip") is None:
                raw["clip"] = load_clip(cfg) if need_clip else None
            _fill_vaes(raw, cfg)
            self.raw, self.raw_key, self.part_keys = raw, rk, want
            reloaded = True
        elif need_clip and self.raw.get("clip") is None:
            # Loaded on a cached prompt, or let go to make room in RAM.
            # Added to the set rather than reloading the set around it.
            self.raw["clip"] = load_clip(cfg)
            self.drop_work()

        sticky, _ = split_chain()
        sticky_ids = {e["id"] for e in sticky}
        sticky_ov = {k: v for k, v in cfg["patches"].items()
                     if k in sticky_ids}
        parts = (rk, cfg["loras"], files["loras"], sticky_ov)
        wk = _key("work", *parts, self.raw.get("clip") is not None)
        if wk != self.work_key:
            self.drop_work()
            model, clip = apply_loras(self.raw["model"], self.raw.get("clip"),
                                      cfg["loras"])
            model = apply_patches(model, sticky, cfg["patches"])
            self.work = (model, clip)
            self.work_key = wk
            self.work_parts = parts
            rebuilt = True
        model, clip = self.work
        return {"model": model, "clip": clip, "vae": self.raw["vae"],
                "audio_vae": self.raw.get("audio_vae"),
                "reloaded": reloaded, "rebuilt": rebuilt}

    def sampler_model(self, work_model, overrides):
        """A fresh clone of the work model with the speed patches on.

        Raises when Sage was asked for and patched nothing: sampling would
        then run about twice as long with no other sign of why.
        """
        self.drop_sample()
        _, speed = split_chain()
        m = apply_patches(work_model.clone(), speed, overrides)
        self.sample = m
        from .vram import set_home
        set_home(work_model)
        if sage_wanted(overrides) and _attn_patches(m) == 0:
            raise RuntimeError(
                "[Nexus] Sage Attention is on but patched nothing, so "
                "sampling would take about twice as long. The reason is in "
                "the log above. Turn Sage off under Model to run anyway.")
        return m

    def release_clip(self):
        """Let the text encoder go once this run's prompt is encoded."""
        if self.raw is not None and self.raw.get("clip") is not None:
            self.raw["clip"] = None
            if self.work is not None:
                self.work = (self.work[0], None)
                # the work model is the same without the text encoder, so
                # its key says so; otherwise the next cached-prompt run
                # would rebuild it (LoRAs read and patched again) for nothing
                self.work_key = _key("work", *self.work_parts, False)
            gc.collect()


CACHE = ModelCache()
