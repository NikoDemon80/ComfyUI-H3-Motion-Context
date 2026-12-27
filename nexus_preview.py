"""Live preview: the new part of a clip, looping in the panel while Nexus
samples it.

After every step the sampler hands over what the finished clip looks like so
far. A handful of its frames go to the panel as one JPEG sheet, with the
time each one is shown, so the loop plays at the clip's real speed. Frames
held from the previous clip, and the ones Geiru drop cuts, are left out.

    rough   ComfyUI's own colour values for H3's latent. Worked out on the
            CPU: small and blurry, and costs next to nothing.
    sharp   with taeh3.safetensors (madebyollin's tiny H3 decoder) in
            models/vae_approx. Only the frames shown are decoded, and fewer
            of them when that takes too long next to the steps themselves.

Nothing here can stop a clip or change it: any error, running out of memory
included, ends in a rough preview or none. torch is imported inside.
"""

import base64
import contextlib
import io
import logging
import os
import time

log = logging.getLogger("h3_motion_context")

FPS = 24.0
TOKEN_FRAMES = (1, 4, 4, 4, 4)      # clip frames each latent frame stands for
ROUGH_MAX = 96                      # frames in a rough loop
SHARP_MAX, SHARP_MIN = 12, 3        # frames in a sharp loop
SHARP_EDGE = 512                    # longest side of a sharp frame
SHARE = 0.1                         # of a step's time, the most sharp may take
COLS = 6


def token_starts(count):
    """The clip frame each latent frame starts at, and the clip's end."""
    out, at = [], 0
    for i in range(count + 1):
        out.append(at)
        at += TOKEN_FRAMES[i % len(TOKEN_FRAMES)]
    return out


def new_tokens(count, trim=0, drop=0):
    """The latent frames that hold the clip's own new part."""
    at = token_starts(count)
    return [i for i in range(count) if at[i] >= trim and at[i] < at[count] - drop]


