// node tests/_nexus_video_panel_test.mjs [path to Edge or Chromium] [screenshot.png]
// The video track in the Nexus panel: which frames it says each clip gets,
// its number, the warnings, and Chain stopping where the video ends. Real
// DOM, ComfyUI's queue and HTTP API stubbed.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const browser = process.argv[2] || (process.platform === "win32"
  ? String.raw`C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe` : "chromium");
const shot = process.argv[3];
const web = (name) => readFileSync(new URL(`../web/h3_nexus${name}.js`, import.meta.url), "utf8");
const moduleURL = (code) => "data:text/javascript;base64," + Buffer.from(code).toString("base64");
const fileMenu = moduleURL(readFileSync(new URL("../web/h3_file_menu.js", import.meta.url), "utf8")
  .replace('import { api } from "../../scripts/api.js";', "const api = window.nexusApi;"));
const panel = web("").replace('import { app } from "../../scripts/app.js";', "")
  .replace('import { api } from "../../scripts/api.js";', "")
  .replace("./h3_file_menu.js", fileMenu)
  .replace("./h3_story_panel.js", moduleURL(readFileSync(new URL("../web/h3_story_panel.js", import.meta.url), "utf8")
    .replace("./h3_file_menu.js", fileMenu)
    .replace('import { api } from "../../scripts/api.js";', "const api = window.nexusApi;")))
  .replace("./h3_nexus_help.js", moduleURL(web("_help")))
  .replace("./h3_nexus_lyrics.js", moduleURL(web("_lyrics")))
  .replace("./h3_voice_saver.js", moduleURL(readFileSync(new URL("../web/h3_voice_saver.js", import.meta.url), "utf8")))
  .replace("./h3_nexus_viewer.js", moduleURL(web("_viewer").replace(
    'import { api } from "../../scripts/api.js";', "const api = window.nexusApi;").replace("./h3_run_watch.js",
    moduleURL(readFileSync(new URL("../web/h3_run_watch.js", import.meta.url), "utf8")
      .replace('import { api } from "../../scripts/api.js";', "const api = window.nexusApi;")))));

