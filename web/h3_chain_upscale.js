import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { isRunning, watchRuns } from "./h3_run_watch.js";

// Panel for H3 Chain Upscale. The node's own widgets stay underneath,
// hidden, and stay the source of truth: workflows save and load them as
// usual, and every control here reads and writes them.
//
// Always on top:
//   Chain      pick the chain to upscale; the output size beside it
//   Clips      one tile per clip, colored by state; click to select
//   Status     one line: the selected clip, the chain, the movie, or what
//              a run is doing. The full story is in its hover tip
//   Actions    one main button that does the next thing the chain needs
//              (upscale the clips that need it, then make the movie, Stop
//              while running, with the run's progress inside it), "Clip N
//              only", and a menu with Redo (two clicks) and Clear frames
// Then two tabs:
//   Player     the movie or a clip, with join markers on the seek bar,
//              one row of frame, join, loop, speed, drag and full view
//              buttons, keyboard keys, and a browser copy when a file
//              will not play in the browser
//   Settings   Chain, Upscale, Refine and Video cards. Each shows a one
//              line summary in its header and folds away; Refine and
//              Video have their own on/off switch
// Rows that do not apply are greyed with the reason in their hover tip,
// never hidden, so the panel does not jump.
//
// One clip per queued run, and upscaling never joins the movie: the main
// button does that, once, when the clips are lined up. The status
// refreshes after every run, when a setting changes, and every few seconds
// while the tab is in view.

const NODE = "MiniMaxH3ChainUpscale";
const PROMPT_NODE = "MiniMaxH3ChainPrompt";
const SAVE_NODE = "MiniMaxH3MotionContextSaveLatent";
const ALWAYS = 0;   // a node's mode when it runs (2 is muted, 4 bypassed)
const POLL_MS = 4000;
const ARM_MS = 4000;
const SETTLE_MS = 250;
const MESSAGE_MS = 10000;   // how long a run's message stays on the status line

const NUMBER_STEP = { token_budget: 1024, tile_overlap: 32,
                      min_tile_size: 32, custom_scale: 0.05,
                      start_noise: 1, upscale_steps: 1, crf: 1,
                      sharpen: 0.05 };

const CLIP_TIP = "Upscale only the selected clip, if it needs it. A finished, "
  + "current clip is left as it is; a stopped one picks up where it stopped; "
  + "an out of date one is made again.";
const CHAIN_TIP = "Upscale every clip that needs it, in order. Finished clips "
  + "are skipped. The movie is not made; once every clip is done, this "
  + "button makes it.";

const CSS = `
.h3cu{display:flex;flex-direction:column;gap:7px;color:#ddd;font:12px/1.3 sans-serif;width:100%;height:100%;box-sizing:border-box;padding:2px 4px 6px 2px;overflow-y:auto;overflow-x:hidden;scrollbar-width:thin;}
.h3cu>*{flex:none;}
.h3cu button{cursor:pointer;border:1px solid #555;background:#2a2a2a;color:#ddd;border-radius:4px;padding:5px 6px;font:12px sans-serif;}
.h3cu button:hover{background:#3a3a3a;}
.h3cu button:disabled{opacity:.45;cursor:default;}
.h3cu button.on{border-color:#6f8bbd;background:#1f2a3a;color:#c5d4ee;}
.h3cu button.armed{border-color:#bd7a6f;background:#3a241f;color:#eec9c5;}
.h3cu select,.h3cu input{background:#1d1d1d;color:#ddd;border:1px solid #555;border-radius:4px;padding:4px 5px;font:12px sans-serif;min-width:0;}
.h3cu-row{display:flex;gap:6px;align-items:center;}
.h3cu-row>label{width:58px;flex:none;opacity:.8;}
.h3cu-row>select,.h3cu-row>input{flex:1;}
.h3cu-note{opacity:.7;font-size:11px;min-height:13px;}
.h3cu-status{opacity:.85;font-size:11.5px;min-height:15px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.h3cu-size{opacity:.7;font-size:11px;white-space:nowrap;flex:none;}
.h3cu-strip{display:flex;flex-wrap:wrap;gap:3px 2px;align-items:center;}
.h3cu-tile{position:relative;min-width:48px;height:52px;padding:0!important;border-width:2px!important;border-radius:4px!important;overflow:hidden;display:flex;align-items:center;justify-content:center;}
.h3cu-tile img{height:48px;display:block;}
.h3cu-tile .n{position:absolute;left:2px;top:1px;font-size:10px;font-weight:600;padding:0 3px;border-radius:3px;background:rgba(0,0,0,.6);}
.h3cu-tile .n.solo{position:static;background:none;font-size:13px;}
.h3cu-tile.s-done{background:#24402b;border-color:#3f7a4c;}
.h3cu-tile.s-encode{background:#22324a;border-color:#4a6c9b;}
.h3cu-tile.s-stale{background:#4a3a1c;border-color:#9b7a35;}
.h3cu-tile.s-partial{background:repeating-linear-gradient(45deg,#33302a,#33302a 4px,#2a2a2a 4px,#2a2a2a 8px);border-color:#77705f;}
.h3cu-tile.sel{outline:2px solid #c5d4ee;outline-offset:1px;}
.h3cu-tile.s-new img{opacity:.55;}
.h3cu-join{width:6px;height:2px;background:#3f7a4c;}
.h3cu-join.bad{background:#9b7a35;}
.h3cu-join.none{background:#444;}
.h3cu-actions{display:flex;gap:6px;position:relative;}
.h3cu-main{flex:1;position:relative;overflow:hidden;font-weight:600!important;}
.h3cu-main.primary{border-color:#6f8bbd!important;background:#1f2a3a!important;color:#c5d4ee!important;}
.h3cu-main.stop{border-color:#bd7a6f!important;background:#3a241f!important;color:#eec9c5!important;}
.h3cu-main .pf{position:absolute;left:0;top:0;bottom:0;width:0;background:rgba(156,200,255,.22);transition:width .2s;pointer-events:none;}
.h3cu-main .tx{position:relative;}
.h3cu-menu{position:absolute;right:0;top:100%;margin-top:3px;display:none;flex-direction:column;gap:4px;padding:5px;background:#202020;border:1px solid #555;border-radius:5px;z-index:10;min-width:190px;}
.h3cu-menu.open{display:flex;}
.h3cu-tabs{display:flex;align-items:center;gap:2px;border-bottom:1px solid #3a3a3a;}
.h3cu .h3cu-tab{border:0;border-bottom:2px solid transparent;border-radius:0;background:none;padding:5px 10px;opacity:.65;}
.h3cu .h3cu-tab:hover{background:none;opacity:.9;}
.h3cu .h3cu-tab.on{opacity:1;border-bottom-color:#c5d4ee;background:none;color:#ddd;}
.h3cu-tabs>.h3cu-seg{flex:none;margin-left:auto;}
.h3cu-pane{display:flex;flex-direction:column;gap:7px;}
.h3cu-sec{border:1px solid #3a3a3a;border-radius:5px;}
.h3cu-head{display:flex;align-items:center;gap:6px;padding:5px 7px;cursor:pointer;user-select:none;}
.h3cu-head .t{flex:none;font-weight:600;}
.h3cu-head .s{flex:1;min-width:0;opacity:.6;font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;text-align:right;}
.h3cu-head .c{opacity:.6;width:10px;flex:none;}
.h3cu-body{display:flex;flex-direction:column;gap:6px;padding:2px 7px 7px;}
.h3cu-body.hide{display:none;}
.h3cu-seg{display:flex;flex:1;gap:0;}
.h3cu-seg button{flex:1;border-radius:0;margin-left:-1px;padding:4px 2px;}
.h3cu-seg button:first-child{border-radius:4px 0 0 4px;margin-left:0;}
.h3cu-seg button:last-child{border-radius:0 4px 4px 0;}
.h3cu-tabs .h3cu-seg button{padding:3px 8px;}
.h3cu-switch{min-width:52px;flex:none;}
.h3cu-row>.h3cu-switch{margin-left:auto;}
.h3cu-hide{display:none!important;}
.h3cu-off{opacity:.42;}
.h3cu-off button,.h3cu-off select,.h3cu-off input,.h3cu-off .h3cu-drag{pointer-events:none;}
.h3cu-adv{opacity:.8;cursor:pointer;user-select:none;font-size:11px;}
.h3cu-err{color:#e0a08f;opacity:1;}
.h3cu-warn{color:#e3c27a;opacity:1;}
.h3cu-offer{display:flex;gap:8px;align-items:center;border:1px solid #6b5a33;background:#2b2618;border-radius:4px;padding:6px 8px;font-size:11px;color:#e3c27a;}
.h3cu-offer span{flex:1;}
.h3cu-offer button{white-space:nowrap;}
.h3cu-screen{position:relative;width:100%;aspect-ratio:1/1;background:#000;border-radius:4px;overflow:hidden;flex:none;}
.h3cu-screen video{position:absolute;inset:0;width:100%;height:100%;object-fit:contain;background:#000;display:block;border-radius:0;}
.h3cu-transport{display:flex;align-items:center;gap:6px;}
.h3cu-seekbox{position:relative;flex:1;min-width:60px;height:16px;}
.h3cu-seekbox .seek{width:100%;}
.h3cu-marks{position:absolute;left:6px;right:6px;top:0;height:16px;pointer-events:none;}
.h3cu-transport .vol{width:56px;flex:none;}
.h3cu-transport input[type=range]{-webkit-appearance:none;appearance:none;box-sizing:border-box;height:16px;margin:0!important;padding:0!important;border:0!important;background:transparent!important;cursor:pointer;--pct:0%;}
.h3cu-transport input[type=range]::-webkit-slider-runnable-track{height:4px;border-radius:2px;background:linear-gradient(to right,#9cc8ff var(--pct),#555 var(--pct));}
.h3cu-transport input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;appearance:none;width:12px;height:12px;margin-top:-4px;border-radius:50%;border:0;background:#cfe2ff;position:relative;z-index:1;}
.h3cu-transport input[type=range]::-moz-range-track{height:4px;border-radius:2px;background:#555;}
.h3cu-transport input[type=range]::-moz-range-progress{height:4px;border-radius:2px;background:#9cc8ff;}
.h3cu-transport input[type=range]::-moz-range-thumb{width:12px;height:12px;border-radius:50%;border:0;background:#cfe2ff;}
.h3cu-transport input[type=range]:disabled{opacity:.4;cursor:default;}
.h3cu-transport .time{font-size:11px;opacity:.85;white-space:nowrap;font-variant-numeric:tabular-nums;}
.h3cu-transport button{min-width:30px;}
.h3cu-mark{position:absolute;top:2px;width:3px;height:12px;margin-left:-1px;background:#d9a441;border-radius:1px;cursor:pointer;pointer-events:auto;}
.h3cu-mark:hover{background:#f2c46a;}
.h3cu-icons{display:flex;gap:4px;align-items:center;}
.h3cu .h3cu-icons button{min-width:28px;padding:4px 6px;}
.h3cu-icons .h3cu-readout{margin-left:auto;font-size:11px;opacity:.75;white-space:nowrap;font-variant-numeric:tabular-nums;}
.h3cu-drag{cursor:grab;border:1px dashed #666;border-radius:4px;padding:4px 6px;opacity:.85;user-select:none;white-space:nowrap;}
.h3cu-big{position:fixed;inset:0;z-index:10000;background:rgba(0,0,0,.92);display:flex;flex-direction:column;color:#ddd;font:12px/1.3 sans-serif;outline:none;}
.h3cu-big-stage{flex:1;overflow:hidden;display:flex;align-items:center;justify-content:center;cursor:grab;touch-action:none;}
.h3cu-big-stage video{max-width:100%;max-height:100%;width:auto;height:auto;background:#000;transform-origin:center center;}
.h3cu-big-bar{display:flex;gap:10px;align-items:center;padding:6px 10px;}
.h3cu-big-bar button{cursor:pointer;border:1px solid #555;background:#2a2a2a;color:#ddd;border-radius:4px;padding:5px 8px;}
`;

let cssOnce = false;
function injectCss() {
  if (cssOnce) return;
  cssOnce = true;
  const s = document.createElement("style");
  s.textContent = CSS;
  document.head.appendChild(s);
}

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

function swallow(root) {
  // keep clicks and typing inside the panel away from the canvas and
  // ComfyUI's keyboard shortcuts; default behavior is left alone
  for (const type of ["pointerdown", "mousedown", "pointerup", "mouseup",
                      "click", "dblclick", "contextmenu", "keydown",
                      "keyup"]) {
    root.addEventListener(type, (e) => e.stopPropagation());
  }
}

// a row that does not apply right now: greyed, with the reason as its tip
function dim(rowEl, off, why) {
  rowEl.classList.toggle("h3cu-off", !!off);
  if (off && why) rowEl.title = why;
  else rowEl.removeAttribute?.("title");
}

// ---------------------------------------------------------------------
// widgets underneath
// ---------------------------------------------------------------------

function widget(node, name) {
  return node?.widgets?.find((w) => w.name === name);
}

function value(node, name) {
  return widget(node, name)?.value;
}

function setValue(node, name, v) {
  const w = widget(node, name);
  if (!w) return;
  w.value = v;
  w.callback?.call(w, v);
  app.graph?.setDirtyCanvas?.(true, true);
}

function hideWidgets(node) {
  for (const w of node.widgets || []) {
    if (w.name === "h3cu_panel" || w._h3cuHidden) continue;
    w._h3cuHidden = true;
    w.hidden = true;
    w.computeSize = () => [0, -4];
  }
}

function chainFolder(node) {
  const v = value(node, "chain_folder");
  return (v == null || v === "") ? "h3_context" : v;
}

function folders(node) {
  const v = value(node, "output_folder");
  return { chain_folder: chainFolder(node),
           output_folder: typeof v === "string" ? v : "" };
}

function clipIndex(node) {
  return Math.max(1, value(node, "clip_index") | 0);
}

// ---------------------------------------------------------------------
// following Save Latent: one workflow that makes a clip and upscales it
// in the same run. The latent_path input wired from a running Save
// Latent switches the panel to follow it: the chain and clip come from
// what Save Latent writes, and runs are started by the Chain node.
// Bypass or mute Save Latent and the panel runs on its own again.
// ---------------------------------------------------------------------

// Inside a subgraph, a link from the subgraph's own input edge starts at
// this node id, and the subgraph's output edge is a node with this id.
const SUBGRAPH_INPUT_ID = -10;

function graphOf(node) {
  return node?.graph || app.graph;
}

function linkOf(graph, id) {
  const links = graph?.links;
  if (id == null || !links) return null;
  return typeof links.get === "function" ? links.get(id) : links[id];
}

