"""Cloud services as the LLM behind the enhancer, the captions and Story:
Claude, Codex and Grok, each through its own program.

Nexus runs the program a service gives out for the terminal (Claude Code,
Codex CLI, Grok Build), which is installed on the computer ComfyUI runs on,
once per request, in its mode for scripts, and reads the answer. The request
is made with that program's own sign-in, so Nexus is given no key and keeps
none.

Under Enhancer these are Cloud services. Each is saved as a server of your
own whose address is the service's address below, which is not a web
address: nothing is ever sent to it, it only says which program to ask.

The services are the entries of SERVICES, and all three are run by the same
code. One says what its program is called, where its installers put it, how
its command line is written, what it is handed and how its answer is read.
A fourth service is one more entry.

How every program is run:
  - once, with the prompts in files or on its input, never on the command
    line;
  - from an empty folder made for the one request in the computer's
    folder for temporary files, which is deleted after. Not in ComfyUI's
    own folders: these programs read the instructions for coding they find
    in the folders above the one they are run from;
  - without tools where the program can be told so, else only allowed to
    read, so the answer is text and nothing on the computer is changed for
    it;
  - without your own setup for the program where it can be told so (rules,
    hooks, plugins, MCP servers), which is for coding and would get into
    the prompts;
  - for no longer than the time a request is given, after which it and
    whatever it started are ended.

Only a program by the service's own name is run (claude, codex, grok), found
on the PATH or in the places its installers put it, and never one in a
folder files can be uploaded into.

What differs from a local model: the service decides how it thinks (the
Thinking switch sets how hard), and temperature, the other sampling
settings, the seed and the longest answer are not used.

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

from . import work_dirs
from .safe_paths import is_network

log = logging.getLogger("h3_motion_context")

EFFORT = {False: "medium", True: "high"}
# a short or a full model name, and nothing a command line could read as
# something else
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,99}")
# how a program says it was given an option it does not know
_UNKNOWN = re.compile(r"(?:unknown option|unexpected argument) '?(--[A-Za-z-]+)")
_SIGN_IN = re.compile(r"/login|log(ged)? in|sign(ed)? in|authenticat|api key|oauth|credential", re.I)
# said ahead of the prompts to a program that has no place for a system
# prompt of Nexus's own
_LEAD = ("Write the text the instructions below ask for, and nothing else. "
         "Do not run commands, read files or use any other tool.")


def image_kind(data):
    """jpeg or png: what Nexus sends."""
    return "jpeg" if bytes(data[:2]) == b"\xff\xd8" else "png"


def one_prompt(system, user, labels=None):
    """The system prompt and the request as one text, for a program that
    takes one. labels: what the attached pictures are, in order."""
    parts = [_LEAD, system.strip()]
    if labels:
        parts.append("The attached pictures are, in order: %s." % ", ".join(labels))
    return "\n\n".join(parts + [user])


def events(text):
    """What a program wrote, one JSON object a line; other lines are skipped."""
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


class Service:
    """One cloud service and the program that asks it.

    key: what the panel calls it in its own code. name: the service.
    program: the program, as its maker calls it. exe: the file's name.
    address: what is saved as the server address. sign_in: what to type
    there to sign in. optional: options an older program may not know,
    left out one at a time when it says so. pictures: whether it can be
    handed pictures."""
    key = name = program = exe = address = sign_in = ""
    optional = ()
    pictures = True

    def places(self, home, windows):
        """Where the installers put the program, for a ComfyUI started with
        a shorter PATH than a terminal has."""
        return []

    def prepare(self, exe, tmp, cwd, system, user, images, labels, model, thinking):
        """(the command line as groups of an option and its value, what the
        program reads on its input). tmp: a folder for the files it is
        pointed at. cwd: the empty folder it runs in."""
        raise NotImplementedError

    def read(self, code, out, err):
        """The answer, from what the program wrote. A dict: "text" (None
        without an answer), "error" (what the service said went wrong),
        "signed_out", "stop" ("declined" or "cut"), "read" and "wrote"
        (tokens)."""
        raise NotImplementedError


class Claude(Service):
    key, name, program, exe = "claude", "Claude", "Claude Code", "claude"
    address, sign_in = "claude-code://this-computer", "claude"
    optional = ("--safe-mode", "--no-session-persistence", "--disable-slash-commands",
                "--effort")

    def places(self, home, windows):
        if windows:
            return [os.path.join(home, ".local", "bin", "claude.exe"), _npm("claude.cmd")]
        return [os.path.join(home, ".local", "bin", "claude"),
                os.path.join(home, ".claude", "local", "claude"),
                "/usr/local/bin/claude", "/opt/homebrew/bin/claude",
                os.path.join(home, ".npm-global", "bin", "claude")]

    @staticmethod
    def image_block(data):
        return {"type": "image", "source": {
            "type": "base64", "media_type": "image/" + image_kind(data),
            "data": base64.standard_b64encode(bytes(data)).decode("ascii")}}

    def message(self, user, images=(), labels=None):
        """The one line Claude Code reads: the user message, with each
        picture after its label when there are labels, else the text and
        then the pictures (as nexus_llm sends them)."""
        if images and labels:
            parts = []
            for lab, b in zip(labels, images):
                parts += [{"type": "text", "text": lab + ":"}, self.image_block(b)]
            parts.append({"type": "text", "text": user})
        else:
            parts = [{"type": "text", "text": user}] + [self.image_block(b) for b in images]
        return json.dumps({"type": "user", "message": {"role": "user", "content": parts}})

    def prepare(self, exe, tmp, cwd, system, user, images, labels, model, thinking):
        system_file = _write(tmp, "system.txt", system)
        groups = [
            [exe, "-p"],
            # a message with pictures goes in as JSON, and the answer comes
            # back with its token counts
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
        return groups, self.message(user, images, labels) + "\n"

    def read(self, code, out, err):
        evs = events(out)
        result = next((ev for ev in reversed(evs) if ev.get("type") == "result"), None)
        if result is None:
            return {"text": None}
        usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
        text = result.get("result")
        if not isinstance(text, str):
            # a Claude Code that does not repeat the answer in its last line
            text = "".join(
                b.get("text", "") for ev in evs if ev.get("type") == "assistant"
                for b in (ev.get("message") or {}).get("content") or ()
                if isinstance(b, dict) and b.get("type") == "text")
        told = {"text": text,
                "read": sum(int(usage.get(k) or 0) for k in (
                    "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")),
                "wrote": int(usage.get("output_tokens") or 0),
                "stop": {"refusal": "declined", "max_tokens": "cut"}.get(result.get("stop_reason"))}
        if result.get("is_error"):
            told["error"] = text or str(result.get("subtype") or "")
            told["signed_out"] = result.get("api_error_status") in (401, 403)
        return told


class Codex(Service):
    key, name, program, exe = "codex", "Codex", "Codex CLI", "codex"
    address, sign_in = "codex://this-computer", "codex login"
    optional = ("--ephemeral", "--ignore-user-config", "--ignore-rules", "--web-search",
                "--effort")

    def places(self, home, windows):
        if windows:
            return [_npm("codex.cmd"), os.path.join(home, ".local", "bin", "codex.exe")]
        return [os.path.join(home, ".local", "bin", "codex"),
                "/usr/local/bin/codex", "/opt/homebrew/bin/codex",
                os.path.join(home, ".npm-global", "bin", "codex")]

    def prepare(self, exe, tmp, cwd, system, user, images, labels, model, thinking):
        groups = [
            [exe, "exec"],
            # Codex has no switch for no tools: it may only read, from the
            # empty folder, and asks nobody for more
            ["--sandbox", "read-only"],
            ["--cd", cwd],
            ["--skip-git-repo-check"],
            ["--json"],
            ["--color", "never"],
            ["--ephemeral"],
            ["--ignore-user-config"],
            ["--ignore-rules"],
            ["--web-search", "disabled"],
            ["--effort", EFFORT[bool(thinking)]],
        ]
        if model:
            groups.append(["--model", model])
        # last, one picture to an option: an option that took several would
        # take what follows it too
        for i, b in enumerate(images):
            groups.append(["--image", _write(tmp, "picture-%d.%s" % (i + 1, image_kind(b)), b)])
        # no prompt on the command line: Codex then reads it from its input
        return groups, one_prompt(system, user, labels if images else None)

    def read(self, code, out, err):
        evs = events(out)
        said = [ev["item"] for ev in evs
                if ev.get("type") == "item.completed" and isinstance(ev.get("item"), dict)
                and ev["item"].get("type") == "agent_message"
                and isinstance(ev["item"].get("text"), str)]
        # what it says while it works comes first; the answer is marked, or last
        final = [it for it in said if it.get("phase") == "final_answer"] or said[-1:]
        done = next((ev for ev in reversed(evs) if ev.get("type") == "turn.completed"), None)
        if done is None:
            failed = next((ev for ev in reversed(evs)
                           if ev.get("type") in ("turn.failed", "error")), None)
            if failed is None:
                return {"text": None}
            why = failed.get("error") if isinstance(failed.get("error"), dict) else failed
            return {"text": "", "error": str(why.get("message") or "")}
        usage = done.get("usage") if isinstance(done.get("usage"), dict) else {}
        return {"text": "\n\n".join(it["text"] for it in final),
                "read": int(usage.get("input_tokens") or 0),
                "wrote": int(usage.get("output_tokens") or 0)}


class Grok(Service):
    key, name, program, exe = "grok", "Grok", "Grok Build", "grok"
    address, sign_in = "grok://this-computer", "grok login"
    optional = ("--disable-web-search", "--no-subagents", "--verbatim", "--reasoning-effort")
    # its script mode takes a picture only on the command line, which is
    # too short for one
    pictures = False

    def places(self, home, windows):
        if windows:
            return [os.path.join(home, ".grok", "bin", "grok.exe"),
                    os.path.join(home, ".local", "bin", "grok.exe")]
        return [os.path.join(home, ".grok", "bin", "grok"),
                os.path.join(home, ".local", "bin", "grok"),
                "/usr/local/bin/grok", "/opt/homebrew/bin/grok"]

    def prepare(self, exe, tmp, cwd, system, user, images, labels, model, thinking):
        groups = [
            [exe],
            ["--prompt-file", _write(tmp, "prompt.txt", one_prompt(system, user))],
            ["--output-format", "plain"],
            ["--cwd", cwd],
            ["--tools", ""],
            ["--disable-web-search"],
            ["--no-subagents"],
            ["--verbatim"],
            ["--reasoning-effort", EFFORT[bool(thinking)]],
        ]
        if model:
            groups.append(["--model", model])
        return groups, ""

    def read(self, code, out, err):
        # plain text has no place for an error: a run that failed has said
        # why where complaints go, and is reported with its exit code
        return {"text": out.replace("\r\n", "\n") if code == 0 else None}


SERVICES = (Claude(), Codex(), Grok())


def service(url):
    """The cloud service a server address means, or None: the address says
    which program on this computer to ask."""
    text = str(url or "").strip().lower()
    for s in SERVICES:
        # with its //: a server of your own can be a computer called grok
        if text.startswith(s.address.split("//")[0] + "//"):
            return s
    return None


def _npm(name):
    """Where npm puts a program on Windows."""
    return os.path.join(os.environ.get("APPDATA") or "", "npm", name)


def _write(folder, name, what):
    """A file for the program to be pointed at. Its path."""
    path = os.path.join(folder, name)
    if isinstance(what, str):
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(what)
    else:
        with open(path, "wb") as f:
            f.write(bytes(what))
    return path


def _allowed(path, name, off_limits):
    """Whether this file may be run: a program by that name, not on a
    network folder and not in a folder files can be uploaded into."""
    if not path or is_network(path):
        return False
    if os.path.splitext(os.path.basename(path))[0].lower() != name:
        return False
    if not os.path.isfile(path):
        return False
    real = os.path.realpath(path)
    for d in off_limits or ():
        d = os.path.realpath(d)
        if real == d or real.startswith(d + os.sep):
            return False
    return True


def find(svc, off_limits=()):
    """The service's program, or None. off_limits: folders a program is
    never run from (ComfyUI's input, output, temp and user folders)."""
    places = svc.places(os.path.expanduser("~"), os.name == "nt")
    for path in [shutil.which(svc.exe)] + places:
        if _allowed(path, svc.exe, off_limits):
            return path
    return None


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


def _run(argv, given, cwd, timeout):
    """Run it once, as a list of arguments and never through a shell.
    (exit code, what it wrote, what it complained of), or None when it took
    too long."""
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kw["start_new_session"] = True      # so _stop reaches what it started
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, cwd=cwd, **kw)
    try:
        out, err = proc.communicate(given.encode("utf-8"), timeout=timeout)
    except subprocess.TimeoutExpired:
        _stop(proc)
        return None
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def _short(text, n=400):
    return " ".join(str(text or "").split())[:n]