async function test(app, api, show) {
  const check = (ok, msg) => { if (!ok) throw Error(msg); };
  const tick = (ms = 15) => new Promise((r) => setTimeout(r, ms));
  const emit = (name, detail) => api.dispatchEvent(new CustomEvent(name, { detail }));
  const type = "MiniMaxH3MotionContextNexus";
  let rows = [], queue = [], asked = 0, frames = 700, fail = "";
  // a chain of clips of these lengths, made with hold 22 and Geiru drop 17
  const chainOf = (lengths, start = 0) => {
    let at = start;
    return lengths.map((n, i) => {
      if (i) at += lengths[i - 1] - 39;
      return { clip: i + 1, frames: n, hold: i ? 22 : 0, drop: 17, song: null, video: "dance.mp4", video_first: at };
    });
  };
  api.apiURL = (path) => path;
  api.fetchApi = async (path, options = {}) => {
    const url = new URL(path, "https://example.invalid");
    let data = {};
    if (path === "/queue") data = { queue_pending: queue };
    else if (path.endsWith("/models")) data = { spec: { modes: ["t2v", "ref", "i2v"], model_patches: [] }, plugins: [], status: {} };
    else if (url.pathname.endsWith("/video_track")) { asked += 1; data = fail ? { error: fail } : { name: url.searchParams.get("name"), frames }; }
    else if (url.pathname.endsWith("/chain")) data = { chain: url.searchParams.get("name"), clips: rows.map((r) => r.clip), rows };
    else if (url.pathname.endsWith("/takes")) data = { chain: url.searchParams.get("chain"), clip: 1, picked: null, takes: [] };
    else if (path.endsWith("/upscale_status")) data = { clips: 0 };
    else if (path.endsWith("/presets")) data = [];
    else if (path === "/upload/image") data = { name: options.body.get("image").name };
    return { ok: true, json: async () => data };
  };
  let node;
  app.queuePrompt = async () => {
    queue.push([0, `q${queue.length}`, { 1: { class_type: type, inputs: { nexus_ui: node.widget.getValue() } } }]);
    node.widget.afterQueued();
    return true;
  };
  class Node {
    setSize() {}
    addDOMWidget(name, t, el, opts) {
      this.root = el; el.style.width = "2200px"; el.style.height = "1100px";
      document.body.append(el);
      return this.widget = { name, type: t, ...opts };
    }
  }
  await app.extension.beforeRegisterNodeDef(Node, { name: type });
  node = new Node(); node.id = 1; node.onNodeCreated();
  const q = (s) => node.root.querySelector(s), st = () => JSON.parse(node.widget.getValue()).execState;
  const read = () => q("[data-vtread]").textContent, warned = () => q("[data-vtread] .nx-warn")?.textContent || "";
  const sent = () => JSON.parse(queue.at(-1)[2][1].inputs.nexus_ui);
  const change = (sel, v) => { const el = q(sel); el.value = v; el.dispatchEvent(new Event("change", { bubbles: true })); };
  const set = async (x) => {
    queue = [];
    node.widget.setValue(JSON.stringify({ execState: { chain_folder: "demo", user_prompt: "Test", geiru_drop: true, mode: "ref",
      context_length: 22, frames: 124, seed_control: "fixed", lr_refine: false, ...x }, uiState: { open: { vtrack: true, song: true } } }));
    await tick(); await tick();
  };
  const track = { video_track: "dance.mp4" };
  // this panel's run finishes: the clip is in the chain, the prompt done
  const finish = async (made) => {
    const job = sent(), ids = { io_id: job.io_id, request_id: job.job.request_id, prompt_id: queue.at(-1)[1] };
    emit("h3mc-nexus/status", { stage: "started", ...ids });
    rows = made;
    emit("h3mc-nexus/status", { stage: "clip", state: "done", ...ids });
    emit("execution_success", { prompt_id: ids.prompt_id });
    await tick(40);
  };

  await set({});
  node.onAdded(); await tick();
  if (show) {
    rows = chainOf([124], 36);
    await set({ ...track, video_start: 1.5, clip_index: 2 }); await tick(30);
    (q("[data-vtread]") || q("[data-songadd]")).scrollIntoView({ block: "center" });
    return;
  }
  check(q("[data-vtadd]") && !q("[data-vtread]") && asked === 0, "no track: one button, nothing read");
  check(st().video_track === "" && st().video_start === 0, "a workflow from before gets no track");

  // the same numbers as tests/_nexus_video_test.py
  await set({ ...track, video_start: 1.5 });
  check(asked === 1 && read().includes("Clip 1 gets") && read().includes("frames 36 to 159"), `clip 1: ${read()}`);
  check(read().includes("it is Video 1"), `its number: ${read()}`);
  rows = chainOf([124]);
  await set({ ...track, clip_index: 2 });
  check(read().includes("frames 85 to 208. The first 22 are the ones it holds from clip 1"), `clip 2 with Geiru drop: ${read()}`);
  rows = chainOf([175, 90, 141], 5).map((r) => ({ ...r, hold: r.clip > 1 ? 39 : 0 }));
  await set({ ...track, clip_index: 4, context_length: 39, frames: 73, video_start: 5 / 24 });
  check(read().includes("frames 243 to 315"), `every clip its own length: ${read()}`);

  // Start moves by typing and by one frame, and the number follows
  rows = [];
  await set(track);
  change('[data-c="video_start"]', "2");
  check(st().video_start === 2 && read().includes("frames 48 to 171"), `typed: ${read()}`);
  change('[data-c="video_start"]', "-3");
  check(st().video_start === 0, "not before the video");

  // other videos, other modes, no room, a file that can't be read
  await set({ ...track, ref_videos: [{ name: "a.mp4" }, { name: "b.mp4", enabled: false }] });
  check(read().includes("it is Video 2"), `after your own videos: ${read()}`);
  await set({ ...track, ref_videos: ["a.mp4", "b.mp4", "c.mp4"] });
  check(warned().includes("Switch one off"), `three already: ${read()}`);
  await set({ ...track, mode: "t2v" });
  check(warned().includes("only takes a video in Reference mode"), `Text mode says so: ${read()}`);
  q('[data-mode="ref"]').click();
  check(read().includes("Clip 1 gets"), "and Reference mode uses it at once");
  fail = "no video in it";
  await set({ video_track: "broken.mp4" });
  check(warned().includes("no video in it"), `a bad file: ${read()}`);
  fail = "";

  // a clip remade longer: the ones after it belong somewhere else now
  rows = chainOf([124, 124, 124]); rows[0].frames = 141;
  await set({ ...track, clip_index: 4 });
  check(warned().includes("2 and 3 were made"), `moved clips are named: ${warned()}`);

  // the end: Chain makes the clip that reaches it, then stops
  await set({});       // the length is read once for each file picked
  rows = chainOf([124]); frames = 209;
  await set({ ...track, clip_index: 1 });
  q("[data-cb=chain]").click(); await tick(40);
  check(queue.length === 1 && sent().execState.clip_index === 2, `Chain goes on to clip 2: ${queue.length}`);
  await finish(chainOf([124, 124]));
  check(queue.length === 1 && node.root.textContent.includes("Clip 2 reaches the end of the video track, so the chain is finished"), "and stops at the end of the video");
  await set({ ...track, clip_index: 3 });
  check(read().includes("Clip 2 reaches the end of the video"), `nothing for clip 3: ${read()}`);
  await set({});
  rows = chainOf([124]); frames = 200;
  await set({ ...track, clip_index: 2 });
  check(read().includes("frames 85 to 191") && read().includes("the other 17 without it"), `the last clip past the end: ${read()}`);

  q("[data-vtdel]").click(); await tick();
  check(st().video_track === "" && q("[data-vtadd]"), "Remove takes it off");
  node.onRemoved();
}

