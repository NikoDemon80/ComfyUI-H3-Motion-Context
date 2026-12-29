"""Ollama picked by name under Enhancer (nexus_ollama.py, and its part of
nexus_llm.py and nexus_presets.py), against a stand-in server: no Ollama is
needed and nothing leaves this computer. No torch.

    python tests/_nexus_ollama_test.py
"""

import json
import os
import shutil
import ssl
import sys
import tempfile
import threading
import types
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_pkg = types.ModuleType("nxollama_pkg")
_pkg.__path__ = [_PKG_DIR]
sys.modules["nxollama_pkg"] = _pkg
# Run beside a real ComfyUI, this would find its folder_paths and with it the
# API keys saved on this computer. The test only ever uses its own folder.
sys.modules["folder_paths"] = None
import nxollama_pkg.nexus_llm as llm  # noqa: E402
import nxollama_pkg.nexus_ollama as ollama  # noqa: E402
import nxollama_pkg.nexus_presets as store  # noqa: E402

FAILS = []
HEARD = []              # (path, headers) of every request
SAY = {}                # path -> (status, answer); "token": the one it asks for
TOKEN = "tok-SECRET-1234"


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (" " + str(detail) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def raises(fn, *a, **k):
    try:
        fn(*a, **k)
    except Exception as e:
        return "%s: %s" % (e.__class__.__name__, e)
    return ""


class Server(BaseHTTPRequestHandler):
    def answer(self):
        HEARD.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
        status, data = SAY.get(self.path, (404, {"error": "not found"}))
        if SAY.get("token") and self.headers.get("Authorization") != "Bearer " + SAY["token"]:
            status, data = SAY.get("refuses", 401), {"error": "unauthorized"}
        text = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text)

    def do_GET(self):
        self.answer()

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.answer()

    def log_message(self, *a):
        pass


def an_ollama():
    """The stand-in answers the way Ollama does."""
    SAY.clear()
    SAY.update({
        "/api/version": (200, {"version": "0.40.26"}),
        "/api/tags": (200, {"models": [
            {"name": "zeta:latest", "size": 4_700_000_000,
             "details": {"parameter_size": "7.6B", "quantization_level": "Q4_K_M"}},
            {"name": "qwen:q8", "size": 29_000_000_000,
             "details": {"parameter_size": "27B", "quantization_level": "Q8_0"}},
            {"name": "Alpha:1b"}, {"name": ""}, {"size": 1}, "junk", {"name": "x" * 300}]}),
        "/api/ps": (200, {"models": [{"name": "qwen:q8"}]}),
        "/v1/chat/completions": (200, {"choices": [{"message": {"content": "A prompt."},
                                                    "finish_reason": "stop"}]}),
    })


def addresses():
    same = "http://gpu-box:11434"
    table = {
        # a name or number alone: http, and Ollama's port
        "gpu-box": same, "GPU-Box": same, " gpu-box ": same, "gpu-box/": same, "gpu-box:11434": same,
        "127.0.0.1": "http://127.0.0.1:11434", "localhost": "http://localhost:11434",
        "10.0.0.5:8000": "http://10.0.0.5:8000", "box.ts.net": "http://box.ts.net:11434",
        # what its requests end in
        "gpu-box/api": same, "gpu-box:11434/api/tags": same, "http://gpu-box:11434/api/chat": same,
        "gpu-box/v1": same, "http://gpu-box:11434/v1/": same, "http://gpu-box:11434/v1/chat/completions": same,
        "http://gpu-box:11434/v1/models": same, "http://gpu-box:11434///": same,
        # copied from where Ollama is set up, quotes and all
        "OLLAMA_HOST=gpu-box:11434": same, 'export OLLAMA_HOST="http://gpu-box:11434"': same,
        "set OLLAMA_HOST=gpu-box": same, "'gpu-box'": same, "`gpu-box:11434`": same,
        # IPv6, with and without its brackets
        "::1": "http://[::1]:11434", "[::1]": "http://[::1]:11434", "[::1]:11434": "http://[::1]:11434",
        "fd00::5": "http://[fd00::5]:11434", "http://[fd00::5]:8000/api/tags": "http://[fd00::5]:8000",
        # with http:// or https://, as written: an Ollama behind a proxy
        "http://gpu-box": "http://gpu-box", "https://llm.example.com": "https://llm.example.com",
        "https://llm.example.com/ollama/": "https://llm.example.com/ollama",
        "https://llm.example.com/ollama/api/tags": "https://llm.example.com/ollama",
        "https://llm.example.com/a/b/v1": "https://llm.example.com/a/b",
        "HTTPS://LLM.Example.com:8443/x": "https://llm.example.com:8443/x",
        "llm.example.com:443": "https://llm.example.com:443",
    }
    for typed, want in table.items():
        try:
            got = ollama.address(typed)
        except ValueError as e:
            got = "ValueError: %s" % e
        check("address %r" % typed, got == want, got)
    check("an address read once reads the same again", all(
        ollama.address(v) == v for v in set(table.values())))
    refused = {
        "": "Type where Ollama is", "   ": "Type where Ollama is", "/api/tags": "Type where Ollama is",
        "0.0.0.0": "what Ollama listens on", "0.0.0.0:11434": "what Ollama listens on",
        "http://[::]:11434": "what Ollama listens on", "OLLAMA_HOST=0.0.0.0": "what Ollama listens on",
        # what a server address is never allowed to be stays refused
        "user:pw@gpu-box": "can't be used", "http://user@gpu-box:11434": "can't be used",
        "gpu-box/api/tags?x=1": "can't be used", "gpu-box#x": "can't be used", "gpu box": "can't be used",
        "ftp://gpu-box": "can't be used", "file:///etc/passwd": "can't be used",
        "gpu-box:99999": "can't be used", "http://gpu-box/../x": "can't be used", "a:b:c": "can't be used",
        "169.254.169.254": "internal services", "http://169.254.169.254/latest": "internal services",
        "[fe80::1]": "internal services", "100.100.100.200:11434": "internal services",
    }
    for typed, why in refused.items():
        said = raises(ollama.address, typed)
        check("refused %r" % typed, said.startswith("ValueError") and why in said, said)


