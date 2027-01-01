"""One low-res clip, start to finish, for H3 Motion Context Nexus.

  1. settings      the panel's state, checked and snapped to what H3 takes
  2. previous clip loaded from the chain folder when this is clip 2 or later
  3. models        through nexus_models' cache
  4. prompt        ComfyUI's Image to Video or Reference to Video node, then
                   RefMods. Reused when nothing it depends on changed, so a
                   new seed never loads the text encoder.
  5. hold          H3 Motion Context's own code (masked hold, Geiru drop,
                   sound release, voices). With an audio track loaded, the
                   clip's part of it is then locked in as the whole sound
                   (nexus_song), so only the picture is made.
  6. model         speed patches, then Sparse Hold when Sparse Attention
                   is on and this clip continues a chain, then every
                   plugin that is on (nexus_plugins), in order
  7. sample        the same nodes a stock H3 graph uses
  8. stage         Save Latent's own code: the latent plus its record
                   (prompt, conditioning, LoRAs, carry-over, Geiru drop,
                   upscale protection)
  9. decode, trim  Trim's own code, picture and sound together
 10. video         the pack's own video writer, then publish the whole take

Steps 2, 5, 8 and 9 call the Motion Context nodes in nodes.py directly, so
a chain made in Nexus is the same as one made with the separate nodes, and
H3 Chain Upscale and Seam Probe work on it unchanged.

torch and comfy are imported inside the functions that need them.
"""

import hashlib
import json
import logging
import os
import time

from . import nexus_models as models
from . import nexus_refs as refs
from . import nexus_registry as reg
from . import nexus_song as tracks
from . import nexus_video
from . import nexus_view as view
from . import nexus_voices as voices
from . import vram
from . import work_dirs
from .nexus_bridge import call_node, first

log = logging.getLogger("h3_motion_context")

COND_SLOTS = 6
_COND = {}
_COND_ORDER = []


def _key(*parts):
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str)
                        .encode()).hexdigest()


def _int(v, default, lo=None, hi=None):
    try:
        v = int(round(float(v)))
    except (TypeError, ValueError, OverflowError):
        v = default
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    return v


def clean_chain(name):
    """A chain's name: letters, numbers, _ - and / only, no way up and out.
    Its folder is output/Nexus/<name> (reg.chain_rel)."""
    return reg.clean_folder(name, reg.CHAIN_DEFAULT)


# ---------------------------------------------------------------------------
# 1. settings
# ---------------------------------------------------------------------------

def settings(st):
    """The panel's state as this run's settings. The only place that knows
    the panel's key names for clips, chains and references."""
    st = st if isinstance(st, dict) else {}
    mode = st.get("mode") if st.get("mode") in reg.MODES else reg.MODE_T2V
    # Use the model loader's filter per row: two rows for the same file
    # can have different strengths and different trigger words.
    triggers = [row["trigger_words"].strip()
                for row in (st.get("loras") or [])
                if isinstance(row, dict) and row.get("trigger_words")
                and models.adapt({"loras": [row]})["loras"]]
    text = (st.get("user_prompt") or "").strip()
    enhanced = (st.get("enhanced") or "").strip()
    if st.get("use_enhanced") and enhanced:
        text = enhanced
    # Sync to chain: the panel sends the saved prompt that goes with this clip
    text = str(st.get("sync_prompt") or "").strip() or text
    prompt = ", ".join([t for t in triggers if t] + ([text] if text else []))
    clip = _int(st.get("clip_index"), 1, 1, 9999)
    sampler = st.get("sampler_name") or reg.SAMPLING["sampler"]
    scheduler = st.get("scheduler") or reg.SAMPLING["scheduler"]
    song = tracks.clean(st)
    steps = _int(st.get("steps"), reg.SAMPLING["steps"], 1, 200)
    # custom sigmas replace the steps and the scheduler. A bad list is
    # raised by check_sampling when a clip is made: an upscale also reads
    # these settings and doesn't use the list
    sigmas, sigma_problem = None, ""
    if st.get("custom_sigmas") is True:
        try:
            sigmas = reg.read_sigmas(st.get("sigmas"))
            steps = len(sigmas) - 1
        except ValueError as e:
            sigma_problem = str(e)
    return {
        "mode": mode,
        "prompt": prompt,
        "width": reg.snap_dimension(_int(st.get("width"),
                                         reg.DEFAULTS["width"], 64, 8192)),
        "height": reg.snap_dimension(_int(st.get("height"),
                                          reg.DEFAULTS["height"], 64, 8192)),
        "frames": reg.snap_frames(_int(st.get("frames"),
                                       reg.DEFAULTS["frames"], 1)),
        "steps": steps,
        "sigmas": sigmas,
        "sigma_problem": sigma_problem,
        "sampler": str(sampler),
        "scheduler": str(scheduler),
        "seed": _int(st.get("seed"), 0, 0, reg.SEED_MAX),
        "chain": clean_chain(st.get("chain_folder")),
        "clip": clip,
        "hold": reg.snap_hold(_int(st.get("context_length"), reg.HOLD_DEFAULT)),
        # an audio track decides the whole sound: nothing to reach back for
        # or to hand over
        "sound": 0 if song else _int(st.get("audio_context_length"),
                                     reg.SOUND_DEFAULT, 0, reg.SOUND_MAX),
        "release": 0 if song else _int(st.get("sound_release"),
                                       reg.RELEASE_DEFAULT,
                                       0, reg.RELEASE_MAX),
        "song": song,
        "geiru": bool(st.get("geiru_drop")),
        "dense_after": _int(st.get("dense_after"), reg.DENSE_AFTER_DEFAULT,
                            0, 120),
        "first_frame": (st.get("start_image") or "").strip(),
        "last_frame": (st.get("end_image") or "").strip(),
        "refs": refs.clean_refs(st),
        "voices": voices.sent(st),
        "refmods": refs.clean_refmods(st.get("refmods")),
        "lr_refine": st.get("lr_refine", reg.LR_DEFAULTS["lr_refine"]) is not False,
        "lr_start_noise": _num(st.get("lr_start_noise"),
                               reg.LR_DEFAULTS["lr_start_noise"],
                               *reg.LR_LIMITS["lr_start_noise"]),
        "lr_refine_steps": _int(st.get("lr_refine_steps"),
                                reg.LR_DEFAULTS["lr_refine_steps"],
                                *reg.LR_LIMITS["lr_refine_steps"]),
        "lr_crf": _int(st.get("lr_crf"), reg.LR_DEFAULTS["lr_crf"],
                       *reg.LR_LIMITS["lr_crf"]),
    }


