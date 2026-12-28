"""Online services as the LLM behind Enhance, Describe and Story.

OpenRouter, ChatGPT, Gemini and Claude by name, and Other for any more that
speak the OpenAI chat API. Each keeps its own model name and API key. Picking
one never touches the setup of the user's own server.

What differs from a server of the user's own:
  - Prompts and pictures leave the computer. The panel says so.
  - Sampling settings and the seed are not sent. Several services refuse
    them, and the ones in the panel are tuned for local models.
  - Many online models always think, and that counts toward the length of the
    answer, so there is always room for it (nexus_llm.answer_room). With
    Thinking off they are asked to think as little as they can.
  - Which settings a model takes differs from one to the next. When a service
    refuses one and says which, the request is changed and sent again, and
    what worked is kept for that model until ComfyUI closes.
  - They can be busy. One that says so, or breaks off, is asked again twice.

Standard library only.
"""

import base64
import http.client
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request

log = logging.getLogger("h3_motion_context")

# id: its name in the panel and the address its requests go under
SERVICES = {
    "openrouter": {"name": "OpenRouter", "url": "https://openrouter.ai/api/v1"},
    "openai": {"name": "ChatGPT", "url": "https://api.openai.com/v1"},
    "gemini": {"name": "Gemini",
               "url": "https://generativelanguage.googleapis.com/v1beta/openai"},
    "claude": {"name": "Claude", "url": "https://api.anthropic.com/v1"},
    "other": {"name": "The service", "url": ""},
}
DEFAULT = "openrouter"
CLAUDE_VERSION = "2023-06-01"
# how hard to think, first choice first; None leaves the setting out
EFFORTS = {False: ("none", "minimal", "low", None), True: ("high", None)}
GEMINI_EFFORTS = {False: ("none", "low", None), True: ("high", None)}
CLAUDE_EFFORTS = {False: ("low", None), True: ("high", None)}
TRIES = 8
WAITS = (5.0, 20.0)     # seconds before asking a busy service again
LONGEST_WAIT = 60.0     # one that wants more than this isn't waited for
# seconds without a word before an answer counts as lost, with Thinking off
# and on (some services say nothing while the model thinks), and when all
# that comes is "still in the queue"
SILENCE = {False: 120.0, True: 180.0}
QUEUED = 180.0
BUSY = frozenset((408, 500, 502, 503, 504, 520, 521, 522, 523, 524, 529))
# out of credit, not merely asked too often (ChatGPT's is a quota "exceeded";
# Gemini words its free limits the same way, so it isn't told apart there)
_UNPAID = {"openai": re.compile(r"insufficient|current quota", re.I)}
_NO_CREDIT = re.compile(r"insufficient|more credits", re.I)
LEAST = 256             # an answer is never asked for shorter than this
# models a list may hold that don't write text
_NOT_CHAT = re.compile(r"embed|tts|whisper|dall-e|image|imagen|audio|realtime|moderation|"
                       r"transcri|sora|veo|lyria|aqa|davinci|babbage|live", re.I)

_LEARNED = {}           # (address, model, thinking) -> what worked
_LOCK = threading.Lock()


def clean_id(v):
    return v if isinstance(v, str) and v in SERVICES else DEFAULT


def address(setup):
    """The address requests go under for this setup, or "" when Other has
    none that can be used. ValueError says what is wrong with it."""
    sid = clean_id(setup.get("service"))
    if sid != "other":
        return SERVICES[sid]["url"]
    text = str(setup.get("service_url") or "").strip()
    if not text:
        return ""
    from .nexus_llm import server_address
    text = re.sub(r"/chat/completions/?$", "", text)
    if "://" not in text:
        text = "https://" + text
    if not text.lower().startswith("https://"):
        raise ValueError("An online service's address starts with https://. For a "
                         "server on your own network, use My own server.")
    base = server_address(text)
    path = text.split("://", 1)[1].rstrip("/").partition("/")[2]
    # server_address leaves out a closing /v1; a bare name gets one too
    return base + "/v1" if not path or path.split("/")[-1] == "v1" else base


