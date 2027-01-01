"""The prompt enhancer, reference captions and the system prompt library.

System prompts:
  - Built in: prompts/<kind>.txt in this pack. Updates replace them.
  - Yours: <user folder>/prompts/<kind>/<name>.txt. Updates never touch
    them. "Save as new" in the panel copies a built-in one here to edit.

Kinds:
  t2v      Text mode
  i2v      First / Last mode with a first frame only
  l2v      First / Last mode with a last frame only
  fl2v     First / Last mode with both frames
  ref      Reference mode
  caption  describing one picture for the enhancer

Read on every use, never cached, so an edit takes effect on the next press.

What the enhancer is told, besides your prompt:
  - how long the clip is, in seconds,
  - with an audio track loaded, that the sound is already finished, so it
    writes no speech, lyrics, music or sounds of its own,
  - FRAME NOTES in First / Last mode: what each frame shows,
  - a REFERENCE INVENTORY in Reference mode: every picture, video and
    sound, numbered exactly as H3's Reference to Video node numbers them
    (pictures, then videos, then sounds: the videos' own sound first, then
    your sound files, then the chain's saved voices), each with its note,
    and the RefMods with their concept and description.

Which LLM does the work comes from this computer's Nexus prefs (the
"llm" entry of prefs.json in the user folder), never from the panel state
a request carries.

Torch-free apart from describing a video, which reads one frame with PyAV.
"""

import io
import logging
import os
import re

from . import nexus_llm as llm
from . import nexus_presets as store
from . import nexus_refs as refs
from . import nexus_voices as voices
from .safe_paths import open_media, open_picture
from .story_engine import made_up_refs, match_ids, refs_rejected

log = logging.getLogger("h3_motion_context")

KINDS = ("t2v", "i2v", "l2v", "fl2v", "ref", "caption", "clip")
KIND_LABELS = {"t2v": "Text", "i2v": "First frame", "l2v": "Last frame",
               "fl2v": "First and last frame", "ref": "Reference",
               "caption": "Describe a picture",
               "clip": "Describe an uploaded clip"}
BUILT_IN = "Built in"
NAME_MAX = 60
TEXT_MAX = 200_000
CAPTION_TOKENS = 400
CAPTION_EDGE = 1024          # longest side of a picture sent to the LLM
FPS = 24.0

_PKG = os.path.dirname(os.path.abspath(__file__))
BUILTIN_DIR = os.path.join(_PKG, "prompts")


# ---------------------------------------------------------------------------
# The library
# ---------------------------------------------------------------------------

def _kind(kind):
    if kind not in KINDS:
        raise ValueError("Unknown system prompt kind: %r" % (kind,))
    return kind


def clean_name(name):
    """A safe file name for a saved system prompt, or ValueError."""
    n = re.sub(r"[^\w .()\-]+", "", str(name or ""), flags=re.U).strip(" .")
    n = re.sub(r"\s+", " ", n)[:NAME_MAX].strip(" .")
    if not n:
        raise ValueError("Give the system prompt a name.")
    if n.lower() == BUILT_IN.lower():
        raise ValueError("That name is taken by the built-in prompt.")
    return n


def user_prompt_dir(user_root, kind):
    return os.path.join(user_root, "prompts", _kind(kind))


def library(user_root):
    """{kind: [names]} with the built-in one first."""
    out = {}
    for k in KINDS:
        names = []
        d = user_prompt_dir(user_root, k)
        if os.path.isdir(d):
            names = sorted((f[:-4] for f in os.listdir(d)
                            if f.lower().endswith(".txt")), key=str.lower)
        out[k] = [BUILT_IN] + names
    return out


def read_prompt(user_root, kind, name=""):
    """The text of a system prompt. A missing saved one falls back to the
    built-in one, so a deleted file never breaks Enhance."""
    kind = _kind(kind)
    if name and name != BUILT_IN:
        p = os.path.join(user_prompt_dir(user_root, kind), clean_name(name) + ".txt")
        if os.path.isfile(p):
            with open(p, "r", encoding="utf-8") as f:
                text = f.read().strip()
            if text:
                return text
    with open(os.path.join(BUILTIN_DIR, kind + ".txt"), "r", encoding="utf-8") as f:
        return f.read().strip()


