"""Ollama as the LLM behind Enhance, Describe and Story.

Ollama is a server of the user's own (nexus_llm.py), asked over the OpenAI
chat API like any other. What it gets here is its own choice under
Enhancer, so nobody has to know that:

  - the address is taken the way people have it at hand (address), and kept
    as the one address requests go to;
  - Connect asks the server what it is and which models it has (look), so a
    model is picked from a list and not typed.

The token, for an Ollama behind a proxy that asks for one, is the API key of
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

PORT = 11434
# what Ollama's own requests end in, and the OpenAI ones: people paste those
_TAIL = re.compile(r"/(api(/(tags|chat|generate|show|ps|version|embed|embeddings))?"
                   r"|v1(/(models|chat/completions|completions|embeddings))?)$", re.I)
MODELS_MOST = 2000


def address(text):
    """The one address of an Ollama server, from what was typed, or
    ValueError. A name or number alone gets http and Ollama's port; one
    with http:// or https:// is taken as written, for an Ollama behind a
    proxy. Everything nexus_llm.server_address refuses is refused."""
    from .nexus_llm import server_address
    text = str(text or "").strip().strip("\"'`")
    # copied from where Ollama is set up
    text = re.sub(r"^(export\s+|set\s+)?OLLAMA_HOST\s*=\s*", "", text, flags=re.I).strip("\"'`")
    text = _TAIL.sub("", text.rstrip("/")).rstrip("/")
    if not text:
        raise ValueError("Type where Ollama is, for example 127.0.0.1 or "
                         "http://192.168.1.20:11434.")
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
        raise ValueError("0.0.0.0 is what Ollama listens on, not where it is. Type "
                         "that computer's address, or 127.0.0.1 for this one.")
    if not scheme:
        scheme, port = ("https" if port == "443" else "http"), port or str(PORT)
    text = "%s://%s%s%s%s" % (scheme, name, ":" + port if port else "", slash, path)
    return server_address(text)


def _why(e):
    """Why a server could not be reached, in words that say what to do."""
    why = getattr(e, "reason", e)
    if isinstance(why, ssl.SSLCertVerificationError):
        return "its certificate isn't trusted by this computer"
    if isinstance(why, ssl.SSLError):
        return "the server there doesn't use https, only http"
    if isinstance(why, ConnectionRefusedError):
        return ("nothing is listening there. Start Ollama, and for another computer "
                "have it listen on the network (OLLAMA_HOST=0.0.0.0)")
    if isinstance(why, socket.gaierror):
        return "no computer goes by that name here"
    if isinstance(why, TimeoutError) or "timed out" in str(why):
        return "no answer in time"
    if isinstance(why, http.client.HTTPException):
        return "what answers there doesn't speak http. It may want https"
    return str(why) or why.__class__.__name__


def _ask(url, api_key, timeout=5.0):
    """What the server says at this address, as JSON. RuntimeError says what
    is wrong in the panel's words; None is an answer that isn't Ollama's."""
    from . import nexus_llm as llm
    try:
        return json.loads(llm._get(url, timeout=timeout, api_key=api_key)[1].decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise RuntimeError("This Ollama %s. Type it under Token." % (
                "didn't accept the token" if api_key else "asks for a token")) from None
        return None
    except ValueError:
        return None
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        raise RuntimeError("Could not reach Ollama at %s: %s."
                           % (url.rsplit("/api/", 1)[0], _why(e).rstrip("."))) from None


def _size(n):
    return "%.0f GB" % (n / 1e9) if n >= 1e10 else "%.1f GB" % (n / 1e9)


def look(url, api_key=""):
    """What is at this address: {"version", "models": [{"id", "note",
    "loaded"}]}, the loaded models first. RuntimeError when it can't be
    reached, wants a token, or isn't Ollama."""
    url = url.rstrip("/")
    told = _ask(url + "/api/version", api_key)
    tags = _ask(url + "/api/tags", api_key) if isinstance(told, dict) and "version" in told else None
    if not isinstance(tags, dict) or not isinstance(tags.get("models"), list):
        raise RuntimeError("Something answers at %s, but it isn't Ollama. For llama-server, "
                           "LM Studio and others, pick My own server." % url)
    try:                        # what it has in memory now answers at once
        ps = _ask(url + "/api/ps", api_key, timeout=3.0)
        loaded = {m.get("name") for m in ps["models"] if isinstance(m, dict)}
    except (RuntimeError, TypeError, KeyError):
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
    return {"version": str(told["version"])[:40],
            "models": sorted(out.values(), key=lambda m: (not m["loaded"], m["id"].lower()))}
