"""HTTP routes for the Nexus panel, all under /h3_motion_context/nexus/.

  GET  models          file lists for every picker, the H3 spec, and what
                       is loaded right now
  GET  patch_schema    the editable inputs of one optional patch node or
                       Nexus plugin, read from the installed node so the
                       controls always match
  GET  sigmas          a scheduler's sigmas, to start a custom list from
  GET  presets         saved presets
  POST presets/save    save the panel's setup under a name
  POST presets/rename
  POST presets/delete
  POST presets/reorder
  GET  prefs           look, your own looks, text size and column widths,
                       shared by every Nexus node
  POST prefs
  POST unload          drop the loaded model set to free memory (not
                       while a render runs)
  GET  lora_hash       SHA256 of one LoRA file, for the CivitAI button
  GET  chain           which clips a chain folder holds, their lengths and
                       where each sits on its audio track, and its saved
                       voices
  GET  voices/wave     the waveform of a video in the output folder, for the
                       Save voice window
  POST voices/save     keep a piece of it as one of the chain's voices
  POST voices/edit     rename a voice, or switch it on or off
  POST voices/delete
  GET  has_sound       whether a reference video has sound of its own
  GET  song            an audio track's length, waveform and a copy the
                       browser can jump around in exactly
  GET  thumb           a small copy of a picture in the input or output
                       folder, or of a video's first frame, for the panels
  GET  files           pictures, videos or sounds in the input or output
                       folder, for the panel's file menu
  POST files/bring     copy a file from output into input/from_output
  GET  llm             LLM model files, where llama-server is, what is
                       running, and the system prompt library
  POST llm/stop        stop the LLM Nexus runs
  GET  llm/now         what Enhance or Describe is doing
  POST llm/cancel      stop that Enhance or Describe
  GET  lyrics/model    whether the model that times lyrics is there
  POST lyrics/download get it from Hugging Face in the background
  POST lyrics/convert  an .lrc into what the box holds
  POST lyrics/save     the lyrics as an .lrc in the chain's folder
  POST lyrics/time     when each line and word of the track is sung
  POST enhance         write the enhanced prompt
  POST caption         describe one picture, or a video's first frame
  GET  prompts/text    one system prompt's text
  POST prompts/save    save a system prompt of your own
  POST prompts/delete

Every POST goes through csrf_guard, like the pack's other routes. Files
live in ComfyUI's user folder under h3_motion_context/nexus.

The enhancer and captions refuse while a render runs, and one LLM request
runs at a time.

Nothing here talks to the internet. The CivitAI button asks this server
only for the LoRA's hash, a local read of a file in the loras folder; the
browser then asks CivitAI itself, the same as opening the site in a tab.
"""

import hashlib
import json
import logging
import os
import re

from . import nexus_presets as store
from . import nexus_registry as reg
from .safe_paths import tidy

log = logging.getLogger("h3_motion_context")

PREFIX = "/h3_motion_context/nexus"

# Hidden plumbing and the wired inputs the chain fills itself. Everything else
# a patch node declares is a value the panel can show.
_SCHEMA_SKIP = {"model", "clip", "vae", "conditioning", "latent", "image",
                "audio", "prompt", "extra_pnginfo", "unique_id",
                "dynprompt", "node_id", "enabled"}


def user_dir():
    import folder_paths
    base = getattr(folder_paths, "get_user_directory", None)
    root = base() if callable(base) else os.path.join(
        folder_paths.base_path, "user")
    return os.path.join(root, "h3_motion_context", "nexus")


def _list(*names):
    import folder_paths
    out, seen = [], set()
    for name in names:
        try:
            files = folder_paths.get_filename_list(name)
        except Exception:
            continue
        for f in files:
            if f not in seen:
                seen.add(f)
                out.append(f)
    return sorted(out)


def model_lists():
    unet = _list("unet", "diffusion_models", "unet_gguf")
    te = _list("text_encoders", "clip", "clip_gguf")
    return {
        "diffusion": [f for f in unet if not f.lower().endswith(".gguf")],
        "gguf": [f for f in unet if f.lower().endswith(".gguf")],
        "clip": te,
        "vae": _list("vae"),
        "loras": _list("loras"),
        "upscale_models": [f for f in _list("latent_upscale_models")
                           if f.lower().endswith((".safetensors", ".sft"))],
        "smooth_models": smooth_models(),
    }


def smooth_models():
    """Frame models, Chain Upscale's default first."""
    try:
        from . import frame_smooth
        return [m for m in frame_smooth.model_list()
                if m != frame_smooth.NO_MODELS]
    except Exception:
        return []


def _vram_room():
    """Graphics card memory free for the 48 fps step (vram.room), or None."""
    try:
        from .vram import room
        return room()
    except Exception:
        return None


def gpu_codecs():
    """The Video codecs NVENC encodes here (checked once a session)."""
    try:
        from .video_out import gpu_encoders
        have = gpu_encoders()
    except Exception:
        return []
    return [c for c, name in reg.UP_GPU.items() if name in have]


