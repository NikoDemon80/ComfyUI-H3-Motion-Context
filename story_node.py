"""H3 Motion Context Story: an LLM writes a whole chained film from a
general idea, one clip's prompt per run. One node, one output (prompt), no
wires needed: see story_sources.py for what it reads from the workflow and
story_engine.py for how it writes.

The panel (web/h3_story.js) keeps the story idea, your own dialogue and the
other settings in the node's story_ui value. The LLM setup is Nexus's, kept
in this computer's Nexus prefs, never in a workflow.

Each run:
  - works out which clip this run renders (Motion Context: Save Latent's
    clip_index; elsewhere: the next clip once the last one was rendered),
  - hands back that clip's prompt when it is already written (Run/Re-roll,
    a failed run, a prompt written early with Write next),
  - writes it again when the clip before it has a new take since, or when
    clip 1's idea or dialogue changed (never over your own edit),
  - otherwise writes it, reading the last clip's ending first (clips made
    without Story join the film, with the prompts Save Latent recorded),
  - and stops the LLM before the video model loads.

Routes (all under /h3_motion_context/story/, POSTs through csrf_guard):
  POST state       the story as the panel shows it
  POST write       write a clip now (Write next, Rewrite), without a render
  POST edit        save your own edit of a clip's prompt or a beat
  POST start_over  wipe the story
  POST cancel      stop the write going on now
  POST describe    have the LLM describe a reference now, in the background
"""

import contextlib
import json
import logging
import os
import re
import threading
import time

from . import story_engine as eng
from . import story_sources as src
from .safe_paths import tidy

log = logging.getLogger("h3_motion_context")

PREFIX = "/h3_motion_context/story"
EVENT = "h3mc-story/update"
_PKG = os.path.dirname(os.path.abspath(__file__))
BUILTIN = os.path.join(_PKG, "prompts", "story")
NEXUS_PROMPTS = {"first-t2v": "t2v", "first-i2v": "i2v", "first-l2v": "l2v",
                 "first-fl2v": "fl2v", "caption": "caption"}
MAX_TOKENS = 4096
STORY_CONTEXT = 24576            # with less, prompts come out broken or cut short
CHAT_SECONDS = 1800.0            # a long answer on a slow card; Stop ends it sooner
WARM_SECONDS = 300.0             # how long the LLM stays loaded after Write next
CAPTIONS_KEPT = 500
LOCK = threading.Lock()          # one story write at a time
CANCEL = threading.Event()       # the panel's Stop
# the job going on, or the last one: which story and clip, the step it's on,
# how it ended. about: the reference being described, "" when a clip is
# written. told: its description, once there is one, for the panel that
# asked: {"id", "key", "text"}
JOB = {"path": None, "clip": 0, "step": "", "error": "", "note": "", "about": "", "told": None}


def _new_job(path=None, clip=0, step="", about=""):
    JOB.update(path=path, clip=clip, step=step, error="", note="", about=about, told=None)


STEPS = {
    "story-plan": "Planning the story",
    "caption": "Describing the references",
    "video-read": "Watching the reference videos",
    "motion-read": "Reading how the last clip ended",
    "dialogue": "Writing the dialogue",
    "dialogue-insert": "Repairing the spoken lines",
}

DEFAULT_UI = {"idea": "", "dialogue": "", "clips": 0, "ahead": 6, "steers": {}, "steer": "", "steer_clip": 0, "mode": "auto",
              "chain": "my story", "next_run": "auto", "think": False, "seed": 1,
              "frames": 124, "fps": 24.0, "held": 0, "trim": 0,
              "ref_notes": {}, "extra_refs": [], "song": False, "song_start": 0.0,
              "word_times": {}}


def user_root():
    import folder_paths
    base = getattr(folder_paths, "get_user_directory", None)
    root = base() if callable(base) else os.path.join(folder_paths.base_path, "user")
    return os.path.join(root, "h3_motion_context")


def parse_ui(text):
    try:
        o = json.loads(text or "{}")
    except (TypeError, ValueError):
        o = {}
    ui = o.get("story") if isinstance(o, dict) and isinstance(o.get("story"), dict) else o
    out = dict(DEFAULT_UI)
    if isinstance(ui, dict):
        for k, v in ui.items():
            if k in out and v is not None:
                out[k] = v
    out["ref_notes"] = out["ref_notes"] if isinstance(out["ref_notes"], dict) else {}
    # {clip: what should happen in it}
    out["steers"] = {int(k): str(v).strip()[:4000] for k, v in out["steers"].items()
                     if re.fullmatch(r"[1-9]\d{0,3}", str(k)) and str(v or "").strip()} \
        if isinstance(out["steers"], dict) else {}
    out["extra_refs"] = [str(x) for x in out["extra_refs"]
                         if isinstance(x, str)][:9] if isinstance(out["extra_refs"], list) else []
    for k, lo, hi in (("clips", 0, 500), ("ahead", 1, 20), ("seed", 1, 2 ** 32 - 1), ("frames", 9, 4000),
                      ("held", 0, 500), ("trim", 0, 500), ("steer_clip", 0, 9999)):
        try:
            out[k] = min(hi, max(lo, int(out[k])))
        except (TypeError, ValueError):
            out[k] = DEFAULT_UI[k]
    try:
        out["fps"] = min(240.0, max(1.0, float(out["fps"])))
    except (TypeError, ValueError):
        out["fps"] = 24.0
    try:
        out["song_start"] = min(36000.0, max(0.0, float(out["song_start"])))
    except (TypeError, ValueError):
        out["song_start"] = 0.0
    if out["song"]:
        out["dialogue"] = eng.with_word_times(str(out["dialogue"] or ""), out["word_times"])
    return out


def clean_chain(name):
    n = re.sub(r"[^\w \-]", "", str(name or "")).strip()[:80]
    return n or "my story"


# ---------------------------------------------------------------------------
# the LLM, through Nexus's setup
# ---------------------------------------------------------------------------

def cfg_online(cfg):
    """Whether the LLM is an online service, with nothing to load here."""
    return cfg.get("service") not in (None, "", "own")


def _make_room(cfg):
    """Give the LLM the machine. A model big enough for Story mostly sits in
    RAM, and next to ComfyUI's own copies of the video model and the text
    encoder it ran RAM full. On 8 and 16 GB cards they leave RAM too, and the
    render loads them again; bigger cards only free the graphics card, as
    before the upscale's decode. The log says what memory was free before
    and after."""
    from . import nexus_llm as llm
    if not (llm.needs_room(cfg) if cfg["own_server"] else cfg["free_comfy"]):
        return
    try:
        from .vram import clear_for
        clear_for("the LLM")
    except Exception as e:
        log.warning("[Story] Could not clear ComfyUI's models before the LLM (%s).", e)


