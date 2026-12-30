// H3 Motion Context Nexus: the two viewers.
//
// Video Oasis Viewer, ported into Nexus and used twice:
//   - Low-res: the staging area, as Video Oasis Viewer feels now. Every
//     take lands in the scene bar (dashed = not saved, solid = saved),
//     with Save, Clip, Create Movie, the + loader and the info bar, plus
//     the Chain movie and "Use this take".
//   - Upscaled: the chain as Chain Upscale left it, one tile per clip, the
//     movie with its joins marked, previous / next join and loop join.
// Both: frame scrub with time and frame counter, frame step, off / loop
// (/ cycle on low-res), speed, mute with a volume slider, lightbox and
// frame drag onto any image input.
//
// This file only exports builders; h3_nexus.js places them and keeps
// their state. Built once, changed in place: the <video> is never
// rebuilt under the user. While ComfyUI is working a player rests: it lets
// go of its file and shows a still picture, until the run ends or it is used.

import { api } from "../../scripts/api.js";
import { isRunning, watchRuns } from "./h3_run_watch.js";

const BASE = "/h3_motion_context/nexus";
const UP = "/h3_motion_context";
const SPEEDS = [0.25, 0.5, 1, 1.5, 2];
const HISTORY_CAP = 48;
const NAP_MS = 10000;       // paused this long during a run, a player rests again

// Pop-ups open on top of whatever fills the screen: a Nexus node in full
// screen (or filling the window), else the page.
export const overlayHost = () => document.fullscreenElement || document.querySelector(".h3nx.nx-fill") || document.body;

export const VIEWER_CSS = `
.h3nx .nv{flex:1;min-height:0;display:flex;flex-direction:column;gap:6px;}
.h3nx .nv-stage{position:relative;flex:1;min-height:120px;border-radius:var(--rs);background:var(--stage);overflow:hidden;display:flex;align-items:center;justify-content:center;outline:none;}
.h3nx .nv-stage:focus-visible{box-shadow:inset 0 0 0 2px var(--accent);}
.h3nx .nv-stage video{width:100%;height:100%;object-fit:contain;display:block;background:var(--stage);}
.h3nx .nv-stage video.nv-drag{cursor:grab;}
.h3nx .nv-empty{color:#8A9099;font-size:.85em;text-align:center;padding:16px;line-height:1.5;max-width:340px;}
.h3nx .nv-badge{position:absolute;top:8px;left:8px;background:rgba(0,0,0,.65);color:#E8EAED;padding:2px 8px;border-radius:999px;font-family:var(--mono);font-size:.72em;pointer-events:none;transition:opacity .4s;}
.h3nx .nv-badge.nv-hide{opacity:0;}
.h3nx .nv-live{position:absolute;inset:0;z-index:5;background:var(--stage);}
.h3nx .nv-live canvas{width:100%;height:100%;object-fit:contain;display:block;}
.h3nx .nv-live .nv-badge{pointer-events:auto;}
.h3nx .nv-live-x{position:absolute;top:8px;right:8px;}
.h3nx .nv-toast{position:absolute;bottom:10px;left:50%;transform:translateX(-50%);background:rgba(16,17,20,.94);color:#E8EAED;border:1px solid #3a3f46;padding:5px 12px;border-radius:var(--rs);font-size:.8em;max-width:92%;text-align:center;opacity:0;transition:opacity .25s;pointer-events:none;}
.h3nx .nv-toast.nv-show{opacity:1;}
.h3nx .nv-scrub{display:flex;align-items:center;gap:8px;flex-shrink:0;}
.h3nx .nv-track{position:relative;flex:1;min-width:0;height:calc(var(--fs) * 1.3846);display:flex;align-items:center;}
.h3nx .nv-track input{width:100%;margin:0;accent-color:var(--accent);cursor:pointer;}
.h3nx .nv-marks{position:absolute;left:7px;right:7px;top:0;bottom:0;pointer-events:none;}
.h3nx .nv-marks i{position:absolute;top:2px;bottom:2px;width:2px;margin-left:-1px;background:var(--warn);border-radius:1px;opacity:.9;}
.h3nx .nv-inmark{position:absolute;top:1px;bottom:1px;background:var(--accent);opacity:.22;border-radius:2px;}
.h3nx .nv-time{font-family:var(--mono);font-size:.74em;color:var(--dim);white-space:nowrap;font-variant-numeric:tabular-nums;}
.h3nx .nv-row{display:flex;align-items:center;gap:6px;flex-wrap:wrap;flex-shrink:0;min-width:0;}
.h3nx .nv-b{display:inline-flex;align-items:center;justify-content:center;gap:5px;height:calc(var(--fs) * 2.9231);min-width:calc(var(--fs) * 2.9231);padding:0 10px;border-radius:var(--rs);border:1px solid var(--edge-soft,var(--line));background:var(--panel2);color:var(--text);font:inherit;font-size:.86em;font-weight:600;cursor:pointer;white-space:nowrap;}
.h3nx .nv-b:hover{border-color:var(--accent);}
.h3nx .nv-b svg{width:calc(var(--fs) * 1.3846);height:calc(var(--fs) * 1.3846);}
.h3nx .nv-b:disabled{opacity:.4;cursor:default;}
.h3nx .nv-b.on{background:var(--accent);border-color:var(--accent);color:var(--ink);}
.h3nx .nv-b.primary{background:var(--accent);border-color:var(--accent);color:var(--ink);}
.h3nx .nv-b.warn{color:var(--warn);}
.h3nx .nv-b svg{flex-shrink:0;}
.h3nx .nv-sp{flex:1;}
.h3nx .nv-vol{width:calc(var(--fs) * 4.9231);accent-color:var(--accent);}
.h3nx .nv-sel{height:calc(var(--fs) * 2.9231);padding:0 4px;background:var(--panel2);border:1px solid var(--line);border-radius:var(--rs);color:var(--text);font:inherit;font-size:.8em;outline:none;cursor:pointer;}
.h3nx .nv-mark{font-family:var(--mono);font-size:.72em;color:var(--dim);}
.h3nx .nv-mark.on{color:var(--accent);}
.h3nx .nv-info{display:flex;align-items:center;gap:6px;font-family:var(--mono);font-size:.72em;color:var(--dim);min-height:calc(var(--fs) * 1.3846);flex-shrink:0;}
.h3nx .nv-info-t{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.h3nx .nv-info-t b{color:var(--accent);font-weight:600;}
.h3nx .nv-info-t.warn{color:var(--warn);}
.h3nx .nv-nav{display:inline-flex;align-items:center;gap:2px;}
.h3nx .nv-nav button{background:none;border:0;color:var(--dim);cursor:pointer;font-size:1.25em;line-height:1;padding:0 4px;}
.h3nx .nv-nav button:hover{color:var(--accent);}
.h3nx .nv{container-type:inline-size;}
/* the clips under a player: a section of their own, tiles sized from the
   player's width */
.h3nx .nv-pixb{position:absolute;top:8px;right:8px;z-index:4;opacity:0;transition:opacity .2s;background:rgba(16,17,20,.75);}
.h3nx .nv-stage:hover .nv-pixb,.h3nx .nv-pixb.on,.h3nx .nv-pixb:focus-visible{opacity:1;}
/* the pixel grid switch: beside the pixel viewer's, shown while it is on */
.h3nx .nv-gridb{right:calc(8px + var(--fs) * 2.9231 + 6px);display:none;}
.h3nx .nv-stage.nv-pixon .nv-gridb{display:inline-flex;opacity:1;}
.h3nx .nv-shelf{--tw:clamp(96px,26cqi,280px);display:flex;flex-direction:column;gap:6px;flex-shrink:0;padding:8px 8px 4px;border:1px solid var(--edge-soft,var(--line));border-radius:var(--rs);background:var(--panel2);}
.h3nx .nv-shelf-h{display:flex;align-items:baseline;justify-content:space-between;gap:8px;font-size:.8em;}
.h3nx .nv-shelf-h b{color:var(--accent);font-weight:700;}
.h3nx .nv-shelf-h span{color:var(--dim);font-family:var(--mono);font-size:.9em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.h3nx .nv-bar{position:relative;display:flex;gap:6px;overflow-x:auto;overflow-y:hidden;padding:2px 2px 6px;flex-shrink:0;align-items:flex-start;}
.h3nx .nv-actions{min-height:calc(var(--fs) * 6.3077);align-content:flex-start;}
.h3nx .nv-bar::-webkit-scrollbar{height:6px;}
.h3nx .nv-bar::-webkit-scrollbar-thumb,.h3nx .nv-bar::-webkit-scrollbar-thumb:hover{background:var(--line);border-radius:3px;}
.h3nx .nv-tile{position:relative;flex:0 0 auto;width:var(--tw,88px);height:calc(var(--tw,88px) * 9 / 16);border-radius:6px;border:2px dashed var(--ok);background:#000 center/cover no-repeat;cursor:pointer;box-sizing:border-box;}
.h3nx .nv-tile.nv-saved{border-style:solid;}
.h3nx .nv-tile.nv-active{border-color:var(--accent);}
.h3nx .nv-tile.nv-cycling{border-color:var(--warn);}
.h3nx .nv-tile.nv-dragging{opacity:.35;}
.h3nx .nv-tile.nv-before::before,.h3nx .nv-tile.nv-after::after{content:"";position:absolute;top:-3px;bottom:-3px;width:3px;background:var(--accent);border-radius:2px;}
.h3nx .nv-tile.nv-before::before{left:-5px;}
.h3nx .nv-tile.nv-after::after{right:-5px;}
.h3nx .nv-tl{position:absolute;left:3px;bottom:3px;max-width:calc(var(--tw,88px) - 10px);padding:0 5px;border-radius:999px;background:rgba(0,0,0,.72);color:#E8EAED;font-family:var(--mono);font-size:10px;line-height:15px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;pointer-events:none;}
.h3nx .nv-tile.nv-picked .nv-tl{background:var(--ok);color:#0A0B0D;font-weight:700;}
.h3nx .nv-tx{position:absolute;right:3px;top:3px;width:16px;height:16px;display:none;align-items:center;justify-content:center;background:rgba(0,0,0,.75);color:#eee;border-radius:50%;border:1px solid rgba(255,255,255,.25);cursor:pointer;font-size:9px;}
.h3nx .nv-tile:hover .nv-tx{display:flex;}
.h3nx .nv-tx:hover{background:rgba(180,40,40,.9);}
.h3nx.nv-reorder .nv-tx{display:none !important;}
.h3nx .nv-add{flex:0 0 auto;order:99;width:var(--tw,88px);height:calc(var(--tw,88px) * 9 / 16);border-radius:6px;border:2px dashed var(--line);display:flex;align-items:center;justify-content:center;color:var(--dim);font-size:22px;cursor:pointer;box-sizing:border-box;background:transparent;}
.h3nx .nv-add:hover{border-color:var(--accent);color:var(--accent);}
.h3nx .nv-add.nv-empty,.h3nx .nv-add.nv-empty:hover{cursor:default;border-color:var(--line);color:var(--dim);}
.h3nx .nv-utile{position:relative;flex:0 0 auto;width:var(--tw,88px);cursor:pointer;}
.h3nx .nv-utile .nv-uimg{position:relative;width:100%;height:calc(var(--tw,88px) * 9 / 16);border-radius:6px;border:2px solid var(--line);background:#000 center/cover no-repeat;box-sizing:border-box;display:flex;align-items:center;justify-content:center;color:#8A9099;font-size:.75em;font-weight:700;}
.h3nx .nv-utile.nv-active .nv-uimg{border-color:var(--accent);}
.h3nx .nv-utile:hover .nv-tx{display:flex;}
/* the label sits inside the thumbnail, like the scene bar's: grey not
   upscaled, green upscaled, amber when the upscale is out of date */
.h3nx .nv-utile .nv-ul{position:absolute;left:3px;bottom:3px;max-width:calc(100% - 10px);padding:0 5px;border-radius:999px;background:rgba(60,64,70,.88);color:#E8EAED;font-family:var(--mono);font-size:10px;line-height:15px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;pointer-events:none;}
.h3nx .nv-utile.nv-done .nv-ul{background:var(--ok);color:#0A0B0D;font-weight:700;}
.h3nx .nv-utile.nv-stale .nv-ul{background:var(--warn);color:#0A0B0D;font-weight:700;}
.h3nx .nv-utile.nv-off .nv-uimg{background-color:#000;}
.h3nx .nv-utile.nv-off .nv-uimg::before{content:"";position:absolute;inset:0;border-radius:4px;background:rgba(0,0,0,.45);}
/* pixel viewer: a magnified look at the pixels under the pointer */
.nv-loupe{position:absolute;z-index:6;pointer-events:none;padding:4px;background:rgba(10,11,13,.94);border:1px solid #3a3f46;border-radius:8px;box-shadow:0 4px 18px rgba(0,0,0,.5);}
.nv-loupe canvas{display:block;width:132px;height:132px;border-radius:4px;image-rendering:pixelated;}
.nv-pixmark{position:absolute;z-index:6;pointer-events:none;width:15px;height:15px;border:2px solid #fff;border-radius:50%;box-shadow:0 0 0 1px #000,inset 0 0 0 1px #000;}
.nv-loupe-t{margin-top:4px;font:11px/1.4 ui-monospace,Consolas,monospace;color:#E8EAED;white-space:nowrap;}
.nv-loupe-t i{display:inline-block;width:10px;height:10px;border:1px solid #fff;border-radius:2px;margin-right:5px;vertical-align:-1px;}
.nv-lightbox{position:fixed;inset:0;background:rgba(0,0,0,.92);z-index:10000;display:flex;align-items:center;justify-content:center;overflow:hidden;}
.nv-lightbox video{max-width:none;max-height:none;cursor:grab;transform-origin:center center;}
.nv-lightbox .nv-hint{position:fixed;bottom:14px;left:50%;transform:translateX(-50%);color:#999;font:12px system-ui,sans-serif;}
.nv-picker-o{position:fixed;inset:0;background:rgba(0,0,0,.7);z-index:10000;display:flex;align-items:center;justify-content:center;}
.nv-picker{width:min(600px,90vw);max-height:80vh;display:flex;flex-direction:column;background:#1A1D21;border:1px solid #272B31;border-radius:12px;color:#E8EAED;font:13px system-ui,sans-serif;}
.nv-picker header{display:flex;align-items:center;justify-content:space-between;padding:10px 14px;border-bottom:1px solid #272B31;font-weight:600;}
.nv-picker header button{background:none;border:0;color:#9AA1AB;cursor:pointer;font-size:14px;}
.nv-picker input{margin:10px 14px;padding:7px 10px;background:#131518;border:1px solid #272B31;border-radius:7px;color:#E8EAED;font:inherit;outline:none;}
.nv-picker input:focus{border-color:#7AA7FF;}
.nv-picker .nv-pl{flex:1;overflow-y:auto;padding:0 0 8px;}
.nv-picker .nv-pr{display:flex;justify-content:space-between;gap:12px;padding:7px 14px;cursor:pointer;font-family:ui-monospace,Consolas,monospace;font-size:12px;}
.nv-picker .nv-pr:hover{background:rgba(255,255,255,.05);}
.nv-picker .nv-pr span:first-child{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.nv-picker .nv-pr span:last-child{color:#9AA1AB;}
.nv-picker .nv-pe{padding:24px;text-align:center;color:#9AA1AB;}
.nv-picker header .nv-up-b{background:#7AA7FF;color:#0F1114;border-radius:6px;padding:4px 10px;font:600 12px system-ui,sans-serif;margin-left:auto;margin-right:10px;}
.nv-picker header .nv-up-b:hover{background:#9BBCFF;}
.nv-picker.nv-up{width:min(780px,94vw);max-height:92vh;}
.nv-up .nv-up-body{padding:12px 14px;display:flex;flex-direction:column;gap:10px;overflow-y:auto;}
.nv-up video{width:100%;max-height:44vh;background:#000;border-radius:8px;object-fit:contain;}
.nv-up .nv-up-tl{position:relative;height:30px;background:#131518;border:1px solid #272B31;border-radius:7px;cursor:pointer;touch-action:none;}
.nv-up .nv-up-win{position:absolute;top:2px;bottom:2px;background:rgba(122,167,255,.28);border:2px solid #7AA7FF;border-radius:5px;cursor:grab;box-sizing:border-box;}
.nv-up .nv-up-win.on{cursor:grabbing;}
.nv-up .nv-up-head{position:absolute;top:0;bottom:0;width:2px;background:#E8EAED;pointer-events:none;}
.nv-up .nv-up-t{display:flex;justify-content:space-between;font:12px ui-monospace,Consolas,monospace;color:#9AA1AB;}
.nv-up .nv-up-t b{color:#E8EAED;font-weight:600;}
.nv-up .nv-up-n{font-size:12px;color:#9AA1AB;line-height:1.45;}
.nv-up .nv-up-n.warn{color:#F2B35B;}
.nv-up textarea{min-height:74px;resize:vertical;padding:7px 10px;background:#131518;border:1px solid #272B31;border-radius:7px;color:#E8EAED;font:13px system-ui,sans-serif;outline:none;}
.nv-up textarea:focus{border-color:#7AA7FF;}
.nv-up .nv-up-row{display:flex;align-items:center;gap:8px;}
.nv-up .nv-up-row .nv-up-l{font-weight:600;font-size:12px;flex:1;}
.nv-up footer{display:flex;justify-content:flex-end;gap:8px;padding:10px 14px;border-top:1px solid #272B31;}
.nv-up button.nv-up-btn{background:#23272D;border:1px solid #33383F;color:#E8EAED;border-radius:7px;padding:6px 12px;font:12px system-ui,sans-serif;cursor:pointer;}
.nv-up button.nv-up-btn:hover{border-color:#7AA7FF;}
.nv-up button.nv-up-btn.primary{background:#7AA7FF;border-color:#7AA7FF;color:#0F1114;font-weight:600;}
.nv-up button.nv-up-btn:disabled{opacity:.5;cursor:default;}
.h3nx .nv-bar.nv-drop{outline:2px dashed var(--accent);outline-offset:-2px;}
.nv-up .nv-up-refs{display:flex;gap:8px;flex-wrap:wrap;align-items:flex-start;}
.nv-up .nv-up-ref{width:76px;display:flex;flex-direction:column;gap:3px;font-size:11px;color:#9AA1AB;}
.nv-up .nv-up-ref img{width:76px;height:76px;object-fit:cover;border-radius:6px;border:1px solid #272B31;background:#131518;}
.nv-up .nv-up-ref span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.nv-up .nv-up-addref{width:76px;height:76px;border:2px dashed #33383F;border-radius:6px;background:none;color:#9AA1AB;font-size:22px;cursor:pointer;}
.nv-up .nv-up-addref:hover{border-color:#7AA7FF;color:#7AA7FF;}
`;

