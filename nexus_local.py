"""The kind of server picked under My own server: Basalt, Ollama or another.

Each is asked over the OpenAI chat API like any other (nexus_llm.py). What
the kind adds is that nobody has to know its details:

  - the address is taken the way people have it at hand (address), with the
    kind's own port when none is typed, and kept as the one address
    requests go to;
  - Connect asks the server what it is and which models it has (look), so a
    model is picked from a list and not typed.

Basalt (github.com/jesdga95/basalt) runs on NVIDIA Blackwell cards: the
RTX 50 series, RTX PRO and the DGX Spark; its community forks Basalt-Ada and
Basalt-Ampere on the RTX 40 and RTX 30 series. They answer the same way.
Nexus unloads it before a render (nexus_llm.free_own_server).

The token, for a server behind a proxy that asks for one, is the API key of
the user's own server: kept and sent the same way (nexus_presets.py).

Standard library only.
"""

import http.client
import ipaddress
import json
import re
import socket
import ssl
import urllib.error

# name, the port a bare name or number gets (None: typed as it is), and the
# Story context it needs to be started with
KINDS = {
    "basalt": {"name": "Basalt", "port": 8080},
    "ollama": {"name": "Ollama", "port": 11434},
    "other": {"name": "your server", "port": None},
}
DEFAULT = "other"
STORY_CTX = 24576
# what requests end in, Ollama's, Basalt's and the OpenAI ones: people paste those
_TAIL = re.compile(r"/(api(/(tags|chat|generate|show|ps|version|embed|embeddings|health))?"
                   r"|v1(/(models|chat/completions|completions|embeddings|messages))?"
                   r"|health|props|status)$", re.I)
MODELS_MOST = 2000


def clean_kind(kind):
    return kind if kind in KINDS else DEFAULT


def address(text, kind):
    """The one address of a Basalt or Ollama server, from what was typed,
    or ValueError. A name or number alone gets http and the kind's port; one
    with http:// or https:// is taken as written, for a server behind a
    proxy. Everything nexus_llm.server_address refuses is refused. Another
    server's address is tidied the way it always was."""
    from .nexus_llm import server_address
    kind = clean_kind(kind)
    port_of = KINDS[kind]["port"]
    if port_of is None:
        return server_address(text)
    name_of = KINDS[kind]["name"]
    text = str(text or "").strip().strip("\"'`")
    # copied from where Ollama is set up
    text = re.sub(r"^(export\s+|set\s+)?OLLAMA_HOST\s*=\s*", "", text, flags=re.I).strip("\"'`")
    text = _TAIL.sub("", text.rstrip("/")).rstrip("/")
    if not text:
        raise ValueError("Type where %s is, for example 127.0.0.1 or "
                         "http://192.168.1.20:%d." % (name_of, port_of))
    scheme, _, rest = text.rpartition("://")
    host, slash, path = rest.partition("/")
    try:                        # ::1, which an address has in [ ]
        if ipaddress.ip_address(host).version == 6:
            host = "[%s]" % host
    except ValueError:
        pass
    name, port = re.fullmatch(r"(.*?)(?::(\d*))?", host).groups() if "]" not in host \
        else re.fullmatch(r"(.*\])(?::(\d*))?", host).groups()
    if name.strip("[]") in ("0.0.0.0", "::"):
        raise ValueError("0.0.0.0 is what %s listens on, not where it is. Type "
                         "that computer's address, or 127.0.0.1 for this one." % name_of)
    if not scheme:
        scheme, port = ("https" if port == "443" else "http"), port or str(port_of)
    text = "%s://%s%s%s%s" % (scheme, name, ":" + port if port else "", slash, path)
    return server_address(text)


def _why(e, kind):
    """Why a server could not be reached, in words that say what to do."""
    why = getattr(e, "reason", e)
    if isinstance(why, ssl.SSLCertVerificationError):
        return "its certificate isn't trusted by this computer"
    if isinstance(why, ssl.SSLError):
        return "the server there doesn't use https, only http"
    if isinstance(why, ConnectionRefusedError):
        return {"ollama": "nothing is listening there. Start Ollama, and for another computer "
                          "have it listen on the network (OLLAMA_HOST=0.0.0.0)",
                "basalt": "nothing is listening there. Start Basalt, and for another computer "
                          "have it listen on the network (--host 0.0.0.0)"}.get(
            kind, "nothing is listening there. Start the server, and check its port")
    if isinstance(why, socket.gaierror):
        return "no computer goes by that name here"
    if isinstance(why, TimeoutError) or "timed out" in str(why):
        return "no answer in time"
    if isinstance(why, http.client.HTTPException):
        return "what answers there doesn't speak http. It may want https"
    return str(why) or why.__class__.__name__


