"""Saved presets and look settings for Nexus, as plain JSON files.

Torch-free and ComfyUI-free: every function takes the folder to work in,
so the tests can point it at a temporary one. routes_nexus.py passes
ComfyUI's user folder (user/h3_motion_context/nexus), which updates to the
pack never touch.

  presets.json   [{"id", "name", "timestamp", "config"}, ...] newest first
  prefs.json     {"look": "obsidian", "font_px": 13, "font_px_full": 11,
                  "themes": [...],
                  "widths": {"left": 420, "mid": 420, "right": 360},
                  "widths_full": {...},   full screen keeps its own
                  "llm": {...}}           the enhancer's LLM setup

The LLM setup lives here and only here: which llama-server program to run,
the address of your own server, and the model files. A workflow never
carries it, so opening someone else's workflow cannot make Nexus run a
program or call an address.

Writes go to a temporary file first and then replace the real one, so a
crash halfway through a save cannot leave a half-written file behind.
"""

import json
import os
import tempfile
import time
import uuid
from datetime import datetime

from . import nexus_local as local
from . import nexus_online as online

PRESETS_FILE = "presets.json"
PREFS_FILE = "prefs.json"

LOOKS = ("obsidian", "console", "mint", "cyber")
FONT_MIN, FONT_MAX, FONT_DEFAULT = 11, 28, 13
THEMES_MAX = 24
KEY_FILE = "llm_key.json"
THEME_NAME_MAX = 40
CUSTOM = "custom:"
# Column widths in px: (default, smallest, largest). The two players share
# whatever is left.
WIDTHS = {"left": (420, 240, 640), "mid": (420, 240, 720),
          "right": (360, 240, 560)}
NAME_MAX = 60

# The enhancer's LLM setup, with its defaults.
LLM_DEFAULTS = {"own_server": False, "url": "", "own_model": "", "exe": "", "model": "",
                "caption_model": "", "mmproj": "", "ctx": 8192,
                "gpu_layers": "auto", "free_comfy": True, "thinking": False,
                "temperature": None, "top_p": None, "top_k": None,
                "min_p": None, "presence_penalty": None,
                "repeat_penalty": None, "flags": "", "own_unload": True,
                "max_tokens": None,
                # which kind the user's own server is: basalt, ollama or other (nexus_local.py)
                "own_kind": local.DEFAULT,
                # an online service (nexus_online.py), each with its own model
                "online": False, "service": online.DEFAULT, "service_url": "",
                "online_max_tokens": None,
                **{"model_" + k: "" for k in online.SERVICES}}
# Sampling: (lowest, highest); None = the server's own default.
LLM_NUMBERS = {"temperature": (0.0, 2.0), "top_p": (0.0, 1.0),
               "top_k": (0, 500), "min_p": (0.0, 1.0),
               "presence_penalty": (0.0, 2.0), "repeat_penalty": (0.0, 2.0),
               # the longest answer from your own server; None = automatic
               "max_tokens": (256, 131072),
               # and from an online service
               "online_max_tokens": (256, 131072)}
LLM_TEXT = ("url", "own_model", "exe", "model", "caption_model", "mmproj", "service_url",
            *("model_" + k for k in online.SERVICES))
LLM_TEXT_MAX = 1000
CTX_MIN, CTX_MAX = 2048, 131072

# Session work, not setup. A preset never saves these and loading one
# never overwrites them: it must not swap your prompt, re-point a chain or
# bring back a picture from some other session.
SESSION_KEYS = frozenset({
    "user_prompt", "user_versions", "user_index", "user_draft", "user_undo",
    "user_undo_at", "enhanced_draft", "enhanced_undo", "enhanced_undo_at", "prompt_sync",
    "prompt_sync_at", "prompt_sync_clip", "prompt_sync_end", "sync_prompt",
    "prompt_mode", "story", "refmod_info", "seed", "start_image", "end_image",
    "start_note", "end_note", "enhanced", "enhanced_versions",
    "enhanced_index", "use_enhanced",
    "ref_images", "ref_videos", "ref_audios", "refmods",
    "width", "height", "aspect_lock", "chain_folder", "up_output", "clip_index", "job",
    "song", "song_start", "song_end",
    "live_preview",             # kept in prefs.json
})