def check_sigmas(s):
    """Stop before any work when the custom sigmas list can't be used."""
    if s["sigma_problem"]:
        raise ValueError("[Nexus] " + s["sigma_problem"])


def check_sampling(s):
    """Stop before any work when this ComfyUI lacks the sampler or the
    scheduler, or the custom sigmas list can't be used."""
    check_sigmas(s)
    problem = reg.sampling_problem(s["sampler"], None if s["sigmas"] else s["scheduler"])
    if problem:
        raise ValueError("[Nexus] " + problem)


def _num(v, default, lo, hi):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return default
    return min(hi, max(lo, v))


# ---------------------------------------------------------------------------
# 4. prompt cache
# ---------------------------------------------------------------------------

def _move(obj, device):
    """A copy of a conditioning build with every tensor on device. Walks
    the structure, rebuilding lists and dicts, so the cached copy never
    shares a container with what the run goes on to change."""
    try:
        import torch
        if torch.is_tensor(obj):
            return obj.detach().to(device)
    except ImportError:
        pass
    if isinstance(obj, dict):
        return {k: _move(v, device) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_move(v, device) for v in obj]
    if isinstance(obj, tuple):
        return tuple(_move(v, device) for v in obj)
    to = getattr(obj, "to", None)
    if callable(to):
        try:
            return to(device)
        except Exception:
            return obj
    return obj


def remember_cond(key, cond):
    _COND[key] = _move(cond, "cpu")
    if key in _COND_ORDER:
        _COND_ORDER.remove(key)
    _COND_ORDER.append(key)
    while len(_COND_ORDER) > COND_SLOTS:
        _COND.pop(_COND_ORDER.pop(0), None)


def recall_cond(key):
    """A private copy of a cached build, or None. The latent in it is the
    one the sampler fills, so it is cloned rather than shared."""
    hit = _COND.get(key)
    if hit is None:
        return None
    out = _move(hit, "cpu")
    lat = out.get("latent")
    if isinstance(lat, dict) and lat.get("samples") is not None:
        clone = getattr(lat["samples"], "clone", None)
        if callable(clone):
            lat["samples"] = clone()
    return out


def clear_cond():
    _COND.clear()
    del _COND_ORDER[:]


# Stage results, the way ComfyUI keeps each node's output in the modular
# workflow: the main pass's latent, and the refined one, each under a
# fingerprint of everything that made it. A run whose fingerprint matches
# skips that stage: turning the refine on or off, or changing only its
# settings, the decode or the video, never samples again. Kept in RAM on the
# CPU (a low-res latent is a few MB); the previous clip's file is part of the
# fingerprint, so a remade earlier clip can never be reused from.
STAGE_SLOTS = 4
_STAGE = {}
_STAGE_ORDER = []


def remember_stage(key, latent, protected, record):
    # Both passes share the same CPU record (post-RefMod conditioning
    # before the hold, trim, drop), independent of prompt-cache eviction.
    # protected: the names of the plugins that ran.
    _STAGE[key] = (_move(latent, "cpu"), list(protected or []), record)
    if key in _STAGE_ORDER:
        _STAGE_ORDER.remove(key)
    _STAGE_ORDER.append(key)
    while len(_STAGE_ORDER) > STAGE_SLOTS:
        _STAGE.pop(_STAGE_ORDER.pop(0), None)


def recall_stage(key):
    """(latent, plugins that ran, record) as a private copy, or None."""
    hit = _STAGE.get(key)
    if hit is None:
        return None
    latent = _move(hit[0], "cpu")
    if isinstance(latent, dict) and latent.get("samples") is not None:
        clone = getattr(latent["samples"], "clone", None)
        if callable(clone):
            latent["samples"] = clone()
    return latent, list(hit[1]), _move(hit[2], "cpu")


def clear_stages():
    _STAGE.clear()
    del _STAGE_ORDER[:]


def _slot_stamp(chain, clip):
    """Fingerprint the slot Load Latent would use, without reading tensors."""
    from . import nodes as mc
    try:
        path = mc._resolve_latent_path(reg.chain_rel(chain), clip)
        st = os.stat(path)
        return [path, st.st_mtime_ns, st.st_size, st.st_ctime_ns, st.st_ino]
    except (OSError, TypeError, ValueError):
        # Never reuse a missing slot. Let Load Latent / Geiru report why.
        return [chain, clip, time.time_ns()]


