"""Pure planning math for H3 Chain Upscale (the tiled upscale and the
refine tiles) and for H3 Disk Decode.

Nothing here imports torch, so the arithmetic can be tested on its own
(tests/_disk_plan_test.py).
"""

import math

WINDOW_TOKENS = 20
WINDOW_HOP = 15
WINDOW_TAIL = 5
MAX_WINDOW_TOKENS = WINDOW_TOKENS + WINDOW_TAIL - 1

# The upscaler holds several 512-channel feature maps at fp16 at once.
BYTES_PER_OUTPUT_VOXEL = 512 * 2 * 5
MODEL_RESERVE_BYTES = 1024 ** 3
USABLE_FRACTION = 0.6
MIN_TILE = 16

# INT8 fast kernels fault above roughly this many tokens in one refine
# forward.
TOKEN_CEILING = 74898


def axis_tiles(size, tile, overlap):
    """Tile start positions covering one axis, with the last tile flush."""
    if size <= 0:
        raise ValueError("axis size must be positive")
    if tile <= overlap:
        raise ValueError("tile must be larger than overlap")
    if size <= tile:
        return [0]
    step = tile - overlap
    count = math.ceil((size - overlap) / step)
    return [min(i * step, size - tile) for i in range(count)]


def temporal_windows(total):
    """Overlapping latent-token windows that start on the 5-token H3 cycle."""
    if total <= 0:
        raise ValueError("latent must have at least one token")
    windows = []
    start = 0
    while True:
        end = start + WINDOW_TOKENS
        if total - end < WINDOW_TAIL:
            end = total
        windows.append((start, end))
        if end == total:
            return windows
        start += WINDOW_HOP


def even(value):
    return int(value) & ~1


def target_size(size, scale):
    """Output latent side for a scale, on H3's even latent grid.

    H3 needs canvases on a 32 pixel grid, which is 2 latent cells.
    """
    return int(size * scale / 2.0 + 0.5) * 2


def output_span(start, length, size, out_size):
    """Output start and end for one input tile on one axis.

    Rounding both edges from the same mapping keeps neighboring tiles
    contiguous at fractional scales.
    """
    first = int(start * out_size / size + 0.5)
    last = int((start + length) * out_size / size + 0.5)
    return first, last


def tile_for_free_memory(free_bytes, scale):
    """Largest even input tile side expected to fit the free VRAM."""
    usable = max(0.0, (free_bytes - MODEL_RESERVE_BYTES) * USABLE_FRACTION)
    voxels = usable / (MAX_WINDOW_TOKENS * BYTES_PER_OUTPUT_VOXEL)
    side_out = int(math.sqrt(voxels))
    return max(MIN_TILE, even(side_out / scale))


def overlap_for_tile(tile):
    return max(4, even(tile // 4))


def smaller_tile(tile):
    """Next tile size after a VRAM failure, or None at the floor."""
    if tile <= MIN_TILE:
        return None
    return max(MIN_TILE, even(tile / 1.5))


def decode_resume_chunk(saved_raw_frames, frames_per_chunk):
    """First decoder chunk to run when resuming.

    A chunk's first frames blend with the previous chunk's overlap, so the
    last finished chunk is decoded again to rebuild that overlap. Frames
    already on disk are skipped, so the output is unchanged.
    """
    finished = saved_raw_frames // frames_per_chunk
    return max(0, finished - 1)


def fit_audio_samples(length, trim_frames, kept_frames, sample_rate, fps=24):
    """Return (samples_to_cut, final_length) for picture-locked audio."""
    cut = int(round(trim_frames / float(fps) * sample_rate))
    want = int(round(kept_frames / float(fps) * sample_rate))
    if cut >= length:
        raise ValueError("audio is shorter than the trim")
    return cut, want


# ===========================================================================
# refine tiles (H3 Chain Upscale's refine; ported, see chain_upscale.py)
# ===========================================================================

def tokens_per_forward(tile_w_px, tile_h_px, video_steps):
    """H3 patches 2x2 latent cells (32px), once per latent step."""
    return (int(tile_w_px) // 32) * (int(tile_h_px) // 32) * int(video_steps)


def solve_equal_tiles(total_px, count, overlap_px, granularity=32):
    """Tile size and overlap so `count` equal tiles cover total_px exactly."""
    g = int(granularity)
    if count <= 1:
        return -(-int(total_px) // g) * g, 0
    start = -(-((int(total_px) + (count - 1) * int(overlap_px)) // count) // g) * g
    upper = int(total_px) - g * (count - 1)
    if start > upper:
        raise ValueError("no room for %d tiles over %dpx" % (count, total_px))
    for s in range(start, upper + 1, g):
        num = count * s - int(total_px)
        if num % (count - 1) == 0:
            o = num // (count - 1)
            if o % g == 0 and 0 <= o <= s - g:
                return s, o
    raise ValueError("no equal-tile solution for %d tiles over %dpx"
                     % (count, total_px))


def solve_grid(frame_w_px, frame_h_px, video_steps, overlap_px, budget,
               min_tile_px, max_side=9):
    """Fewest equal tiles that fit the budget; long side split first."""
    for total in range(1, max_side * max_side + 1):
        best = None
        for gr in range(1, max_side + 1):
            if total % gr:
                continue
            gc = total // gr
            if gc > max_side:
                continue
            try:
                tw, ow = solve_equal_tiles(frame_w_px, gc, overlap_px)
                th, oh = solve_equal_tiles(frame_h_px, gr, overlap_px)
            except ValueError:
                continue
            if tw < min_tile_px or th < min_tile_px:
                continue
            if tokens_per_forward(tw, th, video_steps) > budget:
                continue
            long_split = gr if frame_h_px >= frame_w_px else gc
            rank = (-long_split, abs(gr - gc))
            if best is None or rank < best[0]:
                best = (rank, gr, gc, tw, th, ow, oh)
        if best is not None:
            return best[1:]
    return None