def prompt_used(user_root, kind, name=""):
    """The name of the system prompt read_prompt really reads: the saved
    one when its file is there and has text, else the built-in one."""
    if name and name != BUILT_IN:
        try:
            p = os.path.join(user_prompt_dir(user_root, kind), clean_name(name) + ".txt")
            with open(p, "r", encoding="utf-8") as f:
                if f.read().strip():
                    return clean_name(name)
        except (OSError, ValueError):
            pass
    return BUILT_IN


def save_prompt(user_root, kind, name, text, as_new=False):
    """Save one of your own system prompts. as_new refuses a name already
    taken, whatever its case: on Windows "mystyle" and "MyStyle" are the
    same file, so the copy would replace the other."""
    name = clean_name(name)
    if as_new and any(n.lower() == name.lower() for n in library(user_root)[_kind(kind)]):
        raise ValueError("There is already a system prompt called %s. "
                         "Pick another name." % name)
    text = str(text or "").strip()
    if not text:
        raise ValueError("The system prompt is empty.")
    if len(text) > TEXT_MAX:
        raise ValueError("The system prompt is too long.")
    d = user_prompt_dir(user_root, kind)
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, name + ".txt")
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text + "\n")
    os.replace(tmp, p)
    return name


def delete_prompt(user_root, kind, name):
    name = clean_name(name)
    p = os.path.join(user_prompt_dir(user_root, kind), name + ".txt")
    if os.path.isfile(p):
        os.remove(p)
        return True
    return False


# ---------------------------------------------------------------------------
# What the enhancer is told
# ---------------------------------------------------------------------------

def kind_for(st):
    """Which system prompt this panel state needs."""
    mode = st.get("mode")
    if mode == "ref":
        return "ref"
    if mode == "i2v":
        first = bool((st.get("start_image") or "").strip())
        last = bool((st.get("end_image") or "").strip())
        if first and last:
            return "fl2v"
        if last:
            return "l2v"
        return "i2v"
    return "t2v"


def _note(item):
    return (item.get("note") or "").strip() if isinstance(item, dict) else ""


def _name(item):
    if isinstance(item, dict):
        return (item.get("name") or "").strip()
    return str(item or "").strip()


def seconds(st):
    try:
        frames = int(st.get("frames") or 124)
    except (TypeError, ValueError):
        frames = 124
    return frames / FPS


def frame_notes(st, kind):
    first = (st.get("start_note") or "").strip()
    last = (st.get("end_note") or "").strip()
    lines = []
    if kind == "i2v":
        lines.append("<Picture 1> (the first frame): " + (first or "no description given"))
    elif kind == "l2v":
        lines.append("<Picture 1> (the last frame): " + (last or "no description given"))
    elif kind == "fl2v":
        lines.append("Picture 1 (the first frame): " + (first or "no description given"))
        lines.append("Picture 2 (the last frame): " + (last or "no description given"))
    if not lines:
        return ""
    return "\n\nFRAME NOTES\n" + "\n".join(lines)