function nodeIn(graph, id) {
  return graph?.getNodeById?.(id)
    ?? graphNodes(graph).find((n) => n.id === id) ?? null;
}

function running(node) {
  return (node?.mode ?? ALWAYS) === ALWAYS;
}

function holderOf(graph) {
  // the subgraph node that holds this graph; one, or the trail is unclear
  const holders = allNodes().filter((n) => n.subgraph === graph);
  return holders.length === 1 ? holders[0] : null;
}

function upstream(node, name) {
  // the running node feeding this input, through reroutes and across
  // subgraph edges in either direction
  let graph = graphOf(node);
  let input = node.inputs?.find((i) => i.name === name);
  for (let hop = 0; hop < 16; hop++) {
    if (input?.link == null) return null;
    const link = linkOf(graph, input.link);
    if (!link) return null;
    if (link.origin_id === SUBGRAPH_INPUT_ID) {
      // fed from the subgraph's input edge: carry on outside it
      const holder = holderOf(graph);
      if (!holder || !running(holder)) return null;
      graph = graphOf(holder);
      input = holder.inputs?.[link.origin_slot];
      continue;
    }
    const from = nodeIn(graph, link.origin_id);
    if (!from || !running(from)) return null;
    if (from.subgraph) {
      // fed from a subgraph node's output: carry on inside it
      const edge = from.subgraph.outputs?.[link.origin_slot];
      const inner = edge?.linkIds?.[0];
      if (inner == null) return null;
      graph = from.subgraph;
      input = { link: inner };
      continue;
    }
    if (from.comfyClass !== "Reroute" && from.type !== "Reroute") return from;
    input = from.inputs?.[0];
  }
  return null;
}

function following(node) {
  // switched off on the node: the wire stays, the panel runs on its own
  if (value(node, "follow_save_latent") === false) return null;
  const from = upstream(node, "latent_path");
  if (!from) return null;
  if (from.comfyClass !== SAVE_NODE) return { from };
  const prefix = String(value(from, "filename_prefix") ?? "");
  const cut = Math.max(prefix.lastIndexOf("/"), prefix.lastIndexOf("\\"));
  return { from, folder: cut > 0 ? prefix.slice(0, cut) : null,
           clip: value(from, "clip_index") | 0 };
}

function applyFollow(node) {
  // mirror what Save Latent will write, so the strip and status show it
  const f = following(node);
  if (!f) return null;
  if (f.folder && value(node, "chain_folder") !== f.folder) {
    setValue(node, "chain_folder", f.folder);
  }
  if (f.clip >= 1 && value(node, "clip_index") !== f.clip) {
    setValue(node, "clip_index", f.clip);
  }
  return f;
}

function setClip(node, index) {
  setValue(node, "clip_index", Math.max(1, Math.min(9999, index | 0)));
  paint(node);
}

// The Geiru drop in use, in frames: what the chain records when it records
// one (Save Latent's geiru_drop), otherwise the panel's setting.
function geiruDrop(node) {
  // separate clips are never joined, so they have no drop
  if (separate(node)) return 0;
  const recorded = node._h3cu?.status?.geiru_drop;
  if (recorded != null) return Number(recorded) || 0;
  const v = value(node, "geiru_drop_last");
  return typeof v === "string" && v !== "off" ? (Number(v) || 0) : 0;
}

// The Video settings each clip's video is checked against: codec, CRF,
// speed, audio rate and sound, plus the Geiru drop, which moves the keyframe the movie cuts
// a clip at. A run records the drop with every clip it makes with it, so
// a check without it took every such clip for one made with other settings.
function mp4Key(node) {
  const key = {};
  for (const f of ["codec", "encoder_speed", "audio_kbps", "sound"]) {
    const v = value(node, f);
    if (typeof v !== "string") return null;
    key[f] = v;
  }
  const crf = value(node, "crf");
  if (!Number.isFinite(crf)) return null;
  key.crf = crf;
  key.gpu_encode = !!value(node, "gpu_encode");
  const drop = geiruDrop(node);
  if (drop) key.geiru_drop_last = String(drop);
  // 48 fps videos record the rate and the model that made the in-between
  // frames; 24 fps ones record nothing, as before there was a choice
  if (at48(node)) {
    key.frame_rate = "48";
    key.smooth_model = String(value(node, "smooth_model") ?? "");
  }
  // recorded as "0.35", nothing when off
  const sharpen = sharpenAmount(node);
  if (sharpen) key.sharpen = sharpen;
  return key;
}

// The sharpen amount the way a video records it: "0.35", "" for off.
function sharpenAmount(node) {
  const v = Number(value(node, "sharpen"));
  return v > 0 ? Math.min(1, v).toFixed(2) : "";
}

function separate(node) {
  return value(node, "joins") === "separate";
}

function sameSize(node) {
  return value(node, "scale") === "1x";
}

function at48(node) {
  return value(node, "frame_rate") === "48";
}

function videoOn(node) {
  return value(node, "make_video") !== false;
}

function proRes(node) {
  return value(node, "codec") === "ProRes";
}

function thumbURL(node, index) {
  // frame 0: the latent preview at once, the sharp one after a run; the
  // version changes with either, so the browser asks again
  const version = node._h3cu.status?.thumbs?.[String(index)];
  if (!version) return null;
  const f = folders(node);
  const q = "/h3_motion_context/upscale_thumb"
    + `?chain_folder=${encodeURIComponent(f.chain_folder)}`
    + `&output_folder=${encodeURIComponent(f.output_folder)}`
    + `&clip=${index}&v=${encodeURIComponent(version)}`;
  return api.apiURL ? api.apiURL(q) : q;
}

function previewBody(node) {
  return { clip: clipIndex(node), scale: value(node, "scale"),
           custom_scale: value(node, "custom_scale"),
           refine: value(node, "refine") !== false,
           token_budget: value(node, "token_budget"),
           tile_overlap: value(node, "tile_overlap"),
           min_tile_size: value(node, "min_tile_size") };
}

function graphNodes(graph) {
  return graph?._nodes || graph?.nodes || [];
}

// Every graph in the workflow: the main canvas and each subgraph, found
// through the subgraph nodes that hold them. ComfyUI flattens subgraphs
// when it queues, so a node in any of them runs the same.
function allGraphs() {
  const root = app.rootGraph || app.graph;
  const seen = new Set();
  const out = [];
  const visit = (g) => {
    if (!g || seen.has(g)) return;
    seen.add(g);
    out.push(g);
    for (const n of graphNodes(g)) if (n?.subgraph) visit(n.subgraph);
    const subs = g.subgraphs;
    if (subs) for (const sg of (subs.values ? subs.values() : Object.values(subs))) visit(sg);
  };
  visit(root);
  return out;
}

function allNodes() {
  return allGraphs().flatMap((g) => graphNodes(g));
}

function panelNodes() {
  return allNodes().filter((n) => n.comfyClass === NODE && n._h3cu);
}

async function post(path, body) {
  try {
    const r = await api.fetchApi(path, { timeoutMs: null,
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) return { error: j.error || `HTTP ${r.status}` };
    return j;
  } catch (e) {
    return { error: String(e) };
  }
}

function isThisNode(node, id) {
  // Local node numbers can repeat across subgraphs. Match the whole
  // execution path, and refuse an ambiguous shared subgraph.
  const path = [node.id];
  let graph = graphOf(node);
  const root = app.rootGraph || app.graph;
  const seen = new Set();
  while (graph && graph !== root) {
    if (seen.has(graph)) return false;
    seen.add(graph);
    const holder = holderOf(graph);
    if (!holder) return false;
    path.unshift(holder.id);
    graph = graphOf(holder);
  }
  return String(id ?? "") === path.join(":");
}

// ---------------------------------------------------------------------
// text
// ---------------------------------------------------------------------

function fmtBytes(n) {
  if (!n) return "";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v >= 10 || i === 0 ? Math.round(v) : v.toFixed(1)} ${units[i]}`;
}

function describe(was, now) {
  if (!was) return "made before this was tracked";
  let text = `was ${was.codec} ${was.encode ?? was.quality ?? ""}`.trimEnd();
  if (now && was.sound !== now.sound) text += `, ${was.sound}`;
  const wasDrop = Number(was.geiru_drop_last) || 0;
  const nowDrop = Number(now?.geiru_drop_last) || 0;
  if (now && wasDrop !== nowDrop) {
    text += wasDrop ? `, Geiru drop ${wasDrop}` : ", Geiru drop off";
  }
  const wasRate = was.frame_rate === "48" ? 48 : 24;
  const nowRate = now?.frame_rate === "48" ? 48 : 24;
  if (now && wasRate !== nowRate) text += `, ${wasRate} fps`;
  else if (now && wasRate === 48 && was.smooth_model !== now.smooth_model) {
    text += `, smoothed with ${was.smooth_model}`;
  }
  if (now && (was.sharpen || "") !== (now.sharpen || "")) {
    text += was.sharpen ? `, sharpen ${was.sharpen}` : ", not sharpened";
  }
  return text;
}

function nextUnfinished(status, after) {
  const done = new Set(status.done || []);
  for (let i = after + 1; i <= (status.clips | 0); i++) {
    if (!done.has(i)) return i;
  }
  return null;
}

function unfinished(status) {
  const done = new Set(status?.done || []);
  const out = [];
  for (let i = 1; i <= (status?.clips | 0); i++) if (!done.has(i)) out.push(i);
  return out;
}

function stateOf(status, index) {
  // Status returns one row per clip in order. Avoid rescanning the chain
  // for every tile on every progress event.
  const states = status?.states;
  const row = states?.[index - 1];
  return row?.clip === index ? row : states?.find((s) => s.clip === index) || null;
}

function clipLine(node, index) {
  const st = node._h3cu.status;
  if (!st || st.error || !st.clips) return "";
  if (index > st.clips) {
    return `Clip ${index}: not in the chain (clips 1 to ${st.clips}).`;
  }
  const s = stateOf(st, index);
  let line;
  if (!s || s.state === "new") {
    line = `Clip ${index}: not started.`;
  } else if (s.state === "done") {
    line = st.video === false ? `Clip ${index}: done (latent only).`
                              : `Clip ${index}: done.`;
  } else if (s.state === "encode" && s.why === "decode") {
    line = `Clip ${index}: done, video needs decoding again so its first frames match clip ${index - 1}. Nothing is upscaled again.`;
  } else if (s.state === "encode") {
    line = `Clip ${index}: done, video needs re-encoding (${describe(s.was, mp4Key(node))}).`;
  } else if (s.state === "partial") {
    line = `Clip ${index}: stopped partway. Upscaling it picks it up.`;
  } else if (s.why === "lowres") {
    line = `Clip ${index}: out of date, its source clip was remade.`;
  } else if (s.why === "upscaler" || s.why === "loras") {
    line = `Clip ${index}: out of date, ${s.why === "upscaler" ? "the upscale model" : "a recorded LoRA"} changed or is missing.`;
  } else if (s.why === "joins") {
    line = separate(node)
      ? `Clip ${index}: out of date, it was upscaled joined to clip ${index - 1}. Upscale it again on its own.`
      : `Clip ${index}: out of date, it was upscaled as a separate clip. Upscale it again joined to clip ${index - 1}.`;
  } else if (s.why === "unpinned") {
    line = `Clip ${index}: out of date, refined with an older join method. Upscale it again for a clean join.`;
  } else if (s.why === "unblended") {
    line = `Clip ${index}: out of date, it was upscaled before clip ${index - 1}.`;
  } else {
    line = `Clip ${index}: out of date, clip ${index - 1} was redone.`;
  }
  // a clip that only needs re-encoding has a current upscale, so the
  // clip after it can be faded into it as it is
  const ready = (x) => x && (x.state === "done" || x.state === "encode");
  const before = index > 1 && !separate(node) ? stateOf(st, index - 1)
                                              : null;
  if (before && !ready(before) && !ready(s)) {
    line += ` Clip ${index - 1} is not done, so this clip will need`
      + ` redoing after it.`;
  }
  // refined with another pack's upscale protection
  if (s && s.protected && (s.state === "done" || s.state === "encode")) {
    line += " Refined with upscale protection.";
  }
  return line;
}

// the few words the status line uses for a clip's state
function shortState(status, index) {
  if (!status || index > (status.clips | 0)) return "not in the chain";
  const s = stateOf(status, index);
  if (!s || s.state === "new") return "not started";
  if (s.state === "done") return "done";
  if (s.state === "encode") return "video needs remaking";
  if (s.state === "partial") return "stopped partway";
  return "out of date";
}

function chainLine(node) {
  const st = node._h3cu.status;
  if (!st) return "";
  if (st.error) return st.error;
  if (!st.clips) return `No clips in ${chainFolder(node)}.`;
  const kind = st.kind === "upscale" ? ", upscaling an upscale" : "";
  const pin = st.pin ? `, pin ${st.pin} (recorded)` : "";
  return `${chainFolder(node)} → ${st.output}${kind}${pin}`;
}

function summaryLine(node) {
  const st = node._h3cu.status;
  if (!st || st.error || !st.clips) return "";
  const done = (st.done || []).length;
  const count = `${st.clips} clip${st.clips === 1 ? "" : "s"} in the chain, `
    + `${done} done.`;
  if (st.video === false) return `${count} Latents only, no video.`;
  let movie = "not made yet";
  if (st.movie_state === "current") movie = "up to date";
  else if (st.movie_state === "stale") {
    movie = st.movie_was
      ? `out of date (${describe(st.movie_was, mp4Key(node))})`
      : "out of date, clips changed since";
  }
  return `${count} Movie: ${movie}.`;
}

// the movie action: {text, title, ready}
function movieButton(node) {
  const st = node._h3cu.status;
  if (!st || st.error || !st.clips) {
    return { text: "Create movie", ready: false,
             title: "Join every clip into one movie, once they are all upscaled." };
  }
  const why = (st.movie_reasons || []).join("; ");
  if (st.movie_state === "current") {
    return { text: "Movie up to date", ready: false,
             title: "The movie matches every clip and the Video settings. "
               + "Redo a clip or change a Video setting to make it again." };
  }
  const text = st.movie_state === "stale" ? "Rebuild movie" : "Create movie";
  if (!st.movie_ready) {
    return { text, ready: false, title: `Not yet: ${why}.` };
  }
  const how = st.movie_copy_problem
    ? ` Slow this time: ${st.movie_copy_problem}, so the clips are decoded `
      + "again for it."
    : " Quick: the clip videos are copied into it, nothing is decoded.";
  const cuts = separate(node)
    ? " Separate clips: each one whole, end to end, with hard cuts." : "";
  return { text, ready: true,
           title: "Join every clip into one movie, with the Video settings. "
             + "Nothing is upscaled." + cuts + how };
}

// What the main button does next: {kind, text, title, enabled}.
// kind is stop, chain (upscale the clips that need it), movie or none.
function mainAction(node) {
  const ui = node._h3cu;
  if (ui.run) {
    return { kind: "stop", enabled: !ui.run.stopping,
             text: ui.run.stopping ? "Stopping…" : ui.run.mode === "movie" ? "Stop making the movie" : "Stop",
             title: "Interrupt the current run. Finished work is kept." };
  }
  const st = ui.status;
  if (!st || st.error || !(st.clips | 0)) {
    return { kind: "none", enabled: false, text: "Upscale",
             title: st?.error || `No clips in ${chainFolder(node)} yet.` };
  }
  if (st.pin_error) {
    return { kind: "none", enabled: false, text: "Can't upscale",
             title: st.pin_error };
  }
  const todo = unfinished(st);
  const follow = following(node);
  if (todo.length && !follow) {
    const run = todo[todo.length - 1] - todo[0] + 1 === todo.length;
    const text = todo.length === 1 ? `Upscale clip ${todo[0]}`
      : run ? `Upscale clips ${todo[0]} to ${todo[todo.length - 1]}`
      : `Upscale ${todo.length} clips`;
    return { kind: "chain", enabled: true, text, title: CHAIN_TIP };
  }
  if (st.video === false) {
    return { kind: "none", enabled: false,
             text: todo.length ? "Following Save Latent" : "All clips upscaled",
             title: "Video is off: this pass makes latents only, so there is "
               + "no movie to make." };
  }
  const mb = movieButton(node);
  if (follow && !mb.ready) {
    return { kind: "none", enabled: false, text: "Following Save Latent",
             title: "The Motion Context Chain buttons decide which clip is "
               + "upscaled. " + mb.title };
  }
  return { kind: "movie", enabled: mb.ready, text: mb.text, title: mb.title };
}

// the status line: {text, title, cls}
function statusLine(node) {
  const ui = node._h3cu;
  const st = ui.status;
  const index = shownClip(node) ?? clipIndex(node);
  const detail = [clipLine(node, index), chainLine(node), summaryLine(node)]
    .filter(Boolean).join("\n");
  if (!st) return { text: "Looking at the chain…", title: "", cls: "" };
  if (st.error) return { text: st.error, title: st.error, cls: "h3cu-err" };
  if (st.pin_error) {
    return { text: `Can't upscale: ${st.pin_error}`, title: detail,
             cls: "h3cu-err" };
  }
  // a run is going, started here or, following Save Latent, by the Chain
  // node: say what it is doing, not how the half-made clip looks on disk
  if (ui.run || ui.runActive) {
    return { text: ui.stage || "Working", title: detail, cls: "" };
  }
  if (ui.stage && Date.now() - (ui.stageAt || 0) < MESSAGE_MS) {
    return { text: ui.stage, title: detail, cls: "" };
  }
  if (!(st.clips | 0)) {
    return { text: `No clips in ${chainFolder(node)}.`, title: detail, cls: "" };
  }
  const done = (st.done || []).length;
  let movie = "movie not made";
  if (st.video === false) movie = "latents only";
  else if (st.movie_state === "current") movie = "movie up to date";
  else if (st.movie_state === "stale") movie = "movie out of date";
  return { text: `Clip ${index}: ${shortState(st, index)} · ${done} of `
             + `${st.clips} done · ${movie}`,
           title: detail, cls: "" };
}

