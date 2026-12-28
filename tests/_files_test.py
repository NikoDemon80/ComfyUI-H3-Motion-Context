"""The panel's own file menu (nexus_files.py): what it lists, what it can't
see, and copying a file from output into input.

    python tests/_files_test.py
"""

import json
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
pkg = types.ModuleType("files_pkg")
pkg.__path__ = [HERE]
sys.modules["files_pkg"] = pkg

import files_pkg.nexus_files as nf  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (" %s" % (detail,) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def put(root, name, data=b"x", age=0):
    path = os.path.join(root, *name.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    os.utime(path, (1000000 - age, 1000000 - age))
    return path


def names(where, kind):
    return [f["name"] for f in nf.listing(where, kind)["files"]]


def raises(fn, *a):
    try:
        fn(*a)
    except (OSError, ValueError):
        return True
    return False


with tempfile.TemporaryDirectory() as d:
    inp, out = os.path.join(d, "input"), os.path.join(d, "output")
    os.makedirs(inp)
    os.makedirs(out)
    fp = types.ModuleType("folder_paths")
    fp.get_input_directory = lambda: inp
    fp.get_output_directory = lambda: out
    old = sys.modules.get("folder_paths")
    sys.modules["folder_paths"] = fp
    try:
        put(inp, "old.PNG", age=50)
        put(inp, "faces/テスト.jpg", age=5)
        put(inp, "clip.mp4", age=9)
        put(inp, "song.mp3", age=1)
        put(inp, "notes.txt")
        put(inp, ".hidden/a.png")
        put(d, "secret.png")
        check("pictures, newest first, folders included", names("input", "image") == ["faces/テスト.jpg", "old.PNG"], names("input", "image"))
        check("videos", names("input", "video") == ["clip.mp4"])
        check("sounds, and videos for theirs", names("input", "audio") == ["song.mp3", "clip.mp4"])
        put(out, "Nexus/a/video/clip_00001.mp4", b"one", 3)
        put(out, "Nexus/b/video/clip_00001.mp4", b"two", 4)
        put(out, "Nexus/a/video/takes/clip_00001/take_001.mp4", b"one")
        put(out, "Nexus/a/upscale/clip_00001/manifest.json")
        put(out, "Nexus/a/upscale/clip_00001/frames/f.png")
        put(out, "half.part.mp4")
        put(out, "my.party.png")
        check("no takes, kept frames or half-written files",
              names("output", "video") == ["Nexus/a/video/clip_00001.mp4", "Nexus/b/video/clip_00001.mp4"], names("output", "video"))
        check("a name that only looks half-written is listed", names("output", "image") == ["my.party.png"], names("output", "image"))
        check("only the two folders", raises(nf.listing, "user", "image") and raises(nf.listing, "", "image") and raises(nf.find, "..", "secret.png"))
        check("only the known kinds", raises(nf.listing, "input", "text"))
        for where in ("input", "output"):
            for bad in ("../secret.png", os.path.join(d, "secret.png"), "", None, "faces", "//host/share/a.png"):
                check("%s: refused %r" % (where, str(bad)[-14:]), nf.find(where, bad) is None)
        try:
            os.symlink(d, os.path.join(inp, "way_out"), target_is_directory=True)
            os.symlink(os.path.join(d, "secret.png"), os.path.join(inp, "link.png"))
            check("links are not followed", not any("secret" in n or "link" in n for n in names("input", "image")))
        except OSError:
            print("SKIP links: this account may not make them")

        a = nf.bring("Nexus/a/video/clip_00001.mp4")
        b = nf.bring("Nexus/b/video/clip_00001.mp4")
        check("a copy is named after where it came from", a == "from_output/Nexus_a_video_clip_00001.mp4", a)
        check("each chain's clip keeps apart", a != b and open(os.path.join(inp, b), "rb").read() == b"two")
        check("picked twice, one copy", nf.bring("Nexus/a/video/clip_00001.mp4") == a)
        put(out, "Nexus/a/video/clip_00001.mp4", b"three")
        c = nf.bring("Nexus/a/video/clip_00001.mp4")
        check("made again since: a copy of its own, the first untouched",
              c == "from_output/Nexus_a_video_clip_00001 (1).mp4" and open(os.path.join(inp, a), "rb").read() == b"one", c)
        check("nothing half-copied stays", not [n for n in os.listdir(os.path.join(inp, "from_output")) if "part" in n])
        put(out, "x/chain.json")
        check("only pictures, videos and sounds are copied", raises(nf.bring, "x/chain.json"))
        check("and only from output", raises(nf.bring, "../secret.png") and raises(nf.bring, None))
        nf.CAP = 1
        got = nf.listing("input", "image")
        check("a full folder says so", len(got["files"]) == 1 and got["more"] == 1, json.dumps(got))
    finally:
        if old is None:
            sys.modules.pop("folder_paths")
        else:
            sys.modules["folder_paths"] = old
print("\n%d failed: %s" % (len(FAILS), ", ".join(FAILS)) if FAILS else "\nall passed")
sys.exit(bool(FAILS))
