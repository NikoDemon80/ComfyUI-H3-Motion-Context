"""Story inside Nexus (nexus_story.py): a chain written and "rendered" from
Nexus's own settings, with a stand-in LLM, models and clip files. No torch.

    python tests/_nexus_story_test.py
"""

import json
import os
import sys
import tempfile
import time
import types
from unittest.mock import patch

_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_PKG_DIR, "tests"))
FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("  " + str(detail)[:1500] if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


ROOT = tempfile.mkdtemp(prefix="nx_story_")
OUT, INP, USER = (os.path.join(ROOT, d) for d in ("output", "input", "user"))
for d in (OUT, INP, USER):
    os.makedirs(d)
fp = types.ModuleType("folder_paths")
fp.base_path = ROOT
fp.get_output_directory = lambda: OUT
fp.get_temp_directory = lambda: ROOT
fp.get_user_directory = lambda: USER
fp.get_input_directory = lambda: INP
fp.get_annotated_filepath = lambda name: os.path.join(INP, name)
fp.get_filename_list = lambda kind: []
fp.get_full_path = lambda kind, name: None
sys.modules["folder_paths"] = fp

pkg = types.ModuleType("nxst_pkg")
pkg.__path__ = [_PKG_DIR]
sys.modules["nxst_pkg"] = pkg
from nxst_pkg import story_sources as src  # noqa: E402
from nxst_pkg import story_node as story  # noqa: E402
from nxst_pkg import story_engine as eng  # noqa: E402
from nxst_pkg import nexus_story as nx  # noqa: E402
from nxst_pkg import nexus_llm as llm  # noqa: E402
from _story_engine_test import FakeLLM, raises  # noqa: E402

# clip files are JSON here: only what Save Latent records in them matters
story._labels = lambda path: json.load(open(path)) if os.path.isfile(path) else {}
src.input_jpeg = lambda name: open(os.path.join(INP, name), "rb").read() \
    if os.path.isfile(os.path.join(INP, name)) else None
src.video_frames = lambda name, load=None: ([b"v1", b"v2"], ["Frame 1", "Frame 2"])
READ = []
src.latent_ending = lambda path, vae, drop: READ.append((os.path.basename(path), vae, drop)) or {
    "jpgs": [b"end"], "notes": ["Frame 1 of 1"],
    "from": "%s:%d" % (os.path.basename(path), os.stat(path).st_mtime_ns)}
nx.models.CACHE = types.SimpleNamespace(vaes=lambda cfg: ("the video VAE", None))
nx.models.preflight = lambda cfg, **k: None
nx.models.check_loras = lambda cfg: None
nx.models._check_vaes = lambda cfg: None
story._free_torch = lambda: None
LLM = FakeLLM()
story.StoryLLM = lambda **k: LLM
FakeLLM.done = lambda self: None

for n in ("ana.png", "diner.png", "off.png", "walk.mp4", "voice.wav", "first.png", "last.png"):
    with open(os.path.join(INP, n), "wb") as f:
        f.write(b"\xff\xd8" + n.encode())


def state(**more):
    st = {"prompt_mode": "story", "mode": "ref", "chain_folder": "diner", "clip_index": 1,
          "frames": 124, "context_length": 22, "geiru_drop": True,
          "ref_images": [{"name": "off.png", "enabled": False},
                         {"name": "ana.png", "role": "appearance", "note": "a woman in a red coat"},
                         {"name": "diner.png", "role": "scene"}],
          "ref_videos": [{"name": "walk.mp4", "use_audio": False}],
          "ref_audios": [{"name": "voice.wav", "note": "Ana's voice"}],
          "refmods": [{"name": "neon.safetensors", "strength": 0.8}],
          "refmod_info": [{"name": "neon.safetensors", "concept": "style", "description": "neon light"}],
          "story": {"idea": "two hunters argue", "clips": 3}}
    st.update(more)
    return st


SAID = []
report = lambda **f: SAID.append(f)
T = [time.time() + 5]


def render(st, prompt, clip=None, chain="diner"):
    """A finished take of the clip, with the prompt its file records."""
    k = clip or st["clip_index"]
    d = os.path.join(OUT, "Nexus", chain)
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "clip_%05d.safetensors" % k)
    with open(p, "w") as f:
        json.dump({"prompt": prompt, "geiru_drop": "17"}, f)
    # newer than the last one and than now, however slow this machine is
    T[0] = max(T[0], time.time()) + 5
    os.utime(p, (T[0], T[0]))
    return p


def run(st):
    out = nx.write_for_run(st, "io", report)
    return out["user_prompt"], out


def data():
    return eng.load(os.path.join(OUT, "Nexus", "diner", "clip_story.json"))