def connect(base):
    an_ollama()
    HEARD.clear()
    found = ollama.look(base + "/")
    check("it says which Ollama answered", found["version"] == "0.40.26", found)
    check("its models, the one in memory first, then by name",
          [m["id"] for m in found["models"]] == ["qwen:q8", "Alpha:1b", "zeta:latest"], found["models"])
    notes = {m["id"]: m["note"] for m in found["models"]}
    check("each with what Ollama says of it", notes == {
        "qwen:q8": "loaded, 27B, Q8_0, 29 GB", "Alpha:1b": "", "zeta:latest": "7.6B, Q4_K_M, 4.7 GB"}, notes)
    check("asked for its version, its models and what is loaded, and nothing else",
          [h[0] for h in HEARD] == ["/api/version", "/api/tags", "/api/ps"], [h[0] for h in HEARD])
    check("without a token none is sent", not any("authorization" in h[1] for h in HEARD))
    SAY["/api/ps"] = (500, {})
    check("an Ollama that won't say what is loaded still lists", len(ollama.look(base)["models"]) == 3
          and not any(m["loaded"] for m in ollama.look(base)["models"]))
    SAY["/api/tags"] = (200, {"models": []})
    check("one with no models yet", ollama.look(base) == {"version": "0.40.26", "models": []})

    # through the setup, the way the panel's Connect asks
    an_ollama()
    port = base.rsplit(":", 1)[1]
    cfg = llm.config({"own_server": True, "ollama": True, "url": "127.0.0.1:%s/api/tags" % port})
    told = llm.ollama_look(cfg)
    check("Connect answers with the address as it is asked", told["url"] == base
          and told["service"] == "ollama" and told["version"] == "0.40.26" and len(told["models"]) == 3, told)
    check("Connect with no address says what to type", "Type where Ollama is" in raises(
        llm.ollama_look, llm.config({"own_server": True, "ollama": True})))


def token(base):
    an_ollama()
    SAY["token"] = TOKEN
    said = raises(ollama.look, base)
    check("an Ollama that asks for a token says so", "asks for a token" in said and "Token" in said, said)
    said = raises(ollama.look, base, "wrong-one")
    check("a token it doesn't accept", "didn't accept the token" in said and "wrong-one" not in said, said)
    SAY["refuses"] = 403
    check("403 reads the same", "didn't accept the token" in raises(ollama.look, base, "wrong-one"))
    HEARD.clear()
    found = ollama.look(base, TOKEN)
    check("with the token it lists", len(found["models"]) == 3)
    cfg = dict(llm.config({"own_server": True, "ollama": True, "url": base, "own_model": "qwen:q8"}),
               api_key=TOKEN)
    llm._OLLAMA.clear()
    reply = llm.chat(llm.server_url(cfg), "s", "u", model=cfg["model"], api_key=cfg["api_key"],
                     service=cfg["service"])
    paths = [h[0] for h in HEARD]
    check("the request itself goes to the same address", reply == "A prompt."
          and paths[-1] == "/v1/chat/completions", paths)
    check("the token is on every request, as a Bearer token", len(HEARD) >= 5 and all(
        h[1].get("authorization") == "Bearer " + TOKEN for h in HEARD), [(h[0], h[1].get("authorization")) for h in HEARD])
    check("and never in what Connect answers", TOKEN not in json.dumps(found)
          and TOKEN not in json.dumps(llm.ollama_look(cfg)))
    SAY.pop("token")