def stage_keys(s, cfg, cond, weights, plugins, track=None):
    """(main, final): the fingerprints of the main pass and of the clip the
    run hands on (the refined one with the refine on, else the main pass).
    cond is the prompt's own fingerprint (cond_key). plugins: [(node,
    settings)] of the plugins that are on (plugin_keys), or None. track is
    the audio track under the clip (nexus_song.prepare), or None."""
    slots = []
    if s["clip"] > 1:
        slots.append(_slot_stamp(s["chain"], s["clip"] - 1))
        # A plugin can read an earlier clip of the chain, independently of
        # the hold (Geiru's keystone). The plugin spec names that setting
        # source_clip; that clip's file is part of the fingerprint too.
        for _, values in plugins or ():
            source = values.get("source_clip")
            if isinstance(source, int) and 0 < source < s["clip"] - 1:
                slots.append(_slot_stamp(s["chain"], source))
    mods = []
    if s["mode"] == reg.MODE_REF:
        mods = [(row, refs.refmod_stamp(row["name"])) for row in s["refmods"]]
    main = _key("main", cond, cfg, weights, mods, s["seed"], s["steps"],
                s["sampler"], s["sigmas"] or s["scheduler"], s["hold"], s["sound"],
                s["release"], s["geiru"], s["dense_after"], slots, plugins,
                track["key"] if track else None)
    if not s["lr_refine"]:
        return main, main
    return main, _key("refined", main, s["lr_start_noise"],
                      s["lr_refine_steps"])


def cond_key(s, cfg, chaining, weights=None):
    """Everything the prompt encode depends on and nothing else. Seed,
    steps, sampler and the speed patches are left out: changing them must
    not encode again. RefMods are applied after the cache, so they are out
    too."""
    r = s["refs"]
    files = []
    if s["mode"] == reg.MODE_I2V:
        first_name = "" if chaining else s["first_frame"]
        files = [first_name, refs.stamp(first_name),
                 s["last_frame"], refs.stamp(s["last_frame"])]
    elif s["mode"] == reg.MODE_REF:
        for k in ("ref_images", "ref_videos", "ref_audios"):
            files.append([[i["name"], i.get("use_audio"), refs.stamp(i["name"])]
                          + ([i["first"], i["count"]] if "first" in i else [])
                          for i in r[k]])
        files.append(voices.key(s["voices"]))
        files.append(r["ref_image_px"] if r["ref_image_size"] == "size"
                     else r["ref_image_size"])
    if weights is None:
        weights = models.file_keys(cfg)
    clip_loras = [(identity, row["strength_clip"])
                  for identity, row in zip(weights["loras"], cfg["loras"])
                  if row["strength_clip"]]
    return _key("cond", s["mode"], weights["clip"], weights["vae"],
                weights["audio_vae"], s["prompt"], clip_loras, s["width"],
                s["height"], s["frames"], files, bool(chaining))


def _encode(node, **kwargs):
    """Run ComfyUI's conditioning node, once more after a cache flush when
    the text encoder faults on its first page-in (seen as "Fault failed")."""
    try:
        return call_node(node, **kwargs)
    except RuntimeError as e:
        if "Fault failed" not in str(e):
            raise
        log.warning("[Nexus] Text encoder fault (%s); encoding again.", e)
        import comfy.model_management
        comfy.model_management.soft_empty_cache()
        return call_node(node, **kwargs)


def encode(s, ready, chaining):
    """{"positive", "latent"} from ComfyUI's own H3 node for the mode."""
    base = dict(clip=ready["clip"], vae=ready["vae"], prompt=s["prompt"],
                width=s["width"], height=s["height"], length=s["frames"])
    if s["mode"] == reg.MODE_REF:
        loaded = refs.load_reference_set(s["refs"], s["frames"])
        videos = loaded["ref_videos"]
        tracks = loaded["ref_video_audios"]
        sounds = loaded["ref_audios"] + [voices.load(v) for v in s["voices"]]
        if s["voices"]:
            log.info("[Nexus] Voices: %s", ", ".join(
                "%s is <Audio %d>" % (v["name"], v["n"]) for v in s["voices"]))

        def grow(prefix, items):
            return {"%s%d" % (prefix, i): v
                    for i, v in enumerate(items, start=1) if v is not None}

        positive, latent = _encode(
            "MiniMaxH3ReferenceToVideo", audio_vae=ready["audio_vae"],
            ref_image_size=loaded["ref_image_size"],
            ref_images=grow("ref_image_", loaded["ref_images"]),
            ref_videos=grow("ref_video_", videos),
            ref_video_audios=grow("ref_video_audio_", tracks),
            ref_audios=grow("ref_audio_", sounds), **base)
    else:
        if s["mode"] == reg.MODE_I2V:
            # A held clip already decides how this one opens, so the first
            # frame is left out while continuing; the last frame stays.
            if s["first_frame"] and not chaining:
                base["first_frame"] = refs.load_image(s["first_frame"])
            if s["last_frame"]:
                base["last_frame"] = refs.load_image(s["last_frame"])
            if "first_frame" not in base and "last_frame" not in base \
                    and not chaining:
                raise ValueError("[Nexus] First / Last needs a first or a "
                                 "last frame. Add one, or switch to Text.")
        positive, latent = _encode("MiniMaxH3ImageToVideo", **base)
    return {"positive": positive, "latent": latent}


# ---------------------------------------------------------------------------
# 6. plugins (nexus_plugins): other packs' nodes, run by Nexus with the
# panel's settings. Roycho's Geiru Motion Context Adapter is the first.
# ---------------------------------------------------------------------------

def protect(st, model, latent):
    """Every plugin that is on, on this clip, in order. Each runs its own
    code, so its rules (which clips, which modes, what it records for H3
    Chain Upscale) are its own, not Nexus's. Returns (model, latent, names
    of the plugins that ran)."""
    from . import nexus_plugins
    return nexus_plugins.apply(st, model, latent, call_node)


