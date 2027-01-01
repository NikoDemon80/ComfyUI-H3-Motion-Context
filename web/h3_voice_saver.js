// The Save voice window: a video's sound as a waveform. Drag over the part
// where someone speaks, listen, name it, save. The server keeps the piece
// (nexus_voices.py); this only picks it.

const LEAST = 1, MOST = 15;     // seconds, as in nexus_voices.py
const EDGE = 7;                 // pixels around an end that grab it

export const VOICE_CSS = `
.h3nx.nx-modal .nx-voicebox{height:auto;width:min(820px,94vw);}
.h3nx .nx-vwave{position:relative;height:132px;background:var(--panel2);border:1px solid var(--line);border-radius:var(--rs);overflow:hidden;cursor:text;touch-action:none;}
.h3nx .nx-vwave.edge{cursor:ew-resize;}
.h3nx .nx-vwave canvas{position:absolute;inset:0;width:100%;height:100%;}
.h3nx .nx-vwave i{position:absolute;top:0;bottom:0;width:2px;margin-left:-1px;background:var(--text);pointer-events:none;}
.h3nx .nx-vwave span{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;color:var(--dim);pointer-events:none;}
.h3nx .nx-voice{display:flex;gap:8px;align-items:center;}
.h3nx .nx-voice .nx-in{flex:1;min-width:0;}
.h3nx .nx-voice .nx-reftag{width:5.4em;text-align:right;flex-shrink:0;}
.h3nx .nx-voice.off .nx-in,.h3nx .nx-voice.off .nx-reftag{opacity:.5;}
.h3nx .nx-voice .nx-btn.sm{flex-shrink:0;width:3.6em;padding-left:0;padding-right:0;text-align:center;}
`;

