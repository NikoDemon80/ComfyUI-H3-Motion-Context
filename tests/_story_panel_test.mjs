// node tests/_story_panel_test.mjs [path to Edge or Chromium]
// The Story panel's real DOM controls against fake routes.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const browser = process.argv[2] || (process.platform === "win32"
  ? String.raw`C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe` : "chromium");
const web = (name) => readFileSync(new URL(`../web/${name}`, import.meta.url), "utf8");
const moduleURL = (code) => "data:text/javascript;base64," + Buffer.from(code).toString("base64");
const API = 'import { api } from "../../scripts/api.js";';
const shared = web("h3_story_panel.js").replace(API, "const api = window.storyApi;")
  .replace("./h3_file_menu.js", moduleURL(web("h3_file_menu.js").replace(API, "const api = window.storyApi;")));
const panel = web("h3_story.js").replace('import { app } from "../../scripts/app.js";', "")
  .replace("./h3_story_panel.js", moduleURL(shared));

async function test() {
  const check = (ok, msg) => { if (!ok) throw Error(msg); };
  const tick = (ms = 20) => new Promise((r) => setTimeout(r, ms));
  const calls = [];
  let refuse = 0;
  const VIEW = {
    chain: "h3_context/clip", kind: "chain", plan: "TITLE: Booth\nCHARACTERS:\n- Natalie", planned: 0,
    beats: [{ n: 1, text: "She sits.", locked: false }, { n: 2, text: "She tells him.", locked: true }],
    clips: [{ clip: 1, prompt: "[Shot 1] Natalie sits.", beat: "She sits.", lines: [{ speaker: "Natalie", text: "Okay." }],
              waiting: [{ speaker: "Jay", text: "No way." }], note: "", edited: false, rendered: true }],
    run_clip: 2, next_write: 2, note: "", refs: [{ n: 1, name: "natalie.png", key: "natalie.png" }, { n: 2, name: null, key: "picture 2" }],
    ref_node: true, mode: "ref",
    timing: { frames: 192, fps: 24, held: 22, trim: 17, unread: [], words: [14, 12] },
  };
  let stateView = VIEW;
  const TWO = { ...VIEW, clips: [...VIEW.clips, { ...VIEW.clips[0], clip: 2, prompt: "[Shot 1] Clip two.", rendered: false }] };
  let prefs = { look: "console", themes: [{ id: "t1", name: "Lemon", bg: "#FFF7B0", panel: "#FFFFFF", accent: "#C03000" }], llm: { model: "qwen.gguf", mmproj: "", ctx: 8192, thinking: false, temperature: null } };
  api.fetchApi = async (path, opts = {}) => {
    const body = opts.body && typeof opts.body === "string" ? JSON.parse(opts.body) : {};
    calls.push({ path, body });
    let result = {};
    if (refuse && path.endsWith("/story/edit")) { refuse--; return { ok: false, status: 409, json: async () => ({ error: "busy" }) }; }
    if (path.endsWith("/story/state")) result = stateView;
    else if (path.endsWith("/story/describe")) result = { ...stateView, started: true };
    else if (path.endsWith("/story/write")) result = { ...VIEW, started: true, busy: true, step: "Starting" };
    else if (path.endsWith("/story/edit")) result = { ...VIEW, note: "Saved." };
    else if (path.endsWith("/nexus/prefs") && opts.method === "POST") {
      const { api_key, ...llm } = body.llm || {};      // the key is kept apart and never sent back
      prefs = { ...prefs, ...body, llm: { ...prefs.llm, ...llm, ...(api_key === undefined ? {} : { api_key_set: !!api_key }) } };
      result = prefs;
    }
    else if (path.endsWith("/nexus/prefs")) result = prefs;
    else if (path.endsWith("/nexus/llm/models") && prefs.llm.own_server && !prefs.llm.online) result = {
      ollama: { service: "own", kind: "ollama", url: "http://box:11434", version: "0.40.26",
        models: [{ id: "qwen:q8", note: "loaded, 27B", loaded: true }, { id: "zeta:latest", note: "" }] },
      basalt: { service: "own", kind: "basalt", url: "http://box:8080", version: "0.12.0", context: 8192, images: false,
        models: [{ id: "Qwen4-35B-A3B", note: "loaded, context 8192, text only", loaded: true }] },
      other: { service: "own", kind: "other", url: "http://box:8080", version: "", models: [{ id: "served.gguf", note: "", loaded: false }] },
    }[prefs.llm.own_kind || "other"];
    else if (path.endsWith("/nexus/llm/models")) result = { models: [{ id: "a/one", note: "free, sees pictures", free: true, sees: true }, { id: "b/two", note: "text only", free: false, sees: false }] };
    else if (path.endsWith("/nexus/llm")) result = { models: ["qwen.gguf", "gemma.gguf"], mmproj: ["mmproj-qwen.gguf"], flags_ok: ["-fa", "-t"] };
    return { ok: true, json: async () => result };
  };
  api.apiURL = (s) => s;
  app.graphToPrompt = async () => ({ output: { "7": { class_type: "MiniMaxH3MotionContextSaveLatent", inputs: { clip_index: 2 } } } });
  const nodeType = function () {};
  await app.ext.beforeRegisterNodeDef(nodeType, { name: "MiniMaxH3MotionContextStory" });
  const node = Object.assign(new nodeType(), {
    id: 12, widgets: [{ name: "story_ui", type: "text" }], setSize(sz) { this.size = sz; }, setDirtyCanvas() {},
    addDOMWidget(name, type, el, opts) { const holder = document.createElement("div"); document.body.appendChild(holder); holder.appendChild(el); this.w = { name, el, y: 30, ...opts }; return this.w; },
  });
  nodeType.prototype.onNodeCreated.call(node);
  await tick(400);
  const root = node.w.el;
  // the holder has no height of its own (as in ComfyUI's newer node style):
  // the panel still takes its height from the node
  check(root.style.height === "720px", `panel sized from the node (${root.style.height})`);
  node.size = [460, 600];
  node.onResize();
  check(root.style.height === "560px", "follows a resize");
  check(!node.widgets.some((w) => w.name === "story_ui" && w.type === "text"), "plain text widget replaced");
  check(root.querySelector("[data-chain]").textContent.includes("h3_context/clip"), "chain shown");
  check(root.querySelectorAll(".st-clip").length === 1, "clip card shown");
  check(root.textContent.includes("Waiting for later clips: Jay: No way."), "waiting lines shown");
  check(root.dataset.look === "console", "Nexus look used");
  // the look can be picked here, and every other node follows
  const pick = root.querySelector("[data-lookpick]");
  check(pick.value === "console" && [...pick.options].map((o) => o.textContent).join() === "Obsidian,Console,Mint Chocolate,Cyber,Lemon", "every look offered, your own too");
  const twin = Object.assign(new nodeType(), { ...node, id: 13, widgets: [], onRemoved: undefined });
  nodeType.prototype.onNodeCreated.call(twin);
  await tick(400);
  const wear = async (v) => { pick.value = v; pick.dispatchEvent(new Event("change")); await tick(); };
  await wear("mint");
  check([root, twin.w.el].every((r) => r.dataset.look === "mint" && r.dataset.over === "light")
    && twin.w.el.querySelector("[data-lookpick]").value === "mint" && prefs.look === "mint", "both nodes change, and it's saved");
  // the LLM setup too: neither node shows, or saves, an old one
  const from = (r) => r.querySelector('[data-llmown][aria-pressed="true"]').dataset.llmown;
  twin.w.el.querySelector('[data-llmown="online"]').click();
  await tick(50);
  check(from(root) === "online" && from(twin.w.el) === "online", "an online service picked on one node shows on the other");
  root.querySelector('[data-llmown="0"]').click();
  await tick(50);
  check(from(root) === "0" && from(twin.w.el) === "0", "and back");
  await wear("custom:t1");
  check([root, twin.w.el].every((r) => r.dataset.look === "custom" && r.style.getPropertyValue("--accent") === "#C03000"
    && r.style.getPropertyValue("--text") === "#17191E") && prefs.look === "custom:t1", "your own look works here");
  await wear("console");
  check(root.style.getPropertyValue("--accent") === "" && !root.dataset.over, "nothing of it stays behind");
  twin.onRemoved();
  await wear("cyber");
  check(twin.w.el.dataset.look === "console" && root.dataset.look === "cyber", "a removed node is let go");
  check(root.querySelector("[data-timing]").textContent === "Each clip: 192 frames, 8.00 s. Room for about 14 spoken words in clip 1, 12 in later ones.", root.querySelector("[data-timing]").textContent);
  check(root.querySelector("[data-refs]").textContent.includes("in H3's order") && root.querySelector('[data-note="picture 2"]')
        && !root.querySelector("[data-addref]"), "references by H3's number, no Add picture with a reference node");
  // typing goes into the value queued with the workflow
  const idea = root.querySelector('[data-k="idea"]');
  idea.value = "Natalie tells Jay about her job";
  idea.dispatchEvent(new Event("input"));
  check(JSON.parse(node.w.getValue()).story.idea === "Natalie tells Jay about her job", "idea serialized");
  // Beats ahead: saved with the workflow, greyed out when the film has a set length
  const ahead = root.querySelector('[data-k="ahead"]'), clipsBox = root.querySelector('[data-k="clips"]');
  check(ahead.value === "6" && !ahead.disabled, "Beats ahead starts at 6");
  ahead.value = "3"; ahead.dispatchEvent(new Event("input"));
  check(JSON.parse(node.w.getValue()).story.ahead === 3, "Beats ahead serialized");
  clipsBox.value = "8"; clipsBox.dispatchEvent(new Event("input"));
  check(ahead.disabled, "greyed out with a set number of clips");
  clipsBox.value = "0"; clipsBox.dispatchEvent(new Event("input"));
  check(!ahead.disabled, "back on when open-ended");
  // Write next
  root.querySelector('[data-act="write"]').click();
  await tick(100);
  const w = calls.find((c) => c.path.endsWith("/story/write"));
  check(w && w.body.ui.idea.startsWith("Natalie") && w.body.graph["7"] && w.body.node === "12", "write sends workflow and settings");
  const st = () => root.querySelector("[data-status]").textContent;
  check(st().includes("Writing") && root.querySelector('[data-act="write"]').disabled
        && !root.querySelector('[data-act="refresh"]').disabled, "write started, buttons held, Refresh free");
  const emit = (detail) => api.dispatchEvent(new CustomEvent("h3mc-story/update", { detail: { node: "12", ...detail } }));
  emit({ step: "Writing the dialogue" });
  await tick();
  check(st().includes("Writing the dialogue"), "progress shown");
  emit({ step: "for another node", node: "99" });
  await tick();
  check(st().includes("Writing the dialogue"), "other nodes' progress ignored");
  const stopBtn = root.querySelector('[data-act="cancel"]');
  check(!stopBtn.hidden && getComputedStyle(stopBtn).display !== "none", "Stop shown while writing");
  // the state check redraws the panel while clip 2 is written
  const redrawn = { ...TWO, busy: true, writing_clip: 2, step: "Writing the prompt" };
  emit({ view: redrawn });
  await tick();
  check([...root.querySelectorAll("[data-rewrite],[data-lock]")].every((x) => x.disabled), "Rewrite and locks stay off after a redraw");
  check(root.querySelector('[data-prompt="2"]').readOnly && !root.querySelector('[data-prompt="1"]').readOnly, "only the prompt being rewritten is closed");
  const early = root.querySelector('[data-prompt="1"]');
  early.value = "Edited meanwhile";
  early.dispatchEvent(new Event("change"));
  emit({ view: redrawn });
  await tick(50);
  check(root.querySelector('[data-prompt="1"]').value === "Edited meanwhile" && !calls.some((c) => c.path.endsWith("/story/edit")), "an edit during a write stays and waits");
  root.querySelector('[data-sec="refs"]').open = true;
  const noteBox = root.querySelector('[data-note="natalie.png"]');
  noteBox.focus();
  emit({ view: { ...redrawn, refs: [...VIEW.refs] } });
  await tick();
  check(document.activeElement === noteBox && noteBox.isConnected, "a reference note keeps its focus through a redraw");
  noteBox.blur();
  stopBtn.click();
  await tick(50);
  check(calls.some((c) => c.path.endsWith("/story/cancel")) && stopBtn.disabled, "Stop sent");
  emit({ step: "Writing the prompt" });
  emit({ view: redrawn });
  await tick();
  check(st().includes("Stopping") && !st().includes("Writing"), "it says Stopping until the write has ended");
  emit({ done: true, error: "", view: { ...TWO, note: "Clip 2 written." } });
  await tick(100);
  const late = calls.find((c) => c.path.endsWith("/story/edit"));
  check(late && late.body.text === "Edited meanwhile" && stopBtn.hidden, "the waiting edit is saved when the write is done");
  calls.length = 0;
  emit({ view: { ...TWO, note: "Clip 2 written." } });
  await tick();
  check(root.querySelectorAll(".st-clip").length === 2 && st().includes("Clip 2 written")
        && !root.querySelector('[data-act="write"]').disabled, "written clip shown, buttons back");
  // the finished event goes missing: the panel's own check finds the clip
  root.querySelector('[data-act="write"]').click();
  await tick(100);
  check(st().includes("Writing"), "second write started");
  const slowBefore = api.fetchApi;
  let statesOut = 0, mostOut = 0;
  api.fetchApi = async (path, opts) => {
    if (!path.endsWith("/story/state")) return slowBefore(path, opts);
    mostOut = Math.max(mostOut, ++statesOut);
    await tick(7000);
    statesOut--;
    return { ok: true, json: async () => ({ ...TWO, busy: true, writing_clip: 2, step: "slow" }) };
  };
  await tick(16500);
  check(mostOut === 1, `one progress question at a time (${mostOut})`);
  api.fetchApi = slowBefore;
  await tick(1500);
  stateView = { ...TWO, busy: false, note: "Clip 2 written." };
  await tick(3500);
  check(!root.querySelector('[data-act="write"]').disabled && st().includes("Clip 2 written"), "missed event recovered by polling");
  // a failure
  root.querySelector('[data-act="write"]').click();
  await tick(100);
  emit({ done: true, error: "model fell over", view: { ...TWO, error: "model fell over" } });
  await tick();
  check(st().includes("Writing failed: model fell over") && !root.querySelector('[data-act="write"]').disabled, "failure shown");
  stateView = VIEW;
  // edit a prompt: saved on clicking out, no button
  check(!root.querySelector("[data-save]") && !root.querySelector("[data-savebeats]"), "no save buttons");
  const pbox = root.querySelector('[data-prompt="1"]');
  pbox.value = "My own prompt";
  pbox.dispatchEvent(new Event("change"));
  await tick(100);
  const e = calls.find((c) => c.path.endsWith("/story/edit"));
  check(e && e.body.clip === 1 && e.body.text === "My own prompt" && st().includes("Clip 1's prompt saved"), "prompt saved on clicking out");
  // refused because a run is writing: kept, and saved when the run reports back
  refuse = 1;
  const rbox = root.querySelector('[data-prompt="1"]');
  rbox.value = "Kept for later";
  rbox.dispatchEvent(new Event("change"));
  await tick(50);
  check(st().includes("is saved when"), "told the edit waits");
  emit({ view: { ...VIEW, note: "" } });
  await tick(80);
  check(calls.filter((c) => c.path.endsWith("/story/edit")).pop().body.text === "Kept for later", "refused edit sent again");
  const editsBefore = calls.filter((c) => c.path.endsWith("/story/edit")).length;
  root.querySelector('[data-prompt="1"]').dispatchEvent(new Event("change"));
  await tick(50);
  check(calls.filter((c) => c.path.endsWith("/story/edit")).length === editsBefore, "unchanged box not saved");
  // a beat edit then Rewrite at once: the save goes first
  const order = [];
  const fetchBefore = api.fetchApi;
  api.fetchApi = async (path, opts) => { order.push(path.split("/").pop()); if (path.endsWith("/story/edit")) await tick(150); return fetchBefore(path, opts); };
  const bbox = root.querySelector('[data-beat="1"]');
  bbox.value = "She stands up.";
  bbox.dispatchEvent(new Event("change"));
  window.confirm = () => true;
  root.querySelector('[data-act="write"]').click();
  await tick(400);
  check(order.indexOf("edit") >= 0 && order.indexOf("edit") < order.indexOf("write"), `beat saved before the write (${order})`);
  const be = calls.filter((c) => c.path.endsWith("/story/edit")).pop();
  check(be.body.beat === 1 && be.body.text === "She stands up.", "beat saved on clicking out");
  api.fetchApi = fetchBefore;
  emit({ done: true, error: "", view: { ...VIEW, note: "ok" } });
  await tick();
  // a refresh while you type leaves the box alone
  root.querySelector('[data-sec="plan"]').open = true;
  const typingBox = root.querySelector('[data-beat="2"]');
  typingBox.focus();
  typingBox.value = "half typed";
  emit({ view: { ...VIEW, note: "refreshed" } });
  await tick();
  check(root.querySelector('[data-beat="2"]') === typingBox && typingBox.value === "half typed", "typing not wiped by a refresh");
  typingBox.value = VIEW.beats[1].text;
  typingBox.blur();
  // every text box has the drag handle, no corner resizer
  root.querySelector('[data-sec="plan"]').open = true;
  root.querySelector('.st-clip[data-clip="1"] details').open = true;
  for (const sel of ['[data-k="idea"]', '[data-k="dialogue"]', '[data-prompt="1"]', '[data-beat="1"]']) {
    const ta = root.querySelector(sel);
    check(ta.parentElement.classList.contains("st-tawrap") && ta.nextElementSibling?.classList.contains("st-tagrip")
          && getComputedStyle(ta).resize === "none", `${sel} has the drag handle`);
  }
  // every kind of box actually grows when dragged, beats included
  for (const sel of ['[data-k="idea"]', '[data-beat="1"]']) {
    const ta = root.querySelector(sel), g = ta.nextElementSibling;
    const h = ta.offsetHeight, gy = g.getBoundingClientRect().top + 3;
    g.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, clientY: gy, pointerId: 1 }));
    g.dispatchEvent(new PointerEvent("pointermove", { bubbles: true, clientY: gy + 60, pointerId: 1 }));
    g.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, clientY: gy + 60, pointerId: 1 }));
    check(Math.abs(ta.offsetHeight - (h + 60)) <= 2, `${sel} grows when dragged (${h} -> ${ta.offsetHeight})`);
    g.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
  }
  // at the bottom of the column the handle stays and the box goes on growing
  {
    const ta = root.querySelector('[data-k="idea"]'), g = ta.nextElementSibling;
    let col = ta.parentElement;
    while (col && !/auto|scroll/.test(getComputedStyle(col).overflowY)) col = col.parentElement;
    check(!!col, "the column scrolls");
    col.scrollTop = 0;
    const from = col.scrollTop, h = ta.offsetHeight, gy = g.getBoundingClientRect().top + 3;
    const floor = Math.min(col.getBoundingClientRect().bottom, innerHeight);
    const wait = (ms) => new Promise((r) => setTimeout(r, ms));
    const send = (name, y) => g.dispatchEvent(new PointerEvent(name, { bubbles: true, clientY: y, pointerId: 1 }));
    // the test's fast clock draws no frames of its own
    const raf = window.requestAnimationFrame, caf = window.cancelAnimationFrame;
    window.requestAnimationFrame = (fn) => setTimeout(() => fn(performance.now()), 16);
    window.cancelAnimationFrame = clearTimeout;
    send("pointerdown", gy); send("pointermove", floor + 5);
    await wait(400);
    const h1 = ta.offsetHeight, s1 = col.scrollTop, at = g.getBoundingClientRect().bottom;
    await wait(400);
    check(ta.offsetHeight > h1 + 20 && col.scrollTop > s1 + 20, `goes on growing at the bottom (${h} -> ${h1} -> ${ta.offsetHeight}, scroll ${from} -> ${s1} -> ${col.scrollTop})`);
    check(Math.abs(g.getBoundingClientRect().bottom - at) <= 3 && at <= floor, `the handle stays in view (${at} -> ${g.getBoundingClientRect().bottom}, column ends at ${floor})`);
    send("pointermove", floor - 60);
    await wait(100);
    const still = [ta.offsetHeight, col.scrollTop];
    await wait(200);
    check(still.join() === [ta.offsetHeight, col.scrollTop].join(), "away from the edge it stops");
    send("pointermove", floor + 5); send("pointerup", floor + 5);
    const end = ta.offsetHeight;
    await wait(200);
    check(ta.offsetHeight === end, "and when it's let go");
    g.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
    col.scrollTop = from;
    window.requestAnimationFrame = raf; window.cancelAnimationFrame = caf;
  }
  const pta = root.querySelector('[data-prompt="1"]'), pgrip = pta.nextElementSibling;
  pgrip.scrollIntoView({ block: "center" });
  const h0 = pta.offsetHeight, y = pgrip.getBoundingClientRect().top + 3;
  pgrip.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, clientY: y, pointerId: 1 }));
  pgrip.dispatchEvent(new PointerEvent("pointermove", { bubbles: true, clientY: y + 80, pointerId: 1 }));
  pgrip.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, clientY: y + 80, pointerId: 1 }));
  check(Math.abs(pta.offsetHeight - (h0 + 80)) <= 2, `drag makes it taller (${h0} -> ${pta.offsetHeight})`);
  emit({ view: { ...VIEW, note: "redrawn" } });
  await tick();
  const pta2 = root.querySelector('[data-prompt="1"]');
  check(pta2 !== pta && Math.abs(pta2.offsetHeight - (h0 + 80)) <= 2, "size kept when the panel redraws");
  pta2.nextElementSibling.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
  check(pta2.style.height === "", "double-click puts it back");
  // the prompt box fills its card
  const card = root.querySelector('.st-clip[data-clip="1"]');
  card.querySelector("details").open = true;
  root.querySelector('[data-sec="clips"]').open = true;
  node.w.el.style.width = "460px";
  await tick();
  const box = card.querySelector('[data-prompt="1"]');
  check(box.getBoundingClientRect().width > card.getBoundingClientRect().width - 40, `prompt box full width (${box.getBoundingClientRect().width} of ${card.getBoundingClientRect().width})`);
  // beat locks
  check(root.querySelector('[data-lock="2"]').classList.contains("on") && !root.querySelector('[data-lock="1"]').classList.contains("on"), "lock state shown");
  root.querySelector('[data-lock="2"]').click();
  await tick(100);
  const u = calls.filter((c) => c.path.endsWith("/story/edit")).pop();
  check(u.body.beat === 2 && u.body.lock === false && !("text" in u.body), "unlock sent");
  root.querySelector('[data-lock="1"]').click();
  await tick(100);
  const l = calls.filter((c) => c.path.endsWith("/story/edit")).pop();
  check(l.body.beat === 1 && l.body.lock === true, "lock sent");
  // Lock all, and Unlock all, which asks first
  const lockAll = () => [...root.querySelectorAll("[data-lockall]")].map((x) => x.dataset.lockall);
  const lastEdit = () => calls.filter((c) => c.path.endsWith("/story/edit")).pop().body;
  check(/1 of 2 beats locked/.test(root.querySelector(".st-lockall").textContent) && lockAll().join() === "1,", "both offered when some are locked");
  root.querySelector('[data-lockall="1"]').click();
  await tick(100);
  check(lastEdit().lock_all === true && !("beat" in lastEdit()), "lock all sent");
  const editsWere = calls.length, unlockAll = root.querySelector('[data-lockall=""]');
  unlockAll.click();
  await tick(100);
  check(calls.length === editsWere && /Click again/.test(unlockAll.textContent) && unlockAll.classList.contains("sure"), "Unlock all asks first");
  unlockAll.click();
  await tick(100);
  check(lastEdit().lock_all === false, "unlock all sent");
  // Rewrite drops the clips after it, so it asks first too; the last clip has none
  const CLIP = VIEW.clips[0];
  emit({ view: { ...VIEW, clips: [{ ...CLIP, clip: 1 }, { ...CLIP, clip: 2 }, { ...CLIP, clip: 3 }] } });
  await tick();
  const writes = () => calls.filter((c) => c.path.endsWith("/story/write")).length;
  const writesWere = writes(), again1 = root.querySelector('[data-rewrite="1"]');
  again1.click();
  await tick(100);
  check(writes() === writesWere && again1.textContent === "Drops the 2 clips after it. Click again", "Rewrite asks before dropping clips");
  emit({ view: { ...VIEW, clips: [{ ...CLIP, clip: 1 }, { ...CLIP, clip: 2 }] } });
  await tick();
  root.querySelector('[data-rewrite="1"]').click();
  check(root.querySelector('[data-rewrite="1"]').textContent === "Drops the clip after it. Click again", "one clip in words");
  // Rewrite takes the next LLM seed, unless the user changed it or the last try failed
  const seedBox = root.querySelector('[data-k="seed"]'), sent = () => calls.filter((c) => c.path.endsWith("/story/write")).at(-1);
  const setSeed = (n) => { seedBox.value = n; seedBox.dispatchEvent(new Event("change", { bubbles: true })); };
  const rewrite = async (seed) => {
    emit({ view: { ...VIEW, clips: [{ ...CLIP, clip: 1, seed }] } }); await tick();
    root.querySelector('[data-rewrite="1"]').click(); await tick(100);
    return [Number(seedBox.value), JSON.stringify(sent()).match(/\\?"seed\\?":(\d+)/)?.[1]].join();
  };
  setSeed(7);
  let took = await rewrite(7);
  check(took === "8,8", "Rewrite adds 1 to the seed and sends it: " + took);
  took = await rewrite(7); check(took === "8,8", "a rewrite that failed keeps its seed: " + took);
  took = await rewrite(8); check(took === "9,9", "and the next one goes on: " + took);
  setSeed(42); took = await rewrite(9); check(took === "42,42", "a seed of your own is used: " + took);
  took = await rewrite(0); check(took === "43,43", "a clip from before seeds were kept: " + took);
  setSeed(4294967295); took = await rewrite(4294967295); check(took === "1,1", "past the last seed: " + took);
  emit({ view: { ...VIEW, clips: [{ ...CLIP, clip: 1, seed: 5 }] } }); await tick();
  check(root.querySelector("[data-pd] summary").textContent === "Prompt (LLM seed 5)", "the card shows its seed");
  const LOCKS = (a, b) => ({ ...VIEW, beats: [{ ...VIEW.beats[0], locked: a }, { ...VIEW.beats[1], locked: b }] });
  emit({ view: LOCKS(true, true) });
  await tick();
  check(lockAll().join() === "", "only Unlock all when every beat is locked");
  emit({ view: LOCKS(false, false) });
  await tick();
  check(lockAll().join() === "1", "only Lock all when none is");
  emit({ view: VIEW });
  await tick();
  // reference note
  const note = root.querySelector('[data-note="natalie.png"]');
  note.value = "Natalie, character sheet";
  note.dispatchEvent(new Event("input"));
  check(JSON.parse(node.w.getValue()).story.ref_notes["natalie.png"] === "Natalie, character sheet", "reference note kept");
  // LLM setting goes to Nexus prefs, not the workflow
  const temp = root.querySelector('[data-l="temperature"]');
  temp.value = "0.7";
  temp.dispatchEvent(new Event("change"));
  await tick(50);
  const p = calls.filter((c) => c.path.endsWith("/nexus/prefs") && c.body.llm).pop();
  check(p && p.body.llm.temperature === 0.7 && !("llm" in JSON.parse(node.w.getValue()).story), "LLM setting saved to prefs only");
  // extra flags: saved to this computer's LLM setup, refused ones warned about
  const flagsBox = root.querySelector('[data-l="flags"]');
  flagsBox.value = "-fa on -t 6 --host 0.0.0.0";
  flagsBox.dispatchEvent(new Event("change"));
  await tick(50);
  const fp = calls.filter((c) => c.path.endsWith("/nexus/prefs") && c.body.llm).pop();
  check(fp && fp.body.llm.flags === "-fa on -t 6 --host 0.0.0.0", "flags saved to the LLM setup");
  check(root.querySelector("[data-llm]").textContent.includes("Not allowed in Extra flags: --host"), "refused flag warned");
  const fb2 = root.querySelector('[data-l="flags"]');
  fb2.value = "-fa on -c 8192";
  fb2.dispatchEvent(new Event("change"));
  await tick(50);
  check(root.querySelector("[data-llm]").textContent.includes("set the context size to 8192"), "small context flag warned");
  check(!("flags" in JSON.parse(node.w.getValue()).story), "flags never in the workflow");
  check(root.querySelector('[data-l="temperature"]').placeholder === "0.7", "empty temperature shows 0.7");
  // your own server or an online service, as in Nexus
  const L = (sel) => root.querySelector(`[data-llm] ${sel}`);
  root.querySelector('[data-sec="llm"]').open = true;
  const setLlm = async (sel, v) => { const el = L(sel); el.value = v; el.dispatchEvent(new Event("change")); await tick(50); };
  const llmSaves = () => calls.filter((c) => c.path.endsWith("/nexus/prefs") && c.body.llm).map((c) => c.body.llm);
  check(L('[data-llmown="0"]').getAttribute("aria-pressed") === "true" && L('[data-l="mmproj"]') && !L("[data-lkey]"), "starts on llama-server");
  L('[data-llmown="1"]').click(); await tick(50);
  check(llmSaves().at(-1).own_server === true && llmSaves().at(-1).online === false && L('[data-l="url"]') && !L('[data-l="mmproj"]')
    && L('[data-l="temperature"]'), "your own server has its own boxes");
  await setLlm('[data-l="url"]', " http://box:8080 ");
  check(llmSaves().at(-1).url === "http://box:8080", "its address is saved");
  // which server: Other to start with, listed the way the online services are
  const kinds = () => [...L('[data-l="own_kind"]').options].map((o) => o.textContent).join("|");
  check(L('[data-l="own_kind"]').value === "other" && kinds() === "Basalt (fast)|Ollama (slow)|Other: llama-server, LM Studio, koboldcpp"
    && L('[data-l="own_model"]').tagName === "INPUT" && L("[data-svcmodels]").textContent === "Connect" && L('[data-l="own_unload"]'),
    "My own server lists the servers it knows, Other picked, with Connect");
  check(/Connected to your server at http:\/\/box:8080\. It lists 1 model\./.test(L("[data-svcmsg]")?.textContent || "")
    && L('[data-l="url"]').value === "http://box:8080", "a typed address connects by itself; Other's address stays as typed");
  // Ollama: Connect and a list of models
  await setLlm('[data-l="own_kind"]', "ollama");
  check(llmSaves().some((x) => x.own_kind === "ollama") && L('[data-l="own_kind"]').value === "ollama"
    && L('[data-l="own_model"]').tagName === "SELECT" && !L('[data-l="own_unload"]') && /Token/.test(L("[data-lkey]").closest("label").textContent)
    && /half Basalt's speed/.test(L("[data-llm]")?.textContent || root.querySelector("[data-llm]").textContent) && L('[data-l="temperature"]'),
    "Ollama has a token, a list, and says what it is");
  check(/Connected to Ollama 0\.40\.26 at http:\/\/box:11434\. It has 2 models/.test(L("[data-svcmsg]").textContent), "picking it connects, and says which Ollama answered");
  check(llmSaves().at(-1).url === "http://box:11434" && L('[data-l="url"]').value === "http://box:11434"
    && L('[data-l="own_model"]').options.length === 3 && L('[data-l="own_model"]').options[1].textContent === "qwen:q8 \u00b7 loaded, 27B", "its models fill the list");
  await setLlm('[data-l="own_model"]', "zeta:latest");
  check(llmSaves().at(-1).own_model === "zeta:latest" && !L("[data-svcgone]"), "a model is picked from it");
  prefs.llm.own_model = "old:one";
  await setLlm('[data-l="max_tokens"]', "");
  check(/old:one is no longer on this server/.test(L("[data-svcgone]")?.textContent || "") && L('[data-l="own_model"]').value === "old:one",
    "a saved model that is gone is said");
  // Basalt: Connect says when it was started without what Story needs
  await setLlm('[data-l="own_kind"]', "basalt");
  const said = L("[data-svcmsg]")?.textContent || "";
  check(/Connected to Basalt 0\.12\.0 at http:\/\/box:8080\. It has 1 model\./.test(said) && /--max-context 32768/.test(said)
    && /--vision dynamic/.test(said) && L('[data-l="own_unload"]') && /Blackwell/.test(root.querySelector("[data-llm]").textContent),
    "Basalt connects, says it is too small and blind for Story, and can be unloaded");
  await setLlm('[data-l="own_kind"]', "other");
  check(llmSaves().at(-1).own_kind === "other" && L('[data-l="own_model"]').tagName === "INPUT" && L('[data-l="own_unload"]'),
    "and back to Other");
  L('[data-llmown="online"]').click(); await tick(50);
  check(JSON.stringify(llmSaves().at(-1)) === '{"online":true}' && prefs.llm.own_server === true, "online leaves your server's choice alone");
  check(L('[data-l="service"]').options.length === 5 && /sent to this service/.test(L("[data-svcmodels]").closest("[data-llm]").textContent)
    && !L('[data-l="temperature"]') && !L('[data-l="mmproj"]') && !L('[data-l="service_url"]'), "five services, what is sent, and no local boxes");
  await setLlm("[data-lkey]", "sk-secret");
  check(llmSaves().at(-1).api_key === "sk-secret" && L("[data-lkey]").value === "" && /^Saved/.test(L("[data-lkey]").placeholder)
    && !!L("[data-lkeydel]") && !root.outerHTML.includes("sk-secret") && !node.w.getValue().includes("sk-secret"), "the key is saved and not kept in the page");
  L("[data-svcmodels]").click(); await tick(50);
  check(L("datalist").options.length === 2 && /2 models found, 1 of them free/.test(L("[data-svcmsg]").textContent), "Find models fills the list");
  await setLlm('[data-l="model_openrouter"]', "a/one");
  check(llmSaves().at(-1).model_openrouter === "a/one" && /free\. It can see/.test(L("[data-svcpick]").textContent) && !L("[data-svcmix]"), "a model is picked");
  await setLlm('[data-l="model_openrouter"]', "openrouter/free");
  check(/free one at random/.test(L("[data-svcmix]").textContent), "the random pick says so");
  await setLlm('[data-l="online_max_tokens"]', "9000");
  check(llmSaves().at(-1).online_max_tokens === 9000, "longest answer is a number");
  // the box being typed in keeps its text when another change draws the section again
  L('[data-l="model_openrouter"]').focus();
  L('[data-l="model_openrouter"]').value = "half a na";
  const longest = L('[data-l="online_max_tokens"]');
  longest.value = ""; longest.dispatchEvent(new Event("change")); await tick(50);
  check(llmSaves().at(-1).online_max_tokens === null && document.activeElement === L('[data-l="model_openrouter"]')
    && document.activeElement.value === "half a na", "typing isn't lost");
  document.activeElement.blur(); await tick(50);
  // a button pressed while a save comes back still gets its click
  const remove = L("[data-lkeydel]");
  remove.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
  await setLlm('[data-l="online_max_tokens"]', "8000");
  check(L("[data-lkeydel]") === remove, "not drawn again under a pressed button");
  remove.dispatchEvent(new PointerEvent("pointerup", { bubbles: true }));
  remove.click(); await tick(50);
  check(llmSaves().at(-1).api_key === "" && !L("[data-lkeydel]") && L('[data-l="online_max_tokens"]').value === "8000", "Remove works, then it's drawn again");
  check(!/online|sk-|openrouter/.test(node.w.getValue()), "none of it is in the workflow");
  L('[data-llmown="0"]').click(); await tick(50);
  check(L('[data-l="mmproj"]') && prefs.llm.model_openrouter === "openrouter/free", "back to llama-server, the service's model kept");
  // typed dialogue: an empty line starts the next clip's
  const dbox = root.querySelector('[data-k="dialogue"]'), dhint = root.querySelector("[data-dhint]");
  const typed = (t) => { dbox.value = t; dbox.dispatchEvent(new Event("input")); return dhint.textContent; };
  emit({ view: { ...VIEW, note: "" } });
  await tick();
  const was = dbox.value;
  typed("");
  check(dhint.hidden, "no dialogue, no hint");
  check(typed("Ana: Hi.\nBen: Hello.\n").includes("by time") && !dhint.hidden, "no empty line: by time");
  const eighteen = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen";
  const three = typed(`Ana: Hi there.\n \n\n-\n\nBen: ${eighteen}`);
  check(three.startsWith("3 blocks: one per clip, clips 1 to 3.") && three.includes("Clip 3 is too long: 18 words, about 12 fit.")
        && !three.includes("Clip 1 is") && !three.includes("Clip 2 is"), three);
  typed(was);
  // music video, joined clips, reference videos and sounds
  const songBox = root.querySelector('[data-k="song"]');
  songBox.checked = true; songBox.dispatchEvent(new Event("change"));
  check(JSON.parse(node.w.getValue()).story.song === true && root.querySelector("[data-dlabel]").textContent === "Lyrics" && dhint.hidden
        && !root.querySelector("[data-songstart]").hidden && !root.querySelector("[data-timing]").textContent.includes("words"), "music video switches the box to lyrics");
  emit({ view: { ...VIEW, note: "", join: { first: 1, last: 3, without: [2] }, clips: [], media: [
    { kind: "Video", n: 1, name: "dance.mp4", key: "video: dance.mp4" }, { kind: "Audio", n: 2, slot: 1, name: "song.mp3", key: "audio: song.mp3" }] } });
  await tick();
  check(root.querySelector("[data-clips]").textContent.includes("Clips 1 to 3 were made without Story")
        && root.querySelector("[data-clips]").textContent.includes("recorded for clip 2"), "joined clips said");
  check(root.querySelector('[data-note="video: dance.mp4"]').placeholder.includes("the LLM watches it")
        && root.querySelector('[data-note="audio: song.mp3"]').placeholder.startsWith("The song")
        && root.querySelectorAll("[data-again]").length === 2, "reference video and sound rows");
  // the LLM's own descriptions show in the boxes, and changing one makes it yours
  const REFS = { ...VIEW, note: "", refs: [{ n: 1, name: "a.png", key: "a.png" }, { n: 2, name: "b.png", key: "b.png" }], told: null, about: "" };
  const noteOf = (k) => root.querySelector(`[data-note="${k}"]`), savedNote = (k) => JSON.parse(node.w.getValue()).story.ref_notes[k];
  emit({ view: { ...REFS, described: { "a.png": "A red door.\nBrass handle." } } });
  await tick();
  check(noteOf("a.png").value === "A red door.\nBrass handle." && !savedNote("a.png") && noteOf("b.png").value === "" && root.querySelectorAll("[data-its]").length === 1,
    "a description the LLM made is shown, and is not a note");
  noteOf("a.png").value = "A blue door.";
  noteOf("a.png").dispatchEvent(new Event("input"));
  check(savedNote("a.png") === "A blue door." && !root.querySelector("[data-its]"), "changed, it's your note");
  // Describe: now, with its progress beside it, and the note is the answer
  stateView = { ...REFS, busy: true, about: "a.png", step: "Describing the picture (waiting for OpenRouter, 5 s)" };
  const again = (k) => root.querySelector(`[data-again="${k}"]`);
  again("a.png").click();
  await tick(50);
  check(calls.filter((c) => c.path.endsWith("/story/describe")).at(-1)?.body.name === "a.png", "Describe asks at once");
  const nowEl = root.querySelector("[data-now]");
  check(/waiting for OpenRouter, 5 s/.test(nowEl?.textContent) && nowEl.previousElementSibling.contains(noteOf("a.png"))
    && /^Describing the picture/.test(root.querySelector("[data-status]").textContent) && !root.querySelector('[data-act="cancel"]').hidden, "progress beside the picture, with Stop");
  stateView = { ...REFS, busy: false, about: "a.png", step: "", note: "Described.", told: { id: 5, key: "a.png", text: "A green door." } };
  emit({ view: stateView, done: true, error: "" });
  await tick();
  check(noteOf("a.png").value === "A green door." && savedNote("a.png") === "A green door." && !root.querySelector("[data-now]")
    && root.querySelector("[data-status]").textContent === "Described.", "the note is the new description");
  stateView = { ...REFS, busy: true, about: "b.png", step: "Describing the picture" };
  again("b.png").click();
  await tick(50);
  stateView = { ...REFS, busy: false, about: "b.png", error: "OpenRouter is busy. Set it under Enhancer." };
  emit({ view: stateView, done: true, error: stateView.error });
  await tick();
  check(/^Not described: OpenRouter is busy\. Set it under LLM/.test(root.querySelector(".st-ref + .st-warn")?.textContent) && !savedNote("b.png")
    && noteOf("a.png").value === "A green door.", "a failure is said beside it, and nothing is lost");
  stateView = VIEW;
  // reference pictures: a small copy, or the picture itself when there is none
  emit({ view: { ...VIEW, refs: [{ n: 1, name: "sub/natalie.png", key: "sub/natalie.png" }] } });
  const pic1 = root.querySelector(".st-ref img");
  check(pic1.getAttribute("src").includes("/nexus/thumb?name=sub%2Fnatalie.png"), "references show small copies");
  pic1.onerror();
  check(pic1.getAttribute("src").startsWith("/view?filename=natalie.png&subfolder=sub"), "or the picture itself");
  songBox.checked = false; songBox.dispatchEvent(new Event("change"));
  check(root.querySelector("[data-songstart]").hidden, "back to dialogue");
  // a change to the workflow: only one the panel shows makes it reload
  const states = () => calls.filter((c) => c.path.endsWith("/story/state")).length;
  let pic = "natalie.png", noise = 1;
  app.graphToPrompt = async () => ({ output: { "1": { class_type: "LoadImage", inputs: { image: pic } },
    "2": { class_type: "MiniMaxH3ReferenceToVideo", inputs: { "ref_images.ref_image_0": ["1", 0], length: 192, prompt: "x" } },
    "3": { class_type: "KSampler", inputs: { seed: noise } } } });
  api.dispatchEvent(new CustomEvent("graphChanged", { detail: {} }));
  await tick(700);
  const s0 = states();
  noise = 2;
  api.dispatchEvent(new CustomEvent("graphChanged", { detail: {} }));
  await tick(700);
  check(states() === s0, "other changes leave the panel alone");
  pic = "bo.png";
  api.dispatchEvent(new CustomEvent("graphChanged", { detail: {} }));
  api.dispatchEvent(new CustomEvent("graphChanged", { detail: {} }));
  await tick(700);
  check(states() === s0 + 1, "a swapped picture reloads the panel, once");
  // wired in while a clip is being written: shown once that's done
  emit({ view: { ...VIEW, busy: true, writing_clip: 2, step: "Writing" } });
  pic = "late.png";
  api.dispatchEvent(new CustomEvent("graphChanged", { detail: {} }));
  await tick(700);
  const s1 = states();
  emit({ done: true, error: "", view: { ...VIEW, note: "Clip 2 written." } });
  await tick(100);
  check(states() === s1 + 1 && root.querySelector("[data-status]").textContent === "Clip 2 written.", "a change during a write shows after it");
  emit({ view: { ...VIEW, note: "", clips: [{ ...VIEW.clips[0], refs_changed: ["<Picture 1>"] }] } });
  await tick();
  check(root.querySelector(".st-clip .st-chip.warn")?.textContent === "references changed"
        && root.querySelector(".st-clip .st-chip.warn").title.includes("<Picture 1>"), "changed references marked");
  // an old take, a used steer and a length the panel can't read
  emit({ view: { ...VIEW, note: "", clips: [{ ...VIEW.clips[0], old_take: true }], timing: { ...VIEW.timing, unread: ["Frames"] } } });
  await tick();
  check(root.querySelector(".st-clip .st-chip.warn")?.textContent === "old take", "old take marked");
  check(root.querySelector("[data-timing]").textContent.includes("can't read it"), "unreadable length said");
  // the steers: one for each clip, written ahead
  const sBox = root.querySelector("[data-steerclip]"), sText = root.querySelector("[data-steertext]");
  const sSaid = () => root.querySelector("[data-steer]").textContent;
  const put = (el, v) => { el.value = v; el.dispatchEvent(new Event("input")); };
  const saved = () => JSON.parse(node.w.getValue()).story;
  const steerView = (more) => emit({ view: { ...TWO, note: "", steer_next: 2, ...more } });
  const chips = () => [...root.querySelectorAll("[data-steergo]")].map((b) => b.textContent).join();
  steerView();
  await tick();
  check(sBox.value === "2" && root.querySelector("[data-steer]").hidden && root.querySelector("[data-steers]").hidden, "starts on the next clip, nothing said without a steer");
  put(sText, "she stands");
  check(sSaid() === "Clip 2 already has a prompt. It's written again with this when it runs." && saved().steers[2] === "she stands", sSaid());
  put(sBox, "1");
  check(sText.value === "" && root.querySelector("[data-steer]").hidden, "another clip, another steer");
  put(sText, "rain");
  check(sSaid().includes("the clips after it are dropped"), sSaid());
  put(sBox, "5"); put(sText, "they kiss");
  check(sSaid() === "Used when clip 5 is written." && chips() === "1,2,5", sSaid() + chips());
  root.querySelector('[data-steergo="2"]').click();
  check(sText.value === "she stands" && sBox.value === "2", "a click goes to that clip's steer");
  root.querySelector('[data-steergo="5"]').click();
  steerView({ steer_used: { 5: "they kiss" }, steer_next: 6 });
  await tick();
  check(sBox.value === "6" && sText.value === "" && chips() === "1,2,5", "once used, the box goes on to the next clip");
  root.querySelector('[data-steergo="5"]').click();
  check(sSaid().startsWith("Used for clip 5."), "a used steer is said");
  put(sBox, "6");
  sText.focus(); put(sText, "the e");
  steerView({ steer_used: { 5: "they kiss" }, steer_next: 7 });
  await tick();
  put(sText, "the end");
  check(saved().steers[6] === "the end" && !saved().steers[7], "typing stays with its clip while the chain moves on");
  sText.blur();
  put(root.querySelector('[data-k="clips"]'), "3");
  check(sSaid() === "Clips is set to 3, so this isn't used.", sSaid());
  put(root.querySelector('[data-k="clips"]'), "0");
  put(sBox, "2");
  steerView({ clips: [TWO.clips[0], { ...TWO.clips[1], edited: true }] });
  await tick();
  check(sSaid().includes("your own edit") && root.querySelector("[data-steer]").className === "st-warn", "an edited clip is said to be kept");
  put(sText, "");
  check(root.querySelector("[data-steer]").hidden && chips() === "1,5,6", "emptied: gone");
  root.querySelector("[data-steerclear]").click();
  check(chips() === "1,5,6", "Clear all asks once");
  root.querySelector("[data-steerclear]").click();
  check(chips() === "" && !Object.keys(saved().steers).length, "cleared");
  // one from 1.3 moves into its clip, unless it was used
  for (const [u, want] of [[{}, "4:old words"], [{ 4: "old words" }, ""]]) {
    node.w.setValue(JSON.stringify({ version: 1, story: { ...saved(), steers: {}, steer: "old words", steer_clip: 4 } }));
    steerView({ steer_used: u });
    await tick();
    check(Object.entries(saved().steers).map((x) => x.join(":")).join() === want && saved().steer === "", "a 1.3 steer: " + JSON.stringify(saved().steers));
  }
  node.w.setValue(JSON.stringify({ version: 1, story: { ...saved(), steers: {}, steer: "", steer_clip: 0 } }));
  await new Promise((r) => setTimeout(r, 400));      // it asks for the story again
  // a finished run updates the panel
  api.dispatchEvent(new CustomEvent("h3mc-story/update", { detail: { node: "12", view: { ...VIEW, note: "Clip 2 already has a prompt, so it runs with it." } } }));
  await tick();
  check(root.querySelector("[data-status]").textContent.includes("already has a prompt"), "run update shown");
  // a First / Last workflow shows its frames
  api.dispatchEvent(new CustomEvent("h3mc-story/update", { detail: { node: "12", view: { ...VIEW, mode: "fl", auto_mode: "fl", refs: [],
    keyframes: { first: "start.png", last: "end.png" } } } }));
  await tick();
  const refsBox = root.querySelector("[data-refs]");
  check(refsBox.textContent.includes("First / Last") && refsBox.textContent.includes("First frame (clip 1 opens on it)")
        && refsBox.querySelector('[data-note="end.png"]') && !refsBox.querySelector("[data-addref]"), "First / Last frames shown");
  // a long story still scrolls all the way down
  const many = Array.from({ length: 12 }, (_, i) => ({ ...VIEW.clips[0], clip: i + 1 }));
  node.size = [460, 540];
  node.onResize();
  api.dispatchEvent(new CustomEvent("h3mc-story/update", { detail: { node: "12", view: { ...VIEW, clips: many } } }));
  await tick();
  const body = root.querySelector(".st-body");
  check(body.scrollHeight > body.clientHeight && body.getBoundingClientRect().bottom <= root.getBoundingClientRect().bottom + 1,
        `scroll area fits inside the node (${body.clientHeight} of ${body.scrollHeight})`);
  // every way of opening and closing the sections: each one keeps its full
  // height, and the last bit of text can be scrolled into view
  const secs = [...root.querySelectorAll(".st-body > details")];
  for (const combo of [["clips"], ["plan"], ["clips", "plan", "refs", "llm", "other"], ["plan", "refs", "llm", "other"]]) {
    secs.forEach((d) => d.open = combo.includes(d.dataset.sec));
    await tick();
    for (const d of secs.filter((x) => x.open)) {
      check(d.getBoundingClientRect().height + 1 >= d.scrollHeight, `section ${d.dataset.sec} squashed with ${combo} open (${d.getBoundingClientRect().height} < ${d.scrollHeight})`);
    }
    body.scrollTop = body.scrollHeight;
    await tick();
    const lastOpen = secs.filter((x) => x.open).pop();
    check(lastOpen.getBoundingClientRect().bottom <= body.getBoundingClientRect().bottom + 1, `bottom reachable with ${combo} open`);
  }
  secs.forEach((d) => d.open = true);
  body.scrollTop = body.scrollHeight;
  await tick();
  const lastCard = root.querySelector('.st-clip[data-clip="12"]');
  const other = root.querySelector('[data-sec="other"]');
  check(other.getBoundingClientRect().bottom <= body.getBoundingClientRect().bottom + 1
        && lastCard.getBoundingClientRect().height > 40, "last section reachable, cards keep their height");
  node.size = [460, 760];
  node.onResize();
  // the canvas never gets the panel's wheel, clicks or typing
  let leaked = 0;
  const spy = () => leaked++;
  for (const ev of ["wheel", "pointerdown", "mousedown", "keydown"]) document.body.addEventListener(ev, spy);
  body.dispatchEvent(new WheelEvent("wheel", { deltaY: 100, bubbles: true }));
  body.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
  root.querySelector('[data-k="idea"]').dispatchEvent(new KeyboardEvent("keydown", { key: "Delete", bubbles: true }));
  check(leaked === 0, `panel events kept from the canvas (${leaked} leaked)`);
  check(getComputedStyle(body).scrollbarWidth === "none", "scrollbar hidden");
  // ComfyUI switches a loading node from a temporary id to its saved one
  node.id = 40;
  api.dispatchEvent(new CustomEvent("h3mc-story/update", { detail: { node: "40", view: { ...VIEW, note: "Clip 1 written by the run." } } }));
  await tick();
  check(root.querySelector("[data-status]").textContent.includes("written by the run"), "message found the node by its current id");
  api.dispatchEvent(new CustomEvent("h3mc-story/update", { detail: { node: "12", step: "stale id" } }));
  await tick();
  check(!root.querySelector("[data-status]").textContent.includes("stale id"), "old id no longer answers");
  // a run ends and its message was lost: the panel reloads anyway
  const before = calls.filter((c) => c.path.endsWith("/story/state")).length;
  stateView = { ...TWO };
  api.dispatchEvent(new CustomEvent("execution_success", { detail: {} }));
  await tick(600);
  check(calls.filter((c) => c.path.endsWith("/story/state")).length === before + 1
        && root.querySelectorAll(".st-clip").length === 2, "reloaded after the run");
  stateView = VIEW;
  // restore from a saved workflow
  node.w.setValue(JSON.stringify({ version: 1, story: { idea: "saved idea", clips: 4 } }));
  await tick(150);
  check(root.querySelector('[data-k="idea"]').value === "saved idea" && root.querySelector('[data-k="clips"]').value === "4", "restored");
}