def upscale_graph(st, graph):
    """The graph handed to Chain Upscale, with the plugins that are on."""
    from . import nexus_plugins
    return nexus_plugins.upscale_graph(st, graph)


def no_plugin_node(graph):
    """Nexus runs plugins itself: their nodes must not be in the workflow."""
    from . import nexus_plugins
    nexus_plugins.in_graph(graph)


def plugin_keys(st):
    """[(node, settings)] of the plugins that are on, for the stage cache."""
    from . import nexus_plugins
    return nexus_plugins.keys(st)


NOTE_KEY = "h3mc"


def keep_note(source, done):
    """The finished latent, with the note of the latent it was sampled from
    (Motion Context's hold, and a plugin's upscale_guard record) put
    back if a step on the way lost it, so Save Latent records it. ComfyUI's
    sampler and AV separate and concat nodes copy it through today; this
    keeps it if that ever changes. Keys the finished latent's own note has
    win."""
    note = source.get(NOTE_KEY) if isinstance(source, dict) else None
    if not isinstance(note, dict) or not isinstance(done, dict):
        return done
    have = done.get(NOTE_KEY)
    merged = dict(note)
    if isinstance(have, dict):
        merged.update(have)
    if merged == have:
        return done
    out = dict(done)
    out[NOTE_KEY] = merged
    return out


def sparse_on(patches):
    """Whether Sparse Attention will run, after the rule that Sage and
    Sparse cannot both."""
    _, speed = models.split_chain()
    ov = models.resolve_exclusive(speed, patches)
    entry = next((e for e in speed if e["id"] == "sparse"), None)
    return entry is not None and models.patch_on(entry, ov)


# ---------------------------------------------------------------------------
# 7. sampling
# ---------------------------------------------------------------------------

def _sigma_tensor(levels):
    import torch
    return torch.tensor(levels, dtype=torch.float32)


def sample(model, positive, latent, s, on_refine=None, main=None,
           watch=None):
    """The main pass, then the low-res refine when it is on: the example
    workflows' Refine Pass. The finished clip is noised back to start
    noise and finished again in lr_refine_steps steps (Start Noise splits
    the schedule's last step evenly), with the same model, conditioning,
    sampler and seed. The held frames keep their noise mask of 0, so the
    join is untouched. The refined picture is kept with the main pass's
    sound, as the workflow does.

    main: a main pass kept from an earlier run with the same fingerprint;
    then only the refine runs. watch: the live preview (nexus_preview), or
    None. Returns (main pass, finished clip)."""
    noise = first("RandomNoise", noise_seed=s["seed"])
    guider = first("BasicGuider", model=model, conditioning=positive)
    sampler = first("KSamplerSelect", sampler_name=s["sampler"])
    if main is not None:
        out = main
    else:
        if s["sigmas"]:
            sigmas = _sigma_tensor(s["sigmas"])
            log.info("[Nexus] Custom sigmas, %d steps: %s", s["steps"],
                     ", ".join("%g" % v for v in s["sigmas"]))
        else:
            sigmas = first("BasicScheduler", model=model,
                           scheduler=s["scheduler"], steps=s["steps"],
                           denoise=1.0)
        out = call_node("SamplerCustomAdvanced", noise=noise,
                        guider=watch.guider(guider) if watch else guider,
                        sampler=sampler, sigmas=sigmas, latent_image=latent)[0]
    if not s.get("lr_refine"):
        return out, out
    if on_refine:
        on_refine()
    if main is None:
        vram.between_steps("the low-res refine")
    from .sigma_tools import start_noise_sigmas
    tail = start_noise_sigmas(model, s["lr_start_noise"], s["lr_refine_steps"],
                              "[Nexus] low-res refine")
    refined = call_node("SamplerCustomAdvanced", noise=noise,
                        guider=watch.guider(guider, True) if watch else guider,
                        sampler=sampler, sigmas=tail, latent_image=out)[0]
    picture = call_node("LTXVSeparateAVLatent", av_latent=refined)[0]
    sound = call_node("LTXVSeparateAVLatent", av_latent=out)[1]
    return out, first("LTXVConcatAVLatent", video_latent=picture,
                      audio_latent=sound)


# ---------------------------------------------------------------------------
# 10. the video file
# ---------------------------------------------------------------------------

def _size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def write_clip_video(images, audio, path, kbps=192, crf=16):
    from . import video_out

    def frames():
        for i in range(int(images.shape[0])):
            f = images[i].clamp(0, 1).mul(255).round().byte().cpu().numpy()
            yield f

    wave, rate = None, 0
    if audio is not None:
        w = audio["waveform"][0].float().cpu().numpy()
        if w.shape[0] == 1:
            import numpy as np
            w = np.concatenate([w, w], axis=0)
        wave, rate = w[:2], int(audio["sample_rate"])
    os.makedirs(os.path.dirname(path), exist_ok=True)
    info = {}
    video_out.write_video(frames, wave, rate, path, gpu=True, info=info,
                          audio_bitrate=kbps, crf=crf)
    return info.get("encoder")


# ---------------------------------------------------------------------------
# the run
# ---------------------------------------------------------------------------

