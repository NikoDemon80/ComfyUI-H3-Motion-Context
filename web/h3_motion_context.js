import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const LOAD = "MiniMaxH3MotionContextLoadLatent";
const SAVE = "MiniMaxH3MotionContextSaveLatent";
const CHAIN = "MiniMaxH3MotionContextChain";
const MAX = 9999;

const CSS = `
.h3mc-chain{display:flex;flex-direction:column;gap:6px;color:#ddd;font:12px/1.3 sans-serif;width:100%;box-sizing:border-box;padding:2px 0 4px;}
.h3mc-chain-row{display:flex;gap:6px;}
.h3mc-chain-row button{flex:1;cursor:pointer;border:1px solid #555;background:#2a2a2a;color:#ddd;border-radius:4px;padding:6px 4px;font:12px sans-serif;}
.h3mc-chain-row button:hover{background:#3a3a3a;}
.h3mc-chain-row button:disabled{opacity:.45;cursor:default;}
.h3mc-chain-row button.on{border-color:#6f8bbd;background:#1f2a3a;color:#c5d4ee;}
.h3mc-chain-meta{opacity:.75;font-size:11px;min-height:14px;}
`;

let cssOnce = false;
function injectCss() {
  if (cssOnce) return;
  cssOnce = true;
  const s = document.createElement("style");
  s.textContent = CSS;
  document.head.appendChild(s);
}

