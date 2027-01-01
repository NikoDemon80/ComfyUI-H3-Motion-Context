"""The local LLM behind the prompt enhancer and the reference captions.

Nexus runs llama.cpp's own server program (llama-server) for you: it starts
it when you press Enhance or Describe, keeps it loaded while you keep
writing, and stops it before a render so the LLM never holds memory the
video model needs. Stopping the program gives back all of its memory,
which unloading a model from inside ComfyUI's own Python does not always
manage.

Vision needs two files: the model and its "mmproj" (the vision projector).
A fine-tune without its own mmproj can usually borrow its base model's.

You can also point Nexus at a server you run yourself (llama-server,
LM Studio, koboldcpp, anything that speaks the OpenAI chat API). Nexus
cannot stop that one, so it keeps its memory during renders. The exception
is a server with a command for it, Basalt or one that says so (unloads()):
Nexus tells it to unload its model before a render, and it loads it again
with the next request.

Or at an online service: OpenRouter, ChatGPT, Gemini, Claude or another
(nexus_online.py). To the rest of Nexus that is one more server it doesn't
run, whose requests are written by that file.

The LLM setup (which program, which server, which models) is kept in this
computer's Nexus prefs, never in a workflow: opening someone else's
workflow can never make Nexus run a program or call an address. The only
program Nexus runs is one called llama-server, and never one sitting in a
folder that files can be uploaded into.

Standard library only: no torch, no extra packages.
"""

import base64
import collections
import http.client
import ipaddress
import json
import logging
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import nexus_local as local
from . import nexus_online as online
from .safe_paths import is_network, tidy

log = logging.getLogger("h3_motion_context")

SERVER_NAMES = ("llama-server.exe", "llama-server")
START_TIMEOUT = 300.0      # seconds a big model may take to load
CHAT_TIMEOUT = 600.0
MAX_TOKENS = 3072
TEMPERATURE = 0.7
THINK_TOKENS = 12288       # more room when thinking counts toward the answer
THINK_CONTEXT = 24576      # and the context size that room needs
THINK_TIMEOUT = 1800.0
ANSWER_MIN, ANSWER_MAX = 256, 131072
SEARCH_DEPTH = 3           # folders below models/LLM searched for the program
CTX_DEFAULT, CTX_MIN, CTX_MAX = 8192, 2048, 131072

_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

def llm_dirs():
    """ComfyUI's LLM model folders (models/LLM, plus any extra paths)."""
    try:
        import folder_paths
    except ImportError:
        return []
    dirs = []
    try:
        dirs = list(folder_paths.get_folder_paths("LLM"))
    except Exception:
        dirs = []
    if not dirs:
        dirs = [os.path.join(folder_paths.models_dir, "LLM")]
    return [d for d in dirs if d]


def is_mmproj(name):
    return "mmproj" in os.path.basename(name).lower()


def list_gguf(dirs=None):
    """{"models": [...], "mmproj": [...]} as paths relative to their folder,
    with forward slashes. Split GGUF parts after the first are skipped."""
    models, projs, seen = [], [], set()
    for d in (llm_dirs() if dirs is None else dirs):
        if not os.path.isdir(d):
            continue
        for base, _sub, files in os.walk(d):
            for f in files:
                if not f.lower().endswith(".gguf"):
                    continue
                part = re.search(r"-(\d{5})-of-\d{5}\.gguf$", f, re.I)
                if part and part.group(1) != "00001":
                    continue
                rel = os.path.relpath(os.path.join(base, f), d).replace("\\", "/")
                if rel in seen:
                    continue
                seen.add(rel)
                (projs if is_mmproj(f) else models).append(rel)
    return {"models": sorted(models, key=str.lower),
            "mmproj": sorted(projs, key=str.lower)}


def resolve(rel, dirs=None):
    """A name from the panel as a real file inside an LLM folder, or None.
    Anything leading outside those folders is refused."""
    rel = (rel or "").strip().replace("\\", "/").lstrip("/")
    if not rel:
        return None
    for d in (llm_dirs() if dirs is None else dirs):
        root = os.path.realpath(d)
        p = os.path.realpath(os.path.join(root, rel))
        if p != root and p.startswith(root + os.sep) and os.path.isfile(p):
            return p
    return None


def _network(path):
    """A Windows network path. Checked before anything touches the disk:
    even looking at one makes Windows contact that server."""
    return is_network(path)


def _upload_dirs():
    """ComfyUI's input, output, temp and user folders: anyone who can reach
    the server can put files there."""
    try:
        import folder_paths
    except ImportError:
        return []
    out = []
    for name in ("get_input_directory", "get_output_directory",
                 "get_temp_directory", "get_user_directory"):
        fn = getattr(folder_paths, name, None)
        if not callable(fn):
            continue
        try:
            d = fn()
        except Exception:
            d = None
        if d:
            out.append(os.path.realpath(d))
    return out


def server_problem(path):
    """Why this file may not be run as llama-server, or None when it may."""
    path = (path or "").strip().strip('"')
    if _network(path):
        return "Nexus does not run programs from a network folder."
    if os.path.basename(path).lower() not in SERVER_NAMES:
        return ("Nexus only runs a program called llama-server "
                "(llama-server.exe on Windows).")
    real = os.path.realpath(path)
    for d in _upload_dirs():
        if real == d or real.startswith(d + os.sep):
            return ("Nexus does not run programs from ComfyUI's input, "
                    "output, temp or user folders.")
    return None


def _usable(path):
    return os.path.isfile(path) and server_problem(path) is None


