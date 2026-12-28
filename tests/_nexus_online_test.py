"""Online services and Ollama as the LLM (nexus_online.py, and the way
nexus_llm.py and the saved settings use it), against a stand-in service on
this computer. Nothing is sent anywhere else. No torch.

    python tests/_nexus_online_test.py
"""

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_pkg = types.ModuleType("nxonline_pkg")
_pkg.__path__ = [_PKG_DIR]
sys.modules["nxonline_pkg"] = _pkg
# Run beside a real ComfyUI, this would find its folder_paths and with it the
# API keys saved on this computer. The test only ever uses its own folder.
sys.modules["folder_paths"] = None
import nxonline_pkg.nexus_llm as llm  # noqa: E402
import nxonline_pkg.nexus_online as online  # noqa: E402
import nxonline_pkg.nexus_presets as store  # noqa: E402

FAILS = []
HEARD = []              # (path, headers, body) of every request
SAY = {}                # what the stand-in answers: body -> (status, answer)
PNG, JPG = b"\x89PNG-picture", b"\xff\xd8-photo"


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


class Service(BaseHTTPRequestHandler):
    def answer(self, body):
        HEARD.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
        status, data = SAY["with"](body)
        if status == "silent":
            time.sleep(data)
            return
        streamed = isinstance(data, bytes)
        text = data if streamed else json.dumps(data).encode()
        self.send_response(status)
        if streamed:
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        if status == 302:
            self.send_header("Location", "/elsewhere")
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text)

    def do_GET(self):
        self.answer(None)

    def do_POST(self):
        self.answer(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

    def log_message(self, *a):
        pass


def said(text="Hello.", finish="stop", **msg):
    return 200, {"choices": [{"message": dict({"content": text}, **msg), "finish_reason": finish}],
                 "usage": {"prompt_tokens": 11, "completion_tokens": 7}}


def claude_said(text="Hello.", stop="end_turn"):
    return 200, {"content": [{"type": "thinking", "thinking": "hm"}, {"type": "text", "text": text}],
                 "stop_reason": stop, "usage": {"input_tokens": 11, "output_tokens": 7}}


def refuse(message, status=400, **more):
    return status, {"error": dict({"message": message}, **more)}


def ask(sid, answer, thinking=False, model="m", fresh=True, **k):
    """One request through nexus_llm.chat. What the service heard."""
    if fresh:
        online._LEARNED.clear()
    HEARD.clear()
    SAY["with"] = answer if callable(answer) else lambda body: answer
    k.setdefault("max_tokens", 16384)
    got = llm.chat(online.SERVICES[sid]["url"], "SYSTEM", "USER", model=model, api_key="sk-1",
                   thinking=thinking, service=sid, temperature=0.7, seed=5,
                   sampling={"top_p": 0.8, "top_k": 20}, **k)
    return got, [h[2] for h in HEARD]


def requests():
    for sid in online.SERVICES:
        claude = sid == "claude"
        told = {}
        got, sent = ask(sid, claude_said() if claude else said(), timings=told)
        body, (path, head, _) = sent[0], HEARD[0]
        check("%s: the answer and its token counts" % sid, got == "Hello."
              and told == {"prompt_n": 11, "predicted_n": 7}, (got, told))
        check("%s: only what services take is sent" % sid, set(body) <= {
            "model", "messages", "stream", "system", "max_tokens", "max_completion_tokens",
            "stream_options", "reasoning", "reasoning_effort", "output_config"}, sorted(body))
        check("%s: asks for the answer as it is written" % sid, body["stream"] is True
              and ("stream_options" in body) == (not claude))
        check("%s: where to, and with the key" % sid,
              path == ("/v1/messages" if claude else "/v1/chat/completions")
              and (head.get("x-api-key") == "sk-1" and head.get("anthropic-version") and "authorization" not in head
                   if claude else head.get("authorization") == "Bearer sk-1"), (path, head))
        system = body["system"] if claude else body["messages"][0]["content"]
        check("%s: system prompt and message" % sid, system == "SYSTEM"
              and body["messages"][-1] == {"role": "user", "content": "USER"}, body)
        ask(sid, claude_said() if claude else said(), images=[PNG, JPG], labels=["One", "Two"])
        parts = HEARD[0][2]["messages"][-1]["content"]
        kinds = [p["source"]["media_type"] if p["type"] == "image" else p["image_url"]["url"].split(";")[0][5:]
                 if p["type"] == "image_url" else p["text"] for p in parts]
        check("%s: pictures after their labels" % sid,
              kinds == ["One:", "image/png", "Two:", "image/jpeg", "USER"], kinds)
    effort = {"openrouter": lambda b: b["reasoning"]["effort"], "claude": lambda b: b["output_config"]["effort"]}
    for sid in online.SERVICES:
        ok = claude_said() if sid == "claude" else said()
        read = effort.get(sid, lambda b: b["reasoning_effort"])
        off, on = read(ask(sid, ok)[1][0]), read(ask(sid, ok, thinking=True)[1][0])
        check("%s: Thinking off and on" % sid, (off, on) == ("low" if sid == "claude" else "none", "high"), (off, on))
    check("ChatGPT gets the newer length setting", "max_completion_tokens" in ask("openai", said())[1][0])


def adapting():
    def always_thinks(body):
        e = body.get("reasoning_effort")
        return said() if e in ("low", "high") else refuse("Unsupported value: reasoning_effort does not support '%s'" % e)
    _, sent = ask("openai", always_thinks)
    check("a model that always thinks: asked for less until it agrees",
          [b.get("reasoning_effort") for b in sent] == ["none", "minimal", "low"], sent)
    _, sent = ask("openai", always_thinks, fresh=False)
    check("and what worked is kept", len(sent) == 1 and sent[0]["reasoning_effort"] == "low", sent)
    _, sent = ask("openai", always_thinks, model="another", fresh=False)
    check("for that model only", len(sent) == 3)

    _, sent = ask("openrouter", lambda b: said() if "reasoning" not in b else refuse(
        "Provider returned error", metadata={"raw": "reasoning is not supported by this model"}))
    check("a model that can't think: the setting is left out, as OpenRouter's provider says",
          "reasoning" not in sent[-1] and len(sent) == 4, len(sent))
    _, sent = ask("claude", lambda b: claude_said() if "output_config" not in b else refuse(
        "This model does not support the effort parameter."))
    check("an older Claude: no effort", len(sent) == 2 and "output_config" not in sent[1])

    _, sent = ask("other", lambda b: said() if "max_completion_tokens" in b else refuse(
        "Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens' instead."))
    check("the other length setting", len(sent) == 2 and sent[1]["max_completion_tokens"] == 16384
          and "max_tokens" not in sent[1], sent)
    _, sent = ask("openai", lambda b: said() if "max_tokens" in b else refuse(
        "Unrecognized request argument supplied: max_completion_tokens"))
    check("and back", len(sent) == 2)

    def short(body):
        return claude_said() if body["max_tokens"] <= 8192 else refuse(
            "max_tokens: %d > 8192, which is the maximum allowed number of output tokens for m" % body["max_tokens"])
    _, sent = ask("claude", short)
    check("a model with shorter answers: as long as it can", [b["max_tokens"] for b in sent] == [16384, 8192], sent)
    _, sent = ask("claude", short, fresh=False)
    check("kept as well", [b["max_tokens"] for b in sent] == [8192])
    _, sent = ask("claude", short, fresh=False, max_tokens=500)
    check("a shorter answer stays shorter", [b["max_tokens"] for b in sent] == [500])

    check("a refusal about something else isn't tried again",
          "bad thing" in raises(ask, "openai", refuse("bad thing")) and len(HEARD) == 1)
    wrong = raises(ask, "openai", refuse("reasoning_effort max_tokens 9000 8000 7000 6000 5000 4000"))
    check("it gives up in the end", "ChatGPT answered with an error" in wrong and len(HEARD) <= online.TRIES,
          (wrong, len(HEARD)))


def sse(*events, done=True):
    return 200, b"".join([b": OPENROUTER PROCESSING\n\n"] + [
        b"event: x\ndata: " + json.dumps(e).encode() + b"\n\n" for e in events] + [b"data: [DONE]\n\n"] * done)


def piece(text=None, finish=None, **more):
    return {"choices": [{"delta": {"content": text}, "finish_reason": finish}], **more}


def streaming():
    told = {}
    got, sent = ask("openrouter", sse(piece("Hel"), piece("lo \u4f60\u597d."), piece(finish="stop"),
                                      {"choices": [], "usage": {"prompt_tokens": 11, "completion_tokens": 7}}), timings=told)
    check("an answer in pieces", got == "Hello \u4f60\u597d." and told == {"prompt_n": 11, "predicted_n": 7}, (got, told))
    start = {"type": "message_start", "message": {"usage": {"input_tokens": 11, "output_tokens": 1}}}
    words = [{"type": "content_block_delta", "delta": d} for d in (
        {"type": "thinking_delta", "thinking": "hm"}, {"type": "text_delta", "text": "Hel"}, {"type": "text_delta", "text": "lo."})]
    end = lambda why: [{"type": "message_delta", "delta": {"stop_reason": why}, "usage": {"output_tokens": 7}}, {"type": "message_stop"}]
    told = {}
    got, _ = ask("claude", sse(start, *words, *end("end_turn"), done=False), timings=told)
    check("Claude's pieces, without its thinking", got == "Hello." and told == {"prompt_n": 11, "predicted_n": 7}, (got, told))
    check("Claude's cut off and declined", raises(ask, "claude", sse(start, *words, *end("max_tokens"), done=False)).startswith("CutOff")
          and "declined" in raises(ask, "claude", sse(start, *end("refusal"), done=False)))
    check("ChatGPT's cut off and declined", raises(ask, "openai", sse(piece("half", "length"))).startswith("CutOff")
          and "declined" in raises(ask, "openai", sse({"choices": [{"delta": {"refusal": "I can't"}, "finish_reason": "stop"}]})))

    answers = [sse(piece("half"), done=False), sse(piece("ha"), {"error": {"code": 502, "message": "Provider returned error"}}),
               sse(piece("whole", "stop"))]
    got, sent = ask("openrouter", lambda b: answers.pop(0))
    check("one that breaks off is asked again, and the halves are dropped", got == "whole" and len(sent) == 3, (got, len(sent)))
    answers = [sse(start, {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}, done=False),
               sse(start, *words, *end("end_turn"), done=False)]
    check("Claude overloaded half way", ask("claude", lambda b: answers.pop(0))[0] == "Hello." and not answers)

    _, sent = ask("other", lambda b: said() if "stream_options" not in b else refuse("Unknown field: stream_options"))
    check("a service without token counts", len(sent) == 2 and sent[1]["stream"] is True)
    _, sent = ask("other", lambda b: said() if not b["stream"] else refuse("Streaming is not supported for this model"))
    check("a service that can't stream", len(sent) == 2 and sent[1]["stream"] is False and "stream_options" not in sent[1])

    stopped = []

    def stop():
        stopped.append(1)
        return len(stopped) > 2
    check("Stop ends it half way", "Stopped" in raises(ask, "openai", sse(*[piece("x")] * 50, piece(finish="stop")), cancelled=stop)
          and len(stopped) == 3, len(stopped))


def busy():
    high = refuse("This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.", 503)
    first = [high, high]
    got, sent = ask("gemini", lambda b: first.pop(0) if first else said())
    check("a busy service is asked again", got == "Hello." and len(sent) == 3, len(sent))
    why = raises(ask, "gemini", high)
    check("after three times it is said", len(HEARD) == 3 and "Gemini is too busy or slow for m right now (error 503). Nexus asked "
          "3 times. Try again later, or pick another model." in why, why)
    why = raises(ask, "openrouter", refuse("Provider returned error", 503, metadata={
        "provider_name": "Nvidia", "raw": '{"error":{"message":"content safety screening is temporarily unavailable"}}'}))
    check("the company behind OpenRouter is named", "m is having trouble at Nvidia, the company running it for OpenRouter" in why
          and "content safety" in why, why)
    why = raises(ask, "openrouter", refuse("Provider returned error", 504))
    check("or not, when it isn't said", "m is having trouble at the company running it for OpenRouter" in why, why)
    why = raises(ask, "openrouter", refuse("Provider returned error", 429, metadata={"raw": "m is temporarily rate-limited upstream."}))
    check("a shared limit isn't called yours", "busy for everyone" in why and "not yours" in why and len(HEARD) == 3, why)
    check("a timeout", "too busy or slow" in raises(ask, "openrouter", refuse("The operation was aborted", 504)))
    for sid, text, words in (
            ("openrouter", "Rate limit exceeded: free-models-per-day. Add 10 credits to unlock 1000 free model requests per day", "Your limit at OpenRouter"),
            ("openai", "You exceeded your current quota, please check your plan and billing details.", "enough credit"),
            ("gemini", "You exceeded your current quota. Please retry in 3000.5s.", "Your limit at Gemini")):
        why = raises(ask, sid, refuse(text, 429))
        check("%s: not worth asking again" % sid, words in why and len(HEARD) == 1, (why, len(HEARD)))
    check("Gemini's own wait", online._refusal({"error": {"message": "Please retry in 12.5s."}}, 429).wait == 12.5)

    def thinks_then_busy(b):
        return refuse("Thinking level MINIMAL is not supported for this model.") if b.get("reasoning_effort") == "none" else high
    raises(ask, "gemini", thinks_then_busy)
    HEARD.clear()
    raises(ask, "gemini", thinks_then_busy, fresh=False)
    check("what a model takes is kept even when it was busy", {h[2]["reasoning_effort"] for h in HEARD} == {"low"}, len(HEARD))
    heard, first = [], [high]
    ask("gemini", lambda b: first.pop(0) if first else sse(piece("a"), piece("b", "stop")), tell=heard.append)
    check("it says what is going on", heard == ["waiting for Gemini", "Gemini is busy, asking again in 0 s",
                                                "waiting for Gemini, try 2 of 3", "Gemini is writing"], heard)
    real, online.SILENCE = online.SILENCE, {False: 0.3, True: 5.0}
    try:
        why = raises(ask, "gemini", ("silent", 1.0))
        check("one that says nothing is given up on, and asked once more", len(HEARD) == 2 and "too busy or slow" in why
              and "Nexus asked 2 times" in why, (len(HEARD), why))
        check("a thinking one gets longer", real[False] < real[True]
              and ask("gemini", lambda b: time.sleep(0.6) or said(), thinking=True)[0] == "Hello.")
    finally:
        online.SILENCE = real
    check("Stop ends the wait", "Stopped" in raises(online._pause, 30, lambda: True))


def problems():
    for status, message, words in (
            (401, "no", "did not accept the API key"), (402, "low", "enough credit"),
            (404, "no", "no model called m"), (429, "slow", "Your limit at Gemini was reached"),
            (529, "busy", "too busy or slow"), (403, "not in your country", "answered with an error (403)")):
        got = raises(ask, "gemini", refuse(message, status))
        check("error %d in plain words" % status, words in got and message in got and got.startswith("RuntimeError: "), got)
    got = raises(ask, "gemini", (400, [{"error": {"message": "from a list"}}]))
    check("Gemini's errors in a list", "from a list" in got, got)
    check("an error inside a good answer", "enough credit" in raises(
        ask, "openrouter", (200, {"error": {"code": 402, "message": "x"}})))
    check("a model that can't see", "can't see pictures" in raises(
        ask, "openrouter", refuse("No endpoints found that support image input", 404), images=[PNG]))
    for name, sid, answer in (("Claude", "claude", claude_said("", "refusal")), ("a filter", "gemini", said("", "content_filter")),
                              ("ChatGPT", "openai", said(None, refusal="I can't"))):
        check("%s declining is said" % name, "declined to write this" in raises(ask, sid, answer))
    for sid, answer in (("claude", claude_said("half", "max_tokens")), ("openrouter", said("", "length"))):
        check("%s: cut off" % sid, raises(ask, sid, answer).startswith("CutOff"))
    check("an empty answer", "empty answer" in raises(ask, "openai", said("")))
    check("not an answer", "could not read" in raises(ask, "openai", (200, {"hi": 1})))
    got = raises(ask, "other", (302, {}))
    check("a redirect isn't followed, so the key stays", "another address" in got and len(HEARD) == 1, got)


def model_list():
    def names(sid, rows):
        HEARD.clear()
        SAY["with"] = lambda body: (200, {"data": [{"id": r} for r in rows]})
        got = online.models(sid, online.SERVICES[sid]["url"], "sk-1")
        return [m["id"] for m in got]
    check("models that write, in order", names("openai", ["gpt-b", "GPT-a", "tts-1", "text-embedding-3", 7, "gpt-b"])
          == ["GPT-a", "gpt-b"])
    check("Gemini's names", names("gemini", ["models/gemini-x", "models/imagen-4"]) == ["gemini-x"])
    names("claude", ["claude-x"])
    check("Claude's list, with its key", HEARD[0][0] == "/v1/models?limit=1000" and HEARD[0][1].get("x-api-key") == "sk-1")
    kinds = lambda *k: {"input_modalities": list(k)}
    SAY["with"] = lambda body: (200, {"data": [
        {"id": "a/paid", "pricing": {"prompt": "0.000001", "completion": "0"}, "architecture": kinds("text", "image")},
        {"id": "z/blind:free", "pricing": {"prompt": "0", "completion": "0"}, "architecture": kinds("text")},
        {"id": "b/sees:free", "pricing": {"prompt": "0", "completion": "0"}, "architecture": kinds("image", "text")},
        {"id": "openrouter/auto", "pricing": {"prompt": "-1", "completion": "-1"}}, {"id": "odd", "pricing": None, "architecture": 3}]})
    got = [(m["id"], m["note"]) for m in online.models("openrouter", online.SERVICES["openrouter"]["url"])]
    check("OpenRouter's: the free ones first, and what each can do", got == [
        ("b/sees:free", "free, sees pictures"), ("z/blind:free", "free, text only"), ("a/paid", "sees pictures"),
        ("odd", "text only"), ("openrouter/auto", "text only")], got)
    SAY["with"] = lambda body: (404, {})
    check("no list", "Type the name instead" in raises(online.models, "other", online.SERVICES["other"]["url"]))


def settings(real):
    for typed, want in (("https://api.x.test/v1", "https://api.x.test/v1"), ("api.x.test", "https://api.x.test/v1"),
                        ("https://api.x.test/openai/v1/", "https://api.x.test/openai/v1"),
                        ("https://x.test/v1beta/openai", "https://x.test/v1beta/openai"),
                        ("https://api.x.test/v1/chat/completions", "https://api.x.test/v1"), ("", "")):
        got = online.address({"service": "other", "service_url": typed})
        check("Other's address: %r" % typed, got == want, got)
    for bad in ("http://api.x.test/v1", "https://a@b.test", "https://x.test/?q", "file:///etc", "https://169.254.169.254"):
        check("refused: %s" % bad, raises(online.address, {"service": "other", "service_url": bad}).startswith("ValueError"))
    check("every named service is https", all(u.startswith("https://") for u in real.values() if u))

    tmp = tempfile.mkdtemp(prefix="nx_online_")
    if os.path.dirname(store._key_path(tmp)) != tmp:
        raise SystemExit("FAIL this test would use the real API keys: " + store._key_path(tmp))
    try:
        path = os.path.join(tmp, store.KEY_FILE)
        with open(path, "w") as f:
            json.dump({"server": "http://box:8080", "key": "old-key"}, f)
        p = store.save_prefs(tmp, {"llm": {"own_server": True, "url": "http://box:8080", "own_model": "qwen", "max_tokens": 900}})
        check("the key saved before 1.2.0 still works", p["llm"]["api_key_set"]
              and store.load_llm(tmp)["api_key"] == "old-key")
        p = store.save_prefs(tmp, {"llm": {"online": True}})
        check("a service starts without a key", not p["llm"]["api_key_set"] and p["llm"]["service"] == "openrouter")
        store.save_prefs(tmp, {"llm": {"api_key": "router-key", "model_openrouter": "a/b"}})
        store.save_prefs(tmp, {"llm": {"service": "claude", "model_claude": "claude-x"}})
        p = store.save_prefs(tmp, {"llm": {"api_key": "claude-key"}})
        check("keys never come back out", not any("-key" in str(v) for v in p["llm"].values()) and "-key" not in
              open(os.path.join(tmp, store.PREFS_FILE)).read(), p["llm"])
        seen = {}
        for name, change in (("claude", {}), ("openrouter", {"service": "openrouter"}), ("gemini", {"service": "gemini"}),
                             ("own", {"online": False})):
            store.save_prefs(tmp, {"llm": change})
            c = llm.config(store.load_llm(tmp))
            seen[name] = (c["service"], c["url"], c["model"], c["api_key"])
        check("each service has its own model and key, and your own server is as it was", seen == {
            "claude": ("claude", online.SERVICES["claude"]["url"], "claude-x", "claude-key"),
            "openrouter": ("openrouter", online.SERVICES["openrouter"]["url"], "a/b", "router-key"),
            "gemini": ("gemini", online.SERVICES["gemini"]["url"], "", ""),
            "own": ("own", "http://box:8080", "qwen", "old-key")}, seen)
        store.save_prefs(tmp, {"llm": {"url": "http://new:1", "api_key": "new-key"}})
        kept = store._keys(tmp)
        check("an old server's key is forgotten, the services' stay", set(kept.values()) == {"new-key", "router-key", "claude-key"}, kept)
        store.save_prefs(tmp, {"llm": {"online": True, "service": "claude", "api_key": ""}})
        check("removing one key leaves the others", set(store._keys(tmp).values()) == {"new-key", "router-key"})
        store.save_prefs(tmp, {"llm": {"service": "other", "service_url": "https://one.test/v1", "api_key": "one-key"}})
        store.save_prefs(tmp, {"llm": {"service_url": "https://two.test/v1"}})
        check("another address doesn't get the key", store.load_llm(tmp)["api_key"] == "")
        check("junk is tidied", store.clean_llm({"service": "nope", "online": "yes"})["service"] == "openrouter"
              and store.clean_llm({"online": "yes"})["online"] is False)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    c = llm.config({"online": True, "service": "claude", "max_tokens": 900, "own_unload": True, "caption_model": "x"})
    check("your server's Longest answer isn't the service's", c["max_tokens"] is None and not c["own_unload"]
          and c["caption_model"] == "" and llm.answer_room(c, 400, False) == 400 + llm.THINK_TOKENS)
    check("a set one is used", llm.answer_room(llm.config({"online": True, "online_max_tokens": 700}), 400, True) == 700)
    check("llama-server's room is as it was", llm.answer_room(llm.config({}), 400, False) == 400)
    check("asks for a key", "Type your Claude API key" in raises(llm.server_url, c))
    check("asks for a model", "Pick a model for Claude" in raises(llm.server_url, dict(c, api_key="k")))
    check("then goes there", llm.server_url(dict(c, api_key="k", model="m")) == online.SERVICES["claude"]["url"])
    c = llm.config({"online": True, "service": "other", "service_url": "http://x.test"})
    check("a wrong address is explained", "starts with https" in raises(llm.server_url, c))
    HEARD.clear()
    check("a service is never asked to unload", llm.needs_room(c) is False and llm.free_own_server(c) is False and not HEARD)


def ollama(base):
    def talk(version, thinking=False, service="own"):
        llm._OLLAMA.clear()
        HEARD.clear()
        SAY["with"] = lambda body: said() if body else version
        for _ in range(2):
            llm.chat(base, "s", "u", thinking=thinking, service=service)
        return [h[0] for h in HEARD], HEARD[-1][2]
    paths, body = talk((200, {"version": "0.40.0"}))
    check("Ollama is told not to think, and recognized once", body.get("reasoning_effort") == "none"
          and paths == ["/api/version"] + ["/v1/chat/completions"] * 2, (paths, body))
    paths, body = talk((200, {"version": "0.40.0"}), thinking=True)
    check("with Thinking on nothing changes", "reasoning_effort" not in body and "/api/version" not in paths)
    for name, v in (("no such page", (404, {})), ("another program", (200, {"version": "1", "name": "x"}))):
        check("not Ollama: %s" % name, "reasoning_effort" not in talk(v)[1])
    check("the llama-server Nexus runs isn't asked", "/api/version" not in talk((200, {"version": "1"}), service="")[0])
    llm._OLLAMA.clear()
    check("a server that is off is asked again later", not llm.is_ollama("http://127.0.0.1:9") and not llm._OLLAMA)


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Service)
    srv.handle_error = lambda *a: None      # requests given up on
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    real = {k: s["url"] for k, s in online.SERVICES.items()}
    waits, online.WAITS = online.WAITS, (0.01, 0.01)
    try:
        check("it waits longer the second time", 0 < waits[0] < waits[1] <= online.LONGEST_WAIT)
        settings(real)
        for s in online.SERVICES.values():
            s["url"] = base + "/v1"
        requests()
        adapting()
        streaming()
        busy()
        problems()
        model_list()
        ollama(base)
    finally:
        srv.shutdown()
        for k, u in real.items():
            online.SERVICES[k]["url"] = u
    print("%d failed" % len(FAILS) if FAILS else "all passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
