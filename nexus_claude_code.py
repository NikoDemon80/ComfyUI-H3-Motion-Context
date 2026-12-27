"""Claude Code as the LLM behind the enhancer, the captions and Story.

The second way to ask Claude (nexus_claude.py is the first, with an API
key): Nexus runs the `claude` program that is installed on the computer
ComfyUI runs on, once per request, in its print mode (`claude -p`), and
reads the answer. The request is made with that program's own sign-in, so
Nexus is given no key and keeps none.

Under Enhancer this is Claude, With Claude Code. It is saved as a server of
your own whose address is ADDRESS, which is not a web address: nothing is
ever sent to it, it only says which way to ask.

How the program is run:
  - with no tools at all, so the answer is text and nothing on the computer
    is read, written or run for it;
  - with the system prompt Nexus wrote in place of Claude Code's own;
  - without Claude Code's customizations (CLAUDE.md, hooks, plugins, MCP
    servers, skills), which are for coding and would get into the prompts;
  - from an empty folder made for the one request, and without keeping the
    conversation.

Only a program called claude is run, found on the PATH or in the places its
installers put it, and never one in a folder files can be uploaded into.

What differs from a local model is what differs for Claude with a key: it
always thinks (the Thinking switch sets how hard), and temperature, the
other sampling settings, the seed and the longest answer are not used.

Standard library only.
"""

import base64
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time

from .safe_paths import is_network

log = logging.getLogger("h3_motion_context")

ADDRESS = "claude-code://this-computer"
SCHEME = "claude-code:"
EFFORT = {False: "medium", True: "high"}
# an alias (opus, sonnet) or a full model name, and nothing a command line
# could read as something else
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,99}")
# options an older Claude Code may not know: left out, one at a time, when
# it says so
_OPTIONAL = ("--safe-mode", "--no-session-persistence", "--disable-slash-commands",
             "--effort")
_UNKNOWN = re.compile(r"unknown option '?(--[A-Za-z-]+)")
_SIGN_IN = re.compile(r"/login|log(ged)? in|sign(ed)? in|authenticat|api key|oauth|credential", re.I)

NOT_FOUND = ("Claude Code was not found on the computer ComfyUI runs on. Install it "
             "there, run claude once to sign in, and restart ComfyUI if it still "
             "isn't found.")


def is_cli(url):
    """Whether a server address means: ask Claude Code on this computer."""
    return str(url or "").strip().lower().startswith(SCHEME)


def _places():
    """Where Claude Code's installers put the program, for a ComfyUI started
    with a shorter PATH than a terminal has."""
    home = os.path.expanduser("~")
    if os.name == "nt":
        out = [os.path.join(home, ".local", "bin", "claude.exe")]
        if os.environ.get("APPDATA"):
            out.append(os.path.join(os.environ["APPDATA"], "npm", "claude.cmd"))
        return out
    return [os.path.join(home, ".local", "bin", "claude"),
            os.path.join(home, ".claude", "local", "claude"),
            "/usr/local/bin/claude", "/opt/homebrew/bin/claude",
            os.path.join(home, ".npm-global", "bin", "claude")]


def _allowed(path, off_limits):
    """Whether this file may be run: a program called claude, not on a
    network folder and not in a folder files can be uploaded into."""
    if not path or is_network(path):
        return False
    if os.path.splitext(os.path.basename(path))[0].lower() != "claude":
        return False
    if not os.path.isfile(path):
        return False
    real = os.path.realpath(path)
    for d in off_limits or ():
        d = os.path.realpath(d)
        if real == d or real.startswith(d + os.sep):
            return False
    return True


def find(off_limits=()):
    """The claude program, or None. off_limits: folders a program is never
    run from (ComfyUI's input, output, temp and user folders)."""
    for path in [shutil.which("claude")] + _places():
        if _allowed(path, off_limits):
            return path
    return None


def image_block(data):
    """One picture as Claude takes it. JPEG and PNG are what Nexus sends."""
    kind = "image/jpeg" if bytes(data[:2]) == b"\xff\xd8" else "image/png"
    return {"type": "image", "source": {
        "type": "base64", "media_type": kind,
        "data": base64.standard_b64encode(bytes(data)).decode("ascii")}}


def message(user, images=(), labels=None):
    """The one line Claude Code reads: the user message, with each picture
    after its label when there are labels, else the text and then the
    pictures (as nexus_llm sends them)."""
    if images and labels:
        parts = []
        for lab, b in zip(labels, images):
            parts += [{"type": "text", "text": lab + ":"}, image_block(b)]
        parts.append({"type": "text", "text": user})
    else:
        parts = [{"type": "text", "text": user}] + [image_block(b) for b in images]
    return json.dumps({"type": "user", "message": {"role": "user", "content": parts}})


def command(exe, system_file, model="", thinking=False):
    """The command line, as groups of an option and its value."""
    groups = [
        [exe, "-p"],
        # a message with pictures goes in as JSON, and the answer comes back
        # with its token counts
        ["--input-format", "stream-json"],
        ["--output-format", "stream-json"],
        ["--verbose"],
        ["--system-prompt-file", system_file],
        ["--tools", ""],
        ["--strict-mcp-config"],
        ["--safe-mode"],
        ["--no-session-persistence"],
        ["--disable-slash-commands"],
        ["--effort", EFFORT[bool(thinking)]],
    ]
    if model:
        groups.append(["--model", model])
    return groups


