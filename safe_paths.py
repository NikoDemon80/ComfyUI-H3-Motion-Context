"""Paths and media files that came from a browser or a workflow.

    outside(path, *roots)   whether a path must not even be looked at
    tidy(text)              a message without this computer's own folders
    shown(path)             a path under output/ the way the panel names it
    open_media(path)        PyAV, for reading one local media file
    open_picture(path)      Pillow, for reading one local picture

Standard library only (PyAV and Pillow are imported when a file is opened).
"""

import os
import re


def is_network(path):
    """A path on another computer (\\\\server\\share, also written with /),
    or a Windows device path (\\\\?\\ and \\\\.\\)."""
    return str(path or "").strip().strip("\"'").replace("\\", "/").startswith("//")


def outside(path, *roots):
    """True for a network path that isn't already written as being inside
    one of `roots`. Asked before anything touches the disk: on Windows only
    looking at \\\\server\\share contacts that server and offers it the
    user's login. An output folder that is itself on a NAS keeps working.
    Local paths are never answered here; whoever asks still checks those."""
    if not is_network(path):
        return False

    def plain(p):
        parts = str(p or "").strip().strip("\"'").replace("\\", "/").split("/")
        return None if ".." in parts else os.path.normcase("/".join(parts)).replace("\\", "/").rstrip("/")
    mine = plain(path)
    return mine is None or not any(
        r and (mine == r or mine.startswith(r + "/")) for r in map(plain, roots))


def _folders():
    """(folder, the name to show for it), the longest first."""
    found = {}
    try:
        import folder_paths
        for name, get in (("output", "get_output_directory"),
                          ("input", "get_input_directory"),
                          ("temp", "get_temp_directory"),
                          ("user", "get_user_directory")):
            fn = getattr(folder_paths, get, None)
            if callable(fn):
                found[fn()] = name
        found[getattr(folder_paths, "models_dir", None)] = "models"
        found[getattr(folder_paths, "base_path", None)] = "ComfyUI"
    except Exception:
        pass
    found[os.path.expanduser("~")] = "~"
    out = {}
    for folder, name in found.items():
        for f in (folder, os.path.realpath(folder)) if folder else ():
            f = f.rstrip("\\/")
            if len(f) > 3:
                out.setdefault(f, name)
    return sorted(out.items(), key=lambda kv: -len(kv[0]))


def tidy(text):
    """A message for the browser, with the folders of this computer (which
    hold its user's name) written as output, input, models or ~."""
    text = str(text)
    for folder, name in _folders():
        # as written, with / or \\, and with the doubled \\ of a repr
        where = r"(?:\\\\|\\|/)+".join(re.escape(p) for p in re.split(r"[\\/]+", folder) if p)
        lead = r"/" if folder.startswith("/") else ""
        text = re.sub(lead + where + r"(?![\w-])", lambda m: name, text,
                      flags=re.I if os.name == "nt" else 0)
    return text


def shown(path):
    """A file under the output folder as output/...; anything else tidied."""
    return tidy(path).replace("\\", "/")


# The containers a media file may be. ffmpeg goes by what is in a file, not
# by its name, and a playlist (HLS, concat, DASH) called clip.mp4 would make
# it open whatever other files and addresses are listed inside.
_CONTAINERS = ("mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpegts,mpeg,mpegvideo,flv,asf,"
               "ogg,wav,w64,mp3,aac,flac,aiff,caf,ac3,eac3,amr,au,gif,apng,mxf,h264,hevc")


def open_media(path):
    """One local video or sound file, opened for reading with PyAV."""
    import av
    return av.open(path, container_options={
        "format_whitelist": _CONTAINERS, "protocol_whitelist": "file"})


# The pictures a file may be. Pillow goes by what is in a file too, and for
# EPS it starts another program (Ghostscript) to draw it.
_PICTURES = ("PNG", "JPEG", "MPO", "WEBP", "GIF", "BMP", "TIFF", "AVIF", "HEIF",
             "JPEG2000", "TGA", "PPM", "ICO")


def open_picture(path):
    """One local picture, opened for reading with Pillow."""
    from PIL import Image
    Image.init()
    return Image.open(path, formats=[f for f in _PICTURES if f in Image.OPEN])
