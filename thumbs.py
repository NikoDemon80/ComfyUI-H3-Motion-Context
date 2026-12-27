"""Small copies of the pictures and videos the panels show.

A browser unpacks a whole picture before it draws it, however small it is
on screen: a 25 MB photo in a 112 pixel tile costs as much memory as at full
size, and dragging the workflow stutters. The panels ask for a small copy
instead: a picture at most EDGE pixels on its longest side, or a video's
first frame. H3 always gets the original file.

The copies sit in ComfyUI's temp folder, which ComfyUI empties itself. One
that can't be written is still shown, and made again next time.

Roycho found the cause and this fix, for his Geiru Media Loader.
"""

import hashlib
import io
import logging
import os
import uuid

from .safe_paths import open_media, open_picture

log = logging.getLogger("h3_motion_context")

EDGE = 384              # sharp in every panel, also zoomed in
FOLDER = "h3mc_thumbs"
VIDEO_EXTS = (".mp4", ".webm", ".mkv", ".mov", ".m4v", ".avi")


def key(path):
    """Names this version of the file: one replaced under the same name
    gets a new copy."""
    st = os.stat(path)
    return hashlib.sha256(("%s|%d|%d|%d" % (
        os.path.realpath(path), st.st_size, st.st_mtime_ns, EDGE)
    ).encode("utf-8", "surrogatepass")).hexdigest()[:32]


def kind(data):
    return "image/png" if data[:4] == b"\x89PNG" else "image/jpeg"


def _first_frame(path):
    with open_media(path) as c:
        stream = next((s for s in c.streams if s.type == "video"), None)
        if stream is None:
            raise ValueError("This file has no picture in it.")
        for frame in c.decode(stream):
            im = frame.to_image()
            # phones film sideways and note which way is up
            turn = getattr(frame, "rotation", 0) or 0
            return im.rotate(turn, expand=True) if turn else im
    raise ValueError("Could not read a frame from this video.")


def _small(im):
    """An opened picture as the bytes of its small copy."""
    from PIL import Image, ImageOps
    icc = im.info.get("icc_profile") if im.mode in ("RGB", "RGBA", "P") else None
    if im.mode.startswith("I"):             # 16 bits a channel, greyscale
        im = im.convert("I").point(lambda v: v * (1 / 256)).convert("L")
    clear = "A" in im.getbands() or "transparency" in im.info
    if im.mode not in ("RGB", "L"):
        im = im.convert("RGBA" if clear else "RGB")
    im.thumbnail((EDGE, EDGE), Image.LANCZOS)
    im = ImageOps.exif_transpose(im)
    out = io.BytesIO()
    if im.mode == "RGBA":
        im.save(out, "PNG", icc_profile=icc)
    else:
        im.convert("RGB").save(out, "JPEG", quality=88, icc_profile=icc)
    return out.getvalue()


def make(path):
    """The small copy of one picture or video, as bytes."""
    try:
        if path.lower().endswith(VIDEO_EXTS):
            return _small(_first_frame(path))
        with open_picture(path) as im:
            return _small(im)
    except Exception as e:      # PIL and PyAV each have errors of their own
        raise ValueError("No small copy of %s: %s"
                         % (os.path.basename(path), e)) from e


def get(path, temp):
    """The small copy of `path`, from the temp folder when it is there."""
    folder = os.path.join(temp, FOLDER)
    kept = os.path.join(folder, key(path))
    try:
        with open(kept, "rb") as f:
            return f.read()
    except OSError:
        pass
    data = make(path)
    part = "%s.%s" % (kept, uuid.uuid4().hex[:8])
    try:
        os.makedirs(folder, exist_ok=True)
        with open(part, "wb") as f:
            f.write(data)
        os.replace(part, kept)
    except OSError as e:
        log.debug("The small copy was not kept: %s", e)
        try:
            os.remove(part)
        except OSError:
            pass
    return data
