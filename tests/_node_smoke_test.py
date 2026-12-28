"""Smoke test: run MiniMaxH3MotionContext.apply() end to end with fakes.

Fakes ComfyUI's modules and tensor ops (numpy-backed) and drives the node
exactly as a graph would: a 124-frame clip at 480x864 held from the
previous clip's latent. Checks the held picture and sound bit for bit,
the noise masks, the Geiru drop and its sound release, the voice
reference, the keyframes it keeps and drops, Trim, and Save/Load.
"""

import sys
import types

import numpy as np

import os
_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_PKG_DIR = os.path.dirname(_TESTS_DIR)  # repo root, where the package lives
sys.path.insert(0, _TESTS_DIR)
from _mock_harness import make_mm, make_torch  # noqa: E402


class T:
    """Minimal numpy-backed tensor stand-in."""

    def __init__(self, a):
        self.a = np.asarray(a)

    @property
    def shape(self):
        return self.a.shape

    @property
    def ndim(self):
        return self.a.ndim

    def __getitem__(self, idx):
        return T(self.a[idx])

    def movedim(self, src, dst):
        return T(np.moveaxis(self.a, src, dst))

    def unsqueeze(self, d):
        return T(np.expand_dims(self.a, d))

    def clone(self):
        return T(self.a.copy())

    def cpu(self):
        return self

    def contiguous(self):
        return T(np.ascontiguousarray(self.a))

    @property
    def dtype(self):
        return self.a.dtype

    def detach(self):
        return self

    def numpy(self):
        return self.a

    def __setitem__(self, idx, value):
        self.a[idx] = value.a if isinstance(value, T) else value

    def squeeze(self, d):
        return T(np.squeeze(self.a, d))

    device = "cpu"

    def to(self, device=None, dtype=None):
        return T(self.a.astype(dtype) if dtype is not None else self.a)


class Nested:
    def __init__(self, parts):
        self.parts = parts

    def unbind(self):
        return list(self.parts)