const svg = (d, w = 14) =>
  `<svg width="${w}" height="${w}" viewBox="0 0 16 16" aria-hidden="true">${d}</svg>`;
const I = {
  play: svg(`<path d="M4 2.5v11l9-5.5z" fill="currentColor"/>`),
  pause: svg(`<rect x="3.5" y="2.5" width="3" height="11" rx="1" fill="currentColor"/><rect x="9.5" y="2.5" width="3" height="11" rx="1" fill="currentColor"/>`),
  back: svg(`<path d="M3 3v10" stroke="currentColor" stroke-width="1.6"/><path d="M13 3v10L5 8z" fill="currentColor"/>`),
  fwd: svg(`<path d="M13 3v10" stroke="currentColor" stroke-width="1.6"/><path d="M3 3v10l8-5z" fill="currentColor"/>`),
  off: svg(`<path d="M3 8h9M9 5l3 3-3 3" fill="none" stroke="currentColor" stroke-width="1.6"/>`),
  loop: svg(`<path d="M4 6.5A4 4 0 0 1 12 6.5M12 9.5A4 4 0 0 1 4 9.5" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M12 3.5v3h-3M4 12.5v-3h3" fill="none" stroke="currentColor" stroke-width="1.6"/>`),
  cycle: svg(`<rect x="1.5" y="4" width="4" height="8" rx="1" fill="none" stroke="currentColor" stroke-width="1.4"/><rect x="10.5" y="4" width="4" height="8" rx="1" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M6.5 8h3M8 6.5L9.5 8 8 9.5" fill="none" stroke="currentColor" stroke-width="1.4"/>`),
  vol: svg(`<path d="M2 6h3l4-3v10l-4-3H2z" fill="currentColor"/><path d="M11 5.5a3.5 3.5 0 0 1 0 5" fill="none" stroke="currentColor" stroke-width="1.5"/>`),
  mute: svg(`<path d="M2 6h3l4-3v10l-4-3H2z" fill="currentColor"/><path d="M11 6l4 4M15 6l-4 4" stroke="currentColor" stroke-width="1.5"/>`),
  full: svg(`<path d="M2 6V2h4M10 2h4v4M14 10v4h-4M6 14H2v-4" fill="none" stroke="currentColor" stroke-width="1.6"/>`),
  save: svg(`<path d="M2.5 2.5h9l2 2v9h-11z" fill="none" stroke="currentColor" stroke-width="1.5"/><rect x="5" y="2.5" width="5" height="3.5" fill="currentColor"/><rect x="4.5" y="9" width="7" height="4.5" fill="none" stroke="currentColor" stroke-width="1.3"/>`),
  check: svg(`<path d="M3 8.5l3 3 7-7" fill="none" stroke="currentColor" stroke-width="1.8"/>`),
  film: svg(`<rect x="2" y="3" width="12" height="10" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M5 3v10M11 3v10M2 6h3M2 10h3M11 6h3M11 10h3" stroke="currentColor" stroke-width="1.2"/>`),
  chain: svg(`<rect x="1.5" y="5" width="6" height="6" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.5"/><rect x="8.5" y="5" width="6" height="6" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.5"/>`),
  prevj: svg(`<path d="M10 3L5 8l5 5" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M3 2v12" stroke="var(--warn)" stroke-width="1.6"/>`),
  nextj: svg(`<path d="M6 3l5 5-5 5" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M13 2v12" stroke="var(--warn)" stroke-width="1.6"/>`),
  loopj: svg(`<path d="M8 2v12" stroke="var(--warn)" stroke-width="1.6"/><path d="M5 5a4 4 0 1 0 0 6M11 5a4 4 0 1 1 0 6" fill="none" stroke="currentColor" stroke-width="1.4"/>`),
  refresh: svg(`<path d="M13 8a5 5 0 1 1-1.5-3.6" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M12 1.5v3.5H8.5" fill="none" stroke="currentColor" stroke-width="1.6"/>`),
  voice: svg(`<rect x="6" y="1.5" width="4" height="8" rx="2" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M3.5 7.5a4.5 4.5 0 0 0 9 0M8 12v2.5" fill="none" stroke="currentColor" stroke-width="1.5"/>`),
  up: svg(`<path d="M8 13V3M4 7l4-4 4 4" fill="none" stroke="currentColor" stroke-width="1.7"/>`),
  grid: svg(`<rect x="2" y="2" width="12" height="12" rx="1" fill="none" stroke="currentColor" stroke-width="1.3"/><path d="M6 2v12M10 2v12M2 6h12M2 10h12" stroke="currentColor" stroke-width="1.3"/>`),
  pix: svg(`<circle cx="6.5" cy="6.5" r="4.6" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M10 10l4.5 4.5" stroke="currentColor" stroke-width="1.8"/><rect x="5" y="5" width="3" height="3" fill="currentColor"/>`),
};

const esc = (s) => String(s ?? "")
  .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
  .replaceAll('"', "&quot;").replaceAll("'", "&#39;");
const newRand = () => Math.random().toString(36).slice(2);
const fmtTime = (t) => {
  if (!isFinite(t)) t = 0;
  const m = Math.floor(t / 60);
  return `${m}:${(t - m * 60).toFixed(2).padStart(5, "0")}`;
};
const fmtSize = (b) => !b ? "" : b > 1048576 ? (b / 1048576).toFixed(1) + " MB" : (b / 1024).toFixed(0) + " KB";
const post = async (path, body) => {
  const r = await api.fetchApi(path, { timeoutMs: null, method: "POST", headers: { "Content-Type": "application/json" },
                                       body: JSON.stringify(body || {}) });
  const d = await r.json().catch(() => ({}));
  if (!r.ok || d.error) throw new Error(d.error || `HTTP ${r.status}`);
  return d;
};
const viewURL = (f, rand) => api.apiURL(`/view?${new URLSearchParams({
  filename: f.filename, subfolder: f.subfolder || "", type: f.type || "output", rand: rand || "" })}`);
// the scroll wheel slides a strip of clips back and forth, and the canvas
// under it does not zoom while it does
function wheelSlides(bar) {
  bar.addEventListener("wheel", (e) => {
    if (bar.scrollWidth <= bar.clientWidth + 1) return;
    e.preventDefault();
    e.stopPropagation();
    const d = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
    // lines and pages, from mice that report them, as pixels
    bar.scrollLeft += e.deltaMode === 1 ? d * 40 : e.deltaMode === 2 ? d * bar.clientWidth : d;
  }, { passive: false });
}

const el = (tag, cls, html) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (html != null) e.innerHTML = html;
  return e;
};
// The pixel viewer's grid lines: one choice for every player, kept in this
// browser. On unless switched off.
const GRID_KEY = "h3nx.pixgrid";
const gridPlayers = new Set();
let pixGrid = true;
try { pixGrid = localStorage.getItem(GRID_KEY) !== "off"; } catch { /* no storage here */ }
const setPixGrid = (on) => {
  pixGrid = !!on;
  try { localStorage.setItem(GRID_KEY, pixGrid ? "on" : "off"); } catch { /* not kept */ }
  gridPlayers.forEach((f) => f());
};

const btn = (html, title, fn, cls = "nv-b") => {
  const b = el("button", cls, html);
  b.title = title;
  b.setAttribute("aria-label", title);
  b.onclick = (e) => { e.stopPropagation(); fn(e); };
  return b;
};

// Browsers never play FFV1 or ProRes, and H.265 only sometimes.
let HEVC_OK = null;
const hevcOK = () => {
  if (HEVC_OK === null) {
    try {
      const v = document.createElement("video");
      HEVC_OK = ["hvc1.1.6.L93.B0", "hev1.1.6.L93.B0"].some((c) => v.canPlayType(`video/mp4; codecs="${c}"`) === "probably");
    } catch { HEVC_OK = false; }
  }
  return HEVC_OK;
};
const needsCopy = (e) => !!e && (["ffv1", "prores"].includes(e.codec) || (["hevc", "h265"].includes(e.codec) && !hevcOK()));