def chat(svc, system, user, images=(), labels=None, model="", timeout=600.0,
         thinking=False, timings=None, cut_off=RuntimeError, off_limits=()):
    """One request to a cloud service through its program. Returns the
    reply text, uncleaned. cut_off: the error to raise when the answer ran
    into its length limit. timings: a dict filled with the tokens read and
    written, in llama-server's own words, for the log. off_limits: see
    find."""
    model = (model or "").strip()
    if model and not _MODEL.fullmatch(model):
        raise RuntimeError("That model name can't be used with %s. Type it the way "
                           "%s itself takes a model name, or leave it empty."
                           % (svc.program, svc.exe))
    if images and not svc.pictures:
        raise RuntimeError("%s can't be handed pictures by Nexus. For Describe and "
                           "for requests with pictures, pick another LLM under "
                           "Enhancer." % svc.program)
    exe = find(svc, off_limits)
    if not exe:
        raise RuntimeError("%s was not found on the computer ComfyUI runs on. Install "
                           "it there, run %s once to sign in, and restart ComfyUI if "
                           "it still isn't found." % (svc.program, svc.sign_in))
    signed_out = ("%s is not signed in on the computer ComfyUI runs on. Run %s there, "
                  "sign in, and try again. (It said: %%s)" % (svc.program, svc.sign_in))
    t0 = time.time()
    # a folder of its own: the files it is pointed at, and an empty folder
    # to work in
    with work_dirs.folder(tempfile.gettempdir(), "nexus-%s-" % svc.key) as tmp:
        if os.name != "nt":
            os.chmod(tmp, 0o700)    # the prompts are in it: for this user only
        cwd = os.path.join(tmp, "empty")
        os.mkdir(cwd)
        groups, given = svc.prepare(exe, tmp, cwd, system, user, list(images), labels,
                                    model, thinking)
        while True:
            try:
                ran = _run([a for g in groups for a in g], given, cwd, float(timeout))
            except OSError as e:
                raise RuntimeError("%s could not be started (%s)." % (svc.program, e)) from None
            if ran is None:
                raise RuntimeError("%s did not answer within %d seconds."
                                   % (svc.program, int(timeout)))
            code, out, err = ran
            unknown = _UNKNOWN.search(err) if code else None
            if unknown and unknown.group(1) in svc.optional \
                    and any(g[0] == unknown.group(1) for g in groups):
                # an older program: asked again without that option
                log.info("[Nexus] This %s does not know %s; asking without. Updating "
                         "it adds it.", svc.program, unknown.group(1))
                groups = [g for g in groups if g[0] != unknown.group(1)]
                continue
            break
    seconds = max(time.time() - t0, 1e-3)
    told = svc.read(code, out, err)
    if told.get("text") is None:
        said = _short(err) or _short(out) or "it said nothing"
        if _SIGN_IN.search(said):
            raise RuntimeError(signed_out % said)
        raise RuntimeError("%s stopped without an answer (exit %s): %s"
                           % (svc.program, code, said))
    if timings is not None and (told.get("read") or told.get("wrote")):
        wrote = told.get("wrote") or 0
        timings.update(prompt_n=told.get("read") or 0, predicted_n=wrote,
                       predicted_per_second=wrote / seconds)
    if "error" in told:
        said = _short(told["error"]) or "no reason given"
        if told.get("signed_out") or _SIGN_IN.search(said):
            raise RuntimeError(signed_out % said)
        raise RuntimeError("%s answered with an error: %s" % (svc.program, said))
    if told.get("stop") == "declined":
        raise RuntimeError("%s declined to write this. Change the prompt, "
                           "or use another LLM for it." % svc.name)
    if told.get("stop") == "cut":
        raise cut_off("%s's answer was cut off at the length %s allows."
                      % (svc.name, svc.program))
    return told["text"]
