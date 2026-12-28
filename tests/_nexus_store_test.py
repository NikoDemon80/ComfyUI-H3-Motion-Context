"""Nexus presets, look settings and the H3 spec (nexus_presets.py,
nexus_registry.py). Plain Python, no ComfyUI, no torch.

    python tests/_nexus_store_test.py
"""

import json
import os
import shutil
import sys
import tempfile
import types

_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
pkg = types.ModuleType("nxstore_pkg")
pkg.__path__ = [_PKG_DIR]
sys.modules["nxstore_pkg"] = pkg
# Run beside a real ComfyUI, this would find its folder_paths and with it the
# API keys saved on this computer. The test only ever uses its own folder.
sys.modules["folder_paths"] = None


import nxstore_pkg.nexus_registry as reg  # noqa: E402
import nxstore_pkg.nexus_presets as store  # noqa: E402
FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (" " + str(detail) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def registry():
    names = {"My Movie": "My_Movie", "テスト": "テスト", "東京/夜 2": "東京/夜_2", "내 영화": "내_영화",
             "Été": "Été", "हिन्दी": "हिन्दी", "../../etc": "etc", "a\\..\\b": "a/b", "C:\\x": "C_/x",
             "a<b>|?*\"c": "a_b_____c", "。、！": "___", "x\u202ey\0z": "x_y_z", "": "d"}
    got = {k: reg.clean_folder(k, "d") for k in names}
    check("chain names keep letters of any language, and nothing unsafe", got == names, got)
    check("one name, one folder, however it was typed", reg.clean_folder("e\u0301te\u0301") == "\u00e9t\u00e9")
    check("124 frames is already on the grid", reg.snap_frames(124) == 124)
    check("125 rounds up to 141", reg.snap_frames(125) == 141)
    check("tiny requests land on 5", reg.snap_frames(1) == 5)
    check("huge requests stop at the cap", reg.snap_frames(99999) == reg.FRAME_MAX)
    check("cap is the last legal length within 150 seconds",
          reg.FRAME_MAX == 3592 and reg.snap_frames(3600) % 17 == 5)
    check("width snaps to 32", reg.snap_dimension(500) == 512)
    check("width never below 64", reg.snap_dimension(3) == 64)
    check("hold 30 snaps down to 22", reg.snap_hold(30) == 22)
    check("hold 3 lifts to the smallest window", reg.snap_hold(3) == 5)
    check("hold 56 stays", reg.snap_hold(56) == 56)

    spec = reg.client_spec()
    try:
        json.dumps(spec)
        ok = True
    except TypeError:
        ok = False
    check("spec is plain JSON", ok)
    ids = [p["id"] for p in spec["model_patches"]]
    check("patch ids are unique", len(ids) == len(set(ids)))
    by_id = {p["id"]: p for p in spec["model_patches"]}
    sym = all(p["id"] in by_id[o]["exclusive_with"]
              for p in spec["model_patches"] for o in p["exclusive_with"])
    check("exclusive pairs name each other", sym)
    check("Chunk FeedForward comes before the attention patches",
          ids.index("chunk_feedforward") < min(ids.index(x) for x in
                                               ("attention", "backend", "sparse")),
          str(ids))
    check("backend comes before Sparse, so Sparse sits on top",
          ids.index("backend") < ids.index("sparse"))
    check("Sigma Shift is first and required",
          ids[0] == "sigma_shift" and by_id["sigma_shift"]["required"])
    check("schema allow-list is the chain's nodes",
          reg.patch_nodes() == {p["node"] for p in reg.MODEL_PATCHES})
    check("three modes", spec["modes"] == ["t2v", "i2v", "ref"])


def presets(folder):
    check("no file means no presets", store.list_presets(folder) == [])

    cfg = {"model_file": "h3.safetensors", "loras": [{"name": "a"}],
           "user_prompt": "a knight", "seed": 7, "ref_images": ["x.png"],
           "refmods": ["hangar"], "chain_folder": "h3_context", "up_output": "personal"}
    a = store.save_preset(folder, "  Fast   turbo ", cfg)
    check("name is tidied", a["name"] == "Fast turbo")
    check("setup is kept", a["config"].get("model_file") == "h3.safetensors"
          and a["config"].get("loras") == [{"name": "a"}])
    leaked = [k for k in ("user_prompt", "seed", "ref_images", "refmods",
                          "chain_folder", "up_output") if k in a["config"]]
    check("session work is left out", not leaked, str(leaked))

    b = store.save_preset(folder, "Quality", {"model_file": "big"})
    names = [p["name"] for p in store.list_presets(folder)]
    check("newest first", names == ["Quality", "Fast turbo"], str(names))

    a2 = store.save_preset(folder, "Fast turbo", {"model_file": "other"})
    lst = store.list_presets(folder)
    check("same name replaces in place", len(lst) == 2 and a2["id"] == a["id"]
          and [p["name"] for p in lst] == ["Quality", "Fast turbo"])
    check("replaced config is the new one",
          lst[1]["config"]["model_file"] == "other")

    try:
        store.rename_preset(folder, b["id"], "Fast turbo")
        ok = False
    except ValueError:
        ok = True
    check("rename onto a taken name is refused", ok)
    try:
        store.rename_preset(folder, "nope", "X")
        ok = False
    except KeyError:
        ok = True
    check("rename of a missing preset is refused", ok)
    store.rename_preset(folder, b["id"], "Quality 2")
    check("rename works", store.list_presets(folder)[0]["name"] == "Quality 2")

    c = store.save_preset(folder, "Third", {})
    ids = store.reorder_presets(folder, [b["id"], "stale-id"])
    check("reorder keeps unnamed ones at the end, drops nothing",
          ids == [b["id"], c["id"], a["id"]], str(ids))

    check("delete removes one", store.delete_preset(folder, c["id"]) == 1)
    check("delete of a missing id removes none",
          store.delete_preset(folder, c["id"]) == 0)
    check("two left", len(store.list_presets(folder)) == 2)

    with open(os.path.join(folder, store.PRESETS_FILE), "w") as f:
        f.write("{not json")
    check("a broken file reads as empty", store.list_presets(folder) == [])
    check("no temp files left behind",
          not [n for n in os.listdir(folder) if n.endswith(".tmp")])


def prefs(folder):
    p = store.load_prefs(folder)
    W = {"left": 420, "mid": 420, "right": 360}
    check("default look and size", p == {"look": "obsidian", "font_px": 13, "font_px_full": 11, "live_preview": False, "themes": [],
                                         "widths": W, "widths_full": W,
                                         "llm": dict(store.LLM_DEFAULTS, api_key_set=False)}, p)
    p = store.save_prefs(folder, {"look": "mint"})
    check("look saved, size kept", p["look"] == "mint" and p["font_px"] == 13)
    check("live preview kept", store.save_prefs(folder, {"live_preview": True})["live_preview"] is True
          and store.load_prefs(folder)["live_preview"] is True)
    check("and never in a preset", "live_preview" not in store.strip_session({"live_preview": True, "steps": 8}))
    p = store.save_prefs(folder, {"font_px": 99})
    check("size is capped", p["font_px"] == store.FONT_MAX
          and p["look"] == "mint")
    p = store.save_prefs(folder, {"look": "neon", "font_px": "big"})
    check("bad values fall back", p["look"] == "obsidian" and p["font_px"] == 13)
    check("reads back", store.load_prefs(folder) == p)
    th = [{"id": "a1", "name": "  Sea   ", "bg": "#0a1020", "panel": "#101828", "accent": "#33ccaa"},
          {"id": "a1", "name": "dupe", "bg": "#000000", "panel": "#000000", "accent": "#000000"},
          {"id": "b2", "name": "bad", "bg": "blue", "panel": "#000000", "accent": "#000000"},
          {"id": "../x", "name": "", "bg": "#FFFFFF", "panel": "#EEEEEE", "accent": "#112233"}]
    p = store.save_prefs(folder, {"themes": th, "look": "custom:a1"})
    check("themes cleaned", p["themes"] == [
        {"id": "a1", "name": "Sea", "bg": "#0A1020", "panel": "#101828", "accent": "#33CCAA"},
        {"id": "x", "name": "My look", "bg": "#FFFFFF", "panel": "#EEEEEE", "accent": "#112233"}], p["themes"])
    check("custom look kept", p["look"] == "custom:a1")
    p = store.save_prefs(folder, {"themes": th[3:]})
    check("deleted custom look falls back", p["look"] == "obsidian")
    p = store.save_prefs(folder, {"widths": {"left": 9999, "mid": "x", "right": 10}})
    check("widths clamped", p["widths"] == {"left": 640, "mid": 420, "right": 240}, p["widths"])
    p = store.save_prefs(folder, {"widths_full": {"left": 500, "mid": 700, "right": 400}})
    check("full screen widths kept apart", p["widths_full"] == {"left": 500, "mid": 700, "right": 400}
          and p["widths"] == {"left": 640, "mid": 420, "right": 240})
    check("size goes to 28", store.save_prefs(folder, {"font_px": 28})["font_px"] == 28)
    p = store.save_prefs(folder, {"font_px_full": 16})
    check("full screen size kept apart", p["font_px_full"] == 16 and p["font_px"] == 28)
    check("full screen size clamped", store.save_prefs(folder, {"font_px_full": 2})["font_px_full"] == 11)

    # the enhancer's LLM setup
    p = store.save_prefs(folder, {"llm": {"model": "gemma/a.gguf", "exe": r"C:\llama\llama-server.exe"}})
    check("llm setup saved", p["llm"]["model"] == "gemma/a.gguf"
          and p["llm"]["exe"] == r"C:\llama\llama-server.exe", p["llm"])
    p = store.save_prefs(folder, {"llm": {"mmproj": "gemma/mmproj.gguf"}})
    check("one llm setting changes, the others stay", p["llm"]["model"] == "gemma/a.gguf"
          and p["llm"]["mmproj"] == "gemma/mmproj.gguf" and p["llm"]["exe"].endswith("llama-server.exe"), p["llm"])
    p = store.save_prefs(folder, {"look": "console"})
    check("a look change keeps the llm setup", p["llm"]["model"] == "gemma/a.gguf")
    p = store.save_prefs(folder, {"llm": {"ctx": 5, "gpu_layers": "lots", "own_server": "yes",
                                          "free_comfy": 0, "url": "  http://x:1\n\x00 "}})
    check("llm values cleaned", p["llm"]["ctx"] == 2048 and p["llm"]["gpu_layers"] == "auto"
          and p["llm"]["own_server"] is False and p["llm"]["free_comfy"] is True
          and p["llm"]["url"] == "http://x:1", p["llm"])
    check("gpu layers kept as a number", store.save_prefs(folder, {"llm": {"gpu_layers": "5000"}})["llm"]["gpu_layers"] == 999)
    check("gpu layers all", store.save_prefs(folder, {"llm": {"gpu_layers": "all"}})["llm"]["gpu_layers"] == "all")
    p = store.save_prefs(folder, {"llm": "junk"})
    check("a bad llm entry keeps what was saved", p["llm"]["model"] == "gemma/a.gguf", p["llm"])
    check("unknown llm keys dropped", "evil" not in store.save_prefs(folder, {"llm": {"evil": 1}})["llm"])


def main():
    registry()
    folder = tempfile.mkdtemp(prefix="nexus_store_")
    try:
        presets(os.path.join(folder, "presets"))
        prefs(os.path.join(folder, "prefs"))
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    print()
    print("FAILED: %s" % ", ".join(FAILS) if FAILS else "All Nexus store checks pass.")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
