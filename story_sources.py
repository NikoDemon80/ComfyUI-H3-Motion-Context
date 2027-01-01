"""Where the Story node gets what it needs, with no wires: everything is
read from the run's own workflow (the API prompt ComfyUI hands every node,
or the panel sends) and from files on disk.

  chain     Motion Context's Save Latent: its folder and clip_index. The
            story is saved in that folder, next to the clips, as
            <name>_story.json. Without one, the story lives in ComfyUI's
            user folder under the name typed in the panel.
  timing    Motion Context's hold (context_length) and Geiru drop, and the
            H3 node's length, typed in or wired from a number node. The
            panel's values fill in what a workflow doesn't say.
  refs      the pictures wired into H3's Reference to Video node, followed
            back to their Load Image nodes, in H3's order.
  media     the reference videos and sounds wired into the same node,
            followed back to their files the same way.
  ending    frames from the end of the last clip:
              - Motion Context: the tail of the clip's saved latent,
                decoded with the workflow's own video VAE (the one wired
                into the H3 node), so no video has to be saved;
              - anything else: the newest video, or image sequence, this
                workflow wrote (saved or preview) since the clip was
                written, from ComfyUI's run history, or after a restart
                from the save nodes' folders.

Pictures for the LLM are JPEG bytes, longest side at most PIC_EDGE.
"""

import io
import logging
import os
import re
import time

from . import story_engine as eng
from .safe_paths import is_network, open_media, open_picture, outside

log = logging.getLogger("h3_motion_context")

SAVE_LATENT = "MiniMaxH3MotionContextSaveLatent"
MOTION_CONTEXT = "MiniMaxH3MotionContext"
REF_NODE = "MiniMaxH3ReferenceToVideo"
I2V_NODE = "MiniMaxH3ImageToVideo"
EMPTY_NODE = "EmptyMiniMaxH3LatentAV"
STORY_NODE = "MiniMaxH3MotionContextStory"
FPS = 24.0
PIC_EDGE = 768
END_COUNT = 5              # frames read from a clip's ending
END_SPAN = 2.0             # seconds they spread over
GEIRU = 17
VIDEO_EXT = (".mp4", ".webm", ".mkv", ".mov", ".gif", ".webp", ".avi")
IMAGE_EXT = (".png", ".jpg", ".jpeg")
CLIP_EXT = (".mp4", ".webm", ".mkv", ".mov", ".m4v", ".avi", ".gif")
SOUND_EXT = (".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac", ".opus") + CLIP_EXT
WATCH_COUNT = 6            # frames the LLM sees of a reference video
WATCH_MAX = 15.0           # seconds of it H3 can use
CYCLE_FRAMES = (0, 1, 5, 9, 13)   # frames from the first steps of a 5-step cycle


# ---------------------------------------------------------------------------
# reading the workflow
# ---------------------------------------------------------------------------

def nodes_of(graph, class_type):
    return [(nid, n) for nid, n in (graph or {}).items()
            if isinstance(n, dict) and n.get("class_type") == class_type]


def _literal(v):
    return not isinstance(v, list)


def value_of(graph, v, kinds, hops=8):
    """A setting's value: the value itself, or, when it's wired, the one held
    by the node at the other end (a number, text or on/off node), followed
    through nodes that only pass it on. None when it's only worked out while
    the workflow runs. A node holding several values is not guessed at."""
    def fits(x):
        return isinstance(x, kinds) and (bool in kinds or not isinstance(x, bool))
    while isinstance(v, list) and hops > 0:
        node = (graph or {}).get(str(v[0])) if v else None
        ins = (node or {}).get("inputs") or {}
        held = {k: x for k, x in ins.items() if not isinstance(x, list) and fits(x)}
        links = [x for x in ins.values() if isinstance(x, list)]
        if "value" in ins and ("value" in held or isinstance(ins["value"], list)):
            v = ins["value"]
        elif len(held) == 1 and not links:
            v = next(iter(held.values()))
        elif len(links) == 1 and len(ins) == 1:
            v = links[0]
        else:
            return None
        hops -= 1
    return v if fits(v) else None


