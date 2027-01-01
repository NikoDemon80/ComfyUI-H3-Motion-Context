"""Upload a clip to the scene bar (nexus_import): what a file becomes, the
part that is picked, the crop to the clip's size, and the frames Describe
sees. Real small videos made with PyAV; no ComfyUI, no models.
Run: python tests/_nexus_import_test.py"""

import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _nexus_view_test import FAILS, check, install, tone, RATE  # noqa: E402

FPS = 24


def make(vo, path, seconds, w=320, h=180, sound=True):
    """Each frame's middle is grey (i * 5) % 250; the left and right
    eighths are red and blue, so a crop from the middle shows neither."""
    import numpy as np
    frames = int(round(seconds * FPS))

    def pics():
        for i in range(frames):
            f = np.full((h, w, 3), (i * 5) % 250, np.uint8)
            f[:, : w // 8] = (255, 0, 0)
            f[:, w - w // 8:] = (0, 0, 255)
            yield f
    n = int(round(seconds * RATE))
    vo.write_video(pics, tone(0, n) if sound else None, RATE, path,
                   gpu=False, keyframes=(0,))


def make_rate(path, fps, seconds, w=128, h=72):
    """A video at another frame rate: frame i's grey is (i * 10) % 250."""
    import av
    import numpy as np
    from fractions import Fraction
    with av.open(path, "w") as c:
        st = c.add_stream("libx264", rate=Fraction(fps).limit_denominator(1001))
        st.width, st.height, st.pix_fmt = w, h, "yuv444p"
        st.options = {"qp": "0"}
        for i in range(int(round(seconds * fps))):
            f = av.VideoFrame.from_ndarray(
                np.full((h, w, 3), (i * 10) % 250, np.uint8), format="rgb24")
            for pkt in st.encode(f):
                c.mux(pkt)
        for pkt in st.encode():
            c.mux(pkt)


def blend_run(items):
    """Stands in for RIFE: the average of each pair, the last frame twice."""
    import numpy as np
    items = list(items)
    for k, f in enumerate(items):
        yield f
        nxt = items[k + 1] if k + 1 < len(items) else f
        yield ((f.astype(np.uint16) + nxt) // 2).astype(np.uint8)


def main():
    out, inp = tempfile.mkdtemp(), tempfile.mkdtemp()
    try:
        view, vo = install(out, inp)
        import nxview_pkg.nexus_import as imp
        long_, short, tiny, held = (os.path.join(inp, n) for n in
                                    ("long.mp4", "short.mp4", "tiny.mp4", "held.mp4"))
        make(vo, long_, 10.0)
        make(vo, short, 3.0)
        make(vo, tiny, 0.5)
        make(vo, held, 1.3)

        # lengths: 17k+5, down for a short file
        check("snap down keeps a 17k+5 length", imp.snap_down(124) == 124
              and imp.snap_down(123) == 107 and imp.snap_down(21) == 0)
        check("steps match the node's", imp._steps(22) == 7 and imp._steps(124) == 37
              and imp._steps(6) is None)

        p = imp.plan(long_, 124, 22)
        check("a longer file keeps the clip length and says there is more",
              p["length"] == 124 and p["longer"] and not p["shorter"]
              and abs(p["have_seconds"] - 10.0) < 0.1, str(p))
        p2 = imp.plan(short, 124, 22)
        check("a shorter file becomes a shorter clip, still 17k+5, with its spare second to pick from",
              p2["length"] == 56 and p2["shorter"] and p2["longer"], str(p2))
        try:
            imp.plan(tiny, 124)
            check("a file under one cycle is refused", False)
        except ValueError as e:
            check("a file under one cycle is refused", "at least 22 frames" in str(e), str(e))
        try:
            imp.plan(held, 124, 22)
            check("a clip too short to be held is refused", False)
        except ValueError as e:
            check("a clip too short to be held is refused", "has to be longer" in str(e), str(e))
        check("without a hold the same file is fine", imp.plan(held, 124, 0)["length"] == 22)

        check("the start stays inside the file",
              imp.clamp_start(-3, p) == 0 and imp.clamp_start(99, p) == round(p["have_seconds"] - p["seconds"], 4)
              and imp.clamp_start("x", p) == 0 and imp.clamp_start(float("nan"), p) == 0)
        check("cover size covers and keeps the shape",
              imp.cover_size(320, 180, 96, 96) == (172, 96)
              and imp.cover_size(1920, 1080, 864, 480) == (864, 486))

        got = imp.frames(long_, 1.0, 10, 96, 96)
        mid = [int(got[i, 48, 48].mean()) for i in range(10)]
        want = [((24 + i) * 5) % 250 for i in range(10)]
        check("the picked part starts at the picked second",
              all(abs(a - b) <= 6 for a, b in zip(mid, want)), "%s vs %s" % (mid, want))
        check("scaled to the clip's size", got.shape == (10, 96, 96, 3))
        edge = got[:, :, :2].astype(int)
        check("cropped from the middle: no red or blue edge",
              int(abs(edge[..., 0] - edge[..., 2]).max()) < 30)
        whole = imp.frames(short, 0.0, 56, 64, 48)
        check("a short file gives all the frames its clip needs", whole.shape[0] == 56)

        # frame rate: VHS-style decimation above 24, in-betweens below
        fast, slow = os.path.join(inp, "fast.mp4"), os.path.join(inp, "slow.mp4")
        make_rate(fast, 48, 3.0)
        make_rate(slow, 12, 3.0)
        check("the plan says how the rate changes",
              imp.plan(fast, 22)["rate"] == "decimate" and imp.plan(slow, 22)["rate"] == "interpolate"
              and imp.plan(long_, 22)["rate"] == "same" and imp.rate_change(23.976) == "same")
        f48 = imp.frames(fast, 1.0, 22, 64, 64, 48)
        g = [int(f48[i, 32, 32].mean()) for i in range(22)]
        want = [((48 + 2 * i) * 10) % 250 for i in range(22)]
        check("48 fps: every other frame, by time stamp",
              all(abs(a - b) <= 6 for a, b in zip(g, want)), "%s vs %s" % (g, want))
        f12 = imp.frames(slow, 1.0, 22, 64, 64, 12, blend_run)
        g = [int(f12[i, 32, 32].mean()) for i in range(22)]
        want = [((12 + i // 2) * 10 + (5 if i % 2 else 0)) % 250 for i in range(22)]
        check("12 fps: an in-between frame drawn for every other slot",
              all(abs(a - b) <= 6 for a, b in zip(g, want)), "%s vs %s" % (g, want))
        rep = imp.frames(slow, 1.0, 22, 64, 64, 12)
        g = [int(rep[i, 32, 32].mean()) for i in range(22)]
        want = [((12 + i // 2) * 10) % 250 for i in range(22)]
        check("12 fps without a model: frames repeat",
              all(abs(a - b) <= 6 for a, b in zip(g, want)), "%s vs %s" % (g, want))

        pics = imp.strip_png(long_, 2.0, 124 / 24)
        check("Describe sees about two frames a second, in order, first to last",
              len(pics) == 10 and all(x[:8] == b"\x89PNG\r\n\x1a\n" for x in pics))
        t = imp.strip_times(124 / 24)
        check("Describe's frame times run from the first frame to the last",
              len(t) == 10 and t[0] == 0 and abs(t[-1] - 123 / 24) < 0.01
              and all(b > a for a, b in zip(t, t[1:])), str(t))
        check("6 frames at least, 12 at most",
              len(imp.strip_times(1.0)) == 6 and len(imp.strip_times(10.0)) == 12)
        from PIL import Image
        import io as _io
        greys = [Image.open(_io.BytesIO(x)).convert("L").getpixel((40, 40)) for x in pics]
        want = [((48 + round(v * 24)) * 5) % 250 for v in t]
        check("each frame is the one at its time",
              all(abs(a - b) <= 8 for a, b in zip(greys, want)), "%s vs %s" % (greys, want))
        # Whisper helpers (no model needed) and what Describe asks
        import numpy as np
        import nxview_pkg.nexus_whisper as wh
        sys.modules["folder_paths"].models_dir = os.path.join(out, "models")
        sys.modules["folder_paths"].folder_names_and_paths = {}
        check("times read as [MM:SS.mmm]", wh.stamp(0) == "00:00.000" and wh.stamp(75.5) == "01:15.500")
        mono = wh.mono16k(np.ones((2, 48000 * 3), np.float32), 48000, 1.0, 1.0)
        check("the picked part of the sound, mono at 16 kHz", mono.shape == (16000,) and abs(float(mono.mean()) - 1) < 1e-3)
        ok, why = wh.available()
        check("without a model (or the package) Describe is told why", not ok and "No transcript" in why, why)
        lines, note = wh.transcribe(np.zeros((2, 48000 * 2), np.float32), 48000, 0, 1)
        check("no transcript gives a note, never an error", lines == [] and note, note)
        mdir = os.path.join(out, "models", "whisper")
        for n in ("small", "faster-whisper-large-v3", "large-v3-turbo-ct2"):
            os.makedirs(os.path.join(mdir, n))
            open(os.path.join(mdir, n, "model.bin"), "wb").close()
        os.makedirs(os.path.join(mdir, "not-a-model"))
        check("models in models/whisper are found, turbo first",
              list(wh.models()) == ["large-v3-turbo-ct2", "faster-whisper-large-v3", "small"], str(list(wh.models())))
        check("the transcript as Describe gets it",
              wh.as_text([(0.5, 1.75, "Hello there.")]) == "[00:00.500 - 00:01.750] Hello there."
              and wh.as_text([], "No sound.") == "No sound.")
        import nxview_pkg.nexus_enhance as enh
        st_refs = {"ref_images": [{"name": "a.png", "note": "Mira, a red fox"}, {"name": "b.png", "enabled": False},
                                  {"name": "c.png"}]}
        rl = enh.reference_list(st_refs)
        check("references that are on, numbered as H3 numbers them",
              rl == [("<Picture 1>", "a.png", "Mira, a red fox"), ("<Picture 2>", "c.png", "")], str(rl))
        msg = enh.clip_message([0.0, 2.5], rl, "[00:01.000 - 00:02.000] Hi.")
        check("the message: references first, which images are which, the times, the transcript",
              msg.index("REFERENCES") < msg.index("<Picture 1>: Mira, a red fox") < msg.index("The first 2 images")
              < msg.index("1 at 0.0s, 2 at 2.5s") < msg.index("TRANSCRIPT") < msg.index("Hi.")
              and "<Picture 2>: no note given" in msg, msg)
        check("no references: said so", "No reference pictures." in enh.clip_message([0.0], [])
              and "The first" not in enh.clip_message([0.0], []))
        echoed = "PROMPT\nA fox walks.\n\nSUBJECTS\n- Mira (<Picture 1>): a fox.\n\nSPEECH\nNo one speaks.\n\nSOUND\nWind.\n\nRules:\n- Describe only what the frames show."
        check("rules the model copies after SOUND are cut", enh.tidy_clip_answer(echoed).endswith("SOUND\nWind.")
              and enh.tidy_clip_answer("PROMPT\nRules: none here.\nSOUND\nWind.") == "PROMPT\nRules: none here.\nSOUND\nWind.")
        check("the clip system prompt is a kind of its own", "clip" in enh.KINDS
              and "SUBJECTS" in enh.read_prompt(out, "clip") and "SPEECH" in enh.read_prompt(out, "clip"))
        # the LLM's server has too little memory for the pictures the first time
        llm, sent, cleared = enh.llm, [], []
        kept = (llm.server_url, llm.chat, llm.free_own_server, llm.free_comfy_memory)

        def chat(url, system, user, images=(), **kw):
            sent.append(len(images))
            if len(sent) == 1:
                raise llm.NoRoom("full")
            return "PROMPT\nA fox.\nSOUND\nWind."
        try:
            llm.server_url = lambda cfg, **kw: "http://127.0.0.1:1"
            llm.chat, llm.free_own_server = chat, lambda cfg, *a: True
            llm.free_comfy_memory = lambda: cleared.append(1)
            said = enh.describe_clip([b"a", b"b"], {}, out, times=[0.0, 1.0])
        finally:
            llm.server_url, llm.chat, llm.free_own_server, llm.free_comfy_memory = kept
        check("no room for the frames: the card is cleared and it tries once more",
              said == "PROMPT\nA fox.\nSOUND\nWind." and sent == [2, 2] and cleared == [1],
              str((said, sent, cleared)))

        wave, rate = imp.sound(long_, 0, 5)
        check("the sound is read, stereo", rate == RATE and wave.shape[0] == 2
              and wave.shape[1] > 9 * RATE, str(wave.shape))
        silent = os.path.join(inp, "silent.mp4")
        make(vo, silent, 2.0, sound=False)
        w2, r2 = imp.sound(silent, 0, 1)
        check("no sound: silence", w2.shape[0] == 2 and not w2.any())
    finally:
        shutil.rmtree(out, ignore_errors=True)
        shutil.rmtree(inp, ignore_errors=True)
    print("%d failed" % len(FAILS) if FAILS else "all passed")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