def _prepare_sample(s, cfg, key, stage, timings, track=None):
    """Only a sampling miss needs the context, diffusion model and hold."""
    from . import nodes as mc

    # 2. previous clip
    context = None
    if s["clip"] > 1:
        stage("hold", "live", "Loading clip %d" % (s["clip"] - 1))
        try:
            context = mc.MiniMaxH3MotionContextLoadLatent().load(
                reg.chain_rel(s["chain"]), s["clip"] - 1)[0]
        except FileNotFoundError:
            raise FileNotFoundError(
                "[Nexus] Clip %d is not in the chain folder %s, so clip %d "
                "has nothing to continue from. Make clip %d first, or set "
                "the clip number back." % (s["clip"] - 1, s["chain"],
                                           s["clip"], s["clip"] - 1))
    chaining = context is not None

    # 3, 4. models and prompt
    t0 = time.perf_counter()
    cached = recall_cond(key)
    stage("load", "live", "Loading models")
    ready = models.CACHE.get(cfg, need_clip=cached is None,
                             need_audio_vae=True)
    timings["load"] = time.perf_counter() - t0
    stage("load", "done", "%.1fs" % timings["load"])

    t0 = time.perf_counter()
    if cached is not None:
        built = cached
        stage("prompt", "done", "reused")
    else:
        stage("prompt", "live", "Encoding the prompt")
        built = encode(s, ready, chaining)
        remember_cond(key, built)
        try:
            if not models.set_fits_in_ram(ready):
                ready["clip"] = None
                models.CACHE.release_clip()
                log.info("[Nexus] Text encoder let go after encoding: the "
                         "models do not all fit in RAM at once.")
        except Exception:
            pass
        timings["prompt"] = time.perf_counter() - t0
        stage("prompt", "done", "%.1fs" % timings["prompt"])
    positive, latent = built["positive"], built["latent"]
    if s["mode"] == reg.MODE_REF and s["refmods"]:
        positive = refs.apply_refmods(positive, s["refmods"])
    plain = positive

    # 5. hold
    node = mc.MiniMaxH3MotionContext()
    positive, trim, latent, drop = node.apply(
        positive, latent, str(s["hold"]), audio_context_length=s["sound"],
        geiru_drop=s["geiru"], sound_release=s["release"],
        context_latent=context)
    if track is not None:
        latent = tracks.lock(latent, tracks.encode(
            ready["audio_vae"], track["wave"], track["rate"], track["at"],
            s["frames"], first))
    if chaining:
        stage("hold", "done", "%d + %d" % (trim, drop) if drop else str(trim))
    return ready, positive, latent, (plain, trim, drop)


def make_clip(st, graph=None, send=lambda **kw: None):
    """Make one clip. send(**fields) reports progress to the panel.
    Returns what the panel shows about the finished clip."""
    from . import nodes as mc

    t_start = time.perf_counter()
    no_plugin_node(graph)
    s = settings(st)
    check_sampling(s)
    cfg = models.adapt(st)
    # checked by itself: LoRA trigger words alone would still make a prompt
    if not any(str(st.get(k) or "").strip() for k in ("user_prompt", "sync_prompt")) \
            and not st.get("use_enhanced") and str(st.get("enhanced") or "").strip():
        raise ValueError("[Nexus] Your prompt is empty, but Enhanced prompt "
                         "has text. Set Render with to Enhanced to use it.")
    if not s["prompt"]:
        raise ValueError("[Nexus] Your prompt is empty. Write what happens in "
                         "the clip, then run again.")
    # Save Latent records the LoRAs even on a full stage hit.
    models.check_loras(cfg)
    timings = {}

    def stage(name, state, note="", **extra):
        send(stage=name, state=state, note=note, **extra)

    chaining = s["clip"] > 1
    track = tracks.prepare(s)
    guide = nexus_video.prepare(s)
    weights = models.file_keys(cfg)
    key = cond_key(s, cfg, chaining, weights)
    main_key, final_key = stage_keys(s, cfg, key, weights, plugin_keys(st),
                                     track)
    kept = recall_stage(final_key)
    if kept is not None:
        out, protected, record = kept
        t0 = time.perf_counter()
        stage("load", "live", "Loading VAEs")
        vae, audio_vae = models.CACHE.vaes(cfg)
        timings["load"] = time.perf_counter() - t0
        stage("load", "done", "%.1fs" % timings["load"])
        stage("prompt", "done", "reused")
        if chaining:
            stage("hold", "done", "reused")
        stage("sample", "done", "reused")
        if s["lr_refine"]:
            stage("refine", "done", "reused")
        log.info("[Nexus] Clip %d: %s reused from an earlier run with the "
                 "same seed and settings, nothing sampled.", s["clip"],
                 "the refined clip" if s["lr_refine"] else "the main pass")
    else:
        ready, positive, latent, record = _prepare_sample(
            s, cfg, key, stage, timings, track)
        out, protected = _sample_stages(st, s, cfg, ready, positive, latent,
                                        record, main_key, final_key, stage,
                                        timings)
        vae, audio_vae = ready["vae"], ready["audio_vae"]
    plain, trim, drop = record

    # Save Latent needs an output-relative prefix. Keep even partial files
    # outside Nexus/ so no chain can see them before publish_take commits.
    root = view.output_dir()
    os.makedirs(root, exist_ok=True)
    with work_dirs.folder(root, ".nexus-") as staging:
        stage("save", "live", "Saving clip %d" % s["clip"])
        saved = mc.MiniMaxH3MotionContextSaveLatent().save(
            out, "%s/clip" % os.path.basename(staging), clip_index=s["clip"],
            pin_frames=trim, prompt=s["prompt"], geiru_drop=drop,
            conditioning=plain,
            loras=[(l["name"], l["strength_model"]) for l in cfg["loras"]])
        latent_path = saved["result"][0]
        latent_name = os.path.basename(latent_path)
        stage("save", "done", latent_name)

        t0 = time.perf_counter()
        stage("decode", "live", "Decoding")
        video_path = os.path.join(staging, "clip_%05d.mp4" % s["clip"])
        shape, has_audio, encoder = _decode_video(out, vae, audio_vae, trim,
                                                  drop, video_path, track,
                                                  s["frames"], s["lr_crf"])
        timings["decode"] = time.perf_counter() - t0
        stage("decode", "done", "%.0fs" % timings["decode"])
        kept, height, width = map(int, shape[:3])
        take = view.publish_take(
            s["chain"], s["clip"], latent_path, video_path,
            {"seed": s["seed"], "steps": s["steps"],
             "sampler": s["sampler"], "frames": kept,
             "width": width, "height": height,
             "seconds": round(kept / reg.FPS, 2),
             "prompt": s["prompt"][:240], **tracks.record(track), **guide},
            out=upscale_settings(st)["output"])

    take_path = os.path.join(view.takes_dir(s["chain"], s["clip"]),
                             "take_%03d.mp4" % take)
    sub, name = view.where(take_path)
    result = {
        "clip": s["clip"], "chain": s["chain"],
        "filename": name, "subfolder": sub, "type": "output",
        "frames": kept, "seconds": round(kept / reg.FPS, 2),
        "sampled": s["frames"], "held": trim, "geiru_drop": drop,
        "width": width, "height": height,
        "has_audio": has_audio, "seed": s["seed"],
        "latent": latent_name, "protected": protected,
        "take": take, "fps": reg.FPS, "codec": "h264", "format": "mp4",
        "size_bytes": _size(take_path),
        "encoder": encoder, "timings": {k: round(v, 1)
                                        for k, v in timings.items()},
        "total": round(time.perf_counter() - t_start, 1),
    }
    log.info("[Nexus] Clip %d of %s: %d frames (%.2fs)%s, %.0fs in all.",
             s["clip"], s["chain"], kept, kept / reg.FPS,
             ", continued from clip %d" % (s["clip"] - 1) if chaining else "",
             result["total"])
    return result