function sizeLine(node) {
  const p = node._h3cu.status?.preview;
  if (!p) return "";
  return `${p.from[0]}x${p.from[1]} → ${p.to[0]}x${p.to[1]}`;
}

function scaleLabel(node) {
  const s = value(node, "scale");
  if (s !== "Custom") return s || "";
  const c = Number(value(node, "custom_scale"));
  return Number.isFinite(c) ? `${Math.round(c * 100) / 100}x` : "Custom";
}

function tilingLine(node) {
  const p = node._h3cu.status?.preview;
  if (!p) return { text: "", bad: false };
  if (p.error) return { text: p.error, bad: true };
  if (!p.grid) return { text: "", bad: false };
  const budget = value(node, "token_budget") | 0;
  let text = `${p.grid[0]}x${p.grid[1]} tiles of ${p.tile[0]}x${p.tile[1]}, `
    + `${p.tokens.toLocaleString()} tokens per step`;
  if (budget > p.ceiling) {
    return { text: `${text}. token_budget is above the `
      + `${p.ceiling.toLocaleString()} crash ceiling.`, bad: true };
  }
  return { text: `${text} (ceiling ${p.ceiling.toLocaleString()}).`,
           bad: false };
}

// ---------------------------------------------------------------------
// card summaries: what a card holds, in one line, for its header
// ---------------------------------------------------------------------

// What the selected clip carries for the refine, in one line: its own
// conditioning, and its LoRAs.
function recordLine(node) {
  const r = node._h3cu.status?.record;
  if (!r) return "";
  const cond = r.conditioning
    ? "carries its conditioning"
    : "carries no conditioning, so the wired one is used";
  let loras;
  if (r.problem) loras = `its LoRAs could not be recorded (${r.problem})`;
  else if (r.loras == null) loras = "no LoRA record, so the wired model is used";
  else if (!r.loras) loras = "made without LoRAs";
  else loras = `LoRAs: ${r.loras}`;
  if (value(node, "lora_source") === "from the wire" && r.loras != null) {
    loras += ", but LoRAs are set to come from the wire";
  }
  return `Clip ${r.clip} ${cond}; ${loras}.${protectionText(r)}`;
}

// The selected clip's saved upscale protection settings, from another
// pack's node, as a short sentence (empty when it saved none). The node in
// the upscale workflow decides what is done with them.
function protectionText(r) {
  const p = r.protection;
  if (!p) return "";
  if (p.problem) {
    return ` Its saved upscale protection settings cannot be read: ${p.problem}.`;
  }
  return ` Saved upscale protection settings (${p.by}), used when that node`
    + ` is in this workflow.`;
}

function chainSummary(node) {
  const st = node._h3cu.status;
  const out = st?.output || value(node, "output_folder") || "default folder";
  const pin = separate(node) ? " · separate clips"
    : st?.pin ? ` · pin ${st.pin}` : "";
  const follow = !upstream(node, "latent_path") ? ""
    : value(node, "follow_save_latent") === false ? " · not following"
    : " · following";
  return `→ ${out}${pin}${follow}`;
}

function upscaleSummary(node) {
  const p = node._h3cu.status?.preview;
  const size = p ? ` · ${p.to[0]}x${p.to[1]}` : "";
  const drop = geiruDrop(node);
  if (separate(node)) return `${scaleLabel(node)}${size}`;
  return `${scaleLabel(node)}${size} · Geiru ${drop ? drop : "off"}`;
}

function stepWord(n) {
  return `${n} step${n === 1 ? "" : "s"}`;
}

function refineSummary(node) {
  if (value(node, "refine") === false) return "off";
  const parts = [String(value(node, "sampler_name") ?? ""),
                 `${Math.round(value(node, "start_noise"))}%`,
                 stepWord(value(node, "upscale_steps") | 0)];
  const p = node._h3cu.status?.preview;
  if (p?.error) parts.push("won't fit");
  else if (p?.grid) {
    parts.push(p.grid[0] * p.grid[1] === 1 ? "one tile"
      : `${p.grid[0]}x${p.grid[1]} tiles`);
  }
  return parts.filter(Boolean).join(" · ");
}

function videoSummary(node) {
  if (!videoOn(node)) return "off, latents only";
  const codec = value(node, "codec");
  const enc = proRes(node) ? ""
    : ` · CRF ${value(node, "crf")} · ${value(node, "encoder_speed")} · ` +
      `${value(node, "audio_kbps")}k`;
  const rate = at48(node) ? " · 48 fps" : "";
  const amount = sharpenAmount(node);
  const sharp = amount ? ` · sharpen ${amount}` : "";
  return `${codec}${enc}${rate}${sharp} · ${value(node, "sound")}`;
}

// ---------------------------------------------------------------------
// controls bound to widgets
// ---------------------------------------------------------------------

// hover tips: the node's own tooltips, read from its definition, so the
// text lives in one place (upscale_pass.py) for the panel and the inputs
const TIPS = {};

function readTips(nodeData) {
  for (const group of ["required", "optional"]) {
    for (const [name, spec] of Object.entries(nodeData?.input?.[group] || {})) {
      const tip = Array.isArray(spec) ? spec[1]?.tooltip : null;
      if (tip) TIPS[name] = tip;
    }
  }
}

function tip(e, name) {
  if (TIPS[name]) e.title = TIPS[name];
  return e;
}

function segmented(node, name, labels) {
  const box = tip(el("div", "h3cu-seg"), name);
  const w = widget(node, name);
  const values = w?.options?.values || Object.keys(labels || {});
  const buttons = values.map((v) => {
    const b = el("button", null, labels?.[v] ?? String(v));
    b.onclick = () => { setValue(node, name, v); changed(node); };
    box.append(b);
    return [v, b];
  });
  node._h3cu.paints.push(() => {
    const now = value(node, name);
    for (const [v, b] of buttons) b.classList.toggle("on", v === now);
  });
  return box;
}

function toggle(node, name, labels = ["on", "off"]) {
  const b = tip(el("button", "h3cu-switch"), name);
  b.onclick = (e) => {
    e.stopPropagation();
    setValue(node, name, !value(node, name));
    changed(node);
  };
  node._h3cu.paints.push(() => {
    const on = !!value(node, name);
    b.classList.toggle("on", on);
    b.textContent = on ? labels[0] : labels[1];
  });
  return b;
}

function dropdown(node, name) {
  const s = tip(el("select"), name);
  const fill = () => {
    const values = widget(node, name)?.options?.values || [];
    s.replaceChildren(...values.map((v) => {
      const o = el("option", null, String(v));
      o.value = v;
      return o;
    }));
  };
  fill();
  s.onchange = () => { setValue(node, name, s.value); changed(node); };
  node._h3cu.paints.push(() => {
    if (document.activeElement !== s) s.value = value(node, name);
  });
  return s;
}

function numberBox(node, name) {
  const input = tip(el("input"), name);
  input.type = "number";
  const o = widget(node, name)?.options || {};
  if (o.min != null) input.min = o.min;
  if (o.max != null) input.max = o.max;
  input.step = NUMBER_STEP[name] ?? 1;
  input.onchange = () => {
    let v = Number(input.value);
    if (!Number.isFinite(v)) v = value(node, name);
    if (o.min != null) v = Math.max(o.min, v);
    if (o.max != null) v = Math.min(o.max, v);
    setValue(node, name, v);
    changed(node);
  };
  node._h3cu.paints.push(() => {
    if (document.activeElement !== input) input.value = value(node, name);
  });
  return input;
}

function textBox(node, name, placeholder) {
  const input = tip(el("input"), name);
  input.type = "text";
  input.placeholder = placeholder;
  const commit = () => {
    if (input.value !== value(node, name)) {
      setValue(node, name, input.value.trim());
      changed(node);
    }
  };
  input.onchange = commit;
  input.onkeydown = (e) => { if (e.key === "Enter") input.blur(); };
  node._h3cu.paints.push(() => {
    if (document.activeElement !== input) input.value = value(node, name) ?? "";
  });
  return input;
}

function row(label, ...controls) {
  // the label shows the same tip as its control
  const r = el("div", "h3cu-row");
  const l = el("label", null, label);
  if (controls[0]?.title) l.title = controls[0].title;
  r.append(l, ...controls);
  return r;
}

// A settings card. Its header shows the title, a one line summary of what
// it holds, and its own on/off switch if it has one. Cards start folded;
// a switched off card stays readable but greyed.
function section(node, key, title, switchName, summary) {
  const sec = el("div", "h3cu-sec");
  const head = el("div", "h3cu-head");
  const caret = el("span", "c");
  const sum = el("span", "s");
  head.append(caret, el("span", "t", title), sum);
  const body = el("div", "h3cu-body");
  if (switchName) head.append(toggle(node, switchName));
  sec.append(head, body);
  head.onclick = () => {
    const folded = node.properties.h3cu_folded ||= {};
    folded[key] = !isFolded(node, key);
    paint(node);
    fit(node);
  };
  node._h3cu.paints.push(() => {
    const shut = isFolded(node, key);
    const off = switchName ? value(node, switchName) === false : false;
    body.classList.toggle("hide", shut);
    body.classList.toggle("h3cu-off", off);
    caret.textContent = shut ? "▸" : "▾";
    const text = summary ? summary(node) : "";
    sum.textContent = text;
    sum.title = text;
  });
  return { sec, body };
}

function isFolded(node, key) {
  // folded unless opened; older workflows saved true for folded
  return node.properties?.h3cu_folded?.[key] !== false;
}

function advanced(node, body, ...rows) {
  const flip = el("div", "h3cu-adv");
  const box = el("div", "h3cu-body");
  box.style.padding = "0";
  box.append(...rows);
  flip.onclick = () => {
    const folded = node.properties.h3cu_folded ||= {};
    folded.advanced = folded.advanced === false;
    paint(node);
    fit(node);
  };
  node._h3cu.paints.push(() => {
    const shut = node.properties?.h3cu_folded?.advanced !== false;
    box.classList.toggle("hide", shut);
    flip.textContent = shut ? "▸ Advanced" : "▾ Advanced";
  });
  body.append(flip, box);
}

// ---------------------------------------------------------------------
// painting and sizing
// ---------------------------------------------------------------------

function makeTile(node, i, url) {
  const tile = el("button", "h3cu-tile");
  if (url) {
    const img = el("img");
    const label = el("span", "n", String(i));
    img.onerror = () => { img.remove?.(); label.className = "n solo"; };
    img.src = url;
    img.alt = `Clip ${i}`;
    tile.append(img, label);
  } else {
    tile.append(el("span", "n solo", String(i)));
  }
  tile.onclick = () => {
    if (following(node) || node._h3cu.run) {
      // following Save Latent, or a run under way, decides the clip being
      // upscaled, so a tile only picks what the player shows
      node._h3cu.viewClip = i;
      node._h3cu.playSrc = "clip";
      node._h3cu.asked = true;
      paint(node);
      return;
    }
    if (node._h3cu.clearing) return;
    setClip(node, i);
    changed(node);
  };
  return tile;
}