def _read(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _replace(tmp, path, tries=5):
    """os.replace, tried again for a moment when Windows says the file is
    in use (a virus scanner or a second ComfyUI tab reading it)."""
    for i in range(tries):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.05 * (i + 1))


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        _replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def clean_name(name):
    name = " ".join(str(name or "").split())[:NAME_MAX]
    return name or "Untitled"


def strip_session(config):
    """A copy of the panel state without the session keys."""
    if not isinstance(config, dict):
        return {}
    return {k: v for k, v in config.items() if k not in SESSION_KEYS}


# ---------------------------------------------------------------------------
# Presets
# ---------------------------------------------------------------------------

def list_presets(folder):
    data = _read(os.path.join(folder, PRESETS_FILE), [])
    if not isinstance(data, list):
        return []
    return [p for p in data
            if isinstance(p, dict) and p.get("id") and p.get("name")]


def _save_all(folder, presets):
    _write(os.path.join(folder, PRESETS_FILE), presets)


def save_preset(folder, name, config):
    """Save under a name. The same name replaces the old one in place, so
    the list cannot fill up with copies. Returns the saved entry."""
    name = clean_name(name)
    presets = list_presets(folder)
    idx = next((i for i, p in enumerate(presets) if p["name"] == name), None)
    entry = {
        "id": presets[idx]["id"] if idx is not None else uuid.uuid4().hex,
        "name": name,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "config": strip_session(config),
    }
    if idx is not None:
        presets[idx] = entry
    else:
        presets.insert(0, entry)
    _save_all(folder, presets)
    return entry


def rename_preset(folder, preset_id, name):
    """Rename. Refused when another preset already has that name, because
    the second one would then be impossible to tell apart."""
    name = clean_name(name)
    presets = list_presets(folder)
    target = next((p for p in presets if p["id"] == preset_id), None)
    if target is None:
        raise KeyError("No preset with that id.")
    if any(p["name"] == name and p["id"] != preset_id for p in presets):
        raise ValueError("Another preset is already called %r." % name)
    target["name"] = name
    _save_all(folder, presets)
    return target


def delete_preset(folder, preset_id):
    presets = list_presets(folder)
    kept = [p for p in presets if p["id"] != preset_id]
    if len(kept) != len(presets):
        _save_all(folder, kept)
    return len(presets) - len(kept)


def reorder_presets(folder, ids):
    """Put presets in the given order. Any the list leaves out keep their
    order at the end, so a stale list from the browser loses nothing."""
    presets = list_presets(folder)
    by_id = {p["id"]: p for p in presets}
    seen, out = set(), []
    for i in ids or []:
        if i in by_id and i not in seen:
            out.append(by_id[i])
            seen.add(i)
    out += [p for p in presets if p["id"] not in seen]
    _save_all(folder, out)
    return [p["id"] for p in out]


# ---------------------------------------------------------------------------
# Look settings and the LLM setup, shared by every Nexus node
# ---------------------------------------------------------------------------

def _hex(v):
    v = str(v or "").strip()
    if len(v) == 7 and v[0] == "#":
        try:
            int(v[1:], 16)
            return v.upper()
        except ValueError:
            pass
    return None


def clean_themes(items):
    """Your own looks: a name and three colors (background, panels,
    accent). Everything else is worked out from those in the browser."""
    out, seen = [], set()
    for t in items if isinstance(items, list) else []:
        if not isinstance(t, dict):
            continue
        colors = [_hex(t.get(k)) for k in ("bg", "panel", "accent")]
        tid = "".join(c for c in str(t.get("id") or "") if c.isalnum())[:32]
        if None in colors or not tid or tid in seen:
            continue
        seen.add(tid)
        name = " ".join(str(t.get("name") or "").split())[:THEME_NAME_MAX] or "My look"
        out.append({"id": tid, "name": name, "bg": colors[0],
                    "panel": colors[1], "accent": colors[2]})
    return out[:THEMES_MAX]


def clean_widths(data):
    data = data if isinstance(data, dict) else {}
    out = {}
    for k, (d, lo, hi) in WIDTHS.items():
        try:
            out[k] = min(hi, max(lo, int(data.get(k, d))))
        except (TypeError, ValueError):
            out[k] = d
    return out