def _stop(proc):
    """End the program and whatever it started (an npm install is a script
    that starts node). Never raises."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           capture_output=True, timeout=10, stdin=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
        proc.communicate(timeout=5)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass


def _run(argv, line, cwd, timeout):
    """Run it once. (exit code, what it wrote, what it complained of)."""
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kw["start_new_session"] = True      # so _stop reaches what it started
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, cwd=cwd, **kw)
    try:
        out, err = proc.communicate(line.encode("utf-8") + b"\n", timeout=timeout)
    except subprocess.TimeoutExpired:
        _stop(proc)
        raise RuntimeError("Claude Code did not answer within %d seconds."
                           % int(timeout)) from None
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def _events(text):
    """What Claude Code wrote, one JSON object a line; other lines are skipped."""
    out = []
    for row in text.splitlines():
        row = row.strip()
        if not row.startswith("{"):
            continue
        try:
            ev = json.loads(row)
        except ValueError:
            continue
        if isinstance(ev, dict):
            out.append(ev)
    return out


def _short(text, n=400):
    return " ".join(str(text or "").split())[:n]


def chat(system, user, images=(), labels=None, model="", timeout=600.0,
         thinking=False, timings=None, cut_off=RuntimeError, off_limits=()):
    """One request to Claude Code. Returns the reply text, uncleaned.
    cut_off: the error to raise when the answer ran into its length limit.
    timings: a dict filled with the tokens read and written, in
    llama-server's own words, for the log. off_limits: see find."""
    model = (model or "").strip()
    if model and not _MODEL.fullmatch(model):
        raise RuntimeError("That model name can't be used with Claude Code. Type a "
                           "short name like opus or sonnet, or a full one like "
                           "claude-opus-5-6.")
    exe = find(off_limits)
    if not exe:
        raise RuntimeError(NOT_FOUND)
    line = message(user, images, labels)
    t0 = time.time()
    # a folder of its own: the system prompt, and an empty folder to work in
    with tempfile.TemporaryDirectory(prefix="nexus-claude-") as tmp:
        system_file = os.path.join(tmp, "system.txt")
        with open(system_file, "w", encoding="utf-8") as f:
            f.write(system)
        cwd = os.path.join(tmp, "empty")
        os.mkdir(cwd)
        groups = command(exe, system_file, model, thinking)
        while True:
            argv = [a for g in groups for a in g]
            try:
                code, out, err = _run(argv, line, cwd, float(timeout))
            except OSError as e:
                raise RuntimeError("Claude Code could not be started (%s)." % e) from None
            events = _events(out)
            unknown = _UNKNOWN.search(err) if not events else None
            if unknown and unknown.group(1) in _OPTIONAL:
                # an older Claude Code: asked again without that option
                log.info("[Nexus] This Claude Code does not know %s; asking without. "
                         "Updating Claude Code adds it.", unknown.group(1))
                groups = [g for g in groups if g[0] != unknown.group(1)]
                continue
            break
    seconds = max(time.time() - t0, 1e-3)
    result = next((ev for ev in reversed(events) if ev.get("type") == "result"), None)
    if result is None:
        said = _short(err) or _short(out) or "it said nothing"
        if _SIGN_IN.search(said):
            raise RuntimeError("Claude Code is not signed in on the computer ComfyUI "
                               "runs on. Run claude there, sign in, and try again. "
                               "(It said: %s)" % said)
        raise RuntimeError("Claude Code stopped without an answer (exit %s): %s"
                           % (code, said))
    usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
    if timings is not None and usage:
        read = sum(int(usage.get(k) or 0) for k in (
            "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        wrote = int(usage.get("output_tokens") or 0)
        timings.update(prompt_n=read, predicted_n=wrote,
                       predicted_per_second=wrote / seconds)
    text = result.get("result")
    if not isinstance(text, str):
        # a Claude Code that does not repeat the answer in its last line
        text = "".join(
            b.get("text", "") for ev in events if ev.get("type") == "assistant"
            for b in (ev.get("message") or {}).get("content") or ()
            if isinstance(b, dict) and b.get("type") == "text")
    if result.get("is_error"):
        said = _short(text) or _short(result.get("subtype")) or "no reason given"
        if _SIGN_IN.search(said) or result.get("api_error_status") in (401, 403):
            raise RuntimeError("Claude Code is not signed in on the computer ComfyUI "
                               "runs on. Run claude there, sign in, and try again. "
                               "(It said: %s)" % said)
        raise RuntimeError("Claude Code answered with an error: %s" % said)
    if result.get("stop_reason") == "refusal":
        raise RuntimeError("Claude declined to write this. Change the prompt, "
                           "or use another LLM for it.")
    if result.get("stop_reason") == "max_tokens":
        raise cut_off("Claude's answer was cut off at the length Claude Code allows.")
    return text