function swallow(el) {
  for (const type of ["pointerdown", "mousedown", "pointerup", "mouseup",
                      "click", "dblclick", "contextmenu"]) {
    el.addEventListener(type, (e) => e.stopPropagation());
  }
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

function groupList(graph) {
  return graph?._groups || graph?.groups || [];
}

function groupMembers(group) {
  if (typeof group.recomputeInsideNodes === "function") {
    try { group.recomputeInsideNodes(); } catch (e) { /* older litegraph */ }
  }
  if (Array.isArray(group._nodes) && group._nodes.length) return group._nodes;
  if (Array.isArray(group.nodes) && group.nodes.length) return group.nodes;
  const kids = group._children || group.children;
  if (kids) return Array.from(kids);
  return [];
}

function inGroup(group, node) {
  const members = groupMembers(group);
  if (members.includes(node) || members.some((n) => n.id === node.id)) return true;
  const b = group._bounding || group.bounding;
  if (!b || b.length < 4 || !node.pos) return false;
  const x = node.pos[0] + (node.size?.[0] || 0) / 2;
  const y = node.pos[1] + (node.size?.[1] || 0) / 2;
  return x >= b[0] && x <= b[0] + b[2] && y >= b[1] && y <= b[1] + b[3];
}

function findPair(ctrl) {
  const graph = ctrl.graph || app.graph;
  const nodes = graphNodes(graph);
  const loads = nodes.filter((n) => n.comfyClass === LOAD);
  const saves = nodes.filter((n) => n.comfyClass === SAVE);
  let pair = null;
  for (const g of groupList(graph)) {
    if (!inGroup(g, ctrl)) continue;
    const members = groupMembers(g);
    const pool = members.length ? members : nodes.filter((n) => inGroup(g, n));
    const ll = loads.filter((n) => pool.includes(n));
    const ss = saves.filter((n) => pool.includes(n));
    if (!ll.length || !ss.length) continue;
    if (ll.length !== 1 || ss.length !== 1) return null;
    if (pair && (pair.load !== ll[0] || pair.save !== ss[0])) return null;
    pair = { load: ll[0], save: ss[0] };
  }
  if (pair) return pair;
  if (loads.length === 1 && saves.length === 1) {
    return { load: loads[0], save: saves[0] };
  }
  // no group in this graph holds the pair: look in every graph, main
  // canvas and subgraphs alike, for exactly one Load and one Save
  const every = allNodes();
  const allLoads = every.filter((n) => n.comfyClass === LOAD);
  const allSaves = every.filter((n) => n.comfyClass === SAVE);
  if (allLoads.length === 1 && allSaves.length === 1) {
    return { load: allLoads[0], save: allSaves[0] };
  }
  return null;
}

function clipWidget(node) {
  return node?.widgets?.find((w) => w.name === "clip_index");
}

function readClip(node) {
  return (clipWidget(node)?.value | 0) || 0;
}

function widgetValue(node, name) {
  return node?.widgets?.find((w) => w.name === name)?.value;
}

function linked(node, name) {
  return node.inputs?.some((i) => i.name === name && i.link != null);
}

function loadTarget({ load }) {
  const folder = widgetValue(load, "folder");
  const path = widgetValue(load, "latent_path");
  if (folder !== "output" || linked(load, "folder") || linked(load, "latent_path")
      || typeof path !== "string" || !path.trim() || path !== path.trim()
      || /^[./\\]+$/.test(path) || /\.safetensors$/i.test(path)) {
    throw Error("Select an explicit output folder on Load Latent.");
  }
  return { folder, latent_path: path };
}

async function post(route, body) {
  const r = await api.fetchApi(`/h3_motion_context/${route}`, { timeoutMs: null,
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await r.json().catch(() => null);
  if (!r.ok || !data || data.error) throw Error(data?.error || `HTTP ${r.status}: ${route} failed.`);
  return data;
}

function writeClip(node, value) {
  const w = clipWidget(node);
  if (!w) return false;
  const next = Math.max(0, Math.min(MAX, value | 0));
  w.value = next;
  return true;
}

function coerceSegments(node) {
  const w = node?.widgets?.find((x) => x.name === "segments");
  if (!w) return 0;
  const n = parseInt(w.value, 10);
  const v = Number.isFinite(n) && n >= 0 ? n : 0;
  w.value = v;
  return v;
}

// The node at the other end of an input's link, through any reroutes, or
// null. Works with links kept as a Map (new frontend) or a plain object.
function linkSource(node, name) {
  let input = node.inputs?.find((i) => i.name === name && i.link != null);
  let graph = node.graph || app.graph;
  for (let hops = 0; input && hops < 20; hops++) {
    const links = graph?.links;
    const link = links?.get ? links.get(input.link) : links?.[input.link];
    if (!link) return null;
    const id = link.origin_id;
    const from = graph.getNodeById?.(id) ?? graphNodes(graph).find((n) => n.id === id);
    if (!from) return null;
    if (from.type !== "Reroute") return from;
    input = from.inputs?.find((i) => i.link != null);
  }
  return null;
}

// How many clips Chain makes. The Chain button runs here, in the browser,
// before anything is queued, so a number plugged into segments has to be
// read from the node it comes from: the box on this node keeps its own old
// value underneath the link. A node that holds its number in a box (Easy
// Int, ComfyUI's Int and primitive nodes) is read; one that only works its
// number out during a run cannot be, and Chain refuses rather than running
// without an end.
function readSegments(node) {
  if (!linked(node, "segments")) return coerceSegments(node);
  const from = linkSource(node, "segments");
  const boxes = (from?.widgets || []).filter((w) =>
    typeof w.value === "number" || (typeof w.value === "string" && /^\s*\d+\s*$/.test(w.value)));
  const box = boxes.find((w) => w.name === "value") || (boxes.length === 1 ? boxes[0] : null);
  const n = box ? parseInt(box.value, 10) : NaN;
  if (!Number.isFinite(n) || n < 0) {
    throw Error("segments comes from a node whose number isn't known until it runs. "
      + "Type the number on the Chain node instead.");
  }
  return n;
}

function wireSegments(node) {
  const w = node?.widgets?.find((x) => x.name === "segments");
  if (!w || w._h3mcSeg) return;
  w._h3mcSeg = true;
  const prev = w.serializeValue?.bind(w);
  w.serializeValue = async function (n, i) {
    if (prev) {
      try { await prev(n, i); } catch (e) { /* keep coercing */ }
    }
    return coerceSegments(node);
  };
  const prevCb = w.callback;
  w.callback = function () {
    coerceSegments(node);
    return prevCb?.apply(this, arguments);
  };
  coerceSegments(node);
}

// Queueing executes the full workflow. Only one controller can own it.
let live = null;
let armed = null;

function paint(ctrl, message) {
  const ui = ctrl._h3mc;
  if (!ui || ui.removed) return;
  const { meta, chainBtn } = ui;
  const run = live?.ctrl === ctrl ? live : null;
  chainBtn.textContent = run?.chaining ? "Stop" : "Chain";
  chainBtn.classList.toggle("on", !!run?.chaining);
  if (message) {
    meta.textContent = message;
    return;
  }
  const pair = findPair(ctrl);
  if (!pair) {
    meta.textContent = "Group Chain with exactly one Load and one Save.";
    return;
  }
  const slots = `Load ${readClip(pair.load)} / Save ${readClip(pair.save)}`;
  const note = run?.note ? ` · ${run.note}` : "";
  meta.textContent = (run?.chaining
    ? `Chaining  ${slots}${run.remaining ? ` · ${run.remaining} left` : ""}`
    : slots) + note;
}

function finish(run, message) {
  if (live !== run) return;
  live = null;
  paint(run.ctrl, message);
}

function disarm() {
  if (!armed) return;
  const { ctrl, timer } = armed;
  armed = null;
  clearTimeout(timer);
  ctrl._h3mc.clearBtn.textContent = "Clear latents";
  paint(ctrl);
}

function canSetSlots(run) {
  return [run.load, run.save].every((n) => clipWidget(n) && !linked(n, "clip_index"));
}

function checkPair(run) {
  const pair = findPair(run.ctrl);
  if (live !== run || !pair || pair.load !== run.load || pair.save !== run.save
      || !allNodes().includes(run.ctrl)
      || readClip(run.load) !== run.a || readClip(run.save) !== run.b
      || widgetValue(run.load, "latent_path") !== run.path
      || widgetValue(run.load, "folder") !== run.folder) {
    throw Error("Chain stopped: workflow or slots changed.");
  }
  if (run.chaining && !canSetSlots(run)) throw Error("Keep clip_index as a widget on Load and Save.");
  if (run.chaining && run.a === 0 && run.b <= 1) loadTarget(run);
}

function setSlots(run, a, b) {
  if (a > MAX || b > MAX) throw Error(`Reached clip limit (${MAX}).`);
  if (!canSetSlots(run)) throw Error("Keep clip_index as a widget on Load and Save.");
  writeClip(run.load, a);
  writeClip(run.save, b);
  run.a = a;
  run.b = b;
  app.graph?.setDirtyCanvas?.(true, true);
  paint(run.ctrl);
}

// ComfyUI runs the outputs that are fine and lists the ones it dropped.
// A dropped Save means no latent for the next clip to continue from.
function saveDropped(run, prompt, errors) {
  return Object.values(errors || {}).some((e) => (e?.dependent_outputs || []).some((id) =>
    prompt?.output?.[id]?.class_type === SAVE
      && String(id).split(":").pop() === String(run.save.id)));
}

// The installed app returns a boolean and promptQueued has a requestId,
// not a prompt_id. QueueSubmission forwards queueNodeIds by identity.
// An empty list keeps before/afterQueued in full-graph mode; strip it
// before HTTP (the server treats [] as *no* outputs). Never claim the
// next global queue/start event: other extensions can submit concurrently.
// The boolean is also false when the prompt was accepted but some other
// output in the workflow has an error, so only a missing id is a refusal.
async function submit(run) {
  const ticket = [];
  const original = api.queuePrompt;
  const own = Object.hasOwn(api, "queuePrompt");
  let id, dropped = false;
  run.note = "";
  function restore() {
    if (api.queuePrompt !== capture) return;
    if (own) api.queuePrompt = original;
    else delete api.queuePrompt;
  }
  async function capture(number, prompt, options, ...rest) {
    if (options?.partialExecutionTargets !== ticket) return original.apply(this, arguments);
    restore();
    checkPair(run);
    const result = await original.call(this, number, prompt,
      { ...options, partialExecutionTargets: undefined }, ...rest);
    id = result?.prompt_id;
    dropped = saveDropped(run, prompt, result?.node_errors);
    return result;
  }
  if (typeof original === "function") {
    run.restore = restore;
    api.queuePrompt = capture;
  }
  try {
    const result = await app.queuePrompt(0, 1, { queueNodeIds: ticket });
    if (dropped) throw Error("Save Latent can't run: a node it needs has an error.");
    if (result === false) {
      if (!id) throw Error("Prompt submission refused.");
      run.note = "another node has an error";
    }
    id ??= result?.prompt_id;
    if (typeof id !== "string" || !id) throw Error("Cannot identify submitted prompt. Chain stopped.");
    return id;
  } finally {
    restore();
    run.restore = null;
  }
}

async function queueOnce(run, advance) {
  const { a, b } = run;
  try {
    checkPair(run);
    if (app.queueSubmission?.processingQueue) throw Error("Queue busy. Try again.");
    if (advance) setSlots(run, a + 1, b + 1);
    // A cached graph can finish before the HTTP response or afterQueued.
    run.early = new Map();
    run.id = await submit(run);
    if (live !== run) return;
    if (run.note) paint(run.ctrl);
    const terminal = run.early.get(run.id);
    run.early = null;
    if (terminal) onTerminal(terminal, run.id);
  } catch (e) {
    if (live !== run) return;
    if (advance && run.early && canSetSlots(run)
        && readClip(run.load) === run.a && readClip(run.save) === run.b) {
      setSlots(run, a, b);
    }
    finish(run, e.message || "Queue failed.");
  }
}

function onTerminal(type, id) {
  const run = live;
  if (!run || !id) return;
  if (run.early) {
    if (!run.early.has(id)) run.early.set(id, type);
    return;
  }
  if (run.id !== id) return;
  run.id = null;
  if (type !== "execution_success") return finish(run, "Render failed or interrupted.");
  if (!run.chaining || (run.remaining > 0 && --run.remaining === 0)) return finish(run);
  void queueOnce(run, true);
}

for (const type of ["execution_success", "execution_error", "execution_interrupted"]) {
  api.addEventListener(type, (e) => onTerminal(type, e.detail?.prompt_id));
}

async function clearSlots(run, confirmation) {
  const { ctrl, load, save } = run;
  const body = loadTarget(run);
  if (confirmation?.ctrl === ctrl && confirmation.load === load && confirmation.save === save
      && confirmation.path === run.path && Date.now() < confirmation.expires) {
    const { removed } = await post("clear_latents", { ...body, confirm: confirmation.target });
    if (!Number.isSafeInteger(removed) || removed < 0) throw Error("Invalid Clear response.");
    finish(run, removed ? `Removed ${removed} numbered slot${removed === 1 ? "" : "s"}.`
      : "No numbered chain slots to remove.");
    return;
  }
  const { target } = await post("clear_target", body);
  checkPair(run);
  loadTarget(run);
  if (typeof target !== "string" || !target) throw Error("Invalid Load folder.");
  armed = { ctrl, load, save, path: run.path, target, expires: Date.now() + 8000,
    timer: setTimeout(disarm, 8000) };
  ctrl._h3mc.clearBtn.textContent = "Confirm Clear";
  finish(run, `Delete numbered slots in output/${target}?`);
}

async function action(ctrl, mode) {
  if (ctrl._h3mc.removed) return;
  if (live) {
    if (mode === "chain" && live.ctrl === ctrl && live.chaining) {
      live.chaining = false;
      if (!live.id && !live.early) finish(live); // cancel lookup immediately
      else paint(ctrl, "Stopped. Waiting for current render.");
    } else if (live.ctrl !== ctrl) paint(ctrl, "Another Chain controller is busy.");
    return;
  }
  const confirmation = armed;
  disarm();
  const pair = findPair(ctrl);
  if (!pair) return paint(ctrl);
  const run = { ctrl, ...pair, chaining: mode === "chain",
    a: readClip(pair.load), b: readClip(pair.save),
    path: widgetValue(pair.load, "latent_path"), folder: widgetValue(pair.load, "folder"),
    remaining: 0 };
  live = run;
  try {
    if (run.chaining) run.remaining = readSegments(ctrl);
    checkPair(run);
    paint(ctrl);
    if (mode === "clear") return await clearSlots(run, confirmation);
    if (mode === "reset") {
      setSlots(run, 0, 1);
      return finish(run);
    }
    let advance = mode !== "reroll";
    if (run.chaining && run.a === 0 && run.b <= 1) {
      const { exists } = await post("slot_exists", { ...loadTarget(run), clip_index: 1 });
      if (live !== run) return;
      if (typeof exists !== "boolean") throw Error("Cannot check clip 1. Chain stopped.");
      advance = exists;
    }
    await queueOnce(run, advance);
  } catch (e) {
    finish(run, `${mode === "clear" ? "Clear" : "Chain"} failed: ${e.message || e}`);
  }
}

app.registerExtension({
  name: "h3_motion_context.chain",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== CHAIN) return;
    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const r = onNodeCreated?.apply(this, arguments);
      wireSegments(this);
      injectCss();
      const root = document.createElement("div");
      root.className = "h3mc-chain";
      const row = document.createElement("div");
      row.className = "h3mc-chain-row";
      const row2 = document.createElement("div");
      row2.className = "h3mc-chain-row";
      const row3 = document.createElement("div");
      row3.className = "h3mc-chain-row";
      const approve = document.createElement("button");
      approve.textContent = "Approve";
      approve.title = "Keep this clip and make the next one.";
      const reroll = document.createElement("button");
      reroll.textContent = "Run/Re-roll";
      reroll.title = "Make the current clip again. Use this instead of ComfyUI's Run button.";
      const chainBtn = document.createElement("button");
      chainBtn.textContent = "Chain";
      chainBtn.title = "Keep making clips one after another, until segments is reached or you click Stop.";
      const resetBtn = document.createElement("button");
      resetBtn.textContent = "Reset";
      resetBtn.title = "Go back to the first clip. Nothing is deleted or run.";
      const clearBtn = document.createElement("button");
      clearBtn.textContent = "Clear latents";
      clearBtn.title = "Click twice to delete numbered saves in the displayed Load folder.";
      row.append(approve, reroll);
      row2.append(chainBtn, resetBtn);
      row3.append(clearBtn);
      const meta = document.createElement("div");
      meta.className = "h3mc-chain-meta";
      root.append(row, row2, row3, meta);
      swallow(root);
      this.addDOMWidget("h3mc_chain", "CHAIN", root, { serialize: false });
      this._h3mc = { meta, chainBtn, clearBtn };
      for (const [button, mode] of [[approve, "approve"], [reroll, "reroll"],
        [chainBtn, "chain"], [resetBtn, "reset"], [clearBtn, "clear"]]) {
        button.onclick = (e) => {
          e.stopPropagation();
          return action(this, mode);
        };
      }
      paint(this);
      this.setSize?.([270, 168]);
      return r;
    };
    const onAdded = nodeType.prototype.onAdded;
    nodeType.prototype.onAdded = function () {
      const r = onAdded?.apply(this, arguments);
      // Undo can reinsert the same instance. Restore the controls but
      // never resume a run or a pending Clear confirmation.
      if (this._h3mc?.removed) {
        this._h3mc.removed = false;
        paint(this);
      }
      return r;
    };
    const onRemoved = nodeType.prototype.onRemoved;
    nodeType.prototype.onRemoved = function () {
      if (this._h3mc) this._h3mc.removed = true;
      if (armed?.ctrl === this) disarm();
      if (live?.ctrl === this) {
        live.restore?.();
        live = null;
      }
      return onRemoved?.apply(this, arguments);
    };
    const onConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function () {
      const r = onConfigure?.apply(this, arguments);
      wireSegments(this);
      coerceSegments(this);
      return r;
    };
  },
});