def spread(items, most):
    """At most `most` of them, evenly spaced, the first one included."""
    n = len(items)
    if n <= most:
        return list(items)
    return [items[i * n // most] for i in range(most)]


def decoder_file():
    """taeh3 in models/vae_approx: the one that decodes video, not Kijai's
    2D one of the same name. None when it isn't there."""
    try:
        import folder_paths
        from safetensors import safe_open
        for name in folder_paths.get_filename_list("vae_approx"):
            if not os.path.basename(name).lower().startswith("taeh3") \
                    or not name.endswith(".safetensors"):
                continue
            path = folder_paths.get_full_path("vae_approx", name)
            with safe_open(path, "pt") as f:
                keys = set(f.keys())
                if {"decoder.1.weight", "decoder.22.bias"} <= keys \
                        and f.get_slice("decoder.1.weight").get_shape()[1] == 24:
                    return path
    except Exception as e:
        log.debug("[Nexus] Looking for taeh3: %s", e)
    return None


class Sharp:
    """taeh3's decoder, for single frames out of a clip."""

    def __init__(self, path, device):
        import comfy.model_management as mm
        import torch
        from comfy.taesd.taehv import TAEHV
        from safetensors.torch import load_file
        sd = {k[8:]: v for k, v in load_file(path).items() if k.startswith("decoder.")}
        net = TAEHV(latent_channels=24)
        net.decoder.load_state_dict(sd)
        self.dtype = mm.vae_dtype(device, [torch.float16, torch.bfloat16])
        self.blocks = net.decoder.eval().requires_grad_(False).to(device, self.dtype)
        self.grow, self.patch = net.t_upscale, net.patch_size
        self.device = device

    def frame(self, video, token):
        """The last clip frame of one latent frame, as [3, H, W] in 0..1.

        A frame needs itself and, in each memory block, the one before it.
        Asking backwards from the frame wanted runs only those, where a
        whole decode runs every frame of the clip through every block."""
        import torch
        from comfy.taesd.taehv import MemBlock, TGrow
        done = {}

        def out(i, n):
            """Frame n of what comes out of block i - 1."""
            if (i, n) in done:
                return done[i, n]
            if i == 0:
                x = video[:, :, n].to(self.device, self.dtype)
            else:
                b = self.blocks[i - 1]
                if isinstance(b, MemBlock):
                    x = out(i - 1, n)
                    x = b(x, out(i - 1, n - 1) if n else torch.zeros_like(x))
                elif isinstance(b, TGrow):
                    # one frame in, `stride` frames out, side by side
                    x = b(out(i - 1, n // b.stride))
                    for k in range(b.stride):
                        done[i, n - n % b.stride + k] = x[k:k + 1]
                    x = x[n % b.stride][None]
                else:
                    x = out(i - 1, n)
                    # the activations write over what they are given
                    x = b(x.clone() if getattr(b, "inplace", False) else x)
            done[i, n] = x
            return x

        x = out(len(self.blocks), (token + 1) * self.grow - 1)
        done.clear()
        return torch.nn.functional.pixel_shuffle(x, self.patch)[0].clamp(0, 1)


def _graph(device, latent_format):
    """ComfyUI's Dynamic VRAM plans the memory of a step; a preview's share
    has to be announced the way ComfyUI's own does it."""
    try:
        from comfy import model_prefetch as mp
        if getattr(latent_format, "compile_preview", False) and mp.malloc_graph_enabled(device):
            return mp.malloc_graph_scope(device)
    except Exception:
        pass
    return contextlib.nullcontext()


def rough(video, tokens, latent_format):
    """[N, H, W, 3] bytes from the latent's own colour values, on the CPU."""
    import torch
    factors = getattr(latent_format, "latent_rgb_factors", None)
    if not factors:
        return None
    x = video[0].detach().cpu()[:, tokens].float().movedim(0, -1)
    bias = getattr(latent_format, "latent_rgb_factors_bias", None)
    rgb = x @ torch.tensor(factors) + (torch.tensor(bias) if bias else 0)
    return rgb.add(1).mul(127.5).nan_to_num(0).clamp(0, 255).byte().numpy()


def sheet(frames, grow=1):
    """(JPEG bytes, frame width, frame height): every frame in one picture,
    COLS side by side."""
    from PIL import Image
    h, w = (int(v) * grow for v in frames[0].shape[:2])
    rows = -(-len(frames) // COLS)
    page = Image.new("RGB", (w * min(COLS, len(frames)), h * rows))
    for i, f in enumerate(frames):
        im = Image.fromarray(f)
        if grow > 1:
            im = im.resize((w, h), Image.BICUBIC)
        page.paste(im, ((i % COLS) * w, (i // COLS) * h))
    buf = io.BytesIO()
    page.save(buf, "JPEG", quality=85)
    return buf.getvalue(), w, h


class _Guider:
    """A guider that also tells the preview about each step. Everything
    else is the guider itself."""

    def __init__(self, guider, seen):
        self._guider, self._seen = guider, seen

    def __getattr__(self, name):
        return getattr(self._guider, name)

    def sample(self, *args, callback=None, **kw):
        def step(i, x0, x, total):
            if callback is not None:
                callback(i, x0, x, total)
            self._seen(i, x0, total)
        self._seen(-1, None, 0)
        return self._guider.sample(*args, callback=step, **kw)


class Watch:
    """One clip's preview. show(**fields) takes a loop to the panel."""

    def __init__(self, show, trim=0, drop=0):
        self.show, self.trim, self.drop = show, int(trim or 0), int(drop or 0)
        self.sharp, self.most = None, SHARP_MAX
        self.off, self.last = False, 0.0

    def ready(self, model):
        """Load taeh3, when it is there, before the sampling starts."""
        path = decoder_file()
        if path is None:
            log.info("[Nexus] Live preview: rough. For a sharp one, put "
                     "taeh3.safetensors in models/vae_approx.")
            return
        try:
            self.sharp = Sharp(path, model.load_device)
            log.info("[Nexus] Live preview: sharp, with %s.", os.path.basename(path))
        except Exception as e:
            log.warning("[Nexus] Live preview: %s could not be used (%s), so "
                        "it is rough.", os.path.basename(path), e)

    def guider(self, guider, refine=False):
        try:
            fmt = guider.model_patcher.model.latent_format
        except AttributeError as e:
            log.warning("[Nexus] No live preview: %s", e)
            return guider
        return _Guider(guider, lambda i, x0, total: self.step(i, x0, total, fmt, refine))

    def close(self):
        self.sharp = None

    def step(self, i, x0, total, latent_format, refine):
        if self.off:
            return
        now = time.perf_counter()
        if i < 0:                       # sampling is about to start
            self.last = now
            return
        try:
            video = x0.unbind()[0] if getattr(x0, "is_nested", False) else x0
            if video.ndim != 5:
                return
            count = int(video.shape[2])
            tokens = new_tokens(count, self.trim, self.drop)
            if not tokens:
                return
            at, frames = token_starts(count), None
            if self.sharp is not None:
                shown = spread(tokens, self.most)
                frames = self._sharp(video, shown, latent_format)
                spent, step = time.perf_counter() - now, now - self.last
                if frames is not None and spent > SHARE * step:
                    self.most = max(SHARP_MIN, min(self.most, len(shown)) // 2)
            soft = frames is None
            if soft:
                shown = spread(tokens, ROUGH_MAX)
                frames = rough(video, shown, latent_format)
            if frames is None:
                self.off = True
                return
            jpeg, w, h = sheet(frames, 3 if soft else 1)
            start = at[tokens[0]]
            self.show(sheet=base64.b64encode(jpeg).decode("ascii"),
                      cols=min(COLS, len(frames)), width=w, height=h,
                      times=[round((at[t] - start) / FPS, 4) for t in shown],
                      seconds=round((at[tokens[-1] + 1] - start) / FPS, 4),
                      step=int(i) + 1, total=int(total), refine=bool(refine),
                      sharp=not soft)
        except Exception as e:
            self.off = True
            log.warning("[Nexus] The live preview stopped (%s). The clip "
                        "goes on without it.", e)
        finally:
            self.last = time.perf_counter()

    def _sharp(self, video, tokens, latent_format):
        import torch
        out = []
        try:
            with _graph(self.sharp.device, latent_format):
                for t in tokens:
                    f = self.sharp.frame(video, t)
                    big = max(f.shape[-2:])
                    if big > SHARP_EDGE:
                        size = [max(2, round(n * SHARP_EDGE / big)) for n in f.shape[-2:]]
                        f = torch.nn.functional.interpolate(
                            f[None].float(), size=size, mode="area")[0]
                    out.append(f.float().mul(255).round().byte().movedim(0, -1).cpu().numpy())
                    del f
            return out
        except Exception as e:
            self.sharp = None
            log.warning("[Nexus] Live preview: the sharp one stopped (%s), so "
                        "the rest is rough.", str(e).split("\n")[0][:200])
            return None