def widget_spec(name, decl):
    """One INPUT_TYPES entry as a control the panel can draw, or None for a
    wired input (a MODEL input has no sensible control)."""
    try:
        kind = decl[0]
        opts = decl[1] if len(decl) > 1 and isinstance(decl[1], dict) else {}
    except Exception:
        return None
    out = {"name": name, "label": name.replace("_", " "),
           "tooltip": opts.get("tooltip", "")}
    if isinstance(kind, (list, tuple)):
        if not kind:
            return None
        out.update(type="combo", options=list(kind),
                   default=opts.get("default", kind[0]))
        return out
    k = str(kind).upper()
    if k == "COMBO":
        # Newer nodes (ComfyUI's own v3 nodes among them) declare a list as
        # ("COMBO", {"options": [...]}) rather than as the list itself.
        options = list(opts.get("options") or [])
        if not options:
            return None
        out.update(type="combo", options=options,
                   default=opts.get("default", options[0]))
        return out
    if k == "BOOLEAN":
        out.update(type="boolean", default=bool(opts.get("default", False)))
    elif k == "INT":
        out.update(type="int", default=opts.get("default", 0),
                   min=opts.get("min"), max=opts.get("max"),
                   step=opts.get("step", 1))
    elif k == "FLOAT":
        out.update(type="float", default=opts.get("default", 0.0),
                   min=opts.get("min"), max=opts.get("max"),
                   step=opts.get("step", 0.01))
    elif k == "STRING":
        out.update(type="string", default=opts.get("default", ""))
    else:
        return None
    return out


def patch_schema(node):
    """Editable inputs of a patch node. Only nodes the registry names are
    read, so this cannot be used to look into any node in the install.
    The registry's defaults win over the node's own, and a list setting is
    cut down to the choices the registry allows."""
    from . import nexus_plugins
    plugin = nexus_plugins.get(node)
    if plugin is not None:
        return plugin_schema(plugin)
    if node not in reg.patch_nodes():
        raise ValueError("'%s' is not one of Nexus's patch nodes." % node)
    import nodes as _n
    cls = _n.NODE_CLASS_MAPPINGS.get(node)
    if cls is None:
        return {"node": node, "installed": False, "params": []}
    try:
        spec = cls.INPUT_TYPES()
    except Exception as e:
        return {"node": node, "installed": True, "params": [],
                "error": "Could not read its settings: %s" % e}
    entry = next(p for p in reg.MODEL_PATCHES if p["node"] == node)
    defaults = entry.get("params") or {}
    allowed = entry.get("allowed") or {}
    params = []
    for section in ("required", "optional"):
        for name, decl in (spec.get(section) or {}).items():
            if name in _SCHEMA_SKIP:
                continue
            w = widget_spec(name, decl)
            if not w:
                continue
            if name in allowed and w["type"] == "combo":
                w["options"] = [o for o in w["options"] if o in allowed[name]]
                if not w["options"]:
                    continue
            if name in defaults and (w["type"] != "combo"
                                     or defaults[name] in w["options"]):
                w["default"] = defaults[name]
            elif w["type"] == "combo" and w["default"] not in w["options"]:
                w["default"] = w["options"][0]
            w["optional"] = section == "optional"
            params.append(w)
    return {"node": node, "installed": True, "params": params}


def plugin_schema(plugin):
    """A Nexus plugin's settings, read from the installed node, for its
    panel section. Its model and latent inputs are Nexus's to fill, and its
    always-on switches get no control."""
    node = plugin["node"]
    import nodes as _n
    cls = _n.NODE_CLASS_MAPPINGS.get(node)
    if cls is None:
        return {"node": node, "installed": False, "params": []}
    if plugin["problem"]:
        log.warning("[Nexus] %s", plugin["problem"])
        return {"node": node, "installed": True, "params": [],
                "error": plugin["problem"]}
    try:
        spec = cls.INPUT_TYPES()
    except Exception as e:
        return {"node": node, "installed": True, "params": [],
                "error": "Could not read its settings: %s" % e}
    params = []
    for section in ("required", "optional"):
        for name, decl in (spec.get(section) or {}).items():
            if name in _SCHEMA_SKIP or name in plugin["always_on"]:
                continue
            w = widget_spec(name, decl)
            if not w:
                continue
            if w["type"] == "combo" and w["options"] \
                    and w["default"] not in w["options"]:
                w["default"] = w["options"][0]
            w["optional"] = section == "optional"
            params.append(w)
    return {"node": node, "installed": True, "params": params}


def plugins():
    """The installed Nexus plugins, for the panel's sections."""
    try:
        from .nexus_plugins import find
        return [{k: p[k] for k in ("node", "name", "icon", "order",
                                   "always_on", "lock_when", "touches",
                                   "problem")} for p in find()]
    except Exception as e:
        log.warning("[Nexus] Could not look for plugins: %s", e)
        return []


HASH_FILE = "lora_hashes.json"
_HASHES = {}


