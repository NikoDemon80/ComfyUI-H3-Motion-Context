// node tests/_clip_editor_test.mjs [path to Edge or Chromium]
// Upload a clip: the editor that picks which part of an uploaded video
// becomes the clip (openClipEditor in h3_nexus_viewer.js). A real browser
// with a real 3 second video; ComfyUI's API stubbed.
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
// the same 3 second video the player test uses
const MOVIE = readFileSync(new URL("./_player_rest_test.mjs", import.meta.url), "utf8")
  .match(/const MOVIE = "([^"]+)"/)[1];

async function test(V, movie) {
  const check = (ok, msg) => { if (!ok) throw Error(msg); };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const until = async (fn, what) => {
    for (let i = 0; i < 300; i++) { if (fn()) return; await sleep(20); }
    throw Error("never: " + what);
  };
  const plan = { length: 22, seconds: 22 / 24, have: 72, have_seconds: 3, longer: true, shorter: false, wanted: 22,
    width: 160, height: 96, width_to: 96, height_to: 96, has_audio: false, clip: 3, chain: "demo", fps: 12, rate: "interpolate" };
  const added = [];
  let asked = null;
  const refList = [{ label: "Picture 1", name: "mira.png", note: "Mira, a red fox", url: window.still }];
  const ed = V.openClipEditor({ src: movie, plan, name: "fox.webm",
    describe: async (start) => { asked = start; return { text: "A fox runs through snow.", transcript_note: "No transcript: no Whisper model in models/whisper." }; },
    refs: () => refList, addRefs: async (files) => { refList.push({ label: `Picture ${refList.length + 1}`, name: files[0].name, note: "", url: window.still }); },
    add: async (o) => { added.push(o); } });
  const box = ed.root, q = (s) => box.querySelector(s);
  check(q("header span").textContent === "Upload as clip 3 of demo", "titled with the clip and chain: " + q("header span").textContent);
  check(q("[data-add]").textContent === "Add as clip 3", "the add button names the clip");
  const what = q("[data-what]").textContent;
  check(/Drag the highlighted part/.test(what) && /fill 96×96/.test(what) && /no sound/.test(what) && /12 fps: in-between frames/.test(what), "says what happens to it: " + what);
  const win = q(".nv-up-win");
  check(Math.abs(parseFloat(win.style.width) - (22 / 24 / 3) * 100) < 0.1 && parseFloat(win.style.left) === 0, "the window is the clip's share of the video");
  const video = q("video");
  await until(() => video.readyState >= 2, "the video loads");

  // click the bar near its end: the window centres there, kept inside
  const tl = q(".nv-up-tl"), r = tl.getBoundingClientRect();
  const at = (x) => ({ clientX: r.left + x * r.width, clientY: r.top + 5, pointerId: 1, bubbles: true });
  tl.dispatchEvent(new PointerEvent("pointerdown", at(0.99)));
  tl.dispatchEvent(new PointerEvent("pointerup", at(0.99)));
  check(Math.abs(ed.start() - (3 - 22 / 24)) < 0.011, "a click at the end puts the window at the end: " + ed.start());
  tl.dispatchEvent(new PointerEvent("pointerdown", at(0.5)));
  tl.dispatchEvent(new PointerEvent("pointermove", at(0.3)));
  tl.dispatchEvent(new PointerEvent("pointerup", at(0.3)));
  check(Math.abs(ed.start() - (1.5 - 22 / 48 - 0.6)) < 0.03, "dragging moves it: " + ed.start());
  tl.dispatchEvent(new PointerEvent("pointerdown", at(0.0)));
  tl.dispatchEvent(new PointerEvent("pointerup", at(0.0)));
  check(ed.start() === 0, "and never before the start");
  document.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }));
  check(Math.abs(ed.start() - 1 / 24) < 0.011, "the arrow keys step a frame: " + ed.start());
  check(q("[data-from]").textContent === "0.04s" && q("[data-to]").textContent === "0.96s", "the times follow: " + q("[data-from]").textContent);

  // the picked part loops
  ed.setStart(1);
  await until(() => !video.seeking && Math.abs(video.currentTime - 1) < 0.1, "plays from the picked start");
  video.play();
  await sleep(1300);
  check(video.currentTime >= 0.95 && video.currentTime <= 1 + 22 / 24 + 0.15, "stays inside the picked part: " + video.currentTime);

  const refs = q("[data-refs]");
  check(refs.querySelectorAll(".nv-up-ref").length === 1 && /Picture 1/.test(refs.textContent) && /Mira, a red fox/.test(refs.textContent),
    "the References show with their labels and notes: " + refs.textContent);
  const dt = new DataTransfer(); dt.items.add(new File([new Uint8Array([137, 80, 78, 71])], "fox2.png", { type: "image/png" }));
  refs.dispatchEvent(new DragEvent("drop", { dataTransfer: dt, bubbles: true, cancelable: true }));
  await until(() => refs.querySelectorAll(".nv-up-ref").length === 2, "a picture dropped on References is added to them");
  check(/Picture 2/.test(refs.textContent), "and numbered after the others");

  q("[data-describe]").click();
  await until(() => q("textarea").value === "A fox runs through snow.", "Describe fills the box");
  check(/no Whisper model/.test(q("[data-what]").textContent), "Describe's transcript note is shown");
  check(asked === 1, "Describe looks at the picked part: " + asked);
  q("textarea").value = "  A fox runs through snow and stops.  ";
  q("[data-add]").click();
  await until(() => !box.isConnected, "Add closes it");
  check(added.length === 1 && added[0].start === 1 && added[0].note === "A fox runs through snow and stops.", "Add hands over the start and the note: " + JSON.stringify(added));

  // shorter than the clip: said, and nothing to drag
  const short = V.openClipEditor({ refs: () => [], src: movie, plan: { ...plan, length: 56, seconds: 56 / 24, have_seconds: 2.5, longer: true, shorter: true, wanted: 124, has_audio: true, fps: 60, rate: "decimate" },
    name: "short.webm", add: async () => { throw Error("The queue said no."); } });
  const sq = (s) => short.root.querySelector(s);
  check(/shorter than the clip length \(5\.17s\)/.test(sq("[data-what]").textContent) && /2\.33s clip \(56 frames\)/.test(sq("[data-what]").textContent) && /60 fps: frames are dropped/.test(sq("[data-what]").textContent), "a short video says it becomes a shorter clip: " + sq("[data-what]").textContent);
  check(!sq("[data-describe]"), "no Describe button without a describer");
  check(/No reference pictures/.test(sq("[data-refs]").textContent) && !sq(".nv-up-addref"), "no references: it says why to add them; no add button without addRefs");
  sq("[data-add]").click();
  await until(() => /The queue said no/.test(sq("[data-what]").textContent), "a failed Add says why");
  check(short.root.isConnected && !sq("[data-add]").disabled, "and stays open to try again");
  document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  check(!short.root.isConnected, "Esc closes it");
}