function paintStrip(node) {
  // tiles are kept between paints and only remade when their picture
  // changes, so a repaint during a run does not reload every image
  const ui = node._h3cu;
  const st = ui.status;
  const n = st && !st.error ? (st.clips | 0) : 0;
  const selected = shownClip(node);
  const tiles = ui.tiles ||= new Map();
  const key = [];
  const parts = [];
  for (let i = 1; i <= n; i++) {
    const s = stateOf(st, i);
    if (i > 1) {
      let joinClass = "h3cu-join";
      if (!s || s.state === "new" || s.state === "partial") {
        joinClass += " none";
      } else if (s.state === "stale" && !["lowres", "upscaler", "loras"].includes(s.why)) {
        joinClass += " bad";
      }
      let join = ui.joins?.get(i);
      if (!join) (ui.joins ||= new Map()).set(i, join = el("span"));
      join.className = joinClass;
      parts.push(join);
      key.push(joinClass);
    }
    const url = thumbURL(node, i);
    let entry = tiles.get(i);
    if (!entry || entry.url !== url) {
      entry = { url, tile: makeTile(node, i, url) };
      tiles.set(i, entry);
    }
    const tile = entry.tile;
    tile.className = `h3cu-tile s-${s?.state || "new"}`
      + (i === selected ? " sel" : "");
    tile.title = clipLine(node, i);
    parts.push(tile);
    key.push(i, url);
  }
  for (const i of [...tiles.keys()]) if (i > n) tiles.delete(i);
  if (ui.joins) for (const i of ui.joins.keys()) if (i > n) ui.joins.delete(i);
  const order = key.join("|");
  if (order !== ui.stripKey) {
    ui.stripKey = order;
    ui.strip.replaceChildren(...parts);
  }
}

// ---------------------------------------------------------------------
// player: the joined movie or the selected clip's video, with a marker at
// every join of the movie
// ---------------------------------------------------------------------

const JOIN_LEAD_S = 1.0;   // a join is played from this far before it

function playing(node) {
  // what the player shows: {url, joins} or null
  const ui = node._h3cu;
  const videos = ui.status?.videos;
  if (!videos || ui.status?.error) return null;
  const clip = playClip(node);
  if (ui.playSrc === "clip" && clip == null) return null;
  const which = ui.playSrc === "clip" ? String(clip) : "movie";
  const pick = which === "movie" ? videos.movie : videos.clips?.[which];
  if (!pick) return null;
  const q = `/view?filename=${encodeURIComponent(pick.filename)}`
    + `&subfolder=${encodeURIComponent(pick.subfolder)}`
    + `&type=output&v=${encodeURIComponent(pick.v)}`;
  return { url: api.apiURL ? api.apiURL(q) : q, which,
           codec: pick.codec || null, encoder: pick.encoder || null,
           size: pick.size || null, fps: pick.fps || null,
           joins: which === "movie" ? (pick.joins || null) : null };
}

// The clip the player shows. Normally the selected one. While following
// Save Latent, the selected clip is the one being made, which has no video
// yet, so the player shows the tile you clicked, or the clip the last run
// finished, or else the newest clip that has a video.
// null when the chain has no clips the player could show.
function playClip(node) {
  const ui = node._h3cu;
  const st = ui.status;
  const count = st && !st.error ? (st.clips | 0) : 0;
  if (!following(node)) {
    // during a run a tile picks what the player shows
    if (ui.run && ui.viewClip && ui.viewClip <= count) return ui.viewClip;
    const index = clipIndex(node);
    return count && index <= count ? index : null;
  }
  // a clip that has left the chain (folders cleared, clips redone) is
  // forgotten
  if (ui.viewClip && ui.viewClip > count) ui.viewClip = null;
  if (ui.viewClip) return ui.viewClip;
  const made = Object.keys(st?.videos?.clips || {}).map(Number)
    .filter((k) => k <= clipIndex(node));
  return made.length ? Math.max(...made) : null;
}

// the clip the strip outlines and the status line describes
function shownClip(node) {
  return following(node) ? playClip(node) : clipIndex(node);
}

function clipList(list) {
  if (list.length === 1) return `clip ${list[0]}`;
  return `clips ${list.slice(0, -1).join(", ")} and ${list[list.length - 1]}`;
}

// what the player says over a movie that no longer matches the clips
function staleLine(node) {
  const st = node._h3cu.status;
  if (node._h3cu.playSrc !== "movie" || st?.movie_state !== "stale") return "";
  const parts = [];
  const changed = st.movie_changed || [];
  if (changed.length) {
    parts.push(`${clipList(changed)} ${changed.length === 1 ? "has" : "have"}`
               + " changed since it was made");
  }
  if (st.movie_was) parts.push(`it was ${describe(st.movie_was, mp4Key(node)).replace(/^was /, "")}`);
  const why = parts.length ? `: ${parts.join(", and ")}` : "";
  const next = st.movie_ready ? " Click Rebuild movie."
    : " Bring the clips up to date, then click Rebuild movie.";
  return `This movie is out of date${why}.${next}`;
}

// A browser copy for a file the browser cannot show (H.265 on most
// systems, ProRes), made on the server once per version of the file.
async function startPreview(node) {
  const ui = node._h3cu;
  const now = playing(node);
  if (!now || ui.proxy?.for === now.url) return;
  const job = ui.proxy = { for: now.url, url: null, error: null,
                           at: timeNow(ui) };
  ui.noPicture = false;
  paint(node);
  const gpu = (ui.status?.gpu || []).includes("h264_nvenc")
    && value(node, "gpu_encode") !== false;
  const r = await post("/h3_motion_context/upscale_preview",
                       { ...folders(node), which: now.which, gpu });
  if (ui.proxy !== job) return;
  if (r.error) {
    job.error = r.error;
  } else {
    const q = `/view?filename=${encodeURIComponent(r.filename)}`
      + `&subfolder=${encodeURIComponent(r.subfolder)}&type=${r.type || "temp"}`;
    job.url = api.apiURL ? api.apiURL(q) : q;
  }
  paint(node);
  fit(node);
}

const SPEEDS = [1, 0.5, 0.25];
const SPEED_LABEL = { 1: "1x", 0.5: "1/2", 0.25: "1/4" };
const ENCODERS = { h264_nvenc: "GPU", hevc_nvenc: "GPU", libx264: "CPU",
                   libx265: "CPU" };

function infoLine(node) {
  const ui = node._h3cu;
  const now = playing(node);
  const w = ui.rest ? ui.rest.w : ui.video.videoWidth;
  const h = ui.rest ? ui.rest.h : ui.video.videoHeight;
  if (!now || !ui.srcNow || !w) return "";
  const parts = [`${w}x${h}`, `${fps(node)} fps`];
  if (now.codec) {
    const how = ENCODERS[now.encoder];
    parts.push(how ? `${now.codec} (${how})` : now.codec);
  }
  if (now.size) parts.push(fmtBytes(now.size));
  if (ui.proxy?.url && ui.proxy.for === now.url) {
    parts.push("playing a browser copy, the file itself is unchanged");
  }
  return parts.join(", ");
}

// ---- resting while ComfyUI is working ----
// A video held open by the page, even paused, slows the render down. So
// while anything is queued or running the player lets go of its file and
// shows a still picture (the video's own poster), and loads the file again
// when the run ends or when it is used.
// ui.rest: {t, d, w, h, play, waking, then}: where the video was, how long
// and big it is, whether it plays on, and what to do once it is back.
const NAP_MS = 10000;     // paused this long during a run, it rests again

const timeNow = (ui) => (ui.rest ? ui.rest.t : ui.video.currentTime) || 0;
const lengthOf = (ui) => {
  const d = ui.rest ? ui.rest.d : ui.video.duration;
  return Number.isFinite(d) ? d : 0;
};

function letGo(ui, rest, picture) {
  ui.rest = rest;
  if (picture) ui.video.poster = picture;
  else ui.video.removeAttribute?.("poster");
  ui.video.pause?.();
  ui.video.removeAttribute?.("src");
  ui.video.load?.();
}

function restPlayer(node) {
  const ui = node._h3cu;
  const v = ui.video;
  clearTimeout(ui.nap);
  if (ui.rest || !ui.srcNow || ui.big || ui.noPicture || ui.removed || !isRunning()) return;
  let picture = null;
  try {
    if (v.videoWidth && v.readyState >= 2) {
      const c = document.createElement("canvas");
      c.width = v.videoWidth; c.height = v.videoHeight;
      c.getContext("2d").drawImage(v, 0, 0);
      picture = c.toDataURL("image/png");
    }
  } catch (e) { /* the server's copy of the frame instead */ }
  letGo(ui, { t: v.currentTime || ui.resumeAt || 0, d: v.duration || 0,
              w: v.videoWidth, h: v.videoHeight,
              play: v.paused === false }, picture || frameURL(node)?.url);
  paint(node);
}

// load the video again where it was, then do what the user asked for
function wakePlayer(node, then = null, play = null) {
  const ui = node._h3cu;
  if (!ui.rest) return;
  clearTimeout(ui.nap);
  ui.rest.then = then;
  if (play !== null) ui.rest.play = play;
  if (ui.rest.waking) return;
  ui.rest.waking = true;
  ui.video.src = ui.srcNow;
}

function napSoon(node) {
  const ui = node._h3cu;
  clearTimeout(ui.nap);
  if (!isRunning() || ui.rest) return;
  ui.nap = setTimeout(() => { if (ui.video.paused) restPlayer(node); }, NAP_MS);
}

watchRuns((running) => {
  for (const node of panelNodes()) {
    if (running) restPlayer(node);
    else wakePlayer(node);
  }
});

function togglePlay(node) {
  const v = node._h3cu.video;
  if (node._h3cu.rest) { wakePlayer(node, null, true); return; }
  if (v.paused === false) v.pause?.();
  else v.play?.();
}

function nearestJoin(node) {
  const joins = playing(node)?.joins || [];
  if (!joins.length) return null;
  const now = frameNow(node);
  return joins.reduce((a, b) => (Math.abs(b - now) < Math.abs(a - now) ? b : a));
}

function playFrom(node, t) {
  const ui = node._h3cu;
  if (ui.rest) { ui.rest.t = t; wakePlayer(node, null, true); return; }
  ui.video.currentTime = t;
  ui.video.play?.();
}

function loopJoin(node) {
  // play one second either side of the nearest join, round and round
  const ui = node._h3cu;
  if (ui.joinLoop) {
    ui.joinLoop = null;
  } else {
    const j = nearestJoin(node);
    if (j == null) return;
    const f = fps(node);
    ui.joinLoop = { join: j, from: Math.max(0, j / f - JOIN_LEAD_S),
                    to: j / f + JOIN_LEAD_S };
    playFrom(node, ui.joinLoop.from);
  }
  paint(node);
}

function onKeys(node, e) {
  const t = e.target?.tagName;
  if (t === "INPUT" || t === "SELECT" || t === "TEXTAREA") return;
  if (e.key === " " || e.code === "Space") {
    togglePlay(node);
  } else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
    const dir = e.key === "ArrowRight" ? 1 : -1;
    if (e.shiftKey) stepJoin(node, dir);
    else seekFrame(node, frameNow(node) + dir);
  } else if (e.key === "Escape" && node._h3cu.big) {
    closeBig(node);
  } else {
    return;
  }
  e.preventDefault?.();
}

function frameURL(node) {
  // the address the dragged frame is fetched from; the filename part is
  // only the name the drop gets
  const now = playing(node);
  if (!now) return null;
  const frame = frameNow(node);
  const name = (now.which === "movie" ? "movie"
    : `clip_${String(now.which).padStart(5, "0")}`) + `_frame_${frame + 1}.png`;
  const f = folders(node);
  const q = "/h3_motion_context/upscale_frame"
    + `?chain_folder=${encodeURIComponent(f.chain_folder)}`
    + `&output_folder=${encodeURIComponent(f.output_folder)}`
    + `&which=${encodeURIComponent(now.which)}&frame=${frame}`
    + `&filename=${encodeURIComponent(name)}`;
  const rel = api.apiURL ? api.apiURL(q) : q;
  const base = typeof location !== "undefined" ? location.href : "http://localhost/";
  return { name, url: new URL(rel, base).href };
}

