"""Geiru drop from one place: Motion Context's switch, carried to Trim and
Save Latent by wire, and read back from the chain by H3 Chain Upscale.

Numpy only, no ComfyUI or torch. Run from the pack folder:

    python tests/_geiru_drop_test.py
"""

import json
import os
import struct
import sys
import tempfile
import types

import numpy as np

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_PKG_DIR = os.path.dirname(_TESTS_DIR)
FRAME_PER_TOKEN = (1, 4, 4, 4, 4)
CALLS = []


def pixel_frames(steps):
    return sum(FRAME_PER_TOKEN[k % 5] for k in range(steps))


def steps_for_frames(frames):
    t = 0
    while pixel_frames(t) < frames:
        t += 1
    return t if pixel_frames(t) == frames else None


class T:
    """numpy-backed stand-in for a torch tensor."""

    def __init__(self, a):
        self.a = np.asarray(a)

    shape = property(lambda self: self.a.shape)
    ndim = property(lambda self: self.a.ndim)

    def __getitem__(self, idx):
        return T(self.a[idx])

    def contiguous(self):
        return self

    def clone(self):
        return T(self.a.copy())

    def cpu(self):
        return self

    def unsqueeze(self, d):
        return T(np.expand_dims(self.a, d))

    def numpy(self):
        return self.a

    def float(self):
        return self

    def flatten(self):
        return T(self.a.reshape(-1))

    def tolist(self):
        return self.a.tolist()


def save(path, tensors, metadata=None):
    """A real safetensors file (float32), so header reads are tested."""
    header, blobs, offset = {}, [], 0
    for key in sorted(tensors):
        a = np.ascontiguousarray(tensors[key].a, dtype=np.float32)
        data = a.tobytes()
        header[key] = {"dtype": "F32", "shape": list(a.shape),
                       "data_offsets": [offset, offset + len(data)]}
        offset += len(data)
        blobs.append(data)
    if metadata:
        header["__metadata__"] = {k: str(v) for k, v in metadata.items()}
    raw = json.dumps(header).encode()
    raw += b" " * (-len(raw) % 8)
    with open(path, "wb") as handle:
        handle.write(struct.pack("<Q", len(raw)) + raw + b"".join(blobs))


def load(path):
    with open(path, "rb") as handle:
        size = struct.unpack("<Q", handle.read(8))[0]
        header = json.loads(handle.read(size))
        body = handle.read()
    out = {}
    for key, info in header.items():
        if key == "__metadata__":
            continue
        first, end = info["data_offsets"]
        a = np.frombuffer(body[first:end], dtype=np.float32)
        out[key] = T(a.reshape(info["shape"]).copy())
    return out


def stub_module(name, **attrs):
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    sys.modules[name] = m
    return m


def install_common(outdir):
    for name in ("comfy", "comfy_api"):
        sys.modules.setdefault(name, types.ModuleType(name))
    mm = stub_module("comfy.model_management", soft_empty_cache=lambda: None,
                     unload_all_models=lambda: None)
    sys.modules["comfy"].model_management = mm
    stub_module("comfy_api.input_impl", VideoFromFile=lambda p: ("VIDEO", p))
    fp = stub_module("folder_paths")
    fp.get_output_directory = lambda: outdir
    fp.get_input_directory = lambda: outdir
    fp.get_temp_directory = lambda: os.path.join(outdir, "_temp")

    def save_path(prefix, out):
        folder = os.path.join(out, os.path.dirname(prefix))
        os.makedirs(folder, exist_ok=True)
        return folder, os.path.basename(prefix), 1, "", prefix
    fp.get_save_image_path = save_path
    return fp


# ===========================================================================
# nodes.py: the switch, the Trim input and the Save Latent record
# ===========================================================================

