"""The panel's own file menu: what's in ComfyUI's input and output folders,
to pick references from without the system's file window.

Only those two folders can be seen, and only names, sizes and dates are
listed. References are read from the input folder, so a file picked in
output is copied into input/from_output first.

Standard library only.
"""

import filecmp
import os
import shutil
import threading
import uuid

from . import nexus_view as view
from .nexus_refs import input_path

PICTURES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff",
            ".avif")
SOUNDS = (".wav", ".mp3", ".flac", ".ogg", ".opus", ".m4a", ".aac")
KINDS = {
    "image": PICTURES,
    "video": view.VIDEO_EXTS,
    "audio": SOUNDS + view.VIDEO_EXTS,      # a video is used for its sound
}
CAP = 5000                  # newest files listed
COPIES = "from_output"
_LOCK = threading.Lock()


def _root(where):
    import folder_paths
    if where == "input":
        return folder_paths.get_input_directory()
    if where == "output":
        return folder_paths.get_output_directory()
    raise ValueError("Pick from the input or the output folder.")


def find(where, name):
    """A listed name as a real file in its folder, or None."""
    _root(where)
    if where == "input":
        return input_path(name)
    return view.output_file("", name)


def listing(where, kind):
    """{"files": [{name, size, time}], "more"}: one kind of file, newest
    first. Folders that are links, hidden ones, Nexus's takes and the frames
    Chain Upscale keeps are not walked into."""
    root = _root(where)
    exts = KINDS.get(kind)
    if exts is None:
        raise ValueError("Unknown kind of file.")
    found, todo = [], [root]
    while todo:
        here = todo.pop()
        try:
            entries = list(os.scandir(here))
        except OSError:
            continue
        names = {e.name for e in entries}
        for e in entries:
            try:
                if e.name.startswith("."):
                    continue
                if e.is_dir(follow_symlinks=False):
                    if where == "output" and (
                            e.name == view.TAKES_SUB
                            or (e.name == "frames" and "manifest.json" in names)):
                        continue
                    todo.append(e.path)
                    continue
                if not e.name.lower().endswith(exts) or ".part." in e.name \
                        or ".partial" in e.name or not e.is_file(follow_symlinks=False):
                    continue
                st = e.stat()
            except OSError:
                continue
            found.append({"name": os.path.relpath(e.path, root).replace(os.sep, "/"),
                          "size": int(st.st_size), "time": float(st.st_mtime)})
    found.sort(key=lambda f: f["time"], reverse=True)
    return {"files": found[:CAP], "more": max(0, len(found) - CAP)}


def bring(name):
    """Copy a file from output into input/from_output. Returns its name in
    the input folder. The same file picked twice is one copy; one made again
    under the same name since gets a copy of its own."""
    src = find("output", name)
    if not src or not src.lower().endswith(PICTURES + SOUNDS + view.VIDEO_EXTS):
        raise FileNotFoundError("Not in the output folder any more: %s" % name)
    folder = os.path.join(_root("input"), COPIES)
    # the folders it came from are part of its name: every chain has a
    # clip_00001.mp4
    sub, leaf = view.where(src)
    stem, ext = os.path.splitext("_".join([p for p in sub.split("/") if p] + [leaf]))
    stem = stem[-70:]
    with _LOCK:
        os.makedirs(folder, exist_ok=True)
        n = 0
        while True:
            leaf = "%s%s%s" % (stem, " (%d)" % n if n else "", ext)
            dst = os.path.join(folder, leaf)
            if not os.path.lexists(dst):
                break
            if os.path.isfile(dst) and filecmp.cmp(src, dst, shallow=False):
                return "%s/%s" % (COPIES, leaf)
            n += 1
        part = os.path.join(folder, ".%s.part" % uuid.uuid4().hex)
        try:
            shutil.copyfile(src, part)
            os.replace(part, dst)
        finally:
            if os.path.exists(part):
                os.remove(part)
    return "%s/%s" % (COPIES, leaf)
