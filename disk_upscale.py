"""Tiled latent upscale and disk decode for H3 clips.

upscale_video runs the H3 3D latent upscaler in overlapping tiles and
time windows, sized from free VRAM, so a large upscale fits on a small
card. H3 Chain Upscale uses it; it is not a node of its own.

H3 Disk Decode writes each finished frame to disk as soon as it is
decoded, then builds the MP4 from those files, at 24 fps or, with a
made-up frame between each pair, 48 (frame_smooth.py). A stock VAE Decode
holds every frame in RAM first; at 4x one 124-frame clip needs about
25 GB. An
interrupted decode picks up where it stopped. H3 Chain Upscale uses the
same decode and MP4 writer.

The upscaler code is reused from an installed Comfyui-MMH3-UltimateUpscale,
and the tile decoding helpers come from ComfyUI's H3 VAE. Neither is copied
or patched.
"""

import concurrent.futures
import glob
import hashlib
import json
import logging
import os
import re
import sys
from fractions import Fraction

import comfy.model_management as mm
import comfy.nested_tensor
import comfy.utils
import folder_paths
import numpy as np
import torch
from PIL import Image

from .safe_paths import shown
from . import frame_smooth
from .upscale_plan import fingerprint
from .video_out import write_video as write_mp4  # noqa: F401  (re-exported)
from .tile_plan import (
    axis_tiles,
    decode_resume_chunk,
    fit_audio_samples,
    output_span,
    overlap_for_tile,
    smaller_tile,
    target_size,
    temporal_windows,
    tile_for_free_memory,
)

_LOG = logging.getLogger("h3_motion_context")

FPS = 24
PRECISION = "fp16"
ROOT_FOLDER = "h3_disk_decode"
PNG_LEVEL = 1
CODECS = ("libx264", "libx265")
PRESETS = ("ultrafast", "superfast", "veryfast", "faster", "fast", "medium",
           "slow", "slower", "veryslow")
PIXEL_FORMATS = ("yuv420p", "yuv420p10le", "yuv444p", "yuv444p10le")
AUDIO_BITRATES = ("128", "192", "256", "320")
COLOR_PARAMS = "colorprim=bt709:transfer=bt709:colormatrix=bt709"
ENCODE_THREADS = 4
SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]+$")
VAE_METHODS = (
    "split_tiles",
    "blend",
    "_decode_tile_row",
    "_decode_temporal_chunks",
    "_finalize_pixels",
    "decode_output_shape",
)
UPSCALER_FUNCTIONS = (
    "_LatentResizer3D",
    "load_upscale_model",
    "unload_upscale_model",
    "_make_norm_tensors",
)

UPSCALE = "h3_motion_context: chain upscale"
DECODE = "h3_motion_context: disk decode"


def _streams(latent, who):
    if latent is None:
        raise ValueError(
            "%s: no latent. H3 Motion Context Load Latent returns nothing "
            "at clip_index 0." % who)
    samples = latent.get("samples")
    if isinstance(samples, (list, tuple)):
        raise ValueError(
            "%s: turn on stock_format on H3 Motion Context Load Latent."
            % who)
    if not getattr(samples, "is_nested", False) or len(samples.tensors) != 2:
        raise ValueError("%s: expected an H3 video+audio latent." % who)
    video, audio = samples.tensors
    if video.ndim != 5 or video.shape[0] != 1 or video.shape[1] != 24:
        raise ValueError(
            "%s: expected video [1,24,T,H,W], got %s"
            % (who, tuple(video.shape)))
    if audio.ndim != 4 or audio.shape[0] != 1 or audio.shape[1] != 32:
        raise ValueError(
            "%s: expected audio [1,32,2,T], got %s"
            % (who, tuple(audio.shape)))
    return video, audio


# ===========================================================================
# tiled latent upscale
# ===========================================================================

def _upscaler_module():
    """Find the upscaler code inside MMH3 Ultimate Upscale.

    Releases keep it in different files, so match on what the module holds.
    Reading __dict__ directly keeps lazy modules from importing themselves.
    """
    for module in list(sys.modules.values()):
        contents = getattr(module, "__dict__", None)
        if isinstance(contents, dict) and all(
                callable(contents.get(name)) for name in UPSCALER_FUNCTIONS):
            return module
    raise RuntimeError(
        "%s: the H3 3D upscaler code was not found. Install or update "
        "Comfyui-MMH3-UltimateUpscale." % UPSCALE)


