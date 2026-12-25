"""A stand-in for llama.cpp's llama-server, for _nexus_enhance_test.py.

Takes the same arguments Nexus passes (-m, --port, --mmproj, -c, -ngl),
answers /health once "loaded", and answers /v1/chat/completions with a
JSON summary of what it was sent, so the test can check the request.
A model file whose name holds "crash" makes it exit while loading.
"""

import json
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

args = sys.argv[1:]
if "--help" in args:
    print("--reasoning-budget N\n--reasoning [on|off|auto]")
    sys.exit(0)


def arg(flag, default=""):
    return args[args.index(flag) + 1] if flag in args else default


MODEL = arg("-m")
PORT = int(arg("--port", "0"))
MMPROJ = arg("--mmproj")
if "crash" in MODEL:
    print("error: failed to load model", flush=True)
    sys.exit(3)
print("loading %s" % MODEL, flush=True)
time.sleep(0.3)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self._send(200, {"status": "ok"})
        else:
            self._send(404, {"error": "nope"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        req = json.loads(self.rfile.read(n).decode("utf-8"))
        msgs = req["messages"]
        user = msgs[1]["content"]
        images = 0
        text = user
        if isinstance(user, list):
            images = sum(1 for p in user if p.get("type") == "image_url")
            text = " ".join(p.get("text", "") for p in user if p.get("type") == "text")
        if images and not MMPROJ:
            self._send(500, {"error": {"message": "image input is not supported - hint: if this is unexpected, you may need to provide the mmproj"}})
            return
        reply = {"model": MODEL.replace("\\", "/").rsplit("/", 1)[-1], "mmproj": bool(MMPROJ),
                 "images": images, "system": msgs[0]["content"][:60], "user": text,
                 "max_tokens": req.get("max_tokens"), "thinking": req.get("chat_template_kwargs")}
        content = "<think>planning</think>\n" + json.dumps(reply)
        self._send(200, {"choices": [{"message": {"role": "assistant", "content": content}}]})


HTTPServer(("127.0.0.1", PORT), H).serve_forever()
