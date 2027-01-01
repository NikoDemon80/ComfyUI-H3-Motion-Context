"""The story engine (story_engine.py): dialogue fitting, your own lines,
answer cleaning, repeat and line checks, off-screen speakers, and a whole
chain written against a stand-in LLM. Torch-free, ComfyUI-free.

    python tests/_story_engine_test.py
"""

import importlib.util
import json
import os
import re
import sys
import tempfile

_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("story_engine", os.path.join(_PKG_DIR, "story_engine.py"))
eng = importlib.util.module_from_spec(spec)
spec.loader.exec_module(eng)

FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("  " + str(detail) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def raises(fn, words):
    try:
        fn()
    except Exception as e:
        return words.lower() in str(e).lower()
    return False


PROMPTS_DIR = os.path.join(_PKG_DIR, "prompts")


class FakeLLM:
    """Answers each system prompt the way a well-behaved model would, and
    records every request."""

    can_see = True

    def __init__(self):
        self.calls = []
        self.dialogue = ["Ana: Okay so, this is it. The strip, finally.",
                         "Ben: You said that an hour ago, honestly, and we're still walking past the same fountain."]

    def prompt(self, name):
        path = {"caption": "caption.txt", "first-t2v": "t2v.txt", "first-i2v": "i2v.txt",
                "first-l2v": "l2v.txt", "first-fl2v": "fl2v.txt"}.get(name)
        path = os.path.join(PROMPTS_DIR, path) if path else \
            os.path.join(PROMPTS_DIR, "story", name + ".txt")
        with open(path, "r", encoding="utf-8") as f:
            return f.read()

    def ask(self, system, text, pictures=(), labels=(), seed=1, think=None):
        self.calls.append({"system": system[:40], "text": text, "pics": len(pictures),
                           "labels": list(labels), "think": think})
        if system.startswith("You plan short films"):
            a, b = [int(x) for x in text.split("BEATS NEEDED\n")[1].split("\n")[0].split(". ")[0].split(" to ")]
            head = "" if "MODE\nUPDATE" in text else (
                "TITLE: Test\nCHARACTERS:\n- Ana, calm low voice\n- Ben (off-screen), dry voice, "
                "holds the camera\nSETTING: a diner\nSTYLE: warm\nSPEECH: talk\nARC: a, b, c\n")
            if "MODE\nJOIN" in text:
                head = "TITLE: Joined\nCHARACTERS:\n- Ana\nSETTING: a pier\nSTYLE: cold\nSPEECH: talk\nARC: x\n"
            return head + "\n".join("BEAT %d: beat %d happens" % (n, n) for n in range(a, b + 1))
        if system.startswith("You write the spoken words"):
            return "\n".join(self.dialogue) if "nothing yet" in text else "SILENCE"
        if system.startswith("You read the end of a video clip"):
            return "MOTION from %d frames" % len(pictures)
        if system.startswith("You repair a finished prompt"):
            body = text.split("PROMPT\n", 1)[1].split("\n\nLINES TO ADD", 1)[0]
            if "SPEECH TO REMOVE" in text:
                return self.fixed
            add = text.split("LINES TO ADD (word for word, in this order)\n", 1)[1].split("\n\n")[0]
            return body + "\n" + add
        if "Describe the video" in text:
            return "a dancer spins on a rooftop"
        if "Describe this picture" in text:
            return "a woman in a red coat"
        # the prompt writers: echo the dialogue lines they were given
        lines = []
        if "REQUIRED DIALOGUE" in text:
            block = text.split("REQUIRED DIALOGUE\n", 1)[1].split("\n\n", 1)[0]
            lines = [l for l in block.splitlines()[1:] if ":" in l and not l.startswith(("Off-screen", "Each is", "Timing"))]
        kind = "FIRST" if "USER'S REQUEST: " in text else "CONT"
        body = "[Shot 1] %s clip, beat text %s.\n%s" % (
            kind, text.count("BEAT"), "\n".join(l.split("  (")[0] for l in lines))
        # in the format asked for: the system prompt's, or the last clip's
        names = eng.field_names(system) or eng.field_names(text)
        main = next((n for n in names if n.endswith("description")), None)
        return "\n\n".join("%s:\n%s" % (n, body if n == main else "N/A") for n in names) or body


def _raise(x):
    if isinstance(x, Exception):
        raise x
    return x


def main():
    # ---- speaker IDs: a person's <Subject N> and S# are one number ----
    L = lambda *ls: [{"speaker": w, "text": t} for w, t in ls]
    first = L(("Marcus", "What's this one about?"), ("Lena", "Some true crime doc."), ("Marcus", "Right,"))
    ids = lambda ls, before, *a: [l.get("sid") for l in eng.with_ids(ls, before, *a)]
    plan = ("CHARACTERS:\n- Marcus: The bandmate from <Picture 2>, gravelly\n- Lena: The woman from Picture 1\n"
            "- Delivery Guy: a young man\nSETTING: a couch")
    who = eng.plan_people(plan)
    check("people are numbered by their picture", who == {"Lena": 1, "Marcus": 2}, who)
    check("by the plan when it names none, nobody off-screen", eng.plan_people(
        "CHARACTERS:\n- Elena: tall\n- Ben (off-screen), dry\n- Mark: short\nSETTING: x") == {"Elena": 1, "Mark": 2})
    given = eng.with_ids(first, [], who)
    check("the second person keeps their number when they speak first", [l["sid"] for l in given] == ["S2", "S1", "S2"]
          and "sid" not in first[0], given)
    t = eng.required_dialogue(given, {}, 8, subjects=eng.people_note(who, True))
    check("the writer is told who is who", "Marcus (S2): What's this one about?" in t and "Lena (S1): Some true crime doc." in t
          and "in this order: <Subject 1> Lena, <Subject 2> Marcus." in t and "same number as their <Subject N>" in t, t)
    check("no subject tags where the format has none, and the speaking order counts", "<Subject" not in
          eng.required_dialogue(eng.with_ids(first, []), {}, 8) and ids(first, []) == ["S1", "S2", "S1"])
    check("someone without a reference comes after", ids(L(("Delivery Guy", "Pizza.")), [], who, 3) == ["S4"])
    defs = ("subject_definitions:\n<Subject 1> Lena: the woman beside Marcus.\n<Subject 2> = Marcus, next to Lena.\n"
            "<Subject 3> The couch Lena sits on.\n\nretention_analysis:\n<Subject 1>: Marcus.\n")
    check("read back from a prompt", eng.prompt_people(defs, ["Marcus", "Lena", "Guy"]) == {"Lena": 1, "Marcus": 2},
          eng.prompt_people(defs, ["Marcus", "Lena", "Guy"]))
    p1 = ("<Subject 2> (S1) asks: <d>[en]What's this one about?</d> <Subject 1> (Lena) (S2) says: "
          "<d>[en]Some true crime doc.</d> A voice (S3) adds: <d>[en]Hm.</d> Marcus (S1) nods.")
    check("a prompt's IDs follow its subjects", eng.match_ids(p1) == p1.replace("(S1)", "(Sx)").replace("(S2)", "(S1)").replace("(Sx)", "(S2)"),
          eng.match_ids(p1))
    off = "A voice (S1) calls: <d>[en]Hey.</d> <Subject 1> (S2) says: <d>[en]Hi.</d> The voice (S1) again."
    check("a speaker who is no subject makes room", eng.match_ids(off) == off.replace("(S1)", "(S3)").replace("(S2)", "(S1)"), eng.match_ids(off))
    check("one that is right, or has no subjects, stays", eng.match_ids(eng.match_ids(p1)) == eng.match_ids(p1)
          and eng.match_ids("A man (S2) says: <d>x</d>") == "A man (S2) says: <d>x</d>")
    one = [{"clip": 1, "prompt": p1, "lines": first}]
    check("without subjects an earlier prompt's own IDs are kept", ids(L(("Lena", "Pizza!"), ("Guy", "Large?"), ("marcus", "Yes.")), one) == ["S2", "S3", "S1"])
    check("the order heard counts when a prompt has no IDs", ids(L(("Lena", "Hi.")), [dict(one[0], prompt="x")]) == ["S2"])
    stray = [{"clip": 1, "prompt": p1, "lines": L(("S1", "What's this one about?"))}]
    check("no guessing after a clip made without Story, unless its subjects are named", ids(L(("Lena", "Hi.")), stray) == [None]
          and ids(L(("Lena", "Hi.")), stray, {"Lena": 1}) == ["S1"])
    check("a line nobody is named for has none", ids(L(("", "Hi.")), []) == [None])
    w = eng.required_song(eng.with_ids([{"speaker": "Ben", "text": "la la", "at": 1.5}], []), 1, "")
    check("sung lines too", "Ben (S1): la la  (sung from 1.5 s)" in w and "same number as" in w, w)

    # ---- every line has its speaker named ----
    D = "subject_definitions:\n<Subject 1> Elena is a woman.\n<Subject 2> Mark is a man.\n\ndetailed_description:\n"
    two = L(("Mark", "How's it looking?"), ("Elena", "It's coming."))
    fill = lambda body, ls=two: eng.name_speakers(D + body, ls, ["Elena", "Mark", "Guy"])[len(D):]
    M = "At [00:02.5], <Subject 2> (S2) asks: <d>[en]How's it looking?</d> "
    for was, now in (
            ("She looks out. She answers slowly, per <Audio 2>: ", "She looks out. <Subject 1> (S1) answers slowly, per <Audio 2>: "),
            ("Elena answers: ", "<Subject 1> (S1) answers: "),
            ("<Subject 1> answers: ", "<Subject 1> (S1) answers: "),
            ("As wind rises, <Subject 1> says to <Subject 2>: ", "As wind rises, <Subject 1> (S1) says to <Subject 2>: "),
            ("Turning her head, she says: ", "Turning her head, she says, <Subject 1> (S1) says: "),
            ("", "<Subject 1> (S1) says: ")):
        t = fill(M + was + "<d>[en]It's coming.</d> End.")
        check("speaker filled in: %r" % was, t.replace("  ", " ") == M + now + "<d>[en]It's coming.</d> End.", t)
    good = M + "<Subject 1> (S1) says: <d>[en]It's coming.</d>"
    check("one that's there is left alone", fill(good) == good)
    same = M + "He waits. <d>[en]And?</d>"
    check("so is the same person going on", fill(same, L(("Mark", "How's it looking?"), ("Mark", "And?"))) == same)
    odd = M + "He shouts: <d>[en]Made up.</d> Someone calls: <d>[en]Pizza!</d>"
    check("and a line nobody gave, or someone who is no subject", fill(odd, two + L(("Guy", "Pizza!"))) == odd)

    # ---- typed dialogue: the planner knows each line's clip ----
    t = eng.dialogue_plan("Ana: One two three four five six.\nBen: Seven eight nine ten.\nAna: Eleven twelve.", 0, lambda n: 3.0 if n == 1 else 2.5)
    check("laid out by what fits", t.startswith("Laid out by clip.\nClip 1: Ana: One two three four five six.\nClip 2: Ben: Seven eight")
          and t.endswith("Any clip after that: no one speaks"), t)
    check("as typed without the room, and nothing when empty", eng.dialogue_plan("Ana: Hi.") == "Ana: Hi."
          and eng.dialogue_plan("", 0, lambda n: 3) == "none")
    check("only the film's clips", "Clip 2" not in eng.dialogue_plan("Ana: One two three four five six.\nBen: Seven eight nine ten.", 1, lambda n: 3.0))

    # ---- saved voices: who gets one, and how the prompt names it ----
    V = lambda room=3, first=1, *names: {"room": room, "first": first, "list": [{"id": n.lower(), "name": n} for n in names]}
    got = lambda *a: [[(v["name"], v["n"]) for v in a_] if i == 0 else a_ for i, a_ in enumerate(eng.pick_voices(*a))]
    talk = L(("Marcus", "Hi."), ("Lena", "Hello there, you."), ("Marcus", "Yes."))
    check("only the people who speak, in the order they do", got(talk, V(3, 2, "Ben", "Lena", "Marcus"), []) == [[("Marcus", 2), ("Lena", 3)], []])
    check("or the order of their subjects, whoever speaks first", got(talk, V(3, 1, "Ben", "Lena", "Marcus"), [], {"Lena": 1, "Marcus": 2})
          == [[("Lena", 1), ("Marcus", 2)], []])
    check("when there's no room for all, most words win", got(talk, V(1, 3, "Lena", "Marcus"), []) == [[("Lena", 3)], ["Marcus"]])
    check("nobody speaks, no voices", got([], V(3, 1, "Lena"), []) == [[], []] and got(talk, None, []) == [[], []])
    check("a longer form of a name", got(L(("Ana Ruiz", "Hi.")), V(3, 1, "Ana"), ["Ana Ruiz", "Ben"])[0] == [("Ana", 1)])
    check("not when it could be someone else", got(L(("Ana Ruiz", "Hi.")), V(3, 1, "Ana"), ["Ana Ruiz", "Ana Lopez"])[0] == [])
    check("the plan's names", eng.cast("CHARACTERS:\n- **Lena**: tall\n- Ben (off-screen), dry\n- Delivery Guy (off-screen initially): young\nSETTING: x\n- no")
          == ["Lena", "Ben", "Delivery Guy"])
    old = "subject_definitions:\n<Subject 1> Lena.\n<Audio 1> Lena's voice.\n<Audio 2> Marcus's voice.\n\nBody: Lena in <Audio 1>, Marcus in <Audio 2>."
    was = [{"id": "l", "name": "Lena", "n": 1}, {"id": "m", "name": "Marcus", "n": 2}]
    now = eng.voices_now(old, was, [{"id": "m", "name": "Marcus", "n": 1}])
    check("the last prompt is shown with this clip's numbers", "<Audio 1> Marcus's voice." in now and "<Audio 2>" not in now
          and "Lena in Lena's own voice, Marcus in <Audio 1>" in now and "<Audio 1> Lena" not in now, now)

    class Voiced(FakeLLM):
        """Names the sounds it is told of, or the ones in `say`."""
        say = None

        def ask(self, system, text, *a, **k):
            out = FakeLLM.ask(self, system, text, *a, **k)
            if "REQUIRED DIALOGUE" not in text or system.startswith("You repair"):
                return out
            heard = re.findall(r"^<Audio (\d+)> a recording of (\w+)", text, re.M) if self.say is None else self.say
            return out.replace("N/A", "\n".join("<Audio %s> (%s): fully_copy - the voice." % h for h in heard) or "N/A", 1)
    vjob = {"idea": "two hunters", "dialogue": "", "clips": 0, "steer": "", "mode": "ref", "refs": [], "frames": 124,
            "fps": 24, "held": 22, "trim": 17, "think": False, "seed": 3, "voices": V(3, 1, "Ben", "Ana", "Zoe")}
    llm, d = Voiced(), eng.new_story()
    e, n = eng.write_clip(llm, d, 1, vjob)
    w = [c for c in llm.calls if "USER'S REQUEST: " in c["text"]][-1]["text"]
    check("Story names the voices of who speaks", [(v["name"], v["n"]) for v in e["voices"]] == [("Ana", 1), ("Ben", 2)]
          and "<Audio 1> a recording of Ana's voice" in w and "Zoe" not in w, (e["voices"], w[-900:]))
    check("and never as a copy", "<Audio 1> (Ana): reference" in e["prompt"] and "fully_copy" not in e["prompt"], e["prompt"])
    e, _ = eng.write_clip(llm, d, 2, dict(vjob, ending={"jpgs": [b"1"], "notes": ["a"]}))
    w = [c for c in llm.calls if c["system"].startswith("You write the prompt for the next")][-1]["text"]
    check("the next clip has only its own speaker's, numbered anew", [(v["name"], v["n"]) for v in e["voices"]] == [("Ben", 1)]
          and "<Audio 2>" not in w and "<Audio 1> (Ana)" not in w, (e["voices"], w))
    llm, d = Voiced(), eng.new_story()
    llm.say = [("2", "Ben")]
    e, n = eng.write_clip(llm, d, 1, vjob)
    asked = [c["text"] for c in llm.calls if "LAST DRAFT WAS REJECTED" in c["text"]]
    check("a voice the prompt leaves out is asked for, then not sent", len(asked) == 1 and "It never used <Audio 1>" in asked[0]
          and [(v["name"], v["n"]) for v in e["voices"]] == [("Ben", 1)] and "<Audio 1> (Ben)" in e["prompt"]
          and "doesn't use the saved voice of Ana" in n, (n, e["voices"]))

    # ---- dialogue fitting ----
    q = [{"speaker": "A", "text": "One two three four."},
         {"speaker": "B", "text": "Five six, seven eight nine ten."}]
    t, r = eng.fit_lines(q, 3.2)
    check("fit: whole line, pause, cut at a comma", t == [q[0], {"speaker": "B", "text": "Five six,"}]
          and r[0]["text"] == "seven eight nine ten." and r[0]["cont"], (t, r))
    t, r = eng.fit_lines([{"speaker": "A", "text": "I thought we were lost forever and ever honestly"}], 2.4)
    check("fit: cut before a joining word when there's no comma",
          t[0]["text"] == "I thought we were lost forever" and r[0]["text"] == "and ever honestly", (t, r))
    check("fit: no time, nothing spoken", eng.fit_lines(q, 0.0) == ([], q))

    # ---- your own dialogue ----
    ud = eng.parse_user_dialogue('Natalie: So I got a new job.\n\nJay: "No way."\nWhat a day.')
    check("your lines parsed", [(l["speaker"], l["text"]) for l in ud] ==
          [("Natalie", "So I got a new job."), ("Jay", "No way."), ("", "What a day.")], ud)
    ja = eng.parse_user_dialogue("太郎：「もう会えないと思ってた。」\n花子: 私も。\n「風が気持ちいい。」\nそうだ。例：これ")
    check("a wide colon and corner quotes work", [(l["speaker"], l["text"]) for l in ja] ==
          [("太郎", "もう会えないと思ってた。"), ("花子", "私も。"), ("", "風が気持ちいい。"), ("", "そうだ。例：これ")], ja)
    ja = eng.parse_script("太郎：「もう会えない: と思ってた。」\nHana: I know。")
    check("and in what the LLM writes", [(l["speaker"], l["text"]) for l in ja] ==
          [("太郎", "もう会えない: と思ってた。"), ("Hana", "I know。")], ja)
    rem = eng.remaining_user_lines(ud, [{"lines": [{"speaker": "Natalie", "text": "So I got a new job."}]}])
    check("your lines not yet spoken", [l["text"] for l in rem] == ["No way.", "What a day."], rem)

    # ---- cleaning and checks ----
    NEW, OLD = "Scene: new room.\nAudio: new hum.", "Scene: old room.\nAudio: old hum."
    check("new then old: keeps the new one", eng.clean_answer(NEW + "\n\n" + OLD, [OLD])[0] == NEW)
    check("written twice: first copy", eng.clean_answer(NEW + "\n\n" + NEW)[0] == NEW)
    shared = ("Natalie is a 22-year-old blonde woman in a red booth with warm window light and amber "
              "tones and the diner hums with plates and low voices behind her all through the shot. ")
    c2 = {"clip": 2, "prompt": shared + "She stirs her coffee and admits the interview went sideways."}
    c3 = {"clip": 3, "prompt": shared + "Jay asks about the pay and Natalie laughs, covers her face, then "
                                        "grins and says it is double what she makes now at the shop"}
    c4 = {"clip": 4, "prompt": shared + "She reaches for the check while Jay protests from behind the phone."}
    check("copy of clip 3 caught at clip 5", (eng.repeats(c3["prompt"], [c2, c3, c4]) or [0])[0] == 3)
    fresh = shared + "Natalie pulls on her jacket and walks toward the glass door as rain starts outside"
    check("carried-over continuity text isn't a repeat", eng.repeats(fresh, [c2, c3, c4]) is None)
    hdr = ("CHARACTERS:\n- Natalie, 22, talks to the off-screen viewer\n"
           "- **Jay** (off-screen), low, dry voice\nSETTING: a diner")
    off = eng.offscreen(hdr)
    check("off-screen speakers found", list(off) == ["Jay"], off)
    blk = eng.required_dialogue([{"speaker": "Jay", "text": "No way."}], off)
    check("off-screen line labeled with voice and lips rule",
          blk.startswith("REQUIRED DIALOGUE") and "Jay (off-screen): No way." in blk
          and "lips stay closed" in blk, blk)

    # ---- a whole chain ----
    llm = FakeLLM()
    data = eng.new_story()
    job = {"idea": "two hunters argue", "dialogue": "", "clips": 0, "steer": "", "mode": "ref",
           "refs": [{"jpg": b"\xff\xd8pic1", "note": ""}, {"jpg": b"\xff\xd8pic2", "note": "the diner"}],
           "frames": 124, "fps": 24.0, "held": 22, "trim": 17, "think": False, "seed": 3}
    check("idea needed", raises(lambda: eng.write_clip(llm, eng.new_story(), 1, dict(job, idea=" ")), "story idea"))
    e1, note = eng.write_clip(llm, data, 1, job)
    first_writer = [c for c in llm.calls if "USER'S REQUEST: " in c["text"]][-1]["text"]
    check("clip 1: required dialogue first, plan, refs, duration",
          first_writer.startswith("REQUIRED DIALOGUE") and "Ana (S1): Okay so, this is it. The strip, finally." in first_writer
          and "<Picture 1> image: a woman in a red coat" in first_writer
          and "<Picture 2> image: the diner" in first_writer
          and "Video duration: 5.17 seconds." in first_writer, first_writer)
    check("clip 1 prompt holds its lines", "Okay so, this is it." in e1["prompt"], e1)
    check("open-ended plans 6 beats", sorted(map(int, data["beats"])) == [1, 2, 3, 4, 5, 6])
    check("the rest of the exchange waits", e1["queue_after"][0]["speaker"] == "Ben", e1)
    check("clip 2 needs an ending", raises(lambda: eng.write_clip(llm, data, 2, dict(job, ending=None)), "ending"))
    ending = {"jpgs": [b"\xff\xd8a"] * 5, "notes": ["Frame %d of 5" % i for i in range(1, 6)]}
    at1 = json.dumps(data)
    e2, _ = eng.write_clip(llm, json.loads(at1), 2, dict(job, ending=ending, steer="she stands up"))
    cont = [c for c in llm.calls if c["system"].startswith("You write the prompt for the next")][-1]["text"]
    check("clip 2 gets the steer", "DIRECTION\nshe stands up" in cont and e2["lines"] == [], cont)
    plans = [c["text"] for c in llm.calls if c["system"].startswith("You plan short films")]
    check("the planner gets the steer, for its own clip only", "DIRECTION" not in plans[0]
          and plans[-1].endswith("DIRECTION\nFor clip 2: she stands up"), plans[-1])
    e2, _ = eng.write_clip(llm, data, 2, dict(job, ending=ending))
    cont = [c for c in llm.calls if c["system"].startswith("You write the prompt for the next")][-1]["text"]
    check("clip 2: required dialogue (cut line), plan, history, motion",
          cont.startswith("REQUIRED DIALOGUE") and "Ben (off-screen) (S2): that an hour ago, honestly," in cont
          and "(BEAT 2): beat 2 happens" in cont and "=== CLIP 1 PROMPT (already made) ===" in cont
          and "MOTION from 5 frames" in cont and "she stands up" not in cont, cont)
    talk = FakeLLM()
    eng.write_dialogue(talk, data, 2, [], data["clips"][:1], "", 4, 1, None, "she stands up")
    eng.write_dialogue(talk, data, 2, [], data["clips"][:1], "", 4, 1, None)
    check("so does the dialogue", "DIRECTION\nFor clip 2: she stands up" in talk.calls[0]["text"]
          and "DIRECTION" not in talk.calls[1]["text"], talk.calls[0]["text"])
    motion = [c for c in llm.calls if c["system"].startswith("You read the end")][-1]
    check("motion read got the frames with their notes", motion["pics"] == 5 and motion["labels"][0] == "Frame 1 of 5")
    check("beats re-planned from clip 2, 6 ahead", sorted(map(int, data["beats"])) == list(range(1, 8)), data["beats"])
    e3, _ = eng.write_clip(llm, data, 3, dict(job, ending=ending))
    check("clip 3 finishes the cut line", e3["lines"] and e3["lines"][0]["text"].startswith("and we're still"), e3["lines"])
    e2b, _ = eng.write_clip(llm, data, 2, dict(job, ending=ending, seed=9))
    check("rewriting clip 2 drops clip 3", len(data["clips"]) == 2)
    check("each clip keeps the seed it was written with", (e1["seed"], e2b["seed"]) == (3, 9), (e1["seed"], e2b["seed"]))

    # ---- talk written anew: Rewrite, a beat of your own, a steer ----
    class Anew(FakeLLM):
        says = "Ben: that yesterday too, and I believed you."

        def ask(self, system, text, pictures=(), labels=(), seed=1, think=None):
            out = super().ask(system, text, pictures, labels, seed, think)
            return self.says if system.startswith("You write the spoken words") else out

    def anew(says="", **more):
        d, m = json.loads(at1), Anew()
        m.says = says or Anew.says
        for f in more.pop("first", ()):
            f(d, m)
        e, _ = eng.write_clip(m, d, 2, dict(job, ending=ending, **more))
        return d, e, "\n".join(c["text"] for c in m.calls if c["system"].startswith("You write the spoken")), m

    old = json.loads(at1)["clips"][0]
    half, rest = old["lines"][-1]["text"], old["queue_after"][0]["text"]
    write2 = lambda d, m: eng.write_clip(m, d, 2, dict(job, ending=ending))
    own = lambda d, m: eng.set_beat(d, 2, "Ana storms off")
    said = lambda e: " ".join(l["text"] for l in e["lines"])
    d, e, talk, _ = anew()
    check("a normal next clip finishes what was waiting", said(e).startswith(rest[:10]) and "CUT OFF" not in talk, e["lines"])
    for name, more in (("Rewrite", {"rewrite": True, "first": [write2]}), ("your own beat", {"first": [own]}),
                       ("a steer", {"steer": "she stands up"})):
        d, e, talk, m = anew(**more)
        last = talk.split("USER'S REQUEST")[-1]
        check(name + ": the waiting lines are gone, the cut line gets a new ending",
              said(e).startswith("that yesterday too") and rest[:15] not in said(e) and e["lines"][0]["cont"]
              and '"%s"' % half in last and "Ben was in the middle" in last and rest[:15] not in last, (e["lines"], last))
        check(name + ": clip 1 no longer lists them as waiting", d["clips"][0]["queue_after"] == [] and d["clips"][0]["cut"])
        plan = [c["text"] for c in m.calls if c["system"].startswith("You plan short films")][-1]
        check(name + ": nor does the plan", "STILL TO BE SPOKEN\nnone" in plan, plan)
        e, _ = eng.write_clip(m, d, 2, dict(job, ending=ending, rewrite=True, steer=""))
        check(name + ": and again, still from the cut", m.calls and e["lines"][0]["cont"]
              and "CUT OFF" in [c["text"] for c in m.calls if c["system"].startswith("You write the spoken")][-1])
    d, e, _, _ = anew("SILENCE", first=[own])
    check("a beat of your own can be silent", e["lines"] == [] and e["queue_after"] == [], e)
    d, e, _, _ = anew("Ana: Stop it.", first=[own])
    check("someone else can cut in", e["lines"] == [{"speaker": "Ana", "text": "Stop it."}], e["lines"])
    d, e, _, _ = anew("Ben: %s that yesterday." % half, first=[own])
    check("words already heard aren't said twice", said(e).startswith("that yesterday"), e["lines"])
    for name, f in (("a locked beat", lambda d, m: eng.set_beat(d, 2, lock=True)),
                    ("Lock all", lambda d, m: eng.lock_beats(d, True)),
                    ("a beat saved unchanged", lambda d, m: eng.set_beat(d, 2, d["beats"]["2"])),
                    ("a beat handed back", lambda d, m: (own(d, m), eng.set_beat(d, 2, lock=False))),
                    ("Unlock all", lambda d, m: (own(d, m), eng.lock_beats(d, False))),
                    ("another clip's beat", lambda d, m: eng.set_beat(d, 4, "The end"))):
        d, e, _, _ = anew(first=[f])
        check(name + " keeps the conversation going", said(e).startswith(rest[:10]), e["lines"])
    d, m = eng.new_story(), Anew()
    MINE = "Ana: One two three four five six seven, eight nine ten eleven twelve thirteen.\nBen: Fine."
    a, _ = eng.write_clip(m, d, 1, dict(job, dialogue=MINE))
    eng.write_clip(m, d, 2, dict(job, dialogue=MINE, ending=ending))
    left = [l["text"] for l in d["clips"][1]["lines"]]
    own(d, m)
    b, _ = eng.write_clip(m, d, 2, dict(job, dialogue=MINE, ending=ending, rewrite=True, steer="louder"))
    check("your own lines are always said", left and [l["text"] for l in b["lines"]] == left
          and not any(c["system"].startswith("You write the spoken") for c in m.calls), (a["queue_after"], b["lines"]))

    # your own lines only
    llm, data2 = FakeLLM(), eng.new_story()
    UD = "Ana: Okay. This is the place.\nBen: Finally. I thought we were lost forever and ever, honestly.\nAna: We were."
    u1, _ = eng.write_clip(llm, data2, 1, dict(job, dialogue=UD))
    asked = [c for c in llm.calls[-6:] if c["system"].startswith("You write the spoken words")]
    check("your lines: no dialogue writer, first lines spoken",
          not asked and [l["text"] for l in u1["lines"]] == ["Okay. This is the place.", "Finally."], u1["lines"])

    # your own lines in blocks: one block per clip
    BL = ("\nAna: Okay. This is the place.\nBen: Finally.\n \n\n-\n\n"
          "Ben: I thought we were lost forever and ever, honestly, every single mile of the way up here.\nAna: We were.\n")
    check("blocks read", [[l["text"][:8] for l in b] for b in eng.dialogue_blocks(BL)]
          == [["Okay. Th", "Finally."], [], ["I though", "We were."]], eng.dialogue_blocks(BL))
    check("no empty line, no blocks", eng.dialogue_blocks("\n" + UD + "\n\n") == [])
    llm4, d4 = FakeLLM(), eng.new_story()
    bjob = dict(job, dialogue=BL, ending=ending)
    got = [eng.write_clip(llm4, d4, n, bjob) for n in (1, 2, 3, 4)]
    check("each block is spoken whole in its own clip, nothing carried over",
          [e["lines"] for e, _ in got] == eng.dialogue_blocks(BL) + [[]]
          and not any(e["queue_after"] for e, _ in got), [e["lines"] for e, _ in got])
    check("the block's lines are in the prompt", "every single mile" in got[2][0]["prompt"]
          and "We were." in got[2][0]["prompt"], got[2][0]["prompt"])
    check("a block too long for its clip says so", "Clip 3's dialogue is 19 words and about 8 fit" in got[2][1]
          and "too long" not in got[0][1] and "words and about" not in got[0][1], [n for _, n in got])
    check("past the last block, no one speaks", "no block of dialogue for clip 4" in got[3][1], got[3][1])
    check("no one writes dialogue of their own", not [c for c in llm4.calls if c["system"].startswith("You write the spoken words")])
    pm = [c for c in llm4.calls if c["system"].startswith("You plan short films")]
    check("every plan knows each clip's lines", all("Laid out by clip.\nClip 1: Ana: Okay. This is the place. / Ben: Finally.\n"
          "Clip 2: no one speaks\nClip 3: Ben: I thought" in c["text"] for c in pm) and len(pm) == 4, pm[-1]["text"])
    eng.write_clip(llm4, d4, 2, dict(bjob, dialogue=UD))
    check("back to no blocks: carries on after what was said",
          d4["clips"][1]["lines"][0]["text"].startswith("I thought we were lost"), d4["clips"][1]["lines"])

    # planned film ends
    data3 = eng.new_story()
    eng.write_clip(llm, data3, 1, dict(job, clips=1))
    check("planned film ends", raises(lambda: eng.write_clip(llm, data3, 2, dict(job, clips=1, ending=ending)), "all written"))

    # saved and loaded
    d = tempfile.mkdtemp()
    p = os.path.join(d, "s", "story.json")
    eng.save(p, data)
    check("story saved and read back", eng.load(p)["clips"][0]["prompt"] == data["clips"][0]["prompt"])
    check("missing story is new", eng.load(os.path.join(d, "none.json")) == eng.new_story())

    # pick and notes
    check("ending picks", eng.pick_indices(124, 5, 48, 17) == [58, 70, 82, 94, 106], eng.pick_indices(124, 5, 48, 17))
    check("frame notes", eng.frame_notes([58, 106], 24.0)[-1] == "Frame 2 of 2: 4.42 s into the clip, the last frame")

    # ---- a prompt written twice, the copy starting from any field ----
    F = ["subject_definitions", "summary", "retention_analysis", "detailed_description",
         "overall_soundscape", "non_diegetic_music"]
    body = {f: "%s text.\n<Subject 1> (S1) says: <d>[en]Hi.</d>" % f if f == "detailed_description"
            else "%s text." % f for f in F}
    one = "\n\n".join("%s:\n%s" % (f, body[f]) for f in F)
    for start in ("retention_analysis", "summary", "overall_soundscape"):
        twice = one + "\n\n" + "\n\n".join("%s:\n%s" % (f, body[f]) for f in F[F.index(start):])
        out, rem = eng.clean_answer(twice)
        check("copy from %s cut" % start, out == one and "a second copy of the prompt" in rem, out[-120:])
    talk = ("detailed_description:\nShe talks.\nPandora: Oh, we're live.\nPandora: Oh, we're live.\n"
            "Narrator: Later.\n\noverall_soundscape:\nHum.")
    check("speech lines are never headings", eng.clean_answer(talk)[0] == talk)
    check("bold headings count", eng.clean_answer("**summary:**\nA.\n\n**summary:**\nA.")[0] == "**summary:**\nA.")

    # ---- a line split across speech tags still counts ----
    split = ("A bright sign passes. <Subject 1> (S1) says: <d>[en]Oh, we're live.</d>\n\n"
             "She pauses, her lips parting. She glances down at the chat again.\n\n"
             "<Subject 1> (S1) says: <d>[en]Okay, okay, I see y'all coming in.</d>")
    line = {"speaker": "Pandora", "text": "Oh, we're live. Okay, okay, I see y'all coming in."}
    check("split line found", eng.missing_lines(split, [line]) == [])
    check("missing line still caught", eng.missing_lines(split, [line, {"speaker": "Pandora",
          "text": "Chat, say hi."}]) == [{"speaker": "Pandora", "text": "Chat, say hi."}])
    check("words only in the acting don't count",
          eng.missing_lines(split, [{"speaker": "P", "text": "glances down at the chat"}]) != [])
    check("no speech tags: whole prompt read",
          eng.missing_lines('She says "Oh, we\'re live."', [{"speaker": "P", "text": "Oh, we're live."}]) == [])
    check("out of order is missing", eng.missing_lines(split, [{"speaker": "P",
          "text": "Okay, okay, I see y'all coming in. Oh, we're live."}]) != [])

    # ---- First / Last ----
    llm = FakeLLM()
    d = eng.new_story()
    kf = {"first": {"name": "a.png", "jpg": b"first-jpg", "note": ""},
          "last": {"name": "b.png", "jpg": b"last-jpg", "note": "Ana waves goodbye at the door"}}
    fjob = {"idea": "Ana leaves the diner", "dialogue": "", "clips": 0, "steer": "", "mode": "fl",
            "keyframes": kf, "frames": 124, "fps": 24, "held": 22, "trim": 17, "seed": 3}
    e1, _ = eng.write_clip(llm, d, 1, fjob)
    plan = [c for c in llm.calls if c["system"].startswith("You plan short films")][0]
    check("planner told what the frames show", "opening frame: a woman in a red coat" in plan["text"]
          and "closing frame: Ana waves goodbye" in plan["text"], plan["text"][-300:])
    w1 = llm.calls[-1]
    check("clip 1 written with both frames, Nexus's fl2v prompt",
          w1["pics"] == 2 and "FRAME NOTES" in w1["text"] and "(the last frame): Ana waves" in w1["text"]
          and w1["labels"] == ["<Picture 1> (the first frame)", "<Picture 2> (the last frame)"]
          and w1["system"] == llm.prompt("first-fl2v")[:40], w1)
    e2, _ = eng.write_clip(llm, d, 2, dict(fjob, ending={"jpgs": [b"x"] * 5, "notes": []}))
    w2 = llm.calls[-1]
    check("later clip aimed at the last frame", "LAST FRAME\nThe video model ends this clip exactly"
          in w2["text"] and w2["pics"] == 1 and w2["labels"] == ["<Picture 1> (the last frame)"], w2)
    llm = FakeLLM()
    d = eng.new_story()
    eng.write_clip(llm, d, 1, dict(fjob, keyframes={"first": kf["first"], "last": None}))
    w = llm.calls[-1]
    check("first frame only: i2v prompt, one picture", w["system"] == llm.prompt("first-i2v")[:40]
          and w["pics"] == 1 and "<Picture 1> (the first frame)" in w["text"], w)
    eng.write_clip(llm, d, 2, dict(fjob, keyframes={"first": kf["first"], "last": None},
                                   ending={"jpgs": [b"x"] * 5, "notes": []}))
    check("no last frame: no LAST FRAME section", "LAST FRAME" not in llm.calls[-1]["text"])
    llm = FakeLLM()
    eng.write_clip(llm, eng.new_story(), 1, dict(fjob, keyframes={}))
    check("First / Last with no frames: Text prompt", llm.calls[-1]["system"] == llm.prompt("first-t2v")[:40])

    # ---- beats ahead ----
    llm = FakeLLM()
    d = eng.new_story()
    eng.write_clip(llm, d, 1, dict(job, clips=0, ahead=3))
    check("open-ended plan writes the chosen number of beats", sorted(int(n) for n in d["beats"]) == [1, 2, 3],
          sorted(d["beats"]))
    eng.write_clip(llm, d, 2, dict(job, clips=0, ahead=3, ending={"jpgs": [b"x"] * 5, "notes": []}))
    check("re-plan keeps the window: beats up to 4", max(int(n) for n in d["beats"]) == 4, sorted(d["beats"]))
    check("out of range is held to 1-20", eng._ahead(0) == 1 and eng._ahead(99) == 20 and eng._ahead("x") == 6)
    llm = FakeLLM()
    d = eng.new_story()
    eng.write_clip(llm, d, 1, dict(job, clips=4, ahead=2))
    check("a set number of clips plans the whole film", sorted(int(n) for n in d["beats"]) == [1, 2, 3, 4])

    # ---- a beat the user wrote is an instruction ----
    llm = FakeLLM()
    d = eng.new_story()
    eng.write_clip(llm, d, 1, dict(job, clips=0))
    eng.set_beat(d, 2, "Kai drops the rifle and runs for the truck")
    eng.write_clip(llm, d, 2, dict(job, clips=0, ending={"jpgs": [b"x"] * 5, "notes": []}))
    w = llm.calls[-1]["text"]
    dl = [c for c in llm.calls if "THIS STRETCH (BEAT 2" in c["text"]]
    check("user beat in its own section", "YOUR BEAT\nKai drops the rifle and runs for the truck" in w
          and "THIS CLIP'S BEAT (BEAT 2): see YOUR BEAT." in w, w[:600])
    check("user beat comes right after the required dialogue",
          w.index("YOUR BEAT") < w.index("USER'S REQUEST") < w.index("STORY PLAN"))
    if dl:
        check("dialogue writer told the beat is the user's",
              "THIS STRETCH (BEAT 2, WRITTEN BY THE USER): Kai drops" in dl[-1]["text"])
    d2 = eng.new_story()
    d2.update(beats={"1": "a", "2": "Kai runs", "3": "c"}, locked=[2], plan_header="TITLE: T", idea="x")

    class Talk:
        can_see = False

        def prompt(self, name):
            return name

        def ask(self, system, text, *a, **k):
            Talk.msg = text
            return "SILENCE"
    eng.write_dialogue(Talk(), d2, 2, [], [], "", 5.0, 1, False)
    check("dialogue writer told the beat is the user's",
          "THIS STRETCH (BEAT 2, WRITTEN BY THE USER): Kai runs" in Talk.msg, Talk.msg[-300:])
    eng.set_beat(d, 3, lock=False)
    eng.write_clip(llm, d, 3, dict(job, clips=0, ending={"jpgs": [b"x"] * 5, "notes": []}))
    check("planned beats stay in the plan", "YOUR BEAT" not in llm.calls[-1]["text"])

    # ---- a new plan (Rewrite clip 1) keeps locked beats ----
    llm = FakeLLM()
    d = eng.new_story()
    eng.write_clip(llm, d, 1, dict(job, clips=0))
    was = list(d.get("locked") or [])
    eng.lock_beats(d, True)
    check("Lock all locks every beat", sorted(eng.locked_beats(d)) == sorted(int(n) for n in d["beats"]), d["locked"])
    eng.lock_beats(d, False)
    check("Unlock all hands them all back", eng.locked_beats(d) == {} and d["locked"] == [])
    d["locked"] = was
    eng.set_beat(d, 1, "Ana spills the coffee")
    eng.set_beat(d, 3, "Ben finally laughs")
    eng.plan_new(llm, d, "a new idea", "", 0, "", 124, 24, 0, 0, 1)
    plan = [c for c in llm.calls if c["system"].startswith("You plan short films")][-1]
    check("new plan told about locked beats", "LOCKED BEATS\nBEAT 1: Ana spills the coffee\nBEAT 3: Ben finally laughs"
          in plan["text"], plan["text"][-200:])
    check("new plan keeps them word for word and locked", d["beats"]["1"] == "Ana spills the coffee"
          and d["beats"]["3"] == "Ben finally laughs" and d["locked"] == [1, 3], (d["beats"], d["locked"]))

    # ---- locked beats ----
    d = eng.new_story()
    d.update(plan_header="TITLE: T", beats={str(n): "old %d" % n for n in range(1, 8)},
             clips=[{"clip": 1, "prompt": "p1", "beat": "old 1"}], idea="x")
    eng.set_beat(d, 3, "Jay finds the ring")
    eng.set_beat(d, 9 - 2, None, lock=True)
    check("edited beat saved and locked", d["beats"]["3"] == "Jay finds the ring" and d["locked"] == [3, 7])
    eng.set_beat(d, 7, lock=False)
    check("unlock", d["locked"] == [3])
    try:
        eng.set_beat(d, 3, "  ")
        check("empty beat refused", False)
    except ValueError:
        check("empty beat refused", True)
    d["locked"] = [3, 12]
    d["beats"]["12"] = "the wedding"

    class Planner:
        msg = ""

        def prompt(self, name):
            return name

        def ask(self, system, text, *a, **k):
            Planner.msg = text
            return "TITLE: T\n" + "\n".join("BEAT %d: new %d" % (n, n) for n in range(2, 8))
    eng.plan_update(Planner(), d, 2, "she smiles", "", 124, 24, 0, 0, 1)
    check("re-plan told about locked beats", "LOCKED BEATS\nBEAT 3: Jay finds the ring\nBEAT 12: the wedding"
          in Planner.msg, Planner.msg[-200:])
    check("locked beat kept word for word", d["beats"]["3"] == "Jay finds the ring", d["beats"])
    check("locked beat past the planned range kept", d["beats"].get("12") == "the wedding", d["beats"])
    check("other beats re-planned", d["beats"]["4"] == "new 4" and d["beats"]["1"] == "old 1", d["beats"])

    # ---- lines in any alphabet, with any apostrophe ----
    A = lambda t, s="Ana", **k: dict({"speaker": s, "text": t}, **k)
    tags = lambda *t: " ".join("<Subject 1> (S1) says: <d>[en]%s</d>" % x for x in t)
    check("curly and straight apostrophes are the same",
          eng.check_speech(tags("We're late, don't stop."), [A("We\u2019re late, don\u2019t stop.")]) == ([], []))
    for name, t in (("Chinese", "\u6211\u4eec\u8fdf\u5230\u4e86\u3002"),
                    ("Russian", "\u041c\u044b \u043e\u043f\u043e\u0437\u0434\u0430\u043b\u0438 \u0441\u043d\u043e\u0432\u0430 \u0438 \u0441\u043d\u043e\u0432\u0430."),
                    ("Japanese", "\u9045\u308c\u305f\u3088"), ("Korean", "\ub2a6\uc5c8\uc5b4\uc694")):
        check(name + " line isn't dropped, and is found in its prompt",
              not eng.said_before(A(t), []) and eng.check_speech(tags(t), [A(t)]) == ([], [])
              and eng.missing_lines(tags("Hello."), [A(t)]) == [A(t)])
    zh = "\u6211\u4eec\u4eca\u5929\u8d70\u4e86\u5f88\u8fdc\uff0c\u73b0\u5728\u8be5\u56de\u5bb6\u4e86\u3002"
    t, r = eng.fit_lines([A(zh)], 2.0)
    check("a line without spaces is timed and cut at its comma",
          t[0]["text"].endswith("\uff0c") and t[0]["text"] + r[0]["text"] == zh, (t, r))

    # ---- what a prompt really speaks ----
    check("a short line isn't found inside another",
          eng.missing_lines(tags("There is no way."), [A("There is no way."), A("No.", "Ben")]) == [A("No.", "Ben")])
    check("two of the same line need two",
          len(eng.missing_lines(tags("Okay."), [A("Okay."), A("Okay.", "Ben")])) == 1)
    check("made up speech is found", eng.check_speech(tags("Hi there.", "I made this up."), [A("Hi there.")])
          == ([], ["i made this up"]))
    check("speech in a silent clip is found", eng.check_speech(tags("Hello."), [])[1] == ["hello"])
    check("sound notes in the tags aren't speech", eng.check_speech(tags("[sighs] Fine."), [A("Fine.")]) == ([], []))

    class Fixer:
        can_see = True

        def __init__(self, answer):
            self.answer, self.msg = answer, ""

        def prompt(self, name):
            return name

        def ask(self, system, text, *a, **k):
            self.msg = text
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer
    bad = "She waits by the door for a long while. " + tags("I made this up.")
    good = "She waits by the door for a long while, lips closed."
    fx = Fixer(good)
    check("made up speech is repaired away", eng.repair_speech(fx, bad, [], ["i made this up"], [], {}, 1) == good
          and "SPEECH TO REMOVE" in fx.msg and "no one speaks" in fx.msg, fx.msg)
    check("a failed repair keeps the prompt",
          eng.repair_speech(Fixer(RuntimeError("cut off")), bad, [], ["i made this up"], [], {}, 1) == bad)
    check("a repair that doesn't help keeps the prompt",
          eng.repair_speech(Fixer(bad + " More."), bad, [], ["i made this up"], [], {}, 1) == bad)
    check("a stop during a repair isn't swallowed", raises(
        lambda: eng.repair_speech(Fixer(eng.Stopped("stopped now")), bad, [], ["x"], [], {}, 1), "stopped now"))

    # ---- repeats in the conversation ----
    ask = A("What?")
    check("a short reply may come back", not eng.said_before(A("What?", "Ben"), [ask])
          and not eng.said_before(ask, [ask, A("Nothing.", "Ben")]))
    check("but not twice in a row by the same speaker", eng.said_before(ask, [ask]))
    whole = "You said that an hour ago, honestly, and we're still walking past the same fountain."
    halves = [A("You said that an hour ago, honestly,", "Ben"),
              A("and we're still walking past the same fountain.", "Ben", cont=True)]
    check("a line split across a join counts as said", eng.said_before(A(whole, "Ben"), halves))
    check("a line already waiting isn't queued again",
          eng.new_lines([A(whole, "Ben"), A("Then let's sit down here.")], [], [A(whole, "Ben")])
          == [A("Then let's sit down here.")])
    script = [A("There is no way."), A("No.", "Ben"), A("Fine, have it your way.", "Ben")]
    check("your short line isn't skipped after an edit",
          eng.remaining_user_lines(script, [{"lines": [script[0]]}]) == script[1:])
    check("your cut line comes back as its rest", eng.remaining_user_lines(
        [A("Well, I never thought of that.")], [{"lines": [A("Well,")]}])[0]["text"] == "I never thought of that.")
    check("a spoken line you reworded isn't said again", eng.remaining_user_lines(
        [A("There's really no way at all."), script[2], A("Good.")],
        [{"lines": [script[0], script[2]]}]) == [A("Good.")])
    check("off-screen by first name", eng._is_off("Jay", {"Jay Miller": ""}) and not eng._is_off("Jayne", {"Jay": ""}))

    # ---- the plan, with markdown ----
    for t in ("TITLE: T\n**BEAT 1:** She sits.\n**BEAT 2:** She leaves.",
              "TITLE: T\n\n### BEATS\n### BEAT 1: She sits.\n### BEAT 2: She leaves.",
              "TITLE: T\nBEATS:\n- **BEAT 1: She sits.**\n- **BEAT 2: She leaves.**",
              "TITLE: T\nBEAT 1 - She sits.\nBEAT 2 - She leaves."):
        check("plan read: %r" % t[9:28], eng.split_plan(t) == ("TITLE: T", {1: "She sits.", 2: "She leaves."}),
              eng.split_plan(t))

    # ---- changing the film partway ----
    end = {"jpgs": [b"x"] * 5, "notes": [], "from": "clip_00001:7"}
    plans = lambda m: [c["text"] for c in m.calls if c["system"].startswith("You plan short films")]
    for name, first, then, top in (("open-ended to 8", 0, 8, 8), ("10 down to 6", 10, 6, 6), ("8 to open-ended", 8, 0, 7)):
        llm, d = FakeLLM(), eng.new_story()
        eng.write_clip(llm, d, 1, dict(job, clips=first))
        e, _ = eng.write_clip(llm, d, 2, dict(job, clips=then, ending=end))
        check("Clips changed, " + name, max(map(int, d["beats"])) == top and d["clips_planned"] == then
              and ("CLIPS\n" + (str(then) if then else "open-ended")) in plans(llm)[-1], d["beats"])
    check("the clip remembers the take it follows", e["after"] == "clip_00001:7")
    llm, d = FakeLLM(), eng.new_story()
    eng.write_clip(llm, d, 1, job)
    eng.write_clip(llm, d, 1, dict(job, seed=9))
    check("rewriting clip 1 makes a new plan", len(plans(llm)) == 2)
    for n in range(2, 8):
        eng.set_beat(d, n, None, lock=True) if str(n) in d["beats"] else d["beats"].update({str(n): "mine"}) or eng.set_beat(d, n, lock=True)
    eng.write_clip(llm, d, 2, dict(job, ending=end))
    check("every beat ahead locked: no re-plan", len(plans(llm)) == 2)
    reads = lambda: len([c for c in llm.calls if c["system"].startswith("You read the end")])
    n = reads()
    eng.write_clip(llm, d, 2, dict(job, ending=end, seed=5))
    check("a rewrite doesn't read the same ending again", reads() == n)
    eng.write_clip(llm, d, 2, dict(job, ending=dict(end, jpgs=[b"new"] * 5)))
    check("a new take is read", reads() == n + 1)
    w = [c for c in llm.calls if c["system"].startswith("You write the prompt for the next")][-1]["text"]
    check("later clips get the references", "REFERENCES\n<Picture 1> image: a woman in a red coat" in w)
    refs = [{"n": 1, "jpg": None, "note": ""}, {"n": 2, "jpg": b"\xff\xd8pic2", "note": "the diner"}]
    check("a picture that can't be read keeps its number", eng.inventory_for(llm, {}, refs, 1)
          == "<Picture 1> image: no description given\n<Picture 2> image: the diner")
    llm = FakeLLM()
    eng.write_clip(llm, eng.new_story(), 1, dict(job, mode="t2v", think=True))
    check("thinking on: only dialogue is told to", [c["think"] for c in llm.calls if c["think"] is not None] == [True])
    llm = FakeLLM()
    eng.write_clip(llm, eng.new_story(), 1, dict(job, mode="t2v"))
    check("thinking off: dialogue follows the LLM's own setting", all(c["think"] is None for c in llm.calls))

    # ---- a failed write picks up where it stopped ----
    class Breaks(FakeLLM):
        broken = True

        def ask(self, system, text, *a, **k):
            if self.broken and "USER'S REQUEST: " in text:
                raise RuntimeError("the LLM fell over")
            return FakeLLM.ask(self, system, text, *a, **k)
    llm = Breaks()
    memo = eng.Memo(llm)
    check("failure passed on", raises(lambda: eng.write_clip(memo, eng.new_story(), 1, job), "fell over"))
    before = len(llm.calls)
    llm.broken = False
    kept = json.loads(json.dumps(memo.kept))
    eng.write_clip(eng.Memo(llm, kept), eng.new_story(), 1, job)
    check("the next try only does what's left", before >= 3 and len(llm.calls) == before + 1, (before, len(llm.calls)))

    class NoBeats(FakeLLM):
        def ask(self, system, text, *a, **k):
            return "TITLE: nothing" if system.startswith("You plan") else FakeLLM.ask(self, system, text, *a, **k)
    memo = eng.Memo(NoBeats())
    raises(lambda: eng.write_clip(memo, eng.new_story(), 1, job), "without beats")
    check("an answer that couldn't be used isn't kept", "TITLE: nothing" not in memo.kept.values())

    # ---- every field of the format ----
    names = ["subject_definitions", "summary", "retention_analysis", "detailed_description",
             "overall_soundscape", "non_diegetic_music"]
    check("fields read from the system prompts", eng.field_names(FakeLLM().prompt("first-ref")) == names
          and eng.field_names(FakeLLM().prompt("first-t2v")) == ["integrated_multimodal_description"] + names[4:],
          eng.field_names(FakeLLM().prompt("first-ref")))
    whole = "\n\n".join("%s:\n%s text." % (f, f) for f in names)
    check("a full prompt has them all", eng.missing_fields(whole, names) == [])
    check("bold names and text on the same line count", eng.missing_fields(
        whole.replace("summary:\n", "**summary:** "), names) == [])
    lost = whole.replace("overall_soundscape:\noverall_soundscape text.\n\n", "").replace("summary text.", "")
    check("a missing and an empty field are found", eng.missing_fields(lost, names)
          == ["summary", "overall_soundscape"], eng.missing_fields(lost, names))

    class Turns(Fixer):
        def ask(self, system, text, *a, **k):
            self.msg = text
            return self.answer.pop(0)
    tn = Turns([lost, "Summary:\nsummary text.\n\n**overall_soundscape**\noverall_soundscape text."])
    p, _, warn = eng.write_checked(tn, "s", "m", [], [], 1, fields=names)
    check("asked for just the missing fields, put in their places", p == whole and not warn
          and not tn.answer and "missing or empty: summary, overall_soundscape" in tn.msg, (p, tn.msg))
    check("the shorter question starts like the first one", tn.msg.startswith("m\n\nYOUR DRAFT\n"), tn.msg)
    one = whole.replace("summary:\nsummary text.\n\n", "")
    told = "REFERENCE INVENTORY\n<Picture 1> image: a woman\nPicture 2 (the last frame): a street"
    check("references there are, and ones there aren't", eng.made_up_refs(
        "<Subject 1> from <Picture 1> and <picture 2>, an edit of <Video 1>, again <Video 1>, <Audio 2>, Video 9", told)
        == ["<Video 1>", "<Audio 2>"])
    wrong, right = whole + " It edits <Video 1>.", whole + " She is from <Picture 1>."
    tn = Turns([wrong, right])
    p, _, warn = eng.write_checked(tn, "s", told, [], [], 1, fields=names)
    check("a reference that doesn't exist is sent back once", p == right and not warn, (p, warn))
    p, _, warn = eng.write_checked(Turns([wrong, wrong]), "s", told, [], [], 1, fields=names)
    check("and then warned about", p == wrong and warn == ["uses <Video 1>, and there is no such reference"], (p, warn))

    class Busy(Turns):
        def ask(self, *a, **k):
            if self.said:
                raise RuntimeError("busy")
            self.said = True
            return super().ask(*a, **k)
    tn = Busy([wrong])
    tn.said = False
    p, _, warn = eng.write_checked(tn, "s", told, [], [], 1, fields=names)
    check("the draft is kept when asking again fails", p == wrong and warn, (p, warn))
    p, _, warn = eng.write_checked(Turns([one, "summary text."]), "s", "m", [], [], 1, fields=names)
    check("one field answered without its name", p == whole and not warn, p)
    short = whole[:whole.index("non_diegetic_music")].strip()
    p, _, warn = eng.write_checked(Turns([short, whole]), "s", "m", [], [], 1, fields=names)
    check("the last field goes last, and the rest isn't replaced", p == whole and not warn, p)
    for say in ("Summary:", "SUMMARY:", "**Summary**:", "**Summary:**", "summary", "## Summary", "2. Summary:",
                "Summary (short):"):
        p, _, warn = eng.write_checked(Turns([whole.replace("summary:", say, 1)]), "s", "m", [], [], 1, fields=names)
        check("heading %r is put right without asking again" % say, p == whole and not warn, p)
    p = eng.tidy_fields(whole.replace("overall_soundscape:\n", "Overall Soundscape: "), names)
    check("a heading with spaces and its text on the same line", p == whole, p)
    said = whole.replace("detailed_description text.", "He nods.\nSummary: a word on a sign.\nsummary")
    check("text that looks like a heading is left alone", eng.tidy_fields(said, names) == said)
    tn = Turns([lost, RuntimeError("cut off"), whole])
    tn.ask = lambda *a, _ask=tn.ask, **k: _raise(_ask(*a, **k))
    p, _, warn = eng.write_checked(tn, "s", "m", [], [], 1, fields=names)
    check("when that fails, the whole prompt is asked for", p == whole and not warn, p)
    tn = Turns(["summary:\nOnly this.", whole])
    p, _, warn = eng.write_checked(tn, "s", "m", [], [], 1, fields=names)
    check("a prompt missing most of itself is asked for whole", p == whole and "REJECTED" in tn.msg, tn.msg)
    p, _, warn = eng.write_checked(Turns([lost, "", "summary:\nOnly this."]), "s", "m", [], [], 1, fields=names)
    check("a worse second draft isn't used, and the clip says so", p == lost.strip() and "has nothing in" in warn[0], warn)

    # the message ends by naming every field
    asked, logged = [], []

    class Asked(Turns):
        def ask(self, system, text, *a, **k):
            asked.append(text)
            return Turns.ask(self, system, text, *a, **k)
    named = "in this order: %s." % ", ".join(names)
    real, eng.log.info = eng.log.info, lambda f, *a: logged.append(f % a if a else f)
    try:
        eng.write_checked(Asked([whole]), "s", "m", [], [], 1, fields=names)
        check("every field is named at the end of the message", asked[0].startswith("m\n\n")
              and asked[0].endswith(named) and not logged, (asked[0], logged))
        del asked[:]
        eng.write_checked(Asked([one, "summary text."]), "s", "m", [], [], 1, fields=names)
        check("asked for one field, the others aren't asked for too", "FIELDS TO WRITE" not in asked[1], asked[1])
        check("a gap that gets filled is one line in the log",
              logged == ["[Story] The LLM left out summary. Added it."], logged)
        del asked[:], logged[:]
        eng.write_checked(Asked(["summary:\nOnly this.", whole]), "s", "m", [], [], 1, fields=names)
        check("asked for all of it again, they're named again", asked[1].endswith(named), asked[1])
        check("a draft that had to be thrown out is still in the log",
              any("What the LLM wrote" in l and "Only this." in l for l in logged), logged)
        del asked[:]
        eng.write_checked(Asked(["A plain prompt."]), "s", "m", [], [], 1, fields=[])
        check("a format without fields gets no list", asked == ["m"], asked)
    finally:
        eng.log.info = real

    # ---- the planner knows what's still to be said ----
    llm, d = FakeLLM(), eng.new_story()
    e1, _ = eng.write_clip(llm, d, 1, job)
    eng.write_clip(llm, d, 2, dict(job, ending=end))
    pm = plans(llm)[-1]
    check("planner told the waiting lines and their clips", "STILL TO BE SPOKEN\nClip 2: Ben: that an hour" in pm and "\nClip 3: Ben: " in pm, pm[-700:])
    check("nothing waiting", eng.waiting_note([], 2, 5.0) == "none")

    # ---- your edit of a prompt is what was said ----
    def story():
        say = lambda who, s, t: "<Subject %d> (S%d) says: <d>[en]%s</d>" % (who, who, t)
        return {"clips": [
            {"clip": 1, "prompt": say(1, 1, "Hello there.") + " " + say(2, 2, "Hey."),
             "lines": [A("Hello there."), A("Hey.", "Ben")], "queue_after": []},
            {"clip": 2, "prompt": say(1, 1, "We should go now,"), "lines": [A("We should go now,")],
             "queue_after": [A("before it rains.", cont=True), A("Fine by me.", "Ben")]}]}, say
    d, say = story()
    eng.edit_prompt(d, 2, "A new camera move. " + d["clips"][1]["prompt"])
    c = d["clips"][1]
    check("an edit away from the speech leaves the lines", c["edited"] and c["lines"] == [A("We should go now,")]
          and len(c["queue_after"]) == 2)
    eng.edit_prompt(d, 2, say(1, 1, "We should go now,") + say(2, 2, "Wait, my keys."))
    check("a line you add is known, with its speaker from clip 1", c["lines"] == [A("We should go now,"), A("Wait, my keys.", "Ben")], c["lines"])
    d, say = story()
    eng.edit_prompt(d, 2, say(1, 1, "We should go now, before it rains.") + say(2, 2, "Fine by me."))
    c = d["clips"][1]
    check("lines you bring forward aren't said again", c["queue_after"] == [] and [l["text"] for l in c["lines"]]
          == ["We should go now, before it rains.", "Fine by me."], c)
    d, say = story()
    eng.edit_prompt(d, 2, "She waits, silent.")
    check("speech you take out is gone", d["clips"][1]["lines"] == [] and "No one spoke" in eng.summary(d["clips"][1]))
    d, say = story()
    eng.edit_prompt(d, 2, say(1, 1, "We should go") + " She looks up. " + say(1, 1, "now,"))
    check("a line you split over two tags is still one line", d["clips"][1]["lines"] == [A("We should go now,")], d["clips"][1]["lines"])

    # ---- a reference swapped partway ----
    was = {"<Picture 1>": "ana.png:1", "<Picture 2>": "diner.png:1", "<Picture 3>": ""}
    check("the same references say nothing", eng.reference_changes(was, dict(was)) == ""
          and eng.reference_changes(None, was) == "" and eng.reference_changes(was, {}) == "")
    ch = eng.reference_changes(was, {"<Picture 1>": "bo.png:1", "<Picture 2>": "x.png:1", "<Picture 3>": "diner.png:1",
                                     "<Picture 4>": "new.png:1"})
    check("a swap, a move, and nothing about what can't be told or is simply new",
          "<Picture 1> is a new reference in place" in ch and "<Picture 3> is what the last prompt calls <Picture 2>" in ch
          and "<Picture 4>" not in ch, ch)
    llm, d = FakeLLM(), eng.new_story()
    eng.write_clip(llm, d, 1, dict(job, ref_ids={"<Picture 1>": "ana.png:1"}))
    eng.write_clip(llm, d, 2, dict(job, ref_ids={"<Picture 1>": "bo.png:1"}, ending=end))
    w = [c for c in llm.calls if c["system"].startswith("You write the prompt for the next")][-1]["text"]
    check("the writer and the planner are told once", "CHANGED SINCE THE LAST PROMPT\n<Picture 1> is a new" in w
          and "CHANGED SINCE THE LAST PROMPT" in plans(llm)[-1])
    eng.write_clip(llm, d, 3, dict(job, ref_ids={"<Picture 1>": "bo.png:1"}, ending=end))
    w = [c for c in llm.calls if c["system"].startswith("You write the prompt for the next")][-1]["text"]
    check("and not again after that", "CHANGED SINCE" not in w)

    # ---- the plan's characters follow a swapped reference ----
    class Recasts(FakeLLM):
        answer = "CHARACTERS:\n- Ana, tall, red coat, calm low voice\n- Ben (off-screen), dry voice\nSETTING: a diner\n"

        def ask(self, system, text, *a, **k):
            out = FakeLLM.ask(self, system, text, *a, **k)
            return self.answer + out if "REPLACED REFERENCES" in text else out
    one, two = {"<Picture 1>": "ana.png:1"}, {"<Picture 1>": "bo.png:1"}
    llm, d = Recasts(), eng.new_story()
    eng.write_clip(llm, d, 1, dict(job, ref_ids=one))
    eng.write_clip(llm, d, 2, dict(job, ref_ids=one, ending=end))
    check("no swap, no new characters", "REPLACED REFERENCES" not in plans(llm)[-1] and "calm low voice" in d["plan_header"])
    for n in list(d["beats"]):
        eng.set_beat(d, n, lock=True)
    beats = dict(d["beats"])
    eng.write_clip(llm, d, 3, dict(job, ref_ids=two, ending=end))
    check("a swap updates the characters, even with every beat locked", "REPLACED REFERENCES\n<Picture 1>" in plans(llm)[-1]
          and "red coat" in d["plan_header"] and all(d["beats"][n] == t for n, t in beats.items()), d["plan_header"])
    check("the rest of the plan stays, in order", [x for x, _ in eng.plan_sections(d["plan_header"])]
          == ["TITLE", "CHARACTERS", "SETTING", "STYLE", "SPEECH", "ARC"] and "Ben" in eng.offscreen(d["plan_header"]), d["plan_header"])
    asked = len(plans(llm))
    eng.write_clip(llm, d, 4, dict(job, ref_ids=two, ending=end))
    check("asked for once", not any("REPLACED REFERENCES" in p for p in plans(llm)[asked:]))
    llm, d = Recasts(), eng.new_story()
    llm.answer = ""
    eng.write_clip(llm, d, 1, dict(job, ref_ids=one))
    head = d["plan_header"]
    eng.write_clip(llm, d, 2, dict(job, ref_ids=two, ending=end))
    check("no characters back: the old ones stay and it asks again", d["plan_header"] == head and d["plan_refs"] == one)
    check("a picture that only moved or was added isn't a swap", eng.swapped_references(
        {"<Picture 1>": "a", "<Picture 2>": "b"}, {"<Picture 1>": "b", "<Picture 2>": "c", "<Picture 3>": "d"}) == ["<Picture 2>"]
        and eng.swapped_references(None, one) == [])

    # ---- how long the lines take, in numbers ----
    pace = eng.pace_note([A("One two three four five.")], 6.0, False)
    check("pace in numbers, spare time outside the lines", "about 2.0 of the 6.0 seconds" in pace
          and "other 4.0 seconds are action before the first line or after the last" in pace, pace)
    check("a line carried over starts at once", "after the last line" in eng.pace_note([A("One two.", cont=True)], 6.0, False))
    check("talk that goes on ends the clip", "before the first line." in eng.pace_note([A("One two.")], 6.0, True))
    check("a full clip has no spare time", "other" not in eng.pace_note([A("one two three four five")], 2.0, False))
    allp = "".join(FakeLLM().prompt(n) for n in ("first-ref", "continuation", "dialogue", "dialogue-insert", "story-plan"))
    check("nothing asks for slow, spread out speech", "unrushed" not in allp and "breathe" not in allp)

    # ---- music videos ----
    typed = "[Verse 1]\nStarted from the corner with a dollar and a dream\n\n-\n\nJay: Now we run the city"
    check("lyrics a clip at a time", [[l["text"] for l in eng.song_lines(typed, k, 0, 124, 24, 0)] for k in (1, 2, 3, 4)]
          == [["Started from the corner with a dollar and a dream"], [], ["Now we run the city"], []]
          and eng.song_lines(typed, 3, 0, 124, 24, 0)[0]["speaker"] == "Jay")
    lrc = "[ar:Somebody]\n[00:01.00]one two three four\n[00:03.00]five six seven eight\n[00:05.00]\n[00:20.50]last words here"
    timed, parts = eng.parse_song(lrc)
    check("timed lyrics read", timed and [(p["t"], p["for"]) for p in parts] == [(1.0, 2.0), (3.0, 2.0), (20.5, 2.0)], parts)
    a = eng.song_lines(lrc, 1, 0.0, 96, 24, 0)
    z = eng.song_lines(lrc, 2, 4.0, 96, 24, 22)
    check("a line across the edge is cut by time", [l["text"] for l in a] == ["one two three four", "five six"]
          and [l["text"] for l in z] == ["seven eight"] and a[1]["at"] == 3.0 and z[0]["at"] == 0.92, (a, z))
    check("the song moves on by what each clip adds", abs(eng.song_begins(
        [{"clip": 1, "delivered": 5.0}, {"clip": 2}], 10, 124, 24, 22, 17) - (15 + 85 / 24)) < 1e-9)
    check("an exact copy of an earlier clip is asked for again", eng.write_checked(
        Turns([shared, "Something new happens."]), "s", "m", [], [{"clip": 1, "prompt": shared}], 1)[0]
        == "Something new happens.")
    llm, d = FakeLLM(), eng.new_story()
    sjob = dict(job, dialogue=typed, song={"start": 0, "audio": 1},
                media=[{"kind": "Audio", "n": 1, "note": "", "song": True},
                       {"kind": "Video", "n": 1, "note": "", "jpgs": [b"1", b"2"], "labels": ["a", "b"], "sound": True}])
    e1, _ = eng.write_clip(llm, d, 1, sjob)
    w = [c for c in llm.calls if "USER'S REQUEST: " in c["text"]][-1]["text"]
    check("clip sings its words, on the wired song", "sings: <d>[en]the words</d>" in w and "<Audio 1>. It is used in full" in w
          and "fully_copy" in w and e1["song"] and e1["lines"][0]["text"].startswith("Started"), w[:900])
    check("no dialogue is written for a song", not [c for c in llm.calls if c["system"].startswith("You write the spoken words")])
    check("planner told what's sung in each clip", "SONG\nThe film is a music video for a finished song.\nClip 1: Started" in plans(llm)[-1]
          and "Clip 2: no singing" in plans(llm)[-1] and "USER DIALOGUE" not in plans(llm)[-1], plans(llm)[-1])
    check("videos and sounds are in the inventory", "<Video 1> video clip: a dancer spins on a rooftop Its own sound is used with it, as <Audio 1>." in w
          and "<Audio 1> audio: the song this music video is performed to, used in full." in w, w[-500:])
    e2, _ = eng.write_clip(llm, d, 2, dict(sjob, ending=end))
    w = [c for c in llm.calls if c["system"].startswith("You write the prompt for the next")][-1]["text"]
    check("a clip without words", e2["lines"] == [] and "No one sings or speaks" in w)
    eng.write_clip(llm, d, 3, dict(sjob, ending=end))
    e4, note = eng.write_clip(llm, d, 4, dict(sjob, ending=end))
    check("past the lyrics, the clip says so", "no lyrics for clip 4" in note, note)
    check("no song wired as a reference", "already plays over the whole clip" in eng.required_song([], 0))

    # ---- joining clips made without Story ----
    whole1 = "\n\n".join("%s:\n%s text." % (f, f) for f in names)
    said1 = whole1.replace("detailed_description text.", "<Subject 1> (S1) says: <d>[en]Mind the gap.</d>")
    llm, d = FakeLLM(), eng.new_story()
    eng.join_clip(d, whole1, 5.0)
    eng.join_clip(d, said1, 6.0)
    e3, _ = eng.write_clip(llm, d, 3, dict(job, ending=end))
    pm = plans(llm)[-1]
    check("a joining plan reads the prompts there are", "MODE\nJOIN" in pm and "Mind the gap." in pm
          and "BEATS NEEDED\n1 to 8. Beats 1 to 2 are clips already made" in pm, pm[-500:])
    check("the film goes on from there", d["plan_header"].startswith("TITLE: Joined") and d["clips"][0]["beat"] == "beat 1 happens"
          and d["clips"][1]["lines"] == [{"speaker": "S1", "text": "Mind the gap."}] and d["fields"] == names and len(d["clips"]) == 3)
    eng.write_clip(llm, d, 4, dict(job, ending=end))
    check("after joining it re-plans as usual", "MODE\nUPDATE" in plans(llm)[-1])
    llm, d = FakeLLM(), eng.new_story()
    eng.join_clip(d, "", 5.0)
    e, _ = eng.write_clip(llm, d, 2, dict(job, ending=end))
    w = [c for c in llm.calls if c["system"].startswith("You write the prompt for the next")][-1]["text"]
    check("no prompt recorded: the format is given", "FORMAT\nYou are an expert prompt writer" in w
          and "wasn't recorded" in w and d["fields"] == names)
    check("joining needs an idea", raises(lambda: eng.write_clip(llm, {"clips": d["clips"][:1]}, 2, dict(job, idea="", ending=end)), "what happened"))

    # ---- pictures read by a separate model ----
    llm = FakeLLM()
    llm.writer_sees = False
    eng.write_clip(llm, eng.new_story(), 1, fjob)
    check("a writer that can't see gets the frames in words", llm.calls[-1]["pics"] == 0
          and "(the first frame): a woman in a red coat" in llm.calls[-1]["text"], llm.calls[-1]["text"][-300:])

    print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