def save_latent(graph):
    """{"prefix", "clip_index"} of the run's Motion Context Save Latent, or
    None. Several on different clips is refused: no telling which is this
    clip."""
    found = []
    for _, n in nodes_of(graph, SAVE_LATENT):
        ins = n.get("inputs") or {}
        prefix = value_of(graph, ins.get("filename_prefix"), (str,))
        idx = value_of(graph, ins.get("clip_index"), (int,))
        if prefix is not None and idx is not None:
            found.append({"prefix": prefix, "clip_index": idx})
    clips = {f["clip_index"] for f in found}
    if len(clips) > 1:
        raise RuntimeError("This workflow has Save Latent nodes on different clips (%s), "
                           "so the Story node can't tell which clip it is."
                           % ", ".join(map(str, sorted(clips))))
    return found[0] if found else None


def chain_paths(prefix):
    """(folder, name) of a Save Latent prefix under the output folder."""
    import folder_paths
    if outside(prefix, folder_paths.get_output_directory()):
        raise ValueError("Save Latent's folder has to be inside ComfyUI's output folder.")
    folder, name, _, _, _ = folder_paths.get_save_image_path(
        prefix, folder_paths.get_output_directory())
    return folder, name


def latent_path(folder, name, clip):
    return os.path.join(folder, "%s_%05d.safetensors" % (name, int(clip)))


def h3_frames(length):
    """The frames H3 really makes for a length: up to its 17n + 5 grid."""
    n = max(5, int(length))
    return n + (5 - n) % 17


def timing(graph, fallback):
    """{"frames", "fps", "held", "trim", "unread"} from the workflow, falling
    back to the panel's values for whatever it doesn't say. unread names the
    settings that are wired from something that only gives a number during
    the run, so the panel can ask for them."""
    out = {"frames": int(fallback.get("frames") or 124), "fps": FPS,
           "held": int(fallback.get("held") or 0), "trim": int(fallback.get("trim") or 0),
           "unread": []}
    mc = nodes_of(graph, MOTION_CONTEXT)
    if mc:
        ins = mc[0][1].get("inputs") or {}
        held = value_of(graph, ins.get("context_length"), (int, str))
        try:
            out["held"] = int(str(held))
        except ValueError:
            if "context_length" in ins:
                out["unread"].append("Held")
        drop = value_of(graph, ins.get("geiru_drop"), (bool, int))
        if drop is not None:
            out["trim"] = GEIRU if drop else 0
        elif "geiru_drop" in ins:
            out["unread"].append("Trimmed")
    else:
        out["fps"] = float(fallback.get("fps") or FPS)
    for cls in (REF_NODE, I2V_NODE, EMPTY_NODE):
        for _, n in nodes_of(graph, cls):
            ins = n.get("inputs") or {}
            if "length" not in ins:
                continue
            length = value_of(graph, ins["length"], (int,))
            if length is not None and length > 0:
                out["frames"] = h3_frames(length)
            else:
                out["unread"].append("Frames")
            return out
    return out


def mode(graph):
    """"ref" for H3's Reference to Video node, "fl" for its First / Last
    node, else "t2v"."""
    if nodes_of(graph, REF_NODE):
        return "ref"
    return "fl" if nodes_of(graph, I2V_NODE) else "t2v"


def keyframe_files(graph):
    """Input-folder file names of the first and last frames wired into H3's
    First / Last node: {"first": name or None, "last": name or None}. A
    frame that doesn't come from a Load Image node is None."""
    out = {"first": None, "last": None}
    for _, n in nodes_of(graph, I2V_NODE):
        ins = n.get("inputs") or {}
        for key in out:
            link = ins.get(key + "_frame")
            if isinstance(link, list):
                out[key] = _upstream_image(graph, link)
        break
    return out