def _headers(sid, key):
    """Sent to the address the key was saved for and never to another one
    it redirects to."""
    if sid == "claude":
        out = {"anthropic-version": CLAUDE_VERSION}
        if key:
            out["x-api-key"] = key
        return out
    return {"Authorization": "Bearer " + key} if key else {}


def _request(sid, url, key, body=None):
    req = urllib.request.Request(
        url, data=None if body is None else json.dumps(body).encode("utf-8"),
        headers={} if body is None else {"Content-Type": "application/json"},
        method="GET" if body is None else "POST")
    for k, v in _headers(sid, key).items():
        req.add_unredirected_header(k, v)
    return req


def _picture(data, claude):
    mime = "image/jpeg" if bytes(data[:2]) == b"\xff\xd8" else "image/png"
    text = base64.b64encode(bytes(data)).decode("ascii")
    if claude:
        return {"type": "image", "source": {"type": "base64", "media_type": mime, "data": text}}
    return {"type": "image_url", "image_url": {"url": "data:%s;base64,%s" % (mime, text)}}


def _content(user, images, labels, claude):
    if not images:
        return user
    if not labels:
        return [{"type": "text", "text": user}] + [_picture(b, claude) for b in images]
    parts = []
    for label, b in zip(labels, images):
        parts += [{"type": "text", "text": label + ":"}, _picture(b, claude)]
    return parts + [{"type": "text", "text": user}]


def _body(sid, system, user, images, labels, model, how):
    """One request, with the settings in `how`."""
    claude = sid == "claude"
    content = _content(user, images, labels, claude)
    body = {"model": model, how["length"]: how["room"]}
    if claude:
        body.update(system=system, messages=[{"role": "user", "content": content}])
    else:
        body.update(messages=[{"role": "system", "content": system},
                                            {"role": "user", "content": content}])
    body["stream"] = how["stream"]
    if how["stream"] and how["count"]:
        body["stream_options"] = {"include_usage": True}
    effort = how["efforts"][0]
    if effort is not None:
        if claude:
            body["output_config"] = {"effort": effort}
        elif sid == "openrouter":
            body["reasoning"] = {"effort": effort}
        else:
            body["reasoning_effort"] = effort
    return body


def _change(how, said):
    """`how` changed the way a refusal asks for, or None when it is about
    something else."""
    text = said.lower()
    if how["count"] and "stream_options" in text:
        return dict(how, count=False)
    if how["stream"] and re.search(r"\bstream(ing)?\b", text):
        return dict(how, stream=False)
    if len(how["efforts"]) > 1 and re.search(r"effort|reasoning|thinking|output_config", text):
        return dict(how, efforts=how["efforts"][1:])
    if re.search(r"max_(completion_)?tokens|output tokens|completion tokens|context length", text):
        other = "max_completion_tokens" if how["length"] == "max_tokens" else "max_tokens"
        if other in text and not how["swapped"] and "instead" in text:
            return dict(how, length=other, swapped=True)
        # "at most 8192": the largest number named that is below what was asked
        fits = [n for n in (int(x.replace(",", "")) for x in re.findall(r"\d[\d,]*\d", text))
                if LEAST <= n < how["room"]]
        if fits:
            return dict(how, room=max(fits))
        if not how["swapped"] and how["length"] in text and re.search(
                r"unsupported|not supported|unrecognized|unknown|unexpected", text):
            return dict(how, length=other, swapped=True)
    return None


class _Refused(Exception):
    """A service's refusal: its code, what it said, how long it asks to wait
    (or None), and who refused when that is not the service itself."""

    def __init__(self, code, said="", wait=None, who=""):
        super().__init__(said)
        self.code, self.said, self.wait, self.who = code, said, wait, who
        self.silent = False