const dir = mkdtempSync(join(tmpdir(), "nexus-video-"));
try {
  const file = join(dir, "test.html");
  writeFileSync(file, `<!doctype html><meta charset="utf-8"><body style="margin:0"><pre id="result"${shot ? ' hidden' : ""}>Not finished</pre>
    <script>window.nexusApi = new EventTarget();
    window.onerror = msg => window.failure = msg;
    window.onunhandledrejection = e => window.failure = e.reason?.message || String(e.reason);</script>
    <script type="module">
    const app = {registerExtension(ext){ this.extension = ext; }};
    const api = window.nexusApi;
    ${panel}
    (${test})(app, api, ${!!shot}).then(() => { document.getElementById("result").textContent = window.failure || "PASS"; },
      err => { document.getElementById("result").textContent = err.stack; });
    </script>`);
  const html = execFileSync(browser, ["--headless", "--disable-gpu", "--no-first-run", "--window-size=2200,1100",
    "--autoplay-policy=no-user-gesture-required", "--mute-audio",
    "--disable-background-networking", `--user-data-dir=${join(dir, "profile")}`,
    "--virtual-time-budget=12000", ...(shot ? [`--screenshot=${shot}`] : ["--dump-dom"]), pathToFileURL(file).href],
    { encoding: "utf8", timeout: 60000, maxBuffer: 16 * 1024 * 1024, stdio: ["ignore", "pipe", "pipe"] });
  if (!shot) {
    const result = /<pre id="result">([\s\S]*?)<\/pre>/.exec(html)?.[1];
    if (result !== "PASS") throw Error(result?.slice(0, 700) || "No browser result");
    console.log("All Nexus video track panel checks pass.");
  }
} finally {
  rmSync(dir, { recursive: true, force: true, maxRetries: 4 });
}