def _upstream_image(graph, link, hops=8):
    """The file of the Load Image node an IMAGE link comes from, followed
    back through resizes and other picture nodes."""
    while isinstance(link, list) and hops > 0:
        node = graph.get(str(link[0])) or {}
        ins = node.get("inputs") or {}
        if node.get("class_type", "").startswith("LoadImage"):
            name = ins.get("image")
            return name if isinstance(name, str) else None
        nxt = None
        for key in ("image", "images", "pixels", "img"):
            if isinstance(ins.get(key), list):
                nxt = ins[key]
                break
        if nxt is None:            # a node that only passes one thing on
            links = [v for v in ins.values() if isinstance(v, list)]
            nxt = links[0] if len(links) == 1 else None
        link, hops = nxt, hops - 1
    return None


def ref_files(graph):
    """The reference pictures wired into H3's Reference to Video node, as
    [{"n", "name"}] in H3's order and numbering: every wired picture counts,
    the same one twice included. name is None for a picture that doesn't come
    from a Load Image node."""
    for _, n in nodes_of(graph, REF_NODE):
        picks = []
        for key, v in (n.get("inputs") or {}).items():
            m = re.search(r"ref_image_(\d+)$", key)
            if m and isinstance(v, list):
                picks.append((int(m.group(1)), v))
        if picks:
            return [{"n": i, "name": _upstream_image(graph, link)}
                    for i, (_, link) in enumerate(sorted(picks), start=1)]
    return []


def _upstream_file(graph, link, ext, hops=8):
    """(file name, the inputs of the node that loads it) for the video or
    sound a link comes from, followed back through nodes in between, or
    (None, {})."""
    while isinstance(link, list) and hops > 0:
        ins = (graph.get(str(link[0])) or {}).get("inputs") or {}
        for v in ins.values():
            if isinstance(v, str) and re.sub(r"\s*\[\w+\]$", "", v).lower().endswith(ext):
                return v, ins
        links = {k: v for k, v in ins.items() if isinstance(v, list)}
        link = next((links[k] for k in ("video", "audio", "images", "image", "frames")
                     if k in links), None) or \
            (next(iter(links.values())) if len(links) == 1 else None)
        hops -= 1
    return None, {}


def media_files(graph):
    """The reference videos and sounds wired into H3's Reference to Video
    node, as [{"kind": "Video" or "Audio", "n", "slot", "name", "load",
    "sound"}], numbered as H3 does: the videos' own sound counts first, so
    with one of those the first sound is <Audio 2>. slot counts the sounds
    alone. name is None when the file can't be found; load holds its
    loader's settings; sound is the number of a video's own soundtrack, 0
    when it isn't wired."""
    out = []
    for _, node in nodes_of(graph, REF_NODE):
        ins = node.get("inputs") or {}

        def wired(kind):
            return sorted((int(m.group(1)), v) for k, v in ins.items() if isinstance(v, list)
                          for m in [re.search(kind + r"_(\d+)$", k)] if m)
        tracks = {n for n, _ in wired("ref_video_audio")}
        heard = 0
        for i, (slot, link) in enumerate(wired("ref_video"), start=1):
            name, load = _upstream_file(graph, link, CLIP_EXT)
            heard += slot in tracks
            out.append({"kind": "Video", "n": i, "slot": 0, "name": name, "load": load,
                        "sound": heard if slot in tracks else 0})
        for i, (_, link) in enumerate(wired("ref_audio"), start=1):
            out.append({"kind": "Audio", "n": heard + i, "slot": i, "load": {}, "sound": 0,
                        "name": _upstream_file(graph, link, SOUND_EXT)[0]})
        if out:
            break
    return out


# ---------------------------------------------------------------------------
# pictures
# ---------------------------------------------------------------------------

def jpeg(img):
    """PIL image -> JPEG bytes, longest side at most PIC_EDGE."""
    from PIL import Image
    img = img.convert("RGB")
    w, h = img.size
    scale = PIC_EDGE / max(w, h)
    if scale < 1:
        img = img.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def input_jpeg(name):
    """An input-folder picture as JPEG bytes, or None when it's not there."""
    import folder_paths
    from PIL import ImageOps
    try:
        path = folder_paths.get_annotated_filepath(name)
    except Exception:
        return None
    if not path or not os.path.isfile(path):
        return None
    with open_picture(path) as im:
        return jpeg(ImageOps.exif_transpose(im))


