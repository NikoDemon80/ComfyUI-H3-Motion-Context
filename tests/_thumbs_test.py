"""The small copies the panels show (thumbs.py) and the route that sends them.

Needs Pillow, PyAV and aiohttp. No ComfyUI, no torch.

    python tests/_thumbs_test.py
"""

import asyncio
import io
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
pkg = types.ModuleType("thumb_pkg")
pkg.__path__ = [HERE]
sys.modules["thumb_pkg"] = pkg

from PIL import Image  # noqa: E402

import thumb_pkg.thumbs as th  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (" %s" % (detail,) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def opened(data):
    im = Image.open(io.BytesIO(data))
    im.load()
    return im


def pictures(d):
    p = os.path.join(d, "big.png")
    Image.new("RGB", (2160, 3240), (200, 30, 30)).save(p)
    im = opened(th.make(p))
    check("a big picture is made small, same shape", im.size == (256, 384), im.size)
    check("a picture with no see-through parts is a JPEG", im.format == "JPEG")
    p = os.path.join(d, "tiny.png")
    Image.new("RGB", (40, 30)).save(p)
    check("a small picture is not blown up", opened(th.make(p)).size == (40, 30))
    p = os.path.join(d, "clear.png")
    Image.new("RGBA", (800, 400), (0, 0, 0, 0)).save(p)
    im = opened(th.make(p))
    check("see-through stays see-through", im.mode == "RGBA" and im.getpixel((5, 5))[3] == 0, im.mode)
    # a phone photo: stored on its side, with a note to turn it
    p = os.path.join(d, "phone.jpg")
    side = Image.new("RGB", (800, 400), (0, 0, 255))
    side.paste((255, 0, 0), (0, 0, 400, 400))
    exif = Image.Exif()
    exif[0x0112] = 6
    side.save(p, exif=exif, icc_profile=b"profile")
    im = opened(th.make(p))
    r, _, b = im.getpixel((im.width // 2, 20))
    check("a phone photo is the right way up", im.size == (192, 384) and r > 200 and b < 60, (im.size, r, b))
    check("and keeps its colour profile", im.info.get("icc_profile") == b"profile")
    p = os.path.join(d, "deep.png")
    Image.new("I;16", (600, 600), 32768).save(p)
    v = opened(th.make(p)).getpixel((5, 5))[0]
    check("a 16-bit picture keeps its brightness", 120 < v < 136, v)
    p = os.path.join(d, "print.jpg")
    Image.new("CMYK", (600, 600), (0, 0, 0, 0)).save(p)
    check("a CMYK picture works", opened(th.make(p)).getpixel((5, 5))[0] > 240)
    p = os.path.join(d, "moving.gif")
    Image.new("P", (500, 500)).save(p, save_all=True, append_images=[Image.new("P", (500, 500), 1)])
    check("a GIF gives its first frame", opened(th.make(p)).size == (384, 384))
    p = os.path.join(d, "broken.png")
    with open(p, "wb") as f:
        f.write(b"not a picture")
    try:
        th.make(p)
        check("a broken file is an error", False)
    except ValueError as e:
        check("a broken file is an error, without its folder", d not in str(e).split(":")[0], e)


def video(d):
    import av
    import numpy as np
    p = os.path.join(d, "clip.mp4")
    with av.open(p, "w") as c:
        s = c.add_stream("mpeg4", rate=24)
        s.width, s.height, s.pix_fmt = 640, 320, "yuv420p"
        for i in range(5):
            a = np.zeros((320, 640, 3), "uint8")
            a[..., 0 if i == 0 else 2] = 255
            for pkt in s.encode(av.VideoFrame.from_ndarray(a, format="rgb24")):
                c.mux(pkt)
        for pkt in s.encode():
            c.mux(pkt)
    im = opened(th.make(p))
    r, _, b = im.getpixel((50, 50))
    check("a video gives its first frame", im.size == (384, 192) and r > 200 and b < 60, (im.size, r, b))


def keeping(d):
    temp = os.path.join(d, "temp")
    p = os.path.join(d, "swap.png")
    Image.new("RGB", (900, 900), (255, 0, 0)).save(p)
    first = th.get(p, temp)
    kept = os.listdir(os.path.join(temp, th.FOLDER))
    check("one copy is kept", len(kept) == 1, kept)
    real, th.make = th.make, None
    try:
        check("and used the next time", th.get(p, temp) == first)
    finally:
        th.make = real
    Image.new("RGB", (900, 901), (0, 255, 0)).save(p)
    os.utime(p, ns=(1, 1))
    check("a file replaced under the same name gets a new copy", th.get(p, temp) != first)
    blocked = os.path.join(d, "a file")
    with open(blocked, "w") as f:
        f.write("x")
    check("a temp folder that can't be used still shows it", bool(th.get(p, blocked)))


def route(d):
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    inp = os.path.join(d, "input")
    os.makedirs(os.path.join(inp, "sub"))
    Image.new("RGB", (900, 900)).save(os.path.join(inp, "sub", "it's a #1 & 2.png"))
    Image.new("RGB", (900, 900)).save(os.path.join(d, "secret.png"))
    fp = types.ModuleType("folder_paths")
    fp.get_input_directory = lambda: inp
    fp.get_temp_directory = lambda: os.path.join(d, "temp2")
    fp.get_output_directory = lambda: d
    fp.get_user_directory = lambda: d
    fp.models_dir = fp.base_path = d
    server = types.ModuleType("server")
    server.PromptServer = types.SimpleNamespace(instance=types.SimpleNamespace(routes=web.RouteTableDef()))
    old = {n: sys.modules.get(n) for n in ("folder_paths", "server")}
    sys.modules.update(folder_paths=fp, server=server)

    async def run():
        import thumb_pkg.routes_nexus as rn
        rn.register_nexus_routes()
        app = web.Application()
        app.add_routes(server.PromptServer.instance.routes)
        async with TestClient(TestServer(app)) as c:
            url = rn.PREFIX + "/thumb"
            r = await c.get(url, params={"name": "sub/it's a #1 & 2.png"})
            body = await r.read()
            check("the route sends the small copy", r.status == 200 and opened(body).size == (384, 384), r.status)
            again = await c.get(url, params={"name": "sub/it's a #1 & 2.png"},
                                headers={"If-None-Match": r.headers["ETag"]})
            check("a copy the browser has is not sent again", again.status == 304, again.status)
            for bad in ("../secret.png", os.path.join(d, "secret.png"), "gone.png", "", "//host/share/a.png"):
                r = await c.get(url, params={"name": bad})
                check("refused: %s" % (os.path.basename(bad) or "no name"), r.status == 404, r.status)
    try:
        asyncio.run(run())
    finally:
        for n, m in old.items():
            if m is None:
                sys.modules.pop(n, None)
            else:
                sys.modules[n] = m


with tempfile.TemporaryDirectory() as d:
    pictures(d)
    video(d)
    keeping(d)
    route(d)
print("\n%d failed: %s" % (len(FAILS), ", ".join(FAILS)) if FAILS else "\nall passed")
sys.exit(bool(FAILS))