def reference_inventory(st, refmods=None, saved=()):
    """The REFERENCE INVENTORY, numbered the way H3's Reference to Video
    node numbers its inputs. saved: nexus_voices.sent()."""
    lines = []
    heard = refs.video_sounds(refs.clean_refs(st)["ref_videos"])

    def add(key, tag, what, n=0):
        got = 0
        for item in st.get(key) or []:
            # switched off in the panel: not sent, so not listed or numbered
            if not _name(item) or (isinstance(item, dict) and item.get("enabled") is False):
                continue
            n += 1
            got += 1
            extra = ""
            if key == "ref_videos" and isinstance(item, dict):
                track = heard[got - 1] if got <= len(heard) else 0
                extra = (" Its own sound is used with it, as <Audio %d>." % track if track
                         else " Its own sound is not used.")
            if key == "ref_images" and isinstance(item, dict) \
                    and item.get("role") in ("appearance", "scene"):
                extra = (" Used as an appearance reference: only its subject is used."
                         if item["role"] == "appearance"
                         else " Used as a scene reference: the whole picture is used.")
            if key == "ref_audios" and re.search(r"\.(mp4|webm|mkv|mov|m4v|avi)$", _name(item), re.I):
                what_ = "sound taken from a video file"
            else:
                what_ = what
            lines.append("<%s %d> %s: %s%s" % (tag, n, what_, _note(item) or "no description given", extra))

    add("ref_images", "Picture", "image")
    add("ref_videos", "Video", "video clip")
    add("ref_audios", "Audio", "audio", max(heard, default=0))
    lines += [voices.voice_line(v) for v in saved]
    mods = []
    for m in refmods or []:
        if not isinstance(m, dict) or not (m.get("name") or "").strip() \
                or m.get("enabled") is False:
            continue
        concept = (m.get("concept") or "").strip() or "reference"
        desc = (m.get("description") or "").strip() or "no description given"
        mods.append("%s: %s" % (concept, desc))
    out = ""
    if lines:
        out += "\n\nREFERENCE INVENTORY\n" + "\n".join(lines)
    if mods:
        if not lines:
            out += "\n\nREFERENCE INVENTORY\nNo pictures, videos or sound files."
        out += "\nREFMODS\n" + "\n".join(mods)
    return out


# Sent with the idea, not in the system prompts, so your own saved system
# prompts follow it too.
SONG_NOTE = (
    "\n\nAUDIO TRACK\n"
    "The finished sound for this video is already recorded and plays over the "
    "whole clip. The user asks for no generated speech. Do not write any "
    "dialogue, voiceover or lyrics, and do not add music or sound effects. "
    "Words the user wrote out are the only exception: keep them exactly. If "
    "the user says someone sings, speaks, plays or moves to the track, "
    "describe that performance as it looks: the mouth moving with the voice "
    "in the track, the body, the hands, the timing.")


def build_message(st, kind=None, refmods=None, saved=()):
    """The user message the enhancer gets. saved: nexus_voices.sent()."""
    kind = kind or kind_for(st)
    idea = (st.get("user_prompt") or "").strip()
    if not idea:
        raise ValueError("Write your idea in Your prompt first.")
    msg = idea + "\n\nVideo duration: %.2f seconds." % seconds(st)
    if kind == "ref":
        msg += reference_inventory(st, refmods, saved)
    elif kind in ("i2v", "l2v", "fl2v"):
        msg += frame_notes(st, kind)
    if (st.get("song") or "").strip():
        msg += SONG_NOTE
    return msg


# ---------------------------------------------------------------------------
# Running it
# ---------------------------------------------------------------------------

def llm_config(user_root):
    """The LLM setup saved on this computer, tidied for nexus_llm."""
    cfg = llm.config(store.load_llm(user_root))
    if cfg["thinking"]:
        # the thinking has to fit in the context too
        cfg["ctx"] = max(cfg["ctx"], llm.THINK_CONTEXT)
    return cfg