def main():
    # fake modules the package imports
    mm = make_mm()
    for name in ("comfy", "comfy.ldm", "comfy.ldm.minimax"):
        sys.modules.setdefault(name, types.ModuleType(name))
    sys.modules["comfy.ldm.minimax.model"] = mm
    sys.modules["comfy"].ldm = sys.modules["comfy.ldm"]
    sys.modules["comfy.ldm"].minimax = sys.modules["comfy.ldm.minimax"]
    sys.modules["comfy.ldm.minimax"].model = mm
    torch = make_torch()
    torch.float32 = np.float32
    torch.ones = lambda shape, dtype=None: T(np.ones(shape, dtype=dtype))
    sys.modules["torch"] = torch
    nt = types.ModuleType("comfy.nested_tensor")
    nt.NestedTensor = Nested
    sys.modules["comfy.nested_tensor"] = nt
    sys.modules["comfy"].nested_tensor = nt

    cu = types.ModuleType("comfy.utils")
    cu.common_upscale = lambda s, w, h, m, c: T(
        np.zeros((s.shape[0], 3, h, w), dtype=np.float32))
    sys.modules["comfy.utils"] = cu
    sys.modules["comfy"].utils = cu

    mb = types.ModuleType("comfy.model_base")

    class MiniMaxH3:
        def extra_conds(self, **kw):
            return {}
    mb.MiniMaxH3 = MiniMaxH3
    sys.modules["comfy.model_base"] = mb
    sys.modules["comfy"].model_base = mb

    captured = {}
    nh = types.ModuleType("node_helpers")

    def conditioning_set_values(cond, values, append=False):
        # faithful to ComfyUI's node_helpers: copy each entry's dict, and
        # when appending, concatenate onto whatever is already under the
        # key instead of replacing it. The append path is what lets a
        # Ref2VA graph keep its own reference blocks.
        out = []
        for t in cond:
            n = [t[0], t[1].copy()]
            for k, v in values.items():
                if append:
                    old = n[1].get(k, None)
                    if old is not None:
                        v = old + v
                n[1][k] = v
            out.append(n)
        captured.clear()
        captured.update(out[0][1])
        return out
    nh.conditioning_set_values = conditioning_set_values
    sys.modules["node_helpers"] = nh

    import os
    import tempfile
    outdir = tempfile.mkdtemp()
    indir = tempfile.mkdtemp()
    fp = types.ModuleType("folder_paths")
    fp.get_output_directory = lambda: outdir
    fp.get_input_directory = lambda: indir

    def get_save_image_path(prefix, out, *a):
        sub, name = os.path.split(prefix)
        folder = os.path.join(out, sub)
        os.makedirs(folder, exist_ok=True)
        counter = 1 + sum(1 for f in os.listdir(folder)
                          if f.startswith(name))
        return folder, name, counter, sub, prefix
    fp.get_save_image_path = get_save_image_path
    sys.modules["folder_paths"] = fp

    st = types.ModuleType("safetensors")
    stt = types.ModuleType("safetensors.torch")

    def save_file(d, path, metadata=None):
        np.savez(path + ".npz", **{k: v.a for k, v in d.items()})
        open(path, "w").write(path + ".npz")

    def load_file(path):
        real = open(path).read()
        z = np.load(real)
        return {k: T(z[k]) for k in z.files}
    stt.save_file, stt.load_file = save_file, load_file
    st.torch = stt
    sys.modules["safetensors"] = st
    sys.modules["safetensors.torch"] = stt

    # Load as a package so relative imports work whatever the folder is
    # called (hyphens are not a valid module name).
    pkg = types.ModuleType("h3mc_pkg")
    pkg.__path__ = [_PKG_DIR]
    pkg.__file__ = os.path.join(_PKG_DIR, "__init__.py")
    sys.modules["h3mc_pkg"] = pkg
    import h3mc_pkg.nodes as nodes
    import h3mc_pkg.probe_node as probe_node
    pkg.NODE_CLASS_MAPPINGS = dict(nodes.NODE_CLASS_MAPPINGS)
    pkg.NODE_CLASS_MAPPINGS.update(probe_node.NODE_CLASS_MAPPINGS)

    assert pkg.NODE_CLASS_MAPPINGS
    # importing the pack must not have touched ComfyUI yet
    assert not nodes._layout_checked(), \
        "the layout checks ran at import time"
    stock_init = mm.PackedLayout.__init__

    # a 124-frame clip: latent_t 37 (7 full 17-frame groups + 1 + 4),
    # audio grid ceil(124 * 5/3) = 207 steps, overhang exactly 1/3
    latent_t, frames, audio_t = 37, 124, 207
    assert nodes._pixel_frames(latent_t) == frames
    h, w = 480 // 16, 864 // 16
    target = {"samples": Nested([
        T(np.zeros((1, 16, latent_t, h, w), dtype=np.float32)),
        T(np.zeros((1, 32, 2, audio_t), dtype=np.float32)),
    ])}
    # previous clip's sampler latent (same dims in this setup)
    prev = {"samples": Nested([
        T(np.arange(1 * 16 * latent_t * h * w, dtype=np.float32
                    ).reshape(1, 16, latent_t, h, w)),
        T(np.arange(1 * 32 * 2 * audio_t, dtype=np.float32
                    ).reshape(1, 32, 2, audio_t)),
    ])}

    node = nodes.MiniMaxH3MotionContext()

    def run(**kw):
        """apply(), capturing the conditioning it returns."""
        got = node.apply(**kw)
        captured.clear()
        captured.update(got[0][0][1])
        return got

    def masks(latent):
        vm, am = latent["noise_mask"].unbind()
        return vm.a, am.a

    def streams(latent):
        v, a = latent["samples"].unbind()
        return v.a, a.a

    pv, pa = prev["samples"].parts[0].a, prev["samples"].parts[1].a

    # 22 frames held, Geiru drop off: the previous clip's last 7 latent
    # steps (30..36, a cycle start) go into this clip's steps 0..6
    out, trim, lat, drop = run(
        conditioning=[["c", {}]], latent=target, context_length="22",
        audio_context_length=18, context_latent=prev)
    assert nodes._layout_checked(), "the layout checks did not run"
    assert mm.PackedLayout.__init__ is stock_init, \
        "ComfyUI's constructor was modified"
    assert trim == 22 and drop == 0, (trim, drop)
    v, a = streams(lat)
    vm, am = masks(lat)
    assert np.array_equal(v[:, :, :7], pv[:, :, 30:37])
    assert not v[:, :, 7:].any(), "only the head is written"
    assert not vm[:, :, :7].any() and vm[:, :, 7:].min() == 1.0
    # sound from the first held frame (frame 102, audio step 170) to the
    # previous clip's end: 37 steps, locked
    assert np.array_equal(a[..., :37], pa[..., 170:207])
    assert not am[..., :37].any() and am[..., 37:].min() == 1.0
    assert not a[..., 37:].any()
    # nothing pinned: no keyframes added, no reference list touched
    assert captured["minimax_keyframes"] == [], captured
    assert "minimax_refs" not in captured
    note = lat["h3mc"]
    assert note["hold"] == "masked" and note["held"] == [0, 7] and \
        note["context"] is True and note["geiru_drop"] == 0, note
    print("hold: 7 latent steps held bit for bit at a noise mask of 0, 37 "
          "audio steps of sound held to the previous clip's end, no "
          "keyframes")

    # Geiru drop on: the previous clip is treated as ending 17 frames (5
    # steps) early, so steps 25..31 are held; the sound runs on to the
    # real end and is released over its last 12 steps, never before the
    # join (audio step 37)
    out, trim, lat, drop = run(
        conditioning=[["c", {}]], latent=target, context_length="22",
        audio_context_length=18, geiru_drop=True, sound_release=12,
        context_latent=prev)
    assert trim == 22 and drop == 17
    v, a = streams(lat)
    vm, am = masks(lat)
    assert np.array_equal(v[:, :, :7], pv[:, :, 25:32])
    assert np.array_equal(a[..., :65], pa[..., 142:207])
    assert not am[..., :53].any()
    ramp = [float(am[0, 0, 0, 53 + k]) for k in range(12)]
    assert all(abs(r - (k + 1) / 13.0) < 1e-6 for k, r in enumerate(ramp)), \
        ramp
    assert am[..., 65:].min() == 1.0
    assert lat["h3mc"]["geiru_drop"] == 17
    print("Geiru drop: steps 25..31 held, sound held to the real end and "
          "released over 12 steps after the join")

    # voices: 100 frames of sound reach back past the held sound, so the
    # part before it rides as a reference ending exactly at audio step 0
    run(conditioning=[["c", {}]], latent=target, context_length="22",
        audio_context_length=100, geiru_drop=True, context_latent=prev)
    voice = [k for k in captured["minimax_keyframes"]
             if k.get("audio_latent") is not None]
    assert len(voice) == 1, captured["minimax_keyframes"]
    vfirst = int(round(nodes.FRAME_RESCALE * (124 - 100)))
    assert vfirst == 40
    assert np.array_equal(voice[0]["audio_latent"].a, pa[:1, ..., 40:142])
    idx = voice[0]["resolved_frame_index"]
    assert abs(nodes.FRAME_RESCALE * idx + (142 - 40)) < 1e-9, idx
    assert idx < 0 and idx != int(idx), "negative and fractional"
    print("voices: audio steps 40..141 as a reference, anchor %.3f, ending "
          "at this clip's audio step 0" % idx)

    vw = nodes._voice_window
    assert vw(141, 170, 18) is None, "18 is inside the held sound"
    assert vw(141, 170, 39) is None, "exactly the held sound: nothing extra"
    assert vw(141, 170, 0) is None
    assert vw(141, 170, 120) == (35, 170), vw(141, 170, 120)
    assert vw(141, 170, 240) == (0, 170), "never before the clip's start"

    assert nodes._steps_for_frames(22) == 7
    assert nodes._steps_for_frames(5) == 2
    assert nodes._steps_for_frames(39) == 12
    assert nodes._steps_for_frames(1) == 1
    assert nodes._steps_for_frames(3) is None    # not a whole step boundary

    # every window on every clip length from the sync list holds from a
    # cycle start, with and without the Geiru drop
    for f in (73, 124, 175, 226, 277, 328, 379):
        lt = (f - 5) // 17 * 5 + 2
        at = round(nodes.FRAME_RESCALE * f)
        assert nodes._pixel_frames(lt) == f
        tgt = {"samples": Nested([
            T(np.zeros((1, 16, lt, 2, 2), dtype=np.float32)),
            T(np.zeros((1, 32, 2, at), dtype=np.float32))])}
        src = {"samples": Nested([
            T(np.ones((1, 16, lt, 2, 2), dtype=np.float32)),
            T(np.ones((1, 32, 2, at), dtype=np.float32))])}
        for wnd in ("5", "22", "39", "56"):
            for gd in (False, True):
                if nodes._steps_for_frames(int(wnd)) * 2 >= lt:
                    continue
                try:
                    _, tr, lat2, _ = node.apply(
                        [["c", {}]], tgt, wnd, geiru_drop=gd,
                        context_latent=src)
                except ValueError as e:
                    # a short clip cannot hold this much sound: refused
                    # by name, never held wrong
                    assert "too short" in str(e), (f, wnd, gd, str(e))
                    continue
                assert tr == int(wnd)
                assert lat2["h3mc"]["held"] == [
                    0, nodes._steps_for_frames(int(wnd))]
    print("cycle check: sync-list lengths 73..379 x windows 5/22/39/56 x "
          "Geiru drop on and off all hold from a cycle start")

    # a clip too short for the held sound says which clip, and a length that
    # works. The panel's shortest last clip on an audio track (songFit in
    # h3_nexus.js) is that length or longer.
    def pair(f):
        lt = (f - 5) // 17 * 5 + 2
        return {"samples": Nested([
            T(np.ones((1, 16, lt, 2, 2), dtype=np.float32)),
            T(np.ones((1, 32, 2, round(nodes.FRAME_RESCALE * f)),
                      dtype=np.float32))])}

    def holds(f, wnd, gd):
        try:
            node.apply([["c", {}]], pair(f), str(wnd), geiru_drop=gd,
                       context_latent=pair(192))
        except ValueError as e:
            return str(e)
        return ""
    said = holds(73, 22, True)
    assert "this clip is too short" in said and "90 frames or longer" in said, said
    for wnd in (5, 22, 39, 56):
        for gd in (False, True):
            low = max(73, 2 * (wnd + (17 if gd else 0)) + 1)
            low += (5 - low) % 17
            assert not holds(low, wnd, gd), (wnd, gd, low, holds(low, wnd, gd))
    print("shortest clip: 73 frames refused with a length that works, the "
          "panel's own minimum holds at every setting")

    # a resolution change cannot hold a latent and must refuse
    small = {"samples": Nested([
        T(np.zeros((1, 16, latent_t, h // 2, w // 2), dtype=np.float32)),
        T(np.zeros((1, 32, 2, audio_t), dtype=np.float32)),
    ])}
    try:
        run(conditioning=[["c", {}]], latent=target, context_length="22",
            context_latent=small)
    except ValueError as e:
        assert "cannot be resized" in str(e), str(e)
        print("resolution change: refused, with both resolutions named")
    else:
        raise AssertionError("mismatched latent did not refuse")

    # nothing wired: first clip of a chain. Pass the conditioning
    # through and report trim_frames 0 so Trim is a no-op.
    cond = [["c", {"untouched": True}]]
    res, trim, lat0, _ = run(conditioning=cond, latent=target,
                             context_length="22")
    assert trim == 0 and res is cond
    assert lat0["h3mc"] == {"hold": "masked", "held": None,
                            "context": False, "geiru_drop": 0}
    assert "noise_mask" not in lat0
    print("nothing wired: original conditioning passed through, "
          "trim_frames 0")

    # The trim node's match_tail: a long tail is truncated, a short one is
    # padded, both to exactly frames/fps.
    trimmer = nodes.MiniMaxH3MotionContextTrim()
    assert "level_first_frame" not in \
        nodes.MiniMaxH3MotionContextTrim.INPUT_TYPES()["optional"]
    for f, direction in ((124, "long"), (243, "exact"), (260, "short")):
        sr = 32000
        steps = round(nodes.FRAME_RESCALE * f)
        have = int(round(steps / nodes.AUDIO_HZ * sr))
        want = int(round((f - 22) / 24.0 * sr))
        imgs = T(np.zeros((f, 8, 8, 3), dtype=np.float32))
        wav = T(np.zeros((1, 2, have), dtype=np.float32))
        _, out = trimmer.trim(
            images=imgs, trim_frames=22,
            audio={"waveform": wav, "sample_rate": sr}, fps=24.0,
            match_tail=True)
        got = int(out["waveform"].shape[-1])
        assert got == want, (f, direction, got, want)
    print("match_tail check: long tail trimmed, short tail padded, all "
          "three residues land on the exact sample count")

    import logging as _logging

    class _Catcher(_logging.Handler):
        def __init__(self):
            _logging.Handler.__init__(self)
            self.msgs = []

        def emit(self, record):
            self.msgs.append(record.getMessage())

    # Ref2VA: the graph's reference blocks are left alone entirely
    existing = [
        {"kind": "image", "latent_h": 8, "latent_w": 12},
        {"kind": "audio", "ref_audio_t": 9},
    ]
    r2v_cond = [["c", {"minimax_refs": [dict(r) for r in existing]}]]
    run(conditioning=r2v_cond, latent=target, context_length="22",
        context_latent=prev)
    assert [r["kind"] for r in captured["minimax_refs"]] == ["image",
                                                            "audio"]
    print("R2V path: incoming references untouched")

    # keyframes already on the conditioning: a last-frame anchor is kept,
    # one inside the held head is dropped, incoming sound-only keyframes
    # are dropped (the held sound decides how this clip's sound starts),
    # and one past this clip's end is refused
    up_kf = [{"resolved_frame_index": 0, "latent": "FF"},
             {"resolved_frame_index": frames - 1, "latent": "LF"},
             {"resolved_frame_index": 30, "audio_latent": "AA"}]
    fl_cond = [["c", {"minimax_keyframes": [dict(k) for k in up_kf]}]]
    catcher = _Catcher()
    nodes._LOG.addHandler(catcher)
    try:
        run(conditioning=fl_cond, latent=target, context_length="22",
            context_latent=prev)
    finally:
        nodes._LOG.removeHandler(catcher)
    merged = captured["minimax_keyframes"]
    assert [k["latent"] for k in merged] == ["LF"], merged
    assert merged[0] is not fl_cond[0][1]["minimax_keyframes"][1], \
        "the caller's dict was passed through by reference"
    assert any("dropped 1 keyframe anchor" in m for m in catcher.msgs)
    assert any("dropped 1 audio keyframe" in m for m in catcher.msgs)
    bad_cond = [["c", {"minimax_keyframes": [
        {"resolved_frame_index": frames + 17, "latent": "LF"}]}]]
    try:
        run(conditioning=bad_cond, latent=target, context_length="22",
            context_latent=prev)
    except ValueError as e:
        assert "only %d frames" % frames in str(e), str(e)
    else:
        raise AssertionError("out-of-range anchor did not refuse")
    print("keyframes: last-frame anchor kept, head anchor and incoming "
          "sound dropped with a warning, out-of-range anchor refused")

    # save -> load -> context_latent roundtrip across "runs"
    import time
    saver = nodes.MiniMaxH3MotionContextSaveLatent()
    loader = nodes.MiniMaxH3MotionContextLoadLatent()

    def _save(*a, **k):
        return saver.save(*a, **k)["result"]

    def _same_file(a, b):
        # %TEMP% can differ from its realpath by casing, a short (8.3) name
        # or a junction, so compare what both resolve to
        def norm(p):
            return os.path.normcase(os.path.realpath(p))
        return norm(a) == norm(b)

    (p1,) = _save(prev, "h3_context/clip")
    time.sleep(0.02)
    prev2 = {"samples": Nested([
        prev["samples"].parts[0],
        T(prev["samples"].parts[1].a * 2.0),  # distinguishable content
    ])}
    (p2,) = _save(prev2, "h3_context/clip")
    assert p1 != p2
    loaded = loader.load(p2, clip_index=1)[0]  # specific file
    parts = loaded["samples"]
    assert isinstance(parts, list) and len(parts) == 2
    _, _, lat3, _ = run(conditioning=[["c", {}]], latent=target,
                        context_length="22", context_latent=loaded)
    got = float(lat3["samples"].unbind()[1].a[0, 0, 0, 36])
    want = float(prev2["samples"].parts[1].a[0, 0, 0, -1])
    assert got == want, (got, want)
    ic1 = loader.IS_CHANGED(p2, clip_index=1)
    # cache keys on the real file: "<path>:<mtime_ns>:owned"
    assert isinstance(ic1, str) and ic1.endswith(":owned"), ic1
    assert _same_file(ic1.rsplit(":", 2)[0], p2), (ic1, p2)
    assert loader.IS_CHANGED("h3_context", clip_index=0) == "disabled"
    empty = loader.load("h3_context", clip_index=0)[0]
    assert empty is None
    print("save/load roundtrip: file loaded and held, "
          "index 0 is first-clip/no-context")

    # retry safety with indexed slots: generating clip 3, re-rolling it
    # must overwrite slot 3 and always load slot 2, never its own save
    prevA = {"samples": Nested([prev["samples"].parts[0],
                                T(np.full((1, 32, 2, audio_t), 7.0,
                                          dtype=np.float32))])}
    prevB1 = {"samples": Nested([prev["samples"].parts[0],
                                 T(np.full((1, 32, 2, audio_t), 8.0,
                                           dtype=np.float32))])}
    prevB2 = {"samples": Nested([prev["samples"].parts[0],
                                 T(np.full((1, 32, 2, audio_t), 9.0,
                                           dtype=np.float32))])}
    (pa,) = _save(prevA, "h3_context/clip", clip_index=2)   # clip 2 ok
    assert pa.endswith("_00002.safetensors"), pa  # natural slot name
    time.sleep(0.02)
    (pb1,) = _save(prevB1, "h3_context/clip", clip_index=3)  # clip 3 try 1
    time.sleep(0.02)
    (pb2,) = _save(prevB2, "h3_context/clip", clip_index=3)  # re-roll
    assert pb1 == pb2 and pa != pb1  # re-roll overwrote its own slot
    # generating clip 3, continuing FROM clip 2: loader index is 2, literally
    l3 = loader.load("h3_context", clip_index=2)[0]
    got = float(l3["samples"][1].a[0, 0, 0, 0])
    assert got == 7.0, got  # clip 2's latent, NOT the rejected attempt (8/9)
    # index 0 is first-clip/no-context: it must not pick up the reject
    lnew = loader.load("h3_context", clip_index=0)[0]
    assert lnew is None
    # asking for a slot that was never saved says so plainly
    try:
        loader.load("h3_context", clip_index=7)
    except FileNotFoundError as e:
        assert "no saved latent for clip 7" in str(e)
    else:
        raise AssertionError("missing slot did not refuse")
    # an auto-numbered near-miss (trailing underscore) is never matched,
    # and the error explains the rename
    (pauto,) = _save(prevA, "h3_context/clip", clip_index=0)
    assert pauto.endswith("_.safetensors"), pauto
    import re as _re
    runno = int(_re.search(r"_(\d{5})_\.safetensors$", pauto).group(1))
    try:
        loader.load("h3_context", clip_index=runno)
    except FileNotFoundError as e:
        assert "trailing underscore" in str(e) and "rename" in str(e), str(e)
    else:
        raise AssertionError("auto-numbered file was matched by index")
    print("indexed slots: re-roll overwrites its slot, loads previous "
          "clip's latent; auto mode confirmed to return the reject")

    import shutil
    td = os.path.join(outdir, "clear_test")
    os.makedirs(td)
    try:
        open(os.path.join(td, "clip_00001.safetensors"), "wb").close()
        open(os.path.join(td, "clip_00002.safetensors"), "wb").close()
        open(os.path.join(td, "hero_take.safetensors"), "wb").close()
        open(os.path.join(td, "keep_me.txt"), "w").write("x")
        assert nodes._clip_slot_exists(td, 1)
        assert nodes._clip_slot_exists(td, 2)
        assert not nodes._clip_slot_exists(td, 3)
        assert not nodes._clip_slot_exists("brand_new_chain", 1)
        for invalid in ("", ".", outdir, indir, os.path.join(td, "keep_me.txt"),
                        os.path.join(td, "clip_00001.safetensors")):
            try:
                nodes._clear_clip_slots(invalid)
            except ValueError:
                pass
            else:
                raise AssertionError("Clear accepted a non-folder target: %r" % invalid)
        from unittest.mock import patch
        for operation, call in (("listdir", nodes._clip_slot_exists),
                                ("remove", nodes._clear_clip_slots)):
            with patch.object(os, operation, side_effect=PermissionError("locked")):
                try:
                    call(td)
                except PermissionError:
                    pass
                else:
                    raise AssertionError("Chain ignored failed " + operation)
        n = nodes._clear_clip_slots(td)
        assert n == 2, n
        assert not nodes._clip_slot_exists(td, 1)
        assert os.path.exists(os.path.join(td, "keep_me.txt"))
        assert os.path.exists(os.path.join(td, "hero_take.safetensors"))
    finally:
        shutil.rmtree(td)
    print("reset clear: numbered slots gone, custom names left alone")

    # Save reports its file like stock Save Latent (ui.latents), so an
    # HTTP client can find it in /history and fetch it through /view
    out = saver.save(prevA, "calliope/p7_c3", clip_index=1)
    (ps,) = out["result"]
    assert out["ui"] == {"latents": [{"filename": "p7_c3_00001.safetensors",
                                      "subfolder": "calliope",
                                      "type": "output"}]}, out["ui"]
    assert _same_file(ps, os.path.join(outdir, "calliope",
                                       "p7_c3_00001.safetensors"))
    top = saver.save(prevA, "toplevel", clip_index=1)["ui"]["latents"][0]
    assert top["subfolder"] == "" and \
        top["filename"] == "toplevel_00001.safetensors", top
    deep = saver.save(prevA, "a/b/c", clip_index=1)["ui"]["latents"][0]
    assert deep["subfolder"] == "a/b", deep  # forward slashes, relative
    print("save ui: ui.latents names the file relative to output/")

    # folder="input": one uploaded file, same containment rule as output.
    # (The fake safetensors file holds a pointer to its .npz, so a copy of
    # it is a faithful "upload".)
    up = os.path.join(indir, "calliope_p7_c3.safetensors")
    shutil.copy(ps, up)
    li = loader.load("calliope_p7_c3.safetensors", clip_index=1,
                     folder="input")[0]
    assert float(li["samples"][1].a[0, 0, 0, 0]) == 7.0
    ici = loader.IS_CHANGED("calliope_p7_c3.safetensors", clip_index=1,
                            folder="input")
    assert _same_file(ici.rsplit(":", 2)[0], up), ici
    # index 0 still loads nothing, even when the file exists
    none_in = loader.load("calliope_p7_c3.safetensors", clip_index=0,
                          folder="input")[0]
    assert none_in is None
    assert loader.IS_CHANGED("calliope_p7_c3.safetensors", clip_index=0,
                             folder="input") == "disabled"
    # containment: no escaping input/, no absolute path elsewhere, and an
    # output-folder file is not reachable through input mode
    outside = os.path.join(os.path.dirname(indir), "x.safetensors")
    for bad in ("..\\x.safetensors", "../x.safetensors", outside, ps, ""):
        try:
            loader.load(bad, clip_index=1, folder="input")
        except FileNotFoundError as e:
            assert "input folder" in str(e), (bad, str(e))
        else:
            raise AssertionError("input mode loaded %r" % bad)
        ic_bad = loader.IS_CHANGED(bad, clip_index=1, folder="input")
        assert ic_bad != ic_bad, (bad, ic_bad)  # NaN: never cached
    # a folder is never a file in input mode
    os.makedirs(os.path.join(indir, "sub"))
    try:
        loader.load("sub", clip_index=1, folder="input")
    except FileNotFoundError:
        pass
    else:
        raise AssertionError("input mode loaded a folder")
    try:
        loader.load("calliope_p7_c3.safetensors", clip_index=1, folder="temp")
    except ValueError as e:
        assert "folder must be one of" in str(e), str(e)
    else:
        raise AssertionError("unknown folder accepted")
    # the default stays output/: the uploaded name is not found there
    try:
        loader.load("calliope_p7_c3.safetensors", clip_index=1)
    except FileNotFoundError:
        pass
    else:
        raise AssertionError("default folder read from input/")
    # the new widget is optional and last, so saved graphs keep positions
    it = nodes.MiniMaxH3MotionContextLoadLatent.INPUT_TYPES()
    assert list(it["required"]) == ["latent_path", "clip_index"]
    assert list(it["optional"]) == ["stock_format", "folder"]
    assert it["optional"]["folder"][0] == ["output", "input"]
    assert it["optional"]["folder"][1]["default"] == "output"
    print("input folder: uploaded file loads, index 0 loads nothing, "
          "escapes and outside paths refused")

    # Save Latent records the conditioning and the LoRAs for Chain Upscale
    written = {}
    real_write = nodes._write_safetensors

    def watching(path, tensors, metadata=None):
        written[path] = (sorted(tensors), dict(metadata or {}))
        return real_write(path, tensors, metadata)
    nodes._write_safetensors = watching
    sys.modules["folder_paths"].get_full_path = lambda kind, name: None
    cond = [[T(np.arange(12, dtype=np.float32).reshape(1, 3, 4)),
             {"minimax_keyframes": [], "size": (64, 96)}]]
    graph = {
        "1": {"class_type": "UNETLoader", "inputs": {}},
        "2": {"class_type": "LoraLoaderModelOnly",
              "inputs": {"model": ["1", 0], "lora_name": "a.safetensors",
                         "strength_model": 0.8}},
        "3": {"class_type": "KSampler",
              "inputs": {"model": ["2", 0], "positive": ["4", 0]}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": "x"}},
        "9": {"class_type": "MiniMaxH3MotionContextSaveLatent",
              "inputs": {"latent": ["3", 0]}},
    }
    (pr,) = saver.save(prevA, "rec/clip", clip_index=1, conditioning=cond,
                       graph=graph, unique_id="9")["result"]
    keys, labels = written[pr]
    assert keys == ["audio", "cond.0", "video"], keys
    assert "conditioning" in labels and \
        labels["loras_text"] == "a 0.80", labels
    # an unreadable LoRA loader does not stop the save; it is recorded
    graph["2"]["inputs"]["strength_model"] = ["5", 0]
    (pr,) = saver.save(prevA, "rec/clip", clip_index=2, graph=graph,
                       unique_id="9")["result"]
    keys, labels = written[pr]
    assert keys == ["audio", "video"] and "loras" not in labels and \
        "could not be read" in labels["loras_problem"], labels
    # something that cannot be stored stops the save before writing
    try:
        saver.save(prevA, "rec/clip", clip_index=3,
                   conditioning=[[T(np.zeros(2)), {"x": object()}]])
    except ValueError as e:
        assert "['x']" in str(e), str(e)
    else:
        raise AssertionError("an unstorable conditioning was saved")
    assert not any("_00003" in p for p in written)
    it = nodes.MiniMaxH3MotionContextSaveLatent.INPUT_TYPES()
    assert list(it["optional"])[-1] == "conditioning" and \
        it["hidden"] == {"graph": "DYNPROMPT", "unique_id": "UNIQUE_ID"}
    nodes._write_safetensors = real_write
    print("record: Save Latent stores the conditioning and the LoRAs, "
          "notes LoRAs it cannot read, and refuses what it cannot store")

    print("smoke test passed")


if __name__ == "__main__":
    main()