const esc = (s) => String(s ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll('"', "&quot;");
const secs = (t) => `${(Math.round(t * 10) / 10).toFixed(1)} s`;

// opts: { root, host, title, origin, range: {in, out} or null, voices,
//         names: the story's characters, to pick from,
//         read(): the waveform, url(file), save({name, at, end}), closed() }
export function openVoiceSaver(opts) {
  const { root, names = [] } = opts;
  const o = document.createElement("div");
  o.className = "h3nx nx-modal";
  o.dataset.look = root.dataset.look || "obsidian";
  o.setAttribute("style", root.getAttribute("style") || "");
  o.innerHTML = `<div class="nx-card nx-modal-box nx-voicebox" role="dialog" aria-label="Save voice">
    <div class="nx-panel-h"><b>Save voice</b><span>${esc(opts.title)}</span></div>
    <div class="nx-note">Drag over a part where one person speaks. 3 to 10 seconds is plenty, and it works best without music or anyone else talking.</div>
    <div class="nx-vwave" data-wave><canvas></canvas><i data-head hidden></i><span data-wait>Reading the sound...</span></div>
    <div class="nx-row" style="align-items:center">
      <button class="nx-btn" data-play style="width:6em" disabled>Play</button>
      <span class="nx-note" data-len style="flex:1">Nothing marked yet</span>
    </div>
    <div class="nx-row" style="align-items:center">
      <input class="nx-in" data-name list="nx-voice-names" maxlength="60" placeholder="Whose voice is it? Use the name from your prompt" style="flex:1" spellcheck="false"/>
      <datalist id="nx-voice-names">${opts.voices.map((v) => `<option value="${esc(v.name)}"></option>`).join("")}</datalist>
      <button class="nx-btn primary" data-save style="min-width:9em" disabled>Save voice</button>
      <button class="nx-btn" data-close>Close</button>
    </div>
    ${names.length ? `<div class="nx-row" style="align-items:center;flex-wrap:wrap"><span class="nx-note">In this story:</span>${names.map((n) => `<button class="nx-btn sm" data-who="${esc(n)}">${esc(n)}</button>`).join("")}</div>` : ""}
    <div class="nx-msg" data-m></div></div>`;
  const q = (s) => o.querySelector(s);
  const wave = q("[data-wave]"), canvas = q("canvas"), name = q("[data-name]"), msg = q("[data-m]");
  const audio = new Audio();
  let info = null, sel = null, drag = null, saving = false, gone = false, frame = 0;

  const say = (text, bad) => { msg.textContent = text; msg.classList.toggle("err", !!bad); };
  const close = () => {
    if (gone) return;
    gone = true;
    cancelAnimationFrame(frame);
    audio.pause(); audio.removeAttribute("src");
    watch.disconnect();
    o.remove();
    window.removeEventListener("keydown", key, true);
    opts.closed?.();
  };

  const long = () => (sel ? sel.b - sel.a : 0);
  const why = () => !info ? "Reading the sound..."
    : !sel || long() < 0.05 ? "Mark a part of the sound first."
    : long() < LEAST - 0.005 ? `That is ${secs(long())}. Mark at least ${LEAST} second.`
    : long() > MOST + 0.005 ? `That is ${secs(long())}. Mark ${MOST} seconds at most.`
    : !name.value.trim() ? "Type whose voice it is." : "";
  const taken = () => opts.voices.find((v) => v.name.toLowerCase() === name.value.trim().toLowerCase());
  const paint = () => {
    const b = q("[data-save]"), no = why();
    b.disabled = saving || !!no;
    b.title = no || (taken() ? `Replace the voice ${taken().name} has now` : "Keep this part as a voice of this chain");
    b.textContent = saving ? "Saving..." : taken() ? "Replace voice" : "Save voice";
    const bad = long() >= 0.05 && (long() < LEAST - 0.005 || long() > MOST + 0.005);
    const len = q("[data-len]");
    len.textContent = long() < 0.05 ? "Nothing marked yet"
      : `${secs(sel.a)} to ${secs(sel.b)}, ${secs(long())} long${bad ? `. A voice needs ${LEAST} to ${MOST} seconds` : ""}`;
    len.style.color = bad ? "var(--warn)" : "";
    q("[data-play]").textContent = audio.paused ? "Play" : "Stop";
    draw();
  };
  const draw = () => {
    if (!info || !wave.clientWidth) return;
    const dpr = window.devicePixelRatio || 1;
    const W = canvas.width = Math.round(wave.clientWidth * dpr), H = canvas.height = Math.round(wave.clientHeight * dpr);
    const g = canvas.getContext("2d"), css = getComputedStyle(o);
    const color = (k, or) => css.getPropertyValue(k).trim() || or;
    const x = (t) => t / info.duration * W;
    if (sel) {
      g.fillStyle = color("--accent", "#7aa2f7");
      g.globalAlpha = 0.28;
      g.fillRect(x(sel.a), 0, x(sel.b) - x(sel.a), H);
      g.globalAlpha = 1;
      for (const t of [sel.a, sel.b]) g.fillRect(Math.min(W - 2 * dpr, x(t)), 0, 2 * dpr, H);
    }
    const n = Math.floor(W / (2 * dpr)), N = info.peaks.length;
    g.fillStyle = color("--text", "#ddd");
    for (let i = 0; i < n; i++) {
      const a = Math.floor(i / n * N), b = Math.max(a + 1, Math.floor((i + 1) / n * N));
      let v = 0;
      for (let k = a; k < b && k < N; k++) v = Math.max(v, info.peaks[k]);
      const t = (i + 0.5) / n * info.duration, size = Math.max(dpr, v * (H - 12 * dpr));
      g.globalAlpha = !sel || (t >= sel.a && t <= sel.b) ? 0.9 : 0.35;
      g.fillRect(i * 2 * dpr, (H - size) / 2, dpr, size);
    }
    g.globalAlpha = 1;
  };
  const watch = new ResizeObserver(draw);

  // listening: the marked part, or everything while nothing is marked
  const head = q("[data-head]");
  const tick = () => {
    if (gone) return;
    const t = audio.currentTime;
    head.hidden = audio.paused;
    if (info) head.style.left = `${Math.min(100, t / info.duration * 100)}%`;
    if (!audio.paused && sel && t >= sel.b) audio.pause();
    if (audio.paused) { head.hidden = true; paint(); return; }
    frame = requestAnimationFrame(tick);
  };
  const play = () => {
    if (!info) return;
    if (!audio.paused) { audio.pause(); return; }
    if (sel && long() < 0.05) sel = null;
    audio.currentTime = sel ? sel.a : 0;
    audio.play().catch((e) => { if (!gone && e.name !== "AbortError") say(`This can't be played here: ${e.message}`, true); });
  };
  audio.addEventListener("play", () => { cancelAnimationFrame(frame); paint(); tick(); });
  audio.addEventListener("pause", () => { if (!gone) paint(); });

  // marking: drag a new part, or drag either end of the one there is
  const at = (e) => {
    const r = wave.getBoundingClientRect();
    return Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * info.duration;
  };
  const edge = (e) => {
    if (!sel) return "";
    const r = wave.getBoundingClientRect(), px = (t) => r.left + t / info.duration * r.width;
    const a = Math.abs(px(sel.a) - e.clientX), b = Math.abs(px(sel.b) - e.clientX);
    return Math.min(a, b) > EDGE ? "" : a < b ? "a" : "b";
  };
  wave.addEventListener("pointerdown", (e) => {
    if (!info || saving || e.button !== 0) return;
    e.preventDefault();
    audio.pause();
    const which = edge(e);
    drag = which ? sel[which === "a" ? "b" : "a"] : at(e);      // the end that stays
    if (!which) sel = { a: drag, b: drag };
    wave.setPointerCapture(e.pointerId);
    paint();
  });
  wave.addEventListener("pointermove", (e) => {
    if (!info) return;
    if (drag == null) { wave.classList.toggle("edge", !!edge(e)); return; }
    const t = at(e);
    sel = { a: Math.min(drag, t), b: Math.max(drag, t) };
    paint();
  });
  const drop = () => {
    if (drag == null) return;
    drag = null;
    if (long() < 0.05) sel = null;      // a click marks nothing
    say("");
    paint();
  };
  wave.addEventListener("pointerup", drop);
  wave.addEventListener("pointercancel", drop);

  const save = async () => {
    const no = why();
    if (saving) return;
    if (no) { say(no); return; }
    saving = true; audio.pause(); say(""); paint();
    try {
      await opts.save({ name: name.value.trim(), at: sel.a, end: sel.b });
      close();
    } catch (e) {
      saving = false;
      if (!gone) { say(e.message, true); paint(); }
    }
  };
  function key(e) {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
    else if (e.key === " " && e.target !== name && e.target.tagName !== "BUTTON") { e.preventDefault(); e.stopPropagation(); play(); }
  }
  window.addEventListener("keydown", key, true);
  o.addEventListener("keydown", (e) => e.stopPropagation());
  o.addEventListener("pointerdown", (e) => { e.stopPropagation(); if (e.target === o) close(); });
  name.addEventListener("input", () => { say(""); paint(); });
  name.addEventListener("keydown", (e) => { if (e.key === "Enter") save(); });
  o.querySelectorAll("[data-who]").forEach((b) => b.onclick = () => { name.value = b.dataset.who; say(""); paint(); });
  q("[data-play]").onclick = play;
  q("[data-save]").onclick = save;
  q("[data-close]").onclick = close;
  opts.host.appendChild(o);
  watch.observe(wave);
  name.focus();
  opts.read().then((d) => {
    if (gone) return;
    info = d;
    audio.src = opts.url(d.play);
    q("[data-wait]").remove();
    q("[data-play]").disabled = false;
    const r = opts.range;
    if (r && r.in != null && r.out != null && r.out > r.in)
      sel = { a: Math.min(r.in, d.duration), b: Math.min(r.out, d.duration) };
    paint();
  }).catch((e) => {
    if (gone) return;
    q("[data-wait]").textContent = "No sound to show.";
    say(e.message, true);
  });
  return close;
}
