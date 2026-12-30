"""When each word of a song is sung, for Nexus's audio track (Time lyrics).

The user's own lyrics are the words; a Whisper model tuned for singing
listens to the track, and what it hears is only used for its times. It
mishears a good part of any song, so what it heard is matched to the lyrics
as one piece, in order, and a word it missed is placed from the words around
it. With no lyrics typed, what it heard comes back as a draft to correct.

The model is only downloaded when the user asks for it, into
models/h3_lyrics, and it leaves the memory again after every song.

A line is {"text", "was", "words", "times", "sure", "row"}: its words as
story_engine.pieces cuts them, the (start, end) of each, and how many of them
were really heard, 0 to 1.
"""

import difflib
import functools
import gc
import logging
import os
import re
import statistics
import threading

from . import story_engine as eng

log = logging.getLogger("h3_motion_context")

REPO = "HeartMuLa/HeartTranscriptor-oss"
NAME = "HeartTranscriptor"
SIZE_GB = 3
RATE = 16000                  # what Whisper models listen at
WINDOW, STEP = 30.0, 20.0     # seconds heard at once, and from one to the next
NEAR = 0.6                    # how alike two words must be to be the same one
JOINED = 0.8                  # and for one word against two run together
MISSED = -0.35                # what leaving a word out costs the match
PACE = 0.4                    # seconds a word gets when nothing better is known
STRAY = 6.0                   # a word this far from the rest of its line is a mismatch
GUESSED = 0.34                # a line with fewer of its words heard is a guess

_STAMP = re.compile(r"\[(\d+):(\d{1,2}(?:[.:]\d+)?)\]")
_WORD_STAMP = re.compile(r"<\d+:\d{1,2}(?:[.:]\d+)?>")
_SCRIPTS = (("[\u3040-\u30ff]", "ja"), ("[\uac00-\ud7af]", "ko"), ("[\u3400-\u9fff]", "zh"),
            ("[\u0400-\u04ff]", "ru"), ("[\u0600-\u06ff]", "ar"), ("[\u0590-\u05ff]", "he"),
            ("[\u0e00-\u0e7f]", "th"), ("[\u0900-\u097f]", "hi"), ("[\u0370-\u03ff]", "el"))


# ---------------------------------------------------------------------------
# the lyrics
# ---------------------------------------------------------------------------

def plain(word):
    return "".join(c for c in word.casefold() if c.isalnum())


def read_lyrics(text):
    """(lines, rows): the lines that are sung, and every row of the box.
    Rows that aren't sung ([Chorus], an empty line, a lone dash) stay in
    place. A line with several times is sung again at each."""
    lines, rows, again = [], [], False
    for raw in (text or "").splitlines():
        stamps = _STAMP.findall(raw)
        line = _WORD_STAMP.sub("", _STAMP.sub("", raw)).strip()
        said = (eng.parse_user_dialogue(line) or [{"text": ""}])[0]["text"]
        words = [p for p, _ in eng.pieces(said) if plain(p)]
        if not words or eng._TAG_LINE.match(line):
            rows.append(raw.rstrip())
            continue
        again = again or len(stamps) > 1
        for m, s in stamps or [(None, None)]:
            was = None if m is None else int(m) * 60 + float(s.replace(":", "."))
            lines.append({"text": line, "was": was, "words": words, "row": len(rows)})
            rows.append(None)
    if again and all(l["was"] is not None for l in lines):
        # the song's order, not the page's
        lines.sort(key=lambda l: l["was"])
        rows = [None] * len(lines)
        for i, l in enumerate(lines):
            l["row"] = i
    return lines, rows


def language_of(text, asked=""):
    """The language to listen for: the user's choice, else what the lyrics
    are written in. Any Latin script counts as English."""
    if asked:
        return asked
    for letters, code in _SCRIPTS:
        if re.search(letters, text or ""):
            return code
    return "en" if re.search("[A-Za-z]", text or "") else ""


# ---------------------------------------------------------------------------
# what was heard, matched to the lyrics
# ---------------------------------------------------------------------------

