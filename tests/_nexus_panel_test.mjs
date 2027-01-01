// node tests/_nexus_panel_test.mjs [path to Edge or Chromium]
// Real DOM and Nexus modules, with ComfyUI's queue and HTTP API stubbed.
// No running ComfyUI, model files, network server or npm dependencies.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const browser = process.argv[2] || (process.platform === "win32"
  ? String.raw`C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe` : "chromium");
const web = (name) => readFileSync(new URL(`../web/h3_nexus${name}.js`, import.meta.url), "utf8");
const moduleURL = (code) => "data:text/javascript;base64," + Buffer.from(code).toString("base64");
const fileMenu = moduleURL(readFileSync(new URL("../web/h3_file_menu.js", import.meta.url), "utf8")
  .replace('import { api } from "../../scripts/api.js";', "const api = window.nexusApi;"));
const storyPanel = moduleURL(readFileSync(new URL("../web/h3_story_panel.js", import.meta.url), "utf8")
  .replace("./h3_file_menu.js", fileMenu)
  .replace('import { api } from "../../scripts/api.js";', "const api = window.nexusApi;"));
const panel = web("").replace('import { app } from "../../scripts/app.js";', "")
  .replace('import { api } from "../../scripts/api.js";', "")
  .replace("./h3_file_menu.js", fileMenu)
  .replace("./h3_story_panel.js", storyPanel)
  .replace("./h3_nexus_help.js", moduleURL(web("_help")))
  .replace("./h3_nexus_lyrics.js", moduleURL(web("_lyrics")))
  .replace("./h3_voice_saver.js", moduleURL(readFileSync(new URL("../web/h3_voice_saver.js", import.meta.url), "utf8")))
  .replace("./h3_nexus_viewer.js", moduleURL(web("_viewer").replace(
    'import { api } from "../../scripts/api.js";', "const api = window.nexusApi;").replace("./h3_run_watch.js",
    moduleURL(readFileSync(new URL("../web/h3_run_watch.js", import.meta.url), "utf8")
      .replace('import { api } from "../../scripts/api.js";', "const api = window.nexusApi;")))));