// full view: the same video element moves into a page-wide view, so it
// keeps playing where it was
function openBig(node) {
  const ui = node._h3cu;
  if (ui.big || !ui.srcNow) return;
  if (ui.rest) { wakePlayer(node, () => openBig(node)); return; }
  const back = el("div", "h3cu-big");
  back.tabIndex = -1;
  const stage = el("div", "h3cu-big-stage");
  const bar = el("div", "h3cu-big-bar");
  const readout = el("span", "h3cu-note");
  const hint = el("span", "h3cu-note",
                  "Space play or pause, arrows step a frame, Shift and "
                  + "arrows jump to a join, scroll to zoom, drag to move, "
                  + "double-click to reset, Esc to close.");
  hint.style.flex = "1";
  const close = el("button", null, "Close");
  close.onclick = () => closeBig(node);
  bar.append(readout, hint, close);
  back.append(stage, bar);
  const view = { z: 1, x: 0, y: 0 };
  const apply = () => {
    ui.video.style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.z})`;
  };
  stage.addEventListener("wheel", (e) => {
    e.preventDefault?.();
    const r = stage.getBoundingClientRect();
    const cx = e.clientX - r.left - r.width / 2;
    const cy = e.clientY - r.top - r.height / 2;
    const z = Math.max(1, Math.min(12, view.z * Math.exp(-e.deltaY * 0.0015)));
    view.x = cx - (cx - view.x) * (z / view.z);
    view.y = cy - (cy - view.y) * (z / view.z);
    view.z = z;
    if (z === 1) { view.x = 0; view.y = 0; }
    apply();
  }, { passive: false });
  let drag = null;
  stage.addEventListener("pointerdown", (e) => {
    drag = { px: e.clientX, py: e.clientY, x: view.x, y: view.y, moved: false };
    stage.setPointerCapture?.(e.pointerId);
  });
  stage.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.px;
    const dy = e.clientY - drag.py;
    if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
    if (drag.moved) { view.x = drag.x + dx; view.y = drag.y + dy; apply(); }
  });
  stage.addEventListener("pointerup", () => {
    // a click without a drag plays or pauses
    if (drag && !drag.moved) togglePlay(node);
    drag = null;
  });
  stage.addEventListener("dblclick", () => {
    view.z = 1; view.x = 0; view.y = 0; apply();
  });
  back.addEventListener("keydown", (e) => onKeys(node, e));
  swallow(back);
  ui.big = { back, readout };
  ui.video.controls = false;
  stage.append(ui.video);
  document.body.appendChild(back);
  back.focus?.();
  paintReadout(node);
}

function closeBig(node) {
  const ui = node._h3cu;
  if (!ui.big) return;
  ui.video.style.transform = "";
  ui.videoBox.append(ui.video);
  ui.big.back.remove?.();
  ui.big = null;
  napSoon(node);
  paint(node);
  fit(node);
}

// the frame rate of what the player shows: 24, or 48 for a smoothed video
function fps(node) {
  return playing(node)?.fps || node._h3cu.status?.videos?.fps || 24;
}

function frameNow(node) {
  return Math.floor(timeNow(node._h3cu) * fps(node) + 1e-6);
}

function seekFrame(node, frame) {
  const v = node._h3cu.video;
  if (node._h3cu.rest) { wakePlayer(node, () => seekFrame(node, frame), false); return; }
  v.pause?.();
  const total = Math.round((v.duration || 0) * fps(node));
  const f = Math.max(0, total ? Math.min(total - 1, frame) : frame);
  // aim at the middle of the frame, so rounding never lands on its edge
  v.currentTime = (f + 0.5) / fps(node);
  paintReadout(node);
}

function playJoin(node, frame) {
  playFrom(node, Math.max(0, frame / fps(node) - JOIN_LEAD_S));
}

function stepJoin(node, dir) {
  const joins = playing(node)?.joins || [];
  const now = frameNow(node);
  const lead = Math.round(JOIN_LEAD_S * fps(node));
  // the join being watched counts as current until it has played past
  const pick = dir > 0
    ? joins.find((j) => j - lead > now + 1)
    : [...joins].reverse().find((j) => j - lead < now - 1);
  if (pick != null) playJoin(node, pick);
}

function paintReadout(node) {
  const ui = node._h3cu;
  const total = Math.round(lengthOf(ui) * fps(node));
  const now = Math.min(total, frameNow(node) + 1);
  ui.readout.textContent = total ? `${now} / ${total}` : "";
  ui.readout.title = total ? `Frame ${now} of ${total}` : "";
  if (ui.big) ui.big.readout.textContent = total ? `Frame ${now} / ${total}` : "";
  paintTransport(node);
}

function clock(s) {
  if (!Number.isFinite(s) || s < 0) s = 0;
  const m = Math.floor(s / 60);
  const r = s - m * 60;
  return `${m}:${r < 10 ? "0" : ""}${r.toFixed(1)}`;
}

// The panel's own play bar. The browser's built-in controls only show
// while the browser sees the mouse moving over the video, and the canvas
// around a node catches much of that, so they kept vanishing. This bar is
// always there.
function paintTransport(node) {
  const ui = node._h3cu;
  const t = ui.transport;
  if (!t) return;
  const v = ui.video;
  const dur = lengthOf(ui);
  const at = timeNow(ui);
  t.play.textContent = v.paused === false ? "❚❚" : "▶";
  t.play.title = v.paused === false ? "Pause (Space)" : "Play (Space)";
  if (!t.seeking) t.seek.value = dur ? String(Math.round(at / dur * 1000)) : "0";
  fillRange(t.seek);
  t.seek.disabled = !dur;
  t.time.textContent = `${clock(at)} / ${clock(dur)}`;
  const quiet = v.muted || v.volume === 0;
  t.mute.textContent = quiet ? "🔇" : "🔊";
  t.mute.title = quiet ? "Sound off. Click for sound." : "Click to mute.";
  t.vol.value = String(v.muted ? 0 : v.volume);
  fillRange(t.vol);
}

// the filled part of a slider's track, drawn from its value, so it runs
// exactly from the start to the handle
function fillRange(input) {
  const min = Number(input.min) || 0;
  const max = Number(input.max) || 1;
  const pct = ((Number(input.value) - min) / (max - min || 1)) * 100;
  input.style.setProperty("--pct", `${Math.max(0, Math.min(100, pct))}%`);
}

// the join markers, drawn on the seek bar itself
function paintMarks(node) {
  const ui = node._h3cu;
  const joins = playing(node)?.joins;
  const dur = lengthOf(ui);
  const key = `${(joins || []).join(",")}@${dur}`;
  if (key === ui.marksKey) return;
  ui.marksKey = key;
  ui.marks.classList.toggle("h3cu-hide", !joins?.length || !dur);
  if (!joins?.length || !dur) {
    ui.marks.replaceChildren();
    return;
  }
  ui.marks.replaceChildren(...joins.map((j, k) => {
    const m = el("span", "h3cu-mark");
    m.style.left = `${Math.min(100, (j / fps(node)) / dur * 100)}%`;
    m.title = `Join ${k + 1}: clip ${k + 1} to clip ${k + 2}, frame ${j + 1}. `
      + "Click to watch it.";
    m.onclick = () => playJoin(node, j);
    return m;
  }));
}

// What each panel's player was showing, kept for the browser session, so a
// panel rebuilt by a ComfyUI tab switch comes back on the same video at
// the same moment. Kept here, not on the node, so playing a video never
// marks the workflow as changed.
const VIEWS = new Map();

function viewKey(node) {
  const f = folders(node);
  return `${node.id}|${f.chain_folder}|${f.output_folder}`;
}

function saveView(node) {
  const ui = node._h3cu;
  if (!ui?.viewRestored || ui.removed || !ui.status || ui.status.error) return;
  const t = timeNow(ui);
  const key = viewKey(node);
  VIEWS.delete(key);
  VIEWS.set(key, {
    playSrc: ui.playSrc, viewClip: ui.viewClip,
    which: playing(node)?.which ?? null,
    t: Number.isFinite(t) ? t : 0,
  });
  if (VIEWS.size > 64) VIEWS.delete(VIEWS.keys().next().value);
}

function restoreView(node) {
  const ui = node._h3cu;
  ui.viewRestored = true;
  const v = VIEWS.get(viewKey(node));
  if (!v) return;
  ui.playSrc = v.playSrc;
  ui.viewClip = v.viewClip;
  ui.restore = v;
}

function showFrame(v) {
  // a paused video only draws a picture once it has decoded a frame, which
  // a video loaded while hidden never does: seeking to where it already is
  // makes it decode and draw that frame
  if (!v || !v.paused || !(v.readyState >= 1)) return;
  const end = Number.isFinite(v.duration) ? v.duration : 0;
  const t = Math.max(v.currentTime || 0, 0.001);
  try { v.currentTime = end ? Math.min(t, Math.max(0, end - 0.001)) : t; }
  catch (e) { /* not seekable yet: the next load draws it */ }
}

function paintPlayer(node) {
  const ui = node._h3cu;
  const now = playing(node);
  const url = now?.url || null;
  if (url !== ui.playUrl) {
    ui.playUrl = url;
    ui.noPicture = false;
    ui.joinLoop = null;
    if (ui.proxy && ui.proxy.for !== url) ui.proxy = null;
  }
  // while a browser copy is being made, nothing plays
  const proxy = ui.proxy && ui.proxy.for === url ? ui.proxy : null;
  const src = proxy ? proxy.url : url;
  if (src !== ui.srcNow) {
    ui.srcNow = src;
    // during a run only what the user asked to see is loaded
    const wait = isRunning() && !ui.asked && !ui.big;
    ui.rest = null;
    if (src) {
      ui.resumeAt = proxy?.url ? proxy.at : 0;
      if (ui.restore) {
        // back from a tab switch: pick up where it was
        if (!proxy && ui.restore.which === now?.which) {
          ui.resumeAt = ui.restore.t;
        }
        ui.restore = null;
      }
      // the clip's thumbnail stands in until the video has a frame
      const thumbClip = now?.which === "movie" ? 1 : Number(now?.which);
      const poster = thumbClip ? thumbURL(node, thumbClip) : null;
      if (poster) ui.video.poster = poster;
      else ui.video.removeAttribute?.("poster");
      if (wait) {
        const rest = ui.rest = { t: ui.resumeAt || 0, d: 0, w: 0, h: 0, play: false };
        letGo(ui, rest, rest.t ? frameURL(node)?.url : poster);
        ui.resumeAt = 0;
      } else {
        ui.video.src = src;
      }
    } else {
      if (ui.big) closeBig(node);
      ui.video.removeAttribute?.("src");
      ui.video.load?.();
    }
  }
  ui.asked = false;
  const showing = !!src && !ui.noPicture;
  // the screen and the controls stay where they are; with nothing to play
  // the screen is black and the controls are greyed
  ui.video.classList.toggle("h3cu-hide", !showing);
  ui.transport.row.classList.toggle("h3cu-off", !showing);
  ui.icons.classList.toggle("h3cu-off", !showing);
  ui.info.textContent = showing ? infoLine(node) : "";
  const stale = showing ? staleLine(node) : "";
  ui.staleNote.textContent = stale;
  ui.staleNote.classList.toggle("h3cu-hide", !stale);
  const st = ui.status;
  const kind = now?.codec ? now.codec + " " : "";
  const problem = ui.noPicture || !!proxy?.error;
  ui.playNote.classList.toggle("h3cu-hide", showing && !problem);
  ui.playNote.classList.toggle("h3cu-err", problem);
  ui.playNote.textContent = proxy?.error
    ? `Couldn't make a browser copy of this ${kind}file: ${proxy.error}`
    : ui.noPicture
    ? `This browser can't show the picture of this ${kind}file. Open it `
      + "in a video player, or switch Codec to H.264."
    : proxy && !proxy.url
    ? `This ${kind}file doesn't play in the browser, so a browser copy is `
      + "being made for the player. The file itself is unchanged."
    : st?.video === false
    ? "Video is off: this pass makes latents only."
    : !st || st.error || !(st.clips | 0)
    ? "No clips in this chain yet."
    : ui.playSrc === "clip"
      ? (playClip(node) == null
        ? (following(node)
          ? "No clip has a video yet. Each one shows here when its upscale finishes."
          : `Clip ${clipIndex(node)} is not in the chain. Pick a clip above.`)
        : `Clip ${playClip(node)} has no video yet.`)
      : "No movie yet. Upscale the clips, then make the movie.";
  const noJoins = !now?.joins?.length;
  ui.joinPrev.disabled = ui.joinNext.disabled = ui.joinLoopBtn.disabled = noJoins;
  ui.joinLoopBtn.classList.toggle("on", !!ui.joinLoop);
  ui.joinLoopBtn.title = ui.joinLoop
    ? `Looping the join at frame ${ui.joinLoop.join + 1}. Click to stop.`
    : noJoins ? "Join buttons work on the movie, which marks its joins."
    : "Play a second either side of the nearest join, over and over.";
  const pickNow = now?.which === "movie" ? st?.videos?.movie
    : now ? st?.videos?.clips?.[now.which] : null;
  const savedAs = pickNow?.saved || null;
  ui.saveBtn.disabled = !now;
  ui.saveBtn.classList.toggle("on", !!savedAs);
  ui.saveBtn.textContent = savedAs ? "Saved" : "Save";
  ui.saveBtn.title = savedAs
    ? `This version is saved in output as ${savedAs}. A new version can be saved again.`
    : "Save a copy of this video to output/video, with a numbered name, "
      + "so later runs never overwrite it.";
  ui.loopBtn.classList.toggle("on", !!ui.video.loop);
  ui.speedBtn.textContent = SPEED_LABEL[ui.speed] || "1x";
  ui.speedBtn.classList.toggle("on", ui.speed !== 1);
  paintMarks(node);
  paintReadout(node);
  saveView(node);
}

function paintTabs(node) {
  const ui = node._h3cu;
  const tab = node.properties?.h3cu_tab === "settings" ? "settings" : "player";
  ui.tabPlayer.classList.toggle("on", tab === "player");
  ui.tabSettings.classList.toggle("on", tab === "settings");
  ui.playerPane.classList.toggle("h3cu-hide", tab !== "player");
  ui.settingsPane.classList.toggle("h3cu-hide", tab !== "settings");
  ui.srcSeg.classList.toggle("h3cu-hide", tab !== "player");
}

