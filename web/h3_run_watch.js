// H3 Motion Context: tells the video players when ComfyUI is working.
//
// A video held open by the page, even a paused one, takes graphics card time
// and memory from the render. The players in Nexus and Chain Upscale show a
// still picture while anything is queued or running, and load the video
// again afterwards. Any run counts, whichever tab or node started it.

import { api } from "../../scripts/api.js";

const SETTLE_MS = 700;      // a chain queues its next clip within this
const watchers = new Set();
let on = false, left = 0, timer = null;

const tell = (v) => {
  clearTimeout(timer);
  if (v === on) return;
  on = v;
  for (const cb of [...watchers]) cb(on);
};
const begin = () => tell(true);
const settle = () => {
  clearTimeout(timer);
  if (on && !left) timer = setTimeout(() => tell(false), SETTLE_MS);
};

api.addEventListener("status", (e) => {
  left = Number(e.detail?.exec_info?.queue_remaining) || 0;
  if (left) begin(); else settle();
});
for (const ev of ["execution_start", "progress"]) api.addEventListener(ev, begin);
for (const ev of ["execution_success", "execution_error", "execution_interrupted"]) api.addEventListener(ev, settle);

export const isRunning = () => on;
// cb(running) on every change; returns a function that stops it
export const watchRuns = (cb) => { watchers.add(cb); return () => watchers.delete(cb); };