async function test(app, api) {
  const check = (ok, msg) => { if (!ok) throw Error(msg); };
  const tick = () => new Promise((resolve) => setTimeout(resolve, 10));
  const nodes = [], queue = [], calls = [];
  const type = "MiniMaxH3MotionContextNexus";
  const emit = (name, detail) => api.dispatchEvent(new CustomEvent(name, { detail }));
  const spec = {
    modes: ["t2v", "ref", "i2v"], memory: { detected: "24" },
    samplers: ["res_multistep", "euler", "res_2m"], schedulers: ["simple", "beta", "beta57"],
    model_patches: [{ id: "shift", customizable: true, label: "Shift", params: { video: 12, audio: 3 } },
      { id: "sparse", label: "Sparse Attention", node: "BlockSparseAttention", default_enabled: false,
        params: { method: "sol-attn", tau: 1.3, spark_keep: 20, extra_tokens: 256 },
        param_meta: {
          method: { type: "combo", label: "Method", options: ["sol-attn", "spark-attn"] },
          tau: { type: "float", label: "Tau", when: { method: "sol-attn" } },
          spark_keep: { type: "float", label: "Keep percent", when: { method: "spark-attn" } },
          extra_tokens: { type: "int", label: "Extra", when: { method: ["sol-attn", "sla"] } } } }],
  };
  // Nexus plugins as /models lists them (nexus_plugins.find)
  const G = "GeiruMotionContextAdapter";
  const plugins = [
    { node: "BrokenPlugin", name: "Broken one", icon: "", order: [], always_on: [], lock_when: {},
      touches: [], problem: "Broken one can't run as a Nexus plugin: it does not say what it touches." },
    { node: G, name: "Geiru protection", icon: "M8 1.8l5 2v4c0 3.2-2.2 5.4-5 6.4-2.8-1-5-3.2-5-6.4v-4z",
      order: ["degradation_protection", "block_mode", "blocks"], always_on: ["geiru_protection"],
      lock_when: { blocks: { block_mode: ["lighting blocks"] } },
      touches: ["attention", "noise", "latent", "upscale_head"], problem: "" },
    { node: "GuardTwo", name: "Zed guard", icon: "", order: [], always_on: [], lock_when: {},
      touches: ["upscale_head"], problem: "" },
  ];
  const schemas = {
    [G]: { node: G, installed: true, params: [
      { name: "blocks", label: "blocks", type: "string", default: "31-33, 36-44, 47", tooltip: "Which blocks" },
      { name: "block_mode", label: "block mode", type: "combo", options: ["lighting blocks", "custom blocks"], default: "lighting blocks" },
      { name: "degradation_protection", label: "degradation protection", type: "combo",
        options: ["Motion Context", "MC and Upscale", "Upscale Only"], default: "MC and Upscale" },
      { name: "source_clip", label: "source clip", type: "int", default: 1, min: 1, max: 99999 } ] },
    GuardTwo: { node: "GuardTwo", installed: true, params: [] },
  };
  const saved = [];
  const history = {};
  let progressNow = "", storyView = null, finishCaption, videos, picked = 1, finishStatus, sigmaAsk = "", chainVoices = [];
  api.apiURL = (path) => path;
  api.fetchApi = async (path, options = {}) => {
    const url = new URL(path, "https://example.invalid");
    const body = JSON.parse(options.body || "{}");
    calls.push([url.pathname, body]);
    let data = {};
    if (path === "/queue") {
      if (body.delete) {
        const i = queue.findIndex((item) => body.delete.includes(item[1]));
        if (i >= 0) queue.splice(i, 1);
      }
      data = { queue_pending: queue };
    } else if (path.endsWith("/llm/models") && window.ownSays) data = window.ownSays;
    else if (path.endsWith("/llm/models")) data = { models: [{ id: "a/one", note: "free, sees pictures", free: true, sees: true }, { id: "b/two", note: "text only", free: false, sees: false }] };
    else if (path.endsWith("/models")) data = { spec, plugins, refmods_ready: true, status: { loaded: true },
      loras: ["turbo.safetensors", "Style/Fine_Detail.safetensors", "Style/anime.safetensors"] };
    else if (url.pathname.endsWith("/patch_schema")) data = schemas[url.searchParams.get("node")] || { installed: false, params: [] };
    else if (path.endsWith("/presets/save")) saved.push(body.config);
    else if (url.pathname.startsWith("/history/")) data = history[url.pathname.slice(9)] ? { [url.pathname.slice(9)]: history[url.pathname.slice(9)] } : {};
    else if (url.pathname.endsWith("/chain")) data = { chain: url.searchParams.get("name"), clips: [1], voices: chainVoices };
    else if (url.pathname.endsWith("/has_sound")) data = { sound: !url.searchParams.get("name").includes("silent") };
    else if (url.pathname.endsWith("/voices/wave")) data = { duration: 5, peaks: Array(500).fill(0.5), play: { filename: "w.wav", subfolder: "", type: "temp" } };
    else if (path.endsWith("/voices/save")) {
      chainVoices = [...chainVoices.filter((v) => v.name !== body.name), { id: `v${chainVoices.length + 1}`, name: body.name, on: true, seconds: 2, from: body.from, play: { filename: "v.wav" } }];
      data = { chain: body.chain, voices: chainVoices };
    } else if (path.endsWith("/voices/edit")) {
      chainVoices = chainVoices.map((v) => (v.id === body.id ? { ...v, on: body.on ?? v.on, name: body.name ?? v.name } : v));
      data = { chain: body.chain, voices: chainVoices };
    } else if (path.endsWith("/voices/delete")) { chainVoices = chainVoices.filter((v) => v.id !== body.id); data = { chain: body.chain, voices: chainVoices }; }
    else if (url.pathname.endsWith("/takes")) data = {
      chain: url.searchParams.get("chain"), clip: 1, picked,
      takes: [1, 2].map((take) => ({ take, filename: `take${take}.mp4` })),
    };
    else if (path.endsWith("/takes/pick")) {
      picked = body.take;
      data = { picked };
    }
    else if (path.endsWith("/upscales/clear")) data = body.sure ? { removed: 3, locked: 0 } : { upscales: 3, bytes: 2.44e9 };
    else if (path.endsWith("/chain/clear")) data = { slots: 1, removed: 1, locked: 0 };
    else if (path.endsWith("/upscale_status")) data = picked === 2 && !finishStatus
      ? await new Promise((resolve) => { finishStatus = resolve; }) : videos || { clips: 0 };
    else if (path.endsWith("/upscale_delete_movie")) { data = { deleted: true }; if (videos?.videos) videos.videos.movie = null; }
    else if (path.endsWith("/upscale_redo")) { data = { reset: true }; delete videos?.videos?.clips?.[body.clip_index]; }
    else if (url.pathname.endsWith("/sigmas")) {
      sigmaAsk = url.search;
      data = { sigmas: [1, 0.97297, 0.92308, 0.8, 0] };
    }
    else if (path.endsWith("/tile_plan")) data = { error: "mock" };
    else if (path.endsWith("/presets")) data = [{ id: "p", name: "Demo", config: { crf: 21 } }];
    else if (path.endsWith("/llm")) data = { models: ["tiny.gguf"], mmproj: ["vision.gguf"] };
    else if (path.includes("/story/")) data = storyView;
    else if (path.endsWith("/caption")) data = await new Promise((resolve) => { finishCaption = resolve; });
    else if (path.endsWith("/llm/now")) data = { now: progressNow };
    else if (path.endsWith("/enhance")) data = { text: "New text", kind: "ref" };
    return { ok: true, json: async () => data };
  };
  let pause, omitHook = false;
  app.queuePrompt = async () => {
    if (pause) await pause;
    const graph = Object.fromEntries(nodes.map((n) => [n.id, {
      class_type: type, inputs: { nexus_ui: n.widget.getValue() },
    }]));
    queue.push([0, `q${queue.length}`, graph]);
    if (!omitHook) for (const node of nodes) node.widget.afterQueued();
    return true;
  };
  class Node {
    setSize() {}
    addDOMWidget(name, type, el, opts) {
      this.root = el;
      el.style.width = "1800px";
      el.style.height = "520px";
      document.body.append(el);
      return this.widget = { name, type, ...opts };
    }
    state() { return JSON.parse(this.widget.getValue()).execState; }
    field(sel) { return this.root.querySelector(sel); }
    change(sel, value) {
      const el = this.field(sel);
      el.value = value;
      el.dispatchEvent(new Event("change", { bubbles: true }));
    }
  }
  await app.extension.beforeRegisterNodeDef(Node, { name: type });
  for (let i = 1; i <= 2; i++) {
    const n = new Node();
    nodes.push(n);
    n.id = i;
    n.onNodeCreated();
    n.widget.setValue(JSON.stringify({ execState: {
      chain_folder: "My Movie", mode: "ref", refmods: [{name: "test"}],
      seed_control: "increment", token_budget: 60000, custom_budget: i === 2,
      patches: { shift: { custom: true } }, user_prompt: "Test",
    }, uiState: { open: { model: true, speed: true, presets: true, enhancer: true, video: true, midtab: "refs",
      [`plug_${G}`]: true, plug_BrokenPlugin: true, plug_GuardTwo: true } } }));
    n.onAdded();
  }
  await tick();
  const [a, b] = nodes;
  // plugins: one section each, after Speed and memory
  const plug = (n) => a.field(`[data-plugon="${n}"]`);
  const labels = [...a.root.querySelectorAll(".nx-sec-label")].map((el) => el.textContent);
  const at = labels.indexOf("Speed and memory");
  check(labels.slice(at + 1, at + 4).join() === "Broken one,Geiru protection,Zed guard",
    `plugin sections after Speed and memory, in name order: ${labels}`);
  check(plug("BrokenPlugin") && a.root.textContent.includes("does not say what it touches"), "a broken plugin says why");
  check(a.root.querySelector(`[data-sec="plug_${G}"] .nx-sec-ic svg path`)?.getAttribute("d")?.startsWith("M8 1.8"),
    "a plugin's own icon");
  plug(G).click();
  await tick();
  check(a.state().plugins[G].on === true, "plugin switched on");
  const blocks = () => a.field(`[data-pp="__plug:${G}"][data-pk="blocks"]`);
  const locked = () => a.root.querySelector(`[data-sec="plug_${G}"]`).parentElement.querySelector(".nx-locked input");
  check(!blocks() && locked()?.disabled && locked().value === "31-33, 36-44, 47", "blocks locked by lighting blocks");
  const order = [...a.root.querySelectorAll(`[data-pp="__plug:${G}"]`)].map((el) => el.dataset.pk);
  check(order[0] === "degradation_protection" && order[1] === "block_mode", `plugin's field order: ${order}`);
  a.change(`[data-pp="__plug:${G}"][data-pk="block_mode"]`, "custom blocks");
  check(blocks() && !locked(), "custom blocks unlocks the box");
  a.change(`[data-pp="__plug:${G}"][data-pk="blocks"]`, "1-2");
  a.change(`[data-pp="__plug:${G}"][data-pk="block_mode"]`, "lighting blocks");
  let vals = a.state().plugins[G].values;
  check(!("blocks" in vals) && vals.__kept_blocks === "1-2", "locking keeps the typed blocks aside");
  a.change(`[data-pp="__plug:${G}"][data-pk="block_mode"]`, "custom blocks");
  vals = a.state().plugins[G].values;
  check(vals.blocks === "1-2" && blocks().value === "1-2", "unlocking brings them back");
  // Sparse Attention shows the picked method's own settings
  a.field('[data-ptoggle="sparse"]').click();
  await tick();
  const sparse = () => [...a.root.querySelectorAll('[data-pp="sparse"]')].map((el) => el.dataset.pk).join();
  check(sparse() === "method,tau,extra_tokens", `Sol-Attn's settings: ${sparse()}`);
  a.change('[data-pp="sparse"][data-pk="method"]', "spark-attn");
  await tick();
  check(sparse() === "method,spark_keep" && a.field('[data-pk="spark_keep"]').value === "20", `Spark's settings: ${sparse()}`);
  a.change('[data-pk="spark_keep"]', "30");
  check(a.state().patches.sparse.method === "spark-attn" && a.state().patches.sparse.spark_keep === 30, "Spark saved");
  a.field('[data-ptoggle="sparse"]').click();
  await tick();
  // two upscale guards: warned in the section, and no run starts
  plug("GuardTwo").click();
  await tick();
  check(a.root.textContent.includes("Zed guard also guards the upscale"), "guard clash warned");
  a.field("[data-cb=reroll]").click();
  await tick();
  check(queue.length === 0 && a.root.textContent.includes("both guard the upscale"), "guard clash stops the run");
  plug("GuardTwo").click();
  // presets hold every plugin setting
  const name = a.field("[data-pname]");
  name.value = "With Geiru";
  name.dispatchEvent(new Event("input"));
  // Enter while picking a Japanese word is not Save
  const savedBefore = saved.length;
  name.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", isComposing: true, bubbles: true }));
  await tick();
  check(saved.length === savedBefore, "Enter inside a word being typed saves nothing");
  a.field("[data-psave]").click();
  await tick();
  const p = saved.at(-1)?.plugins?.[G];
  check(p?.on === true && p.values.blocks === "1-2" && p.values.degradation_protection === "MC and Upscale"
    && p.values.source_clip === 1, `preset holds the plugin: ${JSON.stringify(p)}`);
  // and a saved state keeps plugins, and drops what is not a plain value
  a.widget.setValue(JSON.stringify({ execState: { ...a.state(), plugins: { [G]: { on: true, values: { blocks: "3", bad: { x: 1 } } } } } }));
  check(a.state().plugins[G].values.blocks === "3" && !("bad" in a.state().plugins[G].values), "plugins survive a reload, cleaned");
  plug(G).click();
  await tick();
  check(a.state().token_budget === 74752 && b.state().token_budget === 60000, "auto vs manual budget");
  check(!a.field("[data-unload]").disabled, "loaded model status");
  const audio = a.field('[data-pk="audio"]');
  audio.focus(); audio.value = "7";
  a.field("[data-sec=look]").click();
  check(document.activeElement.dataset.pk === "audio" && document.activeElement.value === "7"
    && a.field('[data-pk="video"]').value === "12", "patch focus and draft isolation");
  a.field("[data-rmcop]").nextElementSibling.click();
  check(a.state().refmods[0].copies === 2, "RefMod stepper");
  // Chain/takes can respond several frames before the new upscale status.
  const rail = a.field(".nx-rail.right .nx-rail-scroll");
  rail.scrollTop = rail.scrollHeight;
  const finish = () => a.field('[data-useg="auto_upscale"]');
  const control = finish(), y = () => finish().getBoundingClientRect().top - rail.getBoundingClientRect().top;
  const before = y(), scroll = rail.scrollTop, bounds = rail.getBoundingClientRect();
  a.field('[data-take="2"]').click();
  check(y() === before && finish() === control, "preview leaves Finish in place");
  const after = rail.getBoundingClientRect();
  check(after.x === bounds.x && after.y === bounds.y,
    `preview moved Finish: ${bounds.x},${bounds.y} to ${after.x},${after.y}`);
  a.field("[data-lowcard] .nv-b.primary").click();
  await tick();
  check(finishStatus && picked === 2, "Use take awaits new upscale status");
  check(y() === before && rail.scrollTop === scroll && finish() === control,
    `Finish shifted during take switch: ${before} to ${y()}, scroll ${scroll} to ${rail.scrollTop}`);
  finishStatus({ clips: 1, states: [{ clip: 1, state: "new" }] });
  await tick();
  check(y() === before && rail.scrollTop === scroll && finish() === control
    && a.field("[data-upmain]").textContent.trim() === "Upscale clip 1", "Finish updates in place after pick");
  a.field("[data-cb=clear]").click();
  for (const [typed, folder] of [["\u30c6\u30b9\u30c8", "\u30c6\u30b9\u30c8"], ["\u6771\u4eac/\u591c 2", "\u6771\u4eac/\u591c_2"], ["e\u0301te\u0301", "\u00e9t\u00e9"], ["\u0939\u093f\u0928\u094d\u0926\u0940", "\u0939\u093f\u0928\u094d\u0926\u0940"], ["a<b>|?*c", "a_b____c"], ["../x", "x"]]) {
    a.change("[data-c=chain_folder]", typed);
    check(a.state().chain_folder === folder, `chain name ${typed}: ${a.state().chain_folder}`);
  }
  a.change("[data-c=chain_folder]", "Scene A");
  a.field("[data-cb=clear]").click();
  a.change("[data-c=chain_folder]", "Scene B");
  a.field("[data-cb=clear]").click();
  check(!calls.some(([path]) => path.endsWith("/chain/clear")), "old confirmation invalidated");
  a.field("[data-cb=clear]").click();
  await tick();
  check(calls.filter(([path]) => path.endsWith("/chain/clear")).map(([, data]) => data.chain).join() === "Scene_B", "confirmed folder");
  const upButton = () => a.field("[data-cb=clearup]"), upCalls = () => calls.filter(([path]) => path.endsWith("/upscales/clear")).map(([, data]) => data);
  const stopAt = a.field("[data-stopnow]").getBoundingClientRect(), latAt = a.field("[data-cb=clear]").getBoundingClientRect(), upAt = upButton().getBoundingClientRect();
  check(upAt.top === latAt.top && upAt.left > latAt.left && stopAt.top > latAt.top && stopAt.left === latAt.left && Math.abs(stopAt.right - upAt.right) < 1, "Clear upscales right of Clear latents, Stop full width below");
  upButton().click();
  await tick();
  check(/Sure/.test(upButton().textContent) && upCalls().length === 1 && !upCalls()[0].sure, "Clear upscales asks first");
  a.change("[data-c=chain_folder]", "Scene A");
  check(!/Sure/.test(upButton().textContent), "another chain asks again");
  a.change("[data-c=chain_folder]", "Scene B");
  upButton().click(); await tick();
  upButton().click(); await tick();
  check(upCalls().at(-1).sure === true && upCalls().at(-1).chain === "Scene_B" && !/Sure/.test(upButton().textContent), "Clear upscales on the second click");
  a.field("[data-pload]").click();
  await tick();
  const qualities = calls.filter(([p]) => p.endsWith("/upscale_status")).map(([, data]) => data.mp4.crf);
  check(qualities.includes(21), `preset refresh: ${a.state().crf}, ${qualities}, ${window.failure}`);
  const quality = a.field("[data-un=crf]");
  quality.nextElementSibling.dispatchEvent(new PointerEvent("pointerdown", { button: 0 }));
  check(a.state().crf === 22 && quality.isConnected, "adjust in place until release");
  window.dispatchEvent(new PointerEvent("pointerup"));
  await tick();
  check(calls.filter(([p, d]) => p.endsWith("/upscale_status") && d.mp4.crf === 22).length === 1,
    "one status refresh on release");
  a.change("[data-lf=model]", "tiny.gguf");
  a.field("[data-enhgo]").click();
  await tick();
  const actions = calls.filter(([path, data]) => path.endsWith("/enhance") || (path.endsWith("/prefs") && data.llm));
  check(actions.length === 2 && actions[0][1].llm.model === "tiny.gguf" && a.state().enhanced === "New text", "save before enhance");
  a.field("[data-cb=approve]").click();
  await tick();
  check(a.state().clip_index === 2 && a.state().seed === 1 && b.state().seed === 0, "Approve and skipped seed");
  b.field("[data-cb=reroll]").click();
  await tick();
  check(queue.length === 2 && b.state().seed === 1 && a.state().seed === 1, "separate submissions");
  const owner = JSON.parse(queue[0][2][1].inputs.nexus_ui);
  emit("h3mc-nexus/status", { stage: "started", io_id: owner.io_id, request_id: owner.job.request_id, prompt_id: "q0" });
  emit("execution_success", { prompt_id: "unrelated" });
  check(a.field("[data-cb=reroll]").disabled && b.field("[data-cb=reroll]").disabled, "ignore foreign completion");
  b.field("[data-stopnow]").click();
  await tick();
  check(queue.length === 1 && queue[0][1] === "q0", "only remove B from queue");
  a.field("[data-stopnow]").click();
  await tick();
  check(calls.some(([p, d]) => p === "/interrupt" && d.prompt_id === "q0"), "only interrupt A");
  emit("execution_interrupted", { prompt_id: "q0" });
  check(!a.field("[data-cb=reroll]").disabled && !b.field("[data-cb=reroll]").disabled, "both released");
  queue.length = 0;
  let resume;
  pause = new Promise((resolve) => { resume = resolve; });
  omitHook = true;
  a.field("[data-cb=reroll]").click();
  b.field("[data-cb=reroll]").click();
  await tick();
  b.field("[data-stopnow]").click();
  resume();
  await tick();
  check(queue.length === 1 && a.state().seed === 2 && b.state().seed === 1, "cancel before submission and fallback seed");
  const next = JSON.parse(queue[0][2][1].inputs.nexus_ui);
  const ids = { io_id: next.io_id, request_id: next.job.request_id, prompt_id: "q0" };
  emit("h3mc-nexus/status", { stage: "started", ...ids });
  emit("h3mc-nexus/status", { stage: "clip", state: "done", ...ids });
  emit("execution_success", { prompt_id: "q0" });
  await tick();
  check(!a.field("[data-cb=reroll]").disabled && !b.field("[data-cb=reroll]").disabled, "release on success");
  // ComfyUI answers false for a run it accepted when some other output
  // has an error: keep tracking it, unless this node was the one dropped
  const normal = app.queuePrompt;
  let errors = { 9: { dependent_outputs: ["9"] } }, accept = true;
  const post = api.queuePrompt = async (number, prompt) => {
    if (!accept) throw Error("refused");
    queue.push([0, "qE", prompt.output]);
    return { prompt_id: "qE", node_errors: errors };
  };
  app.queuePrompt = async () => {
    const output = Object.fromEntries(nodes.map((n) => [n.id, { class_type: type, inputs: { nexus_ui: n.widget.getValue() } }]));
    try { await api.queuePrompt(0, { output }); } catch { /* ComfyUI shows its own message */ }
    return false;
  };
  const aText = () => a.root.textContent;
  queue.length = 0;
  a.field("[data-cb=chain]").click();
  await tick();
  check(queue.length === 1 && a.field("[data-cb=reroll]").disabled && !aText().includes("Could not queue"), "accepted run is tracked");
  {
    const s = JSON.parse(queue[0][2][1].inputs.nexus_ui);
    const r = { io_id: s.io_id, request_id: s.job.request_id, prompt_id: "qE" };
    emit("h3mc-nexus/status", { stage: "started", ...r });
    emit("h3mc-nexus/status", { stage: "clip", state: "done", ...r });
    emit("execution_success", { prompt_id: "qE" });
    await tick();
  }
  check(queue.length === 2, `the chain goes on to the next clip: ${queue.length}`);
  emit("execution_interrupted", { prompt_id: "qE" });
  errors = { 7: { dependent_outputs: ["1"] } };
  a.field("[data-cb=reroll]").click();
  await tick();
  check(!a.field("[data-cb=reroll]").disabled && aText().includes("This Nexus node can't run"), "dropped node frees the buttons");
  accept = false;
  a.field("[data-cb=reroll]").click();
  await tick();
  check(!a.field("[data-cb=reroll]").disabled && aText().includes("ComfyUI did not take the run"), "a real refusal still stops");
  check(api.queuePrompt === post, "ComfyUI's own function is put back");
  delete api.queuePrompt;
  app.queuePrompt = normal;
  queue.length = 0; queue.push([0, "q0", {}]);
  b.mode = 4;
  b.field("[data-cb=reroll]").click();
  await tick();
  check(queue.length === 1 && !b.field("[data-cb=reroll]").disabled, "bypassed node cannot get stuck");
  const frame = (name) => b.widget.setValue(JSON.stringify({ execState: { mode: "i2v", start_image: name } }));
  frame("first.png");
  b.change("[data-lf=mmproj]", "vision.gguf");
  b.field("[data-describe]").click();
  await tick();
  // how it is going shows by the button pressed and under Enhance, with a Stop
  const nowOf = () => [...b.root.querySelectorAll("[data-llmnow]")].map((el) => el.textContent);
  check(nowOf().length === 2 && nowOf().every((t) => /^Describing the first frame/.test(t))
    && b.field(".nx-noterow + .nx-now"), "a Describe says it is working, beside its button too");
  progressNow = "waiting for OpenRouter, 5 s";
  await new Promise((r) => setTimeout(r, 1100));
  check(nowOf().every((t) => t === "Describing the first frame (waiting for OpenRouter, 5 s)"), "and how it is going");
  b.field("[data-llmcancel]").click();
  await tick();
  check(calls.some(([p]) => p.endsWith("/llm/cancel")) && nowOf().every((t) => t === "Stopping...")
    && b.field("[data-llmcancel]").disabled, "Stop is passed on");
  check(finishCaption && calls.filter(([p]) => p.endsWith("/prefs")).at(-1)[1].llm.mmproj === "vision.gguf",
    "save vision settings before Describe");
  // your own server: its key goes straight to the server, never into the page's settings
  b.field("[data-llmown='1']").click();
  b.change("[data-lf=url]", "http://box:8080");
  b.change("[data-ln=max_tokens]", "8000");
  b.change("[data-lkey]", "sk-secret");
  await tick(); await tick();
  const saves = calls.filter(([p]) => p.endsWith("/prefs")).map(([, d]) => d);
  const keyAt = saves.findIndex((d) => d.llm?.api_key);
  check(saves[keyAt]?.llm.api_key === "sk-secret" && saves.slice(0, keyAt).at(-1)?.llm.url === "http://box:8080"
    && saves.slice(0, keyAt).at(-1)?.llm.max_tokens === 8000, "address and length are saved before the key");
  check(!saves.some((d, i) => i !== keyAt && JSON.stringify(d).includes("sk-secret"))
    && b.field("[data-lkey]").value === "" && !JSON.stringify(b.state()).includes("sk-secret"), "the key is not kept in the page");
  b.change("[data-ln=max_tokens]", "");
  // an online service: its own model, and your server's setup is left alone
  const llmNow = async () => { await new Promise((r) => setTimeout(r, 400)); return calls.filter(([p]) => p.endsWith("/prefs")).at(-1)[1].llm; };
  b.field("[data-llmown='online']").click();
  let L = await llmNow();
  check(L.online === true && L.own_server === true && L.url === "http://box:8080", "Online service keeps your own server's address");
  check(b.field("[data-llmown='online']").classList.contains("on") && !b.field("[data-llmown='1']").classList.contains("on")
    && !b.field("[data-lf=url]") && !b.field("[data-lf=service_url]"), "a named service has no address box");
  check(b.field("[data-lf=service]").options.length === 5 && /sent to this service/.test(b.field("[data-lf=service]").closest(".nx-field").parentElement.textContent),
    "five services, and it says what is sent");
  b.field("[data-svcmodels]").click();
  await tick(); await new Promise((r) => setTimeout(r, 400));
  check(calls.some(([p]) => p.endsWith("/llm/models")) && b.root.querySelectorAll("#nx-svc-models option").length === 2, "Find models fills the list");
  b.change("[data-lf=model_openrouter]", "a/one");
  check(/2 models found, 1 of them free/.test(b.field("[data-svcmsg]").textContent) && b.root.querySelector("#nx-svc-models option").label === "free, sees pictures"
    && /free\. It can see pictures/.test(b.field("[data-svcpick]").textContent), "the list says what is free and what can see");
  check(!b.field("[data-svcmix]"), "one model has no warning about mixing");
  b.change("[data-lf=model_openrouter]", "openrouter/free");
  check(/free one at random/.test(b.field("[data-svcmix]")?.textContent || ""), "the random free pick says so");
  b.change("[data-lf=model_openrouter]", "openrouter/auto");
  check(/picks one for every request/.test(b.field("[data-svcmix]")?.textContent || ""), "and the automatic one");
  b.change("[data-lf=model_openrouter]", "a/one");
  b.change("[data-ln=online_max_tokens]", "9000");
  // changed on a Story node: shown here, and never saved over with the old one
  const storyMod = await import(window.storyPanelUrl);
  let told = null;
  const dropLlm = storyMod.onLlm((p) => { told = p; });
  storyMod.shareLlm({ model_openrouter: "c/three", api_key: "sk-never" });
  await tick();
  check(b.field("[data-lf=model_openrouter]").value === "c/three" && !("api_key" in told), "a Story node's change shows in Nexus, without the key");
  b.change("[data-ln=online_max_tokens]", "9000");
  check((await llmNow()).model_openrouter === "c/three" && told.online_max_tokens === 9000, "both changes are kept, and the Story node hears Nexus's");
  dropLlm();
  b.change("[data-lf=service]", "claude");
  check(b.field("[data-lf=model_claude]").value === "" && !b.field("[data-lf=model_openrouter]")
    && !b.root.querySelectorAll("#nx-svc-models option").length, "each service has its own model and list");
  b.change("[data-lf=service]", "other");
  check(!!b.field("[data-lf=service_url]"), "Other asks for an address");
  b.field("[data-llmown='1']").click();
  L = await llmNow();
  check(L.online === false && L.own_server === true && L.model_openrouter === "c/three" && L.online_max_tokens === 9000 && !L.max_tokens
    && b.field("[data-lf=url]").value === "http://box:8080", "and back to your own server as it was");
  // which server: listed the way the online services are, Other to start with
  const kinds = () => [...b.field("[data-lf=own_kind]").options].map((o) => o.textContent).join("|");
  check(b.field("[data-lf=own_kind]").value === "other" && kinds() === "Basalt (fast)|Ollama (slow)|Other: llama-server, LM Studio, koboldcpp"
    && b.field("[data-lf=own_model]").tagName === "INPUT" && b.field("[data-svcmodels]").textContent === "Connect"
    && [...b.root.querySelectorAll("[data-llmown]")].map((x) => x.textContent.trim()).join("|") === "Nexus runs llama-server|My own server|Online service"
    && b.root.querySelector('[data-lpt="own_unload"]'), "My own server has a Server list, Other picked, and no Ollama choice beside it");
  // Ollama: the address, key and model of your own server, Connect and a list
  b.change("[data-lf=own_model]", "qwen:q8");
  window.ownSays = { service: "own", kind: "ollama", url: "http://box:11434", version: "0.40.26",
    models: [{ id: "qwen:q8", note: "loaded, 27B, Q8_0, 29 GB", loaded: true }, { id: "zeta:latest", note: "" }] };
  const listAsks = () => calls.filter(([p]) => p.endsWith("/llm/models")).length, listAsksBefore = listAsks();
  b.change("[data-lf=own_kind]", "ollama");
  await tick(); await new Promise((r) => setTimeout(r, 400));
  L = await llmNow();
  check(L.own_server === true && L.own_kind === "ollama" && L.online === false && L.own_model === "qwen:q8",
    "picking Ollama keeps your own server's model");
  check(b.field("[data-lf=own_model]").tagName === "SELECT" && b.field("[data-lf=own_model]").value === "qwen:q8"
    && !b.root.querySelector('[data-lpt="own_unload"]') && /Token/.test(b.field("[data-lkey]").closest(".nx-field").textContent)
    && /half Basalt's speed/.test(b.field("[data-lf=url]").closest(".nx-field").parentElement.textContent),
    "it has a token, a list of models, and says what it is");
  const pickable = () => [...b.field("[data-lf=own_model]").options].map((o) => o.textContent);
  check(listAsks() === listAsksBefore + 1 && b.field("[data-lf=url]").value === "http://box:11434"
    && b.field("[data-svcmsg]").textContent === "Connected to Ollama 0.40.26 at http://box:11434. It has 2 models.",
    "picking it connects by itself, and shows which Ollama and where");
  check(pickable().join("|") === "Pick a model|qwen:q8 \u00b7 loaded, 27B, Q8_0, 29 GB|zeta:latest"
    && b.field("[data-lf=own_model]").value === "qwen:q8" && !b.field("[data-svcgone]"), "its models fill the list, the saved one picked");
  b.change("[data-lf=url]", "box/api/tags");
  await tick(); await new Promise((r) => setTimeout(r, 400));
  check(listAsks() === listAsksBefore + 2 && b.field("[data-lf=url]").value === "http://box:11434", "a typed address connects by itself");
  b.change("[data-lf=own_model]", "zeta:latest");
  L = await llmNow();
  check(L.own_model === "zeta:latest" && L.url === "http://box:11434" && L.own_kind === "ollama", "the picked model and the address are saved");
  window.ownSays = { ...window.ownSays, models: [{ id: "qwen:q8", note: "" }] };
  b.field("[data-svcmodels]").click();
  await tick(); await new Promise((r) => setTimeout(r, 400));
  check(/zeta:latest is no longer on this server/.test(b.field("[data-svcgone]")?.textContent || "")
    && pickable().includes("zeta:latest (not on this server)") && b.field("[data-lf=own_model]").value === "zeta:latest",
    "a saved model that is gone is said, and kept until another is picked");
  b.change("[data-lkey]", "tok-secret");
  await tick(); await new Promise((r) => setTimeout(r, 400));
  check(calls.filter(([p]) => p.endsWith("/prefs")).some(([, d]) => d.llm?.api_key === "tok-secret")
    && !JSON.stringify(b.state()).includes("tok-secret") && !b.root.outerHTML.includes("tok-secret"), "the token goes the way the key does");
  // Basalt: Connect says what Story needs of how it was started, and it can be unloaded
  window.ownSays = { service: "own", kind: "basalt", url: "http://box:8080", version: "0.12.0", context: 32768, images: false,
    models: [{ id: "Qwen4-35B-A3B", note: "loaded, context 32768, text only", loaded: true }] };
  b.change("[data-lf=own_kind]", "basalt");
  await tick(); await new Promise((r) => setTimeout(r, 400));
  L = await llmNow();
  const msg = b.field("[data-svcmsg]")?.textContent || "";
  check(L.own_kind === "basalt" && L.url === "http://box:8080" && /^Connected to Basalt 0\.12\.0 at http:\/\/box:8080\. It has 1 model\./.test(msg)
    && /--vision dynamic/.test(msg) && !/--max-context/.test(msg) && b.root.querySelector('[data-lpt="own_unload"]')
    && /API key/.test(b.field("[data-lkey]").closest(".nx-field").textContent), "Basalt connects, says it can't see pictures, and can be unloaded");
  window.ownSays = null;
  b.change("[data-lf=own_kind]", "other");
  await tick(); await new Promise((r) => setTimeout(r, 400));
  L = await llmNow();
  check(L.own_server === true && L.own_kind === "other" && b.field("[data-lf=own_model]").tagName === "INPUT"
    && b.root.querySelector('[data-lpt="own_unload"]'), "Other is as it was");
  b.change("[data-lf=url]", "http://box:8080");
  b.change("[data-lf=own_model]", "");
  // Thinking: off to start with, on both kinds of server
  const think = () => b.field('[data-lpt="thinking"]').getAttribute("aria-pressed");
  check(think() === "false", "Thinking starts off");
  b.field('[data-lpt="thinking"]').click();
  b.field("[data-llmown='0']").click();
  check(think() === "true", "Thinking stays on with Nexus's own LLM");
  await new Promise((r) => setTimeout(r, 400));
  check(calls.filter(([p]) => p.endsWith("/prefs")).at(-1)[1].llm.thinking === true, "Thinking is saved");
  b.field('[data-lpt="thinking"]').click();
  frame("replacement.png");
  finishCaption({ text: "Description of the original frame" });
  await tick();
  check(!b.state().start_note && b.state().start_image === "replacement.png", "discard caption for a replaced frame");
  // Supply a real image to the browser without needing an encoded movie.
  const posters = [];
  const image = document.createElement("canvas");
  image.width = 640; image.height = 360;
  api.apiURL = (path) => {
    if (!path.includes("/upscale_frame?")) return path;
    const q = new URL(path, "https://example.invalid").searchParams;
    posters.push(q);
    const ctx = image.getContext("2d");
    ctx.fillStyle = q.get("v") === "movie:1" ? "red" : "blue";
    ctx.fillRect(0, 0, image.width, image.height);
    return image.toDataURL();
  };
  // Switching workflow tabs rebuilds the node: the run in flight carries
  // over to the new panel, clock and stages included.
  queue.length = 0;
  const rebuild = (old) => {
    const value = old.widget.getValue();
    old.onRemoved();
    old.root.remove();
    const n = new Node();
    n.id = old.id;
    nodes[nodes.indexOf(old)] = n;
    n.onNodeCreated();
    n.onAdded();
    n.widget.setValue(value);
    return n;
  };
  let c = nodes[0];
  c.field("[data-cb=reroll]").click();
  await tick();
  const sent = JSON.parse(queue[0][2][c.id].inputs.nexus_ui);
  const run = { io_id: sent.io_id, request_id: sent.job.request_id, prompt_id: queue[0][1] };
  emit("h3mc-nexus/status", { stage: "started", ...run });
  emit("h3mc-nexus/status", { stage: "sample", state: "live", note: "3 of 8", ...run });
  await tick(); await tick();
  const clockBefore = c.field("[data-timer]").textContent;
  c = rebuild(c);
  await tick();
  check(c.field("[data-timer]").classList.contains("running") && c.field("[data-timer]").textContent !== "00:00:000"
    && c.field("[data-timer]").textContent >= clockBefore, `clock carries on: ${clockBefore} then ${c.field("[data-timer]").textContent}`);
  check(c.root.querySelector(".nx-stagebox.live")?.textContent.includes("3 of 8"), "the live stage carries over");
  check(c.field("[data-cb=reroll]").disabled, "still running after the rebuild");
  emit("h3mc-nexus/status", { stage: "clip", state: "done", ...run });
  emit("execution_success", { prompt_id: run.prompt_id });
  await tick();
  check(!c.field("[data-cb=reroll]").disabled && !c.field("[data-timer]").classList.contains("running"),
    "the rebuilt panel finishes the run");
  // the run ends while no panel is listening: its result waits, and the
  // end of the prompt is read from ComfyUI's history
  queue.length = 0;
  c.field("[data-cb=reroll]").click();
  await tick();
  const sent2 = JSON.parse(queue[0][2][c.id].inputs.nexus_ui);
  const run2 = { io_id: sent2.io_id, request_id: sent2.job.request_id, prompt_id: queue[0][1] };
  emit("h3mc-nexus/status", { stage: "started", ...run2 });
  const value = c.widget.getValue();
  c.onRemoved(); c.root.remove();
  emit("h3mc-nexus/status", { stage: "clip", state: "done", ...run2 });
  emit("execution_success", { prompt_id: run2.prompt_id });
  queue.length = 0;
  history[run2.prompt_id] = { status: { status_str: "success", completed: true } };
  const d = new Node();
  d.id = c.id; nodes[nodes.indexOf(c)] = d;
  d.onNodeCreated(); d.onAdded(); d.widget.setValue(value);
  await tick(); await tick();
  check(!d.field("[data-cb=reroll]").disabled && !d.field("[data-timer]").classList.contains("running"),
    "a run that ended during the switch is settled from the history");
  // after a page reload nothing is handed over: the run is found in
  // ComfyUI's queue by the node's io_id
  const io = JSON.parse(d.widget.getValue()).io_id;
  queue.length = 0;
  queue.push([0, "qR", { [d.id]: { class_type: type, inputs: { nexus_ui: JSON.stringify({
    io_id: io, queued_by: io, job: { kind: "clip", clip: 1, request_id: "r9" } }) } } }]);
  const reload = d.widget.getValue();
  d.onRemoved(); d.root.remove();
  const e = new Node();
  e.id = d.id; nodes[nodes.indexOf(d)] = e;
  e.onNodeCreated(); e.onAdded(); e.widget.setValue(reload);
  await tick(); await tick();
  check(e.field("[data-cb=reroll]").disabled, "a reload finds this node's run waiting in the queue");
  emit("h3mc-nexus/status", { stage: "started", io_id: io, request_id: "r9", prompt_id: "qR" });
  await tick();
  check(e.field("[data-timer]").classList.contains("running"), "and follows it once it starts");
  queue.length = 0;
  emit("h3mc-nexus/status", { stage: "clip", state: "done", io_id: io, request_id: "r9", prompt_id: "qR" });
  emit("execution_success", { prompt_id: "qR" });
  await tick();
  check(!e.field("[data-cb=reroll]").disabled, "and finishes it");
  // coming back to the browser: both players check their files again,
  // not during a run, not twice in a row
  const looks = () => calls.filter(([p]) => p.endsWith("/upscale_status")).length;
  let n0 = looks();
  window.dispatchEvent(new Event("focus"));
  await tick();
  check(looks() === n0 + nodes.filter((n) => n.root.isConnected).length, `focus re-reads the upscale status: ${n0} to ${looks()}`);
  n0 = looks();
  window.dispatchEvent(new Event("focus"));
  await tick();
  check(looks() === n0, "a second focus right after does not read again");
  const viewer = createUpViewer({ chain: () => "Nexus/demo", out: () => "Nexus/custom" });
  videos = { clips: 1, videos: { clips: { 1: { filename: "one.mp4", v: 1 } } } };
  await viewer.refresh();
  check(viewer.showing() === 1, "show existing upscale");
  const original = viewer.player.current();
  await viewer.refresh();
  check(viewer.player.current() === original, "preserve unchanged playback");
  videos = null;
  await viewer.refresh();
  check(viewer.showing() === null && !viewer.player.current(), "clear a missing upscale");
  videos = { clips: 0, videos: { movie: { filename: "movie.mov", fps: 24, v: "movie:1" } } };
  const poster = () => viewer.root.querySelector('[data-w="movie"] .nv-uimg')?.style.backgroundImage;
  await viewer.refresh();
  await tick();
  const first = poster();
  check(first?.includes("data:image/jpeg") && posters[0].get("which") === "movie"
    && posters[0].get("chain_folder") === "Nexus/demo" && posters[0].get("output_folder") === "Nexus/custom",
    "movie gets its own thumbnail even without clip tiles");
  await viewer.refresh();
  await tick();
  check(posters.length === 1 && poster() === first, "reuse unchanged movie thumbnail");
  videos.videos.movie.v = "movie:2";
  await viewer.refresh();
  await tick();
  check(posters.length === 2 && poster()?.includes("data:image/jpeg") && poster() !== first,
    "replace thumbnail after movie rebuild");
  // the X on a tile deletes: asks once, then the movie or that clip's upscale
  videos = { clips: 1, states: [{ clip: 1, state: "done" }], videos: {
    movie: { filename: "movie.mov", fps: 24, v: "movie:3" }, clips: { 1: { filename: "one.mp4", v: 1 } } } };
  await viewer.refresh();
  await tick();
  const x = (w) => viewer.root.querySelector(`[data-w="${w}"] .nv-tx`);
  check(x("movie") && x(1), "movie and upscaled clip tiles have a delete X");
  x("movie").click();
  await tick();
  check(!calls.some(([p]) => p.endsWith("/upscale_delete_movie")), "the first click only asks");
  x("movie").click();
  await new Promise((r) => setTimeout(r, 250));   // the player lets go of the file first
  const del = calls.find(([p]) => p.endsWith("/upscale_delete_movie"));
  check(del && del[1].chain_folder === "Nexus/demo" && del[1].output_folder === "Nexus/custom", "the second click deletes the movie");
  check(!viewer.root.querySelector('[data-w="movie"] .nv-tx') && viewer.status()?.videos?.clips?.[1], "the movie is gone, clip 1 stays");
  x(1).click(); x(1).click();
  await new Promise((r) => setTimeout(r, 250));
  check(calls.find(([p]) => p.endsWith("/upscale_redo"))?.[1].clip_index === 1, "the clip X deletes that clip's upscale");
  const busyViewer = createUpViewer({ chain: () => "Nexus/demo", out: () => "Nexus/custom", busy: () => true });
  videos = { clips: 1, states: [{ clip: 1, state: "done" }], videos: { clips: { 1: { filename: "one.mp4", v: 1 } } } };
  await busyViewer.refresh();
  const redos = calls.filter(([p]) => p.endsWith("/upscale_redo")).length;
  const bx = busyViewer.root.querySelector('[data-w="1"] .nv-tx');
  bx.click(); bx.click();
  await tick();
  check(calls.filter(([p]) => p.endsWith("/upscale_redo")).length === redos, "no delete during a run");
  busyViewer.destroy();
  viewer.destroy();
  // ---- Story: the same panel as the Story node's, on Nexus's settings ----
  const SV = { chain: "demo", kind: "chain", plan: "TITLE: Demo", planned: 2, beats: [{ n: 1, text: "She sits.", locked: false }],
    clips: [{ clip: 1, prompt: "Clip one.", beat: "She sits.", lines: [], waiting: [], note: "", rendered: true }],
    run_clip: 1, next_write: 2, note: "", refs: [], mode: "ref", timing: { frames: 124, fps: 24, held: 22, trim: 0, unread: [], words: [12, 10] } };
  storyView = SV;
  const sn = new Node();
  nodes.length = 0; nodes.push(sn);
  sn.id = 9; sn.onNodeCreated();
  const n1 = calls.length;
  sn.widget.setValue(JSON.stringify({ io_id: "story-io", execState: { chain_folder: "demo", mode: "ref", clip_index: 1, segments: 0,
    ref_images: [{ name: "a.png", role: "scene" }, { name: "sub/it's \"b\".png" }], ref_videos: [{ name: "v.mp4" }], enhanced_versions: ["kept"], story: { clips: 2, idea: 7 } } }));
  sn.onAdded();
  await new Promise((r) => setTimeout(r, 700));
  check(sn.state().prompt_mode === "single" && !sn.field("[data-single]").hidden && sn.field("[data-story]").hidden, "Single clip to start with");
  // tiles show small copies, never the full-size file
  const tiles = [...sn.root.querySelectorAll(".nx-ref .nx-thumb")];
  const shows = tiles.map((t) => new URL(t.style.backgroundImage.slice(5, -2), "https://example.invalid"));
  check(shows.length === 3 && shows.every((u) => u.pathname.endsWith("/nexus/thumb")), "reference tiles ask for small copies");
  check(shows[1].searchParams.get("name") === "sub/it's \"b\".png" && shows[2].searchParams.get("name") === "v.mp4", "and name their file");
  check(!sn.root.querySelector(".nx-ref video"), "no video player in a tile");
  tiles[0].click();
  const peek = document.querySelector('img[src*="/view?"]');
  check(!!peek, "a closer look is the original");
  document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  peek.closest(".h3nx")?.remove();
  check(sn.state().story.clips === 2 && sn.state().story.idea === "", "story settings are checked on the way in");
  check(!calls.slice(n1).some(([p]) => p.includes("/story/")), "Single clip never asks for a story");
  check(!sn.field(".nx-strip").textContent.includes("Story"), "no Story step in Single clip");
  sn.field('[data-pm="story"]').click();
  await new Promise((r) => setTimeout(r, 400));
  const asked = calls.filter(([p]) => p.endsWith("/story/state"));
  check(asked.length && asked.at(-1)[1].nexus.ref_images[0].role === "scene" && asked.at(-1)[1].node === "story-io"
    && Array.isArray(asked.at(-1)[1].nexus.refmod_info), "Story is asked with Nexus's settings");
  check(!sn.field("[data-story]").hidden && sn.field("[data-single]").hidden && sn.root.querySelectorAll(".st-clip").length === 1
    && sn.field(".nx-strip").textContent.includes("Story"), "Story shown in its place");
  check(!sn.field('.h3st [data-sec="refs"]') && !sn.field('.h3st [data-sec="llm"]'), "Nexus's own references and LLM setup are used");
  const idea = sn.field('.h3st [data-k="idea"]');
  idea.value = "A heist"; idea.dispatchEvent(new Event("input"));
  check(sn.state().story.idea === "A heist" && sn.state().enhanced_versions[0] === "kept", "saved with the workflow, nothing else lost");
  api.dispatchEvent(new CustomEvent("h3mc-story/update", { detail: { node: "story-io", view: { ...SV, note: "Told by io id" } } }));
  await tick();
  check(sn.field(".h3st [data-status]").textContent.includes("Told by io id"), "messages reach the panel");
  // Chain stops at the story's last clip
  sn.field('[data-cb="chain"]').click();
  await new Promise((r) => setTimeout(r, 60));
  check(sn.state().clip_index === 2 && queue.length, "Chain moves on to clip 2");
  await new Promise((r) => setTimeout(r, 300));
  check(sn.field('.h3st [data-act="write"]').disabled && sn.field('[data-pm="single"]').disabled, "locked while a run is on");
  const jobUi = JSON.parse(queue.at(-1)[2][9].inputs.nexus_ui), had = queue.length;
  emit("execution_start", { prompt_id: queue.at(-1)[1] });
  emit("h3mc-nexus/status", { io_id: "story-io", stage: "started", request_id: jobUi.job.request_id, prompt_id: queue.at(-1)[1] });
  emit("h3mc-nexus/status", { io_id: "story-io", stage: "story", state: "live", note: "Planning the story", request_id: jobUi.job.request_id, prompt_id: queue.at(-1)[1] });
  check(sn.field(".nx-strip").textContent.includes("Planning the story"), "the strip shows what the LLM is doing");
  emit("h3mc-nexus/status", { io_id: "story-io", stage: "clip", state: "done", request_id: jobUi.job.request_id, prompt_id: queue.at(-1)[1],
    result: { clip: 2, chain: "demo", filename: "t.mp4", subfolder: "", type: "output", frames: 85, seconds: 3.5, take: 1, total: 9 } });
  emit("execution_success", { prompt_id: queue.at(-1)[1] });
  await new Promise((r) => setTimeout(r, 500));
  check(queue.length === had && sn.state().clip_index === 2 && sn.field("[data-ctl]").textContent.includes("the story's last one"),
    "Chain stops at the story's last clip");
  // Start over goes back to clip 1, where the new film starts
  window.confirm = () => { throw Error("a popup leaves full screen"); };
  const n2 = calls.length;
  const overBtn = sn.field('.h3st [data-act="over"]');
  overBtn.click(); await tick();
  check(overBtn.textContent.includes("Click again") && overBtn.classList.contains("sure")
    && !calls.some(([path]) => path.endsWith("/start_over")), "Start over asks in the button");
  overBtn.click();
  check(overBtn.textContent === "Start over" && !overBtn.classList.contains("sure"), "and is itself again after");
  await new Promise((r) => setTimeout(r, 200));
  const overs = calls.slice(n2).filter(([p]) => p.endsWith("/story/start_over"));
  check(sn.state().clip_index === 1 && overs.at(-1)?.[1].nexus.clip_index === 1, "Start over goes back to clip 1");
  // ---- one look for the Nexus and Story nodes ----
  const heard = [];
  const drop = onLook((p) => heard.push(p.look));
  sn.root.querySelector('.nx-head [data-look="cyber"]').click();
  check(sn.root.dataset.look === "cyber" && heard.at(-1) === "cyber", "the Story nodes hear of a look picked in Nexus");
  shareLook({ look: "mint", themes: [] });
  check(sn.root.dataset.look === "mint" && sn.root.querySelector('.nx-head [data-look="mint"]').classList.contains("on"), "Nexus wears a look picked on a Story node");
  drop();
  // ---- custom sigmas ----
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const f = (q) => sn.field(q);
  if (!f("[data-sigtog]") && !f('[data-more="clip"]')) f('[data-sec="clip"]').click();
  if (!f("[data-sigtog]")) f('[data-more="clip"]').click();
  check(f("[data-sigtog]") && !f("[data-sigmas]") && !f('[data-c="steps"]').disabled, "custom sigmas is off to start with");
  f("[data-sigtog]").click();
  await wait(100);
  check(f("[data-sigmas]").value === "1, 0.97297, 0.92308, 0.8, 0", "switched on empty: filled from the scheduler");
  check(sigmaAsk.includes("scheduler=simple") && sigmaAsk.includes(`steps=${sn.state().steps}`) && sigmaAsk.includes("shift=12")
    && f("[data-sigfill]").textContent.includes(`simple, ${sn.state().steps} steps`), "asked with this setup");
  check(f('[data-c="steps"]').disabled && f('[data-c="steps"]').value === "4" && f('[data-c="scheduler"]').disabled
    && !f('[data-c="sampler_name"]').disabled, "the list replaces Steps and Scheduler, not the sampler");
  const typed = (text) => { const el = f("[data-sigmas]"); el.value = text; el.dispatchEvent(new Event("input")); return f("[data-signote]"); };
  check(typed("1 0.5").textContent.includes("2 steps, 1 down to 0 (the 0") && f("[data-signote]").className === "nx-note"
    && f('[data-c="steps"]').value === "2" && f('[data-sec="clip"] .nx-sec-sum').textContent.includes("2 steps"), "the line follows the typing");
  check(typed("1, 0.5, 0.7").textContent.includes("0.7 comes after 0.5") && f("[data-signote]").className === "nx-warn", "a number going up is named");
  check(typed("1, 1.5x").textContent.includes('"1.5x" is not a number') && typed("1.5").textContent.includes("above 1")
    && typed("").textContent.includes("empty") && typed("0.6, 0").textContent.includes("starts below 1"), "the other problems are said");
  typed("1, 0.4, 0");
  check(sn.state().custom_sigmas === true && sn.state().sigmas === "1, 0.4, 0", "saved with the workflow");
  f("[data-sigtog]").click();
  check(!f("[data-sigmas]") && !f('[data-c="steps"]').disabled && f('[data-c="steps"]').value === String(sn.state().steps)
    && sn.state().sigmas === "1, 0.4, 0", "off: Steps is back and the list is kept");
  f("[data-sigtog]").click();
  await wait(60);
  check(f("[data-sigmas]").value === "1, 0.4, 0", "on again: the list is as it was left");
  f("[data-sigtog]").click();
  // ---- low-res video quality ----
  if (!f("[data-un=lr_crf]")) f('[data-sec="video"]').click();
  check(f("[data-un=lr_crf]")?.value === "16" && sn.state().lr_crf === 16, "low-res quality starts at 16");
  for (const [text, want] of [["11", 11], ["99", 51]]) {
    const el = f("[data-un=lr_crf]");
    el.value = text; el.dispatchEvent(new Event("change"));
    check(sn.state().lr_crf === want && sn.state().crf !== want, `low-res quality ${text} saved as ${want}, the upscale's left alone`);
  }
  // ---- LoRAs: type to search ----
  if (!f("[data-ladd]")) f('[data-sec="loras"]').click();
  f("[data-ladd]").click();
  const hitNames = () => [...sn.root.querySelectorAll("[data-lhit]")].map((b) => b.dataset.lhit);
  const search = (q) => { const el = f("[data-lfind]"); el.value = q; el.dispatchEvent(new Event("input")); };
  const press = (key) => f("[data-lfind]").dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }));
  check(f("[data-lfind]") && hitNames().length === 3, `Add LoRA opens the list: ${hitNames()}`);
  search("DETAIL style");
  check(hitNames().join() === "Style/Fine_Detail.safetensors", `every word, any order, any case, folders too: ${hitNames()}`);
  sn.widget.setValue(sn.widget.getValue ? sn.widget.getValue() : JSON.stringify({ execState: JSON.parse(JSON.stringify(sn.state())) }));
  await wait(50);
  if (f("[data-lfind]")) check(f("[data-lfind]").value === "DETAIL style" && hitNames().length === 1, "a redraw keeps the search");
  else { f("[data-lname='0']").click(); }
  search("safetensors"); press("ArrowDown"); press("Enter");
  check(sn.state().loras[0].name === "Style/Fine_Detail.safetensors" && !f("[data-lfind]")
    && f("[data-lname='0']").textContent.includes("Fine_Detail"), `arrow and Enter pick: ${sn.state().loras[0].name}`);
  check(!f("[data-lcivit='0']").disabled, "CivitAI follows the pick");
  f("[data-lname='0']").click(); search("zzz");
  check(!hitNames().length && f("[data-lhits]").textContent.includes("No LoRA matches"), "no match is said");
  f("[data-lname='0']").click();
  check(!f("[data-lfind]") && sn.state().loras[0].name === "Style/Fine_Detail.safetensors", "clicking the name again keeps the pick");
  f("[data-lname='0']").click(); f("[data-lhit='turbo.safetensors']").click();
  check(sn.state().loras[0].name === "turbo.safetensors", "a click picks");
  // a workflow saved with LoRAs comes back whole, a file that's gone included
  const rows = [{ name: "turbo.safetensors", strength_model: 0.65, strength_clip: 0.65, enabled: true, trigger_words: "neon city" },
    { name: "gone.safetensors", strength_model: 1.2, strength_clip: 1.2, enabled: false, trigger_words: "" }];
  sn.widget.setValue(JSON.stringify({ execState: { ...JSON.parse(JSON.stringify(sn.state())), loras: rows } }));
  await wait(50);
  check(JSON.stringify(sn.state().loras.map((l) => [l.name, l.strength_model, l.enabled, l.trigger_words]))
    === JSON.stringify(rows.map((l) => [l.name, l.strength_model, l.enabled, l.trigger_words])), `LoRAs come back: ${JSON.stringify(sn.state().loras)}`);
  check(f("[data-lname='0']").textContent === "turbo.safetensors" && f("[data-lstr='0']").value === "0.65"
    && f("[data-ltrig='0']").value === "neon city" && f("[data-lname='1']").textContent.includes("gone.safetensors (not found)"), "and show");
  // ---- samplers and schedulers from other packs ----
  const sched = () => f('[data-c="scheduler"]');
  check([...sched().options].some((o) => o.value === "beta57"), "a pack's scheduler is listed");
  const warns = () => [...sn.root.querySelectorAll('.nx-warn')].map((w) => w.textContent).join(" ");
  check(!warns().includes("isn't in this ComfyUI"), "nothing missing to start with");
  const kept = JSON.parse(JSON.stringify(sn.state()));
  sn.widget.setValue(JSON.stringify({ execState: { ...kept, scheduler: "bong_tangent" } }));
  await wait(100);
  check(sn.state().scheduler === "bong_tangent" && sched().value === "bong_tangent"
    && sched().selectedOptions[0].textContent.includes("(missing)") && warns().includes("scheduler bong_tangent isn't in this ComfyUI"), "a missing one stays picked and is said");
  // ---- the file menu ----
  {
  const fm = new Node();
  fm.id = 20; fm.onNodeCreated(); nodes.push(fm);
  fm.widget.setValue(JSON.stringify({ io_id: "files-io", execState: { chain_folder: "demo", mode: "ref", ref_images: [{ name: "a.png" }] } }));
  // reference size: Match, a size of your own, Max
  const sizeBtn = (v) => fm.field(`[data-refsize="${v}"]`), pxBox = () => fm.field("[data-refpx]");
  check(sizeBtn("match").classList.contains("on") && !pxBox(), "Match to start with, and no size box");
  sizeBtn("size").click();
  check(pxBox().value === "1024" && fm.state().ref_image_size === "size", "Size starts at 1024");
  fm.change("[data-refpx]", "1000");
  check(fm.state().ref_image_px === 992 && pxBox().value === "992", "in steps of 32");
  fm.change("[data-refpx]", "9000");
  check(fm.state().ref_image_px === 2048, "inside the limits");
  fm.change("[data-refpx]", "768");
  sizeBtn("max").click();
  check(!pxBox() && fm.state().ref_image_size === "max", "Max has no size box");
  sizeBtn("size").click();
  check(pxBox().value === "768", "the size picked is remembered");
  fm.onAdded(); await wait(300);
  const fetchPlain = api.fetchApi, urlPlain = api.apiURL, asked = [], small = [];
  api.apiURL = (path) => { if (path.includes("/thumb?")) { small.push(path); return "data:image/gif;base64,R0lGODlhAQABAAAAACwAAAAAAQABAAA="; } return urlPlain(path); };
  const answer = (d, ok = true) => ({ ok, status: ok ? 200 : 400, json: async () => d });
  api.fetchApi = async (path, o = {}) => {
    if (path.includes("/nexus/files/bring")) { asked.push(["bring", JSON.parse(o.body).name]); return answer({ name: "from_output/x_" + JSON.parse(o.body).name.split("/").pop() }); }
    if (path.includes("/nexus/files?")) {
      const q = new URL(path, "https://example.invalid").searchParams;
      asked.push([q.get("from"), q.get("kind")]);
      return answer({ more: 0, files: q.get("from") === "output" ? [{ name: "Nexus/demo/made.png", size: 5e6, time: 2 }]
        : [{ name: "one.png", size: 2000, time: 9 }, { name: "faces/<b>two.png", size: 2000, time: 8 }, { name: "faces/old/three.png", size: 2000, time: 7 }] });
    }
    return fetchPlain(path, o);
  };
  const menu = () => document.querySelector(".h3fm"), mq = (q) => menu().querySelector(q), tiles2 = () => [...menu().querySelectorAll(".tile")];
  fm.field("[data-refadd=ref_images]").click(); await wait(40);
  check(menu() && asked.join() === "input,image" && tiles2().length === 3, "Add opens a menu on the page, on the input folder");
  check(!menu().querySelector(".list b") && tiles2()[1].textContent.includes("<b>two"), "a file name is never read as HTML");
  check(small.some((p) => p.includes("/nexus/thumb?name=one.png&from=input")), "tiles are small copies");
  mq("input").value = "three"; mq("input").dispatchEvent(new Event("input"));
  check(tiles2().length === 1, "search");
  mq("input").value = ""; mq("select").value = "faces"; mq("select").dispatchEvent(new Event("change"));
  check(tiles2().length === 2, "a folder, with the ones in it");
  tiles2()[1].click(); tiles2()[0].click();
  mq("[data-in=output]").click(); await wait(40);
  tiles2()[0].click();
  check(mq("[data-go]").textContent === "Add 3" && tiles2()[0].querySelector(".no").textContent === "3", "several, in the order picked, from both folders");
  mq("[data-go]").click(); await wait(60);
  check(!menu() && fm.state().ref_images.map((r) => r.name).join() === "a.png,faces/old/three.png,faces/<b>two.png,from_output/x_made.png", `all added in order: ${JSON.stringify(fm.state().ref_images)}`);
  check(asked.filter((a) => a[0] === "bring").length === 1, "only the one from output is copied");
  // no more than H3 takes
  fm.widget.setValue(JSON.stringify({ io_id: "files-io", execState: { ...fm.state(), ref_images: Array.from({ length: 8 }, (_, i) => ({ name: `${i}.png` })) } })); await wait(40);
  fm.field("[data-refadd=ref_images]").click(); await wait(40);
  mq("[data-in=input]").click(); await wait(40);
  tiles2()[0].click(); await wait(60);
  check(!menu() && fm.state().ref_images.length === 9, "room for one: a click picks it");
  // the frame slots, and Esc
  fm.widget.setValue(JSON.stringify({ io_id: "files-io", execState: { ...fm.state(), mode: "i2v" } })); await wait(40);
  fm.field("[data-slot=start_image]").click(); await wait(40);
  check(menu() && !mq("[data-go]"), "a frame slot takes one");
  window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
  check(!menu() && !fm.state().start_image, "Esc closes it and changes nothing");
  fm.field("[data-slot=start_image]").click(); await wait(40);
  tiles2()[0].click(); await wait(60);
  check(!menu() && fm.state().start_image === "one.png", "a click fills the slot");
  api.fetchApi = fetchPlain; api.apiURL = urlPlain;
  }

  // ---- live preview ----
  // a page nobody sees draws no frames: a timer stands in. The panel is
  // one of its own, with nothing queued.
  window.requestAnimationFrame = (fn) => setTimeout(() => fn(performance.now()), 16);
  window.cancelAnimationFrame = clearTimeout;
  const pn = new Node();
  for (const n of nodes) n.onRemoved();
  nodes.length = 0; nodes.push(pn); queue.length = 0;
  pn.id = 21; pn.onNodeCreated();
  pn.widget.setValue(JSON.stringify({ io_id: "live-io", execState: { chain_folder: "demo", mode: "t2v", user_prompt: "a", clip_index: 1, seed_control: "fixed" } }));
  pn.onAdded(); await wait(300);
  const pf = (q) => pn.field(q);
  const lsw = pf("[data-livetog]");
  check(!pn.state().live_preview && !lsw.classList.contains("on"), "live preview starts off");
  check(lsw.title.includes("taeh3.safetensors"), "and says how to make it sharp");
  const sheetOf = (cells) => {
    const c = document.createElement("canvas"); c.width = 32 * 2; c.height = 16 * Math.ceil(cells.length / 2);
    const g = c.getContext("2d");
    cells.forEach((col, i) => { g.fillStyle = col; g.fillRect((i % 2) * 32, Math.floor(i / 2) * 16, 32, 16); });
    return c.toDataURL("image/jpeg", 0.95).split(",")[1];
  };
  const loop = (step, cells, extra = {}) => ({ stage: "preview", state: "live", sheet: sheetOf(cells), cols: 2, width: 32, height: 16,
    times: cells.map((_, i) => i * 0.05), seconds: cells.length * 0.05, step, total: 8, refine: false, sharp: false, ...extra });
  const begin = async () => {
    pf("[data-cb=reroll]").click(); await wait(150);
    const ui = JSON.parse(queue.at(-1)[2][21].inputs.nexus_ui);
    const r = { io_id: ui.io_id, request_id: ui.job.request_id, prompt_id: queue.at(-1)[1] };
    emit("execution_start", { prompt_id: r.prompt_id });
    emit("h3mc-nexus/status", { stage: "started", ...r });
    return r;
  };
  const showing = () => pf("[data-lowcard] .nv-live");
  let lr = await begin();
  emit("h3mc-nexus/status", { ...loop(1, ["#f00", "#f00"]), ...lr }); await wait(60);
  check(!showing(), "off: a loop is not shown");
  api.dispatchEvent(new CustomEvent("execution_error", { detail: { prompt_id: lr.prompt_id, node_id: String(pn.id), exception_message: "x" } })); await wait(20);
  lsw.click();
  check(pn.state().live_preview === true && lsw.classList.contains("on"), "switched on");
  await wait(400);
  check(calls.filter(([p]) => p.endsWith("/prefs")).at(-1)[1].live_preview === true, "and saved for every workflow");
  pn.widget.setValue(JSON.stringify({ io_id: "live-io", execState: { ...pn.state(), live_preview: false } })); await wait(20);
  check(pn.state().live_preview === true && lsw.classList.contains("on"), "a workflow saved with it off doesn't turn it off");
  lr = await begin();
  emit("h3mc-nexus/status", { ...loop(3, ["#f00", "#00f", "#0f0"]), ...lr }); await wait(100);
  check(showing() && showing().textContent.includes("step 3 of 8"), "the loop covers the low-res player");
  const px = () => { const c = showing().querySelector("canvas"), p = c.getContext("2d").getImageData(16, 8, 1, 1).data; return [0, 1, 2].find((i) => p[i] > 180); };
  const hues = new Set();
  for (let i = 0; i < 60 && hues.size < 3; i++) { await wait(17); hues.add(px()); }
  check(hues.size === 3, `it plays every frame: ${[...hues]}`);
  emit("h3mc-nexus/status", { ...loop(1, ["#f00", "#f00"], { refine: true, total: 4 }), ...lr }); await wait(60);
  check(showing().textContent.includes("refine step 1 of 4"), "the refine is named");
  emit("h3mc-nexus/status", { stage: "decode", state: "live", ...lr });
  check(showing().textContent.includes("Decoding"), "it stays up while decoding");
  showing().querySelector(".nv-live-x").click();
  emit("h3mc-nexus/status", { ...loop(2, ["#f00", "#f00"]), ...lr }); await wait(60);
  check(!showing(), "x hides it for this run");
  api.dispatchEvent(new CustomEvent("execution_error", { detail: { prompt_id: lr.prompt_id, node_id: String(pn.id), exception_message: "x" } })); await wait(20);
  lr = await begin();
  emit("h3mc-nexus/status", { ...loop(1, ["#f00", "#f00"]), ...lr }); await wait(60);
  check(showing(), "and it is back on the next");
  api.dispatchEvent(new CustomEvent("execution_error", { detail: { prompt_id: lr.prompt_id, node_id: String(pn.id), exception_message: "x" } })); await wait(20);
  check(!showing(), "an error takes it away");
  {
  // saved prompts: a queued run saves the prompt it renders, in that box's own list
  const S = () => pn.state(), box = (k) => pn.field(`[data-pv=${k}]`), note = (k) => pn.field(`[data-pvbar=${k}] [data-pvnote]`).textContent;
  const type = (sel, v) => { const t = pn.field(sel); t.value = v; t.dispatchEvent(new Event("input", { bubbles: true })); };
  const go = (k, v) => { box(k).value = v; box(k).dispatchEvent(new Event("change", { bubbles: true })); };
  const press = (k, what) => pn.field(`[data-pvbar=${k}] [data-pv${what}]`).click();
  const load = (x) => pn.widget.setValue(JSON.stringify({ io_id: "live-io", execState: { chain_folder: "demo", mode: "t2v", seed_control: "fixed", ...x } }));
  const run = () => pn.widget.afterQueued();
  load({ user_prompt: "one" });
  check(box("yours").disabled && note("yours") === "of 1, draft", "a prompt not rendered yet is a draft");
  run(); run();
  check(S().user_versions.join() === "one" && note("yours") === "of 1" && !S().enhanced_versions.length, "queueing saves it once, in its own list");
  type("[data-prompt]", "two"); run(); type("[data-prompt]", "three");
  check(S().user_versions.join() === "one,two" && box("yours").value === "3", "typing over a saved prompt starts a draft and leaves it alone");
  go("yours", 1);
  check(S().user_prompt === "one" && pn.field("[data-prompt]").value === "one", "the number box brings a prompt back");
  go("yours", 99);
  check(S().user_prompt === "three", "the draft waits while you look back");
  go("yours", 1);
  box("yours").nextElementSibling.dispatchEvent(new PointerEvent("pointerdown", { button: 0 }));
  window.dispatchEvent(new PointerEvent("pointerup"));
  check(S().user_prompt === "two", "it steps with - and + like the other number boxes");
  run();
  check(S().user_versions.join() === "one,two" && S().user_draft === "three", "rendering a saved prompt adds nothing and keeps the draft");
  type("[data-prompt]", "two!"); press("yours", "undo");
  check(S().user_prompt === "three", "Undo brings back the draft typing replaced");
  press("yours", "undo"); check(S().user_prompt === "two!", "and switches back");
  type("[data-prompt]", " one "); run();
  check(S().user_versions.join() === "one,two" && S().user_index === 0 && S().user_prompt === "one", "a prompt already saved is not saved again");
  press("yours", "del");
  check(S().user_versions.join() === "two" && S().user_prompt === "two", "delete takes one out");
  press("yours", "undo"); check(S().user_prompt === "one", "Undo brings a deleted prompt back");
  // Enhance fills the box and saves nothing; what it replaced comes back with Undo
  load({ user_prompt: "idea", enhanced: "first try", enhanced_versions: ["old", "first try"], enhanced_index: 1, use_enhanced: true });
  check(box("enh").value === "2" && note("enh") === "of 2", "prompts saved by 1.3 are kept");
  type("[data-enhta]", "my edit"); pn.field("[data-enhgo]").click(); await wait(30);
  check(S().enhanced === "New text" && S().enhanced_versions.join() === "old,first try", "Enhance saves nothing");
  press("enh", "undo"); check(S().enhanced === "my edit" && pn.field("[data-enhta]").value === "my edit", "Undo brings back what Enhance replaced");
  run();
  check(S().enhanced_versions.join() === "old,first try,my edit" && !S().user_versions.length, "Render with picks which prompt is saved");
  pn.field("[data-usee='0']").click(); run();
  check(S().user_versions.join() === "idea" && S().enhanced_versions.length === 3, "and the other one after switching");
  type("[data-enhta]", ""); check(pn.field("[data-usee='1']").disabled, "an empty box can't be rendered");
  // the list stays at 50, story runs save nothing, and it all survives a reload
  load({ user_prompt: "new", user_versions: Array.from({ length: 50 }, (_, k) => `p${k}`), user_index: 50, user_draft: "new" }); run();
  check(S().user_versions.length === 50 && S().user_versions[0] === "p1" && S().user_versions[49] === "new" && S().user_index === 49, "the oldest of 50 makes room");
  type("[data-prompt]", "draft"); go("yours", 3); const kept = pn.widget.getValue(); pn.widget.setValue(kept);
  check(S().user_prompt === "p3" && S().user_draft === "draft" && box("yours").value === "3" && box("yours").max === "51", "saved with the workflow");
  load({ user_prompt: "single", prompt_mode: "story" }); run();
  check(!S().user_versions.length, "Story keeps its own prompts");
  load({});
  check(!S().user_versions.length && note("yours") === "of 1" && pn.field("[data-pvbar=yours] [data-pvundo]").disabled, "an empty box");
  }
  {
  // Save and Sync to chain: a list of prompts, one for each clip
  const S = () => pn.state(), box = (k) => pn.field(`[data-pv=${k}]`), ta = pn.field("[data-prompt]");
  const type = (v) => { ta.value = v; ta.dispatchEvent(new Event("input", { bubbles: true })); };
  const go = (k, v) => { box(k).value = v; box(k).dispatchEvent(new Event("change", { bubbles: true })); };
  const press = (k, what) => pn.field(`[data-pvbar=${k}] [data-pv${what}]`).click();
  const sync = (k = "yours") => pn.field(`[data-pvsyncbox=${k}] [data-pvsync]`), says = (k = "yours") => pn.field(`[data-pvsyncbox=${k}]`).textContent;
  const load = (x) => pn.widget.setValue(JSON.stringify({ io_id: "live-io", execState: { chain_folder: "demo", mode: "t2v", seed_control: "fixed", ...x } }));
  const clip = async (n) => { pn.change("[data-c=clip_index]", n); await tick(); };
  load({});
  check(sync().disabled && pn.field("[data-pvbar=yours] [data-pvsave]").disabled, "nothing to save or sync yet");
  for (const v of ["a", "b", "b"]) { type(v); press("yours", "save"); }
  check(S().user_versions.join() === "a,b,b" && ta.selectionEnd === 1 && document.activeElement === ta, "Save adds each one, twice too, and selects the text for the next paste");
  ta.blur(); go("yours", 1); sync().click();
  check(S().prompt_sync === "yours" && S().sync_prompt === "a" && says().includes("Clip 1 uses prompt 1"), "the prompt shown goes with the clip being made");
  await clip(2); check(S().sync_prompt === "b" && ta.value === "b" && box("yours").value === "2", "the next clip gets the next prompt, and the box shows it");
  go("yours", 3); type("c!"); type("c");
  check(S().user_versions.join() === "a,b,c" && S().sync_prompt === "b", "a later prompt is edited in its place, and the run keeps its own");
  press("yours", "undo"); check(S().user_versions.join() === "a,b,b", "Undo puts it back in its place");
  press("yours", "undo"); check(S().user_versions.join() === "a,b,c", "and back again");
  go("yours", 1); check(pn.field("[data-pvbar=yours] [data-pvundo]").disabled && pn.field("[data-pvbar=yours] [data-pvdel]").disabled, "Undo and delete leave the other prompts alone");
  go("yours", 3); type(""); check(S().user_versions[2] === "c", "a cleared box doesn't clear the clip's prompt");
  go("yours", 4); check(ta.value === "", "an empty place for the next one");
  type("d"); check(S().sync_prompt === "b" && S().user_versions.length === 3, "a draft isn't part of the list");
  press("yours", "save"); check(S().user_versions.join() === "a,b,c,d" && ta.value === "" && box("yours").value === "5", "Save adds it and moves on to the next");
  ta.focus(); await clip(3); check(box("yours").value === "5" && S().sync_prompt === "c", "typing isn't interrupted when the clip changes");
  ta.blur();
  await clip(5); check(S().sync_prompt === "d" && says().includes("No prompt of its own for clip 5"), "past the end");
  pn.field("[data-pvend=loop]").click(); check(S().sync_prompt === "a", "Loop starts again");
  await clip(6); check(S().sync_prompt === "b", "and carries on");
  pn.field("[data-pvend=last]").click(); check(S().sync_prompt === "d", "Repeat last");
  const kept = pn.widget.getValue(); pn.widget.setValue(kept);
  check(S().prompt_sync === "yours" && S().prompt_sync_end === "last" && S().sync_prompt === "d", "saved with the workflow");
  pn.widget.afterQueued(); check(S().user_versions.length === 4, "a synced run saves nothing more");
  // started partway through both the list and the chain
  load({ user_prompt: "p3", user_versions: ["p1", "p2", "p3", "p4"], user_index: 2, clip_index: 3 }); sync().click();
  await clip(4); check(S().sync_prompt === "p4", "from the middle");
  pn.field("[data-pvend=loop]").click(); await clip(5); check(S().sync_prompt === "p3", "Loop goes back to the first synced one");
  pn.field("[data-cb=reset]").click(); await tick();
  check(S().clip_index === 1 && S().sync_prompt === "p3" && ta.value === "p3", "Reset gives clip 1 the first synced prompt");
  // 50 kept: dropping the oldest moves no clip's prompt
  load({ user_prompt: "q1", user_versions: Array.from({ length: 50 }, (_, k) => `q${k}`), user_index: 1 }); sync().click();
  go("yours", 51); type("q50"); press("yours", "save");
  check(S().user_versions.length === 50 && S().sync_prompt === "q1", "a full list");
  // the other box, and Story
  load({ user_prompt: "mine", enhanced: "e1", enhanced_versions: ["e1", "e2"], enhanced_index: 0 }); sync("enh").click();
  check(S().use_enhanced && S().sync_prompt === "e1", "syncing a box renders with it");
  check(pn.field("[data-usee='0']").disabled && pn.field("[data-usee='1']").classList.contains("on") && pn.field("[data-enh]").classList.contains("used"), "the switch shows the synced box and is locked");
  sync("enh").click(); check(!S().prompt_sync && S().sync_prompt === null && !pn.field("[data-usee='0']").disabled, "without the sync it picks again");
  pn.field("[data-usee='0']").click(); check(!S().use_enhanced && pn.field("[data-yourscard]").classList.contains("used"), "and the picked box is lit");
  sync().click(); check(S().prompt_sync === "yours" && S().user_versions.join() === "mine", "a draft is saved when it's synced");
  pn.field("[data-pm=story]").click(); check(!S().sync_prompt, "Story writes its own"); pn.field("[data-pm=single]").click();
  // whole chains, clip 1 made already: which prompt each run was sent with
  const play = async (end, runs, segments = 0, list = ["a", "b", "c"], at = 0) => {
    load({ user_prompt: list[at], user_versions: list, user_index: at, prompt_sync: "yours", prompt_sync_at: at, prompt_sync_end: end, segments });
    await wait(30); queue.length = 0;
    const got = [];
    pn.field("[data-cb=chain]").click(); await wait(30);
    while (queue.length && got.length < runs) {
      const [, id, graph] = queue.pop(), s = JSON.parse(graph[pn.id].inputs.nexus_ui);
      got.push(`${s.execState.clip_index}${s.execState.sync_prompt}`);
      const r = { io_id: s.io_id, request_id: s.job.request_id, prompt_id: id };
      emit("h3mc-nexus/status", { stage: "started", ...r });
      emit("h3mc-nexus/status", { stage: "clip", state: "done", ...r });
      emit("execution_success", { prompt_id: id }); await wait(30);
    }
    const more = queue.length > 0;
    if (more) { pn.field("[data-cb=chain]").click(); emit("execution_interrupted", { prompt_id: queue[0][1] }); await tick(); }
    return got.join() + (more ? " on" : "");
  };
  let ran = await play("stop", 9);
  check(ran === "2b,3c" && pn.root.textContent.includes("Clip 3 used the last saved prompt"), "Stop ends the chain after the last prompt: " + ran);
  ran = await play("loop", 5); check(ran === "2b,3c,4a,5b,6c on", "Loop goes round: " + ran);
  ran = await play("last", 4); check(ran === "2b,3c,4c,5c on", "Repeat last stays on it: " + ran);
  ran = await play("loop", 9, 4); check(ran === "2b,3c,4a,5b", "Chain makes still counts: " + ran);
  for (const end of ["loop", "last"]) {
    ran = await play(end, 3, 0, ["a"]); check(ran === "2a,3a,4a on", `one prompt, ${end}: ` + ran);
    ran = await play(end, 3, 0, ["a", "b"], 1); check(ran === "2b,3b,4b on", `synced at the last prompt, ${end}: ` + ran);
  }
  ran = await play("stop", 3, 0, ["a"]); check(ran === "", "one prompt, stop: clip 1 was its clip: " + ran);
  }
  {
    // saved voices: marked in the window, then listed with their number
    const box = () => pn.field("[data-voices]"), tags = () => [...box().querySelectorAll(".nx-reftag")].map((t) => t.textContent).join();
    const set = async (o) => { const s = JSON.parse(pn.widget.getValue()); Object.assign(s.execState, o); pn.widget.setValue(JSON.stringify(s)); await tick(); await tick(); };
    await set({ mode: "ref", prompt_mode: "single", song: "", ref_videos: [], ref_audios: [] });
    check(box().textContent.includes("None yet"), "an empty list says how to fill it");
    emit("h3mc-nexus/status", { io_id: JSON.parse(pn.widget.getValue()).io_id, stage: "clip", state: "done", request_id: "rv", prompt_id: "qv",
      result: { clip: 1, chain: "demo", filename: "t.mp4", subfolder: "", type: "output", frames: 85, seconds: 3.5, take: 1, has_audio: true } });
    await tick();
    const btn = [...pn.root.querySelectorAll(".nv-b")].find((b) => b.textContent === "Voice");
    check(btn && !btn.disabled, "Voice button on a video");
    btn.click(); await tick(); await tick();
    const win = document.querySelector(".nx-voicebox"), save = win.querySelector("[data-save]"), wave = win.querySelector("[data-wave]");
    const drag = (a, b) => { const r = wave.getBoundingClientRect(); wave.setPointerCapture = () => {};
      for (const [t, x] of [["pointerdown", a], ["pointermove", b], ["pointerup", b]])
        wave.dispatchEvent(new PointerEvent(t, { clientX: r.left + r.width * x / 5, clientY: r.top + 9, button: 0, bubbles: true })); };
    const name = win.querySelector("[data-name]");
    name.value = "Ana"; name.dispatchEvent(new Event("input"));
    check(save.disabled, "nothing marked, nothing to save");
    drag(1, 1.4); check(save.disabled && win.textContent.includes("A voice needs 1 to 15 seconds"), "too short to save");
    drag(1.4, 3); check(!save.disabled && win.querySelector("[data-len]").textContent.includes("1.0 s to 3.0 s"), "an end can be dragged: " + win.querySelector("[data-len]").textContent);
    save.click(); await tick(); await tick();
    const sentVoice = calls.filter(([p]) => p.endsWith("/voices/save")).at(-1)[1];
    check(sentVoice.name === "Ana" && Math.abs(sentVoice.at - 1) < 0.02 && Math.abs(sentVoice.end - 3) < 0.02, "the marked part is saved: " + JSON.stringify(sentVoice));
    check(!document.querySelector(".nx-voicebox") && tags() === "Audio 1", "saved, closed and listed: " + tags());
    chainVoices = [1, 2, 3].map((n) => ({ id: `v${n}`, name: `N${n}`, on: n !== 2, seconds: 3, from: "", play: {} }));
    await set({ chain_folder: "voices2", ref_audios: [{ name: "a.wav" }], ref_videos: [{ name: "talk.mp4", use_audio: true }, { name: "silent.mp4", use_audio: true }] });
    pn.change("[data-c=chain_folder]", "voices3"); await tick(); await tick(); await tick();
    check(tags() === "Audio 3,off,Audio 4", "voices come after the video's sound and your own: " + tags());
    check(pn.field("[data-refdrop=ref_audios] .nx-reftag").textContent === "Audio 2", "your sound file counts after the video's sound");
    box().querySelector("[data-von=v2]").click(); await tick(); await tick();
    check(tags() === "Audio 3,Audio 4,no room", "three sounds at most: " + tags());
    box().querySelector("[data-vdel=v1]").click(); check(chainVoices.length === 3, "Delete asks once");
    box().querySelector("[data-vdel=v1]").click(); await tick(); await tick(); check(chainVoices.length === 2 && tags() === "Audio 3,Audio 4", "deleted: " + tags());
    storyView = { clips: [], beats: [], refs: [], cast: ["N2 Smith", "Ana"], timing: { frames: 124, fps: 24, held: 22, trim: 17, unread: [], words: [8, 8] }, mode: "ref", run_clip: 1, next_write: 1 };
    await set({ prompt_mode: "story" }); await wait(400);
    check(tags() === "ready,no match", "Story: a voice is matched with the plan's names: " + tags());
    [...pn.root.querySelectorAll(".nv-b")].find((b) => b.textContent === "Voice").click(); await tick();
    const who = [...document.querySelectorAll(".nx-voicebox [data-who]")];
    who[1]?.click(); check(who.length === 2 && document.querySelector(".nx-voicebox [data-name]").value === "Ana", "the window offers the plan's names");
    document.querySelector(".nx-voicebox [data-close]").click();
    await set({ prompt_mode: "single" });
    await set({ mode: "t2v" }); check(box().textContent.includes("only takes voices in Reference mode"), "other modes say so");
  }
  for (const n of nodes) n.onRemoved();
}

