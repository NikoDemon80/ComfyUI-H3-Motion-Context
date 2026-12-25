"""H3's frame grid: how latent steps map to pixel frames. No torch.

The video VAE's latent steps cover 1, 4, 4, 4, 4 pixel frames on a
five-step cycle, so only some frame counts land on a step boundary.
Used by Chain Upscale and its join fade.
"""

FRAME_PER_TOKEN = (1, 4, 4, 4, 4)


def pixel_frames(t):
    """Pixel frames covered by t latent steps from cycle position 0."""
    return sum(FRAME_PER_TOKEN[k % 5] for k in range(int(t)))


def steps_for_frames(frames):
    """Latent steps covering exactly `frames` pixel frames, or None when no
    whole number of steps does."""
    t = 0
    while pixel_frames(t) < frames:
        t += 1
        if t > 4096:
            return None
    return t if pixel_frames(t) == frames else None


def nearest_valid(frames, span=3):
    """Frame counts either side of `frames` that land on a step boundary.

    Not just Motion Context's four window options: any count reachable by
    the 1,4,4,4,4 cycle works, which is 1, 5, 9, 13, 17, 18, 22, 26, 30
    and so on.
    """
    ok, t = [], 0
    while pixel_frames(t) <= frames + 40:
        ok.append(pixel_frames(t))
        t += 1
    below = [x for x in ok if x < frames][-span:]
    above = [x for x in ok if x > frames][:span]
    return below + above
