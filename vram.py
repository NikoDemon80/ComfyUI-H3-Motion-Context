"""Giving the graphics card back between steps, without throwing the model
out of RAM.

Chain Upscale (and Nexus) free the graphics card before the upscaler, after
the refine and before the decode. A full unload also drops the model from
RAM, so the next clip reads it from disk again. That was the right trade
when a model's RAM copy went with it anyway.

ComfyUI's Dynamic VRAM changed that: such a model can give up only its
graphics card memory and keep its RAM copy, so the next load comes from RAM.
These helpers do that for Dynamic VRAM models, and unload every other model
fully, as before.

Every ComfyUI function used here is looked up first, or its absence caught. On a ComfyUI without
them (no Dynamic VRAM) both helpers do exactly what the code did before.
Torch-free.
"""

import logging

_LOG = logging.getLogger("h3_motion_context")

FREE_ALL = 1e30       # more than any model holds: free_memory frees it all
UNLOAD_ALL = 1e32     # the same, for a model's own partially_unload


def _dynamic(model):
    """Whether this model is a Dynamic VRAM model."""
    is_dynamic = getattr(model, "is_dynamic", None)
    try:
        return callable(is_dynamic) and bool(is_dynamic())
    except Exception:
        return False


def _vram_only(model):
    """Take a Dynamic VRAM model off the graphics card, keeping its RAM
    copy. False when it could not be done (the caller unloads it fully)."""
    try:
        model.partially_unload(model.offload_device, UNLOAD_ALL)
        return True
    except Exception as e:
        _LOG.warning("[H3 MC] Could not free only the graphics card memory "
                     "of a Dynamic VRAM model (%s); unloading it fully.", e)
        return False


def free_vram_keep_ram():
    """Free the graphics card for the upscaler or the VAE. Dynamic VRAM
    models keep their RAM copy; every other model is unloaded fully, as
    unload_all_models() did."""
    import comfy.model_management as mm
    loaded = getattr(mm, "current_loaded_models", None)
    if loaded is None or not callable(getattr(mm, "free_memory", None)) \
            or not callable(getattr(mm, "get_torch_device", None)):
        mm.unload_all_models()
        mm.soft_empty_cache()
        return
    keep = []
    for lm in list(loaded):
        m = getattr(lm, "model", None)
        try:
            dead = bool(lm.is_dead())
        except Exception:
            dead = False
        if m is None or dead or not _dynamic(m):
            continue
        if _vram_only(m):
            keep.append(lm)
    mm.free_memory(FREE_ALL, mm.get_torch_device(), keep_loaded=keep)
    mm.soft_empty_cache()


def unload_now(model):
    """Unload this model and every copy of it from the graphics card while
    they are still alive. A copy thrown away while loaded leaves ComfyUI an
    entry it can never unload (the "Potential memory leak" warning): the
    original keeps the weights alive, so they stay on the card for good.
    Quiet when ComfyUI is not there (tests)."""
    if model is None:
        return
    try:
        import comfy.model_management as mm
    except ImportError:
        return
    try:
        mm.unload_model_and_clones(model, unload_additional_models=False)
    except TypeError:
        mm.unload_model_and_clones(model)
    except Exception as e:
        _LOG.warning("[H3 MC] Could not unload a model copy (%s).", e)
        return
    mm.soft_empty_cache()


# The copy of the diffusion model Nexus keeps between runs (a weak
# reference): what let_go hands a finished copy's RAM to.
_HOME = [None]


def set_home(model):
    import weakref
    try:
        _HOME[0] = weakref.ref(model) if model is not None else None
    except TypeError:
        _HOME[0] = None


def let_go(copy, value=None):
    """A copy of a model has done its work and is about to be thrown away.
    8 and 16: off the graphics card and out of RAM (unload_now). 24 and 32:
    off the graphics card only, so the next clip starts from RAM. value: the
    memory class picked in the panel, or None for the one in use.

    All copies of a model share one set of weights, but ComfyUI's list of
    loaded models names the copy that ran, and an entry whose copy is gone
    can neither be used again nor pushed out of RAM. So the copy Nexus keeps
    takes its place, through ComfyUI's own loader, which swaps copies
    without giving up the RAM one. Anything unexpected ends in the full
    unload. Whether the RAM copy was kept."""
    if copy is None:
        return False
    home = _HOME[0]() if _HOME[0] is not None else None
    base = getattr(copy, "model", None)
    if home is None or base is None or getattr(home, "model", None) is not base \
            or not _dynamic(home) or not keeps_ram(value):
        unload_now(copy)
        return False
    try:
        import comfy.model_management as mm
        held = [m for m in (getattr(lm, "model", None)
                            for lm in list(mm.current_loaded_models))
                if m is not None and getattr(m, "model", None) is base]
        if not held:
            unload_now(copy)
            return False
        if any(m is not home for m in held):
            for m in held:                  # room first, then the swap
                m.partially_unload(m.offload_device, UNLOAD_ALL)
            mm.load_models_gpu([home])
        home.partially_unload(home.offload_device, UNLOAD_ALL)
        # not in use: ComfyUI may push it out when RAM runs short
        state = getattr(base, "dynamic_pins", {}).get(home.load_device)
        if state is not None:
            state["active"] = False
        mm.soft_empty_cache()
        _LOG.info("[H3 MC] model off the graphics card, RAM copy kept. %s",
                  memory_text())
        return True
    except Exception as e:
        _LOG.warning("[H3 MC] Could not keep the model's RAM copy (%r); "
                     "unloading it fully.", e)
        unload_now(copy)
        unload_now(home)
        return False