def file_stamp(name):
    """A stamp for an input-folder file: its name, size and time. Another
    file, or a new one under the same name, gets another stamp. "" when it
    can't be found."""
    import folder_paths
    if is_network(name):
        return ""
    try:
        st = os.stat(folder_paths.get_annotated_filepath(name))
        return "%s:%d:%d" % (name, st.st_size, st.st_mtime_ns)
    except Exception:
        return ""


def _media_path(name):
    """A video named in the workflow, when it's inside ComfyUI's input,
    output or temp folder."""
    import folder_paths
    if is_network(name):
        return None
    try:
        path = os.path.realpath(folder_paths.get_annotated_filepath(name))
    except Exception:
        return None
    roots = [folder_paths.get_input_directory()] + _media_dirs()
    inside = any(path.startswith(os.path.realpath(r) + os.sep) for r in roots)
    return path if inside and os.path.isfile(path) else None


def video_frames(name, load=None):
    """(JPEG frames spread over a reference video, a label for each), over
    the stretch its loader takes from it where that's typed in. ([], []) when
    it can't be read."""
    import av
    path = _media_path(name) if name else None
    if not path:
        return [], []
    load = load or {}

    def number(key):
        v = load.get(key)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else 0.0
    try:
        with open_media(path) as box:
            stream = box.streams.video[0]
            own = float(stream.average_rate or FPS)
            rate = number("force_rate") or own
            begin = number("skip_first_frames") / rate or number("start_time")
            length = float(stream.duration * stream.time_base) if stream.duration else \
                (box.duration or 0) / 1e6
            span = min(WATCH_MAX, max(0.0, length - begin) or WATCH_MAX,
                       number("frame_load_cap") / rate or number("duration") or WATCH_MAX)
            wanted = [begin + max(0.0, span - 1.5 / own) * i / (WATCH_COUNT - 1)
                      for i in range(WATCH_COUNT)]
            pics, labels, first = [], [], None
            for i, frame in enumerate(box.decode(stream)):
                t = frame.time if frame.time is not None else i / own
                first = t if first is None else first
                t -= first
                if len(pics) < len(wanted) and t + 0.5 / own >= wanted[len(pics)]:
                    pics.append(jpeg(frame.to_image()))
                    labels.append("%.2f s into the video" % (t - begin))
                if len(pics) == len(wanted):
                    break
            return pics, labels
    except Exception as e:
        log.warning("[Story] Reference video %s can't be read (%s).", name, e)
        return [], []


def tensor_jpegs(frames):
    """IMAGE tensor [N, H, W, C] -> JPEG bytes per frame."""
    import numpy as np
    from PIL import Image
    out = []
    for f in frames:
        arr = (f.detach().cpu().float().clamp(0, 1).numpy() * 255).round().astype(np.uint8)
        out.append(jpeg(Image.fromarray(arr[..., :3] if arr.shape[-1] > 3 else arr)))
    return out


# ---------------------------------------------------------------------------
# a clip's ending, Motion Context: from its saved latent
# ---------------------------------------------------------------------------