def clean_llm(data):
    """The enhancer's LLM setup, tidied. Paths and names stay as typed;
    whether a program may be run is checked when it is about to be
    (nexus_llm.server_problem)."""
    data = data if isinstance(data, dict) else {}
    out = {"own_server": data.get("own_server") is True,
           # an earlier "ollama": true is Ollama picked as the kind
           "own_kind": "ollama" if data.get("ollama") is True and "own_kind" not in data
           else local.clean_kind(data.get("own_kind")),
           "online": data.get("online") is True,
           "service": online.clean_id(data.get("service"))}
    for k in LLM_TEXT:
        v = str(data.get(k) or "")
        v = "".join(c for c in v if c >= " " and c != "\x7f")
        out[k] = v.strip()[:LLM_TEXT_MAX]
    if out["own_kind"] != "other" and out["url"]:
        # kept as the one address requests go to, so the panel shows it and
        # the token is saved for that server. One that can't be used stays
        # as typed, and is refused when it is about to be asked.
        try:
            out["url"] = local.address(out["url"], out["own_kind"])
        except ValueError:
            pass
    # kept, and shown, without the user's name (nexus_llm reads ~ back)
    home = os.path.expanduser("~")
    exe = out["exe"].strip('"')
    if len(home) > 3 and os.path.normcase(exe).startswith(os.path.normcase(home) + os.sep):
        out["exe"] = "~" + exe[len(home):]
    try:
        out["ctx"] = min(CTX_MAX, max(CTX_MIN, int(data.get("ctx", LLM_DEFAULTS["ctx"]))))
    except (TypeError, ValueError):
        out["ctx"] = LLM_DEFAULTS["ctx"]
    gl = data.get("gpu_layers", "auto")
    if gl in ("auto", "all"):
        out["gpu_layers"] = gl
    else:
        try:
            out["gpu_layers"] = min(999, max(0, int(gl)))
        except (TypeError, ValueError):
            out["gpu_layers"] = "auto"
    out["free_comfy"] = data.get("free_comfy", True) is not False
    out["thinking"] = data.get("thinking") is True
    out["own_unload"] = data.get("own_unload", True) is not False
    # extra llama-server flags: one line, as typed (checked when the LLM starts)
    fl = str(data.get("flags") or "")
    out["flags"] = " ".join("".join(c if c >= " " and c != "\x7f" else " " for c in fl).split())[:2000]
    for k, (lo, hi) in LLM_NUMBERS.items():
        v = data.get(k)
        if v is None or v == "":
            out[k] = None
            continue
        try:
            n = min(hi, max(lo, float(v)))
        except (TypeError, ValueError):
            out[k] = None
            continue
        out[k] = int(n) if isinstance(lo, int) else round(n, 3)
    return out


def clean_prefs(data):
    data = data if isinstance(data, dict) else {}
    themes = clean_themes(data.get("themes"))
    look = data.get("look")
    ids = {t["id"] for t in themes}
    if not (look in LOOKS or (isinstance(look, str) and look.startswith(CUSTOM)
                              and look[len(CUSTOM):] in ids)):
        look = LOOKS[0]
    try:
        font = int(data.get("font_px", FONT_DEFAULT))
    except (TypeError, ValueError):
        font = FONT_DEFAULT
    try:
        font_full = int(data.get("font_px_full", FONT_MIN))
    except (TypeError, ValueError):
        font_full = FONT_MIN
    return {"look": look, "font_px": min(FONT_MAX, max(FONT_MIN, font)),
            "font_px_full": min(FONT_MAX, max(FONT_MIN, font_full)),
            "themes": themes, "widths": clean_widths(data.get("widths")),
            "widths_full": clean_widths(data.get("widths_full")),
            "live_preview": data.get("live_preview") is True,
            "llm": clean_llm(data.get("llm"))}


# ---------------------------------------------------------------------------
# The API keys for your own LLM server and for online services
# ---------------------------------------------------------------------------
# Kept apart from prefs.json, which the browser reads: a key goes in from
# the panel and never comes back out to a browser. Each is saved with the
# server it was typed for and only ever handed over for that one, so
# changing the address cannot send it somewhere else. One is kept for your
# own server, one for each service, and no others.

