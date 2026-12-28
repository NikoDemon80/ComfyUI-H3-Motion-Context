"""What H3 Motion Context Nexus knows about MiniMax H3, as data.

Ported from H3 Oasis's registry_h3.py and trimmed to what Nexus uses.
The panel never keeps its own copy of any of this: routes_nexus.py hands
client_spec() to the browser, so a change here reaches the UI with no
second edit.

Torch-free, so the tests can import it without ComfyUI.

What lives here
---------------
  modes            t2v (prompt alone), i2v (first and/or last frame),
                   ref (Ref2VA: images, video clips and sound)
  model files      one diffusion model, one text encoder (CLIPType
                   MINIMAX), a video VAE and an audio VAE
  frame grid       17k+5 pixel frames, 24 fps, sizes on a 32 pixel grid
  model patches    the ordered chain applied to the model: Sigma Shift,
                   Chunk FeedForward, then either Sage, or ComfyUI's
                   attention backend (PyTorch or Comfy Kitchen) with its
                   Sparse Attention (Sol-Attn or SLA) on top. Sage takes
                   over attention, so it runs alone. Chunk comes before
                   Sparse, the order Jason's workflows use. With Chunk
                   after it, Sparse Hold found no Sparse Attention on the
                   model (Dec 8 test).
  hold windows     the motion windows Motion Context can hold (5, 22, 39,
                   56). These match nodes.py; Nexus calls that code
                   directly from phase 4 on.
"""

SOURCE_DIFFUSION = "diffusion"
SOURCE_GGUF = "gguf"
SOURCES = (SOURCE_DIFFUSION, SOURCE_GGUF)


MODE_T2V = "t2v"
MODE_I2V = "i2v"
MODE_REF = "ref"
MODES = (MODE_T2V, MODE_I2V, MODE_REF)
MODE_LABELS = {MODE_T2V: "Text", MODE_I2V: "First / Last",
               MODE_REF: "Reference"}