const dir = mkdtempSync(join(tmpdir(), "h3st-panel-"));
try {
  const file = join(dir, "test.html");
  writeFileSync(file, `<!doctype html><body><pre id="result">Not finished</pre>
    <script>window.onerror = m => window.failure = m;
    window.onunhandledrejection = e => window.failure = e.reason && e.reason.message;</script>
    <script>window.storyApi = new EventTarget();</script>
    <script type="module">
    const app = { registerExtension(ext){this.ext = ext;} }, api = window.storyApi;
    ${panel}
    const report = msg => document.getElementById("result").textContent = msg;
    (${test})().then(() => report(window.failure || "PASS"), e => report(e.stack));
    </script>`);
  const html = execFileSync(browser, ["--headless", "--disable-gpu", "--no-first-run", "--disable-background-networking",
    `--user-data-dir=${join(dir, "profile")}`, "--virtual-time-budget=60000", "--dump-dom", pathToFileURL(file).href],
    { encoding: "utf8", timeout: 30000, maxBuffer: 4 * 1024 * 1024, stdio: ["ignore", "pipe", "pipe"] });
  const result = /<pre id="result">([\s\S]*?)<\/pre>/.exec(html)?.[1];
  if (result !== "PASS") throw Error(result?.slice(0, 900) || "No browser result");
  console.log("Story panel checks passed.");
} finally {
  rmSync(dir, { recursive: true, force: true, maxRetries: 4 });
}
