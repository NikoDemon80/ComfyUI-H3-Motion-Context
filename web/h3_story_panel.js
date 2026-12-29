// The Story panel: the story, its clips and its plan. Used by the H3 Motion
// Context Story node (h3_story.js) and, without the parts Nexus has of its
// own, inside Nexus (h3_nexus.js).
//
// The host gives the panel its settings and sends its requests:
//   id()             whose messages these are: the node's id, or Nexus's io_id
//   state()          the story settings, the host's own object
//   touch()          a setting was changed
//   ask(path, more)  a Story route, with the workflow or Nexus's settings
//   watch()          a text that changes when the panel has to reload
//   embed            inside Nexus
//   active()         inside Nexus: whether the panel is on screen
//   song()           inside Nexus: whether an audio track is loaded
//   locked()         inside Nexus: why nothing can be written now, or ""
//   problem()        inside Nexus: what has to be set up first, or ""
// The story itself (plan, beats, clips) lives on disk, and the panel asks for
// it, so it always shows the story that would be rendered.

import { api } from "../../scripts/api.js";
import { openFileMenu } from "./h3_file_menu.js";

const NEXUS = "/h3_motion_context/nexus";
const EVENT = "h3mc-story/update";

export const DEFAULTS = {
  idea: "", dialogue: "", clips: 0, ahead: 6, steers: {}, steer: "", steer_clip: 0, mode: "auto", chain: "my story",
  next_run: "auto", think: false, seed: 1, frames: 124, fps: 24, held: 0, trim: 0,
  ref_notes: {}, extra_refs: [], song: false, song_start: 0, word_times: {},
};
const SAMPLING = [
  ["temperature", "Temperature", 0, 2, 0.05],
  ["top_p", "Top P", 0, 1, 0.05],
  ["top_k", "Top K", 0, 500, 1],
  ["min_p", "Min P", 0, 1, 0.01],
  ["presence_penalty", "Presence penalty", 0, 2, 0.05],
  ["repeat_penalty", "Repeat penalty", 0, 2, 0.05],
];