function paint(node) {
  const ui = node._h3cu;
  if (!ui || ui.removed) return;
  const busy = !!(ui.run || ui.clearing || ui.runActive);
  const follow = applyFollow(node);
  syncFolder(node);
  ui.chainSel.disabled = busy;
  ui.settingsPane.inert = busy;
  if (!follow && !ui.run) ui.viewClip = null;
  if (ui.stage !== ui.lastStage) {
    // a new message: it stays on the status line for a while
    ui.lastStage = ui.stage;
    ui.stageAt = Date.now();
  }

  // the main button
  const main = mainAction(node);
  ui.mainKind = main.kind;
  ui.mainText.textContent = main.text;
  ui.mainBtn.title = main.title || "";
  ui.mainBtn.disabled = !main.enabled || (busy && !ui.run);
  ui.mainBtn.classList.toggle("primary", main.enabled && main.kind !== "stop");
  ui.mainBtn.classList.toggle("stop", main.kind === "stop");
  const shownProgress = !!ui.run
    || (!!follow && ui.runActive && ui.progress > 0 && ui.progress < 1);
  ui.fill.style.width = shownProgress
    ? `${Math.round((ui.progress || 0) * 100)}%` : "0";

  // the selected clip on its own, and the menu
  const index = clipIndex(node);
  ui.clipBtn.textContent = `Clip ${index} only`;
  ui.clipBtn.disabled = busy || !!follow;
  ui.clipBtn.title = follow
    ? "Following Save Latent: the Motion Context Chain buttons decide the clip."
    : CLIP_TIP;
  ui.redoBtn.disabled = busy || !!follow;
  const armed = ui.armed != null && !busy;
  ui.redoBtn.classList.toggle("armed", armed);
  ui.redoBtn.textContent = armed ? `Click again to redo clip ${ui.armed.clip_index}`
                                 : `Redo clip ${index}`;
  ui.clearBtn.disabled = busy;
  const size = fmtBytes(ui.status?.frames_bytes);
  ui.clearBtn.textContent = size ? `Clear frames (${size})` : "Clear frames";

  ui.followNote.classList.toggle("h3cu-hide", !follow);
  if (follow) {
    ui.followNote.textContent = follow.clip === 0
      ? "Following Save Latent, but its clip_index is 0, which saves no "
        + "chain slot. Set it to 1 or more."
      : "Following Save Latent: each run of the Motion Context Chain "
        + "buttons upscales the clip it saves. Bypass Save Latent to run "
        + "the upscale on its own.";
    ui.followNote.classList.toggle("h3cu-err", follow.clip === 0);
  }

  // the status line
  const line = statusLine(node);
  ui.statusEl.textContent = line.text;
  ui.statusEl.title = line.title || line.text;
  ui.statusEl.classList.toggle("h3cu-err", line.cls === "h3cu-err");

  // the output size beside the chain picker
  const p = ui.status?.preview;
  ui.topSize.textContent = p ? `${scaleLabel(node)} · ${p.to[0]}x${p.to[1]}` : "";
  ui.topSize.title = sizeLine(node);

  // settings: Chain
  const st = ui.status;
  const pinError = st?.pin_error;
  // clips made on their own can't be joined: offer to upscale them apart
  const alone = st && !st.error && !separate(node) ? (st.unchained || [])
                                                    : [];
  ui.offer.classList.toggle("h3cu-hide", !alone.length);
  if (alone.length) {
    const named = clipList(alone);
    ui.offerText.textContent = named[0].toUpperCase() + named.slice(1)
      + ` ${alone.length === 1 ? "was" : "were"} made on `
      + `${alone.length === 1 ? "its" : "their"} own, not carried on from `
      + "the clip before, so this folder can't be joined as a chain. "
      + "Upscale every clip on its own instead?";
  }
  ui.offerBtn.disabled = busy;
  ui.joinsNote.textContent = separate(node)
    ? "Separate: each clip is upscaled on its own. The movie puts them end "
      + "to end with hard cuts."
    : "Chained: each clip's start is joined to the end of the clip before.";
  ui.chainNote.textContent = pinError ? `Can't upscale: ${pinError}`
                                      : chainLine(node);
  ui.chainNote.classList.toggle("h3cu-err", !!(st?.error || pinError));
  const needPin = !separate(node) && (!st || !!st.error
    || (st.pin == null && !pinError && (st.clips | 0) > 1));
  dim(ui.pinRow, !needPin, separate(node)
    ? "Not used: separate clips are not joined."
    : st?.pin
    ? `The chain records a ${st.pin} frame pin, so it is used.`
    : "Not needed: the chain has one clip, so it has no join.");
  ui.pinNote.textContent = needPin
    ? "Pin not recorded in this chain, set it here. Wire Motion Context "
      + "trim_frames into Save Latent pin_frames and new chains record it."
    : st?.pin ? `Pin ${st.pin}, recorded in the chain.` : "";

  // what the selected clip carries for the refine
  ui.recordNote.textContent = recordLine(node);
  ui.recordNote.classList.toggle("h3cu-warn",
    !!(st?.record?.problem && value(node, "lora_source") === "from the clip")
    || !!st?.record?.protection?.problem);

  // the Follow switch only matters with Save Latent wired in and running
  dim(ui.followRow, !upstream(node, "latent_path"),
      "Nothing is wired into latent_path, so there is nothing to follow.");

  // settings: Upscale, Refine, Video
  dim(ui.customRow, value(node, "scale") !== "Custom",
      "Only used when Scale is Custom.");
  dim(ui.modelRow, sameSize(node),
      "Not used at 1x: the clip keeps its size, so only the refine and "
      + "the frame rate are applied.");
  ui.sizeNote.textContent = sizeLine(node);
  // the join fade only runs with the refine off; with it on the previous
  // clip's frames are held in the head instead
  dim(ui.blendRow, value(node, "refine") !== false || separate(node),
      separate(node) ? "Not used: separate clips are not joined."
      : "Only used with Refine off. With Refine on, the previous clip's "
        + "frames are held, not faded.");
  // the Geiru drop the chain records wins over this setting, like the
  // pin. Following a Save Latent that has geiru_drop wired, every clip
  // will record it, so the setting is not used then either.
  const recordedDrop = st && !st.error ? st.geiru_drop : null;
  const saveRecords = !!(follow?.from?.comfyClass === SAVE_NODE
                         && upstream(follow.from, "geiru_drop"));
  let geiruTip = "";
  if (separate(node)) {
    geiruTip = "Not used: separate clips are not joined.";
  } else if (recordedDrop != null) {
    geiruTip = `The chain records Geiru drop ${recordedDrop ? recordedDrop
      : "off"}, so that is used.`;
  } else if (saveRecords) {
    geiruTip = "Save Latent records Geiru drop from Motion Context with "
      + "every clip, so this setting is not used.";
  }
  dim(ui.geiruRow, !!geiruTip, geiruTip);
  if (separate(node)) {
    // the tip above stands
  } else if (!geiruTip && follow) {
    ui.geiruRow.title = "Save Latent's geiru_drop input is not wired, so the "
      + "chain will not record it and this setting is used. Wire Motion "
      + "Context's geiru_drop into Save Latent to have every clip record it.";
  } else if (!geiruTip && st && !st.error && (st.clips | 0) < 2) {
    ui.geiruRow.title = "Not used yet: a single clip has no join. Set it to "
      + "match the Motion Context Geiru drop the chain is made with.";
  }
  // the refine's schedule: from Start noise down to clean
  ui.stepsNote.textContent =
    `Starts at ${Math.round(value(node, "start_noise"))}% noise, ` +
    `${stepWord(value(node, "upscale_steps") | 0)} to clean.`;
  const tiling = tilingLine(node);
  ui.tileNote.textContent = tiling.text;
  ui.tileNote.classList.toggle("h3cu-err", tiling.bad);
  const gpu = st?.gpu || [];
  for (const r of ui.encodeRows) {
    dim(r, proRes(node), "ProRes has one quality, 422 HQ.");
  }
  dim(ui.gpuRow, !gpu.length || proRes(node), proRes(node)
    ? "ProRes is always encoded on the CPU."
    : "No working NVIDIA encoder found, so videos are encoded on the CPU.");
  dim(ui.smoothRow, !at48(node),
      "Only used at 48 fps. At 24, the video is H3's own frames.");

  paintTabs(node);
  paintStrip(node);
  paintChains(node);
  for (const f of ui.paints) f();
  paintPlayer(node);
}

// The node keeps the size you give it. The panel fills it and scrolls
// when its content is taller, so opening or folding a section never
// resizes the node. It stays drawn at every zoom level. Same rule as the
// Oasis nodes: a fixed starting size, CSS owns the inside, and no size
// overrides on the node or the widget.
const START_SIZE = [440, 760];

function fit(node) {
  const ui = node._h3cu;
  if (ui.removed || ui.frame) return;
  ui.frame = requestAnimationFrame(() => {
    ui.frame = null;
    if (!ui.removed) app.graph?.setDirtyCanvas?.(true, true);
  });
}

// ---------------------------------------------------------------------
// chain picker
// ---------------------------------------------------------------------

function paintChains(node, force = false) {
  const ui = node._h3cu;
  if (!force && document.activeElement === ui.chainSel) return;
  const current = chainFolder(node);
  const count = ui.status?.clips;
  if (!force && ui.listShown === ui.chains && ui.chainShown === current && ui.countShown === count) return;
  ui.listShown = ui.chains;
  ui.chainShown = current;
  ui.countShown = count;
  const list = ui.chains || [];
  const options = list.map((c) => {
    const kind = c.kind === "upscale" ? "upscale" : "low-res";
    const clips = c.path === current && count != null ? count : c.clips;
    const o = el("option", null,
                 `${c.path} (${kind}, ${clips} clip${clips === 1 ? "" : "s"})`);
    o.value = c.path;
    return o;
  });
  if (!list.some((c) => c.path === current)) {
    const o = el("option", null, `${current} (${count ? `${count} clip${count === 1 ? "" : "s"}` : "no clips found"})`);
    o.value = current;
    options.unshift(o);
  }
  const key = options.map((o) => o.value + o.textContent).join("|");
  if (key !== ui.chainsKey) {
    ui.chainsKey = key;
    ui.chainSel.replaceChildren(...options);
  }
  ui.chainSel.value = current;
}

let chainListRead = null;
async function loadChains(node) {
  const ui = node._h3cu;
  if (ui.removed) return;
  // All open pickers need the same directory listing.
  chainListRead ??= post("/h3_motion_context/upscale_chains", {})
    .finally(() => { chainListRead = null; });
  const r = await chainListRead;
  if (ui.removed) return;
  if (!r.error) ui.chains = r.chains || [];
  paintChains(node, true);
}

// ---------------------------------------------------------------------
// status
// ---------------------------------------------------------------------

function syncFolder(node) {
  const ui = node._h3cu;
  const key = viewKey(node);
  if (ui.folderKey === key) return;
  ui.folderKey = key;
  ui.read = ui.status = ui.proxy = ui.restore = ui.viewClip = null;
  ui.viewRestored = false;
  disarm(node);
}

function statusBody(node) {
  return { ...folders(node), mp4: mp4Key(node), video: videoOn(node),
           joins: value(node, "joins") || "chained", preview: previewBody(node) };
}

// Share only identical, concurrent reads. An action following a disk
// change must start a new read, even if an old poll is still in flight.
const statusReads = new Map();
async function refresh(node, fresh = false) {
  const ui = node?._h3cu;
  if (!ui || ui.removed) return null;
  applyFollow(node);
  syncFolder(node);
  const body = statusBody(node), key = JSON.stringify(body);
  if (!fresh && ui.read?.key === key) return ui.read.promise;
  let pending = statusReads.get(key);
  if (!pending || fresh) {
    pending = post("/h3_motion_context/upscale_status", body).finally(() => {
      if (statusReads.get(key) === pending) statusReads.delete(key);
    });
    statusReads.set(key, pending);
  }
  const read = ui.read = { key };
  read.promise = pending.then((result) => {
    if (ui.read !== read || ui.removed) return null;
    ui.read = null;
    applyFollow(node);
    if (key !== JSON.stringify(statusBody(node))) return null;
    ui.status = result;
    if (!ui.viewRestored) restoreView(node);
    const count = result.error ? 0 : result.clips | 0;
    if (count && clipIndex(node) > count && !following(node) && !ui.run) {
      setValue(node, "clip_index", count);
    }
    paint(node);
    fit(node);
    return result;
  });
  return read.promise;
}

function changed(node) {
  // a setting changed: repaint now, check the folder once typing settles
  const ui = node._h3cu;
  if (ui.removed) return;
  disarm(node);
  paint(node);
  fit(node);
  clearTimeout(ui.settle);
  ui.settle = setTimeout(() => { ui.settle = null; refresh(node); }, SETTLE_MS);
}

// ---------------------------------------------------------------------
// runs
// ---------------------------------------------------------------------

function targetOf(node) {
  return { ...folders(node), clip_index: clipIndex(node) };
}

function sameTarget(node, target) {
  const f = folders(node);
  return target && target.chain_folder === f.chain_folder
    && target.output_folder === f.output_folder && target.clip_index === clipIndex(node);
}

function currentRun(node, run) {
  const ui = node._h3cu;
  if (ui.removed || ui.run !== run || run.stopping) return false;
  if (!sameTarget(node, run.target) || (run.mode !== "movie" && following(node))) {
    stop(node, "Chain or clip changed. Start again.");
    return false;
  }
  return true;
}

// Every run the panel starts is queued on its own: only this node and what
// it needs, without the latent_path wire. So upscaling a clip or making
// the movie never runs Save Latent or makes a new low-res clip, and no
// other output node in the workflow runs with it. Without the wire the
// node also knows the panel asked for it, so it upscales even with Follow
// Save Latent off.
async function queue(node, run) {
  const ui = node._h3cu;
  if (!currentRun(node, run)) return;
  const movie = run.mode === "movie";
  ui.progress = 0;
  paint(node);
  try {
    if (!panelNodes().includes(node)) throw new Error("The workflow is no longer active.");
    const p = await app.graphToPrompt();
    if (!currentRun(node, run)) return;
    if (!panelNodes().includes(node)) throw new Error("The workflow changed during submission.");
    const out = p?.output || {};
    const key = Object.keys(out).find(
      (k) => out[k]?.class_type === NODE && isThisNode(node, k));
    if (!key) {
      throw new Error("this node is not in the workflow that would run "
                      + "(is it bypassed or muted?)");
    }
    const keep = {};
    const todo = [key];
    while (todo.length) {
      const id = todo.pop();
      if (keep[id] || !out[id]) continue;
      const spec = { ...out[id], inputs: { ...out[id].inputs } };
      if (id === key) {
        delete spec.inputs.latent_path;
        spec.inputs.make_movie = movie;
        // the panel's own run: the node upscales only when asked
        spec.inputs.run_upscale = true;
        // The graph can change during serialization. Never silently run
        // against a different folder than the panel checked.
        for (const [name, value] of Object.entries(run.target)) {
          const input = spec.inputs[name];
          const actual = name === "chain_folder" && input === "" ? "h3_context" : input;
          if (Array.isArray(actual) || actual == null || String(actual) !== String(value)) {
            throw new Error(`Check ${name}: it does not match the selected clip.`);
          }
          spec.inputs[name] = value;
        }
      } else if (spec.class_type === PROMPT_NODE) {
        // Change only this submission's upstream prompts. Other panels
        // can be serializing their own workflow at the same time.
        spec.inputs.chain_folder = run.target.chain_folder;
        spec.inputs.clip_index = run.target.clip_index;
      }
      keep[id] = spec;
      for (const v of Object.values(spec.inputs)) {
        if (Array.isArray(v) && v.length === 2 && out[String(v[0])]) {
          todo.push(String(v[0]));
        }
      }
    }
    // a node offering upscale protection that does not feed this node is
    // left out above; hand its settings over (read, never run), so clips
    // that recorded none can still use it
    const guards = new Set(ui.status?.guards || []);
    const handed = [];
    for (const [id, spec] of Object.entries(out)) {
      if (keep[id] || !guards.has(spec?.class_type)) continue;
      const inputs = {};
      for (const [k, v] of Object.entries(spec.inputs || {})) {
        if (!(Array.isArray(v) && v.length === 2)) inputs[k] = v;
      }
      handed.push({ id, class_type: spec.class_type, inputs });
    }
    if (handed.length) keep[key].inputs.h3mc_guards = JSON.stringify(handed);
    // Validate the serialized destination before deleting anything. A
    // muted node or a linked folder must leave the existing clip intact.
    if (run.mode === "redo") {
      run.deleting = true;
      const r = await post("/h3_motion_context/upscale_redo", run.target);
      run.deleting = false;
      if (ui.run !== run) return;
      if (r.error) return stop(node, r.error);
      if (run.stopping) {
        stop(node, "Upscale removed. Stopped before redoing it.");
        return refresh(node, true);
      }
      if (!currentRun(node, run)) return;
      void refresh(node, true);
    }
    // A fast cached job can finish before the POST returns its ID.
    run.early = new Map();
    const result = await api.queuePrompt(0, { output: keep, workflow: p.workflow });
    if (ui.run !== run) return;
    if (!result?.prompt_id) throw new Error("ComfyUI did not return a prompt ID.");
    run.id = result.prompt_id;
    const early = run.early.get(run.id);
    run.early = null;
    if (early !== undefined) return finishRun(node, run, early);
    if (run.stopping) return cancelPrompt(node, run);
  } catch (e) {
    if (ui.run === run) stop(node, `Could not queue: ${e?.message || e}`);
  }
}