// ---------------------------------------------------------------------------
// the player both viewers share
// ---------------------------------------------------------------------------
//   opts.modes       ["off", "loop"] or ["off", "loop", "cycle"]
//   opts.prefs       {mode, muted, volume, speed}, changed in place
//   opts.onPrefs()   a pref changed (the panel saves the workflow)
//   opts.onEnded()   the video reached its end (cycle)
//   opts.onUser(ev)  the user played, paused, seeked or changed speed
//   opts.onPlayPrefs(p) the user changed playback, volume, mute or speed
//   opts.proxy(e)    -> Promise<{filename, subfolder, type}> preview copy
//   opts.frameURL(e, n) -> same-origin address of frame n (frame drag)
//   opts.empty       text with nothing loaded
export function createPlayer(opts) {
  const prefs = opts.prefs;
  const modes = opts.modes || ["off", "loop"];
  if (!modes.includes(prefs.mode)) prefs.mode = "loop";
  let entry = null;
  let lightbox = false;
  let mirroring = false;
  let range = null;            // {in, out} seconds, drawn on the scrub bar
  // Resting: {t, d, w, h, play, pic, waking, then}. Where the video was, how
  // long and big it is, whether it plays on afterwards, and its picture.
  let rest = null;
  let napT = null;
  const now = () => rest ? rest.t : (video.currentTime || 0);
  const length = () => (rest ? rest.d : video.duration) || 0;

  const root = el("div", "nv");
  const stage = el("div", "nv-stage");
  stage.tabIndex = 0;
  const empty = el("div", "nv-empty");
  empty.textContent = opts.empty || "";
  const video = document.createElement("video");
  video.playsInline = true;
  video.style.display = "none";
  const badge = el("div", "nv-badge nv-hide");
  const toastEl = el("div", "nv-toast");
  stage.append(empty, video, badge, toastEl);

  const scrubRow = el("div", "nv-scrub");
  const track = el("div", "nv-track");
  const scrub = document.createElement("input");
  scrub.type = "range"; scrub.min = 0; scrub.max = 1000; scrub.value = 0;
  scrub.setAttribute("aria-label", "Position");
  const marks = el("div", "nv-marks");
  const inMark = el("div", "nv-inmark");
  inMark.style.display = "none";
  marks.appendChild(inMark);
  track.append(scrub, marks);
  const timeEl = el("span", "nv-time", "0:00.00 / 0:00.00");
  scrubRow.append(track, timeEl);

  const ctrl = el("div", "nv-row");
  const playB = btn(I.play, "Play / pause (Space)", () => toggle());
  const backB = btn(I.back, "Frame back (Left, Shift = 1 second)", () => step(-1));
  const fwdB = btn(I.fwd, "Frame forward (Right, Shift = 1 second)", () => step(1));
  const sharePrefs = () => opts.onPlayPrefs?.({ mode: prefs.mode, muted: prefs.muted, volume: prefs.volume, speed: prefs.speed });
  const modeB = btn(I.loop, "", () => {
    setMode(modes[(modes.indexOf(prefs.mode) + 1) % modes.length]);
    opts.onPrefs?.(); sharePrefs();
  });
  const muteB = btn(I.vol, "Mute", () => { prefs.muted = !prefs.muted; syncPrefs(); opts.onPrefs?.(); sharePrefs(); });
  const vol = document.createElement("input");
  vol.type = "range"; vol.min = 0; vol.max = 1; vol.step = 0.05; vol.className = "nv-vol";
  vol.title = "Volume"; vol.setAttribute("aria-label", "Volume");
  vol.oninput = () => { prefs.volume = Number(vol.value); if (prefs.volume > 0) prefs.muted = false; syncPrefs(); sharePrefs(); };
  vol.onchange = () => opts.onPrefs?.();
  const speedSel = el("select", "nv-sel");
  speedSel.title = "Speed"; speedSel.setAttribute("aria-label", "Speed");
  speedSel.innerHTML = SPEEDS.map((s) => `<option value="${s}">${s}x</option>`).join("");
  speedSel.onchange = () => {
    prefs.speed = Number(speedSel.value); video.playbackRate = prefs.speed;
    user("rate"); opts.onPrefs?.(); sharePrefs();
  };
  // the pixel viewer's switch sits on the picture itself, top right
  const pixB = btn(I.pix, "Pixel viewer (P): point at the picture to see its pixels up close; click copies the colour", () => setPix(!pix), "nv-b nv-pixb");
  const gridB = btn(I.grid, "", () => setPixGrid(!pixGrid), "nv-b nv-pixb nv-gridb");
  const paintGrid = () => {
    gridB.classList.toggle("on", pixGrid);
    gridB.setAttribute("aria-pressed", String(pixGrid));
    gridB.title = pixGrid ? "Pixel grid on: lines between the pixels in the viewer. Click to hide them."
      : "Pixel grid off. Click to show lines between the pixels in the viewer.";
    gridB.setAttribute("aria-label", gridB.title);
  };
  const onGrid = () => { paintGrid(); if (looking()) queuePix(); };
  gridPlayers.add(onGrid);
  paintGrid();
  stage.append(pixB, gridB);
  const fullB = btn(I.full, "Lightbox (scroll = zoom, drag = pan)", () => openLightbox());
  ctrl.append(playB, backB, fwdB, modeB, muteB, vol, speedSel, el("span", "nv-sp"), fullB);
  const actions = el("div", "nv-row nv-actions");
  root.append(stage, scrubRow, ctrl, actions);

  for (const ev of ["pointerdown", "mousedown", "wheel"]) root.addEventListener(ev, (e) => e.stopPropagation());

  const fps = () => entry?.fps || 24;
  const canAct = () => !!entry && (opts.canAct?.() ?? true);
  const safePlay = () => {
    if (root.closest("[hidden]")) return;
    try { video.play()?.catch?.(() => {}); } catch { /* blocked */ }
  };
  const user = (type) => {
    if (mirroring || rest || !canAct()) return;
    opts.onUser?.({ type, t: video.currentTime || 0, rate: video.playbackRate, paused: video.paused });
  };
  // A press is reported to a linked player at once, before this video has
  // started: waiting for the "play" event made the other one start late.
  let told = null;
  // at the end, or within half a frame of it
  const atEnd = () => video.ended || (video.duration > 0 && (video.currentTime || 0) >= video.duration - 0.5 / fps());
  const toggle = () => {
    if (!canAct()) return;
    if (rest) { wake(toggle, false); return; }
    if (video.paused) {
      // Play at the end starts over. Done here, before the linked player is
      // told, so both start from the top: told "play at the end", the other
      // was moved back to its end and ended again at once.
      if (atEnd()) video.currentTime = 0;
      if (!mirroring) { told = "play"; opts.onUser?.({ type: "play", t: video.currentTime || 0, rate: video.playbackRate, paused: false }); }
      safePlay();
    } else {
      if (!mirroring) { told = "pause"; opts.onUser?.({ type: "pause", t: video.currentTime || 0, rate: video.playbackRate, paused: true }); }
      video.pause();
    }
  };
  const step = (n) => {
    if (!canAct()) return;
    if (rest) { wake(() => step(n), false); return; }
    video.pause();
    video.currentTime = Math.min(Math.max(0, (video.currentTime || 0) + n / fps()), Math.max(0, (video.duration || 0) - 1e-4));
    user("seek");
  };
  const MODE_TIP = {
    off: "Playback: once (click for loop)",
    loop: "Playback: loop this video (click for " + (modes.includes("cycle") ? "cycle)" : "once)"),
    cycle: "Playback: cycle through the scene bar (click for once)",
  };
  const setMode = (m) => {
    prefs.mode = modes.includes(m) ? m : "off";
    video.loop = prefs.mode === "loop";
    modeB.innerHTML = I[prefs.mode] || I.off;
    modeB.title = MODE_TIP[prefs.mode];
    modeB.classList.toggle("on", prefs.mode !== "off");
    opts.onMode?.(prefs.mode);
  };
  const syncPrefs = () => {
    video.muted = !!prefs.muted;
    video.volume = Math.min(1, Math.max(0, prefs.volume ?? 1));
    video.playbackRate = SPEEDS.includes(prefs.speed) ? prefs.speed : 1;
    vol.value = String(prefs.volume ?? 1);
    muteB.innerHTML = prefs.muted || !(prefs.volume ?? 1) ? I.mute : I.vol;
    muteB.title = prefs.muted ? "Unmute" : "Mute";
    speedSel.value = String(SPEEDS.includes(prefs.speed) ? prefs.speed : 1);
    setMode(prefs.mode);
  };

  const frameOf = (t) => Math.round((t || 0) * fps());
  const totalFrames = () => entry?.frames || Math.round(length() * fps());
  const syncTime = () => {
    const d = length(), t = now();
    if (d && !rest?.waking) scrub.value = Math.round((t / d) * 1000);
    timeEl.textContent = `${fmtTime(t)} / ${fmtTime(d)} · f ${frameOf(t)}/${totalFrames()}`;
    opts.onTime?.(t);
  };
  const drawMarks = () => {
    for (const m of [...marks.querySelectorAll("i")]) m.remove();
    const total = totalFrames();
    const joins = entry?.joins || [];
    if (total) {
      for (const j of joins) {
        const m = el("i");
        m.style.left = `${(j / total) * 100}%`;
        m.title = `Join at frame ${j}`;
        marks.appendChild(m);
      }
    }
    const d = length();
    if (range && d && (range.in != null || range.out != null)) {
      const a = range.in ?? 0, b = range.out ?? d;
      inMark.style.display = "";
      inMark.style.left = `${(a / d) * 100}%`;
      inMark.style.width = `${Math.max(0.5, ((b - a) / d) * 100)}%`;
    } else inMark.style.display = "none";
  };
  video.addEventListener("timeupdate", syncTime);
  video.addEventListener("loadedmetadata", () => {
    if (rest?.waking) {
      const r = rest;
      rest = null;
      if (r.t) video.currentTime = Math.min(r.t, Math.max(0, (video.duration || 0) - 1e-4));
      if (r.play) safePlay();
      r.then?.();
    }
    syncTime(); drawMarks();
  });
  video.addEventListener("play", () => { playB.innerHTML = I.pause; if (told === "play") told = null; else user("play"); });
  // A video that reaches its end pauses itself. That is not a press: told
  // to the linked player, whichever ended first stopped the other at its
  // end too. Each player reaches its own end.
  video.addEventListener("pause", () => {
    playB.innerHTML = I.play;
    if (told === "pause") told = null;
    else if (!video.ended) user("pause");
  });
  video.addEventListener("ended", () => opts.onEnded?.());
  video.addEventListener("click", (e) => {
    if (pix) { e.stopPropagation(); copyPix(); return; }
    if (lightbox) return;
    e.stopPropagation(); toggle();
  });
  video.addEventListener("error", async () => {
    if (!entry || (rest && !rest.waking)) return;
    rest = null;
    const e = entry;
    let gone = false;
    try {
      const r = await fetch(viewURL(e.proxy || e, e.rand), { headers: { Range: "bytes=0-0" } });
      gone = r.status === 404;
    } catch { /* can't tell: try the preview copy as before */ }
    if (entry !== e) return;
    if (!gone && !entry.proxy && !entry.proxyTried && opts.proxy) {
      entry.proxyTried = true;
      if (["hevc", "h265"].includes(entry.codec)) HEVC_OK = false;
      waitForCopy(true);
      return;
    }
    unavailable("This video cannot be played. It may have been moved or deleted.");
  });
  const scrubTo = () => {
    if (!canAct()) return;
    if (rest) { wake(scrubTo, false); return; }
    if (video.duration) { video.currentTime = (scrub.value / 1000) * video.duration; user("seek"); }
  };
  scrub.addEventListener("input", scrubTo);
  stage.addEventListener("keydown", (e) => {
    if (e.code === "Space") { e.preventDefault(); e.stopPropagation(); toggle(); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); e.stopPropagation(); step(e.shiftKey ? -fps() : -1); }
    else if (e.key === "ArrowRight") { e.preventDefault(); e.stopPropagation(); step(e.shiftKey ? fps() : 1); }
    else if (e.key === "p" || e.key === "P") { e.preventDefault(); e.stopPropagation(); setPix(!pix); }
    else if (opts.onKey?.(e)) { e.preventDefault(); e.stopPropagation(); }
  });

  // Pixel viewer: a patch of the frame's own pixels around the pointer,
  // drawn 132 pixels square, with the middle pixel's colour and place.
  // Works in the player and in the lightbox, playing or paused.
  //
  // Linked (Link players on, the same clip in both players), pointing at
  // either picture shows the same spot in both: opts.onPix hands the spot
  // to the other player, as a fraction of the picture, and pixMirror shows
  // it here. Both cover the same piece of the scene, 11 pixels of the
  // smaller video square: the bigger video shows the more pixels that
  // cover it, each drawn smaller, and outlines the block that makes up the
  // smaller video's middle pixel. opts.pixPeer() gives the other video's
  // size while linked, null otherwise.
  const LN = 11, LSIZE = 132;
  let pix = false, pixPt = null, pixHex = "", mir = null;
  let pixRaf = null, pixFrame = null, lastFrame = -1, pixDirty = false, pointDirty = false;
  const videoFrames = !!(video.requestVideoFrameCallback && video.cancelVideoFrameCallback);
  const loupe = el("div", "nv-loupe");
  loupe.style.display = "none";
  const lcv = document.createElement("canvas");
  lcv.width = lcv.height = LSIZE;
  const ltx = el("div", "nv-loupe-t");
  loupe.append(lcv, ltx);
  const mark = el("div", "nv-pixmark");
  mark.style.display = "none";
  const grab = document.createElement("canvas");
  const gctx = grab.getContext("2d", { willReadFrequently: true });
  const lctx = lcv.getContext("2d");
  const hex2 = (n) => n.toString(16).padStart(2, "0").toUpperCase();
  const odd = (n) => Math.max(1, Math.round(n) | 1);
  // the picture's place on screen: left, top and screen pixels per pixel
  const picRect = () => {
    const vw = video.videoWidth, vh = video.videoHeight;
    if (!vw || !vh) return null;
    const r = video.getBoundingClientRect();
    const s = Math.min(r.width / vw, r.height / vh);
    if (!s) return null;
    return { vw, vh, s, ox: r.left + (r.width - vw * s) / 2, oy: r.top + (r.height - vh * s) / 2 };
  };
  const pixAt = (R, cx, cy) => {
    const x = Math.floor((cx - R.ox) / R.s), y = Math.floor((cy - R.oy) / R.s);
    return x >= 0 && y >= 0 && x < R.vw && y < R.vh ? { x, y } : null;
  };
  // how many of this video's pixels the patch spans, and how many make up
  // the middle (the smaller video's one pixel), for a partner this wide
  const patch = (peerW) => {
    const vw = video.videoWidth;
    const k = peerW && peerW < vw ? vw / peerW : 1;
    return { n: odd(LN * k), box: Math.max(1, Math.round(k)) };
  };
  const hideLoupe = () => { loupe.style.display = "none"; mark.style.display = "none"; pixHex = ""; };
  // place an element beside a screen point, kept inside the video's holder
  const place = (node, host, cx, cy, off) => {
    const hr = host.getBoundingClientRect(), k = hr.width / (host.offsetWidth || hr.width) || 1;
    const W = node.offsetWidth, H = node.offsetHeight;
    let lx = (cx - hr.left) / k + off, ly = (cy - hr.top) / k + off;
    if (off && lx + W > host.offsetWidth) lx -= W + 2 * off;
    if (off && ly + H > host.offsetHeight) ly -= H + 2 * off;
    node.style.left = `${off ? Math.max(0, lx) : lx}px`;
    node.style.top = `${off ? Math.max(0, ly) : ly}px`;
  };
  const paintLoupe = () => {
    const host = video.parentNode;
    const R = picRect();
    if (!host || !R || !entry || video.style.display === "none") { hideLoupe(); return; }
    // the spot: this picture's pointer, else the partner's, mirrored
    let p = null, cx, cy, mirrored = false;
    if (pix && pixPt) {
      p = pixAt(R, pixPt.x, pixPt.y);
      if (pointDirty) {
        pointDirty = false;
        opts.onPix?.(p ? { u: (p.x + 0.5) / R.vw, v: (p.y + 0.5) / R.vh, w: R.vw, h: R.vh } : null);
      }
      if (p) { cx = pixPt.x; cy = pixPt.y; }
    } else if (mir) {
      p = { x: Math.min(R.vw - 1, Math.floor(mir.u * R.vw)), y: Math.min(R.vh - 1, Math.floor(mir.v * R.vh)) };
      cx = R.ox + (p.x + 0.5) * R.s; cy = R.oy + (p.y + 0.5) * R.s;
      mirrored = true;
    }
    if (!p) { hideLoupe(); return; }
    if (loupe.parentNode !== host) host.appendChild(loupe);
    if (mark.parentNode !== host) host.appendChild(mark);
    const peer = mirrored ? { w: mir.w } : opts.pixPeer?.();
    const { n, box } = patch(peer?.w);
    const h = (n - 1) / 2;
    if (grab.width !== n) { grab.width = grab.height = n; }
    gctx.clearRect(0, 0, n, n);
    let d = null;
    try {
      // a patch reaching past the frame's edge is clipped, the rest stays
      // in place
      gctx.drawImage(video, p.x - h, p.y - h, n, n, 0, 0, n, n);
      d = gctx.getImageData(h, h, 1, 1).data;
    } catch { /* a video from elsewhere cannot be read */ }
    const cell = LSIZE / n;
    lctx.imageSmoothingEnabled = false;
    lctx.fillStyle = "#000";
    lctx.fillRect(0, 0, LSIZE, LSIZE);
    lctx.drawImage(grab, 0, 0, n, n, 0, 0, LSIZE, LSIZE);
    if (pixGrid && cell >= 6) {
      lctx.strokeStyle = "rgba(255,255,255,.10)";
      lctx.lineWidth = 1;
      lctx.beginPath();
      for (let i = 1; i < n; i++) {
        const g = Math.round(i * cell) + 0.5;
        lctx.moveTo(g, 0); lctx.lineTo(g, LSIZE);
        lctx.moveTo(0, g); lctx.lineTo(LSIZE, g);
      }
      lctx.stroke();
    }
    // the middle: one pixel, or the block of them that makes up the
    // smaller video's middle pixel
    const b0 = Math.round((h - (box - 1) / 2) * cell), b1 = Math.round((h + (box + 1) / 2) * cell);
    lctx.strokeStyle = "#000"; lctx.strokeRect(b0 + 0.5, b0 + 0.5, b1 - b0 - 1, b1 - b0 - 1);
    lctx.strokeStyle = "#fff"; lctx.strokeRect(b0 - 0.5, b0 - 0.5, b1 - b0 + 1, b1 - b0 + 1);
    if (d) {
      pixHex = `#${hex2(d[0])}${hex2(d[1])}${hex2(d[2])}`;
      ltx.innerHTML = `<i style="background:${pixHex}"></i>${pixHex} · ${d[0]} ${d[1]} ${d[2]}<br>x ${p.x} · y ${p.y} · frame ${frameOf(video.currentTime)}${mirrored ? " · linked" : ""}`;
    } else {
      pixHex = "";
      ltx.textContent = "This video's pixels cannot be read here.";
    }
    loupe.style.display = "";
    place(loupe, host, cx, cy, 18);
    // the partner's spot is marked on this picture
    mark.style.display = mirrored ? "" : "none";
    if (mirrored) {
      place(mark, host, cx, cy, 0);
      mark.style.transform = "translate(-50%, -50%)";
    }
  };
  // Pointer, mirror and decoded-frame notifications share one canvas read
  // per paint. Without video callbacks, poll time but skip unchanged frames.
  const looking = () => entry && ((pix && pixPt) || mir);
  const cancelPix = () => {
    if (pixRaf != null) cancelAnimationFrame(pixRaf);
    if (pixFrame != null) video.cancelVideoFrameCallback(pixFrame);
    pixRaf = pixFrame = null;
    pixDirty = pointDirty = false;
    lastFrame = -1;
  };
  const drawPix = () => {
    const frame = Math.floor(video.currentTime * fps());
    if (!pixDirty && lastFrame === frame) return;
    pixDirty = false;
    lastFrame = frame;
    paintLoupe();
  };
  const pixLoop = () => {
    pixRaf = null;
    if (!looking()) return;
    drawPix();
    if (video.paused || !looking()) return;
    if (!videoFrames) pixRaf = requestAnimationFrame(pixLoop);
    else if (pixFrame == null) {
      pixFrame = video.requestVideoFrameCallback(() => { pixFrame = null; queuePix(); });
    }
  };
  const queuePix = (moved = false) => {
    if (!looking()) { cancelPix(); hideLoupe(); return; }
    pixDirty = true;
    if (moved && pixPt) pointDirty = true;
    if (pixRaf == null) pixRaf = requestAnimationFrame(pixLoop);
  };
  const leavePix = () => {
    const hadPoint = !!pixPt;
    pixPt = null;
    if (hadPoint) opts.onPix?.(null);
    queuePix();
  };
  const resetPix = () => {
    mir = null;
    leavePix();
  };
  const setPix = (on) => {
    pix = !!on;
    pixB.classList.toggle("on", pix);
    stage.classList.toggle("nv-pixon", pix);
    paintDragTip();
    video.style.cursor = pix ? "crosshair" : "";
    if (!pix) leavePix();
    else if (rest) wake();
  };
  const copyPix = () => {
    // A click can arrive before the queued paint for the last pointer move.
    if (pointDirty && looking()) drawPix();
    if (!pixHex) return;
    const hexNow = pixHex;
    const done = () => { toast(`Copied ${hexNow}`); ltx.insertAdjacentText("beforeend", " · copied"); };
    try { navigator.clipboard.writeText(hexNow).then(done, () => toast(hexNow)); } catch { toast(hexNow); }
  };
  // the linked player's spot, or null when it has none
  const pixMirror = (pt) => {
    mir = pt && Number.isFinite(pt.u) && Number.isFinite(pt.v) ? pt : null;
    queuePix();
  };
  video.addEventListener("pointermove", (e) => {
    if (!pix) return;
    pixPt = { x: e.clientX, y: e.clientY };
    queuePix(true);
  });
  video.addEventListener("pointerleave", () => { if (pix) leavePix(); });
  for (const ev of ["seeked", "loadeddata", "play"]) video.addEventListener(ev, () => {
    if (looking()) queuePix(ev === "loadeddata");
  });
  video.addEventListener("pause", () => {
    if (pixFrame != null) video.cancelVideoFrameCallback(pixFrame);
    pixFrame = null;
    if (looking()) queuePix();
  });
  stage.addEventListener("mouseenter", () => { if (entry) showBadge(); });

  let badgeT = null, toastT = null;
  const showBadge = () => {
    badge.classList.remove("nv-hide");
    clearTimeout(badgeT);
    badgeT = setTimeout(() => badge.classList.add("nv-hide"), 2500);
  };
  const toast = (msg) => {
    toastEl.textContent = msg;
    toastEl.classList.add("nv-show");
    clearTimeout(toastT);
    toastT = setTimeout(() => toastEl.classList.remove("nv-show"), 3600);
  };

  // frame drag: the paused frame onto any image input on the graph
  // The drag tip is left off while the pixel viewer is on: the browser
  // would show it over the magnifier
  const DRAG_TIP = "Drag this frame onto an image input on the graph, a reference, or a first or last frame";
  const paintDragTip = () => { video.title = video.draggable && !pix ? DRAG_TIP : ""; };
  const setDrag = (on) => {
    video.draggable = !!on;
    video.classList.toggle("nv-drag", !!on);
    paintDragTip();
  };
  video.addEventListener("dragstart", (e) => {
    // resting, the still picture is the frame
    const pic = rest ? rest.pic : video;
    const pw = pic?.videoWidth || pic?.naturalWidth, ph = pic?.videoHeight || pic?.naturalHeight;
    if (!canAct() || lightbox || !video.draggable || !pw) { e.preventDefault(); return; }
    const c = document.createElement("canvas");
    c.width = pw; c.height = ph;
    c.getContext("2d").drawImage(pic, 0, 0);
    const dataUrl = c.toDataURL("image/png");
    const bin = atob(dataUrl.split(",", 2)[1] || "");
    const arr = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
    const n = frameOf(now());
    e.dataTransfer.effectAllowed = "copy";
    // the file first: Chromium drops file items once a string is added,
    // so the same-origin frame address is what most drop targets use
    e.dataTransfer.items.add(new File([arr], `frame_${n}.png`, { type: "image/png" }));
    try { e.dataTransfer.items.add(dataUrl, "application/x-oasis-frame"); } catch { /* old engines */ }
    try {
      const u = opts.frameURL?.(entry, n);
      if (u) e.dataTransfer.items.add(new URL(u, window.location.href).href, "text/uri-list");
    } catch { /* old engines */ }
    const g = document.createElement("canvas");
    g.width = 120; g.height = Math.max(1, Math.round(120 * c.height / c.width));
    g.getContext("2d").drawImage(c, 0, 0, g.width, g.height);
    try { e.dataTransfer.setDragImage(g, g.width / 2, g.height / 2); } catch { /* */ }
  });

  // --- resting while ComfyUI is working ---
  // The picture goes in the video's own poster, so it sits where the video
  // sits and a click on it still plays.
  const letGo = (r, src) => {
    rest = r;
    const pic = new Image();
    pic.onload = () => {
      if (rest !== r) return;
      r.pic = pic; r.w = pic.naturalWidth; r.h = pic.naturalHeight;
      opts.onRest?.();
    };
    pic.src = src;
    video.poster = src;
    try { video.pause(); } catch { /* */ }
    video.removeAttribute("src");
    try { video.load(); } catch { /* */ }
    resetPix();
    syncTime();
    opts.onRest?.();
  };
  const frameAt = (t) => opts.frameURL?.(entry, frameOf(t)) || "";
  const doze = () => {
    clearTimeout(napT);
    if (rest || !entry || lightbox || video.style.display === "none" || !isRunning()) return;
    const t = video.currentTime || 0;
    let src = "";
    try {
      if (video.videoWidth && video.readyState >= 2) {
        const c = document.createElement("canvas");
        c.width = video.videoWidth; c.height = video.videoHeight;
        c.getContext("2d").drawImage(video, 0, 0);
        src = c.toDataURL("image/png");
      }
    } catch { /* the server's copy of the frame instead */ }
    letGo({ t, d: video.duration || 0, w: video.videoWidth, h: video.videoHeight, play: !video.paused && !video.ended }, src || frameAt(t));
  };
  // Load the video again where it was. then(): what the user asked for.
  function wake(then = null, play = rest?.play) {
    if (!rest) return;
    clearTimeout(napT);
    rest.then = then; rest.play = play;
    if (rest.waking) return;
    if (!entry.proxy && needsCopy(entry) && opts.proxy) { const p = rest.play || !!then; rest = null; waitForCopy(p); return; }
    rest.waking = true;
    video.src = viewURL(entry.proxy || entry, entry.rand);
    syncPrefs();
  }
  const napSoon = () => {
    clearTimeout(napT);
    if (isRunning() && !rest) napT = setTimeout(() => { if (video.paused) doze(); }, NAP_MS);
  };
  for (const ev of ["pause", "seeked", "loadeddata"]) video.addEventListener(ev, napSoon);
  // the still picture has done its job once the video shows one of its own
  for (const ev of ["seeked", "loadeddata"]) video.addEventListener(ev, () => { if (!rest) video.removeAttribute("poster"); });
  const unwatch = watchRuns((running) => { if (running) doze(); else wake(); });

  const showEmpty = (msg) => {
    closeLightbox?.();
    rest = null;
    clearTimeout(napT);
    video.removeAttribute("poster");
    setDrag(false);
    try { video.pause(); } catch { /* */ }
    video.removeAttribute("src");
    try { video.load(); } catch { /* */ }
    video.style.display = "none";
    empty.style.display = "";
    pixB.style.display = "none";
    gridB.style.display = "none";
    resetPix();
    empty.textContent = msg;
  };
  const unavailable = (msg) => {
    if (opts.onUnavailable) opts.onUnavailable(msg);
    else showEmpty(msg);
  };
  const waitForCopy = (autoplay) => {
    const e = entry;
    if (e.proxyFailed) { unavailable(`Could not make a preview copy of this ${e.codec || "video"}. ${e.proxyError || ""}`); return; }
    showEmpty("Making a preview copy the browser can play...");
    if (!e._copy) {
      e._copy = opts.proxy(e).then((p) => { e.proxy = p; }).catch((err) => {
        e.proxyFailed = true; e.proxyError = String(err?.message || err);
      });
    }
    e._copy.then(() => { if (entry === e) load(e, { autoplay, asked: true }); });
  };

  // asked: the user picked it, so it loads even during a run. Anything else
  // that arrives during one waits as a still picture.
  const load = (e, { autoplay = true, keepTime = false, asked = false } = {}) => {
    const t = keepTime && entry === e ? now() : 0;
    if (e !== entry) resetPix();
    entry = e;
    rest = null;
    clearTimeout(napT);
    if (!e) { showEmpty(opts.empty || ""); badge.style.display = "none"; timeEl.textContent = "0:00.00 / 0:00.00"; scrub.value = 0; drawMarks(); return; }
    badge.style.display = "";
    badge.textContent = e.badge || [e.format, e.codec].filter(Boolean).join(" · ");
    const wait = isRunning() && !asked && !lightbox;
    if (!wait && !e.proxy && needsCopy(e) && opts.proxy) { waitForCopy(autoplay); return; }
    empty.style.display = "none";
    video.style.display = "";
    pixB.style.display = "";
    gridB.style.display = "";
    if (wait) {
      setDrag(true);
      syncPrefs();
      scrub.value = 0;
      letGo({ t, d: e.frames ? e.frames / fps() : 0, play: autoplay }, frameAt(t));
      showBadge();
      drawMarks();
      return;
    }
    video.removeAttribute("poster");
    video.src = viewURL(e.proxy || e, e.rand);
    if (t) video.currentTime = t;
    setDrag(true);
    syncPrefs();
    if (autoplay) safePlay(); else video.pause();
    showBadge();
    drawMarks();
  };

  // linking: apply another player's action here, without echoing it back
  const mirror = (ev) => {
    if (!canAct()) return;
    if (rest) { if (ev.type !== "pause") wake(() => mirror(ev), false); return; }
    mirroring = true;
    try {
      if (Math.abs((video.currentTime || 0) - ev.t) > 0.5 / fps() && video.duration)
        video.currentTime = Math.min(ev.t, video.duration - 1e-4);
      if (ev.type === "rate") video.playbackRate = ev.rate;
      // told to play from the top while this one sits at its end
      if (ev.type === "play" && ev.t < 0.5 / fps() && atEnd()) video.currentTime = 0;
      if (ev.type === "play" || (ev.type === "seek" && !ev.paused)) safePlay();
      if (ev.type === "pause" || (ev.type === "seek" && ev.paused)) video.pause();
    } finally { setTimeout(() => { mirroring = false; }, 0); }
  };

  let closeLightbox = null;
  const openLightbox = () => {
    if (!canAct() || lightbox || video.style.display === "none") return;
    if (rest) { wake(openLightbox); return; }
    lightbox = true;
    const dragOn = video.draggable;
    setDrag(false);
    const o = el("div", "nv-lightbox");
    const hint = el("div", "nv-hint");
    hint.textContent = "scroll = zoom · drag = pan · double-click = reset · Space = play · P = pixel viewer · Esc = close";
    const ph = document.createComment("nv-video");
    video.parentNode.replaceChild(ph, video);
    o.append(video, hint);
    overlayHost().appendChild(o);
    const fit = Math.min((window.innerWidth * 0.94) / (video.videoWidth || 640), (window.innerHeight * 0.94) / (video.videoHeight || 360));
    let scale = Math.max(fit, 0.05), tx = 0, ty = 0;
    const apply = () => {
      video.style.transform = `translate(${tx}px,${ty}px) scale(${scale})`;
      if (looking()) queuePix(true);
    };
    apply();
    o.addEventListener("wheel", (ev) => { ev.preventDefault(); scale = Math.min(Math.max(scale * Math.pow(1.0015, -ev.deltaY), 0.05), 16); apply(); }, { passive: false });
    let dragging = false, lx = 0, ly = 0;
    o.addEventListener("pointerdown", (ev) => { if (ev.target !== video) return; ev.preventDefault(); dragging = true; lx = ev.clientX; ly = ev.clientY; });
    const move = (ev) => { if (!dragging) return; tx += ev.clientX - lx; ty += ev.clientY - ly; lx = ev.clientX; ly = ev.clientY; apply(); };
    const up = () => { dragging = false; };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    o.addEventListener("dblclick", () => { scale = fit; tx = ty = 0; apply(); });
    // Moving a playing video into or out of the lightbox can stall it for a
    // moment while the other, linked player plays on. The linked player is
    // told where this one really is just after it moves, and every 2
    // seconds while the lightbox is open.
    const opened = entry;
    const sync = () => { if (entry === opened && !mirroring) user(video.paused ? "pause" : "seek"); };
    const syncT = setInterval(() => { if (!video.paused) sync(); }, 2000);
    setTimeout(sync, 300);
    const close = () => {
      clearInterval(syncT);
      setTimeout(sync, 300);
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("keydown", key, true);
      video.style.transform = "";
      ph.parentNode.replaceChild(video, ph);
      leavePix();
      o.remove();
      lightbox = false;
      closeLightbox = null;
      setDrag(dragOn && !!entry);
      napSoon();
    };
    closeLightbox = close;
    const key = (ev) => {
      if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); close(); }
      else if (ev.code === "Space") { ev.preventDefault(); ev.stopPropagation(); toggle(); }
      else if (ev.key === "ArrowLeft") { ev.preventDefault(); step(-1); }
      else if (ev.key === "ArrowRight") { ev.preventDefault(); step(1); }
      else if (ev.key === "p" || ev.key === "P") { ev.preventDefault(); ev.stopPropagation(); setPix(!pix); }
    };
    window.addEventListener("keydown", key, true);
    o.addEventListener("click", (ev) => { if (ev.target === o) close(); });
  };

  syncPrefs();
  showEmpty(opts.empty || "");
  return {
    root, stage, video, actions, ctrl,
    load, toast, mirror, step, pixMirror,
    // another player's playback settings, without sending them back; cycle
    // (low-res only) becomes loop on a player that has no cycle
    applyPrefs: (p) => {
      if (!p) return;
      if (p.mode) prefs.mode = modes.includes(p.mode) ? p.mode : (p.mode === "cycle" ? "loop" : "off");
      for (const k of ["muted", "volume", "speed"]) if (p[k] !== undefined) prefs[k] = p[k];
      syncPrefs(); opts.onPrefs?.();
    },
    playPrefs: () => ({ mode: prefs.mode, muted: prefs.muted, volume: prefs.volume, speed: prefs.speed }),
    current: () => entry,
    fps,
    clearTo: (msg) => { entry = null; showEmpty(msg); badge.style.display = "none"; timeEl.textContent = "0:00.00 / 0:00.00"; scrub.value = 0; drawMarks(); },
    // where it is, whether it plays and how big it is, resting or not
    time: now,
    playing: () => rest ? !!rest.play : !video.paused,
    size: () => ({ w: rest ? rest.w : video.videoWidth, h: rest ? rest.h : video.videoHeight, d: length() }),
    resting: () => !!rest,
    pause: () => { if (rest) rest.play = false; else video.pause(); },
    seek: (t) => { if (rest) wake(() => { video.currentTime = Math.max(0, t); }); else if (video.duration) video.currentTime = Math.min(Math.max(0, t), video.duration - 1e-4); },
    setRange: (r) => { range = r; drawMarks(); },
    redrawMarks: drawMarks,
    focus: () => stage.focus({ preventScroll: true }),
    syncPrefs,
    destroy: () => {
      gridPlayers.delete(onGrid);
      unwatch();
      clearTimeout(napT);
      clearTimeout(badgeT); clearTimeout(toastT);
      entry = null;
      closeLightbox?.();
      resetPix();
      video.pause();
    },
  };
}

