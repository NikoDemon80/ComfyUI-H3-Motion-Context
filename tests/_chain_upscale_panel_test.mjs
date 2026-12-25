// node tests/_chain_upscale_panel_test.mjs [path to Edge or Chromium]
// Exercise the actual DOM controls; all queues and disk operations are fakes.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const browser = process.argv[2] || (process.platform === "win32"
  ? String.raw`C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe` : "chromium");
const watch = readFileSync(new URL("../web/h3_run_watch.js", import.meta.url), "utf8")
  .replace('import { api } from "../../scripts/api.js";', "").replaceAll("export const", "const");
const panel = "{\n" + watch + "\nglobalThis.h3runs = { isRunning, watchRuns }; }\n"
  + readFileSync(new URL("../web/h3_chain_upscale.js", import.meta.url), "utf8")
  .replace('import { app } from "../../scripts/app.js";', "")
  .replace('import { isRunning, watchRuns } from "./h3_run_watch.js";', "const { isRunning, watchRuns } = globalThis.h3runs;")
  .replace('import { api } from "../../scripts/api.js";', "");

async function test() {
  const check = (ok, msg) => { if (!ok) throw Error(msg); };
  const tick = () => new Promise((resolve) => setTimeout(resolve, 10));
  const calls = [], queued = [], pending = new Set(), active = new Set();
  const emit = (event, prompt_id, data = {}) =>
    api.dispatchEvent(new CustomEvent(event, { detail: { prompt_id, ...data } }));
  let done = [], submit, delay, duringPost, deleting, reject = false;
  let finishList;
  const listing = new Promise(resolve => { finishList = resolve; });
  api.fetchApi = async (path, opts = {}) => {
    const body = JSON.parse(opts.body || "{}");
    calls.push({ path, body });
    let result = {};
    if (path.endsWith("/upscale_chains")) {
      await listing;
    } else if (path.endsWith("/upscale_status")) {
      const n = body.chain_folder === "B" ? 3 : 2;
      result = { clips: n, done, states: Array.from({length:n}, (_, i) =>
        ({clip:i+1, state:done.includes(i+1) ? "done" : "new"})) };
      if (delay) {
        const wait = delay;
        delay = null;
        await wait;
      }
    } else if (path.endsWith("/upscale_redo")) {
      if (deleting) await deleting;
    } else if (path === "/queue") {
      for (const id of body.delete || []) pending.delete(id);
      result = { queue_pending: [...pending].map(id => [0,id]), queue_running: [...active].map(id => [0,id]) };
    }
    return { ok:true, json:async () => result };
  };
  api.apiURL = (s) => s;
  api.queuePrompt = async (number, graph) => {
    if (reject) throw Error("rejected");
    const id = `id-${queued.length}`;
    queued.push(graph.output);
    pending.add(id);
    duringPost?.(id);
    if (submit) await submit;
    return { prompt_id:id };
  };
  class Node {
    constructor(id) {
      this.id = id;
      this.comfyClass = NODE;
      this.widgets = Object.entries({chain_folder:"A",output_folder:"custom",clip_index:1,
        follow_save_latent:false,make_video:true,frame_rate:"24",scale:"2x",refine:false,
        codec:"H.264",encoder_speed:"slow",audio_kbps:"320",sound:"silent",crf:14,sharpen:id === 4 ? "" : 0.35})
        .map(([name,value]) => ({name,value,options:name === "sharpen" ? {min:0,max:1} : {}}));
    }
    addDOMWidget(name, type, root) { document.body.append(root); }
  }
  await app.ext.beforeRegisterNodeDef(Node, { name:NODE });
  const a = new Node(4), b = new Node(5);
  app.graph = { _nodes:[a,b] };
  app.graphToPrompt = async () => ({ workflow:{}, output: Object.fromEntries([a,b].map(n =>
    [n.id,{ class_type:NODE, inputs:{...targetOf(n),latent_path:["99",0]} }])) });
  for (const node of [a,b]) { node.onNodeCreated(); node.onAdded(); node.onConfigure(); }
  await new Promise(resolve => setTimeout(resolve, 340));
  const ui = a._h3cu, other = b._h3cu;
  const count = (suffix) => calls.filter(x => x.path.endsWith(suffix)).length;
  // a v0.9 workflow leaves a blank on Sharpen: off, and one that was set stays
  check(value(a,"sharpen") === 0 && value(b,"sharpen") === 0.35, "blank Sharpen loads as off");
  const mp4 = (node) => calls.filter(c => c.path.endsWith("/upscale_status") && c.body.mp4).map(c => c.body.mp4)
    .at(node === b ? -1 : 0);
  check(mp4(b).sharpen === "0.35", `status is asked with the amount: ${JSON.stringify(mp4(b))}`);
  const box = [...ui.root.querySelectorAll(".h3cu-row")].find(r => r.querySelector("label")?.textContent === "Sharpen")
    .querySelector("input");
  for (const [typed, want, says] of [["0.4",0.4,"sharpen 0.40"],["3",1,"sharpen 1.00"],["0",0,""]]) {
    box.value = typed;
    box.onchange();
    const text = videoSummary(a);
    check(value(a,"sharpen") === want && (says ? text.includes(says) : !text.includes("sharpen")), `Sharpen ${typed}: ${text}`);
  }
  check(box.step === "0.05" && box.max === "1", "Sharpen box limits");
  check(!mp4Key(a).sharpen && mp4Key(b).sharpen === "0.35", "off records nothing");
  check(describe({codec:"H.264"}, mp4Key(b)).includes("not sharpened")
    && describe({codec:"H.264",sharpen:"0.35",sound:"silent"}, mp4Key(a)).includes("sharpen 0.35"), "says what changed");
  finishList();
  check(count("/upscale_chains") === 1 && ui.status?.clips === 2,
    `share concurrent directory scans: ${calls.map(c => c.path)}; ${window.failure}`);
  let release;
  delay = new Promise(r => { release = r; });
  const old = refresh(a);
  setValue(a, "chain_folder", "B");
  const latest = await Promise.all([refresh(a),refresh(a)]);
  release();
  check(await old === null && latest.every(st => st.clips === 3) && ui.status.clips === 3,
    "discard out-of-order folder reads");
  ui.redoBtn.click();
  setValue(a, "chain_folder", "A");
  ui.redoBtn.click();
  check(!count("/upscale_redo"), "confirmation does not cross folders");
  await refresh(a);
  ui.redoBtn.click();
  delay = new Promise(r => { release = r; });
  ui.redoBtn.click();
  setValue(a,"output_folder","changed");
  release();
  await tick();
  check(!count("/upscale_redo") && !queued.length && !ui.run, "cancel Redo on changed folder during lookup");
  await refresh(a);
  const serialize = app.graphToPrompt;
  app.graphToPrompt = async () => {
    const p = await serialize();
    p.output[a.id].inputs.output_folder = ["99",0];
    return p;
  };
  ui.redoBtn.click(); ui.redoBtn.click();
  await tick();
  check(!count("/upscale_redo") && !ui.run, "do not delete before checking the serialized output folder");
  app.graphToPrompt = serialize;
  ui.redoBtn.click(); ui.redoBtn.click();
  await tick();
  check(count("/upscale_redo") === 1 && calls.find(c => c.path.endsWith("/upscale_redo")).body.output_folder === "changed",
    "Redo sends exactly the confirmed destination");
  emit("execution_success","id-0");
  await tick();
  ui.mainBtn.click(); other.clipBtn.click();
  await tick();
  check(queued.length === 3 && ui.run.id !== other.run.id, "concurrent panel owners");
  const first = ui.run.id, second = other.run.id;
  emit("execution_success","foreign"); emit("execution_error","foreign");
  emit("progress","foreign",{ node:4, value:1, max:2 });
  check(ui.run.id === first && other.run.id === second && ui.progress === 0, "ignore foreign terminal and progress");
  active.add(first); pending.delete(first);
  other.mainBtn.click();
  await tick();
  check(!other.run && !pending.has(second) && !count("/interrupt") && ui.run.id === first, "only remove own pending job");
  done = [1];
  active.delete(first);
  emit("execution_success",first);
  await tick();
  check(queued.length === 4 && queued[3][4].inputs.clip_index === 2 && !queued[3][5], "advance owner only");
  // during the run a finished clip's tile only switches the player
  const tile1 = [...ui.root.querySelectorAll(".h3cu-tile")].find(t => t.textContent.trim() === "1");
  tile1.click();
  check(ui.run && ui.viewClip === 1 && playClip(a) === 1 && clipIndex(a) === 2 && ui.playSrc === "clip",
    `tile picks the player's clip during a run (view ${ui.viewClip}, play ${playClip(a)}, run on ${clipIndex(a)})`);
  pending.delete("id-3"); active.add("id-3");
  ui.mainBtn.click();
  await tick();
  check(count("/interrupt") === 1 && calls.find(x => x.path === "/interrupt").body.prompt_id === "id-3",
    "interrupt by exact prompt ID");
  emit("execution_interrupted","id-3");
  await tick();
  reject = true;
  ui.clipBtn.click();
  await tick();
  check(!ui.run && !ui.clipBtn.disabled && ui.stage.includes("rejected"), "release after rejection");
  check(ui.viewClip === null && playClip(a) === clipIndex(a), "after the run a tile picks the clip again");
  reject = false;
  submit = new Promise(r => { release = r; });
  ui.clipBtn.click();
  await tick();
  ui.mainBtn.click(); release();
  await tick();
  check(!ui.run && !pending.has("id-4"), "stop during submission");
  submit = null;
  duringPost = (id) => emit("execution_success",id);
  ui.clipBtn.click();
  await tick();
  check(!ui.run, "handle terminal event before POST response");
  duringPost = null;
  emit("h3mc.upscale", "other-workflow", { node:4, stage:"working" });
  check(!ui.runActive, "ignore external stage for a non-following panel");
  deleting = new Promise(r => { release = r; });
  const submitted = queued.length;
  ui.redoBtn.click(); ui.redoBtn.click();
  await tick();
  ui.mainBtn.click();
  check(ui.run?.deleting && ui.mainBtn.disabled, "keep control until Redo deletion returns");
  release();
  await tick();
  check(!ui.run && queued.length === submitted, "stop during Redo does not submit");
  ui.mainBtn.click();
  await tick();
  emit("execution_success",ui.run.id);
  await tick();
  check(!ui.run && ui.stage.includes("not current"), "success without current output cannot advance");
  delay = new Promise(r => { release = r; });
  const before = queued.length;
  ui.mainBtn.click(); ui.mainBtn.click();
  release();
  await tick();
  check(!ui.run && queued.length === before, "stop before submission");
  delay = new Promise(r => { release = r; });
  ui.mainBtn.click();
  a.onRemoved();
  release();
  await tick();
  check(queued.length === before && !ui.read && !ui.run && !ui.initial && !ui.frame, "removed panel stays idle");
  b.onRemoved();
}