def nodes_part(outdir):
    install_common(outdir)
    stub_module("comfy.utils")
    stub_module("node_helpers")
    torch = stub_module("torch")
    torch.nn = types.SimpleNamespace(functional=types.SimpleNamespace(
        pad=lambda w, p: T(np.pad(w.a, [(0, 0)] * (w.ndim - 1) + [p]))))
    saved = {}

    def st_save(tensors, path, metadata=None):
        # Save Latent writes a .tmp file and moves it into place
        saved[path[:-4] if path.endswith(".tmp") else path] = dict(
            metadata or {})
        open(path, "wb").close()
    stub_module("safetensors")
    stub_module("safetensors.torch", load_file=lambda p: {},
                save_file=st_save)
    pkg = types.ModuleType("h3gd_pkg")
    pkg.__path__ = [_PKG_DIR]
    sys.modules["h3gd_pkg"] = pkg
    stub_module("h3gd_pkg.layout_contract", ensure=lambda *a: None,
                is_checked=lambda: True)
    stub_module("h3gd_pkg.level_match", level_match=lambda a, b, top=1.0: (
        a, (1.0, 1.0, 1.0)))
    import h3gd_pkg.nodes as nodes

    # the switch, and the frame count its output carries
    assert nodes._drop_frames(False) == 0 and nodes._drop_frames(True) == 17
    assert nodes._drop_frames(None) == 0 and nodes._drop_frames(17) == 17
    assert nodes._drop_frames(0) == 0
    for bad in (5, 34):
        try:
            nodes._drop_frames(bad)
        except ValueError as e:
            assert "geiru_drop output" in str(e), str(e)
        else:
            raise AssertionError("a %d frame drop was accepted" % bad)
    spec = nodes.MiniMaxH3MotionContext.INPUT_TYPES()["required"]
    assert spec["geiru_drop"][0] == "BOOLEAN"
    assert spec["geiru_drop"][1]["default"] is False
    assert nodes.MiniMaxH3MotionContext.RETURN_NAMES[-1] == "geiru_drop"

    # the first clip has nothing to hold, but still hands the setting on
    mc = nodes.MiniMaxH3MotionContext()
    for on, want in ((True, 17), (False, 0)):
        out = mc.apply("cond", "vae", "lat", "22", geiru_drop=on)
        assert out == ("cond", 0, "lat", want), out
    print("motion context: one on/off switch, handed on as 17 or 0, the "
          "first clip included")

    # Trim takes it by wire only, never as its own widget
    trim_in = nodes.MiniMaxH3MotionContextTrim.INPUT_TYPES()["optional"]
    assert trim_in["geiru_drop"][0] == "INT"
    assert trim_in["geiru_drop"][1].get("forceInput") is True
    trim = nodes.MiniMaxH3MotionContextTrim()
    images = T(np.arange(124, dtype=np.float32).reshape(124, 1, 1, 1))
    sr = 32000
    wave = T(np.zeros((1, 2, int(round(124 / 24.0 * sr))), np.float32))
    audio = {"waveform": wave, "sample_rate": sr}
    out_i, out_a = trim.trim(images, 22, audio, level_first_frame=False,
                             geiru_drop=17)
    assert out_i.shape[0] == 124 - 22 - 17, out_i.shape
    assert float(out_i.a[0, 0, 0, 0]) == 22.0
    assert float(out_i.a[-1, 0, 0, 0]) == 124 - 17 - 1
    assert out_a["waveform"].shape[-1] == int(round(85 / 24.0 * sr))
    out_i, _ = trim.trim(images, 22, audio, level_first_frame=False)
    assert out_i.shape[0] == 102, "unwired: nothing dropped"
    out_i, _ = trim.trim(images, 22, audio, level_first_frame=False,
                         geiru_drop=0)
    assert out_i.shape[0] == 102, "wired, switched off: nothing dropped"
    # the last clip keeps its ending; the head still comes off
    out_i, out_a = trim.trim(images, 22, audio, level_first_frame=False,
                             geiru_drop=17, last_clip=True)
    assert out_i.shape[0] == 102 and float(out_i.a[0, 0, 0, 0]) == 22.0
    assert float(out_i.a[-1, 0, 0, 0]) == 123.0
    assert out_a["waveform"].shape[-1] == int(round(102 / 24.0 * sr))
    out_i, _ = trim.trim(images, 22, audio, level_first_frame=False,
                         geiru_drop=0, last_clip=True)
    assert out_i.shape[0] == 102, "last_clip changes nothing without a drop"
    assert trim_in["last_clip"][0] == "BOOLEAN" and \
        trim_in["last_clip"][1]["default"] is False
    assert list(trim_in)[-1] == "last_clip", "added last, so saved " \
        "workflows keep their values"
    print("trim: wired 17 cuts the last 17 frames and their sound; 0 or "
          "unwired cuts nothing; last_clip keeps the ending and still cuts "
          "the head")

    # Save Latent records it, so the upscale can read it back
    sl = nodes.MiniMaxH3MotionContextSaveLatent()
    lat = {"samples": [T(np.zeros((1, 24, 37, 2, 2))),
                       T(np.zeros((1, 32, 2, 207)))]}
    path = sl.save(lat, "h3_context/clip", 2, pin_frames=22, prompt="p",
                   geiru_drop=17)["result"][0]
    assert saved[path]["geiru_drop"] == "17", saved[path]
    assert saved[path]["pin_frames"] == "22"
    path = sl.save(lat, "h3_context/clip", 3, geiru_drop=0)["result"][0]
    assert saved[path]["geiru_drop"] == "0", saved[path]
    path = sl.save(lat, "h3_context/clip", 4)["result"][0]
    assert "geiru_drop" not in saved[path], "unwired: nothing recorded"
    print("save latent: records 17 or 0 when wired, nothing when not")


