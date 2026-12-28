// node tests/_nexus_song_panel_test.mjs [path to Edge or Chromium] [screenshot.png]
// The audio track in the Nexus panel: the plan on the waveform, the last
// clip's choices, Approve and Chain fitting and stopping, the markers and
// the warnings. Real DOM, ComfyUI's queue and HTTP API stubbed.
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
  .replace("./h3_nexus_viewer.js", moduleURL(web("_viewer").replace(
    'import { api } from "../../scripts/api.js";', "const api = window.nexusApi;").replace("./h3_run_watch.js",
    moduleURL(readFileSync(new URL("../web/h3_run_watch.js", import.meta.url), "utf8")
      .replace('import { api } from "../../scripts/api.js";', "const api = window.nexusApi;")))));

async function test(app, api, show) {
  const check = (ok, msg) => { if (!ok) throw Error(msg); };
  const tick = (ms = 15) => new Promise((r) => setTimeout(r, ms));
  const emit = (name, detail) => api.dispatchEvent(new CustomEvent(name, { detail }));
  const type = "MiniMaxH3MotionContextNexus", DUR = 60;
  // 60 s of 8-bit sound the browser can really play and jump around in
  const n = DUR * 8000, wav = new DataView(new ArrayBuffer(44 + n));
  const put = (at, s) => [...s].forEach((c, i) => wav.setUint8(at + i, c.charCodeAt(0)));
  put(0, "RIFF"); wav.setUint32(4, 36 + n, true); put(8, "WAVEfmt "); wav.setUint32(16, 16, true);
  wav.setUint16(20, 1, true); wav.setUint16(22, 1, true); wav.setUint32(24, 8000, true); wav.setUint32(28, 8000, true);
  wav.setUint16(32, 1, true); wav.setUint16(34, 8, true); put(36, "data"); wav.setUint32(40, n, true);
  for (let i = 0; i < n; i++) wav.setUint8(44 + i, 128);
  const sound = URL.createObjectURL(new Blob([wav], { type: "audio/wav" }));
  let rows = [], queue = [], songs = 0, songFail = false;
  // a chain of clips of these lengths, hold 22, Geiru drop 17, from `start`
  const chainOf = (lengths, start = 0) => {
    let at = 0;
    return lengths.map((frames, i) => {
      if (i) at += lengths[i - 1] - 39;
      return { clip: i + 1, frames, hold: i ? 22 : 0, drop: 17, song: "song.mp3", at: start + at / 24, end: null, last: false };
    });
  };
  api.apiURL = (path) => path.includes("song_x.wav") ? sound : path;
  api.fetchApi = async (path, options = {}) => {
    const url = new URL(path, "https://example.invalid");
    let data = {};
    if (path === "/queue") data = { queue_pending: queue };
    else if (path.endsWith("/models")) data = { spec: { modes: ["t2v", "ref", "i2v"], model_patches: [] }, plugins: [], status: {} };
    else if (url.pathname.endsWith("/song")) {
      songs += 1;
      data = songFail ? { error: "no sound in it" } : { duration: DUR, rate: 44100, play: { filename: "song_x.wav" },
        peaks: Array.from({ length: 1600 }, (_, i) => Math.abs(Math.sin(i / 9) * Math.sin(i / 130)) * 0.8 + 0.15) };
    } else if (url.pathname.endsWith("/chain")) data = { chain: url.searchParams.get("name"), clips: rows.map((r) => r.clip), rows };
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
  const card = () => q(".nx-song"), read = () => q("[data-sread]").textContent;
  const sent = () => JSON.parse(queue.at(-1)[2][1].inputs.nexus_ui);
  const change = (sel, v) => { const el = q(sel); el.value = v; el.dispatchEvent(new Event("change", { bubbles: true })); };
  const set = async (x) => {
    queue = [];
    node.widget.setValue(JSON.stringify({ execState: { chain_folder: "demo", user_prompt: "Test", geiru_drop: true,
      context_length: 22, frames: 124, seed_control: "fixed", lr_refine: false, ...x }, uiState: { open: { song: true, clip: true } } }));
    await tick(); await tick();
  };
  // this panel's run finishes: the clip is in the chain, the prompt done
  const finish = async (made) => {
    const job = sent(), ids = { io_id: job.io_id, request_id: job.job.request_id, prompt_id: queue.at(-1)[1] };
    emit("h3mc-nexus/status", { stage: "started", ...ids });
    if (made) rows = made;
    emit("h3mc-nexus/status", { stage: job.job.kind === "clip" ? "clip" : "upscale", state: "done", ...ids });
    emit("execution_success", { prompt_id: ids.prompt_id });
    await tick(40);
  };

  await set({});
  node.onAdded(); await tick();
  check(card().hidden && q("[data-songadd]") && songs === 0, "no track: no strip, one button to load one");

  // clip 1 from Start
  await set({ song: "song.mp3", song_start: 5 });
  check(!card().hidden && read().includes("Clip 1 0:05.00 to 0:09.46"), `clip 1's kept part: ${read()}`);
  check(read().includes("0:50.54 left after it") && read().includes("15 more clips"), `what is left: ${read()}`);
  check(songs === 1, "the track is read once");

  // the numbers promised: 60 s, 124 frames, hold 22, Geiru drop on
  rows = chainOf(Array(15).fill(124));
  await set({ song: "song.mp3", clip_index: 16 });
  check(read().includes("1.71s past this clip"), `clip 16 leaves 1.7 s: ${read()}`);
  const longer = q("[data-sfit]"), extra = q("[data-skeep]");
  check(longer.dataset.sfit === "175" && extra.textContent.includes("Add clip 17: 90 frames"), `choices: ${longer.textContent}, ${extra.textContent}`);
  if (show) return;
  longer.click();
  check(st().frames === 175 && read().includes("the last clip") && read().includes("0.42s past the end"), `clip 16 at 175 ends it: ${read()}`);
  q("[data-sunfit]").click();
  check(st().frames === 124 && q("[data-skeep]"), "and back to 124");

  // a song that ends just past clip 16: 73 frames would cover it, but can't
  // hold 22 frames and Geiru drop's 17 (#75)
  await set({ song: "song.mp3", clip_index: 16, song_end: 59 });
  check(q("[data-skeep]").textContent.includes("Add clip 17: 90 frames"), `the last clip can hold the one before: ${q("[data-skeep]").textContent}`);
  await set({ song: "song.mp3", clip_index: 16, song_end: 59, geiru_drop: false });
  check(!/: (5|22|39|56) frames/.test(q("[data-spick]").textContent), "and is never under 73");

  // Approve makes clip 17 at 90 frames, and the next Approve stops there
  rows = chainOf(Array(16).fill(124));
  await set({ song: "song.mp3", clip_index: 16 });
  q("[data-cb=approve]").click(); await tick(40);
  check(queue.length === 1 && sent().execState.clip_index === 17 && sent().execState.frames === 90,
    `Approve fits the last clip: ${JSON.stringify([queue.length, st().clip_index, st().frames])}`);
  check(node.root.textContent.includes("its length is now 90 frames"), "and says so");
  await finish(chainOf([...Array(16).fill(124), 90]));
  q("[data-cb=approve]").click(); await tick(40);
  check(queue.length === 1 && st().clip_index === 17 && node.root.textContent.includes("the chain is finished"), "no clip after the end");
  q("[data-cb=reset]").click(); await tick();
  check(st().frames === 124 && st().clip_index === 1, "Reset gives the length back");

  // Chain runs to the end by itself and stops
  rows = chainOf(Array(15).fill(124));
  await set({ song: "song.mp3", clip_index: 15 });
  q("[data-cb=chain]").click(); await tick(40);
  check(queue.length === 1 && sent().execState.clip_index === 16 && sent().execState.frames === 124, "Chain makes clip 16");
  await finish(chainOf(Array(16).fill(124)));
  check(queue.length === 2 && sent().execState.clip_index === 17 && sent().execState.frames === 90, "then clip 17, fitted");
  await finish(chainOf([...Array(16).fill(124), 90]));
  check(queue.length === 2 && q("[data-cb=chain]").textContent === "Chain" && !q("[data-cb=chain]").disabled, "then stops, buttons back");

  // with auto upscale on Approve, the last clip is still upscaled
  await set({ song: "song.mp3", clip_index: 17, frames: 90, auto_upscale: "approve" });
  q("[data-cb=approve]").click(); await tick(40);
  check(queue.length === 1 && sent().job.kind === "upscale" && sent().job.clip === 17, "the last clip is upscaled");
  await finish();
  check(queue.length === 1 && !q("[data-cb=approve]").disabled, "and nothing is made after it");

  // markers
  rows = [];
  await set({ song: "song.mp3", song_start: 2 });
  const more = q("[data-c=song_start]").nextElementSibling;
  more.dispatchEvent(new PointerEvent("pointerdown", { button: 0, bubbles: true }));
  window.dispatchEvent(new PointerEvent("pointerup"));
  check(Math.abs(st().song_start - (2 + 1 / 24)) < 1e-9, `+ is one frame: ${st().song_start}`);
  change("[data-c=song_start]", "12.345");
  check(st().song_start === 12.345, "a typed time is kept as typed");
  change("[data-c=song_end]", "20");
  check(st().song_end === 20 && read().includes("the track ends 2.49s past this clip"), `End shortens the plan: ${read()}`);
  change("[data-c=song_end]", "60");
  check(st().song_end === 0, "End at the end of the file is no marker");
  // the waveform: a click moves the playhead and plays nothing
  const wave = q("[data-swave]"), box = wave.getBoundingClientRect();
  const rect = () => wave.getBoundingClientRect();
  const X = (t) => rect().left + t / DUR * rect().width;
  const ptr = (type, t, x = {}) => wave.dispatchEvent(new PointerEvent(type, { clientX: X(t), clientY: rect().top + (x.top ? 6 : rect().height - 6),
    pointerId: 1, button: 0, bubbles: true, ...x }));
  const tap = (t, x) => { ptr("pointerdown", t, x); ptr("pointerup", t, x); };
  const timeText = () => q("[data-stime]").textContent;
  tap(15);
  await tick(30);
  check(q("[data-splay]").textContent === "Play" && timeText().startsWith("0:15."), `a click only moves the playhead: ${timeText()}`);
  q("[data-sstart]").click();
  check(Math.abs(st().song_start - 15) < 0.2, `Start here takes the playhead: ${st().song_start}`);
  const key = (k, shift = false) => wave.dispatchEvent(new KeyboardEvent("keydown", { key: k, shiftKey: shift, bubbles: true }));
  key("ArrowRight", true); await tick(20);
  check(timeText().startsWith("0:16."), `Shift and Right is a second: ${timeText()}`);
  // a typed time
  q("[data-stime]").click();
  const typed = q("[data-stime] input");
  typed.value = "0:30.5";
  typed.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  await tick(20);
  check(timeText().startsWith("0:30.50"), `a typed time moves the playhead: ${timeText()}`);
  // Start dragged by its handle, snapped to a frame
  ptr("pointerdown", st().song_start); ptr("pointermove", 20.03); ptr("pointerup", 20.03);
  await tick();
  check(Math.abs(st().song_start - 20.03) < 0.05 && Math.abs(st().song_start * 24 - Math.round(st().song_start * 24)) < 1e-6,
    `Start drags and snaps to a frame: ${st().song_start}`);
  // zoom in, and back out with a double-click
  wave.dispatchEvent(new WheelEvent("wheel", { clientX: X(30), deltaY: -600, ctrlKey: true, bubbles: true, cancelable: true }));
  check(!q("[data-szoom]").hidden, "Ctrl and the wheel zoom in");
  wave.dispatchEvent(new MouseEvent("dblclick", { clientX: X(30), clientY: rect().bottom - 6, bubbles: true }));
  check(q("[data-szoom]").hidden, "a double-click shows the whole track");
  // loop, mute and volume
  q("[data-sloop]").click();
  check(q("[data-sloop]").getAttribute("aria-pressed") === "true", "Loop turns on");
  q("[data-sloop]").click();
  const vol = q("[data-svol]"); vol.value = "0.4"; vol.dispatchEvent(new Event("input", { bubbles: true }));
  q("[data-smute]").click();
  const saved = JSON.parse(localStorage.getItem("h3nx.song_volume"));
  check(saved.volume === 0.4 && saved.muted && q("[data-smute]").textContent === "Unmute", `volume and mute are kept: ${JSON.stringify(saved)}`);
  q("[data-smute]").click();
  // clips on the strip: hover says what is there, the number band picks one
  rows = chainOf([124, 124, 124]);
  await set({ song: "song.mp3", clip_index: 4 });
  await tick(30);
  check(!q("[data-sjoin]").disabled, "joins to play once there are clips");
  ptr("pointermove", 7, { top: true });
  check(q("[data-stip]").textContent.includes("Clip 2") && q("[data-stip]").textContent.includes("Click to pick clip 2"), `hover names the clip: ${q("[data-stip]").textContent}`);
  tap(7, { top: true });
  await tick(20);
  check(st().clip_index === 2, `the number band picks the clip: ${st().clip_index}`);
  check(q("[data-slive]").hidden, "no live marker while nothing renders");

  // warnings
  rows = chainOf([124, 124, 124]);
  await set({ song: "song.mp3", clip_index: 1, frames: 141 });
  check(read().includes("it moves clips 2 and 3 0.71s later"), `a new length warns first: ${read()}`);
  rows[1] = { ...rows[1], at: rows[1].at + 1 };
  await set({ song: "song.mp3", clip_index: 4 });
  check(read().includes("Clip 2 was made without this track or for another part"), `a clip out of place: ${read()}`);
  rows = chainOf([124]);
  await set({ song: "song.mp3", clip_index: 4 });
  check(read().includes("depends on the clips before it"), "a gap in the chain");

  // gone again, and a file that cannot be read
  q("[data-songdel]").click(); await tick();
  check(card().hidden && st().song === "", "Remove takes it off");
  songFail = true;
  await set({ song: "bad.mp3" });
  check(card().hidden && node.root.textContent.includes("Could not read the audio track: no sound in it"), "a bad file says why");
  node.onRemoved();
}

const dir = mkdtempSync(join(tmpdir(), "nexus-song-"));
try {
  const file = join(dir, "test.html");
  writeFileSync(file, `<!doctype html><body style="margin:0"><pre id="result"${shot ? ' hidden' : ""}>Not finished</pre>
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
    "--virtual-time-budget=6000", ...(shot ? [`--screenshot=${shot}`] : ["--dump-dom"]), pathToFileURL(file).href],
    { encoding: "utf8", timeout: 60000, maxBuffer: 16 * 1024 * 1024, stdio: ["ignore", "pipe", "pipe"] });
  if (!shot) {
    const result = /<pre id="result">([\s\S]*?)<\/pre>/.exec(html)?.[1];
    if (result !== "PASS") throw Error(result?.slice(0, 700) || "No browser result");
    console.log("All Nexus song panel checks pass.");
  }
} finally {
  rmSync(dir, { recursive: true, force: true, maxRetries: 4 });
}
