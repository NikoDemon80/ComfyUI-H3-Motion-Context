// The lyrics under Nexus's audio track: every line of Story's lyrics box
// where it is sung, to drag, plus Time lyrics (nexus_lyrics.py), Tap, and
// loading and saving an .lrc. The box itself stays the one place the lyrics
// live, as [mm:ss.xx]line. When each word is sung is kept beside it, in
// word_times: {a line's words: for each time it's sung, {o: seconds from the
// line's start to each word, g: true when nobody heard it, so it's a guess}}.

const STAMP = /\[(\d+):(\d{1,2}(?:[.:]\d+)?)\]/g;
const WORD_STAMP = /<\d+:\d{1,2}(?:[.:]\d+)?>/g;
const TAG_LINE = /^\s*(?:\[[^\]]*\]|-+)\s*$/;
const LANGUAGES = [["", "Language: auto"], ["en", "English"], ["ko", "Korean"], ["ja", "Japanese"], ["zh", "Chinese"],
  ["es", "Spanish"], ["fr", "French"], ["de", "German"], ["it", "Italian"], ["pt", "Portuguese"], ["pl", "Polish"],
  ["ru", "Russian"], ["uk", "Ukrainian"], ["nl", "Dutch"], ["sv", "Swedish"], ["tr", "Turkish"], ["ar", "Arabic"],
  ["hi", "Hindi"], ["id", "Indonesian"], ["vi", "Vietnamese"], ["th", "Thai"]];

export const stampOf = (t) => {
  const cs = Math.max(0, Math.round(t * 100)), two = (n) => String(n).padStart(2, "0");
  return `[${two(Math.floor(cs / 6000))}:${two(Math.floor(cs / 100) % 60)}.${two(cs % 100)}]`;
};

// The box as lines: {row, k, t, text, n}. k: which of a row's times this is
// (a row may have several), t: null without one, n: how many rows with the
// same words came before.
export const linesOf = (text) => {
  const out = [], seen = new Map();
  String(text || "").split("\n").forEach((raw, row) => {
    const bare = raw.replace(STAMP, "").replace(WORD_STAMP, "").trim();
    const n = seen.has(bare) ? seen.get(bare) + 1 : 0;
    seen.set(bare, n);
    if (!/[\p{L}\p{N}]/u.test(bare) || TAG_LINE.test(bare)) return;
    const times = [...raw.matchAll(STAMP)].map((m) => Number(m[1]) * 60 + Number(m[2].replace(":", ".")));
    if (!times.length) out.push({ row, k: 0, t: null, text: bare, n });
    times.forEach((t, k) => out.push({ row, k, t, text: bare, n }));
  });
  return out;
};

const known = (words, l) => {
  const w = words?.[l.text]?.[l.n];
  return Array.isArray(w?.o) ? w : null;
};

// A line gets a new time: {text, words}. A line that was heard keeps the
// rest of its words where they are when only its start is moved a little
// (whole: false), anything else moves the line as it is. Either way the
// user has placed it, so it's no guess any more.
export const retime = (text, words, l, t, whole = false) => {
  const rows = String(text || "").split("\n");
  let k = 0;
  const raw = rows[l.row].replace(WORD_STAMP, "");
  rows[l.row] = l.t == null ? stampOf(t) + raw.trim() : raw.replace(STAMP, (m) => k++ === l.k ? stampOf(t) : m);
  const w = known(words, l);
  let next = words || {};
  if (w) {
    const by = l.t == null ? 0 : t - l.t, all = next[l.text].slice();
    const o = whole || w.g || l.t == null || w.o.length < 2 || by < -2 || by >= w.o[1] - 0.05 ? w.o
      : w.o.map((x, i) => i ? Number((x - by).toFixed(2)) : 0);
    all[l.n] = { o, g: false };
    next = { ...next, [l.text]: all };
  }
  return { text: rows.join("\n"), words: next };
};

