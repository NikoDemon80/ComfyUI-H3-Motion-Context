"""Story inside Nexus: what Story reads from a workflow, read from Nexus's
own panel instead. Everything else is Story's own code (story_node.py,
story_engine.py), so the two stay the same.

The story of a chain is kept beside its clips, in
output/Nexus/<chain>/clip_story.json, and every prompt a kept take was made
from stays in it: picking a take brings back its prompt and what is said in
it, so the next clip carries on from what is really there.
"""

import json
import logging
import os
import time

from . import nexus_models as models
from . import nexus_pipeline as pipeline
from . import nexus_refs as refs
from . import nexus_video as video
from . import nexus_voices as voices
from . import nexus_registry as reg
from . import nexus_view as view
from . import story_engine as eng
from . import story_node as story
from . import story_sources as src

log = logging.getLogger("h3_motion_context")

MODES = {"ref": "ref", "i2v": "fl"}      # Nexus's modes in Story's words
KEPT = 20                                # prompts of older takes kept for each clip
USES = {"appearance": "Used as an appearance reference: only its subject is used.",
        "scene": "Used as a scene reference: the whole picture is used."}


def on(st):
    """Whether the panel is set to Story."""
    return isinstance(st, dict) and st.get("prompt_mode") == "story"


class NexusWhere(story.Where):
    """Nexus's chain, clip, settings and references, for Story."""

    shows_refs = False         # Nexus has its own list of them
    llm_place = "Enhancer"

    def __init__(self, st, own_id=None):
        self.st = st if isinstance(st, dict) else {}
        self.s = pipeline.settings(self.st)
        song = self.s["song"]
        typed = self.st.get("story") if isinstance(self.st.get("story"), dict) else {}
        self.ui = story.parse_ui(json.dumps({"story": dict(
            typed, mode=MODES.get(self.s["mode"], "t2v"), song=bool(song),
            song_start=song["start"] if song else 0)}))
        self.graph, self.own_id, self.vae = {}, own_id, None
        rel = reg.chain_rel(self.s["chain"])
        self.save = {"prefix": rel + "/clip", "clip_index": self.s["clip"]}
        self._chain(os.path.join(view.output_dir(), *rel.split("/")), "clip", self.s["chain"])
        self.ends = os.path.join(self.folder, self.name + "_story_ends")
        self.progress = os.path.join(self.ends, "progress.json")

    def wipe(self):
        data = super().wipe()
        _drop_blank(self.s["chain"])
        return data

    # ---- what the panel says ----

    def timing(self):
        return {"frames": self.s["frames"], "fps": float(reg.FPS), "held": self.s["hold"],
                "trim": reg.GEIRU_FRAMES if self.s["geiru"] else 0, "unread": []}

    def _refs(self, key, limit):
        """The references that are switched on, in H3's order."""
        rows = [r if isinstance(r, dict) else {"name": r} for r in
                (video.listed(self.st) if key == "ref_videos" else self.st.get(key)) or []]
        rows = [r for r in rows if str(r.get("name") or "").strip() and r.get("enabled") is not False]
        return [dict(r, name=str(r["name"]).strip(), n=n)
                for n, r in enumerate(rows[:reg.REF_LIMITS[limit]], start=1)]

    def refs(self):
        out = []
        for r in self._refs("ref_images", "images"):
            jpg = src.input_jpeg(r["name"])
            if jpg is None:
                raise RuntimeError("Picture %d (%s) isn't in the input folder any more."
                                   % (r["n"], r["name"]))
            out.append({"n": r["n"], "jpg": jpg, "note": str(r.get("note") or ""),
                        "use": USES.get(r.get("role"), "")})
        return out

    def wired_refs(self):
        return [{"n": r["n"], "name": r["name"], "key": r["name"]}
                for r in self._refs("ref_images", "images")]

    def media_files(self):
        videos = self._refs("ref_videos", "videos")
        heard = refs.video_sounds(videos)
        first = max(heard, default=0)       # H3 counts the videos' own sound first
        return [{"kind": "Video", "n": r["n"], "slot": 0, "name": r["name"], "load": {},
                 "sound": n, "note": str(r.get("note") or "")}
                for r, n in zip(videos, heard)] + \
               [{"kind": "Audio", "n": first + r["n"], "slot": r["n"], "name": r["name"], "load": {}, "sound": 0,
                 "note": str(r.get("note") or "")} for r in self._refs("ref_audios", "audios")]

    def media(self):
        """The reference videos and sounds. The audio track isn't one of
        them: it plays over the whole clip, outside H3's references."""
        out = []
        for m in self.media_files():
            jpgs, labels = src.video_frames(m["name"], {}) \
                if m["kind"] == "Video" and not m["note"].strip() else ([], [])
            out.append(dict(m, jpgs=jpgs, labels=labels, song=False))
        return out

    def voices(self):
        return voices.for_story(self.st)

    def settle_voices(self, data, entry):
        if not entry.get("voices"):
            return
        prompt, used = voices.settle(self.st, entry["prompt"], entry["voices"], entry["clip"])
        if prompt != entry["prompt"] and self.rendered(data, entry["clip"]):
            _put_aside(data, entry)
        entry.update(prompt=prompt, voices=used)

    def refmods(self):
        out = []
        info = {str(m.get("name")): m for m in self.st.get("refmod_info") or []
                if isinstance(m, dict)}
        for m in self.s["refmods"]:
            d = info.get(m["name"]) or {}
            out.append("%s: %s" % (str(d.get("concept") or "").strip() or "reference",
                                   str(d.get("description") or "").strip() or "no description given"))
        return out

    def keyframe_files(self):
        return {"first": self.s["first_frame"] or None, "last": self.s["last_frame"] or None}

    def keyframes(self):
        out = {}
        for which, name in self.keyframe_files().items():
            if not name:
                out[which] = None
                continue
            jpg = src.input_jpeg(name)
            if jpg is None:
                raise RuntimeError("The %s frame (%s) isn't in the input folder any more."
                                   % (which, name))
            note = self.st.get("start_note" if which == "first" else "end_note")
            out[which] = {"name": name, "jpg": jpg, "note": str(note or "")}
        return out

    def ref_ids(self, k):
        """Like Story's own, but a reference sound always counts: the song is
        the audio track, never one of them."""
        if self.mode() == "fl":
            files = self.keyframe_files()
            return {"%s frame" % w: src.file_stamp(files[w]) for w in ("first", "last")
                    if files[w] and (w == "last" or k == 1)}
        if self.mode() != "ref":
            return {}
        out = {"<Picture %d>" % r["n"]: src.file_stamp(r["name"]) for r in self.wired_refs()}
        out.update({"<%s %d>" % (m["kind"], m["n"]): src.file_stamp(m["name"])
                    for m in self.media_files()})
        return out

    def auto_mode(self):
        return self.ui["mode"]

    def has_ref_node(self):
        return self.s["mode"] == reg.MODE_REF

    def vae_problem(self):
        try:
            models._check_vaes(models.adapt(self.st))
            return ""
        except (RuntimeError, ValueError, OSError) as e:
            return str(e).replace("[Nexus] ", "")

    def load_vae(self):
        return models.CACHE.vaes(models.adapt(self.st))[0]

    def clip_problem(self, n, k):
        return ("The story has %s, but Clip being made is %d. Set it to %d, or press Reset."
                % ("clips 1 to %d" % n if n else "no clips yet", k, n + 1))

    # ---- takes ----

    def keep(self, data, k):
        """Put aside the prompts from clip k on that a take was made from,
        before they're replaced."""
        for c in data["clips"][k - 1:]:
            if self.rendered(data, c["clip"]):
                _put_aside(data, c)


