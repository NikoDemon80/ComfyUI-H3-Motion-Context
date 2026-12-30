"""Timing lyrics (nexus_lyrics.py) and Story's use of word times, without the
model: what it would hear is made up here, mistakes included.

    python tests/_nexus_lyrics_test.py
"""

import os
import random
import statistics
import sys
import tempfile
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_pkg = types.ModuleType("nxlyr_pkg")
_pkg.__path__ = [ROOT]
sys.modules["nxlyr_pkg"] = _pkg
_tmp = tempfile.mkdtemp(prefix="nx_lyrics_")
# never a real ComfyUI's folders, when the test runs beside one
sys.modules["folder_paths"] = types.SimpleNamespace(models_dir=_tmp, get_output_directory=lambda: os.path.join(_tmp, "output"))
from nxlyr_pkg import nexus_lyrics as ly  # noqa: E402
from nxlyr_pkg import story_engine as eng  # noqa: E402

bad = 0


def check(what, ok, more=""):
    global bad
    if not ok:
        bad += 1
        print("FAIL", what, more)


def near(a, b, by=0.03):
    return abs(a - b) <= by


class Watch:
    def __init__(self):
        self.said = []

    def hear(self, news):
        self.said.append(news)

    def check(self, _=None):
        pass


def heard(*rows):
    return [{"w": w, "start": s, "end": e} for w, s, e in rows]


