"""Claude as the LLM behind the enhancer, the captions and Story.

Claude is a server of your own whose address is https://api.anthropic.com:
under Enhancer, Cloud services, Claude, With an API key sets that address,
and asks for an Anthropic API key and a Claude model name (empty:
claude-opus-5-6). Nothing is loaded on this computer, so there is no memory
to make room for and nothing to unload before a render. (The other way to
ask Claude, and the way Codex and Grok are asked, is the service's own
program: nexus_cloud.py.)

Requests go through Anthropic's own Python package, which is not part of
ComfyUI: install it into ComfyUI's Python with `pip install anthropic`. It
is imported only when a request is made, so everything else works without
it.

What differs from a local model:
  - Claude always thinks before it answers. The panel's Thinking switch
    sets how hard: off is medium effort, on is high.
  - Temperature, the other sampling settings and the seed are not sent:
    current Claude models refuse them.
  - Thinking counts toward the answer's length, so an answer gets at least
    ANSWER_TOKENS of room whatever the panel asked for.
  - Claude can decline a request. Where Anthropic offers it, the request is
    then retried on the model Anthropic recommends for that case; an
    answer that is still declined is reported as such.

The API key is the one saved for this address under Enhancer. Without one,
the package looks for ANTHROPIC_API_KEY (or an `ant auth login` profile) on
the computer ComfyUI runs on.
"""

import base64
import inspect
import logging
import re
import time
import urllib.parse

log = logging.getLogger("h3_motion_context")

ADDRESS = "https://api.anthropic.com"
HOST = "api.anthropic.com"
MODEL = "claude-opus-5-6"
ANSWER_TOKENS = 16000
EFFORT = {False: "medium", True: "high"}
# models from before effort could be set: it is left out for them
_NO_EFFORT = re.compile(r"^claude-(3|haiku-4|sonnet-4-[05]|opus-4-[01])\b")
# a declined request is retried on Anthropic's recommended model, for the
# models that offer it
FALLBACK_BETA = "server-side-fallback-2026-07-01"
FALLBACK_MODELS = frozenset((
    "claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-6", "claude-opus-5-5",
    "claude-opus-5", "claude-sonnet-5-6", "claude-sonnet-5-5"))
INSTALL = ("Claude needs Anthropic's Python package. Install it into ComfyUI's "
           "Python (pip install anthropic) and restart ComfyUI.")


def is_claude(url):
    """Whether a server address is Anthropic's API. Only https to the one
    host counts, so a key saved for Claude is never sent anywhere else."""
    text = str(url or "").strip()
    try:
        u = urllib.parse.urlsplit(text if "://" in text else "https://" + text)
        port = u.port
    except ValueError:
        return False
    return (u.scheme.lower() == "https" and (u.hostname or "").lower() == HOST
            and port in (None, 443))


def image_block(data):
    """One picture as Claude takes it. JPEG and PNG are what Nexus sends."""
    kind = "image/jpeg" if bytes(data[:2]) == b"\xff\xd8" else "image/png"
    return {"type": "image", "source": {
        "type": "base64", "media_type": kind,
        "data": base64.standard_b64encode(bytes(data)).decode("ascii")}}


def content(user, images=(), labels=None):
    """The user message: each picture after its label when there are
    labels, else the text and then the pictures (as nexus_llm sends them)."""
    if images and labels:
        parts = []
        for lab, b in zip(labels, images):
            parts += [{"type": "text", "text": lab + ":"}, image_block(b)]
        return parts + [{"type": "text", "text": user}]
    if images:
        return [{"type": "text", "text": user}] + [image_block(b) for b in images]
    return user


def request(system, user, images=(), labels=None, max_tokens=ANSWER_TOKENS,
            model="", thinking=False):
    """The arguments of one Messages request."""
    model = (model or "").strip() or MODEL
    args = {
        "model": model,
        "max_tokens": max(int(max_tokens or 0), ANSWER_TOKENS),
        # the system prompt is the same from one request to the next, so it
        # is marked for caching; a short one is simply not cached
        "system": [{"type": "text", "text": system,
                    "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": content(user, images, labels)}],
    }
    if not _NO_EFFORT.match(model):
        args["output_config"] = {"effort": EFFORT[bool(thinking)]}
    return args