class Captions(dict):
    """The LLM's descriptions of pictures, shared by every story on this
    computer and saved as they're made."""

    def __init__(self):
        self.path = os.path.join(user_root(), "story", "captions.json")
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                kept = json.load(f)
        except (OSError, ValueError):
            kept = {}
        super().__init__(kept if isinstance(kept, dict) else {})

    def __setitem__(self, key, text):
        super().__setitem__(key, text)
        self.save()

    def save(self):
        for old in list(self)[:-CAPTIONS_KEPT]:
            del self[old]
        eng.save(self.path, self)

    def forget(self, *jpgs):
        """Drop every description of this picture, or of these video frames."""
        start = eng.fingerprint(*jpgs) + ":"
        gone = [k for k in self if k.startswith(start)]
        for k in gone:
            del self[k]
        if gone:
            self.save()


def step_time(seconds, told, pictures=0):
    """One step's time for the log, with what llama-server says of it:
    "41.2 s (read 3100 tokens at 210/s with 5 pictures, wrote 480 at 17/s)".
    Reading includes looking at the pictures."""
    parts = []
    for word, n, rate in (("read", "prompt_n", "prompt_per_second"),
                          ("wrote", "predicted_n", "predicted_per_second")):
        try:
            text = "%s %d tokens at %.1f/s" % (word, int(told[n]), float(told[rate]))
        except (KeyError, TypeError, ValueError):
            continue
        if word == "read" and pictures:
            text += " with %d picture%s" % (pictures, "" if pictures == 1 else "s")
        parts.append(text)
    return "%.1f s%s" % (seconds, " (%s)" % ", ".join(parts) if parts else "")


class StoryLLM:
    """What the engine needs: ask(), prompt(), can_see, writer_sees and
    captions, on the LLM set up for Nexus (this computer's prefs).

    With a separate caption model picked in Nexus, that one looks at pictures
    (its vision file is the one set up) and the main model writes."""

    _wait_free = 10.0
    make_room = False      # clear ComfyUI's models before the LLM loads

    def __init__(self, think_any=False, on_step=None, check=None, make_room=False):
        from . import nexus_llm as llm
        self.make_room = make_room
        self.on_step = on_step or (lambda step: None)
        self.check = check or (lambda: None)       # raises when the user stopped it
        self._next = ""
        self._loaded = False
        from . import nexus_presets as store
        from .routes_nexus import user_dir
        self.llm = llm
        self.nexus_user = user_dir()
        cfg = llm.config(store.load_llm(self.nexus_user))
        self.base_thinking = cfg["thinking"]
        # the server allows thinking only when something this run may need it
        cfg = dict(cfg, thinking=bool(cfg["thinking"] or think_any),
                   ctx=max(STORY_CONTEXT, cfg["ctx"]))
        self.cfg = cfg
        self.can_see = cfg["own_server"] or bool(cfg["mmproj"])
        self.writer_sees = self.can_see and cfg["caption_model"] in ("", cfg["model"])
        self.identity = json.dumps([cfg["model"], cfg["caption_model"], cfg["url"]
                                    if cfg["own_server"] else ""])
        self.captions = Captions()

    def prompt(self, name):
        self._next = STEPS.get(name, "Writing the prompt")
        if name in NEXUS_PROMPTS:
            from . import nexus_enhance as enh
            return enh.read_prompt(self.nexus_user, NEXUS_PROMPTS[name])
        own = os.path.join(user_root(), "story", "prompts", name + ".txt")
        for p in (own, os.path.join(BUILTIN, name + ".txt")):
            if os.path.isfile(p):
                with open(p, "r", encoding="utf-8") as f:
                    text = f.read().strip()
                if text:
                    return text
        raise RuntimeError("The story's %s system prompt is missing." % name)

    def ask(self, system, text, pictures=(), labels=(), seed=1, think=None):
        self.check()
        if not self._loaded:
            self.on_step("Loading the LLM" if not cfg_online(self.cfg) else "Asking the LLM")
            if self.make_room:
                _make_room(self.cfg)
        cfg = self.cfg
        t0 = time.time()
        url = self.llm.server_url(cfg, for_caption=bool(pictures),
                               on_wait=lambda seconds: self.check())
        if time.time() - t0 > 1:
            log.info("[Story] Loading the LLM: %.1f s", time.time() - t0)
        self._loaded = True
        name = self._next or "Writing"
        self._name = name
        self.on_step(name)
        model = ((cfg["caption_model"] if pictures else "") or cfg["model"]) \
            if cfg["own_server"] else ""
        thinking = self.base_thinking if think is None else bool(think)

        def chat(thinking):
            t0, told = time.time(), {}
            try:
                return self._wait(lambda: send(thinking, told))
            finally:
                log.info("[Story] %s: %s", name, step_time(time.time() - t0, told, len(pictures)))

        def send(thinking, told):
            return self.llm.chat(
                url, system, text, images=list(pictures), labels=list(labels) or None,
                max_tokens=self.llm.answer_room(cfg, MAX_TOKENS, thinking),
                api_key=cfg.get("api_key", ""), service=cfg.get("service", ""),
                cancelled=self._gone.is_set, tell=self._hear,
                temperature=cfg["temperature"], model=model, sampling=cfg["sampling"],
                thinking=thinking, seed=seed, timeout=CHAT_SECONDS, timings=told)
        try:
            return self.llm.with_room(cfg, lambda: chat(thinking), lambda: _make_room(cfg))
        except self.llm.CutOff:
            if not thinking:
                raise
            log.info("[Story] The LLM ran out of room while thinking; asking again without.")
            return chat(False)

    def _hear(self, text):
        """What an online service is doing now; _wait shows it."""
        self._news = (text, time.time())

    def _show_news(self, shown):
        """Put it beside the step, with how long it has been, every few
        seconds: a service can take minutes. Returns what was shown."""
        from .nexus_llm import waited
        now = waited(self._name, *self._news)
        if now != shown:
            self.on_step(now)
        return now

    def _wait(self, work):
        """Run one request, checking for a stop while it's out. Stopping the
        LLM is what ends it, and an online request ends by itself; a server
        of the user's own is left to finish."""
        got = {}
        self._gone = gone = threading.Event()   # tells an online request to end
        self._news, shown = ("", time.time()), self._name

        def go():
            try:
                got["answer"] = work()
            except BaseException as e:
                got["error"] = e
        t = threading.Thread(target=go, name="h3-story-ask", daemon=True)
        t.start()
        while t.is_alive():
            t.join(0.25)
            shown = self._show_news(shown)
            try:
                self.check()
            except BaseException:
                gone.set()
                self.done(wait=0)
                raise
        if "error" in got:
            raise got["error"]
        return got["answer"]

    def done(self, wait=None):
        """Stop the LLM so the video model gets the memory. wait: seconds to
        give a request that's still out; none once the user stopped it."""
        if not self.cfg["own_server"]:
            self.llm.stop()
            return
        if wait is not None:
            self._wait_free = wait
        self.llm.free_own_server(self.cfg, self._wait_free)


# ---------------------------------------------------------------------------
# keeping the LLM loaded between Write next and Rewrite
# ---------------------------------------------------------------------------