# Claude names its errors inside an answer instead of numbering them
_NAMED = {"overloaded_error": 529, "rate_limit_error": 429, "api_error": 500, "timeout_error": 504,
          "authentication_error": 401, "permission_error": 403, "billing_error": 402,
          "not_found_error": 404, "invalid_request_error": 400}


def _refusal(told, code=None, wait=None):
    """The _Refused in an error answer, or in an error inside a good one."""
    if isinstance(told, list) and told:         # Gemini wraps it in a list
        told = told[0]
    err = told.get("error") if isinstance(told, dict) else None
    err = err if isinstance(err, dict) else {}
    if code is None:
        code = err.get("code")
        if isinstance(code, bool) or not isinstance(code, int):
            code = _NAMED.get(err.get("type"), 502)
    more = err.get("metadata") if isinstance(err.get("metadata"), dict) else {}
    who = more.get("provider_name")
    if not isinstance(who, str):
        who = "its provider" if "provider returned error" in str(err.get("message") or "").lower() else ""
    said = _error_text(told)
    if wait is None:                    # Gemini says it in words
        m = re.search(r"retry in ([\d.]+) ?s", said)
        wait = float(m.group(1)) if m and m.group(1).count(".") < 2 and m.group(1) != "." else None
    return _Refused(code, said, wait, who[:60])


def _http_refusal(e):
    try:
        told = json.loads(e.read(65536).decode("utf-8", "replace"))
    except Exception:
        told = {}
    try:
        wait = max(0.0, float(e.headers.get("Retry-After")))
    except (TypeError, ValueError, AttributeError):
        wait = None
    return _refusal(told, e.code, wait)


def _error_text(told):
    if isinstance(told, list) and told:         # Gemini wraps it in a list
        told = told[0]
    err = told.get("error", told) if isinstance(told, dict) else told
    if not isinstance(err, dict):
        return " ".join(err.split())[:600] if isinstance(err, str) else ""
    parts = [err.get("message")]
    more = err.get("metadata")
    if isinstance(more, dict):
        parts.append(more.get("raw"))
    return " ".join(" ".join(p for p in parts if isinstance(p, str)).split())[:600]


def _explain(sid, no, model, key, images, tried=1):
    """A refused request in the panel's words."""
    name, code, said = SERVICES[sid]["name"], no.code, no.said
    tail = (" (%s.)" if no.silent else " (It said: %s)") % said if said else ""
    again = " Nexus asked %d times." % tried if tried > 1 else ""
    if code in (401, 403) and not re.search(r"model|region|moderat|country", said, re.I):
        return "%s %s. Set it under Enhancer, Online service.%s" % (
            name, "did not accept the API key" if key else "asks for an API key", tail)
    if _unpaid(sid, no):
        return ("%s says there isn't enough credit for this. Add credit there, or set a "
                "lower Longest answer.%s" % (name, tail))
    if code == 429 and (no.who or "upstream" in said.lower()):
        return ("%s is busy for everyone right now. That is a limit its users share, not "
                "yours.%s Try again later, or pick another model.%s" % (model, again, tail))
    if code == 429:
        return ("Your limit at %s was reached.%s Wait a while, or pick another model.%s"
                % (name, again, tail))
    if code == 404 and not images:
        return "%s has no model called %s. Press Find models under Enhancer.%s" % (name, model, tail)
    if images and re.search(r"image|vision|multimodal", said, re.I) and code not in BUSY:
        return "%s can't see pictures. Pick a model that can.%s" % (model, tail)
    if code in BUSY and no.who:
        return ("%s is having trouble at %s, the company running it for %s (error %s).%s Try "
                "again later, or pick another model.%s"
                % (model, no.who, name, code, again, tail)).replace(
                    "at its provider, the company running it", "at the company running it")
    if code in BUSY:
        return ("%s is too busy or slow for %s right now (error %s).%s Try again later, or pick "
                "another model.%s" % (name, model, code, again, tail))
    return "%s answered with an error (%s): %s" % (name, code, said or "it didn't say why.")