def _ramp(ramp_size, rising, device):
    positions = torch.arange(1, ramp_size + 1, device=device,
                             dtype=torch.float32)
    weights = 0.5 * (1.0 - torch.cos(torch.pi * positions / (ramp_size + 1)))
    return weights if rising else torch.flip(weights, (0,))


def _axis_weight(length, start, total, ramp_size, device):
    weight = torch.ones(length, device=device, dtype=torch.float32)
    ramp_size = min(ramp_size, length)
    if start > 0 and ramp_size > 0:
        weight[:ramp_size] *= _ramp(ramp_size, True, device)
    if start + length < total and ramp_size > 0:
        weight[-ramp_size:] *= _ramp(ramp_size, False, device)
    return weight


def _upscale_tiled(video, out_h, out_w, tile, module, model, device):
    _, channels, total_t, height, width = video.shape
    scale_h = out_h / height
    scale_w = out_w / width
    scale = (scale_h + scale_w) / 2.0
    overlap = overlap_for_tile(tile)
    rows = axis_tiles(height, tile, overlap)
    cols = axis_tiles(width, tile, overlap)
    windows = temporal_windows(total_t)
    output = torch.zeros((1, channels, total_t, out_h, out_w),
                         dtype=torch.float32)
    weights = torch.zeros((1, 1, total_t, out_h, out_w), dtype=torch.float32)
    mean, std = module._make_norm_tensors(device, torch.float16)
    progress = comfy.utils.ProgressBar(len(windows) * len(rows) * len(cols))
    ramp_h = max(1, int(overlap * scale_h))
    ramp_w = max(1, int(overlap * scale_w))
    th = min(tile, height)
    tw = min(tile, width)

    for t0, t1 in windows:
        for r0 in rows:
            r_first, r_last = output_span(r0, th, height, out_h)
            for c0 in cols:
                mm.throw_exception_if_processing_interrupted()
                c_first, c_last = output_span(c0, tw, width, out_w)
                piece = video[:, :, t0:t1, r0:r0 + th, c0:c0 + tw]
                piece = piece.to(device=device, dtype=torch.float16)
                with torch.inference_mode():
                    piece = piece.sub(mean).div(std)
                    result = model(
                        piece,
                        scale=scale,
                        target_size=(t1 - t0, r_last - r_first,
                                     c_last - c_first),
                    )
                    result = result.mul(std).add(mean)
                result = result.to(device="cpu", dtype=torch.float32)

                time_weight = _axis_weight(t1 - t0, t0, total_t, 5, "cpu")
                height_weight = _axis_weight(r_last - r_first, r_first, out_h,
                                             ramp_h, "cpu")
                width_weight = _axis_weight(c_last - c_first, c_first, out_w,
                                            ramp_w, "cpu")
                mask = (time_weight[:, None, None]
                        * height_weight[None, :, None]
                        * width_weight[None, None, :])[None, None]
                output[:, :, t0:t1, r_first:r_last,
                       c_first:c_last] += result * mask
                weights[:, :, t0:t1, r_first:r_last,
                        c_first:c_last] += mask
                del piece, result
                progress.update(1)

    return output / weights.clamp(min=1e-8)


def upscale_list():
    """Upscaler checkpoints in models/latent_upscale_models."""
    return [name for name in folder_paths.get_filename_list(
        "latent_upscale_models")
        if name.lower().endswith((".safetensors", ".sft"))]


