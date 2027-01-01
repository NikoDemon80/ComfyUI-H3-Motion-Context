"""The Story node's workflow reading and clip endings (story_sources.py)
and the node itself (story_node.py), with a stand-in LLM and VAE. Needs
torch, numpy, Pillow, PyAV and safetensors (ComfyUI's Python has them).

    python tests/_story_sources_test.py
"""

import importlib.util
import json
import os
import sys
import tempfile
import time
import types

_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_PKG_DIR, "tests"))
FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("  " + str(detail) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


ROOT = tempfile.mkdtemp(prefix="story_src_")
OUT, TMP, INP, USER = (os.path.join(ROOT, d) for d in ("output", "temp", "input", "user"))
for d in (OUT, TMP, INP, USER):
    os.makedirs(d)

fp = types.ModuleType("folder_paths")
fp.base_path = ROOT
fp.get_output_directory = lambda: OUT
fp.get_temp_directory = lambda: TMP
fp.get_user_directory = lambda: USER
fp.get_input_directory = lambda: INP
fp.get_annotated_filepath = lambda name: os.path.join(INP, name)


def _save_path(prefix, outdir):
    folder = os.path.join(outdir, os.path.dirname(prefix))
    os.makedirs(folder, exist_ok=True)
    return folder, os.path.basename(prefix), 1, os.path.dirname(prefix), prefix


fp.get_save_image_path = _save_path
sys.modules["folder_paths"] = fp

pkg = types.ModuleType("h3pkg")
pkg.__path__ = [_PKG_DIR]
sys.modules["h3pkg"] = pkg
bridge = types.ModuleType("h3pkg.nexus_bridge")
sys.modules["h3pkg.nexus_bridge"] = bridge
from h3pkg import story_sources as src  # noqa: E402
from h3pkg import story_node as node  # noqa: E402
from h3pkg import story_engine as eng  # noqa: E402
from h3pkg import nexus_llm as real_llm  # noqa: E402

import torch  # noqa: E402
from PIL import Image  # noqa: E402
from safetensors.torch import save_file  # noqa: E402


def _raises(fn, words):
    try:
        fn()
    except RuntimeError as e:
        return words in str(e)
    return False


def graph(clip_index=1, prefix="h3_context/clip", geiru=True):
    return {
        "1": {"class_type": "VAELoader", "inputs": {"vae_name": "h3_video_vae.safetensors"}},
        "2": {"class_type": "LoadImage", "inputs": {"image": "natalie.png"}},
        "3": {"class_type": "ImageScale", "inputs": {"image": ["2", 0], "width": 512}},
        "4": {"class_type": "LoadImage", "inputs": {"image": "diner.png"}},
        "5": {"class_type": "MiniMaxH3ReferenceToVideo",
              "inputs": {"vae": ["1", 0], "length": 124, "prompt": ["9", 0],
                         "ref_images.ref_image_2": ["4", 0], "ref_images.ref_image_1": ["3", 0]}},
        "6": {"class_type": "MiniMaxH3MotionContext",
              "inputs": {"context_length": "22", "geiru_drop": geiru}},
        "7": {"class_type": "MiniMaxH3MotionContextSaveLatent",
              "inputs": {"filename_prefix": prefix, "clip_index": clip_index, "latent": ["8", 0]}},
        "9": {"class_type": "MiniMaxH3MotionContextStory", "inputs": {"story_ui": "{}"}},
    }


def main():
    g = graph(3)
    # ---- reading the workflow ----
    check("save latent found", src.save_latent(g) == {"prefix": "h3_context/clip", "clip_index": 3})
    bad = dict(g, **{"10": {"class_type": "MiniMaxH3MotionContextSaveLatent",
                            "inputs": {"filename_prefix": "x", "clip_index": 4}}})
    try:
        src.save_latent(bad)
        check("two Save Latents on different clips refused", False)
    except RuntimeError as e:
        check("two Save Latents on different clips refused", "3, 4" in str(e))
    t = src.timing(g, {"frames": 50, "held": 0, "trim": 0})
    check("timing from the workflow", t == {"frames": 124, "fps": 24.0, "held": 22, "trim": 17, "unread": []}, t)
    check("timing falls back to the panel", src.timing({}, {"frames": 50, "fps": 30, "held": 0, "trim": 0})
          == {"frames": 50, "fps": 30.0, "held": 0, "trim": 0, "unread": []})
    # settings wired from number nodes, as in the example workflows
    w = graph(3)
    w["5"]["inputs"]["length"] = ["20", 0]
    w["20"] = {"class_type": "easy int", "inputs": {"value": 192}}
    w["6"]["inputs"].update(context_length=["21", 0], geiru_drop=["22", 0])
    w["21"] = {"class_type": "PrimitiveInt", "inputs": {"value": 39, "control": "fixed"}}
    w["22"] = {"class_type": "Reroute", "inputs": {"": ["23", 0]}}
    w["23"] = {"class_type": "PrimitiveBoolean", "inputs": {"value": False}}
    t = src.timing(w, {})
    check("wired length, hold and drop are read", (t["frames"], t["held"], t["trim"], t["unread"]) == (192, 39, 0, []), t)
    w["20"] = {"class_type": "MathExpression", "inputs": {"a": 8, "b": 24, "expression": "a*b"}}
    t = src.timing(w, {"frames": 158})
    check("a length worked out during the run is asked for", t["frames"] == 158 and t["unread"] == ["Frames"], t)
    w["5"]["inputs"]["length"] = 193
    check("length on H3's own grid", src.timing(w, {})["frames"] == 209)
    check("Text workflow's length", src.timing({"1": {"class_type": "EmptyMiniMaxH3LatentAV",
          "inputs": {"length": 192}}}, {})["frames"] == 192)
    check("mode", src.mode(g) == "ref" and src.mode({}) == "t2v")
    check("references in H3's order, through a resize", src.ref_files(g) == [
          {"n": 1, "name": "natalie.png"}, {"n": 2, "name": "diner.png"}], src.ref_files(g))
    odd = graph(3)
    odd["5"]["inputs"].update({"ref_images.ref_image_0": ["30", 0], "ref_images.ref_image_3": ["4", 0]})
    odd["30"] = {"class_type": "VAEDecode", "inputs": {"samples": ["31", 0], "vae": ["1", 0]}}
    check("every wired picture keeps H3's number", [(r["n"], r["name"]) for r in src.ref_files(odd)]
          == [(1, None), (2, "natalie.png"), (3, "diner.png"), (4, "diner.png")], src.ref_files(odd))
    check("video VAE loader found from the H3 node", src.find_vae(g) == ("VAELoader",
          {"vae_name": "h3_video_vae.safetensors"}, 0))

    # ---- latent steps and frames ----
    check("frames for 37 steps is 124", src.frames_for_steps(37) == 124)
    check("tail starts on a cycle boundary", src.tail_steps(37, 67) == 15)

    # ---- ending from a saved latent ----
    folder, name = src.chain_paths("h3_context/clip")
    lat = src.latent_path(folder, name, 1)
    save_file({"video": torch.zeros(1, 4, 37, 4, 4), "audio": torch.zeros(1, 4, 10)}, lat,
              metadata={"format": "h3_motion_context_av_v1", "geiru_drop": "17"})
    seen = {}

    def fake_first(cls, samples, vae):
        steps = samples["samples"].shape[2]
        seen["steps"] = steps
        total = 124 - src.frames_for_steps(37 - steps)
        return torch.rand(total, 16, 16, 3)
    bridge.first = fake_first
    bridge.call_node = lambda cls, **kw: ("VAE",)
    end = src.latent_ending(lat, "VAE", node._saved_drop(lat, 0))
    check("latent ending: 5 frames, the last one before the Geiru drop",
          len(end["jpgs"]) == 5 and end["notes"][-1] == "Frame 5 of 5: 4.42 s into the clip, the last frame"
          and seen["steps"] == 22, (end["notes"], seen))
    check("Geiru drop read from the clip", node._saved_drop(lat, 0) == 17)

    # ---- ending from what a workflow wrote ----
    import av
    since = time.time() - 1
    vdir = os.path.join(OUT, "video")
    os.makedirs(vdir)
    vpath = os.path.join(vdir, "clip_00001.mp4")
    with av.open(vpath, "w") as box:
        st = box.add_stream("mpeg4", rate=24)
        st.width, st.height, st.pix_fmt = 64, 64, "yuv420p"
        for i in range(72):
            frame = av.VideoFrame.from_image(Image.new("RGB", (64, 64), (i * 3, 0, 0)))
            for pkt in st.encode(frame):
                box.mux(pkt)
        for pkt in st.encode():
            box.mux(pkt)
    gp = {"1": {"class_type": "SaveVideo", "inputs": {"filename_prefix": "video/clip"}}}
    found = src.newest_output(gp, since)
    check("newest video found under the save prefix", found == ("video", vpath), found)
    os.makedirs(os.path.join(OUT, "other"))
    for i in (1, 2):
        Image.new("RGB", (8, 8)).save(os.path.join(OUT, "other", "pic_0000%d_.png" % i))
    check("another workflow's files aren't this clip",
          src.newest_output({"1": {"class_type": "SaveVideo", "inputs": {"filename_prefix": "mine/clip"}}}, since) is None)
    check("a dated save folder is looked into", src.newest_output(
        {"1": {"class_type": "X", "inputs": {"filename_prefix": "%date:yyyy%/video/clip"}}}, since) == ("video", vpath))
    runs = [{"prompt": (0, "id", {"9": {"class_type": "MiniMaxH3MotionContextStory"}}, {}, []),
             "outputs": {"40": {"images": [{"filename": "clip_00001.mp4", "subfolder": "video", "type": "output"}],
                                "animated": (True,)}}}]
    real_history, src.run_history = src.run_history, lambda: runs
    check("found in the run history, with no save prefix", src.newest_output({}, since, "9") == ("video", vpath))
    check("another node's run doesn't count", src.newest_output({}, since, "8") is None)
    src.run_history = real_history
    check("nothing newer than now", src.newest_output(gp, time.time() + 5) is None)
    ve = src.video_ending(vpath)
    check("video ending: 5 frames over the last 2 s", len(ve["jpgs"]) == 5
          and ve["notes"][-1].endswith("the last frame"), ve["notes"])

    # ---- reference videos and sounds ----
    import shutil
    shutil.copy(vpath, os.path.join(INP, "dance.mp4"))
    mg = graph(1)
    mg["5"]["inputs"].update({"ref_videos.ref_video_0": ["40", 0], "ref_video_audios.ref_video_audio_0": ["40", 2],
                              "ref_audios.ref_audio_0": ["42", 0], "ref_audios.ref_audio_1": ["41", 0]})
    mg["40"] = {"class_type": "VHS_LoadVideo", "inputs": {"video": "dance.mp4", "skip_first_frames": 24, "frame_load_cap": 24}}
    mg["41"] = {"class_type": "SomeAudioMaker", "inputs": {"a": 1}}
    mg["42"] = {"class_type": "TrimAudio", "inputs": {"audio": ["43", 0], "start": 3.0}}
    mg["43"] = {"class_type": "LoadAudio", "inputs": {"audio": "song.mp3"}}
    found = [(m["kind"], m["n"], m["name"], m["sound"]) for m in src.media_files(mg)]
    check("videos and sounds found, with H3's numbers", found == [("Video", 1, "dance.mp4", True),
          ("Audio", 2, "song.mp3", False), ("Audio", 3, None, False)], found)
    check("they aren't taken for pictures", len(src.ref_files(mg)) == 2)
    pics, labels = src.video_frames("dance.mp4", mg["40"]["inputs"])
    check("a video is watched over the stretch that's loaded", len(pics) == 6 and labels[0] == "0.00 s into the video"
          and 0.85 < float(labels[-1].split()[0]) < 1.0, labels)
    check("the whole video without settings", src.video_frames("dance.mp4")[1][-1].startswith("2.9"), src.video_frames("dance.mp4")[1])
    check("a file outside ComfyUI's folders isn't read", src.video_frames("../../etc/x.mp4") == ([], []))
    mw = node.Where(mg, node.parse_ui(json.dumps({"story": {"song": True, "ref_notes": {"audio: 3": "rain"}}})), "9")
    mj = mw.job(eng.new_story(), 1)
    check("the first sound is the song", mj["song"] == {"start": 0.0, "audio": 2} and mj["media"][2]["note"] == "rain", mj["media"])

    # ---- First / Last workflows ----
    fl = {"2": {"class_type": "LoadImage", "inputs": {"image": "natalie.png"}},
          "3": {"class_type": "ImageScale", "inputs": {"image": ["2", 0]}},
          "4": {"class_type": "LoadImage", "inputs": {"image": "door.png"}},
          "5": {"class_type": "MiniMaxH3ImageToVideo",
                "inputs": {"first_frame": ["3", 0], "last_frame": ["4", 0], "length": 124}}}
    check("First / Last node: fl mode", src.mode(fl) == "fl")
    check("frames found through a resize", src.keyframe_files(fl) == {"first": "natalie.png", "last": "door.png"},
          src.keyframe_files(fl))
    del fl["5"]["inputs"]["first_frame"]
    check("last frame only", src.keyframe_files(fl) == {"first": None, "last": "door.png"})
    check("reference node still wins", src.mode(graph(1)) == "ref")

    # ---- the node, a whole chain ----
    from _story_engine_test import FakeLLM
    fake = FakeLLM()

    class LLM(FakeLLM):
        def __init__(self, think_any=False, on_step=None, check=None, make_room=False):
            self.__dict__ = fake.__dict__

        def done(self):
            pass
    RealLLM = node.StoryLLM
    node.StoryLLM = LLM
    node.stop_llm = lambda: None
    os.remove(lat)
    for n in ("natalie.png", "diner.png"):
        Image.new("RGB", (900, 1600), (200, 100, 50)).save(os.path.join(INP, n))
    ui = json.dumps({"story": {"idea": "Natalie tells Jay about her new job", "clips": 0}})
    story = node.MiniMaxH3MotionContextStory()
    p1 = story.run(ui, graph=graph(1), unique_id="9")[0]
    spath = os.path.join(folder, "clip_story.json")
    check("clip 1 written and saved next to the chain", "FIRST" in p1 and os.path.isfile(spath), p1)
    check("references described", "a woman in a red coat" in [c for c in fake.calls if "USER'S REQUEST: " in c["text"]][-1]["text"])
    p1b = story.run(ui, graph=graph(1), unique_id="9")[0]
    check("Run/Re-roll gets the same prompt", p1b == p1)
    # ComfyUI keeps the rest of the run cached when the prompt is the same
    f1 = node.MiniMaxH3MotionContextStory.IS_CHANGED(story_ui=ui, graph=graph(1), unique_id="9")
    check("same clip, same prompt: unchanged", isinstance(f1, str) and f1 ==
          node.MiniMaxH3MotionContextStory.IS_CHANGED(story_ui=ui, graph=graph(1), unique_id="9"))
    srv = types.ModuleType("server")
    srv.PromptServer = types.SimpleNamespace(instance=types.SimpleNamespace(
        prompt_queue=types.SimpleNamespace(get_current_queue=lambda: (
            [(0, "id", graph(1), {}, [])], [])), send_sync=lambda *a: None))
    sys.modules["server"] = srv
    check("no workflow handed in: found in the running queue",
          node.MiniMaxH3MotionContextStory.IS_CHANGED(story_ui=ui, graph={}, unique_id="9") == f1)
    del sys.modules["server"]
    check("workflow nowhere to be found: changed",
          node.MiniMaxH3MotionContextStory.IS_CHANGED(story_ui=ui, graph={}, unique_id="9") != f1)
    d1 = eng.load(spath)
    saved_prompt = d1["clips"][0]["prompt"]
    d1["clips"][0]["prompt"] = "edited"
    eng.save(spath, d1)
    check("edited prompt: changed",
          node.MiniMaxH3MotionContextStory.IS_CHANGED(story_ui=ui, graph=graph(1), unique_id="9") != f1)
    d1["clips"][0]["prompt"] = saved_prompt
    eng.save(spath, d1)
    f2 = node.MiniMaxH3MotionContextStory.IS_CHANGED(story_ui=ui, graph=graph(2), unique_id="9")
    check("a clip still to write: changed", f2 != f2)
    try:
        story.run(ui, graph=graph(2), unique_id="9")
        check("clip 2 before clip 1 is rendered: clear error", False)
    except RuntimeError as e:
        check("clip 2 before clip 1 is rendered: clear error", "hasn't been rendered" in str(e), e)
    def render_clip(n, when=0.0):
        p = src.latent_path(folder, name, n)
        save_file({"video": torch.zeros(1, 4, 37, 4, 4), "audio": torch.zeros(1, 4, 10)}, p,
                  metadata={"geiru_drop": "17"})
        t = time.time() + when
        os.utime(p, (t, t))
    render_clip(1, -60)
    try:
        story.run(ui, graph=graph(2), unique_id="9")
        check("another film's leftover clip isn't continued", False)
    except RuntimeError as e:
        check("another film's leftover clip isn't continued", "hasn't been rendered since" in str(e), e)
    render_clip(1)
    modes = []

    def first_watched(cls, samples, vae):
        modes.append(torch.is_inference_mode_enabled())
        return fake_first(cls, samples, vae)
    bridge.first = first_watched
    p2 = story.run(ui, graph=graph(2), unique_id="9")[0]
    check("clip 2 written from clip 1's latent ending", "CONT" in p2 and
          [c for c in fake.calls if c["system"].startswith("You read the end")][-1]["pics"] == 5, p2)
    check("the ending is decoded the way a run does", modes == [True], modes)
    ends = os.path.join(folder, "clip_story_ends")
    check("ending kept for later rewrites", os.path.isfile(os.path.join(ends, "clip_00001.json")))
    try:
        story.run(ui, graph=graph(5), unique_id="9")
        check("Save Latent past the story: clear error", False)
    except RuntimeError as e:
        check("Save Latent past the story: clear error", "set the chain node to clip 3" in str(e).lower(), e)
    p1c = story.run(ui, graph=graph(1), unique_id="9")[0]
    check("Reset to clip 1: its prompt again, later clips stay for now",
          p1c == p1 and len(eng.load(spath)["clips"]) == 2)

    # ---- a new take of the clip before ----
    N = node.MiniMaxH3MotionContextStory
    look = lambda clip, u=ui: node.Where(graph(clip), node.parse_ui(u), "9")
    f = N.IS_CHANGED(story_ui=ui, graph=graph(2), unique_id="9")
    check("clip 2 follows the take on disk", f == f and not look(2).old_take(eng.load(spath), 2))
    render_clip(1, 5)
    f = N.IS_CHANGED(story_ui=ui, graph=graph(2), unique_id="9")
    check("a new take of clip 1: clip 2 marked, and written again by its run",
          f != f and node.view(look(2), eng.load(spath))["clips"][1]["old_take"])
    n = len(fake.calls)
    story.run(ui, graph=graph(2), unique_id="9")
    check("clip 2 written from the new take", len(fake.calls) > n and not look(2).old_take(eng.load(spath), 2))
    render_clip(1, 10)
    d2 = eng.load(spath)
    d2["clips"][1].update(prompt="my own words", edited=True)
    eng.save(spath, d2)
    check("your own edit is kept", story.run(ui, graph=graph(2), unique_id="9")[0] == "my own words")

    # ---- a steer is for one clip ----
    render_clip(2, 5)
    sui = json.dumps({"story": {"idea": "Natalie tells Jay about her new job", "steer": "she stands up"}})
    story.run(sui, graph=graph(3), unique_id="9")
    d3 = eng.load(spath)
    check("steer used once", d3["clips"][2]["steer"] == "she stands up" and look(3, sui).steer(d3, 4) == ""
          and look(3, sui).steer(d3, 3) == "she stands up"
          and node.view(look(3, sui), d3)["steer_used"] == {3: "she stands up"})
    steer = lambda text, clip=0: json.dumps({"story": {
        "idea": "Natalie tells Jay about her new job", "steer": text, "steer_clip": clip}})
    n = len(fake.calls)
    story.run(sui, graph=graph(3), unique_id="9")
    check("once used, the clip runs with that prompt", len(fake.calls) == n)
    check("a steer starts on the first clip not rendered", node.view(look(3, sui), d3)["steer_next"] == 3
          and look(3, steer("he laughs")).steer_waits(d3, 3))
    story.run(steer("he laughs"), graph=graph(3), unique_id="9")
    d3 = eng.load(spath)
    check("a new steer gets a clip that has a prompt written again", len(fake.calls) > n
          and d3["clips"][2]["steer"] == "he laughs" and d3["steer_used"] == {"3": "he laughs"}, d3["clips"][2])
    render_clip(3, 5)
    n = len(fake.calls)
    w = look(3, steer("she sits"))
    check("clip 3 rendered: the steer is clip 4's", w.steers(d3) == {4: "she sits"} and not w.must_write(d3, 3))
    story.run(steer("she sits"), graph=graph(3), unique_id="9")
    check("re-rolling clip 3 doesn't take clip 4's steer", len(fake.calls) == n)
    w = look(3, steer("she sits", 3))
    check("unless it's given to clip 3", w.must_write(d3, 3) and w.steer(d3, 3) == "she sits" and w.steer(d3, 4) == "")
    w = look(3, steer("she sits"))
    w.asked = 3
    check("and the writer knows it's a rewrite", w.job(d3, 3)["rewrite"] and not w.job(d3, 4)["rewrite"])
    w = look(3, steer("she sits", 4))
    w.asked = 3
    check("not when it was given to another clip", w.steer(d3, 3) == "")
    check("the same words can steer another clip", look(3, steer("he laughs", 4)).steer_waits(d3, 4)
          and not look(3, steer("he laughs")).steer_waits(d3, 4))
    # ---- one for each clip, written ahead ----
    many = lambda **k: json.dumps({"story": {"idea": "Natalie tells Jay about her new job", "steers": {
        n.strip("c"): t for n, t in k.items()}}})
    w = look(3, many(c3="he laughs", c4="she sits", c6="they kiss"))
    check("each clip gets its own, and a used one isn't used again", not w.must_write(d3, 3) and w.steer(d3, 4) == "she sits"
          and w.steer(d3, 5) == "" and w.steer(d3, 6) == "they kiss")
    story.run(many(c3="he laughs", c4="she sits", c6="they kiss"), graph=graph(4), unique_id="9")
    d3 = eng.load(spath)
    plan = [c for c in fake.calls if c["system"].startswith("You plan short films")][-1]["text"]
    check("the planner knows this clip's and the later ones", "DIRECTION\nFor clip 4: she sits" in plan
          and "LATER DIRECTIONS\nFor clip 6: they kiss" in plan and "he laughs" not in plan, plan[-600:])
    check("what was used is kept for each clip", d3["steer_used"] == {"3": "he laughs", "4": "she sits"}
          and d3["clips"][3]["steer"] == "she sits", d3["steer_used"])
    check("a story from 1.3 still knows its used one", node.used_steers({"steer_used": {"text": "up", "clip": 2}}) == {2: "up"}
          and node.used_steers({"steer_used": {"text": "", "clip": 0}}) == {} and node.used_steers({}) == {})
    check("bad ones are left out", node.parse_ui(json.dumps({"story": {"steers": {"0": "a", "x": "b", "2": " ", "7": " c "}}}))["steers"] == {7: "c"}
          and node.parse_ui('{"story": {"steers": [1]}}')["steers"] == {})
    d3["clips"] = d3["clips"][:3]
    d3["clips"][2].update(prompt="mine", edited=True)
    eng.save(spath, d3)
    said = []
    tell, node._tell = node._tell, lambda i, w, d, note: said.append(note)
    out = story.run(steer("she sits", 3), graph=graph(3), unique_id="9")[0]
    node._tell = tell
    check("your own edit is kept, and it says the steer wasn't used",
          out == "mine" and "your steer wasn't used" in said[-1], (out, said))

    # ---- a new idea in the same folder ----
    nui = json.dumps({"story": {"idea": "A heist in the rain", "clips": 0}})
    story.run(nui, graph=graph(1), unique_id="9")
    d4 = eng.load(spath)
    check("a new idea is written, not the old film", d4["idea"] == "A heist in the rain" and len(d4["clips"]) == 1)
    v = node.view(look(1, nui), d4)
    check("the panel gets the words that fit", v["timing"]["words"] == [11, 8], v["timing"])

    # ---- your own dialogue in blocks: only clip 1's own rewrites clip 1 ----
    one = {"clips": [{"clip": 1, "lines": [{"speaker": "Ana", "text": "Hi."}], "dialogue_src": "old"}]}
    typed = lambda t: look(1, json.dumps({"story": {"dialogue": t}}))
    check("changing a later block leaves clip 1 alone", not typed("Ana: Hi.\n\nBen: Something new.").new_brief(one, 1))
    check("changing clip 1's block writes it again", typed("Ana: Hey.\n\nBen: Hello.").new_brief(one, 1))
    check("without blocks any change counts", typed("Ana: Hi.\nBen: Hello.").new_brief(one, 1))

    # ---- carrying on after clips made without Story ----
    jf, jn = src.chain_paths("joined/clip")
    os.makedirs(jf, exist_ok=True)

    def by_hand(n, prompt, when=0.0):
        p = src.latent_path(jf, jn, n)
        save_file({"video": torch.zeros(1, 4, 37, 4, 4), "audio": torch.zeros(1, 4, 10)}, p,
                  metadata=dict({"geiru_drop": "17"}, **({"prompt": prompt} if prompt else {})))
        t = time.time() + when
        os.utime(p, (t, t))
    by_hand(1, "summary:\nAna walks in.", -300)
    by_hand(2, "", -200)
    jg = graph(3, prefix="joined/clip")
    jw = node.Where(jg, node.parse_ui(ui), "9")
    v = node.view(jw, eng.new_story())
    check("the panel says what it carries on from", v["join"] == {"first": 1, "last": 2, "without": [2]}
          and v["next_write"] == 3 and v["run_clip"] == 3, v["join"])
    p3 = story.run(ui, graph=jg, unique_id="9")[0]
    jd = eng.load(os.path.join(jf, "clip_story.json"))
    check("clip 3 written after two clips made by hand", "CONT" in p3 and len(jd["clips"]) == 3
          and jd["clips"][0]["prompt"].startswith("summary:") and jw.rendered(jd, 2) and jd["clips"][2]["after"] == jw.take(2))
    check("a clip made by hand runs with its own prompt",
          story.run(ui, graph=graph(1, prefix="joined/clip"), unique_id="9")[0] == "summary:\nAna walks in.")
    try:
        story.run(ui, graph=graph(2, prefix="joined/clip"), unique_id="9")
        check("an unrecorded prompt is asked for", False)
    except RuntimeError as e:
        check("an unrecorded prompt is asked for", "wasn't recorded" in str(e), e)
    by_hand(4, "old film", -100)
    check("older clips past the story are another film's", _raises(
        lambda: node.Where(graph(5, prefix="joined/clip"), node.parse_ui(ui), "9").run_clip(jd), "Set the"))

    # ---- references that changed since a prompt was written ----
    Image.new("RGB", (64, 64), (0, 0, 255)).save(os.path.join(INP, "bo.png"))
    rd = {"clips": [{"clip": 1, "prompt": "a", "refs": look(1).ref_ids(1), "written": 0},
                    {"clip": 2, "prompt": "b", "refs": look(2).ref_ids(2), "written": time.time() + 99}]}
    check("same references", look(2).refs_changed(rd, 2) == [])
    rg = graph(2)
    rg["2"]["inputs"]["image"] = "bo.png"
    rw = node.Where(rg, node.parse_ui(ui), "9")
    check("a swapped picture is noticed", rw.refs_changed(rd, 2) == ["<Picture 1>"], rw.refs_changed(rd, 2))
    marked = [c["refs_changed"] for c in node.view(rw, rd)["clips"]]
    check("only clips still to run are marked", marked == [[], ["<Picture 1>"]], marked)
    del rg["5"]["inputs"]["ref_images.ref_image_2"]
    check("so is one taken out", rw.refs_changed(rd, 2) == ["<Picture 1>", "<Picture 2>"])
    Image.new("RGB", (32, 32)).save(os.path.join(INP, "natalie.png"))
    check("and a new file under the same name", look(2).refs_changed(rd, 2) == ["<Picture 1>"])
    check("a clip made without Story isn't judged", look(1).refs_changed({"clips": [{"clip": 1, "prompt": "p"}]}, 1) == [])

    # ---- lyrics typed as the film goes ----
    s1 = json.dumps({"story": {"idea": "Natalie tells Jay about her new job", "song": True, "dialogue": "first words"}})
    s2 = s1.replace("first words", "first words\\n\\nsecond words")
    s3 = s1.replace("first words", "other words")
    sd = {"idea": "Natalie tells Jay about her new job", "clips": [
        {"clip": 1, "prompt": "p", "song": True, "lines": [{"speaker": "", "text": "first words"}], "dialogue_src": "first words"}]}
    check("adding clip 2's lyrics doesn't rewrite clip 1", not look(1, s2).must_write(sd, 1) and look(1, s3).must_write(sd, 1))

    # ---- checked before clip 1 ----
    blind = types.SimpleNamespace(can_see=False)
    sees = types.SimpleNamespace(can_see=True)
    no_vae = {k: x for k, x in graph(1).items() if k != "5"}

    def refused(g, llm_, u=nui, vae=None):
        try:
            node.preflight(node.Where(g, node.parse_ui(u), "9", vae), llm_)
            return ""
        except RuntimeError as e:
            return str(e)
    check("a good setup passes", refused(graph(1), sees) == "")
    check("no vision file said before clip 1", "vision file" in refused(graph(1), blind))
    check("no VAE said before clip 1", "VAE" in refused(no_vae, sees) and not refused(no_vae, sees, vae="VAE"))
    check("a single clip needs neither", refused(no_vae, blind, json.dumps({"story": {"idea": "x", "clips": 1}})) == "")

    # ---- a failed run keeps its finished steps ----
    ask = FakeLLM.ask
    FakeLLM.ask = lambda self, system, text, *a, **k: (_ for _ in ()).throw(RuntimeError("fell over")) \
        if "USER'S REQUEST: " in text else ask(self, system, text, *a, **k)
    fui = json.dumps({"story": {"idea": "Two divers find a door", "clips": 0}})
    try:
        story.run(fui, graph=graph(1), unique_id="9")
    except RuntimeError:
        pass
    FakeLLM.ask = ask
    check("the old story is still there after a failure", eng.load(spath)["idea"] == "A heist in the rain")
    n = len(fake.calls)
    story.run(fui, graph=graph(1), unique_id="9")
    check("trying again only writes what's left", len(fake.calls) == n + 1
          and not os.path.isfile(look(1).progress), len(fake.calls) - n)

    # ---- outside Motion Context ----
    plain = {"1": {"class_type": "SaveVideo", "inputs": {"filename_prefix": "plain/out"}},
             "2": {"class_type": "MiniMaxH3MotionContextStory", "inputs": {}}}
    ui2 = json.dumps({"story": {"idea": "a walk", "chain": "walk test", "mode": "t2v"}})
    q1 = story.run(ui2, graph=plain, unique_id="2")[0]
    ppath = os.path.join(USER, "h3_motion_context", "story", "chains", "walk test", "story.json")
    check("plain workflow: story in the user folder", os.path.isfile(ppath), ppath)
    q1b = story.run(ui2, graph=plain, unique_id="2")[0]
    check("plain: no output yet, same clip again", q1b == q1 and len(eng.load(ppath)["clips"]) == 1)
    time.sleep(0.05)
    os.makedirs(os.path.join(OUT, "plain"), exist_ok=True)
    import shutil
    shutil.copy(vpath, os.path.join(OUT, "plain", "out_00001.mp4"))
    q2 = story.run(ui2, graph=plain, unique_id="2")[0]
    check("plain: a new video means clip 1 rendered, clip 2 written", "CONT" in q2
          and len(eng.load(ppath)["clips"]) == 2, q2)

    # ---- the panel's Write next: a slow LLM, in the background ----
    events = []
    srv = types.ModuleType("server")
    srv.PromptServer = types.SimpleNamespace(instance=types.SimpleNamespace(
        send_sync=lambda ev, payload: events.append((ev, payload))))
    sys.modules["server"] = srv
    orig_ask = FakeLLM.ask

    def slow_ask(self, *a, **k):
        time.sleep(0.3)
        return orig_ask(self, *a, **k)
    FakeLLM.ask = slow_ask
    where = node.Where(plain, node.parse_ui(ui2), "2")
    before = len(eng.load(ppath)["clips"])
    node.LOCK.acquire()
    t0 = time.time()
    node.write_in_background(where, 2, "2")
    check("Rewrite answers at once, not after the LLM", time.time() - t0 < 0.2)
    busy = node.view(where, eng.load(ppath))
    check("while writing, the panel's state says busy", busy["busy"] and busy["step"], busy)
    for _ in range(200):
        if any(p.get("done") for _, p in events):
            break
        time.sleep(0.05)
    done = [p for _, p in events if p.get("done")]
    steps = [p["step"] for _, p in events if p.get("step")]
    check("progress steps sent to the panel", "Getting clip 1's last frames" in steps, steps)
    # the real LLM wrapper names each step from the system prompt it's about to use
    seen, stops = [], []

    class CutOff(RuntimeError):
        pass
    real = object.__new__(RealLLM)
    real.__dict__.update(on_step=seen.append, _next="", _loaded=False, nexus_user=USER,
                         cfg={"temperature": 0.7, "own_server": False, "model": "", "sampling": {}, "caption_model": ""},
                         base_thinking=False,
                         check=lambda: None,
                         llm=types.SimpleNamespace(server_url=lambda cfg, for_caption=False, on_wait=None: "u",
                                                   chat=lambda *a, **k: "ok",
                                                   answer_room=lambda cfg, base, thinking: base * (4 if thinking else 1), CutOff=CutOff, stop=lambda: stops.append(1),
                                                   with_room=real_llm.with_room))
    for name in ("story-plan", "dialogue", "continuation"):
        real.ask(real.prompt(name), "x")
    check("LLM steps named", seen == ["Loading the LLM", "Planning the story",
                                      "Writing the dialogue", "Writing the prompt"], seen)
    # ComfyUI's models leave memory before the LLM loads, once
    order = []
    vram = types.ModuleType("h3pkg.vram")
    vram.clear_for = lambda why: order.append(why)
    had_vram = sys.modules.get("h3pkg.vram")
    sys.modules["h3pkg.vram"] = vram
    pkg.vram = vram
    real._loaded, real.make_room = False, True
    real.cfg.update(free_comfy=True)
    connect = real.llm.server_url
    real.llm.server_url = lambda *a, **k: order.append("load") or connect(*a, **k)
    real.ask("s", "x")
    real.ask("s", "y")
    check("models cleared once, before the LLM loads", order == ["the LLM", "load", "load"], order)
    order.clear()
    node._make_room({"own_server": True, "free_comfy": True})
    node._make_room({"own_server": False, "free_comfy": False})
    check("not for a server of your own, or when switched off", order == [])

    def broken(why):
        raise RuntimeError("no")
    vram.clear_for = broken
    node._make_room({"own_server": False, "free_comfy": True})
    check("a failed clear doesn't stop the write", True)
    real.make_room = False
    if had_vram is None:
        del sys.modules["h3pkg.vram"], pkg.vram
    else:
        sys.modules["h3pkg.vram"] = pkg.vram = had_vram
    # each step's time in the log
    check("a step's time, with the server's numbers", node.step_time(41.23, {"prompt_n": 3100, "prompt_per_second": 210.4,
          "predicted_n": 480, "predicted_per_second": 17.26}, 5)
          == "41.2 s (read 3100 tokens at 210.4/s with 5 pictures, wrote 480 tokens at 17.3/s)")
    check("without them, just the time", node.step_time(3, {}) == "3.0 s" and node.step_time(3, {"prompt_n": None}) == "3.0 s")
    import logging
    heard = []

    class Ear(logging.Handler):
        def emit(self, record):
            heard.append(record.getMessage())
    ear, level = Ear(), node.log.level
    node.log.addHandler(ear)
    node.log.setLevel(logging.INFO)
    was_chat = real.llm.chat
    real.llm.chat = lambda *a, timings=None, **k: timings.update(predicted_n=9, predicted_per_second=3.0) or "ok"
    real.ask(real.prompt("motion-read"), "x")
    real.llm.chat = was_chat
    node.log.removeHandler(ear)
    node.log.setLevel(level)
    did, was_free, was_room = [], real_llm.free_own_server, node._make_room
    real_llm.free_own_server = lambda cfg: did.append("unload") or True
    node._make_room = lambda cfg: did.append("clear")

    def full_once(*a, **k):
        did.append("ask")
        if did.count("ask") == 1:
            raise real_llm.NoRoom("full")
        return "ok"
    real.llm.chat = full_once
    check("Basalt with no room for the frames: unloads, the card is cleared, one more try",
          real.ask(real.prompt("motion-read"), "x", [b"1"], ["a"]) == "ok" and did == ["ask", "unload", "clear", "ask"], did)
    real_llm.free_own_server, node._make_room, real.llm.chat = was_free, was_room, was_chat
    check("every step is logged by name", heard == ["[Story] Reading how the last clip ended: 0.0 s (wrote 9 tokens at 3.0/s)"]
          or (len(heard) == 1 and heard[0].startswith("[Story] Reading how the last clip ended: ") and "wrote 9 tokens" in heard[0]), heard)
    # an online service: what it is doing is shown beside the step, and Stop reaches it
    seen.clear()
    ended = []

    def online_chat(*a, tell=None, cancelled=None, **k):
        tell("waiting for Gemini")
        real._news = ("waiting for Gemini", time.time() - 47)
        time.sleep(0.6)
        tell("Gemini is busy, asking again in 5 s")
        time.sleep(0.6)
        if stop_now:
            for _ in range(100):
                if cancelled():
                    ended.append(1)
                    break
                time.sleep(0.02)
        return "ok"
    stop_now, was_check = [], real.check
    real.llm.chat = online_chat
    real.ask(real.prompt("dialogue"), "x")
    check("what the service is doing is shown", seen == ["Writing the dialogue", "Writing the dialogue (waiting for Gemini, 45 s)",
                                                        "Writing the dialogue (Gemini is busy, asking again in 5 s)"], seen)
    stop_now.append(1)
    since = time.time()

    def stop_soon():
        if time.time() - since > 1.4:
            raise RuntimeError("stopped")
    real.check, real.done = stop_soon, lambda wait=None: None
    try:
        real.ask(real.prompt("dialogue"), "x")
    except RuntimeError:
        pass
    time.sleep(0.2)
    del real.done
    real.check, real.llm.chat = was_check, was_chat
    check("Stop reaches the request that is out", ended == [1])
    # out of room while thinking: asked again without
    asked = []

    def cut_chat(*a, thinking=False, max_tokens=0, **k):
        asked.append((thinking, max_tokens))
        if thinking:
            raise CutOff("cut off")
        return "ok"
    real.llm.chat = cut_chat
    check("out of room while thinking: asked again without", real.ask("s", "x", think=True) == "ok"
          and asked[0][0] and asked[0][1] > asked[1][1] and not asked[1][0], asked)
    # a stop while the LLM is answering
    real.llm.chat = lambda *a, **k: time.sleep(3) or "late"

    def stop_now():
        if time.time() - t1 > 0.3:
            raise eng.Stopped("Stopped.")
    real.check = stop_now
    t1 = time.time()
    try:
        real.ask("s", "x")
        check("a stop ends the wait and the LLM", False)
    except eng.Stopped:
        check("a stop ends the wait and the LLM", time.time() - t1 < 1.5 and stops)
    # the LLM left loaded after a write from the panel
    stopped = []
    node.stop_llm = lambda: stopped.append(1)
    check("left loaded after Write next, stopped for any run", node._WARM["timer"] is not None
          and node.before_a_run({"a": 1}) == {"a": 1} and stopped == [1] and node._WARM["timer"] is None)
    node.before_a_run({})
    check("nothing left loaded: nothing to stop", stopped == [1])
    # descriptions shared between stories
    caps = node.Captions()
    caps[eng.fingerprint(b"pic") + ":a"] = "a door"
    check("descriptions kept for every story", node.Captions()[eng.fingerprint(b"pic") + ":a"] == "a door")
    caps.forget(b"pic")
    check("a description can be asked for again", eng.fingerprint(b"pic") + ":a" not in node.Captions())
    check("finished clip sent to the panel", done and done[0]["view"]
          and len(done[0]["view"]["clips"]) == before and done[0]["node"] == "2", done)
    check("lock free after the job", not node.LOCK.locked())
    after = node.view(where, eng.load(ppath))
    check("state after the job: not busy, clip there (a missed event can't lose it)",
          not after["busy"] and len(after["clips"]) == before and not after["error"])
    # a failure still reaches the panel
    FakeLLM.ask = lambda self, *a, **k: (_ for _ in ()).throw(RuntimeError("model fell over"))
    events.clear()
    node.LOCK.acquire()
    node.write_in_background(where, 2, "2")
    for _ in range(200):
        if any(p.get("done") for _, p in events):
            break
        time.sleep(0.05)
    done = [p for _, p in events if p.get("done")]
    check("failure sent to the panel and kept in the state", done and "fell over" in done[0]["error"]
          and "fell over" in node.view(where, eng.load(ppath))["error"] and not node.LOCK.locked(), done)
    FakeLLM.ask = orig_ask

    # ---- Describe: now, in the background, and what the panel shows of it ----
    os.makedirs(INP, exist_ok=True)
    Image.new("RGB", (64, 64), "red").save(os.path.join(INP, "door.png"))
    ui3 = json.dumps({"story": {"idea": "x", "chain": "described", "extra_refs": ["door.png"], "mode": "ref"}})
    seen_by = types.SimpleNamespace(fail=False)

    class Looker(FakeLLM):
        identity = "one"

        def __init__(self, **k):
            super().__init__()
            self.captions, self.llm, self.cfg = node.Captions(), types.SimpleNamespace(who=lambda c, p: "m"), {}
            self.can_see = True

        def ask(self, system, text, pictures=(), *a, **k):
            if seen_by.fail:
                raise RuntimeError("the service is busy")
            return " A red door. %d " % len(pictures)

        def done(self):
            pass
    was_llm, node.StoryLLM = node.StoryLLM, Looker
    where3 = node.Where({}, node.parse_ui(ui3), "2")
    check("no description yet", node.view(where3, eng.load(where3.path))["described"] == {})

    def describe_now(key):
        events.clear()
        node.LOCK.acquire()
        node.write_in_background(where3, 0, "2", key)
        for _ in range(200):
            if any(p.get("done") for _, p in events):
                break
            time.sleep(0.05)
        return [p for _, p in events if p.get("done")][0]
    got = describe_now("door.png")
    check("Describe answers with the description", got["view"] and got["view"]["about"] == "door.png"
          and got["view"]["told"]["text"] == "A red door. 1" and not got["error"], got)
    check("and the panel shows it for an empty note", got["view"]["described"] == {"door.png": "A red door. 1"}, got["view"]["described"])
    noted = node.Where({}, node.parse_ui(json.dumps({"story": dict(json.loads(ui3)["story"], ref_notes={"door.png": "mine"})})), "2")
    check("a note of your own comes first", node.descriptions(noted) == {})
    seen_by.fail = True
    got = describe_now("door.png")
    check("a failed Describe says why and keeps the old description", "busy" in got["error"] and not got["view"]["told"]
          and got["view"]["described"] == {"door.png": "A red door. 1"}, got)
    got = describe_now("gone.png")
    check("a missing picture is said", "input folder" in got["error"], got["error"])
    node._new_job(where3.path, 2, "Starting")
    check("the next job starts clean", node.JOB["told"] is None and node.JOB["about"] == "")
    node.StoryLLM = was_llm

    print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