# ===========================================================================
# upscale_plan.py: reading the chain's record
# ===========================================================================

def make_chain(outdir, drops, name="h3_context", steps=37, pin=22):
    """Clips 1..n, each recording the drop given for it (None: not
    recorded), as Save Latent writes them. Clip 1 records pin 0."""
    folder = os.path.join(outdir, name)
    os.makedirs(folder, exist_ok=True)
    for i, drop in enumerate(drops, start=1):
        meta = {"pin_frames": 0 if i == 1 else pin}
        if drop is not None:
            meta["geiru_drop"] = drop
        a_steps = int(round(pixel_frames(steps) * 5 / 3.0))
        save(os.path.join(folder, "clip_%05d.safetensors" % i), {
            "video": T(np.full((1, 24, steps, 4, 6), i, np.float32)),
            "audio": T(np.full((1, 32, 2, a_steps), i, np.float32))}, meta)
    return folder


def plan_part(outdir):
    sys.path.insert(0, _PKG_DIR)
    import upscale_plan as plan
    cases = (
        ([17, 17, 17], (17, None)),
        ([0, 0, 0], (0, None)),
        ([None, None, None], (None, None)),
        ([None, 17, None], (17, None)),
        ([0, 17, 17], (17, None)),       # clip 1 has no join: not read
        ([17, 0, 17], (None, "mixes")),
        ([17, 34, 34], (None, "only be off or 17")),
        ([17], (17, None)),              # one clip: its own switch
        ([0], (0, None)),
        ([None], (None, None)),
        ([34], (None, "only be off or 17")),
    )
    for k, (drops, want) in enumerate(cases):
        folder = make_chain(outdir, drops, name="plan_%d" % k)
        _, found = plan.chain_kind(folder)
        got = plan.chain_drop(found, plan.chain_length(found))
        if want[1] is None:
            assert got == want, (drops, got)
        else:
            assert got[0] is None and want[1] in got[1], (drops, got)
    assert "geiru_drop" in plan.CARRIED_LABELS
    print("plan: a one-clip chain reads its own switch; longer chains "
          "read the drop from clip 2 on; clips "
          "without it are skipped; mixed or odd values are refused")
    sys.path.remove(_PKG_DIR)


# ===========================================================================
# upscale_pass.py: the chain's record wins over the setting
# ===========================================================================