_WARM = {"timer": None}


def _keep_warm():
    """Leave the LLM loaded for a while after a write from the panel, unless
    something is about to render. before_a_run() stops it for a run."""
    if _queue_busy():
        stop_llm()
        return
    t = threading.Timer(WARM_SECONDS, _cool)
    t.daemon = True
    _WARM["timer"] = t
    t.start()


def _not_warm():
    """Forget the timer. Whether the LLM had been left loaded."""
    t, _WARM["timer"] = _WARM["timer"], None
    if t is None:
        return False
    t.cancel()
    return True


def _cool():
    from .nexus_llm import REQUEST
    if REQUEST.locked():                  # Nexus's enhancer is using it: it's the enhancer's now
        _not_warm()
        return
    if LOCK.acquire(blocking=False):      # a write going on stops or keeps it itself
        try:
            if _not_warm():
                stop_llm()
        finally:
            LOCK.release()


def before_a_run(data):
    """ComfyUI calls this for every workflow it's sent, before it's queued:
    whatever is about to render, the LLM left loaded gets out of the way."""
    if _not_warm():
        stop_llm()
    return data


def _queue_busy():
    try:
        from server import PromptServer
        return PromptServer.instance.prompt_queue.get_tasks_remaining() > 0
    except Exception:
        return False


# ---------------------------------------------------------------------------
# which story, which clip
# ---------------------------------------------------------------------------