// The extra llama-server flags that may be typed come from the server
// (nexus_llm.flags_allowed), which checks again when the LLM starts.
export const flagProblem = (text, ok) => {
  if (!ok?.length) return "";
  const bare = String(text || "").replace(/"[^"]*"|'[^']*'/g, " x ");
  const bad = bare.split(/\s+/).filter((t) => /^-(?!\.?\d)/.test(t)).map((t) => t.split("=")[0]).filter((t) => !ok.includes(t));
  return bad.length ? `Not allowed in Extra flags: ${[...new Set(bad)].join(", ")}. Only flags for speed, memory and sampling are; the model, vision file, host, port and API key are set for you. The LLM won't start until they're removed.` : "";
};
// a context size typed as a flag replaces the panel's, so it can still be too small
const smallContext = (text) => {
  const m = /(?:^|\s)(?:-c|--ctx-size)(?:\s+|=)(\d+)/.exec(String(text || ""));
  return m && Number(m[1]) > 0 && Number(m[1]) < 24576 ? `Extra flags set the context size to ${m[1]}. Story needs at least 24576: with less, prompts come out broken or cut short.` : "";
};
// ---- looks, shared by the Nexus and Story nodes ----
export const LOOKS = [
  { id: "obsidian", label: "Obsidian", sw: ["#0A0B0D", "#1A1D21", "#7AA7FF"] },
  { id: "console", label: "Console", sw: ["#161719", "#26282C", "#FF7A2F"] },
  { id: "mint", label: "Mint Chocolate", sw: ["#96DCFF", "#100B05", "#85BC95"] },
  { id: "cyber", label: "Cyber", sw: ["#1F1F1F", "#0A0A14", "#5AFFB9"] },
];
// Your own looks: three colors in, the full set of design tokens out.
export const THEME_VARS = ["--bg", "--panel", "--panel2", "--line", "--text", "--dim", "--accent", "--ink", "--warn", "--ok", "--stage", "--shadow"];
const hexRgb = (h) => [1, 3, 5].map((i) => parseInt(String(h).slice(i, i + 2), 16) || 0);
const rgbHex = (a) => "#" + a.map((v) => Math.round(Math.max(0, Math.min(255, v))).toString(16).padStart(2, "0")).join("");
const mixHex = (a, b, t) => { const x = hexRgb(a), y = hexRgb(b); return rgbHex(x.map((v, i) => v + (y[i] - v) * t)); };
const lumHex = (h) => {
  const [r, g, b] = hexRgb(h).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
export function themeVars(t) {
  const light = lumHex(t.panel) > 0.35;
  const text = light ? "#17191E" : "#ECEEF1";
  return {
    "--bg": t.bg, "--panel": t.panel, "--accent": t.accent, "--text": text,
    "--panel2": mixHex(t.panel, text, 0.05), "--line": mixHex(t.panel, text, 0.16),
    "--dim": mixHex(text, t.panel, 0.38), "--ink": lumHex(t.accent) > 0.4 ? "#0A0B0D" : "#FFFFFF",
    "--warn": light ? "#A65400" : "#F0A64A", "--ok": light ? "#2E7D32" : "#5BC48A", "--stage": "#000",
    "--shadow": light ? "0 1px 2px rgba(23,25,30,.08),0 10px 26px rgba(23,25,30,.10)"
                      : "0 1px 0 rgba(255,255,255,.04) inset,0 12px 32px rgba(0,0,0,.45)",
  };
}

// One look for every node: whichever node changes it tells the others.
// {look, themes}, as in Nexus's prefs
const LOOK_SUBS = new Set();
export const onLook = (fn) => { LOOK_SUBS.add(fn); return () => LOOK_SUBS.delete(fn); };
export const shareLook = (p) => {
  const now = { look: p.look || "obsidian", themes: p.themes || [] };
  LOOK_SUBS.forEach((fn) => { try { fn(now); } catch (e) { console.warn("[Story] look", e); } });
};

// One LLM setup for every node (Nexus's prefs): whichever node changes it
// tells the others what changed, so none shows, or saves over it with, an
// old one. The key itself is never among it, only whether there is one.
const LLM_SUBS = new Set();
let svcLists = 0;
export const onLlm = (fn) => { LLM_SUBS.add(fn); return () => LLM_SUBS.delete(fn); };
export const shareLlm = (patch) => {
  const { api_key: _, ...told } = patch || {};
  LLM_SUBS.forEach((fn) => { try { fn(told); } catch (e) { console.warn("[Story] LLM setup", e); } });
};

// What Nexus's Enhancer section and the Story node's LLM section both say
// and offer, so they never differ.
// The online services (nexus_online.py), and where each one gives out keys.
export const SERVICES = {
  openrouter: { name: "OpenRouter", keys: "openrouter.ai/settings/keys", note: "One key for Claude, ChatGPT, Gemini and hundreds of other models." },
  openai: { name: "ChatGPT", keys: "platform.openai.com/api-keys", note: "Billed to your OpenAI API account. A ChatGPT subscription doesn't cover it." },
  gemini: { name: "Gemini", keys: "aistudio.google.com/apikey", note: "Uses your Google AI Studio key." },
  claude: { name: "Claude", keys: "platform.claude.com/settings/keys", note: "Billed to your Anthropic API account. A Claude subscription's sign-in doesn't work here." },
  other: { name: "Other", keys: "", note: "Any service that speaks the OpenAI chat API." },
};
export const LLM_SOURCES = [["0", "Nexus runs llama-server"], ["1", "My own server"], ["online", "Online service"]];
export const sourceOf = (C) => C.online ? "online" : C.own_server ? "1" : "0";
// an online service leaves the choice under it as it was
export const sourcePatch = (v) => v === "online" ? { online: true } : { online: false, own_server: v === "1" };
export const serviceOf = (C) => Object.hasOwn(SERVICES, C.service || "") ? C.service : "openrouter";
// The kinds of server of your own (nexus_local.py), listed the way the online
// services are. Speeds are Qwen4 35B A3B writing a Story plan on a DGX Spark.
export const LOCAL_KINDS = {
  basalt: { name: "Basalt (fast)", key: "API key", where: "127.0.0.1:8080",
    note: "Basalt runs on NVIDIA Blackwell cards: the RTX 50 series, RTX PRO and the DGX Spark. For the RTX 40 series use the Basalt-Ada fork, for the RTX 30 series Basalt-Ampere. About twice as fast as Ollama with the same model, and more on cards with little memory. Nexus unloads it before every render. Start it with --vision dynamic and, for Story, --max-context 24576 or more." },
  ollama: { name: "Ollama (slow)", key: "Token", where: "127.0.0.1:11434",
    note: "Runs on most cards, at about half Basalt's speed. Ollama sets the context size itself, so give it 24576 or more for Story (OLLAMA_CONTEXT_LENGTH). Nexus can't unload it, so on this computer it keeps its memory during renders." },
  other: { name: "Other: llama-server, LM Studio, koboldcpp", key: "API key", where: "http://127.0.0.1:8080",
    note: "Any server that speaks the OpenAI chat API. It unloads for renders if it says it can. Most can't, and keep their memory. To describe pictures, load a vision model there with its mmproj, and for Story give it a context of 24576 or more." },
};
export const kindOf = (C) => Object.hasOwn(LOCAL_KINDS, C.own_kind || "") ? C.own_kind : "other";
export const serviceKey = (C) => sourceOf(C) === "1" ? `own|${kindOf(C)}|${C.url || ""}`
  : `${serviceOf(C)}|${serviceOf(C) === "other" ? C.service_url || "" : ""}`;
export const LLM_TIPS = {
  service_url: "The service's OpenAI-style address, as its own guide gives it.",
  service_key: "Kept on this computer, sent only to this service, and never in a workflow. Each service keeps its own.",
  service_model: "The model's name as the service writes it. Find models fills the list. Story and Describe need one that can see pictures.",
  service_longest: "The most tokens the LLM may write in one answer, its thinking included. Empty: 15360 for Enhance, 12688 for Describe and 16384 for Story. You only pay for what it writes. Raise it if answers get cut off.",
  kind: "Which server you run. Each gets its own port when you type just a name or number, and Connect knows how to ask it.",
  url: "Where your server is. Basalt and Ollama take it the way you have it: a name or number (their own port is added), with a port, or a whole address such as https://example.com/ollama. Connect checks it and lists its models.",
  key: "Only for a server, or a proxy in front of it, that asks for one. Kept on this computer, sent only to the address above, and never in a workflow.",
  own_model: "Which of the server's models to use. Connect fills the list. Story and Describe need one that can see pictures.",
  own_model_other: "Which of the server's models to use, as the server names it. Connect lists them. A server with one model loaded usually doesn't need it.",
  longest: "The most tokens the LLM may write in one answer, its thinking included. Empty: 3072 for Enhance, 400 for Describe and 4096 for Story, with 12288 more when thinking is on. Raise it if answers get cut off, for example with a model that always thinks. Keep it below your server's context size.",
};
export const SENT_NOTE = "<b>Your prompts and reference pictures are sent to this service.</b> It may charge for them, and it may decline some prompts. Nothing loads on your computer, so renders keep all of its memory. The LLM's sampling settings aren't sent.";
// The model picker's options, from what Connect found: {list, saved model}
export const localOptions = (list, cur) => {
  const row = (id, text, on) => `<option value="${esc(id)}"${on ? " selected" : ""}>${esc(text)}</option>`;
  if (!list.length) return row(cur || "", cur || "Press Connect to list the models", true);
  const gone = !!cur && !list.some((m) => m.id === cur);
  return [row("", "Pick a model", !cur), ...(gone ? [row(cur, `${cur} (not on this server)`, true)] : []),
    ...list.map((m) => row(m.id, m.note ? `${m.id} · ${m.note}` : m.id, m.id === cur))].join("");
};
export const localGone = (list, cur) => list.length && cur && !list.some((m) => m.id === cur)
  ? `${cur} is no longer on this server. Pick another model.` : "";
export const pickNote = (m) => m?.note ? `${m.free ? "This model is free. " : "This model costs money. "}${m.sees ? "It can see pictures." : "It can't see pictures, so Describe won't work with it."}` : "";
export const mixNote = (C) => {
  const name = String(C.model_openrouter || "").trim();
  return serviceOf(C) === "openrouter" && /^openrouter\/(free|auto)\b/i.test(name)
    ? `<b>This isn't one model.</b> OpenRouter ${/\/free/i.test(name) ? "picks a free one at random" : "picks one"} for every request, so results vary. Story sends several for each clip and works best with one model picked by name.` : "";
};
// What Connect found at a server of your own, in words
const connected = (d, list) => {
  const n = list.length, models = `${n} model${n === 1 ? "" : "s"}`;
  if (d.kind === "ollama") return `Connected to Ollama ${d.version} at ${d.url}. ${n
    ? `It has ${models}.` : "It has no models yet. Add one there with ollama pull."}`;
  if (d.kind === "basalt") return [`Connected to Basalt${d.version ? " " + d.version : ""} at ${d.url}. ${n
    ? `It has ${models}.` : "It has no models. Add one to its configuration."}`,
    d.context && d.context < 24576 ? `It holds ${d.context} tokens, too few for Story: start it with --max-context 32768.` : "",
    d.images === false ? "It can't see pictures, so Describe and Story can't read them: start it with --vision dynamic." : ""].filter(Boolean).join(" ");
  return `Connected to your server at ${d.url}. ${n ? `It lists ${models}.` : "It lists no models. Type the name, or leave it empty if it has one."}`;
};
// The models of the service saved now: {key, list, msg, busy}, for serviceKey(C).
// For a Basalt or Ollama, url is the address it was asked at.
export const findModels = async (key) => {
  try {
    const d = await post("/h3_motion_context/nexus/llm/models", {});
    const list = d.models || [], free = list.filter((m) => m.free).length;
    if (d.kind) return { key, list, busy: false, url: d.kind === "other" ? "" : d.url, msg: connected(d, list) };
    return { key, list, busy: false, msg: list.length
      ? `${list.length} models found${free ? `, ${free} of them free` : ""}. Clear the box and type part of a name${free ? `, or "free"` : ""}.`
      : "The service listed no models. Type the name instead." };
  } catch (err) { return { key, list: [], msg: err.message, busy: false }; }
};

const CSS = `
.h3st:not(.embed){
  --bg:#07080A;--panel:#14171B;--panel2:#1B1F24;--line:#2A2F36;--text:#E8EAED;
  --dim:#9AA1AB;--accent:#7AA7FF;--ink:#0A0B0D;--warn:#F0A64A;--ok:#5BC48A;
  --r:10px;--fs:13px;
  --sans:"Nexus Inter",'Inter',system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;
  --mono:"Nexus Mono",'JetBrains Mono',ui-monospace,Consolas,monospace;
  --edge:color-mix(in srgb,var(--accent) 55%,var(--line));
  --edge-soft:color-mix(in srgb,var(--accent) 28%,var(--line));
}
.h3st{
  box-sizing:border-box;width:100%;height:100%;display:flex;flex-direction:column;gap:10px;
  padding:12px;color:var(--text);font-family:var(--sans);font-size:var(--fs);line-height:1.4;
  background:radial-gradient(900px 420px at 0% 0%,color-mix(in srgb,var(--accent) 12%,transparent),transparent 65%),var(--bg);
  border-radius:var(--r);overflow:hidden;
}
.h3st[data-look="console"]{--bg:#111214;--panel:#1E1F22;--panel2:#26282C;--line:#393C42;--text:#F2EFE9;--dim:#ADA89F;--accent:#FF7A2F;--ink:#161719;--warn:#FFC24B;--ok:#7CCB6B;}
.h3st[data-look="mint"]{--bg:#96DCFF;--panel:#100B05;--panel2:#1B1610;--line:#342F29;--text:#F1ECE4;--dim:#A09B94;--accent:#85BC95;--ink:#100B05;--warn:#F0A64A;--ok:#5BC48A;}
.h3st[data-look="cyber"]{--bg:#1F1F1F;--panel:#0A0A14;--panel2:#15151F;--line:#2E2E37;--text:#ECEEF1;--dim:#96979D;--accent:#5AFFB9;--ink:#0A0B0D;}
/* inside Nexus: Nexus's colors and text size, and its column does the scrolling */
.h3st.embed{height:auto;padding:0;background:none;border-radius:0;overflow:visible;gap:calc(var(--fs) * .75);}
.h3st.embed .st-body{flex:none;overflow:visible;gap:calc(var(--fs) * .75);padding:0;}
.h3st.embed .st-card,.h3st.embed .st-top{box-shadow:var(--shadow);}
.h3st.embed .st-top{background:var(--panel);border:1px solid var(--edge-soft);border-top:2px solid var(--edge);border-radius:var(--r);padding:12px;display:flex;flex-direction:column;gap:8px;}
.h3st.embed button{font-weight:600;font-size:.9em;border-color:var(--edge-soft);}
.h3st.embed button:hover{border-color:var(--accent);}
.h3st.embed button.primary{font-weight:700;border-color:var(--accent);}
.h3st.embed .st-bar>button{flex:1 1 auto;min-height:calc(var(--fs) * 2.6);}
.h3st.embed label,.h3st.embed .st-dim,.h3st.embed .st-warn,.h3st.embed .st-status,.h3st.embed .st-line,.h3st.embed .st-beat{font-size:.88em;}
.h3st.embed .st-dim .st-dim,.h3st.embed label .st-dim{font-size:inherit;}
.h3st.embed textarea,.h3st.embed input,.h3st.embed select{font-size:var(--fs);}
.h3st.embed textarea.mono,.h3st.embed pre{font-size:.88em;}
.h3st.embed .st-chip{font-size:.78em;}
.h3st.embed .st-status:empty{display:none;}
.h3st textarea{scrollbar-width:none;}
.h3st textarea::-webkit-scrollbar{display:none;width:0;height:0;}
.h3st [hidden]{display:none !important;}
.h3st *{box-sizing:border-box;}
.h3st .st-top{display:contents;}
.h3st .st-head{display:flex;align-items:center;gap:10px;}
.h3st .st-title{font-weight:700;letter-spacing:.04em;text-transform:uppercase;font-size:12px;color:var(--accent);}
.h3st .st-chain{color:var(--dim);font-family:var(--mono);font-size:11px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1;}
.h3st .st-body{flex:1 1 0;min-height:0;overflow:auto;display:flex;flex-direction:column;gap:10px;padding-right:2px;}
/* scrolls with the wheel only, as in Nexus: no scrollbar, so nothing squeezes when it starts to scroll */
.h3st .st-body{scrollbar-width:none;overscroll-behavior:contain;}
.h3st .st-body::-webkit-scrollbar{display:none;width:0;height:0;}
.h3st .st-body>*,.h3st .st-head,.h3st .st-bar,.h3st .st-status{flex-shrink:0;}
.h3st .st-card{background:var(--panel);border:1px solid var(--edge-soft);border-top:2px solid var(--edge);border-radius:var(--r);}
.h3st details.st-card>summary{cursor:pointer;list-style:none;padding:9px 12px;font-weight:600;display:flex;gap:8px;align-items:center;}
.h3st details.st-card>summary::-webkit-details-marker{display:none;}
.h3st details.st-card>summary::before{content:"\\25B8";color:var(--dim);transition:transform .15s;}
.h3st details.st-card[open]>summary::before{transform:rotate(90deg);}
.h3st .st-in{padding:0 12px 12px;display:flex;flex-direction:column;gap:8px;}
.h3st label{display:flex;flex-direction:column;gap:4px;color:var(--dim);font-size:11px;}
.h3st textarea,.h3st input,.h3st select{background:var(--panel2);color:var(--text);border:1px solid var(--line);border-radius:7px;padding:6px 8px;font:inherit;font-size:var(--fs);}
.h3st textarea{resize:vertical;min-height:54px;}
/* text boxes: a full-width handle along the bottom to drag them taller, as in Nexus */
.h3st .st-tawrap{display:flex;flex-direction:column;border:1px solid var(--line);border-radius:7px;background:var(--panel2);overflow:hidden;min-width:0;}
.h3st .st-tawrap:focus-within{border-color:var(--accent);}
.h3st .st-tawrap>textarea{border:0;border-radius:0;resize:none;background:transparent;display:block;width:100%;flex:none;}
.h3st .st-tagrip{flex-shrink:0;height:calc(var(--fs) * 1.15);border-top:1px solid var(--line);cursor:ns-resize;display:flex;align-items:center;justify-content:center;touch-action:none;}
.h3st .st-tagrip::before{content:"";width:calc(var(--fs) * 4.5);height:4px;background-image:radial-gradient(circle,var(--dim) 1.4px,transparent 1.8px);background-size:7px 4px;}
.h3st .st-tagrip:hover::before,.h3st .st-tagrip.drag::before{background-image:radial-gradient(circle,var(--accent) 1.4px,transparent 1.8px);}
.h3st .st-beat .st-tawrap{flex:1;}
.h3st textarea.mono{font-family:var(--mono);font-size:12px;}
.h3st .st-row{display:flex;gap:8px;flex-wrap:wrap;align-items:flex-end;}
.h3st .st-row>label{flex:1;min-width:90px;}
.h3st button{background:var(--panel2);color:var(--text);border:1px solid var(--line);border-radius:7px;padding:6px 11px;font:inherit;cursor:pointer;}
.h3st button:hover{border-color:var(--accent);}
.h3st button.primary{background:var(--accent);color:var(--ink);border-color:var(--accent);font-weight:600;}
.h3st button[hidden],.h3st label[hidden]{display:none;}
.h3st textarea[readonly]{opacity:.6;}
.h3st button:disabled{opacity:.5;cursor:default;}
.h3st .st-bar{display:flex;gap:8px;flex-wrap:wrap;}
.h3st .st-status{font-size:12px;color:var(--dim);white-space:pre-wrap;min-height:1em;}
.h3st .st-status.err{color:var(--warn);}
/* text straight on the background, when that isn't as dark or light as the panels */
.h3st[data-over="light"]:not(.embed) :is(.st-title,.st-chain,.st-status){color:#17120B;}
.h3st[data-over="light"]:not(.embed) :is(.st-top>.st-warn,.st-status.err){color:#7A2E00;}
.h3st[data-over="dark"]:not(.embed) :is(.st-title,.st-chain,.st-status){color:#ECEEF1;}
.h3st[data-over="dark"]:not(.embed) :is(.st-top>.st-warn,.st-status.err){color:#F0A64A;}
.h3st .st-look{flex:0 0 auto;max-width:130px;font-size:11px;padding:3px 6px;}
.h3st .st-clip{background:var(--panel2);border:1px solid var(--line);border-radius:8px;padding:8px 10px;display:flex;flex-direction:column;gap:6px;}
.h3st .st-clip textarea{width:100%;display:block;}
.h3st .st-clip details{width:100%;}
.h3st button.sure,.h3st.embed button.sure{background:var(--warn);border-color:var(--warn);color:#17120B;}
.h3st .st-lock{padding:4px 7px;line-height:1;font-size:13px;}
.h3st .st-lock.on{border-color:var(--accent);color:var(--accent);}
.h3st .st-clip.now{border-color:var(--accent);}
.h3st .st-chip{font-size:10px;padding:1px 6px;border-radius:9px;border:1px solid var(--line);color:var(--dim);}
.h3st .st-chip.ok{color:var(--ok);border-color:color-mix(in srgb,var(--ok) 50%,var(--line));}
.h3st .st-chip.warn{color:var(--warn);border-color:color-mix(in srgb,var(--warn) 50%,var(--line));}
.h3st .st-chip.acc{color:var(--accent);border-color:var(--edge-soft);}
.h3st .st-line{font-size:12px;}
.h3st .st-line b{color:var(--accent);font-weight:600;}
.h3st .st-dim{color:var(--dim);font-size:12px;}
.h3st .st-source{display:flex;flex-wrap:wrap;gap:6px;}
.h3st .st-source>button{flex:1 1 auto;}
.h3st .st-pair{display:flex;gap:6px;}
.h3st .st-pair>input{flex:1;min-width:0;}
.h3st .st-pair>button{flex:none;}
.h3st .st-warn{color:var(--warn);font-size:12px;white-space:pre-wrap;}
.h3st .st-beat{display:flex;gap:6px;align-items:flex-start;font-size:12px;}
.h3st .st-beat .n{color:var(--accent);font-family:var(--mono);min-width:22px;}
.h3st .st-ref{display:flex;gap:8px;align-items:flex-start;}
.h3st .st-refnote{flex:1;min-width:0;display:flex;flex-direction:column;gap:4px;}
.h3st .st-refnote>.st-dim{overflow-wrap:anywhere;}
.h3st .st-refdo{display:flex;flex-direction:column;gap:6px;}
.h3st .st-now{color:var(--accent);}
.h3st .st-ref img{width:44px;height:44px;object-fit:cover;border-radius:6px;border:1px solid var(--line);}
.h3st .st-toggle{flex-direction:row;align-items:center;gap:6px;color:var(--text);font-size:12px;}
.h3st pre{margin:0;white-space:pre-wrap;font-family:var(--mono);font-size:11px;color:var(--dim);}
`;

const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const viewUrl = (name, type = "input") => {
  const i = name.lastIndexOf("/");
  const q = new URLSearchParams({ filename: i >= 0 ? name.slice(i + 1) : name, subfolder: i >= 0 ? name.slice(0, i) : "", type });
  return api.apiURL(`/view?${q.toString()}`);
};
// a small copy: the browser unpacks a full-size picture whole to draw it
const thumbUrl = (name) => api.apiURL(`/h3_motion_context/nexus/thumb?${new URLSearchParams({ name })}`);

export async function post(path, body) {
  const r = await api.fetchApi(path, { timeoutMs: null, method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  let d = {};
  try { d = await r.json(); } catch { /* not JSON */ }
  if (!r.ok) throw Object.assign(new Error(d.error || `HTTP ${r.status}`), { status: r.status });
  return d;
}

function injectCss() {
  if (document.getElementById("h3st-css")) return;
  const s = document.createElement("style");
  s.id = "h3st-css";
  s.textContent = CSS;
  document.head.appendChild(s);
}

// Every Story panel. A message is matched to the host's id when it arrives,
// never the id it had when the panel was made: ComfyUI gives a loading node a
// temporary id first.
const PANELS = new Set();   // {id(), handle(detail), reload(), changed()}
const POLL_MS = 3000;       // while a clip is being written, ask for the state this often

let listening = false;
function listen() {
  if (listening) return;
  listening = true;
  api.addEventListener(EVENT, (e) => {
    const d = e.detail || {};
    for (const p of PANELS) if (String(p.id()) === String(d.node)) p.handle(d);
  });
  // safety net: when a run ends, however it ends, every panel reloads its
  // story, so a lost message can't leave one behind
  let settle = null;
  const reloadAll = () => {
    clearTimeout(settle);
    settle = setTimeout(() => { for (const p of PANELS) p.reload(); }, 400);
  };
  // the workflow was changed: a picture wired in or swapped shows at once
  let look = null;
  api.addEventListener("graphChanged", () => {
    clearTimeout(look);
    look = setTimeout(() => { for (const p of PANELS) p.changed(); }, 500);
  });
  for (const ev of ["execution_success", "execution_error", "execution_interrupted"]) api.addEventListener(ev, reloadAll);
}

// The handle along the bottom of a text box: drag it to make the box taller
// or shorter. At the bottom of the column it stays put and the column moves
// up under it, so the box goes on growing; at the top the same backwards.
// done(height) is called when it's let go.
const EDGE = 32;                 // how near the column's edge that starts, in px
export function dragTaller(grip, ta, root, done) {
  grip.addEventListener("pointerdown", (e) => {
    e.preventDefault(); e.stopPropagation();
    grip.setPointerCapture(e.pointerId); grip.classList.add("drag");
    const scale = root.getBoundingClientRect().height / (root.offsetHeight || 1) || 1;
    let col = ta.parentElement;
    while (col && !/auto|scroll/.test(getComputedStyle(col).overflowY)) col = col.parentElement;
    const anchor = col?.style.overflowAnchor;
    if (col) col.style.overflowAnchor = "none";     // the browser must not scroll by itself as the box grows
    const y0 = e.clientY, h0 = ta.offsetHeight, g0 = grip.getBoundingClientRect().top;
    let y = y0, extra = 0, frame = 0, last = 0;
    const edges = () => {
      const r = col.getBoundingClientRect(), m = EDGE * scale;
      return [Math.max(r.top, 0) + m, Math.min(r.bottom, innerHeight) - m];
    };
    // how far the pointer is past an edge: + below, - above, 0 between them
    const past = () => {
      if (!col) return 0;
      const [top, bottom] = edges();
      return y > bottom && y > y0 + 2 ? y - bottom : y < top && y < y0 - 2 ? y - top : 0;
    };
    const size = () => {
      let at = y;
      if (col) { const [top, bottom] = edges(); at = Math.min(Math.max(bottom, y0), Math.max(Math.min(top, y0), y)); }
      const want = h0 + (at - y0) / scale + extra, h = Math.round(Math.min(1600, Math.max(40, want)));
      extra += h - Math.round(want);                 // at a limit nothing piles up
      ta.style.height = `${h}px`;
      return at;
    };
    const slide = (now) => {
      frame = 0;
      const over = past();
      if (!over) return;
      // faster the further past the edge
      const step = Math.sign(over) * Math.min(1200, 120 + Math.abs(over) / scale * 14) * Math.min(50, now - (last || now - 16)) / 1000;
      last = now;
      extra += step;
      const at = size();
      // where the handle is, not how far the box grew: with display scaling
      // the browser rounds each scroll, and that would add up
      col.scrollTop += (grip.getBoundingClientRect().top - g0 - (at - y0)) / scale;
      frame = requestAnimationFrame(slide);
    };
    const move = (ev) => {
      y = ev.clientY;
      size();
      if (!frame && past()) { last = 0; frame = requestAnimationFrame(slide); }
    };
    const up = () => {
      cancelAnimationFrame(frame);
      grip.removeEventListener("pointermove", move);
      for (const ev of ["pointerup", "pointercancel", "lostpointercapture"]) grip.removeEventListener(ev, up);
      grip.classList.remove("drag");
      if (col) col.style.overflowAnchor = anchor;
      done(ta.offsetHeight);
    };
    grip.addEventListener("pointermove", move);
    // a cancelled pointer (touch, pen, the window losing it) ends the drag too
    for (const ev of ["pointerup", "pointercancel", "lostpointercapture"]) grip.addEventListener(ev, up);
  });
}

export function createStoryPanel(host) {
  injectCss();
  listen();
  const embed = !!host.embed;
  const ask = host.ask;
  // the host's settings, whichever object holds them at the time
  const st = new Proxy({}, { get: (_, k) => host.state()[k], set: (_, k, v) => { host.state()[k] = v; return true; } });
  const isSong = () => embed ? !!host.song() : !!st.song;
  const locked = () => (host.locked && host.locked()) || "";
  let closeMenu = null;
  let view = null, busy = false, writing = false, redraw = false, pollTimer = null, llmPrefs = null, llmFiles = { models: [], mmproj: [] };
  let llmSaves = Promise.resolve(), pressing = false, due = false, described = {}, asked = null, notDone = null, nowText = "", svc = { key: "", list: [], msg: "", busy: false };

  const root = document.createElement("div");
  root.className = embed ? "h3st embed" : "h3st";
  root.innerHTML = `
    <div class="st-top">
    <div class="st-head" ${embed ? "hidden" : ""}><span class="st-title">Story</span><span class="st-chain" data-chain></span>${embed ? "" : `<select class="st-look" data-lookpick title="The look of every Nexus and Story node. Make your own in Nexus, under Appearance."></select>`}</div>
    <div class="st-bar">
      <button class="primary" data-act="write" title="Write the next clip's prompt now, without rendering, so you can read and edit it first.${embed ? " Run and Chain write it by themselves." : ""}">Write next</button>
      <button data-act="cancel" hidden title="Stop writing this clip. The steps already done are kept for the next try.">Stop</button>
      <button data-act="refresh" ${embed ? "hidden" : ""} title="Show the story as it is on disk.">Refresh</button>
      <button data-act="over" title="Wipe this story's plan and clips. ${embed ? "The clips already made are kept; press Reset to begin again at clip 1." : "With Motion Context, press Reset on the Chain node first."}">Start over</button>
    </div>
    <div class="st-warn" data-problem hidden></div>
    <div class="st-status" data-status></div>
    </div>
    <div class="st-body">
      <details class="st-card" open data-sec="story"><summary>Story</summary><div class="st-in">
        <label>Story idea<textarea data-k="idea" rows="3" placeholder="A general idea of the film. A sentence is enough."></textarea></label>
        <label><span data-dlabel>Your dialogue (optional)</span><textarea data-k="dialogue" rows="3"></textarea></label>
        <div class="st-dim" data-dhint></div>
        <div class="st-row" style="align-items:center" ${embed ? "hidden" : ""}>
          <label class="st-toggle" title="For a song that's already finished, wired into H3 as a reference sound. The box above then holds its lyrics, every line is written as sung, and nobody talks."><input type="checkbox" data-k="song"> Music video</label>
          <label data-songstart hidden title="Where in the song clip 1 starts, in seconds. Only used by lyrics with [mm:ss] times.">Song starts at (s)<input type="number" min="0" step="0.01" data-k="song_start"></label>
        </div>
        <div class="st-dim" data-songhint hidden>An empty line starts the next clip's words. A lone - is a clip with no singing. Lyrics with [mm:ss.xx] times need no empty lines: each clip finds its own words. ${embed ? "The audio track is loaded, so nobody talks: every line is written as sung to the track." : "Wire each clip's part of the song into H3 as its first reference sound."}</div>
        <div class="st-row">
          <label title="How many clips the film has. 0 = open-ended.">Clips<input type="number"${embed ? ' class="nx-in num" step="1"' : ""} min="0" max="500" data-k="clips"></label>
          <label data-ahead title="Open-ended films: how many beats each re-plan writes, from the clip about to be written. Fewer = faster and follows what was made more closely; more = a steadier direction. With a set number of clips the whole film is planned, so this isn't used.">Beats ahead<input type="number"${embed ? ' class="nx-in num" step="1"' : ""} min="1" max="20" data-k="ahead"></label>
          <label title="The LLM's seed. Rewrite adds 1 by itself, unless you changed it since that clip was written.">${embed ? "LLM seed" : "Seed"}<input type="number"${embed ? ' class="nx-in num" step="1"' : ""} min="1" data-k="seed"></label>
        </div>
        <div class="st-dim" data-timing></div>
        <div class="st-row">
          <label style="flex:0 0 ${embed ? "calc(var(--fs) * 9)" : "80px"};min-width:0" title="Which clip you're steering. Each clip has its own steer, so you can write them all before you press Chain. It starts on the next clip that isn't rendered.">Steer clip<input type="number"${embed ? ' class="nx-in num"' : ""} step="1" min="1" max="9999" data-steerclip></label>
          <label title="For that clip only. The story is planned so it leads there. The beat and the lines Story writes for the clip change to fit. Locked beats and lines you typed yourself stay as they are.">What should happen in it (optional)<textarea rows="2" data-steertext placeholder="She stands up and walks out."></textarea></label>
        </div>
        <div class="st-row" data-steers style="align-items:center;flex-wrap:wrap" hidden></div>
        <div class="st-dim" data-steer hidden></div>
        <label class="st-toggle" title="Let the model think before writing dialogue. Usually better lines, slower. Some models can only switch thinking off for the whole LLM, so they may think on every step of the clip."><input type="checkbox" data-k="think"> Think before writing dialogue</label>
      </div></details>
      <details class="st-card" open data-sec="clips"><summary>Clips</summary><div class="st-in" data-clips></div></details>
      <details class="st-card" data-sec="plan"><summary>Plan</summary><div class="st-in" data-plan></div></details>
      ${embed ? "" : `<details class="st-card" data-sec="refs"><summary>References and frames</summary><div class="st-in" data-refs></div></details>
      <details class="st-card" data-sec="llm"><summary>LLM</summary><div class="st-in" data-llm></div></details>
      <details class="st-card" data-sec="other"><summary>Outside Motion Context</summary><div class="st-in">
        <div class="st-dim">With Motion Context's Save Latent in the workflow, the story follows its folder and clip, and the timing comes from the workflow. These are for other workflows.</div>
        <label>Story name<input data-k="chain"></label>
        <div class="st-row">
          <label title="Auto reads it from your workflow: H3's Reference to Video node means Reference, its First / Last node means First / Last, anything else Text.">Prompt type<select data-k="mode"><option value="auto">Auto</option><option value="ref">Reference</option><option value="fl">First / Last</option><option value="t2v">Text</option></select></label>
          <label title="After a render, the next run writes the next clip. Same clip again renders the last clip again with its prompt.">Next run<select data-k="next_run"><option value="auto">Next clip</option><option value="same">Same clip again</option></select></label>
        </div>
        <div class="st-row">
          <label>Frames<input type="number" min="9" data-k="frames"></label>
          <label>FPS<input type="number" min="1" step="0.001" data-k="fps"></label>
          <label title="Frames each clip holds from the one before.">Held<input type="number" min="0" data-k="held"></label>
          <label title="Frames cut from each clip's end.">Trimmed<input type="number" min="0" data-k="trim"></label>
        </div>
      </div></details>`}
    </div>`;
  // Keep the canvas from grabbing clicks, drags, scrolls and keys meant
  // for the panel (as Nexus does).
  root.addEventListener("mousedown", (e) => e.stopPropagation());
  root.addEventListener("pointerdown", (e) => e.stopPropagation());
  root.addEventListener("contextmenu", (e) => e.stopPropagation());
  if (!embed) root.addEventListener("wheel", (e) => e.stopPropagation());   // Nexus has its own
  root.addEventListener("keydown", (e) => {
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(e.target?.tagName || "")) e.stopPropagation();
  });
  const $ = (s) => root.querySelector(s);

  // every text box gets Nexus's drag handle along its bottom. Sizes are
  // kept while the page is open (not in the workflow, so dragging a box
  // never counts as a change to the run), and survive the panel redrawing.
  const sizes = {};
  const sizeKey = (ta) => ta.dataset.k ? `k_${ta.dataset.k}` : ta.dataset.prompt ? `p_${ta.dataset.prompt}`
    : ta.dataset.beat ? `b_${ta.dataset.beat}` : ta.dataset.note ? `n_${ta.dataset.note}` : null;
  const addGrips = (box) => box.querySelectorAll("textarea").forEach((ta) => {
    if (ta.parentElement?.classList.contains("st-tawrap")) return;
    const key = sizeKey(ta);
    const wrap = document.createElement("div");
    wrap.className = "st-tawrap";
    ta.replaceWith(wrap);
    wrap.appendChild(ta);
    const grip = document.createElement("div");
    grip.className = "st-tagrip";
    grip.setAttribute("role", "separator");
    grip.setAttribute("aria-orientation", "horizontal");
    grip.title = "Drag to make the box taller or shorter. Double-click to put it back.";
    wrap.appendChild(grip);
    if (key && sizes[key]) ta.style.height = `${sizes[key]}px`;
    dragTaller(grip, ta, root, (h) => { if (key) sizes[key] = h; });
    grip.addEventListener("dblclick", (e) => { e.stopPropagation(); ta.style.height = ""; if (key) delete sizes[key]; });
  });
  // the server names Nexus's section; this node's own is called LLM
  const named = (msg) => embed ? msg || "" : String(msg || "").replace(/under Enhancer\b/g, "under LLM");
  const status = (msg, err = false) => { const el = $("[data-status]"); el.textContent = named(msg); el.classList.toggle("err", !!err); };

  // inputs bound to st
  const syncAhead = () => {
    const off = Number(st.clips) > 0;
    const lab = root.querySelector("[data-ahead]");
    lab.style.opacity = off && !embed ? "0.45" : "";
    lab.querySelectorAll("input,button").forEach((el) => { el.disabled = off; });
  };
  const syncSong = () => {
    $("[data-dlabel]").textContent = isSong() ? "Lyrics" : "Your dialogue (optional)";
    $('[data-k="dialogue"]').placeholder = isSong()
      ? embed ? "The whole song, a line to a row. Time lyrics, under the waveform, then finds when each one is sung."
        : "The words sung in clip 1, an empty line, then clip 2's."
      : "One spoken line per line, as Name: words. Only these lines are spoken. An empty line starts the next clip's.";
    $("[data-songstart]").hidden = !isSong();
    $("[data-songhint]").hidden = !isSong();
    if (view) renderTiming();
    syncDialogue();
  };
  // how the typed dialogue is split: story_engine's dialogue_blocks
  const countWords = (line) => {
    const m = line.trim().match(/^([^:"\u201c.!?]{1,40}?)\s*:\s*(.+)$/);
    const cjk = /[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/g;
    const said = m ? m[2] : line;
    return Math.ceil((said.match(cjk) || []).length / 2
      + said.replace(cjk, " ").split(/\s+/).filter((w) => /[\p{L}\p{N}]/u.test(w)).length);
  };
  const syncDialogue = () => {
    const el = $("[data-dhint]");
    const text = String(st.dialogue || "");
    el.hidden = isSong() || !text.trim();
    if (el.hidden) return;
    const blocks = text.trim().split(/\n[^\S\n]*(?:\r?\n[^\S\n]*)+/);
    if (blocks.length < 2) {
      el.textContent = "Handed out across the clips by time. To choose what each clip says, put an empty line between one clip's lines and the next.";
      return;
    }
    const room = view?.timing?.words;
    const long = !room ? [] : blocks.map((b, i) => [i + 1, b.split("\n")
      .filter((l) => l.trim() && !/^\s*(\[[^\]]*\]|-+)\s*$/.test(l))
      .reduce((n, l) => n + countWords(l), 0), room[i ? 1 : 0]]).filter(([, n, fits]) => n > fits * 1.2);
    const clips = Number(st.clips) || 0;
    el.textContent = `${blocks.length} blocks: one per clip, clips 1 to ${blocks.length}. A lone - is a clip where no one speaks.`
      + long.map(([k, n, fits]) => ` Clip ${k} is too long: ${n} words, about ${fits} fit.`).join("")
      + (clips && clips < blocks.length ? ` Clips is set to ${clips}, so the blocks after that aren't used.` : "");
  };
  const bindInputs = () => {
    root.querySelectorAll("[data-k]").forEach((el) => {
      const k = el.dataset.k;
      if (el.type === "checkbox") el.checked = !!st[k]; else el.value = st[k] ?? "";
      el.oninput = el.onchange = () => {
        const v = el.type === "checkbox" ? el.checked : el.type === "number" ? Number(el.value) : el.value;
        st[k] = v;
        if (k === "clips") { syncAhead(); syncSteer(); }
        if (k === "dialogue" || k === "clips") syncDialogue();
        if (k === "song") syncSong();
        if (k === "dialogue") host.typed?.();
        host.touch();
      };
    });
    const box = $("[data-steerclip]");
    box.oninput = box.onchange = () => {
      const n = Math.min(9999, Math.max(0, Math.round(Number(box.value) || 0)));
      st.steer_clip = n;            // emptied: back to the next clip
      syncSteer();
      host.touch();
    };
    box.onblur = syncSteer;
    const words = $("[data-steertext]");
    words.oninput = words.onchange = () => {
      setSteer(steerAt, words.value);
      syncSteer();
      host.touch();
    };
    words.onblur = syncSteer;         // it may have moved on to the next clip meanwhile
    syncAhead();
    syncSong();
    syncSteer();
  };

  // rendering the story
  const typingIn = (...boxes) => boxes.some((box) => box.contains(document.activeElement)
    && /^(TEXTAREA|INPUT)$/.test(document.activeElement.tagName));
  const render = (v) => {
    const waited = st.steer_clip && steerOf(st.steer_clip) && steerUsed() !== st.steer_clip;
    view = v;
    takeOldSteer();
    // the steer you were on has just been used: on to the next clip
    if (waited && steerUsed() === st.steer_clip) st.steer_clip = 0;
    host.seen?.(v);
    if (v.busy && v.about && !stopping) nowText = v.step || "Describing";
    if (v.described) described = v.described;
    if (!v.busy && asked) heard(v);
    syncDialogue();
    $("[data-chain]").textContent = v.chain ? `${v.kind === "chain" ? "Chain" : "Story"}: ${v.chain}` : "";
    renderTiming();
    draw();
    if (v.busy) startWaiting(v.step);
    else if (writing) stopWaiting(v.error ? `${v.about ? "Not described" : "Writing failed"}: ${v.error}` : (v.note || "Done."), !!v.error);
    else {
      lockButtons(busy);
      if (v.note) status(v.note);
    }
    if (!v.busy) sendEdits();
  };
  // the description asked for here is done: it becomes the note, unless the
  // note was changed meanwhile
  const heard = (v) => {
    const { key, was } = asked;
    if (v.about !== key) return;
    asked = null;
    if (v.error) notDone = { key, why: `Not described: ${named(v.error)}` };
    else if (v.told?.key === key && (st.ref_notes[key] || "") === was) {
      st.ref_notes[key] = v.told.text;
      host.touch();
    }
  };
  const renderTiming = () => {
    const t = view?.timing;
    const el = $("[data-timing]");
    const said = t?.words && !isSong() ? ` Room for about ${t.words[0]} spoken words in clip 1${t.words[1] !== t.words[0] ? `, ${t.words[1]} in later ones` : ""}.` : "";
    const unread = t?.unread || [];
    el.className = unread.length ? "st-warn" : "st-dim";
    el.textContent = !t ? "" : unread.length
      ? `Your workflow only works out ${unread.join(" and ")} while it runs, so Story can't read ${unread.length > 1 ? "them" : "it"}. Type ${unread.length > 1 ? "them" : "it"} under Outside Motion Context.`
      : `Each clip: ${t.frames} frames, ${(t.frames / t.fps).toFixed(2)} s.${said}`;
    syncSteer();
  };
  // ---- the steers: one for each clip, {clip: text} ----
  let steerAt = 1;                    // the clip whose steer the box holds
  const steerOf = (n) => String(st.steers?.[n] || "").trim();
  const setSteer = (n, text) => {
    const all = { ...st.steers };     // never in place: the empty one is every panel's
    if (String(text).trim()) all[n] = text; else delete all[n];
    st.steers = all;
  };
  const used = (n) => !!steerOf(n) && view?.steer_used?.[n] === steerOf(n);
  // the picked clip, when its steer has been used
  const steerUsed = () => (used(st.steer_clip) ? st.steer_clip : 0);
  // a workflow from 1.3 and before has one steer and the clip it was for
  const takeOldSteer = () => {
    const text = String(st.steer || "").trim();
    if (!text) return;
    const was = Object.entries(view.steer_used || {}).some(([n, t]) => t === text && (!st.steer_clip || Number(n) === st.steer_clip));
    if (!was && !Object.keys(st.steers || {}).length) setSteer(st.steer_clip || view.steer_next || 1, text);
    st.steer = ""; st.steer_clip = 0;
    host.touch();
  };
  const syncSteer = () => {
    const box = $("[data-steerclip]"), words = $("[data-steertext]"), said = $("[data-steer]");
    // while you type, the box stays on its clip even when the chain moves on
    if (document.activeElement !== words) {
      steerAt = st.steer_clip || view?.steer_next || 1;
      words.value = st.steers?.[steerAt] || "";
    }
    const n = steerAt, clips = Number(st.clips) || 0;
    if (document.activeElement !== box) box.value = String(n);
    const c = (view?.clips || []).find((x) => x.clip === n);
    const after = (view?.clips || []).some((x) => x.clip > n);
    const kept = c?.edited && !used(n), past = clips && n > clips;
    said.className = kept || past ? "st-warn" : "st-dim";
    said.textContent = !steerOf(n) ? ""
      : used(n) ? `Used for clip ${n}. Change the words to steer it again.`
      : past ? `Clips is set to ${clips}, so this isn't used.`
      : kept ? `Clip ${n}'s prompt is ${c.joined ? "your own" : "your own edit"}, so a run keeps it. Press Rewrite on its card to use the steer.`
      : c ? `Clip ${n} already has a prompt. It's written again with this when it runs${after ? ", and the clips after it are dropped" : ""}.`
      : `Used when clip ${n} is written.`;
    said.hidden = !said.textContent;
    const row = $("[data-steers]"), all = Object.keys(st.steers || {}).map(Number).filter(steerOf).sort((a, b) => a - b);
    const html = !all.length ? "" : `<span class="st-dim">Steers:</span>${all.map((k) => `<button data-steergo="${k}" title="${esc(`${used(k) ? "Used. " : ""}${steerOf(k)}`)}"${used(k) ? ` style="opacity:.55"` : ""}>${k}</button>`).join("")}<span style="flex:1"></span><button data-steerclear title="Empty every clip's steer">Clear all</button>`;
    if (row.dataset.html === html) return;
    row.dataset.html = html;
    row.innerHTML = html;
    row.hidden = !html;
    row.querySelectorAll("[data-steergo]").forEach((b) => b.onclick = () => { st.steer_clip = Number(b.dataset.steergo); syncSteer(); host.touch(); });
    if (html) twice(row.querySelector("[data-steerclear]"), "Click again", () => { st.steers = {}; st.steer_clip = 0; syncSteer(); host.touch(); });
  };
  // the clips, the plan and the references. A box being typed in is left
  // alone, and drawn once the typing is over
  // a button that can lose work asks in itself and wants a second click: a
  // browser's own question leaves full screen
  const twice = (b, question, go) => {
    let timer = null;
    const was = b.textContent;
    const calm = () => { clearTimeout(timer); timer = null; b.textContent = was; b.classList.remove("sure"); };
    b.onclick = () => {
      if (timer) { calm(); go(); return; }
      b.textContent = question; b.classList.add("sure");
      timer = setTimeout(calm, 4000);
    };
  };
  const draw = () => {
    const v = view;
    const clips = $("[data-clips]");
    const plan = $("[data-plan]");
    redraw = false;
    renderRefs();
    if (typingIn(clips, plan)) { redraw = true; return; }
    const openPrompts = new Set([...clips.querySelectorAll("details[data-pd][open]")].map((d) => d.dataset.pd));
    const j = v.join;
    const joinNote = !j ? "" : `<div class="st-dim">${j.first === j.last ? `Clip ${j.first} was` : `Clips ${j.first} to ${j.last} were`} made without Story. It carries on after ${j.first === j.last ? "it" : "them"}, so say in Story idea what the film is and what happened so far.</div>`
      + (j.without.length ? `<div class="st-warn">No prompt was recorded for clip ${j.without.join(", ")}. ${embed ? "Story only knows it from the idea and the last clip's ending." : "Wire the prompt into Save Latent's prompt input to have it recorded."}</div>` : "");
    if (!v.clips?.length && j) {
      clips.innerHTML = joinNote;
    } else if (!v.clips?.length) {
      clips.innerHTML = `<div class="st-dim">No clips yet. ${embed ? "Press Run/Re-roll or Chain in the control panel" : "Queue a run"}, or press Write next to see clip 1's prompt first.</div>`;
    } else {
      clips.innerHTML = v.clips.map((c) => `
        <div class="st-clip ${c.clip === v.run_clip ? "now" : ""}" data-clip="${c.clip}">
          <div class="st-row" style="align-items:center">
            <b>Clip ${c.clip}</b>
            ${c.rendered ? `<span class="st-chip ok">rendered</span>` : `<span class="st-chip">written</span>`}
            ${c.joined ? `<span class="st-chip acc" title="This clip was made without Story. Its prompt is never written over by a run.">made without Story</span>` : c.edited ? `<span class="st-chip acc">edited</span>` : ""}
            ${c.old_take ? `<span class="st-chip warn" title="Clip ${c.clip - 1} has a new take since this prompt was written. ${c.edited ? "You edited it, so it's kept: press Rewrite to write it from the new take." : "It's written again when the chain gets to this clip."}">old take</span>` : ""}
            ${c.refs_changed?.length ? `<span class="st-chip warn" title="${esc(`Different from when this prompt was written: ${c.refs_changed.join(", ")}. Press Rewrite to write it with the ones used now.`)}">references changed</span>` : ""}
            ${c.clip === v.run_clip ? `<span class="st-chip acc">next run</span>` : ""}
            <span style="flex:1"></span>
            <button data-rewrite="${c.clip}" title="A new prompt for this clip, with the next LLM seed. Clips after it are dropped, since they no longer follow from it.">Rewrite</button>
          </div>
          ${c.beat ? `<div class="st-dim">${esc(c.beat)}</div>` : ""}
          ${c.lines.length ? c.lines.map((l) => `<div class="st-line"><b>${esc(l.speaker || (c.song ? "Sings" : "Voice"))}:</b> ${esc(l.text)}</div>`).join("") : `<div class="st-dim">${c.song ? "No one sings." : "No one speaks."}</div>`}
          ${c.waiting.length ? `<div class="st-dim">Waiting for later clips: ${c.waiting.map((l) => esc((l.speaker ? l.speaker + ": " : "") + l.text)).join(" / ")}</div>` : ""}
          ${c.voices?.length ? `<div class="st-dim" title="The saved voices this clip is made with, and their numbers in its prompt.">Saved voices: ${esc(c.voices.map((x) => `${x.name} (Audio ${x.n})`).join(", "))}</div>` : ""}
          ${c.note ? `<div class="st-warn">${esc(c.note)}</div>` : ""}
          <details data-pd="${c.clip}" ${openPrompts.has(String(c.clip)) ? "open" : ""}><summary class="st-dim" style="cursor:pointer">Prompt${c.seed ? ` (LLM seed ${c.seed})` : ""}</summary>
            <textarea class="mono" rows="8" data-prompt="${c.clip}" ${v.busy && c.clip >= (v.writing_clip || Infinity) ? "readonly" : ""} title="Saved when you click out of the box.">${esc(edits.get(`clip ${c.clip}`)?.body.text ?? c.prompt)}</textarea>
          </details>
        </div>`).join("") + joinNote;
    }
    const held = (v.beats || []).filter((b) => b.locked).length, all = v.beats?.length || 0;
    // both when only some are locked: the one that would do nothing is left out
    const lockAll = !all ? "" : `<div class="st-row st-lockall" style="align-items:center"><span class="st-dim">${held} of ${all} beats locked</span><span style="flex:1"></span>
        ${held < all ? `<button data-lockall="1" title="Keep every beat word for word as it is now. With all of them locked, Story skips planning before each clip, so the plan no longer follows how the clips turn out.">\u{1F512} Lock all</button>` : ""}
        ${held ? `<button data-lockall="" title="Hand every beat back to the LLM, to rewrite as the film goes, the ones you wrote yourself included.">\u{1F513} Unlock all</button>` : ""}</div>`;
    plan.innerHTML = v.plan ? `<pre>${esc(v.plan)}</pre>` + lockAll + (v.beats || []).map((b) => `
        <div class="st-beat"><span class="n">${b.n}</span><textarea rows="2" data-beat="${b.n}" title="Saved and locked when you click out of the box.">${esc(edits.get(`beat ${b.n}`)?.body.text ?? b.text)}</textarea>
          <button class="st-lock ${b.locked ? "on" : ""}" data-lock="${b.n}" title="${b.locked
            ? "Locked: the LLM keeps this beat word for word. Click to hand it back to the LLM."
            : "Not locked: the LLM may rewrite this beat as the film goes. Click to lock it as it is."}">${b.locked ? "\u{1F512}" : "\u{1F513}"}</button></div>`).join("")
      + `<div class="st-dim">A beat you edit is saved and locked when you click out of it: the LLM keeps it word for word, plans around it, and its clip carries it out.</div>`
      : `<div class="st-dim">The plan is written with clip 1.</div>`;
    addGrips(clips);
    addGrips(plan);
    clips.querySelectorAll("[data-rewrite]").forEach((b) => {
      const k = Number(b.dataset.rewrite), after = v.clips.length - k;
      const go = () => {
        if (busy || writing) return;
        // the same seed would write much the same again. One the user
        // changed stands, and a rewrite that failed goes on with its own.
        const was = v.clips.find((c) => c.clip === k)?.seed;
        if (!was || was === Number(st.seed)) {
          st.seed = (Number(st.seed) || 0) % 4294967295 + 1;
          $('[data-k="seed"]').value = st.seed;
          host.touch();
        }
        act("write", { clip: k });
      };
      if (after > 0) twice(b, `Drops the ${after === 1 ? "clip" : `${after} clips`} after it. Click again`, go);
      else b.onclick = go;
    });
    clips.querySelectorAll("[data-prompt]").forEach((ta) => ta.onchange = () => {
      const k = Number(ta.dataset.prompt);
      const c = (view.clips || []).find((x) => x.clip === k);
      if (c && c.prompt !== ta.value) saveEdit({ clip: k, text: ta.value }, `Clip ${k}'s prompt saved.`);
    });
    plan.querySelectorAll("[data-lock]").forEach((b) => b.onclick = () => {
      const n = Number(b.dataset.lock);
      const cur = (view.beats || []).find((x) => x.n === n);
      act("edit", { beat: n, lock: !cur?.locked });
    });
    plan.querySelectorAll("[data-lockall]").forEach((b) => {
      if (b.dataset.lockall) b.onclick = () => act("edit", { lock_all: true });
      else twice(b, "Yours may be rewritten. Click again", () => act("edit", { lock_all: false }));
    });
    plan.querySelectorAll("[data-beat]").forEach((ta) => ta.onchange = () => {
      const n = Number(ta.dataset.beat);
      const b = (view.beats || []).find((x) => x.n === n);
      if (b && b.text !== ta.value) saveEdit({ beat: n, text: ta.value }, `Beat ${n} saved and locked.`);
    });
  };

  // a clip being written in the background (Write next, Rewrite, or one
  // already going when the panel opened): progress comes as events, and
  // the panel also asks for the state until it's done, so a missed event
  // can't leave it blank
  const lockButtons = (on) => {
    const problem = (host.problem && host.problem()) || "";
    $("[data-problem]").textContent = problem;
    $("[data-problem]").hidden = !problem;
    setTimeout(syncAhead, 0);      // its own boxes stay as Clips says
    root.querySelectorAll("button").forEach((b) => {
      if (["refresh", "cancel"].includes(b.dataset.act)) return;
      const why = b.dataset.act === "write" || b.dataset.act === "over" || b.dataset.rewrite ? locked() : "";
      b.disabled = on || !!why;
      if (b.dataset.tip === undefined) b.dataset.tip = b.title;
      b.title = why || b.dataset.tip;
    });
    const stop = root.querySelector('[data-act="cancel"]');
    stop.hidden = !writing;
    if (!writing) stop.disabled = false;
  };
  // once Stop is pressed the status says so until the write has ended
  let stopping = false, asking = false;
  const writingNow = (step) => {
    nowText = stopping ? "Stopping..." : view?.busy && view.about ? step || "Describing" : `Writing... ${step || ""}`.trim();
    status(nowText);
    const line = root.querySelector("[data-now]");      // beside the button pressed, too
    if (line) line.textContent = nowText;
  };
  const startWaiting = (step) => {
    if (!writing) stopping = false;
    writing = true;
    lockButtons(true);
    writingNow(step);
    // one question at a time: a browser only has a few out at once, and
    // Stop would wait behind them
    if (!pollTimer) pollTimer = setInterval(async () => {
      if (asking) return;
      asking = true;
      try { render(await ask("state")); } catch { /* try again next tick */ }
      asking = false;
    }, POLL_MS);
  };
  const stopWaiting = (msg, err) => {
    writing = stopping = false;
    clearInterval(pollTimer);
    pollTimer = null;
    lockButtons(false);
    status(msg, err);
    setTimeout(changed, 0);      // anything wired meanwhile
  };
  const handle = (d) => {
    if (d.writing) {             // a run started writing: follow it, and lock what it's writing
      startWaiting("");
    } else if (d.view) {
      if (d.done) { render({ ...d.view, busy: false, error: d.error || "" }); }
      else render(d.view);
    } else if (d.done && writing) {
      stopWaiting(d.error ? `Writing failed: ${d.error}` : "Done.", !!d.error);
    } else if (d.step) {
      if (writing) writingNow(d.step);
      else status(d.step);
    }
  };
  const reload = async () => {
    if (busy || writing || (host.active && !host.active())) return;
    try { render(await ask("state")); } catch { /* the next run or Refresh tries again */ }
  };
  // the host says what the panel shows of it: when that changes, reload
  let shown = null;
  const changed = async () => {
    if (busy || writing || (host.active && !host.active())) return;
    try {
      const now = await host.watch();
      const first = shown === null;
      if (now === shown) return;
      shown = now;
      if (!first) await reload();
    } catch { /* the workflow can't be read yet */ }
  };
  setTimeout(changed, 600);
  const me = { id: host.id, handle, reload, changed };
  PANELS.add(me);

  const renderRefs = () => {
    const box = $("[data-refs]");
    if (!box) return;
    if (typingIn(box)) { redraw = true; return; }
    const found = view?.refs || [];
    const extra = st.extra_refs || [];
    const kf = view?.keyframes || {};
    const NAMES = { ref: "Reference", fl: "First / Last", t2v: "Text" };
    // the user's note, else the LLM's own description: changing that makes
    // it the user's, and emptying the box leaves it to the LLM again
    const noteBox = (key, hint) => {
      const own = st.ref_notes[key] || "", its = own.trim() ? "" : described[key] || "";
      return `<textarea rows="${own || its ? 5 : 3}" data-note="${esc(key)}" placeholder="${esc(hint)}">${esc(its || own)}</textarea>${its ? `<div class="st-dim" data-its>Written by the LLM. Change it to make it your own.</div>` : ""}`;
    };
    const nowLine = (key) => view?.busy && view.about === key ? `<div class="st-dim st-now" data-now>${esc(nowText)}</div>`
      : notDone?.key === key ? `<div class="st-warn">${esc(notDone.why)}</div>` : "";
    const row = (name, removable, label = "", key = name) => `
      <div class="st-ref">${name ? `<img src="${esc(thumbUrl(name))}" data-full="${esc(viewUrl(name))}" alt="">` : ""}<div class="st-refnote"><div class="st-dim">${esc(label || name)}</div>${noteBox(key, name ? "Empty: the LLM describes it when it writes a clip. Or press Describe, or write what it shows." : "Write what it shows.")}</div><div class="st-refdo">${name ? `<button data-again="${esc(name)}" title="Have the LLM look at this picture now and write the note.">Describe</button>` : ""}${removable ? `<button data-drop="${esc(name)}" title="Remove">✕</button>` : ""}</div></div>${nowLine(key)}`;
    const mediaRow = (m) => {
      const what = `${m.kind} ${m.n}${m.name ? `, ${m.name}` : ""}`;
      const hint = m.kind === "Video"
        ? (m.name ? "Empty: the LLM watches it when it writes a clip. Or press Describe, or write what it shows." : "Write what it shows.")
        : st.song && m.slot === 1 ? "The song: a note on its style (optional)." : "Write what it sounds like (the LLM can't hear it).";
      return `<div class="st-ref"><div class="st-refnote"><div class="st-dim">${esc(what)}</div>${noteBox(m.key, hint)}</div>${m.kind === "Video" && m.name ? `<div class="st-refdo"><button data-again="${esc(m.key)}" title="Have the LLM watch this video now and write the note.">Describe</button></div>` : ""}</div>${nowLine(m.key)}`;
    };
    const head = view ? `<div class="st-dim">Prompt type: <b>${NAMES[view.mode] || view.mode}</b>${st.mode === "auto" ? " (read from your workflow)" : ` (set by hand; your workflow looks like ${NAMES[view.auto_mode] || view.auto_mode})`}</div>` : "";
    let body;
    if (view?.mode === "fl") {
      const rows = ["first", "last"].filter((w) => kf[w]).map((w) => `<div class="st-dim">${w === "first" ? "First frame (clip 1 opens on it)" : "Last frame (every clip is written to end on it)"}:</div>` + row(kf[w], false, w === "first" ? "First frame" : "Last frame"));
      body = rows.length ? rows.join("") : `<div class="st-dim">No first or last frame from a Load Image node is wired into H3's First / Last node, so the prompts are written as Text.</div>`;
    } else {
      const wired = view?.ref_node;
      body = (found.length ? `<div class="st-dim">${wired ? "From your workflow's Reference to Video node, in H3's order" : "Added here"}:</div>`
          + found.map((r) => row(r.name, !wired, r.name ? `${r.n}. ${r.name}` : `${r.n}. Not from a Load Image node`, r.key)).join("")
        : `<div class="st-dim">No reference pictures found in the workflow.</div>`)
        + (wired
          ? (extra.length ? `<div class="st-warn">Not used: ${extra.map(esc).join(", ")}. H3 only gets the pictures wired into its Reference to Video node.</div>` : "")
          : extra.filter((n) => !found.some((r) => r.name === n)).map((n) => row(n, true)).join("")
            + `<div class="st-bar"><button data-addref>Add picture</button></div>`)
        + (view?.media || []).map((m) => mediaRow(m)).join("");
    }
    box.innerHTML = head + body;
    // no small copy (a linked folder, say): the picture itself, once
    box.querySelectorAll("img[data-full]").forEach((el) => el.onerror = () => { el.onerror = null; el.src = el.dataset.full; });
    box.querySelectorAll("[data-note]").forEach((el) => {
      el.oninput = () => {
        st.ref_notes[el.dataset.note] = el.value;
        el.parentElement.closest(".st-refnote").querySelector("[data-its]")?.remove();
        host.touch();
      };
    });
    addGrips(box);
    box.querySelectorAll("[data-again]").forEach((b) => b.onclick = () => {
      const key = b.dataset.again;
      asked = { key, was: st.ref_notes[key] || "" };
      notDone = null;
      act("describe", { name: key });
    });
    box.querySelectorAll("[data-drop]").forEach((b) => b.onclick = () => {
      st.extra_refs = extra.filter((n) => n !== b.dataset.drop);
      if (view) view.refs = found.filter((r) => r.name !== b.dataset.drop).map((r, i) => ({ ...r, n: i + 1 }));
      renderRefs();
      reload();
    });
    const addBtn = box.querySelector("[data-addref]");
    if (addBtn) addBtn.onclick = () => {
      const now = () => st.extra_refs || [];
      if (now().length >= 9) { status("Nine pictures is the most H3 takes.", true); return; }
      const add = (names) => {
        st.extra_refs = [...now(), ...names.filter((n) => !now().includes(n))].slice(0, 9);
        renderRefs();
        reload();
      };
      closeMenu = openFileMenu({
        kind: "image", title: "Add reference pictures", max: 9 - now().length, accept: "image/*", from: root, names: add,
        files: async (files) => {
          const names = [];
          try {
            for (const f of files.filter((x) => x.type.startsWith("image/"))) {
              const body = new FormData();
              body.append("image", f, f.name);
              const r = await api.fetchApi("/upload/image", { timeoutMs: null, method: "POST", body });
              const d = await r.json();
              if (!r.ok || !d.name) throw new Error(d.error || `HTTP ${r.status}`);
              names.push(d.subfolder ? `${d.subfolder}/${d.name}` : d.name);
            }
          } catch (e) { status(`Upload failed: ${e.message}`, true); }
          if (names.length) add(names);
        },
      });
    };
  };

  // the LLM section: Nexus's prefs
  const svcId = `h3st-svc-${++svcLists}`;       // a list of models for each node
  const renderLlm = () => {
    const box = $("[data-llm]");
    if (!box) return;
    if (pressing) { due = true; return; }        // a button drawn again mid-click loses the click
    box.onpointerdown = (e) => {
      if (!e.target.closest("button")) return;
      pressing = true;
      const up = () => {
        removeEventListener("pointerup", up, true); removeEventListener("pointercancel", up, true);
        setTimeout(() => { pressing = false; if (due) { due = false; renderLlm(); } }, 0);
      };
      addEventListener("pointerup", up, true); addEventListener("pointercancel", up, true);
    };
    if (!llmPrefs) { box.innerHTML = `<div class="st-dim">Loading...</div>`; return; }
    const L = llmPrefs, from = sourceOf(L);
    const opts = (list, cur, none) => [`<option value="">${none}</option>`, ...list.map((m) => `<option ${m === cur ? "selected" : ""}>${esc(m)}</option>`)].join("");
    const keyBox = (tip, empty, name = "API key") => `<label title="${tip}">${name}<span class="st-pair"><input type="password" data-lkey autocomplete="new-password" spellcheck="false" placeholder="${L.api_key_set ? "Saved. Type a new one to replace it" : empty}">${L.api_key_set ? `<button data-lkeydel>Remove</button>` : ""}</span></label>`;
    const longest = (k, tip) => `<label title="${tip}">Longest answer (tokens)<input type="number" min="256" max="131072" step="256" data-l="${k}" value="${L[k] ?? ""}" placeholder="Auto"></label>`;
    const thinks = `<label class="st-toggle" title="Let the model think before every step. Slower${from === "online" ? ", and it costs more. Some online models always think a bit" : ""}."><input type="checkbox" data-l="thinking" ${L.thinking ? "checked" : ""}> Thinking</label>`;
    const sid = serviceOf(L), S = SERVICES[sid], mk = `model_${sid}`;
    const found = svc.key === serviceKey(L) ? svc : { list: [], msg: "", busy: false };
    const picked = pickNote(found.list.find((m) => m.id === L[mk])), mix = mixNote(L);
    const online = () => `
      <label>Service<select data-l="service">${Object.entries(SERVICES).map(([v, s]) => `<option value="${v}"${v === sid ? " selected" : ""}>${s.name}</option>`).join("")}</select></label>
      <div class="st-dim">${S.note}</div>
      ${sid === "other" ? `<label title="${LLM_TIPS.service_url}">Service address<input data-l="service_url" spellcheck="false" value="${esc(L.service_url || "")}" placeholder="https://api.example.com/v1"></label>` : ""}
      ${keyBox(LLM_TIPS.service_key, S.keys ? `From ${S.keys}` : "The service's API key")}
      <label title="${LLM_TIPS.service_model}">Model name<span class="st-pair"><input data-l="${mk}" list="${svcId}" spellcheck="false" value="${esc(L[mk] || "")}" placeholder="Press Find models, then pick or type"><button data-svcmodels ${found.busy ? "disabled" : ""}>${found.busy ? "Looking..." : "Find models"}</button></span></label>
      <datalist id="${svcId}">${found.list.map((m) => `<option value="${esc(m.id)}"${m.note ? ` label="${esc(m.note)}"` : ""}></option>`).join("")}</datalist>
      ${picked ? `<div class="st-dim" data-svcpick>${picked}</div>` : ""}
      ${mix ? `<div class="st-dim" data-svcmix>${mix}</div>` : ""}
      ${found.msg ? `<div class="st-dim" data-svcmsg>${esc(found.msg)}</div>` : ""}
      <div class="st-row">${longest("online_max_tokens", LLM_TIPS.service_longest)}${thinks}</div>
      <div class="st-dim">${SENT_NOTE}</div>`;
    const sampling = `
      <div class="st-row">${SAMPLING.map(([k, lab, lo, hi, step]) => `<label title="${k === "temperature" ? "Empty = 0.7." : "Empty = the server's general default, not tuned for your model."}">${lab}<input type="number" min="${lo}" max="${hi}" step="${step}" data-l="${k}" value="${L[k] ?? ""}" placeholder="${k === "temperature" ? "0.7" : "general"}"></label>`).join("")}</div>
      <div class="st-dim">An empty Temperature uses 0.7; any other empty box uses the server's general value, not one tuned for your model. Recommended model: Qwen4 35B A3B with its vision file, which also suits cards with little memory. Its settings with Thinking off: temperature 0.7, top P 0.8, top K 20, min P 0, presence penalty 1.5, repeat penalty 1.0. With Thinking on: temperature 1.0, top P 0.95, presence penalty 0, the rest the same.</div>`;
    const kind = kindOf(L), K = LOCAL_KINDS[kind], gone = kind === "other" ? "" : localGone(found.list, L.own_model);
    const own = () => `
      <label title="${LLM_TIPS.kind}">Server<select data-l="own_kind">${Object.entries(LOCAL_KINDS).map(([v, k]) => `<option value="${v}"${v === kind ? " selected" : ""}>${esc(k.name)}</option>`).join("")}</select></label>
      <div class="st-dim">${K.note}</div>
      <label title="${LLM_TIPS.url}">Server address<span class="st-pair"><input data-l="url" spellcheck="false" value="${esc(L.url || "")}" placeholder="${K.where}"><button data-svcmodels ${found.busy ? "disabled" : ""}>${found.busy ? "Connecting..." : "Connect"}</button></span></label>
      ${keyBox(LLM_TIPS.key, "Only if your server asks for one", K.key)}
      ${kind === "other" ? `<label title="${LLM_TIPS.own_model_other}">Model name<input data-l="own_model" list="${svcId}" spellcheck="false" value="${esc(L.own_model || "")}" placeholder="Only if your server has several"></label>
      <datalist id="${svcId}">${found.list.map((m) => `<option value="${esc(m.id)}"></option>`).join("")}</datalist>`
      : `<label title="${LLM_TIPS.own_model}">Model<select data-l="own_model">${localOptions(found.list, L.own_model)}</select></label>`}
      ${found.msg ? `<div class="st-dim" data-svcmsg>${esc(found.msg)}</div>` : ""}
      ${gone ? `<div class="st-warn" data-svcgone>${esc(gone)}</div>` : ""}
      <div class="st-row">${longest("max_tokens", LLM_TIPS.longest)}${thinks}</div>
      ${kind === "ollama" ? "" : `<label class="st-toggle" title="Off: it stays loaded, for a server on another card or computer."><input type="checkbox" data-l="own_unload" ${L.own_unload !== false ? "checked" : ""}> Unload the server before renders</label>`}
      ${sampling}`;
    // drawing it again keeps the box being typed in, and what is in it
    const at = box.contains(document.activeElement) ? document.activeElement : null;
    const was = at && (at.dataset.l ? `[data-l="${at.dataset.l}"]` : at.matches("[data-lkey]") ? "[data-lkey]" : ""), typed = at?.value;
    box.innerHTML = `
      <div class="st-dim">Shared with Nexus's enhancer, and kept on this computer, never in a workflow.</div>
      <div class="st-source">${LLM_SOURCES.map(([v, l]) => `<button data-llmown="${v}" class="${v === from ? "primary" : ""}" aria-pressed="${v === from}">${l}</button>`).join("")}</div>
      ${from === "online" ? online() : from === "1" ? own() : `
      <label>Model<select data-l="model">${opts(llmFiles.models, L.model, "(pick a model)")}</select></label>
      <label title="Needed to read the last clip's ending and describe references.">Vision file (mmproj)<select data-l="mmproj">${opts(llmFiles.mmproj, L.mmproj, "none")}</select></label>
      ${L.caption_model && L.caption_model !== L.model ? `<div class="st-dim">Nexus has a separate model for pictures: ${esc(L.caption_model)}. It reads the clip endings and references, with this vision file, and the model above writes. That's one more load per clip.</div>` : ""}
      <div class="st-row">
        <label title="Story always uses at least 24576, whatever is set here: with less, prompts come out broken or cut short. A higher number is used as it is.">Context size (at least 24576 for Story)<input type="number" min="2048" max="131072" step="512" data-l="ctx" value="${L.ctx}"></label>
        ${thinks}
      </div>
      <label title="More llama-server flags, typed as on a command line, added to the end of its start line. One of yours that sets context size, GPU layers or thinking replaces the panel's. Only flags for speed, memory and sampling are allowed. Changing them restarts the LLM on its next use.">Extra flags<input data-l="flags" spellcheck="false" placeholder="e.g. -fa on -t 6" value="${esc(L.flags || "")}"></label>
      ${flagProblem(L.flags, llmFiles.flags_ok) ? `<div class="st-warn">${esc(flagProblem(L.flags, llmFiles.flags_ok))}</div>` : ""}
      ${smallContext(L.flags) ? `<div class="st-warn">${esc(smallContext(L.flags))}</div>` : ""}
      ${sampling}`}`;
    if (was) {
      const el = box.querySelector(was);
      if (el) { if (el.type !== "checkbox" && typed !== at.sent) el.value = typed; el.focus({ preventScroll: true }); }
    }
    box.querySelectorAll("[data-llmown]").forEach((b) => b.onclick = () => saveLlm(sourcePatch(b.dataset.llmown)));
    box.querySelectorAll("[data-l]").forEach((el) => el.onchange = () => {
      let v = el.type === "checkbox" ? el.checked : el.value.trim();
      if (el.type === "number") v = el.value === "" ? null : Number(el.value);
      el.sent = el.value;
      saveLlm({ [el.dataset.l]: v });
      // a new address, or another kind of server, is looked at right away
      if (sourceOf(llmPrefs) === "1" && (el.dataset.l === "url" ? v : el.dataset.l === "own_kind" && llmPrefs.url))
        box.querySelector("[data-svcmodels]")?.click();
    });
    // the key goes straight to the server and is never kept in the page
    const key = box.querySelector("[data-lkey]");
    if (key) key.onchange = () => { const v = key.value.trim(); key.value = ""; if (v) saveLlm({ api_key: v }); };
    const drop = box.querySelector("[data-lkeydel]");
    if (drop) drop.onclick = () => saveLlm({ api_key: "" });
    const find = box.querySelector("[data-svcmodels]");
    if (find) find.onclick = async () => {
      await llmSaves;                    // it asks the service that is saved
      const k = serviceKey(llmPrefs);
      svc = { key: k, list: [], msg: "", busy: true };
      renderLlm();
      svc = await findModels(k);
      // a Basalt's or Ollama's address is kept the way it is asked, and shown that way
      if (svc.url && svc.url !== llmPrefs.url) await saveLlm({ url: svc.url });
      if (svc.url) svc.key = serviceKey(llmPrefs);
      renderLlm();
    };
  };
  // one at a time, so an older setting never lands on a newer one
  const saveLlm = (patch) => {
    llmSaves = llmSaves.then(async () => {
      try {
        const p = await post(`${NEXUS}/prefs`, { llm: patch });
        llmPrefs = p.llm;
        // a Basalt or Ollama address is saved the way it is asked
        shareLlm({ ...patch, ...("url" in patch ? { url: p.llm.url } : {}), api_key_set: !!p.llm.api_key_set });
      } catch (e) { status(`Could not save the LLM setting: ${e.message}`, true); }
      renderLlm();
    });
    return llmSaves;
  };
  // changed on a Nexus node, or on another Story node
  const hearLlm = (patch) => {
    if (!llmPrefs) return;
    const now = { ...llmPrefs, ...patch };
    if (JSON.stringify(now) === JSON.stringify(llmPrefs)) return;
    llmPrefs = now;
    renderLlm();
  };
  // the look: Nexus's, changed from either node
  const wearLook = ({ look, themes }) => {
    const mine = String(look).startsWith("custom:") ? themes.find((t) => `custom:${t.id}` === look) : null;
    const ready = LOOKS.find((l) => l.id === look) || LOOKS[0];
    for (const v of THEME_VARS) root.style.removeProperty(v);
    if (mine) for (const [k, v] of Object.entries(themeVars(mine))) root.style.setProperty(k, v);
    root.dataset.look = mine ? "custom" : ready.id;
    const [bg, panel] = mine ? [mine.bg, mine.panel] : ready.sw;
    if (lumHex(bg) > 0.35) root.dataset.over = "light";
    else if (lumHex(panel) > 0.35) root.dataset.over = "dark";
    else delete root.dataset.over;
    const pick = $("[data-lookpick]");
    pick.innerHTML = [...LOOKS.map((l) => [l.id, l.label]), ...themes.map((t) => [`custom:${t.id}`, t.name])]
      .map(([id, name]) => `<option value="${esc(id)}">${esc(name)}</option>`).join("");
    pick.value = mine ? look : ready.id;
    pick.onchange = async () => {
      shareLook({ look: pick.value, themes });
      try { await post(`${NEXUS}/prefs`, { look: pick.value }); }
      catch (e) { status(`Could not save the look: ${e.message}`, true); }
    };
  };
  let dropLook = null, dropLlm = null;
  const loadLlm = async () => {
    try {
      const [p, f] = await Promise.all([api.fetchApi(`${NEXUS}/prefs`, { timeoutMs: null }).then((r) => r.json()), api.fetchApi(`${NEXUS}/llm`, { timeoutMs: null }).then((r) => r.json())]);
      llmPrefs = p.llm || {};
      llmFiles = { models: f.models || [], mmproj: f.mmproj || [], flags_ok: f.flags_ok || [] };
      wearLook({ look: p.look || "obsidian", themes: p.themes || [] });
    } catch (e) { console.warn("[Story] LLM setup", e); }
    renderLlm();
  };

  // actions
  // edits save on their own, one after another; a write waits for them,
  // so it never starts from an old beat or prompt. One made while a clip
  // is being written waits for that instead, and stays in its box
  const edits = new Map();   // "clip 2" or "beat 3" -> {body, done}
  let saves = Promise.resolve();
  const sendEdits = () => {
    if (!edits.size) return saves;
    saves = saves.then(async () => {
      for (const [key, e] of [...edits]) {
        if (edits.get(key) !== e) continue;
        if (writing) return;
        try {
          const v = await ask("edit", e.body);
          if (edits.get(key) === e) edits.delete(key);
          render(v);
          status(e.done);
        } catch (err) {
          if (err.status === 409) { status("Your edit is saved when the clip being written is done."); return; }
          if (edits.get(key) === e) edits.delete(key);
          status(`Not saved: ${err.message}`, true);
        }
      }
    });
    return saves;
  };
  const saveEdit = (body, done) => {
    edits.set(body.clip ? `clip ${body.clip}` : `beat ${body.beat}`, { body, done });
    if (writing) { status("Your edit is saved when the clip being written is done."); return saves; }
    return sendEdits();
  };
  const act = async (path, extra = {}) => {
    await saves;
    await llmSaves;
    if (busy) return;
    if (writing && path !== "state") return;
    busy = true;
    if (!writing) lockButtons(true);
    try {
      const v = await ask(path, extra);
      render(v);      // a write answers at once with busy set; render starts the waiting
    } catch (e) { status(e.message, true); }
    finally {
      busy = false;
      if (!writing) lockButtons(false);
    }
  };
  root.addEventListener("focusout", () => setTimeout(() => { if (redraw) { draw(); lockButtons(busy || writing); } }, 0));
  root.querySelector('[data-act="cancel"]').onclick = async (e) => {
    e.target.disabled = stopping = true;
    status("Stopping...");
    try { await ask("cancel"); } catch (err) { e.target.disabled = stopping = false; status(err.message, true); }
  };
  root.querySelector('[data-act="write"]').onclick = () => act("write");
  root.querySelector('[data-act="refresh"]').onclick = () => act("state");
  // the button asks for itself: a browser's own question leaves full screen
  const over = root.querySelector('[data-act="over"]');
  let overTimer = null;
  const unsure = () => {
    clearTimeout(overTimer); overTimer = null;
    over.textContent = "Start over"; over.classList.remove("sure");
  };
  over.onclick = () => {
    if (overTimer) { unsure(); act("start_over"); return; }
    over.textContent = "Wipe the story? Click again"; over.classList.add("sure");
    overTimer = setTimeout(unsure, 4000);
  };

  addGrips(root.querySelector('[data-sec="story"]'));
  bindInputs();
  if (!embed) { wearLook({ look: "obsidian", themes: [] }); dropLook = onLook(wearLook); dropLlm = onLlm(hearLlm); loadLlm(); }
  return {
    root,
    bind: bindInputs,                 // the settings came from somewhere else
    setLyrics: (text, words) => {     // Nexus timed them, or a line was dragged
      st.dialogue = text; st.word_times = words;
      $('[data-k="dialogue"]').value = text;
      syncDialogue();
      host.touch();
    },
    load: () => act("state"),
    reload, changed,
    sync: () => { syncSong(); lockButtons(busy || writing); },   // what the host decides changed
    destroy: () => { unsure(); closeMenu?.(); PANELS.delete(me); dropLook?.(); dropLlm?.(); clearInterval(pollTimer); },
    revive: () => { PANELS.add(me); },
  };
}
