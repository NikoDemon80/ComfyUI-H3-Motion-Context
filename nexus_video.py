"""One video that guides a whole Nexus chain: the video track.

You load a video once, and say where in it clip 1 starts. In Reference mode
every clip then gets its own part of it as one more reference video, so
nobody has to cut a video up or count held frames.

WHICH FRAMES A CLIP GETS

Places are whole frames at 24 fps, H3's rate, counted from the video's first
frame. Clip k starts where the audio track puts it (nexus_song.offset):

    first(1) = Start
    first(k) = first(k-1) + length(k-1) - hold - drop

and gets as many frames as it samples, from there on. Its first `hold`
frames are the ones the clip before it ended on, so the reference and the
held frames show the same moment. With Geiru drop the clip before also gives
up its last 17, and this clip makes them again.

    124 frames a clip, hold 22, no Geiru drop, Start 0:
    clip 1 gets 0 to 123, clip 2 gets 102 to 225, clip 3 gets 204 to 327.
    Kept: 0 to 123, 124 to 225, 226 to 327.

A frame's number alone decides which picture of the file it is
(nexus_refs.read_frames), so the frames two clips share are the same ones
at any frame rate.

The video's sound isn't used. Load the same file as the audio track for that.
"""

import logging
import math
import os

from . import nexus_registry as reg
from . import nexus_song as tracks
from .safe_paths import open_media

log = logging.getLogger("h3_motion_context")

# what the enhancer and Story are told about it
NOTE = ("the video this whole film follows. This is the clip's own part of "
        "it, frame for frame: the clip keeps its action, timing and camera.")


def clean(st):
    """The panel's video track as one more entry for the reference videos,
    or None when there is none. "start" is its first frame for clip 1."""
    name = str(st.get("video_track") or "").strip()
    if not name:
        return None
    try:
        start = float(st.get("video_start") or 0.0)
    except (TypeError, ValueError, OverflowError):
        start = 0.0
    start = start if 0.0 < start < 1e6 else 0.0
    return {"name": name, "use_audio": False, "note": NOTE,
            "start": int(round(start * reg.FPS))}


def listed(st):
    """The panel's reference videos, then the video track."""
    track = clean(st)
    return list(st.get("ref_videos") or []) + ([track] if track else [])


def length(path):
    """A video's length in frames at 24 fps, by the time of its last one.
    Only the end of the file is read."""
    with open_media(path) as container:
        vs = next((s for s in container.streams if s.type == "video"), None)
        if vs is None:
            raise ValueError("[Nexus] %s has no video in it."
                             % os.path.basename(path))
        head = next(container.decode(vs), None)
        if head is None or head.pts is None or not vs.time_base:
            raise ValueError("[Nexus] %s has no time stamps, so it can't be a "
                             "video track. Save it as MP4."
                             % os.path.basename(path))
        container.seek(container.duration or 0)
        last = max([p.pts for p in container.demux(vs) if p.pts is not None],
                   default=head.pts)
        return int(math.floor(float((last - head.pts) * vs.time_base)
                              * reg.FPS + 0.5)) + 1


def info(name):
    """What the panel plans with: {"name", "frames"}, at 24 fps."""
    from .nexus_refs import input_path
    path = input_path(name)
    if not path:
        raise FileNotFoundError("[Nexus] The video track is not in the input "
                                "folder any more: %s" % name)
    return {"name": name, "frames": length(path)}


def place(start, total, rows, clip, frames, hold, drop):
    """(first, count): the frames of the video a clip gets. count is the
    clip's own length, or the longest reference H3 takes (17k+5) of what is
    left. rows is nexus_song.report(). Refuses a clip that would show nothing
    past the end of the one before it, which is hold + drop frames in."""
    from .nexus_refs import legal_ref_length
    first = start + tracks.offset(rows, clip, hold, drop, "video track")
    count = legal_ref_length(total - first, frames)
    if count <= (hold + drop if clip > 1 else 0):
        if clip > 1:
            raise ValueError(
                "[Nexus] Clip %d reaches the end of the video track, so there "
                "is nothing left for clip %d. To go further, take the track "
                "off or load a longer video." % (clip - 1, clip))
        raise ValueError("[Nexus] The video track's Start (%.2fs) leaves "
                         "nothing of its %.2fs." % (start / reg.FPS,
                                                    total / reg.FPS))
    return first, count


def prepare(s):
    """Give the track's entry in these settings the frames this clip gets.
    Returns what the take keeps about it (takes.json), {} without a track.
    s is nexus_pipeline.settings()."""
    videos = s["refs"]["ref_videos"]
    track = next((v for v in videos if "start" in v), None)
    if track is None or s["mode"] != reg.MODE_REF:
        return {}
    most = reg.REF_LIMITS["videos"]
    if len(videos) > most:
        raise ValueError("[Nexus] H3 takes %d reference videos, and yours use "
                         "them all. Switch one off to make room for the video "
                         "track." % most)
    chaining = s["clip"] > 1
    first, count = place(
        track["start"], info(track["name"])["frames"],
        tracks.report(s["chain"]), s["clip"], s["frames"],
        s["hold"] if chaining else 0,
        reg.GEIRU_FRAMES if chaining and s["geiru"] else 0)
    track.update(first=first, count=count)
    log.info("[Nexus] Clip %d: frames %d to %d of %s%s", s["clip"], first,
             first + count - 1, os.path.basename(track["name"]),
             "" if count == s["frames"] else ", all that is left for it")
    return {"video": track["name"], "video_first": first}