def _key_path(folder):
    """In ComfyUI's system folder where there is one (ComfyUI serves no file
    from there), else beside the prefs."""
    try:
        import folder_paths
        return os.path.join(folder_paths.get_system_user_directory("h3_nexus"),
                            KEY_FILE)
    except (ImportError, AttributeError):
        return os.path.join(folder, KEY_FILE)


def _server(url):
    """Scheme, name and port of a server address, or None."""
    from urllib.parse import urlsplit
    url = str(url or "").strip()
    if not url:
        return None
    try:
        u = urlsplit(url if "://" in url else "http://" + url)
        port = u.port or {"http": 80, "https": 443}.get(u.scheme)
        return "%s://%s:%s" % (u.scheme.lower(), u.hostname, port) if u.hostname else None
    except ValueError:
        return None


def _keys(folder):
    """{server: key} of what is saved."""
    kept = _read(_key_path(folder), {})
    if not isinstance(kept, dict):
        return {}
    if kept.get("server"):              # one key, as saved before 1.2.0
        return {str(kept["server"]): str(kept.get("key") or "")}
    kept = kept.get("keys")
    return {str(k): str(v) for k, v in kept.items() if v} if isinstance(kept, dict) else {}


def load_key(folder, url):
    """The key saved for the server at this address, or ""."""
    return _keys(folder).get(_server(url) or "", "")


def save_key(folder, url, key, others=()):
    """Save the key for the server at this address. An empty one forgets it.
    others: addresses whose keys stay; any other key is forgotten."""
    key = str(key or "").strip()
    if key.lower().startswith("bearer "):
        key = key[7:].strip()
    keep = {_server(u) for u in others}
    keys = {k: v for k, v in _keys(folder).items() if k in keep and k != _server(url)}
    if not key:
        if keys:
            _write(_key_path(folder), {"keys": keys})
            return
        try:
            os.remove(_key_path(folder))
        except FileNotFoundError:
            pass
        return
    if len(key) > LLM_TEXT_MAX or any(not "!" <= c <= "~" for c in key):
        raise ValueError("That API key has spaces or characters a key can't have.")
    if not _server(url):
        raise ValueError("Type your server's address first, then its API key.")
    keys[_server(url)] = key
    _write(_key_path(folder), {"keys": keys})


def llm_address(setup):
    """Where requests go with this setup, "" when that isn't settled: the
    address its key belongs to."""
    if setup.get("online") is not True:
        return setup.get("url") or ""
    try:
        return online.address(setup)
    except ValueError:
        return ""


def _key_addresses(setup):
    """Every address this setup keeps a key for."""
    other = llm_address(dict(setup, online=True, service="other"))
    return [u for u in (setup.get("url"), other,
                        *(s["url"] for s in online.SERVICES.values())) if u]


def load_llm(folder):
    """The LLM setup with its API key, for making requests. Never send this
    to a browser."""
    setup = load_prefs(folder)["llm"]
    return dict(setup, api_key=load_key(folder, llm_address(setup)))


def _tell_key(folder, prefs):
    """prefs for the panel: whether there is a key, never the key."""
    prefs["llm"]["api_key_set"] = bool(load_key(folder, llm_address(prefs["llm"])))
    return prefs


def load_prefs(folder):
    return _tell_key(folder, clean_prefs(_read(os.path.join(folder, PREFS_FILE), {})))


def save_prefs(folder, data):
    """Save what changed over what is saved. The LLM setup is merged one
    setting at a time, so changing one never clears the others."""
    data = dict(data) if isinstance(data, dict) else {}
    old = load_prefs(folder)
    key = None
    if isinstance(data.get("llm"), dict):
        key = data["llm"].get("api_key")
        data["llm"] = dict(old["llm"], **data["llm"])
    else:
        data.pop("llm", None)
    prefs = clean_prefs(dict(old, **data))
    if key is not None:
        save_key(folder, llm_address(prefs["llm"]), key, _key_addresses(prefs["llm"]))
    _write(os.path.join(folder, PREFS_FILE), prefs)
    return _tell_key(folder, prefs)
