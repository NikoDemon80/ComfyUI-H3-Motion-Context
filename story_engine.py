"""The story engine: an LLM writes a whole chained film from a general idea.

Shared by the H3 Motion Context Story node and Nexus. It knows nothing about
ComfyUI: callers hand it the LLM (an object with ask(), prompt() and
can_see), the story's saved data, the clip's timing, the reference
pictures and the frames from the last clip's ending, and it hands back the
clip's prompt.

What it does for each clip:
  clip 1   plans the film (characters, voices, setting, style, way of
           speaking, arc, one beat per clip), describes the references
           once, writes the dialogue, then the prompt with the first-clip
           H3 prompt
  later    reads the last clip's ending from its frames, re-plans the beats
           still ahead from what was actually made, writes the dialogue,
           then the prompt with the continuation prompt

Dialogue is written as whole exchanges by its own step (or comes word for
word from the user's own lines) and handed out by the code, by time: each
clip gets what fits at a conversational pace, the rest waits for the next one.
Every prompt is checked: copies of earlier clips are sent back once, and a
focused repair adds missing lines and takes out speech nobody wrote. See
README, Story.

Torch-free and ComfyUI-free, so the tests run anywhere.
"""

import difflib
import hashlib
import json
import logging
import os
import math
import re
import time
import unicodedata

log = logging.getLogger("h3_motion_context")

WORDS_PER_SECOND = 2.5  # normal conversation; the most speech a clip is given
WORDS_FAST = 3.0        # still natural: a line may finish at this pace rather than be cut
EXTEND_BY = 6           # beats planned ahead on open-ended films, unless the panel says otherwise
AHEAD_RANGE = (1, 20)
FIRST_PROMPT = {"ref": "first-ref", "t2v": "first-t2v", "i2v": "first-i2v",
                "l2v": "first-l2v", "fl2v": "first-fl2v"}
VERSION = 1
# added to Nexus's clip 1 prompts, which ask for invented dialogue
SPEECH_RULE = (
    "\n\nSPEECH IN THIS CLIP\nThe message opens with REQUIRED DIALOGUE, already written. "
    "It replaces the Dialogue Rule and every other rule here about creating dialogue or how "
    "much of it to write. Speak those lines word for word, in that order, in the format "
    "above, and nothing else. When it says no one speaks, the prompt holds no speech.")


class Stopped(Exception):
    """The user stopped the writing. Not a RuntimeError, so no step that
    makes do without a failed answer swallows it."""


class Memo:
    """The LLM, remembering this clip's finished steps. When a later step
    fails, trying again starts from there: an identical request gets the
    answer it already had. An answer is only kept once the engine has moved
    on from it, so one that couldn't be used is asked for again.

    kept: {request fingerprint: answer}, saved by the caller."""

    def __init__(self, llm, kept=None):
        self._llm, self.kept, self._last = llm, dict(kept or {}), None

    def __getattr__(self, name):
        return getattr(self._llm, name)

    def ask(self, system, text, pictures=(), labels=(), seed=1, think=None):
        self.accept()
        key = fingerprint(getattr(self._llm, "identity", ""), system, text, *labels,
                          *pictures, seed, think)
        if key in self.kept:
            return self.kept[key]
        answer = self._llm.ask(system, text, pictures, labels, seed=seed, think=think)
        self._last = (key, answer)
        return answer

    def accept(self):
        if self._last:
            self.kept[self._last[0]] = self._last[1]
            self._last = None


def fingerprint(*parts):
    h = hashlib.sha1()
    for p in parts:
        b = bytes(p) if isinstance(p, (bytes, bytearray)) else str(p).encode("utf-8")
        h.update(b"%d:" % len(b))
        h.update(b)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# saved story
# ---------------------------------------------------------------------------

def new_story():
    return {"version": VERSION, "clips": []}