def upscale_video(video, model_name, scale):
    """Upscale an H3 video latent [1,24,T,H,W] in tiles sized from free VRAM.

    The size snaps to H3's 32 pixel grid. Tiles that run out of VRAM are
    retried smaller. Returns the upscaled video latent in the input dtype.
    """
    scale = float(scale)
    if not 1.0 < scale <= 4.0:
        raise ValueError("%s: scale must be above 1.00 and at most 4.00."
                         % UPSCALE)
    height, width = int(video.shape[3]), int(video.shape[4])
    out_h, out_w = target_size(height, scale), target_size(width, scale)
    if (out_h, out_w) == (height, width):
        raise ValueError(
            "%s: scale %.2f rounds back to %dx%d on the 32 pixel grid."
            % (UPSCALE, scale, width * 16, height * 16))
    _LOG.info("%s: %.2fx, %dx%d to %dx%d", UPSCALE, scale, width * 16,
              height * 16, out_w * 16, out_h * 16)
    module = _upscaler_module()
    device = mm.get_torch_device()
    # the graphics card for the upscaler; a Dynamic VRAM model keeps its
    # RAM copy, so the next clip does not read it from disk again
    from .vram import free_vram_keep_ram
    free_vram_keep_ram()
    tile = tile_for_free_memory(mm.get_free_memory(device), scale)
    model = module.load_upscale_model(model_name, device, PRECISION)

    try:
        upscaled = None
        while upscaled is None:
            try:
                upscaled = _upscale_tiled(
                    video, out_h, out_w, tile, module, model, device)
            except mm.OOM_EXCEPTION:
                next_tile = smaller_tile(tile)
                if next_tile is None:
                    raise
                _LOG.warning(
                    "%s: tile %d ran out of VRAM, retrying at %d.",
                    UPSCALE, tile, next_tile)
                tile = next_tile
            # outside the except block, so the failed attempt's tensors
            # are released before the cache is emptied
            mm.soft_empty_cache()
    finally:
        module.unload_upscale_model(model_name, device, PRECISION)
        mm.soft_empty_cache()
    return upscaled.to(dtype=video.dtype)


# ===========================================================================
# disk decode
# ===========================================================================

def _sanitized_name(name):
    name = (name or "").strip()
    if not SAFE_NAME.fullmatch(name) or name in (".", ".."):
        raise ValueError(
            "%s: output_name may only use letters, numbers, dots, dashes "
            "and underscores." % DECODE)
    return name


def _latent_id(video, audio, trim_frames):
    digest = hashlib.sha256()
    digest.update(str(tuple(video.shape)).encode())
    digest.update(video.float().cpu().numpy().tobytes())
    digest.update(audio.float().cpu().numpy().tobytes())
    digest.update(str(int(trim_frames)).encode())
    return digest.hexdigest()


def _video_vae_id(vae):
    """Stable across reloads. Stock and Sol share a wrapper and can even
    share a model class. Include the decoder, its normalization and a small
    sample of each weight, not a copy of the whole VAE."""
    model = getattr(vae, "first_stage_model", vae)
    state = model.state_dict() if hasattr(model, "state_dict") else {}
    return fingerprint({
        "model": model,
        "decoder": getattr(model, "decoder", None),
        "dtype": str(getattr(vae, "vae_dtype", None)),
        "config": {k: getattr(model, k, None) for k in (
            "noncausal", "tile_size", "tile_overlap_min", "tokens_chunk_size",
            "token_overlap", "latents_mean", "latents_std", "pixel_mean",
            "pixel_std")},
        "weights": {k: v for k, v in state.items()
                    if not k.startswith(("encoder.", "quant_conv."))},
    }, head=256)


def _prepare_folder(frames_dir, manifest_path, manifest):
    os.makedirs(frames_dir, exist_ok=True)
    existing = None
    if os.path.isfile(manifest_path):
        with open(manifest_path, "r", encoding="utf-8") as handle:
            existing = json.load(handle)
        if not isinstance(existing, dict) or dict(
                existing, video_vae_id=manifest["video_vae_id"]) != manifest:
            raise ValueError(
                "%s: this output_name belongs to a different clip. Use a "
                "new name or delete %s."
                % (DECODE, os.path.dirname(manifest_path)))
    if existing != manifest:
        # With no record, or one too old to name the VAE, nothing says
        # which VAE made the PNGs there. An empty folder is fine to use.
        with os.scandir(frames_dir) as entries:
            if any(e.name.lower().endswith(".png") for e in entries):
                raise ValueError(
                    "%s: the saved frames were made with a different or "
                    "unknown video VAE. Use a new output_name or delete %s."
                    % (DECODE, os.path.dirname(manifest_path)))
        temp_path = manifest_path + ".tmp"
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, indent=2)
        os.replace(temp_path, manifest_path)
    for stale in glob.glob(os.path.join(frames_dir, "*.tmp")):
        os.remove(stale)