def main():
    # ---- reading the box ----
    lines, rows = ly.read_lyrics("[Verse]\n[00:10.50]Ana: Hello there, my friend\n\n-\nOh <00:13.00>yeah")
    check("lines and rows", [l["text"] for l in lines] == ["Ana: Hello there, my friend", "Oh yeah"]
          and rows == ["[Verse]", None, "", "-", None] and lines[0]["was"] == 10.5 and lines[1]["was"] is None, (lines, rows))
    check("the name isn't sung", [w.strip() for w in lines[0]["words"]] == ["Hello", "there,", "my", "friend"])
    lines, rows = ly.read_lyrics("[00:20][00:05]Again\n[00:10]Once")
    check("a line with two times is sung twice, in order", [(l["text"], l["was"]) for l in lines]
          == [("Again", 5), ("Once", 10), ("Again", 20)])
    check("language", (ly.language_of("\u3053\u3093"), ly.language_of("Hi"), ly.language_of("Hi", "de"),
                       ly.language_of("")) == ("ja", "en", "de", ""))

    # ---- matching ----
    got = ly.match(["any", "way", "sunshine", "down"], ["anyway", "yeah", "sun", "shine", "down"])
    check("run together and split words", got == [(0, 0, 2), (0, 1, 2), (2, 0, 1), (4, 0, 1)], got)
    check("nothing heard", ly.match(["a", "b"], []) == [None, None] and ly.match([], ["a"]) == [])

    got = ly.match(["want", "you", "home"], ["want", "you", "want", "you", "home"])
    check("a phrase heard twice: the one by the rest of its line", [g[0] for g in got] == [2, 3, 4], got)

    # ---- the pause before a line belongs to nobody ----
    lines, _ = ly.read_lyrics("wait two lives\nI can fake it\nooh\nTime")
    ly.place(lines, heard(("wait", 45.7, 46.2), ("two", 46.2, 46.6), ("lives", 46.6, 47.4), ("I", 47.4, 52.5),
                          ("can", 52.5, 53.2), ("fake", 53.2, 53.5), ("it", 53.5, 54.1), ("Time", 60.0, 75.0)), 90)
    first = [l["times"][0][0] for l in lines]
    check("a first word is counted back from its end", near(first[1], 52.14), first)
    check("a word heard as it is stays", near(first[0], 45.7) and near(lines[1]["times"][1][0], 52.5))
    check("a line by itself after a long pause", near(first[3], 74.46), first)
    check("a line nobody heard is a guess between its neighbours", 54.1 < first[2] < 74.5 and lines[2]["sure"] == 0, first)
    lines, _ = ly.read_lyrics("Love\nIs not")
    ly.place(lines, heard(("is", 32.9, 33.3), ("not", 33.3, 33.9)), 200)
    check("before the first line heard: close to it", 31 < lines[0]["times"][0][0] < 32.9, lines[0])
    lines, _ = ly.read_lyrics("I want you any way")
    ly.place(lines, heard(("I", 1, 1.3), ("want", 1.3, 1.6), ("you", 1.6, 2), ("anyway", 2, 3)), 9)
    check("words heard as one share its time", near(lines[0]["times"][3][0], 2) and near(lines[0]["times"][4][0], 2.5)
          and lines[0]["sure"] == 1, lines[0]["times"])
    lines, _ = ly.read_lyrics("in the city now")
    ly.place(lines, heard(("in", 5, 5.4), ("the", 5.4, 5.4), ("city", 5.4, 6), ("now", 6, 6.4)), 9)
    check("words given one time are spread out", near(lines[0]["times"][1][0], 5.4) and near(lines[0]["times"][2][0], 5.7), lines[0]["times"])

    # ---- lines the user placed stay, only their words are looked for ----
    lines, _ = ly.read_lyrics("[00:10.33]I can tell you lies\n[00:14.00]nobody hears this\nno time yet\n[00:30.00]I can tell you more")
    sound = heard(("I", 8.0, 10.6), ("can", 10.6, 10.9), ("sell", 10.9, 11.2), ("you", 11.2, 11.5), ("lies", 11.5, 12.5),
                  ("I", 30.1, 30.3), ("can", 30.3, 30.6), ("tell", 30.6, 30.9), ("you", 30.9, 31.2), ("more", 45.0, 46.0))
    ly.place(lines, sound, 60)
    free = lines[2]["times"]
    ly.keep_lines(lines, sound, 60)
    first = [[round(t[0], 2) for t in l["times"]] for l in lines]
    check("a placed line stays, its words where they are heard", first[0] == [10.33, 10.6, 10.9, 11.2, 11.5], first)
    check("one nobody heard is spaced from its start", first[1] == [14.0, 14.4, 14.8], first)
    check("one without a time is placed as before", lines[2]["times"] == free)
    check("a word far off in the music is not believed", first[3] == [30.0, 30.3, 30.6, 30.9, 31.3], first)
    text, _w = ly.finished(lines, [None] * 4)
    check("the lines' own times come back the same", [x for x in text.splitlines() if "no time" not in x]
          == ["[00:10.33]I can tell you lies", "[00:14.00]nobody hears this", "[00:30.00]I can tell you more"], text)

    # ---- whole songs, with a word in four missed or misheard ----
    rnd = random.Random(3)
    vocab = ("river window silver morning candle broken highway thunder paper garden falling shadow winter "
             "summer engine mirror ocean little yellow running again never always tonight").split()
    off = []
    for _ in range(12):
        t, truth, chorus = 26.0, [], [[rnd.choice(vocab) for _ in range(6)] for _ in range(4)]
        for _verse in range(4):
            for words in [[rnd.choice(vocab) for _ in range(rnd.randint(4, 8))] for _ in range(6)] + chorus:
                line = []
                for w in words:
                    d = rnd.uniform(.25, .7)
                    line.append((w, t, t + d))
                    t += d
                truth.append(line)
                t += rnd.uniform(.3, 1.5)
            t += 12
        rows = []
        for line in truth:
            if rnd.random() < .06:
                continue
            for w, s, e in line:
                x = rnd.random()
                if x > .12:
                    rows.append(("".join(rnd.sample(w, len(w))) if x < .25 else w, s, e))
        lines, _ = ly.read_lyrics("\n".join(" ".join(w for w, _, _ in l) for l in truth))
        ly.place(lines, heard(*rows), t)
        starts = [x[0] for l in lines for x in l["times"]]
        check("times never go back", all(b >= a - 1e-6 for a, b in zip(starts, starts[1:])))
        off += [abs(l["times"][0][0] - g[0][1]) for l, g in zip(lines, truth)]
    off.sort()
    check("most lines land", statistics.median(off) < 0.05 and off[int(len(off) * .9)] < 0.7,
          (statistics.median(off), off[int(len(off) * .9)]))

    # ---- listening in windows ----
    truth = [("w%d" % i, i * 0.9 + 0.2, i * 0.9 + 0.7) for i in range(100)]
    calls = []

    def listener(x, return_timestamps, generate_kwargs):
        at = 20.0 * len(calls)
        calls.append(generate_kwargs)
        return {"chunks": [{"text": " " + w, "timestamp": (s - at, None if w == "w9" else e - at)}
                           for w, s, e in truth if at <= s < at + len(x["raw"]) / 16000]}
    import numpy as np
    watch = Watch()
    out = ly.listen(listener, np.zeros(16000 * 91, np.float32), "en", watch)
    check("every word once, in its place", [w["w"] for w in out] == [w for w, _, _ in truth]
          and all(near(w["start"], s) for w, (_, s, _) in zip(out, truth)), len(out))
    check("asked in the language", all(c["language"] == "en" for c in calls) and watch.said[0] == "0%", calls[:1])

    # ---- no lyrics: a draft ----
    text = ly.draft(heard(("Hold", 1, 1.4), ("on", 1.4, 1.8), ("I", 1.8, 9.0), ("want", 9.0, 9.4), ("more.", 9.4, 9.9),
                          ("Go", 9.9, 10.2), ("for", 60, 60), ("watching", 60, 60), ("Subscribe", 60, 60)))
    check("a draft has a line to a phrase, and nothing made up", text == "Hold on\nI want more.\nGo", repr(text))

    # ---- what the panel gets, and Story's reading of it ----
    lines, rows = ly.read_lyrics("[Chorus]\nAna: any way now\n\nany way now")
    ly.place(lines, heard(("any", 10, 10.4), ("way", 11, 11.4), ("now", 14, 14.4),
                          ("any", 20, 20.4), ("way", 20.4, 20.8), ("now", 20.8, 21.2)), 30)
    text, words = ly.finished(lines, rows)
    check("times go in front of the lines only", text == "[Chorus]\n[00:10.00]Ana: any way now\n\n[00:20.00]any way now", repr(text))
    check("and the words' beside them", words["Ana: any way now"] == [{"o": [0, 1.0, 4.0], "g": False}], words)
    marked = eng.with_word_times(text, words)
    check("an .lrc with word times", "[00:10.00]Ana: <00:10.00>any <00:11.00>way <00:14.00>now" in marked, marked)
    timed, parts = eng.parse_song(marked)
    check("read back", timed and [round(x, 2) for x in parts[0]["when"]] == [10, 11, 14] and parts[0]["speaker"] == "Ana"
          and parts[0]["text"] == "any way now", parts)

    def said(src, begins, seconds):
        return [(l["text"], l["at"]) for l in eng.song_lines(src, 1, begins, int(seconds * 24), 24, 0)]
    check("a line held over a join is cut at the real word", said(marked, 8, 5) == [("any way", 2.0)]
          and said(marked, 13, 5) == [("now", 1.0)], (said(marked, 8, 5), said(marked, 13, 5)))
    check("without word times it is spaced evenly", said(text, 8, 5) == [("any way now", 2.0)], said(text, 8, 5))
    moved = text.replace("[00:10.00]", "[00:12.00]")
    check("a moved line takes its words along", "<00:13.00>way" in eng.with_word_times(moved, words))
    check("a changed line has no word times", "<" not in eng.with_word_times("[00:10.00]Ana: any day at all", words))
    check("nor do odd ones", eng.with_word_times(text, {"any way now": "x"}) == text
          and eng.with_word_times(text, {"any way now": [{"o": [0]}]}) == text and eng.with_word_times(text, []) == text)
    # an .lrc from elsewhere
    _, parts = eng.parse_song("[00:01.00]<00:01.00>Hel<00:01.50>lo <00:02.00>you\n[00:05.00] <00:05.00>One <00:05.50> two")
    check("syllable times still give the words", parts[0]["text"] == "Hello you" and [round(x, 1) for x in parts[0]["when"]] == [1.0, 2.0] and parts[1]["text"] == "One two"
          and [round(x, 1) for x in parts[1]["when"]] == [5.0, 5.5], parts)
    _, parts = eng.parse_song("[00:01.00]<00:01.00>One<00:02.00>two<00:03.00>")
    check("no spaces at all", parts[0]["text"] == "One two" and [round(x, 1) for x in parts[0]["when"]] == [1.0, 2.0], parts)
    box, kept = ly.opened("\ufeff[ar:Someone]\n" + marked)
    check("an .lrc comes back as it was saved", box == "[ar:Someone]\n" + text and kept["Ana: any way now"][0]["o"] == [0, 1, 4]
          and kept["any way now"][0]["o"] == words["any way now"][0]["o"], (box, kept))
    box, kept = ly.opened("[00:01.00][00:09.00]Twice\nplain line")
    check("lines with two times or none stay so", box == "[00:01.00][00:09.00]Twice\nplain line" and not kept, (box, kept))
    check("a line sung twice keeps both", eng.with_word_times("[00:01.00][00:09.00]Twice", {"Twice": [{"o": [0]}]})
          == "[00:01.00][00:09.00]Twice")
    # Japanese, a character at a time
    lines, rows = ly.read_lyrics("\u591c\u7a7a\u3092\u898b\u308b")
    ly.place(lines, ly._pieces("\u591c\u7a7a\u3092", 3.0, 4.5) + ly._pieces("\u898b\u308b", 4.5, 5.5), 9)
    text, words = ly.finished(lines, rows)
    _, parts = eng.parse_song(eng.with_word_times(text, words))
    check("Japanese", parts[0]["text"] == "\u591c\u7a7a\u3092\u898b\u308b" and [round(x, 2) for x in parts[0]["when"]]
          == [3.0, 3.5, 4.0, 4.5, 5.0], parts)

    # ---- saving, in the chain's folder ----
    def read(rel):
        with open(os.path.join(_tmp, "output", *rel.split("/")), encoding="utf-8") as f:
            return f.read()
    first = ly.save("my film", "sub/My: Song.v2.mp3", "[00:01.00]One two\n\n")
    check("named after the track", first == "Nexus/my_film/My_ Song.v2.lrc" and read(first) == "[00:01.00]One two\n", first)
    again = ly.save("my film", "sub/My: Song.v2.mp3", "[00:02.00]One two")
    wordy = ly.save("my film", "sub/My: Song.v2.mp3", "[00:02.00]One two", {"One two": [{"o": [0, 1]}]})
    check("the next save goes over it", again == first and read(again) == "[00:02.00]One two\n")
    check("word times have their own file", wordy.endswith(".words.lrc") and read(wordy) == "[00:02.00]<00:02.00>One <00:03.00>two\n")
    check("and nothing else is left", sorted(os.listdir(os.path.join(_tmp, "output", "Nexus", "my_film")))
          == ["My_ Song.v2.lrc", "My_ Song.v2.words.lrc"])
    out = ly.save("../../away", "../../x.mp3", "[00:01.00]a")
    check("never outside output", out.startswith("Nexus/") and ".." not in out, out)

    # ---- the model's files ----
    at = ly.folder()
    check("not there", not ly.ready() and at.startswith(_tmp))
    os.makedirs(at)
    for n in ("config.json", "preprocessor_config.json", "tokenizer.json"):
        open(os.path.join(at, n), "w").close()
    check("weights missing", not ly.ready())
    check("and it says so", ly.state()["lacks"].startswith("model.safetensors") and at in ly.state()["lacks"], ly.state())

    def weights(where, name):
        with open(os.path.join(where, name), "w") as f:
            f.write("x")
    weights(at, "model-00001-of-00002.safetensors")
    check("half of them", not ly.ready())
    weights(at, "model-00002-of-00002.safetensors")
    check("all of them", ly.found() == at and ly.state()["ready"] and not ly.state()["lacks"])
    deep = os.path.join(os.path.dirname(at), "models--HeartMuLa--HeartTranscriptor-oss", "snapshots", "abc123")
    os.makedirs(os.path.dirname(deep))
    os.rename(at, deep)
    check("a copied download, folders and all", ly.found() == deep, ly.found())
    os.remove(os.path.join(deep, "model-00002-of-00002.safetensors"))
    open(os.path.join(deep, "model-00002-of-00002.safetensors"), "w").close()
    check("an empty file is no model", not ly.ready() and deep in ly.state()["lacks"], ly.state())
    print("Lyrics checks: %s" % ("%d failed" % bad if bad else "all passed"))
    return bad


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
