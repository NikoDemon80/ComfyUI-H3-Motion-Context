"""Claude as the enhancer's LLM (nexus_claude.py, and the way nexus_llm.py
hands requests to it), against a stand-in for Anthropic's package: nothing
is sent anywhere and no key is needed. No torch.

    python tests/_nexus_claude_test.py
"""

import os
import sys
import types

_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []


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
    return (importlib.import_module("h3mc.nexus_claude"),
            importlib.import_module("h3mc.nexus_llm"))


class Block:
    def __init__(self, type, text=""):
        self.type, self.text = type, text


class Usage:
    input_tokens, cache_read_input_tokens = 100, 900
    cache_creation_input_tokens, output_tokens = 0, 50


class Message:
    def __init__(self, text="A prompt.", stop_reason="end_turn", category=None):
        self.content = [Block("thinking"), Block("text", text)]
        self.stop_reason, self.usage = stop_reason, Usage()
        self.stop_details = types.SimpleNamespace(category=category) if category else None


class Stream:
    def __init__(self, fake, args):
        self.fake, self.args = fake, args

    def __enter__(self):
        if self.fake.error:
            raise self.fake.error
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.fake.reply


class FakeAnthropic(types.ModuleType):
    """What nexus_claude uses of the anthropic package. calls: every
    request as (which endpoint, its arguments)."""

    def __init__(self):
        super().__init__("anthropic")
        fake = self
        self.calls, self.clients = [], []
        self.reply, self.error, self.old = Message(), None, False

        class AnthropicError(Exception):
            pass

        class APIStatusError(AnthropicError):
            def __init__(self, message="", status_code=500):
                super().__init__(message)
                self.message, self.status_code = message, status_code

        class APIConnectionError(AnthropicError):
            pass

        for name in ("AuthenticationError", "PermissionDeniedError", "NotFoundError",
                     "RateLimitError", "BadRequestError"):
            setattr(self, name, type(name, (APIStatusError,), {}))
        self.AnthropicError, self.APIStatusError = AnthropicError, APIStatusError
        self.APIConnectionError = APIConnectionError

        class Messages:
            def __init__(self, beta):
                self.beta = beta

            def stream(self, **args):
                fake.calls.append(("beta" if self.beta else "messages", args))
                return Stream(fake, args)

        class OldBeta:
            """The beta endpoint of a package from before fallbacks."""

            def stream(self, *, model, max_tokens, system, messages, output_config=None, betas=None):
                raise AssertionError("an old package must not be asked for fallbacks")

        class Anthropic:
            def __init__(self, **kw):
                fake.clients.append(kw)
                self.messages = Messages(False)
                self.beta = types.SimpleNamespace(messages=OldBeta() if fake.old else Messages(True))

        self.Anthropic = Anthropic