def _unpaid(sid, no):
    return no.code == 402 or no.code == 429 and bool(_UNPAID.get(sid, _NO_CREDIT).search(no.said))


def _worth_retrying(sid, no):
    """Whether asking again soon may help."""
    if no.wait is not None and no.wait > LONGEST_WAIT:
        return False
    if no.code == 429 and (_unpaid(sid, no) or re.search(r"per.?day|daily", no.said, re.I)):
        return False
    return no.code in BUSY or no.code == 429


def _pause(seconds, cancelled):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        _check(cancelled)
        time.sleep(min(0.25, max(0.0, end - time.monotonic())))
    _check(cancelled)


def _check(cancelled):
    if cancelled is not None and cancelled():
        raise RuntimeError("Stopped.")


# ---------------------------------------------------------------------------
# Reading an answer while it is written
# ---------------------------------------------------------------------------

def _events(r, deadline, cancelled, most):
    """The JSON objects of an event stream, then None when it ended the way
    it should."""
    size, heard = 0, time.monotonic()
    while True:
        line = r.readline(1 << 20)
        _check(cancelled)
        if not line:
            return
        if line.startswith(b"data:"):
            heard = time.monotonic()
        elif time.monotonic() - heard > QUEUED:
            raise _silent("It was still waiting in a queue")
        size += len(line)
        if size > most or time.monotonic() > deadline:
            raise _Refused(504, "the answer took too long", float("inf"))
        line = line.strip()
        if not line.startswith(b"data:"):
            continue                    # event names, and "still working" notes
        text = line[5:].strip()
        if text == b"[DONE]":
            yield None
            return
        try:
            ev = json.loads(text.decode("utf-8"))
        except ValueError:
            continue
        if isinstance(ev, dict):
            yield ev


def _silent(why):
    no = _Refused(504, why)
    no.silent = True
    return no


def _read(sid, r, timeout, cancelled, most, tell):
    """A whole answer, as if it had come in one piece."""
    if "event-stream" not in str(r.headers.get("Content-Type") or "").lower():
        return json.loads(r.read(most).decode("utf-8"))
    text, declined, end, usage, done = [], [], None, {}, False
    writing = False
    for ev in _events(r, time.monotonic() + timeout, cancelled, most):
        if not writing and any(text):
            writing = True
            tell("%s is writing" % SERVICES[sid]["name"])
        if ev is None:
            done = True
            break
        if ev.get("error"):
            raise _refusal(ev)
        if sid == "claude":
            kind = ev.get("type")
            if kind == "message_start":
                usage.update((ev.get("message") or {}).get("usage") or {})
            elif kind == "content_block_delta":
                text.append((ev.get("delta") or {}).get("text") or "")
            elif kind == "message_delta":
                end = (ev.get("delta") or {}).get("stop_reason") or end
                usage.update(ev.get("usage") or {})
            elif kind == "message_stop":
                done = True
            continue
        if isinstance(ev.get("usage"), dict):
            usage = ev["usage"]
        for choice in (ev.get("choices") or [])[:1]:
            delta = choice.get("delta") or {}
            if isinstance(delta.get("content"), str):
                text.append(delta["content"])
            if isinstance(delta.get("refusal"), str):
                declined.append(delta["refusal"])
            end = choice.get("finish_reason") or end
    if not done and end is None:
        raise _Refused(502, "the answer broke off")
    if sid == "claude":
        return {"content": [{"type": "text", "text": "".join(text)}], "stop_reason": end, "usage": usage}
    return {"choices": [{"message": {"content": "".join(text), "refusal": "".join(declined)},
                         "finish_reason": end}], "usage": usage}


