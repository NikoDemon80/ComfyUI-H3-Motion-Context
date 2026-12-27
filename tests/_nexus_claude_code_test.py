"""Claude Code as the enhancer's LLM (nexus_claude_code.py, and the way
nexus_llm.py hands requests to it), against a stand-in for the claude
program: the real one is never run and nothing is sent anywhere. No torch.

    python tests/_nexus_claude_code_test.py
"""

import json
import os
import stat
import sys
import tempfile
import types

_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []

# The stand-in: says what it was started with, the way Claude Code answers.
STAND_IN = r'''
import json, os, sys
args = sys.argv[1:]
mode = os.environ.get("NEXUS_FAKE_CLAUDE", "ok")
if mode == "old" and "--safe-mode" in args:
    sys.stderr.write("error: unknown option '--safe-mode'\n")
    sys.exit(1)
if mode == "odd" and "--verbose" in args:
    sys.stderr.write("error: unknown option '--verbose'\n")
    sys.exit(1)
if mode == "signed-out":
    sys.stderr.write("Not logged in. Please run /login\n")
    sys.exit(1)
if mode == "slow":
    import time
    time.sleep(30)
line = sys.stdin.readline()
system = open(args[args.index("--system-prompt-file") + 1], encoding="utf-8").read()
seen = {"args": args, "line": json.loads(line), "system": system,
        "cwd": os.listdir(os.getcwd()), "rest": sys.stdin.read()}
print("a line that is not JSON")
print(json.dumps({"type": "system", "subtype": "init", "tools": []}))
result = {"type": "result", "subtype": "success", "is_error": False, "stop_reason": "end_turn",
          "result": json.dumps(seen),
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
if mode == "empty":
    result["result"] = "   "
if mode == "fenced":
    result["result"] = "```\nfenced\n```"
if mode == "no-result-text":
    del result["result"]
    print(json.dumps({"type": "assistant", "message": {"content": [
        {"type": "thinking", "thinking": "hm"}, {"type": "text", "text": "from the message"}]}}))
print(json.dumps(result))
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
    return (importlib.import_module("h3mc.nexus_claude_code"),
            importlib.import_module("h3mc.nexus_llm"))


def stand_in(folder):
    """A program called claude in this folder. Its path."""
    script = os.path.join(folder, "stand_in.py")
    with open(script, "w", encoding="utf-8") as f:
        f.write(STAND_IN)
    if os.name == "nt":
        path = os.path.join(folder, "claude.cmd")
        with open(path, "w", encoding="utf-8") as f:
            f.write('@"%s" "%s" %%*\r\n' % (sys.executable, script))
        return path
    path = os.path.join(folder, "claude")
    with open(path, "w", encoding="utf-8") as f:
        f.write('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, script))
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
    return path


def main():
    cli, llm = load()
    url = cli.ADDRESS

    for a in (url, " Claude-Code://this-computer ", "claude-code:"):
        check("Claude Code's address: %r" % a, cli.is_cli(a))
    for a in ("", None, "https://api.anthropic.com", "http://127.0.0.1:8080", "claude", "code://x"):
        check("not Claude Code's: %r" % a, not cli.is_cli(a))

    with tempfile.TemporaryDirectory() as tmp:
        bin_dir = os.path.join(tmp, "bin")
        os.mkdir(bin_dir)
        exe = stand_in(bin_dir)
        real_which, real_places = cli.shutil.which, cli._places
        cli._places = lambda: []

        # not installed
        cli.shutil.which = lambda name: None
        check("not installed says so", "was not found" in raises(llm.chat, url, "s", "u"))
        # found where an installer put it, with a short PATH
        cli._places = lambda: [exe]
        check("found off the PATH", cli.find() == exe)
        cli._places = lambda: []
        # never one in a folder files can be uploaded into, or by another name
        cli.shutil.which = lambda name: exe
        check("found on the PATH", cli.find() == exe)
        check("not run from an upload folder", cli.find([tmp]) is None and cli.find([bin_dir]) is None)
        other = os.path.join(bin_dir, "claude-helper" + os.path.splitext(exe)[1])
        with open(other, "w") as f:
            f.write("")
        cli.shutil.which = lambda name: other
        check("only a program called claude", cli.find() is None)
        cli.shutil.which = lambda name: "//server/share/claude"
        check("not from a network folder", cli.find() is None)
        cli.shutil.which = lambda name: exe

        def ask(mode="ok", **kw):
            os.environ["NEXUS_FAKE_CLAUDE"] = mode
            return llm.chat(url, kw.pop("system", "system text"), kw.pop("user", "user text"), **kw)

        # a plain request
        timings = {}
        seen = json.loads(ask(timings=timings))
        args = seen["args"]
        check("print mode, JSON in and out", args[0] == "-p"
              and args[args.index("--input-format") + 1] == "stream-json"
              and args[args.index("--output-format") + 1] == "stream-json", args)
        check("no tools", args[args.index("--tools") + 1] == "", args)
        check("no customizations, nothing kept", all(o in args for o in (
            "--safe-mode", "--strict-mcp-config", "--no-session-persistence",
            "--disable-slash-commands")), args)
        check("Nexus's system prompt", seen["system"] == "system text")
        check("medium effort, Claude Code's own model", args[args.index("--effort") + 1] == "medium"
              and "--model" not in args, args)
        check("run from an empty folder", seen["cwd"] == [], seen["cwd"])
        check("one message, then the end", seen["line"] == {"type": "user", "message": {
            "role": "user", "content": [{"type": "text", "text": "user text"}]}} and seen["rest"] == "",
            seen["line"])
        check("tokens counted", timings.get("prompt_n") == 1000 and timings.get("predicted_n") == 50
              and timings.get("predicted_per_second", 0) > 0, timings)
        check("nothing left behind", not [n for n in os.listdir(tempfile.gettempdir())
                                          if n.startswith("nexus-claude-")])

        # a named model, thinking on, and text a command line could misread
        seen = json.loads(ask(model="opus", thinking=True, system='say "hi" & more\n%PATH% $HOME',
                              user="line one\nline two \u00e9\u4e2d"))
        args = seen["args"]
        check("named model, high effort", args[args.index("--model") + 1] == "opus"
              and args[args.index("--effort") + 1] == "high", args)
        check("the prompts arrive as written", seen["system"] == 'say "hi" & more\n%PATH% $HOME'
              and seen["line"]["message"]["content"][0]["text"] == "line one\nline two \u00e9\u4e2d")
        for bad in ("opus & calc", "--help", "a b", 'x"y', "x" * 101):
            n = raises(ask, model=bad)
            check("model name refused: %r" % bad[:12], "can't be used" in n, n)
        check("full model names pass", json.loads(ask(model="claude-opus-5-6[1m]"))["args"][-1]
              == "claude-opus-5-6[1m]")

        # pictures: each after its label, or after the text
        png, jpg = b"\x89PNG\r\n\x1a\nxx", b"\xff\xd8\xff\xe0xx"
        parts = json.loads(ask(user="describe", images=[png, jpg],
                               labels=["Picture 1", "Picture 2"]))["line"]["message"]["content"]
        check("labelled pictures in order", [p["type"] for p in parts] == ["text", "image", "text", "image", "text"]
              and parts[0]["text"] == "Picture 1:" and parts[1]["source"]["media_type"] == "image/png"
              and parts[3]["source"]["media_type"] == "image/jpeg" and parts[4]["text"] == "describe", parts)
        parts = json.loads(ask(user="describe", images=[png]))["line"]["message"]["content"]
        check("an unlabelled picture follows the text", [p["type"] for p in parts] == ["text", "image"]
              and parts[1]["source"]["type"] == "base64", parts)

        # an older Claude Code: asked again without the option it does not know
        args = json.loads(ask("old"))["args"]
        check("an unknown option is left out", "--safe-mode" not in args and "--tools" in args, args)
        n = raises(ask, "odd")
        check("but not one Nexus needs", "stopped without an answer" in n and "--verbose" in n, n)

        # what can go wrong
        n = raises(ask, "signed-out")
        check("not signed in", "not signed in" in n and "/login" in n, n)
        n = raises(ask, "expired")
        check("sign-in ran out", "not signed in" in n and "expired" in n, n)
        n = raises(ask, "error")
        check("its error is passed on", "answered with an error" in n and "529" in n, n)
        check("cut off is CutOff", raises(ask, "cut").startswith("CutOff"))
        check("declined", "declined" in raises(ask, "declined"))
        check("empty answer", "empty" in raises(ask, "empty"))
        check("code fence removed", ask("fenced") == "fenced")
        check("answer read from the message", ask("no-result-text") == "from the message")
        n = raises(ask, "slow", timeout=1.5)
        check("too slow", "did not answer within 1 seconds" in n, n)

        # the setup: a server of your own at Claude Code's address
        cfg = llm.config({"own_server": True, "url": url, "own_model": "sonnet", "api_key": "",
                          "max_tokens": 9000})
        check("address accepted", llm.server_url(cfg) == url)
        check("model carried", cfg["model"] == "sonnet")
        asked = []
        real = llm._get
        llm._get = lambda *a, **k: asked.append(a) or (200, b"{}")
        try:
            check("Claude Code is never asked for Basalt's health", llm.basalt(cfg) is None
                  and not llm.needs_room(cfg) and not llm.free_own_server(cfg) and not asked, asked)
        finally:
            llm._get = real
        check("still not a web address", "can't be used" in raises(llm.server_address, url))

        cli.shutil.which, cli._places = real_which, real_places
        os.environ.pop("NEXUS_FAKE_CLAUDE", None)

    print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