def main():
    check("only when the panel is set to Story", nx.on(state()) and not nx.on({"prompt_mode": "single"}) and not nx.on(None))
    w = nx.NexusWhere(state(clip_index=2), "io")
    t = w.timing()
    check("timing is Nexus's own", (t["frames"], t["fps"], t["held"], t["trim"], t["unread"]) == (124, 24.0, 22, 17, []), t)
    check("the story sits beside the chain's clips", w.path == os.path.join(OUT, "Nexus", "diner", "clip_story.json"), w.path)
    check("looking makes no folder", not os.path.exists(w.folder))
    v = story.view(w, eng.new_story())
    check("the panel's view", v["mode"] == "ref" and v["timing"]["words"] == [11, 8]
          and [r["name"] for r in v["refs"]] == ["ana.png", "diner.png"], v)

    # ---- clip 1 ----
    p1, out = run(state())
    check("the run gets the clip's prompt", p1 and out["use_enhanced"] is False and data()["clips"][0]["prompt"] == p1)
    msg = [c for c in LLM.calls if "USER'S REQUEST: " in c["text"]][-1]["text"]
    check("references: on ones only, renumbered, with note and role",
          "<Picture 1> image: a woman in a red coat Used as an appearance reference" in msg
          and "<Picture 2> image: " in msg and "Used as a scene reference" in msg and "<Picture 3>" not in msg, msg[-900:])
    check("video and sound references", "<Video 1> video clip: a dancer spins on a rooftop" in msg
          and "Its own sound" not in msg and "<Audio 1> audio: Ana's voice" in msg, msg[-900:])
    with patch.object(nx.refs, "has_sound", lambda name: True):
        m = [(x["kind"], x["n"], x["sound"]) for x in nx.NexusWhere(state(ref_videos=[{"name": "walk.mp4"}]), "io").media_files()]
    check("a heard video's sound is <Audio 1>, your sound <Audio 2>", m == [("Video", 1, 1), ("Audio", 2, 0)], m)
    check("RefMods are told to the LLM", "style: neon light" in msg, msg[-400:])
    check("progress steps reach the strip", SAID[0]["stage"] == "story" and SAID[-1]["state"] == "done"
          and any(s["note"] for s in SAID[1:-1]) if len(SAID) > 2 else SAID[-1]["state"] == "done", SAID)
    n = len(LLM.calls)
    render(state(), "trigger word, " + p1)
    p1b, _ = run(state(seed=5))
    check("a re-roll keeps the prompt", p1b == p1 and len(LLM.calls) == n and SAID[-1]["note"] == "already written", SAID[-1])

    # ---- clip 2 ----
    p2, _ = run(state(clip_index=2))
    check("clip 2 is written from clip 1's ending, with Nexus's VAE",
          READ[-1] == ("clip_00001.safetensors", "the video VAE", 17) and data()["clips"][1]["prompt"] == p2, READ)
    render(state(), p2, 2)
    try:
        run(state(clip_index=5))
        check("too far ahead is refused in Nexus's words", False)
    except RuntimeError as e:
        check("too far ahead is refused in Nexus's words", "Clip being made is 5. Set it to 3" in str(e), e)

    # ---- takes ----
    d = data()
    said1 = d["clips"][0]["lines"]
    w = nx.NexusWhere(state(), "io")
    w.keep(d, 1)
    d["clips"][0].update(prompt="A rewritten prompt.", lines=[], written=T[0] + 1)
    eng.save(w.path, d)
    nx.follow_take("diner", 1)       # the older take is picked again
    d = data()
    check("picking a take brings back its prompt and what's said in it",
          d["clips"][0]["prompt"] == p1 and d["clips"][0]["lines"] == said1 and len(d["clips"]) == 2, d["clips"][0])
    check("the prompt it replaced is kept too", any(v["prompt"] == "A rewritten prompt." for v in d["versions"]["1"]))
    render(state(), "trigger word, " + p1)
    w2 = nx.NexusWhere(state(clip_index=2), "io")
    check("the next clip is marked for a rewrite after another take", w2.old_take(data(), 2) and w2.must_write(data(), 2))
    render(state(), "Ben (S2) waves: <d>[en]Over here.</d>")
    nx.follow_take("diner", 1)
    c = data()["clips"][0]
    check("a take made in Single clip mode: its own prompt counts", c["joined"] and c["lines"][0]["text"] == "Over here."
          and w2.rendered(data(), 1), c)
    nx.follow_take("nothing here", 1)
    check("a chain without a story is left alone", not os.path.exists(os.path.join(OUT, "Nexus", "nothing_here")))
    check("not writing now", not nx.writing() and not nx.writing("diner"))
    with story.LOCK:
        story.JOB["path"] = w.path
        check("writing is told per chain", nx.writing() and nx.writing("diner") and not nx.writing("other"))
        story.JOB["path"] = None

    # ---- other modes ----
    fl = nx.NexusWhere(state(mode="i2v", start_image="first.png", end_image="last.png", start_note="a diner at night"))
    j = fl.job(eng.new_story(), 1)
    check("First / Last", j["mode"] == "fl" and j["keyframes"]["first"]["note"] == "a diner at night"
          and j["keyframes"]["last"]["jpg"] and not j["refs"] and not j["refmods"], j)
    check("Text", nx.NexusWhere(state(mode="t2v")).job(eng.new_story(), 1)["mode"] == "t2v")
    check("a missing picture is named", raises(lambda: nx.NexusWhere(state(ref_images=[{"name": "gone.png"}])).refs(), "gone.png"))
    s = state(chain_folder="song", song="track.mp3", song_start=12.5,
              story={"idea": "a band plays", "dialogue": "Started from the corner\n\n-", "clips": 0})
    j = nx.NexusWhere(s).job(eng.new_story(), 1)
    check("an audio track makes it a music video", j["song"] == {"start": 12.5, "audio": 0}
          and not any(m["song"] for m in j["media"]), j["song"])
    run(s)
    msg = [c for c in LLM.calls if "USER'S REQUEST: " in c["text"]][-1]["text"]
    check("sung to the track, not to a reference", "already plays over the whole clip" in msg and "Started from the corner" in msg, msg[:900])

    # ---- starting over with the old film's clips still in the folder ----
    s = lambda k, idea: state(chain_folder="again", clip_index=k, story={"idea": idea, "clips": 0})
    for k in (1, 2):
        p = "Old clip %d." % k
        os.utime(render(s(k, ""), p, k, "again"))
    time.sleep(0.05)
    nx.NexusWhere(s(3, "the new film")).wipe()
    w = nx.NexusWhere(s(3, "the new film"))
    d = eng.load(w.path)
    v = story.view(w, d)
    check("after Start over the old clips aren't carried on from",
          v["next_write"] == 1 and not v["join"] and not v["clips"], v)
    story.write(w, d, w.next_to_write(d))
    d = eng.load(w.path)
    check("Write next writes the new film's clip 1", len(d["clips"]) == 1
          and not d["clips"][0].get("joined") and d["idea"] == "the new film", d)
    nx.NexusWhere(s(1, "x")).wipe()
    time.sleep(0.05)
    os.utime(render(s(1, ""), "Typed by hand.", 1, "again"))
    w = nx.NexusWhere(s(2, "x"))
    check("a clip made since then still counts", w.next_to_write(eng.load(w.path)) == 2)

    # ---- a blank story file goes with the last clip, either way round ----
    def slots(rel):
        folder = os.path.join(fp.get_output_directory(), *rel.split("/"))
        names = [n for n in os.listdir(folder) if n.endswith(".safetensors")]
        for n in names:
            os.remove(os.path.join(folder, n))
        return len(names)
    sys.modules["nxst_pkg.nodes"] = types.SimpleNamespace(_clear_clip_slots=slots)
    w = nx.NexusWhere(s(2, "x"))
    w.wipe()
    check("Start over keeps its file while old clips are there", os.path.isfile(w.path))
    nx.clear_chain("again")
    check("and Clear latents then takes both", not os.path.exists(w.path)
          and not any(n.endswith(".safetensors") for n in os.listdir(w.folder)), os.listdir(w.folder))
    w = nx.NexusWhere(s(1, "x"))
    story.write(w, eng.load(w.path), 1)
    nx.clear_chain("again")
    check("Clear latents keeps a story that is written", len(eng.load(w.path)["clips"]) == 1)
    w.wipe()
    check("Start over with no clips left leaves no file", not os.path.exists(w.path))

    # ---- saved voices, all the way to the render ----
    d = nx.voices.folder("talk")
    os.makedirs(d)
    open(os.path.join(d, "a.wav"), "wb").close()
    nx.voices._write("talk", [{"id": "a", "name": "Ana", "file": "a.wav"}, {"id": "z", "name": "Zoe", "file": "a.wav"}])
    s = state(chain_folder="talk", ref_audios=[], ref_videos=[])
    was, LLM.ask = LLM.ask, lambda system, text, *a, **k: was(system, text, *a, **k) + (
        "\nAna's voice is the one in <Audio 1>." if "<Audio 1> a recording of Ana's voice" in text else "")
    p, out = run(s)
    LLM.ask = was
    check("the render gets the voices of who speaks", [(v["name"], v["n"]) for v in nx.voices.sent(out)] == [("Ana", 1)]
          and "<Audio 1>" in p, (p, out["story_voices"]))
    w = nx.NexusWhere(s, "io")
    v = story.view(w, eng.load(w.path))
    check("the card and the names to pick from", v["clips"][0]["voices"][0]["name"] == "Ana" and v["cast"][0] == "Ana", v["cast"])
    p2, out = run(dict(s, ref_audios=[{"name": "voice.wav"}]))
    check("run again with a sound added: the voice moves up", "<Audio 2>" in p2 and "<Audio 1>" not in p2
          and [v["n"] for v in nx.voices.sent(out)] == [2] and eng.load(w.path)["clips"][0]["prompt"] == p2, p2)

    # ---- the LLM is shared ----
    order = []
    story._not_warm(), setattr(story, "stop_llm", lambda: order.append("stopped"))
    story._WARM["timer"] = types.SimpleNamespace(cancel=lambda: None)
    with llm.REQUEST:
        story._cool()
    check("an LLM the enhancer is using isn't stopped by Story's timer", not order and story._WARM["timer"] is None)
    print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