def _answer(sid, data, timings):
    """(text, why it ended: "", "cut" or "declined") of an answer."""
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    if sid == "claude":
        text = "".join(b.get("text") or "" for b in data["content"]
                       if isinstance(b, dict) and b.get("type") == "text")
        end = {"max_tokens": "cut", "model_context_window_exceeded": "cut",
               "refusal": "declined"}.get(data.get("stop_reason"), "")
        read, wrote = usage.get("input_tokens"), usage.get("output_tokens")
    else:
        choice = data["choices"][0]
        msg = choice.get("message") or {}
        text = msg.get("content") or ""
        if isinstance(text, list):
            text = "".join(p.get("text") or "" for p in text if isinstance(p, dict))
        end = {"length": "cut", "content_filter": "declined"}.get(choice.get("finish_reason"), "")
        if msg.get("refusal") and not text:
            end = "declined"
        read, wrote = usage.get("prompt_tokens"), usage.get("completion_tokens")
    if timings is not None and isinstance(read, int) and isinstance(wrote, int):
        timings.update(prompt_n=read, predicted_n=wrote)
    return text, end


def chat(sid, url, system, user, images=(), labels=None, max_tokens=4096, model="",
         timeout=600.0, thinking=False, timings=None, api_key="", cut_off=RuntimeError,
         cancelled=None, tell=None):
    """One request to a service. Returns the reply text, uncleaned. cut_off:
    the error to raise when the answer ran into its length limit. cancelled:
    asked now and then whether the user stopped it. tell: hears in a few
    words what is going on.

    The answer is read while it is written: a service, or something on the
    way there, may give up on a request that stays silent until a long
    answer is done. One that is busy or breaks off is asked again."""
    name = SERVICES[sid]["name"]
    claude, thinking = sid == "claude", bool(thinking)
    learned = (url, model, thinking)
    with _LOCK:
        how = _LEARNED.get(learned)
    how = dict(how or {
        "efforts": (CLAUDE_EFFORTS if claude else GEMINI_EFFORTS if sid == "gemini" else EFFORTS)[thinking],
        "length": "max_completion_tokens" if sid == "openai" else "max_tokens",
        "swapped": False, "most": None, "stream": True, "count": not claude}, room=int(max_tokens))
    if how["most"]:
        how["room"] = min(how["room"], how["most"])
    where = url + ("/messages" if claude else "/chat/completions")
    tell = tell or (lambda text: None)
    changes, asked, silent = 0, 1, 0
    while True:
        _check(cancelled)
        tell("waiting for %s%s" % (name, ", try %d of %d" % (asked, len(WAITS) + 1) if asked > 1 else ""))
        body = _body(sid, system, user, images, labels, model, how)
        try:
            data = _ask(sid, name, url, where, api_key, body, timeout, cancelled, tell,
                        SILENCE[thinking])
        except _Refused as no:
            new = _change(how, no.said) if no.code in (400, 422) and changes < TRIES - 1 else None
            if new is not None:
                changes += 1
                log.info("[Nexus] %s doesn't take a setting for %s, asking again without it: %s",
                         name, model, no.said[:200])
                if new["room"] < how["room"]:
                    new["most"] = new["room"]
                how = new
                continue
            if no.code not in (400, 422):
                with _LOCK:             # the settings were fine
                    _LEARNED[learned] = how
            silent += no.silent
            # one that says nothing takes minutes to give up on: once more only
            if asked > len(WAITS) or silent > 1 or not _worth_retrying(sid, no):
                raise RuntimeError(_explain(sid, no, model, api_key, images, asked)) from None
            wait = max(WAITS[asked - 1], no.wait or 0)
            log.info("[Nexus] %s is busy for %s (error %s: %s). Asking again in %d s, try %d of %d.",
                     no.who or name, model, no.code, no.said[:200], round(wait), asked + 1, len(WAITS) + 1)
            tell("%s is busy, asking again in %d s" % (no.who or name, round(wait)))
            _pause(wait, cancelled)
            asked += 1
            continue
        break
    try:
        text, end = _answer(sid, data, timings)
    except (KeyError, IndexError, TypeError, AttributeError):
        raise RuntimeError("%s sent an answer Nexus could not read." % name) from None
    with _LOCK:
        _LEARNED[learned] = how
    if end == "declined":
        raise RuntimeError("%s declined to write this. Change the prompt, or use another "
                           "model for it." % name)
    if end == "cut":
        raise cut_off("The answer from %s was cut off. A higher Longest answer under "
                      "Enhancer may help." % name)
    return text