// ComfyUI's page drops any request after 60 seconds unless told not to
for (const name of ["h3_chain_upscale", "h3_motion_context", "h3_nexus", "h3_nexus_viewer", "h3_story_panel", "h3_voice_saver"]) {
  const code = readFileSync(new URL(`../web/${name}.js`, import.meta.url), "utf8");
  for (const [i, line] of code.split("\n").entries())
    if (/api\.fetchApi\(/.test(line) && !/"\/queue"|\/history\//.test(line)
      && !code.split("\n").slice(i, i + 3).join(" ").includes("timeoutMs: null")) throw Error(`${name}.js:${i + 1}: this request stops after 60 seconds`);
}
const dir = mkdtempSync(join(tmpdir(), "nexus-dom-"));
try {
  const file = join(dir, "test.html");
  writeFileSync(file, `<!doctype html><body><pre id="result">Not finished</pre>
    <script>window.nexusApi = new EventTarget(); window.storyPanelUrl = "${storyPanel}";
    window.onerror = msg => window.failure = msg;
    window.onunhandledrejection = e => window.failure = e.reason.message;</script>
    <script type="module">
    const app = {registerExtension(ext){ this.extension = ext; }};
    const api = window.nexusApi;
    ${panel}
    (${test})(app, api).then(() => { document.getElementById("result").textContent = window.failure || "PASS"; },
      err => { document.getElementById("result").textContent = err.stack; });
    </script>`);
  const html = execFileSync(browser, ["--headless", "--disable-gpu", "--no-first-run",
    "--disable-background-networking", `--user-data-dir=${join(dir, "profile")}`,
    "--virtual-time-budget=20000", "--dump-dom", pathToFileURL(file).href],
    { encoding: "utf8", timeout: 30000, maxBuffer: 8 * 1024 * 1024, stdio: ["ignore", "pipe", "pipe"] });
  const result = /<pre id="result">([\s\S]*?)<\/pre>/.exec(html)?.[1];
  if (result !== "PASS") throw Error(result?.slice(0, 700) || "No browser result");
  console.log("All Nexus panel checks pass.");
} finally {
  rmSync(dir, {recursive: true, force: true, maxRetries: 4});
}