def _frame_path(frames_dir, index):
    return os.path.join(frames_dir, "%08d.png" % index)


def _saved_frames(frames_dir, total):
    count = 0
    while count < total and os.path.isfile(_frame_path(frames_dir, count)):
        count += 1
    return count


def _write_png(array, path):
    temp_path = path + ".tmp"
    Image.fromarray(array).save(
        temp_path, format="PNG", compress_level=PNG_LEVEL)
    os.replace(temp_path, path)


def _decode_chunk_to_ram(model, latent, device, dtype):
    height = latent.shape[-2] * model.vae_ratio
    width = latent.shape[-1] * model.vae_ratio
    y_idx, y_len, y_overlap = model.split_tiles(height)
    x_idx, x_len, x_overlap = model.split_tiles(width)
    canvas = None
    strip = None
    out_y = 0

    for i, (y_start, y_size) in enumerate(zip(y_idx, y_len)):
        z_start = y_start // model.vae_ratio
        z_size = y_size // model.vae_ratio
        row = latent[..., z_start:z_start + z_size, :].to(
            device=device, dtype=dtype)
        tiles = model._decode_tile_row(row, x_idx, x_len)
        new_strip = None
        left_tail = None
        out_x = 0

        for j in range(len(x_idx)):
            tile = next(tiles).to(device="cpu", dtype=torch.float32)
            if i > 0:
                tile = model.blend(
                    strip[..., :, x_idx[j]:x_idx[j] + x_len[j]],
                    tile,
                    y_overlap[i - 1],
                    dim=-2,
                )
            if j > 0:
                tile = model.blend(left_tail, tile, x_overlap[j - 1], dim=-1)
            if j < len(x_idx) - 1:
                left_tail = tile[..., :, -x_overlap[j]:].clone()
                tile = tile[..., :, :-x_overlap[j]]
            else:
                left_tail = None
            if canvas is None:
                canvas = torch.empty(*tile.shape[:-2], height, width,
                                     dtype=torch.float32)
            if i < len(y_idx) - 1:
                if new_strip is None:
                    new_strip = torch.empty(*tile.shape[:-2], y_overlap[i],
                                            width, dtype=torch.float32)
                new_strip[..., :, out_x:out_x + tile.shape[-1]] = (
                    tile[..., -y_overlap[i]:, :])
                tile = tile[..., :-y_overlap[i], :]
            canvas[..., out_y:out_y + tile.shape[-2],
                   out_x:out_x + tile.shape[-1]].copy_(tile)
            tile_height = tile.shape[-2]
            out_x += tile.shape[-1]
            del tile
        strip = new_strip
        out_y += tile_height
        del row, tiles
    return canvas


_BAD_FRAMES_WARNED = set()


def _warn_if_bad(pixels, frames_dir):
    """Say so, once per folder, when decoded frames hold NaN or Inf.

    They are clamped to black or white on the way to disk, which hides the
    real problem: latents broken upstream, most often by an attention
    backend that does not suit H3. Same check as Video Oasis Viewer's.
    """
    if frames_dir in _BAD_FRAMES_WARNED or bool(torch.isfinite(pixels).all()):
        return
    _BAD_FRAMES_WARNED.add(frames_dir)
    _LOG.warning(
        "%s: the decoded frames in %s hold NaN or Inf values, so the latents "
        "were broken before decoding (check for an attention backend that "
        "does not suit H3). They are clamped on the way to disk; this video "
        "is not trustworthy.", DECODE, frames_dir)


def _save_frames(pool, model, part, position, total, skip_below, frames_dir,
                 trim_frames):
    """Write the frames of one decoded part. Returns how many it held."""
    frames = min(int(part.shape[2]), total - position)
    if frames <= 0:
        return 0
    if position + frames > skip_below:
        pixels = model._finalize_pixels(part[:, :, :frames])
        _warn_if_bad(pixels, frames_dir)
        pixels = torch.nan_to_num(pixels, nan=0.0, posinf=1.0, neginf=0.0)
        pixels = pixels.mul(255.0).add(0.5).clamp(0, 255)
        pixels = pixels.to(device="cpu", dtype=torch.uint8)
        pixels = pixels[0].permute(1, 2, 3, 0).numpy()
        futures = []
        for offset in range(frames):
            raw_index = position + offset
            if raw_index < skip_below:
                continue
            path = _frame_path(frames_dir, raw_index - trim_frames)
            futures.append(pool.submit(
                _write_png, pixels[offset].copy(), path))
        for future in futures:
            future.result()
    return frames


