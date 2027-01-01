"""Saved voices for Nexus: a short piece of a clip where someone speaks,
kept as a sound file and given to H3 as a sound reference, so later clips
keep the same voice.

They belong to the chain and live in its folder:

    output/Nexus/<chain>/voices/voices.json     the list, in order
    output/Nexus/<chain>/voices/<name>_<id>.wav one voice

Nexus sends them after your own sound files, in Reference mode, as many as
fit in the sounds H3 takes: in Single clip the ones that are switched on, in
Story those of the people who speak in the clip. H3 hears every sound it is
given, named in the prompt or not, so one nobody uses stays out. They are only
ever voice references: the prompt marks them "reference", never as a copy,
so the room, the music and the words stay out of the new clip.

Torch-free, apart from load().
"""

import json
import logging
import os
import re
import threading
import uuid

from . import nexus_registry as reg
from . import nexus_song as tracks
from . import story_engine as eng
from .story_engine import follow_only, voice_line  # noqa: F401, for nexus_enhance

log = logging.getLogger("H3MotionContext")

VOICE_SUB = "voices"
LIST = "voices.json"
LEAST, MOST = 1.0, 15.0     # seconds in one voice
NAME_MOST = 60
KEEP = 40                   # voices one chain can hold
FADE = 0.005                # each end, so the cut doesn't click

_LOCK = threading.RLock()
_FILE = re.compile(r"[\w-]+\.wav")


def folder(chain):
    from . import nexus_view as view
    from .nexus_pipeline import clean_chain
    return os.path.join(view.output_dir(),
                        *reg.chain_rel(clean_chain(chain)).split("/"), VOICE_SUB)


def clean_name(name):
    return re.sub(r"\s+", " ", re.sub(r"[<>\[\]\x00-\x1f]", " ",
                                      str(name or ""))).strip()[:NAME_MOST].strip()


def _number(v):
    try:
        v = float(v)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return v if 0.0 <= v < 1e6 else 0.0