class Where:
    """Where this workflow's story lives and how its clips are found. Nexus
    has its own (nexus_story.py): what differs is in the methods under
    "what the workflow says"."""

    shows_refs = True          # the panel lists the references with their notes
    llm_place = "LLM"          # where the panel's LLM setup is, for messages

    def __init__(self, graph, ui, own_id=None, vae=None):
        self.graph, self.ui, self.own_id, self.vae = graph or {}, ui, own_id, vae
        self.save = src.save_latent(self.graph)
        if self.save and self.save["clip_index"] > 0:
            folder, name = src.chain_paths(self.save["prefix"])
            self._chain(folder, name, os.path.join(os.path.basename(folder), name))
        else:
            self.kind = "plain"
            chain = clean_chain(ui["chain"])
            self.folder = os.path.join(user_root(), "story", "chains", chain)
            self.name = chain
            self.path = os.path.join(self.folder, "story.json")
            self.label = chain
        self.ends = os.path.join(self.folder, self.name + "_story_ends")
        self.progress = os.path.join(self.ends, "progress.json")

    def _chain(self, folder, name, label):
        """The story of a Motion Context chain: kept beside its clips."""
        self.kind, self.folder, self.name, self.label = "chain", folder, name, label
        self.path = os.path.join(folder, name + "_story.json")

    # ---- what the workflow says ----

    def timing(self):
        return src.timing(self.graph, self.ui)

    def media_files(self):
        return src.media_files(self.graph)

    def keyframe_files(self):
        return src.keyframe_files(self.graph)

    def auto_mode(self):
        return src.mode(self.graph)

    def has_ref_node(self):
        return bool(src.nodes_of(self.graph, src.REF_NODE))

    def vae_problem(self):
        """What to do when the video VAE can't be found, or ""."""
        own = (self.graph.get(str(self.own_id)) or {}).get("inputs") or {}
        if self.vae is not None or isinstance(own.get("vae"), list) \
                or src.find_vae(self.graph, self.own_id):
            return ""
        return ("Wire the video VAE into the Story node: it can't find the one your "
                "workflow uses, and needs it to read how each clip ended.")

    def load_vae(self):
        return self.vae if self.vae is not None else src.load_vae(self.graph, self.own_id)

    def refmods(self):
        return []

    def clip_problem(self, n, k):
        return ("The story has %s, but Save Latent is on clip %d. Set the Chain node to "
                "clip %d, or Reset it and start over."
                % ("clips 1 to %d" % n if n else "no clips yet", k, n + 1))

    def keep(self, data, k):
        """Called before clip k's prompt and those after it are replaced."""

    # ---- the clips ----

    def take(self, k):
        """The stamp of clip k's saved latent, or None: a new take of the
        clip gets a new one."""
        try:
            path = src.latent_path(self.folder, self.name, k)
            return "%s:%d" % (os.path.basename(path), os.stat(path).st_mtime_ns)
        except OSError:
            return None

    def rendered(self, data, k):
        """Whether clip k has been rendered since its prompt was written. An
        older file is from another film or an earlier prompt."""
        if k < 1 or k > len(data["clips"]):
            return False
        e = data["clips"][k - 1]
        if self.kind == "chain":
            take = self.take(k)
            return bool(take) and int(take.rsplit(":", 1)[1]) / 1e9 > e.get("written", 0) - 2
        if e.get("rendered"):
            return True
        return src.newest_output(self.graph, e.get("written", 0), self.own_id) is not None

    def old_take(self, data, k):
        """Whether clip k's prompt was written from a take of the clip before
        it that has been replaced since."""
        if self.kind != "chain" or k < 2 or k > len(data["clips"]):
            return False
        after = data["clips"][k - 1].get("after")
        return bool(after) and after != self.take(k - 1)

    def new_brief(self, data, k):
        """Whether clip 1's prompt is from another idea or dialogue."""
        if k != 1 or not data["clips"]:
            return False
        first = data["clips"][0]
        text = str(self.ui["dialogue"] or "").strip()
        if self._new_idea(data) or bool(self.ui["song"]) != bool(first.get("song")):
            return True
        if not self.ui["song"]:
            blocks = eng.dialogue_blocks(text)
            if blocks:         # one block per clip: only clip 1's own counts
                said = lambda lines: [(l["speaker"], l["text"]) for l in lines]
                return said(blocks[0]) != said(first.get("lines") or [])
            return text != first.get("dialogue_src", "")
        # lyrics are often typed one clip at a time: only clip 1's own count
        t = self.timing()
        sung = eng.song_lines(text, 1, self.ui["song_start"], t["frames"], t["fps"], 0)
        return [l["text"] for l in sung] != [l["text"] for l in first.get("lines") or []]

    def _new_idea(self, data):
        idea = str(self.ui["idea"] or "").strip()
        return bool(idea) and idea != data.get("idea", "")

    def must_write(self, data, k):
        """Whether running clip k writes its prompt first. The user's own
        edit is never written over. Dialogue can be changed partway through a
        film, so on its own it only counts while clip 1 is all there is."""
        if k > len(data["clips"]):
            return True
        if data["clips"][k - 1].get("edited"):
            return False
        return self.old_take(data, k) or self.steer_waits(data, k) or (self.new_brief(data, k) and (
            self._new_idea(data) or len(data["clips"]) == 1))

    # the clip the panel's Rewrite is writing, 0 for anything else
    asked = 0

    def steer_next(self, data):
        """The clip the panel's steer box starts on: the first that isn't
        rendered yet."""
        return next((c["clip"] for c in data["clips"] if not self.rendered(data, c["clip"])),
                    self.next_to_write(data))

    def steers(self, data):
        """{clip: its steer}. A workflow from 1.3 and before has one steer
        and the clip it was for."""
        text, picked = str(self.ui["steer"] or "").strip(), self.ui["steer_clip"]
        if self.ui["steers"] or not text:
            return self.ui["steers"]
        was = next((k for k, t in used_steers(data).items() if t == text and picked in (0, k)), 0)
        return {was or picked or self.steer_next(data): text}

    def steer(self, data, k):
        """The steer clip k is written with, or ""."""
        return self.steers(data).get(k, "")

    def steer_waits(self, data, k):
        """Whether clip k has a steer and its prompt was written without
        it."""
        steer = self.steer(data, k)
        return bool(steer) and used_steers(data).get(k) != steer

    def run_clip(self, data):
        """The clip this run renders."""
        n = len(data["clips"])
        if self.kind == "chain":
            k = self.save["clip_index"]
            if k > n + 1 and not self.can_join(data, k):
                raise RuntimeError(self.clip_problem(n, k))
            return k
        if not n:
            return 1
        if self.ui["next_run"] == "same" or not self.rendered(data, n):
            return n
        return n + 1

    def next_to_write(self, data):
        """The first clip not written yet: after the clips made without
        Story, when Save Latent is past them."""
        k = self.save["clip_index"] if self.kind == "chain" else 0
        n = len(data["clips"])
        return k if k > n + 1 and self.can_join(data, k) else n + 1

    def can_join(self, data, k):
        """Whether the clips between the story's last one and clip k were
        made without Story, so the film can carry on after them. Behind a
        story already under way they have to be newer than it, and after Start
        over newer than that: older ones are from another film."""
        if self.kind != "chain" or k < 2 or not self.take(k - 1):
            return False
        n = len(data["clips"])
        since = data["clips"][-1].get("written", 0) if n else data.get("started", 0)
        return not since or all(self._made(i) > since for i in range(n + 1, k))

    def _made(self, k):
        take = self.take(k)
        return int(take.rsplit(":", 1)[1]) / 1e9 if take else 0.0

    def recorded(self, k):
        """The prompt Save Latent recorded in clip k's file, or ""."""
        return str(_labels(src.latent_path(self.folder, self.name, k)).get("prompt") or "").strip()

    def join(self, data, k):
        """Add the clips made without Story before clip k. Whether there
        were any."""
        n = len(data["clips"])
        if k <= n + 1 or not self.can_join(data, k):
            return False
        for i in range(n + 1, k):
            eng.join_clip(data, self.recorded(i), self._made(i))
        return True

    def ending(self, data, k):
        """The ending of clip k (to write clip k + 1), read once and kept."""
        os.makedirs(self.ends, exist_ok=True)
        meta = os.path.join(self.ends, "clip_%05d.json" % k)
        if self.kind == "chain":
            lat = src.latent_path(self.folder, self.name, k)
            if not os.path.isfile(lat):
                raise RuntimeError("Clip %d hasn't been rendered yet (no %s), so clip %d "
                                   "can't be written." % (k, os.path.basename(lat), k + 1))
            if not self.rendered(data, k):
                raise RuntimeError("Clip %d hasn't been rendered since its prompt was written: "
                                   "%s is older. Render clip %d first."
                                   % (k, os.path.basename(lat), k))
            kept = _read_ending(meta, self.take(k))
            if kept:
                return kept
            _not_warm()
            stop_llm()            # the decode needs the graphics card
            drop = _saved_drop(lat, self.timing()["trim"])
            with _like_a_run():
                vae = self.load_vae()
                try:
                    found = src.latent_ending(lat, vae, drop)
                finally:
                    del vae
                    _free_torch()
        else:
            kept = _read_ending(meta, None)
            if kept and data["clips"][k - 1].get("rendered"):
                return kept
            found = src.output_ending(self.graph, data["clips"][k - 1].get("written", 0),
                                      self.own_id, self.ui["fps"])
            if not found:
                raise RuntimeError("No video or images that this workflow made for clip %d "
                                   "were found, so clip %d can't be written. Render "
                                   "clip %d first (with a Save or Preview node)." % (k, k + 1, k))
            data["clips"][k - 1]["rendered"] = True
        _write_ending(meta, found)
        return found

    def forget_ending(self, k):
        meta = os.path.join(self.ends, "clip_%05d.json" % k)
        if os.path.isfile(meta):
            os.remove(meta)

    def refs(self):
        """The reference pictures with H3's numbers. Pictures added in the
        panel only count without a Reference to Video node: with one, H3
        only gets what's wired into it."""
        out = []
        for r in self.wired_refs():
            jpg = src.input_jpeg(r["name"]) if r["name"] else None
            if jpg is None:
                log.warning("[Story] Reference picture %d (%s) can't be read from the input "
                            "folder; it keeps its number, described by its note only.",
                            r["n"], r["name"] or "not from a Load Image node")
            out.append({"n": r["n"], "jpg": jpg,
                        "note": str(self.ui["ref_notes"].get(r["key"]) or "")})
        return out

    def wired_refs(self):
        """[{"n", "name", "key"}]; key is what the panel keeps its note under."""
        if src.nodes_of(self.graph, src.REF_NODE):
            found = src.ref_files(self.graph)
        else:
            found = [{"n": i, "name": n}
                     for i, n in enumerate(dict.fromkeys(self.ui["extra_refs"]), start=1)]
        return [dict(r, key=r["name"] or "picture %d" % r["n"]) for r in found]

    def ref_ids(self, k):
        """{label: the file's stamp} for everything the workflow gives H3 to
        look at or listen to in clip k. A music video's song is left out: it
        gives every clip another part."""
        mode = self.mode()
        if mode == "fl":
            files = self.keyframe_files()
            return {"%s frame" % w: src.file_stamp(files[w]) for w in ("first", "last")
                    if files[w] and (w == "last" or k == 1)}
        if mode != "ref":
            return {}
        out = {"<Picture %d>" % r["n"]: src.file_stamp(r["name"]) for r in self.wired_refs()}
        for m in self.media_files():
            if not (self.ui["song"] and m["slot"] == 1):
                out["<%s %d>" % (m["kind"], m["n"])] = src.file_stamp(m["name"])
        return out

    def refs_changed(self, data, k):
        """The references that differ from the ones clip k's prompt was
        written with: their labels. [] for a clip made without Story."""
        if not 0 < k <= len(data["clips"]) or data["clips"][k - 1].get("refs") is None:
            return []
        old, now = data["clips"][k - 1]["refs"], self.ref_ids(k)
        return sorted(t for t in set(old) | set(now) if old.get(t) != now.get(t))

    def media(self):
        """The reference videos and sounds, each with its note, and frames
        for a video that has none."""
        out = []
        for m in self.media_files():
            note = str(self.ui["ref_notes"].get(_media_key(m)) or "")
            jpgs, labels = src.video_frames(m["name"], m["load"]) \
                if m["kind"] == "Video" and not note.strip() else ([], [])
            out.append({"kind": m["kind"], "n": m["n"], "note": note, "sound": m["sound"],
                        "jpgs": jpgs, "labels": labels,
                        "song": bool(self.ui["song"]) and m["slot"] == 1})
        return out

    def keyframes(self):
        """The First / Last node's frames: {"first"/"last": {"name", "jpg",
        "note"} or None}."""
        out = {}
        for which, name in self.keyframe_files().items():
            jpg = src.input_jpeg(name) if name else None
            if name and jpg is None:
                log.warning("[Story] The %s frame %s isn't in the input folder.", which, name)
            out[which] = {"name": name, "jpg": jpg,
                          "note": str(self.ui["ref_notes"].get(name) or "")} if jpg else None
        return out

    def mode(self):
        m = self.ui["mode"]
        return m if m in ("ref", "t2v", "fl") else self.auto_mode()

    def job(self, data, k):
        t = self.timing()
        mode = self.mode()
        if mode == "ref" and not self.has_ref_node() and not self.ui["extra_refs"]:
            mode = "t2v"
        media = self.media() if mode == "ref" else []
        song = {"start": self.ui["song_start"],
                "audio": next((m["n"] for m in media if m["song"]), 0)} if self.ui["song"] else None
        return {"song": song, "media": media, "ref_ids": self.ref_ids(k), "idea": self.ui["idea"], "dialogue": self.ui["dialogue"],
                "clips": self.ui["clips"], "ahead": self.ui["ahead"],
                "steer": self.steer(data, k), "steers": self.steers(data), "rewrite": self.asked == k, "mode": mode,
                "refs": self.refs() if mode == "ref" else [],
                "refmods": self.refmods() if mode == "ref" else [], "frames": t["frames"],
                "keyframes": self.keyframes() if mode == "fl" else {},
                "fps": t["fps"], "held": t["held"], "trim": t["trim"],
                "think": bool(self.ui["think"]), "seed": self.ui["seed"],
                "voices": self.voices() if mode == "ref" else None}

    def voices(self):
        """The chain's saved voices, for the clips their people speak in:
        see story_engine.pick_voices(). Only Nexus has them."""
        return None

    def settle_voices(self, data, entry):
        """Right before a clip with a finished prompt runs."""

    def wipe(self):
        """Start over. The new story keeps when that was: the clips already
        in the folder are the old film's, not ones to carry on from."""
        import shutil
        data = dict(eng.new_story(), started=time.time())
        eng.save(self.path, data)
        shutil.rmtree(self.ends, ignore_errors=True)
        return data