def _ask(sid, name, url, where, api_key, body, timeout, cancelled, tell, silence):
    """Send one request and read its answer, or _Refused."""
    from . import nexus_llm as llm
    try:
        with llm._open(_request(sid, where, api_key, body),
                       min(timeout, silence) if body.get("stream") else timeout) as r:
            data = _read(sid, r, timeout, cancelled, llm.ANSWER_BYTES, tell)
    except urllib.error.HTTPError as e:
        if 300 <= e.code < 400:
            raise RuntimeError("The service at %s sends requests on to another address. "
                               "Type that one instead." % url) from None
        raise _http_refusal(e) from None
    except ValueError:
        raise RuntimeError("%s sent an answer Nexus could not read." % name) from None
    except TimeoutError:
        raise _silent("No answer came for %d seconds" % silence) from None
    except (ConnectionResetError, http.client.HTTPException) as e:
        raise _Refused(504, "no answer (%s)" % (str(e) or e.__class__.__name__)) from None
    except (urllib.error.URLError, OSError) as e:
        raise RuntimeError("Could not reach %s (%s)." % (name, e)) from None
    if isinstance(data, dict) and data.get("error"):
        raise _refusal(data)            # OpenRouter can put one in a good answer
    return data


def _facts(row):
    """What OpenRouter says of a model: (free, sees pictures)."""
    price = row.get("pricing") if isinstance(row.get("pricing"), dict) else {}
    try:
        free = float(price["prompt"]) == 0 and float(price["completion"]) == 0
    except (KeyError, TypeError, ValueError):
        free = False
    kinds = row.get("architecture") if isinstance(row.get("architecture"), dict) else {}
    return free, "image" in (kinds.get("input_modalities") or ())


def models(sid, url, api_key=""):
    """The service's models that write text, for the panel: [{"id", "note"}],
    and for OpenRouter "free" and "sees" too, the free ones first."""
    from . import nexus_llm as llm
    name = SERVICES[sid]["name"]
    try:
        with llm._open(_request(sid, url + "/models" + ("?limit=1000" if sid == "claude" else ""),
                                api_key), 20) as r:
            data = json.loads(r.read(llm.ANSWER_BYTES).decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code in (404, 405):
            raise RuntimeError("%s doesn't list its models. Type the name instead." % name) from None
        raise RuntimeError(_explain(sid, _http_refusal(e), "its list of models", api_key, ())) from None
    except ValueError:
        raise RuntimeError("%s sent a list Nexus could not read." % name) from None
    except (urllib.error.URLError, OSError) as e:
        raise RuntimeError("Could not reach %s (%s)." % (name, e)) from None
    rows = data.get("data") if isinstance(data, dict) else data
    out = {}
    for row in rows if isinstance(rows, list) else ():
        mid = row.get("id") if isinstance(row, dict) else None
        if not isinstance(mid, str) or not 0 < len(mid) <= 200:
            continue
        mid = mid[7:] if mid.startswith("models/") else mid
        if sid in ("openai", "gemini") and _NOT_CHAT.search(mid):
            continue
        out[mid] = {"id": mid, "note": ""}
        if sid == "openrouter":
            free, sees = _facts(row)
            out[mid].update(free=free, sees=sees, note=", ".join(
                ["free"] * free + ["sees pictures" if sees else "text only"]))
    return sorted(out.values(), key=lambda m: (not m.get("free"), m["id"].lower()))[:3000]
