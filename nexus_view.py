"""Nexus viewers: takes, the low-res viewer's file tools, the chain movie.

Takes
  Every run of a clip is kept as a take, so a re-roll never throws the
  last one away. A take is the clip's latent, its video and its join
  sound, linked (or copied) into
  output/Nexus/<chain>/video/takes/clip_00002/take_003.*, with takes.json
  saying which take the chain is using. The chain itself does not change
  shape: clip_00002.safetensors in the chain folder is always the take in
  use, so Load Latent, the separate nodes and Chain Upscale see what they
  always saw. Picking another take links its files back over the chain's.
  The folder is named clip_00002 on purpose: the upscale's chain finder
  never looks inside a folder with that name, so takes are never mistaken
  for a chain.

Viewer tools (ported from Video Oasis Viewer's routes, kept in step with it)
  list, probe, Save (a kept copy), Clip (cut in to out), Create Movie
  (saved clips end to end, audio seams rebuilt the Video Oasis way) and
  the frame and preview copy helpers.

Chain movie
  The chain's clip videos end to end. The clip videos are already cut so
  they meet exactly (the held frames and the Geiru drop are gone), so the
  picture is joined as is. The sound uses Motion Context's join: the last
  20 ms of each clip fade into the next clip's own sound of that same
  moment (saved beside each clip as a small .join.npy when it is made).
  Real sound from both sides, nothing reversed.
  A chain made over an audio track (nexus_song.py) gets one unbroken piece
  of that track instead, so it has no sound joins at all.
"""

import gc
import json
import logging
import os
import re
import shutil
import sys
import threading
import time

from . import work_dirs
from .safe_paths import open_media

log = logging.getLogger("h3_motion_context")

TAKE_CAP = 24
TAKES_SUB = "takes"
INDEX = "takes.json"
JOIN_EXT = ".join.npy"
END_EXT = ".ending"           # an mp4, named so no list of videos shows it
END_LEAD = 4                  # frames of sound kept before the ending starts:
#                               compressed sound is rough where a file begins
FADE_MS = 20.0
KEEP_PREFIX = "Nexus/kept/Nexus"
CUTS_SUB = "Nexus/cuts"
MOVIES_SUB = "Nexus/movies"
CHAIN_MOVIE = "chain_movie"
VIDEO_EXTS = (".mp4", ".webm", ".mkv", ".mov", ".m4v", ".avi")
LIST_CAP = 500
_LOCK = threading.RLock()
_MOVIE_LOCK = threading.Lock()     # one chain movie written at a time


# ---------------------------------------------------------------------------
# paths
# ---------------------------------------------------------------------------

def output_dir():
    import folder_paths
    return folder_paths.get_output_directory()


def under(base, *parts):
    """Join parts onto base; None unless the result stays inside base."""
    parts = [str(p).replace("\\", "/").strip("/") for p in parts if p]
    resolved = os.path.realpath(os.path.join(base, *parts))
    root = os.path.realpath(base)
    if resolved != root and not resolved.startswith(root + os.sep):
        return None
    return resolved


def output_file(subfolder, filename):
    """A file under the output folder named by the browser, or None."""
    name = str(filename or "").strip()
    if not name:
        return None
    path = under(output_dir(), subfolder or "", name)
    return path if path and os.path.isfile(path) else None


def where(path):
    """(subfolder, filename) of a file under the output folder, with /."""
    rel = os.path.relpath(path, output_dir()).replace(os.sep, "/")
    sub, _, name = rel.rpartition("/")
    return sub, name


def _clean(chain):
    from .nexus_pipeline import clean_chain
    return clean_chain(chain)


def chain_video_dir(chain):
    from . import nexus_registry as reg
    return os.path.join(output_dir(), *reg.video_rel(_clean(chain)).split("/"))


def clip_video(chain, clip):
    """The chain clip's low-res video (the take in use)."""
    return os.path.join(chain_video_dir(chain), "clip_%05d.mp4" % int(clip))


def takes_dir(chain, clip):
    return os.path.join(chain_video_dir(chain), TAKES_SUB,
                        "clip_%05d" % int(clip))


def upscale_dir(chain, clip, out=""):
    """Where Chain Upscale keeps this clip's upscale: the folder Nexus
    upscales into, Nexus/<chain>/upscale or the upscale output folder."""
    from . import nexus_registry as reg
    from . import upscale_plan as plan
    root = os.path.join(output_dir(),
                        *reg.upscale_rel(_clean(chain), out).split("/"))
    return plan.clip_dir(root, clip)


def join_path(video_path):
    return os.path.splitext(video_path)[0] + JOIN_EXT


def end_path(video_path):
    """The clip's last frames, which Geiru drop cuts from its video for the
    next clip to make again. The chain movie plays them after the last clip,
    which has no next one. Its sound starts END_LEAD frames earlier than its
    picture, for the join."""
    return os.path.splitext(video_path)[0] + END_EXT


# ---------------------------------------------------------------------------
# small file helpers
# ---------------------------------------------------------------------------