def used_steers(data):
    """{clip: the steer its prompt was written with}. Before 1.4 there was
    one, kept as {"text", "clip"}."""
    used = data.get("steer_used") or {}
    if "text" in used:
        return {used.get("clip", 0): used["text"]} if used["text"] else {}
    return {int(k): t for k, t in used.items()}


def _media_key(m):
    """What the panel keeps a reference video's or sound's note under."""
    return "%s: %s" % (m["kind"].lower(), m["name"] or m["n"])


def _labels(latent_file):
    """What Save Latent recorded in a clip's file."""
    try:
        from safetensors import safe_open
        with safe_open(latent_file, "pt") as f:
            return f.metadata() or {}
    except Exception:
        return {}


def _saved_drop(latent_file, fallback):
    """The Geiru drop Save Latent recorded for this clip, in frames, or the
    workflow's own setting when the clip has no record of it."""
    try:
        return int(_labels(latent_file)["geiru_drop"])
    except (KeyError, ValueError):
        return int(fallback)


def _read_ending(meta, stamp):
    try:
        with open(meta, "r", encoding="utf-8") as f:
            m = json.load(f)
        if stamp is not None and m.get("from") != stamp:
            return None
        jpgs = []
        for name in m["files"]:
            with open(os.path.join(os.path.dirname(meta), name), "rb") as f:
                jpgs.append(f.read())
        return {"jpgs": jpgs, "notes": m["notes"], "from": m.get("from")}
    except Exception:
        return None


def _write_ending(meta, found):
    base = os.path.splitext(os.path.basename(meta))[0]
    files = []
    for i, jpg in enumerate(found["jpgs"]):
        name = "%s_%d.jpg" % (base, i)
        with open(os.path.join(os.path.dirname(meta), name), "wb") as f:
            f.write(jpg)
        files.append(name)
    with open(meta, "w", encoding="utf-8") as f:
        json.dump({"files": files, "notes": found["notes"], "from": found.get("from")}, f)


def _free_torch():
    try:
        import comfy.model_management as mm
        from .vram import _release_compiler_graph
        _release_compiler_graph(mm)
        mm.soft_empty_cache()
    except Exception:
        pass


@contextlib.contextmanager
def _like_a_run():
    """ComfyUI runs nodes with PyTorch's training records off. A write from
    the panel happens outside a run, where a decode would keep them for every
    layer and take far more memory."""
    try:
        import torch
        off = torch.inference_mode()
    except (ImportError, AttributeError):
        off = contextlib.nullcontext()
    with off:
        yield


def preflight(where, llm):
    """Before clip 1 is written: what every later clip will need, so a chain
    doesn't stop after its first render. A film of one clip needs neither."""
    if where.ui["clips"] == 1:
        return
    need = []
    if not llm.can_see:
        need.append("Pick a vision file (mmproj) under %s: every clip after the first is "
                    "written from how the last one ended." % where.llm_place)
    if where.kind == "chain" and where.vae_problem():
        need.append(where.vae_problem())
    if need:
        raise RuntimeError("The clips after this one couldn't be written with this setup, so "
                           "nothing was started. " + " ".join(need) + " For a single clip, set Clips to 1.")


def _progress(where):
    """The finished steps of a write that failed, if any."""
    try:
        with open(where.progress, "r", encoding="utf-8") as f:
            kept = json.load(f)
        return kept if isinstance(kept, dict) else {}
    except (OSError, ValueError):
        return {}


