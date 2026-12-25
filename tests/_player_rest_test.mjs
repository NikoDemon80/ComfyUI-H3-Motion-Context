// node tests/_player_rest_test.mjs [path to Edge or Chromium]
// While ComfyUI works, the players in Nexus and Chain Upscale let go of
// their video and show a still picture, and pick up again afterwards. A
// real browser with a real video; ComfyUI's API stubbed.
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";

const browser = process.argv[2] || (process.platform === "win32"
  ? String.raw`C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe` : "chromium");
const API = 'import { api } from "../../scripts/api.js";';
const read = (name) => readFileSync(new URL(`../web/${name}.js`, import.meta.url), "utf8")
  .replace(API, "const api = window.testApi;");
const url = (code) => "data:text/javascript;base64," + Buffer.from(code).toString("base64");
const watch = url(read("h3_run_watch"));
const viewer = url(read("h3_nexus_viewer").replace("./h3_run_watch.js", watch));
const chain = url(read("h3_chain_upscale").replace("./h3_run_watch.js", watch)
  .replace('import { app } from "../../scripts/app.js";', "const app = window.testApp;")
  + "\nexport { NODE, setClip, paint, togglePlay, seekFrame, playJoin, timeNow, value };");

async function test(api, app, V, C) {
  const check = (ok, msg) => { if (!ok) throw Error(msg); };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const until = async (fn, what) => {
    for (let i = 0; i < 300; i++) { if (fn()) return; await sleep(20); }
    throw Error("never: " + what);
  };
  const queue = (n) => api.dispatchEvent(new CustomEvent("status", { detail: { exec_info: { queue_remaining: n } } }));
  const open = (v) => !!v.getAttribute("src");
  const near = (a, b) => Math.abs(a - b) < 0.06;

  // ---- the Nexus player ----
  const heard = [];
  const p = V.createPlayer({ prefs: { mode: "loop", muted: true, volume: 1, speed: 1 },
    frameURL: () => window.still, onUser: (e) => heard.push(e.type) });
  p.root.className += " h3nx"; document.body.append(p.root);
  const clip = (name) => ({ filename: name, codec: "h264", fps: 24, frames: 72 });
  p.load(clip("a"), { autoplay: false });
  await until(() => p.video.readyState >= 2, "first video");
  p.seek(1.25);
  await until(() => !p.video.seeking, "seek");
  heard.length = 0;
  queue(1);
  check(p.resting() && !open(p.video) && p.video.poster.startsWith("data:image/png"), "a paused video rests at once");
  check(near(p.time(), 1.25) && p.root.querySelector(".nv-time").textContent.includes("0:01.25"), "its place stays on the bar: " + p.root.querySelector(".nv-time").textContent);
  await sleep(60);
  check(!heard.length, "a linked player isn't told: " + heard);
  queue(0); await sleep(200); queue(1); await sleep(900);
  check(p.resting(), "the gap between two clips of a chain wakes nothing");
  queue(0);
  await until(() => !p.resting() && p.video.readyState >= 2 && !p.video.seeking, "back after the run");
  check(near(p.video.currentTime, 1.25) && p.video.paused, "same place, still paused " + p.video.currentTime);

  p.video.play();
  await until(() => !p.video.paused && p.video.currentTime > 1.3, "playing");
  queue(1);
  check(p.resting() && p.playing(), "a playing video rests too");
  queue(0);
  await until(() => !p.resting() && !p.video.paused, "and plays on afterwards");

  queue(1);
  p.load(clip("b"), { autoplay: true });
  check(p.resting() && p.time() === 0 && p.current().filename === "b", "a take that arrives during a run waits as a still");
  p.root.querySelector(".nv-b").click();
  await until(() => !p.resting() && !p.video.paused, "Play during a run plays");
  p.load(clip("c"), { asked: true, autoplay: false });
  check(!p.resting() && open(p.video), "a tile the user clicks loads during a run");
  await until(() => p.video.readyState >= 2, "asked video");
  await sleep(60);
  queue(0); await sleep(900); queue(1);
  const scrub = p.root.querySelector(".nv-scrub input");
  scrub.value = 500; scrub.dispatchEvent(new Event("input"));
  scrub.value = 700; scrub.dispatchEvent(new Event("input"));
  await until(() => !p.resting() && !p.video.seeking && p.video.currentTime > 0, "scrubbing wakes it");
  check(near(p.video.currentTime / p.video.duration, 0.7), "at the last place dragged to: " + p.video.currentTime);
  queue(0); await sleep(900); queue(1);
  const at = p.time(); p.step(1);
  await until(() => !p.resting() && !p.video.seeking, "stepping wakes it");
  check(near(p.video.currentTime, at + 1 / 24), "one frame on");
  p.destroy();
  queue(0); await sleep(900);

  // ---- the Chain Upscale player ----
  const file = (n) => ({ filename: n, subfolder: "", v: "1", codec: "H.264", fps: 24 });
  let videos = { fps: 24, movie: { ...file("movie"), joins: [36] }, clips: { 1: file("1"), 2: file("2") } };
  api.fetchApi = async (path) => ({ ok: true, json: async () => path.endsWith("/upscale_status")
    ? { clips: 2, done: [1, 2], states: [], videos, video: true, thumbs: { 1: "x", 2: "x" } } : {} });
  class Node {
    constructor(id) { this.id = id; this.comfyClass = C.NODE; this.properties = {}; this.size = [500, 900]; this.widgets = []; }
    addDOMWidget(name, type, el) { document.body.append(el); this.panel = el; return {}; }
    setSize() {} computeSize() { return [500, 900]; } setDirtyCanvas() {}
  }
  await app.ext.beforeRegisterNodeDef(Node, { name: C.NODE });
  const n = new Node(1);
  for (const [name, value] of Object.entries({ chain_folder: "A", output_folder: "", clip_index: 1, follow_save_latent: false })) n.widgets.push({ name, value });
  app.graph._nodes = app.graph.nodes = [n];
  n.onNodeCreated(); n.onConfigure?.({});
  const ui = n._h3cu;
  await until(() => ui.video.readyState >= 2, "the movie loads");
  C.seekFrame(n, 30);
  await until(() => !ui.video.seeking, "movie seek");
  const where = ui.video.currentTime;
  queue(1);
  check(ui.rest && !open(ui.video) && ui.video.poster.startsWith("data:image/png"), "the movie rests");
  check(near(C.timeNow(ui), where) && ui.info.textContent.includes("160x96"), "place and size stay: " + ui.info.textContent);
  queue(0);
  await until(() => !ui.rest && ui.video.readyState >= 2 && !ui.video.seeking, "movie back");
  check(near(ui.video.currentTime, where) && ui.video.paused, "where it was");
  queue(1);
  C.togglePlay(n);
  await until(() => !ui.rest && !ui.video.paused, "play during a run");
  videos = { ...videos, movie: { ...file("movie2"), joins: [36] } };
  ui.status.videos = videos; C.paint(n);
  check(ui.rest && !open(ui.video), "a new movie during a run waits as a still");
  C.playJoin(n, 36);
  await until(() => !ui.rest && !ui.video.paused && !ui.video.seeking, "a join plays during a run");
  check(ui.video.currentTime >= 0.45, "from a second ahead of it: " + ui.video.currentTime);
  n.onRemoved();
  check(!ui.rest && !open(ui.video), "a removed node holds nothing");
}