def upscale_part(outdir):
    fp = install_common(outdir)
    pkg = types.ModuleType("h3gu_pkg")
    pkg.__path__ = [_PKG_DIR]
    sys.modules["h3gu_pkg"] = pkg

    def under_root(root, path, default=""):
        root = os.path.realpath(root)
        p = (path or "").strip() or default
        if not p:
            return None
        p = os.path.realpath(os.path.join(root, p))
        return p if p == root or p.startswith(root + os.sep) else None

    def stub(name, **attrs):
        return stub_module("h3gu_pkg." + name, **attrs)

    stub("nodes", _st_load=load, _write_safetensors=save,
         _under_output=lambda p: under_root(fp.get_output_directory(), p,
                                            "h3_context"),
         _under_root=under_root)
    stub("refine_blend", steps_for_frames=steps_for_frames)
    stub("sigma_tools", start_noise_sigmas=lambda *a: T(np.array([0.6, 0.])))

    def frame_path(folder, i):
        return os.path.join(folder, "%08d.png" % i)

    def decode_video(vae, video, folder, trim, lead=None):
        total = pixel_frames(int(video.shape[2]))
        for i in range(total):
            open(frame_path(folder, i), "wb").close()
        return total

    def decode_audio(audio_vae, audio, trim, frames):
        return T(np.zeros((2, int(round(frames / 24.0 * 32000))),
                          np.float32)), 32000

    def write_mp4(paths, wave, rate, path, codec, *a, **k):
        if callable(paths):
            paths = paths()
        n = sum(1 for _ in paths)
        CALLS.append(("mp4", os.path.basename(path), n, k.get("keyframes")))
        with open(path, "wb") as f:
            f.write(b"v" * n)
        return n

    def refine_tiled(model, cond, sampler, sigmas, video, audio, seed,
                     index, start, steps, *a, **k):
        held = k.get("held")
        CALLS.append(("refine", index, start,
                      None if held is None else float(held.a.flat[0])))
        return T(video.a + 0.0)

    class CopyRefused(ValueError):
        pass

    stub("video_out", PREVIEW_SUBDIR="p", gpu_encoders=lambda: [],
         CopyRefused=CopyRefused, gpu_for=lambda c: None,
         join_copies=lambda *a, **k: (_ for _ in ()).throw(CopyRefused("x")),
         make_preview=lambda *a: None, preview_name=lambda s: "p",
         grab_frame=lambda *a: b"")
    stub("disk_upscale", upscale_list=lambda: ["u"],
         upscale_video=lambda v, n, s: T(v.a.repeat(2, 3).repeat(2, 4)),
         _decode_video_to_disk=decode_video, _decode_audio=decode_audio,
         _frame_path=frame_path,
         _saved_frames=lambda f, t: sum(
             1 for i in range(t) if os.path.isfile(frame_path(f, i))),
         write_mp4=write_mp4)
    stub("chain_upscale", refine_tiled=refine_tiled, TOKEN_CEILING=74898)
    stub("upscale_join_blend", blend_head=lambda c, p, o, cv: (c, [0.5]))
    import h3gu_pkg.upscale_pass as up
    up._build_sampler = lambda name: "sampler"
    up._model_id = lambda m: "m"
    up.make_thumbs = lambda *a, **k: None

    spec = up.MiniMaxH3ChainUpscale.INPUT_TYPES()["required"]
    assert spec["start_noise"][1]["default"] == 63.0
    assert spec["upscale_steps"][1]["default"] == 4
    print("upscale defaults: 63% noise, 4 steps")

    base = dict(vae="vae", chain_folder="h3_context", output_folder="",
                pin_length="22", upscale_model="u", scale="2x",
                custom_scale=2.0, refine=True, make_video=True,
                sound="chain audio", codec="H.264", crf=14,
                encoder_speed="slow", audio_kbps="320", keep_frames=True,
                gpu_encode=False, make_movie=False, run_upscale=True, token_budget=70000,
                tile_overlap=64, min_tile_size=256, blend_curve="smooth",
                model="m", conditioning=[["c", {}]], audio_vae="avae",
                unique_id="7")
    panel = {"codec": "H.264", "crf": 14, "encoder_speed": "slow",
             "audio_kbps": "320", "gpu_encode": False,
             "sound": "chain audio"}

    def run(index, **kw):
        args = dict(base, clip_index=index)
        args.update(kw)
        return up.MiniMaxH3ChainUpscale().run(**args)

    # a chain that records drop 17: the setting left at off does not matter
    make_chain(outdir, [17, 17, 17])
    st = up.chain_status("h3_context", dict(panel, geiru_drop_last="off"))
    assert st["geiru_drop"] == 17 and st["pin_error"] is None, st
    CALLS.clear()
    for i in (1, 2, 3):
        run(i, geiru_drop_last="off")
    refines = [c for c in CALLS if c[0] == "refine"]
    # 37 steps, 7 overlap, 5 dropped: each clip starts 25 steps on
    assert [c[2] for c in refines] == [0, 25, 50], refines
    mp4s = [c for c in CALLS if c[0] == "mp4"]
    assert [c[3] for c in mp4s] == [[124 - 22 - 17]] * 3, mp4s
    st = up.chain_status("h3_context", dict(panel, geiru_drop_last="off"))
    assert st["done"] == [1, 2, 3], st["states"]
    st = up.chain_status("h3_context", dict(panel, geiru_drop_last="17"))
    assert st["done"] == [1, 2, 3], "the setting no longer matters"
    up.MiniMaxH3ChainUpscale().run(**dict(base, clip_index=1,
                                          make_movie=True))
    movie = [c for c in CALLS
             if c[0] == "mp4" and c[1].endswith("_upscaled.mp4")]
    assert movie and movie[-1][2] == 85 + 85 + 124, movie
    print("recorded 17: used with the setting off, clips start 25 steps "
          "apart, movie of %d frames, every clip done" % movie[-1][2])

    # a chain that records 0 beats a setting of 17
    make_chain(outdir, [0, 0], name="plain")
    st = up.chain_status("plain", dict(panel, geiru_drop_last="17"))
    assert st["geiru_drop"] == 0, st
    CALLS.clear()
    run(1, chain_folder="plain", geiru_drop_last="17")
    run(2, chain_folder="plain", geiru_drop_last="17")
    refines = [c for c in CALLS if c[0] == "refine"]
    assert [c[2] for c in refines] == [0, 30], refines
    print("recorded 0: a Geiru drop setting of 17 is ignored")

    # nothing recorded: the setting is the fallback
    make_chain(outdir, [None, None], name="geiru_context")
    st = up.chain_status("geiru_context", dict(panel, geiru_drop_last="17"))
    assert st["geiru_drop"] is None, st
    CALLS.clear()
    run(1, chain_folder="geiru_context", geiru_drop_last="17")
    run(2, chain_folder="geiru_context", geiru_drop_last="17")
    refines = [c for c in CALLS if c[0] == "refine"]
    assert [c[2] for c in refines] == [0, 25], refines
    print("nothing recorded: the Geiru drop setting decides")

    # one clip so far, as while following Save Latent: clip 1's own record
    # places its movie cut where clip 2 will need it, whatever the setting
    make_chain(outdir, [17], name="first_only")
    st = up.chain_status("first_only", dict(panel, geiru_drop_last="off"))
    assert st["geiru_drop"] == 17 and st["pin_error"] is None, st
    run(1, chain_folder="first_only", geiru_drop_last="off")
    m = up.plan.read_json(os.path.join(
        outdir, "h3_chain_upscale", "first_only", "clip_00001",
        "manifest.json"))
    assert m["cut_at"] == 124 - 22 - 17 and \
        m["mp4_key"].get("geiru_drop_last") == 17, m
    print("one clip so far: clip 1's own Geiru drop places its cut, the "
          "setting is not used")

    # mixed: refused, and the panel is told
    make_chain(outdir, [17, 17, 0], name="mixed")
    st = up.chain_status("mixed", panel)
    assert "mixes Geiru drop" in st["pin_error"], st
    assert "clip 2 made with it on, clip 3 with it off" in st["pin_error"] \
        and "Remake clip 3 with it on" in st["pin_error"], st["pin_error"]
    try:
        run(1, chain_folder="mixed")
    except ValueError as e:
        assert "mixes Geiru drop" in str(e)
    else:
        raise AssertionError("a mixed chain was upscaled")
    print("mixed drops: refused, naming the clip to remake, and shown as "
          "Can't upscale")

    # an upscale carries the record into its own latents for a second pass
    labels = up.plan.latent_labels(os.path.join(
        outdir, "h3_chain_upscale", "h3_context", "clip_00002",
        "latent.safetensors"))
    assert labels.get("geiru_drop") == "17", labels
    print("second pass: the upscale's latents carry the drop")


def main():
    nodes_part(tempfile.mkdtemp())
    plan_part(tempfile.mkdtemp())
    upscale_part(tempfile.mkdtemp())
    print("geiru drop test passed")


if __name__ == "__main__":
    main()