const dir = mkdtempSync(join(tmpdir(), "h3cu-panel-"));
try {
  const file = join(dir, "test.html");
  writeFileSync(file, `<!doctype html><body><pre id="result">Not finished</pre>
    <script>window.onerror = m => window.failure = m;
    window.onunhandledrejection = e => window.failure = e.reason.message;</script>
    <script type="module">
    const app = { registerExtension(ext){this.ext = ext;} }, api = new EventTarget();
    ${panel}
    const report = msg => document.getElementById("result").textContent = msg;
    (${test})().then(() => report(window.failure || "PASS"), e => report(e.stack));
    </script>`);
  const html = execFileSync(browser, ["--headless","--disable-gpu","--no-first-run","--disable-background-networking",
    `--user-data-dir=${join(dir,"profile")}`,"--virtual-time-budget=2500","--dump-dom",pathToFileURL(file).href],
    {encoding:"utf8", timeout:30000, maxBuffer:4*1024*1024, stdio:["ignore","pipe","pipe"]});
  const result = /<pre id="result">([\s\S]*?)<\/pre>/.exec(html)?.[1];
  if (result !== "PASS") throw Error(result?.slice(0,700) || "No browser result");
  console.log("Modular Chain Upscale panel checks passed.");
} finally {
  rmSync(dir, {recursive:true, force:true, maxRetries:4});
}