function stop(node, stage) {
  if (!node?._h3cu) return;
  node._h3cu.run = null;
  if (stage !== undefined) node._h3cu.stage = stage;
  paint(node);
}

function disarm(node) {
  const ui = node._h3cu;
  if (ui.armTimer) clearTimeout(ui.armTimer);
  ui.armTimer = null;
  ui.armed = null;
}

function closeMenu(node) {
  node._h3cu.menu.classList.remove("open");
}

function redoClip(node) {
  const ui = node._h3cu;
  if (ui.run || ui.clearing || ui.runActive || following(node)) return;
  if (!sameTarget(node, ui.armed)) {
    disarm(node);
    ui.armed = targetOf(node);
    ui.armTimer = setTimeout(() => { disarm(node); paint(node); }, ARM_MS);
    paint(node);
    return;
  }
  closeMenu(node);
  return startRun(node, "redo", ui.armed);
}

async function startRun(node, mode, target = targetOf(node)) {
  const ui = node._h3cu;
  if (ui.removed || ui.run || ui.clearing || ui.runActive || (mode !== "movie" && following(node))) return;
  disarm(node);
  const run = ui.run = { mode, target };
  ui.stage = "Checking the chain…";
  ui.progress = 0;
  paint(node);
  try {
    const st = await refresh(node);
    if (!currentRun(node, run)) return;
    if (!st || st.error || !st.clips) return stop(node, st?.error || "No clips available. Check the chain.");
    const index = target.clip_index;
    if (mode === "chain") return queueNext(node, run, st, 0);
    if (mode === "movie") {
      if (!st.movie_ready) return stop(node, `Can't make the movie yet: ${(st.movie_reasons || []).join("; ")}.`);
      if (st.movie_state === "current") return stop(node, "The movie is already up to date.");
      ui.stage = st.movie_state === "stale" ? "Rebuilding the movie: queued" : "Making the movie: queued";
    } else {
      if (index > st.clips) return stop(node, `The chain has clips 1 to ${st.clips}, no clip ${index}.`);
      if (mode === "redo") {
        ui.stage = `Clip ${index}: redoing, queued`;
      } else {
        ui.stage = stateOf(st, index)?.state === "done"
          ? `Clip ${index}: already done, checking it is current` : `Clip ${index}: queued`;
      }
    }
    return queue(node, run);
  } catch (e) {
    if (ui.run === run) stop(node, String(e));
  }
}

function queueNext(node, run, st, after) {
  const next = nextUnfinished(st, after);
  if (next == null) return stop(node, allDone(st));
  if (next > 9999) return stop(node, "Stopped at the last supported clip, 9999.");
  run.target = { ...run.target, clip_index: next };
  setClip(node, next);
  node._h3cu.stage = `Clip ${next} of ${st.clips}: queued`;
  return queue(node, run);
}

function allDone(st) {
  if (st.video === false) return "Every clip is upscaled.";
  if (st.movie_state === "current") return "Every clip is upscaled and the movie is up to date.";
  return "Every clip is upscaled. Click Create movie to join them.";
}

async function clearFrames(node) {
  const ui = node._h3cu;
  if (ui.run || ui.clearing || ui.runActive || ui.removed) return;
  disarm(node);
  closeMenu(node);
  const target = folders(node);
  ui.clearing = true;
  paint(node);
  const res = await post("/h3_motion_context/upscale_clear_frames", target);
  ui.clearing = false;
  if (ui.removed) return;
  ui.stage = res.error
    ? res.error
    : (res.removed ? `Cleared frames from ${res.removed} clip${res.removed === 1 ? "" : "s"}.`
                   : "No frames to clear.");
  paint(node);
  refresh(node, true);
}

// Save to output: a copy of the video on screen in output/video, with a
// numbered name later runs never overwrite
async function saveCopy(node) {
  const ui = node._h3cu;
  const now = playing(node);
  if (!now) return;
  const res = await post("/h3_motion_context/upscale_save_copy",
                         { ...folders(node), which: now.which });
  const what = now.which === "movie" ? "The movie" : `Clip ${now.which}`;
  ui.stage = res.error ? `Couldn't save: ${res.error}`
    : res.fresh ? `${what} saved to output as ${res.saved}.`
    : `${what} is already saved as ${res.saved}.`;
  refresh(node, true);
}

async function cancelPrompt(node, run) {
  const ui = node._h3cu;
  const id = run.id;
  if (!id || ui.run !== run) return;
  try {
    // Delete first: if the pending job won the race it is now running.
    const deleted = await post("/queue", { delete: [id] });
    if (deleted.error) throw new Error(deleted.error);
    if (ui.run !== run) return;
    const r = await api.fetchApi("/queue", { cache: "no-store" });
    if (!r.ok) throw new Error(`Queue read failed (HTTP ${r.status})`);
    const q = await r.json();
    if (ui.run !== run) return;
    if (q.queue_running?.some((item) => item[1] === id)) {
      const result = await post("/interrupt", { prompt_id: id });
      if (result.error) throw new Error(result.error);
      return; // the matching terminal event releases the controls
    }
    if (q.queue_pending?.some((item) => item[1] === id)) throw new Error("The job is still pending.");
    stop(node, "Stopped.");
    refresh(node, true);
  } catch (e) {
    if (ui.run !== run) return;
    run.stopping = false;
    ui.stage = `Could not stop this job: ${e.message}`;
    paint(node);
  }
}

function stopRun(node) {
  const run = node._h3cu.run;
  if (!run || run.stopping) return;
  run.stopping = run.cancelled = true;
  if (!run.id && !run.early && !run.deleting) {
    // Still checking the folder, serializing, or between chain clips.
    stop(node, "Stopped.");
    return;
  }
  paint(node);
  if (run.id) return cancelPrompt(node, run);
  // Submission in flight: queue() cancels once ComfyUI supplies its ID.
}

// the main button does whatever the chain needs next
function runMain(node) {
  const kind = node._h3cu.mainKind;
  if (kind === "stop") return stopRun(node);
  if (kind === "chain" || kind === "movie") return startRun(node, kind);
  return null;
}

async function finishRun(node, run, ok) {
  const ui = node._h3cu;
  if (ui.run !== run) return;
  run.id = null;
  if (ok) ui.progress = 1;
  if (!ok || run.cancelled || run.mode !== "chain") {
    stop(node, !ok || run.cancelled ? "Stopped." : undefined);
    refresh(node, true);
    return;
  }
  const st = await refresh(node, true);
  if (!currentRun(node, run)) return;
  if (!st || st.error) return stop(node, st?.error || "Could not read the chain.");
  if (!st.done?.includes(run.target.clip_index)) {
    return stop(node, `Clip ${run.target.clip_index} is not current. Check the chain before continuing.`);
  }
  return queueNext(node, run, st, run.target.clip_index);
}

function onPromptDone(id, ok) {
  if (!id) return;
  for (const node of panelNodes()) {
    const ui = node._h3cu, run = ui.run;
    if (run?.id === id) {
      finishRun(node, run, ok);
    } else if (run?.early) {
      run.early.set(id, ok);
    } else if (ui.runActive === id) {
      ui.runActive = null;
      paint(node);
      refresh(node, true);
    }
  }
}

api.addEventListener("execution_success", (e) => onPromptDone(e.detail?.prompt_id, true));
api.addEventListener("execution_error", (e) => onPromptDone(e.detail?.prompt_id, false));
api.addEventListener("execution_interrupted", (e) => onPromptDone(e.detail?.prompt_id, false));

api.addEventListener("h3mc.upscale", (e) => {
  const d = e.detail || {};
  for (const node of panelNodes()) {
    if (!isThisNode(node, d.node)) continue;
    const ui = node._h3cu;
    if (!ui.run && !following(node)) continue;
    if (ui.run && (!ui.run.id || ui.run.id !== d.prompt_id)) continue;
    ui.stage = `Clip ${d.clip} of ${d.clips}: ${d.stage}`;
    ui.progress = 0;
    // Follow Save Latent belongs to a workflow submission, not this panel.
    if (!ui.run) ui.runActive = d.stage === "done" ? null : d.prompt_id;
    if (d.stage === "done" && following(node)) {
      // following Save Latent: the player moves to the clip just made
      node._h3cu.viewClip = d.clip;
      node._h3cu.playSrc = "clip";
    }
    paint(node);
    if (d.stage === "done" && !ui.run) refresh(node, true);
  }
});

api.addEventListener("progress", (e) => {
  const d = e.detail || {};
  // a run the panel started, or, following Save Latent, one the Chain
  // node started
  if (!d.max || !d.prompt_id) return;
  const node = panelNodes().find((n) => (n._h3cu.run?.id || n._h3cu.runActive) === d.prompt_id
    && (d.node == null || isThisNode(n, d.node)));
  if (!node) return;
  node._h3cu.progress = Math.min(1, d.value / d.max);
  paint(node);
});

// keep the status current while the tab is in view; one small folder
// lookup per panel, skipped while the tab is in the background
function pollPanels() {
  if (document.visibilityState !== "visible") return;
  for (const node of panelNodes()) {
    const ui = node._h3cu;
    if (!ui.run && !ui.runActive && !ui.clearing && !ui.settle && !ui.read) refresh(node);
  }
}
setInterval(pollPanels, POLL_MS);
document.addEventListener("visibilitychange", pollPanels);

// ---------------------------------------------------------------------
// building the panel
// ---------------------------------------------------------------------

function buildPlayer(node) {
  const ui = node._h3cu;
  const pane = el("div", "h3cu-pane");
  ui.playSrc = "movie";

  ui.video = el("video", "h3cu-hide");
  // the panel draws its own play bar (paintTransport)
  ui.video.controls = false;
  ui.video.preload = "metadata";
  ui.video.playsInline = true;
  ui.video.tabIndex = 0;
  ui.speed = 1;
  ui.video.addEventListener("loadedmetadata", () => {
    ui.video.playbackRate = ui.video.defaultPlaybackRate = ui.speed;
    const back = ui.rest?.waking ? ui.rest : null;
    if (back) { ui.rest = null; ui.resumeAt = back.t; }
    if (!ui.video.videoWidth) {
      // sound but no picture: the browser cannot decode this codec, so
      // the player asks for a browser copy, once
      ui.video.pause?.();
      if (!ui.proxy) { startPreview(node); return; }
      ui.noPicture = true;
    } else if (ui.resumeAt) {
      ui.video.currentTime = ui.resumeAt;
      ui.resumeAt = 0;
    } else {
      showFrame(ui.video);
    }
    if (back) {
      if (back.play && ui.video.videoWidth) ui.video.play?.();
      back.then?.();
    }
    paint(node);
    fit(node);
  });
  for (const type of ["pause", "seeked", "loadeddata"]) {
    ui.video.addEventListener(type, () => napSoon(node));
  }
  ui.video.addEventListener("error", () => {
    // the browser could not open the file at all (ProRes in most of them)
    if (!ui.srcNow || (ui.rest && !ui.rest.waking)) return;
    ui.rest = null;
    if (!ui.proxy) { startPreview(node); return; }
    ui.noPicture = true;
    paint(node);
  });
  ui.video.addEventListener("timeupdate", () => {
    const loop = ui.joinLoop;
    if (loop && (ui.video.currentTime >= loop.to
                 || ui.video.currentTime < loop.from - 0.05)) {
      ui.video.currentTime = loop.from;
    }
    paintReadout(node);
    saveView(node);
  });
  ui.video.addEventListener("seeked", () => { paintReadout(node); saveView(node); });
  // a click on the picture plays or pauses (the full view has its own)
  ui.video.addEventListener("click", () => { if (!ui.big) togglePlay(node); });

  // the screen: always there, always square, only as wide as the node.
  // The clip is fitted inside it, with black bars, so the panel never
  // changes size with the clip's shape. Empty, it is just black.
  ui.videoBox = el("div", "h3cu-screen");
  ui.videoBox.append(ui.video);

  // the play bar, with the join markers on the seek bar itself
  const tRow = el("div", "h3cu-transport");
  const tPlay = el("button");
  tPlay.onclick = () => togglePlay(node);
  const seekBox = el("div", "h3cu-seekbox");
  const tSeek = el("input", "seek");
  tSeek.type = "range"; tSeek.min = "0"; tSeek.max = "1000"; tSeek.step = "1";
  tSeek.value = "0";
  tSeek.title = "Drag to move through the video. The marks are the joins: click one to watch it.";
  ui.marks = el("div", "h3cu-marks h3cu-hide");
  seekBox.append(tSeek, ui.marks);
  const tTime = el("span", "time");
  const tMute = el("button");
  const tVol = el("input", "vol");
  tVol.type = "range"; tVol.min = "0"; tVol.max = "1"; tVol.step = "0.05";
  tVol.title = "Volume.";
  ui.transport = { row: tRow, play: tPlay, seek: tSeek, time: tTime,
                   mute: tMute, vol: tVol, seeking: false };
  const seekTo = () => {
    if (ui.rest) {
      ui.rest.t = (Number(tSeek.value) / 1000) * lengthOf(ui);
      wakePlayer(node, null, false);
      return;
    }
    const dur = ui.video.duration;
    if (Number.isFinite(dur) && dur > 0) {
      ui.video.currentTime = (Number(tSeek.value) / 1000) * dur;
    }
  };
  tSeek.addEventListener("input", () => {
    ui.transport.seeking = true; fillRange(tSeek); seekTo();
  });
  tSeek.addEventListener("change", () => { seekTo(); ui.transport.seeking = false; });
  tSeek.addEventListener("pointerup", () => { ui.transport.seeking = false; });
  tMute.onclick = () => {
    if (ui.video.muted || ui.video.volume === 0) {
      ui.video.muted = false;
      if (ui.video.volume === 0) ui.video.volume = 0.5;
    } else {
      ui.video.muted = true;
    }
  };
  tVol.addEventListener("input", () => {
    fillRange(tVol);
    ui.video.volume = Number(tVol.value);
    ui.video.muted = ui.video.volume === 0;
  });
  tRow.append(tPlay, seekBox, tTime, tMute, tVol);
  for (const type of ["play", "pause", "volumechange", "durationchange",
                      "loadedmetadata", "emptied"]) {
    ui.video.addEventListener(type, () => paintTransport(node));
  }

  // one row of small buttons, each explained by its hover tip
  ui.icons = el("div", "h3cu-icons");
  const icon = (text, title, onclick) => {
    const b = el("button", null, text);
    b.title = title;
    b.onclick = onclick;
    return b;
  };
  const back = icon("‹", "Back one frame (Left arrow).",
                    () => seekFrame(node, frameNow(node) - 1));
  const fwd = icon("›", "Forward one frame (Right arrow).",
                   () => seekFrame(node, frameNow(node) + 1));
  ui.joinPrev = icon("«", "Play the join before this one, from a second "
                     + "ahead of it (Shift and Left arrow).",
                     () => stepJoin(node, -1));
  ui.joinNext = icon("»", "Play the next join, from a second ahead of "
                     + "it (Shift and Right arrow).",
                     () => stepJoin(node, 1));
  ui.joinLoopBtn = icon("⟲ J", "", () => loopJoin(node));
  ui.loopBtn = icon("↻", "Play on repeat.",
                    () => { ui.video.loop = !ui.video.loop; paint(node); });
  ui.speedBtn = icon("1x", "Playback speed: click for 1/2, then 1/4, then back to 1x.",
                     () => {
                       const k = SPEEDS.indexOf(ui.speed);
                       ui.speed = SPEEDS[(k + 1) % SPEEDS.length];
                       ui.video.playbackRate = ui.video.defaultPlaybackRate = ui.speed;
                       paint(node);
                     });
  const dragEl = el("span", "h3cu-drag", "⇩ PNG");
  dragEl.draggable = true;
  dragEl.title = "Press and drag this, not the picture. It carries the frame on screen out as a full-size PNG: drop it onto the canvas, onto a Load Image node, or into a folder.";
  dragEl.addEventListener("dragstart", (e) => {
    const f = frameURL(node);
    if (!f || !e.dataTransfer) { e.preventDefault?.(); return; }
    ui.video.pause?.();
    e.dataTransfer.setData("text/uri-list", f.url);
    e.dataTransfer.setData("text/plain", f.url);
    e.dataTransfer.setData("DownloadURL", `image/png:${f.name}:${f.url}`);
    e.dataTransfer.effectAllowed = "copy";
  });
  ui.saveBtn = icon("Save", "", () => saveCopy(node));
  const bigBtn = icon("⤢", "Fill the page with the player. Scroll to zoom, drag to move around, double-click to reset, Esc to close.",
                      () => openBig(node));
  ui.readout = el("span", "h3cu-readout");
  ui.icons.append(back, fwd, ui.joinPrev, ui.joinNext, ui.joinLoopBtn,
                  ui.loopBtn, ui.speedBtn, dragEl, ui.saveBtn, bigBtn,
                  ui.readout);

  ui.info = el("div", "h3cu-note");
  ui.staleNote = el("div", "h3cu-note h3cu-warn h3cu-hide");
  ui.playNote = el("div", "h3cu-note");
  pane.append(ui.staleNote, ui.videoBox, tRow, ui.icons, ui.info, ui.playNote);
  pane.addEventListener("keydown", (e) => onKeys(node, e));
  pane.addEventListener("keyup", (e) => {
    // Space on a player button plays or pauses rather than pressing it
    if (e.key === " " || e.code === "Space") e.preventDefault?.();
  });
  return pane;
}