def _orphans():
    """Names of loaded-model entries whose model copy is gone while its
    weights are still alive: ComfyUI cannot unload them."""
    import comfy.model_management as mm
    names = []
    for lm in list(getattr(mm, "current_loaded_models", None) or []):
        try:
            if lm.is_dead():
                real = lm.real_model()
                names.append(type(real).__name__ if real is not None else "?")
        except Exception:
            pass
    return names


GB = 1024 ** 3


def _memory():
    """What the graphics card and RAM hold, in GB (None where it cannot be
    read): free and total VRAM, what PyTorch has in use and set aside,
    what other programs hold, and free and total RAM."""
    out = {}
    try:
        import torch
        if torch.cuda.is_available():
            f, t = torch.cuda.mem_get_info()
            out["vfree"], out["vtotal"] = f / GB, t / GB
            out["used"] = torch.cuda.memory_allocated() / GB
            out["reserved"] = torch.cuda.memory_reserved() / GB
            # the rest of the card: Dynamic VRAM's own reserve, the CUDA
            # context, and anything held outside PyTorch in this program
            out["outside"] = max(0.0, (t - f) / GB - out["reserved"])
    except Exception:
        pass
    try:
        out["others"] = _other_programs()
    except Exception:
        pass
    try:
        import psutil
        m = psutil.virtual_memory()
        out["rfree"], out["rtotal"] = m.available / GB, m.total / GB
    except Exception:
        pass
    return out


def _other_programs():
    """VRAM other programs hold, in GB, as the driver reports it, or None.
    Windows often does not say; then this is None too."""
    import os
    try:
        import pynvml
    except ImportError:
        return None
    pynvml.nvmlInit()
    try:
        import torch
        handle = pynvml.nvmlDeviceGetHandleByIndex(torch.cuda.current_device())
        seen, total, known = set(), 0, False
        for get in (pynvml.nvmlDeviceGetComputeRunningProcesses,
                    pynvml.nvmlDeviceGetGraphicsRunningProcesses):
            for proc in get(handle):
                if proc.pid == os.getpid() or proc.pid in seen:
                    continue
                seen.add(proc.pid)
                used = getattr(proc, "usedGpuMemory", None)
                if isinstance(used, int) and used > 0:
                    total += used
                    known = True
        return total / GB if known else None
    finally:
        pynvml.nvmlShutdown()


def memory_text():
    """Memory for the log, for example: "VRAM 0.0 of 8.0 GB free (PyTorch
    in use 0.3, set aside 0.5, outside PyTorch 7.2), RAM 28.5 of 47.8 GB
    free"."""
    m = _memory()
    parts = []
    if "vfree" in m:
        detail = []
        if "used" in m:
            detail.append("PyTorch in use %.1f, set aside %.1f, outside "
                          "PyTorch %.1f" % (m["used"], m["reserved"],
                                            m["outside"]))
        if m.get("others") is not None:
            detail.append("other programs %.1f" % m["others"])
        parts.append("VRAM %.1f of %.1f GB free%s" % (
            m["vfree"], m["vtotal"],
            " (%s)" % ", ".join(detail) if detail else ""))
    if "rfree" in m:
        parts.append("RAM %.1f of %.1f GB free" % (m["rfree"], m["rtotal"]))
    return ", ".join(parts) or "memory unknown"


