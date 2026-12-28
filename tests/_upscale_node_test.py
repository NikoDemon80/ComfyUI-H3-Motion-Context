"""Drive H3 Chain Upscale end to end with numpy fakes.

The heavy steps (upscale, refine, decode, encode) are replaced with small
fakes that record what they were asked to do, so this checks the node's
own logic: which clips run, what is reused, when the head is faded, when
the chain is joined, and how long the movie and its sound come out.

Numpy only, no ComfyUI or torch.

    python tests/_upscale_node_test.py
"""

import json
import os
import shutil
import struct
import logging
import sys
import tempfile
import types
from unittest.mock import patch

import numpy as np

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_PKG_DIR = os.path.dirname(_TESTS_DIR)
FRAME_PER_TOKEN = (1, 4, 4, 4, 4)
RATE = 32000
CALLS = []
COPIES = []
SIGMAS = []
FPS_SEEN = []
SMOOTHED = []
LABELS = []
SHARPENED = []

try:
    from PIL import Image as PIL_IMAGE
except ImportError:  # thumbnails are then only checked for not crashing
    PIL_IMAGE = None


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

    def flatten(self):
        return T(self.a.reshape(-1))

    def tolist(self):
        return self.a.tolist()

    def float(self):
        return self


def save(path, tensors, metadata=None):
    """Write a real safetensors file (float32), so header reads are tested."""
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


def install(outdir):
    for name in ("comfy", "comfy_api"):
        sys.modules[name] = types.ModuleType(name)
    mm = types.ModuleType("comfy.model_management")
    mm.soft_empty_cache = lambda: None
    mm.unload_all_models = lambda: None
    sys.modules["comfy.model_management"] = mm
    sys.modules["comfy"].model_management = mm
    impl = types.ModuleType("comfy_api.input_impl")
    impl.VideoFromFile = lambda p: ("VIDEO", p)
    sys.modules["comfy_api.input_impl"] = impl
    lf = types.ModuleType("comfy.latent_formats")

    class MiniMaxH3Video:
        latent_rgb_factors = [[0.5, 0.2, -0.1]] * 24
        latent_rgb_factors_bias = [0.0, 0.0, 0.0]
    lf.MiniMaxH3Video = MiniMaxH3Video
    sys.modules["comfy.latent_formats"] = lf
    fp = types.ModuleType("folder_paths")
    fp.get_output_directory = lambda: outdir
    fp.get_temp_directory = lambda: os.path.join(outdir, "_temp")
    sys.modules["folder_paths"] = fp

    pkg = types.ModuleType("h3up_pkg")
    pkg.__path__ = [_PKG_DIR]
    sys.modules["h3up_pkg"] = pkg

    def stub(name, **attrs):
        m = types.ModuleType("h3up_pkg." + name)
        m.__dict__.update(attrs)
        sys.modules["h3up_pkg." + name] = m

    def under_root(root, path, default=""):
        root = os.path.realpath(root)
        p = (path or "").strip() or default
        if not p:
            return None
        p = os.path.realpath(os.path.join(root, p))
        return p if p == root or p.startswith(root + os.sep) else None

    def under_output(path):
        # read the output folder each call, so tests that switch it work
        return under_root(fp.get_output_directory(), path, "h3_context")

    stub("nodes", _st_load=load, _write_safetensors=save,
         _under_output=under_output, _under_root=under_root)
    stub("frame_grid", steps_for_frames=steps_for_frames)

    # the refine's sampler and sigmas are built on the node from its own
    # settings: stand-ins that say which settings they came from
    samplers = types.ModuleType("comfy.samplers")

    class KSampler:
        SAMPLERS = ["euler", "dpmpp_2m"]
    samplers.KSampler = KSampler
    samplers.sampler_object = lambda name: "sampler:" + name
    sys.modules["comfy.samplers"] = samplers
    sys.modules["comfy"].samplers = samplers

    def start_noise_sigmas(model, start_noise, steps, prefix):
        SIGMAS.append((float(start_noise), int(steps)))
        return T(np.linspace(start_noise / 100.0, 0.0, int(steps) + 1))
    stub("sigma_tools", start_noise_sigmas=start_noise_sigmas)

    def upscale_video(video, name, scale):
        CALLS.append(("upscale", scale))
        return T(video.a.repeat(2, axis=3).repeat(2, axis=4))

    def refine_tiled(model, cond, sampler, sigmas, video, audio, seed,
                     index, start, steps, *a, **k):
        kfs = cond[0][1].get("minimax_keyframes") or []
        held = k.get("held")
        CALLS.append(("refine", index, seed, steps, start,
                      [kf["resolved_frame_index"] for kf in kfs],
                      None if held is None else
                      (tuple(held.shape), float(held.a.flat[0])),
                      cond[0][0]))
        out = video.a + 0.0
        if held is not None:
            out[:, :, :held.shape[2]] = held.a
        return T(out)

    def blend_head(c_vid, p_vid, overlap, curve):
        CALLS.append(("blend", overlap))
        assert p_vid.shape[3:] == c_vid.shape[3:]
        return T(c_vid.a), [0.5]

    def frame_path(folder, i):
        return os.path.join(folder, "%08d.png" % i)

    def saved_frames(folder, total):
        n = 0
        while n < total and os.path.isfile(frame_path(folder, n)):
            n += 1
        return n

    def decode_video(vae, video, folder, trim, lead=None):
        total = pixel_frames(int(video.shape[2]))
        start = saved_frames(folder, total)
        thumb = os.sep + "thumbs" + os.sep in folder
        CALLS.append(("thumb" if thumb else "decode", start, total,
                      None if lead is None else (
                          tuple(lead.shape), float(lead.a.flat[0]))))
        for i in range(start, total):
            if thumb and PIL_IMAGE is not None:
                # a real picture, so the thumbnail can be made from it
                PIL_IMAGE.new("RGB", (int(video.shape[4]) * 16,
                                      int(video.shape[3]) * 16)).save(
                    frame_path(folder, i), format="PNG")
            else:
                open(frame_path(folder, i), "wb").close()
        return total

    def decode_audio(audio_vae, audio, trim, frames):
        n = int(round(frames / 24.0 * RATE))
        return T(np.full((2, n), float(audio.a.flat[0]), np.float32)), RATE

    def write_mp4(frame_paths, wave, rate, path, codec, *a, **k):
        if callable(frame_paths):
            frame_paths = frame_paths()
        count = 0
        for p in frame_paths:
            if isinstance(p, str):
                assert os.path.isfile(p), "frame missing when encoded: " + p
            count += 1
        CALLS.append(("mp4", os.path.basename(path), count,
                      None if wave is None else wave.shape, codec))
        FPS_SEEN.append((os.path.basename(path), k.get("fps", 24),
                         list(k.get("keyframes") or [])))
        if k.get("info") is not None:
            k["info"]["encoder"] = codec
        with open(path, "wb") as f:
            f.write(b"v" * count)
        return count

    def make_preview(src, dst, gpu=False):
        CALLS.append(("preview", os.path.basename(src)))
        if not os.path.isfile(dst):
            shutil.copyfile(src, dst)
        return dst

    class CopyRefused(ValueError):
        pass

    def join_copies(parts, wave, rate, path, *a, **k):
        # the fake clip videos hold one byte per frame
        count = 0
        for clip, first, end in parts:
            assert os.path.isfile(clip), "clip video missing: " + clip
            have = os.path.getsize(clip)
            count += (have if end is None else end) - first
        COPIES.append([(os.path.basename(c), f, e) for c, f, e in parts])
        FPS_SEEN.append((os.path.basename(path), k.get("fps", 24), "copy"))
        CALLS.append(("mp4", os.path.basename(path), count,
                      None if wave is None else wave.shape, "copy"))
        with open(path, "wb") as f:
            f.write(b"v" * count)
        return count

    stub("video_out", PREVIEW_SUBDIR="h3_preview", gpu_encoders=lambda: [],
         CopyRefused=CopyRefused, join_copies=join_copies,
         gpu_for=lambda c: {"libx264": "h264_nvenc"}.get(c),
         make_preview=make_preview,
         preview_name=lambda src: "preview_%s_%d.mp4" % (
             os.path.basename(src).replace(".", "_"),
             os.stat(src).st_mtime_ns),
         grab_frame=lambda path, i: b"PNG:%s:%d" % (
             os.path.basename(path).encode(), i))

    stub("disk_upscale", upscale_video=upscale_video, upscale_list=lambda: ["u"],
         _decode_video_to_disk=decode_video, _decode_audio=decode_audio,
         _frame_path=frame_path, _saved_frames=saved_frames,
         write_mp4=write_mp4)
    stub("chain_upscale", refine_tiled=refine_tiled, TOKEN_CEILING=74898)

    def smoothed(frames, name, label="clip"):
        # each frame, then a made-up one after it; the last shown twice
        SMOOTHED.append(name)
        LABELS.append(label)
        last = None
        for p in frames:
            if last is not None:
                yield ("between", last, p)
            yield p
            last = p
        if last is not None:
            yield ("again", last)

    def check_model(name):
        if name.startswith("missing"):
            raise ValueError("h3_motion_context: 48 fps: no frame "
                             "interpolation model %r." % name)

    def multiplier(rate):
        if str(rate) not in ("24", "48"):
            raise ValueError("frame rate must be 24 or 48")
        return 2 if str(rate) == "48" else 1
    stub("frame_smooth", RATES=("24", "48"),
         DEFAULT_MODEL="rife_v4.26_heavy.safetensors",
         model_list=lambda: ["rife_v4.26_heavy.safetensors"],
         check_model=check_model, multiplier=multiplier, smoothed=smoothed)
    stub("upscale_join_blend", blend_head=blend_head)

    def sharp_label(amount):
        try:
            a = min(1.0, max(0.0, float(amount)))
        except (TypeError, ValueError):
            return ""
        return "%.2f" % a if a > 0 else ""

    def sharpened(frames, amount):
        # the fake frames are empty files: record the amount, pass them on
        SHARPENED.append(sharp_label(amount))
        return frames
    stub("sharpen", AMOUNT_MIN=0.0, AMOUNT_MAX=1.0, label=sharp_label,
         sharpened=sharpened)
    import h3up_pkg.upscale_pass as up
    return up