def _takes(fn, name):
    """Whether a function of the package has this argument."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind is p.VAR_KEYWORD for p in params.values())


def _send(client, args):
    """The finished message. Streamed, so a long answer cannot run into a
    request timeout; the package puts the pieces together."""
    if args["model"] in FALLBACK_MODELS:
        if _takes(client.beta.messages.stream, "fallbacks"):
            with client.beta.messages.stream(
                    betas=[FALLBACK_BETA], fallbacks="default", **args) as stream:
                return stream.get_final_message()
        # a package from before fallbacks: asked without
        log.info("[Nexus] This anthropic package is too old for fallbacks; "
                 "asking Claude without. Updating it adds them.")
    with client.messages.stream(**args) as stream:
        return stream.get_final_message()


def chat(system, user, images=(), labels=None, max_tokens=ANSWER_TOKENS,
         model="", timeout=600.0, thinking=False, timings=None, api_key="",
         cut_off=RuntimeError):
    """One request to Claude. Returns the reply text, uncleaned. cut_off:
    the error to raise when the answer ran into its length limit. timings:
    a dict filled with the tokens read and written, in llama-server's own
    words, for the log."""
    try:
        import anthropic
    except ImportError:
        raise RuntimeError(INSTALL) from None
    args = request(system, user, images, labels, max_tokens, model, thinking)
    no_key = ("Claude asks for an API key. Set an Anthropic API key under Enhancer, "
              "Claude, or ANTHROPIC_API_KEY on the computer ComfyUI runs on.")
    t0 = time.time()
    try:
        # the address is given, so the key goes to Anthropic and nowhere
        # an environment variable might point
        client = anthropic.Anthropic(api_key=api_key or None, base_url=ADDRESS,
                                     timeout=float(timeout))
        msg = _send(client, args)
    except anthropic.AuthenticationError:
        raise RuntimeError("Claude did not accept the API key. Set an Anthropic API "
                           "key under Enhancer, Claude." if api_key else no_key)
    except anthropic.PermissionDeniedError as e:
        raise RuntimeError("This API key may not use %s (%s)." % (args["model"], _said(e)))
    except anthropic.NotFoundError:
        raise RuntimeError("Claude has no model called %s. Check the model name "
                           "under Enhancer." % args["model"])
    except anthropic.RateLimitError:
        raise RuntimeError("Claude's rate limit was reached. Try again in a moment.")
    except anthropic.APIStatusError as e:
        raise RuntimeError("Claude answered with an error (%s): %s"
                           % (getattr(e, "status_code", "") or "stream", _said(e)))
    except anthropic.APIConnectionError as e:
        raise RuntimeError("Could not reach Claude at %s (%s)." % (ADDRESS, e))
    except anthropic.AnthropicError as e:
        raise RuntimeError("Claude could not be asked: %s" % e)
    except TypeError as e:
        # no key anywhere: the package stops before it sends anything
        if "authentication" not in str(e).lower():
            raise
        raise RuntimeError(no_key) from None
    seconds = max(time.time() - t0, 1e-3)
    usage = getattr(msg, "usage", None)
    if timings is not None and usage is not None:
        read = sum(int(getattr(usage, k, 0) or 0) for k in (
            "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        wrote = int(getattr(usage, "output_tokens", 0) or 0)
        timings.update(prompt_n=read, predicted_n=wrote,
                       predicted_per_second=wrote / seconds)
    if msg.stop_reason == "refusal":
        details = getattr(msg, "stop_details", None)
        why = getattr(details, "category", None) or ""
        raise RuntimeError("Claude declined to write this%s. Change the prompt, "
                           "or use another LLM for it."
                           % (" (%s)" % why if why else ""))
    if msg.stop_reason == "max_tokens":
        raise cut_off("Claude's answer was cut off. A higher Longest answer "
                      "under Enhancer may help.")
    return "".join(b.text for b in msg.content if b.type == "text")


def _said(e):
    """What an API error says, in one short line."""
    text = str(getattr(e, "message", "") or e)
    return " ".join(text.split())[:400]