export const LYRICS_CSS = `
.h3nx .nx-lyr{display:flex;flex-direction:column;gap:8px;}
.h3nx .nx-lyr[hidden]{display:none;}
.h3nx .nx-lyr-lane{position:relative;height:calc(var(--fs) * 2 * max(.8,var(--tall,1)));border-radius:var(--rs);background:var(--stage);overflow:hidden;touch-action:none;}
.h3nx .nx-lyr-lane:empty{display:none;}
.h3nx .nx-lyr-line{position:absolute;top:2px;bottom:2px;box-sizing:border-box;padding:0 5px;border-radius:4px;border-left:2px solid var(--ok);background:color-mix(in srgb,var(--ok) 24%,transparent);color:#fff;font-size:calc(var(--fs) * .8 * clamp(1,var(--tall,1),1.7));line-height:calc(var(--fs) * 2 * max(.8,var(--tall,1)) - 4px);white-space:nowrap;overflow:hidden;cursor:ew-resize;user-select:none;}
.h3nx .nx-lyr-line.guess{border-left-color:var(--warn);background:color-mix(in srgb,var(--warn) 26%,transparent);}
.h3nx .nx-lyr-line.now{background:color-mix(in srgb,var(--ok) 62%,transparent);}
.h3nx .nx-lyr-line.guess.now{background:color-mix(in srgb,var(--warn) 62%,transparent);}
.h3nx .nx-lyr-line.sel{box-shadow:inset 0 0 0 2px #fff;z-index:1;}
.h3nx .nx-lyr-say{flex:1 1 calc(var(--fs) * 18);min-width:0;font-size:.86em;line-height:1.45;}
.h3nx .nx-lyr-say.err{color:var(--warn);}
.h3nx .nx-lyr-say b{color:var(--accent);}
.h3nx .nx-lyr select.nx-in{width:auto;font-size:.86em;}
`;

/* host: on() whether the row shows, busy() whether timing may not start
   (with why()), text(), words(), put(text, words), song() the track's name, chain() the chain folder's,
   time() of the playhead, dur(), view() [from, to] on screen, seek(t),
   play(from, to), focus() the waveform for its keys, wheel(event), esc, get(path), post(path, body),
   run(what, work) which shows and stops the work, working() its line. */
