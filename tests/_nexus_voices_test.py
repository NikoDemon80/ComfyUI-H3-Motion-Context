"""Saved voices (nexus_voices.py): cutting them out of a clip, the chain's
list, the numbers H3 knows them by, and what the prompt says about them.
Needs numpy and PyAV. No torch, no ComfyUI.

    python tests/_nexus_voices_test.py
"""

import json
import os
import shutil
import sys
import tempfile
import types

import av
import numpy as np

_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (" " + str(detail) if detail != "" and not ok else ""))
    if not ok:
        FAILS.append(name)


def raises(fn, *a, **k):
    try:
        fn(*a, **k)
    except (OSError, ValueError, RuntimeError) as e:
        return str(e)
    return ""


def movie(path, seconds=6, sound=True, rate=48000):
    """Silence for 2 seconds, a tone for the rest."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with av.open(path, "w") as c:
        v = c.add_stream("mpeg4", rate=24)
        v.codec_context.width = v.codec_context.height = 64
        v.codec_context.pix_fmt = "yuv420p"
        a = c.add_stream("aac", rate=rate) if sound else None
        for _ in range(int(seconds * 24)):
            for p in v.encode(av.VideoFrame.from_ndarray(np.zeros((64, 64, 3), np.uint8), format="rgb24")):
                c.mux(p)
        for p in v.encode():
            c.mux(p)
        if a is not None:
            t = np.arange(int(seconds * rate)) / rate
            w = np.where(t >= 2, 0.4 * np.sin(2 * np.pi * 300 * t), 0).astype(np.float32)
            f = av.AudioFrame.from_ndarray(np.stack([w, w]), format="fltp", layout="stereo")
            f.sample_rate = rate
            for p in a.encode(f):
                c.mux(p)
            for p in a.encode():
                c.mux(p)


def main():
    root = tempfile.mkdtemp(prefix="nx_voices_")
    fp = types.ModuleType("folder_paths")
    for kind in ("input", "output", "temp"):
        os.makedirs(os.path.join(root, kind))
        setattr(fp, "get_%s_directory" % kind, lambda kind=kind: os.path.join(root, kind))
    sys.modules["folder_paths"] = fp
    pkg = types.ModuleType("nxvoice_pkg")
    pkg.__path__ = [_PKG_DIR]
    sys.modules["nxvoice_pkg"] = pkg
    from nxvoice_pkg import nexus_enhance as enh
    from nxvoice_pkg import nexus_refs as refs
    from nxvoice_pkg import nexus_song as song
    from nxvoice_pkg import nexus_voices as V

    sub = "Nexus/film/video"
    movie(os.path.join(root, "output", *sub.split("/"), "clip_00001.mp4"))
    movie(os.path.join(root, "output", *sub.split("/"), "mute.mp4"), sound=False)
    movie(os.path.join(root, "output", *sub.split("/"), "long.mp4"), 18)
    movie(os.path.join(root, "input", "talk.mp4"), 2.5)
    movie(os.path.join(root, "input", "silent.mp4"), 1, sound=False)
    folder = os.path.join(root, "output", "Nexus", "film", "voices")
    save = lambda name, at=2.5, end=5, file="clip_00001.mp4", chain="film": \
        V.save(chain, name, sub, file, at, end, "clip 1, take 1")
    names = lambda chain="film": [v["name"] for v in V.read(chain)]

    # ---- saving ----
    w = V.wave(sub, "clip_00001.mp4")
    check("the window gets the waveform", abs(w["duration"] - 6) < 0.1 and max(w["peaks"][:len(w["peaks"]) // 4]) < 0.05
          and min(w["peaks"][-len(w["peaks"]) // 2:-20]) > 0.5 and w["play"]["type"] == "temp", w["duration"])
    check("a new chain has none, and looking makes no folder", V.shown("film") == [] and not os.path.exists(folder))
    got = save("  Ana <1> ")
    v = got["voices"][0]
    check("saved, on, and where it's from", got["chain"] == "film" and v["name"] == "Ana 1" and v["on"]
          and v["from"] == "clip 1, take 1" and v["seconds"] == 2.5, got)
    check("the file is in the chain's folder", v["play"]["subfolder"] == "Nexus/film/voices"
          and os.path.isfile(os.path.join(folder, v["file"])), v)
    piece, rate = song.decode_file(os.path.join(folder, v["file"]))
    check("exactly the marked part, faded at the ends", piece.shape == (2, int(2.5 * rate))
          and 0.3 < np.abs(piece[:, rate:]).max() < 0.5 and abs(piece[0, 0]) < 0.001 and abs(piece[0, -1]) < 0.001, piece.shape)
    check("what can't be saved says why", "a name" in raises(save, " ") and "at least 1 second" in raises(save, "B", 3, 3.5)
          and "15 seconds at most" in raises(save, "B", 1, 17, "long.mp4")
          and "silent" in raises(save, "B", 0.2, 1.8) and "no sound" in raises(save, "B", 0, 2, "mute.mp4"))
    check("nothing outside the output folder", "not in the output folder" in raises(V.save, "film", "B", "..", "input/talk.mp4", 0, 2)
          and "not in the output folder" in raises(V.wave, "../input", "talk.mp4"))
    check("past the end is cut to the end", abs(save("Ben", 4, 99)["voices"][1]["seconds"] - 2) < 0.1)
    old = V.read("film")[0]
    save("ana 1", 3, 4.5)
    now = V.read("film")[0]
    check("the same name replaces it in place", len(names()) == 2 and now["id"] == old["id"] and now["seconds"] == 1.5
          and not os.path.exists(os.path.join(folder, old["file"])), names())

    # ---- the list ----
    ana, ben = [v["id"] for v in V.read("film")]
    V.edit("film", ana, name="Ana")
    check("renamed and switched off", V.edit("film", ben, on=False)["voices"][1]["on"] is False and names() == ["Ana", "Ben"], names())
    check("two can't share a name", "already a voice called ANA" in raises(V.edit, "film", ben, name="ANA"))
    check("each chain has its own", V.shown("other") == [])
    with open(os.path.join(folder, V.LIST), encoding="utf-8") as f:
        data = json.load(f)
    bad = dict(data, voices=data["voices"] + [dict(data["voices"][0], file="../../x.wav"), {"name": "Gone", "file": "gone.wav"}, 5])
    with open(os.path.join(folder, V.LIST), "w", encoding="utf-8") as f:
        json.dump(bad, f)
    check("a file that's gone, or outside, is left out", names() == ["Ana", "Ben"], names())

    # ---- which ones are sent, and their numbers ----
    st = {"mode": "ref", "chain_folder": "film", "user_prompt": "Ana greets Ben", "frames": 124}
    sent = lambda **more: [(v["name"], v["n"]) for v in V.sent(dict(st, **more))]
    talk, quiet = {"name": "talk.mp4"}, {"name": "silent.mp4"}
    snd = lambda *n: [{"name": "%s.wav" % k} for k in n]
    check("only the ones that are on", sent() == [("Ana", 1)], sent())
    V.edit("film", ben, on=True)
    check("after your own sounds", sent(ref_audios=snd("a")) == [("Ana", 2), ("Ben", 3)])
    check("as many as fit", sent(ref_audios=snd("a", "b")) == [("Ana", 3)] and sent(ref_audios=snd("a", "b", "c")) == [])
    check("videos' own sound counts first, and only when there is any",
          sent(ref_videos=[talk, quiet]) == [("Ana", 2), ("Ben", 3)]
          and sent(ref_videos=[dict(talk, use_audio=False)]) == [("Ana", 1), ("Ben", 2)], sent(ref_videos=[talk, quiet]))
    check("video sound numbers", refs.video_sounds([quiet, talk, dict(talk, use_audio=False), talk]) == [0, 1, 0, 2])
    check("Reference mode only, without a track, in Single clip", sent(mode="t2v") == [] and sent(mode="i2v") == []
          and sent(song="s.mp3") == [] and sent(prompt_mode="story") == [])
    check("a new recording encodes the prompt again", V.key(V.sent(st)) != (save("Ana", 2.2, 4) and V.key(V.sent(st))))

    # ---- Story: the voices its prompt was written with ----
    V.edit("film", ben, on=True)
    ana, ben = [v["id"] for v in V.read("film")]
    sb = dict(st, prompt_mode="story")
    said = [{"id": ben, "name": "Ben", "n": 1}]
    check("Story sends its clip's voices, and no others", sent(prompt_mode="story", story_voices=said) == [("Ben", 1)]
          and sent(prompt_mode="story", story_voices=[]) == [])
    check("a clip from Single clip: as there, when its prompt names one",
          sent(prompt_mode="story", story_voices=None) == []
          and sent(prompt_mode="story", story_voices=None, user_prompt="in <Audio 1>") == [("Ana", 1), ("Ben", 2)])
    check("what Story picks from", V.for_story(dict(sb, ref_audios=snd("a"))) == {
        "room": 2, "first": 2, "list": [{"id": ana, "name": "Ana"}, {"id": ben, "name": "Ben"}]}
        and V.for_story(dict(sb, song="s.mp3"))["list"] == [])
    both = [{"id": ana, "name": "Ana", "n": 1}, {"id": ben, "name": "Ben", "n": 2}]
    p, u = V.settle(dict(sb, ref_audios=snd("a")), "Ana <Audio 1>, Ben <Audio 2>.", both, 3)
    check("numbers follow your own sounds", p == "Ana <Audio 2>, Ben <Audio 3>." and [v["n"] for v in u] == [2, 3], (p, u))
    p, u = V.settle(sb, "Ben <Audio 2>.", both, 3)
    check("one you took out of the prompt isn't sent", p == "Ben <Audio 1>." and [v["name"] for v in u] == ["Ben"], (p, u))
    check("no room says so", "leave room for 1" in raises(V.settle, dict(sb, ref_audios=snd("a", "b")), "<Audio 1> <Audio 2>", both, 3))
    V.edit("film", ben, on=False)
    check("a voice that's off, or gone, says so", "Clip 3's prompt uses Ben's saved voice, which is switched off" in raises(V.settle, sb, "<Audio 2>", both, 3)
          and "which is deleted" in raises(V.settle, sb, "<Audio 1>", [{"id": "x", "name": "Zoe", "n": 1}], 3))
    V.edit("film", ben, on=True)

    # ---- in the prompt ----
    s2 = dict(st, ref_audios=[{"name": "a.wav", "note": "rain"}], ref_videos=[talk])
    m = enh.build_message(s2, saved=V.sent(s2))
    check("Enhance is told every number", "Its own sound is used with it, as <Audio 1>." in m and "<Audio 2> audio: rain" in m
          and "<Audio 3> a recording of Ana's voice" in m and "<Audio 4> a recording of Ben's voice" in m
          and "never [audio reuse]" in m, m)
    p = ("summary:\n[reference generation + audio reuse + audio reference] Ana speaks.\n\nretention_analysis:\n"
         "<Subject 1> (Ana): fully_preserved - her voice is <Audio 1>.\n<Audio 1> (voice of Ana): fully_copy - the voice.\n")
    fixed = V.follow_only(p, [1])
    check("a voice is never copied", "<Audio 1> (voice of Ana): reference - the voice." in fixed
          and "[reference generation + audio reference]" in fixed and "fully_preserved - her voice" in fixed, fixed)
    mixed = p + "<Audio 2> (rain): partially_copy - under the scene.\n"
    fixed = V.follow_only(mixed, [1])
    check("your own sounds keep their markers", "<Audio 2> (rain): partially_copy" in fixed and "audio reuse" in fixed
          and "Ana): reference" in fixed, fixed)
    inline = "<Subject 1>: partially_preserved - her face. Voice marker: fully_copy, taken from <Audio 1>.\n"
    check("nor when it's named in its person's line", V.follow_only(inline, [1]) == inline.replace("fully_copy", "reference")
          and V.follow_only(inline, [2]) == inline)
    check("no voices, no changes", V.follow_only(p, []) == p)

    V.delete("film", ben)
    check("deleted with its file", names() == ["Ana"] and len(os.listdir(folder)) == 2, os.listdir(folder))
    check("already gone", "not there any more" in raises(V.delete, "film", ben))
    shutil.rmtree(root, ignore_errors=True)
    print("\n%d failed" % len(FAILS) if FAILS else "\nAll voice checks pass.")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