def _release_compiler_graph(mm):
    """Let go of the "Comfy model compiler" memory graph, as ComfyUI does
    between nodes. The H3 model records one on every forward
    (comfy/ldm/minimax/model.py) and ComfyUI keeps it, with the card memory
    its biggest pass needed, until the node ends (execution.py calls
    model_prefetch.cleanup_prefetch_queues after every node). Chain Upscale
    and Nexus refine, decode and make 48 fps inside one node, so without this
    the refine's graph kept about 4.6 GB of an 8 GB card through the decode
    and the frame model (#18388). Says how much it held, or None when this
    ComfyUI has no compiler or nothing was recorded."""
    try:
        import threading
        import comfy.model_prefetch as mp
    except Exception:
        return None
    clean = getattr(mp, "cleanup_prefetch_queues", None)
    if not callable(clean):
        return None
    held = None
    graph = (getattr(mp, "MALLOC_GRAPHS", None) or {}).get(threading.get_ident())
    if graph is not None:
        try:
            held = int(graph.physical_bytes) / GB
        except Exception:
            held = None
    try:
        sync = getattr(mm, "synchronize", None)
        if callable(sync):
            sync()
        clean()
    except Exception as e:
        return "compiler memory graph not released (%s)" % e
    if graph is None:
        return None
    return "compiler memory graph released%s" % (
        " (%.1f GB)" % held if held is not None else "")


def between_steps(why=""):
    """ComfyUI's own clean-up between two nodes (the end of execute() in its
    execution.py), for steps that run inside one node.

    The separate nodes get it after each one. Nexus encodes the prompt, runs
    the main pass and runs the refine in one node, so without this the step
    before leaves things behind: its transfer buffers and memory graph on
    the graphics card, its limit on how much of a model stays there, and its
    RAM copy marked in use, which ComfyUI then won't push out to make room
    for the next model. No model is unloaded. Does nothing without Dynamic
    VRAM, as in ComfyUI. Whether it ran."""
    try:
        import comfy.memory_management as memory
        import comfy.model_management as mm
    except ImportError:
        return False
    if not getattr(memory, "aimdo_enabled", False):
        return False
    before = memory_text()

    def prefetch():
        import comfy.model_prefetch as mp
        clean = getattr(mp, "cleanup_prefetch_queues", None)
        if callable(clean):
            clean()

    def buffers():
        reset = getattr(mm, "reset_cast_buffers", None)
        if callable(reset):
            reset()

    def pins():
        for model in mm.loaded_models():
            if model is None or not _dynamic(model):
                continue
            state = getattr(model.model, "dynamic_pins", {}).get(model.load_device)
            if state is not None:
                state["active"] = False

    def limits():
        from comfy_aimdo import model_vbar
        reset = getattr(model_vbar, "vbars_reset_watermark_limits", None)
        if callable(reset):
            reset()

    def ephemeral():
        clean = getattr(mm, "cleanup_ephemeral_models", None)
        if callable(clean):
            clean()

    # one that fails is said and passed over: the run is slower, not wrong
    for name, step in (("memory graph", prefetch), ("transfer buffers", buffers),
                       ("RAM copies", pins), ("card limits", limits),
                       ("short-lived models", ephemeral)):
        try:
            step()
        except ImportError:
            continue
        except Exception as e:
            _LOG.warning("[H3 MC] Cleaning up between steps: %s failed (%r).",
                         name, e)
    _LOG.info("[H3 MC] cleaned up%s. Before: %s. After: %s",
              " before " + why if why else "", before, memory_text())
    return True


def aimdo_text():
    """How much Dynamic VRAM (comfy-aimdo) still counts on the graphics
    card, for the clean-up line, or "" when it is not running. Near 0 after
    a clean clear; a few GB means something still holds card memory."""
    try:
        from comfy_aimdo import control
        if getattr(control, "lib", None) is None or not getattr(control, "devctxs", None):
            return ""
        return "Dynamic VRAM still holds %.1f GB" % (
            control.get_total_vram_usage() / GB)
    except Exception:
        return ""


def free_all(why=""):
    """Unload every model, from the graphics card and from RAM, before a
    step that needs the whole machine: the decode and 48 fps. Keeping RAM
    copies left too little RAM and VRAM there, and those steps ran many
    times slower; loading the models again for the next clip costs
    seconds. Logs memory before and after, and what each clean-up did.

    Inside one node ComfyUI's model compiler keeps the memory graph of the
    last pass on the card (_release_compiler_graph lets it go), and Dynamic
    VRAM keeps cast buffers on the card and pinned copies in RAM;
    reset_cast_buffers and free_pins give those back. Each ComfyUI function
    is looked up first and skipped when missing."""
    import gc
    import comfy.model_management as mm
    before = memory_text()
    orphans = _orphans()
    mm.unload_all_models()
    did = ["models unloaded"]
    graph = _release_compiler_graph(mm)
    if graph:
        did.append(graph)
    if orphans:
        did.append("%d stuck model entries (%s)" % (len(orphans),
                                                     ", ".join(orphans)))
    reset = getattr(mm, "reset_cast_buffers", None)
    if not callable(reset):
        did.append("no reset_cast_buffers in this ComfyUI")
    else:
        try:
            reset()
            did.append("cast buffers reset")
        except Exception as e:
            did.append("reset_cast_buffers failed (%s)" % e)
    pins = getattr(mm, "free_pins", None)
    if not callable(pins):
        did.append("no free_pins in this ComfyUI")
    else:
        try:
            freed = pins(FREE_ALL, evict_active=True)
            did.append("pinned RAM freed%s" % (
                " (%.1f GB)" % (freed / GB)
                if isinstance(freed, (int, float)) else ""))
        except Exception as e:
            did.append("free_pins failed (%s)" % e)
    gc.collect()
    mm.soft_empty_cache()
    aimdo = aimdo_text()
    if aimdo:
        did.append(aimdo)
    _measure_room()
    _LOG.info("[H3 MC] memory cleared%s: %s. Before: %s. After: %s",
              " for " + why if why else "", ", ".join(did), before,
              memory_text())