// ---------------------------------------------------------------------------
// live preview: the clip being sampled, looping over a player
// ---------------------------------------------------------------------------
// show(d) takes one step's loop: every frame side by side in one JPEG, and
// when each is shown (nexus_preview.py). The loop's clock runs on across
// steps, so the motion carries on while the picture clears up.
export function createLive(player) {
  const box = el("div", "nv-live");
  const cv = document.createElement("canvas");
  const tag = el("div", "nv-badge");
  let sheet = null, d = null, tok = 0, raf = 0, drawn = -1, shut = false;
  const hide = () => {
    tok++; sheet = d = null; drawn = -1;
    cancelAnimationFrame(raf); raf = 0;
    box.remove();
  };
  const x = btn("×", "Hide the preview for this run", () => { hide(); shut = true; }, "nv-b nv-live-x");
  box.append(cv, tag, x);
  const paint = () => {
    raf = requestAnimationFrame(paint);
    if (!sheet) return;
    const t = (performance.now() / 1000) % Math.max(0.04, d.seconds || 0);
    let i = 0;
    while (i + 1 < d.times.length && d.times[i + 1] <= t) i++;
    if (i === drawn) return;
    drawn = i;
    if (cv.width !== d.width || cv.height !== d.height) { cv.width = d.width; cv.height = d.height; }
    cv.getContext("2d").drawImage(sheet, (i % d.cols) * d.width, Math.floor(i / d.cols) * d.height,
      d.width, d.height, 0, 0, d.width, d.height);
  };
  return {
    hide,
    // a new run: the last one's picture goes, and a hidden preview is back
    reset: () => { shut = false; hide(); },
    note: (text) => { tag.textContent = text; },
    on: () => box.isConnected,
    show: (next) => {
      if (shut || !next?.sheet || !next.times?.length) return;
      const mine = ++tok, pic = new Image();
      pic.onload = () => {
        if (mine !== tok) return;
        sheet = pic; d = next; drawn = -1;
        tag.textContent = `LIVE · ${d.refine ? "refine " : ""}step ${d.step} of ${d.total}`;
        tag.title = d.sharp ? "Sharp, with taeh3" : "Rough: small and blurry until the clip is decoded";
        if (!box.isConnected) { player.pause(); player.stage.appendChild(box); }
        if (!raf) paint();
      };
      pic.src = `data:image/jpeg;base64,${next.sheet}`;
    },
  };
}