def write(where, data, k, on_step=None, check=None, warm=False):
    """Write clip k with the LLM and save the story. A write that fails or is
    stopped keeps its finished steps, so the next try picks up there. warm:
    the LLM stays loaded for a while, for the panel's next write."""
    step = on_step or (lambda s: None)
    began = time.time()
    if 0 < where.ui["clips"] < k:       # before the last clip's ending is decoded for nothing
        raise RuntimeError("Clips is set to %d and they're all written. Raise Clips to "
                           "keep going, or start over." % where.ui["clips"])
    first = k == 1 or where.join(data, k)
    if k > 1:
        step("Getting clip %d's last frames" % (k - 1))
    ending = where.ending(data, k - 1) if k > 1 else None
    if ending:
        log.info("[Story] Getting clip %d's last frames: %.1f s", k - 1, time.time() - began)
    job = where.job(data, k)
    if ending:
        job["ending"] = ending
    loaded = _not_warm()           # left loaded by the last write: the room is made
    llm = StoryLLM(think_any=job["think"], on_step=step, check=check, make_room=not loaded)
    if first:
        preflight(where, llm)
    where.keep(data, k)
    memo = eng.Memo(llm, _progress(where))
    wrote = False
    try:
        entry, note = eng.write_clip(memo, data, k, job, log=log.info)
        wrote = True
    finally:
        if wrote:
            with contextlib.suppress(OSError):
                os.remove(where.progress)
        elif memo.kept:
            with contextlib.suppress(OSError):
                eng.save(where.progress, memo.kept)
        if wrote and warm:
            _keep_warm()
        else:
            llm.done()
    log.info("[Story] Clip %d written in %.1f s", k, time.time() - began)
    data["steer_used"] = {str(n): t for n, t in used_steers(data).items() if n < k}
    if job["steer"]:
        data["steer_used"][str(k)] = job["steer"]
    eng.save(where.path, data)
    return entry, note


def view(where, data, note=""):
    """The story as the panel shows it."""
    clips, run = [], _safe(lambda: where.run_clip(data))
    for c in data["clips"]:
        clips.append({"clip": c["clip"], "prompt": c["prompt"], "beat": c.get("beat", ""),
                      "lines": c.get("lines") or [], "waiting": c.get("queue_after") or [],
                      "note": c.get("note", ""), "seed": c.get("seed") or 0, "edited": bool(c.get("edited")),
                      "voices": c.get("voices") or [],
                      "old_take": where.old_take(data, c["clip"]),
                      "joined": bool(c.get("joined")), "song": bool(c.get("song")),
                      "rendered": where.rendered(data, c["clip"])})
        # a finished clip was right for its time: only the ones still to run
        # are held against the workflow as it is now
        still = c["clip"] == run or not clips[-1]["rendered"]
        clips[-1]["refs_changed"] = where.refs_changed(data, c["clip"]) if still else []
    beats = data.get("beats") or {}
    busy = LOCK.locked() and JOB["path"] == where.path
    mine = JOB["path"] == where.path
    timing = where.timing()
    timing["words"] = [int(eng.speech_seconds(timing["frames"], timing["fps"], held,
                                              timing["trim"]) * eng.WORDS_PER_SECOND)
                       for held in (0, timing["held"])]      # clip 1, later clips
    return {"chain": where.label, "kind": where.kind, "plan": data.get("plan_header", ""),
            "cast": eng.cast(data.get("plan_header", "")),
            "beats": [{"n": int(n), "text": beats[n],
                       "locked": int(n) in (data.get("locked") or [])}
                      for n in sorted(beats, key=int)],
            "clips": clips, "planned": data.get("clips_planned", 0),
            "run_clip": run,
            "next_write": where.next_to_write(data), "note": note,
            "refs": where.wired_refs(), "ref_node": where.has_ref_node(),
            "media": [{"kind": m["kind"], "n": m["n"], "slot": m["slot"], "name": m["name"] or "",
                       "key": _media_key(m)} for m in where.media_files()],
            "join": _safe(lambda: _joining(where, data)),
            "mode": where.mode(),
            "auto_mode": where.auto_mode(), "keyframes": where.keyframe_files(),
            "timing": timing,
            "steer_used": used_steers(data),
            "steer_next": _safe(lambda: where.steer_next(data)) or 1,
            "busy": busy, "writing_clip": JOB["clip"] if busy else 0,
            "step": JOB["step"] if mine else "", "error": JOB["error"] if mine else "",
            "described": None if busy or not where.shows_refs else _safe(lambda: descriptions(where)),
            "about": JOB["about"] if mine else "", "told": JOB["told"] if mine else None}


def _joining(where, data):
    """The clips Story would carry on from without having written them:
    {"first", "last", "without": the ones with no prompt recorded}."""
    n, k = len(data["clips"]), where.next_to_write(data)
    if k <= n + 1:
        return None
    return {"first": n + 1, "last": k - 1,
            "without": [i for i in range(n + 1, k) if not where.recorded(i)]}


def _safe(fn):
    try:
        return fn()
    except Exception:
        return None


# ---------------------------------------------------------------------------
# the node
# ---------------------------------------------------------------------------

class MiniMaxH3MotionContextStory:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {"story_ui": ("STRING", {"default": "{}"})},
            "optional": {
                "vae": ("VAE", {"tooltip": "Optional. The video VAE, only if the Story node "
                                           "can't find it in your workflow on its own."}),
            },
            "hidden": {"graph": "PROMPT", "unique_id": "UNIQUE_ID"},
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("prompt",)
    OUTPUT_TOOLTIPS = ("This run's clip prompt, for H3's text input.",)
    FUNCTION = "run"
    CATEGORY = "conditioning/minimax"
    DESCRIPTION = ("An LLM writes a whole chained film from a general idea: the plan, "
                   "the dialogue and every clip's prompt, each picking up where the "
                   "last clip ended.")

    @classmethod
    def IS_CHANGED(cls, story_ui="{}", graph=None, unique_id=None, **kwargs):
        """Unchanged when this run hands out a prompt the clip already has, so
        ComfyUI keeps everything after this node cached (a refine unbypassed
        on a fixed seed picks up where it left off). Changed when a clip has
        to be written, or its prompt was edited or rewritten."""
        return fingerprint(story_ui, graph, unique_id)

    def run(self, story_ui="{}", vae=None, graph=None, unique_id=None):
        where = Where(graph, parse_ui(story_ui), unique_id, vae)
        return (clip_for_run(where, unique_id)["prompt"],)


def clip_for_run(where, node, on_step=None):
    """The clip this run renders, written first when it has no prompt that
    still fits. node: the panel to tell. on_step hears each writing step."""
    _take_turn()
    try:
        data = eng.load(where.path)
        k = where.run_clip(data)
        note = ""
        if where.must_write(data, k):
            _new_job(where.path, k, "Starting")

            def step(st):
                JOB["step"] = st
                _send(node, {"step": st})
                if on_step:
                    on_step(st)
            _send(node, {"writing": k})
            try:
                entry, note = write(where, data, k, on_step=step, check=_check_run)
            except BaseException as e:
                JOB["error"] = tidy(e) or "Stopped."
                raise
            finally:
                JOB["step"] = ""
        else:
            entry = data["clips"][k - 1]
            _new_job()
            if not entry["prompt"].strip():
                raise RuntimeError("Clip %d was made without Story and its prompt wasn't "
                                   "recorded. Type it into the clip's Prompt box, or press "
                                   "Rewrite." % k)
            note = "Clip %d already has a prompt, so it runs with it." % k
            if where.old_take(data, k):
                note += (" You edited it, so it was kept, but clip %d has a new take since. "
                         "Press Rewrite to write it from that one." % (k - 1))
            elif where.new_brief(data, k):
                note += (" The story idea or your dialogue changed since it was written. "
                         "Press Rewrite to use them.")
            if where.steer_waits(data, k):
                note += (" You edited it, so it was kept and your steer wasn't used. Press "
                         "Rewrite to write it with the steer.")
            changed = where.refs_changed(data, k)
            if changed:
                note += (" It was written with other references (%s). Press Rewrite to write "
                         "it with the ones used now." % ", ".join(changed))
            where.settle_voices(data, entry)
        if where.kind == "plain":
            # this run renders clip k: its ending is read from what the
            # workflow writes from now on
            entry.update(written=src.now(), rendered=False)
            where.forget_ending(k)
        eng.save(where.path, data)
    finally:
        LOCK.release()
    _tell(node, where, data, note)
    _not_warm()
    stop_llm()
    return entry


