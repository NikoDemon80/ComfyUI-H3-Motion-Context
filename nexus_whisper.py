"""What was said in an uploaded clip, for Describe (nexus_import).

Optional. It needs the faster-whisper package in ComfyUI's Python and a
model in ComfyUI/models/whisper: a folder holding a CTranslate2 Whisper
model (model.bin, config.json, tokenizer.json, vocabulary...), such as
Systran/faster-whisper-large-v3 or deepdml/faster-whisper-large-v3-turbo-ct2
from Hugging Face. Nothing is downloaded by this pack. Without either,
transcribe() says why and Describe goes on without a transcript.

The model is loaded for one clip and let go right after, so it never holds
memory a render needs.
"""

import gc
import logging
import os

log = logging.getLogger("h3_motion_context")

FOLDER = "whisper"
RATE = 16000


def _register():
    """models/whisper as a ComfyUI model folder. Harmless when it is
    already there or ComfyUI isn't."""
    try:
        import folder_paths
        if FOLDER not in folder_paths.folder_names_and_paths:
            base = os.path.join(folder_paths.models_dir, FOLDER)
            folder_paths.folder_names_and_paths[FOLDER] = ([base], set())
        return folder_paths.folder_names_and_paths[FOLDER][0]
    except Exception:
        return []


def models():
    """Model folders found in models/whisper, by name, the turbo and
    large ones first."""
    found = {}
    for base in _register():
        if not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base)):
            path = os.path.join(base, name)
            if os.path.isfile(os.path.join(path, "model.bin")):
                found.setdefault(name, path)

    def rank(name):
        n = name.lower()
        return (0 if "turbo" in n else 1 if "large" in n else 2, n)
    return {n: found[n] for n in sorted(found, key=rank)}


def available():
    """(True, model name) or (False, why not)."""
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return False, ("No transcript: faster-whisper is not installed in "
                       "ComfyUI's Python (pip install faster-whisper).")
    have = models()
    if not have:
        return False, ("No transcript: no Whisper model in models/%s. Put a "
                       "faster-whisper model folder there." % FOLDER)
    return True, next(iter(have))


def mono16k(wave, rate, start, seconds):
    """The part of a [channels, n] float wave from start for seconds, as
    mono float32 at 16 kHz."""
    import numpy as np
    a = int(round(max(0.0, start) * rate))
    b = int(round((max(0.0, start) + seconds) * rate))
    part = np.asarray(wave, dtype=np.float32)
    part = part.mean(axis=0) if part.ndim == 2 else part
    part = part[a:b]
    if rate != RATE and part.size:
        n = int(round(part.size * RATE / float(rate)))
        part = np.interp(np.linspace(0, part.size - 1, n),
                         np.arange(part.size), part).astype(np.float32)
    return np.ascontiguousarray(part, dtype=np.float32)


def stamp(t):
    """[MM:SS.mmm]"""
    t = max(0.0, float(t))
    m = int(t // 60)
    return "%02d:%06.3f" % (m, t - m * 60)


def transcribe(wave, rate, start, seconds):
    """([(start, end, text)], note): what was said, times from the picked
    start. note says why there is none, when there is none."""
    import numpy as np
    ok, what = available()
    if not ok:
        return [], what
    audio = mono16k(wave, rate, start, seconds)
    if not audio.size or float(np.abs(audio).max()) < 1e-4:
        return [], "No sound in this part of the clip."
    from faster_whisper import WhisperModel
    path = models()[what]
    try:
        import torch
        cuda = torch.cuda.is_available()
    except Exception:
        cuda = False
    model = None
    try:
        model = WhisperModel(path, device="cuda" if cuda else "cpu",
                             compute_type="float16" if cuda else "int8")
        segs, _info = model.transcribe(audio, vad_filter=True,
                                       condition_on_previous_text=False)
        out = [(round(s.start, 3), round(s.end, 3), s.text.strip())
               for s in segs if s.text.strip()]
    finally:
        del model
        gc.collect()
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass
    log.info("[Nexus] Whisper (%s): %d line%s heard.", what, len(out),
             "" if len(out) == 1 else "s")
    return out, "" if out else "Whisper heard no words."


def as_text(lines, note=""):
    """The transcript as Describe's message gives it."""
    if not lines:
        return note or "No words heard."
    return "\n".join("[%s - %s] %s" % (stamp(a), stamp(b), t)
                     for a, b, t in lines)