// ---------------------------------------------------------------------------
// upload a clip: pick the part of an uploaded video that becomes a clip
// ---------------------------------------------------------------------------
//   o.src        address the video plays from
//   o.plan       what /import/plan said: length, seconds, have_seconds,
//                longer, shorter, wanted, width, height, width_to, height_to,
//                has_audio, clip, chain
//   o.name       the file's name, for the title
//   o.describe(start) -> Promise<text or {text, transcript_note}>, or none
//                to leave Describe out
//   o.refs()     -> [{label, name, url, note}] the panel's reference pictures
//                that are on; Describe matches the clip's subjects to them
//   o.addRefs(files) -> Promise; adds pictures to the panel's References
//   o.add({start, note}) -> Promise; the dialog closes once it resolves
export function openClipEditor(o) {
  const p = o.plan, len = Number(p.seconds) || 0, dur = Math.max(Number(p.have_seconds) || 0, len);
  const spare = Math.max(0, dur - len);
  let start = 0, playing = true;
  const box = el("div", "nv-picker-o");
  const fmt = (t) => `${t.toFixed(2)}s`;
  box.innerHTML = `<div class="nv-picker nv-up" role="dialog" aria-label="Upload a clip">
    <header><span>Upload as clip ${esc(p.clip)} of ${esc(p.chain)}</span><button title="Close (Esc)">✕</button></header>
    <div class="nv-up-body">
      <video playsinline muted loop preload="auto"></video>
      <div class="nv-up-tl" title="${spare > 0 ? `Drag the highlighted part, or click, to pick which ${fmt(len)} become the clip` : "The whole video becomes the clip"}"><div class="nv-up-win"></div><div class="nv-up-head"></div></div>
      <div class="nv-up-t"><span>From <b data-from></b> to <b data-to></b></span><span>${esc(o.name || "")} · ${fmt(dur)}</span></div>
      <div class="nv-up-n" data-what></div>
      ${o.refs ? `<div class="nv-up-row"><span class="nv-up-l">References</span></div>
      <div class="nv-up-refs" data-refs></div>` : ""}
      <div class="nv-up-row"><span class="nv-up-l">What happens in this clip</span>${o.describe ? `<button class="nv-up-btn" data-describe title="Ask the enhancer's LLM to describe the picked part: it reads the References first and names the people and things in the clip after them, from frames taken across it in order and, with a Whisper model, what is said">Describe</button>` : ""}</div>
      <textarea placeholder="Who and what is in it and what happens. It becomes the clip's prompt: the next clip continues from this clip, and Story and the enhancer read this to know what happened." spellcheck="true"></textarea>
    </div>
    <footer><button class="nv-up-btn" data-cancel>Cancel</button><button class="nv-up-btn primary" data-add>Add as clip ${esc(p.clip)}</button></footer>
  </div>`;
  overlayHost().appendChild(box);
  const q = (sel) => box.querySelector(sel);
  const video = q("video"), tl = q(".nv-up-tl"), win = q(".nv-up-win"), head = q(".nv-up-head");
  const note = q("textarea"), addB = q("[data-add]"), descB = q("[data-describe]");
  note.value = o.note || "";
  const lines = [];
  if (p.shorter) lines.push(`<span class="warn">This video is ${fmt(Number(p.have_seconds))}, shorter than the clip length (${fmt(Number(p.wanted) / 24)}). It becomes a ${fmt(len)} clip (${p.length} frames), the longest a clip can be from it.</span>`);
  else if (spare > 0) lines.push(`The clip is ${fmt(len)} (${p.length} frames). Drag the highlighted part to pick which ${fmt(len)} of the video it is.`);
  lines.push(`Scaled to fill ${p.width_to}×${p.height_to} and cropped from the middle${p.width && p.height ? ` (the video is ${p.width}×${p.height})` : ""}.`);
  const fps = Math.round(Number(p.fps) * 100) / 100;
  if (p.rate === "decimate") lines.push(`It is ${fps} fps: frames are dropped by time to make 24 fps.`);
  if (p.rate === "interpolate") lines.push(`It is ${fps} fps: in-between frames are drawn with the frame interpolation model (the one Upscale uses for 48 fps) to make 24 fps.`);
    if (!p.has_audio) lines.push("It has no sound: the clip gets silence.");
  q("[data-what]").innerHTML = lines.join(" ");
  const paint = () => {
    win.style.left = `${dur ? (start / dur) * 100 : 0}%`;
    win.style.width = `${dur ? (len / dur) * 100 : 100}%`;
    q("[data-from]").textContent = fmt(start);
    q("[data-to]").textContent = fmt(start + len);
  };
  const paintHead = () => { head.style.left = `${dur ? (video.currentTime / dur) * 100 : 0}%`; };
  const seekStart = () => { try { video.currentTime = start; } catch { /* not loaded yet */ } };
  video.src = o.src;
  video.addEventListener("loadedmetadata", () => { seekStart(); video.play().catch(() => {}); });
  // the picked part loops
  video.addEventListener("timeupdate", () => {
    if (video.currentTime >= start + len - 0.02 || video.currentTime < start - 0.1) seekStart();
    paintHead();
  });
  video.onclick = () => { playing = !playing; if (playing) video.play().catch(() => {}); else video.pause(); };
  const setStart = (t) => { start = Math.round(Math.min(Math.max(0, t), spare) * 100) / 100; paint(); seekStart(); };
  // drag the window, or click the bar to centre it there
  let grab = null;
  tl.addEventListener("pointerdown", (e) => {
    e.stopPropagation();
    if (!spare) return;
    const r = tl.getBoundingClientRect(), at = ((e.clientX - r.left) / r.width) * dur;
    if (e.target !== win) setStart(at - len / 2);
    grab = { x: e.clientX, from: start, w: r.width };
    win.classList.add("on");
    tl.setPointerCapture?.(e.pointerId);
  });
  tl.addEventListener("pointermove", (e) => {
    if (!grab) return;
    setStart(grab.from + ((e.clientX - grab.x) / grab.w) * dur);
  });
  const drop = () => { grab = null; win.classList.remove("on"); };
  tl.addEventListener("pointerup", drop);
  tl.addEventListener("pointercancel", drop);
  const close = () => { video.pause(); video.removeAttribute("src"); video.load(); box.remove(); document.removeEventListener("keydown", key, true); };
  const key = (ev) => {
    if (ev.key === "Escape") { ev.stopPropagation(); close(); return; }
    if (ev.target === note) return;
    if (ev.key === "ArrowLeft" || ev.key === "ArrowRight") {
      ev.stopPropagation(); ev.preventDefault();
      setStart(start + (ev.key === "ArrowLeft" ? -1 : 1) / (ev.shiftKey ? 2.4 : 24));
    }
  };
  document.addEventListener("keydown", key, true);
  note.addEventListener("keydown", (ev) => ev.stopPropagation());
  q("header button").onclick = close;
  q("[data-cancel]").onclick = close;
  box.onclick = (ev) => { if (ev.target === box) close(); };
  const refsBox = q("[data-refs]");
  const paintRefs = () => {
    if (!refsBox) return;
    const list = o.refs() || [];
    refsBox.innerHTML = list.map((r) => `<div class="nv-up-ref" title="${esc(r.note || r.name)}"><img src="${esc(r.url)}" alt=""/><span><b>${esc(r.label)}</b></span><span>${esc(r.note || r.name)}</span></div>`).join("")
      + (o.addRefs ? `<button class="nv-up-addref" title="Add reference pictures of the people and things in this clip. They go into References, so Describe matches the clip to them and later clips can use them.">+</button>` : "")
      + (list.length ? "" : `<span class="nv-up-n">No reference pictures. Add the people and things in this clip so Describe and the clips after it name them the same way.</span>`);
    const addB = refsBox.querySelector(".nv-up-addref");
    if (addB) addB.onclick = () => {
      const pick = document.createElement("input");
      pick.type = "file"; pick.accept = "image/*"; pick.multiple = true;
      pick.onchange = async () => { if (pick.files?.length) { await o.addRefs(Array.from(pick.files)); paintRefs(); } };
      pick.click();
    };
  };
  if (refsBox && o.addRefs) {
    refsBox.addEventListener("dragover", (e) => { e.preventDefault(); e.stopPropagation(); });
    refsBox.addEventListener("drop", async (e) => {
      const files = Array.from(e.dataTransfer?.files || []).filter((f) => /^image\//.test(f.type));
      if (!files.length) return;
      e.preventDefault(); e.stopPropagation();
      await o.addRefs(files); paintRefs();
    });
  }
  paintRefs();
  if (descB) descB.onclick = async () => {
    descB.disabled = true; const was = descB.textContent; descB.textContent = "Describing...";
    try {
      const got = await o.describe(start);
      const text = typeof got === "string" ? got : got?.text;
      if (text) note.value = text;
      if (got?.transcript_note) q("[data-what]").innerHTML += ` <span class="warn">${esc(got.transcript_note)}</span>`;
    }
    catch (err) { q("[data-what]").innerHTML += ` <span class="warn">Describe failed: ${esc(err.message || err)}</span>`; }
    finally { descB.disabled = false; descB.textContent = was; }
  };
  addB.onclick = async () => {
    addB.disabled = true; addB.textContent = "Adding...";
    try { await o.add({ start, note: note.value.trim() }); close(); }
    catch (err) {
      addB.disabled = false; addB.textContent = `Add as clip ${p.clip}`;
      q("[data-what]").innerHTML += ` <span class="warn">${esc(err.message || err)}</span>`;
    }
  };
  paint();
  return { close, setStart, start: () => start, root: box, paintRefs };
}

// ---------------------------------------------------------------------------
// low-res: the staging viewer with its scene bar
// ---------------------------------------------------------------------------
//   opts.chain()           the chain folder the panel is on
//   opts.takeState(e)      "picked" | "other" | null for a take entry
//   opts.pick(e)           -> Promise: make this take the chain's
//   opts.onChange()        the scene bar or a pref changed (save workflow)
//   opts.onUser(ev)        user action, for linked playheads
//   opts.onShow(e)         the entry on screen changed
export function createLowViewer(opts) {
  let history = [];
  let active = -1;
  let movieAudio = true;
  let clipIn = null, clipOut = null;
  let ready = false;            // the player calls back while it is built
  const prefs = { mode: "loop", muted: false, volume: 1, speed: 1 };

  const player = createPlayer({
    prefs, modes: ["off", "loop", "cycle"],
    empty: "Your clips play here. Every run lands in the scene bar below as a take.",
    onPrefs: () => opts.onChange?.(),
    onEnded: () => { if (prefs.mode === "cycle") advance(); },
    onMode: () => { if (ready) paintTiles(); },
    onUser: (ev) => opts.onUser?.(ev),
    onPix: (pt) => opts.onPix?.(pt),
    pixPeer: () => opts.pixPeer?.() ?? null,
    onPlayPrefs: (p) => opts.onPlayPrefs?.(p),
    onTime: () => {},
    proxy: (e) => post(`${BASE}/view/proxy`, { filename: e.filename, subfolder: e.subfolder || "" }),
    frameURL: (e, n) => api.apiURL(`${BASE}/view/frame?${new URLSearchParams({
      filename: `frame_${n}.png`, video: e.filename, subfolder: e.subfolder || "", frame: String(n) })}`),
    onKey: (e) => {
      if (e.key === "[") { markIn(); return true; }
      if (e.key === "]") { markOut(); return true; }
      return false;
    },
  });
  const cur = () => history[active] || null;

  // actions
  const inB = btn("[", "Mark clip in at this frame ( [ )", () => markIn());
  const outB = btn("]", "Mark clip out at this frame ( ] )", () => markOut());
  const markLbl = el("span", "nv-mark");
  const clipB = btn("Clip", "", () => cutClip());
  const saveB = btn(I.save, "Save a copy to output/Nexus/kept", () => save());
  const voiceB = btn(`${I.voice}<span>Voice</span>`, "", () => { const e = cur(); if (e) opts.saveVoice?.(e, { in: clipIn, out: clipOut }); });
  const useB = btn(`${I.check}<span>Use take</span>`, "", () => useTake(), "nv-b primary");
  useB.style.display = "none";
  const audioB = btn(I.vol, "", () => { movieAudio = !movieAudio; paintActions(); opts.onChange?.(); });
  const movieB = btn(`${I.film}<span>Movie</span>`, "", () => createMovie());
  const chainB = btn(`${I.chain}<span>Chain movie</span>`, "", () => chainMovie());
  player.actions.append(inB, outB, markLbl, clipB, saveB, voiceB, useB, el("span", "nv-sp"), audioB, movieB, chainB);

  const info = el("div", "nv-info");
  const infoT = el("span", "nv-info-t");
  const nav = el("span", "nv-nav");
  const navPrev = btn("‹", "Previous video", () => navBy(-1), "");
  const navN = el("span");
  const navNext = btn("›", "Next video", () => navBy(1), "");
  nav.append(navPrev, navN, navNext);
  info.append(infoT, nav);
  const bar = el("div", "nv-bar");
  bar.setAttribute("aria-label", "Scene bar");
  const add = el("div", "nv-add", "+");
  add.title = opts.uploadClip ? "Load a video from the output folder into the scene bar, or upload a clip of your own"
    : "Load a video from the output folder into the scene bar";
  add.addEventListener("pointerdown", (e) => e.stopPropagation());
  add.onclick = (e) => { e.stopPropagation(); openPicker(); };
  bar.appendChild(add);
  wheelSlides(bar);
  // a video file dropped on the scene bar is uploaded as a clip
  if (opts.uploadClip) {
    const isVideo = (dt) => Array.from(dt?.items || []).some((it) => it.kind === "file" && /^video\//.test(it.type));
    bar.addEventListener("dragover", (e) => {
      if (!isVideo(e.dataTransfer)) return;
      e.preventDefault(); e.stopPropagation();
      e.dataTransfer.dropEffect = "copy"; bar.classList.add("nv-drop");
    });
    bar.addEventListener("dragleave", () => bar.classList.remove("nv-drop"));
    bar.addEventListener("drop", (e) => {
      bar.classList.remove("nv-drop");
      const f = Array.from(e.dataTransfer?.files || []).find((x) => /^video\//.test(x.type));
      if (!f) return;
      e.preventDefault(); e.stopPropagation();
      opts.uploadClip(f);
    });
  }
  const shelf = el("div", "nv-shelf");
  const shelfH = el("div", "nv-shelf-h", "<b>Scene bar</b><span></span>");
  const shelfN = shelfH.querySelector("span");
  shelf.append(shelfH, bar);
  player.root.insertBefore(info, player.actions.nextSibling);
  player.root.appendChild(shelf);

  const tileLabel = (e) => e.kind === "take" ? `C${e.clip} · T${e.take}`
    : e.kind === "chain" ? "Chain movie" : e.kind === "movie" ? "Movie" : e.kind === "cut" ? "Cut" : "";
  const paintTiles = () => {
    shelfN.textContent = history.length ? `${history.length} video${history.length === 1 ? "" : "s"}` : "empty: runs land here";
    history.forEach((e, i) => {
      const t = e.tile;
      if (!t) return;
      t.classList.toggle("nv-saved", !!e.saved);
      t.classList.toggle("nv-active", i === active);
      t.classList.toggle("nv-cycling", prefs.mode === "cycle" && i === active);
      const state = e.kind === "take" ? opts.takeState?.(e) : null;
      t.classList.toggle("nv-picked", state === "picked");
      const lbl = t.querySelector(".nv-tl");
      lbl.textContent = tileLabel(e) + (state === "picked" ? " ✓" : "");
      lbl.style.display = lbl.textContent ? "" : "none";
      t.title = `${e.subfolder ? e.subfolder + "/" : ""}${e.filename}${state === "picked" ? "\nThe take the chain uses" : ""}${e.saved ? "\nSaved" : "\nNot saved: Save keeps a copy"}`;
    });
  };
  const fmtMark = (s) => (s == null ? "--" : `f${Math.round(s * player.fps())}`);
  const paintActions = () => {
    const e = cur();
    inB.disabled = outB.disabled = !e;
    const ready = !!e && clipIn != null && clipOut != null && clipOut > clipIn;
    clipB.disabled = !ready;
    clipB.title = ready ? `Cut ${fmtMark(clipIn)} to ${fmtMark(clipOut)} into a new video` : "Mark in ( [ ) and out ( ] ), then Clip";
    markLbl.textContent = clipIn == null && clipOut == null ? "" : `${fmtMark(clipIn)}→${fmtMark(clipOut)}`;
    markLbl.classList.toggle("on", ready);
    player.setRange(clipIn == null && clipOut == null ? null : { in: clipIn, out: clipOut });
    saveB.disabled = !e;
    saveB.innerHTML = e?.saved ? I.check : I.save;
    saveB.title = e?.saved ? `Saved as ${e.savedPath || e.filename}. Click to save another copy.` : "Save a copy to output/Nexus/kept";
    voiceB.disabled = !e || e.has_audio === false;
    voiceB.title = e && e.has_audio === false ? "This video has no sound" : "Save someone's voice from this video, so later clips keep it";
    const state = e?.kind === "take" ? opts.takeState?.(e) : null;
    useB.style.display = state === "other" ? "" : "none";
    if (state === "other") {
      // busy() temporarily replaces the label while pick() repaints the bar.
      if (!useB.disabled) useB.querySelector("span").textContent = useB.dataset.sure ? "Sure? Use take" : `Use take ${e.take}`;
      useB.title = `Make take ${e.take} the one clip ${e.clip} of the chain uses`;
    } else delete useB.dataset.sure;
    audioB.innerHTML = movieAudio ? I.vol : I.mute;
    audioB.classList.toggle("on", movieAudio);
    audioB.title = movieAudio ? "Movie sound: on" : "Movie sound: off (silent movie)";
    const saved = history.filter((x) => x.saved);
    const bad = movieProblem(saved);
    movieB.disabled = !!bad;
    movieB.title = bad || `Join the ${saved.length} saved videos in the scene bar, left to right`;
    chainB.title = `Join clip 1 onward of ${opts.chain()} into one movie, each join's sound faded the Motion Context way`;
  };
  const movieProblem = (saved) => {
    if (saved.length < 2) return "Create Movie joins saved videos. Save at least two first (dashed ones are not saved).";
    const r = saved[0];
    const off = saved.find((x) => x.width !== r.width || x.height !== r.height || Math.abs((x.fps || 0) - (r.fps || 0)) > 0.01);
    return off ? `Saved videos need one size and frame rate: ${off.width}x${off.height} against ${r.width}x${r.height}.` : "";
  };
  const paintInfo = () => {
    const e = cur();
    info.style.visibility = e ? "" : "hidden";
    if (!e) return;
    infoT.innerHTML = `<b>${esc(e.width || "?")}x${esc(e.height || "?")}</b> · ${e.fps ? esc(Math.round(Number(e.fps) * 100) / 100) : "?"} fps · ${esc(e.frames ?? "?")} frames${e.size_bytes ? " · " + esc(fmtSize(Number(e.size_bytes))) : ""}${e.has_audio ? " · sound" : ""}${e.seed != null ? " · seed " + esc(e.seed) : ""}${e.proxy ? " · preview copy" : ""}`;
    nav.style.display = history.length > 1 ? "" : "none";
    navN.textContent = `${active + 1}/${history.length}`;
  };
  const refresh = () => { paintTiles(); paintActions(); paintInfo(); };

  const show = (i, { autoplay = true, asked = false } = {}) => {
    if (i < 0 || i >= history.length) return;
    if (i !== active) { clipIn = clipOut = null; delete useB.dataset.sure; }
    active = i;
    const e = history[i];
    e.badge = e.kind === "take" ? `clip ${e.clip} · take ${e.take}` : e.kind === "chain" ? `chain movie · ${e.clips || "?"} clips` : (e.format || "");
    player.load(e, { autoplay, asked });
    refresh();
    // Scroll only the scene strip. scrollIntoView also moves the panel's
    // ancestors when the node is partly outside the viewport.
    if (e.tile && bar.clientWidth) {
      const left = e.tile.offsetLeft, right = left + e.tile.offsetWidth;
      if (left < bar.scrollLeft) bar.scrollLeft = left;
      else if (right > bar.scrollLeft + bar.clientWidth) bar.scrollLeft = right - bar.clientWidth;
    }
    opts.onShow?.(e);
  };
  const navBy = (d) => { if (history.length > 1) show((active + d + history.length) % history.length, { asked: true }); };
  // Cycle follows the scene bar as it is now: takes added since cycle was
  // switched on are played, and a reordered bar plays in its new order.
  const advance = () => {
    if (!history.length) return;
    show((active + 1 + history.length) % history.length, { asked: true });   // it was playing
  };

  // thumbnails, one at a time
  let posters = Promise.resolve();
  const poster = (e) => { posters = posters.then(() => drawPoster(e)).catch(() => {}); };
  const drawPoster = (e) => new Promise((resolve) => {
    const t = e.tile;
    if (!t) return resolve();
    if (needsCopy(e)) {
      const img = new Image();
      img.onload = () => { t.style.backgroundImage = `url("${img.src}")`; resolve(); };
      img.onerror = () => resolve();
      img.src = api.apiURL(`${BASE}/view/frame?${new URLSearchParams({ video: e.filename, subfolder: e.subfolder || "", frame: "1" })}`);
      return;
    }
    const v = document.createElement("video");
    let done = false;
    const finish = () => { if (done) return; done = true; clearTimeout(hard); try { v.removeAttribute("src"); v.load(); } catch { /* */ } resolve(); };
    const soft = setTimeout(resolve, 5000);
    const hard = setTimeout(finish, 60000);
    const draw = () => {
      try {
        if (!v.videoWidth) return;
        const c = document.createElement("canvas");
        c.width = 176; c.height = 104;
        const ar = v.videoWidth / v.videoHeight;
        let w = c.width, h = w / ar;
        if (h > c.height) { h = c.height; w = h * ar; }
        c.getContext("2d").drawImage(v, (c.width - w) / 2, (c.height - h) / 2, w, h);
        t.style.backgroundImage = `url(${c.toDataURL("image/jpeg", 0.7)})`;
      } catch { /* stays black */ }
    };
    v.muted = true; v.preload = "auto"; v.src = viewURL(e, e.rand);
    v.addEventListener("error", () => { clearTimeout(soft); finish(); });
    v.addEventListener("loadeddata", () => { draw(); try { v.currentTime = Math.min(0.04, (v.duration || 1) / 2); } catch { finish(); } });
    v.addEventListener("seeked", () => { draw(); clearTimeout(soft); finish(); }, { once: true });
  });

  // long-press to reorder, click to play
  let press = null, dragging = null, holdT = null;
  const clearDrop = () => bar.querySelectorAll(".nv-before,.nv-after").forEach((x) => x.classList.remove("nv-before", "nv-after"));
  const target = (x) => {
    let best = null, dist = Infinity;
    for (const e of history) {
      if (e === dragging || !e.tile) continue;
      const r = e.tile.getBoundingClientRect();
      const mid = r.left + r.width / 2;
      if (Math.abs(x - mid) < dist) { dist = Math.abs(x - mid); best = { e, before: x < mid }; }
    }
    return best;
  };
  const endPress = () => {
    clearDrop();
    dragging?.tile?.classList.remove("nv-dragging");
    dragging = null; press = null;
    clearTimeout(holdT); holdT = null;
    player.root.closest(".h3nx")?.classList.remove("nv-reorder");
    document.removeEventListener("pointermove", onMove);
    document.removeEventListener("pointerup", onUp);
    document.removeEventListener("pointercancel", endPress);
  };
  function onMove(ev) {
    if (!press) return;
    if (dragging) {
      clearDrop();
      // near either end, the bar scrolls so tiles past the visible ones can be reached
      const r = bar.getBoundingClientRect();
      if (ev.clientX < r.left + 40) bar.scrollLeft -= 14;
      else if (ev.clientX > r.right - 40) bar.scrollLeft += 14;
      const t = target(ev.clientX);
      if (t) t.e.tile.classList.add(t.before ? "nv-before" : "nv-after");
    } else if (holdT && Math.hypot(ev.clientX - press.x, ev.clientY - press.y) > 5) {
      clearTimeout(holdT); holdT = null;
    }
  }
  function onUp(ev) {
    if (!press) return;
    const e = press.e;
    if (dragging) {
      const from = history.indexOf(dragging);
      const t = target(ev.clientX);
      if (from >= 0 && t) {
        let to = history.indexOf(t.e) + (t.before ? 0 : 1);
        if (from < to) to -= 1;
        if (from !== to) {
          const keep = cur();
          const [m] = history.splice(from, 1);
          history.splice(to, 0, m);
          for (const x of history) bar.insertBefore(x.tile, add);
          active = history.indexOf(keep);
          refresh();
          opts.onChange?.();
        }
      }
    } else if (holdT) {
      clearTimeout(holdT); holdT = null;
      show(history.indexOf(e), { asked: true });
    }
    endPress();
  }
  const makeTile = (e) => {
    const t = el("div", "nv-tile");
    const x = el("div", "nv-tx", "✕");
    x.title = e.kind === "take" ? "Delete this take" : "Take off the scene bar (the file stays)";
    x.addEventListener("pointerdown", (ev) => ev.stopPropagation());
    x.onclick = (ev) => { ev.stopPropagation(); removeOrDelete(e, x); };
    t.append(el("span", "nv-tl"), x);
    t.addEventListener("pointerdown", (ev) => {
      if (ev.button !== 0) return;
      ev.stopPropagation();
      endPress();
      press = { x: ev.clientX, y: ev.clientY, e };
      holdT = setTimeout(() => {
        holdT = null;
        if (press?.e === e) {
          dragging = e;
          t.classList.add("nv-dragging");
          player.root.closest(".h3nx")?.classList.add("nv-reorder");
        }
      }, 300);
      document.addEventListener("pointermove", onMove);
      document.addEventListener("pointerup", onUp);
      document.addEventListener("pointercancel", endPress);
    });
    e.tile = t;
    bar.insertBefore(t, add);
    poster(e);
  };
  // X on a take deletes the take (asks once, never the take in use);
  // anything else only leaves the scene bar
  const removeOrDelete = async (e, x) => {
    const state = e.kind === "take" ? opts.takeState?.(e) : null;
    if (e.kind !== "take" || state === "picked" || !opts.deleteTake) {
      if (state === "picked") player.toast(`Take ${e.take} is the one clip ${e.clip} uses, so it stays. It is off the bar.`);
      remove(e);
      return;
    }
    if (!x.dataset.sure) {
      x.dataset.sure = "1";
      x.style.display = "flex"; x.style.background = "rgba(180,40,40,.95)";
      x.title = `Click again to delete take ${e.take} of clip ${e.clip}`;
      player.toast(`Click ✕ again to delete take ${e.take} of clip ${e.clip} and its upscale`);
      setTimeout(() => { if (x.isConnected) { delete x.dataset.sure; x.style.display = ""; x.style.background = ""; } }, 4000);
      return;
    }
    try {
      const d = await opts.deleteTake(e);
      remove(e);
      player.toast(d?.gone ? `Take ${e.take} of clip ${e.clip} was already deleted. It is off the bar.`
        : `Deleted take ${e.take} of clip ${e.clip}`);
    }
    catch (err) { player.toast("Could not delete it: " + (err.message || err)); }
  };
  const remove = (e) => {
    const i = history.indexOf(e);
    if (i < 0) return;
    e.tile?.remove();
    history.splice(i, 1);
    if (!history.length) { active = -1; player.clearTo("The scene bar is empty. Run a clip or press + to load one."); refresh(); opts.onShow?.(null); }
    else if (i === active) show(Math.min(i, history.length - 1), { autoplay: false });
    else { if (i < active) active -= 1; refresh(); }
    opts.onChange?.();
  };
  const same = (a, b) => a.filename === b.filename && (a.subfolder || "") === (b.subfolder || "");
  const addEntry = (info, { autoplay = true, play = true, asked = false } = {}) => {
    const have = history.findIndex((e) => same(e, info));
    if (have >= 0) {
      Object.assign(history[have], info, { rand: newRand() });
      if (play) show(have, { autoplay, asked });
      return history[have];
    }
    const e = { ...info, rand: newRand(), saved: !!info.saved };
    history.push(e);
    let lost = false;
    while (history.length > HISTORY_CAP) {
      const gone = history.shift();
      gone.tile?.remove();
      if (active === 0) lost = true;
      active = Math.max(-1, active - 1);
    }
    makeTile(e);
    bar.scrollLeft = bar.scrollWidth;
    if (play) show(history.length - 1, { autoplay, asked });
    else if (lost) show(history.length - 1, { autoplay: false });   // the one playing left the bar
    else refresh();
    opts.onChange?.();
    return e;
  };

  const loadFile = async (item, extra = {}) => {
    const meta = await post(`${BASE}/view/probe`, { filename: item.filename, subfolder: item.subfolder || "" });
    return addEntry({
      filename: item.filename, subfolder: item.subfolder || "", type: "output",
      width: meta.width, height: meta.height, fps: meta.fps, frames: meta.frames,
      size_bytes: meta.size_bytes, codec: meta.codec, format: meta.format, has_audio: !!meta.has_audio,
      saved: true, kind: "file", ...extra,
    }, { asked: true });
  };

  let closePicker = null;
  const openPicker = async () => {
    closePicker?.();
    const o = el("div", "nv-picker-o");
    o.innerHTML = `<div class="nv-picker" role="dialog" aria-label="Load a video"><header><span>Load a video into the scene bar</span>${opts.uploadClip ? `<button class="nv-up-b" data-upload title="Upload a video of your own as the clip being made: it is sized and cut to the clip, and the next clip continues from it">Upload a clip...</button>` : ""}<button data-close title="Close (Esc)">✕</button></header>
      <input type="text" placeholder="Search the output folder" spellcheck="false" autocomplete="off"/>
      <div class="nv-pl"><div class="nv-pe">Loading...</div></div></div>`;
    overlayHost().appendChild(o);
    const input = o.querySelector("input"), list = o.querySelector(".nv-pl");
    const close = () => { o.remove(); document.removeEventListener("keydown", key, true); if (closePicker === close) closePicker = null; };
    closePicker = close;
    const key = (ev) => { if (ev.key === "Escape") { ev.stopPropagation(); close(); } };
    document.addEventListener("keydown", key, true);
    o.querySelector("[data-close]").onclick = close;
    const upB = o.querySelector("[data-upload]");
    if (upB) upB.onclick = () => { close(); opts.uploadClip(); };
    o.onclick = (ev) => { if (ev.target === o) close(); };
    input.addEventListener("keydown", (ev) => ev.stopPropagation());
    input.focus();
    let items = [];
    try {
      const r = await api.fetchApi(`${BASE}/view/list`, { timeoutMs: null });
      items = await r.json();
      if (!Array.isArray(items)) items = [];
    } catch (err) { list.innerHTML = `<div class="nv-pe">Could not list the output folder: ${esc(err.message || err)}</div>`; return; }
    const paint = (f) => {
      f = (f || "").toLowerCase();
      const shown = items.filter((it) => `${it.subfolder ? it.subfolder + "/" : ""}${it.filename}`.toLowerCase().includes(f));
      list.innerHTML = shown.length ? shown.map((it) => {
        const p = `${it.subfolder ? it.subfolder + "/" : ""}${it.filename}`;
        return `<div class="nv-pr" data-i="${items.indexOf(it)}"><span title="${esc(p)}">${esc(p)}</span><span>${fmtSize(it.size_bytes)}</span></div>`;
      }).join("") : `<div class="nv-pe">${items.length ? "Nothing matches" : "No videos in the output folder yet"}</div>`;
      list.querySelectorAll(".nv-pr").forEach((row) => row.onclick = async () => {
        close();
        try { await loadFile(items[Number(row.dataset.i)]); player.toast(`Loaded ${items[Number(row.dataset.i)].filename}`); }
        catch (err) { player.toast("Could not load it: " + (err.message || err)); }
      });
    };
    paint("");
    input.oninput = () => paint(input.value);
  };

  const markIn = () => {
    if (!cur()) return;
    clipIn = player.time();
    if (clipOut != null && clipOut <= clipIn) clipOut = null;
    paintActions();
  };
  const markOut = () => {
    if (!cur()) return;
    clipOut = player.time();
    if (clipIn != null && clipOut <= clipIn) clipIn = null;
    paintActions();
  };
  const busy = async (b, work) => {
    const html = b.innerHTML;
    b.disabled = true;
    b.innerHTML = "...";
    try { await work(); } finally { b.innerHTML = html; b.disabled = false; paintActions(); }
  };
  const cutClip = () => busy(clipB, async () => {
    const e = cur();
    if (!e || clipIn == null || clipOut == null) return;
    try {
      const d = await post(`${BASE}/view/clip`, { filename: e.filename, subfolder: e.subfolder || "", start_s: clipIn, end_s: clipOut });
      clipIn = clipOut = null;
      await loadFile(d, { kind: "cut" });
      player.toast(`Clipped to output/${d.path} · ${d.frames} frames`);
    } catch (err) { player.toast("Clip failed: " + (err.message || err)); }
  });
  const save = () => busy(saveB, async () => {
    const e = cur();
    if (!e) return;
    try {
      const d = await post(`${BASE}/view/save`, { videos: [{ filename: e.filename, subfolder: e.subfolder || "" }] });
      const s = (d.saved || [])[0];
      if (!s) throw new Error((d.skipped || [])[0]?.reason || "nothing saved");
      Object.assign(e, { filename: s.filename, subfolder: s.subfolder, type: "output", saved: true, savedPath: s.path, rand: newRand(),
                         kind: "file" });
      if (e.tile) e.tile.querySelector(".nv-tx").title = "Take off the scene bar (the file stays)";
      show(active, { autoplay: player.playing(), asked: !player.resting() });
      opts.onChange?.();
      player.toast(`Saved to output/${s.path}`);
    } catch (err) { player.toast("Save failed: " + (err.message || err)); }
  });
  const useTake = async () => {
    const e = cur();
    if (!e || e.kind !== "take") return;
    if (opts.needsSure?.(e) && !useB.dataset.sure) {
      useB.dataset.sure = "1";
      paintActions();
      player.toast(opts.needsSure(e));
      return;
    }
    delete useB.dataset.sure;
    await busy(useB, async () => {
      try { await opts.pick(e); player.toast(`Clip ${e.clip} now uses take ${e.take}`); }
      catch (err) { player.toast("Could not use it: " + (err.message || err)); }
    });
    refresh();
  };
  const createMovie = () => busy(movieB, async () => {
    const saved = history.filter((x) => x.saved);
    try {
      const d = await post(`${BASE}/view/movie`, { entries: saved.map((x) => ({ filename: x.filename, subfolder: x.subfolder || "" })), use_audio: movieAudio });
      await loadFile(d, { kind: "movie", joins: d.joins, frames: d.frames });
      player.toast(`Movie: output/${d.path} · ${d.duration_s.toFixed(1)}s (${d.how})`);
    } catch (err) { player.toast("Create Movie failed: " + (err.message || err)); }
  });
  const chainMovie = () => busy(chainB, async () => {
    try {
      const d = await post(`${BASE}/view/chain_movie`, { chain: opts.chain(), use_audio: movieAudio });
      await loadFile(d, { kind: "chain", chain: opts.chain(), joins: d.joins, clips: d.clips, frames: d.frames, saved: false });
      player.toast(`Chain movie: ${d.clips} clips, ${d.duration_s.toFixed(1)}s`);
    } catch (err) { player.toast("Chain movie failed: " + (err.message || err)); }
  });

  ready = true;
  const RUNTIME = ["tile", "rand", "proxy", "_copy", "proxyFailed", "proxyError", "proxyTried", "badge"];
  return {
    root: player.root, player,
    addResult: (r) => addEntry({
      kind: "take", chain: r.chain, clip: r.clip, take: r.take, seed: r.seed,
      filename: r.filename, subfolder: r.subfolder, type: "output",
      width: r.width, height: r.height, fps: r.fps || 24, frames: r.frames,
      size_bytes: r.size_bytes, codec: r.codec || "h264", format: r.format || "mp4",
      has_audio: !!r.has_audio, saved: false,
    }),
    // a take from the Chain section's take list
    showTake: (chain, clip, t) => addEntry({
      kind: "take", chain, clip, take: t.take, seed: t.seed,
      filename: t.filename, subfolder: t.subfolder, type: "output",
      fps: 24, frames: t.frames, size_bytes: t.size_bytes, codec: "h264", format: "mp4",
      has_audio: true, saved: false, width: t.width, height: t.height,
    }, { asked: true }),
    current: cur,
    repaint: refresh,
    prune: () => prune(),
    // Clear latents: every take of that chain leaves the scene bar, whether
    // or not its file could be deleted yet. Other videos stay.
    dropTakes: (chain) => {
      for (const e of history.filter((x) => x.kind === "take" && x.chain === chain)) remove(e);
    },
    getState: () => ({
      history: history.map((e) => Object.fromEntries(Object.entries(e).filter(([k]) => !RUNTIME.includes(k)))),
      active, prefs: { ...prefs }, movieAudio,
    }),
    setState: (s) => {
      if (!s || typeof s !== "object") return;
      Object.assign(prefs, s.prefs || {});
      if (typeof s.movieAudio === "boolean") movieAudio = s.movieAudio;
      for (const e of history) e.tile?.remove();
      history = (Array.isArray(s.history) ? s.history : []).filter((e) => e && e.filename)
        .map((e) => ({ ...e, rand: newRand() }));
      for (const e of history) makeTile(e);
      player.syncPrefs();
      if (history.length) show(Math.min(history.length - 1, Math.max(0, s.active | 0)), { autoplay: false });
      else refresh();
      prune();
    },
    destroy: () => { history = []; endPress(); closePicker?.(); player.destroy(); },
  };

  // after a restart or a cleared chain, drop entries whose file is gone
  async function prune() {
    // A check belongs to that entry and version, not the current occupant
    // of its slot. Save can even change the file on the same object.
    const missing = new Map();
    await Promise.all(history.map(async (e) => {
      const url = viewURL(e, e.rand);
      try {
        const r = await fetch(url, { headers: { Range: "bytes=0-0" }, cache: "no-store" });
        if (r.status === 404) missing.set(e, url);
      } catch { /* an unreachable server doesn't mean the file is gone */ }
    }));
    if (!missing.size) return;
    const keep = cur(), before = history.length;
    history = history.filter((e) => {
      if (!missing.has(e) || missing.get(e) !== viewURL(e, e.rand)) return true;
      e.tile?.remove();
      return false;
    });
    if (history.length === before) return;
    active = history.indexOf(keep);
    if (active >= 0) refresh();
    else if (history.length) show(0, { autoplay: false });
    else {
      player.clearTo("Earlier videos are no longer on disk.");
      refresh();
      opts.onShow?.(null);
    }
    opts.onChange?.();
  }
}

// ---------------------------------------------------------------------------
// upscaled: the chain as Chain Upscale left it
// ---------------------------------------------------------------------------
//   opts.chain()        the chain folder the panel is on
//   opts.onUser(ev)     user action, for linked playheads
//   opts.onShow(which)  "movie", a clip number, or null
//   opts.onChange()     a pref changed
//   opts.mp4Key()       the panel's Video settings, so clips made with
//                       other ones show as needing their video remade
//   opts.onStatus(s)    the chain's upscale status was read again
export function createUpViewer(opts) {
  let status = null;
  let which = null;          // "movie" or a clip number
  let loopJoin = false;
  let error = "";
  const prefs = { mode: "loop", muted: false, volume: 1, speed: 1 };
  // chain: the low-res chain folder and out: the upscale folder, both under
  // output; label: the chain's name as people know it
  const folder = () => opts.chain() || "h3_context";
  const outF = () => opts.out?.() || "";
  const label = () => opts.label?.() || folder();
  const mp4 = () => opts.mp4Key?.() ?? null;
  let request = null, destroyed = false;
  const sameFolders = () => request && request.chain_folder === folder() && request.output_folder === outF();
  const matchesPanel = () => sameFolders() && request.settings === JSON.stringify(mp4());
  const currentStatus = () => status && matchesPanel() ? status : null;
  const showing = () => which != null && currentStatus() ? which : null;

  const player = createPlayer({
    prefs, modes: ["off", "loop"],
    empty: "Upscaled clips of this chain play here.",
    canAct: () => showing() != null,
    onUnavailable: (msg) => clear(msg),
    onRest: () => paint(),
    onPrefs: () => opts.onChange?.(),
    onUser: (ev) => opts.onUser?.(ev),
    onPix: (pt) => opts.onPix?.(pt),
    pixPeer: () => opts.pixPeer?.() ?? null,
    onPlayPrefs: (p) => opts.onPlayPrefs?.(p),
    onTime: (t) => {
      if (!loopJoin) return;
      const j = nearestJoin(t);
      if (j == null) return;
      if (t > j + 1.0) player.seek(Math.max(0, j - 1.0));
    },
    // A delayed media error or drag belongs to the loaded file, never the
    // selection requested by a refresh that hasn't finished yet.
    proxy: (e) => post(`${UP}/upscale_preview`, { ...e.source, gpu: true }),
    frameURL: (e, n) => api.apiURL(`${UP}/upscale_frame?${new URLSearchParams({
      filename: `frame_${n}.png`, ...e.source, frame: String(n) })}`),
  });

  const prevB = btn(I.prevj, "Previous join", () => jump(-1));
  const nextB = btn(I.nextj, "Next join", () => jump(1));
  const loopB = btn(I.loopj, "", () => {
    if (!joinsSec().length) return;
    loopJoin = !loopJoin; if (loopJoin) toNearest(); paint();
  });
  const saveB = btn(I.save, "Save a copy of what is playing to output/Nexus/kept", () => saveCopy());
  const refreshB = btn(I.refresh, "Read the chain again", () => refresh());

  player.actions.append(prevB, nextB, loopB, saveB, refreshB);
  player.video.addEventListener("loadedmetadata", () => paint());
  const info = el("div", "nv-info");
  const infoT = el("span", "nv-info-t");
  info.append(infoT);
  const bar = el("div", "nv-bar");
  bar.setAttribute("aria-label", "Upscaled clips");
  wheelSlides(bar);
  const shelf = el("div", "nv-shelf");
  const shelfH = el("div", "nv-shelf-h", "<b>Clips</b><span></span>");
  const shelfN = shelfH.querySelector("span");
  shelf.append(shelfH, bar);
  player.root.insertBefore(info, player.actions.nextSibling);
  player.root.appendChild(shelf);

  const fpsOf = () => status?.videos?.fps || 24;
  const joinsSec = () => {
    if (showing() !== "movie") return [];
    const e = player.current();
    return (e?.joins || []).map((f) => f / (e.fps || fpsOf()));
  };
  const nearestJoin = (t) => {
    const js = joinsSec();
    if (!js.length) return null;
    return js.reduce((a, b) => (Math.abs(b - t) < Math.abs(a - t) ? b : a));
  };
  const jump = (d) => {
    const js = joinsSec(), t = player.time();
    const j = d > 0 ? js.find((x) => x - 1.0 > t + 0.05) : [...js].reverse().find((x) => x - 1.0 < t - 0.05);
    if (j != null) { player.seek(Math.max(0, j - 1.0)); player.video.play()?.catch?.(() => {}); }
  };
  const toNearest = () => {
    const j = nearestJoin(player.time());
    if (j != null) { player.seek(Math.max(0, j - 1.0)); player.video.play()?.catch?.(() => {}); }
  };
  // the file's size, like the low-res line: asked of the server once per
  // version of the file (a remade upscale gets a new rand), from the total
  // in a one-byte read's Content-Range
  const sizes = new Map();
  const sizeOf = (e) => {
    const url = viewURL(e, e.rand);
    if (sizes.has(url)) return sizes.get(url);
    sizes.set(url, 0);
    fetch(url, { headers: { Range: "bytes=0-0" }, cache: "no-store" }).then((r) => {
      const total = Number(((r.headers.get("Content-Range") || "").split("/")[1]) || r.headers.get("Content-Length") || 0);
      if (total && r.status === 206) { sizes.set(url, total); paint(); }
    }).catch(() => {});
    return 0;
  };
  const stateWord = (s) => !s || s.state === "new" ? "not upscaled" : s.state === "done" ? "done"
    : s.state === "encode" ? "video needs remaking" : s.state === "partial" ? "stopped partway" : "out of date";
  const paint = () => {
    const hasJoins = joinsSec().length > 0;
    prevB.disabled = nextB.disabled = loopB.disabled = !hasJoins;
    prevB.title = hasJoins ? "Previous join" : "Join buttons work on the movie, which marks its joins.";
    nextB.title = hasJoins ? "Next join" : prevB.title;
    loopB.classList.toggle("on", loopJoin && hasJoins);
    loopB.title = loopJoin ? "Looping a second either side of the nearest join (click to stop)" : "Loop a second either side of the nearest join";
    saveB.disabled = showing() == null;
    const e = player.current();
    // like the low-res player's line: what is playing; errors and the
    // first read show here too. The chain and its counts are in the
    // Clips header
    const vid = player.size();
    infoT.classList.toggle("warn", !!error);
    if (error) { info.style.visibility = ""; infoT.textContent = error; }
    else if (!status) { info.style.visibility = ""; infoT.textContent = "Reading the chain..."; }
    else if (e && vid.w) {
      info.style.visibility = "";
      const fps = Number(e.fps) || fpsOf();
      const frames = vid.d ? Math.round(vid.d * fps) : null;
      const size = sizeOf(e);
      infoT.innerHTML = `<b>${vid.w}x${vid.h}</b> · ${esc(Math.round(fps * 100) / 100)} fps${frames ? ` · ${esc(frames)} frames` : ""}${size ? " · " + esc(fmtSize(size)) : ""}${e.joins?.length ? ` · ${e.joins.length} join${e.joins.length === 1 ? "" : "s"}` : ""}`;
    } else info.style.visibility = "hidden";
    bar.querySelectorAll(".nv-utile").forEach((t) => t.classList.toggle("nv-active", t.dataset.w === String(which)));
  };
  const tile = (w, label, sub, cls, thumb, deletable) => {
    const t = el("div", `nv-utile ${cls || ""}`);
    t.dataset.w = String(w);
    t.innerHTML = `<div class="nv-uimg"><span class="nv-ul">${esc(label)}</span></div>`;
    if (thumb) t.firstElementChild.style.backgroundImage = `url("${thumb}")`;
    t.title = `${label}: ${sub}`;
    const owner = request;
    t.onclick = (ev) => { ev.stopPropagation(); if (owner === request && currentStatus()) play(w, { asked: true }); };
    if (deletable) {
      const x = el("div", "nv-tx", "✕");
      x.title = w === "movie" ? "Delete the movie" : `Delete clip ${w}'s upscale`;
      x.addEventListener("pointerdown", (ev) => ev.stopPropagation());
      x.onclick = (ev) => { ev.stopPropagation(); if (owner === request) deleteUpscale(w, x); };
      t.appendChild(x);
    }
    return t;
  };
  // X on the movie deletes the movie; on a clip, that clip's upscale (its
  // latent, frames and video: Chain Upscale's Redo clip). The low-res clip,
  // its takes and copies saved to output stay. Asks once; never while a
  // run is going, since it may be writing these files.
  const deleteUpscale = async (w, x) => {
    const what = w === "movie" ? "the movie" : `clip ${w}'s upscale`;
    if (opts.busy?.()) { player.toast(`Wait for the run to finish before deleting ${what}.`); return; }
    if (!x.dataset.sure) {
      x.dataset.sure = "1";
      x.style.display = "flex"; x.style.background = "rgba(180,40,40,.95)";
      x.title = `Click again to delete ${what}`;
      player.toast(`Click ✕ again to delete ${what}. ${w === "movie"
        ? "The clips' upscales stay, so Create movie can join them again."
        : "The low-res clip and its takes stay; Upscale makes it again."}`);
      setTimeout(() => { if (x.isConnected) { delete x.dataset.sure; x.style.display = ""; x.style.background = ""; } }, 4000);
      return;
    }
    // let go of the file first: Windows will not delete a video that is open
    if (which === w) { clear(`Deleting ${what}...`); await new Promise((r) => setTimeout(r, 150)); }
    const body = { chain_folder: folder(), output_folder: outF() };
    try {
      const d = w === "movie"
        ? await post(`${UP}/upscale_delete_movie`, body)
        : await post(`${UP}/upscale_redo`, { ...body, clip_index: Number(w) });
      const done = w === "movie" ? d.deleted : d.reset;
      player.toast(done ? `Deleted ${what}` : `${what[0].toUpperCase()}${what.slice(1)} was already gone.`);
    } catch (err) { player.toast("Could not delete it: " + (err.message || err)); }
    await refresh();
    opts.onDeleted?.(w);
  };
  const clipThumb = (i) => api.apiURL(`${UP}/upscale_thumb?${new URLSearchParams({
    chain_folder: folder(), output_folder: outF(), clip: String(i), v: status.thumbs?.[i] || "",
  })}`);
  // Read the actual movie, which can outlive its clips. Use the player's
  // frame endpoint for all codecs and retain only a small JPEG per viewer.
  let moviePoster = null;
  const movieTile = (movie) => {
    const key = new URLSearchParams({
      chain_folder: folder(), output_folder: outF(), which: "movie", v: movie.v,
      frame: String(Math.round((movie.fps || fpsOf()) / 2)),
    }).toString();
    if (moviePoster?.key !== key) {
      const poster = moviePoster = { key };
      const show = (url) => {
        const target = bar.querySelector('[data-w="movie"] .nv-uimg');
        if (target) target.style.backgroundImage = `url("${url}")`;
      };
      const img = new Image();
      img.onload = () => {
        if (poster !== moviePoster || destroyed) return;
        const c = document.createElement("canvas");
        const scale = Math.min(1, 480 / Math.max(img.naturalWidth, img.naturalHeight));
        c.width = Math.max(1, Math.round(img.naturalWidth * scale));
        c.height = Math.max(1, Math.round(img.naturalHeight * scale));
        try {
          c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
          poster.thumb = c.toDataURL("image/jpeg", 0.85);
        } catch { poster.thumb = img.src; }
        show(poster.thumb);
      };
      img.onerror = () => {
        if (poster !== moviePoster || destroyed) return;
        moviePoster = null; // retry on the next refresh
        if (status?.clips) show(clipThumb(1));
      };
      img.src = api.apiURL(`${UP}/upscale_frame?${key}`);
    }
    return tile("movie", "Movie", `${status.clips} clips`, "nv-done", moviePoster.thumb, true);
  };
  const paintBar = () => {
    bar.innerHTML = "";
    const empty = () => {
      // the same empty tile as the scene bar, so both strips match; nothing
      // to add from here, so no +
      const t = el("div", "nv-add nv-empty");
      t.title = "Upscaled clips show here. Press Upscale in the Upscale section.";
      bar.appendChild(t);
    };
    const n = status ? status.clips | 0 : 0;
    shelfN.textContent = !status ? "" : n || status.videos?.movie
      ? `${label()} · ${n} clip${n === 1 ? "" : "s"} · ${(status.done || []).length} upscaled${status.movie ? " · movie" : ""}`
      : "empty: upscales land here";
    if (!status || !(n || status.videos?.movie)) { empty(); return; }
    const v = status.videos || {};
    if (v.movie) bar.appendChild(movieTile(v.movie));
    for (let i = 1; i <= status.clips; i++) {
      const s = (status.states || [])[i - 1];
      const has = !!(v.clips || {})[String(i)];
      // a clip with anything upscaled (even stopped partway) can be deleted
      const any = has || (s && s.state !== "new");
      bar.appendChild(tile(i, `Clip ${i}`, stateWord(s), `${s?.state === "done" ? "nv-done" : s && s.state !== "new" ? "nv-stale" : ""}${has ? "" : " nv-off"}`, clipThumb(i), any));
    }
  };
  const clear = (msg) => {
    which = null;
    loopJoin = false;
    player.clearTo(msg);
    paint();
    opts.onShow?.(null);
  };
  const fileFor = (w) => w === "movie" ? status?.videos?.movie : status?.videos?.clips?.[w];
  const play = (w, { autoplay = true, asked = false } = {}) => {
    const f = fileFor(w);
    if (!f?.filename) return clear(w === "movie" ? "No movie yet." : `Clip ${w} has no upscaled video yet.`);
    which = w;
    if (w !== "movie") loopJoin = false;
    player.load({
      source: { chain_folder: request.chain_folder, output_folder: request.output_folder, which: String(w) },
      filename: f.filename, subfolder: f.subfolder, type: "output", rand: f.v,
      codec: f.codec, fps: f.fps || fpsOf(), joins: w === "movie" ? (f.joins || null) : null,
      badge: w === "movie" ? "upscaled movie" : `upscaled clip ${w}`, format: "mp4",
    }, { autoplay, asked });
    paint();
    opts.onShow?.(w);
  };
  const saveCopy = async () => {
    if (showing() == null) return;
    const e = player.current();
    if (!e) return;
    try {
      // Nexus's own Save, so the copy lands in output/Nexus/kept
      const d = await post(`${BASE}/view/save`, { videos: [{ filename: e.filename, subfolder: e.subfolder || "" }] });
      const s = (d.saved || [])[0];
      if (!s) throw new Error(((d.skipped || [])[0] || {}).reason || "nothing saved");
      if (player.current() === e) player.toast(`Saved to output/${s.subfolder}/${s.filename}`);
    } catch (err) { if (player.current() === e) player.toast("Save failed: " + (err.message || err)); }
  };
  const refresh = async (show) => {
    if (destroyed) return;
    // Keep a requested clip separate from the clip actually loaded. A
    // second settings read can supersede the first without losing its target.
    const same = sameFolders();
    const target = show ?? (same ? request.pending ?? which : null);
    const body = { chain_folder: folder(), output_folder: outF(), mp4: mp4(), video: true };
    const mine = request = { chain_folder: body.chain_folder, output_folder: body.output_folder,
                             settings: JSON.stringify(body.mp4), pending: target };
    status = null;
    opts.onRefreshing?.();
    error = "";
    paintBar();
    if (!same || target !== which) clear("Reading the chain...");
    else {
      // Leave the media running, but suspend actions and linking until verified.
      paint();
      if (which != null) opts.onShow?.(null);
    }
    let answer = null, err = "";
    try {
      answer = await post(`${UP}/upscale_status`, body);
    } catch (e) {
      err = /not a folder/.test(e.message || "") ? `No clips in ${label()} yet.` : String(e.message || e);
    }
    if (mine !== request) return;
    mine.pending = null;
    if (!matchesPanel()) {
      clear("Reading the chain...");
      opts.onStatus?.(null);
      return;
    }
    status = answer?.clips != null || answer?.videos ? answer : null;
    error = err || (status ? "" : "Could not read the chain.");
    paintBar();
    const v = status?.videos || {};
    // Only auto-select on an unselected viewer. A missing requested clip
    // must not silently become another clip (or a movie).
    const w = target ?? (v.movie?.filename ? "movie" :
      Object.keys(v.clips || {}).map(Number).sort((a, b) => a - b).find((i) => fileFor(i)?.filename));
    const f = fileFor(w);
    const cur = player.current();
    if (!status || w == null) {
      clear(error || (status?.clips ? `No upscaled videos for ${label()} yet. Press Upscale in the Upscale section.` : `${label()} has no clips yet.`));
    } else if (which === w && f?.filename && f.v != null && cur && cur.filename === f.filename &&
               (cur.subfolder || "") === (f.subfolder || "") && cur.rand === f.v) {
      // the same file, same version: keep playing, only the join marks
      // may have moved (a setting change re-reads the status, it does not
      // remake the video)
      cur.fps = f.fps || fpsOf();
      if (w === "movie") { cur.joins = f.joins || null; player.redrawMarks(); }
      paint();
      opts.onShow?.(w);
    } else play(w, { autoplay: false });
    opts.onStatus?.(status);
  };

  return {
    root: player.root, player, refresh,
    // Before the clips' upscales are deleted: Windows keeps a video that is open.
    letGoOfClips: async () => {
      if (which === null || which === "movie") return;
      clear("Deleting the upscales...");
      await new Promise((r) => setTimeout(r, 150));
    },
    repaint: () => paint(),
    status: currentStatus,
    showing,
    getState: () => ({ prefs: { ...prefs } }),
    setState: (s) => { Object.assign(prefs, s?.prefs || {}); player.syncPrefs(); },
    destroy: () => { destroyed = true; request = status = moviePoster = null; which = null; player.destroy(); },
  };
}