def read(chain):
    """The chain's voices, in order: [{"id", "name", "file", "on", "seconds",
    "from"}]. One whose sound file is gone is left out."""
    root = folder(chain)
    try:
        with open(os.path.join(root, LIST), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    out = []
    for v in (data.get("voices") if isinstance(data, dict) else None) or []:
        if not isinstance(v, dict):
            continue
        name, file = clean_name(v.get("name")), str(v.get("file") or "")
        if not name or not _FILE.fullmatch(file) \
                or not os.path.isfile(os.path.join(root, file)):
            continue
        out.append({"id": str(v.get("id") or ""), "name": name, "file": file,
                    "on": v.get("on") is not False,
                    "seconds": round(_number(v.get("seconds")), 2),
                    "from": str(v.get("from") or "")[:200]})
    return out


def _write(chain, voices):
    from . import nexus_view as view
    view._write_json(os.path.join(folder(chain), LIST), {"voices": voices})


def shown(chain):
    """The list as the panel gets it, each with its file's /view address."""
    from . import nexus_view as view
    root = folder(chain)
    out = []
    for v in read(chain):
        sub, name = view.where(os.path.join(root, v["file"]))
        out.append(dict(v, play={"filename": name, "subfolder": sub, "type": "output"}))
    return out


def _answer(chain):
    from .nexus_pipeline import clean_chain
    return {"chain": clean_chain(chain), "voices": shown(chain)}


def _source(subfolder, filename):
    from . import nexus_view as view
    path = view.output_file(subfolder, filename)
    if not path:
        raise FileNotFoundError("[Nexus] That video is not in the output folder any more.")
    return path


def wave(subfolder, filename):
    """A video's sound for the Save voice window: its length, waveform and a
    copy the browser can jump around in exactly."""
    return tracks.look(_source(subfolder, filename), str(filename))


def save(chain, name, subfolder, filename, at, end, origin=""):
    """Keep the sound between `at` and `end` seconds as `name`'s voice. A
    voice of that name is replaced, and stays where it is in the list."""
    import numpy as np
    name = clean_name(name)
    if not name:
        raise ValueError("Give the voice a name first.")
    at, end = _number(at), _number(end)
    whole, rate = tracks.decode_file(_source(subfolder, filename))
    end = min(end, whole.shape[1] / float(rate))
    seconds = end - at
    if seconds < LEAST - 0.005:
        raise ValueError("Mark at least %g second of the voice." % LEAST)
    if seconds > MOST + 0.005:
        raise ValueError("Mark %g seconds at most." % MOST)
    piece = tracks.cut(whole, rate, at, seconds)
    if float(np.abs(piece).max()) < 1e-4:
        raise ValueError("That part is silent. Mark a part where they speak.")
    n = max(1, int(rate * FADE))
    ramp = np.linspace(0.0, 1.0, n, dtype=np.float32)
    piece[:, :n] *= ramp
    piece[:, -n:] *= ramp[::-1]
    with _LOCK:
        voices = read(chain)
        old = next((v for v in voices if v["name"].lower() == name.lower()), None)
        if old is None and len(voices) >= KEEP:
            raise ValueError("This chain already has %d voices. Delete one first." % KEEP)
        root = folder(chain)
        os.makedirs(root, exist_ok=True)
        new = uuid.uuid4().hex[:8]
        file = "%s_%s.wav" % (re.sub(r"[^\w-]+", "_", name)[:40].strip("_") or "voice", new)
        tracks.write_wav(os.path.join(root, file), piece, rate)
        entry = {"id": old["id"] if old else new, "name": name, "file": file, "on": True,
                 "seconds": round(seconds, 2), "from": str(origin or "")[:200]}
        if old:
            voices[voices.index(old)] = entry
        else:
            voices.append(entry)
        _write(chain, voices)
        if old:
            _drop(root, old["file"])
    log.info("[Nexus] Voice saved for %s: %.1f seconds", name, seconds)
    return _answer(chain)


def _drop(root, file):
    try:
        os.remove(os.path.join(root, file))
    except OSError:
        log.warning("[Nexus] %s is in use, so the old voice file stays in the voices folder.",
                    file)


def _find(voices, vid):
    v = next((v for v in voices if v["id"] == str(vid or "")), None)
    if v is None:
        raise FileNotFoundError("That voice is not there any more.")
    return v


def edit(chain, vid, name=None, on=None):
    """Rename a voice, or switch it on or off."""
    with _LOCK:
        voices = read(chain)
        v = _find(voices, vid)
        if name is not None:
            name = clean_name(name)
            if not name:
                raise ValueError("A voice needs a name.")
            if any(o is not v and o["name"].lower() == name.lower() for o in voices):
                raise ValueError("There is already a voice called %s." % name)
            v["name"] = name
        if on is not None:
            v["on"] = bool(on)
        _write(chain, voices)
    return _answer(chain)


def delete(chain, vid):
    with _LOCK:
        voices = read(chain)
        v = _find(voices, vid)
        voices.remove(v)
        _write(chain, voices)
        _drop(folder(chain), v["file"])
    return _answer(chain)


# ---------------------------------------------------------------------------
# into the clip
# ---------------------------------------------------------------------------

def _room(st):
    """(how many voices fit, the number the first one gets), or (0, 0) where
    H3 takes none: outside Reference mode, and with an audio track, which is
    the whole sound already."""
    from . import nexus_refs as refs
    if st.get("mode") != reg.MODE_REF or tracks.clean(st):
        return 0, 0
    mine = refs.clean_refs(st)
    used = len(mine["ref_audios"])
    return max(0, reg.REF_LIMITS["audios"] - used), refs.soundtracks(mine) + used + 1


def sent(st):
    """The voices this panel's next clip is made with, each with "n", the
    number H3 knows it by: after the reference videos' own sound and your
    own sound files, as many as there is room for. In Single clip, the ones
    that are on. In Story, the ones its clip's prompt was written with."""
    room, first = _room(st)
    if not room:
        return []
    voices = [v for v in read(st.get("chain_folder")) if v["on"]]
    if st.get("prompt_mode") == "story":
        mine = st.get("story_voices", [])
        if mine is None:        # made in Single clip: its own prompt names them, or not
            if not any(n >= first for n in eng.named_sounds(st.get("user_prompt"))):
                return []
        else:
            voices = [v for v in (_same(voices, m) for m in mine if isinstance(m, dict)) if v]
    root = folder(st.get("chain_folder"))
    return [dict(v, n=first + i, path=os.path.join(root, v["file"]))
            for i, v in enumerate(voices[:room])]


def _same(voices, entry):
    """A clip's recorded voice in the list: itself, or one saved since under
    its name."""
    return next((v for v in voices if v["id"] == entry.get("id")), None) or next(
        (v for v in voices if v["name"].lower() == str(entry.get("name") or "").lower()), None)


def for_story(st):
    """What Story picks each clip's voices from, see
    story_engine.pick_voices()."""
    room, first = _room(st)
    return {"room": room, "first": first,
            "list": [{"id": v["id"], "name": v["name"]} for v in read(st.get("chain_folder"))
                     if v["on"]] if room else []}


def settle(st, prompt, used, clip):
    """A finished Story prompt and its voices, right before it runs: the
    numbers put right for the sound references there are now, and a voice you
    took out of the prompt left out of the clip too, since H3 hears every
    sound it's given. Returns (prompt, used)."""
    room, first = _room(st)
    if not first:
        return prompt, used
    named = eng.named_sounds(prompt)
    used = [v for v in used if v["n"] in named]
    have = [v for v in read(st.get("chain_folder")) if v["on"]]
    for v in used:
        if _same(have, v) is None:
            gone = _same(read(st.get("chain_folder")), v) is None
            raise RuntimeError(
                "[Nexus] Clip %d's prompt uses %s's saved voice, which is %s. %s, or press "
                "Rewrite on the clip's card." % (clip, v["name"],
                                                 "deleted" if gone else "switched off",
                                                 "Save it again under that name" if gone
                                                 else "Switch it on"))
    if len(used) > room:
        raise RuntimeError(
            "[Nexus] Clip %d's prompt uses %d saved voices, but your own sound files leave room "
            "for %d. Switch off a sound, or press Rewrite on the clip's card."
            % (clip, len(used), room))
    now = {v["n"]: first + i for i, v in enumerate(used)}
    return eng.renumber(prompt, now), [dict(v, n=now[v["n"]]) for v in used]


def key(voices):
    """What a cached prompt encode depends on."""
    return [[v["n"], v["file"]] for v in voices]    # a new recording is a new file


def load(voice):
    """One voice as ComfyUI's AUDIO."""
    return tracks.audio(*tracks.decode_file(voice["path"]))
