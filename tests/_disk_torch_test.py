"""Compare the disk decode and the tiled upscale against stock behavior.

Both are used by H3 Chain Upscale; the decode is also H3 Disk Decode.

Needs ComfyUI's Python and torch. Uses small fake networks, so no
checkpoints or GPU. Run from the ComfyUI folder, for example:

    C:\\ComfyUI_portable\\python_embeded\\python.exe C:\\ComfyUI_portable\\ComfyUI\\custom_nodes\\ComfyUI-H3-Motion-Context\\tests\\_disk_torch_test.py

with C:\\ComfyUI_portable\\ComfyUI as the current folder.
"""

import os
import sys
import tempfile
import types
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from PIL import Image

ROOT = os.getcwd()
_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from comfy.ldm.minimax.vae import MiniMaxH3VideoVAE  # noqa: E402

# Load as a package so the relative import of tile_plan works whatever
# the folder is called, without running the pack's __init__.
pkg = types.ModuleType("h3mc_pkg")
pkg.__path__ = [_PKG_DIR]
pkg.__file__ = os.path.join(_PKG_DIR, "__init__.py")
sys.modules["h3mc_pkg"] = pkg
import h3mc_pkg.disk_upscale as nodes  # noqa: E402


class FakeVAE(MiniMaxH3VideoVAE):
    def __init__(self):
        nn.Module.__init__(self)
        self.vae_ratio = 16
        self.vae_ratio_t = 4
        self.clip_length = 17
        self.token_drop = 3
        self.frame_pre_padding = 3
        self.tokens_chunk_size = 5
        self.token_overlap = 2
        self.frame_overlap = 5
        self.still_frame = None
        self.noncausal = False
        self.tiling = True
        self.tile_size = 256
        self.tile_overlap_min = 64
        self.decoder = SimpleNamespace(out_channels=3)
        self.latents_mean = torch.zeros(24)
        self.latents_std = torch.ones(24)
        self.pixel_mean = torch.zeros(1, 3, 1, 1, 1)
        self.pixel_std = torch.ones(1, 3, 1, 1, 1)

    def _decode_pixels(self, z):
        size = (z.shape[2] * 4, z.shape[3] * 16, z.shape[4] * 16)
        return F.interpolate(z[:, :3], size=size, mode="nearest")


def make_latent():
    torch.manual_seed(1)
    coarse = torch.rand(1, 24, 12, 6, 8)
    return F.interpolate(coarse, size=(37, 24, 40), mode="trilinear",
                         align_corners=False)


def test_chunk_matches_stock_tiling():
    model = FakeVAE()
    clip = make_latent()[:, :, :7]
    stock = model.tiled_decode(clip)
    ours = nodes._decode_chunk_to_ram(model, clip, torch.device("cpu"),
                                      torch.float32)
    assert torch.allclose(stock, ours, atol=1e-5), "tile decode differs"


def run_disk(model, latent, folder, trim):
    wrapper = SimpleNamespace(
        first_stage_model=model, device=torch.device("cpu"),
        vae_dtype=torch.float32, prepare_decode=lambda shape: 1)
    return nodes._decode_video_to_disk(wrapper, latent, folder, trim)


def load(folder, count):
    return np.stack([
        np.asarray(Image.open(nodes._frame_path(folder, i)))
        for i in range(count)])


def test_disk_matches_stock_decode_and_resume():
    model = FakeVAE()
    latent = make_latent()
    stock = model.decode(latent)
    stock = stock.mul(255).add(0.5).clamp(0, 255).to(torch.uint8)
    stock = stock[0].permute(1, 2, 3, 0).numpy()
    assert stock.shape[0] == 124
    for trim in (0, 22):
        with tempfile.TemporaryDirectory() as folder:
            kept = run_disk(model, latent, folder, trim)
            assert kept == 124 - trim
            first = load(folder, kept)
            assert np.array_equal(first, stock[trim:]), "frames differ"
            for keep in (0, 5, 17, 40, 60, 100, kept - 1):
                for index in range(keep, kept):
                    os.remove(nodes._frame_path(folder, index))
                run_disk(model, latent, folder, trim)
                assert np.array_equal(load(folder, kept), first), keep