def make_chain(outdir, clips, steps=37, pins=None, name="h3_context",
               prompts=None):
    """Clips 1..n. steps is one length for all, or a list, one per clip.
    pins and prompts, when given, are what each clip's file records, one
    per clip, as Save Latent writes them (None: not recorded).
    """
    folder = os.path.join(outdir, name)
    os.makedirs(folder, exist_ok=True)
    lengths = steps if isinstance(steps, list) else [steps] * clips
    for i, s in enumerate(lengths[:clips], start=1):
        a_steps = int(round(pixel_frames(s) * 5 / 3.0))
        meta = {}
        if pins is not None and pins[i - 1] is not None:
            meta["pin_frames"] = pins[i - 1]
        if prompts is not None and prompts[i - 1] is not None:
            meta["prompt"] = prompts[i - 1]
        save(os.path.join(folder, "clip_%05d.safetensors" % i), {
            "video": T(np.full((1, 24, s, 4, 6), i, np.float32)),
            "audio": T(np.full((1, 32, 2, a_steps), i, np.float32))}, meta)
    return pixel_frames(lengths[0])


class FakeInner:
    def __init__(self, weights):
        self.weights = weights

    def state_dict(self):
        return dict(self.weights)


class FakeModel:
    def __init__(self, weights, patches=None):
        self.model = FakeInner(weights)
        self.patches = patches or {}


def model_ids(up):
    w = {"diffusion_model.a": np.arange(10, dtype=np.float32),
         "diffusion_model.b": np.ones(10, np.float32)}
    base = up._model_id(FakeModel(w))
    assert base == up._model_id(FakeModel(dict(w))), "must be stable"
    other = dict(w, **{"diffusion_model.b": np.zeros(10, np.float32)})
    assert up._model_id(FakeModel(other)) != base, "different weights"
    lora = {"diffusion_model.a": [(1.0, (np.ones(4, np.float32),), 1.0,
                                   None, None)]}
    with_lora = up._model_id(FakeModel(w, lora))
    assert with_lora != base, "a LoRA must count"
    # loading writes the LoRA into the weight it patches; that must not
    # make the model look different
    loaded = dict(w, **{"diffusion_model.a": np.zeros(10, np.float32)})
    assert up._model_id(FakeModel(loaded, lora)) == with_lora
    stronger = {"diffusion_model.a": [(0.5, (np.ones(4, np.float32),), 1.0,
                                       None, None)]}
    assert up._model_id(FakeModel(w, stronger)) != with_lora, "strength"
    print("model id: weights and LoRAs count, a loaded LoRA does not move it")


def kinds(name):
    return [c for c in CALLS if c[0] == name]