const page = `<!doctype html><meta charset="utf-8"><body><script type="module">
  const report = (m) => fetch("/done", { method: "POST", body: m });
  try {
    const movie = URL.createObjectURL(await (await fetch("${MOVIE}")).blob());
    const api = window.testApi = new EventTarget();
    api.apiURL = (s) => s;
    const V = await import("${viewer}");
    await (${test})(V, movie);
    report("PASS");
  } catch (e) { report(e.stack || String(e)); }
  </script>`;
const dir = mkdtempSync(join(tmpdir(), "h3-clip-ed-"));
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
        "--autoplay-policy=no-user-gesture-required", "--window-size=1200,900", "--remote-debugging-port=0", `--user-data-dir=${join(dir, "profile")}`,
        `http://127.0.0.1:${server.address().port}/`], { stdio: "ignore" });
      child.on("error", reject);
    });
    setTimeout(() => reject(Error("No browser result")), 60000).unref();
  });
  if (result !== "PASS") throw Error(result.slice(0, 900));
  console.log("Clip editor checks passed.");
} finally {
  if (child) { const gone = new Promise((r) => child.on("exit", r)); child.kill(); await gone; }
  server?.close();
  try { rmSync(dir, { recursive: true, force: true, maxRetries: 10 }); } catch { /* the browser still has a file open */ }
}