// 3 seconds of a slow gradient, 160x96 at 24 fps
const MOVIE = "data:video/webm;base64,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";

const page = `<!doctype html><meta charset="utf-8"><body><script type="module">
  const report = (m) => fetch("/done", { method: "POST", body: m });
  try {
    const movie = URL.createObjectURL(await (await fetch("${MOVIE}")).blob());
    const c = document.createElement("canvas"); c.width = 160; c.height = 96;
    window.still = c.toDataURL();
    const api = window.testApi = new EventTarget();
    api.apiURL = (s) => s.startsWith("/view?") ? movie + "#" + encodeURIComponent(s) : window.still;
    window.testApp = { registerExtension(ext) { this.ext = ext; }, graph: { _nodes: [], nodes: [], setDirtyCanvas() {} }, canvas: {} };
    const V = await import("${viewer}"), C = await import("${chain}");
    await (${test})(api, window.testApp, V, C);
    report("PASS");
  } catch (e) { report(e.stack || String(e)); }
  </script>`;
const dir = mkdtempSync(join(tmpdir(), "h3-rest-"));
let child, server;
try {
  const result = await new Promise((resolve, reject) => {
    server = createServer((req, res) => {
      if (req.method !== "POST") { res.setHeader("Content-Type", "text/html"); res.end(page); return; }
      let body = "";
      req.on("data", (d) => { body += d; });
      req.on("end", () => { res.end(); resolve(body); });
    }).listen(0, "127.0.0.1", () => {
      child = spawn(browser, ["--headless", "--no-sandbox", "--disable-gpu", "--no-first-run", "--disable-background-networking",
        "--autoplay-policy=no-user-gesture-required", "--remote-debugging-port=0", `--user-data-dir=${join(dir, "profile")}`,
        `http://127.0.0.1:${server.address().port}/`], { stdio: "ignore" });
      child.on("error", reject);
    });
    setTimeout(() => reject(Error("No browser result")), 60000).unref();
  });
  if (result !== "PASS") throw Error(result.slice(0, 900));
  console.log("Player rest checks passed.");
} finally {
  if (child) { const gone = new Promise((r) => child.on("exit", r)); child.kill(); await gone; }
  server?.close();
  try { rmSync(dir, { recursive: true, force: true, maxRetries: 10 }); } catch { /* the browser still has a file open */ }
}