def enhance(st, user_root, refmods=None, on_wait=None, watch=None):
    """{"text", "kind", "prompt_name", "warning"}: the enhanced prompt, and
    what is wrong with it when asking again didn't mend it."""
    kind = kind_for(st)
    names = st.get("sys_prompts") if isinstance(st.get("sys_prompts"), dict) else {}
    # a saved prompt that is gone (deleted, or a workflow from another
    # computer) falls back to the built-in one, and the panel is told so
    pname = prompt_used(user_root, kind, names.get(kind) or BUILT_IN)
    system = read_prompt(user_root, kind, pname)
    saved = voices.sent(st) if kind == "ref" else []
    message = build_message(st, kind, refmods, saved)
    cfg = llm_config(user_root)
    watch = watch or llm.Watch("Writing the prompt")
    url = llm.server_url(cfg, for_caption=False, on_wait=on_wait or watch.check)

    def ask(thinking, more=""):
        watch.check()
        return llm.chat(url, system, message + more, model=cfg["model"] if cfg["own_server"] else "",
                        temperature=cfg["temperature"], sampling=cfg["sampling"],
                        thinking=thinking, api_key=cfg["api_key"], service=cfg["service"],
                        cancelled=watch.gone.is_set, tell=watch.hear,
                        max_tokens=llm.answer_room(cfg, llm.MAX_TOKENS, thinking),
                        timeout=llm.THINK_TIMEOUT if thinking or cfg["max_tokens"] or cfg["service"] not in ("", llm.OWN)
                        else llm.CHAT_TIMEOUT)
    try:
        text = ask(cfg["thinking"])
    except llm.CutOff:
        if not cfg["thinking"]:
            raise
        log.info("[Nexus] The LLM ran out of room while thinking; asking again without.")
        text = ask(False)
    odd = made_up_refs(text, message)
    if odd:
        log.info("[Nexus] The LLM used %s, which there isn't. Asking it again.", ", ".join(odd))
        try:
            again = ask(False, "\n\nYOUR LAST DRAFT WAS REJECTED. " + refs_rejected(odd))
            still = made_up_refs(again, message)
            if len(still) < len(odd):
                text, odd = again, still
        except RuntimeError as e:       # the first draft is better than none
            log.info("[Nexus] Asking again didn't work (%s); the first draft is kept.", e)
    text = voices.follow_only(match_ids(text), [v["n"] for v in saved])
    return {"text": text, "kind": kind, "prompt_name": pname, "warning":
            "The prompt uses %s, and there is no such reference. Fix it by hand, or press "
            "Enhance again." % ", ".join(odd) if odd else ""}


def picture_bytes(path, edge=CAPTION_EDGE):
    """A picture file as PNG bytes, its longest side at most `edge`."""
    with open_picture(path) as im:
        im = im.convert("RGB")
        im.thumbnail((edge, edge))
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        return buf.getvalue()


def video_frame_bytes(path, edge=CAPTION_EDGE):
    """The first frame of a video as PNG bytes."""
    import av
    from PIL import Image
    with open_media(path) as c:
        stream = next((s for s in c.streams if s.type == "video"), None)
        if stream is None:
            raise ValueError("This file has no picture in it.")
        for frame in c.decode(stream):
            im = frame.to_image().convert("RGB")
            im.thumbnail((edge, edge))
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            return buf.getvalue()
    raise ValueError("Could not read a frame from this video.")


# What the describer is told about the picture, by its role. The caption
# prompt describes only the subject of an appearance reference and
# everything in a frame or scene; with no role it judges from the picture.
CAPTION_ROLES = {
    "first": "This picture is the video's first frame.",
    "last": "This picture is the video's last frame.",
    "appearance": "This picture is an appearance reference.",
    "scene": "This picture is a scene reference.",
    "reference": "This picture is a reference image.",
    "video": "This picture is the first frame of a reference video.",
}


def caption_message(role):
    """The user message for one Describe."""
    lead = CAPTION_ROLES.get(str(role or ""))
    return (lead + " " if lead else "") + "Describe this picture."


# Describe for an uploaded clip (nexus_import): the film's reference
# pictures first, then frames across the part that becomes the clip, in
# order with their times, then what Whisper heard. The clip system prompt
# (prompts/clip.txt) matches the clip's subjects to the references and
# names them, so later clips and Story carry the same names.
CLIP_REF_EDGE = 512


def reference_list(st):
    """[(label, name, note)] for the reference pictures that are on, in
    the order and numbering H3's Reference to Video gives them."""
    out, n = [], 0
    for item in st.get("ref_images") or []:
        if not _name(item) or (isinstance(item, dict) and item.get("enabled") is False):
            continue
        n += 1
        out.append(("<Picture %d>" % n, _name(item), _note(item)))
    return out