def frames_for_steps(steps):
    """Frames H3's video VAE makes from this many latent steps (cycles of
    1, 4, 4, 4, 4 frames)."""
    return 17 * (steps // 5) + CYCLE_FRAMES[steps % 5]


def tail_steps(steps, need_frames):
    """The first latent step of a tail long enough for need_frames, on a
    cycle boundary so the decoded frames keep their places."""
    first = steps
    while first > 0 and frames_for_steps(steps) - frames_for_steps(first) < need_frames:
        first -= 5
    return max(0, first - first % 5)


def find_vae(graph, own_id=None):
    """(class, inputs) of the node that loads the workflow's video VAE: the
    one wired into the Story node's own vae input, else into H3's
    Reference to Video or Image to Video node. None when there is none, or
    it takes wired inputs (it can't be run on its own)."""
    sources = []
    if own_id is not None:
        own = (graph.get(str(own_id)) or {}).get("inputs") or {}
        sources.append(own.get("vae"))
    for cls in (REF_NODE, I2V_NODE):
        for _, n in nodes_of(graph, cls):
            sources.append((n.get("inputs") or {}).get("vae"))
    for link in sources:
        if not isinstance(link, list):
            continue
        node = graph.get(str(link[0])) or {}
        ins = node.get("inputs") or {}
        if node.get("class_type") and all(_literal(v) for v in ins.values()):
            return node["class_type"], dict(ins), int(link[1])
    return None


def load_vae(graph, own_id=None):
    """The workflow's video VAE, loaded by running its loader node."""
    found = find_vae(graph, own_id)
    if not found:
        raise RuntimeError("The Story node can't find the workflow's video VAE (the one "
                           "wired into H3's Reference to Video or Image to Video node), "
                           "which it needs to read the last clip's ending. Wire the VAE "
                           "into the Story node's vae input.")
    from .nexus_bridge import call_node
    cls, ins, slot = found
    return call_node(cls, **ins)[slot]


def latent_ending(path, vae, drop, fps=FPS):
    """{"jpgs", "notes"} from the end of a saved clip: the frame the next
    clip starts from (before the Geiru drop) and a few before it."""
    from safetensors.torch import load_file
    data = load_file(path)
    if "video" not in data:
        raise RuntimeError("%s holds no video latent." % path)
    video = data["video"]
    steps = int(video.shape[2])
    total = frames_for_steps(steps)
    need = int(END_SPAN * fps) + int(drop) + 2
    first = tail_steps(steps, need)
    tail = video[:, :, first:].contiguous()
    from .nexus_bridge import first as run_first
    images = run_first("VAEDecode", samples={"samples": tail}, vae=vae)
    if images.dim() == 5:
        images = images.reshape(-1, *images.shape[-3:])
    offset = frames_for_steps(first)
    picks = eng.pick_indices(total, END_COUNT, int(END_SPAN * fps), drop)
    local = [max(0, min(images.shape[0] - 1, p - offset)) for p in picks]
    return {"jpgs": tensor_jpegs(images[local]), "notes": eng.frame_notes(picks, fps),
            "from": "%s:%d" % (os.path.basename(path), os.stat(path).st_mtime_ns)}


# ---------------------------------------------------------------------------
# a clip's ending, any workflow: from what it wrote
# ---------------------------------------------------------------------------

def output_prefixes(graph):
    """filename_prefix values of the workflow's save and preview nodes."""
    out = []
    for n in (graph or {}).values():
        if not isinstance(n, dict) or n.get("class_type") == SAVE_LATENT:
            continue
        v = (n.get("inputs") or {}).get("filename_prefix")
        if isinstance(v, str) and v.strip():
            out.append(v.strip().replace("\\", "/"))
    return out


def _media_dirs():
    import folder_paths
    dirs = [folder_paths.get_output_directory()]
    temp = getattr(folder_paths, "get_temp_directory", None)
    if callable(temp):
        dirs.append(temp())
    return dirs


def run_history():
    """ComfyUI's last runs, newest last: [{"prompt", "outputs", ...}]."""
    try:
        from server import PromptServer
        return list(PromptServer.instance.prompt_queue.get_history(max_items=20).values())
    except Exception:
        return []


def _from_history(own_id, since):
    """Media files written after `since` by runs holding this Story node, or
    None when the history has no such run (after a restart, say)."""
    import folder_paths
    dirs = {"output": folder_paths.get_output_directory}
    temp = getattr(folder_paths, "get_temp_directory", None)
    if callable(temp):
        dirs["temp"] = temp
    found, seen_run = [], False
    for run in run_history():
        try:
            node = run["prompt"][2].get(str(own_id))
            if not node or node.get("class_type") != STORY_NODE:
                continue
            for out in (run.get("outputs") or {}).values():
                for items in out.values():
                    for it in items if isinstance(items, (list, tuple)) else ():
                        if not isinstance(it, dict) or it.get("type") not in dirs \
                                or not isinstance(it.get("filename"), str):
                            continue
                        p = os.path.join(dirs[it["type"]](), it.get("subfolder") or "",
                                         it["filename"])
                        seen_run = True
                        found.append(p)
        except Exception:
            continue
    return found if seen_run else None


def _from_folders(graph):
    """Media files under the workflow's save prefixes. Only those folders are
    looked at, so neither other workflows' files nor a big output folder get
    in the way."""
    found = []
    for px in output_prefixes(graph):
        head, name = os.path.split(px)
        fixed = []
        for part in head.split("/"):
            if "%" in part:
                break
            fixed.append(part)
        deep = "%" in head                 # a dated folder: look below its parent
        stem = name.split("%", 1)[0]
        if any(is_network(part) for part in fixed):
            continue
        for root in _media_dirs():
            top = os.path.realpath(os.path.join(root, *fixed))
            if top != os.path.realpath(root) and \
                    not top.startswith(os.path.realpath(root) + os.sep):
                continue
            if not os.path.isdir(top):
                continue
            for base, subs, files in os.walk(top):
                if not deep:
                    subs[:] = []
                found += [os.path.join(base, f) for f in files if f.startswith(stem)]
    return found


def newest_output(graph, since, own_id=None):
    """("video", path) or ("images", [paths]) of what this workflow wrote
    after `since` (a timestamp), or None."""
    files = _from_history(own_id, since) if own_id is not None else None
    if files is None:
        files = _from_folders(graph)
    videos, images = [], []
    for p in dict.fromkeys(files):
        low = p.lower()
        if not low.endswith(VIDEO_EXT + IMAGE_EXT):
            continue
        try:
            t = os.stat(p).st_mtime
        except OSError:
            continue
        if t > since:
            (videos if low.endswith(VIDEO_EXT) else images).append((t, p))
    if videos:
        return ("video", max(videos)[1])
    if len(images) >= 2:
        stems = {}
        for _, p in images:
            stem = re.sub(r"_?\d+_?\.\w+$", "", os.path.basename(p))
            stems.setdefault((os.path.dirname(p), stem), []).append(p)
        group = max(stems.values(), key=len)
        if len(group) >= 2:
            return ("images", sorted(group))
    return None


def video_ending(path, drop=0):
    """{"jpgs", "notes"} from a video file's last seconds."""
    import collections
    import av
    with open_media(path) as box:
        stream = box.streams.video[0]
        fps = float(stream.average_rate or FPS)
        keep = collections.deque(maxlen=int(END_SPAN * fps) + int(drop) + 2)
        total = 0
        for frame in box.decode(stream):
            keep.append(frame.to_image())
            total += 1
    if not total:
        raise RuntimeError("%s has no frames." % path)
    picks = eng.pick_indices(total, END_COUNT, int(END_SPAN * fps), drop)
    first = total - len(keep)
    pics = [jpeg(keep[max(0, p - first)]) for p in picks]
    return {"jpgs": pics, "notes": eng.frame_notes(picks, fps),
            "from": "%s:%d" % (os.path.basename(path), os.stat(path).st_mtime_ns)}


def images_ending(paths, fps=FPS):
    from PIL import Image
    total = len(paths)
    picks = eng.pick_indices(total, END_COUNT, int(END_SPAN * fps), 0)
    pics = []
    for p in picks:
        with Image.open(paths[p]) as im:
            pics.append(jpeg(im))
    return {"jpgs": pics, "notes": eng.frame_notes(picks, fps),
            "from": "%s:%d" % (os.path.basename(paths[-1]), os.stat(paths[-1]).st_mtime_ns)}


def output_ending(graph, since, own_id=None, fps=FPS):
    found = newest_output(graph, since, own_id)
    if not found:
        return None
    kind, what = found
    return video_ending(what) if kind == "video" else images_ending(what, fps)


def now():
    return time.time()