def let_writing_finish():
    """Wait for a write from a panel before a run takes the graphics card,
    so the run never stops the LLM under it."""
    _take_turn()
    LOCK.release()


def _check_run():
    """Raises when ComfyUI's cancel, or the panel's Stop, was pressed during
    a run."""
    try:
        import comfy.model_management as mm
        stop, over = mm.throw_exception_if_processing_interrupted, mm.InterruptProcessingException
    except (ImportError, AttributeError):
        stop, over = (lambda: None), eng.Stopped
    stop()
    if CANCEL.is_set():
        CANCEL.clear()
        raise over()


def _check_panel():
    if CANCEL.is_set():
        CANCEL.clear()
        raise eng.Stopped("Stopped.")


def _take_turn():
    """Take LOCK for a run, still answering ComfyUI's cancel while a write
    from the panel finishes."""
    while not LOCK.acquire(timeout=0.25):
        try:
            import comfy.model_management as mm
        except ImportError:
            continue
        mm.throw_exception_if_processing_interrupted()
    CANCEL.clear()


def _running_graph(unique_id):
    """The workflow being run. ComfyUI doesn't hand IS_CHANGED the workflow
    (PROMPT), but the run is already in the queue's running list."""
    try:
        from server import PromptServer
        running, _ = PromptServer.instance.prompt_queue.get_current_queue()
    except Exception:
        return None
    for item in running or []:
        g = item[2] if len(item) > 2 else None
        if isinstance(g, dict):
            n = g.get(str(unique_id))
            if isinstance(n, dict) and n.get("class_type") == "MiniMaxH3MotionContextStory":
                return g
    return None


def fingerprint(story_ui, graph, unique_id):
    """What IS_CHANGED returns: the prompt this run would hand out, when the
    clip already has one; otherwise always changed. Anything unclear counts
    as changed, so a run never renders with a stale prompt."""
    try:
        if not graph:
            graph = _running_graph(unique_id)
        if not graph:
            return float("nan")
        where = Where(graph, parse_ui(story_ui), unique_id)
        data = eng.load(where.path)
        k = where.run_clip(data)
        if where.must_write(data, k):
            return float("nan")          # this run writes the clip
        import hashlib
        key = "%s|%d|%s" % (where.path, k, data["clips"][k - 1]["prompt"])
        return hashlib.sha1(key.encode("utf-8")).hexdigest()
    except Exception:
        return float("nan")


def stop_llm():
    """Whichever LLM is set up gives its memory back."""
    try:
        from . import nexus_llm as llm, nexus_presets as store
        from .routes_nexus import user_dir
        llm.stop()
        llm.free_own_server(llm.config(store.load_llm(user_dir())))
    except Exception as e:
        log.warning("[Story] Could not stop the LLM (%r).", e)


def _send(unique_id, payload):
    """Tell the panel something. Safe from any thread."""
    try:
        from server import PromptServer
        PromptServer.instance.send_sync(EVENT, dict(payload, node=str(unique_id)))
    except Exception:
        pass


def _tell(unique_id, where, data, note):
    _send(unique_id, {"view": view(where, data, note)})


def _look_at(where, key):
    """What the LLM is shown of a reference and how it's asked about it, as
    when a clip is written: (jpgs, labels, what it is, system prompt)."""
    video = next((m for m in where.media_files()
                  if m["kind"] == "Video" and _media_key(m) == key), None)
    if video:
        jpgs, labels = src.video_frames(video["name"], video["load"])
        return jpgs, labels, "a reference video", "video-read"
    frames = where.keyframe_files() if where.mode() == "fl" else {}
    which = next((w for w in ("first", "last") if frames.get(w) == key), "")
    return ([j for j in [src.input_jpeg(key)] if j], ["<Picture 1>"],
            "the %s frame of a video" % which if which else "a reference image", "caption")


_LOOKED = {}        # a reference's file as it was -> its key in Captions, so it's read once


def descriptions(where):
    """{reference: the LLM's description the next clip would use}, for the
    ones that have one and no note of the user's own."""
    llm = StoryLLM()
    if not llm.captions:
        return {}
    if where.mode() == "fl":
        files = [(f, f) for f in where.keyframe_files().values() if f]
    else:
        files = [(r["key"], r["name"]) for r in where.wired_refs() if r["name"]] + \
                [(_media_key(m), m["name"]) for m in where.media_files()
                 if m["kind"] == "Video" and m["name"]]
    out = {}
    for key, name in files:
        if str(where.ui["ref_notes"].get(key) or "").strip():
            continue
        # a video wired to start later or skip frames is another video
        load = next((m["load"] for m in where.media_files() if _media_key(m) == key), None)
        seen = json.dumps([where.mode(), where.keyframe_files().get("first") == key, name, src.file_stamp(name),
                           load, llm.identity], default=str)
        if seen not in _LOOKED:
            jpgs, _, what, prompt = _look_at(where, key)
            if len(_LOOKED) > 200:
                _LOOKED.clear()
            _LOOKED[seen] = (jpgs and eng.fingerprint(*jpgs), what, prompt)
        mark, what, prompt = _LOOKED[seen]
        text = mark and llm.captions.get(eng.caption_key(llm, mark, what, prompt))
        if text:
            out[key] = text.strip()
    return out


def describe(where, key, on_step=None, check=None):
    """Have the LLM describe one reference now: its text. It replaces the
    description kept for every story, unless it fails."""
    jpgs, labels, what, prompt = _look_at(where, key)
    if not jpgs:
        raise ValueError("That reference isn't in the input folder.")
    name = "Describing the %s" % ("video" if prompt == "video-read" else "picture")

    def step(text):
        for was in (STEPS["caption"], STEPS["video-read"]):
            text = text.replace(was, name)
        if on_step:
            on_step(text)
    loaded, began, done = _not_warm(), time.time(), False
    llm = StoryLLM(on_step=step, check=check, make_room=not loaded)
    log.info("[Story] Describing %s with %s.", key, llm.llm.who(llm.cfg, True))
    kept = dict(llm.captions)
    try:
        llm.captions.forget(*jpgs)
        text = eng._caption(llm, {}, jpgs, what, labels, where.ui["seed"], eng._BLIND, prompt).strip()
        done = True
    finally:
        if done:
            _keep_warm()
        else:
            for k, v in kept.items():
                dict.setdefault(llm.captions, k, v)
            llm.captions.save()
            llm.done()
    log.info("[Story] %s described in %.1f s", key, time.time() - began)
    return text