def lora_sha256(name, folder=None):
    """SHA256 of a LoRA in ComfyUI's loras folders, or None if there is no
    such file. Read in 1 MB pieces, and remembered against the file's size
    and change time (in memory and in the user folder), because a LoRA is
    hundreds of MB and the button is easy to press twice."""
    import folder_paths
    path = folder_paths.get_full_path("loras", name or "")
    if not path or not os.path.isfile(path):
        return None
    # Only files inside a loras folder, whatever the name says ("../").
    # The path is tidied, not resolved, so a LoRA in a junction or linked
    # subfolder of the loras folder still counts as inside it.
    real = os.path.abspath(path)
    roots = [os.path.abspath(d) for d in folder_paths.get_folder_paths("loras")]
    if not any(real.startswith(r + os.sep) for r in roots):
        return None
    st = os.stat(path)
    stamp = [st.st_size, int(st.st_mtime)]
    if not _HASHES and folder:
        try:
            with open(os.path.join(folder, HASH_FILE), encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                _HASHES.update(saved)
        except Exception:
            pass
    hit = _HASHES.get(path)
    if isinstance(hit, dict) and hit.get("stamp") == stamp:
        return hit.get("sha256")
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    digest = h.hexdigest()
    _HASHES[path] = {"stamp": stamp, "sha256": digest}
    if folder:
        try:
            store._write(os.path.join(folder, HASH_FILE), _HASHES)
        except OSError:
            pass
    return digest


_CLIP_FILE = None


def chain_clips(chain):
    """Clip numbers saved in a chain folder under output, sorted: any
    *_00003.safetensors, the way Load Latent finds them. Run-numbered saves
    (a trailing underscore) are not clips. [] when there is no folder."""
    import re
    import folder_paths
    from .nexus_pipeline import clean_chain
    global _CLIP_FILE
    if _CLIP_FILE is None:
        _CLIP_FILE = re.compile(r"^.+_(\d{5})\.safetensors$")
    from . import nexus_registry as reg
    folder = os.path.join(folder_paths.get_output_directory(),
                          *reg.chain_rel(clean_chain(chain)).split("/"))
    if not os.path.isdir(folder):
        return []
    found = []
    for name in os.listdir(folder):
        m = _CLIP_FILE.match(name)
        if m and int(m.group(1)) > 0:
            found.append(int(m.group(1)))
    return sorted(set(found))


def chain_rows(chain):
    """nexus_song.report for the panel; [] when the chain cannot be read,
    which the clip list beside it shows anyway."""
    try:
        from .nexus_song import report
        return report(chain)
    except Exception as e:
        log.warning("[Nexus] Could not read the clips of %s: %r", chain, e)
        return []


def free_memory(rendering):
    """Drop the loaded model set and the cached prompts to give memory
    back. Refused while a render runs, because it is using them: returns
    None then, otherwise what is loaded afterwards."""
    if rendering:
        return None
    from .nexus_models import CACHE
    from .nexus_pipeline import clear_cond, clear_stages
    CACHE.clear()
    clear_cond()
    clear_stages()
    try:
        import comfy.model_management as mm
        mm.soft_empty_cache()
    except Exception:
        pass
    return CACHE.status()


def register_nexus_routes():
    try:
        from aiohttp import web
        from server import PromptServer
    except ImportError:
        return
    server = getattr(PromptServer, "instance", None)
    if server is None or getattr(register_nexus_routes, "_done", False):
        return

    from .csrf_guard import require_same_origin
    from .nexus_bridge import has_node
    from .nexus_models import CACHE, offered
    from . import nexus_refs as refs
    from . import nexus_import
    from .nexus_pipeline import settings as pipeline_settings

    routes = server.routes

    async def _body(request):
        try:
            data = await request.json()
        except Exception:
            data = None
        return data if isinstance(data, dict) else None

    def _bad(msg, status=400):
        return web.json_response({"error": tidy(msg)}, status=status)

    @routes.get(PREFIX + "/models")
    async def _models(request):
        try:
            lists = model_lists()
        except Exception as e:
            log.warning("[Nexus] Could not list model folders: %r", e)
            lists = {"diffusion": [], "gguf": [], "clip": [], "vae": [],
                     "loras": [], "upscale_models": [], "smooth_models": []}
        import asyncio
        gpu = await asyncio.get_running_loop().run_in_executor(
            None, gpu_codecs)
        from .nexus_preview import decoder_file
        spec = reg.client_spec()
        offered(spec["model_patches"])
        return web.json_response({
            **lists,
            "gpu_codecs": gpu,
            "vram_room": _vram_room(),
            "spec": spec,
            "installed": {p["node"]: has_node(p["node"])
                          for p in reg.MODEL_PATCHES},
            "plugins": plugins(),
            "taeh3": decoder_file() is not None,
            "gguf_ready": has_node("UnetLoaderGGUF"),
            "refmods": refs.refmod_names(),
            "refmods_ready": refs.refmods_installed(),
            "status": CACHE.status(),
        })

    @routes.get(PREFIX + "/tile_plan")
    async def _tile_plan(request):
        from .nexus_pipeline import refine_plan
        q = request.rel_url.query
        try:
            st = json.loads(q.get("st") or "{}")
            got = refine_plan(q.get("w"), q.get("h"), q.get("frames"), st)
        except Exception as e:
            got = {"error": tidy(e)}
        return web.json_response(got)

    @routes.get(PREFIX + "/vram_room")
    async def _room(request):
        return web.json_response({"vram_room": _vram_room()})

    @routes.get(PREFIX + "/patch_schema")
    async def _schema(request):
        node = (request.rel_url.query.get("node") or "").strip()
        try:
            return web.json_response(patch_schema(node))
        except ValueError as e:
            return _bad(str(e))

    @routes.get(PREFIX + "/sigmas")
    async def _sigmas(request):
        q = request.rel_url.query
        name = q.get("scheduler") or ""
        problem = reg.sampling_problem(None, name)
        if problem:
            return _bad(problem)
        try:
            from .nexus_models import schedule
            steps = min(reg.SIGMA_STEPS_MAX, max(1, int(q.get("steps") or 0)))
            shift = min(100.0, max(0.01, float(q.get("shift") or 12)))
            return web.json_response({"sigmas": schedule(name, steps, shift)})
        except Exception as e:
            log.exception("[Nexus] reading the scheduler's sigmas failed")
            return _bad("Could not read the scheduler's sigmas: %s" % e)

    @routes.get(PREFIX + "/presets")
    async def _presets(request):
        return web.json_response(store.list_presets(user_dir()))

    @routes.post(PREFIX + "/presets/save")
    @require_same_origin
    async def _save(request):
        data = await _body(request)
        if data is None:
            return _bad("Bad request body.")
        try:
            entry = store.save_preset(user_dir(), data.get("name"),
                                      data.get("config") or {})
        except OSError as e:
            return _bad("Could not save the preset: %s" % e, 500)
        return web.json_response({"ok": True, "preset": entry})

    @routes.post(PREFIX + "/presets/rename")
    @require_same_origin
    async def _rename(request):
        data = await _body(request)
        if data is None:
            return _bad("Bad request body.")
        try:
            entry = store.rename_preset(user_dir(), data.get("id"),
                                        data.get("name"))
        except KeyError as e:
            return _bad(str(e.args[0]), 404)
        except ValueError as e:
            return _bad(str(e))
        return web.json_response({"ok": True, "preset": entry})

    @routes.post(PREFIX + "/presets/delete")
    @require_same_origin
    async def _delete(request):
        data = await _body(request)
        if data is None:
            return _bad("Bad request body.")
        n = store.delete_preset(user_dir(), data.get("id"))
        return web.json_response({"ok": True, "removed": n})

    @routes.post(PREFIX + "/presets/reorder")
    @require_same_origin
    async def _reorder(request):
        data = await _body(request)
        if data is None:
            return _bad("Bad request body.")
        ids = store.reorder_presets(user_dir(), data.get("ids") or [])
        return web.json_response({"ok": True, "ids": ids})

    @routes.get(PREFIX + "/prefs")
    async def _get_prefs(request):
        return web.json_response(store.load_prefs(user_dir()))

    @routes.post(PREFIX + "/prefs")
    @require_same_origin
    async def _set_prefs(request):
        data = await _body(request)
        if data is None:
            return _bad("Bad request body.")
        try:
            prefs = store.save_prefs(user_dir(), data)
        except ValueError as e:         # an API key that can't be one
            return _bad(str(e))
        except OSError as e:
            return _bad("Could not save: %s" % e, 500)
        return web.json_response(prefs)

    @routes.get(PREFIX + "/lora_hash")
    async def _lora_hash(request):
        import asyncio
        name = (request.rel_url.query.get("name") or "").strip()
        if not name:
            return _bad("Missing name.")
        loop = asyncio.get_running_loop()
        try:
            digest = await loop.run_in_executor(None, lora_sha256, name,
                                                user_dir())
        except OSError as e:
            return _bad("Could not read the file: %s" % e, 500)
        if not digest:
            return _bad("LoRA not found: %s" % name, 404)
        return web.json_response({"name": name, "sha256": digest})

    @routes.get(PREFIX + "/chain")
    async def _chain(request):
        from .nexus_pipeline import clean_chain
        from . import nexus_voices
        name = clean_chain(request.rel_url.query.get("name"))
        clips = chain_clips(name)
        return web.json_response({"chain": name, "clips": clips,
                                  "next": (clips[-1] + 1) if clips else 1,
                                  "voices": await _off(nexus_voices.shown, name),
                                  "rows": await _off(chain_rows, name)})

    @routes.get(PREFIX + "/has_sound")
    async def _has_sound(request):
        name = str(request.rel_url.query.get("name") or "")
        return web.json_response({"name": name, "sound": await _off(refs.has_sound, name)})

    @routes.get(PREFIX + "/voices/wave")
    async def _voice_wave(request):
        from . import nexus_voices
        q = request.rel_url.query
        return await _guard(nexus_voices.wave, str(q.get("subfolder") or ""),
                            str(q.get("filename") or ""))

    @routes.post(PREFIX + "/voices/save")
    @require_same_origin
    async def _voice_save(request):
        from . import nexus_voices
        d = await _body(request)
        if d is None:
            return _bad("Bad request.")
        return await _guard(nexus_voices.save, d.get("chain"), d.get("name"),
                            str(d.get("subfolder") or ""), str(d.get("filename") or ""),
                            d.get("at"), d.get("end"), d.get("from"))

    @routes.post(PREFIX + "/voices/edit")
    @require_same_origin
    async def _voice_edit(request):
        from . import nexus_voices
        d = await _body(request)
        if d is None:
            return _bad("Bad request.")
        return await _guard(nexus_voices.edit, d.get("chain"), d.get("id"),
                            d.get("name"), d.get("on"))

    @routes.post(PREFIX + "/voices/delete")
    @require_same_origin
    async def _voice_delete(request):
        from . import nexus_voices
        d = await _body(request)
        if d is None:
            return _bad("Bad request.")
        return await _guard(nexus_voices.delete, d.get("chain"), d.get("id"))

    @routes.get(PREFIX + "/song")
    async def _song(request):
        from . import nexus_song
        return await _guard(nexus_song.info,
                            (request.rel_url.query.get("name") or "").strip())

    # ---- takes and the viewers (nexus_view.py) ----
    import asyncio
    from . import nexus_view as view

    async def _off(work, *args):
        # file copies, probes and encodes run beside the server, so the page
        # never stalls on them
        return await asyncio.get_running_loop().run_in_executor(
            None, work, *args)

    def _int(v, default=0):
        try:
            return int(v)
        except (TypeError, ValueError, OverflowError):
            return default

    async def _guard(work, *args):
        try:
            return web.json_response(await _off(work, *args))
        except FileNotFoundError as e:
            return _bad(str(e), 404)
        except (OSError, ValueError) as e:
            return _bad(str(e))
        except ImportError:
            return _bad("PyAV is not installed.", 500)

    @routes.get(PREFIX + "/takes")
    async def _takes(request):
        q = request.rel_url.query
        return await _guard(view.list_takes, q.get("chain"),
                            max(1, _int(q.get("clip"), 1)),
                            str(q.get("out") or ""))

    @routes.post(PREFIX + "/takes/pick")
    @require_same_origin
    async def _takes_pick(request):
        d = await _body(request)
        if d is None:
            return _bad("Bad request.")
        from . import nexus_story
        chain, clip = d.get("chain"), max(1, _int(d.get("clip"), 1))
        if nexus_story.writing(chain):
            return _bad("Story is writing a clip of this chain. Pick the take when it's done.", 409)

        def work():
            got = view.pick_take(chain, clip, _int(d.get("take")), str(d.get("out") or ""))
            nexus_story.follow_take(chain, clip)
            return got
        return await _guard(work)

    @routes.post(PREFIX + "/takes/delete")
    @require_same_origin
    async def _takes_delete(request):
        d = await _body(request)
        if d is None:
            return _bad("Bad request.")
        return await _guard(view.delete_take, d.get("chain"),
                            max(1, _int(d.get("clip"), 1)),
                            _int(d.get("take")))

    @routes.post(PREFIX + "/chain/clear")
    @require_same_origin
    async def _chain_clear(request):
        d = await _body(request)
        if not d or not isinstance(d.get("chain"), str):
            return _bad("Confirm the chain folder before clearing it.")
        if _rendering():
            return _bad("Wait for the render to finish before clearing a chain.", 409)
        from . import nexus_story
        return await _guard(nexus_story.clear_chain, d["chain"])

    @routes.post(PREFIX + "/upscales/clear")
    @require_same_origin
    async def _upscales_clear(request):
        """Clear upscales. Without "sure" it only says how much there is."""
        d = await _body(request)
        if not d or not isinstance(d.get("chain"), str):
            return _bad("Confirm the chain folder before clearing it.")
        out = d.get("out") if isinstance(d.get("out"), str) else ""
        if d.get("sure") is not True:
            return await _guard(view.upscales_size, d["chain"], out)
        if _rendering():
            return _bad("Wait for the run to finish before clearing upscales.", 409)
        return await _guard(view.clear_upscales, d["chain"], out)

    @routes.post(PREFIX + "/takes/clear")
    @require_same_origin
    async def _takes_clear(request):
        d = await _body(request)
        if d is None:
            return _bad("Bad request.")
        return await _guard(view.clear_takes, d.get("chain"))

    @routes.get(PREFIX + "/view/list")
    async def _view_list(request):
        return await _guard(view.list_output_videos)

    def _file(d):
        path = view.output_file((d or {}).get("subfolder"),
                                (d or {}).get("filename"))
        if not path:
            raise FileNotFoundError("Not in the output folder any more: %s"
                                    % (d or {}).get("filename"))
        return path

    @routes.post(PREFIX + "/view/probe")
    @require_same_origin
    async def _view_probe(request):
        d = await _body(request)
        return await _guard(lambda: view.probe(_file(d)))

    @routes.post(PREFIX + "/view/save")
    @require_same_origin
    async def _view_save(request):
        d = await _body(request) or {}
        return await _guard(view.save_copies, d.get("videos") or [])

    def _answer(info):
        sub, name = view.where(info.pop("path"))
        info.update(filename=name, subfolder=sub, type="output",
                    path=("%s/%s" % (sub, name)) if sub else name)
        return info

    @routes.post(PREFIX + "/view/clip")
    @require_same_origin
    async def _view_clip(request):
        d = await _body(request) or {}

        def work():
            try:
                start, end = float(d.get("start_s")), float(d.get("end_s"))
            except (TypeError, ValueError):
                raise ValueError("Mark clip in and clip out first.")
            return _answer(view.cut_video(_file(d), start, end,
                                          d.get("gpu") is not False))
        return await _guard(work)

    @routes.post(PREFIX + "/view/movie")
    @require_same_origin
    async def _view_movie(request):
        d = await _body(request) or {}

        def work():
            paths = [_file(e) for e in (d.get("entries") or [])]
            return _answer(view.create_movie(
                paths, bool(d.get("use_audio", True)),
                d.get("gpu") is not False))
        return await _guard(work)

    @routes.post(PREFIX + "/view/chain_movie")
    @require_same_origin
    async def _view_chain_movie(request):
        d = await _body(request) or {}
        return await _guard(lambda: _answer(view.chain_movie(
            d.get("chain"), bool(d.get("use_audio", True)),
            d.get("gpu") is not False)))

    @routes.post(PREFIX + "/view/proxy")
    @require_same_origin
    async def _view_proxy(request):
        d = await _body(request) or {}
        return await _guard(lambda: view.preview_copy(
            _file(d), d.get("gpu") is not False))

    @routes.get(PREFIX + "/view/frame")
    async def _view_frame(request):
        # read only, like /view. `filename` only names the dropped image;
        # the video is `video` + `subfolder`.
        q = request.rel_url.query
        try:
            path = _file({"filename": q.get("video"),
                          "subfolder": q.get("subfolder")})
            body = await _off(view.frame_png, path, max(0, _int(q.get("frame"))))
        except FileNotFoundError as e:
            return _bad(str(e), 404)
        except (OSError, ValueError, ImportError) as e:
            return _bad(str(e))
        return web.Response(body=body, content_type="image/png",
                            headers={"Cache-Control": "no-store"})

    @routes.get(PREFIX + "/thumb")
    async def _thumb(request):
        # read only, input and output folders only
        import folder_paths
        from . import nexus_files, thumbs
        q = request.rel_url.query
        try:
            path = nexus_files.find(q.get("from") or "input", q.get("name"))
            if not path:
                return _bad("That file is not there.", 404)
            tag = '"%s"' % thumbs.key(path)
            # no-cache: the browser keeps it, and asks if it is still right
            headers = {"Cache-Control": "no-cache", "ETag": tag}
            if request.headers.get("If-None-Match") == tag:
                return web.Response(status=304, headers=headers)
            data = await _off(thumbs.get, path, folder_paths.get_temp_directory())
        except (OSError, ValueError) as e:
            return _bad(str(e))
        return web.Response(body=data, content_type=thumbs.kind(data),
                            headers=headers)

    @routes.get(PREFIX + "/files")
    async def _files(request):
        from . import nexus_files
        q = request.rel_url.query
        return await _guard(nexus_files.listing, q.get("from"), q.get("kind"))

    @routes.post(PREFIX + "/files/bring")
    @require_same_origin
    async def _files_bring(request):
        from . import nexus_files
        d = await _body(request)
        return await _guard(lambda: {"name": nexus_files.bring((d or {}).get("name"))})

    # ---- the enhancer, captions and system prompts (nexus_enhance.py) ----
    from . import nexus_enhance as enh
    from . import nexus_llm as llm
    from . import nexus_lyrics as lyrics
    from . import nexus_story
    llm.shutdown_at_exit()

    def _rendering():
        try:
            running, _pending = server.prompt_queue.get_current_queue()
            return bool(running)
        except Exception:
            return False

    @routes.get(PREFIX + "/llm")
    async def _llm(request):
        # Where llama-server is comes from this computer's prefs, never
        # from the request.
        cfg = llm.config(store.load_prefs(user_dir()).get("llm"))
        files = await _off(llm.list_gguf)
        server = await _off(llm.server_status, cfg["exe"])
        return web.json_response({
            **files, "exe": tidy(server["exe"]) if server["exe"] else None,
            "exe_problem": server["problem"], "flags_ok": llm.flags_allowed(),
            "running": llm.running_shown(),
            "prompts": enh.library(user_dir()),
            "kind_labels": enh.KIND_LABELS, "built_in": enh.BUILT_IN})

    @routes.post(PREFIX + "/llm/models")
    @require_same_origin
    async def _llm_models(request):
        # which service, and its key, come from this computer's prefs, never
        # from the request
        cfg = llm.config(store.load_llm(user_dir()))
        try:
            return web.json_response({"service": cfg["service"], "url": cfg["url"],
                                      "models": await _off(llm.service_models, cfg)})
        except RuntimeError as e:
            return _bad(str(e))

    @routes.post(PREFIX + "/llm/stop")
    @require_same_origin
    async def _llm_stop(request):
        await _off(llm.stop)
        return web.json_response({"ok": True, "running": None})

    @routes.get(PREFIX + "/llm/now")
    async def _llm_now(request):
        watch = llm.NOW["watch"]
        return web.json_response({"now": llm.progress(*watch.news) if watch else ""})

    @routes.post(PREFIX + "/llm/cancel")
    @require_same_origin
    async def _llm_cancel(request):
        watch = llm.NOW["watch"]
        if watch:
            log.info("[Nexus] Stop was pressed.")
            watch.gone.set()
        return web.json_response({"ok": True})

    async def _llm_job(what, work, pictures=False):
        """Run work(watch) for the panel, one at a time."""
        if _rendering():
            return _bad("Wait for the render to finish. The LLM would take "
                        "memory the video model is using.", 409)
        if nexus_story.writing():
            return _bad("Story is writing a clip. Wait for it to finish.", 409)
        if not llm.REQUEST.acquire(blocking=False):
            return _bad("The LLM is still busy with the last request.", 409)
        try:
            cfg = enh.llm_config(user_dir())
            return web.json_response(await _off(
                llm.followed, llm.Watch(what), cfg, work, pictures))
        except (RuntimeError, ValueError, OSError) as e:
            return _bad(str(e))
        except ImportError as e:
            return _bad("A package is missing: %s" % e, 500)
        finally:
            llm.REQUEST.release()

    async def _lyrics_job(what, model, work):
        """As _llm_job, for the model that times lyrics."""
        if _rendering():
            return _bad("Wait for the render to finish. It needs the graphics card.", 409)
        if nexus_story.writing():
            return _bad("Story is writing a clip. Wait for it to finish.", 409)
        if not llm.REQUEST.acquire(blocking=False):
            return _bad("The LLM is still busy with the last request.", 409)
        try:
            return web.json_response(await _off(
                llm.followed, llm.Watch(what), {"model": model, "own_server": False}, work))
        except (RuntimeError, ValueError, OSError) as e:
            return _bad(str(e))
        except ImportError as e:
            return _bad("A package is missing: %s" % e, 500)
        finally:
            llm.REQUEST.release()

    @routes.get(PREFIX + "/lyrics/model")
    async def _lyrics_model(request):
        return web.json_response(await _off(lyrics.state))

    @routes.post(PREFIX + "/lyrics/download")
    @require_same_origin
    async def _lyrics_download(request):
        lyrics.start_download()
        return web.json_response(await _off(lyrics.state))

    @routes.post(PREFIX + "/lyrics/convert")
    @require_same_origin
    async def _lyrics_convert(request):
        data = await _body(request)
        if data is None:
            return _bad("Bad request body.")
        text = str(data.get("text") or "")[:200000]
        text, words = lyrics.opened(text)
        return web.json_response({"text": text, "words": words})

    @routes.post(PREFIX + "/lyrics/save")
    @require_same_origin
    async def _lyrics_save(request):
        data = await _body(request)
        if data is None:
            return _bad("Bad request body.")
        words = data.get("words")
        try:
            return web.json_response({"file": await _off(
                lyrics.save, str(data.get("chain") or ""), str(data.get("song") or ""),
                str(data.get("text") or "")[:200000], words if isinstance(words, dict) else None)})
        except (OSError, ValueError) as e:
            return _bad(tidy("Couldn't save the lyrics: %s" % e))

    @routes.post(PREFIX + "/lyrics/time")
    @require_same_origin
    async def _lyrics_time(request):
        data = await _body(request)
        if data is None:
            return _bad("Bad request body.")
        path = refs.input_path(str(data.get("song") or ""))
        if not path:
            return _bad("The audio track is not in the input folder any more.")
        language = str(data.get("language") or "")
        if language and not re.fullmatch("[a-z]{2,3}", language):
            return _bad("Unknown language.")
        text = str(data.get("text") or "")[:200000]
        if not await _off(lyrics.ready):
            return _bad("The model that times lyrics isn't downloaded yet.")

        def work(watch):
            watch.hear("making room")
            llm.stop()
            llm.free_own_server(enh.llm_config(user_dir()))
            llm.free_comfy_memory()
            return lyrics.time_song(path, text, language, watch, bool(data.get("keep")))
        return await _lyrics_job("Timing the lyrics", lyrics.NAME, work)

    @routes.post(PREFIX + "/enhance")
    @require_same_origin
    async def _enhance(request):
        data = await _body(request)
        if data is None:
            return _bad("Bad request body.")
        st = data.get("state") if isinstance(data.get("state"), dict) else {}
        mods = data.get("refmods") if isinstance(data.get("refmods"), list) else []
        return await _llm_job("Writing the prompt", lambda watch: dict(
            enh.enhance(st, user_dir(), mods, watch=watch), running=llm.running_shown()))

    # Upload a clip to the scene bar (nexus_import). The file is uploaded
    # to the input folder first, with ComfyUI's own /upload/image.
    @routes.post(PREFIX + "/import/plan")
    @require_same_origin
    async def _import_plan(request):
        data = await _body(request)
        if data is None:
            return _bad("Bad request body.")
        path = refs.input_path(data.get("name"))
        if not path:
            return _bad("That file is not in the input folder.", 404)
        st = data.get("state") if isinstance(data.get("state"), dict) else {}
        s = pipeline_settings(st)
        # the next clip holds this one's last frames: it has to be long
        # enough to be held
        return await _guard(lambda: dict(
            nexus_import.plan(path, s["frames"], s["hold"]),
            width_to=s["width"], height_to=s["height"], clip=s["clip"],
            chain=s["chain"]))

    @routes.post(PREFIX + "/import/describe")
    @require_same_origin
    async def _import_describe(request):
        data = await _body(request)
        if data is None:
            return _bad("Bad request body.")
        path = refs.input_path(data.get("name"))
        if not path:
            return _bad("That file is not in the input folder.", 404)
        st = data.get("state") if isinstance(data.get("state"), dict) else {}
        try:
            p = nexus_import.plan(path, pipeline_settings(st)["frames"])
        except ValueError as e:
            return _bad(str(e))
        start = nexus_import.clamp_start(data.get("start"), p)
        return await _llm_job(
            "Describing %s" % os.path.basename(path),
            lambda watch: _describe_clip(path, start, p, st, watch),
            pictures=True)

    def _describe_clip(path, start, p, st, watch):
        """Whisper first, while the LLM is idle, then Describe."""
        from . import nexus_whisper as whisper
        lines, note = [], ""
        try:
            wave, rate = nexus_import.sound(path, 0.0, start + p["seconds"])
            lines, note = whisper.transcribe(wave, rate, start, p["seconds"])
        except Exception as e:           # never stops Describe
            note = "No transcript: %s" % e
            log.warning("[Nexus] Whisper failed: %s", e)
        text = enh.describe_clip(
            nexus_import.strip_png(path, start, p["seconds"]), st,
            user_dir(), watch=watch,
            times=nexus_import.strip_times(p["seconds"]),
            transcript=whisper.as_text(lines, note))
        return {"text": text, "transcript": [list(x) for x in lines],
                "transcript_note": note, "running": llm.running_shown()}

    @routes.post(PREFIX + "/caption")
    @require_same_origin
    async def _caption(request):
        data = await _body(request)
        if data is None:
            return _bad("Bad request body.")
        st = data.get("state") if isinstance(data.get("state"), dict) else {}
        path = refs.input_path(data.get("name"))
        if not path:
            return _bad("That file is not in the input folder.", 404)
        role = data.get("role")
        role = role if role in enh.CAPTION_ROLES else None
        return await _llm_job(
            "Describing %s" % os.path.basename(path),
            lambda watch: {"text": enh.caption(path, st, user_dir(), role=role, watch=watch),
                           "running": llm.running_shown()}, pictures=True)

    @routes.get(PREFIX + "/prompts/text")
    async def _prompt_text(request):
        q = request.rel_url.query
        try:
            text = await _off(enh.read_prompt, user_dir(), q.get("kind"),
                              q.get("name") or "")
        except (ValueError, OSError) as e:
            return _bad(str(e))
        return web.json_response({"text": text})

    @routes.post(PREFIX + "/prompts/save")
    @require_same_origin
    async def _prompt_save(request):
        data = await _body(request)
        if data is None:
            return _bad("Bad request body.")
        try:
            name = enh.save_prompt(user_dir(), data.get("kind"),
                                   data.get("name"), data.get("text"),
                                   as_new=data.get("as_new") is True)
        except (ValueError, OSError) as e:
            return _bad(str(e))
        return web.json_response({"ok": True, "name": name,
                                  "prompts": enh.library(user_dir())})

    @routes.post(PREFIX + "/prompts/delete")
    @require_same_origin
    async def _prompt_delete(request):
        data = await _body(request)
        if data is None:
            return _bad("Bad request body.")
        try:
            enh.delete_prompt(user_dir(), data.get("kind"), data.get("name"))
        except (ValueError, OSError) as e:
            return _bad(str(e))
        return web.json_response({"ok": True,
                                  "prompts": enh.library(user_dir())})

    @routes.post(PREFIX + "/unload")
    @require_same_origin
    async def _unload(request):
        status = free_memory(_rendering())
        if status is None:
            return _bad("Wait for the render to finish. It is using the "
                        "models Free memory would drop.", 409)
        return web.json_response({"ok": True, "status": status})

    register_nexus_routes._done = True