def _ask(url, api_key, kind, timeout=5.0, quiet=False):
    """What the server says at this address, as JSON. RuntimeError says what
    is wrong in the panel's words; None is an answer that isn't JSON, or a
    refusal other than for the token. quiet: None for every problem."""
    from . import nexus_llm as llm
    name = KINDS[kind]["name"]
    try:
        return json.loads(llm._get(url, timeout=timeout, api_key=api_key)[1].decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code in (401, 403) and not quiet:
            raise RuntimeError("%s %s. Type it under %s." % (
                "This " + name if kind != "other" else "Your server",
                "didn't accept the token" if api_key else "asks for a token",
                "Token" if kind == "ollama" else "API key")) from None
        return None
    except ValueError:
        return None
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        if quiet:
            return None
        base = re.sub(r"/(api/.*|v1/.*|health)$", "", url)
        raise RuntimeError("Could not reach %s at %s: %s."
                           % (name, base, _why(e, kind).rstrip("."))) from None


def _size(n):
    return "%.0f GB" % (n / 1e9) if n >= 1e10 else "%.1f GB" % (n / 1e9)


def _ollama(url, api_key):
    told = _ask(url + "/api/version", api_key, "ollama")
    tags = _ask(url + "/api/tags", api_key, "ollama") \
        if isinstance(told, dict) and "version" in told else None
    if not isinstance(tags, dict) or not isinstance(tags.get("models"), list):
        raise RuntimeError("Something answers at %s, but it isn't Ollama. For llama-server, "
                           "LM Studio and others, pick Other." % url)
    ps = _ask(url + "/api/ps", api_key, "ollama", timeout=3.0, quiet=True)
    try:                        # what it has in memory now answers at once
        loaded = {m.get("name") for m in ps["models"] if isinstance(m, dict)}
    except (TypeError, KeyError):
        loaded = set()
    out = {}
    for m in tags["models"][:MODELS_MOST]:
        name = m.get("name") if isinstance(m, dict) else None
        if not isinstance(name, str) or not 0 < len(name) <= 200:
            continue
        d = m.get("details") if isinstance(m.get("details"), dict) else {}
        size = m.get("size")
        note = [str(d[k])[:20] for k in ("parameter_size", "quantization_level") if d.get(k)]
        if isinstance(size, (int, float)) and size > 0:
            note.append(_size(size))
        out[name] = {"id": name, "loaded": name in loaded,
                     "note": ", ".join(["loaded"] * (name in loaded) + note)}
    return {"version": str(told["version"])[:40], "models": list(out.values())}


def _rows(url, api_key, kind):
    """The OpenAI model list at this address: its rows, or None."""
    data = _ask(url + "/v1/models", api_key, kind)
    rows = data.get("data") if isinstance(data, dict) else data
    return [r for r in rows if isinstance(r, dict)][:MODELS_MOST] if isinstance(rows, list) else None


def _basalt(url, api_key):
    told = _ask(url + "/health", api_key, "basalt")
    if not isinstance(told, dict) or told.get("service") != "basalt":
        raise RuntimeError("Something answers at %s, but it isn't Basalt. For llama-server, "
                           "LM Studio and others, pick Other." % url)
    rows = _rows(url, api_key, "basalt") or []
    props = _ask(url + "/props", api_key, "basalt", timeout=3.0, quiet=True)
    version = (props.get("basalt") or {}).get("version") if isinstance(props, dict) \
        and isinstance(props.get("basalt"), dict) else None
    out = {}
    for r in rows:
        mid = r.get("id")
        if not isinstance(mid, str) or not 0 < len(mid) <= 200:
            continue
        state = (r.get("status") or {}).get("value") if isinstance(r.get("status"), dict) else None
        ctx = (r.get("meta") or {}).get("n_ctx") if isinstance(r.get("meta"), dict) else None
        sees = "image" in ((r.get("architecture") or {}).get("input_modalities") or ()) \
            if isinstance(r.get("architecture"), dict) else None
        note = ["loaded"] * (state == "loaded")
        if isinstance(ctx, int) and ctx > 0:
            note.append("context %d" % ctx)
        if sees is not None:
            note.append("sees pictures" if sees else "text only")
        out[mid] = {"id": mid, "loaded": state == "loaded", "note": ", ".join(note)}
    ctx = told.get("max_context")
    return {"version": str(version)[:40] if version else "",
            "models": list(out.values()),
            # what Story and Describe need of how it was started
            "context": ctx if isinstance(ctx, int) else None,
            "images": told.get("images") if isinstance(told.get("images"), bool) else None}


def _other(url, api_key):
    rows = _rows(url, api_key, "other")
    if rows is None:
        raise RuntimeError("Something answers at %s, but it doesn't list its models the "
                           "OpenAI way. Type the model's name instead, or leave it empty "
                           "if the server has one model." % url)
    out = {}
    for r in rows:
        mid = r.get("id")
        if isinstance(mid, str) and 0 < len(mid) <= 200:
            out[mid] = {"id": mid, "loaded": False, "note": ""}
    return {"version": "", "models": list(out.values())}


def look(url, api_key="", kind=DEFAULT):
    """What is at this address: {"kind", "version", "models": [{"id",
    "note", "loaded"}]}, the loaded models first, and for Basalt the
    "context" and "images" it was started with. RuntimeError when it can't
    be reached, wants a token, or isn't the kind picked."""
    kind = clean_kind(kind)
    url = url.rstrip("/")
    found = {"basalt": _basalt, "ollama": _ollama, "other": _other}[kind](url, api_key)
    found["models"].sort(key=lambda m: (not m["loaded"], m["id"].lower()))
    return dict(found, kind=kind)