export function createLyrics(host) {
  const { esc } = host;
  const el = document.createElement("div");
  el.className = "nx-lyr";
  el.hidden = true;
  el.innerHTML = `
    <div class="nx-lyr-lane" data-lane aria-label="Lyrics. Drag a line to where it is sung."></div>
    <div class="nx-song-row">
      <button class="nx-btn sm" data-ltime></button>
      <select class="nx-in" data-llang title="The language that is sung. Auto goes by the letters of your lyrics, and takes the Latin alphabet for English.">${LANGUAGES.map(([v, t]) => `<option value="${v}">${t}</option>`).join("")}</select>
      <button class="nx-btn sm" data-ltap></button>
      <button class="nx-btn sm" data-lundo title="Take back the last change made here: a tap, a drag, Time lyrics, Load or Clear (Ctrl+Z)">Undo</button>
      <button class="nx-btn sm" data-lclear title="Take the times off every line, to tap the whole song in from the start">Clear times</button>
      <button class="nx-btn sm" data-lload title="Put an .lrc file's lyrics and times in the box">Load .lrc</button>
      <button class="nx-btn sm" data-lsave title="Save the lyrics with a time on every line, in the chain's folder. The next save goes over it.">Save .lrc</button>
      <button class="nx-btn sm" data-lwords title="Save an .lrc with a time on every word as well, in the chain's folder. The next save goes over it. Not every player can read those.">Save word times</button>
      <div class="nx-lyr-say" data-lsay></div>
    </div>
    <input type="file" accept=".lrc,.txt" data-lfile hidden/>`;
  const $ = (s) => el.querySelector(s);
  const lane = $("[data-lane]");
  let lines = [], shown = null, chips = [], sel = null, drag = null;
  let msg = "", err = false, ask = "", model = null, poll = null, gone = false, looked = false;
  const past = [];

  const say = (text, bad = false) => { ask = ""; msg = text; err = bad; paint(); };
  const put = (text, words) => { ask = ""; host.put(text, words); read(true); draw(); };
  const isSel = (l) => sel && l.row === sel.row && l.k === sel.k;
  const timed = () => lines.filter((l) => l.t != null).sort((a, b) => a.t - b.t || a.row - b.row);

  // the box may have been typed in since
  const read = (mine = false) => {
    const text = host.text(), words = host.words();
    if (shown && shown.text === text && shown.words === words) return;
    if (shown && !mine) { msg = ask = ""; err = false; past.length = 0; }
    shown = { text, words };
    lines = linesOf(text);
    if (sel && !lines.some(isSel)) sel = null;
    const list = timed();
    lane.replaceChildren(...list.map((l) => {
      const c = document.createElement("div"), w = known(words, l);
      c.className = "nx-lyr-line" + (w?.g ? " guess" : "") + (isSel(l) ? " sel" : "");
      c.textContent = l.text;
      return c;
    }));
    chips = list.map((l, i) => {
      const w = known(words, l), next = list[i + 1];
      const sung = w ? w.o[w.o.length - 1] + 0.5 : Math.max(1.5, l.text.split(/\s+/).length / 1.5);
      return { l, el: lane.children[i], end: Math.min(l.t + sung, next ? next.t : Infinity) };
    });
  };
  // every line where it is on the stretch in view, in percent, so it stays
  // right whatever the width is or becomes
  const lay = () => {
    const [a, b] = host.view(), W = lane.clientWidth;
    for (const c of chips) {
      const x = (c.l.t - a) / (b - a) * 100, w = (c.end - c.l.t) / (b - a) * 100;
      c.el.style.display = x + w < 0 || x > 100 ? "none" : "";
      c.el.style.left = `${x}%`;
      c.el.style.width = `max(3px, calc(${w}% - 1px))`;
      c.el.style.padding = W && w / 100 * W < 14 ? "0" : "";
    }
  };
  const draw = () => { paint(); head(); };
  // the line under the playhead lights up
  let lit = null;
  const head = () => {
    if (el.hidden) return;
    const t = host.time(), now = chips.find((c) => t >= c.l.t - 0.01 && t < c.end) || null;
    if (now?.el === lit) return;
    lit?.classList.remove("now");
    now?.el.classList.add("now");
    lit = now?.el || null;
    status();
  };

  // The line Tap is for, and never one that would jump over another: the
  // first line without a time that belongs where the playhead is, else the
  // line that starts nearest to it.
  const openAt = (t) => {
    for (let i = 0; i < lines.length; i++) {
      if (lines[i].t != null) continue;
      const prev = lines.slice(0, i).reverse().find((l) => l.t != null), next = lines.slice(i).find((l) => l.t != null);
      if ((!prev || prev.t < t) && (!next || next.t > t)) return lines[i];
    }
    return null;
  };
  const target = () => {
    const t = host.time();
    return openAt(t) || timed().reduce((best, l) => !best || Math.abs(l.t - t) < Math.abs(best.t - t) ? l : best, null);
  };
  const cut = (s) => s.length > 60 ? `${s.slice(0, 58)}...` : s;
  const tap = () => {
    if (!host.on() || host.working()) return;
    read();
    const l = target(), t = Math.round(host.time() * 100) / 100;
    if (!l) { say("Put the lyrics in Story's Lyrics box first, then tap each line in as it is sung.", true); return; }
    const { text, words } = retime(host.text(), host.words(), l, t, true);
    remember();
    sel = { row: l.row, k: l.k };
    err = false;
    msg = l.t != null ? `Moved ${(Math.abs(t - l.t)).toFixed(2)} s ${t < l.t ? "earlier" : "later"}: ${cut(l.text)}`
      : lines.filter((x) => x.t == null).length === 1 ? "That was the last line without a time." : "";
    put(text, words);
  };
  // every change made here can be taken back, until the box is typed in
  const remember = (text = host.text(), words = host.words()) => { past.push({ text, words }); if (past.length > 100) past.shift(); };
  const undo = () => {
    read();
    const was = past.pop();
    if (!was || host.working()) return;
    sel = null; msg = "Undone."; err = false;
    put(was.text, was.words);
  };
  const clear = () => {
    remember();
    sel = null; err = false;
    msg = "Times cleared. Play the track and Tap each line in, or press Undo.";
    put(host.text().replace(STAMP, "").replace(WORD_STAMP, ""), {});
  };

  const status = () => {
    const box = $("[data-lsay]");
    if (host.working()) return;                 // the line with Stop is there
    const open = lines.filter((l) => l.t == null).length, tm = timed();
    const guess = tm.filter((l) => known(host.words(), l)?.g).length;
    const now = chips.find((c) => c.el === lit), next = open && openAt(host.time() + 0.02);
    let html = "";
    if (ask) html = `${ask === "words" ? "The words have no times yet." : "Your lines have times already."}
      <button class="nx-btn sm primary" data-lkeep title="Listens to the track, finds when each word is sung, and leaves every line exactly where it is">Keep my lines, find the words</button>
      ${ask === "words" ? "" : `<button class="nx-btn sm" data-lall title="Listens to the track and gives every line a new time. Undo brings yours back.">Time everything again</button>`}`;
    else if (msg) html = esc(msg);
    else if (tm.length && next) html = `Tap places <b>${esc(cut(next.text))}</b>`;
    else if (model?.busy) html = `Downloading the model: ${model.got} of about ${model.gb} GB. You can go on working.`;
    else if (tm.length && open) html = `${open} line${open === 1 ? " has" : "s have"} no time, so Story leaves ${open === 1 ? "it" : "them"} out.`;
    else if (now) html = esc(cut(now.l.text));
    else if (guess) html = `${guess} line${guess === 1 ? " is a guess" : "s are guesses"}, in orange. Listen to ${guess === 1 ? "it" : "them"} and drag ${guess === 1 ? "it" : "them"} into place.`;
    else if (!lines.length) html = "Your lyrics go in Story's Lyrics box. Leave it empty and Time lyrics writes down what it hears.";
    box.classList.toggle("err", err && !!msg);
    if (box.dataset.html !== html) { box.dataset.html = html; box.innerHTML = html; }
  };
  const paint = () => {
    const on = host.on();
    el.hidden = !on;
    if (!on) return;
    read();
    lay();
    const why = host.why(), work = host.working(), box = $("[data-lsay]");
    if (work) {
      if (!box.querySelector("[data-llmcancel]")) { delete box.dataset.html; box.classList.remove("err"); host.showWork(box); }
    } else status();
    const go = $("[data-ltime]");
    const get = model && !model.ready;
    go.textContent = model?.busy ? "Downloading" : get ? `Download the model (${model.gb} GB)` : "Time lyrics";
    go.title = get ? `Time lyrics needs ${model.name}, about ${model.gb} GB from Hugging Face, once. It goes in ${model.folder}. If you have the files already, put them there.`
      : why || "Listen to the track and find when each line and word of the lyrics is sung. With the Lyrics box empty, writes down what it hears.";
    go.disabled = !!work || !!model?.busy || (!get && !!why);
    const t = $("[data-ltap]");
    t.textContent = "Tap";
    t.title = "Play the track and tap as each line starts (T). A line without a time goes in at the playhead. Once they all have one, the line nearest the playhead moves to it. Lines never jump over each other.";
    for (const s of ["[data-ltap]", "[data-lload]", "[data-llang]"]) $(s).disabled = !!work;
    $("[data-lundo]").disabled = !!work || !past.length;
    $("[data-lclear]").disabled = !!work || !timed().length;
    $("[data-lsave]").disabled = !timed().length;
    $("[data-lwords]").disabled = !timed().length;
  };

  const askModel = async () => {
    clearTimeout(poll);
    try {
      const was = model;
      model = await host.get("/lyrics/model");
      if (gone) return;
      if (model.error && !model.busy) { msg = model.error; err = true; }
      else if (was?.busy && model.ready) { msg = "The model is here. Press Time lyrics."; err = false; }
    } catch { /* asked again on the next press */ }
    if (model?.busy) poll = setTimeout(askModel, 2000);
    paint();
  };
  // keep: lines that have a time stay where they are, only their words get one
  const time = async (keep = false) => {
    const text = host.text();
    ask = "";
    msg = ""; err = false; sel = null;
    try {
      const d = await host.run("Timing the lyrics", () => host.post("/lyrics/time", { song: host.song(), text, keep, language: $("[data-llang]").value }));
      if (gone) return;
      if (host.text() !== text) { say("The lyrics were changed while it listened, so they were left alone. Press Time lyrics again.", true); return; }
      remember();
      put(d.text, d.words);
      const good = d.lines - d.guessed;
      if (keep) {
        say(`Word times found for ${good} of ${d.lines} lines${d.guessed ? ", the rest are spaced evenly" : ""}. Your lines stayed where they were.`);
        return;
      }
      say(d.draft ? `A first draft: ${d.lines} lines. Correct the words in the Lyrics box, then press Time lyrics again.`
        : `${good} of ${d.lines} lines heard.${d.guessed ? ` The other ${d.guessed === 1 ? "one is a guess" : `${d.guessed} are guesses`}, in orange: drag ${d.guessed === 1 ? "it" : "them"} into place.` : ""} Play the track to check.`);
    } catch (e) {
      if (!gone) say(e.message, e.message !== "Stopped.");
    }
  };
  $("[data-ltime]").onclick = async (e) => {
    e.stopPropagation();
    const told = model && !model.ready;          // the button said Download
    if (!model) await askModel();
    // the files may have been put there by hand since
    else if (told) {
      await askModel();
      if (model?.ready) { say("The model is here. Press Time lyrics."); return; }
      if (model?.lacks && !looked) {
        looked = true;
        say(`${model.lacks}. Put it there, or press Download again to get it.`, true);
        return;
      }
    }
    if (!model) { say("Nexus didn't answer. Is ComfyUI running?", true); return; }
    if (!model.ready) {
      if (!told) { say(`This needs a model that listens to singing: about ${model.gb} GB, once. Press Download to get it.`); return; }
      if (!looked) {
        looked = true;
        say(`Gets about ${model.gb} GB. Press again to start. If you have the files, put them in ${model.folder} instead.`);
        return;
      }
      looked = false;
      msg = ""; err = false;
      try { model = await host.post("/lyrics/download", {}); } catch (x) { say(x.message, true); return; }
      askModel();
      return;
    }
    // lines placed already are only replaced when the user says so
    if (timed().length) { ask = "time"; msg = ""; paint(); } else time();
  };
  el.addEventListener("click", (e) => {
    const keep = e.target.matches?.("[data-lkeep]");
    if (!keep && !e.target.matches?.("[data-lall]")) return;
    e.stopPropagation();
    time(keep);
  });
  $("[data-ltap]").onclick = (e) => { e.stopPropagation(); tap(); };
  $("[data-lundo]").onclick = (e) => { e.stopPropagation(); undo(); };
  $("[data-lclear]").onclick = (e) => { e.stopPropagation(); clear(); };
  const file = $("[data-lfile]");
  $("[data-lload]").onclick = (e) => { e.stopPropagation(); file.value = ""; file.click(); };
  const open = async (f) => {
    try {
      const d = await host.post("/lyrics/convert", { text: await f.text() });
      if (!linesOf(d.text).length) { say(`${f.name} has no lyrics in it.`, true); return; }
      sel = null;
      remember();
      // a file without word times keeps the ones known for the same lines
      put(d.text, { ...host.words(), ...d.words });
      say(linesOf(d.text).some((l) => l.t != null) ? `${f.name} loaded.` : `${f.name} loaded. It has no times in it yet.`);
    } catch (x) { say(x.message, true); }
  };
  file.onchange = () => { if (file.files[0]) open(file.files[0]); };
  const save = async (e, words) => {
    e.stopPropagation();
    if (words && !timed().some((l) => known(words, l))) {
      if (!model?.ready) say("Only the lines have times so far. Time lyrics finds the words' times.", true);
      else { ask = "words"; msg = ""; paint(); }
      return;
    }
    try {
      const d = await host.post("/lyrics/save", { chain: host.chain(), song: host.song(), text: host.text(), words });
      say(`Saved as output/${d.file}`);
    } catch (x) { say(x.message, true); }
  };
  $("[data-lsave]").onclick = (e) => save(e);
  $("[data-lwords]").onclick = (e) => save(e, host.words() || {});

  // a click picks a line and moves the playhead to it, a drag moves the line
  lane.addEventListener("pointerdown", (e) => {
    const c = chips.find((x) => x.el === e.target);
    if (e.button !== 0 || host.working()) return;
    e.stopPropagation();
    host.focus();
    if (!c) { sel = null; msg = ""; mark(); return; }
    const i = chips.indexOf(c), t = c.l.t;
    drag = { l: c.l, t, x: e.clientX, moved: false, text: host.text(), words: host.words(),
             lo: i ? chips[i - 1].l.t + 0.05 : 0, hi: i + 1 < chips.length ? chips[i + 1].l.t - 0.05 : host.dur() };
    sel = { row: c.l.row, k: c.l.k };
    msg = "";
    mark();
    try { lane.setPointerCapture(e.pointerId); } catch { /* the pointer is gone */ }
  });
  const mark = () => {
    for (const c of chips) c.el.classList.toggle("sel", !!isSel(c.l));
    status();
  };
  lane.addEventListener("pointermove", (e) => {
    if (!drag || (!drag.moved && Math.abs(e.clientX - drag.x) < 4)) return;
    if (!drag.moved) remember(drag.text, drag.words);
    drag.moved = true;
    const [a, b] = host.view();
    const t = Math.max(drag.lo, Math.min(Math.max(drag.lo, drag.hi), drag.t + (e.clientX - drag.x) / Math.max(1, lane.getBoundingClientRect().width) * (b - a)));
    drag.now = Math.round(t * 100) / 100;
    const next = retime(drag.text, drag.words, drag.l, drag.now);
    put(next.text, next.words);
    host.seek(drag.now);
  });
  const drop = () => {
    const d = drag;
    drag = null;
    if (d && !d.moved) host.seek(d.t);
  };
  lane.addEventListener("pointerup", drop);
  lane.addEventListener("pointercancel", drop);
  lane.addEventListener("dblclick", (e) => {
    e.stopPropagation();
    const c = chips.find((x) => x.el === e.target);
    if (c) host.play(Math.max(0, c.l.t - 0.5), c.end + 0.3);
  });
  lane.addEventListener("wheel", host.wheel, { passive: false });

  return { el, draw, lay, head, paint, tap, undo, open, dragging: () => !!drag?.moved, asked: () => { if (!model) askModel(); },
           destroy: () => { gone = true; clearTimeout(poll); } };
}