def _decode_video(out, vae, audio_vae, trim, drop, video_path, track=None,
                  frames=0, crf=16):
    """9, 10. Decode and trim the picture and sound, including the join.
    With an audio track the sound is the track's own, cut for the whole
    sampled clip (frames) and trimmed like any other, never the VAE's copy.
    The track's last clip keeps its ending: no clip carries on from it."""
    from . import nodes as mc
    images = first("VAEDecode", samples=out, vae=vae)
    if track is None:
        audio = first("VAEDecodeAudio", samples=out, vae=audio_vae)
    else:
        audio = tracks.audio(tracks.cut(track["wave"], track["rate"],
                                        track["at"], frames / reg.FPS),
                             track["rate"])
    join = None
    if audio is not None and audio.get("waveform") is not None and trim:
        # Keep the join sound before Trim cuts it away.
        join = view.join_sound(audio["waveform"][0].float().cpu().numpy(),
                               int(audio["sample_rate"]), trim, reg.FPS)
    last = bool(track and track["last"])
    whole, sound = images, audio
    images, audio = mc.MiniMaxH3MotionContextTrim().trim(
        images, trim, audio, fps=reg.FPS, match_tail=True, geiru_drop=drop,
        last_clip=last)
    how = dict({"kbps": tracks.KBPS} if track else {}, crf=crf)
    encoder = write_clip_video(images, audio, video_path, **how)
    if drop and not last:
        _save_ending(whole, sound, int(drop), video_path, how)
    if join is not None:
        view.save_join(view.join_path(video_path), join)
    return images.shape, audio is not None, encoder


def _save_ending(images, audio, drop, video_path, how):
    """Keep the frames and sound Geiru drop cut, beside the clip. Nothing
    but the chain movie needs them, so a failure costs only that."""
    try:
        at = int(images.shape[0]) - drop
        tail = None
        if audio is not None and audio.get("waveform") is not None:
            import torch
            rate = int(audio["sample_rate"])
            start = int(round((at - view.END_LEAD) / float(reg.FPS) * rate))
            want = int(round((at + drop) / float(reg.FPS) * rate)) - start
            wave = audio["waveform"][..., start:start + want]
            if int(wave.shape[-1]) < want:
                wave = torch.nn.functional.pad(
                    wave, (0, want - int(wave.shape[-1])))
            tail = {"waveform": wave, "sample_rate": rate}
        part = os.path.splitext(video_path)[0] + ".part.mp4"
        write_clip_video(images[at:], tail, part, **how)
        os.replace(part, view.end_path(video_path))
    except Exception as e:
        log.warning("[Nexus] This clip's ending was not kept for the chain "
                    "movie: %s", e)


def _sampler_model(ready, cfg, s, trim):
    """Build inside the caller's try/finally: even patching may fail after
    the cache has taken ownership of a sampling clone."""
    model = models.CACHE.sampler_model(ready["model"], cfg["patches"])
    if sparse_on(cfg["patches"]):
        from .sparse_hold import MiniMaxH3SparseHold, find_sparse_patches
        if not find_sparse_patches(getattr(model, "model_options", {}) or {}):
            raise RuntimeError(
                "[Nexus] Sparse Attention is on but is not on the model, so "
                "it would not run and the join could not be kept dense. Look "
                "above in the log for a Sparse Attention line saying why it "
                "was skipped, or turn Sparse off under Model.")
        if trim:
            model = MiniMaxH3SparseHold().apply(
                model, hold_frames=trim, dense_after=s["dense_after"])[0]
    return model