def main():
    claude, llm = load()

    for url in ("https://api.anthropic.com", "api.anthropic.com", "https://API.Anthropic.com/v1/",
                "https://api.anthropic.com:443"):
        check("Claude's address: " + url, claude.is_claude(url))
    for url in ("http://api.anthropic.com", "https://api.anthropic.com.evil.test",
                "https://evil.test/api.anthropic.com", "https://api.anthropic.com:8443",
                "https://user@evil.test", "http://127.0.0.1:8080", "", None):
        check("not Claude's: %s" % url, not claude.is_claude(url))

    # without the package
    sys.modules["anthropic"] = None
    check("no package: says how to install",
          "pip install anthropic" in raises(llm.chat, claude.ADDRESS, "sys", "hi"))

    fake = FakeAnthropic()
    sys.modules["anthropic"] = fake
    told = {}
    got = llm.chat(claude.ADDRESS, "system text", "user text", max_tokens=3072,
                   temperature=0.2, sampling={"top_p": 0.9, "top_k": 40}, seed=7,
                   thinking=False, api_key="sk-test", timings=told)
    where, args = fake.calls[-1]
    check("reply text, without the thinking", got == "A prompt.", got)
    check("default model", args["model"] == "claude-opus-5-6", args["model"])
    check("declines are retried where offered", where == "beta" and args["betas"] == [claude.FALLBACK_BETA]
          and args["fallbacks"] == "default", (where, args.get("fallbacks")))
    check("no sampling, seed or thinking setting sent",
          not {"temperature", "top_p", "top_k", "seed", "thinking"} & set(args), sorted(args))
    check("thinking off is medium effort", args["output_config"] == {"effort": "medium"})
    check("room for the thinking", args["max_tokens"] == claude.ANSWER_TOKENS, args["max_tokens"])
    check("system prompt sent, marked for caching", args["system"][0]["text"] == "system text"
          and args["system"][0]["cache_control"] == {"type": "ephemeral"})
    check("plain text message", args["messages"] == [{"role": "user", "content": "user text"}])
    check("key goes to Anthropic's address only", fake.clients[-1]["api_key"] == "sk-test"
          and fake.clients[-1]["base_url"] == "https://api.anthropic.com", fake.clients[-1])
    check("tokens for the log", told["prompt_n"] == 1000 and told["predicted_n"] == 50
          and told["predicted_per_second"] > 0, told)

    llm.chat(claude.ADDRESS, "s", "u", model="claude-haiku-5-5", thinking=True, max_tokens=40000)
    where, args = fake.calls[-1]
    check("named model, asked plainly", where == "messages" and args["model"] == "claude-haiku-5-5"
          and "fallbacks" not in args, (where, args["model"]))
    check("thinking on is high effort", args["output_config"] == {"effort": "high"})
    check("a longer answer is kept", args["max_tokens"] == 40000)
    check("no key: left to the package", fake.clients[-1]["api_key"] is None)
    llm.chat(claude.ADDRESS, "s", "u", model="claude-haiku-4-5")
    check("older model: no effort sent", "output_config" not in fake.calls[-1][1])

    fake.old = True
    llm.chat(claude.ADDRESS, "s", "u")
    check("older package: asked without fallbacks", fake.calls[-1][0] == "messages"
          and "fallbacks" not in fake.calls[-1][1])
    fake.old = False

    png, jpg = b"\x89PNG\r\n\x1a\n" + b"0" * 8, b"\xff\xd8\xff" + b"0" * 8
    llm.chat(claude.ADDRESS, "s", "describe", images=[png, jpg], labels=["Picture 1", "Picture 2"])
    parts = fake.calls[-1][1]["messages"][0]["content"]
    check("labelled pictures in order", [p["type"] for p in parts] == ["text", "image", "text", "image", "text"]
          and parts[0]["text"] == "Picture 1:" and parts[-1]["text"] == "describe", parts)
    check("picture types", parts[1]["source"]["media_type"] == "image/png"
          and parts[3]["source"]["media_type"] == "image/jpeg" and parts[1]["source"]["type"] == "base64")
    llm.chat(claude.ADDRESS, "s", "describe", images=[png])
    parts = fake.calls[-1][1]["messages"][0]["content"]
    check("unlabelled: text, then pictures", [p["type"] for p in parts] == ["text", "image"])

    fake.reply = Message("```\nfenced\n```")
    check("code fence removed", llm.chat(claude.ADDRESS, "s", "u") == "fenced")
    fake.reply = Message(stop_reason="max_tokens")
    check("cut off is CutOff", raises(llm.chat, claude.ADDRESS, "s", "u").startswith("CutOff"))
    fake.reply = Message(stop_reason="refusal", category="cyber")
    said = raises(llm.chat, claude.ADDRESS, "s", "u")
    check("declined: said, with why", "declined" in said and "cyber" in said, said)
    fake.reply = Message("")
    check("empty answer", "empty" in raises(llm.chat, claude.ADDRESS, "s", "u"))
    fake.reply = Message()

    for err, want, key in ((fake.AuthenticationError("no", 401), "did not accept the API key", "k"),
                           (fake.AuthenticationError("no", 401), "ANTHROPIC_API_KEY", ""),
                           (fake.NotFoundError("no", 404), "no model called", "k"),
                           (fake.RateLimitError("slow", 429), "rate limit", "k"),
                           (fake.BadRequestError("bad thing", 400), "(400): bad thing", "k"),
                           (fake.APIConnectionError("offline"), "Could not reach Claude", "k"),
                           (fake.AnthropicError("something else"), "could not be asked", ""),
                           (TypeError("Could not resolve authentication method. Expected one of "
                                      "api_key, auth_token, or credentials to be set."),
                            "asks for an API key", "")):
        fake.error = err
        said = raises(llm.chat, claude.ADDRESS, "s", "u", api_key=key)
        check("error: " + want, said.startswith("RuntimeError") and want in said, said)
    fake.error = TypeError("some other mistake")
    check("another TypeError is not hidden", raises(llm.chat, claude.ADDRESS, "s", "u").startswith("TypeError"))
    fake.error = None

    # the setup: a server of your own at Claude's address
    cfg = llm.config({"own_server": True, "url": "https://api.anthropic.com/v1", "api_key": "sk-test",
                      "own_model": "claude-sonnet-5-6"})
    check("address accepted", llm.server_url(cfg) == "https://api.anthropic.com")
    check("model and key carried", cfg["model"] == "claude-sonnet-5-6" and cfg["api_key"] == "sk-test")
    asked = []
    real = llm._get
    llm._get = lambda *a, **k: asked.append(a) or (200, b"{}")
    try:
        check("Claude is never asked for Basalt's health", llm.basalt(cfg) is None
              and not llm.needs_room(cfg) and not llm.free_own_server(cfg) and not asked, asked)
    finally:
        llm._get = real
    n = len(fake.calls)
    check("another address is not Claude", "Could not reach" in raises(
        llm.chat, "http://127.0.0.1:9", "s", "u", timeout=2) and len(fake.calls) == n)

    print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