def vram_checks():
    """Dynamic VRAM models give up only the graphics card and keep their RAM
    copy; every other model is unloaded fully, as before; a ComfyUI without
    the functions behaves exactly as before."""
    import h3up_pkg.vram as vram
    mm = sys.modules["comfy.model_management"]
    saved = dict(mm.__dict__)
    calls = []

    class Model:
        def __init__(self, dynamic, base=None):
            self.dynamic, self.base, self.offload_device = dynamic, base or self, "cpu"
            self.vram_freed = False

        def is_dynamic(self):
            return self.dynamic

        def partially_unload(self, device, amount):
            assert device == "cpu" and amount >= 1e30
            self.vram_freed = True

        def is_clone(self, other):
            return getattr(other, "base", None) is self.base

    class Loaded:
        def __init__(self, model):
            self.model = model

        def is_dead(self):
            return False

    try:
        dyn, plain = Model(True), Model(False)
        mm.current_loaded_models = [Loaded(dyn), Loaded(plain)]
        mm.get_torch_device = lambda: "cuda"
        mm.free_memory = lambda need, dev, keep_loaded=(): calls.append(("free", need, dev, [l.model for l in keep_loaded]))
        mm.unload_all_models = lambda: calls.append(("all",))
        mm.unload_model_and_clones = lambda m, unload_additional_models=True: calls.append(("clones", m, unload_additional_models))
        mm.soft_empty_cache = lambda: calls.append(("empty",))
        vram.free_vram_keep_ram()
        assert dyn.vram_freed and not plain.vram_freed, "Dynamic VRAM model did not give up only VRAM"
        assert calls[0][0] == "free" and calls[0][1] >= 1e30 and calls[0][3] == [dyn], calls
        print("VRAM: Dynamic VRAM model keeps its RAM copy, the rest unload fully")

        del calls[:]
        del mm.current_loaded_models
        vram.free_vram_keep_ram()
        assert calls[:2] == [("all",), ("empty",)], calls
        print("VRAM: a ComfyUI without Dynamic VRAM unloads everything, as before")

        del calls[:]
        mm.reset_cast_buffers = lambda: calls.append(("reset",))
        mm.free_pins = lambda size, evict_active=False: calls.append(("pins", size, evict_active))
        vram.free_all("test")
        assert [c[0] for c in calls] == ["all", "reset", "pins", "empty"], calls
        assert calls[2][1] >= 1e30 and calls[2][2] is True, calls
        print("VRAM: free_all unloads every model, resets cast buffers, frees pinned RAM")

        del calls[:]
        del mm.reset_cast_buffers, mm.free_pins
        vram.free_all()
        assert [c[0] for c in calls] == ["all", "empty"], calls
        def boom(*a, **k):
            raise RuntimeError("x")
        mm.reset_cast_buffers = boom
        mm.free_pins = boom
        vram.free_all()
        print("VRAM: free_all works without those functions, and when they fail")

        # how much Dynamic VRAM still holds, read only
        import types as _t
        assert vram.aimdo_text() == "", vram.aimdo_text()
        aimdo = _t.ModuleType("comfy_aimdo")
        ctl = _t.ModuleType("comfy_aimdo.control")
        ctl.lib = object()
        ctl.devctxs = [1]
        ctl.get_total_vram_usage = lambda: int(0.1 * vram.GB)
        aimdo.control = ctl
        saved_mods = {k: sys.modules.get(k) for k in ("comfy_aimdo", "comfy_aimdo.control")}
        sys.modules.update({"comfy_aimdo": aimdo, "comfy_aimdo.control": ctl})
        try:
            text = vram.aimdo_text()
        finally:
            for k, v in saved_mods.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v
        assert text == "Dynamic VRAM still holds 0.1 GB", text
        print("VRAM: the clean-up line says how much Dynamic VRAM still holds")

        # the compiler memory graph: let go as ComfyUI does between nodes
        import threading as _th
        mp = _t.ModuleType("comfy.model_prefetch")
        cleaned = []

        class Graph:
            physical_bytes = int(4.6 * vram.GB)
        mp.MALLOC_GRAPHS = {_th.get_ident(): Graph()}

        def cleanup():
            cleaned.append(1)
            mp.MALLOC_GRAPHS.pop(_th.get_ident(), None)
        mp.cleanup_prefetch_queues = cleanup
        sys.modules["comfy.model_prefetch"] = mp
        sys.modules["comfy"].model_prefetch = mp
        try:
            del calls[:]
            mm.synchronize = lambda: calls.append(("sync",))
            text = vram._release_compiler_graph(mm)
            assert text == "compiler memory graph released (4.6 GB)", text
            assert cleaned == [1] and ("sync",) in calls, (cleaned, calls)
            assert vram._release_compiler_graph(mm) is None
            del calls[:]
            vram.free_all("test")
            assert len(cleaned) == 3, cleaned
            # the 24 and 32 GB path (RAM copies kept) lets it go too
            mp.MALLOC_GRAPHS[_th.get_ident()] = Graph()
            real_keep = vram.free_vram_keep_ram
            vram.free_vram_keep_ram = lambda: None
            try:
                vram.set_memory_class("24")
                vram.clear_for("test")
            finally:
                vram.free_vram_keep_ram = real_keep
                vram.set_memory_class(None)
            assert len(cleaned) == 4 and not mp.MALLOC_GRAPHS, cleaned
        finally:
            del sys.modules["comfy.model_prefetch"]
            del sys.modules["comfy"].model_prefetch
            del mm.synchronize
        print("VRAM: the clean-up lets go of the compiler's memory graph, as ComfyUI does between nodes")


        # a finished copy: 24 and 32 hand its RAM to the copy Nexus keeps
        class Weights:
            pass

        class Copy(Model):
            load_device = "cuda"

            def __init__(self, weights, dynamic=True):
                super().__init__(dynamic)
                self.model = weights

        def swap(models):
            calls.append(("load", models[0]))
            mm.current_loaded_models = [
                l for l in mm.current_loaded_models
                if l.model.model is not models[0].model] + [Loaded(models[0])]

        def loaded(dynamic=True):
            weights = Weights()
            weights.dynamic_pins = {"cuda": {"active": True}}
            home, copy = Copy(weights, dynamic), Copy(weights, dynamic)
            other = Copy(Weights())
            mm.current_loaded_models = [Loaded(other), Loaded(copy)]
            vram.set_home(home)
            del calls[:]
            return weights, home, copy, other

        full = lambda: [c[1] for c in calls if c[0] == "clones"]
        listed = lambda: [l.model for l in mm.current_loaded_models]
        mm.load_models_gpu = swap
        for value in ("24", "32"):
            weights, home, copy, other = loaded()
            assert vram.let_go(copy, value) and not full(), calls
            assert listed() == [other, home], "the kept copy is not on the list"
            assert copy.vram_freed and home.vram_freed and not other.vram_freed
            assert weights.dynamic_pins["cuda"]["active"] is False
        for value in ("8", "16"):
            weights, home, copy, other = loaded()
            assert not vram.let_go(copy, value) and full() == [copy], calls
        weights, home, copy, other = loaded(dynamic=False)
        assert not vram.let_go(copy, "32") and full() == [copy], calls
        weights, home, copy, other = loaded()
        vram.set_home(None)                 # Chain Upscale on its own
        assert not vram.let_go(copy, "32") and full() == [copy], calls
        weights, home, copy, other = loaded()
        vram.set_home(other)                # another model since
        assert not vram.let_go(copy, "32") and full() == [copy], calls
        weights, home, copy, other = loaded()
        mm.load_models_gpu = boom
        assert not vram.let_go(copy, "32") and full() == [copy, home], calls
        weights, home, copy, other = loaded()
        del home
        import gc as _gc
        _gc.collect()
        assert not vram.let_go(copy, "32") and full() == [copy], calls
        weights, home, copy, other = loaded()
        mm.load_models_gpu = swap
        vram.set_memory_class("32")         # as Nexus sets it for an upscale
        assert vram.let_go(copy), calls
        vram.set_memory_class(None)
        vram.set_home(None)
        assert not vram.let_go(None)
        del mm.load_models_gpu
        print("VRAM: on 24 and 32 GB a finished copy leaves the model in RAM; anything odd unloads it")

        # a model copy is unloaded fully while alive; stuck entries are named
        del calls[:]
        vram.unload_now(dyn)
        assert calls[0] == ("clones", dyn, False) and calls[-1] == ("empty",), calls
        vram.unload_now(None)

        class Inner:
            pass
        inner = Inner()

        class Dead:
            def is_dead(self):
                return True

            def real_model(self):
                return inner
        mm.current_loaded_models = [Dead(), Loaded(plain)]
        assert vram._orphans() == ["Inner"], vram._orphans()
        del calls[:]
        mm.reset_cast_buffers = lambda: None
        mm.free_pins = lambda size, evict_active=False: 0
        records = []
        handler = logging.Handler()
        handler.emit = lambda r: records.append(r.getMessage())
        vram._LOG.addHandler(handler)
        level = vram._LOG.level
        vram._LOG.setLevel(logging.INFO)
        try:
            vram.free_all("test")
        finally:
            vram._LOG.removeHandler(handler)
            vram._LOG.setLevel(level)
        assert any("1 stuck model entries (Inner)" in r for r in records), records
        print("VRAM: a copy unloads fully while alive; stuck entries show in the memory line")

        # the room for 48 fps: measured at each clean-up, estimated before
        import types
        G = vram.GB
        real = sys.modules.get("torch")
        card = {"free": 1.3 * G, "reserved": 0.2 * G}
        sys.modules["torch"] = types.SimpleNamespace(cuda=types.SimpleNamespace(
            is_available=lambda: True,
            mem_get_info=lambda: (card["free"], 8 * G),
            memory_reserved=lambda: card["reserved"]))
        try:
            vram._ROOM[0] = None
            got = vram.room()
            assert got == {"gb": 1.5, "measured": False, "total": 8.0}, got
            card["free"] = 6.7 * G
            vram._measure_room()
            card["free"] = 0.5 * G
            got = vram.room()
            assert got == {"gb": 6.9, "measured": True, "total": 8.0}, got
            # no graphics card, whatever the computer running this test has
            sys.modules["torch"].cuda.is_available = lambda: False
            assert vram.room() is None
        finally:
            vram._ROOM[0] = None
            if real is None:
                sys.modules.pop("torch", None)
            else:
                sys.modules["torch"] = real
        print("VRAM: the room for 48 fps is measured at each clean-up, estimated before")

        # memory class: read from the card, or set; 24 and 32 keep RAM
        import types
        G = vram.GB
        real = sys.modules.get("torch")
        sizes = {"gb": 8}
        props = types.SimpleNamespace(total_memory=0)

        def device_props(i):
            props.total_memory = sizes["gb"] * G
            return props
        fake2 = types.SimpleNamespace(cuda=types.SimpleNamespace(
            is_available=lambda: True, get_device_properties=device_props))
        sys.modules["torch"] = fake2
        try:
            got = []
            for gb in (8, 12, 16, 20, 24, 32, 48):
                sizes["gb"] = gb
                got.append(vram.detected_class())
            assert got == ["8", "16", "16", "24", "24", "32", "32"], got
            sizes["gb"] = 8
            vram.set_memory_class("32")
            assert vram.memory_class() == "32"
            used = []
            real_all, real_keep = vram.free_all, vram.free_vram_keep_ram
            vram.free_all = lambda why="": used.append("all")
            vram.free_vram_keep_ram = lambda: used.append("keep")
            try:
                vram.clear_for("x")
                vram.set_memory_class("auto")
                assert vram.memory_class() == "8"
                vram.clear_for("x")
            finally:
                vram.free_all, vram.free_vram_keep_ram = real_all, real_keep
            assert used == ["keep", "all"], used
            vram.set_memory_class(None)
        finally:
            if real is None:
                sys.modules.pop("torch", None)
            else:
                sys.modules["torch"] = real
        print("VRAM: memory class read from the card; 24 and 32 keep RAM, 8 and 16 clear it")
        assert "GB free" in vram.memory_text() or vram.memory_text() == "memory unknown"
    finally:
        for k in list(mm.__dict__):
            if k not in saved:
                delattr(mm, k)
        mm.__dict__.update(saved)


