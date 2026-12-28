"""Cloud services as the enhancer's LLM (nexus_cloud.py, and the way
nexus_llm.py hands requests to it), against a stand-in for each service's
program: the real claude, codex and grok are never run and nothing is sent
anywhere. Every service goes through the same checks. No torch.

    python tests/_nexus_cloud_test.py
"""

import json
import os
import re
import stat
import sys
import tempfile
import types

_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []

# The stand-in: says what it was started with, the way each program answers.
# Its first argument is the program it stands in for.
STAND_IN = r'''
import json, os, sys
who, args = sys.argv[1], sys.argv[2:]
mode = os.environ.get("NEXUS_FAKE_CLOUD", "ok")
OLD = {"claude": "--safe-mode", "codex": "--ignore-user-config", "grok": "--verbatim"}
NEEDED = {"claude": "--verbose", "codex": "--json", "grok": "--output-format"}
SAYS = {"claude": "error: unknown option '%s'\n",
        "codex": "error: unexpected argument '%s' found\n",
        "grok": "error: unexpected argument '%s' found\n"}
if mode == "old" and OLD[who] in args:
    sys.stderr.write(SAYS[who] % OLD[who])
    sys.exit(2)
if mode == "odd" and NEEDED[who] in args:
    sys.stderr.write(SAYS[who] % NEEDED[who])
    sys.exit(2)
if mode == "signed-out":
    sys.stderr.write({"claude": "Not logged in. Please run /login\n",
                      "codex": "Not logged in. Run codex login\n",
                      "grok": "Error: Not signed in. To authenticate without a browser, run:\n"
                              "  grok login --device-code\n"}[who])
    sys.exit(1)
if mode == "broke":
    sys.stderr.write("something broke\n")
    sys.exit(3)
if mode == "slow":
    import time
    time.sleep(30)

def after(option):
    return args[args.index(option) + 1]

# as bytes both ways: the programs read and write UTF-8 whatever the console is set to
given = sys.stdin.buffer.read().decode("utf-8")
def print(text):
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))
seen = {"args": args, "given": given, "cwd": os.listdir(os.getcwd()), "files": {}}
answer = {"empty": "   ", "fenced": "```\nfenced\n```"}.get(mode)

if who == "claude":
    seen["files"]["system"] = open(after("--system-prompt-file"), encoding="utf-8").read()
    print("a line that is not JSON")
    print(json.dumps({"type": "system", "subtype": "init", "tools": []}))
    result = {"type": "result", "subtype": "success", "is_error": False, "stop_reason": "end_turn",
              "result": json.dumps(seen) if answer is None else answer,
              "usage": {"input_tokens": 100, "cache_read_input_tokens": 900,
                        "cache_creation_input_tokens": 0, "output_tokens": 50}}
    if mode == "error":
        result.update(is_error=True, result="API Error: 529 overloaded")
    if mode == "expired":
        result.update(is_error=True, result="OAuth token has expired", api_error_status=401)
    if mode == "cut":
        result["stop_reason"] = "max_tokens"
    if mode == "declined":
        result["stop_reason"] = "refusal"
    if mode == "no-result-text":
        del result["result"]
        print(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "thinking", "thinking": "hm"}, {"type": "text", "text": "from the message"}]}}))
    print(json.dumps(result))

if who == "codex":
    seen["files"]["pictures"] = [open(args[i + 1], "rb").read()[:4].hex()
                                 for i, a in enumerate(args) if a == "--image"]
    seen["cd"] = os.listdir(after("--cd"))
    sys.stderr.write("Reading prompt from stdin...\n")
    print(json.dumps({"type": "thread.started", "thread_id": "t"}))
    print(json.dumps({"type": "turn.started"}))
    if mode == "error":
        print(json.dumps({"type": "error", "message": "529 overloaded"}))
        print(json.dumps({"type": "turn.failed", "error": {"message": "529 overloaded"}}))
        sys.exit(1)
    if mode == "talks-first":
        print(json.dumps({"type": "item.completed", "item": {
            "type": "agent_message", "text": "Let me think.", "phase": "commentary"}}))
    print(json.dumps({"type": "item.completed", "item": {"type": "reasoning", "text": "hm"}}))
    print(json.dumps({"type": "item.completed", "item": {
        "type": "agent_message", "phase": "final_answer",
        "text": json.dumps(seen) if answer is None else answer}}))
    print(json.dumps({"type": "turn.completed", "usage": {
        "input_tokens": 1000, "cached_input_tokens": 900, "output_tokens": 50}}))

if who == "grok":
    seen["files"]["prompt"] = open(after("--prompt-file"), encoding="utf-8").read()
    seen["cd"] = os.listdir(after("--cwd"))
    if mode == "error":
        sys.stderr.write("Error: 529 overloaded\n")
        sys.exit(1)
    # a Windows program ends its lines its own way
    sys.stdout.buffer.write((json.dumps(seen) if answer is None else answer).replace("\n", "\r\n").encode("utf-8"))
'''


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (" " + str(detail) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def raises(fn, *a, **k):
    try:
        fn(*a, **k)
    except Exception as e:
        return "%s: %s" % (e.__class__.__name__, e)
    return ""


def load():
    """The package under a made-up name, so the relative imports work
    without ComfyUI."""
    import importlib
    pkg = types.ModuleType("h3mc")
    pkg.__path__ = [_PKG_DIR]
    sys.modules["h3mc"] = pkg
    return (importlib.import_module("h3mc.nexus_cloud"),
            importlib.import_module("h3mc.nexus_llm"))


def stand_in(folder, name):
    """A program by this name in this folder. Its path."""
    script = os.path.join(folder, "stand_in.py")
    with open(script, "w", encoding="utf-8") as f:
        f.write(STAND_IN)
    if os.name == "nt":
        path = os.path.join(folder, name + ".cmd")
        with open(path, "w", encoding="utf-8") as f:
            f.write('@"%s" "%s" %s %%*\r\n' % (sys.executable, script, name))
        return path
    path = os.path.join(folder, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write('#!/bin/sh\nexec "%s" "%s" %s "$@"\n' % (sys.executable, script, name))
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
    return path


def after(args, option):
    return args[args.index(option) + 1]


PNG, JPG = b"\x89PNG\r\n\x1a\nxx", b"\xff\xd8\xff\xe0xx"
TRICKY_SYSTEM = 'say "hi" & more\n%PATH% $HOME `id` $(id)'
TRICKY_USER = "line one\nline two \u00e9\u4e2d ; rm -rf / | --help"


def the_table(cloud):
    """The services are peers: the same fields, each its own."""
    svcs = cloud.SERVICES
    check("three services, by name", [s.key for s in svcs] == ["claude", "codex", "grok"], [s.key for s in svcs])
    for field in ("key", "name", "program", "exe", "address", "sign_in"):
        vals = [getattr(s, field) for s in svcs]
        check("each has its own %s" % field, all(vals) and len(set(vals)) == len(vals), vals)
    check("the program is called what the service is", all(s.exe == s.key for s in svcs))
    check("each can leave out options an older program lacks", all(s.optional for s in svcs))
    check("but never the one that keeps a program from changing things", not any(
        o in s.optional for s in svcs for o in ("--tools", "--sandbox", "--strict-mcp-config")))
    # the panel draws the same three from its own list
    with open(os.path.join(_PKG_DIR, "web", "h3_nexus.js"), encoding="utf-8") as f:
        panel = re.findall(r'\{ id: "(\w+)", name: "([^"]+)", program: "([^"]+)", exe: "(\w+)", url: "([^"]+)",'
                           r'\s+signIn: "([^"]+)", pictures: (true|false)', f.read())
    check("the panel lists the same services", panel == [
        (s.key, s.name, s.program, s.exe, s.address, s.sign_in, str(s.pictures).lower()) for s in svcs], panel)
    for s in svcs:
        for windows in (False, True):
            places = s.places(os.path.join("home", "me"), windows)
            check("%s: installers' places%s" % (s.name, " on Windows" if windows else ""),
                  places and all(os.path.splitext(os.path.basename(p))[0] == s.exe for p in places), places)
        for a in (s.address, "  " + s.address.upper() + " ", s.address.split("//")[0] + "//"):
            check("%s's address: %r" % (s.name, a), cloud.service(a) is s)
    for a in ("", None, "https://api.anthropic.com", "https://api.openai.com/v1", "https://api.x.ai/v1",
              "http://127.0.0.1:8080", "claude", "codex", "grok", "code://x", "http://grok:8080",
              "grok:8080", "codex:11434/v1", "claude-code:"):
        check("no cloud service: %r" % a, cloud.service(a) is None)


def one_service(cloud, llm, svc, tmp):
    """What holds for every service, and how this one is asked."""
    n = svc.name
    url = svc.address
    bin_dir = os.path.join(tmp, svc.key + "-bin")
    os.mkdir(bin_dir)
    exe = stand_in(bin_dir, svc.exe)
    places = lambda home, windows: []
    real_places = svc.places
    svc.places = places

    # not installed
    cloud.shutil.which = lambda name: None
    said = raises(llm.chat, url, "s", "u")
    check(n + ": not installed says so, and how to sign in", "was not found" in said
          and svc.program in said and svc.sign_in in said, said)
    # found where an installer put it, with a short PATH
    svc.places = lambda home, windows: [exe]
    check(n + ": found off the PATH", cloud.find(svc) == exe)
    svc.places = places
    # never one in a folder files can be uploaded into, or by another name
    asked = []
    cloud.shutil.which = lambda name: asked.append(name) or exe
    check(n + ": found on the PATH, by its own name", cloud.find(svc) == exe and asked == [svc.exe], asked)
    check(n + ": not run from an upload folder", cloud.find(svc, [tmp]) is None
          and cloud.find(svc, [bin_dir]) is None)
    other = os.path.join(bin_dir, svc.exe + "-helper" + os.path.splitext(exe)[1])
    with open(other, "w") as f:
        f.write("")
    cloud.shutil.which = lambda name: other
    check(n + ": only a program by its name", cloud.find(svc) is None)
    for s in cloud.SERVICES:
        if s is not svc:
            check(n + ": never %s's program" % s.name, not cloud._allowed(exe, s.exe, ()))
    cloud.shutil.which = lambda name: "//server/share/" + svc.exe
    check(n + ": not from a network folder", cloud.find(svc) is None)
    cloud.shutil.which = lambda name: exe

    def ask(mode="ok", **kw):
        os.environ["NEXUS_FAKE_CLOUD"] = mode
        return llm.chat(url, kw.pop("system", "system text"), kw.pop("user", "user text"), **kw)

    # a plain request
    timings = {}
    seen = json.loads(ask(timings=timings))
    args = seen["args"]
    check(n + ": run from an empty folder", seen["cwd"] == [], seen["cwd"])
    check(n + ": nothing left behind", not [f for f in os.listdir(tempfile.gettempdir())
                                            if f.startswith("nexus-%s-" % svc.key)])
    check(n + ": medium effort, its own model", "medium" in args and "high" not in args
          and "--model" not in args, args)
    check(n + ": no prompt on the command line", not any("text" in a for a in args), args)

    # a named model, thinking on, and text a command line could misread
    seen = json.loads(ask(model="some-model.5", thinking=True, system=TRICKY_SYSTEM, user=TRICKY_USER))
    args = seen["args"]
    check(n + ": named model, high effort", after(args, "--model") == "some-model.5"
          and "high" in args and "medium" not in args, args)
    whole = seen["given"] + "".join(v for v in seen["files"].values() if isinstance(v, str))
    check(n + ": the prompts arrive as written", TRICKY_SYSTEM in whole
          and (TRICKY_USER in whole or json.dumps(TRICKY_USER)[1:-1] in whole), whole)
    check(n + ": and never on the command line", not any("line one" in a or "%PATH%" in a for a in args), args)
    for bad in ("opus & calc", "--help", "a b", 'x"y', "x" * 101, "$(id)", "a;b"):
        said = raises(ask, model=bad)
        check(n + ": model name refused: %r" % bad[:12], "can't be used" in said and svc.program in said, said)

    # an older program: asked again without the option it does not know
    args = json.loads(ask("old"))["args"]
    check(n + ": an unknown option is left out", not set(args) & {"--safe-mode", "--ignore-user-config", "--verbatim"}
          and "medium" in args, args)
    said = raises(ask, "odd")
    check(n + ": but not one Nexus needs", "stopped without an answer (exit 2)" in said, said)

    # what can go wrong
    said = raises(ask, "signed-out")
    check(n + ": not signed in", "%s is not signed in" % svc.program in said
          and "Run %s there" % svc.sign_in in said and "It said:" in said, said)
    said = raises(ask, "broke")
    check(n + ": a failed run is reported with its exit code", "stopped without an answer (exit 3)" in said
          and "something broke" in said, said)
    said = raises(ask, "error")
    check(n + ": its error is passed on", svc.program in said and "529" in said
          and "empty answer" not in said, said)
    said = raises(ask, "empty")
    check(n + ": empty answer", "%s sent back an empty answer" % svc.program in said, said)
    check(n + ": code fence removed", ask("fenced") == "fenced")
    said = raises(ask, "slow", timeout=1.5)
    check(n + ": too slow", "%s did not answer within 1 seconds" % svc.program in said, said)
    check(n + ": nothing left behind after errors", not [f for f in os.listdir(tempfile.gettempdir())
                                                         if f.startswith("nexus-%s-" % svc.key)])

    # the setup: a server of your own at the service's address
    cfg = llm.config({"own_server": True, "url": url, "own_model": "a-model", "api_key": "",
                      "max_tokens": 9000})
    check(n + ": address accepted", llm.server_url(cfg) == url)
    check(n + ": model carried", cfg["model"] == "a-model")
    heard = []
    real = llm._get
    llm._get = lambda *a, **k: heard.append(a) or (200, b"{}")
    try:
        check(n + ": never asked for Basalt's health", llm.basalt(cfg) is None
              and not llm.needs_room(cfg) and not llm.free_own_server(cfg) and not heard, heard)
    finally:
        llm._get = real
    check(n + ": still not a web address", "can't be used" in raises(llm.server_address, url))

    svc.places = real_places
    return ask


def claude_only(ask):
    timings = {}
    seen = json.loads(ask(timings=timings))
    args = seen["args"]
    check("Claude: print mode, JSON in and out", args[0] == "-p"
          and after(args, "--input-format") == "stream-json"
          and after(args, "--output-format") == "stream-json", args)
    check("Claude: no tools", after(args, "--tools") == "", args)
    check("Claude: no customizations, nothing kept", all(o in args for o in (
        "--safe-mode", "--strict-mcp-config", "--no-session-persistence",
        "--disable-slash-commands")), args)
    check("Claude: Nexus's system prompt, in a file", seen["files"]["system"] == "system text")
    check("Claude: one message, then the end", json.loads(seen["given"]) == {"type": "user", "message": {
        "role": "user", "content": [{"type": "text", "text": "user text"}]}} and seen["given"].endswith("\n"),
        seen["given"])
    check("Claude: tokens counted", timings.get("prompt_n") == 1000 and timings.get("predicted_n") == 50
          and timings.get("predicted_per_second", 0) > 0, timings)
    check("Claude: full model names pass", json.loads(ask(model="claude-opus-5-6[1m]"))["args"][-1]
          == "claude-opus-5-6[1m]")
    parts = json.loads(json.loads(ask(user="describe", images=[PNG, JPG],
                                      labels=["Picture 1", "Picture 2"]))["given"])["message"]["content"]
    check("Claude: labelled pictures in order", [p["type"] for p in parts] == ["text", "image", "text", "image", "text"]
          and parts[0]["text"] == "Picture 1:" and parts[1]["source"]["media_type"] == "image/png"
          and parts[3]["source"]["media_type"] == "image/jpeg" and parts[4]["text"] == "describe", parts)
    parts = json.loads(json.loads(ask(user="describe", images=[PNG]))["given"])["message"]["content"]
    check("Claude: an unlabelled picture follows the text", [p["type"] for p in parts] == ["text", "image"]
          and parts[1]["source"]["type"] == "base64", parts)
    said = raises(ask, "expired")
    check("Claude: sign-in ran out", "not signed in" in said and "expired" in said, said)
    check("Claude: cut off is CutOff", raises(ask, "cut").startswith("CutOff"))
    check("Claude: declined", "Claude declined" in raises(ask, "declined"))
    check("Claude: answer read from the message", ask("no-result-text") == "from the message")


def codex_only(ask):
    timings = {}
    seen = json.loads(ask(timings=timings))
    args = seen["args"]
    check("Codex: its mode for scripts, answers as JSON", args[0] == "exec" and "--json" in args, args)
    check("Codex: may only read, from the empty folder", after(args, "--sandbox") == "read-only"
          and seen["cd"] == [] and "--skip-git-repo-check" in args, args)
    check("Codex: no customizations, nothing kept, no web", all(o in args for o in (
        "--ephemeral", "--ignore-user-config", "--ignore-rules"))
        and after(args, "--web-search") == "disabled", args)
    check("Codex: never asked to skip its sandbox or approvals",
          not any("danger" in a or "bypass" in a or "approve" in a for a in args), args)
    check("Codex: both prompts on its input, system first", seen["given"].index("system text")
          < seen["given"].index("user text") and seen["given"].endswith("user text"), seen["given"])
    check("Codex: tokens counted", timings.get("prompt_n") == 1000 and timings.get("predicted_n") == 50, timings)
    seen = json.loads(ask(user="describe", images=[PNG, JPG], labels=["Picture 1", "Picture 2"]))
    args = seen["args"]
    names = [os.path.basename(args[i + 1]) for i, a in enumerate(args) if a == "--image"]
    check("Codex: pictures as files, in order", names == ["picture-1.png", "picture-2.jpeg"]
          and seen["files"]["pictures"] == [PNG[:4].hex(), JPG[:4].hex()], (names, seen["files"]))
    check("Codex: one picture to an option, after everything else", args[-4::2] == ["--image", "--image"], args)
    check("Codex: the labels are in the prompt", "in order: Picture 1, Picture 2." in seen["given"], seen["given"])
    check("Codex: the pictures are outside the folder it works in", seen["cwd"] == [], seen["cwd"])
    check("Codex: the answer, not what it said first", "Let me think" not in ask("talks-first"))


def grok_only(ask):
    timings = {}
    seen = json.loads(ask(timings=timings))
    args = seen["args"]
    check("Grok: one prompt from a file, plain text back", "--prompt-file" in args
          and after(args, "--output-format") == "plain" and seen["given"] == "", args)
    check("Grok: no tools, no web, from the empty folder", after(args, "--tools") == ""
          and "--disable-web-search" in args and "--no-subagents" in args and seen["cd"] == [], args)
    check("Grok: never told to approve tools", not any("approve" in a or "bypass" in a for a in args), args)
    prompt = seen["files"]["prompt"]
    check("Grok: both prompts in the file, system first", prompt.index("system text") < prompt.index("user text")
          and prompt.endswith("user text"), prompt)
    check("Grok: the file is outside the folder it works in", seen["cwd"] == [], seen["cwd"])
    check("Grok: no token counts, and none made up", timings == {}, timings)
    said = raises(ask, user="describe", images=[PNG])
    check("Grok: pictures are refused with a reason", "can't be handed pictures" in said
          and "another LLM" in said, said)


def old_prefs(cloud, llm):
    """Setups saved before there were Cloud services keep meaning what they
    meant."""
    cfg = llm.config({"own_server": True, "url": "claude-code://this-computer", "own_model": "sonnet"})
    check("saved Claude Code setup: still Claude's program", cloud.service(cfg["url"]).key == "claude"
          and llm.server_url(cfg) == "claude-code://this-computer" and cfg["model"] == "sonnet")
    cfg = llm.config({"own_server": True, "url": "https://api.anthropic.com", "own_model": "",
                      "api_key": "sk-ant-x"})
    check("saved Claude API key setup: still Anthropic's address, not a program",
          cloud.service(cfg["url"]) is None and llm.claude.is_claude(cfg["url"]) and cfg["api_key"] == "sk-ant-x")
    cfg = llm.config({"own_server": True, "url": "http://127.0.0.1:11434", "own_model": "qwen"})
    check("saved server of your own: untouched", cloud.service(cfg["url"]) is None
          and not llm.claude.is_claude(cfg["url"]) and llm.server_url(dict(cfg, own_unload=False)) == "http://127.0.0.1:11434")
    cfg = llm.config({"own_server": False, "url": "codex://this-computer", "model": "m.gguf"})
    check("llama-server setup: an address left behind is not used", cfg["own_server"] is False)


def main():
    cloud, llm = load()
    the_table(cloud)
    real_which = cloud.shutil.which
    with tempfile.TemporaryDirectory() as tmp:
        only = {"claude": claude_only, "codex": codex_only, "grok": grok_only}
        for svc in cloud.SERVICES:
            only[svc.key](one_service(cloud, llm, svc, tmp))
        cloud.shutil.which = real_which
        os.environ.pop("NEXUS_FAKE_CLOUD", None)
    old_prefs(cloud, llm)

    print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