def write_in_background(where, clip, node, about=""):
    """The panel's Write next, Rewrite and Describe (about: the reference to
    describe): the LLM work runs on its own
    thread, so no request waits on it. Progress and the finished clip go to
    the panel as events; the panel also asks for the state until the job
    is done, so a missed event can't leave it blank. Call holding LOCK;
    the thread releases it."""
    CANCEL.clear()
    _new_job(where.path, clip, "Starting", about)

    def step(st):
        JOB["step"] = st
        _send(node, {"step": st})

    def work():
        data = None
        try:
            if about:
                text = describe(where, about, on_step=step, check=_check_panel)
                JOB.update(step="", told={"id": time.time_ns() // 1000, "key": about, "text": text},
                           note="Described. Read the note and change what you like.")
                return
            data = eng.load(where.path)
            k = int(clip or where.next_to_write(data))
            where.asked = int(clip or 0)
            JOB["clip"] = k
            _, note = write(where, data, k, on_step=step, check=_check_panel, warm=True)
            JOB.update(step="", note=note or "Clip %d written." % k)
        except eng.Stopped:
            log.info("[Story] Stopped.")
            JOB.update(step="", note="Stopped." if about else
                       "Stopped. The steps already done are kept for the next try.")
        except Exception as e:      # anything: the panel must hear how it ended
            log.exception("[Story] %s failed", "describing %s" % about if about else "writing")
            JOB.update(step="", error=tidy(e) or e.__class__.__name__)
        finally:
            LOCK.release()
            tell()

    def tell():
        try:
            out = view(where, eng.load(where.path), JOB["note"])
        except Exception:
            out = None
        _send(node, {"view": out, "error": JOB["error"], "done": True})

    threading.Thread(target=work, name="h3-story-write", daemon=True).start()


NODE_CLASS_MAPPINGS = {"MiniMaxH3MotionContextStory": MiniMaxH3MotionContextStory}
NODE_DISPLAY_NAME_MAPPINGS = {"MiniMaxH3MotionContextStory": "H3 Motion Context Story"}


# ---------------------------------------------------------------------------
# routes for the panel
# ---------------------------------------------------------------------------

def register_story_routes():
    try:
        from aiohttp import web
        from server import PromptServer
    except ImportError:
        return
    server = getattr(PromptServer, "instance", None)
    if server is None or getattr(register_story_routes, "_done", False):
        return
    register_story_routes._done = True
    if callable(getattr(server, "add_on_prompt_handler", None)):
        server.add_on_prompt_handler(before_a_run)
    import asyncio
    from .csrf_guard import require_same_origin
    routes = server.routes

    async def _off(work, *args):
        return await asyncio.get_running_loop().run_in_executor(None, work, *args)

    def _bad(msg, status=400):
        return web.json_response({"error": tidy(msg)}, status=status)

    async def _where(request):
        try:
            body = await request.json()
        except Exception:
            return None, None
        if not isinstance(body, dict):
            return None, None
        if isinstance(body.get("nexus"), dict):
            from .nexus_story import NexusWhere
            return NexusWhere(body["nexus"], body.get("node")), body
        graph = body.get("graph") if isinstance(body.get("graph"), dict) else {}
        ui = parse_ui(json.dumps(body.get("ui") or {}))
        return Where(graph, ui, body.get("node")), body

    def _route(name):
        """A POST route whose workflow or story problems reach the panel as a
        message."""
        def wrap(handler):
            async def run(request):
                try:
                    where, body = await _where(request)
                    if where is None:
                        return _bad("Bad request body.")
                    return await handler(where, body)
                except (RuntimeError, ValueError, OSError) as e:
                    return _bad(str(e))
            return routes.post(PREFIX + name)(require_same_origin(run))
        return wrap

    @_route("/state")
    async def _state(where, body):
        return web.json_response(await _off(lambda: view(where, eng.load(where.path))))

    async def _start(where, body, clip=0, about=""):
        """Start a job in the background; the panel gets its first state."""
        if _queue_busy():
            return _bad("Wait for the render to finish: the LLM would take memory the "
                        "video model is using.", 409)
        from .nexus_llm import REQUEST
        if REQUEST.locked():
            return _bad("The LLM is still busy with the enhancer's last request.", 409)
        if not LOCK.acquire(blocking=False):
            return _bad("A story is still being written. Wait for it to finish.", 409)
        try:
            write_in_background(where, clip, body.get("node"), about)
        except Exception as e:
            LOCK.release()
            return _bad(str(e))
        try:
            out = await _off(lambda: view(where, eng.load(where.path)))
        except (RuntimeError, ValueError, OSError):
            out = {}
        out.update(started=True, busy=True, step=JOB["step"], about=about, told=None, error="")
        return web.json_response(out)

    @_route("/write")
    async def _write(where, body):
        clip = int(body.get("clip") or 0)
        if clip < 0:
            raise ValueError("There is no clip %d." % clip)
        return await _start(where, body, clip)

    @_route("/edit")
    async def _edit(where, body):
        def work():
            data = eng.load(where.path)
            if "lock_all" in body:
                eng.lock_beats(data, bool(body["lock_all"]))
            elif "beat" in body:
                eng.set_beat(data, body["beat"], body.get("text"),
                             None if body.get("lock") is None else bool(body["lock"]))
            else:
                k = int(body.get("clip") or 0)
                if not 0 < k <= len(data["clips"]):
                    raise ValueError("There is no clip %d." % k)
                text = str(body.get("text") or "").strip()
                if not text:
                    raise ValueError("A prompt can't be empty.")
                where.keep(data, k)
                eng.edit_prompt(data, k, text)
            eng.save(where.path, data)
            return data
        if not LOCK.acquire(blocking=False):
            return _bad("Wait for the clip being written to finish.", 409)
        try:
            data = await _off(work)
        finally:
            LOCK.release()
        return web.json_response(await _off(lambda: view(where, data, "Saved.")))

    @_route("/start_over")
    async def _start_over(where, body):
        if not LOCK.acquire(blocking=False):
            return _bad("A story is still being written. Wait for it to finish.", 409)
        try:
            data = await _off(where.wipe)
            _new_job()
        finally:
            LOCK.release()
        return web.json_response(await _off(lambda: view(where, data, "Started over.")))

    @_route("/cancel")
    async def _cancel(where, body):
        if LOCK.locked() and JOB["path"] == where.path:
            log.info("[Story] Stop was pressed.")
            CANCEL.set()
        return web.json_response({"ok": True})

    @_route("/describe")
    async def _describe(where, body):
        key = str(body.get("name") or "")
        if not key:
            raise ValueError("Which reference should be described?")
        return await _start(where, body, about=key)