# The memory class Nexus plans for (nexus_registry.MEMORY_CLASSES), set by
# Nexus for its own upscale run and back to None after; None reads the card.
CLASSES = ("8", "16", "24", "32")
_CLASS = [None]
# classes that keep model copies in RAM between steps: their cards leave
# the decode and the frame model room without a full clear
KEEP_RAM_CLASSES = ("24", "32")


# The graphics card memory free for the decode and 48 fps on this machine,
# in GB, measured right after the last clean-up. What other programs and
# the screen take differs a lot from machine to machine (a CPU without its
# own graphics puts the desktop on this card), so it is measured, not
# guessed from the card's size.
_ROOM = [None]


def _measure_room():
    """Note the room just after a clean-up: free on the card plus what
    PyTorch has set aside and can hand straight back."""
    try:
        import torch
        if not torch.cuda.is_available():
            return
        free, _ = torch.cuda.mem_get_info()
        _ROOM[0] = (free + torch.cuda.memory_reserved()) / GB
    except Exception:
        pass


def room():
    """{"gb", "measured", "total"} for the panel, or None without CUDA.
    measured: from the last clean-up this session. Before one: an estimate
    from now, counting what ComfyUI itself holds as room (free, PyTorch's
    reserve, and what Dynamic VRAM holds), since the clean-up gives it back
    and leaves everything else (other programs, the desktop) where it is."""
    try:
        import torch
        if not torch.cuda.is_available():
            return None
        free, total = torch.cuda.mem_get_info()
    except Exception:
        return None
    if _ROOM[0] is not None:
        return {"gb": round(_ROOM[0], 2), "measured": True,
                "total": round(total / GB, 2)}
    held = torch.cuda.memory_reserved()
    try:
        from comfy_aimdo import control
        if getattr(control, "lib", None) is not None \
                and getattr(control, "devctxs", None):
            held += int(control.get_total_vram_usage())
    except Exception:
        pass
    return {"gb": round(min(total, free + held) / GB, 2), "measured": False,
            "total": round(total / GB, 2)}


def detected_class():
    """"8", "16", "24" or "32" for this graphics card; "8" without CUDA."""
    try:
        import torch
        if not torch.cuda.is_available():
            return "8"
        total = torch.cuda.get_device_properties(0).total_memory / GB
    except Exception:
        return "8"
    if total <= 10:
        return "8"
    if total <= 18:
        return "16"
    if total <= 26:
        return "24"
    return "32"


def set_memory_class(value):
    """Plan for this class ("auto" or None: read the card)."""
    _CLASS[0] = value if value in CLASSES else None


def memory_class():
    return _CLASS[0] or detected_class()


def keeps_ram(value=None):
    """Whether this memory class (None: the one in use) keeps model copies
    in RAM between steps."""
    if value is None:
        return memory_class() in KEEP_RAM_CLASSES
    return (value if value in CLASSES else detected_class()) in KEEP_RAM_CLASSES


def clear_for(why):
    """Before the decode and 48 fps. 8 and 16: everything out of VRAM and
    RAM (free_all). 24 and 32: the graphics card only, RAM copies kept, so
    the next step loads from RAM."""
    cls = memory_class()
    if cls not in KEEP_RAM_CLASSES:
        free_all(why)
        return
    import comfy.model_management as mm
    before = memory_text()
    free_vram_keep_ram()
    did = ["graphics card only, RAM copies kept"]
    graph = _release_compiler_graph(mm)
    if graph:
        did.append(graph)
    mm.soft_empty_cache()
    aimdo = aimdo_text()
    if aimdo:
        did.append(aimdo)
    _measure_room()
    _LOG.info("[H3 MC] memory cleared for %s (%s GB class): %s. Before: %s. "
              "After: %s", why, cls, ", ".join(did), before, memory_text())