FRAME_STEP = 17
FRAME_OFFSET = 5
FRAME_MIN = 5
FRAME_MAX = FRAME_OFFSET + ((3600 - FRAME_OFFSET) // FRAME_STEP) * FRAME_STEP
DIM_STEP = 32
FPS = 24.0
TRAINED_FRAMES = (124, 362)
DEFAULTS = {"width": 864, "height": 480, "frames": 124}

SAMPLING = {"steps": 20, "scheduler": "simple", "sampler": "res_multistep",
            "denoise": 1.0}

HOLD_WINDOWS = (5, 22, 39, 56)
HOLD_DEFAULT = 22
SOUND_DEFAULT = 18
SOUND_MAX = 240
RELEASE_DEFAULT = 12
RELEASE_MAX = 120
GEIRU_FRAMES = 17
DENSE_AFTER_DEFAULT = 12      # Sparse Hold: frames past the join kept dense
CHAIN_DEFAULT = "h3_context"  # same folder the separate nodes use

# Everything Nexus writes goes under output/Nexus:
#   Nexus/<chain>/             the chain's saved clips (latents)
#   Nexus/<chain>/video/       each clip's low-res video, and its takes
#   Nexus/<chain>/upscale/     Chain Upscale's output, unless an upscale
#                              output folder is set (then Nexus/<that>)
#   Nexus/kept, cuts, movies   the viewer's saved copies, cuts and movies
ROOT = "Nexus"
UPSCALE_SUB = "upscale"
VIDEO_SUB = "video"


def clean_folder(name, default=""):
    """A folder path: letters and numbers of any language, _ - and / only, no
    way up and out. cleanFolder in h3_nexus.js is the same rule."""
    import unicodedata
    name = unicodedata.normalize("NFC", str(name or "")).strip().replace("\\", "/")
    parts = [p for p in name.split("/") if p and p not in (".", "..")]
    # L letters, M the marks some scripts write vowels with, N numbers
    parts = ["".join(c if c in "_-" or unicodedata.category(c)[0] in "LMN"
                     else "_" for c in p) for p in parts]
    return "/".join(parts) or default


def chain_rel(chain):
    """The chain's folder, relative to the output folder."""
    return "%s/%s" % (ROOT, clean_folder(chain, CHAIN_DEFAULT))


def video_rel(chain):
    """Where the chain's low-res clip videos go, relative to output."""
    return "%s/%s" % (chain_rel(chain), VIDEO_SUB)


def upscale_rel(chain, out=""):
    """Chain Upscale's output folder for the chain, relative to output:
    Nexus/<out> when an upscale output folder is set, else
    Nexus/<chain>/upscale."""
    out = clean_folder(out)
    if out:
        return "%s/%s" % (ROOT, out)
    return "%s/%s" % (chain_rel(chain), UPSCALE_SUB)

# Listed first. The rest of ComfyUI's own lists follow, with whatever other
# packs added to them (see sampling_lists).
SAMPLERS = ("res_multistep", "euler", "euler_ancestral", "dpmpp_2m",
            "dpmpp_2m_sde", "ddim", "uni_pc", "lcm")
SCHEDULERS = ("simple", "normal", "karras", "exponential", "sgm_uniform",
              "beta", "linear_quadratic")
SEED_MAX = 2 ** 50


def sampling_lists():
    """(samplers, schedulers) this ComfyUI has, ours first. Read on every
    use: packs such as RES4LYF add theirs to ComfyUI's lists."""
    try:
        import comfy.samplers as cs
        live = (list(cs.SAMPLER_NAMES), list(cs.SCHEDULER_NAMES))
    except (ImportError, AttributeError):      # outside ComfyUI, for the tests
        return list(SAMPLERS), list(SCHEDULERS)
    return tuple([n for n in ours if n in have] + [n for n in have if n not in ours]
                 for ours, have in zip((SAMPLERS, SCHEDULERS), live))


def sampling_problem(sampler, scheduler=None):
    """Why this sampler or scheduler can't be used here, or ""."""
    for what, name, have in zip(("sampler", "scheduler"), (sampler, scheduler), sampling_lists()):
        if name is not None and name not in have:
            return ("The %s %s isn't in this ComfyUI. Install the node pack it comes from, "
                    "or pick another under Clip, More settings." % (what, name))
    return ""

# Reference mode limits, the same as ComfyUI's Reference to Video node,
# plus RefMods (Luisacaotica's ComfyUI-MiniMaxH3Mod, optional).
REF_LIMITS = {"images": 9, "videos": 3, "audios": 3}
# "size": Nexus shrinks the pictures to a short side of the user's choice,
# in the steps of 32 H3 works in (smallest, largest, to start with)
REF_SIZES = ("match", "size", "max")
REF_PX = (256, 2048, 1024)
REFMOD_SLOTS = 8
REFMOD_COPIES_MAX = 10
REFMOD_LOADER = "MiniMaxH3RefModsLoader"
REFMOD_APPLY = "MiniMaxH3RefModApply"

# Ordered. Each entry is applied by nexus_models.apply_patches.
#   node            ComfyUI class id, called through nexus_bridge
#   params          defaults; the panel may override per patch id
#   required        a failure stops the run instead of warning
#   customizable    always applied; the switch only reveals the values
#   live_schema     the panel reads the controls from the installed node
#   allowed         for a list setting, the only choices Nexus offers (the
#                   sparse node's vsa reorders the picture, which breaks
#                   the held join, so only sol-attn and sla are offered)
#   exclusive_with  patch ids that cannot run at the same time
#   dynamic         the node takes one of its inputs as a packed value: the
#                   setting named by "key" picks the option, and only that
#                   option's "fields" go in with it, as {"selection": ...}
MODEL_PATCHES = (
    {"id": "sigma_shift",
     "label": "Sigma Shift",
     "node": "MiniMaxH3SigmaShift",
     "params": {"shift_video": 12.0, "shift_audio": 3.0},
     "param_meta": {
         "shift_video": {"type": "float", "min": 0.01, "max": 100.0,
                         "step": 0.01, "label": "Video shift"},
         "shift_audio": {"type": "float", "min": 0.01, "max": 100.0,
                         "step": 0.01, "label": "Audio shift"},
     },
     "customizable": True,
     "required": True,
     "default_enabled": True,
     "note": "Always applied. Switch on to change the shifts; off uses "
             "12 and 3."},
    {"id": "chunk_feedforward",
     "label": "Chunk FeedForward",
     "node": "MiniMaxChunkFeedForward",
     "params": {},
     "live_schema": True,
     "required": False,
     "default_enabled": False,
     "note": "From KJNodes, marked experimental there. Lowers peak video "
             "memory for a little speed. Same picture."},
    {"id": "attention",
     "label": "Sage Attention",
     "node": "MiniMaxH3MemoryEfficientSageAttentionPatch",
     "params": {},
     "required": False,
     "default_enabled": False,
     "exclusive_with": ("backend", "sparse"),
     "note": "From KJNodes. Uses less video memory. Needs a recent "
             "sageattention. It replaces attention in all 50 main blocks, "
             "so the attention backend has nothing left worth speeding up "
             "and Sparse Attention would never run. Switching it on "
             "switches those off."},
    {"id": "backend",
     "label": "Attention backend",
     "node": "ModelAttentionBackend",
     "params": {"attention": "comfy kitchen attention"},
     "allowed": {"attention": ("pytorch attention",
                               "comfy kitchen attention")},
     "live_schema": True,
     "required": False,
     "default_enabled": True,
     "exclusive_with": ("attention",),
     "note": "ComfyUI's own attention backend: PyTorch, or Comfy Kitchen "
             "(faster, needs an Nvidia or AMD card). Sparse Attention uses "
             "it wherever it is not sparse."},
    {"id": "sparse",
     "label": "Sparse Attention",
     "node": "BlockSparseAttention",
     # The node's method list is a "dynamic" list: the picked method and its
     # own setting travel together as one value, {"selection": method,
     # <its setting>: value}. Nexus keeps them as plain settings here and
     # packs them in apply_patches (see "dynamic" below). Spark and SLA both
     # call theirs keep_percent but want different values, so Spark's has its
     # own name here.
     "params": {"method": "sol-attn", "tau": 1.3, "spark_keep": 20.0,
                "keep_percent": 10.0,
                "start_percent": 0.0, "end_percent": 1.0,
                "dense_blocks": "0, 1, 47-49", "min_tokens": 12288,
                "extra_tokens": 256,
                "sink_conditioning": "exact_kv_and_rows"},
     "param_meta": {
         "method": {"type": "combo", "label": "Method",
                    "options": ["sol-attn", "spark-attn", "sla"],
                    "tooltip": "Sol-Attn and Spark work with any H3 model. "
                               "Spark groups similar parts of the picture "
                               "together first. SLA is for models or LoRAs "
                               "trained for it."},
         "tau": {"type": "float", "min": 0.0, "max": 4.0, "step": 0.05,
                 "label": "Tau", "when": {"method": "sol-attn"},
                 "tooltip": "Higher is faster and softer. 1.3 is the "
                            "node's own default."},
         "spark_keep": {"type": "float", "min": 0.5, "max": 95.0,
                        "step": 0.5, "label": "Keep percent",
                        "when": {"method": "spark-attn"},
                        "tooltip": "How much of the picture each part looks "
                                   "at in full. Higher is closer to normal "
                                   "attention and slower. 20 is the node's "
                                   "own default."},
         "keep_percent": {"type": "float", "min": 0.5, "max": 95.0,
                          "step": 0.5, "label": "Keep percent",
                          "when": {"method": "sla"},
                          "tooltip": "How much of the picture each part "
                                     "looks at in full. Higher is closer "
                                     "to normal attention."},
         "start_percent": {"type": "float", "min": 0.0, "max": 1.0,
                           "step": 0.01, "label": "Start",
                           "tooltip": "How far into the steps sparse "
                                      "starts. Before this it runs in full."},
         "end_percent": {"type": "float", "min": 0.0, "max": 1.0,
                         "step": 0.01, "label": "End",
                         "tooltip": "How far into the steps sparse stops."},
         "dense_blocks": {"type": "string", "label": "Full blocks",
                          "tooltip": "Model layers that always run in "
                                     "full, for example 0, 1, 47-49."},
         "min_tokens": {"type": "int", "min": 0, "max": 1 << 20,
                        "step": 512, "label": "Min size",
                        "tooltip": "Anything smaller than this runs in "
                                   "full."},
         "extra_tokens": {"type": "int", "min": 0, "max": 256, "step": 64,
                          "label": "Extra",
                          "when": {"method": ["sol-attn", "sla"]},
                          "tooltip": "A little extra detail per block. 256 "
                                     "is recommended, 0 turns it off."},
         "sink_conditioning": {"type": "combo", "label": "Prompt and sound",
                               "options": ["exact_kv", "exact_kv_and_rows",
                                           "off"],
                               "tooltip": "exact_kv_and_rows also keeps the "
                                          "sound in full, so it stays "
                                          "clean. With Spark it keeps the "
                                          "references in full too."},
     },
     # fields: for each method, the node's setting and its name here.
     # since: methods an older ComfyUI does not have. Asked for one, it
     # would quietly run another method instead.
     "dynamic": {"input": "selection", "key": "method",
                 "fields": {"sol-attn": {"tau": "tau"},
                            "spark-attn": {"keep_percent": "spark_keep"},
                            "sla": {"keep_percent": "keep_percent"}},
                 "since": {"spark-attn": "0.48.0"}},
     "allowed": {"method": ("sol-attn", "spark-attn", "sla"),
                 "sink_conditioning": ("exact_kv", "exact_kv_and_rows",
                                       "off")},
     "required": False,
     "default_enabled": False,
     "exclusive_with": ("attention",),
     "note": "ComfyUI's own Model Sparse Attention, as Sol-Attn, Spark or "
             "SLA. "
             "Faster, a little softer. Cannot run with Sage Attention."},
)


def patch_nodes():
    """Every node class the chain may call, for the schema route's
    allow-list."""
    return {p["node"] for p in MODEL_PATCHES}


SIGMA_STEPS_MAX = 200


def read_sigmas(text):
    """The custom sigmas box as a list of numbers from high to 0, for the
    main pass. A missing 0 at the end is added. Raises ValueError, naming
    the number, for a list H3 can't follow. The panel checks the same way
    as you type (readSigmas in h3_nexus.js)."""
    import math
    import re
    out = []
    for word in re.split(r"[\s,;\[\]()]+", str(text or "")):
        if not word:
            continue
        try:
            v = float(word)
        except ValueError:
            v = math.nan
        if not math.isfinite(v):
            raise ValueError("Custom sigmas: '%s' is not a number." % word[:40])
        if v > 1:
            raise ValueError("Custom sigmas: %s is above 1. H3's sigmas run "
                             "from 1 down to 0." % word)
        if v < 0:
            raise ValueError("Custom sigmas: %s is below 0. H3's sigmas run "
                             "from 1 down to 0." % word)
        if out and v >= out[-1][0]:
            raise ValueError("Custom sigmas: %s comes after %s. Each number "
                             "has to be lower than the one before it."
                             % (word, out[-1][1]))
        out.append((v, word))
    out = [v for v, _ in out]
    if not out or out[0] == 0:
        raise ValueError("Custom sigmas is on, but the list is empty. Type "
                         "the numbers, press Fill from scheduler, or switch "
                         "it off.")
    if out[-1] != 0:
        out.append(0.0)
    if len(out) - 1 > SIGMA_STEPS_MAX:
        raise ValueError("Custom sigmas: %d steps is more than the %d Nexus "
                         "allows." % (len(out) - 1, SIGMA_STEPS_MAX))
    return out


def snap_frames(frames):
    """Round a frame count UP to the 17k+5 grid, like ComfyUI's own node."""
    n = max(int(frames), FRAME_MIN)
    rem = (n - FRAME_OFFSET) % FRAME_STEP
    if rem:
        n += FRAME_STEP - rem
    return min(n, FRAME_MAX)


def delivered(sampled, hold=0, drop=0):
    """Frames a clip keeps after the held head and the Geiru drop come
    off. The length box is the sampled length, the one H3 makes; this is
    what the note under it reports."""
    return max(0, int(sampled) - int(hold) - int(drop))


def snap_dimension(value):
    """Width or height to the nearest multiple of 32, at least 64."""
    v = max(int(value), DIM_STEP)
    return max(DIM_STEP * 2, int(round(v / DIM_STEP)) * DIM_STEP)


def snap_hold(frames):
    """The hold window at or below a request, on the grid Motion Context
    can hold."""
    want = int(frames)
    fits = [w for w in HOLD_WINDOWS if w <= want]
    return max(fits) if fits else HOLD_WINDOWS[0]


# Low-res refine: the example workflows' Refine Pass. After the main pass,
# the clip is noised back to start_noise and finished again in a few steps
# (Start Noise's even split of the last step). Picture refined, sound kept.
# lr_crf is the quality of the low-res clip's own video file.
LR_DEFAULTS = {"lr_refine": True, "lr_start_noise": 63.0, "lr_refine_steps": 4,
               "lr_crf": 16}
LR_LIMITS = {"lr_start_noise": (5.0, 100.0), "lr_refine_steps": (1, 20),
             "lr_crf": (0, 51)}

# Upscale, Refine and Video: the Chain Upscale node's settings that have a
# real choice in Nexus. Everything else Nexus sets itself (see
# nexus_pipeline.run_upscale): euler, 320k sound, the chain's own sound,
# tile overlap 64 and smallest tile 256, LoRAs from each clip's record,
# chained joins, GPU encoding whenever it works here.
UP_SCALES = ("1x", "1.5x", "2x", "3x", "4x", "Custom")
UP_CUSTOM = (1.1, 4.0)
UP_CODECS = ("H.264", "H.265", "ProRes")
UP_RATES = ("24", "48")
UP_SPEEDS = ("veryfast", "faster", "fast", "medium", "slow", "slower",
             "veryslow")
UP_DEFAULTS = {
    "auto_upscale": "off", "upscale_model": "", "scale": "2x",
    "custom_scale": 2.0, "frame_rate": "24", "smooth_model": "",
    "refine": True, "start_noise": 63.0, "upscale_steps": 4,
    "token_budget": 50176,
    "codec": "H.264", "crf": 14, "encoder_speed": "slow",
    "keep_frames": True,
    # sharpening the finished frames (sharpen.py, RCAS), off by default
    "sharpen": False, "sharpen_amount": 0.35,
}
UP_LIMITS = {"start_noise": (5.0, 100.0), "upscale_steps": (1, 20),
             "token_budget": (4096, 1000000), "crf": (0, 51),
             "sharpen_amount": (0.05, 1.0)}

# Memory class: how big a graphics card Nexus plans for. "auto" reads the
# card. Each class sets the refine tile budget, and 24 and 32 keep model
# copies in RAM between steps (vram.clear_for). 8 is tested on an 8 GB
# card and 32 on a 32 GB one; 16 and 24 sit between them.
MEMORY_CLASSES = ("auto", "8", "16", "24", "32")
MEMORY_DEFAULT = "auto"
# Refine tokens per forward. About 100 KB of card memory a token (measured:
# 4.6 GB at 46,494 tokens) plus about 1.5 GB for the weights streaming in.
# 8 GB sits at its edge; the rest share 74,752, the top below the 74,898
# tokens INT8 models crash above.
MEMORY_BUDGETS = {"8": 50176, "16": 74752, "24": 74752, "32": 74752}
# Working memory a frame model needs per pixel of the frame, in bytes:
# ComfyUI's own estimates (memory_used_forward in
# comfy_extras/frame_interpolation_models), at half precision. Past the
# card's free memory (vram.room, measured), Windows moves the rest into
# system RAM and the step crawls.
SMOOTH_BYTES_PER_PIXEL = {"film": 1700 * 2, "rife": 300 * 2}
# The refine's card memory: about this much a token (measured: a 4.6 GB
# memory graph at 46,494 tokens), plus this much for the model weights
# Dynamic VRAM streams in. Nexus refines with these fixed tile settings.
REFINE_BYTES_PER_TOKEN = 100 * 1024
REFINE_WEIGHTS_GB = 1.5
REFINE_TILE_OVERLAP = 64
REFINE_MIN_TILE = 256
# the H.264 / H.265 encoders NVENC stands in for
UP_GPU = {"H.264": "h264_nvenc", "H.265": "hevc_nvenc"}


def _detected_memory():
    """The memory class of this graphics card, "8" when it cannot be read."""
    try:
        from .vram import detected_class
        return detected_class()
    except Exception:
        return "8"


def client_spec():
    """Everything the panel needs to shape itself, as plain JSON types."""
    samplers, schedulers = sampling_lists()
    return {
        "modes": list(MODES),
        "mode_labels": dict(MODE_LABELS),
        "sources": list(SOURCES),
        "frame_grid": {"step": FRAME_STEP, "offset": FRAME_OFFSET,
                       "min": FRAME_MIN, "max": FRAME_MAX},
        "dim_step": DIM_STEP,
        "fps": FPS,
        "trained_frames": list(TRAINED_FRAMES),
        "defaults": dict(DEFAULTS),
        "sampling": dict(SAMPLING),
        "hold": {"windows": list(HOLD_WINDOWS), "default": HOLD_DEFAULT,
                 "sound_default": SOUND_DEFAULT, "sound_max": SOUND_MAX,
                 "release_default": RELEASE_DEFAULT,
                 "release_max": RELEASE_MAX, "geiru_frames": GEIRU_FRAMES,
                 "dense_after_default": DENSE_AFTER_DEFAULT,
                 "chain_default": CHAIN_DEFAULT},
        "root": ROOT,
        "upscale_sub": UPSCALE_SUB,
        "lowres_refine": {"defaults": dict(LR_DEFAULTS),
                          "limits": {k: list(v) for k, v in LR_LIMITS.items()}},
        "upscale": {"scales": list(UP_SCALES), "custom": list(UP_CUSTOM),
                    "codecs": list(UP_CODECS), "rates": list(UP_RATES),
                    "speeds": list(UP_SPEEDS), "defaults": dict(UP_DEFAULTS),
                    "limits": {k: list(v) for k, v in UP_LIMITS.items()},
                    "gpu": dict(UP_GPU)},
        "memory": {"classes": list(MEMORY_CLASSES),
                   "default": MEMORY_DEFAULT,
                   "budgets": dict(MEMORY_BUDGETS),
                   "smooth_bytes": dict(SMOOTH_BYTES_PER_PIXEL),
                   "detected": _detected_memory()},
        "samplers": samplers,
        "schedulers": schedulers,
        "seed_max": SEED_MAX,
        "refs": {"limits": dict(REF_LIMITS), "sizes": list(REF_SIZES), "px": list(REF_PX),
                 "refmod_slots": REFMOD_SLOTS,
                 "refmod_copies_max": REFMOD_COPIES_MAX},
        "model_patches": [{
            "id": p["id"],
            "label": p.get("label", p["id"]),
            "node": p["node"],
            "params": dict(p.get("params") or {}),
            "param_meta": dict(p.get("param_meta") or {}),
            "customizable": bool(p.get("customizable")),
            "live_schema": bool(p.get("live_schema")),
            "required": bool(p.get("required")),
            "default_enabled": bool(p.get("default_enabled", True)),
            "exclusive_with": list(p.get("exclusive_with") or ()),
            "allowed": {k: list(v) for k, v in
                        (p.get("allowed") or {}).items()},
            "note": p.get("note", ""),
        } for p in MODEL_PATCHES],
    }