def find_server(custom="", dirs=None):
    """Where llama-server is: the path set under Enhancer, then the PATH,
    then the LLM folders (a few levels down, so an unzipped llama.cpp
    release dropped in models/LLM is found). None when it is nowhere, or
    when the file found may not be run (see server_problem)."""
    custom = os.path.expanduser((custom or "").strip().strip('"'))
    if custom:
        if _network(custom):
            return None
        if os.path.isdir(custom):
            for n in SERVER_NAMES:
                p = os.path.join(custom, n)
                if _usable(p):
                    return p
        elif _usable(custom):
            return custom
        return None
    for n in SERVER_NAMES:
        p = shutil.which(n)
        if p and _usable(p):
            return p
    for d in (llm_dirs() if dirs is None else dirs):
        if not os.path.isdir(d):
            continue
        top = d.rstrip(os.sep).count(os.sep)
        for base, subs, files in os.walk(d):
            if base.count(os.sep) - top >= SEARCH_DEPTH:
                subs[:] = []
            for n in SERVER_NAMES:
                if n in files and _usable(os.path.join(base, n)):
                    return os.path.join(base, n)
    return None


def server_status(custom=""):
    """{"exe": path or None, "problem": why the path set under Enhancer
    cannot be used, or ""}, for the panel."""
    exe = find_server(custom)
    custom = os.path.expanduser((custom or "").strip().strip('"'))
    problem = ""
    if custom and not exe:
        if _network(custom):
            problem = server_problem(custom)
        elif os.path.isdir(custom):
            problem = "There is no llama-server program in that folder."
        elif os.path.isfile(custom):
            problem = server_problem(custom) or "That file cannot be run."
        else:
            problem = "Nothing is at that path."
    return {"exe": exe, "problem": problem or ""}


# ---------------------------------------------------------------------------
# The server Nexus runs
# ---------------------------------------------------------------------------

class _Running:
    def __init__(self, proc, port, key):
        self.proc = proc
        self.port = port
        self.key = key
        self.tail = collections.deque(maxlen=40)

    @property
    def url(self):
        return "http://127.0.0.1:%d" % self.port

    def alive(self):
        return self.proc.poll() is None


_LOCK = threading.RLock()
_RUN = None


def _free_port():
    with socket.create_server(("127.0.0.1", 0)) as s:
        return s.getsockname()[1]


