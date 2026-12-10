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

Every ComfyUI function used here is looked up first. On a ComfyUI without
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


def unload_keep_ram(model):
    """After a refine: this model (and its clones) off the graphics card. A
    Dynamic VRAM model keeps its RAM copy; any other is unloaded with its
    clones, as unload_model_and_clones() did, and other models stay."""
    import comfy.model_management as mm
    loaded = getattr(mm, "current_loaded_models", None)
    is_clone = getattr(model, "is_clone", None)
    if loaded is not None and callable(is_clone):
        mine = []
        for lm in list(loaded):
            m = getattr(lm, "model", None)
            if m is None:
                continue
            try:
                same = m is model or bool(model.is_clone(m))
            except Exception:
                same = False
            if same:
                mine.append(m)
        if mine and all(_dynamic(m) for m in mine) \
                and all(_vram_only(m) for m in mine):
            mm.soft_empty_cache()
            return
    mm.unload_model_and_clones(model, unload_additional_models=False)
    mm.soft_empty_cache()
