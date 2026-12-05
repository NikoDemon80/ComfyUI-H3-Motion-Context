"""The same-origin check on the pack's routes (csrf_guard.py).

ComfyUI's own page has to pass however it is reached: locally, over
https, or through a proxy such as RunPod or a tunnel. A request from
another site has to be refused. aiohttp is replaced with a stand-in, so
this runs without ComfyUI.

    python tests/_csrf_test.py
"""

import importlib.util
import os
import sys
import types

web = types.ModuleType("aiohttp.web")


class Refused:
    def __init__(self, body, status):
        self.body, self.status = body, status


web.json_response = lambda body, status=200: Refused(body, status)
aiohttp = types.ModuleType("aiohttp")
aiohttp.web = web
sys.modules["aiohttp"] = aiohttp
sys.modules["aiohttp.web"] = web

path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                    "csrf_guard.py")
spec = importlib.util.spec_from_file_location("csrf_guard", path)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class Request:
    def __init__(self, method="POST", **headers):
        self.method = method
        self.headers = {k.replace("_", "-"): v for k, v in headers.items()}


def allowed(**headers):
    return guard.reject_csrf(Request(**headers)) is None


def main():
    passes = (
        ("local", dict(Host="127.0.0.1:8188",
                       Origin="http://127.0.0.1:8188")),
        ("https, no port in Host", dict(Host="abc-8188.proxy.runpod.net",
                                        Origin="https://abc-8188.proxy."
                                               "runpod.net")),
        ("https, port in Host", dict(Host="comfy.example.com:443",
                                     Origin="https://comfy.example.com")),
        ("plain http on 80", dict(Host="pc.lan", Origin="http://pc.lan")),
        ("browser says same-origin", dict(Host="127.0.0.1:8188",
                                          Origin="https://tunnel.example",
                                          Sec_Fetch_Site="same-origin")),
        ("proxy rewrote Host", dict(Host="127.0.0.1:8188",
                                    X_Forwarded_Host="tunnel.example.com",
                                    Origin="https://tunnel.example.com")),
        ("no Origin, Referer instead", dict(
            Host="pc.lan:8188", Referer="http://pc.lan:8188/?wf=1")),
    )
    for name, headers in passes:
        assert allowed(**headers), name
    assert guard.reject_csrf(Request(method="GET", Host="x",
                                     Origin="https://evil.example")) is None
    print("passes: local, https with and without a port, a proxy that "
          "rewrites Host, the browser's same-origin mark, Referer only")

    refused = (
        ("browser says cross-site", dict(Host="127.0.0.1:8188",
                                         Origin="http://127.0.0.1:8188",
                                         Sec_Fetch_Site="cross-site")),
        ("another site", dict(Host="127.0.0.1:8188",
                              Origin="https://evil.example")),
        ("same name, other port", dict(Host="127.0.0.1:8188",
                                       Origin="http://127.0.0.1:9999")),
        ("https page, Host on another port", dict(
            Host="comfy.example.com:8188", Origin="https://comfy.example.com")),
        ("Origin null", dict(Host="127.0.0.1:8188", Origin="null")),
        ("no Origin or Referer", dict(Host="127.0.0.1:8188")),
        ("no Host", dict(Origin="http://127.0.0.1:8188")),
        ("forwarded host is someone else", dict(
            Host="127.0.0.1:8188", X_Forwarded_Host="tunnel.example.com",
            Origin="https://evil.example")),
        ("same-site but not same-origin", dict(
            Host="comfy.example.com", Origin="https://evil.example.com",
            Sec_Fetch_Site="same-site")),
    )
    for name, headers in refused:
        got = guard.reject_csrf(Request(**headers))
        assert got is not None and got.status == 403, name
    got = guard.reject_csrf(Request(Host="127.0.0.1:8188",
                                    Origin="https://evil.example"))
    assert "Origin https://evil.example, Host 127.0.0.1:8188" in \
        got.body["error"], got.body
    print("refused: another site, another port, null or missing Origin, "
          "missing Host, a cross-site mark; the error names both addresses")
    print("csrf test passed")


if __name__ == "__main__":
    main()
