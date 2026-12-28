// H3 file menu: pick from ComfyUI's input and output folders in a menu drawn
// on the panel. The system's own file window takes the page out of full
// screen; this one doesn't. Nexus and Story share it.
//
//   openFileMenu({
//     kind      "image", "video" or "audio" (sound files, and videos for
//               their sound)
//     title     what the files are for
//     max       how many may be picked; 1 picks at once
//     accept    for Browse PC, the system's window
//     from      an element of the panel: its colors are worn
//     names     (names in the input folder) => what to do with the picks
//     files     (File objects) => what to do with files from elsewhere:
//               Browse PC, dropped or pasted
//   }) -> close()

import { api } from "../../scripts/api.js";

const BASE = "/h3_motion_context/nexus";
const PAGE = 120;               // tiles added at a time
const WEAR = ["--bg", "--panel", "--panel2", "--line", "--text", "--dim", "--accent", "--ink", "--warn"];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const host = () => document.fullscreenElement || document.querySelector(".h3nx.nx-fill") || document.body;
const size = (b) => b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : b >= 1e6 ? `${(b / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1e3))} KB`;
const WORD = { image: "pictures", video: "videos", audio: "sounds" };

const CSS = `
.h3fm-o{position:fixed;inset:0;z-index:10002;background:rgba(0,0,0,.65);display:flex;align-items:center;justify-content:center;}
.h3fm{width:min(980px,94vw);height:min(760px,90vh);display:flex;flex-direction:column;background:var(--panel,#1A1D21);color:var(--text,#E8EAED);
  border:1px solid var(--line,#33373D);border-radius:12px;font:13px/1.4 system-ui,sans-serif;overflow:hidden;box-shadow:0 24px 70px rgba(0,0,0,.5);}
.h3fm:focus{outline:none;}
.h3fm *{box-sizing:border-box;scrollbar-color:var(--line,#33373D) transparent;}
.h3fm header,.h3fm footer{display:flex;align-items:center;gap:8px;padding:10px 14px;flex-wrap:wrap;}
.h3fm header{border-bottom:1px solid var(--line,#33373D);}
.h3fm footer{border-top:1px solid var(--line,#33373D);}
.h3fm b{font-size:14px;margin-right:auto;}
.h3fm button,.h3fm input,.h3fm select{font:inherit;color:inherit;background:var(--panel2,#22262B);border:1px solid var(--line,#33373D);border-radius:7px;padding:6px 11px;}
.h3fm button{cursor:pointer;}
.h3fm button:hover,.h3fm input:focus,.h3fm select:focus{border-color:var(--accent,#7AA7FF);outline:none;}
.h3fm button.on,.h3fm button.go{background:var(--accent,#7AA7FF);border-color:var(--accent,#7AA7FF);color:var(--ink,#0A0B0D);font-weight:600;}
.h3fm button:disabled{opacity:.45;cursor:default;}
.h3fm input{flex:1 1 180px;min-width:0;}
.h3fm select{max-width:260px;}
.h3fm .say{flex:1 1 0;min-width:0;color:var(--dim,#9AA1AB);}
.h3fm .say.bad{color:var(--warn,#F0A64A);}
.h3fm .list{flex:1;overflow-y:auto;display:grid;grid-template-columns:repeat(auto-fill,minmax(136px,1fr));grid-auto-rows:max-content;gap:10px;padding:12px 14px;}
.h3fm .none{grid-column:1/-1;padding:40px 10px;text-align:center;color:var(--dim,#9AA1AB);}
.h3fm .tile{position:relative;padding:0;overflow:hidden;text-align:left;display:block;width:100%;}
.h3fm .tile img,.h3fm .tile .snd{display:block;width:100%;height:104px;object-fit:contain;background:#000;}
.h3fm .tile .snd{display:flex;align-items:center;justify-content:center;font-size:30px;color:#9AA1AB;}
.h3fm .tile .nm{display:block;padding:5px 8px 0;font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.h3fm .tile .in{display:block;padding:0 8px 6px;font-size:11px;color:var(--dim,#9AA1AB);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.h3fm .tile.sel{border-color:var(--accent,#7AA7FF);box-shadow:0 0 0 2px var(--accent,#7AA7FF);}
.h3fm .tile .no{position:absolute;top:6px;left:6px;min-width:22px;padding:1px 6px;border-radius:11px;text-align:center;font-weight:700;background:var(--accent,#7AA7FF);color:var(--ink,#0A0B0D);}
`;