def _sample_stages(st, s, cfg, ready, positive, latent, record, main_key,
                   final_key, stage, timings):
    """6, 7: the model and the sampling, skipping the main pass when an
    earlier run with the same fingerprint kept it. Returns (finished clip,
    names of the plugins that ran) and keeps both stages for later runs."""
    main = recall_stage(main_key) if s["lr_refine"] else None
    _, trim, drop = record
    marks = {}
    watch = None
    if st.get("live_preview") is True:
        from . import nexus_preview
        watch = nexus_preview.Watch(
            lambda **loop: stage("preview", "live", **loop), trim, drop)

    def refining():
        marks["refine"] = time.perf_counter()
        if main is None:
            stage("sample", "done", "%.0fs" % (marks["refine"] - t0))
        stage("refine", "live", "0 of %d" % s["lr_refine_steps"],
              total=s["lr_refine_steps"])

    # what encoding the prompt and references left behind
    vram.between_steps("sampling")
    # the memory class once it went well: an error clears RAM too
    memory = None
    try:
        model = _sampler_model(ready, cfg, s, trim)
        model, latent, protected = protect(st, model, latent)
        if watch:
            watch.ready(model)
        t0 = time.perf_counter()
        if main is not None:
            stage("sample", "done", "reused")
            log.info("[Nexus] Clip %d: main pass reused from an earlier run "
                     "with the same seed and settings; only the refine runs.",
                     s["clip"])
        else:
            stage("sample", "live", "0 of %d" % s["steps"], total=s["steps"])
        first_pass, out = sample(model, positive, latent, s,
                                 on_refine=refining,
                                 main=main[0] if main is not None else None,
                                 watch=watch)
        memory = upscale_settings(st)["memory"]
    finally:
        if watch:
            watch.close()
        # the speed-patched copy goes as soon as sampling ends, error or not;
        # this run's own name for it has to go too, or nothing is freed
        model = None
        models.CACHE.drop_sample(memory)
    out = keep_note(latent, out)
    record = _move(record, "cpu")
    if main is None:
        first_pass = keep_note(latent, first_pass)
        remember_stage(main_key, first_pass, protected, record)
    if final_key != main_key:
        remember_stage(final_key, out, protected, record)
    if "refine" in marks:
        if main is None:
            timings["sample"] = marks["refine"] - t0
        timings["refine"] = time.perf_counter() - marks["refine"]
        stage("refine", "done", "%d steps · %.0fs" % (s["lr_refine_steps"],
                                                       timings["refine"]))
    else:
        timings["sample"] = time.perf_counter() - t0
        stage("sample", "done", "%.0fs" % timings["sample"])
    return out, protected


# ---------------------------------------------------------------------------
# upscale: the Chain Upscale node's own code, one clip (or the movie) a run
# ---------------------------------------------------------------------------

def _float(v, default, lo=None, hi=None):
    try:
        v = float(v)
    except (TypeError, ValueError):
        v = default
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    return v


def pick_memory(value):
    return value if value in reg.MEMORY_CLASSES else reg.MEMORY_DEFAULT


def upscale_settings(st):
    """The panel's Upscale, Refine and Video settings, checked."""
    st = st if isinstance(st, dict) else {}
    d, lim = reg.UP_DEFAULTS, reg.UP_LIMITS

    def pick(key, choices):
        v = st.get(key)
        return v if v in choices else d[key]
    return {
        "upscale_model": str(st.get("upscale_model") or "").strip(),
        "scale": pick("scale", reg.UP_SCALES),
        "custom_scale": _float(st.get("custom_scale"), d["custom_scale"],
                               *reg.UP_CUSTOM),
        "frame_rate": pick("frame_rate", reg.UP_RATES),
        "smooth_model": str(st.get("smooth_model") or "").strip(),
        "refine": st.get("refine", d["refine"]) is not False,
        "start_noise": _float(st.get("start_noise"), d["start_noise"],
                              *lim["start_noise"]),
        "upscale_steps": _int(st.get("upscale_steps"), d["upscale_steps"],
                              *lim["upscale_steps"]),
        "token_budget": _int(st.get("token_budget"), d["token_budget"],
                             *lim["token_budget"]),
        "codec": pick("codec", reg.UP_CODECS),
        "crf": _int(st.get("crf"), d["crf"], *lim["crf"]),
        "encoder_speed": pick("encoder_speed", reg.UP_SPEEDS),
        "keep_frames": st.get("keep_frames", d["keep_frames"]) is not False,
        # under output/Nexus; empty means Nexus/<chain>/upscale
        "output": reg.clean_folder(st.get("up_output")),
        # the memory class this run plans for: "auto" reads the card
        "memory": pick_memory(st.get("memory")),
        # the amount the finished frames are sharpened by, 0 when off
        "sharpen": (_float(st.get("sharpen_amount"), d["sharpen_amount"],
                           *lim["sharpen_amount"])
                    if st.get("sharpen", d["sharpen"]) is True else 0.0),
    }


def refine_plan(width, height, frames, st):
    """The refine's tiles for a clip of this size and length, worked out
    the way Chain Upscale works them out (tile_plan.solve_grid), without
    loading anything. Returns {"to": [w, h], "steps", "grid": [rows, cols],
    "tile": [w, h], "tokens", "gb"}, or {"to", "error"} when no tiling
    fits. gb is the card memory one tile needs, about."""
    from . import tile_plan
    from . import upscale_plan as plan
    from .frame_grid import steps_for_frames
    u = upscale_settings(st)
    try:
        scale = plan.parse_scale(u["scale"], u["custom_scale"])
        lat_w, lat_h = int(width) // 16, int(height) // 16
    except (TypeError, ValueError) as e:
        return {"error": str(e)}
    out_w = tile_plan.target_size(lat_w, scale) * 16
    out_h = tile_plan.target_size(lat_h, scale) * 16
    result = {"to": [out_w, out_h]}
    steps = steps_for_frames(int(frames or 0))
    if not steps:
        result["error"] = "%s frames is not a length H3 makes" % frames
        return result
    result["steps"] = steps
    got = tile_plan.solve_grid(out_w, out_h, steps, reg.REFINE_TILE_OVERLAP,
                               u["token_budget"], reg.REFINE_MIN_TILE)
    if got is None:
        result["error"] = ("No tiling up to 9 x 9 fits %d tokens at %dx%d. "
                           "Raise the Tile budget." % (u["token_budget"],
                                                        out_w, out_h))
        return result
    rows, cols, tw, th, _, _ = got
    tokens = tile_plan.tokens_per_forward(tw, th, steps)
    result.update({
        "grid": [rows, cols], "tile": [tw, th], "tokens": tokens,
        "gb": round(tokens * reg.REFINE_BYTES_PER_TOKEN / 1024 ** 3
                    + reg.REFINE_WEIGHTS_GB, 1)})
    return result