def main():
    outdir = tempfile.mkdtemp()
    up = install(outdir)
    node = up.MiniMaxH3ChainUpscale()
    frames = make_chain(outdir, 3)
    assert frames == 124

    base = dict(vae="vae", chain_folder="h3_context", output_folder="",
                pin_length="22",
                upscale_model="u", scale="2x", custom_scale=2.0, refine=True, make_video=True,
                sound="chain audio", codec="H.264", crf=14,
                encoder_speed="slow", audio_kbps="320",
                keep_frames=True, gpu_encode=False, make_movie=False, run_upscale=True,
                token_budget=70000,
                tile_overlap=64, min_tile_size=256, blend_curve="smooth",
                sampler_name="euler", start_noise=63.0, upscale_steps=4,
                model="m", conditioning=[["c", {}]], audio_vae="avae",
                unique_id="7")

    def key(**kw):
        # the Video settings as the panel sends them
        k = {"codec": "H.264", "crf": 14, "encoder_speed": "slow",
             "audio_kbps": "320", "gpu_encode": False,
             "sound": "chain audio"}
        k.update(kw)
        return k

    def run(index, **kw):
        args = dict(base, clip_index=index)
        args.update(kw)
        return node.run(**args)

    def movie(**kw):
        # the panel's Create movie button
        return run(1, make_movie=True, **kw)

    # whole chain, in order: clips never join by themselves
    for i in (1, 2, 3):
        out = run(i)
    assert not [c for c in kinds("mp4") if c[1].endswith("_upscaled.mp4")], \
        "upscaling the last clip must not make the movie"
    root = os.path.join(outdir, "h3_chain_upscale", "h3_context")
    st = up.chain_status("h3_context")
    assert st["movie_state"] == "none" and st["movie_ready"], st
    assert st["movie_reasons"] == [], st
    out = movie()
    mpath = os.path.join(root, "h3_context_upscaled.mp4")
    assert out["result"][0] == mpath, out["result"][0]
    assert [c[1] for c in kinds("refine")] == [1, 2, 3]
    seeds = {c[2] for c in kinds("refine")}
    assert len(seeds) == 1, "every clip must share the chain seed"
    assert all(c[3] == 7 for c in kinds("refine")), "22 frames is 7 steps"
    assert [c[4] for c in kinds("refine")] == [0, 30, 60], \
        "equal clips: each starts 37 - 7 steps after the last"
    assert not kinds("blend"), \
        "refined with the head held: nothing to fade or ease"
    # the previous clip's upscale of the overlap (its last 7 steps) is
    # held in the refine with a noise mask of 0: no keyframes added
    assert [c[5] for c in kinds("refine")] == [[], [], []], kinds("refine")
    assert [c[6] for c in kinds("refine")] == [
        None, ((1, 24, 7, 8, 12), 1.0), ((1, 24, 7, 8, 12), 2.0)], \
        "clip 2 held from clip 1's upscale, clip 3 from clip 2's"
    assert {c[7] for c in kinds("refine")} == {"c"}, "the prompt is kept"
    assert set(SIGMAS) == {(63.0, 4)}, \
        "the refine starts at the node's start noise, for its step count"
    # every clip after the first is decoded with the previous clip's 5
    # upscaled steps before the overlap (steps 25-29) as a lead-in
    assert [c[3] for c in kinds("decode")] == [
        None, ((1, 24, 5, 8, 12), 1.0), ((1, 24, 5, 8, 12), 2.0)], \
        kinds("decode")
    assert [c[2] for c in kinds("decode")] == [124, 124, 124], \
        "the lead-in frames are not kept"
    joined = [c for c in kinds("mp4") if c[1].endswith("_upscaled.mp4")]
    assert len(joined) == 1
    total = 102 + 102 + 124
    assert joined[0][2] == total, joined[0]
    assert joined[0][3] == (2, int(round(total / 24.0 * RATE))), joined[0]
    status = up.chain_status("h3_context")
    assert status["done"] == [1, 2, 3] and status["movie"], status
    assert status["movie_state"] == "current", status
    assert status["movie_changed"] == [], status
    assert all(s["state"] == "done" for s in status["states"]), status
    # a clip refined before joins were pinned shows as out of date
    mp2 = os.path.join(outdir, "h3_chain_upscale", "h3_context",
                       "clip_00002", "manifest.json")
    m2 = up.plan.read_json(mp2)
    old = dict(m2, settings={k: v for k, v in m2["settings"].items()
                             if k != "head"})
    up.plan.write_json(mp2, old)
    assert up.chain_status("h3_context")["states"][1] == {
        "clip": 2, "state": "stale", "why": "unpinned", "was": None, "protected": False}
    up.plan.write_json(mp2, m2)
    assert m2["settings"]["head"] == "masked-held" and \
        "head" not in up.plan.read_json(mp2.replace("00002", "00001"))[
            "settings"], "clip 1 has nothing to pin to"
    print("whole chain: 3 clips upscaled, 2 heads faded, one seed, movie "
          "of %d frames with sound to match" % total)

    # thumbnails: frame 0 of every clip, made once, at 96 px high
    thumbs = up.chain_status("h3_context")["thumbs"]
    assert sorted(thumbs) == ["1", "2", "3"], thumbs
    if PIL_IMAGE is not None:
        assert all(v.endswith(":s") for v in thumbs.values()), thumbs
        assert len(kinds("thumb")) == 3, "one per clip, on the first run"
        assert all(c[2] == 5 for c in kinds("thumb")), \
            "only the first two latent steps are decoded"
        with PIL_IMAGE.open(os.path.join(root, "thumbs",
                                         "clip_00002.jpg")) as im:
            assert im.size == (144, 96), im.size
        print("thumbnails: frame 0 of every clip, 96 px high")

    # what the player gets: the movie with its joins, and each clip's MP4
    vids = up.chain_status("h3_context")["videos"]
    assert vids["fps"] == 24
    assert vids["movie"]["filename"] == "h3_context_upscaled.mp4"
    assert vids["movie"]["subfolder"] == "h3_chain_upscale/h3_context"
    assert vids["movie"]["joins"] == [102, 204], vids["movie"]
    assert sorted(vids["clips"]) == ["1", "2", "3"]
    assert vids["clips"]["2"]["subfolder"] == \
        "h3_chain_upscale/h3_context/clip_00002", vids["clips"]["2"]
    print("player: movie joins at frames 102 and 204, every clip's MP4")

    # running the last clip again reuses everything
    CALLS.clear()
    run(3)
    movie()
    assert not kinds("upscale") and not kinds("mp4"), CALLS
    if PIL_IMAGE is not None:
        assert not kinds("thumb"), "thumbnails are made once"
    print("re-run: nothing redone, movie already up to date")

    # a clip decoded before the lead-in needs decoding again, not upscaling
    mp3 = os.path.join(outdir, "h3_chain_upscale", "h3_context",
                       "clip_00003", "manifest.json")
    m3 = up.plan.read_json(mp3)
    assert m3["decode"] == "lead-in", m3
    up.plan.write_json(mp3, {k: v for k, v in m3.items() if k != "decode"})
    st = up.chain_status("h3_context", key())
    assert st["states"][2] == {"clip": 3, "state": "encode", "why": "decode",
                               "was": None, "protected": False}, st["states"]
    CALLS.clear()
    run(3)
    assert not kinds("upscale") and not kinds("refine"), CALLS
    assert [(c[1], c[3][0]) for c in kinds("decode")] == [
        (0, (1, 24, 5, 8, 12))], "decoded again from the first frame"
    assert up.plan.read_json(mp3)["decode"] == "lead-in"
    movie()
    print("lead-in: clips after the first decode with the previous clip's "
          "steps in front; older clips are decoded again, not upscaled")

    # 2x typed as Custom is the same scale: nothing redone
    CALLS.clear()
    run(3, scale="Custom", custom_scale=2.0)
    assert not kinds("upscale"), CALLS
    try:
        run(3, scale="Custom", custom_scale=5.0)
    except ValueError as e:
        assert "custom_scale must be" in str(e), str(e)
    else:
        raise AssertionError("a 5x custom scale was accepted")
    print("custom scale: 2x typed in matches 2x picked; past 4x refused")

    # a new CRF re-encodes, but does not upscale again
    CALLS.clear()
    run(3, crf=10)
    assert up.chain_status("h3_context", key(crf=10))[
            "movie_state"] == "stale", "made with the old CRF"
    movie(crf=10)
    assert not kinds("upscale")
    assert [c[1] for c in kinds("mp4")] == ["clip_00003.mp4",
                                           "h3_context_upscaled.mp4"]
    print("CRF change: clip 3 and the movie re-encoded, no upscale")

    # deleting the movie: the clips and their upscales stay, and the next
    # Make movie joins them again
    rec_path = os.path.join(outdir, "h3_chain_upscale", "h3_context",
                            "chain.json")
    assert up.delete_movie("h3_context")
    st = up.chain_status("h3_context", key(crf=10))
    assert st["videos"]["movie"] is None and not st["movie"], st["videos"]
    assert sorted(st["videos"]["clips"]) == ["1", "2", "3"]
    assert "movie" not in up.plan.read_json(rec_path)
    assert not up.delete_movie("h3_context"), "nothing left to delete"
    CALLS.clear()
    movie(crf=10)
    assert not kinds("upscale") and up.chain_status(
        "h3_context", key(crf=10))["videos"]["movie"], CALLS
    print("delete movie: only the movie goes; Make movie joins it again")

    # redo clip 2: clip 3's head is now stale and the panel says so
    assert up.redo_clip("h3_context", 2)
    st = up.chain_status("h3_context")
    assert st["done"] == [1], st
    assert [s["state"] for s in st["states"]] == ["done", "new", "stale"]
    assert not st["movie_ready"] and st["movie_state"] == "stale", st
    assert st["movie_changed"] == [2], st["movie_changed"]
    assert st["movie_reasons"] == ["not upscaled yet: clip 2",
                                   "out of date, upscale again: clip 3"], st
    try:
        movie()
    except ValueError as e:
        assert "cannot be made yet" in str(e), str(e)
    else:
        raise AssertionError("made a movie from clips not ready")
    CALLS.clear()
    run(2, crf=10)
    st = up.chain_status("h3_context")
    assert st["done"] == [1, 2]
    assert st["states"][2] == {"clip": 3, "state": "stale",
                               "why": "previous", "was": None, "protected": False}, st
    run(3, crf=10)
    assert [c[1] for c in kinds("refine")] == [2, 3]
    assert up.chain_status("h3_context")["done"] == [1, 2, 3]
    print("redo clip 2: clip 3 marked stale, then redone with its head "
          "faded into the new clip 2")

    # a clip stopped partway shows as partial and resumes when run
    import shutil
    shutil.rmtree(os.path.join(root, "clip_00003", "frames"))
    m = up.plan.read_json(os.path.join(root, "clip_00003", "manifest.json"))
    m["mp4_done"] = False
    up.plan.write_json(os.path.join(root, "clip_00003", "manifest.json"), m)
    assert up.chain_status("h3_context")["states"][2] == {
        "clip": 3, "state": "partial", "why": None, "was": None, "protected": False}
    CALLS.clear()
    run(3, crf=10)
    assert not kinds("upscale"), "a stopped clip must resume, not restart"
    assert kinds("decode")[0][1] == 0
    print("resume: stopped clip shows as partial, only its decode and MP4 "
          "redone")

    # Redo throws a stopped clip away too, and reports when there was
    # nothing to throw away
    m = up.plan.read_json(os.path.join(root, "clip_00003", "manifest.json"))
    m["mp4_done"] = False
    up.plan.write_json(os.path.join(root, "clip_00003", "manifest.json"), m)
    assert up.redo_clip("h3_context", 3)
    assert not up.redo_clip("h3_context", 3)
    assert up.chain_status("h3_context")["states"][2]["state"] == "new"
    CALLS.clear()
    run(3, crf=10)
    assert [c[1] for c in kinds("refine")] == [3], "redo starts from scratch"
    print("redo: a stopped clip is thrown away and made from scratch")

    # frames deleted: the join decodes again rather than failing
    up.clear_frames("h3_context")
    CALLS.clear()
    run(3, crf=23)
    movie(crf=23)
    assert len(kinds("decode")) == 3, CALLS
    print("frames cleared: decoded again for the movie")

    # a lone clip 3 with clip 2 missing is not faded, and no movie is made
    outdir2 = tempfile.mkdtemp()
    sys.modules["folder_paths"].get_output_directory = lambda: outdir2
    make_chain(outdir2, 3)
    CALLS.clear()
    out = run(3)
    assert not kinds("blend")
    assert out["result"][0].endswith("clip_00003.mp4")
    st = up.chain_status("h3_context")
    assert not st["movie"] and not st["movie_ready"], st
    assert st["states"][2] == {"clip": 3, "state": "stale",
                               "why": "unblended", "was": None, "protected": False}, st
    print("lone clip: tail kept, head not faded, no movie until clips 1-2 "
          "are done")

    # silent, and a soundtrack that replaces the chain audio
    CALLS.clear()
    run(1, sound="silent", audio_vae=None)
    assert kinds("mp4")[0][3] is None
    st_wave = T(np.zeros((1, 1, RATE * 30), np.float32))
    CALLS.clear()
    run(2)
    run(3)
    movie(soundtrack={"waveform": st_wave, "sample_rate": RATE})
    joined = [c for c in kinds("mp4") if c[1].endswith("_upscaled.mp4")]
    assert joined and joined[-1][3] == (2, int(round(328 / 24.0 * RATE)))
    # a clip's own audio track (Nexus), in place of its decoded sound
    own = np.full((2, RATE), 0.5, np.float32)
    CALLS.clear()
    run(2, clip_sound=(own, RATE, "a.mp3 at 3.5"))
    wave = kinds("mp4")[0]
    assert not kinds("upscale") and wave[3] == (2, int(round(
        124 / 24.0 * RATE))), wave
    assert up.chain_status("h3_context", {
        "codec": "H.264", "crf": base["crf"], "encoder_speed":
        base["encoder_speed"], "audio_kbps": base["audio_kbps"],
        "gpu_encode": base["gpu_encode"], "sound": "chain audio"})[
            "states"][1]["state"] == "done", "the panel need not know the track"
    CALLS.clear()
    run(2, clip_sound=(own, RATE, "a.mp3 at 3.5"))
    assert not kinds("mp4"), "the same track again is already done"
    run(2, clip_sound=(own, RATE, "a.mp3 at 9.0"))
    assert kinds("mp4") and not kinds("upscale"), \
        "another place on the track remakes only the video"
    run(2)
    print("sound: a clip's own audio track goes on its video, cut to the "
          "picture; another place on it remakes only the video")
    print("sound: silent clip has no audio; a 30s mono soundtrack becomes "
          "stereo cut to the movie's length")

    # loud failures
    for kw, needle in ((dict(audio_vae=None), "audio_vae is not wired"),
                       (dict(model=None), "refine is on"),
                       (dict(clip_index=9), "no clip 9"),
                       (dict(chain_folder="../x"), "not a folder")):
        try:
            args = dict(base, clip_index=1)
            args.update(kw)
            node.run(**args)
        except (ValueError, FileNotFoundError) as e:
            assert needle in str(e), (needle, str(e))
        else:
            raise AssertionError("did not refuse: %s" % needle)
    assert node.check_lazy_status(refine=False) == []
    # wired but not worked out yet (ComfyUI passes None): asked for
    assert node.check_lazy_status(refine=True, run_upscale=True, model="m",
                                  conditioning=None) == ["conditioning"]
    # not wired at all (ComfyUI leaves it out): never asked for
    assert node.check_lazy_status(refine=True, run_upscale=True, model="m") == []
    print("refusals: missing audio VAE, missing refine inputs, missing "
          "clip, folder outside output; lazy inputs only wanted for refine")

    # mixed lengths: 175, 124 and 226 frames are 52, 37 and 67 steps
    outdir3 = tempfile.mkdtemp()
    sys.modules["folder_paths"].get_output_directory = lambda: outdir3
    make_chain(outdir3, 3, [52, 37, 67])
    CALLS.clear()
    for i in (1, 2, 3):
        out = run(i)
    movie()
    assert [c[4] for c in kinds("refine")] == [0, 45, 75], kinds("refine")
    joined = [c for c in kinds("mp4") if c[1].endswith("_upscaled.mp4")]
    assert joined and joined[-1][2] == 153 + 102 + 226, joined
    print("mixed lengths: clips start at timeline steps 0, 45 and 75, "
          "movie of %d frames" % joined[-1][2])

    # a changed refine input redoes that clip, and the clip after it goes
    # out of date because its head was faded into the old version
    for change in (dict(conditioning=[["c2", {}]]), dict(model="m2"),
                   dict(sampler_name="dpmpp_2m"), dict(start_noise=50.0),
                   dict(upscale_steps=6)):
        CALLS.clear()
        run(2, **change)
        assert [c[1] for c in kinds("refine")] == [2], (change, CALLS)
        assert up.chain_status("h3_context")["done"] == [1, 2], change
        run(2)
        run(3)
        assert up.chain_status("h3_context")["done"] == [1, 2, 3]
    CALLS.clear()
    run(2)
    assert not kinds("refine"), "same inputs must reuse the upscale"
    print("refine inputs: a new prompt or reference, model, sampler, start "
          "noise or step count redoes the clip; the same ones reuse it")

    # a new codec or CRF: the panel shows each clip and the movie as
    # needing re-encoding, whole chain re-encodes them all, nothing is
    # upscaled again
    now = key(codec="H.265", crf=10)
    st = up.chain_status("h3_context", now)
    assert [s["state"] for s in st["states"]] == ["encode"] * 3, st
    was = st["states"][0]["was"]
    assert was and was["codec"] == "H.264" and st["movie_was"] == was, st
    assert st["done"] == [], "whole chain must pick them up"
    assert up.chain_status("h3_context")["done"] == [1, 2, 3], \
        "without a key the old answer stands"
    CALLS.clear()
    for i in (1, 2, 3):
        run(i, codec="H.265", crf=10)
    movie(codec="H.265", crf=10)
    assert not kinds("upscale") and not kinds("refine"), CALLS
    assert [c[1] for c in kinds("mp4")] == [
        "clip_00001.mp4", "clip_00002.mp4", "clip_00003.mp4",
        "h3_context_upscaled.mp4"], kinds("mp4")
    st = up.chain_status("h3_context", now)
    assert st["done"] == [1, 2, 3] and st["movie_was"] is None, st
    for bad in (None, {}, {"codec": 1}, "x"):
        assert up.chain_status("h3_context", bad)["done"] == [1, 2, 3]
    print("re-encode: new codec and CRF show on every clip and the "
          "movie; whole chain re-encodes all of them without upscaling")

    # output_folder: the upscale goes exactly there, one chain per folder
    CALLS.clear()
    out = run(1, output_folder="renders/mall_final")
    custom = os.path.join(outdir3, "renders", "mall_final")
    assert os.path.isfile(os.path.join(custom, "clip_00001",
                                       "clip_00001.mp4")), out
    assert kinds("upscale"), "a new folder starts fresh"
    st = up.chain_status("h3_context", None, "renders/mall_final")
    assert st["done"] == [1], st
    assert up.chain_status("h3_context")["done"] == [1, 2, 3], \
        "the default folder is untouched"
    other = os.path.join(outdir3, "h3_other")
    os.makedirs(other)
    os.replace(os.path.join(outdir3, "h3_context", "clip_00001.safetensors"),
               os.path.join(other, "clip_00001.safetensors"))
    for kw, needle in ((dict(chain_folder="h3_other",
                             output_folder="renders/mall_final"),
                        "already holds the upscale"),
                       (dict(output_folder="../escape"), "has to be a folder"),
                       (dict(output_folder="."), "has to be a folder")):
        try:
            run(1, **kw)
        except ValueError as e:
            assert needle in str(e), (needle, str(e))
        else:
            raise AssertionError("did not refuse: %s" % needle)
    try:
        up.chain_status("h3_other", None, "renders/mall_final")
    except ValueError as e:
        assert "already holds" in str(e)
    else:
        raise AssertionError("status did not refuse another chain")
    print("output_folder: upscale goes where it is set, the default folder "
          "is untouched, a second chain or a path outside output is refused")

    # before any run every clip still has a picture: frame 0 of its
    # latent, colored with ComfyUI's preview table, and nothing is written
    fresh = tempfile.mkdtemp()
    sys.modules["folder_paths"].get_output_directory = lambda: fresh
    make_chain(fresh, 2)
    st = up.chain_status("h3_context")
    assert all(v.endswith(":p") for v in st["thumbs"].values()), st["thumbs"]
    if PIL_IMAGE is not None:
        jpg = up.thumb_bytes("h3_context", "", 2)
        assert jpg[:2] == b"\xff\xd8", "a JPEG"
        import io
        with PIL_IMAGE.open(io.BytesIO(jpg)) as im:
            assert im.size == (144, 96), im.size
    assert up.thumb_bytes("h3_context", "", 9) is None
    assert not os.path.exists(os.path.join(fresh, "h3_chain_upscale")), \
        "looking at a chain writes nothing"
    print("clip pictures before any run: latent preview, nothing written")

    # two passes: pass 1 makes latents only, pass 2 reads pass 1's
    # output folder as its chain and makes the video
    outdir4 = tempfile.mkdtemp()
    sys.modules["folder_paths"].get_output_directory = lambda: outdir4
    make_chain(outdir4, 3)
    CALLS.clear()
    for i in (1, 2, 3):
        out = run(i, output_folder="up1", make_video=False, audio_vae=None)
    assert not kinds("decode") and not kinds("mp4"), "latent only"
    assert out["result"][1] is None
    assert out["result"][0].endswith(os.path.join("clip_00003",
                                                  "latent.safetensors"))
    st = up.chain_status("h3_context", None, "up1", video=False)
    assert st["done"] == [1, 2, 3] and st["video"] is False, st
    assert up.chain_status("h3_context", None, "up1")["done"] == [], \
        "with video on, latent-only clips are not finished"
    CALLS.clear()
    for i in (1, 2, 3):
        out = run(i, chain_folder="up1", output_folder="up2")
    out = movie(chain_folder="up1", output_folder="up2")
    assert len(kinds("upscale")) == 3 and not kinds("blend")
    assert [c[4] for c in kinds("refine")] == [0, 30, 60]
    shape = load(os.path.join(outdir4, "up2", "clip_00001",
                              "latent.safetensors"))["video"].shape
    assert shape == (1, 24, 37, 16, 24), "upscaled twice: %s" % (shape,)
    joined = [c for c in kinds("mp4") if c[1].endswith("_upscaled.mp4")]
    assert joined and joined[-1][2] == 328, joined
    assert out["result"][0].endswith("up2_upscaled.mp4"), out
    print("two passes: latent-only pass 1, pass 2 reads its folder, "
          "upscales again and joins a movie of %d frames" % joined[-1][2])

    # redoing a pass 1 clip: pass 2 deletes its old upscale of it, so the
    # old take is never played, and the pass 1 clip after it drops out of
    # pass 2's chain until it is redone too
    assert up.redo_clip("h3_context", 2, "up1")
    run(2, output_folder="up1", make_video=False, audio_vae=None)
    old_take = up.plan.clip_dir(os.path.join(outdir4, "up2"), 2)
    assert os.path.isdir(old_take)
    st = up.chain_status("up1", None, "up2")
    assert st["clips"] == 2, st
    assert st["states"][1]["state"] == "new", st["states"]
    assert "2" not in st["videos"]["clips"], st["videos"]["clips"]
    assert not os.path.exists(old_take), "the old take is deleted"
    run(3, output_folder="up1", make_video=False, audio_vae=None)
    st = up.chain_status("up1", None, "up2")
    assert st["clips"] == 3 and st["done"] == [1], st
    CALLS.clear()
    for i in (2, 3):
        run(i, chain_folder="up1", output_folder="up2")
    assert [c[1] for c in kinds("refine")] == [2, 3]
    assert up.chain_status("up1", None, "up2")["done"] == [1, 2, 3]
    # a pass 1 clip stopped partway is not read
    mp = os.path.join(outdir4, "up1", "clip_00003", "manifest.json")
    m = up.plan.read_json(mp)
    m["latent_done"] = False
    up.plan.write_json(mp, m)
    assert up.chain_status("up1", None, "up2")["clips"] == 2
    print("redo in pass 1: pass 2 marks it out of date; a pass 1 clip that "
          "is stale or stopped partway is not read")

    # what the panel is told about the chain: its kind, where the upscale
    # goes, frames on disk, the size it comes out at and the refine tiles
    st = up.chain_status("up1", None, "up2", preview={
        "clip": 2, "scale": "2x", "refine": True, "token_budget": 70000,
        "tile_overlap": 64, "min_tile_size": 64})
    assert st["kind"] == "upscale" and st["output"] == "up2", st
    assert st["frames_bytes"] == 0, "fake frames are empty files"
    p = st["preview"]
    assert p["from"] == [192, 128] and p["to"] == [384, 256], p
    assert p["grid"] == [1, 1] and p["tokens"] == 12 * 8 * 37, p
    st = up.chain_status("h3_context", None, "up1", video=False)
    assert st["kind"] == "lowres" and st["preview"] is None
    p = up.chain_status("up1", None, "up2", preview={
        "clip": 99, "scale": "2x", "refine": True, "token_budget": 100,
        "tile_overlap": 64, "min_tile_size": 64})["preview"]
    assert "error" in p, "a budget nothing fits is reported, not raised"
    p = up.chain_status("up1", None, "up2", preview={
        "scale": "2x", "refine": True, "token_budget": 70000,
        "tile_overlap": 50, "min_tile_size": 64})["preview"]
    assert "multiples of 32" in p["error"], p
    chains = up.list_chains()
    assert {c["path"]: c["kind"] for c in chains} == {
        "h3_context": "lowres", "up1": "upscale", "up2": "upscale"}, chains
    print("panel info: chain kind, output, size and tiling preview, chain "
          "list")

    # the pin recorded in the chain beats the Pin setting, which is only
    # the fallback; mixed pins are refused
    outdir5 = tempfile.mkdtemp()
    sys.modules["folder_paths"].get_output_directory = lambda: outdir5
    make_chain(outdir5, 3, pins=[0, 39, 39])
    st = up.chain_status("h3_context")
    assert st["pin"] == 39 and st["pin_error"] is None, st
    CALLS.clear()
    run(2, pin_length="22")
    assert kinds("refine")[0][3] == 12, "39 frames is 12 steps, not 22's 7"
    make_chain(outdir5, 3, pins=[0, 39, None], name="partly")
    assert up.chain_status("partly")["pin"] == 39, \
        "clips saved without it do not stop the others speaking"
    make_chain(outdir5, 3, name="unrecorded")
    st = up.chain_status("unrecorded")
    assert st["pin"] is None and st["pin_error"] is None, st
    make_chain(outdir5, 3, pins=[0, 22, 39], name="mixed")
    st = up.chain_status("mixed")
    assert st["pin"] is None and "mixes pin lengths" in st["pin_error"], st
    try:
        run(1, chain_folder="mixed")
    except ValueError as e:
        assert "mixes pin lengths" in str(e)
    else:
        raise AssertionError("mixed pins were not refused")
    make_chain(outdir5, 3, pins=[0, 22, 0], name="restarted")
    st = up.chain_status("restarted")
    assert "clip 3 records no pin" in st["pin_error"], st
    make_chain(outdir5, 1, pins=[0], name="single")
    assert up.chain_status("single")["pin"] is None, "one clip, no join"
    sys.modules["folder_paths"].get_output_directory = lambda: outdir4
    assert up.chain_status("up1", None, "up2")["pin"] == 22, \
        "pass 2 reads the pin from pass 1's settings"
    print("pin: the chain's recorded pin wins over the setting, clips "
          "without one are skipped, mixed pins are refused, pass 2 reads "
          "pass 1's")

    # prompts: Save Latent records them, an upscale carries them into its
    # own latents, and H3 Chain Prompt hands each clip's back
    outdir6 = tempfile.mkdtemp()
    sys.modules["folder_paths"].get_output_directory = lambda: outdir6
    make_chain(outdir6, 3, pins=[0, 22, 22],
               prompts=["she walks in", "she dances", "the lights pulse"])
    node_p = up.MiniMaxH3ChainPrompt()
    graph = {"9": {"inputs": {"text": ["5", 0]}}}
    assert node_p.run("h3_context", 2, graph, "5") == ("she dances", 2)
    for i in (1, 2, 3):
        run(i, output_folder="up1", make_video=False, audio_vae=None)
    labels = up.plan.latent_labels(os.path.join(outdir6, "up1", "clip_00003",
                                                "latent.safetensors"))
    assert labels.get("prompt") == "the lights pulse", labels
    assert labels.get("pin_frames") == "22", labels
    assert node_p.run("up1", 3, graph, "5")[0] == "the lights pulse", \
        "pass 2 reads the prompt pass 1 carried"
    v1 = up.MiniMaxH3ChainPrompt.IS_CHANGED("h3_context", 2)
    assert v1 == up.MiniMaxH3ChainPrompt.IS_CHANGED("h3_context", 2)
    assert v1 != up.MiniMaxH3ChainPrompt.IS_CHANGED("h3_context", 3)
    # a chain without prompts: refused only when the prompt output is
    # wired; clip_index still drives your own list
    make_chain(outdir6, 2, name="old_chain")
    try:
        node_p.run("old_chain", 2, graph, "5")
    except ValueError as e:
        assert "clip 2 records no prompt" in str(e), str(e)
    else:
        raise AssertionError("a missing prompt reached the refine")
    only_index = {"9": {"inputs": {"index": ["5", 1]}}}
    assert node_p.run("old_chain", 2, only_index, "5") == ("", 2)
    for bad in (("old_chain", 7), ("../x", 1)):
        try:
            node_p.run(bad[0], bad[1], graph, "5")
        except (ValueError, FileNotFoundError):
            pass
        else:
            raise AssertionError("did not refuse %r" % (bad,))
    print("prompts: recorded per clip, carried into upscales, handed back "
          "per clip; a missing one is refused only when it would be used")

    # one queue: Save Latent's latent_path wired in, so the upscale runs on
    # the clip just saved whatever the widgets say
    outdir7 = tempfile.mkdtemp()
    sys.modules["folder_paths"].get_output_directory = lambda: outdir7
    make_chain(outdir7, 3, pins=[0, 22, 22], name="shots/ep1")
    saved = os.path.join(outdir7, "shots", "ep1", "clip_00003.safetensors")
    assert up.followed_clip(saved) == ("shots/ep1", 3)
    CALLS.clear()
    # following needs no panel: run_upscale stays off on a workflow run
    out = run(1, chain_folder="h3_context", latent_path=saved,
              run_upscale=False)
    assert [c[1] for c in kinds("refine")] == [3], kinds("refine")
    assert out["result"][0].endswith("clip_00003.mp4"), out
    assert up.chain_status("shots/ep1")["states"][2]["state"] == "stale", \
        "clip 3 ran before clip 2, so its head is not faded yet"
    auto = os.path.join(outdir7, "shots", "ep1", "clip_00004_.safetensors")
    save(auto, {"video": T(np.zeros((1, 24, 37, 4, 6), np.float32)),
                "audio": T(np.zeros((1, 32, 2, 207), np.float32))})
    for bad, needle in ((auto, "not a chain slot"),
                        (os.path.join(outdir7, "gone.safetensors"),
                         "not a saved file"),
                        ("../escape.safetensors", "not a saved file")):
        try:
            run(1, latent_path=bad)
        except (ValueError, FileNotFoundError) as e:
            assert needle in str(e), (needle, str(e))
        else:
            raise AssertionError("did not refuse %s" % bad)
    # Follow off: the low-res run that saved the clip upscales nothing
    CALLS.clear()
    out = run(1, latent_path=saved, follow_save_latent=False)
    assert not kinds("upscale") and not kinds("refine"), CALLS
    assert out["result"] == ("", None), out
    print("follow off: a clip saved in the same run is not upscaled")
    # a bypassed Save Latent passes its prompt through to latent_path:
    # ignored, the panel's chain and clip stand
    CALLS.clear()
    run(1, chain_folder="shots/ep1",
        latent_path="subject_definitions:\n<Subject 1> = a woman.safetensors")
    assert [c[1] for c in kinds("refine")] == [1], kinds("refine")
    print("bypassed Save Latent: its prompt on latent_path is ignored")
    # queued with the whole workflow, not by the panel, not following Save
    # Latent (a Chain node re-roll, ComfyUI's Run button): nothing happens,
    # and nothing is asked for, so no model or text encoder loads
    CALLS.clear()
    for extra in ({}, {"latent_path": "a prompt passed through"},
                  {"chain_folder": "nowhere"}):
        out = run(1, **dict(extra, run_upscale=False))
        assert out["result"] == ("", None) and not CALLS, (extra, CALLS)
    assert node.check_lazy_status(refine=True, conditioning=None,
                                  run_upscale=False) == []
    assert node.check_lazy_status(refine=True, conditioning=None,
                                  run_upscale=False, latent_path=saved,
                                  follow_save_latent=True) == ["model",
                                                               "conditioning"]
    print("not asked: a run of the whole workflow skips the upscale, even "
          "for a chain folder with no clips")
    print("one queue: the upscale follows the clip Save Latent just wrote; "
          "auto-numbered saves are refused")

    # Create movie on its own: no refine inputs needed, nothing upscaled
    sys.modules["folder_paths"].get_output_directory = lambda: outdir
    assert node.check_lazy_status(refine=True, make_movie=True) == []
    CALLS.clear()
    out = movie(model=None, conditioning=None)
    assert not kinds("upscale") and not kinds("refine"), CALLS
    assert [c[1] for c in kinds("mp4")] == ["h3_context_upscaled.mp4"]
    print("create movie: joins only, needs no refine wiring")

    # keep_frames off: each clip's frames go once its video is written.
    # The movie copies the clip videos, cut at the keyframe each clip was
    # given, so nothing is decoded again
    outdir8 = tempfile.mkdtemp()
    sys.modules["folder_paths"].get_output_directory = lambda: outdir8
    make_chain(outdir8, 2)
    root8 = os.path.join(outdir8, "h3_chain_upscale", "h3_context")
    CALLS.clear()
    for i in (1, 2):
        run(i, keep_frames=False)
        assert not os.path.isdir(os.path.join(root8, "clip_%05d" % i,
                                              "frames")), i
    m1 = up.plan.read_json(os.path.join(root8, "clip_00001", "manifest.json"))
    assert m1["cut_at"] == 124 - 22, m1
    st = up.chain_status("h3_context", key())
    assert st["movie_copy_problem"] is None, st["movie_copy_problem"]
    CALLS.clear()
    movie(keep_frames=False)
    assert not kinds("decode"), CALLS
    assert kinds("mp4") == [("mp4", "h3_context_upscaled.mp4", 102 + 124,
                             (2, int(round(226 / 24.0 * RATE))), "copy")], \
        kinds("mp4")
    rec = up.plan.read_json(os.path.join(root8, "chain.json"))["movie"]
    assert rec["how"] == "copied" and "cuts" not in rec, rec
    # clip 1 copied up to the overlap, clip 2 whole
    assert COPIES[-1] == [("clip_00001.mp4", 0, 102),
                          ("clip_00002.mp4", 0, None)], COPIES[-1]
    assert m1["keyframes"] == [102], m1
    # a movie from the version that cut held joins late is out of date
    chain_json = os.path.join(root8, "chain.json")
    whole = up.plan.read_json(chain_json)
    up.plan.write_json(chain_json, dict(whole, movie=dict(rec, cuts=[2])))
    assert up.chain_status("h3_context")["movie_changed"] == [2]
    up.plan.write_json(chain_json, whole)
    assert up.chain_status("h3_context")["movie_changed"] == []
    print("quick movie: clip videos copied, cut at their keyframes, no "
          "decoding")

    # a clip encoded before quick movies (no keyframe at the cut) makes the
    # movie the slow way, and the panel is told why
    mp = os.path.join(root8, "clip_00001", "manifest.json")
    keys = m1.pop("keyframes")
    m1.pop("cut_at")
    up.plan.write_json(mp, m1)
    st = up.chain_status("h3_context", key())
    assert st["movie_copy_problem"] == \
        "clip 1 was encoded without a keyframe where the movie cuts it", \
        st["movie_copy_problem"]
    CALLS.clear()
    movie(keep_frames=False, crf=23)
    assert len(kinds("decode")) == 2, "decoded again for the slow movie"
    assert kinds("mp4")[-1][4] == "libx264", kinds("mp4")
    assert not any(os.path.isdir(os.path.join(root8, "clip_%05d" % i,
                                              "frames")) for i in (1, 2))
    st = up.chain_status("h3_context", key(crf=23))
    assert st["movie_copy_problem"] == \
        "clips 1 and 2 were made with other Video settings", st
    print("slow movie: clips made before quick movies, or with other Video "
          "settings, are decoded again, and the panel says why")

    # the copy refusing at the last moment falls back to the slow way
    m1["cut_at"] = 102
    m1["keyframes"] = keys
    up.plan.write_json(mp, m1)
    real = up.join_copies

    def refuse(*a, **k):
        raise up.CopyRefused("clip_00001.mp4 has no keyframe at frame 103")
    up.join_copies = refuse
    CALLS.clear()
    movie(keep_frames=False)
    up.join_copies = real
    assert kinds("mp4")[-1][4] == "libx264" and len(kinds("decode")) == 2
    print("copy refused: falls back to decoding")

    # refine off: nothing pinned, so the head is faded in, not held
    outdir9 = tempfile.mkdtemp()
    sys.modules["folder_paths"].get_output_directory = lambda: outdir9
    make_chain(outdir9, 2)
    CALLS.clear()
    run(1, refine=False)
    run(2, refine=False)
    assert not kinds("refine") and kinds("blend") == [("blend", 22)]
    sys.modules["folder_paths"].get_output_directory = lambda: outdir8
    print("refine off: the head is faded in, nothing held")

    # ProRes: a .mov per clip and for the movie, the old .mp4 removed, the
    # player told the new names
    for i in (1, 2):
        run(i, codec="ProRes")
    movie(codec="ProRes")
    for i in (1, 2):
        folder = os.path.join(root8, "clip_%05d" % i)
        assert os.path.isfile(os.path.join(folder, "clip_%05d.mov" % i))
        assert not os.path.isfile(os.path.join(folder, "clip_%05d.mp4" % i))
        assert up.plan.read_json(os.path.join(folder, "manifest.json"))[
            "file"] == "clip_%05d.mov" % i
    assert [c[4] for c in kinds("mp4")[-3:]] == ["prores_ks", "prores_ks",
                                             "copy"], kinds("mp4")
    assert os.path.isfile(os.path.join(root8, "h3_context_upscaled.mov"))
    assert not os.path.isfile(os.path.join(root8, "h3_context_upscaled.mp4"))
    st = up.chain_status("h3_context", key(codec="ProRes"))
    assert st["movie_state"] == "current" and st["done"] == [1, 2], st
    vids = st["videos"]
    assert vids["movie"]["filename"] == "h3_context_upscaled.mov", vids
    assert vids["clips"]["2"]["filename"] == "clip_00002.mov", vids
    assert vids["movie"]["size"] > 0 and vids["clips"]["1"]["size"] > 0
    assert vids["movie"]["encoder"] == "prores_ks", vids
    assert st["gpu"] == [], st
    # and back to H.264: the .mov files go
    run(1)
    assert os.path.isfile(os.path.join(root8, "clip_00001", "clip_00001.mp4"))
    assert not os.path.isfile(os.path.join(root8, "clip_00001",
                                           "clip_00001.mov"))
    print("ProRes: .mov files for clips and movie, old containers removed, "
          "player told the new names and sizes")

    # the player's browser copy and frame drag find the file from the
    # chain, never from a path the browser sends
    got = up.preview_copy("h3_context", "", "movie")
    assert got["subfolder"] == "h3_preview" and got["type"] == "temp", got
    assert os.path.isfile(os.path.join(
        sys.modules["folder_paths"].get_temp_directory(), "h3_preview",
                                       got["filename"])), got
    assert up.frame_png("h3_context", "", "2", 40) == \
        b"PNG:clip_00002.mov:40"
    for bad in ("9", "../x"):
        try:
            up.preview_copy("h3_context", "", bad)
        except (OSError, ValueError):
            pass
        else:
            raise AssertionError("preview of %r" % bad)
    print("player: browser copy into temp, frame grab, unknown clips refused")

    # A locked file (or a no-op deletion) must be reported to the caller,
    # not counted as cleared, reset or discarded.
    run(1, output_folder="locked")
    _, locked = up._chain_paths("h3_context", "locked")
    mp = up._manifest_path(locked, 1)
    up.plan.write_json(mp, dict(up.plan.read_json(mp), source="old"))
    for action, label in (
            (lambda: up.redo_clip("h3_context", 1, "locked"), "Redo clip"),
            (lambda: up.clear_frames("h3_context", "locked"), "Clear frames"),
            (lambda: up.chain_status("h3_context", output_folder="locked"),
             "old take")):
        for failure in (PermissionError("busy"), None):
            with patch.object(shutil, "rmtree", side_effect=failure):
                try:
                    action()
                except OSError as error:
                    assert label in str(error) and "clip_00001" in str(error)
                else:
                    raise AssertionError("deletion reported success: " + label)
    assert up.clear_frames("h3_context", "locked") == 1
    assert up.clear_frames("h3_context", "locked") == 0
    assert up.redo_clip("h3_context", 1, "locked")
    assert not up.redo_clip("h3_context", 1, "locked")
    print("failed deletions reported; absent folders not counted")

    model_ids(up)

    # A model from Nexus that says it already carries the clip's LoRAs, at
    # the clip's strengths, is used as it is; any other is re-patched.
    class Carried:
        h3mc_loras = [("a.safetensors", 0.8)]

        def clone(self):
            raise AssertionError("re-patched a model that already carried the clip's LoRAs")
    rec = {"problem": None, "loras": [{"name": "a.safetensors", "strength": 0.8}]}
    m = Carried()
    assert up._model_for_clip(m, rec, up.clip_record.FROM_CLIP, 2) is m
    m.h3mc_loras = [("a.safetensors", 0.5)]
    try:
        up._model_for_clip(m, rec, up.clip_record.FROM_CLIP, 2)
        raise SystemExit("a model with other LoRA strengths was used as it is")
    except AssertionError:
        pass
    print("LoRAs: a Nexus model already carrying the clip's LoRAs is not re-patched")
    vram_checks()
    print("upscale node test passed")


if __name__ == "__main__":
    main()