function buildSettings(node) {
  const ui = node._h3cu;
  const pane = el("div", "h3cu-pane");

  // chain: where the upscale goes, and the pin when the chain lacks one
  const chain = section(node, "chain", "Chain", null, chainSummary);
  ui.chainNote = el("div", "h3cu-note");
  ui.pinRow = row("Pin", segmented(node, "pin_length"));
  ui.pinNote = el("div", "h3cu-note");
  ui.followRow = row("Follow", toggle(node, "follow_save_latent"));
  ui.recordNote = el("div", "h3cu-note");
  ui.joinsNote = el("div", "h3cu-note");
  chain.body.append(
    row("Joins", segmented(node, "joins")),
    ui.joinsNote,
    ui.followRow,
    row("Output", textBox(node, "output_folder",
                          "h3_chain_upscale/<chain folder>")),
    ui.chainNote,
    ui.recordNote,
    ui.pinRow,
    ui.pinNote,
  );

  // upscale
  const up = section(node, "upscale", "Upscale", null, upscaleSummary);
  ui.customRow = row("Custom", numberBox(node, "custom_scale"));
  ui.sizeNote = el("div", "h3cu-note");
  ui.blendRow = row("Join fade", segmented(node, "blend_curve"));
  ui.geiruRow = row("Geiru drop", segmented(node, "geiru_drop_last"));
  ui.modelRow = row("Model", dropdown(node, "upscale_model"));
  up.body.append(
    ui.modelRow,
    row("Scale", segmented(node, "scale")),
    ui.customRow,
    ui.sizeNote,
    ui.blendRow,
    ui.geiruRow,
  );

  // refine
  const refine = section(node, "refine", "Refine", "refine", refineSummary);
  ui.tileNote = el("div", "h3cu-note");
  ui.stepsNote = el("div", "h3cu-note");
  refine.body.append(row("LoRAs", segmented(node, "lora_source",
                        { "from the clip": "from the clip",
                          "from the wire": "from the wire" })),
                     row("Sampler", dropdown(node, "sampler_name")),
                     row("Start noise", numberBox(node, "start_noise")),
                     row("Upscale steps", numberBox(node, "upscale_steps")),
                     ui.stepsNote, ui.tileNote);
  advanced(node, refine.body,
           row("Tokens", numberBox(node, "token_budget")),
           row("Overlap", numberBox(node, "tile_overlap")),
           row("Min tile", numberBox(node, "min_tile_size")));

  // video
  const video = section(node, "video", "Video", "make_video", videoSummary);
  ui.speedRow = row("Speed", dropdown(node, "encoder_speed"));
  ui.encodeRows = [row("CRF", numberBox(node, "crf")), ui.speedRow,
                   row("Audio", segmented(node, "audio_kbps",
                     { 128: "128k", 192: "192k", 256: "256k", 320: "320k" }))];
  ui.gpuRow = row("GPU", toggle(node, "gpu_encode"));
  ui.smoothRow = row("Smoothing", dropdown(node, "smooth_model"));
  video.body.append(
    row("Sound", segmented(node, "sound")),
    row("Codec", segmented(node, "codec")),
    row("Frame rate", segmented(node, "frame_rate",
                                { 24: "24 fps", 48: "48 fps" })),
    ui.smoothRow,
    row("Sharpen", numberBox(node, "sharpen")),
    ...ui.encodeRows,
    ui.gpuRow,
    row("Frames", toggle(node, "keep_frames", ["keep", "delete"])),
    row("Save copies", toggle(node, "save_copies")),
  );

  pane.append(chain.sec, up.sec, refine.sec, video.sec);
  return pane;
}

function build(node) {
  injectCss();
  node.properties ||= {};
  const root = el("div", "h3cu");
  const ui = node._h3cu = {
    root,
    paints: [], run: null, progress: 0, stage: "",
    status: null, chains: null, chainsKey: "", armed: null,
    armTimer: null, read: null, settle: null, removed: false,
  };

  // chain picker, with the output size beside it
  ui.chainSel = tip(el("select"), "chain_folder");
  ui.chainSel.style.flex = "1";
  ui.chainSel.onfocus = () => loadChains(node);
  ui.chainSel.onchange = () => {
    setValue(node, "chain_folder", ui.chainSel.value);
    changed(node);
  };
  ui.topSize = el("span", "h3cu-size");
  const chainRow = el("div", "h3cu-row");
  chainRow.append(ui.chainSel, ui.topSize);

  // clips, and the one status line
  ui.strip = el("div", "h3cu-strip");
  ui.statusEl = el("div", "h3cu-status");

  // actions: the main button, the selected clip on its own, the menu
  const actions = el("div", "h3cu-actions");
  ui.mainBtn = el("button", "h3cu-main");
  ui.fill = el("span", "pf");
  ui.mainText = el("span", "tx");
  ui.mainBtn.append(ui.fill, ui.mainText);
  ui.mainBtn.onclick = () => runMain(node);
  ui.clipBtn = el("button");
  ui.clipBtn.onclick = () => startRun(node, "clip");
  const moreBtn = el("button", null, "⋯");
  moreBtn.title = "Redo the selected clip, or clear the PNG frames.";
  ui.menu = el("div", "h3cu-menu");
  ui.redoBtn = el("button");
  ui.redoBtn.title = "Throw away the selected clip and make it again from the chain. Click twice to confirm. The clip after it then needs redoing too.";
  ui.clearBtn = el("button");
  ui.clearBtn.title = "Delete the PNG frames of every clip in this upscale. Latents and videos stay.";
  ui.menu.append(ui.redoBtn, ui.clearBtn);
  actions.append(ui.mainBtn, ui.clipBtn, moreBtn, ui.menu);
  ui.redoBtn.onclick = () => redoClip(node);
  ui.clearBtn.onclick = () => clearFrames(node);
  moreBtn.onclick = () => { ui.menu.classList.toggle("open"); };

  ui.followNote = el("div", "h3cu-note h3cu-hide");

  // offered when the folder holds clips made on their own
  ui.offer = el("div", "h3cu-offer h3cu-hide");
  ui.offerText = el("span");
  ui.offerBtn = el("button", null, "Upscale separately");
  ui.offerBtn.title = "Set Joins to separate: each clip is upscaled on its "
    + "own, and the movie puts them end to end with hard cuts. Switch back "
    + "in Settings, Chain.";
  ui.offerBtn.onclick = () => { setValue(node, "joins", "separate"); changed(node); };
  ui.offer.append(ui.offerText, ui.offerBtn);

  // tabs, with the player's Movie / Clip choice on the right
  const tabs = el("div", "h3cu-tabs");
  ui.tabPlayer = el("button", "h3cu-tab", "Player");
  ui.tabSettings = el("button", "h3cu-tab", "Settings");
  const pick = (tab) => {
    node.properties.h3cu_tab = tab;
    paint(node);
    fit(node);
  };
  ui.tabPlayer.onclick = () => pick("player");
  ui.tabSettings.onclick = () => pick("settings");
  ui.srcSeg = el("div", "h3cu-seg");
  const srcMovie = el("button", null, "Movie");
  const srcClip = el("button");
  srcMovie.title = "The joined movie, with a marker at every join.";
  srcClip.title = "The selected clip's own video, whole, head included.";
  ui.srcSeg.append(srcMovie, srcClip);
  srcMovie.onclick = () => { ui.playSrc = "movie"; ui.asked = true; paint(node); };
  srcClip.onclick = () => { ui.playSrc = "clip"; ui.asked = true; paint(node); };
  ui.paints.push(() => {
    srcMovie.classList.toggle("on", ui.playSrc === "movie");
    srcClip.classList.toggle("on", ui.playSrc === "clip");
    const shown = playClip(node);
    srcClip.textContent = shown == null ? "Clip" : `Clip ${shown}`;
  });
  tabs.append(ui.tabPlayer, ui.tabSettings, ui.srcSeg);

  ui.playerPane = buildPlayer(node);
  ui.settingsPane = buildSettings(node);

  root.append(chainRow, ui.strip, ui.statusEl, ui.offer, actions,
              ui.followNote, tabs,
              ui.playerPane, ui.settingsPane);
  swallow(root);
  // the wheel scrolls the panel, never zooms the canvas under it
  root.addEventListener("wheel", (e) => e.stopPropagation(), { passive: true });
  ui.outside = (e) => {
    if (!root.contains(e.target)) closeMenu(node);
  };
  document.addEventListener("pointerdown", ui.outside);

  // ComfyUI takes a panel off the page when its node leaves the screen or
  // its tab is switched away. Back on screen, a paused video can come back
  // black, so it is asked to draw its frame again.
  if (typeof IntersectionObserver === "function") {
    ui.seen = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting) && ui.srcNow) {
        showFrame(ui.video);
      }
    });
    ui.seen.observe(root);
  }

  node.addDOMWidget("h3cu_panel", "H3CU", root, {
    serialize: false,
    hideOnZoom: false,
  });
  hideWidgets(node);
  paint(node);
}

function initialRead(node) {
  const ui = node._h3cu;
  if (!ui || ui.removed) return;
  clearTimeout(ui.initial);
  ui.initial = setTimeout(() => {
    ui.initial = null;
    loadChains(node);
    refresh(node);
  }, 300);
}

app.registerExtension({
  name: "h3_motion_context.chain_upscale",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE) return;
    readTips(nodeData);
    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const r = onNodeCreated?.apply(this, arguments);
      build(this);
      if (this.size) {
        this.setSize([Math.max(this.size[0], START_SIZE[0]),
                      Math.max(this.size[1], START_SIZE[1])]);
      }
      initialRead(this);
      return r;
    };
    const onAdded = nodeType.prototype.onAdded;
    nodeType.prototype.onAdded = function () {
      const r = onAdded?.apply(this, arguments);
      const ui = this._h3cu;
      if (ui?.removed) {
        ui.removed = false;
        document.addEventListener("pointerdown", ui.outside);
        ui.seen?.observe(ui.root);
        initialRead(this);
      }
      return r;
    };
    const onRemoved = nodeType.prototype.onRemoved;
    nodeType.prototype.onRemoved = function () {
      const ui = this._h3cu;
      if (ui) {
        saveView(this);
        ui.removed = true;
        ui.run = ui.runActive = ui.read = ui.proxy = null;
        ui.viewRestored = false;
        disarm(this);
        clearTimeout(ui.initial);
        clearTimeout(ui.settle);
        if (ui.frame) cancelAnimationFrame(ui.frame);
        ui.frame = ui.initial = ui.settle = null;
        ui.seen?.disconnect();
        document.removeEventListener("pointerdown", ui.outside);
        closeBig(this);
        clearTimeout(ui.nap);
        ui.rest = null;
        ui.video.pause();
        ui.srcNow = null;
        ui.video.removeAttribute("src");
        ui.video.load();
      }
      return onRemoved?.apply(this, arguments);
    };
    const onConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function () {
      const r = onConfigure?.apply(this, arguments);
      hideWidgets(this);
      if (value(this, "make_movie")) setValue(this, "make_movie", false);
      if (value(this, "run_upscale")) setValue(this, "run_upscale", false);
      // Workflows from before there was a Sharpen setting end in a blank,
      // which lands on it, and ComfyUI then refuses the node. Off instead.
      if (!Number.isFinite(value(this, "sharpen"))) setValue(this, "sharpen", 0);
      initialRead(this);
      return r;
    };
  },
});