@functools.lru_cache(maxsize=200000)
def alike(a, b):
    if a == b:
        return 1.0
    if not a or not b or min(len(a), len(b)) * 2 < max(len(a), len(b)):
        return 0.0
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def match(lyrics, heard):
    """For each lyric word (index of the heard word it is, its place in it,
    how many share it), or None. Both stay in order. "any way" may be heard
    as "anyway" and the other way round."""
    n, m = len(lyrics), len(heard)
    score = [[0.0] * (m + 1) for _ in range(n + 1)]
    step = [[""] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        score[i][0], step[i][0] = i * MISSED, "lyric"
    for j in range(1, m + 1):
        score[0][j], step[0][j] = j * MISSED, "heard"
    for i in range(1, n + 1):
        a = lyrics[i - 1]
        two = lyrics[i - 2] + a if i > 1 else ""
        for j in range(1, m + 1):
            b = heard[j - 1]
            best, how = score[i - 1][j] + MISSED, "lyric"
            v = score[i][j - 1] + MISSED
            if v > best:
                best, how = v, "heard"
            s = alike(a, b)
            # a phrase heard twice in a row: the later one, next to the rest
            if s >= NEAR and score[i - 1][j - 1] + s >= best:
                best, how = score[i - 1][j - 1] + s, "same"
            if two and len(b) > len(a):
                s = alike(two, b)
                if s >= JOINED and score[i - 2][j - 1] + 2 * s > best:
                    best, how = score[i - 2][j - 1] + 2 * s, "one"
            if j > 1 and len(a) > len(b):
                s = alike(a, heard[j - 2] + b)
                if s >= JOINED and score[i - 1][j - 2] + s > best:
                    best, how = score[i - 1][j - 2] + s, "split"
            score[i][j], step[i][j] = best, how
    got = [None] * n
    i, j = n, m
    while i or j:
        how = step[i][j]
        if how == "same":
            got[i - 1] = (j - 1, 0, 1)
            i, j = i - 1, j - 1
        elif how == "one":
            got[i - 2], got[i - 1] = (j - 1, 0, 2), (j - 1, 1, 2)
            i, j = i - 2, j - 1
        elif how == "split":
            got[i - 1] = (j - 2, 0, 1)
            i, j = i - 1, j - 2
        elif how == "lyric":
            i -= 1
        else:
            j -= 1
    return got


def sung_at(h, alone):
    """Where a line's first word is really sung. After a pause the model
    starts a word where the pause does; the end is right, so a word that
    takes far too long is counted back from its end. A word that is a line by
    itself may simply be held, so when it isn't extreme the middle is taken."""
    usual = 0.3 + 0.06 * len(plain(h["w"]))
    long = h["end"] - h["start"]
    if long <= 2 * usual:
        return h["start"]
    late = h["end"] - usual
    return (h["start"] + late) / 2 if alone and long < 3 * usual else late


def place(lines, heard, length):
    """Gives every line its words' times and "sure"."""
    flat = [(li, plain(w)) for li, l in enumerate(lines) for w in l["words"]]
    got = match([w for _, w in flat], [plain(h["w"]) for h in heard])
    for li in range(len(lines)):
        mine = [k for k, (x, _) in enumerate(flat) if x == li and got[k] is not None]
        if len(mine) > 1:
            mid = statistics.median(heard[got[k][0]]["start"] for k in mine)
            for k in mine:
                if abs(heard[got[k][0]]["start"] - mid) > STRAY:
                    got[k] = None
    times = [None] * len(flat)
    for k, g in enumerate(got):
        if g is None:
            continue
        h, (at, part, parts) = heard[g[0]], g
        start = h["start"]
        if part == 0 and (not k or flat[k - 1][0] != flat[k][0]):
            start = sung_at(h, len(lines[flat[k][0]]["words"]) == 1)
        each = (h["end"] - start) / parts
        times[k] = (start + part * each, start + (part + 1) * each)
    found = [t is not None for t in times]
    _fill(flat, times, length)
    # words the model gave one time between them share the time to the next
    k = 0
    while k < len(times):
        end = k + 1
        while end < len(times) and flat[end][0] == flat[k][0] and times[end][0] - times[k][0] < 0.02:
            end += 1
        if end - k > 1:
            after = times[end][0] if end < len(times) else times[end - 1][1]
            each = min(PACE, max(0.0, after - times[k][0]) / (end - k))
            at = times[k][0]
            for i in range(k, end):
                times[i] = (at + (i - k) * each, at + (i - k + 1) * each)
        k = end
    at = 0
    for l in lines:
        n = len(l["words"])
        l["times"], l["sure"] = times[at:at + n], sum(found[at:at + n]) / float(n)
        at += n


def _fill(flat, times, length):
    """Times for the words nobody heard, from the ones around them."""
    k = 0
    while k < len(times):
        if times[k] is not None:
            k += 1
            continue
        end = k
        while end < len(times) and times[end] is None:
            end += 1
        left = times[k - 1][1] if k else 0.0
        right = times[end][0] if end < len(times) else length
        count = end - k

        def lay(first, last, begin, each=PACE):
            for i in range(first, last):
                times[i] = (begin + (i - first) * each, begin + (i - first + 1) * each)
        each = max(0.0, right - left) / count
        if each <= PACE:
            lay(k, end, left, each)
            k = end
            continue
        # room to spare: words stay with the heard part of their line, and
        # lines nobody heard at all are spread over what is left
        a, b = k, end
        while a < b and k and flat[a][0] == flat[k - 1][0]:
            a += 1
        while b > a and end < len(times) and flat[b - 1][0] == flat[end][0]:
            b -= 1
        lay(k, a, left)
        lay(b, end, right - (end - b) * PACE)
        left, right = left + (a - k) * PACE, right - (end - b) * PACE
        alone = sorted({flat[i][0] for i in range(a, b)})
        room = (right - left - (b - a) * PACE) / (len(alone) + 1)
        # a long gap is mostly music: they stay near the line that follows,
        # or after the last one
        near = min(room, 1.0 if not k or end >= len(times) else 4.0)
        begin = (left + near if end >= len(times) else
                 right - len(alone) * near - (b - a) * PACE)
        for li in alone:
            mine = [i for i in range(a, b) if flat[i][0] == li]
            lay(mine[0], mine[-1] + 1, begin)
            begin += len(mine) * PACE + near
        k = end


def keep_lines(lines, heard, length):
    """The words' times for lines the user has placed already: every line
    stays exactly at its "was", and its words are looked for only between it
    and the next one. Lines without a time keep what place gave them."""
    order = sorted((l for l in lines if l["was"] is not None), key=lambda l: l["was"])
    for l, after in zip(order, order[1:] + [None]):
        begin, end = l["was"], after["was"] if after else length
        near = [h for h in heard if h["end"] > begin - 0.3 and h["start"] < end]
        got = match([plain(w) for w in l["words"]], [plain(h["w"]) for h in near])
        starts, last = {0: begin}, begin
        for k, g in enumerate(got):
            if g is None or not k:
                continue
            h, (at, part, parts) = near[g[0]], g
            t = h["start"] + part * (h["end"] - h["start"]) / parts
            # in order, and not far off in the music after the line
            if last < t < end and t - last < STRAY:
                starts[k] = last = t
        n, known = len(l["words"]), sorted(starts)
        for k, later in zip(known, known[1:] + [n]):
            until = starts[later] if later < n else max(end, starts[k])
            each = min(PACE, (until - starts[k]) / (later - k))
            for i in range(k + 1, later):
                starts[i] = starts[k] + (i - k) * each
        l["times"] = [(starts[k], starts.get(k + 1, starts[k] + PACE)) for k in range(n)]
        l["heard"] = sum(g is not None for g in got) / float(n)
        l["sure"] = 1.0                   # the user placed it


def draft(heard):
    """Lyrics from what was heard, a line to every phrase, when the user has
    none: a pause, the end of a sentence or ten words end one."""
    lines, line = [], []
    for i, h in enumerate(heard):
        # words piled on one moment are made up, usually over music
        near = heard[max(0, i - 1):i] + heard[i + 1:i + 2]
        if h["end"] - h["start"] < 0.01 and any(n["end"] - n["start"] < 0.01 for n in near):
            continue
        if line and (sung_at(h, False) > h["start"] or len(line) >= 10
                     or re.search(r"[.!?\u3002\uff01\uff1f]$", line[-1]["w"])):
            lines.append(line)
            line = []
        line.append(h)
    if line:
        lines.append(line)
    return "\n".join(
        (("" if re.search("[\u3040-\u30ff\u3400-\u9fff]", "".join(h["w"] for h in l)) else " ")
         .join(h["w"] for h in l)) for l in lines)


# ---------------------------------------------------------------------------
# what the panel gets
# ---------------------------------------------------------------------------

def stamp(t):
    cs = max(0, int(round(t * 100)))
    return "[%02d:%02d.%02d]" % (cs // 6000, cs // 100 % 60, cs % 100)


def finished(lines, rows):
    """(the lyrics with a time in front of every line, word_times). See
    story_engine.with_word_times for the second."""
    rows, words = list(rows), {}
    for l in lines:
        start = l["times"][0][0]
        rows[l["row"]] = stamp(start) + l["text"]
        words.setdefault(l["text"], []).append(
            {"o": [round(t[0] - start, 2) for t in l["times"]], "g": l["sure"] < GUESSED})
    return "\n".join(rows), words


def opened(text):
    """An .lrc from anywhere -> (the lyrics as the box holds them,
    word_times)."""
    out, words, seen = [], {}, {}
    for raw in (text or "").lstrip("\ufeff").splitlines():
        stamps = _STAMP.findall(raw)
        bare = _STAMP.sub("", raw)
        said, starts = eng._word_marks(bare)
        line = re.sub(r"\s+", " ", said).strip() if starts else bare.strip()
        n = seen[line] = seen.get(line, -1) + 1
        times = [int(m) * 60 + float(s.replace(":", ".")) for m, s in stamps]
        if not times and starts:
            times = [starts[0]]
        out.append("".join(stamp(t) for t in times) + (line if times else raw.strip()))
        sung = [x for (p, _), x in zip(eng.pieces(said[bare.find("<"):] if starts else ""), starts or ()) if plain(p)]
        if len(times) == 1 and sung:
            mine = words.setdefault(line, [])
            mine += [None] * (n - len(mine))
            mine.append({"o": [round(x - times[0], 2) for x in sung], "g": False})
    return "\n".join(out).strip("\n"), words


def save(chain, song, text, words=None):
    """The lyrics as an .lrc in the chain's folder, named after the track,
    over the one saved before. With words (word_times) every word has its
    time and the name ends in .words.lrc. The file, relative to output."""
    from . import nexus_registry as reg, nexus_view as view
    name = re.split(r"[\\/]", str(song or ""))[-1]
    name = re.sub(r'[<>:"|?*\x00-\x1f]', "_", os.path.splitext(name)[0]).strip(" .")[:120] or "lyrics"
    if words is not None:
        text, name = eng.with_word_times(text, words), name + ".words"
    rel = reg.chain_rel(chain).split("/") + [name + ".lrc"]
    path = view.under(view.output_dir(), *rel)
    if not path:
        raise ValueError("That chain folder is not under output.")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    part = path + ".part"
    with open(part, "w", encoding="utf-8", newline="\n") as f:
        f.write(text.strip() + "\n")
    view._replace(part, path)
    return "/".join(rel)


# ---------------------------------------------------------------------------
# the model
# ---------------------------------------------------------------------------

def folder():
    import folder_paths
    return os.path.join(folder_paths.models_dir, "h3_lyrics", NAME)


def _lacks(at):
    """What a folder is short of to hold the whole model: "" when nothing. A
    download writes a file under another name until it is whole, and a copied
    shortcut to a file is empty."""
    try:
        names = {n for n in os.listdir(at) if os.path.getsize(os.path.join(at, n)) or not n.endswith(".safetensors")}
    except OSError:
        return "the model's files"
    if "config.json" not in names:
        return "config.json"
    if not names & {"preprocessor_config.json", "processor_config.json"}:
        return "preprocessor_config.json"
    if not names & {"tokenizer.json", "vocab.json"}:
        return "tokenizer.json"
    if "model.safetensors" in names:
        return ""
    parts = [re.match(r"model-(\d+)-of-(\d+)\.safetensors$", n) for n in names]
    parts = [p for p in parts if p]
    whole = bool(parts) and len(parts) == int(parts[0].group(2))
    return "" if whole else "model.safetensors (about %d GB)" % SIZE_GB


def found():
    """The folder that holds the model, or "". Files copied over by hand may
    sit deeper, in the folders Hugging Face makes for them."""
    top = os.path.dirname(folder())
    if not _lacks(folder()):
        return folder()
    for at, _, names in os.walk(top):
        if "config.json" in names and not _lacks(at):
            return at
    return ""


def ready():
    return bool(found())


def lacking():
    """What is missing from a model that is partly there, for the panel."""
    top = os.path.dirname(folder())
    some = [at for at, _, names in os.walk(top) if any(n.endswith((".json", ".safetensors")) for n in names)]
    return "" if not some else "%s is missing or empty in %s" % (_lacks(some[0]), some[0])


def fetched():
    """Bytes of the model on the disk, a file still coming in included."""
    total = 0
    for base, _, names in os.walk(folder()):
        for n in names:
            try:
                total += os.path.getsize(os.path.join(base, n))
            except OSError:
                pass
    return total


GETTING = {"on": False, "error": ""}
_GET_LOCK = threading.Lock()


def state():
    """What the panel shows of the model."""
    here = ready()
    return {"ready": here and not GETTING["on"], "busy": GETTING["on"], "error": GETTING["error"],
            "gb": SIZE_GB, "got": round(fetched() / 1e9, 1) if GETTING["on"] else 0,
            "name": NAME, "folder": folder(),
            "lacks": "" if here or GETTING["on"] else lacking()}


def start_download():
    """Get the model from Hugging Face, in the background. What is there
    already is kept, so a download that broke off goes on."""
    with _GET_LOCK:
        if GETTING["on"]:
            return
        GETTING.update(on=True, error="")

    def go():
        try:
            from huggingface_hub import snapshot_download
            os.makedirs(folder(), exist_ok=True)
            log.info("[Nexus] Downloading %s to %s", REPO, folder())
            snapshot_download(REPO, local_dir=folder(),
                              allow_patterns=["*.json", "*.txt", "*.safetensors"])
            if not ready():
                raise RuntimeError("some of the model's files are missing")
            log.info("[Nexus] The lyrics model is ready.")
        except Exception as e:
            log.exception("[Nexus] The lyrics model didn't download")
            GETTING["error"] = "The model didn't download: %s. Try again to go on from where it stopped." \
                % (str(e).splitlines() or [type(e).__name__])[0][:300].rstrip(".")
        finally:
            GETTING["on"] = False
    threading.Thread(target=go, name="h3-lyrics-download", daemon=True).start()


def load_sound(path):
    """The track as one channel at the model's rate."""
    import av
    import numpy as np
    from .safe_paths import open_media
    parts = []
    with open_media(path) as box:
        stream = next((s for s in box.streams if s.type == "audio"), None)
        if stream is None:
            raise ValueError("%s has no sound in it." % os.path.basename(path))
        rs = av.AudioResampler(format="flt", layout="mono", rate=RATE)
        for frame in box.decode(stream):
            parts += [f.to_ndarray().reshape(-1) for f in rs.resample(frame) or []]
        parts += [f.to_ndarray().reshape(-1) for f in rs.resample(None) or []]
    if not parts:
        raise ValueError("%s has no sound in it." % os.path.basename(path))
    wave = np.concatenate(parts).astype(np.float32)
    return wave / (float(abs(wave).max()) or 1.0) * 0.95


def load_listener():
    import torch
    import transformers
    try:
        import comfy.model_management as mm
        device = mm.get_torch_device()
    except ImportError:
        device = torch.device("cpu")
    half = device.type == "cuda"
    at = found()
    processor = transformers.WhisperProcessor.from_pretrained(at, local_files_only=True)
    # word times are read from the attention, which only "eager" gives back
    model = transformers.WhisperForConditionalGeneration.from_pretrained(
        at, local_files_only=True, use_safetensors=True, attn_implementation="eager")
    model = model.to(device, torch.float16 if half else torch.float32).train(False)
    version = tuple(int(x) for x in transformers.__version__.split(".")[:2])
    kind = "dtype" if version >= (4, 56) else "torch_dtype"      # renamed
    return transformers.AutomaticSpeechRecognitionPipeline(
        model=model, tokenizer=processor.tokenizer,
        feature_extractor=processor.feature_extractor, device=device, **{kind: model.dtype})


def listen(listener, wave, language, watch):
    """[{"w", "start", "end"}] for the whole track. It is heard in windows
    that overlap, and each gives only the words from its middle, where a word
    is never cut in half."""
    length = len(wave) / float(RATE)
    edge = (WINDOW - STEP) / 2
    asked = {"task": "transcribe", "num_beams": 1}
    if language:
        asked["language"] = language
    words, at = [], 0.0
    while True:
        watch.check()
        watch.hear("%d%%" % (100 * at / max(length, 1)))
        piece = wave[int(at * RATE):int((at + WINDOW) * RATE)]
        last = at + WINDOW >= length
        if len(piece) > RATE // 2:
            said = listener({"raw": piece, "sampling_rate": RATE},
                            return_timestamps="word", generate_kwargs=dict(asked))
            lo = at + edge if at else 0.0
            hi = length if last else at + WINDOW - edge
            for c in said.get("chunks") or []:
                start, end = c["timestamp"]
                if start is None:
                    continue
                start = at + float(start)
                end = max(start, at + float(end)) if end is not None else start + PACE
                if lo <= start < hi:
                    words += _pieces(c["text"], start, end)
        if last:
            break
        at += STEP
    words.sort(key=lambda w: w["start"])
    return words


def _pieces(text, start, end):
    """What was heard, cut the way the lyrics are: Japanese and Chinese by
    the character."""
    ps = [p.strip() for p, _ in eng.pieces(text) if plain(p)]
    each = (end - start) / max(1, len(ps))
    return [{"w": p, "start": start + i * each, "end": start + (i + 1) * each}
            for i, p in enumerate(ps)]


def time_song(path, text, language, watch, keep=False):
    """The lyrics with their times: {"text", "words", "lines", "guessed",
    "draft"}. keep: lines that have a time stay there, and only their words
    get one. Only the listening needs the graphics card."""
    lines, rows = read_lyrics(text)
    wave = load_sound(path)
    watch.hear("loading the model")
    listener = load_listener()
    try:
        heard = listen(listener, wave, language_of(text, language), watch)
    finally:
        del listener
        gc.collect()
        try:
            import comfy.model_management as mm
            mm.soft_empty_cache()
        except ImportError:
            pass
    made = not lines
    if made:
        lines, rows = read_lyrics(draft(heard))
        if not lines:
            raise RuntimeError("No singing was heard in this track. Type the lyrics and set "
                               "their times with Tap.")
    place(lines, heard, len(wave) / float(RATE))
    if keep:
        keep_lines(lines, heard, len(wave) / float(RATE))
    out, words = finished(lines, rows)
    guessed = sum(l.get("heard", l["sure"]) < GUESSED for l in lines)
    log.info("[Nexus] Lyrics timed: %d lines, %d of them guessed.", len(lines), guessed)
    return {"text": out, "words": words, "lines": len(lines), "guessed": guessed, "draft": made}