def _put_aside(data, entry):
    kept = data.setdefault("versions", {}).setdefault(str(entry["clip"]), [])
    kept[:] = ([v for v in kept if v["prompt"].strip() != entry["prompt"].strip()]
               + [json.loads(json.dumps(entry))])[-KEPT:]


def _made_from(recorded, entry):
    """Whether a take whose file records this prompt was made from this
    clip's: LoRA trigger words go in front of it."""
    want = entry["prompt"].strip()
    return bool(want) and recorded.strip().endswith(want)


def writing(chain=None):
    """Whether Story is writing a clip: of this chain, or at all."""
    if not story.LOCK.locked():
        return False
    return chain is None or story.JOB["path"] == NexusWhere({"chain_folder": chain}).path


def follow_take(chain, clip):
    """After the chain's clip has become another take (one was picked, or
    made outside Story): the story takes on the prompt it was made from.
    Never stops what it follows; a problem is only logged."""
    where = NexusWhere({"chain_folder": chain, "clip_index": clip})
    if not os.path.isfile(where.path):
        return
    # the lock is held for minutes while another chain's story is written:
    # that one doesn't touch this chain's file, so it isn't waited for
    mine = story.LOCK.acquire(timeout=0 if writing() and not writing(chain) else 5)
    try:
        data = eng.load(where.path)
        k = int(clip)
        if not 0 < k <= len(data["clips"]):
            return
        recorded, now = where.recorded(k), data["clips"][k - 1]
        if not recorded or _made_from(recorded, now):
            return
        _put_aside(data, now)
        old = next((v for v in reversed(data["versions"].get(str(k)) or [])
                    if _made_from(recorded, v)), None)
        if old is None:            # not one of Story's: its own prompt says what happened
            made = {"clips": data["clips"][:k - 1]}
            eng.join_clip(made, recorded, where._made(k))
            old = made["clips"][-1]
        data["clips"][k - 1] = json.loads(json.dumps(old))
        eng.save(where.path, data)
        log.info("[Story] Clip %d of %s: the story follows the take now in use.",
                 k, where.label)
    except Exception as e:
        log.warning("[Story] Clip %s of %s changed take, but the story couldn't follow: %s",
                    clip, chain, e)
    finally:
        if mine:
            story.LOCK.release()