def problems(base):
    an_ollama()
    said = raises(ollama.look, "http://127.0.0.1:9")
    check("nothing there", "Could not reach Ollama at http://127.0.0.1:9" in said
          and "Start Ollama" in said and said.endswith("0.0.0.0)."), said)
    said = raises(ollama.look, base.replace("http://", "https://"))
    check("http typed as https", "Could not reach Ollama" in said and "only http." in said, said)
    check("a name nobody has", "no computer goes by that name" in raises(ollama.look, "http://no-such-box.invalid:11434"))
    check("a certificate this computer doesn't trust", "certificate isn't trusted" in ollama._why(
        urllib.error.URLError(ssl.SSLCertVerificationError(1, "self-signed certificate"))))
    check("no answer in time", "no answer in time" in ollama._why(urllib.error.URLError(TimeoutError("timed out"))))
    for name, change in (
            ("no such page", {"/api/version": (404, {})}),
            ("a web page", {"/api/version": (200, b"<html>hello</html>")}),
            ("llama-server", {"/api/version": (404, {}), "/v1/models": (200, {"data": []})}),
            ("a version and no models", {"/api/tags": (404, {})}),
            ("models that aren't a list", {"/api/tags": (200, {"models": "many"})})):
        an_ollama()
        SAY.update(change)
        said = raises(ollama.look, base)
        check("not Ollama: %s" % name, "isn't Ollama" in said and "My own server" in said and base in said, said)
    an_ollama()
    SAY["/api/version"] = (302, {})
    check("sent on to another address: not followed", "isn't Ollama" in raises(ollama.look, base))
    said = raises(llm.ollama_look, llm.config({"own_server": True, "ollama": True, "url": "user:pw@box"}))
    check("an address that can't be used is refused before anything is asked", "can't be used" in said, said)


def setups(base):
    """What is saved, and that what was saved before still means the same."""
    folder = tempfile.mkdtemp()
    try:
        old = {"own_server": True, "url": "http://192.168.1.20:11434/", "own_model": "qwen:q8"}
        kept = store.clean_llm(old)
        check("a setup from before has no Ollama choice, and its address is left as typed",
              kept["ollama"] is False and kept["url"] == old["url"] and kept["own_model"] == "qwen:q8", kept)
        c = llm.config(kept)
        check("it is still a server of your own", c["own_server"] and not c["ollama"] and c["service"] == llm.OWN
              and llm.server_url(dict(c, own_unload=False)) == "http://192.168.1.20:11434")
        check("My own server reads an address the way it did", store.clean_llm(
            {"own_server": True, "url": "gpu-box"})["url"] == "gpu-box")

        store.save_prefs(folder, {"llm": old})
        store.save_prefs(folder, {"llm": {"api_key": TOKEN}})
        p = store.save_prefs(folder, {"llm": {"ollama": True}})["llm"]
        check("picking Ollama keeps the address, the model and the key", p["ollama"] is True
              and p["url"] == "http://192.168.1.20:11434" and p["own_model"] == "qwen:q8"
              and p["api_key_set"] is True, p)
        p = store.save_prefs(folder, {"llm": {"url": "gpu-box/api/tags", "api_key": TOKEN}})["llm"]
        check("an address is saved the way it is asked", p["url"] == "http://gpu-box:11434", p["url"])
        check("the token is kept for that server", store.load_llm(folder)["api_key"] == TOKEN
              and store.load_key(folder, "http://gpu-box:11434") == TOKEN
              and store.load_key(folder, "http://gpu-box") == "")
        with open(os.path.join(folder, store.PREFS_FILE), encoding="utf-8") as f:
            saved = f.read()
        check("the token is not in the prefs the browser reads, nor in what it is sent",
              TOKEN not in saved and TOKEN not in json.dumps(p) and TOKEN not in json.dumps(store.load_prefs(folder)))
        p = store.save_prefs(folder, {"llm": {"url": "other-box"}})["llm"]
        check("another address has no token until one is typed", p["url"] == "http://other-box:11434"
              and p["api_key_set"] is False and store.load_llm(folder)["api_key"] == "")
        p = store.save_prefs(folder, {"llm": {"url": "user:pw@box"}})["llm"]
        check("an address that can't be used stays as typed, and is refused when asked", p["url"] == "user:pw@box"
              and "can't be used" in raises(llm.server_url, llm.config(dict(p, own_model="m"))))

        c = llm.config({"own_server": True, "ollama": True, "url": base})
        check("Enhance without a model says to connect", "Press Connect" in raises(llm.server_url, c))
        c = llm.config({"own_server": True, "ollama": True, "url": base, "own_model": "qwen:q8",
                        "max_tokens": 9000})
        check("with one it goes there", llm.server_url(c) == base and c["model"] == "qwen:q8"
              and c["max_tokens"] == 9000)
        HEARD.clear()
        check("Ollama is never asked for Basalt's health", llm.unloads(c) is None and not llm.needs_room(c)
              and not llm.free_own_server(c) and not HEARD, HEARD)
        for other in ({"online": True, "ollama": True}, {"own_server": False, "ollama": True}):
            check("Ollama left on under %s isn't used" % sorted(other)[0], llm.config(other)["ollama"] is False)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Server)
    srv.handle_error = lambda *a: None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    try:
        addresses()
        connect(base)
        token(base)
        problems(base)
        setups(base)
    finally:
        srv.shutdown()
    out = " ".join(a for a in sys.argv)
    check("the token never reached this test's own output", TOKEN not in out)
    print("%d failed" % len(FAILS) if FAILS else "all passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