let last = "input";             // the folder last looked in, for the next time
let closeOpen = null;           // one menu at a time

export function openFileMenu({ kind, title, max = 1, accept = "", from = null, names, files }) {
  closeOpen?.();
  if (!document.getElementById("h3fm-css")) {
    const s = document.createElement("style");
    s.id = "h3fm-css"; s.textContent = CSS;
    document.head.appendChild(s);
  }
  const many = max > 1;
  const o = document.createElement("div");
  o.className = "h3fm-o";
  if (from) {
    const worn = getComputedStyle(from);
    WEAR.forEach((v) => { const c = worn.getPropertyValue(v).trim(); if (c) o.style.setProperty(v, c); });
  }
  o.innerHTML = `<div class="h3fm" role="dialog" aria-label="${esc(title)}" tabindex="-1">
    <header><b>${esc(title)}</b>
      <button data-in="input" title="ComfyUI's input folder">Input</button>
      <button data-in="output" title="ComfyUI's output folder. A file picked here is copied into input/from_output.">Output</button>
      <button data-x title="Close">✕</button></header>
    <header><input type="text" placeholder="Search" spellcheck="false" autocomplete="off"/>
      <select title="Folder"></select></header>
    <div class="list"></div>
    <footer><button data-pc title="Your computer's own file window. It leaves full screen.">Browse PC...</button>
      <span class="say"></span>${many ? `<button class="go" data-go disabled>Add</button>` : ""}</footer></div>`;
  const $ = (q) => o.querySelector(q);
  const list = $(".list"), find = $("input"), folders = $("select"), said = $(".say"), go = $("[data-go]");
  let all = [], shown = [], drawn = 0, picked = [], where = last, token = 0, busy = false, closed = false;

  const say = (text, bad = false) => { said.textContent = text; said.classList.toggle("bad", bad); };
  const close = () => {
    closed = true;
    window.removeEventListener("keydown", key, true);
    o.remove();
    if (closeOpen === close) closeOpen = null;
  };
  const key = (e) => { if (e.key === "Escape" && !e.isComposing) { e.preventDefault(); e.stopPropagation(); close(); } };
  const dir = (n) => n.includes("/") ? n.slice(0, n.lastIndexOf("/")) : "";
  const hint = () => say(many ? `${picked.length ? `${picked.length} picked. ` : ""}Up to ${max}.` : "Click one to use it.");

  const mark = () => {
    list.querySelectorAll(".tile").forEach((t) => {
      const at = picked.findIndex((p) => p.where === where && p.name === t.dataset.name);
      t.classList.toggle("sel", at >= 0);
      t.querySelector(".no")?.remove();
      if (at >= 0) t.insertAdjacentHTML("beforeend", `<span class="no">${at + 1}</span>`);
    });
    if (go) { go.disabled = busy || !picked.length; go.textContent = picked.length ? `Add ${picked.length}` : "Add"; }
  };
  // files in output are copied into input first: references are read from there
  const use = async (picks) => {
    if (busy || !picks.length) return;
    busy = true; mark();
    try {
      const out = [];
      for (const p of picks) {
        if (p.where === "input") { out.push(p.name); continue; }
        say(`Copying ${p.name.split("/").pop()} into the input folder...`);
        const r = await api.fetchApi(`${BASE}/files/bring`, { timeoutMs: null, method: "POST",
          headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: p.name }) });
        const d = await r.json();
        if (!r.ok || !d.name) throw new Error(d.error || `HTTP ${r.status}`);
        out.push(d.name);
      }
      if (closed) return;
      close();
      names(out);
    } catch (err) { busy = false; mark(); say(`Could not use it: ${err.message || err}`, true); }
  };
  const give = (got) => { if (!busy && got.length) { close(); files(got.slice(0, max)); } };

  const more = () => {
    const next = shown.slice(drawn, drawn + PAGE);
    drawn += next.length;
    list.insertAdjacentHTML("beforeend", next.map((f) => {
      const leaf = f.name.split("/").pop();
      const seen = kind !== "audio" || /\.(mp4|webm|mkv|mov|m4v|avi)$/i.test(leaf);
      const src = api.apiURL(`${BASE}/thumb?${new URLSearchParams({ name: f.name, from: where, t: Math.round(f.time) })}`);
      return `<button class="tile" data-name="${esc(f.name)}" title="${esc(f.name)}">${seen
        ? `<img loading="lazy" decoding="async" draggable="false" alt="" src="${esc(src)}">` : `<span class="snd">♪</span>`}
        <span class="nm">${esc(leaf)}</span><span class="in">${esc([dir(f.name), size(f.size)].filter(Boolean).join(" · "))}</span></button>`;
    }).join(""));
    mark();
  };
  const paint = () => {
    const q = find.value.trim().toLowerCase(), d = folders.value;
    shown = all.filter((f) => (!d || `${dir(f.name)}/`.startsWith(`${d}/`)) && f.name.toLowerCase().includes(q));
    list.textContent = ""; list.scrollTop = 0; drawn = 0;
    if (shown.length) more();
    else list.innerHTML = `<div class="none">${all.length ? "Nothing matches." : `No ${WORD[kind]} in the ${where} folder yet.`}</div>`;
  };
  const load = async () => {
    const mine = ++token;
    last = where;
    o.querySelectorAll("[data-in]").forEach((b) => b.classList.toggle("on", b.dataset.in === where));
    list.innerHTML = `<div class="none">Loading...</div>`;
    folders.innerHTML = `<option value="">All folders</option>`;
    all = []; shown = []; drawn = 0; hint();
    try {
      const r = await api.fetchApi(`${BASE}/files?${new URLSearchParams({ from: where, kind })}`, { timeoutMs: null });
      const d = await r.json();
      if (mine !== token || closed) return;
      if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
      all = d.files || [];
      const dirs = new Set();
      all.forEach((f) => { for (let p = dir(f.name); p; p = dir(p)) dirs.add(p); });
      folders.innerHTML = `<option value="">All folders</option>` + [...dirs].sort((a, b) => a.localeCompare(b))
        .map((p) => `<option value="${esc(p)}">${esc(p)}</option>`).join("");
      paint();
      if (d.more) say(`The newest ${all.length} are listed. ${d.more} older ones are not.`);
    } catch (err) {
      if (mine === token && !closed) list.innerHTML = `<div class="none">Could not list the folder: ${esc(err.message || err)}</div>`;
    }
  };

  // nothing done in the menu reaches the canvas behind it
  ["pointerdown", "mousedown", "dblclick", "wheel", "contextmenu", "keyup"].forEach((n) => o.addEventListener(n, (e) => e.stopPropagation()));
  o.addEventListener("keydown", (e) => e.stopPropagation());
  o.addEventListener("dragover", (e) => { e.preventDefault(); e.stopPropagation(); });
  o.addEventListener("drop", (e) => { e.preventDefault(); e.stopPropagation(); give(Array.from(e.dataTransfer?.files || [])); });
  o.addEventListener("paste", (e) => {
    e.stopPropagation();
    const got = Array.from(e.clipboardData?.files || []);
    if (got.length) { e.preventDefault(); give(got); }
  });
  o.addEventListener("click", (e) => {
    e.stopPropagation();
    if (e.target === o || e.target.closest("[data-x]")) { close(); return; }
    const tab = e.target.closest("[data-in]");
    if (tab) { if (tab.dataset.in !== where) { where = tab.dataset.in; load(); } return; }
    if (e.target.closest("[data-go]")) { use(picked); return; }
    if (e.target.closest("[data-pc]")) {
      const inp = document.createElement("input");
      inp.type = "file"; inp.accept = accept; inp.multiple = many;
      inp.onchange = () => give(Array.from(inp.files || []));
      inp.click();
      return;
    }
    const tile = e.target.closest(".tile");
    if (!tile || busy) return;
    const p = { where, name: tile.dataset.name };
    if (!many) { use([p]); return; }
    const at = picked.findIndex((x) => x.where === where && x.name === p.name);
    if (at >= 0) picked.splice(at, 1);
    else if (picked.length >= max) { say(`No room for more: up to ${max}.`, true); return; }
    else picked.push(p);
    hint(); mark();
  });
  // no small copy of this one: a plain tile
  list.addEventListener("error", (e) => {
    if (e.target.tagName === "IMG") e.target.outerHTML = `<span class="snd">${kind === "image" ? "?" : "▶"}</span>`;
  }, true);
  list.addEventListener("scroll", () => { if (drawn < shown.length && list.scrollTop + list.clientHeight > list.scrollHeight - 400) more(); });
  find.addEventListener("input", paint);
  folders.addEventListener("change", paint);
  window.addEventListener("keydown", key, true);
  closeOpen = close;
  host().appendChild(o);
  o.firstElementChild.focus({ preventScroll: true });
  load();
  return close;
}