def gpu_encode(codec):
    """Encode on the GPU whenever it works here for this codec."""
    from .video_out import gpu_encoders
    name = reg.UP_GPU.get(codec)
    try:
        return bool(name) and name in gpu_encoders()
    except Exception:
        return False


def run_upscale(st, graph=None, unique_id=None, clip=None, movie=False,
                send=lambda **kw: None):
    """Upscale one clip of the chain, or join the movie, with Chain
    Upscale's own run. The refine uses the low-res model set and speed
    patches; Chain Upscale swaps in each clip's own LoRAs from its record.
    Returns what the panel shows."""
    from . import clip_record, frame_smooth
    from . import upscale_plan as plan
    from .upscale_pass import MiniMaxH3ChainUpscale

    t_start = time.perf_counter()
    no_plugin_node(graph)
    s = settings(st)
    u = upscale_settings(st)
    cfg = models.adapt(st)
    if not movie and u["scale"] != "1x" and not u["upscale_model"]:
        raise ValueError("[Nexus] Pick an upscale model under Upscale, or "
                         "set Scale to 1x.")
    smooth = u["smooth_model"] or frame_smooth.model_list()[0]
    if u["frame_rate"] == "48":
        # before anything loads: no frame model means no 48 fps
        frame_smooth.check_model(smooth)
    clip = _int(clip, 1, 1, 9999)
    what = "the movie" if movie else "clip %d" % clip
    # An audio track under the chain, as its clips recorded it: the movie
    # gets one unbroken piece of it and a clip its own part, from the file
    # itself. Checked before anything loads.
    soundtrack = clip_sound = None
    if movie:
        found = tracks.movie_sound(tracks.report(s["chain"]))
        if found is not None:
            soundtrack = tracks.audio(*found)
    else:
        clip_sound = tracks.clip_sound(s["chain"], clip)
    send(stage="load", state="live", note="Loading models")
    refining = u["refine"] and not movie
    if refining:
        ready = models.CACHE.get(cfg, need_clip=False, need_audio_vae=True)
    else:
        # joining the movie, or no refine: only the two VAEs are used
        vae, audio_vae = models.CACHE.vaes(cfg)
        ready = {"vae": vae, "audio_vae": audio_vae}
    send(stage="load", state="done", note="")
    model = memory = None
    try:
        if refining:
            model = _sampler_model(ready, cfg, s, s["hold"])
            # Let Chain Upscale reuse a matching LoRA stack. Only mark the
            # fresh clone, never the cached model.
            try:
                model.h3mc_loras = [(l["name"], float(l["strength_model"]))
                                    for l in cfg["loras"]]
            except AttributeError:
                pass
        send(stage="upscale", state="live", note="Starting %s" % what)
        vram.set_memory_class(u["memory"])
        out = MiniMaxH3ChainUpscale().run(
            vae=ready["vae"], chain_folder=reg.chain_rel(s["chain"]),
            output_folder=reg.upscale_rel(s["chain"], u["output"]),
            clip_index=clip, pin_length=str(s["hold"]),
            upscale_model=u["upscale_model"], scale=u["scale"],
            custom_scale=u["custom_scale"], refine=u["refine"],
            make_video=True, sound="chain audio", codec=u["codec"],
            crf=u["crf"], encoder_speed=u["encoder_speed"],
            audio_kbps="320", keep_frames=u["keep_frames"],
            gpu_encode=gpu_encode(u["codec"]), make_movie=bool(movie),
            token_budget=u["token_budget"],
            tile_overlap=reg.REFINE_TILE_OVERLAP,
            min_tile_size=reg.REFINE_MIN_TILE, blend_curve="smooth",
            geiru_drop_last="off",
            frame_rate=u["frame_rate"], smooth_model=smooth,
            sampler_name="euler", start_noise=u["start_noise"],
            upscale_steps=u["upscale_steps"], follow_save_latent=False,
            lora_source=clip_record.FROM_CLIP, run_upscale=True,
            joins=plan.CHAINED, save_copies=False, model=model,
            conditioning=None, audio_vae=ready["audio_vae"],
            soundtrack=soundtrack, clip_sound=clip_sound, latent_path=None, sharpen=u["sharpen"], unique_id=unique_id,
            graph=upscale_graph(st, graph))
        memory = u["memory"]
    finally:
        model = None
        # Chain Upscale on its own reads the card again
        vram.set_memory_class(None)
        models.CACHE.drop_sample(memory)
    path = ((out or {}).get("result") or ("",))[0] or ""
    total = round(time.perf_counter() - t_start, 1)
    log.info("[Nexus] Upscaled %s of %s in %.0fs.", what, s["chain"], total)
    return {"kind": "movie" if movie else "upscale",
            "clip": None if movie else clip, "chain": s["chain"],
            "path": os.path.basename(path), "total": total}