def clip_message(times, refs=(), transcript="No words heard."):
    """Describe's message: the references with their notes, which images
    are which, when each frame is taken, and the transcript."""
    refs = list(refs)
    lines = ["REFERENCES"]
    if refs:
        lines += ["%s: %s" % (label, note or "no note given")
                  for label, _name_, note in refs]
    else:
        lines.append("No reference pictures.")
    when = ", ".join("%d at %.1fs" % (k + 1, t) for k, t in enumerate(times))
    lines += ["",
              ("The first %d images are the reference pictures, in that order. "
               % len(refs) if refs else "") +
              "The next %d images are frames of the clip, in time order, taken "
              "evenly from its first frame to its last (frame %s)." % (len(times), when),
              "", "TRANSCRIPT", transcript or "No words heard.", "",
              "Describe the clip."]
    return "\n".join(lines)


def describe_clip(pictures, st, user_root, watch=None, times=None,
                  transcript="No words heard."):
    """The clip's prompt, from its frames (PNG bytes, in order; times,
    seconds from the clip's start), the reference pictures that are on and
    the transcript."""
    from . import nexus_refs as refs_mod
    pictures = list(pictures)
    if not times or len(times) != len(pictures):
        times = [float(k) for k in range(len(pictures))]
    refs, ref_pics = [], []
    for label, name, note in reference_list(st):
        path = refs_mod.input_path(name)
        if not path:
            continue
        try:
            ref_pics.append(picture_bytes(path, CLIP_REF_EDGE))
        except (OSError, ValueError) as e:
            log.warning("[Nexus] Describe left out %s: %s", name, e)
            continue
        refs.append((label, name, note))
    names = st.get("sys_prompts") if isinstance(st.get("sys_prompts"), dict) else {}
    system = read_prompt(user_root, "clip", names.get("clip") or BUILT_IN)
    cfg = llm_config(user_root)
    watch = watch or llm.Watch("Describing")
    url = llm.server_url(cfg, for_caption=True, on_wait=watch.check)
    model = (cfg["caption_model"] or cfg["model"]) if cfg["own_server"] else ""

    def send():
        watch.check()
        return llm.chat(url, system, clip_message(times, refs, transcript),
                        images=ref_pics + pictures,
                        max_tokens=llm.answer_room(cfg, CAPTION_TOKENS * 4, False),
                        temperature=0.2, model=model, api_key=cfg["api_key"],
                        service=cfg["service"], cancelled=watch.gone.is_set,
                        tell=watch.hear)
    return tidy_clip_answer(llm.with_room(cfg, send))


_CLIP_TAIL = re.compile(r"\n[ \t#*_]*(Rules|Instructions|Notes?)[ \t*_]*:?[ \t*_]*\n", re.I)


def tidy_clip_answer(text):
    """Describe's answer, ending at its SOUND section: some models copy the
    system prompt's rules after it."""
    text = (text or "").strip()
    sound = re.search(r"^[ \t#*_]*SOUND\b", text, re.M)
    if sound:
        tail = _CLIP_TAIL.search(text, sound.end())
        if tail:
            text = text[:tail.start()].rstrip()
    return text


def caption(path, st, user_root, on_wait=None, role=None, watch=None):
    """Describe one picture or the first frame of one video. role: first,
    last, appearance, scene, reference or video (see CAPTION_ROLES)."""
    if re.search(r"\.(mp4|webm|mkv|mov|m4v|avi|gif)$", path, re.I):
        img = video_frame_bytes(path)
    else:
        img = picture_bytes(path)
    names = st.get("sys_prompts") if isinstance(st.get("sys_prompts"), dict) else {}
    system = read_prompt(user_root, "caption", names.get("caption") or BUILT_IN)
    cfg = llm_config(user_root)
    watch = watch or llm.Watch("Describing")
    url = llm.server_url(cfg, for_caption=True, on_wait=on_wait or watch.check)
    model = (cfg["caption_model"] or cfg["model"]) if cfg["own_server"] else ""

    def send():
        watch.check()
        return llm.chat(url, system, caption_message(role), images=[img],
                        max_tokens=llm.answer_room(cfg, CAPTION_TOKENS, False),
                        temperature=0.2, model=model, api_key=cfg["api_key"],
                        service=cfg["service"], cancelled=watch.gone.is_set, tell=watch.hear)
    return llm.with_room(cfg, send)