def load(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return new_story()
    except Exception as e:
        raise RuntimeError("The story file %s can't be read (%r). Start over, or "
                           "move the file away." % (path, e))
    if not isinstance(data, dict):
        return new_story()
    data.setdefault("clips", [])
    return data


def save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def image_labels(notes, n):
    lines = [ln.strip() for ln in (notes or "").splitlines() if ln.strip()]
    return [lines[i] if i < len(lines) else "Picture %d of %d" % (i + 1, n)
            for i in range(n)]


def pick_indices(total, count, span_frames, skip_end):
    """`count` evenly spaced frames ending `skip_end` frames before the end
    and starting `span_frames` before that."""
    end = total - 1 - max(0, int(skip_end))
    if end < 0:
        raise ValueError("The clip is shorter than the frames cut from its end.")
    begin = max(0, end - max(0, int(span_frames)))
    count = max(1, int(count))
    if count == 1 or end == begin:
        return [end]
    picks = []
    for i in range(count):
        idx = round(begin + (end - begin) * i / (count - 1))
        if not picks or idx != picks[-1]:
            picks.append(idx)
    return picks


def frame_notes(picks, fps):
    end, n = picks[-1], len(picks)
    out = []
    for k, idx in enumerate(picks, 1):
        when = "the last frame" if idx == end else \
            "%.2f s before the last frame" % ((end - idx) / fps)
        out.append("Frame %d of %d: %.2f s into the clip, %s" % (k, n, idx / fps, when))
    return out


# ---------------------------------------------------------------------------
# earlier prompts in, one clean prompt out
# ---------------------------------------------------------------------------

def history(clips):
    """Earlier clips' prompts, each between markers so the LLM can't mistake
    them for the start of its own answer."""
    out = []
    for c in clips:
        n = c["clip"]
        out.append("=== CLIP %d PROMPT (already made) ===\n%s\n=== END OF CLIP %d PROMPT ==="
                   % (n, c["prompt"].strip(), n))
    return "\n\n".join(out)


def summary(c):
    """One clip in a line or two: what happened and what was said."""
    said = "; ".join(('%s: "%s"' % (l["speaker"], l["text"])) if l["speaker"] else
                     '"%s"' % l["text"] for l in c.get("lines") or [])
    return "Clip %d: %s%s" % (c["clip"], c.get("beat") or "(no summary)",
                              (" Said: " + said) if said else " No one spoke.")


def voice_of(name, saved, names):
    """The saved voice that belongs to a speaker, or None: the one under
    their name, or under a longer or shorter form of it ("Ana" for "Ana
    Ruiz") when nobody else in `names` could be meant."""
    who = _norm(name)
    exact = next((v for v in saved if who and _norm(v["name"]) == who), None)
    if exact or not who:
        return exact
    near = lambda a, b: bool(a and b) and (set(a) <= set(b) or set(b) <= set(a))
    fits = [v for v in saved if near(_norm(v["name"]), who)]
    if len(fits) != 1:
        return None
    others = [n for n in names if _norm(n) != who and near(_norm(n), _norm(fits[0]["name"]))]
    return None if others else fits[0]


def pick_voices(lines, saved, names, people=None):
    """(the saved voices of the people who speak in these lines, in the order
    of their <Subject N>, people being {name: N}, then the order they speak
    in, each with "n", its <Audio N>; the names there was no room for).
    Nobody else's: H3 hears every sound it is given, named in the prompt or
    not. With too many, those who say the most come first.
    saved: {"list": [{"id", "name"}], "room": how many more sounds H3 takes,
    "first": the number of the first one}."""
    if not saved or not saved["list"]:
        return [], []
    talk, place = {}, {}
    nth = {tuple(_norm(name)): n for name, n in (people or {}).items()}
    everyone = list(names) + [l["speaker"] for l in lines]
    for l in lines:
        v = voice_of(l["speaker"], saved["list"], everyone)
        if v:
            talk.setdefault(v["id"], [v, 0])[1] += words(l["text"])
            place.setdefault(v["id"], nth.get(tuple(_norm(l["speaker"])), 1000 + len(place)))
    most = sorted(talk.values(), key=lambda t: -t[1])[:max(0, saved["room"])]
    kept = sorted((m[0] for m in most), key=lambda v: place[v["id"]])
    return ([{"id": v["id"], "name": v["name"], "n": saved["first"] + i} for i, v in enumerate(kept)],
            [v["name"] for v, _ in talk.values() if v not in kept])


def voice_line(v):
    """How the LLM is told about a voice."""
    return ("<Audio %(n)d> a recording of %(name)s's voice. It is an [audio reference], never "
            "[audio reuse]: its marker in retention_analysis is reference, and only the voice is "
            "followed (its pitch, tone, accent and pace), not the words, the background sound or "
            "any music in it. Wherever %(name)s speaks, the voice is the one in <Audio %(n)d>. "
            "Nobody else gets this voice." % v)


_COPY = re.compile(r"\b(fully_copy|partially_copy)\b")
_TYPES = re.compile(r"\[([^\[\]\n]*\baudio reuse\b[^\[\]\n]*)\]")


def follow_only(text, numbers):
    """A finished prompt with any copy marker on a voice put right. A copied
    voice would bring its room, its music and its words along."""
    numbers = set(numbers)
    if not numbers:
        return text

    def line(ln):
        # the sound's own line, or the voice named in its person's line: only
        # sounds have these markers
        own = re.match(r"[\s*_-]*<Audio (\d+)>", ln, re.I)
        about = {int(own.group(1))} if own else {int(n) for n in re.findall(r"<Audio (\d+)>", ln, re.I)}
        return _COPY.sub("reference", ln) if about and about <= numbers else ln
    text = "\n".join(line(ln) for ln in text.split("\n"))
    if _COPY.search(text):
        return text         # one of your own sounds is still used as it is

    def types(m):
        kinds = [k.strip() for k in m.group(1).split("+")]
        kinds = ["audio reference" if k == "audio reuse" else k for k in kinds]
        return "[%s]" % " + ".join(dict.fromkeys(kinds))
    return _TYPES.sub(types, text)


def voices_note(used):
    """The saved voices, as the prompt writer's references list them."""
    if not used:
        return ""
    return "\n".join([voice_line(v) for v in used] + [
        "Every voice recording above is used in this clip: each has its own line in "
        "subject_definitions and in retention_analysis, and is named where that person speaks. "
        "Their numbers are this clip's own. An earlier prompt may have another person's voice "
        "under the same number."])


_AUDIO = re.compile(r"<Audio (\d+)>", re.I)


def renumber(prompt, numbers):
    """The prompt with its <Audio N> labels changed: {old: new}."""
    return _AUDIO.sub(lambda m: "<Audio %d>" % numbers.get(int(m.group(1)), int(m.group(1))), prompt)


def named_sounds(prompt):
    """The numbers of the <Audio N> labels in a prompt."""
    return {int(n) for n in _AUDIO.findall(prompt or "")}


def voices_now(prompt, used, now):
    """The last clip's prompt as the next clip's writer should see it: a
    saved voice has another number in each clip, so its labels get the one
    it has now, and a voice that isn't in the next clip is put in words.
    Otherwise <Audio 1>, copied from it, would be someone else's voice."""
    have = {v["id"]: v["n"] for v in now or []}
    gone = {v["n"]: v["name"] for v in used or [] if v["id"] not in have}
    if gone:
        prompt = "\n".join(
            ln for ln in prompt.split("\n")
            if not (m := re.match(r"[\s*_-]*<Audio (\d+)>", ln, re.I)) or int(m.group(1)) not in gone)
        prompt = _AUDIO.sub(lambda m: "%s's own voice" % gone[int(m.group(1))]
                            if int(m.group(1)) in gone else m.group(0), prompt)
    return renumber(prompt, {v["n"]: have[v["id"]] for v in used or [] if v["id"] in have})


def story_so_far(clips):
    """Earlier clips as summaries, so there's nothing to copy from, then the
    clip that just ended in full, for its format."""
    if not clips:
        return ""
    parts = []
    if len(clips) > 1:
        parts.append("ALREADY HAPPENED (never happens again):\n"
                     + "\n".join(summary(c) for c in clips[:-1]))
    parts.append(history(clips[-1:]) if clips[-1]["prompt"].strip() else
                 summary(clips[-1]) + " (Its prompt wasn't recorded.)")
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# repeat checks
# ---------------------------------------------------------------------------

# scripts written without spaces: every character counts as a word of its own
_CJK = re.compile("([\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff])")
_APOS = dict.fromkeys(map(ord, "\u2018\u2019\u201b\u02bc\u0060\u00b4"), "'")


def _norm(text):
    """The words of a text in any alphabet: lower case, no punctuation, every
    kind of apostrophe the same."""
    text = unicodedata.normalize("NFKC", str(text).translate(_APOS)).lower()
    text = _CJK.sub(r" \1 ", text)
    found = (w.strip("'") for w in re.sub(r"[^\w']+|_+", " ", text).split())
    return [w for w in found if w]


def _shingles(text, n=6):
    w = _norm(text)
    return {tuple(w[i:i + n]) for i in range(max(0, len(w) - n + 1))}


def repeats(prompt, earlier, header=""):
    """(clip number, share) when this prompt copies an earlier clip.

    Continuity text (character definitions, lighting, colors, soundscape) is
    meant to carry over word for word, so it doesn't count: against the clip
    just before, only a near-whole copy counts; against older clips, only
    what's new in this prompt (not in the last prompt or the plan) is
    compared with what was particular to that clip."""
    if not earlier:
        return None
    mine = _shingles(prompt)
    if not mine:
        return None
    last = earlier[-1]
    L, H = _shingles(last["prompt"]), _shingles(header)
    share = len(mine & L) / len(mine)
    if share >= 0.85:
        return (last["clip"], share)
    new = mine - L - H
    if len(new) < 15:
        return None
    best = None
    for c in earlier[:-1]:
        own = _shingles(c["prompt"]) - L - H
        share = len(new & own) / len(new)
        if share >= 0.35 and (best is None or share > best[1]):
            best = (c["clip"], share)
    return best


_SPEECH = re.compile(r"<d>(.*?)</d>", re.S | re.I)
_MARKS = re.compile(r"\[[^\]\n]*\]")      # language marks and sound notes, never spoken


def _said(text):
    return _norm(_MARKS.sub(" ", text or ""))


def check_speech(prompt, lines):
    """(lines missing, speech nobody wrote) for a prompt. The speech tags'
    contents are read joined in order, so a line split across several tags
    with acting in between counts as one. Each word is used once, longest
    lines first, so a short line isn't found inside another one; what's left
    in the tags was made up. A prompt with no speech tags is read whole, and
    then nothing in it can be told apart as made up."""
    tags = [_said(t) for t in _SPEECH.findall(prompt or "")]
    body = [w for t in tags for w in t] if tags else _said(prompt)
    free = [True] * len(body)
    want = [_said(l["text"]) for l in lines]
    missing = set()
    for i in sorted(range(len(lines)), key=lambda i: -len(want[i])):
        w, n = want[i], len(want[i])
        if not n:
            continue
        at = next((k for k in range(len(body) - n + 1)
                   if body[k:k + n] == w and all(free[k:k + n])), None)
        if at is None:
            missing.add(i)
        else:
            free[at:at + n] = [False] * n
    extra, k = [], 0
    for t in tags:
        left = [w for j, w in enumerate(t) if free[k + j]]
        k += len(t)
        if left:
            extra.append(" ".join(left))
    return [l for i, l in enumerate(lines) if i in missing], extra


def missing_lines(prompt, lines):
    """Given lines that aren't, word for word, in the prompt's speech."""
    return check_speech(prompt, lines)[0]


def whole_lines(lines):
    """Lines as they were heard: one cut at a join and finished in the next
    clip is one line again."""
    out = []
    for l in lines:
        if l.get("cont") and out and out[-1]["speaker"] == l["speaker"]:
            out[-1] = dict(out[-1], text=out[-1]["text"] + " " + l["text"])
        else:
            out.append(dict(l))
    return out


def said_before(line, earlier):
    """Whether a line repeats one of the earlier lines (a flat list, in
    order). A line of a few words, like a one word reply, comes back in any
    conversation: it only counts right after the same speaker said it."""
    a = _norm(line["text"])
    if not a:
        return True
    if words(line["text"]) < SHORT_LINE:
        last = earlier[-1] if earlier else None
        return bool(last) and last["speaker"] == line["speaker"] and _norm(last["text"]) == a
    a = " ".join(a)
    for l in list(earlier) + whole_lines(earlier):
        b = " ".join(_norm(l["text"]))
        if a == b or difflib.SequenceMatcher(None, a, b).ratio() >= 0.85:
            return True
    return False


def repair_speech(cfg, prompt, missing, extra, lines, off, seed):
    """A focused repair: make a finished prompt speak exactly its lines, in
    its own speech notation, changing nothing else. The prompt as it was
    when the repair fails or makes it no better."""
    msg = "\n\n".join(p for p in [
        "PROMPT\n" + prompt,
        ("LINES TO ADD (word for word, in this order)\n" + lines_text(missing, False, off))
        if missing else "",
        ids_note(missing, "" if "<Subject" in prompt else None),
        ("SPEECH TO REMOVE (nobody says this)\n" + "\n".join(extra)) if extra else "",
        ("ALL LINES OF THIS CLIP, IN ORDER\n" + lines_text(lines, False, off))
        if lines and (extra or len(lines) > len(missing)) else "",
        "" if lines else "ALL LINES OF THIS CLIP, IN ORDER\nnone: no one speaks",
        offscreen_note(missing, off),
        "These lines are sung: each uses the speech verb sings." if any(
            l.get("sung") for l in lines) else "",
    ] if p)
    try:
        fixed, _ = clean_answer(cfg.ask(cfg.prompt("dialogue-insert"), msg, seed=seed))
    except RuntimeError as e:
        log.warning("[Story] The repair failed, keeping the prompt as it was: %s", e)
        return prompt
    # a repair that loses much of the prompt, speech aside, is worse than a missing line
    if len(_SPEECH.sub("", fixed)) < 0.7 * len(_SPEECH.sub("", prompt)):
        return prompt
    names = field_names(prompt)
    fixed = tidy_fields(fixed, names)
    if len(missing_fields(fixed, names)) > len(missing_fields(prompt, names)):
        return prompt
    m, x = check_speech(fixed, lines)
    return fixed if len(m) + len(x) < len(missing) + len(extra) else prompt


_FIELD = re.compile(r"^[ \t*_#>]*([a-z]+(?:_[a-z]+)*)[ \t*_]*:(.*)$", re.M)


def field_names(text):
    """The field headings of a layout, in order: names alone on their line,
    in lower case, then a colon. From a system prompt or a finished prompt."""
    return list(dict.fromkeys(m.group(1) for m in _FIELD.finditer(text or "")
                              if not m.group(2).strip(" \t*_")))


def missing_fields(prompt, fields):
    """Fields that aren't in the prompt, or hold nothing."""
    found = [m for m in _FIELD.finditer(prompt) if m.group(1) in fields]
    full = set()
    for i, m in enumerate(found):
        end = found[i + 1].start() if i + 1 < len(found) else len(prompt)
        if prompt[m.start(2):end].strip(" \t\n*_"):
            full.add(m.group(1))
    return [f for f in fields if f not in full]


def _bare(line):
    """What a line would be as a field name: no markdown, numbering, note in
    brackets or colon, in lower case, joined with underscores."""
    name = re.sub(r"\([^()]*\)|\[[^\[\]]*\]", " ", line)
    name = re.sub(r"^[\s*_#>\-]*(?:\d+[.)])?", "", name)
    return "_".join(re.findall(r"[^\W_]+", name)).lower()


def tidy_fields(prompt, fields):
    """The prompt with near-miss field headings ("Summary:", "summary",
    "## Overall Soundscape") written the way the format spells them. A field
    already headed the right way is left alone."""
    todo = set(fields) - {m.group(1) for m in _FIELD.finditer(prompt)}
    out = []
    for line in prompt.splitlines():
        head, colon, rest = line.partition(":")
        name = _bare(head) if colon else _bare(line)
        if name in todo and len(head) <= 60:
            todo.discard(name)
            out.append(name + ":")
            line = rest.strip(" \t*_")
            if not line:
                continue
        out.append(line)
    return "\n".join(out)


def _sections(prompt, fields):
    """{field: (start of its heading, start of its text, end)}, first ones."""
    found = [m for m in _FIELD.finditer(prompt) if m.group(1) in fields]
    ends = [m.start() for m in found[1:]] + [len(prompt)]
    out = {}
    for m, end in zip(found, ends):
        out.setdefault(m.group(1), (m.start(), m.start(2), end))
    return out


def put_field(prompt, field, text, fields):
    """The prompt with one field filled, in the format's order."""
    at = _sections(prompt, fields)
    block = "%s:\n%s\n\n" % (field, text.strip())
    if field in at:
        start, end = at[field][0], at[field][2]
    else:
        later = [at[f][0] for f in fields[fields.index(field) + 1:] if f in at]
        start = end = min(later) if later else len(prompt)
    before, after = prompt[:start].rstrip(), prompt[end:].lstrip("\n")
    return ((before + "\n\n" if before else "") + block + after).strip()


def fields_reminder(fields):
    """The end of the message: every field of the format, by name. The
    system prompt lists them too, but thousands of words earlier, and the
    LLM sometimes went from one field straight to the one after next."""
    if not fields:
        return ""
    return "\n\nFIELDS TO WRITE\nEvery one of these, once, filled, in this order: %s." \
        % ", ".join(fields)


def fill_fields(cfg, system, msg, prompt, gone, fields, seed, pictures, labels):
    """Ask for just the missing fields and put them in the prompt. The
    question starts the same as the one that wrote the prompt, so the LLM
    needn't read all of it again."""
    names = ", ".join(gone)
    try:
        text = cfg.ask(system, msg + "\n\nYOUR DRAFT\n" + prompt + "\n\nWHAT TO WRITE NOW\n"
                       "The draft is good, but these fields are missing or empty: " + names +
                       ". Write only these, each with its name on its own line followed by a "
                       "colon, so they match the draft. Do not write any other field again.",
                       list(pictures), list(labels), seed=seed + 2)
        text = tidy_fields(clean_answer(text)[0], fields)
    except RuntimeError as e:
        log.warning("[Story] The LLM left out %s, and asking for it failed: %s", names, e)
        return prompt
    at = _sections(text, fields)
    if not at and len(gone) == 1:             # the text alone, without its name
        at = {gone[0]: (0, 0, len(text))}
    for f in gone:
        if f in at:
            body = text[at[f][1]:at[f][2]].strip(" \t\n*_")
            if body:
                prompt = put_field(prompt, f, body, fields)
    if not missing_fields(prompt, fields):
        log.info("[Story] The LLM left out %s. Added it.", names)
    return prompt


_REFERENCE = re.compile(r"<(Picture|Video|Audio) ?(\d+)>", re.I)
_MENTIONED = re.compile(r"\b(Picture|Video|Audio) ?(\d+)\b", re.I)


def made_up_refs(prompt, told):
    """The references a prompt uses that the LLM was never told of, like
    "<Video 1>" when there is no video. told: the message it was sent, which
    lists every one there is."""
    known = {(kind.lower(), int(n)) for kind, n in _MENTIONED.findall(told)}
    out = []
    for kind, n in _REFERENCE.findall(prompt):
        label = "<%s %d>" % (kind.capitalize(), int(n))
        if (kind.lower(), int(n)) not in known and label not in out:
            out.append(label)
    return out


def refs_rejected(odd):
    """What to tell the LLM about them."""
    return ("It used %s, but there is no such reference. Use only the references listed above, "
            "and choose the task type and the wording that fit them." % ", ".join(odd))


def _log_draft(text):
    """The answer that didn't pass, as the LLM wrote it, so the log shows why."""
    log.info("[Story] What the LLM wrote:\n    %s", "\n    ".join(text.strip().splitlines()))


def write_checked(cfg, system, msg, lines, earlier, seed, header="", pictures=(), labels=(),
                  fields=(), sounds=()):
    """Ask for a prompt. If it leaves out a field or two of its format, ask
    for just those. If it copies an earlier clip, or is still missing fields,
    ask once more for all of it, saying so; the same when it uses a reference there isn't.
    If it leaves out a given line or
    makes up speech, repair it with a focused edit rather than a rewrite.
    sounds: the numbers of the saved voices it has to name.
    Returns (prompt, removed, warnings)."""
    prev = [c["prompt"] for c in earlier]
    off = offscreen(header)
    remind = fields_reminder(fields)
    text = cfg.ask(system, msg + remind, list(pictures), list(labels), seed=seed)
    prompt, removed = clean_answer(text, prev)
    prompt = tidy_fields(prompt, fields)
    warnings = []
    rep, gone = repeats(prompt, earlier, header), missing_fields(prompt, fields)
    if gone and not rep and len(gone) * 2 <= len(fields):
        prompt = fill_fields(cfg, system, msg, prompt, gone, fields, seed, pictures, labels)
        rep, gone = repeats(prompt, earlier, header), missing_fields(prompt, fields)
    odd = made_up_refs(prompt, msg)
    mute = [n for n in sounds if n not in named_sounds(prompt)]
    if rep or gone or odd or mute:
        _log_draft(text)
        why = []
        if rep:
            why.append("It repeated clip %d (%d%% of what was new in it). Everything in that "
                       "clip already happened: write this clip fresh, with new action and new "
                       "wording." % (rep[0], rep[1] * 100))
        if gone:
            why.append("These fields were missing or empty: %s. Write the whole prompt again "
                       "with every field filled, in this order: %s."
                       % (", ".join(gone), ", ".join(fields)))
        if odd:
            why.append(refs_rejected(odd))
        if mute:
            why.append("It never used %s. Each voice recording needs its own line in "
                       "subject_definitions and retention_analysis, and is named where that "
                       "person speaks." % ", ".join("<Audio %d>" % n for n in mute))
        why = " ".join(why)
        log.info("[Story] Asking the LLM again: %s", why)
        try:
            text = cfg.ask(system, msg + "\n\nYOUR LAST DRAFT WAS REJECTED. " + why
                           + remind,
                           list(pictures), list(labels), seed=seed + 1)
        except RuntimeError as e:
            if rep or gone:
                raise
            # only a wrong reference: the first draft is better than none
            log.warning("[Story] Asking again failed (%s); the first draft is kept.", e)
        again, more = clean_answer(text, prev)
        again = tidy_fields(again, fields)
        lost, still = missing_fields(again, fields), made_up_refs(again, msg)
        quiet = [n for n in sounds if n not in named_sounds(again)]
        # else the first draft was no worse
        if rep or len(lost) + len(still) + len(quiet) < len(gone) + len(odd) + len(mute):
            prompt, gone, odd = again, lost, still
            removed += more
            rep = repeats(prompt, earlier, header)
        if rep:
            warnings.append("still repeats clip %d (%d%% of what was new in it)"
                            % (rep[0], rep[1] * 100))
        if gone:
            warnings.append("has nothing in these fields: " + ", ".join(gone))
        if odd:
            warnings.append("uses %s, and there is no such reference" % ", ".join(odd))
        if rep or gone or odd:
            _log_draft(text)
    miss, extra = check_speech(prompt, lines)
    if miss or extra:
        log.info("[Story] Repairing the prompt's speech: %d line(s) missing, %d made up.",
                 len(miss), len(extra))
        prompt = repair_speech(cfg, prompt, miss, extra, lines, off, seed)
        miss, extra = check_speech(prompt, lines)
        if miss:
            warnings.append("is still missing these lines: " +
                            " | ".join(lines_text([l], False) for l in miss))
        if extra:
            warnings.append("still has speech nobody wrote: " + " | ".join(extra))
    return prompt, removed, warnings


_MARKER = re.compile(r"^\s*=== .*===\s*$")


def _label(line):
    """A prompt's first field label (text before the first colon), or its
    opening words when it has no label."""
    line = line.strip().lstrip("*#_ ").strip()
    head, colon, _ = line.partition(":")
    if colon and 0 < len(head) <= 60:
        return head.strip().strip("*_ ").lower()
    return line[:40].lower()


_HEADING = re.compile(r"^[\s*_#>]*([A-Za-z][A-Za-z0-9_ ]{0,40}?)[\s*_]*:[\s*_]*$")


def _heading(line):
    """A field heading's name (a line that is only a name and a colon), else
    None. Speech lines have words after the colon, so they never count."""
    m = _HEADING.match(line)
    return m.group(1).strip().lower() if m else None


def clean_answer(text, earlier=()):
    """(prompt, what was removed) from an LLM answer that should hold one
    prompt. Catches the slips small models make: an earlier prompt copied
    in, and the prompt written twice."""
    removed = []
    lines = text.splitlines()
    if any(_MARKER.match(l) for l in lines):
        lines = [l for l in lines if not _MARKER.match(l)]
        removed.append("copied markers")
    body = "\n".join(lines).strip()
    for old in earlier:
        old = old.strip()
        # an answer that is nothing but the copy stays: the repeat check
        # sends it back
        if old and old in body and body.replace(old, "").strip():
            body = body.replace(old, "").strip()
            removed.append("a copy of an earlier clip's prompt")
    lines = body.splitlines()
    # a field heading seen twice: the second copy starts there, whichever
    # field it starts from
    seen = set()
    for j, l in enumerate(lines):
        h = _heading(l)
        if h is None:
            continue
        if h in seen:
            lines = lines[:j]
            removed.append("a second copy of the prompt")
            break
        seen.add(h)
    first = next((i for i, l in enumerate(lines) if l.strip()), None)
    if first is not None and "a second copy of the prompt" not in removed:
        label = _label(lines[first])
        for j in range(first + 1, len(lines)):
            if lines[j].strip() and _label(lines[j]) == label:
                lines = lines[:j]
                removed.append("a second copy of the prompt")
                break
    prompt = "\n".join(lines).strip()
    if not prompt:
        raise RuntimeError("The LLM's answer held no prompt after cleaning. Try again.\n\n"
                           + text[:800])
    return prompt, removed


# ---------------------------------------------------------------------------
# the plan
# ---------------------------------------------------------------------------

_BEAT = re.compile(r"^[ \t#>*_-]*BEAT[ \t]+(\d+)[ \t*_]*[:\u2013\u2014-][ \t*_]*", re.I | re.M)
_BEATS_LABEL = re.compile(r"\n[ \t#>*_-]*BEATS[ \t*_]*:?[ \t*_]*$", re.I)


def split_plan(text):
    """(header, {beat number: text}) from the planner's answer, with or
    without markdown around the beats."""
    marks = list(_BEAT.finditer(text))
    header = text[:marks[0].start()].strip() if marks else text.strip()
    beats = {}
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        beat = text[m.end():end].strip().rstrip("*_# ").strip()
        if beat:
            beats[int(m.group(1))] = beat
    return _BEATS_LABEL.sub("", header).strip(), beats


def speech_seconds(frames, fps, held, trim):
    return max(0, int(frames) - int(held) - int(trim)) / float(fps)


def timing_line(frames, fps, held, trim):
    s = speech_seconds(frames, fps, held, trim)
    return ("Length: %.2f s. Held opening: %.2f s. Speech that fits: %.2f s, about %d words."
            % (frames / fps, held / fps, s, int(s * WORDS_PER_SECOND)))


def _ahead(n):
    try:
        n = int(n)
    except (TypeError, ValueError):
        return EXTEND_BY
    return max(AHEAD_RANGE[0], min(AHEAD_RANGE[1], n))


def direction(steer, k):
    """The user's steer for the clip about to be written, for the planner
    and the dialogue."""
    steer = (steer or "").strip()
    return "DIRECTION\nFor clip %d: %s" % (k, steer) if steer else ""


def later_directions(steers, k, clips):
    """The steers already given for clips after k, for the planner, so the
    film leads up to them. steers: {clip: text}."""
    rows = ["For clip %d: %s" % (n, t) for n, t in sorted((steers or {}).items())
            if n > k and (not clips or n <= clips)]
    return "LATER DIRECTIONS\n" + "\n".join(rows) if rows else ""


def plan_new(cfg, data, idea, dialogue, clips, inventory, frames, fps, held, trim, seed,
             ahead=EXTEND_BY, song="", steer="", steers=None):
    want = clips if clips > 0 else _ahead(ahead)
    locked = locked_beats(data)      # survive a new plan: the new one is built around them
    ahead_locked = {n: t for n, t in locked.items() if not clips or n <= clips}
    msg = "\n\n".join(p for p in [
        "MODE\nNEW",
        "STORY IDEA\n" + idea,
        ("SONG\n" + song) if song else "USER DIALOGUE\n" + dialogue_plan(
            dialogue, clips, lambda n: speech_seconds(frames, fps, held if n > 1 else 0, trim)),
        "REFERENCES\n" + (inventory or "none"),
        "CLIPS\n" + (str(clips) if clips > 0 else "open-ended"),
        "EACH CLIP\n" + timing_line(frames, fps, held, trim),
        "BEATS NEEDED\n" + ("1 to %d" % want),
        "LOCKED BEATS\n" + ("\n".join("BEAT %d: %s" % (n, t) for n, t in sorted(ahead_locked.items()))
                            or "none"),
        direction(steer, 1),
        later_directions(steers, 1, clips),
    ] if p)
    text = cfg.ask(cfg.prompt("story-plan"), msg, seed=seed)
    header, beats = split_plan(text)
    beats = {n: t for n, t in beats.items() if n <= want}
    beats.update(locked)
    if 1 not in beats:
        raise RuntimeError("The story plan came back without beats. Try again, or a "
                           "bigger model.\n\n" + text[:800])
    data.update({"idea": idea, "dialogue": dialogue, "clips_planned": clips,
                 "plan_header": header, "beats": {str(k): v for k, v in beats.items()},
                 "locked": sorted(locked)})


JOIN_CHARS = 36000         # how much of the earlier prompts a joining plan reads


def plan_join(cfg, data, k, idea, dialogue, clips, motion, inventory, frames, fps, held, trim,
              seed, ahead=EXTEND_BY, waiting=(), song="", steer="", steers=None):
    """A plan for a film whose first clips were made without Story: the
    characters, places and arc read from their prompts and the last clip's
    ending, a line on what happened in each, and the beats from clip k on."""
    stop = clips if clips else k + _ahead(ahead) - 1
    made = data["clips"][:k - 1]
    each = JOIN_CHARS // max(1, len(made))
    film = "\n\n".join("=== CLIP %d PROMPT (already made) ===\n%s\n=== END OF CLIP %d PROMPT ==="
                       % (c["clip"], c["prompt"].strip()[:each] or "(not recorded)", c["clip"])
                       for c in made)
    msg = "\n\n".join(p for p in [
        "MODE\nJOIN",
        "STORY IDEA\n" + idea,
        ("SONG\n" + song) if song else "USER DIALOGUE\n" + dialogue_plan(dialogue),
        "REFERENCES\n" + (inventory or "none"),
        "CLIPS\n" + (str(clips) if clips else "open-ended"),
        "EACH CLIP\n" + timing_line(frames, fps, held, trim),
        "CLIPS ALREADY MADE\n" + film,
        "END OF LAST CLIP\n" + motion,
        "STILL TO BE SPOKEN\n" + waiting_note(waiting, k, speech_seconds(frames, fps, held, trim)),
        "BEATS NEEDED\n1 to %d. Beats 1 to %d are clips already made: say what happened in each."
        % (stop, k - 1),
        "LOCKED BEATS\nnone",
        direction(steer, k),
        later_directions(steers, k, clips),
    ] if p)
    text = cfg.ask(cfg.prompt("story-plan"), msg, seed=seed)
    header, beats = split_plan(text)
    beats = {n: t for n, t in beats.items() if n <= stop}
    if k not in beats:
        raise RuntimeError("The planner didn't send back beat %d. Try again.\n\n%s"
                           % (k, text[:800]))
    for c in made:
        c["beat"] = c.get("beat") or beats.get(c["clip"], "")
    data.update({"idea": idea, "dialogue": dialogue, "clips_planned": clips,
                 "plan_header": header, "beats": {str(n): t for n, t in beats.items()},
                 "locked": [], "rewritten": []})


def join_clip(data, prompt, written):
    """Add a clip made without Story to the film, under the prompt recorded
    in its file ("" when none was). Its prompt is the user's own, so no run
    ever writes over it."""
    data["clips"].append({
        "clip": len(data["clips"]) + 1, "prompt": prompt.strip(), "beat": "",
        "lines": [{"speaker": sid, "text": said} for sid, said in _tagged(prompt)],
        "queue_after": [], "dialogue_src": None, "steer": "", "note": "",
        "written": written, "edited": True, "joined": True})


def by_clip(lines, k, room):
    """[(clip, its lines)]: lines handed out from clip k on, the way
    write_clip does it. room(clip): its seconds of speech."""
    out, rest = [], list(lines)
    while rest and len(out) < 500:
        taken, rest = fit_lines(rest, room(k))
        if not taken:
            break
        out.append((k, taken))
        k += 1
    return out


def _clip_rows(rows):
    return ["Clip %d: %s" % (n, " / ".join((l["speaker"] + ": " if l["speaker"] else "") + l["text"]
                                           for l in ls) or "no one speaks") for n, ls in rows]


def waiting_note(waiting, k, seconds):
    """The lines written but not heard yet, and which clip each is heard in,
    so the beats don't leave a conversation that's still going."""
    if not waiting:
        return "none"
    return "\n".join(_clip_rows(by_clip(waiting, k, lambda _: seconds))) or lines_text(waiting, False)


def locked_beats(data):
    """The beats the user edited or locked: {number: text}. The re-plan keeps
    them word for word."""
    beats = data.get("beats") or {}
    return {int(n): beats[str(n)] for n in data.get("locked") or [] if str(n) in beats}


def user_beat(data, k):
    """Clip k's beat when the user wrote or locked it, else "". A beat the
    user wrote is their instruction for the clip, not part of the LLM's plan."""
    return locked_beats(data).get(int(k), "")


def lock_beats(data, lock):
    """The panel's Lock all and Unlock all."""
    data["locked"] = sorted(int(n) for n in data.get("beats") or {}) if lock else []
    if not lock:
        data["rewritten"] = []


def set_beat(data, n, text=None, lock=None):
    """The panel's beat edits. New text locks the beat; lock=False hands it
    back to the LLM. data["rewritten"]: the beats whose text is the user's,
    not only locked (see starts_fresh)."""
    n = int(n)
    beats = data.setdefault("beats", {})
    if str(n) not in beats:
        raise ValueError("There is no beat %d." % n)
    locked = {int(x) for x in data.get("locked") or []}
    own = {int(x) for x in data.get("rewritten") or []}
    if text is not None:
        text = str(text).strip()
        if not text:
            raise ValueError("A beat can't be empty.")
        if text != beats[str(n)]:
            own.add(n)
        beats[str(n)] = text
        locked.add(n)
    if lock is not None:
        (locked.add if lock else locked.discard)(n)
    data["locked"] = sorted(locked)
    data["rewritten"] = sorted(own & locked)


_LABEL = re.compile(r"^[ \t#>*_]*(TITLE|CHARACTERS|SETTING|STYLE|SPEECH|ARC)[ \t*_]*:", re.M)


def plan_sections(header):
    """[(label, text)] of a plan's opening, in order, each text with its
    label. Anything before the first label comes back as ("", text)."""
    marks = list(_LABEL.finditer(header))
    out = [("", header[:marks[0].start()] if marks else header)]
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(header)
        out.append((m.group(1), header[m.start():end].strip()))
    return [(label, text) for label, text in out if text.strip()]


def recast(header, answer):
    """The plan's opening with the CHARACTERS and SETTING the planner sent
    back, or None when it sent no characters."""
    new = {label: text for label, text in plan_sections(answer)
           if label in ("CHARACTERS", "SETTING") and text.partition(":")[2].strip(" *_\n")}
    if "CHARACTERS" not in new:
        return None
    old = plan_sections(header)
    if not any(label == "CHARACTERS" for label, _ in old):
        old.append(("CHARACTERS", ""))
    return "\n".join(new.get(label, text) for label, text in old).strip()


def plan_update(cfg, data, k, motion, inventory, frames, fps, held, trim, seed,
                ahead=EXTEND_BY, waiting=(), song="", steer="", swapped=(), steers=None):
    """Rewrite the beats from clip k on, from what has actually been made, so
    guesses made before anything rendered don't pile up. Keeps the arc and,
    on a film with a set length, its ending. Also how an open-ended film gets
    more beats. swapped: the references that hold something else since the
    plan was written, whose characters and places are described again.
    Returns False when that didn't come back, so it is asked for next time."""
    planned = data.get("clips_planned", 0)
    stop = planned if planned else k + _ahead(ahead) - 1
    done = sorted(int(n) for n in data["beats"] if int(n) < k)
    locked = locked_beats(data)
    if not swapped and all(n in locked for n in range(k, stop + 1)):
        return True            # nothing left to plan: every beat ahead is the user's
    plan_so_far = data["plan_header"] + "\n\n" + "\n".join(
        "BEAT %d: %s" % (n, data["beats"][str(n)]) for n in sorted(int(x) for x in data["beats"]))
    later = {n: t for n, t in locked.items() if n >= k}
    # beats past a set ending are kept, but the planner isn't told to reach them
    ahead = {n: t for n, t in later.items() if not planned or n <= planned}
    msg = "\n\n".join(p for p in [
        "MODE\nUPDATE",
        "STORY IDEA\n" + data.get("idea", ""),
        ("SONG\n" + song) if song else "USER DIALOGUE\n" + dialogue_plan(data.get("dialogue")),
        "REFERENCES\n" + (inventory or "none"),
        ("REPLACED REFERENCES\n" + ", ".join(swapped)) if swapped else "",
        "CLIPS\n" + (str(planned) if planned else "open-ended"),
        "EACH CLIP\n" + timing_line(frames, fps, held, trim),
        "PLAN SO FAR\n" + plan_so_far,
        "STORY SO FAR\n" + story_so_far(data["clips"][:k - 1]),
        "END OF LAST CLIP\n" + motion,
        "STILL TO BE SPOKEN\n" + waiting_note(waiting, k, speech_seconds(frames, fps, held, trim)),
        "BEATS NEEDED\n%d to %d" % (k, stop),
        "LOCKED BEATS\n" + ("\n".join("BEAT %d: %s" % (n, t) for n, t in sorted(ahead.items()))
                            or "none"),
        direction(steer, k),
        later_directions(steers, k, planned),
    ] if p)
    text = cfg.ask(cfg.prompt("story-plan"), msg, seed=seed)
    opening, beats = split_plan(text)
    new = {n: v for n, v in beats.items() if k <= n <= stop}
    new.update(later)          # the user's locked beats stand, word for word
    if k not in new:
        raise RuntimeError("The planner didn't send back beat %d. Try again.\n\n%s"
                           % (k, text[:800]))
    data["beats"] = {str(n): data["beats"][str(n)] for n in done}
    data["beats"].update({str(n): v for n, v in new.items()})
    if swapped:
        header = recast(data["plan_header"], opening)
        if header is None:
            log.info("[Story] The planner left the character list as it was after the reference "
                     "swap. It is asked again with the next clip.")
            return False
        data["plan_header"] = header
        log.info("[Story] The plan's characters now follow the new reference (%s)." % ", ".join(swapped))
    return True


# ---------------------------------------------------------------------------
# references
# ---------------------------------------------------------------------------

def caption_key(cfg, jpgs, what, prompt="caption"):
    """What a description is kept under: the pictures' fingerprint (jpgs, or
    the fingerprint itself), then what they were described as, by which model
    and with which system prompt."""
    return "%s:%s" % (jpgs if isinstance(jpgs, str) else fingerprint(*jpgs),
                      fingerprint(what, cfg.prompt(prompt), getattr(cfg, "identity", "")))


def _caption(cfg, data, jpgs, what, labels, seed, blind, prompt="caption"):
    """Pictures in words, asked for once. Kept in cfg.captions when the
    caller shares them between stories, else in this story (caption_key)."""
    shared = getattr(cfg, "captions", None)
    cache = data.setdefault("captions", {}) if shared is None else shared
    if not cfg.can_see:
        raise RuntimeError(blind)
    system = cfg.prompt(prompt)
    key = caption_key(cfg, jpgs, what, prompt)
    if key not in cache:
        ask = ("These pictures are frames from %s, in order. Describe the video." if len(jpgs) > 1
               else "This picture is %s. Describe this picture.") % what
        cache[key] = cfg.ask(system, ask, list(jpgs), list(labels), seed=seed)
    return cache[key]


_BLIND = ("Describing the references needs a vision file (mmproj) under LLM, or a note for each "
          "one under References.")


def inventory_for(cfg, data, refs, seed, media=(), refmods=()):
    """REFERENCE INVENTORY lines, numbered as H3 numbers them. refs is a list
    of {"n": H3's number, "jpg": bytes or None, "note": text, "use": what the
    picture is for}; media holds the reference videos and sounds, {"kind":
    "Video" or "Audio", "n", "note", "jpgs", "labels", "sound" (the number of a
    video's own sound, 0 without one), "song"};
    refmods, lines on what each RefMod adds. A picture or video without a
    note is described by the LLM once and remembered by its content. One
    that can't be read, or heard, keeps its number."""
    lines = []
    for i, ref in enumerate(refs, start=1):
        n = ref.get("n") or i
        note = (ref.get("note") or "").strip()
        if not note:
            note = _caption(cfg, data, [ref["jpg"]], "a reference image", ["<Picture %d>" % n],
                            seed, _BLIND) if ref.get("jpg") else "no description given"
        lines.append("<Picture %d> image: %s %s" % (n, note, ref.get("use") or ""))
    for m in media:
        note = (m.get("note") or "").strip()
        if m["kind"] == "Video":
            if not note:
                note = _caption(cfg, data, m["jpgs"], "a reference video", m["labels"], seed,
                                _BLIND, "video-read") if m.get("jpgs") else "no description given"
            sound = " Its own sound is used with it, as <Audio %d>." % m["sound"] \
                if m.get("sound") else ""
            lines.append("<Video %d> video clip: %s%s" % (m["n"], note, sound))
        else:
            song = "the song this music video is performed to, used in full. " if m.get("song") else ""
            lines.append("<Audio %d> audio: %s%s" % (
                m["n"], song, note or ("" if song else "no description given")))
    if refmods:
        lines += ["REFMODS (they shape the look by themselves and have no number)"] + list(refmods)
    return "\n".join(l.strip() for l in lines)


def reference_changes(before, now):
    """What to tell the LLM about references that aren't what they were when
    the last prompt was written. Both are {label: the file's stamp, or ""
    when it can't be told}."""
    where = {stamp: tag for tag, stamp in (before or {}).items() if stamp}
    out = []
    for tag, stamp in (now or {}).items():
        old = (before or {}).get(tag)
        if not stamp or stamp == old:
            continue
        if stamp in where:
            out.append("%s is what the last prompt calls %s: it keeps that definition, under its "
                       "new number." % (tag, where[stamp]))
        elif old:
            out.append("%s is a new reference in place of the one the last prompt defines under "
                       "that number. The old definition no longer applies: write a new one from "
                       "this list, which outranks the last prompt and the plan for how it looks "
                       "or sounds." % tag)
    return "\nCHANGED SINCE THE LAST PROMPT\n" + "\n".join(out) if out else ""


def swapped_references(before, now):
    """The labels whose file was replaced by one that wasn't there before."""
    known = {stamp for stamp in (before or {}).values() if stamp}
    return sorted(tag for tag, stamp in (now or {}).items()
                  if stamp and (before or {}).get(tag) and stamp not in known)


def first_last_kind(keyframes):
    """Nexus's prompt kind for a First / Last clip: which frames it has."""
    first, last = bool((keyframes or {}).get("first")), bool((keyframes or {}).get("last"))
    return "fl2v" if first and last else "l2v" if last else "i2v" if first else "t2v"


def describe_frame(cfg, data, frame, which, seed):
    """A first or last frame in words: the user's note, else the LLM's
    description, made once and remembered by the picture's content."""
    note = (frame.get("note") or "").strip()
    if note:
        return note
    return _caption(cfg, data, [frame["jpg"]], "the %s frame of a video" % which, ["<Picture 1>"],
                    seed, "Describing the %s frame needs a vision file (mmproj) under LLM, or "
                          "a note for it under References." % which)


def keyframe_inventory(cfg, data, keyframes, seed):
    """The first and last frames, in words, for the planner."""
    lines = []
    for which in ("first", "last"):
        f = (keyframes or {}).get(which)
        if f:
            lines.append("The film's %s frame: %s" % (
                "opening" if which == "first" else "closing",
                describe_frame(cfg, data, f, which, seed)))
    return "\n".join(lines)


def writer_sees(cfg):
    """Whether the model that writes prompts can look at pictures. It can't
    when pictures are read by a separate model."""
    return getattr(cfg, "writer_sees", cfg.can_see)


def frame_pictures(cfg, data, keyframes, kind, seed):
    """Clip 1's FRAME NOTES (Nexus's wording) and the pictures that go with
    them, when the model writing the prompt can see."""
    sees = writer_sees(cfg)
    order = {"i2v": ["first"], "l2v": ["last"], "fl2v": ["first", "last"]}.get(kind, [])
    notes, pics, labels = [], [], []
    for i, which in enumerate(order, start=1):
        f = keyframes[which]
        text = describe_frame(cfg, data, f, which, seed) if not sees else \
            ((f.get("note") or "").strip() or "no description given")
        tag = ("<Picture 1>" if len(order) == 1 else "Picture %d" % i)
        notes.append("%s (the %s frame): %s" % (tag, which, text))
        if sees:
            pics.append(f["jpg"])
            labels.append("<Picture %d> (the %s frame)" % (i, which))
    return "\n\nFRAME NOTES\n" + "\n".join(notes), pics, labels


# ---------------------------------------------------------------------------
# dialogue: written as whole exchanges, handed out by time
# ---------------------------------------------------------------------------

_BREAK = re.compile("(?:[,;:.!?\u2026)\u3001\u3002\uff0c\uff01\uff1f\uff1b\uff1a][\"'\u201d\u2019]?|--)$")
_PIECE = re.compile("[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]"
                    "[\u3001\u3002\uff0c\uff01\uff1f\uff1b\uff1a\u2026]*\\s*|"
                    "[^\\s\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+\\s*")
SHORT_LINE = 4             # lines under this many words may come back


def pieces(text):
    """[(piece, words it counts as)]: the places a line can be cut. A piece
    is a word, or one character in scripts written without spaces, where two
    characters take about as long to say as a word."""
    return [(p, 0.5 if _CJK.match(p) else 1) for p in _PIECE.findall(text.strip())]


def words(text):
    return int(math.ceil(sum(c for _, c in pieces(text))))


_COLON = re.compile("[:\uff1a]")            # the wide one too
_QUOTES = '"\u201c\u201d\u300c\u300d\u300e\u300f'


def parse_script(text):
    """The dialogue writer's answer -> [{"speaker", "text"}]. SILENCE -> []."""
    if text.strip().strip(".").upper() == "SILENCE":
        return []
    out = []
    for ln in text.splitlines():
        ln = ln.strip().lstrip("-*\u2022 ").strip()
        if not ln or ln.upper().startswith("SILENCE"):
            continue
        speaker, colon, said = _COLON.sub(":", ln, count=1).partition(":")
        speaker = speaker.strip().strip("*_ ")
        said = said.strip().strip("*_").strip().strip(_QUOTES).strip()
        if colon and said and 0 < len(speaker) <= 40:
            out.append({"speaker": speaker, "text": said})
    return out


_SOFT = {"and", "but", "so", "or", "because", "cause", "'cause", "then", "that", "which",
         "when", "while", "if", "like", "until", "though", "although", "since"}


def split_line(text, room):
    """(first part, rest) with the first part at most `room` words, cut at
    the last natural break: punctuation first, else just before a joining
    word (and, but, so...). (None, text) when neither fits."""
    ps = pieces(text)
    fits, used = 0, 0
    for _, cost in ps[:-1]:
        used += cost
        if used > room:
            break
        fits += 1
    for n in range(fits, 0, -1):
        if _BREAK.search(ps[n - 1][0].strip()):
            return _cut(ps, n)
    for n in range(fits, 1, -1):
        if ps[n][0].strip().lower().strip(",.") in _SOFT:
            return _cut(ps, n)
    return None, text


def _cut(ps, n):
    return "".join(p for p, _ in ps[:n]).strip(), "".join(p for p, _ in ps[n:]).strip()


def fit_lines(queue, seconds):
    """(lines spoken in this clip, lines that wait) for a clip with this many
    seconds of speech. Each change of speaker costs a short pause. A line
    that doesn't fit is cut at a natural break, or waits whole; a clip never
    ends up with nothing when there is talk waiting and room for it."""
    room = int(seconds * WORDS_PER_SECOND)
    # a line may finish a little past the limit, a touch faster, rather than
    # be cut a word or two from its end
    spare = int(seconds * WORDS_FAST) - room
    taken, rest = [], [dict(l) for l in queue]
    last = None
    while rest:
        line = rest[0]
        cost = words(line["text"]) + (1 if last and line["speaker"] != last else 0)
        if cost <= room:
            taken.append(rest.pop(0))
            room -= cost
            last = line["speaker"]
            continue
        if cost <= room + spare:
            taken.append(rest.pop(0))
            break
        first, more = split_line(line["text"], room - (1 if last and line["speaker"] != last else 0))
        if first is None and not taken and room >= 3:
            ps, n, used = pieces(line["text"]), 0, 0      # one long line, no break: cut it
            while used + ps[n][1] <= room:
                used += ps[n][1]
                n += 1
            first, more = _cut(ps, n)
        if first:
            taken.append(dict(line, text=first))
            rest[0] = dict(line, text=more, cont=True)
        break
    return taken, rest


_OFF_NAME = re.compile(r"^([^,(:;\u2013\u2014]+?)\s*[(,:;\u2013\u2014-]\s*\(?\s*off[- ]?screen", re.I)


def _characters(plan_header):
    """The plan's CHARACTERS lines, without their bullets."""
    out, in_chars = [], False
    for ln in plan_header.splitlines():
        bare = ln.strip()
        if re.match(r"^\**\s*CHARACTERS\s*\**\s*:", bare, re.I):
            in_chars = True
            continue
        if in_chars and re.match(r"^\**\s*[A-Z][A-Z ]+\**\s*:", bare):
            break
        if in_chars and bare.startswith(("-", "*", "\u2022")):
            out.append(bare.lstrip("-*\u2022 ").strip())
    return out


def _name_in(line):
    """The name a CHARACTERS line starts with, or ""."""
    name = re.split(r"[:,(;\u2013\u2014]| - ", line.replace("**", ""), maxsplit=1)[0].strip()
    return name if len(name) <= 40 else ""


def cast(plan_header):
    """The names of the plan's characters."""
    return list(dict.fromkeys(filter(None, map(_name_in, _characters(plan_header or "")))))


def offscreen(plan_header):
    """{name: their CHARACTERS line} for characters the plan marks off-screen
    (heard, never seen: the camera holder, a voice on a phone...)."""
    out = {}
    for line in _characters(plan_header):
        # "off-screen" right after the name, so a visible character who
        # talks *to* someone off-screen isn't caught
        m = _OFF_NAME.match(line.replace("**", ""))
        if m:
            out[m.group(1).strip()] = line
    return out


def _is_off(speaker, off):
    """Whether a speaker is one of the off-screen characters, by full name or
    by either one's first name."""
    s = speaker.strip().lower()
    return bool(s) and any(s == n.lower() or s.startswith(n.lower() + " ")
                           or n.lower().startswith(s + " ") for n in off)


def lines_text(lines, cut_note=True, off=None):
    out = []
    for l in lines:
        tail = "  (the rest of the line cut off at the end of the previous clip)" \
            if cut_note and l.get("cont") else ""
        who = l["speaker"]
        if who and off and _is_off(who, off):
            who += " (off-screen)"
        if who and l.get("sid"):
            who += " (%s)" % l["sid"]
        out.append(("%s: %s%s" % (who, l["text"], tail)) if who else l["text"] + tail)
    return "\n".join(out)


def plan_people(plan_header):
    """{name: N} for clip 1: which <Subject N> each person becomes. In the
    order of their pictures, so Picture 1, Subject 1 and S1 are one person;
    the plan's own order when it names no pictures. Nobody off-screen."""
    off = offscreen(plan_header)
    rows = []
    for line in _characters(plan_header or ""):
        name, pic = _name_in(line), re.search(r"\bPicture ?(\d+)", line, re.I)
        if name and not _is_off(name, off) and name not in dict(rows):
            rows.append((name, int(pic.group(1)) if pic else 0))
    if any(n for _, n in rows):
        rows = sorted((r for r in rows if r[1]), key=lambda r: r[1])
    return {name: i for i, (name, _) in enumerate(rows, start=1)}


_DEFINED = re.compile(r"^[\s*_-]*<Subject (\d+)>([^\n]*)", re.M | re.I)


def prompt_people(prompt, names):
    """{name: N} from a finished prompt's subject_definitions: each
    <Subject N> is the person named first in its first line."""
    out, seen = {}, set()
    for m in _DEFINED.finditer(prompt or ""):
        n, said = int(m.group(1)), _norm(m.group(2))
        if n in seen:
            continue
        seen.add(n)
        at = {}
        for name in names:
            w = _norm(name)
            i = next((i for i in range(len(said) - len(w) + 1) if w and said[i:i + len(w)] == w), None)
            if i is not None:
                at[name] = (i, -len(w))
        who = min(at, key=at.get, default=None)
        if who is not None and who not in out:
            out[who] = n
    return out


def with_ids(lines, earlier, people=None, taken=0):
    """The clip's lines for the prompt writer, each with "sid", its speaker's
    ID in H3's notation. A person who is a <Subject N> is SN, whoever speaks
    first: with two numbers that could differ, the writer took one for the
    other and gave people each other's lines. Everyone else is numbered in
    the order they're first heard, past those. people: {name: N}. taken: the
    highest <Subject N> there is. earlier: the clips before, whose prompts'
    own IDs are kept where there are no subjects."""
    ids = {tuple(_norm(name)): "S%d" % n for name, n in (people or {}).items()}
    strangers = False

    def number(line):
        who = tuple(_norm(line["speaker"]))
        if who and who not in ids and not strangers:
            ids[who] = "S%d" % (1 + max([taken] + [int(s[1:]) for s in ids.values()]))
        return ids.get(who)
    for c in earlier:
        tags = _tagged(c.get("prompt"))
        for line, i, _ in _match_tags(tags, c.get("lines") or []):
            if not line or not tags[i][0]:
                continue
            who = tuple(_norm(line["speaker"]))
            if not who or re.fullmatch(r"s\d+", who[0]) and len(who) == 1:
                strangers = not people        # an ID nobody's name is known for
            elif not people and who not in ids and tags[i][0] not in ids.values():
                ids[who] = tags[i][0]
        for line in c.get("lines") or []:
            number(line)        # heard in the film, though the prompt gives no ID
    return [dict(l, sid=number(l)) if number(l) else l for l in lines]


_PAIR = re.compile(r"(<Subject (\d+)>(?:\s*\([^()\n]*\))??\s*\(\s*S)(\d+)(\s*\))", re.I)


# where a sentence starts: after another one, a line break, or what was said
_STARTS = re.compile(r"(?:[.!?][\"')\u201d]*\s+|\n\s*|\]\s+)")


def name_speakers(prompt, lines, names):
    """A finished prompt with every line's speaker named. The writer may open
    a line with "She answers", and the last speaker named before it is then
    somebody else. Only for people who are a <Subject N> in it, and only
    where the line is the one it was given. lines: the clip's."""
    people = {tuple(_norm(name)): n for name, n in prompt_people(prompt, names).items()}
    spots = [m for m in _SPEECH.finditer(prompt) if _norm(_MARKS.sub(" ", m.group(1)))]
    tags = _tagged(prompt)
    if not people or len(spots) != len(tags):
        return prompt
    out, last, edits = "", "", []
    first = {i: line for line, i, _ in _match_tags(tags, lines) if line}
    for i, (sid, _) in enumerate(tags):
        n = people.get(tuple(_norm(first[i]["speaker"]))) if i in first else None
        if sid or not n or last == "S%d" % n:
            last = sid or last
            continue
        last = "S%d" % n
        start, end = spots[i - 1].end() if i else 0, spots[i].start()
        for s in _STARTS.finditer(prompt, start, end):
            start = s.end()
        edits.append((start, end, n, first[i]["speaker"]))
    at = 0
    for start, end, n, name in edits:
        who, said = "<Subject %d> (S%d)" % (n, n), prompt[start:end]
        opens = re.match(r"\s*(?:She|He|They|%s|<Subject %d>)(?=[\s,])" % (re.escape(name), n), said, re.I)
        own = list(re.finditer(r"<Subject %d>(?!\s*\()" % n, said))
        if opens:
            said = re.match(r"\s*", said).group(0) + who + said[opens.end():]
        elif own:
            said = said[:own[-1].start()] + who + said[own[-1].end():]
        else:
            said = re.sub(r"[\s:,.]*$", "", said)
            said += (", " if said.strip() else " ") + who + " says: "
        out += prompt[at:start] + said
        at = end
    return out + prompt[at:]


def match_ids(prompt):
    """A prompt with every person's speaker ID the same number as their
    <Subject N>. Who speaks a line is its subject tag's to say; the ID only
    follows it. A speaker who is no subject keeps theirs, unless it is now
    somebody else's."""
    pairs = [(int(m.group(2)), int(m.group(3))) for m in _PAIR.finditer(prompt or "")]
    if not pairs:
        return prompt
    to, used = {}, {n for n, _ in pairs}
    for n, sid in pairs:
        to.setdefault(sid, set()).add(n)
    to = {sid: min(ns) if len(ns) == 1 else sid for sid, ns in to.items()}
    free = max([int(n) for n in re.findall(r"<Subject (\d+)>", prompt, re.I)]
               + [int(x[1:]) for x in _SPEAKER_ID.findall(prompt)]) + 1
    bare = re.sub(_PAIR, "", prompt)
    for x in dict.fromkeys(int(x[1:]) for x in _SPEAKER_ID.findall(bare)):
        if x not in to and x in used:
            to[x], free = free, free + 1
    prompt = _SPEAKER_ID.sub(lambda m: "(S%d)" % to.get(int(m.group(1)[1:]), int(m.group(1)[1:])), prompt)
    return _PAIR.sub(lambda m: m.group(1) + m.group(2) + m.group(4), prompt)


def people_note(people, first):
    """Which <Subject N> each person is, for ids_note(). first: clip 1, whose
    prompt defines them."""
    if not people:
        return ""
    who = ", ".join("<Subject %d> %s" % (n, name) for name, n in sorted(people.items(), key=lambda p: p[1]))
    return ("In subject_definitions the people come first, in this order: %s. Leave out anyone who "
            "isn't taken from a reference, with no gap in the numbers." % who) if first else \
        "The people are: %s." % who


def ids_note(lines, subjects=None):
    """What the speaker IDs in with_ids()'s lines are. subjects: None when
    the format has no <Subject N> tags, else people_note()."""
    if not any(l.get("sid") for l in lines):
        return ""
    return "The (S#) after a name is that person's speaker ID: use it as given. " + (
        "It counts the order in which people first speak in the film." if subjects is None else
        "It is the same number as their <Subject N>, whoever speaks first. Write each line of "
        "someone on screen under their own <Subject N>." + (" " + subjects if subjects else ""))


def offscreen_note(lines, off):
    """How to write the off-screen speakers who talk in these lines."""
    names = [n for n in off if any(l["speaker"] and _is_off(l["speaker"], {n: 1}) for l in lines)]
    if not names:
        return ""
    who = "\n".join("- %s" % off[n] for n in names)
    return ("Off-screen speakers in these lines (heard, never seen):\n" + who + "\n"
            "Each is not a referenced subject: give them their own speaker ID (the one after "
            "their name, when there is one), write a short description of their voice in place of <Subject N>, and never tag their line "
            "with an on-screen subject's <Subject N>. Right after each of their lines, state "
            "that the on-screen character's lips stay closed.")


def pace_note(lines, seconds, cut):
    """How long a clip's lines take and where the rest of its time goes, in
    numbers, so the talk isn't stretched to fill the clip. cut: the last
    line, or the talk, goes on in the next clip."""
    if not lines or not seconds:
        return ""
    if too_long(lines, seconds):       # a block the user gave one clip
        return ("Timing: these lines are more than this clip comfortably holds. They are spoken "
                "briskly, start right away and run on from one to the next with no pauses.")
    takes = min(seconds, sum(words(l["text"]) for l in lines) / WORDS_PER_SECOND)
    left = seconds - takes
    out = ("Timing: spoken at a normal conversational pace, with the words of each line "
           "running on from one to the next, these lines take about %.1f of the %.1f seconds "
           "this clip has for speech." % (takes, seconds))
    if left >= 0.5:
        first = bool(lines[0].get("cont"))
        where = (("between the lines" if len(lines) > 1 else "at a natural break in the line")
                 if first and cut else "after the last line" if first
                 else "before the first line" if cut else "before the first line or after the last")
        out += (" The other %.1f seconds are action %s. They are not spread through the lines."
                % (left, where))
    return out


def required_dialogue(lines, off=None, seconds=0, cut=False, subjects=None):
    """The opening section of a clip request: the lines spoken in this clip,
    stated as a requirement that outranks the beat and every speech rule.
    lines: with_ids(). subjects: see ids_note()."""
    if not lines:
        return ("REQUIRED DIALOGUE\nNo one speaks in this clip. This overrides the beat, the "
                "plan and every other rule about speech.")
    return "\n".join(p for p in [
        "REQUIRED DIALOGUE\nThese lines are spoken in this clip, word for word, in this "
        "order, and nothing else is said. This overrides the beat, the plan and every "
        "other rule about speech, including any rule to invent dialogue or keep to a word "
        "count.\n" + lines_text(lines, True, off),
        ids_note(lines, subjects), pace_note(lines, seconds, cut), offscreen_note(lines, off or {})] if p)


# ---------------------------------------------------------------------------
# music videos: the words sung in each clip
# ---------------------------------------------------------------------------

_STAMP = re.compile(r"\[(\d+):(\d{1,2}(?:[.:]\d+)?)\]")
_TAG_LINE = re.compile(r"^\s*(?:\[[^\]]*\]|-+)\s*$")       # [Chorus], [ar:...], or a lone dash


_WORD_STAMP = re.compile(r"<(\d+):(\d{1,2}(?:[.:]\d+)?)>")


def _seconds(m, s):
    return int(m) * 60 + float(s.replace(":", "."))


def with_word_times(text, times):
    """The lyrics with a <mm:ss.xx> in front of every word whose time is
    known, as an .lrc with word times has them. times: {a line's text: for
    each time it's sung, {"o": [seconds from the line's start to each of its
    pieces]}}. A line whose words were changed since has none."""
    if not isinstance(times, dict) or not times:
        return text
    used, out = {}, []
    for ln in (text or "").splitlines():
        m = _STAMP.match(ln.strip()) if len(_STAMP.findall(ln)) == 1 else None
        said = _STAMP.sub("", ln).strip()
        n = used[said] = used.get(said, -1) + 1
        known = times.get(said)
        known = known[n] if m and isinstance(known, list) and n < len(known) else None
        starts = known.get("o") if isinstance(known, dict) else None
        line = (parse_user_dialogue(said) or [None])[0]
        ps = [p for p, _ in pieces(line["text"])] if line else []
        real = [p for p in ps if _norm(p)]
        if not isinstance(starts, list) or not real or len(starts) != len(real) \
                or not all(isinstance(x, (int, float)) for x in starts):
            out.append(ln)
            continue
        t, left = _seconds(*m.groups()), list(starts)
        marked = "".join(("<%02d:%05.2f>" % divmod(max(0.0, t + left.pop(0)), 60) if _norm(p) else "") + p
                         for p in ps)
        out.append(m.group(0) + (line["speaker"] + ": " if line["speaker"] else "") + marked)
    return "\n".join(out)


def _word_marks(ln):
    """A line with <mm:ss.xx> times -> (its text, when each piece is sung).
    A time may stand before a word, or before a syllable of one."""
    marks = list(_WORD_STAMP.finditer(ln))
    if not marks:
        return ln, None
    spots = [(_seconds(*m.groups()), ln[m.end():n.start() if n else len(ln)])
             for m, n in zip(marks, marks[1:] + [None])]
    # with no space anywhere, every time starts a word of its own
    joint = "" if _CJK.search(ln) or any(re.search(r"\s", x) for _, x in spots[:-1]) else " "
    said, times = "", []              # the words, and a time for each letter
    for k, (t, words) in enumerate(spots):
        words = (joint if said else "") + (words if said else words.lstrip())
        later = spots[k + 1][0] if k + 1 < len(spots) else t + 0.4 * len(pieces(words))
        each = min(0.1, max(0.0, later - t) / max(1, len(words.strip())))
        lead = len(words) - len(words.lstrip())
        times += [t + max(0, c - lead) * each for c in range(len(words))]
        said += words
    out, at = [], 0
    for p, _ in pieces(said):
        at = said.index(p, at)
        out.append(times[at])
        at += len(p)
    return ln[:marks[0].start()] + said, out


def parse_song(text):
    """The lyrics as typed -> (timed, parts). With a [mm:ss.xx] time on the
    lines, parts are the lines in order, each with its time "t", how long
    it's sung, "for", and when each piece of it is, "when", if the words have
    times too. Without, parts are blocks between empty lines, one per
    clip; a block holding only a dash or a [note] has no singing."""
    timed, blocks, block, used = [], [], [], False
    for ln in (text or "").splitlines():
        stamps = _STAMP.findall(ln)
        if stamps:
            bare = _STAMP.sub("", ln)
            said, starts = _word_marks(bare)
            line = (parse_user_dialogue(re.sub(r"\s+", " ", said).strip()) or [None])[0]
            if not line or len(starts or ()) != len(pieces(line["text"])):
                starts = None
            first = _seconds(*stamps[0])
            for m, s in stamps:
                t = _seconds(m, s)
                timed.append((t, dict(line, when=[x + t - first for x in starts]) if starts else line))
        elif not ln.strip():
            if used:
                blocks.append(block)
            block, used = [], False
        else:
            used = True
            if not _TAG_LINE.match(ln):
                block += parse_user_dialogue(ln)
    if used:
        blocks.append(block)
    if not timed:
        return False, blocks
    timed.sort(key=lambda x: x[0])
    out = []
    for i, (t, line) in enumerate(timed):
        if line and _norm(line["text"]):
            sung = max(1.5, words(line["text"]) / 1.5)
            later = next((u for u, _ in timed[i + 1:] if u > t), None)
            out.append(dict(line, t=t, **{"for": min(sung, later - t) if later else sung}))
    return True, out


def song_lines(text, k, begins, frames, fps, held):
    """The words sung in clip k. begins: where in the song the clip's own
    part starts, in seconds. Timed lyrics are cut word by word at the clip's
    edges, and carry when they're sung in the clip; the frames cut from its
    end count, since the song plays on under them."""
    timed, parts = parse_song(text)
    if not timed:
        return [dict(l, sung=True) for l in parts[k - 1]] if k <= len(parts) else []
    ends = begins + (frames - held) / float(fps)
    out = []
    for l in parts:
        ps = pieces(l["text"])
        known = l.get("when")
        when = [x + 0.15 for x in known] if known else \
            [l["t"] + l["for"] * (i + 0.5) / len(ps) for i in range(len(ps))]
        inside = [i for i, t in enumerate(when) if begins <= t < ends]
        if inside:
            at = max(known[inside[0]] if known else l["t"] + l["for"] * inside[0] / len(ps),
                     l["t"], begins) - begins
            out.append({"speaker": l["speaker"], "sung": True, "at": round(at + held / float(fps), 2),
                        "text": "".join(ps[i][0] for i in inside).strip()})
    return out


def delivered(frames, fps, held, trim):
    """Seconds of film a clip adds, so of song too."""
    return speech_seconds(frames, fps, held, trim)


def song_begins(entries, start, frames, fps, held, trim):
    """Where in the song the clip after these entries starts."""
    return float(start) + sum(
        e.get("delivered") or delivered(frames, fps, held if e["clip"] > 1 else 0, trim)
        for e in entries)


def song_plan(text, song, entries, first, last, frames, fps, held, trim):
    """What the planner is told of the song: the words sung in each clip it
    writes a beat for."""
    at = song_begins(entries[:first - 1], song.get("start") or 0, frames, fps, held, trim)
    out = ["The film is a music video for a finished song."]
    for n in range(first, last + 1):
        h = held if n > 1 else 0
        said = " / ".join(l["text"] for l in song_lines(text, n, at, frames, fps, h))
        out.append("Clip %d: %s" % (n, said or "no singing"))
        at += delivered(frames, fps, h, trim)
    return "\n".join(out)


def required_song(lines, audio, subjects=None):
    """REQUIRED DIALOGUE for a music video's clip. audio: the number H3 knows
    the song by as a reference sound, or 0 when it isn't one. lines,
    subjects: as in required_dialogue()."""
    song = ("The song is <Audio %d>. It is used in full: <Audio %d> has its line in "
            "subject_definitions as the song performed in the clip, its retention_analysis "
            "marker is fully_copy, and the task types include audio reuse." % (audio, audio)
            if audio else "The finished song already plays over the whole clip.")
    if not lines:
        return ("REQUIRED DIALOGUE\nNo one sings or speaks in this clip: the song plays on "
                "without words and mouths stay closed. This overrides the beat, the plan and "
                "every other rule about speech.\n" + song)
    text = "\n".join("%s%s" % (lines_text([l], False),
                               "  (sung from %.1f s)" % l["at"] if "at" in l else "")
                     for l in lines)
    return ("REQUIRED DIALOGUE\nThis clip is part of a music video. These words are sung or "
            "rapped in it, word for word, in this order, and nothing else is said or sung. "
            "Each line is written in the format's speech notation with the speech verb sings: "
            "<Subject N> (S#) sings: <d>[en]the words</d>. The performer's mouth, breath, body "
            "and timing follow the song. This overrides the beat, the plan and every other rule "
            "about speech. Words from earlier clips may come back, as they do in a song.\n"
            + text + "\n" + "".join(n + "\n" for n in [ids_note(lines, subjects)] if n)
            + song + " Add no other music, voices or sounds.")


def spoken_so_far(entries):
    out = []
    for c in entries:
        if c.get("lines"):
            out.append("Clip %d:\n%s" % (c["clip"], lines_text(c["lines"], False)))
    return "\n".join(out)


def new_lines(script, entries, waiting):
    """The script without lines that were already spoken, are waiting to be
    spoken, or come twice in it."""
    known = [l for c in entries for l in c.get("lines") or []] + list(waiting)
    out = []
    for l in script:
        if not said_before(l, known):
            out.append(l)
            known.append(l)
    return out


def starts_fresh(data, k, job):
    """Whether clip k's talk is written anew, without the lines the LLM left
    waiting: they were written for the plan as it was, and the user has asked
    for something else with Rewrite, a beat of their own or a steer."""
    return bool((job.get("rewrite") and k <= len(data["clips"])) or (job.get("steer") or "").strip()
                or k in (data.get("rewritten") or []))


def cut_line(prev):
    """The line the clip stopped in the middle of, or None."""
    queue, lines = prev.get("queue_after") or [], prev.get("lines") or []
    return lines[-1] if lines and (queue[0].get("cont") if queue else prev.get("cut")) else None


def finish_cut(cut, script):
    """The new lines, the first one marked as the rest of the cut line when
    its speaker goes on, without the words already said."""
    if not cut or not script or _norm(script[0]["speaker"]) != _norm(cut["speaker"]):
        return script
    first = dict(script[0], cont=True)
    said, new = _norm(cut["text"]), first["text"]
    if said and _norm(new)[:len(said)] == said:
        ps = pieces(new)
        n = next((n for n in range(1, len(ps)) if _norm(_cut(ps, n)[0]) == said), 0)
        if n:
            first["text"] = _cut(ps, n)[1]
    return [first] + script[1:]


def write_dialogue(cfg, data, k, waiting, entries, motion, seconds, seed, think, steer="", cut=None):
    """New lines for this clip's beat, after what's already waiting. Skipped
    when what's waiting already fills the clip. cut: the line the last clip
    stopped in the middle of, whose ending is written anew."""
    if sum(words(l["text"]) for l in waiting) >= int(seconds * WORDS_PER_SECOND):
        return []
    beats = data["beats"]
    mine = user_beat(data, k)
    now = ("THIS STRETCH (BEAT %d, WRITTEN BY THE USER): %s" % (k, mine) if mine
           else "THIS STRETCH (BEAT %d): %s" % (k, beats[str(k)]))
    if str(k + 1) in beats:
        now += "\nAFTER IT (BEAT %d): %s" % (k + 1, beats[str(k + 1)])
    msg = "\n\n".join(p for p in [
        "USER'S REQUEST\n" + data.get("idea", ""),
        data["plan_header"],
        "CONVERSATION SO FAR\n" + (spoken_so_far(entries) or "nothing yet"),
        "STILL TO BE SPOKEN\n" + (lines_text(waiting, False) or "nothing"),
        ("CUT OFF\n%s was in the middle of a sentence when the last clip ended. The last words "
         "heard: \"%s\"\nIf anyone speaks now, the first line is %s going on from exactly there: "
         "only the words that come next, ending the sentence in a way that serves WHAT HAPPENS NOW."
         % (cut["speaker"] or "The speaker", cut["text"], cut["speaker"] or "the same speaker")) if cut else "",
        "WHAT HAPPENS NOW\n" + now,
        direction(steer, k),
        ("ON SCREEN NOW\n" + motion) if motion else "",
        "TIME\n%.1f seconds of speech at most in the next clip." % seconds,
    ] if p)
    system = cfg.prompt("dialogue")
    script = parse_script(cfg.ask(system, msg, seed=seed, think=think))
    fresh = new_lines(script, entries, waiting)
    if script and not fresh:
        log.info("[Story] The dialogue repeated earlier lines; asking again.")
        again = msg + ("\n\nYOUR LAST DRAFT WAS REJECTED: every line had already been spoken. "
                       "Write lines that move the conversation forward from where it is.")
        script = parse_script(cfg.ask(system, again, seed=seed + 1, think=think))
        fresh = new_lines(script, entries, waiting)
    return finish_cut(cut, fresh)


# ---------------------------------------------------------------------------
# your own dialogue: when given, it is the film's whole dialogue
# ---------------------------------------------------------------------------

def parse_user_dialogue(text):
    """your_dialogue -> lines, one per line of the box: "Name: words", or
    just words (spoken with no named speaker). The wide colon and the corner
    quotes of Japanese and Chinese count as well."""
    out = []
    for ln in (text or "").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        m = re.match("^([^:\uff1a\"\u201c\u300c\u300e]{1,40}?)\\s*[:\uff1a]\\s*(.+)$", ln)
        if m and not re.search("[.!?\u3002\uff01\uff1f]", m.group(1)):
            out.append({"speaker": m.group(1).strip().strip("*_ "),
                        "text": m.group(2).strip().strip(_QUOTES).strip()})
        else:
            out.append({"speaker": "", "text": ln.strip(_QUOTES).strip()})
    return out


def dialogue_blocks(text):
    """Your dialogue with an empty line between blocks -> the lines of each
    block, one block per clip. A block holding only a dash or a [note] is a
    clip where no one speaks. [] when there is no empty line between lines:
    then it's handed out by time."""
    blocks, block = [], None
    for ln in (text or "").splitlines() + [""]:
        if not ln.strip():
            if block is not None:
                blocks.append(block)
            block = None
            continue
        block = block or []
        if not _TAG_LINE.match(ln):
            block += parse_user_dialogue(ln)
    return blocks if len(blocks) > 1 else []


def dialogue_plan(text, clips=0, room=None):
    """What the planner is told of your dialogue: which clip each line is
    spoken in, in blocks by yours, else by what fits (room(clip): seconds of
    speech). As typed without room: once the film is under way, waiting_note()
    has what's left."""
    rows = list(enumerate(dialogue_blocks(text), 1))
    if not rows and room:
        rows = [r for r in by_clip(parse_user_dialogue(text), 1, room) if not clips or r[0] <= clips]
    if not rows:
        return text or "none"
    return "\n".join(["Laid out by clip."] + _clip_rows(rows) + ["Any clip after that: no one speaks"])


def too_long(lines, seconds):
    """(words, words that fit) when a clip's lines are too long to be said in
    it even a touch fast, else None."""
    n = sum(words(l["text"]) for l in lines)
    return (n, int(seconds * WORDS_PER_SECOND)) if n > int(seconds * WORDS_FAST) else None


def remaining_user_lines(script, entries):
    """Your lines not yet spoken, in order. A line cut off at the end of the
    last clip comes back as its unspoken rest. Your lines are followed
    through what was spoken from the start, so a short line isn't taken for
    part of another, and one you reworded after it was spoken isn't said
    again when later lines show the film is past it."""
    spoken = [w for c in entries for l in c.get("lines") or [] for w in _norm(l["text"])]
    want = [_norm(l["text"]) for l in script]
    at, done = 0, 0
    for i, w in enumerate(want):
        n = len(w)
        k = next((k for k in range(at, len(spoken) - n + 1) if spoken[k:k + n] == w), None) \
            if n else None
        if k is not None and (k == at or n >= 3):
            at, done = k + n, i + 1
    rest = [dict(l) for l in script[done:]]
    tail = spoken[at:]
    if not rest or not tail:
        return rest
    w = want[done]
    if difflib.SequenceMatcher(None, " ".join(tail), " ".join(w)).ratio() >= 0.85 \
            and len(tail) >= len(w):
        return rest[1:]            # its wording changed after it was spoken
    ps = pieces(script[done]["text"])
    for n in range(len(ps) - 1, 0, -1):
        first, more = _cut(ps, n)
        head = _norm(first)
        if head and (head == tail or (len(head) >= 2 and tail[-len(head):] == head)):
            return [dict(script[done], text=more, cont=True)] + rest[1:]
    return rest


def waiting_lines(entries, k, user_script, src):
    """What waits to be spoken when clip k starts."""
    if user_script:
        prev = entries[k - 2] if k > 1 else None
        if prev is not None and prev.get("dialogue_src") == src:
            return [dict(l) for l in prev.get("queue_after") or []]
        return remaining_user_lines(user_script, entries[:k - 1])
    if k > 1 and not entries[k - 2].get("dialogue_src"):
        return [dict(l) for l in entries[k - 2].get("queue_after") or []]
    return []          # your lines were cleared: the LLM writes from here


# ---------------------------------------------------------------------------
# your own edit of a prompt: what it says is what was said
# ---------------------------------------------------------------------------

_SPEAKER_ID = re.compile(r"\(\s*(S\d+)\s*\)", re.I)


def _tagged(prompt):
    """[(speaker ID or "", the words as written)] for each speech tag."""
    out, at = [], 0
    for m in _SPEECH.finditer(prompt or ""):
        ids = _SPEAKER_ID.findall(prompt[at:m.start()])
        words_ = " ".join(_MARKS.sub(" ", m.group(1)).split())
        if _norm(words_):
            out.append((ids[-1].upper() if ids else "", words_))
        at = m.end()
    return out


def _match_tags(tags, lines):
    """[(line or None, first tag, tag after the last)]: the tags in order,
    each run of them that makes up one of the lines given to that line."""
    out, i, free = [], 0, list(lines)
    while i < len(tags):
        hit, said = None, []
        for j in range(i, len(tags)):
            said += _norm(tags[j][1])
            hit = next((l for l in free if _said(l["text"]) == said), None)
            if hit:
                break
        if hit:
            free.remove(hit)
            out.append((hit, i, j + 1))
            i = j + 1
        else:
            out.append((None, i, i + 1))
            i += 1
    return out


def edit_prompt(data, k, text):
    """Save the user's own version of clip k's prompt, and read back what is
    spoken in it, so later clips carry on from what was really said. Lines
    left alone stay as they are, one taken out is gone for good, and one
    moved up from those waiting isn't said again. Who speaks a new line comes
    from its speaker ID, as used in this clip and the ones before."""
    entry = data["clips"][k - 1]
    old, waiting = entry.get("lines") or [], entry.get("queue_after") or []
    before, after = _tagged(entry["prompt"]), _tagged(text)
    entry.update(prompt=text, edited=True)
    if [_norm(w) for _, w in before] == [_norm(w) for _, w in after] or \
            (not after and not before):
        return entry           # nothing spoken was touched, or there are no tags to read
    who = {}
    for c in data["clips"][:k - 1]:
        for line, i, _ in _match_tags(_tagged(c["prompt"]), c.get("lines") or []):
            if line:
                who[_tagged(c["prompt"])[i][0]] = line["speaker"]
    for line, i, _ in _match_tags(before, old):
        if line:
            who[before[i][0]] = line["speaker"]
    lines = []
    for line, i, _ in _match_tags(after, old + waiting):
        sid, said = after[i]
        lines.append(dict(line) if line else
                     {"speaker": who.get(sid, "") if sid else "", "text": said})
    if not lines or not old or _norm(lines[-1]["text"]) != _norm(old[-1]["text"]):
        entry.pop("cut", None)
    entry["lines"] = lines
    entry["queue_after"] = [w for w in waiting if not _now_said(w, lines)]
    return entry


def _now_said(waiting, lines):
    """Whether a waiting line is spoken after all: whole, or, for the rest of
    a cut line, at the end of a line that was finished."""
    w = _norm(waiting["text"])
    for l in lines:
        t = _norm(l["text"])
        if t == w or (waiting.get("cont") and len(t) > len(w) and t[-len(w):] == w):
            return True
    return False


# ---------------------------------------------------------------------------
# writing clips
# ---------------------------------------------------------------------------

def first_clip_message(data, inventory, mode, frames, fps, trim, spoken, required):
    beat = data["beats"]["1"]
    lines = [
        required,
        "",
        ("The user's request for the whole film is below. Follow its instructions "
         "(generation type, format, style), but show only this clip's moment, not the "
         "whole story."),
        "USER'S REQUEST: " + data.get("idea", ""),
        "",
        ("THIS CLIP (the user's own instruction, which must happen in full in this clip): "
         + beat) if user_beat(data, 1) else "THIS CLIP: " + beat,
        ("Spoken during this moment: the REQUIRED DIALOGUE above." if spoken
         else "No one speaks during this moment."),
        "",
        data["plan_header"],
        "",
        ("The clip ends with the action still under way, since the story continues "
         "in the next clip."),
        "Write the prompt once.",
    ]
    msg = "\n".join(lines) + "\n\nVideo duration: %.2f seconds." % (frames / fps)
    if mode == "ref" and inventory:
        msg += "\n\nREFERENCE INVENTORY\n" + inventory
    return msg


def motion_read(cfg, prev, ending, seed):
    """What the last clip's final moments show, read from its ending
    frames: {"jpgs": [bytes], "notes": [text]}."""
    if not ending or not ending.get("jpgs"):
        raise RuntimeError("Clip %d's ending frames aren't available, so the next clip "
                           "can't be written." % prev["clip"])
    if not cfg.can_see:
        raise RuntimeError("Reading the last clip's ending needs a vision file (mmproj) "
                           "under LLM.")
    pics = ending["jpgs"]
    labels = image_labels("\n".join(ending.get("notes") or []), len(pics))
    system = cfg.prompt("motion-read")
    key = fingerprint(getattr(cfg, "identity", ""), system, prev["prompt"], *labels, *pics)
    kept = prev.get("motion") or {}
    if kept.get("key") != key:     # the same frames are only read once
        kept = {"key": key, "text": cfg.ask(system, "THE CLIP'S PROMPT\n" + prev["prompt"],
                                            pics, labels, seed=seed)}
        prev["motion"] = kept
    return kept["text"]


def continuation_message(data, k, motion, steer, frames, fps, held, trim, spoken, required,
                         last_frame="", inventory="", layout="", recent=None):
    """recent: the last clip as the writer should see it, see voices_now()."""
    beats = data["beats"]
    mine = user_beat(data, k)
    plan = [data["plan_header"], "",
            "THIS CLIP'S BEAT (BEAT %d): see YOUR BEAT." % k if mine else
            "THIS CLIP'S BEAT (BEAT %d): %s" % (k, beats[str(k)]),
            "Spoken during it: the REQUIRED DIALOGUE." if spoken else
            "No one speaks during it."]
    if str(k + 1) in beats:
        plan.append("NEXT BEAT (BEAT %d, a rough direction that may change): %s"
                    % (k + 1, beats[str(k + 1)]))
    story = story_so_far(data["clips"][:k - 2] + [recent or data["clips"][k - 2]])
    return "\n\n".join([
        required,
    ] + (["YOUR BEAT\n" + mine] if mine else []) + [
        "USER'S REQUEST\n" + data.get("idea", ""),
        "STORY PLAN\n" + "\n".join(plan),
        "STORY SO FAR\n" + story,
    ] + (["REFERENCES\n" + inventory] if inventory else []) + [
        "END OF PREVIOUS CLIP\n" + motion,
        "THIS CLIP\n" + timing_line(frames, fps, held, trim),
        "DIRECTION\n" + (steer.strip() or "none"),
    ] + (["LAST FRAME\n" + last_frame] if last_frame else [])
      + (["FORMAT\n" + layout] if layout else []))


# ---------------------------------------------------------------------------
# writing a clip
# ---------------------------------------------------------------------------

def write_clip(llm, data, k, job, log=print):
    """Write clip k's prompt into data (clips after k are dropped: they no
    longer follow from it). Returns (entry, note).

    job: idea, dialogue (the user's own lines, or ""), clips (planned
    count, 0 = open-ended), steer, steers (every clip's: {clip: text}), mode ("ref" or "t2v"), refs
    ([{"n", "jpg", "note"}]), frames, fps, held, trim (this clip's timing),
    ending (the last clip's ending, {"jpgs", "notes"}; k > 1), think
    (the dialogue step may think), seed, media (reference videos and sounds,
    see inventory_for), song (a music video, dialogue being its lyrics:
    {"start": where in the song clip 1 starts, "audio": the song's number as
    a reference sound, or 0}), ref_ids (each reference's label and its
    file's stamp, to tell when one was swapped), rewrite (the user pressed
    Rewrite on this clip), voices (the chain's saved voices, see
    pick_voices())."""
    entries = data["clips"]
    if k < 1 or k > len(entries) + 1:
        raise RuntimeError("Clip %d can't be written yet: the story has %s."
                           % (k, "clips 1 to %d" % len(entries) if entries else "no clips"))
    idea = (job.get("idea") or "").strip()
    joining = k > 1 and not data.get("plan_header")       # clips made without Story
    if (k == 1 or joining) and not idea:
        raise RuntimeError("Write a story idea first." if k == 1 else
                           "Write a story idea first: what the film is, and what happened in "
                           "it so far.")
    song = job.get("song")
    src = (job.get("dialogue") or "").strip()
    user_script = [] if song else parse_user_dialogue(src)
    blocks = [] if song else dialogue_blocks(src)       # one block per clip
    mine = blocks[k - 1] if k <= len(blocks) else []
    clips = int(job.get("clips") or 0)
    steer = (job.get("steer") or "").strip()
    steers = job.get("steers") or {}
    seed = int(job.get("seed") or 1)
    think = True if job.get("think") else None      # None: as the LLM is set up
    frames, fps = int(job["frames"]), float(job["fps"])
    held = 0 if k == 1 else int(job.get("held") or 0)
    trim = int(job.get("trim") or 0)
    note = ""
    if k > 1 and data.get("idea") and idea and idea != data["idea"]:
        note = ("The story idea changed, but this story is already under way with "
                "the old one. Start over to use the new idea.")
    if k > 1 and data.get("beats") and data.get("dialogue", "") != src:
        data["dialogue"] = src          # the beats ahead are re-planned around it
    data["mode"] = job.get("mode") or data.get("mode") or "ref"
    keyframes = (job.get("keyframes") or {}) if data["mode"] == "fl" else {}

    if data["mode"] == "ref":
        inventory = inventory_for(llm, data, job.get("refs") or [], seed, job.get("media") or [],
                                  job.get("refmods") or [])
    elif keyframes:
        inventory = keyframe_inventory(llm, data, keyframes, seed)
    else:
        inventory = ""
    ahead = job.get("ahead", EXTEND_BY)
    later_held = int(job.get("held") or 0)
    lyrics, sung = "", []
    if song:
        lyrics = song_plan(src, song, entries, k, clips or k + _ahead(ahead) - 1,
                           frames, fps, later_held, trim)
        sung = song_lines(src, k, song_begins(entries[:k - 1], song.get("start") or 0, frames,
                                              fps, later_held, trim), frames, fps, held)
        timed, parts = parse_song(src)
        if not timed and k > len(parts):
            note = ((note + "\n") if note else "") + \
                "There are no lyrics for clip %d, so no one sings in it." % k

    if blocks:
        room = speech_seconds(frames, fps, held, trim)
        over = too_long(mine, room)
        more = ("There is no block of dialogue for clip %d, so no one speaks in it." % k
                if k > len(blocks) else
                "Clip %d's dialogue is %d words and about %d fit, so it may sound rushed or be cut "
                "off. Move some of it to another block, or make the clip longer."
                % ((k,) + over) if over else "")
        if more:
            note = ((note + "\n") if note else "") + more

    def required(spoken, waiting, seconds, people):
        tags = people_note(people, k == 1) if data["mode"] == "ref" else None
        return required_song(spoken, int(song.get("audio") or 0), tags) if song else \
            required_dialogue(spoken, offscreen(data["plan_header"]), seconds, bool(waiting), tags)

    def names_so_far(spoken):
        return list(dict.fromkeys(cast(data["plan_header"]) + [
            l["speaker"] for ls in [c.get("lines") or [] for c in entries[:k - 1]] + [spoken]
            for l in ls if l["speaker"]]))

    def voiced(spoken, people):
        return pick_voices(spoken, job.get("voices") if data["mode"] == "ref" and not song
                           else None, names_so_far(spoken), people)
    refs_now = job.get("ref_ids") or {}
    if k > 1 and inventory and data["mode"] == "ref":
        inventory += reference_changes(entries[k - 2].get("refs"), refs_now)
    if k == 1:
        plan_new(llm, data, idea, src, clips, inventory, frames, fps, later_held, trim, seed,
                 ahead, lyrics, steer, steers)
        data["plan_refs"] = refs_now       # what the plan's characters were taken from
        seconds = speech_seconds(frames, fps, 0, trim)
        if song:
            spoken, waiting = sung, []
        elif blocks:
            spoken, waiting = mine, []
        elif user_script:
            spoken, waiting = fit_lines(waiting_lines([], 1, user_script, src), seconds)
        else:
            spoken, waiting = fit_lines(
                write_dialogue(llm, data, 1, [], [], "", seconds, seed, think, steer), seconds)
        people = plan_people(data["plan_header"]) if data["mode"] == "ref" else {}
        given = with_ids(spoken, [], people)
        used, left = voiced(spoken, people)
        msg = first_clip_message(data, "\n".join(p for p in (inventory, voices_note(used)) if p),
                                 data["mode"], frames, fps, trim, spoken,
                                 required(given, waiting, seconds, people))
        kind = first_last_kind(keyframes) if data["mode"] == "fl" else data["mode"]
        pics, labels = [], []
        if kind in ("i2v", "l2v", "fl2v"):
            notes, pics, labels = frame_pictures(llm, data, keyframes, kind, seed)
            msg += notes
        if steer:
            msg = "Direction for this clip: " + steer + "\n\n" + msg
        name = FIRST_PROMPT.get(kind, "first-ref")
        system = llm.prompt(name) + ("" if name == "first-ref" else SPEECH_RULE)
        prompt, removed, warnings = write_checked(
            llm, system, msg, given, [],
            seed, data["plan_header"], pics, labels, field_names(system), [v["n"] for v in used])
        data["fields"] = field_names(system)       # the film's format, for every later clip
    else:
        if clips and k > clips:
            raise RuntimeError("Clips is set to %d and they're all written. Raise Clips to "
                               "keep going, or start over." % clips)
        data["clips_planned"] = clips      # the beats ahead are re-planned to fit
        prev = entries[k - 2]
        motion = motion_read(llm, prev, job.get("ending"), seed)
        before = [] if song or blocks else waiting_lines(entries, k, user_script, src)
        llm_talks = not (song or blocks or user_script)
        fresh = llm_talks and starts_fresh(data, k, job)
        if fresh:
            before = []
        cut = cut_line(prev) if llm_talks and not before and not prev.get("dialogue_src") else None
        layout = ""
        if joining:
            plan_join(llm, data, k, idea, src, clips, motion, inventory, frames, fps, held, trim,
                      seed, ahead, before, lyrics, steer, steers)
            data["plan_refs"] = refs_now
            data["fields"] = field_names(prev["prompt"])
        else:
            swapped = swapped_references(data.get("plan_refs"), refs_now) if data["mode"] == "ref" else []
            if plan_update(llm, data, k, motion, inventory, frames, fps, held, trim, seed, ahead,
                           before, lyrics, steer, swapped, steers):
                data["plan_refs"] = refs_now
        if not prev["prompt"].strip():       # no earlier prompt to take the format from
            kind = first_last_kind(keyframes) if data["mode"] == "fl" else data["mode"]
            layout = llm.prompt(FIRST_PROMPT.get(kind, "first-ref"))
            data["fields"] = field_names(layout)
        seconds = speech_seconds(frames, fps, held, trim)
        if song:
            spoken, waiting = sung, []
        elif blocks:
            spoken, waiting = mine, []
        else:
            new = [] if user_script else write_dialogue(
                llm, data, k, before, entries[:k - 1], motion, seconds, seed, think, steer, cut)
            spoken, waiting = fit_lines(before + new, seconds)
        last, pics, labels = "", [], []
        if keyframes.get("last"):
            f = keyframes["last"]
            last = ("The video model ends this clip exactly on the picture given (the last "
                    "frame): " + describe_frame(llm, data, f, "last", seed))
            if writer_sees(llm):
                pics, labels = [f["jpg"]], ["<Picture 1> (the last frame)"]
        people, last_one = {}, next((c["prompt"] for c in reversed(entries[:k - 1]) if c["prompt"].strip()), "")
        if data["mode"] == "ref":
            people = prompt_people(last_one, names_so_far(spoken))
        given = with_ids(spoken, entries[:k - 1], people,
                         max([int(n) for n, _ in _DEFINED.findall(last_one)], default=0) if people else 0)
        used, left = voiced(spoken, people)
        recent = dict(prev, prompt=match_ids(voices_now(prev["prompt"], prev.get("voices"), used)))
        msg = continuation_message(data, k, motion, steer, frames, fps, held, trim, spoken,
                                   required(given, waiting, seconds, people), last,
                                   "\n".join(p for p in (inventory, voices_note(used)) if p)
                                   if data["mode"] == "ref" else "", layout, recent)
        prompt, removed, warnings = write_checked(
            llm, llm.prompt("continuation"), msg, given, entries[:k - 2] + [recent], seed,
            data["plan_header"], pics, labels,
            data.get("fields") or field_names(entries[0]["prompt"]), [v["n"] for v in used])
    prompt = match_ids(prompt)
    if data["mode"] == "ref" and not song:
        prompt = name_speakers(prompt, spoken, names_so_far(spoken))
    if used:
        # a voice the prompt doesn't name isn't sent: H3 would still hear it
        named = named_sounds(prompt)
        dropped = [v["name"] for v in used if v["n"] not in named]
        keep = [v for v in used if v["n"] in named]
        now = {v["n"]: used[0]["n"] + i for i, v in enumerate(keep)}
        prompt = follow_only(renumber(prompt, now), now.values())
        used = [dict(v, n=now[v["n"]]) for v in keep]
        if dropped:
            warnings.append("doesn't use the saved voice of %s, so it isn't sent"
                            % " and ".join(dropped))
    if left:
        note = ((note + "\n") if note else "") + (
            "H3 takes 3 sounds at a time, so the saved voice of %s isn't used in this clip."
            % " and ".join(left))
    if removed:
        note = ((note + "\n") if note else "") + "Cleaned the LLM's answer: removed " + \
            ", ".join(dict.fromkeys(removed)) + "."
        log("[Story] " + note.splitlines()[-1])
    if warnings:
        note = ((note + "\n") if note else "") + "Check this prompt: it " + \
            "; and it ".join(warnings) + "."
        log("[Story] " + note.splitlines()[-1])
    entry = {"clip": k, "prompt": prompt, "beat": data["beats"].get(str(k), ""),
             "lines": spoken, "queue_after": waiting, "dialogue_src": src,
             "steer": steer, "seed": seed, "note": note, "written": time.time(), "edited": False,
             "refs": refs_now, "voices": used, "song": bool(song), "delivered": round(delivered(frames, fps, held, trim), 4)}
    if k > 1:
        entry["after"] = (job.get("ending") or {}).get("from")   # the take it follows
        if fresh and prev.get("queue_after"):       # those lines are never spoken now
            prev["cut"] = bool(cut)
            prev["queue_after"] = []
    data["clips"] = entries[:k - 1] + [entry]
    return entry, note