class FakeSolDecoder:
    block = 5
    out_channels = 3
    frames_to_trim = 3

    def iter_decode(self, z):
        first = 0
        for start in range(0, z.shape[2], self.block):
            part = z[:, :3, start:start + self.block]
            size = (part.shape[2] * 4, z.shape[3] * 16, z.shape[4] * 16)
            pixels = F.interpolate(part, size=size, mode="nearest")
            pixels = pixels[:, :, self.frames_to_trim:]
            yield first, pixels
            first += pixels.shape[2]


class FakeSolVAE(FakeVAE):
    def __init__(self):
        super().__init__()
        self.noncausal = True
        self.decoder = FakeSolDecoder()
        self.post_quant_conv = lambda z: z


def test_sol_vae_writes_every_frame_and_resumes():
    model = FakeSolVAE()
    latent = make_latent()
    stock = torch.cat([part for _, part in model.decoder.iter_decode(latent)],
                      dim=2)
    stock = stock.clamp(0, 1).mul(255).add(0.5).clamp(0, 255).to(torch.uint8)
    stock = stock[0].permute(1, 2, 3, 0).numpy()
    assert stock.shape[0] == 124
    for trim in (0, 22):
        with tempfile.TemporaryDirectory() as folder:
            kept = run_disk(model, latent, folder, trim)
            assert kept == 124 - trim
            first = load(folder, kept)
            assert np.array_equal(first, stock[trim:]), "frames differ"
            for index in range(40, kept):
                os.remove(nodes._frame_path(folder, index))
            run_disk(model, latent, folder, trim)
            assert np.array_equal(load(folder, kept), first)


def test_resume_requires_matching_video_vae():
    model = FakeVAE()
    model.register_buffer("weight", torch.ones(4))
    vae = SimpleNamespace(first_stage_model=model, vae_dtype=torch.float32)
    latent = {"samples": SimpleNamespace(
        is_nested=True, tensors=(torch.zeros(1, 24, 2, 2, 2),
                                 torch.zeros(1, 32, 2, 2)))}
    node = nodes.MiniMaxH3DiskDecode()

    def interrupted(vae, video, folder, trim):
        with open(nodes._frame_path(folder, 0), "wb") as f:
            f.write(b"first frame")
        raise InterruptedError

    with tempfile.TemporaryDirectory() as root, \
            patch.object(nodes.folder_paths, "get_output_directory", return_value=root), \
            patch.object(nodes, "_decode_video_to_disk", interrupted), \
            patch.dict(sys.modules, {"comfy_api.input_impl": SimpleNamespace(
                VideoFromFile=None)}):
        for _ in range(2):
            try:
                node.decode(latent, vae, "resume")
            except InterruptedError:
                pass
            model.weight = model.weight.clone()  # identical reload
        model.weight[0] += 1
        for other in (model, FakeSolVAE()):
            vae.first_stage_model = other
            try:
                node.decode(latent, vae, "resume")
            except ValueError as error:
                assert "video VAE" in str(error)
            else:
                raise AssertionError("mixed video VAEs in one frame set")


def test_tiled_upscale_is_seamless_on_a_fake_model():
    def model(x, scale, target_size):
        return F.interpolate(x, size=target_size, mode="trilinear",
                             align_corners=False)

    module = SimpleNamespace(
        _make_norm_tensors=lambda device, dtype: (
            torch.zeros(1, 24, 1, 1, 1, device=device, dtype=dtype),
            torch.ones(1, 24, 1, 1, 1, device=device, dtype=dtype)))
    video = make_latent()
    for out_h, out_w in ((96, 160), (30, 50), (58, 94)):
        whole = model(video, 1.0, (37, out_h, out_w))
        tiled = nodes._upscale_tiled(video, out_h, out_w, 16, module, model,
                                     torch.device("cpu"))
        assert tiled.shape == whole.shape
        worst = (tiled - whole).abs().max().item()
        assert worst < 0.08, "seam error %.4f" % worst


def test_node_ids():
    assert set(nodes.NODE_CLASS_MAPPINGS) == {"MiniMaxH3DiskDecode"}


if __name__ == "__main__":
    for name, value in list(globals().items()):
        if name.startswith("test_"):
            value()
            print("ok", name)
    print("disk torch test passed")
