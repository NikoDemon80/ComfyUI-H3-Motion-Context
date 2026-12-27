"""What a browser or a shared workflow must not be able to do.

- type a llama-server flag that runs programs, reads or writes files,
  downloads, or opens ports
- point My own server at anything but a plain server address, follow a
  redirect, reach a cloud provider's internal services, or be shown what an
  address that is no LLM server answered
- make Windows contact another computer with a \\\\server\\share path
- read this computer's folders out of a message
- open a playlist dressed up as a video, or a picture that makes Pillow start
  another program
- see another browser's live preview

Needs PyAV and Pillow. Everything runs on this computer.

    python tests/_safety_test.py
"""

import json
import os
import sys
import tempfile
import threading
import types
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
pkg = types.ModuleType("safe_pkg")
pkg.__path__ = [HERE]
sys.modules["safe_pkg"] = pkg

import safe_pkg.nexus_llm as llm  # noqa: E402
import safe_pkg.safe_paths as sp  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (" %s" % (detail,) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def raises(fn, *a, **k):
    try:
        fn(*a, **k)
    except Exception as e:
        return str(e) or e.__class__.__name__
    return ""


def flags():
    for bad in ("--tools all", "-ag", "--agent", "--mcp-servers-json {}", "--mcp-servers-config x.json",
                "--tools-runtime ssh", "--video-ffmpeg-dir C:/x", "--path C:/", "--media-path C:/",
                "--log-file C:/x.txt", "--log-prompts-dir C:/", "--slot-save-path C:/", "--cache-disk C:/",
                "--models-preset x.ini", "--models-dir C:/", "--chat-template-file x", "--grammar-file x",
                "--json-schema-file x", "--ui-config-file x", "--lora x", "--control-vector x", "-md x",
                "--rpc 10.0.0.9:50052", "-mu http://x", "-mmu http://x", "-hf a/b", "-hfd a/b", "-hff f",
                "-dr a/b", "--connect", "--ui-mcp-proxy", "--media-allow-private-urls",
                "--allow-unauthenticated-tools", "--host 0.0.0.0", "--host=0.0.0.0", "--port 1", "--props",
                "--reuse-port", "--api-key x", "--ssl-key-file x", "--cors-origins *", "--made-up-tomorrow 1",
                "--log_file x", "-m other.gguf"):
        check("flag refused: " + bad, "isn't allowed" in raises(llm.split_flags, bad))
    check("nothing slips in behind a flag", "isn't allowed" in raises(llm.split_flags, "-t 6 --tools all")
          and "isn't allowed" in raises(llm.split_flags, "-fa --tools all")
          and "belongs to no flag" in raises(llm.split_flags, "--mlock C:/evil.gguf")
          and "belongs to no flag" in raises(llm.split_flags, "stray"))
    ok = ("--no-mmproj-offload -ngl 99 --n-cpu-moe 36 -t 6 -tb 10 -ub 512 -fa on -ctk q8_0 -ctv q8_0 -np 1 "
          "-cram 0 -ot per_layer_token_embd=CPU --seed -1 --temp .7 --ctx-size=32768 --mlock")
    check("speed and memory flags pass", llm.split_flags(ok) == ok.split())
    check("the panels get the same list", {"-fa", "--n-cpu-moe"} <= set(llm.flags_allowed())
          and "--tools" not in llm.flags_allowed())


def addresses():
    good = {"127.0.0.1:8080": "http://127.0.0.1:8080", "http://192.168.1.20:1234/v1/": "http://192.168.1.20:1234",
            "https://openrouter.ai/api/v1": "https://openrouter.ai/api", "localhost:5001": "http://localhost:5001",
            "http://[::1]:8080": "http://[::1]:8080", "HTTP://My-PC:80": "http://my-pc:80"}
    for typed, want in good.items():
        got = llm.server_address(typed)
        check("address: " + typed, got == want, got)
    for bad in ("http://10.0.0.1/x?y=", "http://10.0.0.1/x#", "http://a:b@10.0.0.1", "file:///etc/passwd",
                "ftp://x", "http://x/../y", "http://x y", "http://x\\y", "http://", "http://x:99999",
                "http://169.254.169.254", "http://[::ffff:169.254.169.254]", "http://[fd00:ec2::254]", "http://100.100.100.200"):
        check("address refused: " + bad, bool(raises(llm.server_address, bad)))

    heard = []
    answer = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _any(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            heard.append(self.path)
            code, body = answer["say"]
            self.send_response(code)
            if code == 302:
                self.send_header("Location", "/elsewhere")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        do_GET = do_POST = _any
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d" % srv.server_address[1]
    try:
        answer["say"] = (302, b"")
        said = raises(llm.chat, url, "s", "u")
        check("a redirect isn't followed", heard == ["/api/version", "/v1/chat/completions"]
              and "another address" in said, (heard, said))
        heard.clear()
        said = raises(llm.chat, url, "s", "u", thinking=True)
        check("nor with Thinking on, when only the chat is asked", heard == ["/v1/chat/completions"]
              and "another address" in said, (heard, said))
        answer["say"] = (500, b"INTERNAL-SECRET")
        said = raises(llm.chat, url, "s", "u")
        check("what another service says isn't shown", "INTERNAL" not in said and "(500)" in said, said)
        answer["say"] = (200, b"INTERNAL-SECRET")
        said = raises(llm.chat, url, "s", "u")
        check("not even when it answers", "INTERNAL" not in said and "could not read" in said, said)
        answer["say"] = (400, json.dumps({"error": {"message": "the request exceeds the context size"}}).encode())
        check("an LLM server's own message is", "exceeds the context size" in raises(llm.chat, url, "s", "u"))
        # a name that turns out to lead to an internal service: found out
        # once connected, before anything is sent
        heard.clear()
        was, llm._CLOUD = llm._CLOUD, frozenset([llm.ipaddress.ip_address("127.0.0.1")])
        try:
            said = raises(llm.chat, url.replace("127.0.0.1", "localhost"), "s", "u")
        finally:
            llm._CLOUD = was
        check("an internal address hears nothing", not heard and "internal services" in said, (heard, said))
        # the same over https: stopped before the encrypted greeting
        met, was = [], llm._internal
        llm._internal = lambda a: met.append(str(a)) or str(a) == "127.0.0.1"
        try:
            said = raises(llm._open, llm.urllib.request.Request(url.replace("http://127.0.0.1", "https://localhost")), 5)
        finally:
            llm._internal = was
        check("nor over https", "127.0.0.1" in met and "internal services" in said, (met, said))
    finally:
        srv.shutdown()
        srv.server_close()


def paths():
    out = r"C:\ComfyUI\output"
    nas = r"\\truenas\media\comfy"
    for p in (r"\\evil\share\x", "//evil/share/x", r"\/evil/share", '"\\\\evil\\share"', r"\\?\UNC\evil\x", r"\\.\pipe\x"):
        check("not looked at: " + p, sp.outside(p, out) and sp.outside(p, nas))
    check("an output folder on a NAS keeps working", not sp.outside(nas + r"\h3_context", nas)
          and not sp.outside("//truenas/media/comfy/h3_context", nas))
    check("beside it doesn't", sp.outside(nas + "2\\x", nas) and sp.outside(nas + r"\..\..\..\evil\x", nas))
    check("local paths are left to the caller", not sp.outside(r"C:\Windows", out) and not sp.outside("h3_context", out))

    root = tempfile.mkdtemp(prefix="safe_")
    home = os.path.join(root, "home", "jason")
    fp = types.ModuleType("folder_paths")
    fp.base_path = os.path.join(home, "ComfyUI")
    fp.models_dir = os.path.join(fp.base_path, "models")
    for name in ("output", "input", "temp", "user"):
        setattr(fp, "get_%s_directory" % name, lambda n=name: os.path.join(fp.base_path, n))
    was, sys.modules["folder_paths"] = sys.modules.get("folder_paths"), fp
    try:
        path = os.path.join(fp.base_path, "output", "Nexus", "a.mp4")
        said = sp.tidy(FileNotFoundError(2, "No such file or directory", path))
        check("messages leave the folders out", "jason" not in said and "output" in said and "a.mp4" in said, said)
        check("a file under output", sp.shown(path) == "output/Nexus/a.mp4", sp.shown(path))
        check("models too", sp.tidy(os.path.join(fp.models_dir, "LLM", "x.gguf")).replace("\\", "/") == "models/LLM/x.gguf")
        check("other text is left alone", sp.tidy("The output was cut off.") == "The output was cut off.")
    finally:
        if was is None:
            del sys.modules["folder_paths"]
        else:
            sys.modules["folder_paths"] = was


def media():
    try:
        import av
    except ImportError:
        print("SKIP playlists: no PyAV here")
        return
    d = tempfile.mkdtemp(prefix="safe_")
    real = os.path.join(d, "real.wav")
    import wave
    with wave.open(real, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\0\0" * 8000)
    with sp.open_media(real) as c:
        check("a real file opens", len(c.streams.audio) == 1)
    lists = {"concat": "ffconcat version 1.0\nfile real.wav\n",
             "hls": "#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\nreal.wav\n#EXT-X-ENDLIST\n"}
    for name, text in lists.items():
        p = os.path.join(d, name + ".mp4")
        with open(p, "w") as f:
            f.write(text)
        check("a %s playlist named .mp4 doesn't" % name, bool(raises(sp.open_media, p)))
    p = os.path.join(d, "concat.mp4")
    try:
        with av.open(p):
            print("     (plain PyAV would have opened the concat one)")
    except Exception:
        pass


def pictures():
    from PIL import Image
    d = tempfile.mkdtemp()
    ok = os.path.join(d, "ok.png")
    Image.new("RGB", (8, 8), "red").save(ok)
    with sp.open_picture(ok) as im:
        check("a real picture opens", im.size == (8, 8))
    eps = os.path.join(d, "photo.png")
    Image.new("RGB", (8, 8)).save(eps, "EPS")
    with Image.open(eps) as im:
        check("(plain Pillow takes an EPS named .png)", im.format == "EPS")
    check("an EPS dressed up as a picture doesn't", bool(raises(sp.open_picture, eps)))
    import safe_pkg.thumbs as thumbs
    check("nor does a tile's small copy", bool(raises(thumbs.make, eps)))


def previews():
    from safe_pkg.nexus_node import send as tell
    sent = []
    server = types.ModuleType("server")
    inst = types.SimpleNamespace(client_id="mine", send_sync=lambda *a: sent.append(a))
    server.PromptServer = types.SimpleNamespace(instance=inst)
    old = sys.modules.get("server")
    sys.modules["server"] = server
    try:
        tell("io", {"stage": "preview", "sheet": "x"})
        check("a live preview goes to the browser that queued it", sent and sent[-1][2:] == ("mine",))
        inst.client_id = None
        tell("io", {"stage": "preview", "sheet": "x"})
        check("and to nobody when that isn't known", len(sent) == 1)
        tell("io", {"stage": "started"})
        check("the rest reaches every open panel, as before", len(sent) == 2 and len(sent[-1]) == 2)
    finally:
        sys.modules.pop("server")
        if old is not None:
            sys.modules["server"] = old


flags()
addresses()
paths()
media()
pictures()
previews()
print("\n%d failed: %s" % (len(FAILS), ", ".join(FAILS)) if FAILS else "\nall passed")
sys.exit(bool(FAILS))
