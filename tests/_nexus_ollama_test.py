"""Ollama as a server of your own (nexus_llm.py): it is recognised by its
/api/version, and told not to think in its own way when Thinking is off.
Against a small stand-in server on this computer. No torch.

    python tests/_nexus_ollama_test.py
"""

import json
import os
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, HTTPServer

_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (" " + str(detail) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def load():
    import importlib
    pkg = types.ModuleType("h3mc")
    pkg.__path__ = [_PKG_DIR]
    sys.modules["h3mc"] = pkg
    return importlib.import_module("h3mc.nexus_llm")


def server(version):
    """A chat server. version: what it answers at /api/version, or None for
    a server that has no such page. Returns (address, requests heard, it)."""
    heard = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _any(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            heard.append((self.path, json.loads(body or b"{}")))
            if self.path == "/api/version":
                code, out = (200, json.dumps(version).encode()) if version is not None else (404, b"{}")
            else:
                code, out = 200, json.dumps({"choices": [{"finish_reason": "stop",
                                                         "message": {"content": "done"}}]}).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
        do_GET = do_POST = _any
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return "http://127.0.0.1:%d" % srv.server_address[1], heard, srv


def main():
    llm = load()
    ollama, heard, s1 = server({"version": "0.40.3"})
    other, heard2, s2 = server(None)
    odd, heard3, s3 = server({"version": "1", "service": "something else"})
    try:
        check("Ollama is recognised", llm.is_ollama(ollama) and llm.is_ollama(ollama + "/"))
        check("and asked only once", [p for p, _ in heard] == ["/api/version"], heard)
        check("a server without that page is not Ollama", not llm.is_ollama(other))
        check("nor one that says more than a version", not llm.is_ollama(odd))
        check("a server that is off is not Ollama, and is asked again",
              not llm.is_ollama("http://127.0.0.1:9") and "http://127.0.0.1:9" not in llm._OLLAMA)

        heard.clear()
        check("it answers", llm.chat(ollama, "s", "u", thinking=False) == "done")
        body = heard[-1][1]
        check("Thinking off: told in Ollama's own way", [p for p, _ in heard] == ["/v1/chat/completions"]
              and body.get("reasoning_effort") == "none", body)
        llm.chat(ollama, "s", "u", thinking=True)
        check("Thinking on: left to think", "reasoning_effort" not in heard[-1][1], heard[-1][1])

        heard2.clear()
        llm.chat(other, "s", "u", thinking=False)
        check("another server gets nothing new", [p for p, _ in heard2] == ["/v1/chat/completions"]
              and "reasoning_effort" not in heard2[-1][1], heard2)
        llm._OLLAMA.clear()
        heard2.clear()
        llm.chat(other, "s", "u", thinking=True)
        check("Thinking on: no server is asked what it is", [p for p, _ in heard2] == ["/v1/chat/completions"], heard2)
    finally:
        for s in (s1, s2, s3):
            s.shutdown()

    print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
