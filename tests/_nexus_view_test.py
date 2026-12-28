"""Nexus takes, the viewer's file tools and the chain movie
(nexus_view.py), on real little videos in a temp output folder. Needs
numpy and PyAV (ComfyUI has both); no torch.

    python tests/_nexus_view_test.py
"""

import os
import shutil
import sys
import tempfile
import threading
import types
from unittest.mock import patch

_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []
RATE = 48000
FPS = 24


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (" " + detail if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def install(out, temp):
    fp = types.ModuleType("folder_paths")
    fp.get_output_directory = lambda: out
    fp.get_temp_directory = lambda: temp
    fp.get_input_directory = lambda: temp

    def save_path(prefix, root, w=0, h=0):
        sub, _, name = prefix.replace("\\", "/").rpartition("/")
        folder = os.path.join(root, *sub.split("/"))
        return folder, name, 1, sub, prefix
    fp.get_save_image_path = save_path
    sys.modules["folder_paths"] = fp
    sys.modules.setdefault("nodes", types.ModuleType("nodes"))
    pkg = types.ModuleType("nxview_pkg")
    pkg.__path__ = [_PKG_DIR]
    sys.modules["nxview_pkg"] = pkg
    import nxview_pkg.nexus_view as view
    import nxview_pkg.video_out as video_out
    # Even the portable interpreter can see comfy.model_management. Don't
    # initialize torch just to poll the Stop button on our tiny CPU videos.
    video_out._interrupt_check = lambda: lambda: None
    return view, video_out


def tone(start, n, freq=220.0):
    import numpy as np
    t = (np.arange(start, start + n) / RATE).astype(np.float64)
    w = (0.4 * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    return np.stack([w, w])


def make_video(vo, path, frames, shade, sound_from, more=0):
    import numpy as np
    os.makedirs(os.path.dirname(path), exist_ok=True)

    def pics():
        for i in range(frames):
            yield np.full((64, 96, 3), (shade + i * 3) % 255, np.uint8)
    n = int(round(frames / FPS * RATE))
    vo.write_video(pics, tone(sound_from, n + more), RATE, path, gpu=False,
                   keyframes=(0,))
    return n


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".w"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)          # a new file, like Save Latent's own


def read(path):
    with open(path, "rb") as f:
        return f.read()


def takes_checks(V, vo, out):
    slot = os.path.join(out, "Nexus", "h3_context", "clip_00001.safetensors")
    vid = V.clip_video("h3_context", 1)
    write(slot, b"run one")
    make_video(vo, vid, 24, 10, 0)
    n1 = V.record_take("h3_context", 1, slot, vid, {"seed": 11})
    write(slot, b"run two")
    make_video(vo, vid, 24, 90, 0)
    n2 = V.record_take("h3_context", 1, slot, vid, {"seed": 12,
                                                     "bad": [1, 2]})
    t = V.list_takes("h3_context", 1)
    check("each run is kept as a take, the newest in use",
          (n1, n2) == (1, 2) and t["picked"] == 2 and len(t["takes"]) == 2,
          str(t))
    check("a take carries its seed and where to play it",
          t["takes"][0]["seed"] == 11 and "bad" not in t["takes"][1]
          and t["takes"][0]["subfolder"]
          == "Nexus/h3_context/video/takes/clip_00001"
          and t["takes"][0]["filename"] == "take_001.mp4")
    check("the take folder is named so chain finders skip it",
          os.path.basename(V.takes_dir("h3_context", 1)) == "clip_00001")
    write(os.path.join(out, "Nexus", "h3_context", "clip_00002.safetensors"), b"two")
    r = V.pick_take("h3_context", 1, 1)
    check("picking take 1 puts its latent back in the chain",
          read(slot) == b"run one", read(slot))
    check("and its video over the clip's video",
          read(vid) == read(os.path.join(V.takes_dir("h3_context", 1),
                                         "take_001.mp4")))
    check("pick says which later clips came from the old take",
          r == {"picked": 1, "later": [2]}, str(r))
    check("the pick is remembered", V.list_takes("h3_context", 1)["picked"] == 1)
    try:
        V.pick_take("h3_context", 1, 9)
        ok = False
    except ValueError:
        ok = True
    check("a take that does not exist is refused", ok)
    write(slot, b"run three")
    check("a later save does not change a kept take",
          read(os.path.join(V.takes_dir("h3_context", 1),
                            "take_001.safetensors")) == b"run one")

    # each take keeps its own upscale
    up = V.upscale_dir("h3_context", 1)
    check("upscales go in Nexus/<chain>/upscale, or Nexus/<output folder>",
          os.path.relpath(up, out).replace(os.sep, "/").startswith("Nexus/h3_context/upscale/")
          and os.path.relpath(V.upscale_dir("h3_context", 1, "finals/s1"), out)
          .replace(os.sep, "/").startswith("Nexus/finals/s1/"))
    write(os.path.join(up, "manifest.json"), b"take 1 upscale")
    V.pick_take("h3_context", 1, 2)
    check("switching takes parks the old take's upscale",
          not os.path.isdir(up) and os.path.isfile(os.path.join(
              V.takes_dir("h3_context", 1), "take_001.upscale", "manifest.json")))
    check("the take list says which takes have an upscale",
          [t["upscaled"] for t in V.list_takes("h3_context", 1)["takes"]] == [True, False])
    write(os.path.join(up, "manifest.json"), b"take 2 upscale")
    V.pick_take("h3_context", 1, 1)
    check("switching back brings its upscale back",
          read(os.path.join(up, "manifest.json")) == b"take 1 upscale"
          and read(os.path.join(V.takes_dir("h3_context", 1), "take_002.upscale",
                                "manifest.json")) == b"take 2 upscale")
    write(slot, b"run x")
    n = V.record_take("h3_context", 1, slot, vid, {})
    check("a new run parks the upscale of the take it replaces",
          not os.path.isdir(up) and os.path.isdir(os.path.join(
              V.takes_dir("h3_context", 1), "take_001.upscale")))
    try:
        V.delete_take("h3_context", 1, n)
        ok = False
    except ValueError:
        ok = True
    check("the take in use cannot be deleted", ok)
    V.delete_take("h3_context", 1, 2)
    check("deleting a take removes its files and its upscale",
          [t["take"] for t in V.list_takes("h3_context", 1)["takes"]] == [1, n]
          and not os.path.isdir(os.path.join(V.takes_dir("h3_context", 1),
                                             "take_002.upscale")))
    gone = V.delete_take("h3_context", 1, 2)
    check("deleting a take that is already gone is not an error",
          gone.get("gone") is True
          and [t["take"] for t in V.list_takes("h3_context", 1)["takes"]] == [1, n])
    V.pick_take("h3_context", 1, 1)

    cap = V.TAKE_CAP
    V.TAKE_CAP = 3
    V.pick_take("h3_context", 1, 1)
    for k in range(4):
        write(slot, b"more %d" % k)
        V.record_take("h3_context", 1, slot, vid, {})
    t = V.list_takes("h3_context", 1)
    V.TAKE_CAP = cap
    nums = [x["take"] for x in t["takes"]]
    check("takes are trimmed oldest first to the cap", nums == [5, 6, 7],
          str(nums))
    check("trimmed takes lose their files", not os.path.exists(os.path.join(
        V.takes_dir("h3_context", 1), "take_001.mp4")))
    listed = [v["subfolder"] for v in V.list_output_videos()]
    check("the + loader does not list takes",
          not any("/takes" in s for s in listed), str(listed))
    kept = os.path.join(out, "Nexus", "h3_context", "upscale", "clip_00001")
    os.makedirs(os.path.join(kept, "frames"), exist_ok=True)
    open(os.path.join(kept, "manifest.json"), "w").write("{}")
    open(os.path.join(kept, "frames", "trap.mp4"), "wb").write(b"x")
    open(os.path.join(kept, "clip_00001.mp4"), "wb").write(b"x")
    listed = [(v["subfolder"], v["filename"]) for v in V.list_output_videos()]
    check("the + loader skips the frames Chain Upscale keeps, not the clip beside them",
          not any(n == "trap.mp4" for _, n in listed)
          and ("Nexus/h3_context/upscale/clip_00001", "clip_00001.mp4") in listed, str(listed))
    shutil.rmtree(os.path.join(out, "Nexus", "h3_context", "upscale"))
    check("Clear removes the takes, not the clip video",
          V.clear_takes("h3_context") == {"removed": 1, "locked": 0}
          and not os.path.isdir(os.path.join(V.chain_video_dir("h3_context"),
                                             "takes"))
          and os.path.isfile(vid))
    # a take file Windows has open cannot be deleted: Clear says so, and the
    # next Clear removes it
    stuck = os.path.join(V.takes_dir("h3_context", 2), "take_001.mp4")
    write(stuck, b"in use")
    real_unlink = os.unlink
    def locked_unlink(path, *a, **k):
        if os.path.basename(str(path)) == "take_001.mp4":
            raise PermissionError("in use")
        return real_unlink(path, *a, **k)
    os.unlink = locked_unlink
    try:
        first = V.clear_takes("h3_context")
    finally:
        os.unlink = real_unlink
    check("Clear counts take files it could not delete",
          first == {"removed": 1, "locked": 1} and os.path.isfile(stuck), str(first))
    check("the next Clear removes what was left",
          V.clear_takes("h3_context")["locked"] == 0
          and not os.path.isdir(os.path.join(V.chain_video_dir("h3_context"),
                                             "takes")))


def transaction_checks(V, out, temp):
    chain, clip, custom = "switch", 2, "finals/switch"
    folder = V.takes_dir(chain, clip)
    latent = os.path.join(temp, "staged.safetensors")
    video = os.path.join(temp, "staged.mp4")
    slot = os.path.join(out, "Nexus", chain, "clip_00002.safetensors")
    live = V.clip_video(chain, clip)
    up = V.upscale_dir(chain, clip, custom)
    manifest = os.path.join(up, "manifest.json")
    index = os.path.join(folder, V.INDEX)

    def stage(label, sound=True):
        write(latent, label + b" latent")
        write(video, label + b" video")
        if sound:
            write(V.join_path(video), label + b" join")
            write(V.end_path(video), label + b" ending")
        elif os.path.exists(V.join_path(video)):
            os.remove(V.join_path(video))
            os.remove(V.end_path(video))

    def publish():
        return V.publish_take(chain, clip, latent, video, {"seed": 13}, out=custom)

    def pick():
        return V.pick_take(chain, clip, 1, out=custom)

    def tree():
        state = {}
        for root, _, names in os.walk(out):
            state[root] = None
            for name in names:
                path = os.path.join(root, name)
                state[path] = read(path)
        return state

    def fails_cleanly(label, action, fn, fault):
        before = tree()
        with patch.object(V, fn, fault):
            try:
                action()
            except OSError as e:
                ok = str(e) == "injected"
            else:
                ok = False
        check(label, ok and tree() == before)

    write_index, link, move = V._write_json, V._link, V._move_dir

    def fail_index(path, data):
        write_index(path, data)
        raise OSError("injected")  # fail even after replacing the index

    def fail_video(src, dst):
        link(src, dst)
        if dst == live and read(src) != b"B video":
            raise OSError("injected")

    def fail_unpark(src, dst):
        if src == V._stash(folder, 1) and dst == up:
            raise OSError("injected")
        move(src, dst)

    def fail_after_park(src, dst):
        move(src, dst)
        if src == up:
            raise OSError("injected")

    stage(b"A")
    fails_cleanly("failed first publish leaves no live or indexed take",
                  publish, "_write_json", fail_index)
    check("publish installs a staged clip without consuming its sources",
          publish() == 1 and read(slot) == read(latent)
          and read(live) == read(video) and read(V.join_path(live)) == b"A join"
          and read(V.end_path(live)) == b"A ending"
          and V._index(folder)["slot"] == "Nexus/switch/clip_00002.safetensors")
    write(manifest, b"A upscale")
    check("picked upscale lookup respects the chosen output",
          V.list_takes(chain, clip, custom)["takes"][0]["upscaled"]
          and not V.list_takes(chain, clip)["takes"][0]["upscaled"])
    stage(b"B", sound=False)
    check("a publish without a join removes the old sidecar",
          publish() == 2 and not os.path.exists(V.join_path(live))
          and not os.path.exists(V.end_path(live))
          and not os.path.isdir(up))
    write(manifest, b"B upscale")
    # A pre-existing parked copy must not be destroyed on a failed switch.
    write(os.path.join(V._stash(folder, 2), "extra"), b"previous stash")
    stage(b"C")
    for name, action in (("publish", publish), ("pick", pick)):
        fails_cleanly(name + " rolls back after a live video swap",
                      action, "_link", fail_video)
        with patch.object(V, "TAKE_CAP", 2):
            fails_cleanly(name + " rolls back index, join and both upscales",
                          action, "_write_json", fail_index)
    fails_cleanly("a failed unpark restores the parked and live upscales",
                  pick, "_move_dir", fail_unpark)
    fails_cleanly("a failure immediately after parking restores both directories",
                  publish, "_move_dir", fail_after_park)
    check("a later pick restores matching latent, video, join and upscale",
          pick()["picked"] == 1 and read(slot) == b"A latent"
          and read(live) == b"A video" and read(V.join_path(live)) == b"A join"
          and read(V.end_path(live)) == b"A ending"
          and read(manifest) == b"A upscale")
    stage(b"D", sound=False)
    with patch.object(V, "TAKE_CAP", 1), patch.object(os, "link", side_effect=OSError):
        fails_cleanly("copy fallback restores removed joins and capped takes",
                      publish, "_write_json", fail_index)
    saved = read(index)
    write(index, b"not json")
    try:
        publish()
        ok = False
    except ValueError:
        ok = read(index) == b"not json" and read(slot) == b"A latent"
    finally:
        write(index, saved)
    check("a corrupt index is not silently treated as empty", ok)

    def fail_restore(src, dst):
        if dst == slot and read(src) == b"A latent":
            raise OSError("locked during rollback")
        link(src, dst)

    with patch.object(V, "_link", fail_restore), patch.object(V, "_write_json", fail_index):
        try:
            publish()
            ok = False
        except OSError as e:
            backups = [os.path.join(folder, d) for d in os.listdir(folder)
                       if d.startswith(".take_backup_")]
            ok = (len(backups) == 1 and backups[0] in str(e)
                  and "locked during rollback" in str(e)
                  and any(read(os.path.join(backups[0], f)) == b"A latent"
                          for f in os.listdir(backups[0]) if f.endswith(".safetensors")))
    check("rollback failure reports and preserves a recoverable backup", ok)


def snapshot_checks(V, temp):
    import numpy as np
    chain = "snapshot"
    a, b = (V.clip_video(chain, i) for i in (1, 2))
    write(a, b"first")
    write(b, b"original")
    wave = np.ones((2, 32), dtype=np.float32)
    V.save_join(V.join_path(b), wave)
    events = []
    clips, load, link = V.chain_clip_videos, V.load_join, os.link
    lock = threading.Lock()

    def observe(fn, label):
        def run(*args, **kwargs):
            events.append((label, lock.locked()))
            return fn(*args, **kwargs)
        return run

    def snapshot_link(src, dst):
        if src == b:
            raise OSError("cross-device")
        return link(src, dst)

    def probe(paths):
        # Simulate a new take between snapshot and encode.
        write(b, b"new video")
        V.save_join(V.join_path(b), wave * 0)
        return [], {"codec": "h264"}

    def build(paths, dst, use_audio, gpu, join, probed, song):
        check("a chain with no audio track has no song", song is None)
        sound, _ = join(wave * 0, wave * 0, 1, RATE)
        check("a movie keeps the original picture and sound after a switch",
              [read(p) for p in paths] == [b"first", b"original"]
              and sound[0, -1] > 0.99)
        return {"frames": 2, "how": "copied"}

    with patch.object(V, "_LOCK", lock), \
            patch.object(V, "chain_clip_videos", observe(clips, "clips")), \
            patch.object(V, "load_join", observe(load, "join")), \
            patch.object(os, "link", observe(snapshot_link, "link")), \
            patch.object(V, "_probe_inputs", observe(probe, "probe")), \
            patch.object(V, "_build_movie", observe(build, "build")):
        V.chain_movie(chain, gpu=False)
        write(os.path.join(V.takes_dir(chain, 1), "take_001.mp4"), b"one")
        with patch.object(shutil, "rmtree", observe(shutil.rmtree, "clear")):
            V.clear_takes(chain)
    check("clips, joins, hardlink attempts and Clear share the lock; encode does not",
          events == [("clips", True), ("join", True), ("link", True),
                     ("link", True), ("probe", False), ("build", False),
                     ("clear", True)], str(events))
    check("snapshot cleanup also covers the cross-device fallback",
          not any(d.startswith("nexus_movie_") for d in os.listdir(temp)))


def join_checks(V):
    import numpy as np
    w = tone(0, RATE)[:1]                       # one second, mono
    j = V.join_sound(w, RATE, 12, FPS)          # held 12 frames = 0.5 s
    fade = int(round(V.FADE_MS * RATE / 1000))
    check("join sound: the 20 ms just before the kept part, in stereo",
          j is not None and j.shape == (2, fade)
          and np.allclose(j[0], w[0, RATE // 2 - fade:RATE // 2]))
    check("join sound: none for clip 1", V.join_sound(w, RATE, 0, FPS) is None)


def ending_checks(V, vo, chain, at):
    """What Geiru drop cut from the last clip plays after it, and only
    after the last one."""
    import av
    import numpy as np

    def keep(k, sound_from):
        made = V.clip_video(chain, k) + ".mp4"
        lead = int(round(V.END_LEAD / FPS * RATE))
        make_video(vo, made, 17, 200, sound_from - lead, lead)
        os.replace(made, V.end_path(V.clip_video(chain, k)))

    keep(2, 0)
    info = V.chain_movie(chain, gpu=False)
    check("ending: an earlier clip's is not used", info["frames"] == 72, str(info))
    keep(3, at)
    listed = [os.path.basename(p) for p in V.chain_clip_videos(chain)]
    check("ending: not taken for a clip", len(listed) == 3, str(listed))
    for how in ("copied", "encoded"):
        with patch.object(V, "_copy_ok", lambda probes: how == "copied"):
            info = V.chain_movie(chain, gpu=False)
        check("ending: %s into the movie, not counted as a clip or a join" % how,
              info["how"] == how and info["frames"] == 89 and info["clips"] == 3
              and info["joins"] == [24, 48], str(info))
        with av.open(info["path"]) as c:
            shades = [f.to_ndarray(format="rgb24").mean() for f in c.decode(video=0)]
        snd = V._decode_audio(info["path"], "stereo", RATE)[0]
        want = tone(0, snd.shape[0])[0]
        s = int(72 / FPS * RATE)
        seg = slice(s - 2000, s + 2000)
        check("ending: the %s picture and sound run on into it" % how,
              len(shades) == 89 and abs(shades[72] - 200) < 4
              and snd.shape[0] >= int(88.5 / FPS * RATE)
              and float(np.max(np.abs(snd[seg] - want[seg]))) < 0.05,
              str((len(shades), shades[72], snd.shape)))
    info = V.chain_movie(chain, use_audio=False, gpu=False)
    check("ending: in a silent movie too", info["frames"] == 89)
    for k in (2, 3):
        os.remove(V.end_path(V.clip_video(chain, k)))


def movie_checks(V, vo, out, temp):
    import av
    import numpy as np
    chain = "film"
    # three clips that meet exactly; each next clip's own sound of the moment
    # before its start is the same tone, as H3's held sound would be
    at = 0
    for k in (1, 2, 3):
        path = V.clip_video(chain, k)
        n = make_video(vo, path, 24, 40 * k, at)
        if k > 1:
            fade = int(round(V.FADE_MS * RATE / 1000))
            V.save_join(V.join_path(path), tone(at - fade, fade))
        at += n
    info = V.chain_movie(chain, gpu=False)
    check("chain movie: built from copies that are cleaned up after",
          not [d for d in os.listdir(temp) if d.startswith("nexus_movie_")], str(os.listdir(temp)))
    check("chain movie: every frame, joins marked",
          info["frames"] == 72 and info["joins"] == [24, 48], str(info))
    check("chain movie: picture copied, not encoded again",
          info["how"] == "copied", info["how"])
    with av.open(info["path"]) as c:
        a = c.streams.audio[0]
        chunks = [f.to_ndarray() for f in c.decode(a)]
        v = sum(1 for _ in c.decode(video=0)) if False else None
    snd = np.concatenate(chunks, axis=1)[0]
    want = tone(0, snd.shape[0])[0]
    # AAC is lossy; compare around each join against the unbroken tone
    worst = 0.0
    for jf in (24, 48):
        s = int(jf / FPS * RATE)
        seg = slice(s - 2000, s + 2000)
        worst = max(worst, float(np.max(np.abs(snd[seg] - want[seg]))))
    check("chain movie: the sound runs straight through the joins",
          worst < 0.05, "%.4f" % worst)
    with av.open(info["path"]) as c:
        n = sum(1 for _ in c.decode(video=0))
    check("chain movie: the file plays all 72 frames", n == 72, str(n))

    ending_checks(V, vo, chain, at)

    V.chain_movie(chain, gpu=False)
    check("the chain movie is replaced, not numbered",
          sorted(f for f in os.listdir(V.chain_video_dir(chain))
                 if f.startswith("chain_movie")) == ["chain_movie.mp4"])
    try:
        V.chain_movie("empty", gpu=False)
        ok = False
    except ValueError as e:
        ok = "clips 1 and 2" in str(e)
    check("chain movie needs two clips", ok)

    cut = V.cut_video(V.clip_video(chain, 1), 4 / FPS, 16 / FPS, gpu=False)
    check("Clip cuts frames 4 to 15 into a numbered file",
          cut["frames"] == 12 and os.path.basename(cut["path"]) ==
          "cut_00001.mp4", str(cut))
    p = V.probe(cut["path"])
    check("probe reads it back", p["frames"] == 12 and p["width"] == 96
          and p["has_audio"], str(p))
    mv = V.create_movie([cut["path"], V.clip_video(chain, 2)], gpu=False)
    check("Create Movie joins a cut and a clip (encoded again)",
          mv["frames"] == 36 and mv["how"] == "encoded"
          and os.path.basename(mv["path"]) == "movie_00001.mp4", str(mv))
    try:
        V.cut_video(V.clip_video(chain, 1), 0.5, 0.25, gpu=False)
        ok = False
    except ValueError:
        ok = True
    check("Clip refuses out before in", ok)

    # a 23.976 fps source keeps its own frame rate when cut
    import av
    import numpy as np
    from fractions import Fraction
    src = os.path.join(out, "ntsc.mp4")
    with av.open(src, "w") as c:
        s = c.add_stream("libx264", rate=Fraction(24000, 1001))
        s.width, s.height, s.pix_fmt = 96, 64, "yuv420p"
        for i in range(60):
            for pk in s.encode(av.VideoFrame.from_ndarray(np.full((64, 96, 3), i * 4, np.uint8), format="rgb24")):
                c.mux(pk)
        for pk in s.encode():
            c.mux(pk)
    cut = V.cut_video(src, 0.25, 1.9, gpu=False)
    with av.open(cut["path"]) as c:
        vs = c.streams.video[0]
        times = [float(f.pts * f.time_base) for f in c.decode(vs)]
    step = (times[-1] - times[0]) / (len(times) - 1)
    check("a 23.976 fps cut keeps 23.976 fps timing, not 24",
          abs(step - 1001 / 24000) < 1e-5, "%.6f" % step)
    sv = V.save_copies([{"filename": "clip_00001.mp4",
                         "subfolder": "Nexus/film/video"},
                        {"filename": "gone.mp4", "subfolder": ""}])
    check("Save copies into Nexus/kept, skips what is gone",
          len(sv["saved"]) == 1 and len(sv["skipped"]) == 1
          and sv["saved"][0]["subfolder"] == "Nexus/kept"
          and os.path.isfile(os.path.join(out, "Nexus", "kept",
                                          sv["saved"][0]["filename"])),
          str(sv))
    png = V.frame_png(V.clip_video(chain, 1), 3)
    check("a frame comes back as PNG", png[:4] == b"\x89PNG")


def safety_checks(V, out):
    check("a path out of the output folder is refused",
          V.output_file("..", "etc") is None
          and V.output_file("", "../x.mp4") is None)
    check("an absolute path is refused",
          V.output_file("", os.path.abspath(__file__)) is None)


def sound_format_checks(V, out):
    import av
    import numpy as np
    path = os.path.join(out, "pcm.mov")
    wave = tone(0, RATE)            # one second, 1024-sample blocks
    with av.open(path, "w") as c:
        a = c.add_stream("pcm_s16le", rate=RATE, layout="stereo")
        end = V._encode_audio(c, a, wave, 0)
        for pk in a.encode():
            c.mux(pk)
    with av.open(path) as c:
        got = np.concatenate([f.to_ndarray().reshape(2, -1) if f.format.is_planar
                              else f.to_ndarray().reshape(-1, 2).T for f in c.decode(c.streams.audio[0])], axis=1)
    check("16-bit sound comes out whole through one converter",
          end == RATE and got.shape[1] == RATE
          and abs(float(got[0, 1000]) / 32768 - float(wave[0, 1000])) < 1e-3, str((end, got.shape)))


def clear_checks(V):
    calls = []
    mc = types.ModuleType("nxview_pkg.nodes")
    mc._clear_clip_slots = lambda path: calls.append(path) or 3
    with patch.dict(sys.modules, {"nxview_pkg.nodes": mc}), \
            patch.object(V, "_clear_takes", side_effect=lambda name: (
                calls.append(name) or {"removed": 2, "locked": 0})):
        for name in ("", "not confirmed", "a//b"):
            try:
                V.clear_chain(name)
            except ValueError:
                pass
        check("Clear requires the exact confirmed folder", not calls)
        counts = V.clear_chain("project/scene_1")
        check("Clear uses one name for latent slots and takes",
              calls == ["Nexus/project/scene_1", "project/scene_1"]
              and counts == {"slots": 3, "removed": 2, "videos": 0, "locked": 0},
              str(calls))
        folder = V.chain_video_dir("cleared")
        ours = ["clip_00001.mp4", "clip_00002.mp4", "clip_00002.join.npy",
                "clip_00002.ending"]
        kept = ["chain_movie.mp4", "clip_00001_edit.mp4", "my clip_00001.mp4"]
        for name in ours + kept:
            write(os.path.join(folder, name), b"x")
        remove = V._remove

        def in_use(path):
            if path.endswith("clip_00002.mp4"):
                raise PermissionError("open in a player")
            remove(path)

        with patch.object(V, "_remove", in_use):
            counts = V.clear_chain("cleared")
        check("Clear leaves a clip video that is in use, and says so",
              counts["videos"] == 1 and counts["locked"] == 1
              and sorted(os.listdir(folder)) == sorted(kept + ["clip_00002.mp4"]),
              str(counts))
        counts = V.clear_chain("cleared")
        check("the next Clear takes it; movies and named files stay",
              counts["videos"] == 1 and sorted(os.listdir(folder)) == sorted(kept))
        for name in kept:
            os.remove(os.path.join(folder, name))
        write(os.path.join(folder, ours[0]), b"x")
        V.clear_chain("cleared")
        check("Clear removes the video folder once it is empty",
              not os.path.exists(folder))


def clear_upscale_checks(V):
    chain, root = "upclear", os.path.join(V.output_dir(), "Nexus", "upclear", "upscale")

    def fill(root):
        write(os.path.join(root, "clip_00001", "frames", "f_0.png"), b"x" * 600)
        write(os.path.join(root, "clip_00001", "manifest.json"), b"{}")
        write(os.path.join(root, "clip_00007", "a.mp4"), b"x" * 398)
        write(os.path.join(root, "upscale_upscaled.mp4"), b"movie")
        write(os.path.join(root, "thumbs", "1.jpg"), b"jpg")
        write(os.path.join(root, "thumbs", "thumbs.json"), b"{}")
        write(os.path.join(root, "mine", "b.mp4"), b"mine")

    check("Clear upscales: nothing there is fine",
          V.upscales_size(chain) == {"upscales": 0, "rest": 0, "bytes": 0}
          and V.clear_upscales(chain) == {"removed": 0, "locked": 0})
    fill(root)
    ours = os.path.normcase("Nexus/upclear").replace("\\", "/").encode()
    write(os.path.join(root, "chain.json"), b'{"chain": "%s"}' % ours)
    take = os.path.join(V.takes_dir(chain, 1), "take_001")
    write(take + ".mp4", b"take")
    write(os.path.join(take + ".upscale", "c.png"), b"xx")
    check("Clear upscales: leftovers and put away ones count",
          V.upscales_size(chain) == {"upscales": 3, "rest": 1, "bytes": 1002},
          str(V.upscales_size(chain)))
    remove = os.unlink

    def in_use(path, *a, **k):
        if str(path).endswith("a.mp4"):
            raise PermissionError("open in a player")
        return remove(path, *a, **k)

    with patch.object(os, "unlink", in_use):
        got = V.clear_upscales(chain)
    check("Clear upscales: a file in use stays and is counted",
          got == {"removed": 2, "locked": 1}, str(got))
    got = V.clear_upscales(chain)
    check("Clear upscales: the movie, own files and takes stay",
          got == {"removed": 1, "locked": 0}
          and sorted(os.listdir(root)) == ["chain.json", "mine",
                                           "upscale_upscaled.mp4"]
          and os.listdir(os.path.dirname(take)) == ["take_001.mp4"], str(got))
    os.remove(os.path.join(root, "upscale_upscaled.mp4"))
    shutil.rmtree(os.path.join(root, "mine"))
    check("Clear upscales: a record left alone is found",
          V.upscales_size(chain) == {"upscales": 0, "rest": 1, "bytes": 0})
    V.clear_upscales(chain)
    check("Clear upscales: and goes with the empty folder",
          not os.path.exists(root))
    write(os.path.join(root, "thumbs", "mine.jpg"), b"jpg")
    V.clear_upscales(chain)
    check("Clear upscales: a thumbs folder of your own stays",
          os.path.isfile(os.path.join(root, "thumbs", "mine.jpg")))
    other = os.path.join(V.output_dir(), "Nexus", "finals")
    fill(other)
    write(os.path.join(other, "chain.json"), b'{"chain": "nexus/someone"}')
    for work in (V.upscales_size, V.clear_upscales):
        try:
            work(chain, "finals")
            refused = False
        except ValueError as e:
            refused = "another chain" in str(e)
        check("Clear upscales: another chain's folder is refused",
              refused and os.path.isdir(os.path.join(other, "clip_00001")))
    write(os.path.join(other, "chain.json"), b'{"chain": "%s"}' % ours)
    check("Clear upscales: the chain's own output folder is cleared",
          V.clear_upscales(chain, "finals")["removed"] == 2)
    try:
        V.clear_upscales("../x")
        refused = False
    except ValueError:
        refused = True
    check("Clear upscales: requires the exact confirmed folder", refused)


def main():
    try:
        import av  # noqa: F401
        import numpy  # noqa: F401
    except ImportError:
        print("SKIP: needs PyAV and numpy")
        return
    root = tempfile.mkdtemp(prefix="nxview_")
    out, temp = os.path.join(root, "output"), os.path.join(root, "temp")
    os.makedirs(out)
    os.makedirs(temp)
    try:
        V, vo = install(out, temp)
        join_checks(V)
        takes_checks(V, vo, out)
        transaction_checks(V, out, temp)
        snapshot_checks(V, temp)
        movie_checks(V, vo, out, temp)
        safety_checks(V, out)
        sound_format_checks(V, out)
        clear_checks(V)
        clear_upscale_checks(V)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print()
    print("FAILED: %s" % ", ".join(FAILS) if FAILS else "All Nexus view checks pass.")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