def _remove(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def _replace(tmp, dst, tries=10):
    """os.replace, retried: on Windows a file being played or still mapped
    by a loader cannot be replaced until it is let go."""
    for i in range(tries):
        try:
            os.replace(tmp, dst)
            return
        except OSError:
            if i == tries - 1:
                _remove(tmp)
                raise OSError(
                    "%s is in use. Pause the player and try again."
                    % os.path.basename(dst))
            gc.collect()
            time.sleep(0.2)


def _link_or_copy(src, dst):
    """Snapshot an immutable file at a fresh path, even across volumes."""
    try:
        os.link(src, dst)
    except (OSError, AttributeError):
        shutil.copy2(src, dst)


def _link(src, dst):
    """dst becomes the same file as src: a hard link when the disk allows
    it (no extra space), a copy when not. Written beside dst and swapped
    in, so a reader never sees half a file."""
    tmp = dst + ".link"
    _remove(tmp)
    try:
        _link_or_copy(src, tmp)
        _replace(tmp, dst)
    finally:
        # A failed copy can leave a partial file; replacing another link
        # to the same inode can also leave the source name in place.
        _remove(tmp)


def _write_json(path, data):
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        _replace(tmp, path)
    finally:
        _remove(tmp)


def save_join(path, wave):
    """The incoming clip's own sound of the moment before its kept start,
    (channels, samples) float32, for the chain movie's join."""
    import numpy as np
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        np.save(f, np.ascontiguousarray(wave, dtype=np.float32),
                allow_pickle=False)
    _replace(tmp, path)


def load_join(path):
    import numpy as np
    try:
        arr = np.load(path, allow_pickle=False)
    except (OSError, ValueError):
        return None
    if arr.ndim != 2 or not arr.shape[1]:
        return None
    return arr.astype(np.float32, copy=False)


def join_sound(waveform, rate, held_frames, fps):
    """Cut the join sound out of a clip's whole decoded sound: the FADE_MS
    just before the frame its kept part starts at. None when the clip
    holds nothing (clip 1) or is too short. waveform is (channels,
    samples); mono becomes stereo, the way the clip video is written."""
    import numpy as np
    if not held_frames or waveform is None:
        return None
    w = np.asarray(waveform, dtype=np.float32)
    if w.ndim != 2:
        return None
    if w.shape[0] == 1:
        w = np.concatenate([w, w], axis=0)
    w = w[:2]
    cut = int(round(held_frames / float(fps) * rate))
    fade = max(1, int(round(FADE_MS * rate / 1000.0)))
    if cut < fade or cut > w.shape[1]:
        return None
    return w[:, cut - fade:cut].copy()


# ---------------------------------------------------------------------------
# takes
# ---------------------------------------------------------------------------

def _take_base(n):
    return "take_%03d" % int(n)


def _take_files(folder, n):
    base = os.path.join(folder, _take_base(n))
    return (base + ".safetensors", base + ".mp4", base + JOIN_EXT,
            base + END_EXT)


def _stash(folder, n):
    """Where take n keeps its upscale while another take is in use."""
    return os.path.join(folder, _take_base(n) + ".upscale")


def _move_dir(src, dst):
    for i in range(10):
        try:
            os.replace(src, dst)
            return
        except OSError:
            if i == 9:
                raise OSError("The upscale of this clip is in use. Pause the "
                              "players and try again.")
            gc.collect()
            time.sleep(0.2)


class _TakeChange:
    """Undo file replacements and directory moves while holding _LOCK.

    Files are immutable, so a backup normally costs just a link. Upscales
    may contain thousands of frames: rename them, never copy the tree.
    Only retire displaced files and upscales after the index is committed.
    """

    def __init__(self, folder):
        self.folder = folder
        self.files = []
        self.moves = []
        self.created = []

    def mkdir(self, path):
        if os.path.isdir(path):
            return
        parent = os.path.dirname(path)
        if parent and parent != path:
            self.mkdir(parent)
        os.mkdir(path)
        self.created.append(path)

    def remove_empty_dirs(self):
        for path in reversed(self.created):
            try:
                os.rmdir(path)  # never remove content created by another writer
            except OSError:
                log.warning("[Nexus] Could not remove empty folder %s.", path)

    def __enter__(self):
        try:
            self.mkdir(self.folder)
            self.work = work_dirs.make(self.folder, ".take_backup_")
        except BaseException:
            self.remove_empty_dirs()
            raise
        return self

    def protect(self, path):
        try:
            os.stat(path)
        except FileNotFoundError:
            backup = None
        else:
            backup = os.path.join(self.work, "%d_%s" % (
                len(self.files), os.path.basename(path)))
            _link_or_copy(path, backup)
        self.files.append((path, backup))

    def install(self, src, dst):
        self.protect(dst)
        if src is None:
            _remove(dst)
        else:
            _link(src, dst)

    def move(self, src, dst):
        self.mkdir(os.path.dirname(dst))
        try:
            _move_dir(src, dst)
        finally:
            # A cancellation can arrive just after the rename.
            if not os.path.exists(src) and os.path.isdir(dst):
                self.moves.append((src, dst))

    def retire(self, path):
        if os.path.isdir(path):
            self.move(path, os.path.join(self.work, "%d_%s" % (
                len(self.moves), os.path.basename(path))))

    def switch_upscale(self, live, previous, take, new):
        if previous == take:
            return
        if os.path.isdir(live):
            if previous is None:
                self.retire(live)
            else:
                park = _stash(self.folder, previous)
                self.retire(park)
                self.move(live, park)
        incoming = _stash(self.folder, take)
        if new:
            self.retire(incoming)  # a leftover from a partial Clear
        elif os.path.isdir(incoming):
            self.move(incoming, live)

    def __exit__(self, typ, error, tb):
        if typ is not None:
            failed = []
            for src, dst in reversed(self.moves):
                try:
                    _move_dir(dst, src)
                except Exception as e:
                    failed.append("%s -> %s: %s" % (dst, src, e))
            for path, backup in reversed(self.files):
                try:
                    if backup is None:
                        _remove(path)
                    elif not os.path.exists(path) or not os.path.samefile(backup, path):
                        # Never pass the only backup to _replace: it may
                        # delete its source when Windows locks the target.
                        _link(backup, path)
                except Exception as e:
                    failed.append("%s: %s" % (path, e))
            if failed:
                raise OSError("Take change failed (%s). Rollback incomplete; "
                              "backups kept at %s. %s" %
                              (error, self.work, "; ".join(failed))) from error
        try:
            shutil.rmtree(self.work)
        except OSError:
            log.warning("[Nexus] Could not remove take backup %s.",
                        self.work, exc_info=True)
        if typ is not None:
            self.remove_empty_dirs()


def _drop_take(folder, n):
    for p in _take_files(folder, n):
        _remove(p)
    shutil.rmtree(_stash(folder, n), ignore_errors=True)


def _index(folder, *, writing=False):
    try:
        with open(os.path.join(folder, INDEX), encoding="utf-8") as f:
            idx = json.load(f)
        if not isinstance(idx, dict):
            raise ValueError("Invalid take index in %s" % folder)
    except FileNotFoundError:
        idx = {}
    except (OSError, ValueError):
        if writing:
            raise  # never overwrite take 1 because an index was unreadable
        idx = {}
    takes = [t for t in (idx.get("takes") or [])
             if isinstance(t, dict) and isinstance(t.get("take"), int)]
    return {"picked": idx.get("picked"), "slot": idx.get("slot") or "",
            "takes": takes}


def _install_clip(change, sources, destinations):
    """Latent and video, then the join sound and the ending: a clip without
    one of those also removes what the clip before it left there."""
    for i, (src, dst) in enumerate(zip(sources, destinations)):
        if i > 1:
            try:
                os.stat(src)
            except FileNotFoundError:
                src = None
        change.install(src, dst)


def _select_take(change, chain, clip, idx, take, out, slot, *, new=False):
    """Switch a published take or a pick. Write the index last."""
    folder = change.folder
    if slot is not None:
        dst = clip_video(chain, clip)
        _install_clip(change, _take_files(folder, take), 
                      (slot, dst, join_path(dst), end_path(dst)))
    change.switch_upscale(upscale_dir(chain, clip, out), idx["picked"], take, new)
    idx["picked"] = take
    while new and len(idx["takes"]) > TAKE_CAP:
        old = next(t for t in idx["takes"] if t["take"] != take)
        idx["takes"].remove(old)
        for path in _take_files(folder, old["take"]):
            change.install(None, path)
        change.retire(_stash(folder, old["take"]))
    index = os.path.join(folder, INDEX)
    change.protect(index)
    _write_json(index, idx)


def publish_take(chain, clip, latent_path, video_path, meta=None, out=""):
    """Publish a completed staged render and return its new take number.
    The caller owns the staged files, including the optional join sidecar."""
    from . import nexus_registry as reg
    slot = os.path.join(output_dir(), *reg.chain_rel(chain).split("/"),
                        "clip_%05d.safetensors" % int(clip))
    return _record_take(chain, clip, latent_path, video_path, meta, out, slot)


def record_take(chain, clip, latent_path, video_path, meta=None, out=""):
    """Keep files already in the live slots. New renders use publish_take."""
    return _record_take(chain, clip, latent_path, video_path, meta, out, None)


def _record_take(chain, clip, latent_path, video_path, meta, out, slot):
    with _LOCK:
        folder = takes_dir(chain, clip)
        idx = _index(folder, writing=True)
        n = max([t["take"] for t in idx["takes"]] + [0]) + 1
        entry = {"take": n, "made": round(time.time(), 1)}
        entry.update({k: v for k, v in (meta or {}).items()
                      if k not in entry and isinstance(v, (str, int, float, bool))})
        idx["takes"].append(entry)
        idx["slot"] = os.path.relpath(slot or latent_path, output_dir()).replace(
            os.sep, "/")
        with _TakeChange(folder) as change:
            _install_clip(change, (latent_path, video_path, join_path(video_path),
                                   end_path(video_path)),
                          _take_files(folder, n))
            _select_take(change, chain, clip, idx, n, out, slot, new=True)
        return n


def list_takes(chain, clip, out=""):
    """The clip's takes, newest last, with what the viewer needs to play
    each. Takes whose files are gone are left out. out: the upscale output
    folder in use."""
    with _LOCK:
        return _list_takes(chain, clip, out)


def _list_takes(chain, clip, out):
    folder = takes_dir(chain, clip)
    idx = _index(folder)
    rows = []
    for t in idx["takes"]:
        _, video, join, _ = _take_files(folder, t["take"])
        if not os.path.isfile(video):
            continue
        sub, name = where(video)
        rows.append(dict(t, filename=name, subfolder=sub, type="output",
                         size_bytes=os.path.getsize(video),
                         has_join=os.path.isfile(join),
                         upscaled=os.path.isdir(_stash(folder, t["take"]))
                         or (t["take"] == idx["picked"]
                             and os.path.isdir(upscale_dir(chain, clip, out)))))
    picked = idx["picked"] if any(t["take"] == idx["picked"]
                                  for t in rows) else None
    return {"chain": _clean(chain), "clip": int(clip), "picked": picked,
            "takes": rows}


def pick_take(chain, clip, take, out=""):
    """Make take `take` the one the chain uses for this clip: its latent,
    video and join sound are linked over the chain's. Returns the clips
    after this one that are already made, since they carried on from the
    take that was in use before."""
    from .routes_nexus import chain_clips
    with _LOCK:
        folder = takes_dir(chain, clip)
        idx = _index(folder, writing=True)
        if not any(t["take"] == int(take) for t in idx["takes"]):
            raise ValueError("Clip %d has no take %d." % (int(clip), int(take)))
        latent, video = _take_files(folder, int(take))[:2]
        if not (os.path.isfile(latent) and os.path.isfile(video)):
            raise FileNotFoundError("Take %d of clip %d is missing its files."
                                    % (int(take), int(clip)))
        slot = under(output_dir(), idx["slot"]) if idx["slot"] else None
        want = re.compile(r"_%05d\.safetensors$" % int(clip))
        if not slot or not want.search(slot):
            raise ValueError("Clip %d's takes do not say where its latent "
                             "goes. Make the clip again." % int(clip))
        later = [c for c in chain_clips(chain) if c > int(clip)]
        with _TakeChange(folder) as change:
            _select_take(change, chain, clip, idx, int(take), out, slot)
    log.info("[Nexus] Clip %d of %s now uses take %d.", int(clip),
             _clean(chain), int(take))
    return {"picked": int(take), "later": later}


def delete_take(chain, clip, take):
    """Delete one take and its upscale. Never the take in use. A take
    already gone (Clear latents, or a file Windows had open then) is not an
    error: whatever is left of it is removed, and the panel takes its tile
    off the scene bar."""
    with _LOCK:
        folder = takes_dir(chain, clip)
        idx = _index(folder)
        if idx["picked"] == int(take):
            raise ValueError("Take %d is the one clip %d uses, so it stays. "
                             "Use another take first." % (int(take), int(clip)))
        gone = not any(t["take"] == int(take) for t in idx["takes"])
        _drop_take(folder, int(take))
        if not gone:
            idx["takes"] = [t for t in idx["takes"] if t["take"] != int(take)]
            _write_json(os.path.join(folder, INDEX), idx)
    return {"deleted": int(take), "picked": idx["picked"], "gone": gone}


def _delete_tree(folder):
    """Delete a folder, leaving what Windows has open. How many files."""
    stuck = []
    keep = lambda fn, path, exc: stuck.append(path)
    if sys.version_info >= (3, 12):
        shutil.rmtree(folder, onexc=keep)
    else:
        shutil.rmtree(folder, onerror=keep)
    return sum(1 for p in stuck if os.path.isfile(p))


def clear_chain(chain):
    """Clear one confirmed chain without interleaving a pick or publication:
    its latents, takes and low-res clip videos. The chain movie, upscales,
    saved copies and files named by hand stay."""
    from . import nexus_registry as reg, nodes as mc
    if not chain or chain != reg.clean_folder(chain):
        raise ValueError("Confirm the chain folder before clearing it.")
    with _LOCK:
        slots = mc._clear_clip_slots(reg.chain_rel(chain))
        done = _clear_takes(chain)
        videos, locked = _clear_videos(chain)
        return dict(done, slots=slots, videos=videos,
                    locked=done["locked"] + locked)


def _upscale_folders(chain, out):
    """Every clip's upscale in the chain's upscale folder, those of clips
    that have since left the chain included, and the ones put away with
    takes that are not in use. (them, what is of no use without them, the
    upscale folder)."""
    from . import nexus_registry as reg
    from . import upscale_plan as plan
    root = os.path.join(output_dir(),
                        *reg.upscale_rel(_clean(chain), out).split("/"))
    owner = plan.read_json(os.path.join(root, "chain.json")).get("chain")
    ours = os.path.normcase(reg.chain_rel(chain)).replace("\\", "/")
    if owner and owner != ours:
        raise ValueError("%s holds the upscales of another chain (%s). Set "
                         "this chain's own upscale output folder first."
                         % (reg.upscale_rel(_clean(chain), out), owner))
    found = [os.path.join(root, n)
             for n in (os.listdir(root) if os.path.isdir(root) else ())
             if plan.CLIP_DIR.match(n)]
    takes = os.path.join(chain_video_dir(chain), TAKES_SUB)
    for clip in (os.listdir(takes) if os.path.isdir(takes) else ()):
        here = os.path.join(takes, clip)
        if plan.CLIP_DIR.match(clip) and os.path.isdir(here):
            found += [os.path.join(here, n) for n in os.listdir(here)
                      if _STASHED.fullmatch(n)]
    found = [p for p in found if os.path.isdir(p) and not os.path.islink(p)]
    rest = []
    thumbs = os.path.join(root, "thumbs")       # the clips' small previews
    if os.path.isfile(os.path.join(thumbs, "thumbs.json")) \
            and not os.path.islink(thumbs):
        rest.append(thumbs)
    # chain.json says whose folder this is and how its movie was made
    record = os.path.join(root, "chain.json")
    movie = plan.read_json(record).get("movie") or {}
    names = [os.path.basename(root) + "_upscaled" + e for e in (".mp4", ".mov")]
    if os.path.isfile(record) and not any(
            os.path.isfile(os.path.join(root, n))
            for n in names + [str(movie.get("file") or names[0])]):
        rest.append(record)
    return found, rest, root


_STASHED = re.compile(r"take_\d{3,}\.upscale")


def _tree_size(folder):
    total = 0
    for here, _, names in os.walk(folder):
        for name in names:
            try:
                total += os.path.getsize(os.path.join(here, name))
            except OSError:
                pass
    return total


def upscales_size(chain, out=""):
    """What Clear upscales would delete: {"upscales": how many, "rest":
    other files of theirs, "bytes"}."""
    with _LOCK:
        found, rest, _ = _upscale_folders(chain, out)
    return {"upscales": len(found), "rest": len(rest),
            "bytes": sum(map(_tree_size, found))}


def clear_upscales(chain, out=""):
    """Delete every clip's upscale: latents, frames and videos. The upscaled
    movie, saved copies and the low-res chain stay. {"removed": how many,
    "locked": files Windows had open, left for the next time}."""
    from . import nexus_registry as reg
    if not chain or chain != reg.clean_folder(chain):
        raise ValueError("Confirm the chain folder before clearing it.")
    with _LOCK:
        removed = locked = 0
        found, rest, root = _upscale_folders(chain, out)
        for folder in found:
            stuck = _delete_tree(folder)
            if os.path.isdir(folder):
                locked += max(1, stuck)
            else:
                removed += 1
        for path in rest if not locked else ():
            if os.path.isdir(path):
                locked += _delete_tree(path)
                continue
            try:
                _remove(path)
            except OSError:
                locked += 1
        try:
            os.rmdir(root)      # only when nothing is left in it
        except OSError:
            pass
    if locked:
        log.warning("[Nexus] Clear upscales: %d file(s) were in use and stay "
                    "until the next Clear", locked)
    return {"removed": removed, "locked": locked}


_CLIP_FILE = re.compile(r"clip_\d{5}(?:\.mp4|%s|%s)" % (
    re.escape(JOIN_EXT), re.escape(END_EXT)))


def _clear_videos(chain):
    """Delete the clip videos and what is kept beside them. Left behind, the
    next film's chain movie would carry on into them. (clip videos deleted,
    files in use and left)."""
    folder = chain_video_dir(chain)
    videos = locked = 0
    for name in (os.listdir(folder) if os.path.isdir(folder) else ()):
        if not _CLIP_FILE.fullmatch(name):
            continue
        path = os.path.join(folder, name)
        try:
            _remove(path)
        except OSError:
            gc.collect()
            try:
                _remove(path)
            except OSError:
                locked += 1
                log.warning("[Nexus] Clear: %s is in use and stays until the "
                            "next Clear", name)
                continue
        videos += name.endswith(".mp4")
    try:
        os.rmdir(folder)        # only when nothing is left in it
    except OSError:
        pass
    return videos, locked


def clear_takes(chain):
    """Delete every take of the chain. The chain's own clip videos stay.
    {"removed": clips whose takes were cleared, "locked": files Windows had
    open (a video playing, or just streamed), left behind. They go the next
    time Clear runs, since the folder is deleted again then."""
    with _LOCK:
        return _clear_takes(chain)


def _clear_takes(chain):
    folder = os.path.join(chain_video_dir(chain), TAKES_SUB)
    if not os.path.isdir(folder):
        return {"removed": 0, "locked": 0}
    n = sum(1 for d in os.listdir(folder)
            if os.path.isdir(os.path.join(folder, d)))
    locked = _delete_tree(folder)
    if locked:
        log.warning("[Nexus] Clear: %d take file(s) were in use and stay "
                    "until the next Clear", locked)
    return {"removed": n, "locked": locked}


# ---------------------------------------------------------------------------
# viewer: list, probe, save
# ---------------------------------------------------------------------------

def list_output_videos():
    root = output_dir()
    if not os.path.isdir(root):
        return []
    # One pass of os.scandir: on Windows a file's size and time come with
    # the folder listing, so no file is opened. Takes folders and the
    # frames Chain Upscale keeps (a "frames" folder beside a manifest.json,
    # thousands of pictures) are not walked into.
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
                if e.is_dir(follow_symlinks=False):
                    if e.name == TAKES_SUB or (e.name == "frames"
                                               and "manifest.json" in names):
                        continue
                    todo.append(e.path)
                    continue
                name = e.name
                if not name.lower().endswith(VIDEO_EXTS) \
                        or ".part." in name or ".partial" in name:
                    continue
                st = e.stat()
            except OSError:
                continue
            rel = os.path.relpath(here, root)
            found.append({"filename": name,
                          "subfolder": "" if rel == "." else
                          rel.replace(os.sep, "/"),
                          "size_bytes": int(st.st_size),
                          "mtime": float(st.st_mtime)})
    found.sort(key=lambda r: r["mtime"], reverse=True)
    return found[:LIST_CAP]


def probe(path):
    """What the scene bar shows about a video file."""
    import av
    with open_media(path) as container:
        vs = next((s for s in container.streams if s.type == "video"), None)
        has_audio = any(s.type == "audio" for s in container.streams)
        if vs is None:
            raise ValueError("No video in %s." % os.path.basename(path))
        fps = float(vs.average_rate) if vs.average_rate else (
            float(vs.base_rate) if vs.base_rate else 24.0)
        duration = (float(container.duration) / 1000000.0
                    if container.duration else 0.0)
        frames = int(vs.frames) if vs.frames else max(
            0, int(round(duration * fps)))
        return {"width": int(vs.codec_context.width or 0),
                "height": int(vs.codec_context.height or 0),
                "fps": fps, "frames": frames, "duration_s": duration,
                "codec": vs.codec_context.name or "",
                "format": os.path.splitext(path)[1].lstrip(".").lower()
                or "mp4",
                "size_bytes": os.path.getsize(path),
                "has_audio": has_audio}


def save_copies(videos, prefix=KEEP_PREFIX):
    """Save: copy each video into output/video/nexus/kept, numbered, so a
    take survives its clip's takes being trimmed or cleared."""
    import folder_paths
    out = output_dir()
    folder, name, counter, sub, _ = folder_paths.get_save_image_path(
        prefix, out, 0, 0)
    os.makedirs(folder, exist_ok=True)
    saved, skipped = [], []
    for item in videos or []:
        if not isinstance(item, dict):
            continue
        src = output_file(item.get("subfolder"), item.get("filename"))
        if not src:
            skipped.append({"source": str(item.get("filename") or ""),
                            "reason": "No longer on disk."})
            continue
        ext = os.path.splitext(src)[1].lstrip(".") or "mp4"
        while True:
            out_name = "%s_%05d_.%s" % (name, counter, ext)
            dest = os.path.join(folder, out_name)
            counter += 1
            if not os.path.exists(dest):
                break
        shutil.copy2(src, dest)
        saved.append({"source": str(item.get("filename")),
                      "filename": out_name, "subfolder": sub,
                      "type": "output", "size_kb": round(
                          os.path.getsize(dest) / 1024),
                      "path": ("%s/%s" % (sub, out_name)) if sub
                      else out_name})
    return {"saved": saved, "skipped": skipped}


def _next_path(sub, prefix, ext):
    folder = os.path.join(output_dir(), *sub.split("/"))
    os.makedirs(folder, exist_ok=True)
    used = set()
    pat = re.compile(r"^%s(\d+)\." % re.escape(prefix))
    for name in os.listdir(folder):
        m = pat.match(name)
        if m:
            used.add(int(m.group(1)))
    n = 1
    while n in used:
        n += 1
    return os.path.join(folder, "%s%05d.%s" % (prefix, n, ext))


# ---------------------------------------------------------------------------
# encoders
# ---------------------------------------------------------------------------

_COPY_CONTAINER = {
    "h264": "mp4", "avc1": "mp4", "hevc": "mp4", "h265": "mp4",
    "hev1": "mp4", "hvc1": "mp4", "vp8": "webm", "vp9": "webm",
    "av1": "webm", "ffv1": "mkv", "prores": "mov",
}
_CONTAINER_CODECS = {
    "mp4": ("h264", "avc1", "hevc", "h265", "hev1", "hvc1", "av1"),
    "webm": ("vp8", "vp9", "av1"),
    "mkv": ("h264", "hevc", "vp8", "vp9", "av1", "ffv1", "prores"),
    "mov": ("h264", "hevc", "prores"),
}


def _canonical(name):
    n = (name or "").lower()
    for prefix in ("libvpx-", "libsvt", "lib"):
        if n.startswith(prefix):
            n = n[len(prefix):]
            break
    return {"avc1": "h264", "h265": "hevc", "hev1": "hevc", "hvc1": "hevc",
            "av01": "av1", "x264": "h264", "x265": "hevc"}.get(n, n)


def _movie_container(codec, src_path=None):
    c = _canonical(codec)
    ext = os.path.splitext(src_path or "")[1].lstrip(".").lower()
    if c in _CONTAINER_CODECS.get(ext, ()):
        return ext
    return _COPY_CONTAINER.get(c) or "mkv"


def _gpu_name(codec):
    from .video_out import gpu_encoders
    name = {"h264": "h264_nvenc", "hevc": "hevc_nvenc"}.get(_canonical(codec))
    try:
        return name if name and name in gpu_encoders() else None
    except Exception:
        return None


def _profile(codec, gpu=False):
    """(encoder, pixel format, options, bit_rate) for a re-encode in the
    same codec. GPU (NVENC) when asked and it works here."""
    c = _canonical(codec)
    if gpu:
        name = _gpu_name(c)
        if name:
            return name, "yuv420p", {"preset": "p5", "tune": "hq",
                                     "rc": "constqp", "qp": "18"}, 0
    if c == "hevc":
        return "libx265", "yuv420p", {"crf": "18", "preset": "veryfast"}, None
    if c == "vp9":
        return "libvpx-vp9", "yuv420p", {"crf": "32"}, 0
    if c == "vp8":
        return "libvpx", "yuv420p", {"crf": "32"}, 0
    if c == "av1":
        return "libsvtav1", "yuv420p", {"crf": "32", "preset": "8"}, 0
    if c == "ffv1":
        return "ffv1", "bgr0", {}, None
    if c == "prores":
        return "prores_ks", "yuv422p10le", {"profile": "3"}, None
    return "libx264", "yuv420p", {"crf": "18", "preset": "veryfast"}, None


def _audio_codec(video_codec, ext):
    c = _canonical(video_codec)
    if c == "ffv1":
        return "flac", None
    if c == "prores":
        return "pcm_s16le", None
    if ext == "webm" or c in ("vp9", "vp8"):
        return "libopus", 48000
    return "aac", None


def _with_gpu_fallback(work, gpu, what):
    """Run work(gpu) on the GPU when asked; any failure that is not a
    plain input error runs it again on the CPU."""
    if gpu:
        try:
            info = work(True)
            info.setdefault("encoder", "gpu")
            return info
        except ValueError:
            raise
        except Exception as e:
            log.warning("[Nexus] %s on the GPU failed (%r), using the CPU.",
                        what, e)
    info = work(False)
    info.setdefault("encoder", "cpu")
    return info


# ---------------------------------------------------------------------------
# Clip: cut in to out
# ---------------------------------------------------------------------------

def _frame_time(frame, stream):
    if getattr(frame, "time", None) is not None:
        return float(frame.time)
    if frame.pts is None or stream.time_base is None:
        return None
    return float(frame.pts * stream.time_base)


def cut_video(src, start_s, end_s, gpu=True):
    """Clip: frames from start_s up to end_s into a new numbered file in
    output/video/nexus/cuts. Decoded and encoded again (H.264 + AAC), so
    any frame can be the first."""
    start_s, end_s = max(0.0, float(start_s)), float(end_s)
    if end_s <= start_s:
        raise ValueError("Clip out has to be after clip in.")
    dst = _next_path(CUTS_SUB, "cut_", "mp4")

    def work(on_gpu):
        _remove(dst)
        try:
            return _cut_once(src, dst, start_s, end_s, on_gpu)
        except Exception:
            _remove(dst)
            raise

    info = _with_gpu_fallback(work, gpu and bool(_gpu_name("h264")), "Clip")
    info["path"] = dst
    return info


def _cut_once(src, dst, start_s, end_s, gpu):
    import av
    from fractions import Fraction
    with open_media(src) as inn:
        v_in = next((s for s in inn.streams if s.type == "video"), None)
        a_in = next((s for s in inn.streams if s.type == "audio"), None)
        if v_in is None:
            raise ValueError("No video in %s." % os.path.basename(src))
        rate = v_in.average_rate or v_in.base_rate or 24
        fps = Fraction(rate).limit_denominator(1001)
        src_fps = float(fps)
        tb = Fraction(1, int(round(src_fps)) or 24)
        width = int(v_in.codec_context.width or 0)
        height = int(v_in.codec_context.height or 0)
        encoder, pix, opts, bit_rate = _profile("h264", gpu)
        with av.open(dst, mode="w") as out:
            v_out = out.add_stream(encoder, rate=fps)
            v_out.width, v_out.height, v_out.pix_fmt = width, height, pix
            v_out.time_base = tb
            v_out.options = dict(opts)
            if bit_rate is not None:
                v_out.bit_rate = bit_rate
            a_out = resampler = None
            if a_in is not None:
                a_rate = int(a_in.codec_context.sample_rate or 48000)
                layout = (a_in.codec_context.layout.name
                          if a_in.codec_context.layout else "stereo")
                a_out = out.add_stream("aac", rate=a_rate, layout=layout)
                resampler = av.AudioResampler(format="fltp", layout=layout,
                                              rate=a_rate)
            try:
                inn.seek(int(start_s * av.time_base), backward=True)
            except Exception:
                pass
            frames = a_pts = 0
            video_done, audio_done = False, a_in is None
            streams = [v_in] + ([a_in] if a_in is not None else [])
            for packet in inn.demux(*streams):
                if packet.dts is None and packet.pts is None and packet.size:
                    continue
                try:
                    decoded = packet.decode()
                except Exception:
                    continue
                for frame in decoded:
                    if packet.stream.type == "video":
                        if video_done:
                            continue
                        t = _frame_time(frame, v_in)
                        if t is None or t < start_s - 1e-6:
                            continue
                        if t >= end_s - 1e-6:
                            video_done = True
                            continue
                        f = frame.reformat(width=width, height=height,
                                           format=pix)
                        f.pts, f.time_base = frames, tb
                        frames += 1
                        for pkt in v_out.encode(f):
                            out.mux(pkt)
                    elif a_out is not None:
                        if audio_done:
                            continue
                        t = _frame_time(frame, a_in)
                        if t is None or t < start_s - 1e-6:
                            continue
                        if t >= end_s - 1e-6:
                            audio_done = True
                            continue
                        for f in (resampler.resample(frame) or []):
                            f.pts = a_pts
                            a_pts += f.samples
                            for pkt in a_out.encode(f):
                                out.mux(pkt)
                if video_done and audio_done:
                    break
            for pkt in v_out.encode(None):
                out.mux(pkt)
            if a_out is not None:
                for pkt in a_out.encode(None):
                    out.mux(pkt)
    if frames <= 0:
        raise ValueError("No frames between clip in and clip out.")
    return {"frames": frames, "fps": src_fps,
            "duration_s": frames / src_fps if src_fps else 0.0,
            "size_bytes": os.path.getsize(dst)}


# ---------------------------------------------------------------------------
# movies: sound
# ---------------------------------------------------------------------------

_SEAM_PRE_MS = 10.0     # rebuilt at the end of the outgoing clip
_SEAM_POST_MS = 26.0    # rebuilt at the start of the incoming clip


def _decode_audio(path, layout, rate):
    """A clip's whole sound as float32 (channels, samples), or None."""
    import av
    import numpy as np
    chunks = []
    with open_media(path) as container:
        a_in = next((s for s in container.streams if s.type == "audio"), None)
        if a_in is None:
            return None
        resampler = av.AudioResampler(format="fltp", layout=layout, rate=rate)
        for frame in container.decode(a_in):
            for f in (resampler.resample(frame) or []):
                chunks.append(f.to_ndarray())
        try:
            for f in (resampler.resample(None) or []):
                chunks.append(f.to_ndarray())
        except Exception:
            pass
    if not chunks:
        return None
    return np.concatenate(chunks, axis=1).astype(np.float32, copy=False)


def _fit(arr, n):
    import numpy as np
    if n <= 0:
        return arr[:, :0]
    have = int(arr.shape[1])
    if have > n:
        return arr[:, :n]
    if have < n:
        return np.concatenate(
            [arr, np.zeros((arr.shape[0], n - have), np.float32)], axis=1)
    return arr


def repair_seam(a, b, rate):
    """Video Oasis Viewer's join for clips with nothing in common: the
    samples either side of the cut rebuilt from both clips' own sound
    played backwards and crossfaded, so the splice cannot click. Left
    alone when a clip is too short or a side is silent."""
    import numpy as np
    npre = max(1, int(round(_SEAM_PRE_MS * rate / 1000.0)))
    npost = max(1, int(round(_SEAM_POST_MS * rate / 1000.0)))
    n = npre + npost
    la, lb = int(a.shape[1]), int(b.shape[1])
    if la < npre + n or lb < npost + n:
        return a, b
    if not np.any(a[:, -(npre + n):]) or not np.any(b[:, :npost + n]):
        return a, b
    donor_a = a[:, la - npre - n:la - npre][:, ::-1]
    donor_b = b[:, npost:npost + n][:, ::-1]
    t = np.linspace(0.0, 1.0, n, dtype=np.float32)
    seam = donor_a * np.sqrt(1.0 - t)[None, :] + donor_b * np.sqrt(t)[None, :]
    a, b = a.copy(), b.copy()
    a[:, la - npre:] = seam[:, :npre]
    b[:, :npost] = seam[:, npre:]
    return a, b


def chain_join(a, b, join, rate):
    """Motion Context's join: a's last samples fade into the next clip's
    own sound of the same moment (join), with the same raised-cosine curve
    as the upscale movie. Nothing reversed, the length is unchanged."""
    import numpy as np
    fade = min(int(join.shape[1]), int(a.shape[1]))
    join = join[:a.shape[0], -fade:]
    t = (np.arange(fade, dtype=np.float32) + 0.5) / fade
    rise = (0.5 - 0.5 * np.cos(np.pi * t)).astype(np.float32)
    a = a.copy()
    a[:, -fade:] = a[:, -fade:] * (1.0 - rise)[None, :] + join * rise[None, :]
    return a, b


def _encode_audio(out, stream, arr, pts):
    import av
    import numpy as np
    ctx = stream.codec_context
    layout, rate = ctx.layout.name, ctx.sample_rate
    size = ctx.frame_size or 1024
    fmt = getattr(getattr(ctx, "format", None), "name", None) or "fltp"
    # one converter for the whole sound, when the codec wants another
    # sample format (same rate, so it holds nothing back between blocks)
    rs = av.AudioResampler(format=fmt, layout=layout, rate=rate) \
        if fmt != "fltp" else None
    i, total = 0, int(arr.shape[1])
    while i < total:
        block = np.ascontiguousarray(arr[:, i:i + size])
        frame = av.AudioFrame.from_ndarray(block, format="fltp", layout=layout)
        frame.sample_rate, frame.pts = rate, pts
        n = int(block.shape[1])
        pts += n
        i += n
        frames = list(rs.resample(frame) or []) if rs is not None else [frame]
        for f in frames:
            if f.pts is None:
                f.pts = frame.pts
            for packet in stream.encode(f):
                out.mux(packet)
    if rs is not None:
        try:
            tail = list(rs.resample(None) or [])
        except Exception:
            tail = []
        for f in tail:
            for packet in stream.encode(f):
                out.mux(packet)
    return pts


class _SeamWriter:
    """Encodes the sound one clip behind, so each join can be rebuilt with
    the next clip's start in hand. join(a, b, k) gets the outgoing and
    incoming sound and the incoming clip's place (1 for the second)."""

    def __init__(self, out, stream, rate, join):
        self.out, self.stream, self.rate, self.join = out, stream, rate, join
        self.pending, self.pts, self.k = None, 0, 0

    def add(self, arr):
        if self.pending is not None:
            self.k += 1
            prev, arr = self.join(self.pending, arr, self.k)
            self.pts = _encode_audio(self.out, self.stream, prev, self.pts)
        self.pending = arr

    def close(self):
        if self.pending is not None:
            self.pts = _encode_audio(self.out, self.stream, self.pending,
                                     self.pts)
            self.pending = None
        for packet in self.stream.encode(None):
            self.out.mux(packet)


def _clip_sound(probe, frames, stream, layout, rate):
    """One clip's sound, exactly as long as its picture; silence for a
    clip with none."""
    import numpy as np
    n = int(round(float(frames) / float(probe["fps"]) * rate)) \
        if probe["fps"] else 0
    arr = _decode_audio(probe["path"], layout, rate) \
        if probe["has_audio"] else None
    if arr is None:
        return np.zeros((len(stream.codec_context.layout.channels),
                         max(0, n)), np.float32)
    return _fit(arr[:, int(round(probe.get("lead", 0) * rate)):], n)


# ---------------------------------------------------------------------------
# movies: picture
# ---------------------------------------------------------------------------

def _probe_inputs(paths):
    import av
    from fractions import Fraction
    if len(paths) < 2:
        raise ValueError("A movie needs at least two clips.")
    probes, ref = [], None
    for p in paths:
        with open_media(p) as c:
            v = next((s for s in c.streams if s.type == "video"), None)
            a = next((s for s in c.streams if s.type == "audio"), None)
            if v is None:
                raise ValueError("%s has no video." % os.path.basename(p))
            rate = v.average_rate or v.base_rate or 24
            frac = Fraction(rate).limit_denominator(1001)
            duration = float(c.duration) / 1000000.0 if c.duration else 0.0
            pr = {"path": p, "width": int(v.codec_context.width or 0),
                  "height": int(v.codec_context.height or 0),
                  "codec": v.codec_context.name or "", "fps": float(frac),
                  "fps_frac": frac, "duration_s": duration,
                  "frames": int(v.frames) if v.frames else max(
                      0, int(round(duration * float(frac)))),
                  "has_audio": a is not None,
                  "audio_rate": a.codec_context.sample_rate if a else 0,
                  "audio_layout": a.codec_context.layout.name if a else "",
                  "extradata": bytes(v.codec_context.extradata or b"")}
        if ref is None:
            ref = pr
        elif (pr["width"], pr["height"]) != (ref["width"], ref["height"]) \
                or abs(pr["fps"] - ref["fps"]) > 0.01:
            raise ValueError(
                "%s does not match %s: %dx%d at %.2f fps against %dx%d at "
                "%.2f fps. One movie needs one size and frame rate."
                % (os.path.basename(p), os.path.basename(ref["path"]),
                   pr["width"], pr["height"], pr["fps"], ref["width"],
                   ref["height"], ref["fps"]))
        probes.append(pr)
    return probes, ref


def _copy_ok(probes):
    ref = probes[0]
    if not _COPY_CONTAINER.get(_canonical(ref["codec"])):
        return False
    return all(p["codec"] == ref["codec"] and p["extradata"] == ref["extradata"]
               for p in probes[1:])


def _audio_params(probes, use_audio):
    if not use_audio:
        return None
    for p in probes:
        if p["has_audio"]:
            return {"rate": p["audio_rate"] or 48000,
                    "layout": p["audio_layout"] or "stereo"}
    return None


def _add_audio(out, path, params, codec):
    ext = os.path.splitext(path)[1].lstrip(".").lower()
    name, fixed = _audio_codec(codec, ext)
    rate = fixed or int(params["rate"])
    return out.add_stream(name, rate=rate, layout=params["layout"]), rate


def _song_stream(out, path, sound, codec):
    """The stream for one unbroken piece of an audio track."""
    a_out, rate = _add_audio(out, path, {"rate": sound[1],
                                         "layout": "stereo"}, codec)
    if rate != int(sound[1]):
        raise ValueError("A %s movie cannot hold sound at %d Hz."
                         % (codec, int(sound[1])))
    if a_out.codec_context.name == "aac":
        from .nexus_song import KBPS
        a_out.bit_rate = KBPS * 1000
    return a_out


def _write_song(out, a_out, sound, frames, fps):
    """The track's piece, exactly as long as the picture."""
    _encode_audio(out, a_out, _fit(sound[0], int(round(
        frames / float(fps) * int(sound[1])))), 0)
    for packet in a_out.encode(None):
        out.mux(packet)


def _copy_concat(probes, path, use_audio, join, sound=None):
    """Joined by copying the compressed picture: every clip shares codec
    and encoder settings, so nothing is decoded. sound is one unbroken
    (wave, rate) for the whole movie instead of the clips' own."""
    import av
    params = None if sound else _audio_params(probes, use_audio)
    counts = []
    with open_media(probes[0]["path"]) as tmpl_c:
        tmpl = next(s for s in tmpl_c.streams if s.type == "video")
        with av.open(path, mode="w") as out:
            try:
                v_out = out.add_stream_from_template(tmpl)
            except AttributeError:
                v_out = out.add_stream(template=tmpl)
            if _canonical(probes[0]["codec"]) == "hevc":
                try:
                    v_out.codec_tag = "hvc1"
                except Exception:
                    pass
            seam = None
            if sound:
                a_out = _song_stream(out, path, sound, probes[0]["codec"])
            if params:
                a_out, rate = _add_audio(out, path, params, probes[0]["codec"])
                params = dict(params, rate=rate)
                seam = _SeamWriter(out, a_out, rate,
                                   lambda a, b, k: join(a, b, k, rate))
            offset = 0
            for pr in probes:
                with open_media(pr["path"]) as inn:
                    v_in = next(s for s in inn.streams if s.type == "video")
                    first = None
                    last_end = 0
                    n = 0
                    for packet in inn.demux(v_in):
                        if packet.dts is None:
                            continue
                        pts = packet.pts if packet.pts is not None \
                            else packet.dts
                        if first is None:
                            first = pts
                        packet.stream = v_out
                        if packet.pts is not None:
                            packet.pts = packet.pts - first + offset
                        packet.dts = packet.dts - first + offset
                        if packet.duration:
                            last_end = max(last_end,
                                           packet.pts + packet.duration)
                        if packet.size:
                            n += 1
                        out.mux(packet)
                    offset = last_end if last_end > 0 else offset
                counts.append(pr["frames"] or n)
                if seam is not None:
                    # the sound is read from its own handle: the loop above
                    # ran this one to the end and it does not rewind
                    seam.add(_clip_sound(pr, counts[-1], a_out,
                                         params["layout"], params["rate"]))
            if seam is not None:
                seam.close()
            if sound:
                _write_song(out, a_out, sound, sum(counts), probes[0]["fps"])
    return {"how": "copied", "frames": sum(counts), "counts": counts}


def _encode_concat(probes, path, use_audio, join, gpu, sound=None):
    """Joined by decoding every clip and encoding again in the first
    clip's codec: for clips encoded differently (a cut among them)."""
    import av
    from fractions import Fraction
    ref = probes[0]
    fps = ref["fps_frac"]
    tb = Fraction(1, int(round(ref["fps"])) or 24)
    params = None if sound else _audio_params(probes, use_audio)
    encoder, pix, opts, bit_rate = _profile(ref["codec"], gpu)
    counts = []
    with av.open(path, mode="w") as out:
        v_out = out.add_stream(encoder, rate=fps)
        v_out.width, v_out.height, v_out.pix_fmt = (ref["width"],
                                                    ref["height"], pix)
        v_out.time_base = tb
        if opts:
            v_out.options = dict(opts)
        if bit_rate is not None:
            v_out.bit_rate = bit_rate
        if _canonical(ref["codec"]) == "hevc" \
                and path.lower().endswith((".mp4", ".mov")):
            try:
                v_out.codec_tag = "hvc1"
            except Exception:
                pass
        seam = None
        if sound:
            a_out = _song_stream(out, path, sound, ref["codec"])
        if params:
            a_out, rate = _add_audio(out, path, params, ref["codec"])
            params = dict(params, rate=rate)
            seam = _SeamWriter(out, a_out, rate,
                               lambda a, b, k: join(a, b, k, rate))
        pts = 0
        for pr in probes:
            written = 0
            with open_media(pr["path"]) as inn:
                v_in = next(s for s in inn.streams if s.type == "video")
                for frame in inn.decode(v_in):
                    f = frame.reformat(width=ref["width"],
                                       height=ref["height"], format=pix)
                    f.pts, f.time_base = pts, tb
                    pts += 1
                    written += 1
                    for pkt in v_out.encode(f):
                        out.mux(pkt)
            counts.append(written or pr["frames"])
            if seam is not None:
                seam.add(_clip_sound(pr, counts[-1], a_out, params["layout"],
                                     params["rate"]))
        for pkt in v_out.encode(None):
            out.mux(pkt)
        if seam is not None:
            seam.close()
        if sound:
            _write_song(out, a_out, sound, pts, ref["fps"])
    return {"how": "encoded", "frames": pts, "counts": counts}


def _build_movie(paths, dst, use_audio, gpu, join, probed=None, sound=None):
    """Write the movie to dst (beside it first, then swapped in). Copies
    the picture when it can, encodes it again when it cannot. probed is
    _probe_inputs(paths) when the caller already has it. sound: one
    unbroken (wave, rate) for the whole movie instead of the clips' own."""
    probes, ref = probed or _probe_inputs(paths)
    ext = os.path.splitext(dst)[1]
    part = dst[:-len(ext)] + ".partial" + ext
    info = None
    if _copy_ok(probes):
        try:
            _remove(part)
            info = _copy_concat(probes, part, use_audio, join, sound)
        except Exception as e:
            log.info("[Nexus] Movie: copying the clips failed (%r), "
                     "encoding them again.", e)
            _remove(part)
    if info is None:
        def work(on_gpu):
            _remove(part)
            try:
                return _encode_concat(probes, part, use_audio, join, on_gpu,
                                      sound)
            except Exception:
                _remove(part)
                raise
        info = _with_gpu_fallback(work, gpu and bool(_gpu_name(ref["codec"])),
                                  "Movie")
    _replace(part, dst)
    info["fps"] = ref["fps"]
    info["duration_s"] = info["frames"] / ref["fps"] if ref["fps"] else 0.0
    info["size_bytes"] = os.path.getsize(dst)
    joins, at = [], 0
    for c in info["counts"][:-1]:
        at += c
        joins.append(at)
    info["joins"] = joins
    info["path"] = dst
    return info


def create_movie(paths, use_audio=True, gpu=True):
    """Create Movie: saved clips end to end into a new numbered file in
    output/video/nexus/movies, in the first clip's codec."""
    probed = _probe_inputs(paths)
    ext = _movie_container(probed[1]["codec"], probed[1]["path"])
    dst = _next_path(MOVIES_SUB, "movie_", ext)
    return _build_movie(paths, dst, use_audio, gpu,
                        lambda a, b, k, rate: repair_seam(a, b, rate), probed)


def chain_clip_videos(chain):
    """The chain's clip videos from clip 1 on, stopping at the first gap."""
    paths, k = [], 1
    while os.path.isfile(clip_video(chain, k)):
        paths.append(clip_video(chain, k))
        k += 1
    return paths


def _movie_snapshot(chain, work, use_audio):
    """Called under _LOCK. Capture clip membership, audio and video together.
    Returns (videos, joins, whether the last video is the last clip's
    ending)."""
    paths = chain_clip_videos(chain)
    if len(paths) < 2:
        raise ValueError(
            "The chain movie needs clips 1 and 2 of %s. %s"
            % (_clean(chain), "Only clip 1 is made so far." if paths else
               "No clip videos are made yet."))
    joins = [None]  # no incoming seam for clip 1
    if use_audio:
        joins.extend(load_join(join_path(p)) for p in paths[1:])
        missing = [k + 1 for k in range(1, len(paths)) if joins[k] is None]
        if missing:
            raise ValueError(
                "Clip %s of %s has no join sound. Make %s again."
                % (", ".join(map(str, missing)), _clean(chain),
                   "it" if len(missing) == 1 else "them"))
    copies = []
    for path in paths:
        dst = os.path.join(work, os.path.basename(path))
        _link_or_copy(path, dst)
        copies.append(dst)
    ending = end_path(paths[-1])
    ended = os.path.isfile(ending)
    if ended:
        dst = os.path.join(work, os.path.basename(ending))
        _link_or_copy(ending, dst)
        copies.append(dst)
    return copies, joins, ended


def chain_movie(chain, use_audio=True, gpu=True):
    """The chain movie: clip 1 to the last clip in a row, each clip's sound
    fading into the next one's own at the join, or the audio track the
    chain was made over in one unbroken piece. The last clip keeps the
    ending Geiru drop cut from it."""
    import folder_paths
    from . import nexus_song as tracks
    with work_dirs.folder(folder_paths.get_temp_directory(),
                          "nexus_movie_") as work:
        with _LOCK:
            paths, joins, ended = _movie_snapshot(chain, work, use_audio)
            rows = tracks.report(_clean(chain)) if use_audio else []

        def join(a, b, k, rate):
            if k < len(joins):
                return chain_join(a, b, joins[k], rate)
            # the ending, joined with the sound kept before its start
            lead = _decode_audio(paths[k], "stereo", rate)
            if lead is None:
                return a, b
            end = int(round(END_LEAD / 24.0 * rate))
            fade = int(round(FADE_MS * rate / 1000.0))
            return chain_join(a, b, lead[:, end - fade:end], rate)

        # Reading and encoding can take minutes. The movie is made from the
        # copies taken above, so a new take or render can replace a clip
        # meanwhile without changing the movie.
        with _MOVIE_LOCK:
            probed = _probe_inputs(paths)
            if ended:
                probed[0][-1]["lead"] = END_LEAD / 24.0
            sound = tracks.movie_sound(rows, sum(
                p["frames"] for p in probed[0]))
            ext = _movie_container(probed[1]["codec"], paths[0])
            dst = os.path.join(chain_video_dir(chain), CHAIN_MOVIE + "." + ext)
            info = _build_movie(paths, dst, use_audio, gpu, join, probed,
                                sound)
    if ended:
        info["joins"] = info["joins"][:-1]      # not a join
    info["clips"] = len(paths) - ended
    log.info("[Nexus] Chain movie of %s: %d clips, %d frames (%s).",
             _clean(chain), info["clips"], info["frames"], info["how"])
    return info


# ---------------------------------------------------------------------------
# preview copies and frames (Motion Context's own helpers)
# ---------------------------------------------------------------------------

def preview_copy(src, gpu=True):
    """A browser-friendly H.264 copy of src in temp, made once per
    version of the file. Returns its /view address."""
    import folder_paths
    from .video_out import PREVIEW_SUBDIR, make_preview, preview_name
    folder = os.path.join(folder_paths.get_temp_directory(), PREVIEW_SUBDIR)
    os.makedirs(folder, exist_ok=True)
    name = preview_name(src)
    make_preview(src, os.path.join(folder, name), gpu)
    return {"filename": name, "subfolder": PREVIEW_SUBDIR, "type": "temp"}


def frame_png(src, frame):
    from .video_out import grab_frame
    return grab_frame(src, int(frame))