def _decode_whole_clip(vae, model, latent, frames_dir, trim_frames, total,
                       skip_below):
    """Sol-H3-VAE path. The decoder holds the whole clip in VRAM in one pass.

    It cannot be tiled or chunked, so a stopped run starts this pass again and
    skips the frames already on disk.
    """
    device = vae.device
    dtype = vae.vae_dtype
    blocks = -(-int(latent.shape[2]) // model.decoder.block)
    progress = comfy.utils.ProgressBar(blocks)
    try:
        with concurrent.futures.ThreadPoolExecutor(ENCODE_THREADS) as pool:
            with mm.cuda_device_context(device), torch.inference_mode():
                clip = model.post_quant_conv(
                    latent.to(device=device, dtype=dtype))
                for first, part in model.decoder.iter_decode(clip):
                    mm.throw_exception_if_processing_interrupted()
                    _save_frames(pool, model, part.to(device="cpu",
                                                      dtype=torch.float32),
                                 first, total, skip_below, frames_dir,
                                 trim_frames)
                    del part
                    progress.update(1)
    except mm.OOM_EXCEPTION as error:
        raise RuntimeError(
            "%s: Sol-H3-VAE ran out of VRAM. It decodes the whole %dx%d clip "
            "at once. Load the standard H3 video VAE, which decodes in tiles."
            % (DECODE, int(latent.shape[4]) * 16,
               int(latent.shape[3]) * 16)) from error


def _decode_video_to_disk(vae, video, frames_dir, trim_frames, lead=None):
    """Decode a video latent to PNG frames, dropping the first trim_frames.

    lead, when given, is latent steps decoded in front of the clip and then
    dropped, so the clip's first frames decode with the frames before them
    rather than from a cold start. It has to be a whole number of 1, 4, 4,
    4, 4 cycles (a multiple of 5 steps), so the clip's own steps keep their
    places in the cycle.
    """
    model = vae.first_stage_model
    missing = [name for name in VAE_METHODS if not hasattr(model, name)]
    if missing:
        raise RuntimeError(
            "%s: connect the H3 video VAE. Missing: %s"
            % (DECODE, ", ".join(missing)))
    if not hasattr(vae, "prepare_decode"):
        raise RuntimeError("%s: update ComfyUI." % DECODE)
    if video.shape[2] < 2:
        raise ValueError("%s: stills are not supported." % DECODE)

    latent = video.to(device="cpu", dtype=torch.float32)
    if lead is not None:
        lead_steps = int(lead.shape[2])
        if lead_steps % 5:
            raise ValueError("%s: a lead-in has to be a multiple of 5 latent "
                             "steps, got %d." % (DECODE, lead_steps))
        latent = torch.cat([lead.to(device="cpu", dtype=torch.float32),
                            latent], dim=2)
        trim_frames = int(trim_frames) + 17 * (lead_steps // 5)
    total = int(model.decode_output_shape(latent.shape)[2])
    if trim_frames >= total:
        raise ValueError(
            "%s: trim_frames must be smaller than the %d frame clip."
            % (DECODE, total))
    kept = total - trim_frames
    saved = _saved_frames(frames_dir, kept)
    skip_below = trim_frames + saved
    if saved >= kept:
        return kept

    noncausal = getattr(model, "noncausal", False)
    chunk_tokens = model.tokens_chunk_size + model.token_overlap
    vae.prepare_decode(tuple(latent.shape) if noncausal
                       else (1, 24, chunk_tokens, 16, 64))
    mean = model.latents_mean.view(1, -1, 1, 1, 1).to(
        device="cpu", dtype=torch.float32)
    std = model.latents_std.view(1, -1, 1, 1, 1).to(
        device="cpu", dtype=torch.float32)
    latent = latent * std + mean
    if noncausal:
        _decode_whole_clip(vae, model, latent, frames_dir, trim_frames, total,
                           skip_below)
        return kept

    device = vae.device
    dtype = vae.vae_dtype
    pad_tokens, num_chunks = model._decode_temporal_chunks(latent.shape[2])
    if pad_tokens > 0:
        latent = torch.cat(
            [latent, latent[:, :, -1:].repeat(1, 1, pad_tokens, 1, 1)], dim=2)

    chunk_frames = model.tokens_chunk_size * model.vae_ratio_t
    step = chunk_frames - model.frame_pre_padding
    split_count = int(model.token_drop > 0) + 1
    start_chunk = decode_resume_chunk(skip_below, step)
    position = start_chunk * step
    progress = comfy.utils.ProgressBar(num_chunks - start_chunk)
    dec_overlap = None

    with concurrent.futures.ThreadPoolExecutor(ENCODE_THREADS) as pool:
        def write_part(part):
            nonlocal position
            position += _save_frames(pool, model, part, position, total,
                                     skip_below, frames_dir, trim_frames)

        with mm.cuda_device_context(device), torch.inference_mode():
            for i in range(start_chunk, num_chunks):
                mm.throw_exception_if_processing_interrupted()
                start = i * model.tokens_chunk_size
                clip = latent[:, :, start:start + chunk_tokens]
                decoded = _decode_chunk_to_ram(model, clip, device, dtype)
                for j in range(split_count):
                    begin = j * chunk_frames
                    end = min(begin + chunk_frames, decoded.shape[2])
                    part = decoded[:, :, begin:end]
                    part = part[:, :, model.frame_pre_padding:]
                    if j == 0:
                        if dec_overlap is not None:
                            part = model.blend(dec_overlap, part,
                                               model.frame_overlap, dim=-3)
                            dec_overlap = None
                        write_part(part)
                    else:
                        dec_overlap = part.contiguous()
                if i == num_chunks - 1 and dec_overlap is not None:
                    write_part(dec_overlap)
                    dec_overlap = None
                del decoded, clip, part
                progress.update(1)

    return kept


def _decode_audio(audio_vae, audio, trim_frames, kept_frames):
    decoded = audio_vae.decode(audio).movedim(-1, 1)
    if decoded.ndim != 3 or decoded.shape[1] != 2:
        raise ValueError(
            "%s: connect the H3 audio VAE to audio_vae." % DECODE)
    sample_rate = int(getattr(audio_vae, "audio_sample_rate", 32000))
    cut, want = fit_audio_samples(
        int(decoded.shape[-1]), trim_frames, kept_frames, sample_rate, FPS)
    waveform = decoded[..., cut:]
    have = int(waveform.shape[-1])
    if have > want:
        waveform = waveform[..., :want]
    elif have < want:
        waveform = torch.nn.functional.pad(waveform, (0, want - have))
    return waveform[0].float().cpu(), sample_rate


class MiniMaxH3DiskDecode:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "latent": ("LATENT", {
                    "tooltip": "An H3 latent with sound. From Load Latent, "
                               "turn on stock_format."}),
                "vae": ("VAE", {
                    "tooltip": "The H3 video VAE."}),
                "output_name": ("STRING", {
                    "default": "clip_001",
                    "tooltip": "Name for this clip's folder and file, under "
                               "output/h3_disk_decode. Reusing a name "
                               "resumes that clip."}),
                "trim_frames": ("INT", {
                    "default": 0, "min": 0, "max": 4096,
                    "tooltip": "Frames cut off the front, picture and sound. "
                               "For a chained clip, wire from Motion "
                               "Context's trim_frames."}),
            },
            "optional": {
                "audio_vae": ("VAE", {
                    "tooltip": "The H3 audio VAE. Leave empty for a silent "
                               "video."}),
                "codec": (list(CODECS), {
                    "default": "libx264",
                    "tooltip": "libx264 (H.264) plays almost everywhere. "
                               "libx265 (H.265) makes smaller files but "
                               "encodes slower."}),
                "crf": ("INT", {
                    "default": 16, "min": 0, "max": 51,
                    "tooltip": "Picture quality. Lower is better and makes "
                               "bigger files. 10 to 14 for files you will "
                               "process further. 16 to 18 for a final video: "
                               "it looks the same at a fraction of the size. "
                               "23 is a quick draft."}),
                "preset": (list(PRESETS), {
                    "default": "slow",
                    "tooltip": "Slower makes smaller files at the same "
                               "quality. The picture barely changes."}),
                "pixel_format": (list(PIXEL_FORMATS), {
                    "default": "yuv420p",
                    "tooltip": "yuv420p plays everywhere. 444 keeps full "
                               "color and 10le is 10-bit; both can fail in "
                               "some players."}),
                "audio_bitrate": (list(AUDIO_BITRATES), {
                    "default": "192",
                    "tooltip": "Sound quality in kbps. 192 is fine for "
                               "sharing, 320 is the best."}),
                "frame_rate": (list(frame_smooth.RATES), {
                    "default": "24",
                    "tooltip": "24: H3's own frames. 48: a frame "
                               "interpolation model draws a frame between "
                               "each pair, for smoother motion. Same length, "
                               "same sound. The frames on disk stay 24, so "
                               "a stopped decode still resumes."}),
                "smooth_model": (frame_smooth.model_list(), {
                    "tooltip": "48 fps only. The RIFE or FILM model that "
                               "draws the in-between frames, from "
                               "models/frame_interpolation."}),
            },
        }

    RETURN_TYPES = ("STRING", "VIDEO")
    RETURN_NAMES = ("video_path", "video")
    FUNCTION = "decode"
    OUTPUT_NODE = True
    CATEGORY = "latent/minimax"
    DESCRIPTION = (
        "Decodes an H3 latent to frames on disk, then makes an MP4. Uses "
        "little RAM, so large upscales fit. A stopped run picks up where it "
        "left off if output_name stays the same.")

    @classmethod
    def VALIDATE_INPUTS(cls, smooth_model):
        # smooth_model is only used at 48 fps, where frame_smooth.check_model
        # refuses a missing model by name. Without this, ComfyUI rejects a
        # workflow saved with a model this machine does not have, even at
        # 24 fps where it is never used.
        return True

    def decode(self, latent, vae, output_name, trim_frames=0, audio_vae=None,
               codec="libx264", crf=16, preset="slow", pixel_format="yuv420p",
               audio_bitrate="192", frame_rate="24",
               smooth_model=frame_smooth.DEFAULT_MODEL):
        from comfy_api.input_impl import VideoFromFile

        video, audio = _streams(latent, DECODE)
        name = _sanitized_name(output_name)
        mult = frame_smooth.multiplier(frame_rate)
        if mult > 1:
            frame_smooth.check_model(smooth_model)
        trim_frames = int(trim_frames)
        root = os.path.join(folder_paths.get_output_directory(),
                            ROOT_FOLDER, name)
        frames_dir = os.path.join(root, "frames")
        manifest_path = os.path.join(root, "manifest.json")
        manifest = {
            "latent_id": _latent_id(video, audio, trim_frames),
            "video_vae_id": _video_vae_id(vae),
            "height": int(video.shape[3]) * 16,
            "width": int(video.shape[4]) * 16,
            "fps": FPS,
            "trim_frames": trim_frames,
        }
        _prepare_folder(frames_dir, manifest_path, manifest)

        kept = _decode_video_to_disk(vae, video, frames_dir, trim_frames)
        mm.soft_empty_cache()

        waveform = None
        sample_rate = 0
        if audio_vae is not None:
            waveform, sample_rate = _decode_audio(
                audio_vae, audio, trim_frames, kept)

        path = os.path.join(root, name + ".mp4")
        frames = (_frame_path(frames_dir, i) for i in range(kept))
        if mult > 1:
            # the frames on disk stay 24 fps; the in-between frames are
            # made on the way into the video, a few at a time
            _LOG.info("%s: to 48 fps with %s: %d to %d frames", DECODE,
                      smooth_model, kept, kept * mult)
            frames = frame_smooth.smoothed(frames, smooth_model, name)
        written = write_mp4(frames,
                            None if waveform is None else waveform.numpy(),
                            sample_rate, path, codec, crf, preset,
                            pixel_format, audio_bitrate, fps=FPS * mult)
        _LOG.info("%s: wrote %d frames at %d fps to %s", DECODE, written,
                  FPS * mult, path)
        return {"ui": {"text": [shown(path)]},
                "result": (path, VideoFromFile(path))}


NODE_CLASS_MAPPINGS = {
    "MiniMaxH3DiskDecode": MiniMaxH3DiskDecode,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "MiniMaxH3DiskDecode": "H3 Disk Decode",
}