def write_for_run(st, node, report):
    """Nexus's run in Story mode: the clip's prompt, written first when it
    needs to be. Returns the panel's state with that prompt in it."""
    where = NexusWhere(st, node)
    # what would stop the render is found before minutes of writing, not after
    pipeline.check_sampling(where.s)
    cfg = models.adapt(st)
    models.preflight(cfg, need_audio_vae=True)
    models.check_loras(cfg)
    t0, wrote = time.perf_counter(), []

    def step(text):
        wrote.append(text)
        report(stage="story", state="live", note=text)
    report(stage="story", state="live", note="")
    entry = story.clip_for_run(where, node, on_step=step)
    report(stage="story", state="done",
           note="%.0fs" % (time.perf_counter() - t0) if wrote else "already written")
    # None for a clip made without Story: its voices go by Single clip's rule
    return dict(st, user_prompt=entry["prompt"], use_enhanced=False,
                story_voices=None if entry.get("joined") else entry.get("voices") or [])


def _drop_blank(chain):
    """Delete the story file once it has been started over and the chain has
    no clips left. It then only says when that was, which matters while the
    old film's clips are still there."""
    folder = os.path.join(view.output_dir(), *reg.chain_rel(chain).split("/"))
    path = os.path.join(folder, "clip_story.json")
    try:
        if any(n.endswith(".safetensors") for n in os.listdir(folder)):
            return
        data = eng.load(path)
        if data["clips"] or set(data) - {"version", "clips", "started"}:
            return
        os.remove(path)
    except (OSError, RuntimeError):
        pass            # none there, or not readable: leave it


def clear_chain(chain):
    """Clear latents, and the story file with them if it is blank."""
    done = view.clear_chain(chain)
    if story.LOCK.acquire(blocking=False):
        try:
            _drop_blank(chain)
        finally:
            story.LOCK.release()
    return done