def _reader(run):
    try:
        for raw in iter(run.proc.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip()
            if line:
                run.tail.append(line)
    except Exception:
        pass


def _sign(req, api_key):
    """Put the API key on a request. Marked so that it is never passed on
    when the server sends the request to another address."""
    if api_key:
        req.add_unredirected_header("Authorization", "Bearer " + api_key)
    return req


# ---------------------------------------------------------------------------
# Requests: to the server that was typed in, and nowhere else
# ---------------------------------------------------------------------------

ANSWER_BYTES = 32 * 1024 * 1024
# cloud providers' internal services that aren't link-local addresses
_CLOUD = frozenset(ipaddress.ip_address(a) for a in (
    "100.100.100.200", "168.63.129.16", "192.0.0.192", "fd00:ec2::254"))


def server_address(text):
    """The base address of a server as typed, tidied, or ValueError. Just
    http or https, a name or number, a port and a plain path: anything that
    could turn a chat request into some other request is refused."""
    text = str(text or "").strip()
    bad = ValueError("That server address can't be used. Type it like "
                     "http://127.0.0.1:8080, without a user name, ? or #.")
    if re.search(r"[\s\\?#@]", text):
        raise bad
    try:
        u = urllib.parse.urlsplit(text if "://" in text else "http://" + text)
        port = u.port
    except ValueError:
        raise bad from None
    if u.hostname and _internal(u.hostname):
        raise ValueError("That address belongs to a cloud provider's internal services, not to an LLM server.")
    path = u.path.rstrip("/")
    if u.scheme.lower() not in ("http", "https") or not u.hostname \
            or not re.fullmatch(r"(/[\w.~-]+)*", path, re.A) \
            or any(p in (".", "..") for p in path.split("/")):
        raise bad
    # chat() adds the /v1 many servers are listed with
    path = re.sub(r"/v1$", "", path)
    host = "[%s]" % u.hostname if ":" in u.hostname else u.hostname
    return "%s://%s%s%s" % (u.scheme.lower(), host, ":%d" % port if port else "", path)


def _internal(address):
    """Whether an IP address is one no LLM server has: a cloud provider's
    own services, or a broadcast to many. This computer and the local
    network are fine, that is where most servers are."""
    try:
        ip = ipaddress.ip_address(str(address).split("%")[0])
    except ValueError:
        return False
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_link_local or ip.is_multicast or ip in _CLOUD


class NotAnLLM(OSError):
    pass


def _reach(address, *args, **kwargs):
    """socket.create_connection, for an address an LLM server may have. The
    address really reached is what's checked, so a name can't lead somewhere
    else than it did a moment ago. Nothing has been sent yet, over https not
    even a greeting."""
    sock = socket.create_connection(address, *args, **kwargs)
    if _internal(address[0]) or _internal(sock.getpeername()[0]):
        sock.close()
        raise NotAnLLM("that address belongs to a cloud provider's internal services")
    return sock


class _Checked:
    """An http.client connection that is made by _reach."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not hasattr(self, "_create_connection"):
            raise NotAnLLM("this Python can't check which address it reaches")
        self._create_connection = _reach


class _Http(_Checked, http.client.HTTPConnection):
    pass


class _Https(_Checked, http.client.HTTPSConnection):
    pass


class _HttpHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_Http, req)


class _HttpsHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_Https, req, context=ssl.create_default_context())


class _Stay(urllib.request.HTTPRedirectHandler):
    """A server that sends the request on to another address gets an error."""

    def redirect_request(self, *args, **kwargs):
        return None


def _open(req, timeout):
    return urllib.request.build_opener(_HttpHandler, _HttpsHandler, _Stay).open(
        req, timeout=timeout)


def _said(e):
    """The error message in an OpenAI-style error answer, or "". Nothing
    else of what came back is shown: it may not be an LLM server at all."""
    try:
        told = json.loads(e.read(65536).decode("utf-8", "replace"))
        told = told.get("error", told)
        told = told.get("message") if isinstance(told, dict) else told
        return " ".join(told.split())[:400] if isinstance(told, str) else ""
    except Exception:
        return ""


def _get(url, timeout=3.0, api_key=""):
    req = _sign(urllib.request.Request(url), api_key)
    with _open(req, timeout) as r:
        return r.status, r.read(ANSWER_BYTES)


def gpu_layers_arg(v):
    """What -ngl gets: "auto" (llama.cpp fits the model to free memory),
    "all", or a layer count."""
    if v in ("auto", "all"):
        return v
    try:
        return str(max(0, min(999, int(v))))
    except (TypeError, ValueError):
        return "auto"


# ---------------------------------------------------------------------------
# tie llama-server to ComfyUI, so it never outlives it
# ---------------------------------------------------------------------------
# stop() runs when ComfyUI exits normally. When ComfyUI is killed instead
# (console window closed, a crash, Task Manager), nothing runs, and the
# server would keep its VRAM until ended by hand. So the operating system
# is asked to end it with ComfyUI: on Windows a job object set to kill its
# programs when its last handle closes, which happens when ComfyUI's
# process ends however it ends; on Linux the parent-death signal.

_JOB = [None]          # the Windows job handle, kept open for ComfyUI's life
_LAUNCHER = [None]     # Linux: the one thread that starts the server


def _win_job():
    """The job object that ends its programs when ComfyUI ends, made once.
    None when it cannot be made (the server then just runs untied)."""
    if _JOB[0] is not None:
        return _JOB[0]
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    k32.SetInformationJobObject.argtypes = (
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)

    class Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class IoCounters(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in (
            "ReadOperationCount", "WriteOperationCount",
            "OtherOperationCount", "ReadTransferCount",
            "WriteTransferCount", "OtherTransferCount")]

    class Extended(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", Basic),
                    ("IoInfo", IoCounters),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]
    job = k32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = Extended()
    info.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
    if not k32.SetInformationJobObject(job, 9, ctypes.byref(info),
                                       ctypes.sizeof(info)):
        k32.CloseHandle(job)
        return None
    _JOB[0] = job
    return job


def _tie_windows(proc):
    """Put the server in the job, so Windows ends it with ComfyUI."""
    try:
        import ctypes
        from ctypes import wintypes
        job = _win_job()
        if job is None:
            raise OSError("no job object")
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE,
                                                 wintypes.HANDLE)
        if not k32.AssignProcessToJobObject(job, int(proc._handle)):
            raise OSError("error %d" % ctypes.get_last_error())
        return True
    except Exception as e:
        log.warning("[Nexus] The LLM is not tied to ComfyUI (%s). If "
                    "ComfyUI is killed, end llama-server in Task Manager.", e)
        return False


def _launch_linux(args):
    """Start the server through setpriv --pdeathsig, so Linux ends it when
    the thread that started it ends. That is one long-lived thread here,
    as long-lived as ComfyUI: the threads that handle panel requests may
    come and go. (Setting the signal from Python between fork and start can
    hang when other threads are running, so the small setpriv program,
    part of util-linux, does it.) Without setpriv the server runs untied."""
    import queue
    tool = shutil.which("setpriv")
    if not tool:
        log.warning("[Nexus] setpriv was not found, so the LLM is not tied "
                    "to ComfyUI. If ComfyUI is killed, end llama-server by "
                    "hand.")
        return subprocess.Popen(args, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL)
    argv = [tool, "--pdeathsig", "TERM", "--"] + list(args)
    if _LAUNCHER[0] is None:
        jobs = queue.Queue()

        def loop():
            while True:
                cmd, done = jobs.get()
                try:
                    done.put(subprocess.Popen(
                        cmd, stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL))
                except Exception as e:
                    done.put(e)
        threading.Thread(target=loop, name="nexus-llm-launcher",
                         daemon=True).start()
        _LAUNCHER[0] = jobs
    done = queue.Queue()
    _LAUNCHER[0].put((argv, done))
    got = done.get()
    if isinstance(got, Exception):
        raise got
    return got


def _launch(args):
    """Start llama-server, tied to ComfyUI so it ends when ComfyUI does."""
    if os.name == "nt":
        proc = subprocess.Popen(
            args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        _tie_windows(proc)
        return proc
    if sys.platform.startswith("linux"):
        return _launch_linux(args)
    return subprocess.Popen(args, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL)


_HELP = {}


def _help_text(exe):
    """llama-server's --help, read once per program, to see which options
    this build has."""
    if exe not in _HELP:
        try:
            kw = {}
            if os.name == "nt":
                kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            r = subprocess.run([exe, "--help"], capture_output=True, timeout=30,
                               stdin=subprocess.DEVNULL, **kw)
            _HELP[exe] = (r.stdout + r.stderr).decode("utf-8", "replace")
        except Exception as e:
            log.warning("[Nexus] Could not read llama-server's options (%r).", e)
            _HELP[exe] = ""
    return _HELP[exe]


def reasoning_off_args(exe):
    """The option that switches thinking off for every request, in the form
    this build has: --reasoning off on newer builds (the only switch some
    models, Qwen4 among them, follow), --reasoning-budget 0 on older ones.
    Empty when the build has neither."""
    text = _help_text(exe)
    if re.search(r"(^|[\s,])--reasoning(?![-\w])", text):
        return ["--reasoning", "off"]
    if "--reasoning-budget" in text:
        return ["--reasoning-budget", "0"]
    return []


# ---------------------------------------------------------------------------
# extra llama-server flags, from this computer's LLM setup only
# ---------------------------------------------------------------------------

FLAGS_MAX = 2000
# Only these may be typed: how fast the LLM runs, the memory it uses and how
# it picks words. llama-server also has flags that run programs, read and
# write files, download and open ports, and gets new ones all the time, so
# what isn't listed is refused. The LLM setup can be changed by anyone who
# can open ComfyUI's page. A server you start yourself takes any flag.
FLAGS_VALUE = frozenset("""
-t --threads -tb --threads-batch -C --cpu-mask -Cr --cpu-range --cpu-strict
--prio --poll -Cb --cpu-mask-batch -Crb --cpu-range-batch --cpu-strict-batch
--prio-batch --poll-batch --threads-http --numa
-c --ctx-size -b --batch-size -ub --ubatch-size -n --predict --n-predict
--keep -np --parallel -sps --slot-prompt-similarity -to --timeout
-ctk --cache-type-k -ctv --cache-type-v -ctxcp --ctx-checkpoints
--swa-checkpoints -cms --checkpoint-min-step -cram --cache-ram
--cache-reuse --kv-unified-per-slot -fa --flash-attn
--rope-scaling --rope-scale --rope-freq-base --rope-freq-scale
--yarn-orig-ctx --yarn-ext-factor --yarn-attn-factor --yarn-beta-slow
--yarn-beta-fast
-lm --load-mode -lzm --lazy-mode -dev --device -ngl --gpu-layers
--n-gpu-layers -sm --split-mode -ts --tensor-split -mg --main-gpu
-ot --override-tensor -ncmoe --n-cpu-moe -ncffn --n-cpu-ffn
--moe-cache-mib --moe-cache-cpu-share -fit --fit -fitt --fit-target
-fitc --fit-ctx --image-min-tokens --image-max-tokens
--mtmd-batch-max-tokens -mmdev --mmproj-device
-s --seed --samplers --sampler-seq --sampling-seq --temp --temperature
--top-k --top-p --min-p --top-nsigma --top-n-sigma --xtc-probability
--xtc-threshold --typical --typical-p --repeat-last-n --repeat-penalty
--presence-penalty --frequency-penalty --dry-multiplier --dry-base
--dry-allowed-length --dry-penalty-last-n --dry-sequence-breaker
--adaptive-target --adaptive-decay --dynatemp-range --dynatemp-exp
--mirostat --mirostat-lr --mirostat-ent
-rea --reasoning --reasoning-format --reasoning-effort --reasoning-budget
--reasoning-budget-message --chat-template --chat-template-kwargs
--spec-type --draft --draft-n --draft-max --draft-min --draft-n-min
--spec-draft-n-max --spec-draft-n-min
-lv --verbosity --log-verbosity
""".split())
FLAGS_PLAIN = frozenset("""
-cb --cont-batching -nocb --no-cont-batching --context-shift
--no-context-shift -kvo --kv-offload -nkvo --no-kv-offload --swa-full
-kvu --kv-unified -no-kvu --no-kv-unified --cache-idle-slots
--no-cache-idle-slots --kv-unified-preempt --no-kv-unified-preempt
--cache-prompt --no-cache-prompt --repack -nr --no-repack --no-host
--op-offload --no-op-offload -cmoe --cpu-moe --moe-cache-fit
--mlock --mmap --no-mmap -dio --direct-io -ndio --no-direct-io
--mmproj-offload --no-mmproj-offload --warmup --no-warmup --jinja
-bs --backend-sampling --reasoning-preserve --no-reasoning-preserve
--ignore-eos -v --verbose --log-verbose --log-disable --perf --no-perf
--offline
""".split())


def flags_allowed():
    """Every flag that may be typed, for the panels' own check."""
    return sorted(FLAGS_VALUE | FLAGS_PLAIN)


# what sets the ones people try most
REFUSED = {
    "-m": "the panel's Model", "--model": "the panel's Model",
    "--mmproj": "the panel's vision file", "-mm": "the panel's vision file",
    "-mu": "the panel's Model", "--model-url": "the panel's Model",
    "-hf": "the panel's Model", "-hfr": "the panel's Model", "--hf-repo": "the panel's Model",
    "--host": "this computer only", "--port": "a port the node picks",
    "--api-key": "the node's own requests", "--api-key-file": "the node's own requests",
}
# panel settings a flag of yours replaces: your flag wins, the panel's is left off
PANEL = {
    "ctx": ("-c", "--ctx-size"),
    "ngl": ("-ngl", "--gpu-layers", "--n-gpu-layers"),
    "reasoning": ("--reasoning", "--reasoning-budget", "-rea"),
}


def split_flags(text):
    """Extra flags as typed, split like a command line. Quotes group words;
    backslashes are kept as typed, so Windows paths work."""
    text = str(text or "").strip()
    if not text:
        return []
    if len(text) > FLAGS_MAX:
        raise ValueError("The extra flags are longer than %d characters." % FLAGS_MAX)
    import shlex
    lex = shlex.shlex(text, posix=True)
    lex.whitespace_split = True
    lex.escape = ""
    lex.commenters = ""
    try:
        parts = list(lex)
    except ValueError:
        raise ValueError("The extra flags have a quote that isn't closed.")
    value = False                    # the last flag still waits for its value
    for p in parts:
        name, eq, _ = p.partition("=")
        if not p.startswith("-") or re.match(r"-\.?\d", p):
            if not value:
                raise ValueError("The extra flags hold \"%s\", which belongs to no flag." % p[:60])
            value = False
            continue
        if name in REFUSED:
            raise ValueError("The extra flag %s isn't allowed: it's set by %s." % (name, REFUSED[name]))
        if name not in FLAGS_VALUE and name not in FLAGS_PLAIN:
            raise ValueError(
                "The extra flag %s isn't allowed. Only flags for speed, memory and "
                "sampling are. To use any other, start llama-server yourself and "
                "pick My own server." % name[:60])
        value = name in FLAGS_VALUE and not eq
    return parts


def _has(flags, names):
    return any(p.split("=", 1)[0] in names for p in flags)


def server_args(exe, model, mmproj, port, ctx, gpu_layers, thinking=False, flags=()):
    """The llama-server command. Extra flags go last; where one sets
    something the panel also sets (context, GPU layers, thinking), the
    panel's is left off, so yours is the only one."""
    flags = list(flags or ())
    args = [exe, "-m", model, "--host", "127.0.0.1", "--port", str(port)]
    if not _has(flags, PANEL["ctx"]):
        args += ["-c", str(int(ctx))]
    if not _has(flags, PANEL["ngl"]):
        args += ["-ngl", gpu_layers_arg(gpu_layers)]
    args += ["--jinja"]
    if mmproj:
        args += ["--mmproj", mmproj]
    if not thinking and not _has(flags, PANEL["reasoning"]):
        args += reasoning_off_args(exe)
    return args + flags


def running():
    """{"model", "mmproj", "url"} of the server Nexus runs, or None."""
    with _LOCK:
        if _RUN is None or not _RUN.alive():
            return None
        return {"model": _RUN.key[0], "mmproj": _RUN.key[1], "url": _RUN.url}


def running_shown():
    """running() for the panel: which model, not where it is."""
    run = running()
    return run and {k: tidy(run[k]) for k in ("model", "mmproj")}


def stop():
    """Stop the server Nexus runs, if any. Safe to call any time."""
    global _RUN
    with _LOCK:
        run, _RUN = _RUN, None
    if run is None:
        return False
    try:
        if run.alive():
            run.proc.terminate()
            try:
                run.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                run.proc.kill()
                run.proc.wait(timeout=10)
        log.info("[Nexus] LLM stopped")
    except Exception as e:
        log.warning("[Nexus] Could not stop the LLM cleanly: %r", e)
    return True


def start(exe, model, mmproj="", ctx=CTX_DEFAULT, gpu_layers="auto",
          free_comfy=True, timeout=START_TIMEOUT, on_wait=None, thinking=False, flags=()):
    """Start llama-server with this model (and vision projector), or keep
    the one already running when it has the same files. Returns its URL.
    Thinking is switched off for the whole server unless asked for."""
    global _RUN
    flags = tuple(flags or ())
    key = (model, mmproj or "", int(ctx), gpu_layers_arg(gpu_layers), bool(thinking), flags)
    with _LOCK:
        if _RUN is not None and _RUN.alive() and _RUN.key == key:
            return _RUN.url
    stop()
    if free_comfy:
        free_comfy_memory()
    port = _free_port()
    args = server_args(exe, model, mmproj, port, ctx, gpu_layers, thinking, flags)
    log.info("[Nexus] Starting the LLM: %s",
             " ".join('"%s"' % a if " " in a else a for a in args))
    proc = _launch(args)
    run = _Running(proc, port, key)
    threading.Thread(target=_reader, args=(run,), daemon=True).start()
    with _LOCK:
        _RUN = run
    t0 = time.time()
    while True:
        if not run.alive():
            with _LOCK:
                if _RUN is run:
                    _RUN = None
            tail = "\n".join(list(run.tail)[-8:])
            raise RuntimeError("The LLM program stopped while loading. Last "
                               "lines it printed:\n" + (tail or "(nothing)"))
        try:
            status, _ = _get(run.url + "/health", timeout=2.0)
            if status == 200:
                log.info("[Nexus] LLM ready in %.1fs", time.time() - t0)
                return run.url
        except (urllib.error.URLError, OSError, ValueError):
            pass
        if time.time() - t0 > timeout:
            stop()
            raise RuntimeError("The LLM took longer than %d seconds to "
                               "load and was stopped." % int(timeout))
        if on_wait:
            on_wait(time.time() - t0)
        time.sleep(0.5)


# ---------------------------------------------------------------------------
# A server of the user's own that can unload its model: Basalt
# (github.com/jesdga95/basalt), or any other that says it can
# ---------------------------------------------------------------------------

UNLOAD_WAIT = 10.0         # seconds a request still being finished may take
_AWAY = set()              # servers Nexus had unload, until their next request


def _own_url(cfg):
    """The server's address, read the way its kind's is (nexus_local), or
    ValueError."""
    return local.address(cfg["url"], cfg.get("own_kind"))


def unloads(cfg):
    """What the user's own server says of itself (its /health), when it can
    unload its model and Nexus may tell it to, or None. Asks nothing of any
    other setup, or of a server picked as Ollama, which can't.

    Basalt can, by its name. Any other server, or a proxy in front of one,
    says so with "unload": true in its /health, and answers POST /unload
    with {"status": "unloaded"} or "not loaded", or error 409 while it is
    busy. "loaded" and "loading" in its /health say how it is now."""
    if not (cfg["own_server"] and cfg.get("url") and cfg.get("own_unload", True)) \
            or cfg.get("own_kind") == "ollama":
        return None
    try:
        status, body = _get(_own_url(cfg).rstrip("/") + "/health", timeout=1.5,
                            api_key=cfg.get("api_key", ""))
        told = json.loads(body.decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError):
        return None
    return told if isinstance(told, dict) and (
        told.get("service") == "basalt" or told.get("unload") is True) else None


def _name(told):
    return "Basalt" if told.get("service") == "basalt" else "Your LLM server"


def needs_room(cfg):
    """Whether that server is about to load its model, so ComfyUI's should
    leave the graphics card first. One that doesn't say whether it's loaded
    is taken to be, unless Nexus had it unload."""
    told = unloads(cfg)
    if not told:
        return False
    if "loaded" not in told:
        return _own_url(cfg) in _AWAY
    return not told["loaded"] and not told.get("loading")


def free_own_server(cfg, wait=UNLOAD_WAIT):
    """Have the user's own server give its memory back. Whether it did. One
    that can't is left alone. Never raises: a render goes on without."""
    told = unloads(cfg)
    if not told or not (told.get("loaded", True) or told.get("loading")):
        return False
    name = _name(told)
    req = _sign(urllib.request.Request(
        _own_url(cfg).rstrip("/") + "/unload", data=b"{}",
        headers={"Content-Type": "application/json"}, method="POST"),
        cfg.get("api_key", ""))
    t0 = time.time()
    while True:
        try:
            with _open(req, 30.0) as r:
                said = json.loads(r.read(ANSWER_BYTES).decode("utf-8")).get("status")
            if said in ("unloaded", "not loaded"):
                _AWAY.add(_own_url(cfg))
                if said == "unloaded":
                    log.info("[Nexus] %s unloaded its model (%.1f s)", name, time.time() - t0)
                return True
            problem = said
        except urllib.error.HTTPError as e:
            if e.code == 409 and time.time() - t0 < wait:      # busy with a request
                time.sleep(0.5)
                continue
            problem = {409: "it is busy with a request", 401: "it did not accept the API key",
                       404: "its controls are on another port (--web-port)" if name == "Basalt"
                       else "it has no /unload"}.get(e.code, "error %s" % e.code)
        except (urllib.error.URLError, OSError, ValueError, AttributeError) as e:
            problem = e
        log.warning("[Nexus] %s kept its model loaded: %s. The render has less memory.", name, problem)
        return False


def with_room(cfg, send, clear=None):
    """send(), a request with pictures. Basalt sizes its memory to what was
    free when it loaded, so after a render it can be left with too little to
    read a picture: then it unloads, ComfyUI's models leave the card (clear,
    or free_comfy_memory), and send() gets one more try, with Basalt loading
    again at its full size."""
    try:
        return send()
    except NoRoom:
        if not free_own_server(cfg):
            raise
        log.info("[Nexus] Basalt had too little memory for a picture. It loads again with "
                 "the card cleared, and gets one more try.")
        (clear or free_comfy_memory)()
        return send()


def free_comfy_memory():
    """Move ComfyUI's models off the graphics card so the LLM has it to
    itself. Nexus's model set stays in RAM, so the next render only moves
    it back instead of reading every file from disk again."""
    try:
        from .vram import free_vram_keep_ram
        free_vram_keep_ram()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Talking to it
# ---------------------------------------------------------------------------

# held while Nexus's enhancer or Describe has a request out
REQUEST = threading.Lock()


def progress(news, since):
    """How a request is going, for a panel: what an online service said of
    itself (news), if anything, and how long it has been, in steps of 5
    seconds."""
    gone = int(time.time() - since) // 5 * 5
    more = [news] if news else []
    if gone and " in " not in news:
        more.append("%d s" % gone)
    return ", ".join(more)


def waited(what, news, since):
    """What the LLM is doing, with how it is going."""
    more = progress(news, since)
    return "%s (%s)" % (what, more) if more else what


def who(cfg, pictures=False):
    """The model a request goes to and where it runs, for the log."""
    model = str((cfg.get("caption_model") if pictures else "") or cfg.get("model") or "")
    service = cfg.get("service") or ""
    if _is_online(service):
        at = "the service" if service == "other" else online.SERVICES[service]["name"]
    else:
        at, model = "your server" if cfg.get("own_server") else "", os.path.basename(model)
    return "%s on %s" % (model, at) if model and at else model or at or "the LLM"


class Watch:
    """One Enhance or Describe as the panel follows it: what it is doing
    now, and its Stop."""

    def __init__(self, what):
        self.what, self.gone = what, threading.Event()
        self.news = ("", time.time())

    def hear(self, news):
        self.news = (news, time.time())

    def check(self, _seconds=None):
        if self.gone.is_set():
            raise RuntimeError("Stopped.")


NOW = {"watch": None}


def followed(watch, cfg, work, pictures=False):
    """Run work(watch) so the panel can see how it goes and stop it. An
    online request ends by itself once stopped and Nexus's own LLM is what
    ends one there; a server of the user's own is left to finish alone."""
    got, began = {}, time.time()

    def go():
        try:
            got["answer"] = work(watch)
        except BaseException as e:
            got["error"] = e
    NOW["watch"] = watch
    log.info("[Nexus] %s with %s.", watch.what, who(cfg, pictures))
    ended = "failed"
    try:
        t = threading.Thread(target=go, name="h3-nexus-ask", daemon=True)
        t.start()
        while t.is_alive() and not watch.gone.is_set():
            t.join(0.25)
        if watch.gone.is_set():
            t.join(1.0)
            if t.is_alive() and not cfg["own_server"]:
                stop()
                t.join(5.0)
            ended = "stopped"
            raise RuntimeError("Stopped.")
        if "error" in got:
            raise got["error"]
        ended = "done"
        return got["answer"]
    finally:
        NOW["watch"] = None
        log.info("[Nexus] %s: %s after %.1f s.", watch.what, ended, time.time() - began)


class CutOff(RuntimeError):
    """The answer ran into its length limit."""


class NoRoom(RuntimeError):
    """Basalt had too little graphics memory to read a picture."""


def image_part(png_bytes, mime="image/png"):
    data = base64.b64encode(png_bytes).decode("ascii")
    return {"type": "image_url",
            "image_url": {"url": "data:%s;base64,%s" % (mime, data)}}


def clean_reply(text):
    """The model's answer without thinking blocks or a wrapping code fence."""
    text = _THINK.sub("", text or "")
    if "</think>" in text.lower():      # an opening tag the template ate
        text = re.split(r"</think>", text, flags=re.I)[-1]
    text = text.strip()
    m = re.match(r"^```[a-zA-Z]*\n(.*)\n```$", text, re.S)
    if m:
        text = m.group(1).strip()
    return text


def answer_room(cfg, base, thinking):
    """How many tokens an answer may take. `base` fits the answer itself;
    thinking counts toward the same limit, so it gets room of its own. Many
    online models think whatever they are asked, so they always get it. A
    Longest answer set for the user's own server or service replaces both."""
    room = THINK_TOKENS if thinking or _is_online(cfg.get("service")) else 0
    return cfg.get("max_tokens") or base + room


def _is_online(service):
    return service in online.SERVICES


_OLLAMA = {}            # address -> whether it is Ollama, once it has answered


def is_ollama(url, api_key=""):
    """Whether the user's own server is Ollama. A server that is off is
    asked again next time."""
    if url not in _OLLAMA:
        try:
            told = json.loads(_get(url.rstrip("/") + "/api/version", timeout=1.5,
                                   api_key=api_key)[1].decode("utf-8"))
            _OLLAMA[url] = isinstance(told, dict) and set(told) == {"version"}
        except (urllib.error.HTTPError, ValueError):
            _OLLAMA[url] = False
        except (urllib.error.URLError, OSError):
            return False
    return _OLLAMA[url]


OWN = "own"             # config()'s service for a server of the user's own
SAMPLING = ("top_p", "top_k", "min_p", "presence_penalty", "repeat_penalty")


def chat(url, system, user, images=(), max_tokens=MAX_TOKENS,
         temperature=TEMPERATURE, model="", timeout=CHAT_TIMEOUT,
         sampling=None, thinking=False, seed=None, labels=None, timings=None,
         api_key="", service="", cancelled=None, tell=None):
    """One request to an OpenAI-style chat server. Returns the reply text.
    timings: a dict to fill with llama-server's own count of the tokens read
    and written and how fast; left empty by servers that don't say.

    sampling: optional top_p, top_k, min_p, presence_penalty,
    repeat_penalty; a missing or None one is left to the server. labels:
    one text per picture, sent right before it (for pictures in order).
    service: config()'s, "" for the llama-server Nexus runs. An online one
    gets its own kind of request, without the sampling and the seed, and
    ends early once cancelled() says so. tell hears how it is going."""
    if _is_online(service):
        reply = clean_reply(online.chat(
            service, url, system, user, images=images, labels=labels,
            max_tokens=max_tokens, model=model, timeout=timeout, thinking=thinking,
            timings=timings, api_key=api_key, cut_off=CutOff,
            cancelled=cancelled, tell=tell))
        if not reply:
            raise RuntimeError("%s sent back an empty answer. Try again, or use another "
                               "model." % online.SERVICES[service]["name"])
        return reply
    if images and labels:
        content = []
        for lab, b in zip(labels, images):
            content += [{"type": "text", "text": lab + ":"}, image_part(b, "image/jpeg"
                        if bytes(b[:2]) == b"\xff\xd8" else "image/png")]
        content.append({"type": "text", "text": user})
    elif images:
        content = [{"type": "text", "text": user}] + [image_part(b) for b in images]
    else:
        content = user
    body = {
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": content}],
        "max_tokens": int(max_tokens),
        "temperature": float(temperature),
        "stream": False,
        # Thinking models answer straight away unless asked to think.
        # Qwen3 reads enable_thinking, Qwen4 reasoning_effort; servers and
        # templates that do not know a field ignore it.
        "chat_template_kwargs": dict({"enable_thinking": bool(thinking)},
                                     **({} if thinking else {"reasoning_effort": "off"})),
    }
    if service == OWN and not thinking and is_ollama(url, api_key):
        # Ollama doesn't read chat_template_kwargs, so it thought anyway
        body["reasoning_effort"] = "none"
    for k in SAMPLING:
        v = (sampling or {}).get(k)
        if v is not None:
            body[k] = v
    if seed is not None:
        body["seed"] = int(seed)
    if model:
        body["model"] = model
    req = _sign(urllib.request.Request(
        url.rstrip("/") + "/v1/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST"), api_key)
    try:
        with _open(req, timeout) as r:
            data = json.loads(r.read(ANSWER_BYTES).decode("utf-8"))
    except urllib.error.HTTPError as e:
        if 300 <= e.code < 400:
            raise RuntimeError("The server at %s sends requests on to another "
                               "address. Type that one instead." % url)
        detail = _said(e)
        if images and "expert-cache" in detail.lower():
            raise NoRoom("Basalt has too little free memory on the graphics card to read a "
                         "picture. Free some: close other programs that use the card, or "
                         "restart Basalt. It said: %s" % detail)
        if images and ("image" in detail.lower() or "mmproj" in detail.lower()
                       or "multimodal" in detail.lower()):
            raise RuntimeError("This model cannot see pictures. Pick a "
                               "vision file (mmproj) for it, or a model "
                               "that has one.")
        if e.code in (401, 403):
            raise RuntimeError(
                "The server %s (error %s). Set it under Enhancer, My own "
                "server." % ("did not accept the API key" if api_key else
                             "asks for an API key", e.code))
        raise RuntimeError("The LLM answered with an error (%s): %s"
                           % (e.code, detail or "it didn't say why. Is this "
                              "an LLM server's address?"))
    except ValueError:
        raise RuntimeError("The LLM sent an answer Nexus could not read.")
    except (urllib.error.URLError, OSError) as e:
        raise RuntimeError("Could not reach the LLM at %s (%s)." % (url, e))
    if timings is not None and isinstance(data, dict) and isinstance(data.get("timings"), dict):
        timings.update(data["timings"])
    try:
        msg = data["choices"][0]["message"]
        reply = msg.get("content") or ""
        thought = msg.get("reasoning_content") or ""
        if not thought:
            m = re.search(r"<think>(.*?)</think>", reply, re.S | re.I)
            thought = m.group(1).strip() if m else ""
        if thought:
            log.info("[Nexus] The LLM thought before answering (%d characters).",
                     len(thought))
        if data["choices"][0].get("finish_reason") == "length":
            raise CutOff("The LLM's answer was cut off. A bigger context "
                         "size, or thinking off, may help. With your own "
                         "server, so may a higher Longest answer.")
    except (KeyError, IndexError, TypeError, AttributeError):
        raise RuntimeError("The LLM sent an answer Nexus could not read.")
    reply = clean_reply(reply)
    if not reply:
        raise RuntimeError("The LLM sent back an empty answer. A bigger "
                           "context size or another model may help.")
    return reply


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

def config(setup):
    """The LLM setup from this computer's Nexus prefs (the "llm" entry of
    prefs.json), tidied. Never read from a workflow or a request."""
    p = setup if isinstance(setup, dict) else {}

    def text(k):
        return str(p.get(k) or "").strip()

    # an online service is a server Nexus doesn't run, like the user's own,
    # with its own address, model and longest answer
    away = p.get("online") is True
    own = away or p.get("own_server") is True
    sid = online.clean_id(p.get("service"))
    problem = ""
    url = text("url")
    if away:
        try:
            url = online.address(p)
        except ValueError as e:
            url, problem = "", str(e)
    try:
        ctx = max(CTX_MIN, min(CTX_MAX, int(p.get("ctx", CTX_DEFAULT))))
    except (TypeError, ValueError):
        ctx = CTX_DEFAULT
    return {
        "own_server": own,
        # which kind the user's own server is (nexus_local): its address is
        # read the way that kind's is, and Connect lists its models
        "own_kind": local.clean_kind(p.get("own_kind")) if own and not away else "",
        "service": sid if away else OWN if own else "",
        "url": url,
        "url_problem": problem,
        "exe": text("exe").strip('"'),
        # a server of the user's own is asked for the model named under its
        # address, for everything; the picked files are llama-server's
        "model": text("model_" + sid if away else "own_model" if own else "model"),
        "caption_model": "" if own else text("caption_model"),
        "mmproj": text("mmproj"),
        "ctx": ctx,
        # only for a server Nexus doesn't run
        "max_tokens": _num(p.get("online_max_tokens" if away else "max_tokens"),
                           None, ANSWER_MIN, ANSWER_MAX) if own else None,
        "api_key": text("api_key") if own else "",
        "gpu_layers": gpu_layers_arg(p.get("gpu_layers", "auto")),
        "free_comfy": p.get("free_comfy", True) is not False,
        "own_unload": not away and p.get("own_unload", True) is not False,
        "thinking": p.get("thinking") is True,
        "temperature": _num(p.get("temperature"), TEMPERATURE, 0.0, 2.0),
        "flags": str(p.get("flags") or "").strip()[:FLAGS_MAX],
        "sampling": {k: _num(p.get(k), None, *_RANGES[k]) for k in SAMPLING},
    }


_RANGES = {"top_p": (0.0, 1.0), "top_k": (0, 500), "min_p": (0.0, 1.0),
           "presence_penalty": (0.0, 2.0), "repeat_penalty": (0.0, 2.0)}


def _num(v, default, lo, hi):
    """A number in range, or the default for empty or unreadable values."""
    if v is None or v == "":
        return default
    try:
        n = float(v)
    except (TypeError, ValueError):
        return default
    n = min(hi, max(lo, n))
    return int(n) if isinstance(lo, int) and isinstance(hi, int) else n


def _service_url(cfg):
    """An online service's address, once there is all it needs."""
    name = online.SERVICES[cfg["service"]]["name"]
    if not cfg["url"]:
        raise RuntimeError(cfg.get("url_problem") or "Type the service's address under "
                           "Enhancer, Online service.")
    if not cfg["api_key"] and cfg["service"] != "other":
        raise RuntimeError("Type your %s API key under Enhancer, Online service." % name)
    if not cfg["model"]:
        raise RuntimeError("Pick a model for %s under Enhancer first."
                           % ("the service" if cfg["service"] == "other" else name))
    return cfg["url"]


def service_models(cfg):
    """The names of the picked online service's models."""
    if not _is_online(cfg.get("service")):
        raise RuntimeError("Pick an online service first.")
    return online.models(cfg["service"], _service_url(dict(cfg, model="any")), cfg["api_key"])


def local_look(cfg):
    """What Connect shows for the server of the user's own: its address as
    it is asked, what it is and its models."""
    if not cfg["url"]:
        raise RuntimeError("Type your server's address first.")
    try:
        url = _own_url(cfg)
    except ValueError as e:
        raise RuntimeError(str(e)) from None
    return dict(local.look(url, cfg["api_key"], cfg["own_kind"]), service=OWN, url=url)


def server_url(cfg, for_caption=False, on_wait=None):
    """A URL to send requests to, starting llama-server when Nexus runs it.

    Captions use the caption model when one is picked, with the vision
    file. The enhancer uses its own model; when that is the caption model
    too, the vision file is loaded with it so switching back and forth does
    not reload anything."""
    if _is_online(cfg.get("service")):
        return _service_url(cfg)
    if cfg["own_server"]:
        if cfg.get("own_kind") == "ollama" and cfg["url"] and not cfg["model"]:
            raise RuntimeError("Press Connect under Enhancer, My own server, and pick a model.")
        if not cfg["url"]:
            raise RuntimeError("Type your server's address under Enhancer, "
                               "for example http://127.0.0.1:8080.")
        try:
            url = _own_url(cfg)
        except ValueError as e:
            raise RuntimeError(str(e))
        if needs_room(cfg):
            free_comfy_memory()
        _AWAY.discard(url)
        return url
    exe = find_server(cfg["exe"])
    if not exe:
        if cfg["exe"]:
            raise RuntimeError(
                "llama-server was not found where you pointed under "
                "Enhancer: %s" % server_status(cfg["exe"])["problem"])
        raise RuntimeError(
            "llama-server was not found. Download llama.cpp for your card "
            "from github.com/ggml-org/llama.cpp/releases, unzip it into "
            "models/LLM, or type where llama-server is under Enhancer.")
    want = (cfg["caption_model"] or cfg["model"]) if for_caption else cfg["model"]
    if not want:
        raise RuntimeError("Pick a model under Enhancer first.")
    model = resolve(want)
    if not model:
        raise RuntimeError("Model not found in models/LLM: %s" % want)
    vision_model = cfg["caption_model"] or cfg["model"]
    mmproj = ""
    if cfg["mmproj"] and want == vision_model:
        mmproj = resolve(cfg["mmproj"])
        if not mmproj:
            raise RuntimeError("Vision file not found in models/LLM: %s"
                               % cfg["mmproj"])
    if for_caption and not mmproj:
        raise RuntimeError("Describing pictures needs a vision file "
                           "(mmproj). Pick one under Enhancer.")
    try:
        flags = split_flags(cfg.get("flags"))
    except ValueError as e:
        raise RuntimeError(str(e) + " Fix it under the LLM's Extra flags.")
    return start(exe, model, mmproj, cfg["ctx"], cfg["gpu_layers"],
                 free_comfy=cfg["free_comfy"], on_wait=on_wait,
                 thinking=cfg.get("thinking", False), flags=flags)


def shutdown_at_exit():
    import atexit
    atexit.register(stop)
