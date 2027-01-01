// node tests/_nexus_song_panel_test.mjs [path to Edge or Chromium] [screenshot.png [lyrics]]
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
  .replace("./h3_nexus_lyrics.js", moduleURL(web("_lyrics")))
  .replace("./h3_voice_saver.js", moduleURL(readFileSync(new URL("../web/h3_voice_saver.js", import.meta.url), "utf8")))
  .replace("./h3_nexus_viewer.js", moduleURL(web("_viewer").replace(
    'import { api } from "../../scripts/api.js";', "const api = window.nexusApi;").replace("./h3_run_watch.js",
    moduleURL(readFileSync(new URL("../web/h3_run_watch.js", import.meta.url), "utf8")
      .replace('import { api } from "../../scripts/api.js";', "const api = window.nexusApi;")))));

async function test(app, api, show, shots) {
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
  // Time lyrics: whether its model is here, what it answers, what was asked
  const lyr = { ready: false, busy: false, answer: null, wait: null, asked: [] };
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
    else if (path.endsWith("/lyrics/model")) {
      if (lyr.slow) await tick(lyr.slow);
      data = { ready: lyr.ready, busy: lyr.busy, error: "", gb: 3, got: 1.2, name: "Heart", folder: "models" };
    } else if (path.endsWith("/lyrics/download")) { lyr.busy = true; data = { ready: false, busy: true, error: "", gb: 3, got: 0, name: "Heart", folder: "models" }; }
    else if (path.endsWith("/lyrics/time")) { lyr.asked.push(JSON.parse(options.body)); await lyr.wait; data = lyr.answer; if (data.error) return { ok: false, status: 400, json: async () => data }; }
    else if (path.endsWith("/lyrics/convert") || path.endsWith("/lyrics/save")) { lyr.asked.push(JSON.parse(options.body)); data = lyr.answer; }
    else if (path.endsWith("/llm/cancel")) lyr.stop?.();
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
  if (show === 1) return;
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
  // ---- the lyrics under the waveform ----
  {
  rows = []; songFail = false;
  await set({});
  const lane = () => q("[data-lane]"), chips = () => [...lane().children], box = () => q('[data-story] [data-k="dialogue"]');
  const tell = () => q("[data-lsay]").textContent, story = () => st().story;
  const drag = (el, dx, y = 5) => {
    const r = el.getBoundingClientRect(), x = r.left + 2;
    el.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, button: 0, clientX: x, clientY: r.top + y }));
    if (dx) lane().dispatchEvent(new PointerEvent("pointermove", { bubbles: true, clientX: x + dx, clientY: r.top + y }));
    lane().dispatchEvent(new PointerEvent("pointerup", { bubbles: true, clientX: x + dx, clientY: r.top + y }));
  };
  const near = (a, b, by = 0.06) => Math.abs(a - b) < by;
  await set({ song: "song.mp3" });
  check(q(".nx-lyr").hidden, "a single clip has no lyrics row");
  const text0 = "[Verse]\nFirst line here\nAna: Second one\n\nLast of all";
  await set({ song: "song.mp3", prompt_mode: "story", story: { idea: "x", dialogue: text0 } });
  await tick(40);
  check(!q(".nx-lyr").hidden && !chips().length && q("[data-lsave]").disabled && q("[data-lwords]").disabled, "a story has it, empty without times");
  check(q("[data-ltime]").textContent === "Download the model (3 GB)" && !lyr.asked.length, "nothing is fetched before the user asks");
  q("[data-ltime]").click(); await tick(40);
  check(!lyr.busy && /Press again/.test(tell()), "the first press only says what it takes: " + tell());
  q("[data-ltime]").click(); await tick(40);
  check(q("[data-ltime]").disabled && /1.2 of about 3 GB/.test(tell()), "the download shows how far it is: " + tell());
  // Tap: line by line at the playhead
  const audio = () => q("[data-stime]").textContent;
  const goTo = async (t) => { q("[data-stime]").click(); const i = q(".nx-song-tbox"); i.value = String(t); i.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })); await tick(30); };
  await goTo(4); q("[data-ltap]").click();
  check(box().value.split("\n")[1] === "[00:04.00]First line here" && chips().length === 1, "Tap puts the first line at the playhead: " + box().value + audio());
  check(/Tap places Ana: Second one/.test(tell()), "and goes on to the next, past nothing sung: " + tell());
  await goTo(8.5);
  q("[data-swave]").dispatchEvent(new KeyboardEvent("keydown", { key: "t", bubbles: true }));
  await goTo(12); q("[data-ltap]").click();
  check(box().value === "[Verse]\n[00:04.00]First line here\n[00:08.50]Ana: Second one\n\n[00:12.00]Last of all"
    && story().dialogue === box().value, "T does the same, and the rest of the box stays: " + box().value);
  const sent0 = lyr.asked.length;
  q("[data-lwords]").click(); await tick();
  check(!q("[data-lsave]").disabled && lyr.asked.length === sent0 && /Time lyrics finds/.test(tell()), "word times: it says how to get them: " + tell());

  // timing it
  lyr.ready = true; lyr.busy = false;
  await set({ song: "song.mp3", prompt_mode: "story", story: { idea: "x", dialogue: text0 } });
  await tick(2100);
  check(q("[data-ltime]").textContent === "Time lyrics", "the model came: " + q("[data-ltime]").textContent);
  let release;
  lyr.wait = new Promise((r) => { release = r; });
  lyr.answer = { text: "[Verse]\n[00:10.00]First line here\n[00:20.00]Ana: Second one\n\n[00:30.00]Last of all", lines: 3, guessed: 1, draft: false,
    words: { "First line here": [{ o: [0, 1, 2], g: false }], "Ana: Second one": [{ o: [0, 1], g: true }], "Last of all": [{ o: [0, .5, 1], g: false }] } };
  q("[data-llang]").value = "de";
  q("[data-ltime]").click(); await tick();
  check(q("[data-lsay] [data-llmcancel]") && q("[data-ltime]").disabled && q("[data-ltap]").disabled, "Stop beside it, and nothing else to press");
  const before = queue.length;
  q("[data-cb=reroll]").click(); await tick();
  check(queue.length === before, "no render on top of it");
  check(/using the graphics card/.test(q(".nx-strip").textContent), "and it says why");
  release(); await tick(30);
  check(!/using the graphics card/.test(q(".nx-strip").textContent), "until it is done");
  check(lyr.asked.at(-1).text === text0 && lyr.asked.at(-1).language === "de" && lyr.asked.at(-1).song === "song.mp3", "it got the box and the track");
  check(box().value === lyr.answer.text && chips().length === 3 && chips()[1].classList.contains("guess") && !chips()[0].classList.contains("guess"),
    "times in the box, guesses in their own color");
  check(/2 of 3 lines heard/.test(tell()), "and it says so: " + tell());
  const px = lane().clientWidth / DUR, at = (i) => chips()[i].offsetLeft / px;
  check(near(at(0), 10) && near(at(2), 30), "each line sits where it is sung");

  const kept = node.widget.getValue();
  await set({ song: "song.mp3", prompt_mode: "story", story: { idea: "x" } });
  check(!chips().length && !/lines heard/.test(tell()), "another workflow: no lines, no old message");
  node.widget.setValue(kept); await tick(30);
  check(chips().length === 3 && chips()[1].classList.contains("guess"), "a saved workflow keeps the times of its words");

  // a page opened on a saved workflow, the model there or not
  for (const [there, slow] of [[true, 0], [false, 0], [true, 200]]) {
    lyr.ready = there; lyr.slow = slow;
    const page = new Node(); page.id = 7; page.onNodeCreated();
    page.widget.setValue(kept); page.onAdded(); await tick(80 + slow * 2);
    const own = page.root.querySelector("[data-lane]"), first = [...own.children].map((c) => c.offsetLeft / own.clientWidth * DUR);
    page.onRemoved(); page.root.remove();
    check(first.length === 3 && near(first[0], 10) && near(first[1], 20) && near(first[2], 30), "its lines are in place right after loading: " + first);
  }
  lyr.ready = true; lyr.slow = 0;

  // Tap on lines that have their times: only ever the nearest one, so the
  // order stays, and all of it can be taken back
  const starts = () => chips().map((c, i) => Math.round(at(i) * 10) / 10).join();
  const whole = box().value;
  check(q("[data-lundo]").disabled, "nothing to undo yet");
  drag(chips()[0], 0);                         // line 1 picked, the playhead far off
  await goTo(28); q("[data-ltap]").click(); q("[data-ltap]").click();
  check(starts() === "10,20,28" && /Moved/.test(tell()), "the nearest line moves, not the picked one, and only once: " + starts() + tell());
  await goTo(12); q("[data-ltap]").click();
  check(starts() === "12,20,28" && box().value.split("\n").map((l) => l.replace(/^\[\d.*?\]/, "")).join() === whole.split("\n").map((l) => l.replace(/^\[\d.*?\]/, "")).join(), "lines keep their order: " + starts());
  q("[data-swave]").dispatchEvent(new KeyboardEvent("keydown", { key: "z", ctrlKey: true, bubbles: true }));
  q("[data-lundo]").click(); q("[data-lundo]").click();
  check(box().value === whole && starts() === "10,20,30" && chips()[1].classList.contains("guess") && q("[data-lundo]").disabled, "undone, guesses and all: " + starts());
  q("[data-lclear]").click();
  check(!chips().length && box().value === text0, "Clear times leaves the words: " + box().value);
  await goTo(5); q("[data-ltap]").click(); await goTo(9); q("[data-ltap]").click(); await goTo(4.5); q("[data-ltap]").click();
  check(starts() === "4.5,9", "going back while tapping moves the line there, it doesn't put a later one in front: " + starts());
  for (let i = 0; i < 4; i++) q("[data-lundo]").click();
  check(box().value === whole, "all the way back");

  // Follow: zoomed in, and the picture moves under the playhead
  const press = (s) => q(s).click(), span = () => q("[data-sspan]").textContent;
  const headAt = () => q("[data-shead]").offsetLeft / lane().clientWidth, chipAt = (i) => chips()[i].offsetLeft / lane().clientWidth;
  await goTo(20); press("[data-sfollow]");
  check(span() === "12 s" && near(headAt(), 0.35, 0.01) && near(chipAt(1), 0.35, 0.01), "Follow zooms in with the playhead and its line together: " + [span(), headAt(), chipAt(1)]);
  await goTo(21);
  check(near(headAt(), 0.35 + 1 / 12, 0.01) && near(chipAt(1), 0.35, 0.01), "standing still, the picture does too: " + headAt());
  await goTo(40);
  check(near(headAt(), 0.35, 0.01), "a jump out of sight takes it along: " + headAt());
  await goTo(26); press("[data-splay]"); await tick(400);
  check(near(headAt(), 0.35, 0.02) && near(chipAt(2), 0.35 + (30 - Number(audio().match(/:([\d.]+)/)[1])) / 12, 0.03), "playing, it scrolls: " + [headAt(), chipAt(2), audio()]);
  press("[data-splay]"); press("[data-sin]");
  check(span() === "7.2 s" && near(headAt(), 0.35, 0.02), "+ zooms in and Follow stays: " + span());
  press("[data-szoom]");
  check(!span() && q("[data-sout]").disabled && q("[data-sfollow]").getAttribute("aria-pressed") === "false", "Whole track ends it");
  await goTo(20); press("[data-sin]");
  check(span() === "36 s" && near(headAt(), 20 / 60, 0.01) && q("[data-sfollow]").getAttribute("aria-pressed") === "false", "+ works without it, around the playhead: " + [span(), headAt()]);
  press("[data-sout]");
  check(!span(), "- goes back to all of it");

  // on the canvas the node is drawn at the canvas's zoom
  node.root.style.transformOrigin = "0 0"; node.root.style.transform = "scale(0.5)";
  const wave = q("[data-swave]"), wr = wave.getBoundingClientRect(), far = wr.left + wr.width * 0.75;
  wave.dispatchEvent(new PointerEvent("pointermove", { bubbles: true, clientX: far, clientY: wr.top + 20 }));
  check(near(q("[data-shover]").getBoundingClientRect().left, far, 1.5), "the line under the pointer is under the pointer: " + [q("[data-shover]").getBoundingClientRect().left, far]);
  wave.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, button: 0, clientX: far, clientY: wr.top + 20 }));
  wave.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, clientX: far, clientY: wr.top + 20 })); await tick(40);
  check(near(q("[data-shead]").getBoundingClientRect().left, far, 1.5), "and the playhead goes there");
  drag(chips()[0], px * 0.5);
  check(near(at(0), 11), "a bubble moves as far as the pointer does: " + at(0));
  q("[data-lundo]").click();
  node.root.style.transform = "";
  // saving goes to the chain's folder, by the server
  const reply = lyr.answer; lyr.answer = { file: "Nexus/demo/song.lrc" };
  q("[data-lsave]").click(); await tick(30);
  check(lyr.asked.at(-1).chain === "demo" && lyr.asked.at(-1).song === "song.mp3" && lyr.asked.at(-1).text === whole && !lyr.asked.at(-1).words
    && tell() === "Saved as output/Nexus/demo/song.lrc", "it saves in the chain's folder and says where: " + tell());
  q("[data-lwords]").click(); await tick(30);
  check(lyr.asked.at(-1).words["Last of all"][0].o.length === 3, "with the word times when asked");
  lyr.answer = reply;

  // dragging
  const was = lyr.answer.words;
  drag(chips()[0], 0.5 * px);
  q("[data-lundo]").click();
  check(near(at(0), 10) && q("[data-lundo]").disabled, "one Undo takes back a whole drag");
  drag(chips()[0], 0.5 * px);
  check(near(at(0), 10.5) && near(story().word_times["First line here"][0].o[1], 0.5), "a heard line keeps its later words: " + JSON.stringify(story().word_times));
  drag(chips()[1], -3 * px);
  check(near(at(1), 17) && story().word_times["Ana: Second one"][0].o[1] === 1 && !chips()[1].classList.contains("guess"), "a guess moves whole and is none any more");
  drag(chips()[1], -30 * px);
  check(at(1) > at(0) && at(1) < at(0) + 0.2, "a line stays after the one before it");
  check(was["First line here"][0].o[1] === 1, "the answer itself is not touched");
  drag(chips()[2], 0); await tick(40);
  check(/^0:30.00/.test(audio()) && chips()[2].classList.contains("sel") && chips()[2].classList.contains("now"), "a click goes to the line: " + audio());

  // typing in the box shows at once
  box().value = box().value.replace("Last of all", "Last of it"); box().dispatchEvent(new Event("input", { bubbles: true }));
  check(chips()[2].textContent === "Last of it", "an edited line shows its new words");

  // again: asks what to keep first, and never writes over words typed meanwhile
  const asks = lyr.asked.length, done = lyr.answer;
  q("[data-ltime]").click(); await tick();
  check(lyr.asked.length === asks && q("[data-lkeep]") && q("[data-lall]"), "it asks before replacing times");
  lyr.wait = null; lyr.answer = { ...done, text: box().value, words: { "Last of it": [{ o: [0, .3, .9], g: false }] } };
  q("[data-lkeep]").click(); await tick(30);
  check(lyr.asked.at(-1).keep === true && /Your lines stayed/.test(tell()) && !q("[data-lkeep]"), "keeping the lines: " + tell());
  // no word times: Save word times offers to find them
  box().value = "[00:03.00]Nobody timed my words"; box().dispatchEvent(new Event("input", { bubbles: true }));
  q("[data-lwords]").click(); await tick();
  check(q("[data-lkeep]") && !q("[data-lall]"), "Save word times offers to find them, lines kept");
  lyr.answer = done;
  lyr.wait = new Promise((r) => { release = r; });
  q("[data-ltime]").click(); q("[data-lall]").click(); await tick();
  check(lyr.asked.at(-1).keep === false, "or everything again");
  box().value = "Something else"; box().dispatchEvent(new Event("input", { bubbles: true }));
  release(); await tick(30);
  check(box().value === "Something else" && /left alone/.test(tell()), "changed words are left alone: " + tell());
  lyr.wait = null; lyr.answer = { error: "Stopped." };
  q("[data-ltime]").click(); await tick(30);
  check(tell() === "Stopped." && !q("[data-lsay]").classList.contains("err"), "Stop is no error");
  lyr.answer = { text: "[00:01.00]From a file", words: {} };
  // read at once: the test's clock runs ahead of the disk
  Blob.prototype.text = async () => "[00:01.00]From a file";
  const files = new DataTransfer(); files.items.add(new File(["[00:01.00]From a file"], "a.lrc"));
  q("[data-lfile]").files = files.files; q("[data-lfile]").dispatchEvent(new Event("change"));
  await tick(40);
  check(box().value === "[00:01.00]From a file" && near(at(0), 1), "an .lrc loads");
  node.widget.setValue(kept); await tick(30);
  lyr.answer = { text: "[00:11.00]First line here\n[00:15.00]New one", words: {} };
  q("[data-lfile]").files = files.files; q("[data-lfile]").dispatchEvent(new Event("change")); await tick(40);
  check(near(at(0), 11) && story().word_times["First line here"][0].o[2] === 2 && !story().word_times["New one"], "a plain .lrc keeps the word times of the same lines");
  // ---- Help: every link goes somewhere, every topic is drawn ----
  node.widget.setValue(kept); await tick(30);
  const sec = (k) => q(`[data-sec="${k}"]`);
  if (sec("help").getAttribute("aria-expanded") !== "true") sec("help").click();
  const topics = [...node.root.querySelectorAll("[data-help]")], ids = topics.map((t) => t.dataset.help);
  check(topics.length > 20 && new Set(ids).size === ids.length && node.root.querySelectorAll(".nx-help-g").length === 5, "Help has its topics, in 5 groups: " + topics.length);
  const links = [...new Set([...node.root.querySelectorAll("[data-helpgo]")].map((b) => b.dataset.helpgo))];
  const lost = links.filter((l) => /^help:/.test(l) ? !ids.includes(l.slice(5)) : !sec(l));
  check(links.length > 8 && !lost.length, "links that go nowhere: " + lost);
  const raw = topics.filter((t) => /\*\*|\]\(|`|\{|undefined|\[object/.test(t.textContent)).map((t) => t.dataset.help);
  check(!raw.length, "marks left in the text: " + raw);
  const goTopic = q('[data-help="speed"]'); goTopic.open = true; await tick(20);
  check(q('[data-help="speed"] table').getBoundingClientRect().width <= q('[data-help="speed"]').getBoundingClientRect().width, "tables fit the column");
  q('[data-help="speed"] [data-helpgo="speed"]').click(); await tick(20);
  check(sec("speed").getAttribute("aria-expanded") === "true", "a link opens the section");
  const railBox = sec("speed").closest(".nx-rail-scroll").getBoundingClientRect(), secTop = sec("speed").getBoundingClientRect().top;
  check(secTop >= railBox.top - 2 && secTop < railBox.bottom, "and brings it into view: " + [railBox.top, secTop]);
  sec("speed").click(); sec("help").click();

  // ---- room: the bar over the strip, its buttons and the clips folded ----
  node.widget.setValue(kept); await tick(40);
  const tall = (s) => q(s).getBoundingClientRect().height, body = () => tall(".nx-body"), pull = q("[data-spull]");
  const haul = (up) => {
    const r = pull.getBoundingClientRect();
    for (const [t, el, y] of [["pointerdown", pull, 0], ["pointermove", pull, -up], ["pointerup", pull, -up]])
      el.dispatchEvent(new PointerEvent(t, { bubbles: true, button: 0, clientX: r.left + 50, clientY: r.top + 4 + y }));
  };
  const w0 = tall("[data-swave]"), l0 = tall("[data-lane]"), b0 = body();
  haul(100);
  check(near(body(), b0 - 100, 2) && tall("[data-swave]") > w0 + 60 && tall("[data-lane]") > l0 + 20, "up: the strip grows by as much as the bar moved: " + [b0 - body(), w0, tall("[data-swave]")]);
  haul(5000);
  check(body() > 250 && body() < 360, "the columns keep some height: " + body());
  haul(-5000);
  check(tall("[data-swave]") < w0 && body() > b0, "down: the columns grow");
  const small = body();
  await set({}); check(card().hidden, "no track, no strip");
  node.widget.setValue(kept); await tick(40);
  check(near(body(), small, 1), "it comes back as it was left");
  pull.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
  check(near(body(), b0, 1) && near(tall("[data-swave]"), w0, 1), "double-click puts it back");
  q("[data-sfold]").click();
  check(!tall("[data-splay]") && !tall("[data-ltap]") && body() > b0 + 50 && tall("[data-lane]") === l0 && q("[data-sfold]").textContent === "Show buttons", "Hide buttons leaves the waveform and lyrics: " + (body() - b0));
  q("[data-sread]").innerHTML = '<div class="nx-warn">careful</div>';
  check(tall("[data-splay]") > 0, "a warning still shows");
  q("[data-sfold]").click();
  const stage = () => tall("[data-lowcard] .nv-stage"), acts = () => tall("[data-lowcard] .nv-actions"), a0 = acts();
  q("[data-view=low]").click();
  check(acts() < a0 - 30, "one player: no empty row under its buttons: " + [a0, acts()]);
  const s1 = stage(), head = q("[data-lowcard] .nv-shelf-h");
  head.click();
  check(stage() > s1 + 40 && !tall("[data-lowcard] .nv-bar") && head.getAttribute("aria-expanded") === "false", "the scene bar folds: " + (stage() - s1));
  head.click();
  check(near(stage(), s1, 1), "and opens");
  if (show === 3) {
    // ComfyUI's page resets, which the plain test page doesn't have
    const css = document.createElement("style");
    css.textContent = "@layer base{ol,ul,menu{list-style:none;margin:0;padding:0}h1,h2,h3,h4{font-size:inherit;font-weight:inherit}table{border-collapse:collapse}*{margin:0;padding:0}}";
    document.head.append(css);
    await set({});
    sec("help").click(); await tick(20);
    for (const id of shots.split(",")) q(`[data-help="${id}"]`).open = true;
    await tick(30);
    q(`[data-help="${shots.split(",")[0]}"]`).scrollIntoView(); await tick(30);
    return;
  }
  if (show === 2) {
    const names = ["Silver morning on the water", "I was counting every light", "And the river keeps on running", "Running all night", "Hold me closer to the summer", "Never let the engine die", "Time", "And the river keeps on running", "Running all night"];
    const words = {}; let t = 3, box2 = "";
    names.forEach((s, i) => { box2 += `[00:${String(Math.floor(t)).padStart(2, "0")}.00]${s}\n`; (words[s] = words[s] || []).push({ o: s.split(" ").map((_, k) => k * .5), g: i === 4 || i === 6 }); t += i === 3 ? 12 : 5; });
    await set({ song: "song.mp3", prompt_mode: "story", story: { idea: "A band plays by a river.", dialogue: box2, word_times: words } });
    await tick(60); await goTo(9); await tick(60); q("[data-sfollow]").click(); await tick(30);
    haul(90); q("[data-sfold]").click(); q("[data-lowcard] .nv-shelf-h").click(); await tick(60);
    return;
  }
  }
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
    (${test})(app, api, ${shot ? process.argv[4] === "lyrics" ? 2 : process.argv[4]?.startsWith("help=") ? 3 : 1 : 0}, ${JSON.stringify((process.argv[4] || "").slice(5))}).then(() => { document.getElementById("result").textContent = window.failure || "PASS"; },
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
    console.log("All Nexus song panel checks pass.");
  }
} finally {
  rmSync(dir, { recursive: true, force: true, maxRetries: 4 });
}
