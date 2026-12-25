"""The enhancer's LLM manager, system prompt library and messages
(nexus_llm.py, nexus_enhance.py), against a fake llama-server. Needs
Pillow and PyAV for the caption checks (ComfyUI has both); no torch.
Windows can't run the shell script that stands in for llama-server, so
there the same command is started with Python instead.

    python tests/_nexus_enhance_test.py
"""

import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import types

_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (" " + str(detail) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def raises(fn, *a, **k):
    try:
        fn(*a, **k)
    except Exception as e:
        return str(e)
    return ""


class PythonForScript:
    """The subprocess module, starting the fake server with Python wherever
    a command names the shell script. Everything else is left as it is."""

    def __init__(self, script, server):
        self._script, self._server = script, server

    def __getattr__(self, name):
        return getattr(subprocess, name)

    def _args(self, args):
        out = []
        for a in args:
            out += [sys.executable, self._server] if a == self._script else [a]
        return out

    def Popen(self, args, **k):
        return subprocess.Popen(self._args(args), **k)

    def run(self, args, **k):
        return subprocess.run(self._args(args), **k)


def main():
    root = tempfile.mkdtemp(prefix="nx_enh_")
    llm_dir = os.path.join(root, "models", "LLM")
    inp = os.path.join(root, "input")
    out_dir = os.path.join(root, "output")
    tmp_dir = os.path.join(root, "temp")
    user_top = os.path.join(root, "user")
    user = os.path.join(user_top, "h3_motion_context", "nexus")
    for d in (llm_dir, inp, out_dir, tmp_dir, user, os.path.join(llm_dir, "llama.cpp", "bin"),
              os.path.join(llm_dir, "gemma")):
        os.makedirs(d, exist_ok=True)
    for f in ("gemma/supergemma-Q4_K_M.gguf", "gemma/mmproj-gemma4-e4b-F16.gguf", "qwen3vl-Q4_K_M.gguf",
              "big-00001-of-00002.gguf", "big-00002-of-00002.gguf", "crash-model.gguf", "notes.txt"):
        open(os.path.join(llm_dir, f), "wb").close()
    script = "#!/bin/sh\nexec %s %s \"$@\"\n" % (sys.executable, os.path.join(_PKG_DIR, "tests", "_fake_llama_server.py"))
    exe = os.path.join(llm_dir, "llama.cpp", "bin", "llama-server")
    # the same program under the wrong name, and under the right name in
    # folders anyone who reaches ComfyUI can upload into
    evil = os.path.join(llm_dir, "llama.cpp", "bin", "evil")
    in_input = os.path.join(inp, "llama-server")
    in_output = os.path.join(out_dir, "sub", "llama-server.exe")
    os.makedirs(os.path.dirname(in_output), exist_ok=True)
    for p in (exe, evil, in_input, in_output):
        with open(p, "w") as f:
            f.write(script)
        os.chmod(p, os.stat(p).st_mode | stat.S_IEXEC)

    fp = types.ModuleType("folder_paths")
    fp.models_dir = os.path.join(root, "models")
    fp.get_folder_paths = lambda name: [llm_dir] if name == "LLM" else []
    fp.get_input_directory = lambda: inp
    fp.get_output_directory = lambda: out_dir
    fp.get_temp_directory = lambda: tmp_dir
    fp.get_user_directory = lambda: user_top
    sys.modules["folder_paths"] = fp
    sys.modules.setdefault("nodes", types.ModuleType("nodes"))
    pkg = types.ModuleType("nxenh_pkg")
    pkg.__path__ = [_PKG_DIR]
    sys.modules["nxenh_pkg"] = pkg
    import nxenh_pkg.nexus_llm as llm
    import nxenh_pkg.nexus_enhance as enh
    import nxenh_pkg.nexus_presets as store
    llm.free_comfy_memory = lambda: None
    if os.name == "nt" or os.environ.get("NX_FAKE_WITH_PYTHON"):
        llm.subprocess = PythonForScript(exe, os.path.join(_PKG_DIR, "tests", "_fake_llama_server.py"))

    def setup(**kw):
        """Save the LLM setup the way the panel does, in this computer's prefs."""
        store.save_prefs(user, {"llm": dict(store.LLM_DEFAULTS, **kw)})

    try:
        # ---- files ----
        files = llm.list_gguf()
        check("models listed", files["models"] == ["big-00001-of-00002.gguf", "crash-model.gguf",
                                                     "gemma/supergemma-Q4_K_M.gguf", "qwen3vl-Q4_K_M.gguf"], files)
        check("mmproj listed apart", files["mmproj"] == ["gemma/mmproj-gemma4-e4b-F16.gguf"], files)
        check("resolve inside", llm.resolve("gemma/supergemma-Q4_K_M.gguf") is not None)
        check("resolve refuses outside", llm.resolve("../../input/x.gguf") is None)
        check("resolve missing", llm.resolve("nope.gguf") is None)
        check("server found under models/LLM", llm.find_server() == exe, llm.find_server())
        check("server by folder", llm.find_server(os.path.dirname(exe)) == exe)
        check("server by path", llm.find_server(exe) == exe)
        check("server wrong path", llm.find_server(os.path.join(root, "nope")) is None)

        # ---- which programs may run ----
        check("only a program called llama-server", llm.find_server(evil) is None)
        check("wrong name explained", "called llama-server" in llm.server_status(evil)["problem"],
              llm.server_status(evil))
        check("not from the input folder", llm.find_server(in_input) is None)
        check("input folder explained", "input" in llm.server_status(in_input)["problem"],
              llm.server_status(in_input))
        check("not from the output folder", llm.find_server(in_output) is None)
        check("not from a folder in the input folder", llm.find_server(inp) is None)
        check("not from a network folder", llm.find_server(r"\\pc\share\llama-server.exe") is None
              and llm.find_server("//pc/share/llama-server") is None)
        check("network folder explained", "network" in llm.server_status(r"\\pc\share\llama-server.exe")["problem"])
        check("empty folder explained", "no llama-server" in llm.server_status(llm_dir)["problem"])
        check("missing path explained", "Nothing" in llm.server_status(os.path.join(root, "nope"))["problem"])
        check("good path has no problem", llm.server_status(exe) == {"exe": exe, "problem": ""})

        # ---- library ----
        lib = enh.library(user)
        check("library kinds", set(lib) == set(enh.KINDS) and all(v == [enh.BUILT_IN] for v in lib.values()))
        for k in enh.KINDS:
            t = enh.read_prompt(user, k)
            check("built-in %s has text, no dashes" % k, len(t) > 500 and "\u2014" not in t and "\u2013" not in t)
        check("ref prompt knows RefMods", "REFMODS" in enh.read_prompt(user, "ref"))
        check("i2v prompt knows frame notes", "FRAME NOTES" in enh.read_prompt(user, "i2v"))
        n = enh.save_prompt(user, "t2v", "  My: style!! ", "Be brief.")
        check("save cleans the name", n == "My style", n)
        check("saved shows in library", enh.library(user)["t2v"] == [enh.BUILT_IN, "My style"])
        check("read saved", enh.read_prompt(user, "t2v", "My style") == "Be brief.")
        check("missing saved falls back", enh.read_prompt(user, "t2v", "Gone").startswith("You are an expert"))
        check("name Built in refused", "taken" in raises(enh.save_prompt, user, "t2v", "built in", "x"))
        check("empty text refused", "empty" in raises(enh.save_prompt, user, "t2v", "x", "  "))
        check("bad kind refused", "Unknown" in raises(enh.save_prompt, user, "zzz", "x", "y"))
        check("path tricks cleaned", enh.clean_name("../../evil") == "evil")
        check("delete", enh.delete_prompt(user, "t2v", "My style") and enh.library(user)["t2v"] == [enh.BUILT_IN])
        enh.save_prompt(user, "t2v", "MyStyle", "One.")
        check("save as new refuses a name taken in another case",
              "already" in raises(enh.save_prompt, user, "t2v", "mystyle", "Two.", as_new=True)
              and enh.read_prompt(user, "t2v", "MyStyle") == "One.")
        check("save as new with a free name works", enh.save_prompt(user, "t2v", "Other", "Two.", as_new=True) == "Other")
        check("Save over your own prompt still works",
              enh.save_prompt(user, "t2v", "MyStyle", "Three.") == "MyStyle"
              and enh.read_prompt(user, "t2v", "MyStyle") == "Three.")
        check("the name used is reported: saved one when there",
              enh.prompt_used(user, "t2v", "MyStyle") == "MyStyle")
        check("the name used is reported: built in when the saved one is gone",
              enh.prompt_used(user, "t2v", "Gone") == enh.BUILT_IN
              and enh.prompt_used(user, "t2v", "../../x") == enh.BUILT_IN)
        enh.delete_prompt(user, "t2v", "MyStyle"); enh.delete_prompt(user, "t2v", "Other")

        # ---- messages ----
        check("kind t2v", enh.kind_for({"mode": "t2v"}) == "t2v")
        check("kind i2v", enh.kind_for({"mode": "i2v", "start_image": "a.png"}) == "i2v")
        check("kind l2v", enh.kind_for({"mode": "i2v", "end_image": "b.png"}) == "l2v")
        check("kind fl2v", enh.kind_for({"mode": "i2v", "start_image": "a", "end_image": "b"}) == "fl2v")
        check("kind ref", enh.kind_for({"mode": "ref"}) == "ref")
        check("empty idea refused", "Your prompt" in raises(enh.build_message, {"mode": "t2v", "user_prompt": " "}))
        m = enh.build_message({"mode": "t2v", "user_prompt": "a cat", "frames": 124})
        check("duration in seconds", m == "a cat\n\nVideo duration: 5.17 seconds.", m)
        m = enh.build_message({"mode": "i2v", "user_prompt": "go", "start_image": "a", "end_image": "b",
                               "start_note": "a red door", "frames": 241})
        check("fl2v notes", "FRAME NOTES\nPicture 1 (the first frame): a red door\nPicture 2 (the last frame): no description given" in m, m)
        check("fl2v duration", "10.04 seconds" in m, m)
        m = enh.build_message({"mode": "i2v", "user_prompt": "go", "end_image": "b", "end_note": "dusk"})
        check("l2v note", "<Picture 1> (the last frame): dusk" in m, m)
        st = {"mode": "ref", "user_prompt": "they talk", "frames": 124,
              "ref_images": [{"name": "a.png", "note": "a woman in red"}, "b.png", {"name": ""}],
              "ref_videos": [{"name": "v.mp4", "use_audio": False, "note": "a street"}],
              "ref_audios": [{"name": "voice.wav", "note": "a low voice"}, {"name": "clip.mp4"}]}
        mods = [{"name": "alina", "concept": "identity", "description": "ginger woman"}, {"name": ""}]
        m = enh.build_message(st, refmods=mods)
        want = ("REFERENCE INVENTORY\n<Picture 1> image: a woman in red\n<Picture 2> image: no description given\n"
                "<Video 1> video clip: a street Its own sound is not used.\n<Audio 1> audio: a low voice\n"
                "<Audio 2> sound taken from a video file: no description given\nREFMODS\nidentity: ginger woman")
        check("ref inventory", want in m, m)
        m = enh.build_message({"mode": "ref", "user_prompt": "go", "frames": 124,
                               "ref_images": [{"name": "a.png", "note": "a woman", "role": "appearance"},
                                              {"name": "b.png", "note": "a bar", "role": "scene"},
                                              {"name": "c.png", "note": "a dog", "role": "auto"}]})
        check("inventory says each picture's role when set",
              "<Picture 1> image: a woman Used as an appearance reference: only its subject is used." in m
              and "<Picture 2> image: a bar Used as a scene reference: the whole picture is used." in m
              and "<Picture 3> image: a dog\n" in m + "\n", m)
        m = enh.build_message({"mode": "ref", "user_prompt": "go", "frames": 124,
                               "ref_images": [{"name": "a.png", "note": "a cat", "enabled": False},
                                              {"name": "b.png", "note": "a dog"}]},
                              refmods=[{"name": "m", "concept": "style", "description": "ink", "enabled": False}])
        check("references switched off are not listed; the next one is Picture 1",
              "<Picture 1> image: a dog" in m and "a cat" not in m and "Picture 2" not in m and "REFMODS" not in m, m)
        m = enh.build_message({"mode": "ref", "user_prompt": "x"}, refmods=mods)
        check("RefMods alone", "No pictures, videos or sound files.\nREFMODS\nidentity: ginger woman" in m, m)

        # ---- replies ----
        check("think stripped", llm.clean_reply("<think>a\nb</think>\n\nHello") == "Hello")
        check("half think stripped", llm.clean_reply("plan plan</think>Hello") == "Hello")
        check("fence stripped", llm.clean_reply("```text\nHello\n```") == "Hello")

        # ---- connecting ----
        cfg = llm.config({})
        check("config defaults", cfg["ctx"] == 8192 and cfg["gpu_layers"] == "auto" and cfg["free_comfy"] and not cfg["own_server"])
        check("config clamps", llm.config({"ctx": 5})["ctx"] == 2048)
        check("gpu layers: all", llm.config({"gpu_layers": "all"})["gpu_layers"] == "all")
        check("gpu layers: number", llm.config({"gpu_layers": 5000})["gpu_layers"] == "999"
              and llm.config({"gpu_layers": "20"})["gpu_layers"] == "20")
        check("gpu layers: junk is auto", llm.config({"gpu_layers": "lots"})["gpu_layers"] == "auto")
        check("old panel keys mean nothing", llm.config({"llm_model": "x", "llm_exe": evil})["model"] == ""
              and llm.config({"llm_exe": evil})["exe"] == "")
        check("-ngl passed", llm.server_args("x", "m", "", 1, 8192, "all")[9:11] == ["-ngl", "all"])
        check("no model", "Pick a model" in raises(llm.server_url, llm.config({})))
        check("missing model", "not found" in raises(llm.server_url, llm.config({"model": "nope.gguf"})))
        check("no server", "llama-server was not found" in raises(
            llm.server_url, llm.config({"model": "qwen3vl-Q4_K_M.gguf", "exe": os.path.join(root, "x")})))
        err = raises(llm.server_url, llm.config({"model": "qwen3vl-Q4_K_M.gguf", "exe": in_input}))
        check("uploaded program refused with the reason", "llama-server was not found" in err and "input" in err, err)
        check("caption needs mmproj", "vision file" in raises(
            llm.server_url, llm.config({"model": "qwen3vl-Q4_K_M.gguf"}), True))
        check("own server needs address", "address" in raises(llm.server_url, llm.config({"own_server": True})))
        check("own server address", llm.server_url(llm.config({"own_server": True, "url": "127.0.0.1:9"})) == "http://127.0.0.1:9")
        err = raises(llm.server_url, llm.config({"model": "crash-model.gguf"}))
        check("crash while loading reported", "stopped while loading" in err and "failed to load" in err, err)
        check("nothing running after crash", llm.running() is None)

        # ---- the setup comes from prefs, never from the panel state ----
        st = {"mode": "t2v", "user_prompt": "a cat on a wall", "frames": 124}
        check("nothing set up yet", "Pick a model" in raises(enh.enhance, st, user))
        setup(model="gemma/supergemma-Q4_K_M.gguf")
        song = enh.build_message(dict(st, song="a.mp3"))
        check("an audio track tells the enhancer to invent no speech",
              "AUDIO TRACK" in song and "no generated speech" in song and "AUDIO TRACK" not in enh.build_message(st))
        out = enh.enhance(st, user)
        r = json.loads(out["text"])
        check("enhance ran", out["kind"] == "t2v" and out["prompt_name"] == enh.BUILT_IN)
        check("enhance used the enhancer model", r["model"] == "supergemma-Q4_K_M.gguf" and not r["mmproj"], r)
        check("enhance sent the built-in prompt", r["system"].startswith("You are an expert prompt writer"), r)
        check("enhance sent the idea", r["user"].startswith("a cat on a wall\n\nVideo duration"), r)
        check("thinking off asked (Qwen3 and Qwen4 names)",
              r["thinking"] == {"enable_thinking": False, "reasoning_effort": "off"}, r)
        first = llm.running()
        hostile = dict(st, llm_exe=evil, llm_model="qwen3vl-Q4_K_M.gguf", llm_own_server=True,
                       llm_url="http://10.0.0.1:1")
        r = json.loads(enh.enhance(hostile, user)["text"])
        check("panel state cannot pick the program, model or server", r["model"] == "supergemma-Q4_K_M.gguf"
              and llm.running() == first, r)
        enh.save_prompt(user, "t2v", "Short", "Write short prompts.")
        out = enh.enhance(dict(st, sys_prompts={"t2v": "Short"}), user)
        check("saved system prompt used", json.loads(out["text"])["system"] == "Write short prompts." and out["prompt_name"] == "Short")
        out = enh.enhance(dict(st, sys_prompts={"t2v": "Deleted since"}), user)
        check("a saved prompt that is gone falls back and says Built in",
              out["prompt_name"] == enh.BUILT_IN
              and json.loads(out["text"])["system"].startswith("You are an expert prompt writer"), out)
        check("server reused", llm.running() == first and llm._RUN.proc.pid is not None)
        pid = llm._RUN.proc.pid

        # same model for both, with the vision file: loaded together, no reload between
        setup(model="gemma/supergemma-Q4_K_M.gguf", mmproj="gemma/mmproj-gemma4-e4b-F16.gguf")
        enh.enhance(st, user)
        check("restarted with vision", llm.running()["mmproj"] and llm._RUN.proc.pid != pid)
        pid2 = llm._RUN.proc.pid
        from PIL import Image
        Image.new("RGB", (2000, 1000), (200, 30, 30)).save(os.path.join(inp, "red.png"))
        text = json.loads(enh.caption(os.path.join(inp, "red.png"), st, user))
        check("caption sent one picture", text["images"] == 1 and text["mmproj"], text)
        check("caption used caption prompt", text["system"].startswith("You describe a single picture"), text)
        check("caption max tokens", text["max_tokens"] == enh.CAPTION_TOKENS, text)
        check("no reload between enhance and caption", llm._RUN.proc.pid == pid2)
        text = json.loads(enh.caption(os.path.join(inp, "red.png"), st, user, role="appearance"))
        check("caption names the picture's role", text["user"] == "This picture is an appearance reference. Describe this picture.", text)
        text = json.loads(enh.caption(os.path.join(inp, "red.png"), st, user, role="nonsense"))
        check("an unknown role is left out", text["user"] == "Describe this picture.", text)
        png = enh.picture_bytes(os.path.join(inp, "red.png"))
        with Image.open(io.BytesIO(png)) as im:
            check("picture shrunk", max(im.size) == enh.CAPTION_EDGE, im.size)

        # a separate caption model: the enhancer runs without vision, captions swap in
        setup(model="gemma/supergemma-Q4_K_M.gguf", mmproj="gemma/mmproj-gemma4-e4b-F16.gguf",
              caption_model="qwen3vl-Q4_K_M.gguf")
        r = json.loads(enh.enhance(st, user)["text"])
        check("enhancer without vision when captions use another model", r["model"] == "supergemma-Q4_K_M.gguf" and not r["mmproj"], r)
        r = json.loads(enh.caption(os.path.join(inp, "red.png"), st, user))
        check("caption model loaded with vision", r["model"] == "qwen3vl-Q4_K_M.gguf" and r["mmproj"], r)

        # a video: its first frame
        import av
        import numpy as np
        vp = os.path.join(inp, "clip.mp4")
        with av.open(vp, "w") as c:
            s = c.add_stream("libx264", rate=24)
            s.width, s.height, s.pix_fmt = 64, 48, "yuv420p"
            for i in range(5):
                fr = av.VideoFrame.from_ndarray(np.full((48, 64, 3), 40 * i, np.uint8), format="rgb24")
                for p in s.encode(fr):
                    c.mux(p)
            for p in s.encode():
                c.mux(p)
        r = json.loads(enh.caption(vp, st, user))
        check("video caption sends a frame", r["images"] == 1, r)

        # a program set in prefs that may not run is refused, not run
        llm.stop()
        setup(model="qwen3vl-Q4_K_M.gguf", exe=in_input)
        err = raises(enh.enhance, st, user)
        check("prefs cannot point at an uploaded program", "input" in err and llm.running() is None, err)

        # a server without vision says so plainly
        url = llm.server_url(llm.config({"model": "qwen3vl-Q4_K_M.gguf"}))
        err = raises(llm.chat, url, "s", "u", images=[png])
        check("no vision explained", "cannot see pictures" in err, err)

        check("stop", llm.stop() and llm.running() is None)
        check("stop twice is fine", llm.stop() is False)

        # killed ComfyUI: the server it started ends with it
        if sys.platform.startswith("linux"):
            import signal
            child = subprocess.Popen([sys.executable, "-c", (
                "import sys, threading, time, types\n"
                "pkg = types.ModuleType('nxk_pkg'); pkg.__path__ = [%r]\n"
                "sys.modules['nxk_pkg'] = pkg\n"
                "import nxk_pkg.nexus_llm as llm\n"
                "port = llm._free_port()\n"
                "def go():\n"
                "    p = llm._launch(llm.server_args(%r, %r, '', port, 2048, 'auto'))\n"
                "    print(p.pid, flush=True)\n"
                "t = threading.Thread(target=go); t.start(); t.join()\n"
                "time.sleep(60)\n") % (_PKG_DIR, exe, os.path.join(llm_dir, "qwen3vl-Q4_K_M.gguf"))],
                stdout=subprocess.PIPE)
            spid = int(child.stdout.readline())
            time.sleep(0.5)
            os.kill(child.pid, signal.SIGKILL)
            child.wait()

            def gone(pid):
                try:
                    with open("/proc/%d/stat" % pid) as f:
                        return f.read().split(")")[-1].split()[0] == "Z"
                except OSError:
                    return True
            t0 = time.time()
            while not gone(spid) and time.time() - t0 < 5:
                time.sleep(0.1)
            ok = gone(spid)
            if not ok:
                os.kill(spid, signal.SIGKILL)
            check("server ends when ComfyUI is killed, started from a passing thread", ok)
    finally:
        llm.stop()
        shutil.rmtree(root, ignore_errors=True)

    # ---- extra llama-server flags ----
    tuned = ("--no-mmproj-offload -ngl 99 --n-cpu-moe 35 -t 6 -tb 14 -ub 1024 "
             "-ot per_layer_token_embd=CPU -fa on -ctk q8_0 -ctv q8_0")
    fl = llm.split_flags(tuned)
    check("flags split as typed", fl[:3] == ["--no-mmproj-offload", "-ngl", "99"] and "per_layer_token_embd=CPU" in fl)
    a = llm.server_args("x", "m", "p", 1, 24576, "auto", False, fl)
    check("your -ngl replaces the panel's", a.count("-ngl") == 1 and a[a.index("-ngl") + 1] == "99", a)
    check("panel context kept when not in your flags", a[a.index("-c") + 1] == "24576")
    check("flags go last", a[-len(fl):] == fl)
    a = llm.server_args("x", "m", "", 1, 24576, "auto", False, ["--ctx-size=8192", "--reasoning", "on"])
    check("your context and thinking replace the panel's", "-c" not in a and a.count("--reasoning") == 1
          and "--reasoning-budget" not in a, a)
    check("Windows paths keep their backslashes",
          llm.split_flags(r'--lora "C:\my loras\a.gguf" -t 6') == ["--lora", r"C:\my loras\a.gguf", "-t", "6"])
    for bad in ("-m other.gguf", "--host 0.0.0.0", "--port=9000", "--api-key x", "--mmproj p.gguf"):
        check("refused: " + bad, "isn't allowed" in raises(llm.split_flags, bad))
    check("unclosed quote refused", "quote" in raises(llm.split_flags, '-t "6'))
    check("empty is nothing", llm.split_flags("  ") == [])
    clean_llm = store.clean_llm
    check("prefs keep the flags on one line", clean_llm({"flags": "-fa on\n-t 6"})["flags"] == "-fa on -t 6")
    check("config carries the flags", llm.config({"flags": " -fa on "})["flags"] == "-fa on")
    check("temperature empty is 0.7", llm.config({})["temperature"] == 0.7)

    print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
