// H3 Motion Context Nexus: the all-in-one panel.
//
// Built on H3 Oasis's scaffolding, restyled to the approved mockup.
//   - One DOM widget named "nexus_ui". getValue serializes the whole panel
//     (execState + io_id + open sections) into the workflow and into the
//     prompt; nexus_node.py reads execState and io_id from that JSON.
//   - Results come back on "h3mc-nexus/status", routed by io_id. A result
//     that lands before the panel is ready waits in PENDING.
//   - Fixed starting size; CSS owns the inside. No computeSize or onResize
//     overrides (that is the runaway-height bug from the Oasis days).
//   - The settings rail re-renders as HTML on change. The header, the
//     workspace and the viewer areas are built once and changed in place,
//     so nothing that plays or has focus gets rebuilt under the user.
//   - Look and text size are shared by every Nexus node and saved in the
//     ComfyUI user folder.
//   - No web fonts are fetched. Inter and JetBrains Mono are used when
//     installed; otherwise the system UI and mono fonts stand in.

import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { openFileMenu } from "./h3_file_menu.js";
import { VIEWER_CSS, createLive, createLowViewer, createUpViewer, overlayHost } from "./h3_nexus_viewer.js";
import { HELP, HELP_CSS, helpHTML, helpText } from "./h3_nexus_help.js";
import { LYRICS_CSS, createLyrics } from "./h3_nexus_lyrics.js";
import { VOICE_CSS, openVoiceSaver } from "./h3_voice_saver.js";
import { DEFAULTS as STORY, LOOKS, THEME_VARS, LLM_SOURCES, LLM_TIPS, OWN_NOTE, SENT_NOTE, SERVICES, createStoryPanel, dragTaller, findModels, flagProblem, mixNote, onLlm, onLook, pickNote, post as storyPost, serviceKey, serviceOf, shareLlm, shareLook, sourceOf, sourcePatch, themeVars } from "./h3_story_panel.js";

const NODE_ID = "MiniMaxH3MotionContextNexus";
const WIDGET = "nexus_ui";
const EVENT = "h3mc-nexus/status";
const BASE = "/h3_motion_context/nexus";

// bundled fonts (SIL Open Font License, see web/fonts)
const FONT_URL = (f) => new URL(`./fonts/${f}`, import.meta.url).href;
const FONTS = `
@font-face{font-family:"Nexus Inter";src:url("${FONT_URL("inter-latin-wght-normal.woff2")}") format("woff2");font-weight:100 900;font-style:normal;font-display:swap;}
@font-face{font-family:"Nexus Orbitron";src:url("${FONT_URL("orbitron-latin-wght-normal.woff2")}") format("woff2");font-weight:400 900;font-style:normal;font-display:swap;}
@font-face{font-family:"Nexus Mono";src:url("${FONT_URL("jetbrains-mono-latin-wght-normal.woff2")}") format("woff2");font-weight:100 800;font-style:normal;font-display:swap;}
`;

// styles
// Design tokens: every color comes from the look's variables. --edge and
// --edge-soft tint the thin outer borders with the look's main color.
// the browser's CSS.escape: this file's own CSS constant (the styles
// below) hides the global of the same name
const cssEsc = (v) => (globalThis.CSS && typeof globalThis.CSS.escape === "function"
  ? globalThis.CSS.escape(String(v)) : String(v).replace(/["\\\]\[]/g, "\\$&"));
const CSS = `
.h3nx{
  --bg:#07080A;--panel:#14171B;--panel2:#1B1F24;--line:#2A2F36;--text:#E8EAED;
  --dim:#9AA1AB;--accent:#7AA7FF;--ink:#0A0B0D;--warn:#F0A64A;--ok:#5BC48A;
  --stage:#000;--shadow:0 1px 0 rgba(255,255,255,.04) inset,0 12px 32px rgba(0,0,0,.45);
  --r:12px;--rs:7px;--gap:16px;
  --sans:"Nexus Inter",'Inter',system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;
  --mono:"Nexus Mono",'JetBrains Mono',ui-monospace,'Cascadia Mono',Consolas,monospace;
  --fs:13px;
  --edge:color-mix(in srgb,var(--accent) 55%,var(--line));
  --edge-soft:color-mix(in srgb,var(--accent) 28%,var(--line));
  --glow:color-mix(in srgb,var(--accent) 14%,transparent);
  box-sizing:border-box;width:100%;height:100%;display:flex;flex-direction:column;gap:14px;
  padding:14px;color:var(--text);font-family:var(--sans);
  background:radial-gradient(1100px 520px at 0% 0%,var(--glow),transparent 65%),
             radial-gradient(900px 480px at 100% 100%,color-mix(in srgb,var(--accent) 9%,transparent),transparent 65%),var(--bg);
  font-size:var(--fs);line-height:1.35;border-radius:var(--r);overflow:hidden;
}
.h3nx[data-look="console"]{
  --bg:#111214;--panel:#1E1F22;--panel2:#26282C;--line:#393C42;--text:#F2EFE9;
  --dim:#ADA89F;--accent:#FF7A2F;--ink:#161719;--warn:#FFC24B;--ok:#7CCB6B;--stage:#0B0B0C;
  --shadow:0 1px 0 rgba(255,255,255,.03) inset,0 12px 32px rgba(0,0,0,.45);
}
.h3nx[data-look="mint"]{
  --bg:#96DCFF;--panel:#100B05;--panel2:#1B1610;--line:#342F29;--text:#F1ECE4;
  --dim:#A09B94;--accent:#85BC95;--ink:#100B05;--warn:#F0A64A;--ok:#5BC48A;--stage:#000;
  --shadow:0 1px 0 rgba(255,255,255,.04) inset,0 8px 22px rgba(16,11,5,.28);
}
.h3nx[data-look="cyber"]{
  --bg:#1F1F1F;--panel:#0A0A14;--panel2:#15151F;--line:#2E2E37;--text:#ECEEF1;
  --dim:#96979D;--accent:#5AFFB9;--ink:#0A0B0D;--warn:#F0A64A;--ok:#5BC48A;--stage:#000;
  --shadow:0 1px 0 rgba(255,255,255,.03) inset,0 12px 32px rgba(0,0,0,.5);
}
.h3nx *{box-sizing:border-box;}
.h3nx button{font-family:inherit;}
.h3nx :focus-visible{outline:2px solid var(--accent);outline-offset:1px;}
.h3nx .nx-card{background:var(--panel);border:1px solid var(--edge-soft);border-top:2px solid var(--edge);border-radius:var(--r);box-shadow:var(--shadow);}
.h3nx .nx-card.nx-head,.h3nx .nx-card.nx-strip{border-top-width:1px;}

/* header */
.h3nx{--bar-h:calc(var(--fs) * 4.9231);}
.h3nx .nx-head{display:flex;align-items:center;gap:12px;height:var(--bar-h);padding:0 12px;flex-shrink:0;overflow:hidden;}
.h3nx .nx-head > *{flex-shrink:0;}
.h3nx .nx-head > .nx-search{flex-shrink:1;}
.h3nx .nx-clock{flex:1 1 auto;}
/* a crowded header drops what it can do without, in steps */
.h3nx .nx-head.tight .nx-kbd,.h3nx .nx-head.tight .nx-sub,.h3nx .nx-head.tight [data-looks] button:not(.on) .nx-lt{display:none;}
.h3nx .nx-head.tighter .nx-brand-t,.h3nx .nx-head.tighter [data-looks] .nx-lt{display:none;}
.h3nx .nx-head.tightest .nx-search{display:none;}
.h3nx .nx-brand{display:flex;align-items:center;gap:10px;}
.h3nx .nx-brand-t{display:flex;flex-direction:column;}
.h3nx .nx-name{font-weight:700;font-size:1.15em;letter-spacing:.01em;}
.h3nx .nx-sub{font-size:.78em;color:var(--dim);}
.h3nx .nx-seg{display:flex;gap:3px;padding:3px;background:var(--panel2);border:1px solid var(--edge-soft);border-radius:var(--rs);}
.h3nx .nx-seg button{height:calc(var(--fs) * 2.3077);padding:0 10px;border:0;border-radius:calc(var(--rs) - 2px);background:transparent;color:var(--dim);font-weight:600;font-size:.85em;cursor:pointer;display:flex;align-items:center;justify-content:center;gap:6px;white-space:nowrap;}
.h3nx .nx-seg button:hover{color:var(--text);}
.h3nx .nx-seg button.on{background:var(--accent);color:var(--ink);}
.h3nx .nx-seg.full{width:100%;}
.h3nx .nx-seg.full button{flex:1 1 auto;}
/* narrow columns: button groups wrap onto more lines and long labels wrap inside their button */
.h3nx .nx-seg.full{flex-wrap:wrap;}
.h3nx .nx-seg.full button{min-width:calc(var(--fs) * 3);height:auto;min-height:calc(var(--fs) * 2.3077);padding:4px 8px;white-space:normal;line-height:1.15;text-align:center;}
.h3nx .nx-search{display:flex;align-items:center;gap:8px;flex:0 1 230px;min-width:calc(var(--fs) * 6);height:calc(var(--fs) * 2.6154);padding:0 10px;background:var(--panel2);border:1px solid var(--line);border-radius:var(--rs);color:var(--dim);}
.h3nx .nx-search input{flex:1;min-width:0;background:transparent;border:0;outline:none;color:var(--text);font:inherit;font-size:.9em;}
.h3nx .nx-kbd{font-family:var(--mono);font-size:.78em;padding:1px 6px;border:1px solid var(--line);border-radius:4px;white-space:nowrap;}
.h3nx .nx-dot{width:12px;height:12px;border-radius:50%;border:1px solid var(--line);flex-shrink:0;}
.h3nx .nx-btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;height:calc(var(--fs) * 2.6154);padding:0 14px;border-radius:var(--rs);border:1px solid var(--edge-soft);background:var(--panel2);color:var(--text);font-weight:600;font-size:.92em;cursor:pointer;white-space:nowrap;}
.h3nx .nx-btn:hover{border-color:var(--accent);}
.h3nx .nx-btn:disabled{opacity:.45;cursor:default;}
.h3nx .nx-btn.primary{background:var(--accent);border-color:var(--accent);color:var(--ink);font-weight:700;}
.h3nx .nx-btn.primary:hover{filter:brightness(1.08);}
.h3nx .nx-btn.sm{height:calc(var(--fs) * 2.1538);padding:0 10px;font-size:.85em;}
.h3nx .nx-btn.icon{width:calc(var(--fs) * 2.6154);padding:0;}
.h3nx .nx-btn.icon.sm{width:calc(var(--fs) * 2.1538);}
.h3nx .nx-btn.stop{color:var(--warn);}
.h3nx .nx-btn.danger{color:var(--warn);}
.h3nx .nx-vr{width:1px;height:calc(var(--fs) * 2.1538);background:var(--line);flex-shrink:0;}
.h3nx .nx-grow{flex:1;}

/* body */
.h3nx .nx-body{flex:1;min-height:0;display:flex;gap:0;}
.h3nx .nx-rail{width:420px;flex-shrink:0;display:flex;flex-direction:column;padding:10px;gap:8px;min-height:0;}
.h3nx .nx-rail.right{width:360px;}
.h3nx .nx-rail-h{display:flex;align-items:center;justify-content:space-between;padding:2px 6px 4px;font-weight:700;color:var(--accent);}
/* column edges you can drag; double-click puts a column back */
.h3nx .nx-split{width:var(--gap);flex-shrink:0;cursor:col-resize;position:relative;touch-action:none;}
.h3nx .nx-split::after{content:"";position:absolute;top:30%;bottom:30%;left:50%;width:3px;margin-left:-1.5px;border-radius:2px;background:var(--edge-soft);opacity:0;transition:opacity .15s;}
.h3nx .nx-split:hover::after,.h3nx .nx-split.drag::after{opacity:1;background:var(--accent);}
.h3nx .nx-rail-h span{font-size:.78em;color:var(--dim);font-weight:400;}
.h3nx .nx-rail-scroll{flex:1;min-height:0;overflow-y:auto;overflow-x:hidden;display:flex;flex-direction:column;gap:8px;}
/* columns scroll with the wheel only: no scrollbar, so nothing squeezes when one starts to scroll */
.h3nx .nx-rail-scroll,.h3nx .nx-work,.h3nx .nx-panel-b{scrollbar-width:none;}
.h3nx .nx-rail-scroll::-webkit-scrollbar,.h3nx .nx-work::-webkit-scrollbar,.h3nx .nx-panel-b::-webkit-scrollbar{display:none;width:0;height:0;}
.h3nx .nx-sec{border-radius:var(--rs);border:1px solid var(--edge-soft);flex-shrink:0;background:transparent;}
.h3nx .nx-sec:hover{border-color:var(--edge);}
.h3nx .nx-sec.open{border-color:var(--edge);background:var(--panel2);box-shadow:inset 3px 0 0 var(--accent);}
.h3nx .nx-sec.soon{opacity:.5;}
.h3nx .nx-sec.hit .nx-sec-label{color:var(--accent);}
.h3nx .nx-sec-head{display:flex;align-items:center;gap:9px;width:100%;height:calc(var(--fs) * 3.0769);padding:0 10px;background:transparent;border:0;color:var(--text);cursor:pointer;font:inherit;text-align:left;}
.h3nx .nx-sec.soon .nx-sec-head{cursor:default;}
.h3nx .nx-sec-ic{display:flex;color:var(--accent);flex-shrink:0;opacity:.9;}
.h3nx .nx-sec-label{font-weight:600;font-size:.92em;}
.h3nx .nx-sec.open .nx-sec-label{color:var(--accent);}
.h3nx .nx-sec-sum{flex:1;min-width:0;text-align:right;color:var(--dim);font-size:.82em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.h3nx .nx-chev{flex-shrink:0;transition:transform .15s;}
.h3nx .nx-sec.open .nx-chev{transform:rotate(90deg);}
.h3nx .nx-more{align-self:flex-start;display:inline-flex;align-items:center;gap:6px;height:calc(var(--fs) * 2);padding:0 10px;border-radius:999px;border:1px dashed var(--edge-soft);background:transparent;color:var(--accent);font:inherit;font-size:.8em;font-weight:600;cursor:pointer;}
.h3nx .nx-more:hover{border-color:var(--accent);}
.h3nx .nx-more .nx-chev path{stroke:var(--accent);}
.h3nx .nx-more.on .nx-chev{transform:rotate(90deg);}
.h3nx .nx-more-b{display:flex;flex-direction:column;gap:10px;padding:10px 0 0 10px;border-left:2px solid var(--edge-soft);}
.h3nx .nx-sec-body{display:flex;flex-direction:column;gap:10px;padding:4px 10px 12px;}
.h3nx .nx-field{display:flex;flex-direction:column;gap:4px;min-width:0;}
.h3nx .nx-lbl{font-size:.8em;color:var(--dim);display:flex;align-items:center;gap:6px;}
.h3nx .nx-row{display:flex;align-items:center;gap:8px;min-width:0;flex-wrap:wrap;row-gap:8px;}
.h3nx .nx-row > .nx-field{min-width:calc(var(--fs) * 8.5);}
.h3nx .nx-row > .nx-note{min-width:calc(var(--fs) * 8);}
.h3nx .nx-row > .nx-field{flex:1;}
.h3nx .nx-grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,calc(var(--fs) * 8.5)),1fr));gap:8px;min-width:0;}
.h3nx .nx-grid2 > .nx-field{min-width:0;}
.h3nx .nx-grid2.nx-two{grid-template-columns:repeat(2,minmax(0,1fr));}
.h3nx .nx-locked .nx-in{opacity:.5;cursor:not-allowed;font-style:italic;}
.h3nx .nx-in,.h3nx .nx-sel{width:100%;min-width:0;height:calc(var(--fs) * 2.4615);padding:0 8px;background:var(--panel);border:1px solid var(--line);border-radius:var(--rs);color:var(--text);font:inherit;font-size:.9em;outline:none;}
.h3nx .nx-sel{cursor:pointer;}
.h3nx .nx-in:focus,.h3nx .nx-sel:focus{border-color:var(--accent);}
.h3nx .nx-in.num{font-family:var(--mono);text-align:center;}
.h3nx .nx-sel option{background:var(--panel);color:var(--text);}
.h3nx .nx-note{font-size:.78em;color:var(--dim);line-height:1.45;overflow-wrap:anywhere;}
.h3nx [data-upnote]{min-height:1.45em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.h3nx .nx-vuewarn{display:flex;align-items:center;gap:10px;padding:8px 12px;flex-shrink:0;border-top-color:var(--warn);color:var(--text);font-size:.86em;line-height:1.45;}
.h3nx .nx-vuewarn[hidden]{display:none;}
.h3nx .nx-vuewarn b{color:var(--warn);}
.h3nx .nx-warn{font-size:.8em;color:var(--warn);line-height:1.45;overflow-wrap:anywhere;}
.h3nx .nx-sub-head{font-size:.78em;font-weight:600;color:var(--dim);text-transform:uppercase;letter-spacing:.06em;padding-top:4px;border-top:1px solid var(--line);margin-top:2px;padding-top:10px;}

/* switch */
.h3nx .nx-switch{display:flex;align-items:center;gap:10px;width:100%;padding:0;background:transparent;border:0;color:var(--text);font:inherit;cursor:pointer;text-align:left;}
.h3nx .nx-track{position:relative;width:34px;height:20px;flex-shrink:0;border-radius:10px;background:var(--line);transition:background .15s;}
.h3nx .nx-knob{position:absolute;top:3px;left:3px;width:14px;height:14px;border-radius:50%;background:var(--text);transition:left .15s,background .15s;}
.h3nx .nx-switch.on .nx-track{background:var(--accent);}
.h3nx .nx-switch.on .nx-knob{left:17px;background:var(--ink);}
.h3nx .nx-switch-t{display:flex;flex-direction:column;min-width:0;}
.h3nx .nx-switch-t b{font-weight:600;font-size:.92em;}
.h3nx .nx-switch-t span{font-size:.78em;color:var(--dim);}
.h3nx .nx-switch:disabled{cursor:default;opacity:.6;}

/* loras */
.h3nx .nx-pickbtn{display:flex;align-items:center;justify-content:space-between;gap:6px;text-align:left;}
.h3nx .nx-pickbtn span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.h3nx .nx-pickbtn svg{flex-shrink:0;}
.h3nx .nx-pick{display:flex;flex-direction:column;gap:6px;}
/* the search sits right under the name, above the trigger words */
.h3nx .nx-lora > .nx-row:nth-child(2){order:1;}
.h3nx .nx-lora > .nx-note,.h3nx .nx-lora > .nx-warn{order:2;}
.h3nx .nx-pick-list{max-height:calc(var(--fs) * 20);overflow-y:auto;border:1px solid var(--line);border-radius:var(--rs);background:var(--panel2);scrollbar-width:thin;scrollbar-color:var(--dim) transparent;}
.h3nx .nx-pick-list button{display:block;width:100%;padding:6px 8px;border:0;background:transparent;color:var(--text);font:inherit;font-size:.86em;text-align:left;cursor:pointer;overflow-wrap:anywhere;}
.h3nx .nx-pick-list button.at,.h3nx .nx-pick-list button:hover{background:var(--panel);box-shadow:inset 2px 0 0 var(--accent);}
.h3nx .nx-pick-list button.on{color:var(--accent);font-weight:600;}
.h3nx .nx-pick-list .nx-note{padding:6px 8px;}
.h3nx .nx-lora{display:flex;flex-direction:column;gap:6px;padding:8px;border:1px solid var(--line);border-radius:var(--rs);background:var(--panel);}
.h3nx .nx-lora.off{opacity:.55;}
/* the LoRA row: the file list keeps a usable width, and the strength and
   remove button drop to their own line when the column is too narrow */
.h3nx .nx-lora > .nx-row:first-child{gap:6px;}
.h3nx .nx-lora > .nx-row:first-child .nx-sel{flex:1 1 calc(var(--fs) * 9);min-width:calc(var(--fs) * 9);}
.h3nx .nx-lora > .nx-row:first-child .nx-step.sm{margin-left:auto;}
.h3nx .nx-lora > .nx-row:nth-child(2){flex-wrap:nowrap;gap:6px;}
.h3nx .nx-lora > .nx-row:nth-child(2) .nx-in{flex:1;min-width:0;}
.h3nx .nx-step.sm .nx-str{width:auto;}
.h3nx .nx-lora.drop-above{box-shadow:0 -2px 0 0 var(--accent);}
.h3nx .nx-lora.drop-below{box-shadow:0 2px 0 0 var(--accent);}
.h3nx .nx-grip{width:14px;height:calc(var(--fs) * 2.1538);flex-shrink:0;cursor:grab;display:grid;grid-template-columns:repeat(2,3px);gap:3px;align-content:center;justify-content:center;opacity:.5;}
.h3nx .nx-grip:hover{opacity:1;}
.h3nx .nx-grip i{width:3px;height:3px;border-radius:50%;background:var(--dim);}
.h3nx .nx-str{width:calc(var(--fs) * 5.2308);flex-shrink:0;}
.h3nx .nx-x{width:calc(var(--fs) * 2.1538);height:calc(var(--fs) * 2.1538);flex-shrink:0;border:0;background:transparent;color:var(--dim);cursor:pointer;border-radius:var(--rs);display:flex;align-items:center;justify-content:center;}
.h3nx .nx-x:hover{color:var(--warn);background:var(--panel2);}
.h3nx .nx-x:disabled{opacity:.3;cursor:default;background:transparent;color:var(--dim);}
.h3nx .nx-mini-sw{width:calc(var(--fs) * 2.1538);height:calc(var(--fs) * 2.1538);flex-shrink:0;border:0;background:transparent;cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0;}
.h3nx .nx-mini-sw .nx-track{width:26px;height:16px;}
.h3nx .nx-mini-sw .nx-knob{top:3px;left:3px;width:10px;height:10px;}
.h3nx .nx-mini-sw.on .nx-track{background:var(--accent);}
.h3nx .nx-mini-sw.on .nx-knob{left:13px;background:var(--ink);}

/* presets */
.h3nx .nx-preset{display:flex;flex-direction:column;gap:6px;padding:8px 8px 8px 10px;border:1px solid var(--line);border-radius:var(--rs);background:var(--panel);}
.h3nx .nx-preset-n{display:flex;align-items:baseline;gap:8px;min-width:0;}
.h3nx .nx-preset-n b{flex:1;min-width:0;font-weight:600;font-size:.92em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.h3nx .nx-preset-n span{font-size:.75em;color:var(--dim);white-space:nowrap;}
.h3nx .nx-preset-a{display:flex;align-items:center;gap:2px;}
.h3nx .nx-preset.on{border-color:var(--accent);}
.h3nx .nx-preset-n{cursor:pointer;}
.h3nx .nx-preset-n:hover b{color:var(--accent);}
.h3nx .nx-civit{height:calc(var(--fs) * 2.4615);padding:0 10px;flex-shrink:0;border-radius:var(--rs);border:1px solid var(--line);background:var(--panel2);color:var(--dim);font-weight:600;font-size:.78em;cursor:pointer;}
.h3nx .nx-civit:hover{color:var(--text);border-color:var(--dim);}
.h3nx .nx-civit:disabled{opacity:.4;cursor:default;}
.h3nx .nx-empty{font-size:.82em;color:var(--dim);text-align:center;padding:10px 4px;line-height:1.5;}

/* looks */
.h3nx .nx-looks{display:grid;grid-template-columns:repeat(auto-fill,minmax(calc(var(--fs) * 6.5),1fr));gap:6px;}
.h3nx .nx-look{display:flex;flex-direction:column;gap:6px;padding:8px;min-width:0;overflow:hidden;border-radius:var(--rs);border:1px solid var(--line);background:var(--panel);color:var(--text);cursor:pointer;font:inherit;font-size:.82em;font-weight:600;text-align:left;}
.h3nx .nx-look.on{border-color:var(--accent);box-shadow:inset 0 0 0 1px var(--accent);}
.h3nx .nx-swatch{display:flex;height:22px;border-radius:4px;overflow:hidden;border:1px solid var(--line);}
.h3nx .nx-swatch i{flex:1;}
.h3nx .nx-range{width:100%;accent-color:var(--accent);}

/* workspace */
.h3nx .nx-work{width:420px;flex-shrink:0;display:flex;flex-direction:column;gap:14px;min-height:0;overflow-y:auto;overflow-x:hidden;}
.h3nx .nx-work > .nx-card{flex-shrink:0;}
/* control panel */
.h3nx .nx-ctl{display:flex;flex-direction:column;gap:10px;padding:12px;}
.h3nx .nx-ctl-h{display:flex;align-items:center;gap:8px;}
.h3nx .nx-ctl-h b{font-weight:700;}
.h3nx .nx-ctl-h .nx-tag{margin-left:auto;}
.h3nx .nx-ctl-sep{height:1px;background:var(--line);margin:2px 0;}
.h3nx .nx-ctl .nx-btn{height:calc(var(--fs) * 2.7692);}
.h3nx .nx-ctl-grid{display:grid;grid-template-columns:1fr 1fr;gap:6px;}
.h3nx .nx-ctl-grid .nx-btn{width:100%;}
.h3nx .nx-ctl-grid .nx-btn.stop{grid-column:1/-1;}
.h3nx .nx-panel{display:flex;flex-direction:column;gap:8px;padding:12px;}
.h3nx .nx-panel-h{display:flex;align-items:center;justify-content:space-between;gap:8px;}
.h3nx .nx-panel-h b{font-weight:700;color:var(--accent);}
.h3nx .nx-tabs{display:flex;gap:4px;padding:4px;flex-shrink:0;}
.h3nx .nx-tabs button{flex:1;height:calc(var(--fs) * 2.9231);border:1px solid transparent;border-radius:var(--rs);background:transparent;color:var(--dim);font:inherit;font-weight:700;font-size:.92em;cursor:pointer;display:flex;align-items:center;justify-content:center;gap:8px;}
.h3nx .nx-tabs button:hover{color:var(--text);border-color:var(--edge-soft);}
.h3nx .nx-tabs button.on{background:var(--accent);color:var(--ink);}
.h3nx .nx-tabs .nx-count{font-family:var(--mono);font-size:.8em;padding:0 6px;border-radius:999px;background:color-mix(in srgb,currentColor 18%,transparent);}
.h3nx .nx-tabpane{display:flex;flex-direction:column;gap:14px;}
.h3nx .nx-tabpane[hidden]{display:none;}
.h3nx .nx-pmode{display:contents;}
.h3nx .nx-pmode[hidden]{display:none;}
.h3nx .nx-panel-h span{font-size:.8em;color:var(--dim);}
.h3nx .nx-ph{flex:1;min-height:70px;display:flex;align-items:center;justify-content:center;text-align:center;padding:12px;border:1px dashed var(--line);border-radius:var(--rs);color:var(--dim);font-size:.85em;line-height:1.5;background:var(--panel2);}
.h3nx .nx-viewers{flex:1;min-width:0;display:flex;gap:var(--gap);min-height:0;}
.h3nx .nx-viewer{flex:1;min-width:0;display:flex;flex-direction:column;gap:8px;padding:10px;min-height:0;overflow:hidden;}
.h3nx .nx-stage{flex:1;min-height:0;border-radius:var(--rs);background:var(--stage);display:flex;align-items:center;justify-content:center;color:#8A9099;font-size:.85em;text-align:center;padding:16px;line-height:1.5;}
.h3nx .nx-tag{font-family:var(--mono);font-size:.78em;padding:2px 8px;border:1px solid var(--line);border-radius:999px;color:var(--dim);}

/* takes */
.h3nx .nx-takes{display:flex;flex-wrap:wrap;gap:4px;}
.h3nx .nx-take{min-width:calc(var(--fs) * 2.6154);height:calc(var(--fs) * 2);padding:0 8px;border-radius:999px;border:1px solid var(--line);background:var(--panel2);color:var(--text);font:inherit;font-family:var(--mono);font-size:.8em;cursor:pointer;}
.h3nx .nx-take:hover{border-color:var(--dim);}
.h3nx .nx-take.on{background:var(--ok);border-color:var(--ok);color:#0A0B0D;font-weight:700;}
/* status strip */
.h3nx .nx-strip{display:flex;align-items:center;gap:8px;padding:0 10px;flex-shrink:0;height:var(--bar-h);}
.h3nx .nx-stagebox{display:flex;flex-direction:column;justify-content:center;gap:3px;min-width:calc(var(--fs) * 9.2308);height:calc(var(--bar-h) - var(--fs) * 1.3846);padding:0 10px;border-radius:var(--rs);border:1px solid var(--line);background:var(--panel2);}
.h3nx .nx-stagebox span{min-height:1.3em;}
.h3nx .nx-stagebox span:empty{display:none;}
.h3nx .nx-stagebox b{font-size:.85em;font-weight:600;display:flex;align-items:center;gap:6px;}
.h3nx .nx-stagebox span{font-size:.76em;color:var(--dim);font-family:var(--mono);}
.h3nx .nx-stagebox.live{border-color:var(--accent);}
.h3nx .nx-stagebox.done b::before{content:"";width:7px;height:7px;border-radius:50%;background:var(--ok);}
.h3nx .nx-stagebox.live b::before{content:"";width:7px;height:7px;border-radius:50%;background:var(--accent);animation:nx-pulse 1.2s ease-in-out infinite;}
.h3nx .nx-stagebox.fail{border-color:var(--warn);}
.h3nx .nx-stagebox.fail b::before{content:"";width:7px;height:7px;border-radius:50%;background:var(--warn);}
.h3nx .nx-stagebox.wait{background:transparent;color:var(--dim);}
/* the audio track under the chain: its waveform, with every clip's place */
.h3nx .nx-song{display:flex;flex-direction:column;gap:8px;padding:10px 12px;flex-shrink:0;}
.h3nx .nx-song[hidden]{display:none;}
/* room for the strip or for the players: the bar above it, dragged up or
   down, and its buttons folded away. --tall scales waveform and lyrics. */
.h3nx .nx-song{position:relative;--tall:1;}
.h3nx .nx-song-pull{position:absolute;left:0;right:0;top:calc(var(--gap) * -1);height:var(--gap);cursor:row-resize;touch-action:none;}
.h3nx .nx-song-pull::after{content:"";position:absolute;left:50%;top:50%;width:64px;height:3px;margin:-1.5px 0 0 -32px;border-radius:2px;background:var(--dim);opacity:.45;transition:opacity .15s,width .15s,margin .15s;}
.h3nx .nx-song-pull:hover::after,.h3nx .nx-song-pull.drag::after{opacity:1;background:var(--accent);width:160px;margin-left:-80px;}
.h3nx .nx-song-fold{position:absolute;right:12px;top:calc(var(--gap) * -1);height:var(--gap);padding:0 8px;border:0;background:none;color:var(--dim);font:inherit;font-size:.74em;line-height:var(--gap);cursor:pointer;}
.h3nx .nx-song-fold:hover{color:var(--accent);}
/* folded rows still come out for a warning, a choice to make, or Stop */
.h3nx .nx-song.fold .nx-song-row:not(:has(.nx-now,.nx-warn,[data-spick]>button,.nx-lyr-say.err)){display:none;}
.h3nx .nv-shelf-h{cursor:pointer;}
.h3nx .nv-shelf-h b::before{content:"";display:inline-block;width:5px;height:5px;margin:0 7px 2px 1px;border:solid currentColor;border-width:0 1.5px 1.5px 0;transform:rotate(45deg);}
.h3nx .nx-viewers.shelf-fold .nv-shelf-h b::before{transform:rotate(-45deg);}
.h3nx .nx-viewers.shelf-fold .nv-bar{display:none;}
.h3nx .nx-viewers.shelf-fold .nv-shelf{padding-bottom:8px;}
/* room for a second row of buttons keeps two players level; one needs none */
.h3nx .nx-viewers.one .nv-actions{min-height:0;}
.h3nx .nx-song-wave{position:relative;height:calc(var(--fs) * 5 * var(--tall));border-radius:var(--rs);background:var(--stage);overflow:hidden;cursor:text;touch-action:none;outline:none;}
.h3nx .nx-song-wave:focus-visible{box-shadow:0 0 0 2px var(--accent);}
.h3nx .nx-song-wave.band{cursor:pointer;}
.h3nx .nx-song-wave.grab{cursor:ew-resize;}
.h3nx .nx-song-hover{position:absolute;top:0;bottom:0;width:1px;background:rgba(255,255,255,.45);pointer-events:none;}
.h3nx .nx-song-tip{position:absolute;bottom:4px;padding:3px 7px;border-radius:6px;background:rgba(10,11,13,.88);color:#fff;font-family:var(--mono);font-size:.78em;line-height:1.4;white-space:pre;pointer-events:none;z-index:2;}
.h3nx .nx-song-live{position:absolute;top:0;bottom:0;box-shadow:inset 0 0 0 2px var(--accent);animation:nx-pulse 1.2s ease-in-out infinite;pointer-events:none;}
.h3nx .nx-song-live i{position:absolute;left:0;top:0;bottom:0;background:var(--accent);opacity:.28;}
.h3nx .nx-song-tbox{font-family:var(--mono);font-size:.82em;width:calc(var(--fs) * 7);}
.h3nx .nx-song-vol{display:flex;align-items:center;gap:6px;}
.h3nx .nx-song-vol input{width:calc(var(--fs) * 6);accent-color:var(--accent);}
.h3nx .nx-song-t{cursor:text;}
.h3nx .nx-song-span{font-family:var(--mono);font-size:.82em;color:var(--dim);}
.h3nx .nx-song-span:empty{display:none;}
.h3nx .nx-song-wave canvas{display:block;width:100%;height:100%;}
.h3nx .nx-song-head{position:absolute;top:0;bottom:0;width:2px;margin-left:-1px;background:#fff;box-shadow:0 0 0 1px rgba(0,0,0,.6);pointer-events:none;z-index:1;}
.h3nx .nx-song-row{display:flex;align-items:center;gap:8px;flex-wrap:wrap;min-width:0;}
.h3nx .nx-song-t{font-family:var(--mono);font-size:.82em;color:var(--dim);min-width:calc(var(--fs) * 11);font-variant-numeric:tabular-nums;}
.h3nx .nx-song-read{flex:1 1 calc(var(--fs) * 24);min-width:0;font-size:.86em;line-height:1.45;}
.h3nx .nx-song-read b{color:var(--accent);}
.h3nx .nx-strip-msg{flex:1;min-width:0;font-size:.85em;color:var(--dim);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.h3nx .nx-strip-msg.err{color:var(--warn);white-space:normal;}
/* phase 4: prompt, references, clip controls, viewer */
.h3nx .nx-ta{width:100%;min-height:calc(var(--fs) * 7.3846);resize:vertical;padding:10px 12px;background:var(--panel2);border:1px solid var(--line);border-radius:var(--rs);color:var(--text);font:inherit;line-height:1.5;outline:none;}
/* note boxes use the same handle, smaller */
.h3nx .nx-notewrap{flex:1;min-width:0;}
.h3nx .nx-notewrap textarea{flex:none !important;width:100%;border:0 !important;border-radius:0 !important;background:transparent !important;resize:none !important;display:block;}
.h3nx .nx-tagrip.sm{height:calc(var(--fs) * .8);}
.h3nx .nx-tagrip.sm::before{width:calc(var(--fs) * 3);height:3px;background-size:6px 3px;}
/* a soft fade along the bottom of a column while there is more below */
.h3nx .nx-fadeb{-webkit-mask-image:linear-gradient(to bottom,#000 calc(100% - 40px),transparent);mask-image:linear-gradient(to bottom,#000 calc(100% - 40px),transparent);}
/* prompt boxes: a full-width handle along the bottom to drag them taller */
.h3nx .nx-tawrap{display:flex;flex-direction:column;border:1px solid var(--edge-soft);border-radius:var(--rs);background:var(--panel2);overflow:hidden;}
.h3nx .nx-tawrap:focus-within{border-color:var(--accent);}
.h3nx .nx-tawrap .nx-ta{border:0;border-radius:0;resize:none;background:transparent;display:block;}
.h3nx .nx-tagrip{flex-shrink:0;height:calc(var(--fs) * 1.15);border-top:1px solid var(--edge-soft);cursor:ns-resize;display:flex;align-items:center;justify-content:center;touch-action:none;}
.h3nx .nx-tagrip::before{content:"";width:calc(var(--fs) * 4.5);height:4px;background-image:radial-gradient(circle,var(--dim) 1.4px,transparent 1.8px);background-size:7px 4px;}
.h3nx .nx-tagrip:hover::before,.h3nx .nx-tagrip.drag::before{background-image:radial-gradient(circle,var(--accent) 1.4px,transparent 1.8px);}
/* the whole node in full screen, or filling the window when full screen is refused */
.h3nx:fullscreen,.h3nx.nx-fill{position:fixed !important;inset:0 !important;width:100vw !important;height:100vh !important;transform:none !important;margin:0 !important;border-radius:0 !important;z-index:9000;}
.h3nx:fullscreen::backdrop{background:#000;}
/* which players show: a three-stop slider */
.h3nx .nx-vslide{position:relative;display:grid;grid-template-columns:repeat(3,1fr);padding:3px;background:var(--panel2);border:1px solid var(--edge-soft);border-radius:999px;}
.h3nx .nx-vslide button{position:relative;z-index:1;height:calc(var(--fs) * 2.15);padding:0 calc(var(--fs) * .8);border:0;border-radius:999px;background:transparent;color:var(--dim);font:inherit;font-weight:600;font-size:.85em;cursor:pointer;white-space:nowrap;transition:color .2s;}
.h3nx .nx-vslide button:hover{color:var(--text);}
.h3nx .nx-vslide button.on{color:var(--ink);}
.h3nx .nx-vthumb{position:absolute;z-index:0;top:3px;bottom:3px;left:3px;width:calc((100% - 6px) / 3);border-radius:999px;background:var(--accent);transition:transform .22s ease;}
.h3nx .nx-vslide[data-at="1"] .nx-vthumb{transform:translateX(100%);}
.h3nx .nx-vslide[data-at="2"] .nx-vthumb{transform:translateX(200%);}
.h3nx .nx-viewer[hidden]{display:none;}
/* the run timer, as on the Oasis nodes, and the time left */
@keyframes nx-timer-pulse{0%,100%{text-shadow:0 0 8px var(--accent);}50%{text-shadow:0 0 16px var(--accent);}}
.h3nx .nx-clock{display:flex;flex-direction:column;align-items:center;justify-content:center;min-width:max-content;gap:1px;}
.h3nx .nx-timer{font-family:"Nexus Orbitron","Orbitron",var(--mono);font-size:calc(var(--fs) * 1.7);font-weight:700;letter-spacing:.04em;font-variant-numeric:tabular-nums;color:var(--dim);white-space:nowrap;transition:color .4s ease;line-height:1.1;}
.h3nx .nx-timer.running{color:var(--accent);animation:nx-timer-pulse 2.4s infinite ease-in-out;}
.h3nx .nx-eta{font-size:.8em;color:var(--dim);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%;min-height:1.2em;}
/* your own looks */
.h3nx .nx-look .nx-del{margin-left:auto;opacity:.6;}
.h3nx .nx-look .nx-del:hover{opacity:1;color:var(--warn);}
.h3nx .nx-theme-ed{display:flex;flex-direction:column;gap:8px;padding:10px;border:1px dashed var(--edge);border-radius:var(--rs);}
.h3nx .nx-colors{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;}
.h3nx .nx-colors label{display:flex;flex-direction:column;gap:4px;font-size:.8em;color:var(--dim);}
.h3nx .nx-colors input[type=color]{width:100%;height:calc(var(--fs) * 2.4615);padding:2px;border:1px solid var(--edge-soft);border-radius:var(--rs);background:var(--panel);cursor:pointer;}
/* help */
/* enhancer */
.h3nx .nx-enh-bar{display:flex;align-items:center;gap:6px;flex-wrap:wrap;row-gap:6px;}
.h3nx .nx-enh-bar .nx-sel{min-width:calc(var(--fs) * 9);}
.h3nx .nx-enh-bar > .nx-seg{flex-shrink:0;}
.h3nx .nx-enh-bar .nx-sel{flex:1;min-width:0;}
.h3nx .nx-ver{display:flex;align-items:center;gap:6px;flex-wrap:wrap;min-width:0;max-width:100%;color:var(--dim);white-space:nowrap;}
.h3nx .nx-usebar{display:flex;align-items:center;gap:10px;}
.h3nx .nx-usebar .nx-note{white-space:nowrap;}
.h3nx .nx-usebar .nx-seg{flex:1;}
.h3nx .nx-usebar .nx-seg button{flex:1;}
.h3nx .nx-usebar.locked .nx-seg{opacity:.45;}
.h3nx .nx-usebar.locked button{cursor:default;}
.h3nx .nx-panel.used .nx-panel-h > span{color:var(--accent);font-weight:600;}
.h3nx .nx-panel.used{border-color:var(--accent);box-shadow:0 0 0 1px var(--accent);}
.h3nx .nx-pvsync{display:flex;flex-direction:column;gap:8px;}
.h3nx .nx-ver [data-pvnote]{font-size:.82em;}
.h3nx .nx-pvb{display:flex;gap:5px;flex-shrink:0;}
.h3nx .nx-pvb .nx-btn{height:calc(var(--fs) * 2.4615);min-height:0;padding:0 .7em;}
.h3nx .nx-pvb .nx-btn.icon{padding:0;width:calc(var(--fs) * 2.4615);}
.h3nx .nx-msg{font-size:.82em;line-height:1.45;color:var(--dim);overflow-wrap:anywhere;}
.h3nx .nx-now{display:flex;gap:8px;align-items:center;color:var(--accent);}
.h3nx .nx-now>span{flex:1;min-width:0;}
.h3nx .nx-msg.err{color:var(--bad,#E5484D);}
.h3nx .nx-notes{display:flex;flex-direction:column;gap:6px;}
.h3nx .nx-noterow{display:flex;gap:6px;align-items:flex-start;}
.h3nx .nx-noterow > b{width:calc(var(--fs) * 5.2308);flex-shrink:0;font-size:.8em;font-weight:600;padding-top:7px;font-family:var(--mono);}
.h3nx .nx-noterow textarea{flex:1;min-width:0;min-height:calc(var(--fs) * 2.6154);height:calc(var(--fs) * 2.6154);resize:vertical;padding:6px 8px;background:var(--panel2);border:1px solid var(--line);border-radius:var(--rs);color:var(--text);font:inherit;font-size:.88em;line-height:1.4;outline:none;}
.h3nx .nx-noterow textarea:focus,.h3nx .nx-ta:focus{border-color:var(--accent);}
.h3nx .nx-rmdesc{display:flex;gap:6px;align-items:flex-start;margin:-2px 0 4px;font-size:.8em;color:var(--dim);line-height:1.4;}
.h3nx .nx-rmdesc span{flex:1;min-width:0;}
.h3nx.nx-modal{position:fixed;inset:0;z-index:10001;background:rgba(0,0,0,.6);border-radius:0;padding:0;display:flex;align-items:center;justify-content:center;font-size:var(--fs,13px);}
.h3nx.nx-modal .nx-modal-box{width:min(900px,92vw);height:min(760px,88vh);display:flex;flex-direction:column;gap:10px;padding:14px;}
.h3nx.nx-modal .nx-ta{flex:1;min-height:0;resize:none;font-family:var(--mono);font-size:.86em;}
.h3nx .nx-ta:focus{border-color:var(--accent);}
.h3nx .nx-panel-b{display:flex;flex-direction:column;gap:10px;min-height:0;overflow-y:auto;}
.h3nx .nx-refs{flex:1;min-height:0;}
.h3nx .nx-reflist{display:flex;flex-wrap:wrap;gap:8px;}
.h3nx .nx-ref{position:relative;width:112px;display:flex;flex-direction:column;gap:3px;}
.h3nx .nx-ref .nx-thumb{width:112px;height:80px;cursor:zoom-in;position:relative;padding:0;}
.h3nx .nx-thumb .nx-aud{display:flex;flex-direction:column;align-items:center;gap:4px;padding:4px;}
.h3nx .nx-thumb{width:76px;height:56px;border-radius:var(--rs);border:1px solid var(--line);background:var(--panel2) center/cover no-repeat;display:flex;align-items:center;justify-content:center;color:var(--dim);font-size:.72em;text-align:center;padding:4px;overflow:hidden;word-break:break-all;}
.h3nx .nx-thumb.drop{border-color:var(--accent);box-shadow:0 0 0 2px var(--accent);}
.h3nx .nx-reftag{font-family:var(--mono);font-size:.72em;color:var(--accent);}
.h3nx .nx-ref .nx-x{position:absolute;top:2px;right:2px;width:20px;height:20px;background:rgba(0,0,0,.55);color:#fff;}
.h3nx .nx-ref .nx-sound{position:absolute;bottom:22px;right:2px;height:18px;padding:0 5px;border-radius:4px;border:0;background:rgba(0,0,0,.6);color:#fff;font-size:.68em;cursor:pointer;}
.h3nx .nx-ref .nx-sound.off{opacity:.55;text-decoration:line-through;}
.h3nx .nx-ref .nx-role{position:absolute;bottom:22px;left:2px;height:18px;padding:0 5px;border-radius:4px;border:0;background:rgba(0,0,0,.6);color:#fff;font-size:.68em;cursor:pointer;}
.h3nx .nx-ref .nx-role.set{background:var(--accent);color:#0A0B0D;font-weight:700;}
/* reference and RefMod on/off, and dragging a reference to a new place */
.h3nx .nx-live-sw{margin-left:auto;display:inline-flex;align-items:center;gap:6px;border:0;background:transparent;color:var(--dim);font:inherit;font-size:.8em;cursor:pointer;padding:0;}
.h3nx .nx-live-sw:hover,.h3nx .nx-live-sw.on{color:var(--text);}
.h3nx .nx-live-sw .nx-track{width:26px;height:16px;}
.h3nx .nx-live-sw .nx-knob{top:3px;left:3px;width:10px;height:10px;}
.h3nx .nx-live-sw.on .nx-track{background:var(--accent);}
.h3nx .nx-live-sw.on .nx-knob{left:13px;background:var(--ink);}
.h3nx .nx-ref .nx-mini-sw{position:absolute;top:2px;left:2px;z-index:1;background:rgba(0,0,0,.55);border-radius:var(--rs);}
.h3nx .nx-ref.off .nx-thumb,.h3nx .nx-ref.off .nx-sound{opacity:.35;}
.h3nx .nx-ref.off .nx-reftag{color:var(--dim);}
.h3nx .nx-ref[draggable="true"]{cursor:grab;}
.h3nx .nx-ref.nx-dragging{opacity:.35;}
.h3nx .nx-ref.drop-before{box-shadow:-3px 0 0 0 var(--accent);}
.h3nx .nx-ref.drop-after{box-shadow:3px 0 0 0 var(--accent);}
.h3nx .nx-rm.off .nx-sel,.h3nx .nx-rm.off .nx-in{opacity:.4;}
.h3nx .nx-add{width:112px;height:80px;border-radius:var(--rs);border:1px dashed var(--line);background:transparent;color:var(--dim);cursor:pointer;font-size:.8em;}
.h3nx .nx-add:hover{border-color:var(--accent);color:var(--accent);}
.h3nx .nx-add:disabled{opacity:.35;cursor:default;}
.h3nx .nx-slot{display:flex;gap:10px;align-items:center;}
.h3nx .nx-slot .nx-thumb{width:96px;height:68px;cursor:pointer;}
.h3nx .nx-slot.dim{opacity:.5;}
.h3nx .nx-rm{display:flex;align-items:center;gap:6px;}
.h3nx .nx-rm .nx-sel{flex:1;}
.h3nx .nx-rm .nx-in.num{width:calc(var(--fs) * 4.6154);flex-shrink:0;}
.h3nx .nx-rm .nx-step .nx-in.num{width:auto;flex:1;}
/* a number field with its - and + buttons inset at each end, a small gap
   from the field's edge, the number between them */
.h3nx .nx-step{display:flex;align-items:center;gap:3px;min-width:0;width:100%;height:calc(var(--fs) * 2.4615);padding:3px;background:var(--panel);border:1px solid var(--line);border-radius:var(--rs);box-sizing:border-box;}
.h3nx .nx-step:focus-within{border-color:var(--accent);}
.h3nx .nx-step:has(input:disabled){opacity:.5;}
.h3nx .nx-step .nx-in{flex:1;min-width:0;width:auto;height:100%;padding:0 2px;border:0;background:transparent;border-radius:0;text-align:center;}
.h3nx .nx-step .nx-stepb{flex:0 0 auto;width:calc(var(--fs) * 2);min-width:0;height:100%;padding:0;border-radius:max(2px,calc(var(--rs) - 3px));line-height:0;user-select:none;touch-action:none;}
.h3nx .nx-step .nx-stepb svg{display:block;width:calc(var(--fs) * .7);height:calc(var(--fs) * .7);fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;}
.h3nx .nx-step.sm{display:inline-flex;flex:0 0 auto;width:calc(var(--fs) * 8);}
.h3nx input.nx-in.num{-moz-appearance:textfield;appearance:textfield;}
.h3nx input.nx-in.num::-webkit-outer-spin-button,.h3nx input.nx-in.num::-webkit-inner-spin-button{-webkit-appearance:none;margin:0;}
.h3nx .nx-cliprow .nx-in.num{padding:0 4px;}
.h3nx .nx-cliprow{flex-wrap:wrap;align-items:flex-end;row-gap:10px;}
.h3nx .nx-cliprow .nx-lbl{white-space:nowrap;}
.h3nx .nx-viewer video{width:100%;height:100%;object-fit:contain;background:var(--stage);border-radius:var(--rs);display:block;}
.h3nx .nx-vinfo{font-family:var(--mono);font-size:.76em;color:var(--dim);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
@keyframes nx-pulse{0%,100%{opacity:1}50%{opacity:.35}}
@media (prefers-reduced-motion: reduce){.h3nx *{transition:none !important;animation:none !important;}}
`;

function injectCSS() {
  if (document.getElementById("h3nx-styles")) return;
  const s = document.createElement("style");
  s.id = "h3nx-styles";
  s.textContent = FONTS + CSS + VIEWER_CSS + LYRICS_CSS + VOICE_CSS + HELP_CSS;
  document.head.appendChild(s);
}

// helpers
const esc = (s) => String(s ?? "")
  .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

const ICON = {
  logo: `<svg width="26" height="26" viewBox="0 0 26 26" aria-hidden="true"><rect x="1" y="7" width="11" height="12" rx="2" fill="none" stroke="var(--dim)" stroke-width="1.6"/><rect x="14" y="7" width="11" height="12" rx="2" fill="none" stroke="var(--accent)" stroke-width="1.6"/><path d="M9 13h8" stroke="var(--accent)" stroke-width="1.6"/></svg>`,
  search: `<svg width="15" height="15" viewBox="0 0 16 16" aria-hidden="true"><circle cx="7" cy="7" r="5" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M11 11l3.5 3.5" stroke="currentColor" stroke-width="1.6"/></svg>`,
  chev: `<svg class="nx-chev" width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M4 2l4 4-4 4" fill="none" stroke="var(--dim)" stroke-width="1.6"/></svg>`,
  run: `<svg width="13" height="13" viewBox="0 0 12 12" aria-hidden="true"><path d="M3 1.5v9l7.5-4.5z" fill="currentColor"/></svg>`,
  stop: `<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><rect width="12" height="12" rx="2" fill="currentColor"/></svg>`,
  x: `<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 2.5l7 7M9.5 2.5l-7 7" stroke="currentColor" stroke-width="1.6"/></svg>`,
  up: `<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M2 8l4-4 4 4" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>`,
  down: `<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M2 4l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>`,
  full: `<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M2 6V2h4M10 2h4v4M14 10v4h-4M6 14H2v-4"/></svg>`,
  unfull: `<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M6 2v4H2M14 6h-4V2M10 14v-4h4M2 10h4v4"/></svg>`,
  pen: `<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M2 10l1-3 5.5-5.5 2 2L5 9z" fill="none" stroke="currentColor" stroke-width="1.4"/></svg>`,
};

const sv = (d) => `<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">${d}</svg>`;
const SICON = {
  presets: sv(`<path d="M4 2.5h8v11l-4-2.5-4 2.5z"/>`),
  model: sv(`<rect x="2.5" y="2.5" width="11" height="11" rx="2"/><path d="M5.5 6h5M5.5 8h5M5.5 10h3"/>`),
  speed: sv(`<path d="M9 1.5L3.5 9H8l-1 5.5L12.5 7H8z"/>`),
  plugin: sv(`<path d="M6 2.5v3M10 2.5v3"/><rect x="3.5" y="5.5" width="9" height="4.5" rx="1.5"/><path d="M8 10v3.5"/>`),
  loras: sv(`<path d="M2.5 5l5.5-2.5L13.5 5 8 7.5z"/><path d="M2.5 8l5.5 2.5L13.5 8M2.5 11l5.5 2.5 5.5-2.5"/>`),
  clip: sv(`<rect x="1.5" y="3.5" width="13" height="9" rx="1.5"/><path d="M6.5 6v4l3.5-2z"/>`),
  lrrefine: sv(`<path d="M8 1.5l1.4 3.6 3.6 1.4-3.6 1.4L8 11.5 6.6 7.9 3 6.5l3.6-1.4z"/><path d="M12.5 11l.6 1.4 1.4.6-1.4.6-.6 1.4-.6-1.4-1.4-.6 1.4-.6z"/>`),
  chain: sv(`<rect x="1.5" y="5.5" width="6" height="5" rx="2"/><rect x="8.5" y="5.5" width="6" height="5" rx="2"/><path d="M6 8h4"/>`),
  song: sv(`<path d="M6 12V3.5l7-1.5v8.5"/><circle cx="4.2" cy="12" r="1.8"/><circle cx="11.2" cy="10.5" r="1.8"/>`),
  vtrack: sv(`<rect x="1.5" y="3.5" width="13" height="9" rx="1.5"/><path d="M5.8 3.5v9M10.2 3.5v9"/>`),
  enhancer: sv(`<path d="M2.5 13.5l7-7M8.5 2l.5 1.5L10.5 4 9 4.5 8.5 6 8 4.5 6.5 4 8 3.5zM12.5 6l.4 1.1 1.1.4-1.1.4-.4 1.1-.4-1.1-1.1-.4 1.1-.4z"/>`),
  look: sv(`<circle cx="8" cy="8" r="6"/><path d="M8 2v12" /><path d="M8 2a6 6 0 0 1 0 12z" fill="currentColor"/>`),
  help: sv(`<circle cx="8" cy="8" r="6"/><path d="M6.3 6.2a1.8 1.8 0 1 1 2.5 1.7c-.5.2-.8.6-.8 1.1v.5M8 11.6v.1"/>`),
  upscale: sv(`<path d="M2.5 13.5h5v-5h-5zM9.5 6.5l4-4M10 2.5h3.5V6"/>`),
  uprefine: sv(`<circle cx="7" cy="7" r="4.5"/><path d="M10.5 10.5l3 3M5 7h4M7 5v4"/>`),
  video: sv(`<rect x="1.5" y="4" width="9" height="8" rx="1.5"/><path d="M10.5 7l4-2v6l-4-2z"/>`),
};

const FONT_MIN = 11, FONT_MAX = 28;

// Ctrl+K goes to the search box of the Nexus panel you clicked last, while
// your last click was inside one; anywhere else it stays the browser's.
const SEARCH_OF = new WeakMap();      // panel root -> focus its search box
let ACTIVE_PANEL = null;
if (!window.__h3nxKeys) {
  window.__h3nxKeys = true;
  document.addEventListener("pointerdown", (e) => {
    const r = e.target && e.target.closest ? e.target.closest(".h3nx") : null;
    ACTIVE_PANEL = r && SEARCH_OF.has(r) ? r : null;
  }, true);
  window.addEventListener("keydown", (e) => {
    if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey || (e.key !== "k" && e.key !== "K")) return;
    if (!ACTIVE_PANEL || !ACTIVE_PANEL.isConnected) { ACTIVE_PANEL = null; return; }
    e.preventDefault(); e.stopImmediatePropagation();
    SEARCH_OF.get(ACTIVE_PANEL)();
  }, true);
}

// Placeholder spec until the models route answers. Deliberately thin: the
// real one comes from nexus_registry.py so nothing here can drift from it.
let SPEC = {
  modes: ["t2v", "i2v", "ref"],
  mode_labels: { t2v: "Text", i2v: "First / Last", ref: "Reference" },
  sources: ["diffusion", "gguf"],
  model_patches: [],
};
// the memory class a setting stands for ("auto": the card the server read)
// and that class's refine tile budget
const MEM_BUDGETS = { "8": 50176, "16": 74752, "24": 74752, "32": 74752 };
// A reference picture's role, for Describe and the enhancer: its subject's
// looks only, or the whole scene. Unset, Describe judges from the picture.
const REF_ROLES = {
  auto: { label: "Auto", tip: "Auto: Describe decides from the picture whether it is an appearance reference (subject only) or a scene." },
  appearance: { label: "Subject", tip: "Subject: an appearance reference. Describe covers only the subject, and the enhancer uses only its looks." },
  scene: { label: "Scene", tip: "Scene: Describe covers everything in the picture, and the enhancer uses the whole picture." },
};
// Nexus plugins: other packs' nodes with a NEXUS_PLUGIN description (the
// plugin spec; Roycho's Geiru Motion Context Adapter is the first). Each
// installed one gets its own section; Nexus runs the ones switched on, in
// this list's order, on each clip and hands them to the upscale.
let PLUGINS = [];
const PLUG_ID = "__plug:";
// a locked setting's typed value is kept aside under this prefix, and comes
// back when the setting unlocks
const KEPT = "__kept_";
// a setting is locked (greyed out, showing its default) while another one
// has one of the values its plugin lists
const lockedBy = (p, values, schema, name) => {
  const rule = (p.lock_when || {})[name];
  if (!rule) return false;
  return Object.entries(rule).some(([watch, vals]) => {
    const w = ((schema || {}).params || []).find((x) => x.name === watch);
    const cur = values[watch] ?? w?.default;
    return vals.includes(String(cur));
  });
};
const memClass = (v) => (v && v !== "auto" ? String(v) : String((SPEC.memory || {}).detected || "8"));
const memBudget = (c) => ((SPEC.memory || {}).budgets || MEM_BUDGETS)[c] || MEM_BUDGETS["8"];
let LISTS = { diffusion: [], gguf: [], clip: [], vae: [], loras: [] };
let INSTALLED = {};
let GGUF_READY = false;
let LISTS_LOADED = null;
const LIST_LISTENERS = new Set();
let MODEL_STATUS = null;
const STATUS_LISTENERS = new Set();
function setModelStatus(status) {
  if (!status) return;
  MODEL_STATUS = status;
  STATUS_LISTENERS.forEach((fn) => fn());
}

async function loadLists(force) {
  if (LISTS_LOADED && !force) return LISTS_LOADED;
  LISTS_LOADED = (async () => {
    try {
      const r = await api.fetchApi(`${BASE}/models`, { timeoutMs: null });
      const d = await r.json();
      LISTS = { diffusion: d.diffusion || [], gguf: d.gguf || [], clip: d.clip || [],
                vae: d.vae || [], loras: d.loras || [], refmods: d.refmods || [],
                refmods_ready: !!d.refmods_ready, taeh3: !!d.taeh3, upscale_models: d.upscale_models || [],
                smooth_models: d.smooth_models || [], gpu_codecs: d.gpu_codecs || [],
                vram_room: d.vram_room || null };
      if (d.spec) SPEC = d.spec;
      setModelStatus(d.status);
      INSTALLED = d.installed || {};
      PLUGINS = Array.isArray(d.plugins) ? d.plugins : [];
      GGUF_READY = !!d.gguf_ready;
    } catch (e) {
      console.warn("[Nexus] model lists", e);
    }
    LIST_LISTENERS.forEach((fn) => { try { fn(); } catch { /* */ } });
    return true;
  })();
  return LISTS_LOADED;
}

// Graphics card memory free for 48 fps on this machine (vram.room): measured
// at the last clean-up, so read again after every run.
async function loadRoom() {
  try {
    const r = await api.fetchApi(`${BASE}/vram_room`, { timeoutMs: null, cache: "no-store" });
    const d = await r.json();
    LISTS.vram_room = d.vram_room || null;
  } catch { /* keeps the last one */ }
}

// Look, text size, column widths and the enhancer's LLM setup are shared:
// change them on one Nexus node and every Nexus node follows. They live in
// the ComfyUI user folder (nexus_presets.py), never in a workflow, so a
// workflow from someone else cannot choose a program for Nexus to run.
const LLM_DEFAULTS = { own_server: false, url: "", own_model: "", exe: "", model: "", caption_model: "", mmproj: "",
                       ctx: 8192, gpu_layers: "auto", free_comfy: true, own_unload: true, thinking: false, flags: "",
                       max_tokens: null, api_key_set: false,
                       online: false, service: "openrouter", service_url: "", online_max_tokens: null };
let PREFS = { look: "obsidian", font_px: 13, font_px_full: 11, live_preview: false, llm: { ...LLM_DEFAULTS } };
let PREFS_LOADED = false;
let PREFS_LOADING = null;
let PREFS_DIRTY = {};             // changed before the saved prefs were read
const PREF_LISTENERS = new Set();
const isPlain = (v) => !!v && typeof v === "object" && !Array.isArray(v);
// one level deep, so changing one LLM setting keeps the others
const mergePrefs = (base, patch) => {
  const out = { ...base };
  for (const [k, v] of Object.entries(patch || {})) out[k] = isPlain(out[k]) && isPlain(v) ? { ...out[k], ...v } : v;
  return out;
};
const tellPrefs = () => {
  PREF_LISTENERS.forEach((fn) => { try { fn(); } catch { /* */ } });
  if (PREFS_LOADED || PREFS_DIRTY.look) shareLook(PREFS);     // the Story nodes wear it too
  if (PREFS_LOADED) shareLlm(PREFS.llm);                      // and use the same LLM
};
// the LLM setup changed on a Story node, which saves it itself
onLlm((patch) => {
  const llm = { ...PREFS.llm, ...patch };
  if (JSON.stringify(llm) === JSON.stringify(PREFS.llm)) return;
  PREFS = { ...PREFS, llm };
  tellPrefs();
});
// a look picked on a Story node, which saves it itself
onLook((p) => {
  if (p.look === PREFS.look) return;
  PREFS = mergePrefs(PREFS, { look: p.look });
  tellPrefs();
});
// Nothing is saved until the saved prefs have been read once, so a failed
// read can never write the defaults over your looks, widths and LLM setup.
// A failed read is tried again on the next change or the next node added.
function loadPrefs() {
  if (PREFS_LOADED) return Promise.resolve();
  if (PREFS_LOADING) return PREFS_LOADING;
  PREFS_LOADING = (async () => {
    try {
      const r = await api.fetchApi(`${BASE}/prefs`, { timeoutMs: null });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      PREFS = mergePrefs(mergePrefs(PREFS, await r.json()), PREFS_DIRTY);
      PREFS_LOADED = true;
      if (Object.keys(PREFS_DIRTY).length) { PREFS_DIRTY = {}; savePrefsSoon(); }
    } catch (e) { console.warn("[Nexus] prefs", e); }
    finally { PREFS_LOADING = null; }
    tellPrefs();
  })();
  return PREFS_LOADING;
}
let prefsTimer = null, prefsWrite = Promise.resolve(), prefsError = null;
// One save at a time, in order, so older settings never overwrite newer.
function writePrefs() {
  clearTimeout(prefsTimer);
  prefsTimer = null;
  const body = JSON.stringify(PREFS);
  prefsWrite = prefsWrite.then(async () => {
    try {
      const r = await api.fetchApi(`${BASE}/prefs`, { timeoutMs: null,
        method: "POST", headers: { "Content-Type": "application/json" }, body,
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      prefsError = null;
      // the saved API key belongs to one address: another address has none
      const told = await r.json().catch(() => null), set = told?.llm?.api_key_set;
      if (typeof set === "boolean" && set !== !!PREFS.llm?.api_key_set) {
        PREFS = mergePrefs(PREFS, { llm: { api_key_set: set } });
        tellPrefs();
      }
    } catch (e) {
      prefsError = e;
      console.warn("[Nexus] prefs save", e);
    }
  });
}
function savePrefsSoon() {
  clearTimeout(prefsTimer);
  prefsTimer = setTimeout(writePrefs, 300);
}
async function flushPrefs() {
  await loadPrefs();
  if (!PREFS_LOADED) throw new Error("Could not load the saved settings. Try again.");
  if (prefsError && !prefsTimer) writePrefs();
  let pending;
  do {
    if (prefsTimer) writePrefs();
    pending = prefsWrite;
    await pending;
  } while (prefsTimer || pending !== prefsWrite);
  if (prefsError) throw new Error(`Could not save settings: ${prefsError.message}`);
}
function setPrefs(patch) {
  PREFS = mergePrefs(PREFS, patch);
  if (!PREFS_LOADED) PREFS_DIRTY = mergePrefs(PREFS_DIRTY, patch);
  tellPrefs();
  if (PREFS_LOADED) return savePrefsSoon();
  return loadPrefs();
}

// timeoutMs: null on this pack's requests: ComfyUI's page gives up on any
// request after 60 seconds, and an LLM that thinks, a movie or a big upload
// takes longer. The work went on, but its answer was thrown away.

// Live control lists for patch nodes that name none of their own inputs.
const SCHEMAS = {};
async function loadSchema(node, onDone) {
  if (node in SCHEMAS) return;
  SCHEMAS[node] = null;
  try {
    const r = await api.fetchApi(`${BASE}/patch_schema?node=${encodeURIComponent(node)}`, { timeoutMs: null });
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
    SCHEMAS[node] = d;
  } catch (e) {
    // not "not installed": the read failed. Refresh lists reads it again.
    SCHEMAS[node] = { installed: true, params: [], error: `Could not read its settings (${e.message || e}). Press Refresh lists under Model to try again.` };
  }
  onDone();
}

// io_id routing: one handler per panel, early results parked until then.
// While a panel queues a run, its io_id. Every Nexus node in the graph is
// in that prompt; the others see it is not theirs and step aside (R7).
let QUEUING = null;
// app.queuePrompt serializes the whole graph. Only one panel at a time
// may put an owner on it; execution itself need not wait for other panels.
let submission = Promise.resolve();
const newId = () => globalThis.crypto?.randomUUID?.() ?? `nx-${Date.now()}-${Math.random().toString(36).slice(2)}`;
const HANDLERS = new Map();
const PENDING = new Map();
// A run in flight outlives its panel. Switching workflow tabs throws the
// Nexus node away and builds it again from the saved workflow; the old
// panel leaves its run here under its io_id, and the new one, which loads
// the same io_id, picks it up (adoptRun). Its status messages wait in
// PENDING meanwhile.
const RUNS = new Map();
// each panel's audio strip view (playhead, zoom, stretch, loop) by io_id,
// so a rebuilt panel opens where the last one was
const SONG_VIEWS = new Map();
api.addEventListener(EVENT, ({ detail }) => {
  if (!detail?.io_id) return;
  const h = HANDLERS.get(detail.io_id);
  if (h) h(detail);
  else if (detail.stage !== "preview") {      // the next step brings another
    // parked until the panel is ready; a few panels' worth at most
    const q = (PENDING.get(detail.io_id) || []).concat([detail]).slice(-64);
    PENDING.delete(detail.io_id);
    PENDING.set(detail.io_id, q);
    while (PENDING.size > 32) PENDING.delete(PENDING.keys().next().value);
  }
});

const shortName = (f) => (f || "").split(/[/\\]/).pop().replace(/\.(safetensors|ckpt|pt|gguf|sft)$/i, "") || "";
const fmtStamp = (ts) => { try { return new Date(ts).toLocaleString(); } catch { return ""; } };
const fmtDay = (ts) => { try { return new Date(ts).toLocaleDateString(undefined, { month: "short", day: "numeric" }); } catch { return ""; } };

// node
app.registerExtension({
  name: "H3MotionContext.Nexus",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE_ID) return;

    const _onCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      if (_onCreated) _onCreated.apply(this, arguments);
      injectCSS();
      this.setSize([2200, 1100]);
      this.serialize_widgets = true;
      const node = this;

      // state
      const seedPatches = () => {
        const out = {};
        for (const p of SPEC.model_patches || []) {
          out[p.id] = { enabled: p.default_enabled !== false,
                        ...(p.customizable ? { custom: false } : {}),
                        ...(p.params || {}) };
        }
        return out;
      };
      // the Story settings Nexus doesn't have its own of
      const STORY_KEYS = ["idea", "dialogue", "clips", "ahead", "steers", "steer", "steer_clip", "think", "seed", "word_times"];
      const cleanStory = (x) => Object.fromEntries(STORY_KEYS.map((k) => {
        const v = x && x[k], d = STORY[k];
        if (typeof d === "number") return [k, Number.isFinite(Number(v)) && v !== null && v !== "" && v !== undefined ? Math.max(0, Math.round(Number(v))) : d];
        return [k, typeof v === typeof d && v !== null && !Array.isArray(v) ? v : d];
      }));
      const makeState = () => ({
        mode: "t2v",
        source_type: "diffusion",
        model_file: "", clip_file: "", vae_file: "", vae_audio_file: "",
        loras: [],
        patches: {},
        plugins: {},
        user_prompt: "", user_versions: [], user_index: 0, user_draft: "", user_undo: "", user_undo_at: -1,
        // the list whose prompts go with the clips of a chain: prompt_sync_at
        // (from 0) goes with clip prompt_sync_clip, the next with the next
        prompt_sync: "", prompt_sync_at: 0, prompt_sync_clip: 1, prompt_sync_end: "stop",
        // who writes the prompts: you, a clip at a time, or Story
        prompt_mode: "single", story: cleanStory({}),
        width: 864, height: 480, aspect_lock: "", frames: 124,
        steps: 20, sampler_name: "res_multistep", scheduler: "simple",
        custom_sigmas: false, sigmas: "",
        seed: 0, seed_control: "randomize",
        chain_folder: "h3_context", clip_index: 1, segments: 0,
        context_length: 22, audio_context_length: 18, sound_release: 12,
        geiru_drop: false, dense_after: 12,
        song: "", song_start: 0, song_end: 0, video_track: "", video_start: 0,
        start_image: "", end_image: "",
        ref_images: [], ref_videos: [], ref_audios: [], ref_image_size: "match", ref_image_px: 1024,
        refmods: [],
        start_note: "", end_note: "",
        enhanced: "", enhanced_versions: [], enhanced_index: 0, enhanced_draft: "", enhanced_undo: "", enhanced_undo_at: -1, use_enhanced: false,
        sys_prompts: {},
        llm_auto_describe: true,
        lr_refine: true, lr_start_noise: 63, lr_refine_steps: 4, lr_crf: 16, live_preview: false,
        auto_upscale: "off", upscale_model: "", scale: "2x", custom_scale: 2.0,
        frame_rate: "24", smooth_model: "",
        refine: true, start_noise: 63, upscale_steps: 4, token_budget: memBudget(memClass("auto")),
        memory: "auto", custom_budget: false,
        codec: "H.264", crf: 14, encoder_speed: "slow", keep_frames: true,
        up_output: "", sharpen: false, sharpen_amount: 0.35,
      });
      let st = makeState();
      let open = { presets: false, model: false, loras: false, clip: true, chain: true, look: false, upscale: true };
      // filled in by the enhancer code further down; called from earlier code
      const hooks = { renderEnh: () => {}, voices: () => {}, syncFollow: () => {}, syncReset: () => {}, promptsLeft: () => Infinity, syncText: () => null, bindLLM: () => {}, notesBlock: () => "", bindNotes: () => {}, rmDesc: () => "", enhBody: () => "", timerDone: () => {}, timerElapsed: () => 0, timerSet: () => {} };
      let lastClip = null;          // the newest clip this panel made
      let lastUp = null;            // the newest upscale or movie run
      let jobs = [];                // runs waiting behind the one in flight
      let job = null;               // the run in flight: {kind: clip | upscale | movie, clip}
      let submitted = false, stopRequested = false;
      let chainInfo = null;         // {chain, clips, next} from the server
      const stageState = {};        // stage -> {kind, note}
      const songHooks = {};         // the audio strip's live marker, filled in below
      let ioId = "";
      let presets = [];
      let presetName = "";
      let loraPick = null;          // the LoRA list that's open: { i: row, q: typed, at: highlighted }
      const loraNotes = {};         // LoRA row index -> CivitAI message
      let renaming = null;          // preset id being renamed
      let confirmDel = null;        // preset id waiting for a second click
      let query = "";
      let running = false;
      let errorText = "";

      const ensureIoId = () => {
        if (!ioId) ioId = newId();
        return ioId;
      };

      // static DOM
      const root = document.createElement("div");
      root.className = "h3nx";
      root.tabIndex = 0;

      const head = document.createElement("header");
      head.className = "nx-card nx-head";
      head.innerHTML = `
        <div class="nx-brand">${ICON.logo}
          <div class="nx-brand-t"><span class="nx-name">Nexus</span><span class="nx-sub">H3 Motion Context</span></div>
        </div>
        <div class="nx-seg" role="group" aria-label="Mode" data-modes></div>
        <div class="nx-grow nx-clock" aria-live="off"><span class="nx-timer" data-timer title="How long this run has taken">00:00:000</span><span class="nx-eta" data-eta></span></div>
        <label class="nx-search" title="Find a setting. Ctrl+K jumps here while the panel has focus.">${ICON.search}
          <input data-search aria-label="Search settings" placeholder="Search settings" spellcheck="false" autocomplete="off"/>
          <span class="nx-kbd">Ctrl K</span>
        </label>
        <div class="nx-seg" role="group" aria-label="Look" data-looks></div>
        <div style="display:flex;gap:3px" role="group" aria-label="Text size">
          <button class="nx-btn icon" data-font="-1" aria-label="Smaller text" title="Smaller text (every Nexus node)" style="font-size:.9em">A-</button>
          <button class="nx-btn icon" data-font="1" aria-label="Bigger text" title="Bigger text (every Nexus node)" style="font-size:1.15em">A+</button>
        </div>
        <div class="nx-vr"></div>
        <div class="nx-vslide" role="radiogroup" aria-label="Players" data-vslide>
          <span class="nx-vthumb"></span>
          <button role="radio" data-view="low" title="Low-res player only">Low-res</button>
          <button role="radio" data-view="split" title="Both players, side by side">Split</button>
          <button role="radio" data-view="up" title="Upscaled player only">Upscaled</button>
        </div>
        <button class="nx-btn" data-link aria-pressed="false" title="" style="min-width:calc(var(--fs) * 10.5)">Link players</button>
        <button class="nx-btn icon" data-full aria-pressed="false" title="Full screen (Esc to leave)">${ICON.full}</button>`;

      const body = document.createElement("div");
      body.className = "nx-body";

      const rail = document.createElement("nav");
      rail.className = "nx-card nx-rail";
      rail.setAttribute("aria-label", "Settings");
      const railScroll = document.createElement("div");
      railScroll.className = "nx-rail-scroll";
      rail.appendChild(railScroll);

      const work = document.createElement("section");
      work.className = "nx-work";
      work.setAttribute("aria-label", "Prompt");
      work.innerHTML = `
        <div class="nx-card nx-ctl" data-ctl aria-label="Control panel"></div>
        <div class="nx-card nx-tabs" role="tablist" aria-label="Prompt or references" data-tabs></div>
        <div class="nx-tabpane" data-pane="prompt" role="tabpanel">
        <div class="nx-seg full" data-pmode role="group" aria-label="Who writes the prompts">
          <button data-pm="single" title="You write this clip's prompt, and the enhancer can help.">Single clip</button>
          <button data-pm="story" title="An LLM writes the whole chain from one idea: the plan, the dialogue and every clip's prompt, each picking up where the last clip ended.">Story</button></div>
        <div class="nx-pmode" data-single>
        <div class="nx-usebar"><span class="nx-note">Render with</span><div class="nx-seg" role="group" aria-label="Which prompt gets rendered">
          <button data-usee="0">Yours</button><button data-usee="1">Enhanced</button></div></div>
        <div class="nx-card nx-panel" data-yourscard><div class="nx-panel-h"><b>Your prompt</b><span data-yours-sub></span></div>
          <div class="nx-tawrap"><textarea class="nx-ta" data-prompt placeholder="Describe the clip: what happens, the camera, and the sound." spellcheck="true"></textarea>
          <div class="nx-tagrip" data-tagrip="prompt" role="separator" aria-orientation="horizontal" title="Drag to make the box taller or shorter. Double-click to put it back."></div></div>
          <div class="nx-enh-bar" data-yoursbar></div><div class="nx-pvsync" data-pvsyncbox="yours"></div></div>
        <div class="nx-card nx-panel" data-enh></div>
        </div>
        <div class="nx-pmode" data-story hidden></div>
        </div>
        <div class="nx-tabpane" data-pane="refs" role="tabpanel" hidden>
        <div class="nx-card nx-panel nx-refs"><div class="nx-panel-h"><b data-refs-title>References</b><span data-refs-sub></span></div>
          <div class="nx-panel-b" data-refs></div></div>
        </div>`;
      const ctlBox = work.querySelector("[data-ctl]");
      // Story's own panel, on Nexus's settings (nexus_story.py)
      const storyOn = () => st.prompt_mode === "story";
      const storyState = () => ({ ...st, user_versions: [], enhanced_versions: [], refmod_info: refmodInfo() });
      let cast = [];        // the names in the story's plan
      const story = createStoryPanel({
        embed: true,
        active: () => !removed && storyOn(),
        seen: (v) => { cast = Array.isArray(v.cast) ? v.cast : []; hooks.voices(); },
        id: () => ioId,
        state: () => st.story,
        touch: () => {},
        typed: () => lyrics.draw(),
        song: () => !!st.song,
        locked: () => rendering() ? "Wait for the render to finish."
          : enhBusy ? enhAbout === LYRICS ? "Wait for Time lyrics to finish." : "The LLM is busy with a description or the enhancer." : "",
        problem: () => !llmReady() ? "Pick the LLM under Enhancer first."
          : !canVision() ? "Pick a vision file (mmproj) under Enhancer: every clip after the first is written from how the last one ended." : "",
        ask: async (path, more = {}) => {
          const send = () => storyPost(`/h3_motion_context/story/${path}`, { nexus: storyState(), node: ensureIoId(), ...more });
          const v = await send();
          if (path !== "start_over" || Number(st.clip_index) === 1) return v;
          toFirstClip();             // the new film starts there
          return send();             // the panel's view, for clip 1
        },
        watch: () => JSON.stringify([st.mode, st.chain_folder, st.clip_index, st.frames, st.context_length, st.geiru_drop,
          st.song, st.song_start, st.video_track, st.start_image, st.end_image,
          ...["ref_images", "ref_videos", "ref_audios"].map((k) => (st[k] || []).filter((r) => r && r.enabled !== false).map((r) => [r.name || r, r.use_audio]))]),
      });
      work.querySelector("[data-story]").append(story.root);
      setTimeout(() => stepperize(story.root), 0);     // Nexus's own number boxes
      let storyWait = null;
      // something Story shows of Nexus may have changed
      const storyPoke = () => {
        hooks.syncFollow();
        if (!storyOn()) return;
        clearTimeout(storyWait);
        storyWait = setTimeout(() => { if (!removed && storyOn()) { story.sync(); story.changed(); } }, 250);
      };
      const renderPromptMode = () => {
        const on = storyOn();
        work.querySelectorAll("[data-pm]").forEach((b) => {
          b.classList.toggle("on", (b.dataset.pm === "story") === on);
          b.disabled = running || chain.waiting || !!job;
        });
        work.querySelector("[data-single]").hidden = on;
        work.querySelector("[data-story]").hidden = !on;
        storyPoke();
      };
      work.querySelectorAll("[data-pm]").forEach((b) => b.onclick = (e) => {
        e.stopPropagation();
        st.prompt_mode = b.dataset.pm;
        resetStages(); renderStrip(); renderRail(); renderPromptMode();
        if (storyOn()) story.load();
      });
      const toFirstClip = () => { stopChain(); st.clip_index = 1; hooks.syncReset(); unfit(); chain.msg = ""; renderRail(); renderHead(); renderStrip(); loadTakes(); };
      // the clip the story ends with has been made
      const storyDone = (n) => storyOn() && Number(st.story.clips) > 0 && n >= Number(st.story.clips);
      const promptTa = work.querySelector("[data-prompt]");
      const refsBox = work.querySelector("[data-refs]");
      const enhBox = work.querySelector("[data-enh]");
      // drag the handle under a prompt box to size it; remembered with the node
      const gripTa = (grip, ta, key) => {
        if (!grip || !ta) return;
        dragTaller(grip, ta, root, (h) => { open[key] = h; });
        grip.addEventListener("dblclick", (e) => { e.stopPropagation(); ta.style.height = ""; delete open[key]; });
      };
      gripTa(work.querySelector('[data-tagrip="prompt"]'), promptTa, "ta_prompt");
      promptTa.addEventListener("keydown", (e) => e.stopPropagation());

      const viewers = document.createElement("div");
      viewers.className = "nx-viewers";
      viewers.innerHTML = `
        <div class="nx-card nx-viewer" aria-label="Low-res viewer" data-lowcard>
          <div class="nx-panel-h"><b>Low-res</b><button class="nx-live-sw" data-livetog><span class="nx-track"><span class="nx-knob"></span></span>Live preview</button><span class="nx-tag">staging</span></div>
        </div>
        <div class="nx-card nx-viewer" aria-label="Upscaled viewer" data-upcard>
          <div class="nx-panel-h"><b>Upscaled</b><span class="nx-tag">chain</span></div>
        </div>`;
      // the finishing side: Upscale, Upscale refine and Video
      const rail2 = document.createElement("nav");
      rail2.className = "nx-card nx-rail right";
      rail2.setAttribute("aria-label", "Upscale settings");
      rail2.innerHTML = `<div class="nx-rail-h">Finish<span>upscale, refine, video</span></div>`;
      const railScroll2 = document.createElement("div");
      railScroll2.className = "nx-rail-scroll";
      rail2.appendChild(railScroll2);
      // column edges: left rail | prompt column | players | right rail
      const splits = ["left", "mid", "right"].map((k) => {
        const d = document.createElement("div");
        d.className = "nx-split"; d.dataset.split = k;
        d.setAttribute("role", "separator"); d.setAttribute("aria-orientation", "vertical");
        d.title = "Drag to resize. Double-click to put it back.";
        return d;
      });
      body.append(rail, splits[0], work, splits[1], viewers, splits[2], rail2);
      const WIDTH_LIMITS = { left: [420, 240, 640], mid: [420, 240, 720], right: [360, 240, 560] };
      const colOf = { left: rail, mid: work, right: rail2 };
      // full screen keeps its own column widths, like its own text size
      const widthKey = () => isFull() ? "widths_full" : "widths";
      const widths = () => ({ ...Object.fromEntries(Object.entries(WIDTH_LIMITS).map(([k, v]) => [k, v[0]])), ...(PREFS[widthKey()] || {}) });
      // The players always keep room: when the columns as set would leave
      // them less than MIN_PLAYERS (a small window, big text), the columns
      // give way for now, down to their smallest; the saved widths stay.
      const MIN_PLAYERS = () => Math.max(520, (parseFloat(getComputedStyle(root).getPropertyValue("--fs")) || 13) * 30);
      const GAPS = 3 * 16;
      const roomFor = () => Math.max(0, body.clientWidth - GAPS - MIN_PLAYERS());
      const fitted = () => {
        const w = widths(), room = roomFor();
        const keys = Object.keys(colOf);
        let total = keys.reduce((a, k) => a + w[k], 0);
        if (!room || total <= room) return w;
        const lo = Object.fromEntries(keys.map((k) => [k, WIDTH_LIMITS[k][1]]));
        const spare = keys.reduce((a, k) => a + (w[k] - lo[k]), 0);
        const cut = Math.min(total - room, spare);
        const out = {};
        for (const k of keys) out[k] = Math.round(w[k] - (spare ? cut * (w[k] - lo[k]) / spare : 0));
        return out;
      };
      const paintWidths = () => {
        const w = fitted();
        for (const k of Object.keys(colOf)) colOf[k].style.width = `${w[k]}px`;
      };
      new ResizeObserver(() => paintWidths()).observe(body);
      splits.forEach((sp) => {
        const k = sp.dataset.split;
        sp.addEventListener("pointerdown", (e) => {
          e.preventDefault(); e.stopPropagation();
          sp.setPointerCapture(e.pointerId); sp.classList.add("drag");
          const x0 = e.clientX, w0 = parseInt(colOf[k].style.width, 10) || widths()[k], [, lo, hi0] = WIDTH_LIMITS[k];
          const others = Object.keys(colOf).filter((x) => x !== k).reduce((a, x) => a + (parseInt(colOf[x].style.width, 10) || 0), 0);
          const hi = Math.max(lo, Math.min(hi0, roomFor() - others || hi0));
          // the canvas may be zoomed: screen pixels are not panel pixels
          const scale = root.getBoundingClientRect().width / (root.offsetWidth || 1) || 1;
          let moved = false;
          const move = (ev) => {
            const dx = (ev.clientX - x0) / scale;
            if (Math.abs(dx) >= 1) moved = true;
            const v = Math.round(Math.min(hi, Math.max(lo, k === "right" ? w0 - dx : w0 + dx)));
            colOf[k].style.width = `${v}px`;
          };
          const up = () => {
            sp.removeEventListener("pointermove", move);
            for (const ev of ["pointerup", "pointercancel", "lostpointercapture"]) sp.removeEventListener(ev, up);
            sp.classList.remove("drag");
            // a plain click saves nothing: while columns are narrowed for a
            // small window, it would save the narrowed width as your choice
            if (moved) setPrefs({ [widthKey()]: { ...widths(), [k]: parseInt(colOf[k].style.width, 10) } });
          };
          sp.addEventListener("pointermove", move);
          for (const ev of ["pointerup", "pointercancel", "lostpointercapture"]) sp.addEventListener(ev, up);
        });
        sp.addEventListener("dblclick", (e) => {
          e.stopPropagation(); setPrefs({ [widthKey()]: { ...widths(), [k]: WIDTH_LIMITS[k][0] } });
        });
      });
      // the middle column: Control panel on top, then Prompt or References
      const tabsBox = work.querySelector("[data-tabs]");
      const refCount = () => st.mode === "ref"
        ? ["ref_images", "ref_videos", "ref_audios"].reduce((a, k) => a + (st[k] || []).filter((it) => it && it.enabled !== false).length, 0)
          + (st.video_track ? 1 : 0) + (st.refmods || []).filter((r) => r && r.name && r.enabled !== false).length
        : st.mode === "i2v" ? (st.start_image ? 1 : 0) + (st.end_image ? 1 : 0) : 0;
      const renderTabs = () => {
        const t = open.midtab === "refs" ? "refs" : "prompt";
        const n = refCount();
        const refLabel = st.mode === "i2v" ? "Frames" : "References";
        tabsBox.innerHTML = [["prompt", "Prompt"], ["refs", refLabel]].map(([k, l]) =>
          `<button role="tab" data-tab="${k}" class="${t === k ? "on" : ""}" aria-selected="${t === k}">${l}${k === "refs" && n ? `<span class="nx-count">${n}</span>` : ""}</button>`).join("");
        work.querySelectorAll("[data-pane]").forEach((p) => { p.hidden = p.dataset.pane !== t; });
        tabsBox.querySelectorAll("[data-tab]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation(); open.midtab = b.dataset.tab; renderTabs();
        });
      };
      // the bottom fade: shown while a column has more to scroll
      const fadeCols = () => [railScroll, railScroll2, work];
      const fadeOne = (el) => el.classList.toggle("nx-fadeb", el.scrollTop + el.clientHeight < el.scrollHeight - 2);
      let fadeQ = 0;
      const fadeAll = () => { if (fadeQ) return; fadeQ = requestAnimationFrame(() => { fadeQ = 0; fadeCols().forEach(fadeOne); }); };
      for (const el of fadeCols()) {
        el.addEventListener("scroll", () => fadeOne(el), { passive: true });
        new ResizeObserver(fadeAll).observe(el);
        new MutationObserver(fadeAll).observe(el, { childList: true, subtree: true, attributes: true, attributeFilter: ["class", "style", "hidden", "open"] });
      }
      const linkBtn = head.querySelector("[data-link]");
      // full screen: the same panel, filling the monitor. If the browser
      // refuses, it fills the window instead; Esc or the button leaves.
      const fullBtn = head.querySelector("[data-full]");
      let fillHome = null;
      const isFull = () => document.fullscreenElement === root || root.classList.contains("nx-fill");
      // full screen keeps its own text size, smallest by default
      const fontKey = () => isFull() ? "font_px_full" : "font_px";
      const fontNow = () => Number(PREFS[fontKey()]) || (isFull() ? FONT_MIN : 13);
      const paintFull = () => {
        const on = isFull();
        applyPrefs();
        fullBtn.innerHTML = on ? ICON.unfull : ICON.full;
        fullBtn.setAttribute("aria-pressed", String(on));
        fullBtn.title = on ? "Leave full screen (Esc)" : "Full screen (Esc to leave)";
        fullBtn.classList.toggle("primary", on);
      };
      const fillKey = (e) => { if (e.key === "Escape" && root.classList.contains("nx-fill") && !document.querySelector(".nv-lightbox,.nv-picker-o,.nx-modal")) { e.preventDefault(); e.stopPropagation(); unfill(); } };
      const fill = () => {
        fillHome = document.createComment("nexus");
        root.parentNode.insertBefore(fillHome, root);
        document.body.appendChild(root);
        root.classList.add("nx-fill");
        window.addEventListener("keydown", fillKey, true);
        paintFull();
      };
      const unfill = () => {
        root.classList.remove("nx-fill");
        window.removeEventListener("keydown", fillKey, true);
        if (fillHome && fillHome.parentNode) { fillHome.parentNode.insertBefore(root, fillHome); fillHome.remove(); }
        fillHome = null;
        paintFull();
      };
      fullBtn.addEventListener("click", async (e) => {
        e.stopPropagation();
        if (root.classList.contains("nx-fill")) { unfill(); return; }
        if (document.fullscreenElement === root) { try { await document.exitFullscreen(); } catch { /* */ } return; }
        try { await root.requestFullscreen({ navigationUI: "hide" }); }
        catch { fill(); }
      });
      document.addEventListener("fullscreenchange", paintFull);
      // the binders look in both settings columns and the control panel
      const panes = () => [railScroll, railScroll2, ctlBox];
      const scope = {
        querySelectorAll: (sel) => panes().flatMap((p) => [...p.querySelectorAll(sel)]),
        querySelector: (sel) => { for (const p of panes()) { const x = p.querySelector(sel); if (x) return x; } return null; },
      };

      const strip = document.createElement("div");
      strip.className = "nx-card nx-strip";
      strip.setAttribute("aria-label", "Progress");

      // the audio track under the chain: shown while one is loaded
      const songCard = document.createElement("div");
      songCard.className = "nx-card nx-song";
      songCard.setAttribute("aria-label", "Audio track");
      songCard.hidden = true;
      songCard.innerHTML = `
        <div class="nx-song-pull" data-spull role="separator" aria-orientation="horizontal" title="Drag up for a taller waveform and lyrics, down for taller players. Double-click to put it back."></div>
        <button class="nx-song-fold" data-sfold></button>
        <div class="nx-song-wave" data-swave tabindex="0" aria-label="Audio track. Click to move the playhead, Space to play, arrows to step."><canvas></canvas><div class="nx-song-live" data-slive hidden><i></i></div><div class="nx-song-hover" data-shover hidden></div><div class="nx-song-head" data-shead></div><div class="nx-song-tip" data-stip hidden></div></div>
        <div class="nx-song-row">
          <button class="nx-btn sm" data-splay style="min-width:calc(var(--fs) * 5)" title="Play or pause from the playhead (Space)">Play</button>
          <span class="nx-song-t" data-stime title="Click to type a time for the playhead, like 1:23.40 or 83.4"></span>
          <button class="nx-btn sm" data-sloop aria-pressed="false" title="Repeat: the stretch you Shift-dragged on the waveform, or else the last clip part or join you played, or else Start to End (L)">Loop</button>
          <button class="nx-btn sm" data-sjoin title="Play a second either side of the join nearest the playhead (J)">Play join</button>
          <button class="nx-btn sm" data-sfollow aria-pressed="false" title="Zoom in and let the waveform and the lyrics scroll by as the track plays, with the playhead staying put (F)">Follow</button>
          <button class="nx-btn sm" data-sout title="Zoom out (Ctrl and the wheel do it too)" aria-label="Zoom out">-</button>
          <button class="nx-btn sm" data-sin title="Zoom in (Ctrl and the wheel do it too)" aria-label="Zoom in">+</button>
          <span class="nx-song-span" data-sspan title="How much of the track is on screen"></span>
          <button class="nx-btn sm" data-szoom hidden title="Show the whole track again (or double-click the waveform)">Whole track</button>
          <span class="nx-song-vol"><button class="nx-btn sm" data-smute aria-pressed="false" title="Mute the audio track">Mute</button><input type="range" data-svol min="0" max="1" step="0.01" title="Audio track volume" aria-label="Audio track volume"/></span>
          <button class="nx-btn sm" data-sstart title="Clip 1 starts where the playhead is now">Start here</button>
          <button class="nx-btn sm" data-send title="The track stops where the playhead is now">End here</button>
          <button class="nx-btn sm" data-spart></button>
          <div class="nx-song-read" data-sread></div>
          <div class="nx-song-row" data-spick></div>
        </div>`;

      // Nodes 2.0 (ComfyUI's new node look) breaks parts of the panel, such
      // as scrolling: a warning bar while it is on. Only a warning, runs
      // still queue. Checked every two seconds, so it comes and goes with
      // the switch, no reload needed.
      const vueWarn = document.createElement("div");
      vueWarn.className = "nx-card nx-vuewarn";
      vueWarn.setAttribute("role", "status");
      vueWarn.hidden = true;
      vueWarn.innerHTML = `<span><b>Nodes 2.0 is on.</b> Nexus is built for the classic node look, and parts of it do not work under Nodes 2.0 (scrolling among them). To switch back: click the ComfyUI logo, then switch Nodes 2.0 off.</span>`;
      const vueOn = () => {
        try {
          const v = app.extensionManager?.setting?.get?.("Comfy.VueNodes.Enabled")
            ?? app.ui?.settings?.getSettingValue?.("Comfy.VueNodes.Enabled");
          return v === true;
        } catch { return false; }
      };
      const paintVue = () => { const on = vueOn(); if (vueWarn.hidden === on) vueWarn.hidden = !on; };
      paintVue();
      const vueTick = setInterval(paintVue, 2000);

      root.append(head, vueWarn, body, songCard, strip);

      // Room: how tall the audio strip is, and whether its buttons and the
      // clips under the players are folded. Kept in this browser, full
      // screen apart from the node.
      const ROOM_KEY = "h3nx.room";
      const TALL = [0.6, 6];
      const roomAll = () => { try { return JSON.parse(localStorage.getItem(ROOM_KEY) || "{}") || {}; } catch { return roomKept; } };
      let roomKept = {};              // when the browser keeps nothing
      const roomSide = () => isFull() ? "full" : "node";
      const roomNow = () => ({ tall: 1, buttons: true, shelf: true, ...(roomAll()[roomSide()] || {}) });
      const setRoom = (x) => {
        const all = roomAll(), k = roomSide();
        all[k] = { ...roomNow(), ...x };
        roomKept = all;
        try { localStorage.setItem(ROOM_KEY, JSON.stringify(all)); } catch { /* private mode */ }
        paintRoom();
      };
      const fsPx = () => parseFloat(getComputedStyle(root).getPropertyValue("--fs")) || 13;
      const tallUnit = () => (songCard.querySelector(".nx-lyr-lane")?.clientHeight ? 7 : 5) * fsPx();
      const tallNow = () => Number(songCard.style.getPropertyValue("--tall")) || 1;
      // the columns always keep some height, whatever was saved elsewhere
      const tallMost = () => Math.max(TALL[0], Math.min(TALL[1], tallNow() + (body.clientHeight - fsPx() * 24) / tallUnit()));
      const paintRoom = () => {
        const r = roomNow();
        const want = Math.max(TALL[0], Number(r.tall) || 1);
        if (songCard.hidden || !body.clientHeight) songCard.style.setProperty("--tall", "1");
        else songCard.style.setProperty("--tall", String(Math.round(Math.min(want, tallMost()) * 1000) / 1000));
        songCard.classList.toggle("fold", !r.buttons);
        const f = songCard.querySelector("[data-sfold]");
        f.textContent = r.buttons ? "Hide buttons" : "Show buttons";
        f.title = r.buttons ? "Fold the audio track's buttons away. Space, T, F and the other keys still work with the waveform clicked."
          : "Bring the audio track's buttons back";
        f.setAttribute("aria-expanded", String(!!r.buttons));
        viewers.classList.toggle("shelf-fold", !r.shelf);
        viewers.querySelectorAll(".nv-shelf-h").forEach((h) => {
          h.title = r.shelf ? "Click to fold the clips away and give the player their room" : "Click to show the clips";
          h.setAttribute("aria-expanded", String(!!r.shelf));
        });
      };
      songCard.querySelector("[data-sfold]").onclick = (e) => { e.stopPropagation(); setRoom({ buttons: !roomNow().buttons }); };
      viewers.addEventListener("click", (e) => {
        if (!e.target.closest?.(".nv-shelf-h")) return;
        e.stopPropagation(); setRoom({ shelf: !roomNow().shelf });
      });
      const pull = songCard.querySelector("[data-spull]");
      pull.addEventListener("pointerdown", (e) => {
        if (e.button !== 0) return;
        e.preventDefault(); e.stopPropagation();
        try { pull.setPointerCapture(e.pointerId); } catch { /* the pointer is gone */ }
        pull.classList.add("drag");
        const y0 = e.clientY, was = tallNow(), unit = tallUnit(), most = tallMost();
        const scale = root.getBoundingClientRect().width / (root.offsetWidth || 1) || 1;
        let moved = false;
        const move = (ev) => {
          const dy = (y0 - ev.clientY) / scale;
          if (Math.abs(dy) >= 1) moved = true;
          songCard.style.setProperty("--tall", String(Math.round(Math.min(most, Math.max(TALL[0], was + dy / unit)) * 1000) / 1000));
        };
        const ends = ["pointerup", "pointercancel", "lostpointercapture"];
        const done = () => {
          pull.removeEventListener("pointermove", move);
          for (const ev of ends) pull.removeEventListener(ev, done);
          pull.classList.remove("drag");
          if (moved) setRoom({ tall: tallNow() });
        };
        pull.addEventListener("pointermove", move);
        for (const ev of ends) pull.addEventListener(ev, done);
      });
      pull.addEventListener("dblclick", (e) => { e.stopPropagation(); setRoom({ tall: 1 }); });
      const roomSize = new ResizeObserver(() => paintRoom());
      roomSize.observe(root);

      // Keep the canvas from grabbing clicks, drags and scrolls meant for
      // the panel. Attached once; per-render stacking was an Oasis bug.
      root.addEventListener("mousedown", (e) => e.stopPropagation());
      root.addEventListener("pointerdown", (e) => e.stopPropagation());
      // a right-click inside the panel never opens ComfyUI's canvas menu
      root.addEventListener("contextmenu", (e) => e.stopPropagation());
      root.addEventListener("wheel", (e) => e.stopPropagation());
      root.addEventListener("keydown", (e) => {
        if ((e.ctrlKey || e.metaKey) && (e.key === "k" || e.key === "K")) {
          e.preventDefault(); e.stopPropagation();
          searchIn.focus(); searchIn.select();
        }
      });

      const searchIn = head.querySelector("[data-search]");
      const fitHead = () => {
        head.classList.remove("tight", "tighter", "tightest");
        for (const c of ["tight", "tighter", "tightest"]) {
          if (head.scrollWidth <= head.clientWidth + 1) break;
          head.classList.add(c);
        }
      };
      new ResizeObserver(() => fitHead()).observe(head);
      SEARCH_OF.set(root, () => { searchIn.focus(); searchIn.select(); });
      const searchShut = new Set();  // sections closed by hand during this search
      searchIn.addEventListener("input", () => { query = searchIn.value; searchShut.clear(); renderRail(); });
      searchIn.addEventListener("keydown", (e) => {
        if (e.key === "Escape") { searchIn.value = ""; query = ""; renderRail(); searchIn.blur(); }
        e.stopPropagation();
      });

      // header
      const renderHead = () => {
        head.querySelector("[data-modes]").innerHTML = (SPEC.modes || []).map((m) =>
          `<button data-mode="${m}" class="${st.mode === m ? "on" : ""}" aria-pressed="${st.mode === m}">${esc((SPEC.mode_labels || {})[m] || m)}</button>`).join("");
        head.querySelector("[data-looks]").innerHTML = LOOKS.map((l) =>
          `<button data-look="${l.id}" class="${PREFS.look === l.id ? "on" : ""}" aria-pressed="${PREFS.look === l.id}" title="${l.label} look (every Nexus node)"><span class="nx-dot" style="background:${l.sw[2]}"></span><span class="nx-lt">${l.label}</span></button>`).join("")
          + (PREFS.themes || []).map((t) => {
            const id = `custom:${t.id}`, on = PREFS.look === id;
            return `<button data-look="${esc(id)}" class="${on ? "on" : ""}" aria-pressed="${on}" title="${esc(t.name)}: your own look. Change it under Appearance."><span class="nx-dot" style="background:${esc(t.accent)}"></span><span class="nx-lt">${esc(t.name)}</span></button>`;
          }).join("");
        head.querySelectorAll("[data-mode]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation(); st.mode = b.dataset.mode; renderHead(); renderRefs();
        });
        head.querySelectorAll("[data-look]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation(); setPrefs({ look: b.dataset.look });
        });
        requestAnimationFrame(fitHead);
      };
      head.querySelectorAll("[data-font]").forEach((b) => b.onclick = (e) => {
        e.stopPropagation();
        const next = Math.min(FONT_MAX, Math.max(FONT_MIN, fontNow() + Number(b.dataset.font)));
        setPrefs({ [fontKey()]: next });
      });

      const applyPrefs = () => {
        const look = PREFS.look || "obsidian";
        const custom = look.startsWith("custom:") ? (PREFS.themes || []).find((t) => `custom:${t.id}` === look) : null;
        for (const v of THEME_VARS) root.style.removeProperty(v);
        if (custom) {
          root.dataset.look = "custom";
          for (const [k, v] of Object.entries(themeVars(custom))) root.style.setProperty(k, v);
        } else root.dataset.look = LOOKS.some((l) => l.id === look) ? look : "obsidian";
        root.style.setProperty("--fs", fontNow() + "px");
        paintWidths(); paintRoom();
        renderHead();
        paintLiveSw();
        if (open.look || open.enhancer) renderRail();
        else hooks.renderEnh();
        // the look being made stays on screen while other prefs change
        hooks.lookPreview?.();
      };

      // status strip
      const CLIP_STAGES_ALL = [["story", "Story"], ["load", "Load models"], ["prompt", "Prompt"], ["hold", "Hold"],
                               ["sample", "Sample"], ["refine", "Refine"], ["save", "Save clip"], ["decode", "Decode"]];
      const UP_STAGES = [["load", "Load models"], ["upscale", "Upscale"], ["refine", "Refine"], ["video", "Video"]];
      const stagesNow = () => (job && job.kind !== "clip") || (!job && lastUp && !lastClip) ? UP_STAGES
        : CLIP_STAGES_ALL.filter(([k]) => (k !== "refine" || st.lr_refine !== false) && (k !== "story" || storyOn()));
      const resetStages = () => {
        for (const k of Object.keys(stageState)) delete stageState[k];
        for (const [k] of stagesNow()) stageState[k] = { kind: "wait", note: "" };
      };
      resetStages();
      const renderStrip = () => {
        songHooks.live?.();
        const boxes = stagesNow().map(([k, label]) => {
          const x = stageState[k] || { kind: "wait", note: "" };
          return `<div class="nx-stagebox ${x.kind}"><b>${label}</b><span>${esc(x.note || (x.kind === "wait" ? (running ? "waiting" : "") : ""))}</span></div>`;
        });
        let msg;
        const where = esc(st.chain_folder || "h3_context");
        if (errorText) msg = `<div class="nx-strip-msg err">${esc(errorText)}</div>`;
        else if (running && job?.kind === "upscale") msg = `<div class="nx-strip-msg">Upscaling clip ${esc(job.clip)} of ${where}${jobs.length ? ` · then ${jobs.length} more` : ""}</div>`;
        else if (running && job?.kind === "movie") msg = `<div class="nx-strip-msg">Joining the upscaled movie of ${where}</div>`;
        else if (running) msg = `<div class="nx-strip-msg">Making clip ${esc(st.clip_index)} of ${where}</div>`;
        else if (lastUp && !lastClip) {
          const u = lastUp;
          msg = `<div class="nx-strip-msg">${u.kind === "movie" ? "Upscaled movie" : `Clip ${esc(u.clip)} upscaled`} in ${esc(u.total)}s${u.path ? ` · ${esc(u.path)}` : ""}</div>`;
        } else if (lastClip) {
          const c = lastClip;
          msg = `<div class="nx-strip-msg">Clip ${esc(c.clip)} done in ${esc(c.total)}s · ${esc(c.frames)} frames, ${esc(c.seconds)}s${c.held ? ` · continued from clip ${esc(Number(c.clip) - 1)}` : ""}${Array.isArray(c.protected) && c.protected.length ? ` · ${esc(c.protected.join(", "))} on` : ""}</div>`;
        } else msg = `<div class="nx-strip-msg">${storyOn() ? "Write a story idea" : "Write a prompt"} and press Run in the control panel to make clip ${esc(st.clip_index)}.</div>`;
        strip.innerHTML = boxes.join("") + msg;
      };

      // viewers, takes and linked playheads
      const chainName = () => cleanFolder(st.chain_folder, "h3_context");
      // Everything Nexus writes is under output/Nexus (nexus_registry.py):
      // the chain in Nexus/<chain>, its upscale in Nexus/<chain>/upscale
      // or Nexus/<upscale output folder>
      const ROOT = () => SPEC.root || "Nexus";
      // letters and numbers of any language: clean_folder in nexus_registry.py
      const cleanFolder = (v, dflt = "") => String(v ?? "").normalize("NFC").trim().replace(/\\/g, "/").split("/")
        .filter((x) => x && x !== "." && x !== "..").map((x) => x.replace(/[^\p{L}\p{M}\p{N}_\-]/gu, "_")).join("/") || dflt;
      const chainRel = () => `${ROOT()}/${chainName()}`;
      const upOut = () => cleanFolder(st.up_output);
      const upKey = () => `${chainName()}|${upOut()}`;
      const upRel = () => upOut() ? `${ROOT()}/${upOut()}` : `${chainRel()}/${SPEC.upscale_sub || "upscale"}`;
      const picks = new Map();      // "chain|clip" -> the take the chain uses
      let takes = null;             // {chain, clip, picked, takes} for the Clip being made
      let link = false;
      const takeKey = (chain, clip) => `${chain}|${clip}`;
      const takeState = (e) => {
        const k = takeKey(e.chain, e.clip);
        if (!picks.has(k)) { fetchTakes(e.chain, e.clip); return null; }
        return picks.get(k) === e.take ? "picked" : "other";
      };
      const fetching = new Map();
      const fetchTakes = (chain, clip, force = false) => {
        const k = takeKey(chain, clip), out = upOut();
        if (!force && fetching.has(k)) return fetching.get(k);
        const pending = api.fetchApi(`${BASE}/takes?${new URLSearchParams({ chain, clip: String(clip), out })}`, { timeoutMs: null })
          .then(async (r) => {
            const d = await r.json();
            if (!r.ok || d.error || fetching.get(k) !== pending) return null;
            picks.set(k, d.picked ?? null);
            low.repaint();
            return d;
          }).catch(() => null).finally(() => {
            if (fetching.get(k) === pending) fetching.delete(k);
          });
        fetching.set(k, pending);
        return pending;
      };
      const loadTakes = async (force = false) => {
        const chain = chainName(), clip = Number(st.clip_index), out = upOut();
        const d = await fetchTakes(chain, clip, force);
        if (d && chain === chainName() && clip === Number(st.clip_index) && out === upOut()) {
          takes = d;
          renderControls();
        }
      };
      const VIEWS = ["low", "split", "up"];
      const viewNow = () => VIEWS.includes(open.view) ? open.view : "split";
      const linkable = () => {
        if (viewNow() !== "split") return false;
        const e = low.current(), w = up.showing();
        if (!e || w == null || (e.chain && e.chain !== chainName())) return false;
        if (w === "movie") return e.kind === "chain";
        return e.kind === "take" && Number(e.clip) === Number(w);
      };
      const paintLink = () => {
        const ok = linkable();
        linkBtn.classList.toggle("primary", link);
        linkBtn.setAttribute("aria-pressed", String(link));
        linkBtn.title = link
          ? (ok ? "Players linked: play, pause and seek move both. Click to unlink." : "Linked, but the two players show different things. They follow each other when both show the same clip, or both the movie.")
          : "Link the two players by time, when both show the same clip or both show the movie";
        linkBtn.textContent = link ? (ok ? "Linked" : "Linked (waiting)") : "Link players";
      };
      // linked pixel viewers: the spot pointed at in one player shows in the
      // other too, when Link players is on and both show the same clip
      const vsize = (v) => v.videoWidth ? { w: v.videoWidth, h: v.videoHeight } : null;
      const pixLinked = () => link && linkable();
      linkBtn.onclick = (e) => {
        e.stopPropagation(); link = !link; paintLink();
        if (!link) { low.player.pixMirror(null); up.player.pixMirror(null); return; }
        up.player.applyPrefs(low.player.playPrefs());
        if (linkable()) up.player.mirror({ type: low.player.playing() ? "play" : "pause", t: low.player.time(), paused: !low.player.playing() });
      };
      const low = createLowViewer({
        chain: chainName,
        takeState,
        needsSure: (e) => {
          const later = (chainInfo?.chain === e.chain ? chainInfo.clips : []).filter((c) => c > Number(e.clip));
          return later.length ? `Clip ${later[0]}${later.length > 1 ? " on" : ""} carried on from the take in use now, so ${later.length > 1 ? "their joins" : "its join"} will not match take ${e.take}. Make ${later.length > 1 ? "them" : "it"} again after. Click again to use it.` : "";
        },
        pick: async (e) => {
          const r = await api.fetchApi(`${BASE}/takes/pick`, { timeoutMs: null, method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ chain: e.chain, clip: e.clip, take: e.take, out: upOut() }) });
          const d = await r.json().catch(() => ({}));
          if (!r.ok || d.error) throw new Error(d.error || `HTTP ${r.status}`);
          picks.set(takeKey(e.chain, e.clip), d.picked);
          if (takes && takes.chain === e.chain && takes.clip === Number(e.clip)) takes.picked = d.picked;
          low.repaint(); loadChain(); loadTakes(true); up.refresh();
          if (storyOn()) story.reload();       // it takes on the prompt this take was made from
        },
        deleteTake: async (e) => {
          const r = await api.fetchApi(`${BASE}/takes/delete`, { timeoutMs: null, method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ chain: e.chain, clip: e.clip, take: e.take }) });
          const d = await r.json().catch(() => ({}));
          if (!r.ok || d.error) throw new Error(d.error || `HTTP ${r.status}`);
          loadTakes(true);
          return d;
        },
        onChange: () => {},
        onUser: (ev) => { if (link && linkable()) up.player.mirror(ev); },
        onPix: (pt) => up.player.pixMirror(pixLinked() ? pt : null),
        pixPeer: () => (pixLinked() ? vsize(up.player.video) : null),
        onPlayPrefs: (p) => { if (link) up.player.applyPrefs(p); },
        onShow: () => paintLink(),
        saveVoice: (e, range) => saveVoice(e, range),
      });
      const up = createUpViewer({
        chain: chainRel,
        out: upRel,
        label: chainName,
        mp4Key: () => {
          const k = { codec: st.codec, encoder_speed: st.encoder_speed, audio_kbps: "320", sound: "chain audio",
                      crf: Number(st.crf), gpu_encode: st.codec !== "ProRes" && (LISTS.gpu_codecs || []).includes(st.codec) };
          if (st.frame_rate === "48") { k.frame_rate = "48"; k.smooth_model = st.smooth_model || (LISTS.smooth_models || [])[0] || ""; }
          // recorded as Chain Upscale does: "0.35", nothing when off
          if (st.sharpen === true && Number(st.sharpen_amount) > 0) k.sharpen = Math.min(1, Number(st.sharpen_amount)).toFixed(2);
          return k;
        },
        onRefreshing: () => {
          const b = railScroll2.querySelector("[data-upmain]");
          if (b && !b.classList.contains("stop")) b.disabled = true;
        },
        onStatus: () => paintUpAction(),
        onUser: (ev) => { if (link && linkable()) low.player.mirror(ev); },
        onPix: (pt) => low.player.pixMirror(pixLinked() ? pt : null),
        pixPeer: () => (pixLinked() ? vsize(low.player.video) : null),
        onPlayPrefs: (p) => { if (link) low.player.applyPrefs(p); },
        onShow: () => paintLink(),
        onChange: () => {},
        busy: () => busy(),
      });
      viewers.querySelector("[data-lowcard]").appendChild(low.root);
      // the clip being sampled, in the low-res player's place until it's done
      const live = createLive(low.player);
      const liveSw = viewers.querySelector("[data-livetog]");
      // The switch is kept with your looks on this computer, not with the
      // workflow. The state carries a copy, which the run reads.
      const paintLiveSw = () => {
        st.live_preview = PREFS.live_preview === true;
        if (!st.live_preview) live.hide();
        liveSw.classList.toggle("on", st.live_preview === true);
        liveSw.setAttribute("aria-pressed", String(st.live_preview === true));
        liveSw.title = "Watch the new clip take shape here while it samples: the new part, looping at its real speed. Applies from the next run, and stays as you set it for every workflow. "
          + (LISTS.taeh3 ? "Sharp, with taeh3."
            : "It is rough and blurry. For a sharp one, put taeh3.safetensors (madebyollin's, about 23 MB) in ComfyUI/models/vae_approx.");
      };
      liveSw.onclick = (e) => {
        e.stopPropagation();
        setPrefs({ live_preview: PREFS.live_preview !== true });
      };
      viewers.querySelector("[data-upcard]").appendChild(up.root);
      // Coming back to this browser tab or window: files may have been
      // deleted or made outside the panel (by hand, another tab), so both
      // players check theirs again. Not during a run, which reports its own
      // files; at most once every 2 seconds.
      let lastLook = 0;
      const lookAgain = () => {
        if (document.visibilityState !== "visible" || busy()) return;
        const now = Date.now();
        if (now - lastLook < 2000) return;
        lastLook = now;
        low.prune();
        up.refresh();
      };
      const onVisible = () => { if (document.visibilityState === "visible") lookAgain(); };
      window.addEventListener("focus", lookAgain);
      document.addEventListener("visibilitychange", onVisible);
      // the players slider: low-res only, both, or upscaled only. A hidden
      // player is paused so a linked pair never plays sound twice.
      const vslide = head.querySelector("[data-vslide]");
      const paintView = () => {
        const v = viewNow(), at = VIEWS.indexOf(v);
        vslide.dataset.at = String(at);
        vslide.querySelectorAll("[data-view]").forEach((b) => {
          const on = b.dataset.view === v;
          b.classList.toggle("on", on); b.setAttribute("aria-checked", String(on));
        });
        const lowCard = viewers.querySelector("[data-lowcard]"), upCard = viewers.querySelector("[data-upcard]");
        lowCard.hidden = v === "up"; upCard.hidden = v === "low";
        viewers.classList.toggle("one", v !== "split");
        if (lowCard.hidden) low.player.pause();
        if (upCard.hidden) up.player.pause();
        paintLink();
      };
      vslide.querySelectorAll("[data-view]").forEach((b) => b.onclick = (e) => {
        e.stopPropagation(); open.view = b.dataset.view; paintView();
      });
      // drag along the slider too
      vslide.addEventListener("contextmenu", (e) => { e.preventDefault(); e.stopPropagation(); });
      paintView();

      let chainRead = 0;
      const loadChain = async () => {
        const name = chainName(), seq = ++chainRead;
        let info = null;
        try {
          const r = await api.fetchApi(`${BASE}/chain?name=${encodeURIComponent(name)}`, { timeoutMs: null });
          if (r.ok) info = await r.json();
        } catch { /* never mistake a read failure for an empty chain */ }
        if (seq !== chainRead || name !== chainName()) return false;
        chainInfo = info?.chain === name && Array.isArray(info.clips) ? info : null;
        if (chainInfo) setVoices(chainInfo);
        renderControls();
        return !!chainInfo;
      };

      const onStatus = (d) => {
        if (d.stage === "skipped" || (job && d.request_id !== job.request_id)) return;
        if (d.stage === "started") { startRun(d); return; }
        if (myPrompt && d.prompt_id && myPrompt !== d.prompt_id) return;
        if (d.stage === "preview") { if (running && st.live_preview === true) live.show(d); return; }
        if (d.stage === "decode" && d.state === "live" && live.on()) live.note("Decoding");
        if (d.stage === "clip" && d.state === "done") {
          lastClip = d.result; lastUp = null; running = false; hooks.timerDone();
          for (const k of Object.keys(stageState)) if (stageState[k].kind === "live") stageState[k] = { kind: "done", note: "" };
          setModelStatus(d.status);
          if (d.result) {
            low.addResult(d.result);
            live.hide();
            if (d.result.take != null) picks.set(takeKey(d.result.chain, d.result.clip), d.result.take);
          }
          loadTakes(true); up.refresh();
          chain.gotClip = true;
          renderStrip(); renderHead(); renderRail(); loadChain();
          return;
        }
        if ((d.stage === "upscale" || d.stage === "movie") && d.state === "done") {
          lastUp = d.result; lastClip = null; running = false; hooks.timerDone();
          for (const k of Object.keys(stageState)) if (stageState[k].kind === "live") stageState[k] = { kind: "done", note: "" };
          setModelStatus(d.status);
          chain.gotClip = true;
          up.refresh(d.stage === "movie" ? "movie" : d.result?.clip);
          loadTakes(true);
          renderStrip(); renderHead(); renderRail();
          return;
        }
        if (d.stage && stageState[d.stage]) {
          stageState[d.stage] = { kind: d.state === "done" ? "done" : "live", note: d.note || "" };
          if (d.stage === "sample" && d.total) sampleTotal = d.total;
          renderStrip();
        }
      };
      let sampleTotal = 0;
      // Chain Upscale's own progress, for this node's upscale runs
      const UP_BOX = (text) => /refin|fading the head/i.test(text) ? "refine"
        : /decod|writing|join|assembl|movie|done/i.test(text) ? "video" : "upscale";
      let refining = false;          // the upscale's refine sampler is running
      const onUpscale = ({ detail }) => {
        if (!detail || !job || job.kind === "clip" || !running) return;
        if (String(detail.node ?? "") !== String(node.id)) return;
        const text = String(detail.stage || "");
        const box = UP_BOX(text);
        refining = text === "refining";
        const order = ["upscale", "refine", "video"];
        for (const k of order.slice(0, order.indexOf(box))) {
          if (stageState[k]?.kind !== "live") continue;
          stageState[k] = { kind: "done", note: k === "refine" ? `${st.upscale_steps} steps` : k === "upscale" ? (st.scale === "Custom" ? `${st.custom_scale}x` : st.scale) : "" };
        }
        if (box === "refine" && !refining && stageState.refine?.kind === "live") return;
        stageState[box] = { kind: "live", note: text };
        renderStrip();
      };
      api.addEventListener("h3mc.upscale", onUpscale);

      // rail sections
      const optList = (list, val, placeholder) => {
        const names = list || [];
        const missing = val && !names.includes(val)
          ? `<option value="${esc(val)}" selected>${esc(val)} (not found)</option>` : "";
        return `<option value="">${esc(placeholder)}</option>` + missing +
          names.map((n) => `<option value="${esc(n)}"${n === val ? " selected" : ""}>${esc(n)}</option>`).join("");
      };
      // settings people rarely change sit behind "More settings"; a search shows them too
      const more = (key, inner) => {
        if (!String(inner || "").trim()) return "";
        const on = !!open[`more_${key}`] || !!query.trim();
        return `<button class="nx-more${on ? " on" : ""}" data-more="${key}" aria-expanded="${on}">${on ? "Fewer settings" : "More settings"}${ICON.chev}</button>
          ${on ? `<div class="nx-more-b">${inner}</div>` : ""}`;
      };
      const sw = (attr, on, title, sub, disabled) => `
        <button class="nx-switch${on ? " on" : ""}" ${attr} aria-pressed="${on}"${disabled ? " disabled" : ""}>
          <span class="nx-track"><span class="nx-knob"></span></span>
          <span class="nx-switch-t"><b>${esc(title)}</b>${sub ? `<span>${esc(sub)}</span>` : ""}</span>
        </button>`;

      const patchOn = (p) => {
        const cur = (st.patches || {})[p.id] || {};
        if (p.required || p.customizable) return true;
        return typeof cur.enabled === "boolean" ? cur.enabled : p.default_enabled !== false;
      };
      const ctl = (pid, w, value) => {
        const v = value === undefined || value === null ? w.default : value;
        const key = `data-pp="${esc(pid)}" data-pk="${esc(w.name)}" data-pt="${esc(w.type)}"`;
        // the tip covers the whole setting (name and box), like the rest of Nexus
        const tip = w.tooltip ? ` title="${esc(w.tooltip)}"` : "";
        const label = `<span class="nx-lbl">${esc(w.label)}</span>`;
        if (w.type === "boolean") {
          return sw(`data-pbool="${esc(pid)}" data-pk="${esc(w.name)}"`, !!v, w.label, w.tooltip);
        }
        if (w.type === "combo") {
          const opts = w.options || [];
          const stale = v != null && v !== "" && !opts.some((o) => String(o) === String(v))
            ? `<option value="${esc(v)}" selected>${esc(v)} (not available)</option>` : "";
          return `<div class="nx-field"${tip}>${label}<select class="nx-sel" ${key}>${stale}${opts.map((o) =>
            `<option value="${esc(o)}"${String(o) === String(v) ? " selected" : ""}>${esc(o)}</option>`).join("")}</select></div>`;
        }
        if (w.type === "string") {
          return `<div class="nx-field"${tip}>${label}<input class="nx-in" type="text" ${key} value="${esc(v ?? "")}"/></div>`;
        }
        const step = w.step ?? (w.type === "int" ? 1 : 0.01);
        const mn = w.min == null ? "" : ` min="${w.min}"`;
        const mx = w.max == null ? "" : ` max="${w.max}"`;
        return `<div class="nx-field"${tip}>${label}<input class="nx-in num" type="number" ${key} value="${esc(v ?? 0)}" step="${step}"${mn}${mx}/></div>`;
      };
      const patchBlock = (p) => {
        const cur = (st.patches || {})[p.id] || {};
        const missing = INSTALLED[p.node] === false;
        if (p.customizable) {
          const custom = cur.custom === true;
          let html = sw(`data-pcustom="${p.id}"`, custom, p.label,
            custom ? "Using your values" : "Always on, standard values (switch on to change)");
          if (custom) {
            const meta = p.param_meta || {};
            html += `<div class="nx-row">${Object.keys(p.params || {}).map((k) => ctl(p.id, {
              name: k, label: (meta[k] || {}).label || k.replace(/_/g, " "),
              type: (meta[k] || {}).type || "float", min: (meta[k] || {}).min, max: (meta[k] || {}).max,
              step: (meta[k] || {}).step ?? 0.01, default: p.params[k] }, cur[k])).join("")}</div>`;
          }
          return html;
        }
        const on = patchOn(p);
        let html = sw(`data-ptoggle="${p.id}"`, on, p.label,
          missing ? "Not installed, will be skipped" : p.note);
        if (on && !missing && !p.live_schema && Object.keys(p.param_meta || {}).length) {
          // Settings Nexus describes itself. A setting with "when" only shows
          // for that choice, or any of a list of them (Tau for Sol-Attn).
          const meta = p.param_meta;
          const val = (k) => cur[k] ?? (p.params || {})[k];
          const shown = Object.keys(meta).filter((k) =>
            Object.entries(meta[k].when || {}).every(([wk, wv]) => [].concat(wv).map(String).includes(String(val(wk)))));
          html += `<div class="nx-grid2">${shown.map((k) => ctl(p.id, {
            name: k, label: meta[k].label || k.replace(/_/g, " "), tooltip: meta[k].tooltip || "",
            type: meta[k].type || "float", options: meta[k].options, min: meta[k].min, max: meta[k].max,
            step: meta[k].step, default: (p.params || {})[k] }, cur[k])).join("")}</div>`;
        }
        if (on && !missing && p.live_schema) {
          const sch = SCHEMAS[p.node];
          if (sch === undefined) { loadSchema(p.node, renderRail); html += `<div class="nx-note">Reading its settings...</div>`; }
          else if (sch === null) html += `<div class="nx-note">Reading its settings...</div>`;
          else if (!sch.installed) html += `<div class="nx-warn">Not installed, so this is skipped. Runs are correct, just slower.</div>`;
          else if (sch.error) html += `<div class="nx-warn">${esc(sch.error)}</div>`;
          else {
            // A list setting Nexus limits ("allowed") always gets its
            // dropdown, even if the installed node describes it in a way
            // the schema reader does not follow.
            const shown = new Set((sch.params || []).map((w) => w.name));
            const extra = Object.entries(p.allowed || {}).filter(([k]) => !shown.has(k)).map(([k, opts]) => ({
              name: k, label: k.replace(/_/g, " "), type: "combo", options: opts,
              default: (p.params || {})[k] ?? opts[0] }));
            html += [...extra, ...(sch.params || [])].map((w) => ctl(p.id, w, cur[w.name])).join("");
          }
        }
        return html;
      };

      const modelBody = () => {
        const list = st.source_type === "gguf" ? LISTS.gguf : LISTS.diffusion;
        const ggufWarn = st.source_type === "gguf" && !GGUF_READY
          ? `<div class="nx-warn">GGUF files need the ComfyUI-GGUF pack, which is not installed.</div>` : "";
        const s = MODEL_STATUS;
        return `
          <div class="nx-seg full" role="group" aria-label="Model type">${(SPEC.sources || []).map((x) =>
            `<button data-src="${x}" class="${st.source_type === x ? "on" : ""}">${x === "gguf" ? "GGUF" : "Diffusion"}</button>`).join("")}</div>
          ${ggufWarn}
          <div class="nx-field"><span class="nx-lbl">Diffusion model</span>
            <select class="nx-sel" data-f="model_file">${optList(list, st.model_file, "Pick a model")}</select></div>
          <div class="nx-field"><span class="nx-lbl">Text encoder</span>
            <select class="nx-sel" data-f="clip_file">${optList(LISTS.clip, st.clip_file, "Pick a text encoder")}</select></div>
          <div class="nx-row">
            <div class="nx-field"><span class="nx-lbl">Video VAE</span>
              <select class="nx-sel" data-f="vae_file">${optList(LISTS.vae, st.vae_file, "Pick")}</select></div>
            <div class="nx-field"><span class="nx-lbl">Audio VAE</span>
              <select class="nx-sel" data-f="vae_audio_file">${optList(LISTS.vae, st.vae_audio_file, "Pick")}</select></div>
          </div>
          <div class="nx-sub-head">Loaded now</div>
          <div class="nx-row">
            <span class="nx-note" style="flex:1">${s && s.loaded ? "A model set is in memory." : "Nothing loaded."}</span>
            <button class="nx-btn sm" data-unload ${s && s.loaded && !busy() ? "" : "disabled"} title="${busy() ? "Not while a run is going" : "Drop the loaded models to free memory"}">Free memory</button>
            <button class="nx-btn sm" data-refresh title="Read the model folders again">Refresh lists</button>
          </div>`;
      };

      // Memory class: sets the refine tile budget, and 24 and 32 GB keep
      // model copies in RAM between steps (vram.clear_for)
      const MEM_LABEL = { "8": "8 GB", "16": "16 GB", "24": "24 GB", "32": "32 GB+" };
      const memField = () => {
        const m = SPEC.memory || {}, eff = memClass(st.memory);
        const opts = (m.classes || ["auto", "8", "16", "24", "32"]).map((v) => [v, v === "auto" ? `Auto (${MEM_LABEL[memClass("auto")] || "?"})` : MEM_LABEL[v] || v]);
        return `<div class="nx-field" title="How big a graphics card Nexus plans for. Picking one sets the refine's Tile budget; you can still change that by hand."><span class="nx-lbl">Memory</span>
          <div class="nx-seg full" role="group" aria-label="Memory">${opts.map(([v, l]) =>
            `<button data-memseg data-v="${v}" class="${st.memory === v ? "on" : ""}" aria-pressed="${st.memory === v}">${esc(l)}</button>`).join("")}</div>
          <span class="nx-note">${["24", "32"].includes(eff)
            ? "Models stay in RAM between steps, so each step starts sooner"
            : "Models are cleared from the card and RAM before the decode and 48 fps, so they get the room"} · tile budget ${st.token_budget}</span></div>
          <div class="nx-ctl-sep"></div>`;
      };
      // A plugin's section: its own settings, read from the installed
      // node, so new ones show up without a Nexus update
      const plugState = (node) => ((st.plugins || {})[node]) || {};
      const plugOn = (node) => plugState(node).on === true;
      const plugsOn = () => PLUGINS.filter((p) => plugOn(p.node) && !p.problem);
      // plugins that are on and change the same thing as this one
      const plugClashes = (p) => plugsOn().filter((o) => o.node !== p.node)
        .map((o) => [o, (p.touches || []).filter((t) => (o.touches || []).includes(t))])
        .filter(([, shared]) => shared.length);
      const pluginBody = (p) => {
        const on = plugOn(p.node);
        let html = sw(`data-plugon="${esc(p.node)}"`, on, p.name,
          on ? "Nexus runs it on each clip, and hands it to the upscale" : "Off: clips are made and upscaled without it");
        if (p.problem) return html + `<div class="nx-warn">${esc(p.problem)}</div>`;
        if (!on) return html;
        for (const [o, shared] of plugClashes(p)) {
          html += shared.includes("upscale_head")
            ? `<div class="nx-warn">${esc(o.name)} also guards the upscale, and only one plugin can. Switch one of them off: runs stop until you do.</div>`
            : `<div class="nx-warn">${esc(o.name)} also changes ${esc(shared.join(" and "))}. They run in name order; check the result.</div>`;
        }
        const sch = SCHEMAS[p.node];
        if (sch === undefined) { loadSchema(p.node, renderRail); return html + `<div class="nx-note">Reading its settings...</div>`; }
        if (sch === null) return html + `<div class="nx-note">Reading its settings...</div>`;
        if (!sch.installed) return html + `<div class="nx-warn">It is not installed anymore, so it is skipped.</div>`;
        if (sch.error) return html + `<div class="nx-warn">${esc(sch.error)}</div>`;
        const vals = plugState(p.node).values || {};
        const order = p.order || [];
        const rank = (w) => { const i = order.indexOf(w.name); return i < 0 ? order.length : i; };
        const ps = (sch.params || []).map((w, i) => [w, i])
          .sort((a, b) => rank(a[0]) - rank(b[0]) || a[1] - b[1]).map(([w]) => w);
        const one = (w) => {
          if (lockedBy(p, vals, sch, w.name)) {
            const lockTip = (w.tooltip ? w.tooltip + "\n\n" : "") + "Locked: another setting here picks this value. What you typed comes back when it unlocks.";
            return `<div class="nx-field nx-locked" title="${esc(lockTip)}">`
              + `<span class="nx-lbl">${esc(w.label)}</span>`
              + `<input class="nx-in" type="text" value="${esc(w.default ?? "")}" disabled aria-disabled="true"/></div>`;
          }
          return ctl(PLUG_ID + p.node, w, vals[w.name]);
        };
        // switches get a full row (their notes are long), the rest sit two
        // to a row so dropdown text has room
        const sws = ps.filter((w) => w.type === "boolean");
        const rest = ps.filter((w) => w.type !== "boolean");
        html += sws.map(one).join("");
        if (rest.length) html += `<div class="nx-grid2 nx-two">${rest.map(one).join("")}</div>`;
        return html + `<div class="nx-note">Leave its node out of the workflow: Nexus runs it for you.</div>`;
      };
      const speedBody = () => memField() + (SPEC.model_patches || []).map(patchBlock).join("");
      // LoRAs matching what's typed: every word somewhere in the name or its
      // folder, in any order. The list shows this many at most, so thousands
      // of files stay quick.
      const PICK_MAX = 300;
      const loraHits = () => {
        const words = (loraPick?.q || "").toLowerCase().split(/\s+/).filter(Boolean);
        return LISTS.loras.filter((n) => { const t = n.toLowerCase(); return words.every((w) => t.includes(w)); });
      };
      const loraRows = () => {
        const hits = loraHits(), cur = st.loras?.[loraPick.i]?.name;
        if (!hits.length) return `<div class="nx-note">${LISTS.loras.length ? "No LoRA matches." : "No LoRAs in models/loras."}</div>`;
        return hits.slice(0, PICK_MAX).map((n, k) =>
          `<button type="button" tabindex="-1" data-lhit="${esc(n)}" class="${k === loraPick.at ? "at" : ""}${n === cur ? " on" : ""}">${esc(n)}</button>`).join("")
          + (hits.length > PICK_MAX ? `<div class="nx-note">${hits.length - PICK_MAX} more. Type to narrow it down.</div>` : "");
      };
      const loraBody = () => {
        const rows = (st.loras || []).map((l, i) => {
          const on = l.enabled !== false;
          return `<div class="nx-lora${on ? "" : " off"}" data-lrow="${i}">
            <div class="nx-row">
              <div class="nx-grip" draggable="true" data-lgrip="${i}" title="Drag to reorder">${"<i></i>".repeat(6)}</div>
              <button class="nx-mini-sw${on ? " on" : ""}" data-lon="${i}" aria-pressed="${on}" title="${on ? "On, click to switch off" : "Off, click to switch on"}"><span class="nx-track"><span class="nx-knob"></span></span></button>
              <button type="button" class="nx-sel nx-pickbtn" data-lname="${i}" aria-expanded="${loraPick?.i === i}" title="${esc(l.name || "Pick a LoRA")}"><span>${l.name ? esc(l.name) + (LISTS.loras.length && !LISTS.loras.includes(l.name) ? " (not found)" : "") : "Pick a LoRA"}</span>${ICON.down}</button>
              <input class="nx-in num nx-str" type="number" step="0.05" data-lstr="${i}" value="${esc(l.strength_model ?? 1)}" title="Strength"/>
              <button class="nx-x" data-ldel="${i}" aria-label="Remove LoRA" title="Remove">${ICON.x}</button>
            </div>
            <div class="nx-row">
              <input class="nx-in" type="text" data-ltrig="${i}" value="${esc(l.trigger_words || "")}" placeholder="Trigger words (optional)" title="Added to the front of the prompt while this LoRA is on"/>
              <button class="nx-civit" data-lcivit="${i}"${l.name ? "" : " disabled"} title="Find this file on CivitAI and open its page. Fills empty trigger words from CivitAI.">CivitAI</button>
            </div>
            ${loraPick?.i === i ? `<div class="nx-pick">
              <input class="nx-in" type="text" data-lfind value="${esc(loraPick.q)}" placeholder="Type to search ${LISTS.loras.length} LoRAs" spellcheck="false" autocomplete="off" aria-label="Search LoRAs"/>
              <div class="nx-pick-list" data-lhits>${loraRows()}</div></div>` : ""}
            ${loraNotes[i] ? `<div class="${loraNotes[i].warn ? "nx-warn" : "nx-note"}">${esc(loraNotes[i].text)}</div>` : ""}
          </div>`;
        }).join("");
        return `${rows || `<div class="nx-empty">No LoRAs yet. They apply top to bottom; drag the grip to reorder.</div>`}
          <button class="nx-btn sm" data-ladd>+ Add LoRA</button>`;
      };

      const presetBody = () => {
        const typed = (presetName || "").trim();
        const picked = presets.find((p) => p.name === typed);
        const cards = presets.map((p, i) => {
          const id = esc(p.id);
          if (renaming === p.id) {
            return `<div class="nx-preset"><input class="nx-in" data-rename-in="${id}" value="${esc(p.name)}" maxlength="60"/>
              <button class="nx-btn sm" data-rename-ok="${id}">Save</button>
              <button class="nx-x" data-rename-cancel aria-label="Cancel">${ICON.x}</button></div>`;
          }
          const sure = confirmDel === p.id;
          return `<div class="nx-preset${picked && picked.id === p.id ? " on" : ""}">
            <div class="nx-preset-n" data-ppick="${id}" title="Pick this preset's name, to save your changes over it"><b>${esc(p.name)}</b><span title="${esc(fmtStamp(p.timestamp))}">${esc(fmtDay(p.timestamp))}</span></div>
            <div class="nx-preset-a">
              <button class="nx-btn sm" data-pload="${id}">Load</button>
              <div class="nx-grow"></div>
              <button class="nx-x" data-pup="${id}" aria-label="Move up" title="Move up"${i === 0 ? " disabled" : ""}>${ICON.up}</button>
              <button class="nx-x" data-pdown="${id}" aria-label="Move down" title="Move down"${i === presets.length - 1 ? " disabled" : ""}>${ICON.down}</button>
              <button class="nx-x" data-pren="${id}" aria-label="Rename" title="Rename">${ICON.pen}</button>
              ${sure ? `<button class="nx-btn sm danger" data-pdel="${id}" title="Click again to delete">Delete?</button>`
                     : `<button class="nx-x" data-pdel="${id}" aria-label="Delete" title="Delete">${ICON.x}</button>`}
            </div>
          </div>`;
        }).join("");
        return `<div class="nx-row">
            <input class="nx-in" data-pname placeholder="Save current setup as..." maxlength="60" value="${esc(presetName)}"/>
            <button class="nx-btn sm primary" data-psave>${picked ? "Update" : "Save"}</button>
          </div>
          <div class="nx-note">Saves models, LoRAs and settings. Never your prompt, seed, pictures or chain. Click a preset's name to save over it.</div>
          ${cards || `<div class="nx-empty">No presets yet.</div>`}`;
      };

      let themeEd = null;           // your own look being made or changed
      let confirmTheme = null;      // a look waiting for its second delete click
      const lookBody = () => {
        const mine = PREFS.themes || [];
        const tile = (id, label, sw, extra = "") => `
          <button class="nx-look${PREFS.look === id ? " on" : ""}" data-look2="${esc(id)}" aria-pressed="${PREFS.look === id}">
            <span class="nx-swatch">${sw.map((c) => `<i style="background:${esc(c)}"></i>`).join("")}</span>
            <span style="display:flex;align-items:center;gap:4px;width:100%;min-width:0"><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(label)}</span>${extra}</span>
          </button>`;
        const ed = themeEd ? `
          <div class="nx-theme-ed">
            <div class="nx-field"><span class="nx-lbl">Name</span><input class="nx-in" data-thname value="${esc(themeEd.name)}" maxlength="40" spellcheck="false"/></div>
            <div class="nx-colors">
              <label>Background<input type="color" data-thc="bg" value="${esc(themeEd.bg.toLowerCase())}"/></label>
              <label>Panels<input type="color" data-thc="panel" value="${esc(themeEd.panel.toLowerCase())}"/></label>
              <label>Main color<input type="color" data-thc="accent" value="${esc(themeEd.accent.toLowerCase())}"/></label>
            </div>
            <span class="nx-note">Text, borders and the rest follow from these three. The panel shows the colors while you pick.</span>
            <div class="nx-row"><button class="nx-btn sm primary" data-thsave>Save look</button><button class="nx-btn sm" data-thcancel>Cancel</button></div>
          </div>` : `<button class="nx-btn sm" data-thnew style="align-self:flex-start">+ Your own look</button>`;
        return `
          <div class="nx-looks">${LOOKS.map((l) => tile(l.id, l.label, l.sw)).join("")}${mine.map((t) => tile(`custom:${t.id}`, t.name, [t.bg, t.panel, t.accent],
            `<span class="nx-del" data-thedit="${esc(t.id)}" title="Change its colors">${ICON.pen}</span><span class="nx-del" data-thdel="${esc(t.id)}" title="${confirmTheme === t.id ? "Click again to delete" : "Delete this look"}">${confirmTheme === t.id ? "Sure?" : ICON.x}</span>`)).join("")}</div>
          ${ed}
          <div class="nx-field">
            <span class="nx-lbl">Text size${isFull() ? " in full screen" : ""} <span style="margin-left:auto;font-family:var(--mono)">${fontNow()} px</span></span>
            <input class="nx-range" type="range" min="${FONT_MIN}" max="${FONT_MAX}" step="1" value="${fontNow()}" data-fontrange aria-label="Text size"/>
          </div>
          <div class="nx-note">Looks, text size and column widths apply to every Nexus node. Full screen keeps its own text size (smallest to start) and its own column widths. Drag the edge between two columns to resize; double-click it to put it back.</div>`;
      };
      const bindLooks = () => {
        const $$ = (sel) => scope.querySelectorAll(sel);
        const cur = () => {
          const cs = getComputedStyle(root);
          const v = (k, d) => { const x = cs.getPropertyValue(k).trim(); return /^#[0-9a-f]{6}$/i.test(x) ? x : d; };
          return { bg: v("--bg", "#07080A"), panel: v("--panel", "#14171B"), accent: v("--accent", "#7AA7FF") };
        };
        const preview = () => {
          if (!themeEd) return;
          for (const [k, v] of Object.entries(themeVars(themeEd))) root.style.setProperty(k, v);
          root.dataset.look = "custom";
        };
        hooks.lookPreview = preview;
        scope.querySelector("[data-thnew]")?.addEventListener("click", (e) => {
          e.stopPropagation(); themeEd = { id: null, name: "My look", ...cur() }; renderRail(); preview();
        });
        $$("[data-thedit]").forEach((b) => b.addEventListener("click", (e) => {
          e.stopPropagation();
          const t = (PREFS.themes || []).find((x) => x.id === b.dataset.thedit);
          if (t) { themeEd = { ...t }; renderRail(); preview(); }
        }));
        $$("[data-thdel]").forEach((b) => b.addEventListener("click", (e) => {
          e.stopPropagation();
          const id = b.dataset.thdel;
          if (confirmTheme !== id) {
            confirmTheme = id; renderRail();
            setTimeout(() => { if (confirmTheme === id) { confirmTheme = null; renderRail(); } }, 4000);
            return;
          }
          confirmTheme = null;
          const themes = (PREFS.themes || []).filter((x) => x.id !== id);
          setPrefs({ themes, look: PREFS.look === `custom:${id}` ? "obsidian" : PREFS.look });
          renderRail();
        }));
        $$("[data-thc]").forEach((el) => {
          stop(el);
          el.addEventListener("input", () => { if (themeEd) { themeEd[el.dataset.thc] = el.value.toUpperCase(); preview(); } });
        });
        const nm = scope.querySelector("[data-thname]");
        if (nm) { stop(nm); nm.addEventListener("keydown", (e) => e.stopPropagation()); nm.addEventListener("input", () => { themeEd.name = nm.value; }); }
        scope.querySelector("[data-thcancel]")?.addEventListener("click", (e) => {
          e.stopPropagation(); themeEd = null; applyPrefs(); renderRail();
        });
        scope.querySelector("[data-thsave]")?.addEventListener("click", (e) => {
          e.stopPropagation();
          const t = themeEd; if (!t) return;
          const id = t.id || Math.random().toString(16).slice(2, 12);
          const entry = { id, name: (t.name || "").trim() || "My look", bg: t.bg, panel: t.panel, accent: t.accent };
          const list = [...(PREFS.themes || [])];
          const at = list.findIndex((x) => x.id === id);
          if (at >= 0) list[at] = entry; else list.push(entry);
          themeEd = null;
          setPrefs({ themes: list, look: `custom:${id}` });
          renderRail();
        });
      };

      // clip and chain
      const FPS = () => SPEC.fps || 24;
      const GRID = () => SPEC.frame_grid || { step: 17, offset: 5, min: 5, max: 3592 };
      const snapUp = (f) => {
        const g = GRID(); let n = Math.max(g.min, Math.round(Number(f) || 0));
        const rem = (n - g.offset) % g.step; if (rem) n += g.step - rem;
        return Math.min(n, g.max);
      };
      // the nearest length H3 can make, for a length typed in seconds
      const snapNear = (f) => {
        const g = GRID();
        const n = g.offset + Math.round((Number(f) - g.offset) / g.step) * g.step;
        return Math.min(g.max, Math.max(Math.max(g.min, g.offset), n));
      };
      const snapDim = (v) => { const d = SPEC.dim_step || 32; return Math.max(d * 2, Math.round((Number(v) || 0) / d) * d); };
      const RATIOS = ["16:9", "9:16", "1:1", "4:3", "3:4", "3:2", "2:3"];
      const ratioOf = (r) => { const [a, b] = r.split(":").map(Number); return a / b; };
      // Chain buttons, the same as the H3 Motion Context Chain node:
      // Approve moves on one clip and runs, Run/Re-roll runs the same clip
      // again, Chain keeps approving until its count is reached or Stop,
      // Reset goes back to clip 1, Clear latents deletes the saved clips.
      const chain = { on: false, waiting: false, gotClip: false, left: 0, sure: null, clearing: false, msg: "" };
      const busy = () => running || chain.waiting || chain.clearing;
      const whereNote = (info) => {
        const n = Number(st.clip_index);
        const from = n > 1 ? `continuing from clip ${n - 1}` : "starts the chain";
        const saved = info ? (info.clips.length ? ` · Saved: clips ${info.clips.join(", ")}` : " · No clips saved yet") : "";
        const left = chain.on ? (chain.left ? ` · Chain: ${chain.left} left` : storyOn() && Number(st.story.clips) > 0 ? ` · Chain: to clip ${st.story.clips}` : " · Chaining until Stop") : "";
        return `Clip ${n} ${from}${saved}${left}`;
      };
      // One run at a time: a clip, an upscale of one clip, or the movie.
      // jobs waits behind the one running (Approve with auto upscale is
      // "upscale this clip, then make the next").
      let removed = false;
      // Nexus runs plugins itself: a plugin's node in the workflow would
      // run unwired and stop the run, so it is caught before queueing
      const pluginInGraph = () => {
        const names = new Map(PLUGINS.map((p) => [p.node, p.name]));
        const seen = new Set();
        const walk = (g) => {
          if (!g || seen.has(g)) return "";
          seen.add(g);
          for (const n of (g._nodes || g.nodes || [])) {
            const k = names.has(n?.comfyClass) ? n.comfyClass : names.has(n?.type) ? n.type : "";
            if (k && n.mode !== 2 && n.mode !== 4) return names.get(k);
            const sub = n?.subgraph ? walk(n.subgraph) : "";
            if (sub) return sub;
          }
          return "";
        };
        return walk(app.rootGraph || app.graph);
      };
      // two plugins that are on and both guard the upscale cannot run
      const guardClash = () => {
        const g = plugsOn().filter((p) => (p.touches || []).includes("upscale_head"));
        return g.length > 1 ? `${g[0].name} and ${g[1].name} both guard the upscale, and only one plugin can. Switch one of them off.` : "";
      };
      const queueJob = async (j) => {
        const inactive = node.mode === 2 || node.mode === 4;
        const inGraph = inactive ? "" : pluginInGraph(), clash = inactive ? "" : guardClash();
        const timing = !!enhBusy && enhAbout === LYRICS;
        if (inactive || inGraph || clash || timing) {
          errorText = inactive ? "Enable this Nexus node before starting a run."
            : timing ? TIMING
            : clash || `Remove the ${inGraph} node from the workflow (or bypass it). Nexus runs it itself, with the settings in its own section.`;
          chainFailed(); renderStrip();
          return;
        }
        const request = job = { ...j, request_id: newId() };
        submitted = stopRequested = false;
        myPrompt = null;
        chain.waiting = true; chain.gotClip = false; chain.sure = chain.sureUp = null; chain.msg = "";
        renderRail(); renderHead(); up.repaint();
        const task = submission.then(async () => {
          if (removed || job !== request) return;
          submitted = true;
          QUEUING = { owner: ensureIoId(), request, task };
          const reply = watchQueue(request);
          try {
            const taken = await app.queuePrompt(0, 1);
            if (reply.dropped) throw new Error("This Nexus node can't run: it, or a node wired into it, has an error.");
            // false also comes back for a run ComfyUI accepted, when some
            // other output in the workflow has an error. No id: refused.
            if (taken === false && !reply.id) throw new Error("ComfyUI did not take the run. Its own message says why.");
            if (job === request && reply.id && !myPrompt) myPrompt = reply.id;
            if (job === request && taken?.prompt_id) myPrompt = taken.prompt_id;
            // Some frontends omit afterQueued on DOM widgets.
            if (!removed && !QUEUING.seedHandled) onQueued();
          } finally { reply.restore(); QUEUING = null; }
        }).catch((err) => {
          if (removed || job !== request) return;
          chainFailed(); errorText = "Could not queue: " + (err.message || err); renderStrip();
        });
        submission = task;
        await task;
        if (job === request && !myPrompt && !removed && !stopRequested) {
          const queued = await inQueue(request).catch(() => null);
          if (job === request && queued && !myPrompt) myPrompt = queued.id;
        }
      };
      // the clip number rides along so Every take knows what to upscale
      const queueClip = () => queueJob({ kind: "clip", clip: Number(st.clip_index) });
      const upscaleThenClip = (n) => {
        jobs.push({ kind: "clip", clip: Number(st.clip_index) });
        return queueJob({ kind: "upscale", clip: n });
      };
      // Auto upscale: off, on Approve (Approve and Chain upscale the clip
      // they keep, then make the next), or every take (each clip is
      // upscaled as soon as it is made, Run/Re-roll included)
      const UP_AUTO = [["off", "Off"], ["approve", "On Approve"], ["all", "Every take"]];
      const upDone = (n) => (((up.status() || {}).done) || []).map(Number).includes(Number(n));
      // moving on from clip n: upscale it first on Approve, or on Every
      // take when it was made before Every take was picked
      const moveOn = (n) => st.auto_upscale === "approve" || (st.auto_upscale === "all" && !upDone(n))
        ? upscaleThenClip(n) : queueClip();
      const haveClip = (n) => !!chainInfo && chainInfo.chain === chainName() && chainInfo.clips.includes(Number(n));
      const stopChain = () => { chain.on = false; chain.left = 0; renderRail(); };

      // ---- the audio track ----
      // One file under the whole chain. Clip 1 starts at Start; every later
      // clip starts where nexus_song.py puts it: the clip before it, less
      // the held frames and the Geiru drop. Worked out here only to show and
      // plan it; the server does its own for the run.
      let songInfo = null;          // {name, duration, peaks, play} from the server
      let songFor = null, songErr = "";
      let songStopAt = null;        // playing one clip's part: stop here
      let fitFrom = null;           // the length set before a clip was fitted to the end
      const songAudio = new Audio();
      songAudio.preload = "auto";
      const songOn = () => !!st.song && songInfo?.name === st.song;
      const songStop = () => st.song_end > st.song_start ? Math.min(st.song_end, songInfo.duration) : songInfo.duration;
      const songRows = () => (chainInfo && chainInfo.chain === chainName() && Array.isArray(chainInfo.rows) ? chainInfo.rows : []);
      const dropNow = () => st.geiru_drop ? ((SPEC.hold || {}).geiru_frames || 17) : 0;
      const END_SLACK = 1e-6;
      // frames from clip 1's start to clip n's, or null when a clip before
      // it is missing. hold and drop: the join into clip n
      const songOffset = (n, hold, drop) => {
        const rows = songRows();
        let at = 0;
        for (let k = 2; k <= n; k++) {
          const before = rows.find((r) => r.clip === k - 1), own = rows.find((r) => r.clip === k);
          if (!before || (k < n && !own)) return null;
          at += before.frames - (k === n ? hold + drop : own.hold + own.drop);
        }
        return at;
      };
      // whether clip n, as made, reaches the end of the track
      const songCovered = (n) => {
        const r = songRows().find((x) => x.clip === n);
        const at = r ? songOffset(n, r.hold, r.drop) : null;
        return songOn() && at != null && st.song_start + (at + r.frames) / FPS() >= songStop() - END_SLACK;
      };
      // whether the chain ends with clip n: the track's end, the
      // story's, or no synced prompt left for the next one
      const chainEnds = (n) => songCovered(n) || trackCovered(n) || storyDone(n) || hooks.promptsLeft(n) <= 0;
      // the shortest length that reaches the end from `at` seconds. Not
      // under 73 frames, the shortest of the usual clip lengths, or under
      // what Motion Context can hold: the held sound runs on over the Geiru
      // drop, and has to be less than half of the clip.
      const songFit = (at, hold, drop) => {
        let f = snapUp(Math.max(73, 2 * (hold + drop) + 1));
        while (f < GRID().max && at + f / FPS() < songStop() - END_SLACK) f = snapUp(f + 1);
        return at + f / FPS() >= songStop() - END_SLACK ? f : null;
      };
      // the clip being made, on the track: where it sits, what is left
      // after it, and the ways to end
      const songPlan = () => {
        const n = Number(st.clip_index), frames = Number(st.frames);
        const H = Number(st.context_length), D = dropNow();
        const hold = n > 1 ? H : 0, off = songOffset(n, H, D);
        if (off == null) return { n, missing: true };
        if (n > 1 && songCovered(n - 1)) return { n, covered: true };
        const at = st.song_start + off / FPS(), end = at + frames / FPS(), stop = songStop();
        const p = { n, at, hold, end, stop, frames, last: end >= stop - END_SLACK, over: end - stop };
        p.from = at + hold / FPS();
        p.to = p.last ? Math.min(end, stop) : end - D / FPS();
        if (p.last) {
          const f = songFit(at, hold, D);
          if (f && f < frames) p.shorter = f;
          return p;
        }
        const step = frames - H - D;
        p.left = stop - p.to;
        p.more = step > 0 ? Math.ceil((stop - end) * FPS() / step - 1e-6) : null;
        if (p.more === 1) {
          p.longer = songFit(at, hold, D);
          p.extra = songFit(at + step / FPS(), H, D);
          p.tail = stop - end;
        }
        return p;
      };
      const fitLength = (f) => { if (fitFrom == null) fitFrom = Number(st.frames); st.frames = f; };
      const unfit = () => { if (fitFrom != null) { st.frames = fitFrom; fitFrom = null; } };
      // moving on to a clip that would run past the end: shortened to fit
      const fitNext = () => {
        if (!songOn()) return "";
        const p = songPlan();
        if (!p.shorter) return "";
        fitLength(p.shorter);
        return `Clip ${p.n} is the last one, so its length is now ${p.shorter} frames, up to the end of the audio track.`;
      };
      // the clip the chain sits on ends the track: upscale it if Approve
      // would have, and make nothing more
      const chainFinish = async (n) => {
        stopChain();
        chain.waiting = false;
        const run = st.auto_upscale === "approve" || (st.auto_upscale === "all" && !upDone(n))
          ? queueJob({ kind: "upscale", clip: n }) : null;
        chain.msg = songCovered(n) ? `Clip ${n} reaches the end of the audio track, so the chain is finished.`
          : trackCovered(n) ? `Clip ${n} reaches the end of the video track, so the chain is finished.`
          : storyDone(n) ? `Clip ${n} is the story's last one, so the film is finished. Raise Clips in the story to keep going.`
          : `Clip ${n} used the last saved prompt, so the chain is finished. Save another prompt to keep going.`;
        renderRail(); renderHead();
        await run;
      };
      const loadSong = async () => {
        const name = st.song;
        songFor = name; songErr = ""; songInfo = null;
        songAudio.pause(); songAudio.removeAttribute("src");
        if (!name) { paintSong(); return; }
        paintSong();
        try {
          const r = await api.fetchApi(`${BASE}/song?name=${encodeURIComponent(name)}`, { timeoutMs: null });
          const d = await r.json();
          if (!r.ok || d.error) throw new Error(d.error || `HTTP ${r.status}`);
          if (removed || songFor !== name) return;
          songInfo = { ...d, name };
          if (d.play) songAudio.src = api.apiURL(`/view?${new URLSearchParams(d.play)}`);
          restoreView();
        } catch (err) {
          if (removed || songFor !== name) return;
          songErr = `Could not read the audio track: ${err.message || err}`;
        }
        renderRail();
      };
      const songTime = (t) => {
        const c = Math.round(Math.max(0, t) * 100);
        return `${Math.floor(c / 6000)}:${String(Math.floor(c / 100) % 60).padStart(2, "0")}.${String(c % 100).padStart(2, "0")}`;
      };
      const clipNames = (list) => list.length === 1 ? `Clip ${list[0]}` : `Clips ${list.slice(0, -1).join(", ")} and ${list[list.length - 1]}`;
      // clips that no longer sit where they were made for, or that this run
      // would move
      const songWarn = () => {
        const rows = songRows();
        if (!songOn() || !rows.length) return "";
        const off = rows.filter((r) => r.song !== st.song || r.at == null
          || Math.abs(r.at - st.song_start - songOffset(r.clip, r.hold, r.drop) / FPS()) > 0.002).map((r) => r.clip);
        if (off.length) return `${clipNames(off)} ${off.length === 1 ? "was" : "were"} made without this track or for another part of it. Make ${off.length === 1 ? "it" : "them"} again${off.length > 1 ? ", in order" : ""}.`;
        const n = Number(st.clip_index), mine = rows.find((r) => r.clip === n), later = rows.filter((r) => r.clip > n).map((r) => r.clip);
        if (mine && later.length && mine.frames !== Number(st.frames)) {
          const d = (Number(st.frames) - mine.frames) / FPS();
          return `Clip ${n} was made at ${mine.frames} frames. At ${st.frames} it moves ${clipNames(later).replace("Clip", "clip")} ${Math.abs(d).toFixed(2)}s ${d > 0 ? "later" : "earlier"} on the track, so ${later.length === 1 ? "it needs" : "they need"} making again after it.`;
        }
        return "";
      };
      const songWave = songCard.querySelector("[data-swave]"), songCanvas = songWave.querySelector("canvas");
      const songQ = (sel) => songCard.querySelector(sel);
      // What the strip shows and remembers. view: the stretch on screen in
      // seconds (null: the whole track). songSel: a Shift-dragged stretch.
      // songPart: the last clip part or join played. Both are what Loop
      // repeats.
      let songView = null, songSel = null, songPart = null, songLoopOn = false;
      let songDrag = null, songHover = null, songTyping = false;
      const SONG_BAND = 16;          // px at the top of a clip's block: click picks the clip
      const SONG_MIN_VIEW = 0.5;     // seconds: the closest zoom
      const FOLLOW_VIEW = 12;        // seconds on screen when Follow zooms in
      const FOLLOW_AT = 0.35;        // where on the strip the playhead stays
      let songFollow = false;
      const VOL_KEY = "h3nx.song_volume";
      const songVol = (() => { try { return { volume: 1, muted: false, ...JSON.parse(localStorage.getItem(VOL_KEY) || "{}") }; } catch { return { volume: 1, muted: false }; } })();
      const saveVol = () => { try { localStorage.setItem(VOL_KEY, JSON.stringify(songVol)); } catch { /* private mode */ } };
      const applyVol = () => {
        songAudio.volume = Math.min(1, Math.max(0, Number(songVol.volume) || 0));
        songAudio.muted = !!songVol.muted;
      };
      applyVol();
      const viewOf = () => {
        const dur = songInfo.duration;
        if (!songView) return [0, dur];
        const w = Math.min(dur, Math.max(SONG_MIN_VIEW, songView[1] - songView[0]));
        const a = Math.min(Math.max(0, songView[0]), dur - w);
        return [a, a + w];
      };
      const tAt = (clientX) => {
        const r = songWave.getBoundingClientRect(), [a, b] = viewOf();
        return Math.min(songInfo.duration, Math.max(0, a + (clientX - r.left) / Math.max(1, r.width) * (b - a)));
      };
      const pxOf = (t) => { const [a, b] = viewOf(); return (t - a) / (b - a) * songWave.clientWidth; };
      // The pointer on the strip in its own pixels. On ComfyUI's canvas the
      // node is drawn bigger or smaller by the canvas's zoom, and the
      // pointer comes in screen pixels.
      const songAt = (e) => {
        const r = songWave.getBoundingClientRect(), by = songWave.clientWidth / Math.max(1, r.width);
        return { x: (e.clientX - r.left) * by, y: (e.clientY - r.top) * by, width: songWave.clientWidth };
      };
      const snapFrame = (t) => Math.round(t * FPS()) / FPS();
      // every clip on the track: the ones made, and the one being made.
      // at/end: all it hears; from/to: the part it keeps.
      const songBlocks = () => {
        const out = [], p = songPlan();
        for (const r of songRows()) {
          const off = songOffset(r.clip, r.hold, r.drop);
          if (off == null || r.clip === p.n) continue;
          const at = st.song_start + off / FPS(), drop = r.last ? 0 : r.drop;
          out.push({ n: r.clip, at, end: at + r.frames / FPS(), from: at + r.hold / FPS(),
                     to: at + (r.frames - drop) / FPS(), frames: r.frames, hold: r.hold, made: true });
        }
        if (p.at != null) out.push({ n: p.n, at: p.at, end: p.end, from: p.from, to: p.to,
                                     frames: p.frames, hold: p.hold, made: false });
        return out.sort((x, y) => x.n - y.n);
      };
      const blockAt = (t) => songBlocks().find((b) => t >= b.from && t < b.to) || null;
      const songJoins = () => songBlocks().filter((b) => b.n > 1).map((b) => b.from);
      const nearestJoin = (t) => songJoins().reduce((best, j) => best == null || Math.abs(j - t) < Math.abs(best - t) ? j : best, null);
      const loopRange = () => songSel || songPart || { a: st.song_start, b: songStop() };
      const viewKey = () => ioId || "";
      const saveView = () => {
        if (!viewKey() || !songOn()) return;
        SONG_VIEWS.set(viewKey(), { song: st.song, t: songAudio.currentTime || 0, view: songView,
                                    sel: songSel, part: songPart, loop: songLoopOn, follow: songFollow });
        if (SONG_VIEWS.size > 64) SONG_VIEWS.delete(SONG_VIEWS.keys().next().value);
      };
      const restoreView = () => {
        const v = SONG_VIEWS.get(viewKey());
        if (!v || v.song !== st.song) { songView = songSel = songPart = null; songFollow = false; return; }
        ({ view: songView, sel: songSel, part: songPart, loop: songLoopOn, follow: songFollow } = v);
        const seekTo = () => { songAudio.currentTime = Math.min(v.t, songInfo?.duration || v.t); paintHead(); };
        if (songAudio.readyState >= 1) seekTo(); else songAudio.addEventListener("loadedmetadata", seekTo, { once: true });
      };
      // scrolling: only the picture moves, the rest of the row stays
      const drawSong = (scrolling = false) => {
        const w = songWave.clientWidth, h = songWave.clientHeight;
        if (!w || !h || !songOn()) return;
        const dpr = Math.min(3, window.devicePixelRatio || 1);
        const W = Math.round(w * dpr), H = Math.round(h * dpr);
        if (songCanvas.width !== W || songCanvas.height !== H) { songCanvas.width = W; songCanvas.height = H; }
        const g = songCanvas.getContext("2d"), css = getComputedStyle(root);
        const color = (k) => css.getPropertyValue(k).trim();
        const accent = color("--accent"), ok = color("--ok"), dim = "#8A9099";
        const dur = songInfo.duration, [va, vb] = viewOf(), x = (t) => (t - va) / (vb - va) * W;
        g.clearRect(0, 0, W, H);
        const block = (a, b, fill, alpha) => {
          if (b < va || a > vb) return;
          g.globalAlpha = alpha; g.fillStyle = fill;
          g.fillRect(Math.max(0, x(a)), 0, Math.max(dpr, Math.min(W, x(b)) - Math.max(0, x(a))), H); g.globalAlpha = 1;
        };
        const labels = [];
        for (const b of songBlocks()) {
          if (b.made) block(b.from, b.to, ok, b.n % 2 ? 0.34 : 0.22);
          else { block(b.at, b.end, accent, 0.18); block(b.from, b.to, accent, 0.42); }
          labels.push([b.n, b.from, b.to, b.made ? ok : accent]);
        }
        if (songSel) block(songSel.a, songSel.b, "#ffffff", 0.16);
        const peaks = songInfo.peaks || [], N = peaks.length, stop = songStop(), mid = H / 2;
        // bars sit at fixed times, so they keep their height while scrolling
        const each = (vb - va) / Math.max(1, Math.floor(W / (2 * dpr)));
        for (let i = Math.floor(va / each + 1e-6); i * each < vb; i++) {
          const t0 = Math.max(0, i * each), t1 = (i + 1) * each;
          const a = Math.min(N - 1, Math.floor(t0 / dur * N)), b = Math.max(a + 1, Math.floor(t1 / dur * N));
          let v = 0;
          for (let k = a; k < b; k++) v = Math.max(v, peaks[k] || 0);
          const t = (t0 + t1) / 2, size = Math.max(dpr, v * (H - 4 * dpr));
          g.globalAlpha = t >= st.song_start && t <= stop ? 0.95 : 0.28;
          g.fillStyle = dim;
          g.fillRect(x(t0), mid - size / 2, dpr, size);
        }
        g.globalAlpha = 1;
        g.font = `600 ${Math.round(11 * dpr)}px ui-monospace, Consolas, monospace`;
        g.textBaseline = "top";
        for (const [n, a, b, c] of labels) {
          const text = String(n), tw = g.measureText(text).width + 6 * dpr;
          const l = Math.max(0, x(a)), r = Math.min(W, x(b));
          if (r - l < tw) continue;
          g.fillStyle = c; g.fillRect(l, 0, tw, 15 * dpr);
          g.fillStyle = "#0A0B0D"; g.fillText(text, l + 3 * dpr, 2 * dpr);
        }
        // Start and End, with a handle at the top to drag
        g.fillStyle = "#fff";
        for (const t of [st.song_start, stop]) {
          if (t < va || t > vb) continue;
          const at = Math.min(W - 2 * dpr, Math.max(0, x(t)));
          g.fillRect(at, 0, 2 * dpr, H);
          g.beginPath(); g.moveTo(at - 5 * dpr, H); g.lineTo(at + 7 * dpr, H); g.lineTo(at + dpr, H - 8 * dpr); g.closePath(); g.fill();
        }
        if (scrolling) lyrics.lay(); else lyrics.draw();
      };
      // Follow: the stretch on screen moves so the playhead stays put. Not
      // while something is dragged, which would run away from the pointer.
      const songScroll = () => {
        if (!songFollow || !songView || songDrag || lyrics.dragging()) return false;
        const [a, b] = viewOf(), span = b - a, was = a;
        const from = Math.min(Math.max(0, (songAudio.currentTime || 0) - span * FOLLOW_AT), songInfo.duration - span);
        songView = [from, from + span];
        return Math.abs(from - was) > 1e-4;
      };
      const setFollow = (on) => {
        songFollow = on;
        if (on && (!songView || songView[1] - songView[0] > 30)) songView = [0, Math.min(FOLLOW_VIEW, songInfo.duration)];
        songScroll(); paintSong(); saveView();
      };
      // the buttons zoom around the playhead when it's on screen, else around the middle
      const songZoom = (by) => {
        const dur = songInfo.duration, [a, b] = viewOf(), span = b - a, t0 = songAudio.currentTime || 0;
        const t = t0 >= a && t0 <= b ? t0 : (a + b) / 2;
        const next = Math.min(dur, Math.max(SONG_MIN_VIEW, span * by));
        const from = Math.min(Math.max(0, t - (t - a) * next / span), dur - next);
        songView = next >= dur - 1e-6 ? null : [from, from + next];
        if (!songView) songFollow = false;
        songScroll(); paintSong(); saveView();
      };
      // the clip being rendered: outlined, filled as its steps go by
      const paintLive = () => {
        const box = songQ("[data-slive]");
        const b = running && job?.kind === "clip" && songOn() ? songBlocks().find((x) => x.n === Number(job.clip)) : null;
        box.hidden = !b;
        if (!b) return;
        const [a, z] = viewOf(), pc = (t) => Math.min(100, Math.max(0, (t - a) / (z - a) * 100));
        box.style.left = `${pc(b.from)}%`;
        box.style.width = `${Math.max(0.3, pc(b.to) - pc(b.from))}%`;
        box.firstElementChild.style.width = `${Math.round((songHooks.progress || 0) * 100)}%`;
        box.title = `Clip ${b.n} is being made`;
      };
      songHooks.live = () => { if (songOn() && !songCard.hidden) paintLive(); };
      const paintHead = () => {
        if (!songOn()) return;
        const t = songAudio.currentTime || 0, [a, b] = viewOf(), f = (t - a) / (b - a);
        const head = songQ("[data-shead]");
        head.hidden = f < 0 || f > 1;
        head.style.left = `${Math.min(100, Math.max(0, f * 100))}%`;
        if (!songTyping) songQ("[data-stime]").textContent = `${songTime(t)} / ${songTime(songInfo.duration)}`;
        songQ("[data-splay]").textContent = songAudio.paused ? "Play" : "Pause";
        lyrics.head();
      };
      let songTick = 0;
      const songLoop = () => {
        songTick = 0;
        if (removed || songAudio.paused) { paintHead(); return; }
        const t = songAudio.currentTime;
        if (songLoopOn) {
          const r = loopRange();
          if (t >= r.b || t < r.a - 0.05) songAudio.currentTime = r.a;
        } else if (songStopAt != null && t >= songStopAt) { songAudio.pause(); songStopAt = null; saveView(); }
        if (songScroll()) drawSong(true);
        paintHead();
        songTick = requestAnimationFrame(songLoop);
      };
      // from: where to start (null: the playhead). to: where to stop; a part
      // played this way is also what Loop repeats.
      const songPlay = (from, to = null) => {
        if (!songOn()) return;
        if (to != null) songPart = { a: Math.max(0, from), b: Math.min(songInfo.duration, to) };
        if (from != null) songAudio.currentTime = Math.min(Math.max(0, from), songInfo.duration);
        else if (songLoopOn) {
          const r = loopRange(), t = songAudio.currentTime;
          if (t < r.a || t >= r.b) songAudio.currentTime = r.a;
        }
        songStopAt = to;
        applyVol();
        low.player.pause(); up.player.pause();
        songAudio.play()?.catch?.(() => {});
        if (!songTick) songTick = requestAnimationFrame(songLoop);
        drawSong();
      };
      // moves the playhead; playing carries on from there
      const songSeek = (t) => {
        if (!songOn()) return;
        songAudio.currentTime = Math.min(songInfo.duration, Math.max(0, t));
        songStopAt = null;
        // a jump out of the stretch on screen takes it along
        const [a, b] = viewOf();
        if (songFollow && (t < a || t > b) && songScroll()) drawSong();
        paintHead(); saveView();
      };
      const playJoin = () => {
        const j = nearestJoin(songAudio.currentTime || 0);
        if (j != null) songPlay(Math.max(0, j - 1), j + 1);
      };
      const setLoop = (on) => { songLoopOn = on; paintSong(); saveView(); };
      for (const ev of ["play", "pause", "seeked", "loadedmetadata"]) songAudio.addEventListener(ev, paintHead);
      songAudio.addEventListener("ended", () => {
        if (songLoopOn && !removed) { songAudio.currentTime = loopRange().a; songAudio.play()?.catch?.(() => {}); }
        else paintHead();
      });
      const setMarker = (k, v) => {
        if (busy() || !songOn()) return;
        const dur = songInfo.duration;
        v = Math.min(dur, Math.max(0, Number(v) || 0));
        if (k === "song_start") {
          st.song_start = Math.min(v, Math.max(0, dur - 1));
          if (st.song_end && st.song_end <= st.song_start) st.song_end = 0;
        } else st.song_end = v >= dur - 0.001 || v <= st.song_start ? 0 : v;
      };
      const paintSong = () => {
        if (removed) return;
        if ((songFor ?? "") !== (st.song || "")) { loadSong(); return; }
        const on = songOn();
        if (songCard.hidden === on) { songCard.hidden = !on; paintRoom(); }
        if (!on) return;
        if (storyOn()) lyrics.asked();
        const p = songPlan(), warn = songWarn(), off = busy() ? " disabled" : "";
        let text, pick = "";
        const b = (attr, label, title, sel) => `<button class="nx-btn sm${sel ? " primary" : ""}" ${attr} title="${esc(title)}"${off}>${esc(label)}</button>`;
        const long = (f) => f > (SPEC.trained_frames || [124, 362])[1] ? " Longer than H3 was trained on, so quality may drop." : "";
        if (p.missing) text = `Clip ${p.n}'s place on the track depends on the clips before it. Make those first.`;
        else if (p.covered) text = `<b>The track is covered.</b> Clip ${p.n - 1} reaches its end, so there is nothing left for clip ${p.n}.`;
        else if (p.last) {
          text = `<b>Clip ${p.n}</b> ${songTime(p.from)} to ${songTime(p.to)} · <b>the last clip</b>${p.over > 0.005 ? ` · runs ${p.over.toFixed(2)}s past the end, in silence` : ""}`;
          if (p.shorter) pick += b(`data-sfit="${p.shorter}"`, `Fit the end: ${p.shorter} frames`, "The shortest length that still reaches the end of the track");
          if (fitFrom != null && fitFrom !== p.frames) pick += b("data-sunfit", `Back to ${fitFrom} frames`, "Put the length back as it was");
        } else {
          text = `<b>Clip ${p.n}</b> ${songTime(p.from)} to ${songTime(p.to)}`;
          if (p.more !== 1) text += ` · ${songTime(p.left)} left after it${p.more ? ` · ${p.more} more clips at this length` : ""}`;
          else {
            text += ` · the track ends ${p.tail.toFixed(2)}s past this clip. Make it longer, or add one more.`;
            if (p.longer) pick += b(`data-sfit="${p.longer}"`, `Clip ${p.n} longer: ${p.longer} frames`, `Clip ${p.n} becomes the last one.${long(p.longer)}`);
            if (p.extra) pick += b("data-skeep", `Add clip ${p.n + 1}: ${p.extra} frames`, `Keep clip ${p.n} at ${p.frames} frames. Approve and Chain then set clip ${p.n + 1} to ${p.extra} frames by themselves.`, true);
          }
        }
        songQ("[data-sread]").innerHTML = text + (warn ? `<div class="nx-warn">${esc(warn)}</div>` : "");
        songQ("[data-spick]").innerHTML = pick;
        const part = songQ("[data-spart]");
        part.textContent = `Play clip ${p.n}'s part`;
        part.disabled = p.at == null;
        part.title = "Hear exactly what this clip gets, held frames included. Double-click any clip's number on the waveform to hear its part.";
        const loop = songQ("[data-sloop]");
        loop.setAttribute("aria-pressed", String(songLoopOn));
        loop.classList.toggle("primary", songLoopOn);
        songQ("[data-sjoin]").disabled = !songJoins().length;
        songQ("[data-szoom]").hidden = !songView;
        const follow = songQ("[data-sfollow]"), [va, vb] = viewOf();
        follow.setAttribute("aria-pressed", String(songFollow));
        follow.classList.toggle("primary", songFollow);
        songQ("[data-sout]").disabled = !songView;
        songQ("[data-sin]").disabled = vb - va <= SONG_MIN_VIEW + 1e-6;
        songQ("[data-sspan]").textContent = songView ? `${(vb - va).toFixed(vb - va < 10 ? 1 : 0)} s` : "";
        const mute = songQ("[data-smute]");
        mute.textContent = songVol.muted ? "Unmute" : "Mute";
        mute.setAttribute("aria-pressed", String(!!songVol.muted));
        songQ("[data-svol]").value = String(songVol.volume);
        paintLive();
        songQ("[data-sstart]").disabled = songQ("[data-send]").disabled = busy();
        songCard.querySelectorAll("[data-sfit]").forEach((x) => x.onclick = (e) => { e.stopPropagation(); fitLength(Number(x.dataset.sfit)); renderRail(); renderStrip(); });
        songCard.querySelector("[data-sunfit]")?.addEventListener("click", (e) => { e.stopPropagation(); unfit(); renderRail(); renderStrip(); });
        songCard.querySelector("[data-skeep]")?.addEventListener("click", (e) => {
          e.stopPropagation();
          chain.msg = `Clip ${p.n} stays at ${p.frames} frames. Approve or Chain then makes clip ${p.n + 1} at ${p.extra} and stops there.`;
          renderControls();
        });
        drawSong(); paintHead();
      };
      for (const ev of ["pointerdown", "mousedown", "wheel", "keydown", "dblclick"]) songCard.addEventListener(ev, (e) => e.stopPropagation());
      songQ("[data-splay]").onclick = (e) => { e.stopPropagation(); if (songAudio.paused) songPlay(null); else { songStopAt = null; songAudio.pause(); saveView(); } };
      songQ("[data-sstart]").onclick = (e) => { e.stopPropagation(); setMarker("song_start", songAudio.currentTime); renderRail(); };
      songQ("[data-send]").onclick = (e) => { e.stopPropagation(); setMarker("song_end", songAudio.currentTime); renderRail(); };
      songQ("[data-spart]").onclick = (e) => { e.stopPropagation(); const p = songPlan(); if (p.at != null) songPlay(p.at, p.end); };
      songQ("[data-sloop]").onclick = (e) => { e.stopPropagation(); setLoop(!songLoopOn); };
      songQ("[data-sjoin]").onclick = (e) => { e.stopPropagation(); playJoin(); };
      songQ("[data-szoom]").onclick = (e) => { e.stopPropagation(); songView = null; songFollow = false; paintSong(); saveView(); };
      songQ("[data-sfollow]").onclick = (e) => { e.stopPropagation(); setFollow(!songFollow); };
      songQ("[data-sin]").onclick = (e) => { e.stopPropagation(); songZoom(0.6); };
      songQ("[data-sout]").onclick = (e) => { e.stopPropagation(); songZoom(1 / 0.6); };
      songQ("[data-smute]").onclick = (e) => { e.stopPropagation(); songVol.muted = !songVol.muted; applyVol(); saveVol(); paintSong(); };
      songQ("[data-svol]").oninput = (e) => {
        songVol.volume = Number(e.target.value); if (songVol.volume > 0) songVol.muted = false;
        applyVol(); saveVol(); songQ("[data-smute]").textContent = songVol.muted ? "Unmute" : "Mute";
      };
      // the time readout: click to type a time for the playhead
      const parseTime = (text) => {
        const parts = String(text).trim().split(":");
        if (!parts.length || parts.length > 3 || parts.some((x) => !/^\d*\.?\d+$/.test(x.trim()))) return null;
        return parts.reduce((acc, x) => acc * 60 + Number(x), 0);
      };
      songQ("[data-stime]").onclick = (e) => {
        e.stopPropagation();
        if (!songOn() || songTyping) return;
        songTyping = true;
        const box = songQ("[data-stime]");
        box.innerHTML = `<input class="nx-in nx-song-tbox" value="${esc(songTime(songAudio.currentTime || 0))}" aria-label="Playhead time"/>`;
        const input = box.firstElementChild;
        const done = (apply) => {
          if (!songTyping) return;
          songTyping = false;
          const t = apply ? parseTime(input.value) : null;
          box.textContent = "";
          if (t != null) songSeek(t); else paintHead();
        };
        input.addEventListener("keydown", (k) => {
          k.stopPropagation();
          if (k.key === "Enter") done(true); else if (k.key === "Escape") done(false);
        });
        input.addEventListener("blur", () => done(true));
        input.focus(); input.select();
      };
      // the waveform: click or drag moves the playhead, Shift-drag marks a
      // stretch, the white handles move Start and End, the number band at
      // the top of a clip picks that clip
      const markerNear = (clientX) => {
        if (busy()) return null;
        const { x } = songAt({ clientX, clientY: 0 });
        const d = [["song_start", Math.abs(pxOf(st.song_start) - x)], ["song_end", Math.abs(pxOf(songStop()) - x)]]
          .filter(([, v]) => v <= 6).sort((a, b) => a[1] - b[1]);
        return d.length ? d[0][0] : null;
      };
      const pickClip = (n) => {
        if (busy() || Number(st.clip_index) === n) return;
        st.clip_index = n; unfit();
        loadTakes(); renderRail(); renderStrip(); renderControls();
      };
      const showHover = (e) => {
        const { x, y, width } = songAt(e);
        const t = tAt(e.clientX), b = blockAt(t), mark = songDrag?.kind === "marker" ? songDrag.k : markerNear(e.clientX);
        const band = !mark && !songDrag && y < SONG_BAND && b;
        songWave.classList.toggle("grab", !!mark);
        songWave.classList.toggle("band", !!band);
        const line = songQ("[data-shover]"), tip = songQ("[data-stip]");
        line.hidden = tip.hidden = false;
        line.style.left = `${x}px`;
        let text = songTime(t);
        if (mark) text = `${mark === "song_start" ? "Start of clip 1" : "End of the track"}: ${songTime(mark === "song_start" ? st.song_start : songStop())}\nDrag to move it`;
        else if (b) {
          text += `\nClip ${b.n}${b.made ? "" : " (the one being made)"}: ${songTime(b.from)} to ${songTime(b.to)}, ${b.frames} frames`;
          if (b.hold) text += `\nHears ${songTime(b.at)} to ${songTime(b.from)} as held frames`;
          if (band) text += `\nClick to pick clip ${b.n}, double-click to hear its part`;
        }
        tip.textContent = text;
        const w = tip.offsetWidth;
        tip.style.left = `${Math.min(Math.max(0, x + 10), width - w - 4)}px`;
      };
      const hideHover = () => {
        songQ("[data-shover]").hidden = songQ("[data-stip]").hidden = true;
        songWave.classList.remove("grab", "band");
      };
      songWave.addEventListener("pointerdown", (e) => {
        if (!songOn() || e.button !== 0) return;
        e.stopPropagation();
        songWave.focus({ preventScroll: true });
        const t = tAt(e.clientX), { y } = songAt(e);
        const mark = markerNear(e.clientX), b = y < SONG_BAND ? blockAt(t) : null;
        if (mark) songDrag = { kind: "marker", k: mark };
        else if (e.shiftKey) { songDrag = { kind: "sel", a: t }; songSel = null; drawSong(); }
        else if (b) songDrag = { kind: "band", n: b.n, x: e.clientX, t };
        else { songDrag = { kind: "seek" }; songSeek(t); }
        try { songWave.setPointerCapture(e.pointerId); } catch { /* the pointer is gone */ }
      });
      songWave.addEventListener("pointermove", (e) => {
        if (!songOn()) return;
        const t = tAt(e.clientX), d = songDrag;
        if (d?.kind === "marker") { setMarker(d.k, snapFrame(t)); drawSong(); paintHead(); }
        else if (d?.kind === "sel") { songSel = { a: Math.min(d.a, t), b: Math.max(d.a, t) }; drawSong(); }
        else if (d?.kind === "band" && Math.abs(e.clientX - d.x) > 4) { songDrag = { kind: "seek" }; songSeek(t); }
        else if (d?.kind === "seek") songSeek(t);
        showHover(e);
      });
      const endDrag = (e) => {
        const d = songDrag;
        songDrag = null;
        if (!d) return;
        if (d.kind === "marker") renderRail();
        else if (d.kind === "sel") {
          if (songSel && songSel.b - songSel.a < 0.05) songSel = null;
          drawSong(); saveView();
        } else if (d.kind === "band" && e.type === "pointerup") pickClip(d.n);
      };
      songWave.addEventListener("pointerup", endDrag);
      songWave.addEventListener("pointercancel", endDrag);
      songWave.addEventListener("pointerleave", () => { if (!songDrag) hideHover(); });
      songWave.addEventListener("dblclick", (e) => {
        e.stopPropagation();
        if (!songOn()) return;
        const { y } = songAt(e), b = y < SONG_BAND ? blockAt(tAt(e.clientX)) : null;
        if (b) songPlay(b.at, b.end);
        else if (songView) { songView = null; songFollow = false; paintSong(); saveView(); }
      });
      // Ctrl and the wheel zoom around the pointer; the wheel alone scrolls
      // sideways while zoomed in
      const songWheel = (e) => {
        if (!songOn()) return;
        const dur = songInfo.duration, [a, b] = viewOf(), span = b - a;
        if (e.ctrlKey || e.metaKey) {
          e.preventDefault();
          const t = tAt(e.clientX), next = Math.min(dur, Math.max(SONG_MIN_VIEW, span * Math.exp(e.deltaY * 0.002)));
          const from = Math.min(Math.max(0, t - (t - a) * next / span), dur - next);
          songView = next >= dur - 1e-6 ? null : [from, from + next];
          if (!songView) songFollow = false;
        } else if (songView) {
          e.preventDefault();
          const move = (Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY) / Math.max(1, songWave.clientWidth) * span;
          const from = Math.min(Math.max(0, a + move), dur - span);
          songView = [from, from + span];
        } else return;
        drawSong(); paintHead(); paintSong(); saveView();
        if (songWave.contains(e.target)) showHover(e);
      };
      songWave.addEventListener("wheel", songWheel, { passive: false });
      // the lyrics under it, for a story
      const lyrics = createLyrics({
        esc,
        on: () => songOn() && storyOn(),
        why: () => rendering() ? "Wait for the render to finish." : enhBusy ? "The LLM is busy." : "",
        text: () => String(st.story.dialogue || ""), words: () => st.story.word_times,
        put: (text, words) => story.setLyrics(text, words),
        song: () => st.song, chain: chainName, time: () => songAudio.currentTime || 0, dur: () => songInfo.duration,
        view: viewOf, seek: songSeek, play: songPlay, wheel: songWheel,
        focus: () => songWave.focus({ preventScroll: true }),
        get: async (path) => {
          const r = await api.fetchApi(`${BASE}${path}`, { timeoutMs: null });
          if (!r.ok) throw new Error(`HTTP ${r.status}`);
          return r.json();
        },
        post: (path, body) => post(path, body),
        working: () => !!enhBusy && enhAbout === LYRICS,
        showWork: (box) => { box.innerHTML = nowLine(); bindNow(box); },
        run: async (what, work) => {
          const show = () => { renderEnh(); renderRefs(); story.sync(); lyrics.paint(); };
          enhBusy = what; enhAbout = LYRICS; enhErr = false; enhMsg = "";
          followLLM(); show();
          try { return await work(); }
          finally {
            enhBusy = "";
            if (!removed) { if (errorText === TIMING) { errorText = ""; renderStrip(); } show(); }
          }
        },
      });
      songCard.insertBefore(lyrics.el, songWave.nextSibling);
      // keys while the waveform has focus
      songWave.addEventListener("keydown", (e) => {
        if (songOn() && storyOn() && (e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === "z") { e.preventDefault(); lyrics.undo(); return; }
        if (!songOn() || e.ctrlKey || e.metaKey || e.altKey) return;
        const step = e.shiftKey ? 1 : 1 / FPS();
        if (e.key === "ArrowLeft" || e.key === "ArrowRight") songSeek((songAudio.currentTime || 0) + (e.key === "ArrowLeft" ? -step : step));
        else if (e.key === " ") { if (songAudio.paused) songPlay(null); else { songStopAt = null; songAudio.pause(); saveView(); } }
        else if (e.key === "j" || e.key === "J") playJoin();
        else if (e.key === "l" || e.key === "L") setLoop(!songLoopOn);
        else if (e.key === "f" || e.key === "F") setFollow(!songFollow);
        else if (e.key === "t" || e.key === "T") { if (!e.repeat) lyrics.tap(); }
        else if (e.key === "Escape" && songSel) { songSel = null; drawSong(); saveView(); }
        else return;
        e.preventDefault();
      });
      const songSize = new ResizeObserver(() => { if (!songCard.hidden) drawSong(); });
      songSize.observe(songWave);
      const useSong = (name) => {
        if (busy()) return;
        st.song = name; st.song_start = 0; st.song_end = 0;
        errorText = "";
        renderRail(); renderStrip();
      };
      const setSong = async (files) => {
        const f = (files || [])[0];
        if (!f || busy()) return;
        if (!(f.type.startsWith("audio/") || f.type.startsWith("video/") || VIDEO_RE.test(f.name) || AUDIO_RE.test(f.name))) {
          errorText = `${f.name} is not a sound file.`; renderStrip(); return;
        }
        try {
          const name = await upload(f);
          if (removed) return;
          st.song = name; st.song_start = 0; st.song_end = 0;
          errorText = "";
        } catch (err) { errorText = "Upload failed: " + err.message; renderStrip(); }
        renderRail(); renderStrip();
      };
      const songBody = () => {
        const off = busy() ? " disabled" : "";
        if (!st.song) return `
          <button class="nx-btn" data-songadd data-songdrop${off}>Load an audio track</button>
          <span class="nx-note">A song, a voice or any sound. It plays under the whole chain: each clip hears its own part, H3 makes the picture to fit, and the track itself goes on the finished videos. Drop a file here or click.</span>`;
        const dur = songInfo?.duration || 0, step = (1 / FPS()).toFixed(4);
        return `
          <div class="nx-row" data-songdrop style="flex-wrap:nowrap"><b style="flex:1;min-width:0;font-size:.9em;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(st.song)}">${esc(leaf(st.song))}</b>
            <button class="nx-btn sm" data-songadd${off}>Replace</button><button class="nx-btn sm" data-songdel${off}>Remove</button></div>
          ${songErr ? `<span class="nx-warn">${esc(songErr)}</span>` : !songOn() ? `<span class="nx-note">Reading the track...</span>` : `
          <div class="nx-row">
            <div class="nx-field" title="Where in the track clip 1 starts. The - and + boxes move it one frame. Later clips follow by themselves."><span class="nx-lbl">Start of clip 1 (seconds)</span>
              <input class="nx-in num" type="number" data-c="song_start" value="${esc(Number(st.song_start.toFixed(3)))}" step="${step}" min="0" max="${dur.toFixed(3)}"${off}/></div>
            <div class="nx-field" title="Where the track stops. The end of the file unless you move it."><span class="nx-lbl">End (seconds)</span>
              <input class="nx-in num" type="number" data-c="song_end" value="${esc(Number(songStop().toFixed(3)))}" step="${step}" min="0" max="${dur.toFixed(3)}"${off}/></div>
          </div>
          <span class="nx-note">Listen and plan on the waveform at the bottom of the panel. Sound reaches back and Sound release are not used while a track is loaded.</span>`}`;
      };
      // ---- the video track ----
      // One video the whole chain follows in Reference mode. Places are whole
      // frames at 24 fps, worked out as nexus_video.place does, only to show
      // and plan them; the server does its own for the run.
      let trackInfo = null, trackFor = "", trackErr = "";
      const trackOn = () => st.mode === "ref" && !!st.video_track && trackInfo?.name === st.video_track;
      const trackFirst = (off) => Math.round(st.video_start * FPS()) + off;
      // clip n's part of it. count 0: no new frames left. null: a clip before it is missing
      const trackPart = (n) => {
        const H = Number(st.context_length), D = dropNow(), off = songOffset(n, H, D), hold = n > 1 ? H : 0;
        if (off == null) return null;
        const left = Math.min(trackInfo.frames - trackFirst(off), Number(st.frames));
        const count = left < 5 ? 0 : left - (left - 5) % 17;
        // the clip before already shows the first hold + drop of them
        return { first: trackFirst(off), hold, count: count > (n > 1 ? H + D : 0) ? count : 0 };
      };
      // whether clip n, as made, leaves the next one nothing
      const trackCovered = (n) => trackOn() && trackPart(n + 1)?.count === 0;
      const trackNo = () => (st.ref_videos || []).filter(refOn).length + 1;
      const loadTrack = async () => {
        const name = trackFor = st.video_track;
        trackErr = ""; trackInfo = null;
        if (name) {
          try {
            const r = await api.fetchApi(`${BASE}/video_track?name=${encodeURIComponent(name)}`, { timeoutMs: null });
            const d = await r.json();
            if (!r.ok || d.error) throw new Error(d.error || `HTTP ${r.status}`);
            if (removed || trackFor !== name) return;
            trackInfo = { ...d, name };
          } catch (err) {
            if (removed || trackFor !== name) return;
            trackErr = `Could not read the video track: ${err.message || err}`;
          }
        }
        paintTrack();
      };
      const trackRead = () => {
        if (trackErr) return `<span class="nx-warn">${esc(trackErr)}</span>`;
        if (st.mode !== "ref") return `<span class="nx-warn">Not used: H3 only takes a video in Reference mode.</span>`;
        if (!trackOn()) return `<span class="nx-note">Reading the video...</span>`;
        if (trackNo() > LIMIT("ref_videos")) return `<span class="nx-warn">H3 takes ${LIMIT("ref_videos")} reference videos, and yours use them all. Switch one off to make room.</span>`;
        const n = Number(st.clip_index), p = trackPart(n), at = (f) => songTime(f / FPS());
        const off = songRows().filter((r) => r.video !== st.video_track || r.video_first !== trackFirst(songOffset(r.clip, r.hold, r.drop))).map((r) => r.clip);
        const text = !p ? `Where clip ${n} sits depends on the clips before it, and one is missing.`
          : !p.count ? n > 1 ? `Clip ${n - 1} reaches the end of the video.` : "Start is too close to the end of the video."
          : `<b>Clip ${n}</b> gets ${at(p.first)} to ${at(p.first + p.count)}, frames ${p.first} to ${p.first + p.count - 1}`
            + (p.hold ? `. The first ${p.hold} are the ones it holds from clip ${n - 1}` : "")
            + (p.count < Number(st.frames) ? `. The video ends there, so H3 makes the other ${Number(st.frames) - p.count} without it` : "") + ".";
        return `<span class="nx-note">${text} In the prompt it is <b>Video ${trackNo()}</b>.</span>`
          + (off.length ? `<span class="nx-warn">${clipNames(off)} ${off.length === 1 ? "was" : "were"} made without this track or for another part of it. Make ${off.length === 1 ? "it" : "them"} again${off.length > 1 ? ", in order" : ""}.</span>` : "");
      };
      const paintTrack = () => {
        if (removed) return;
        if (trackFor !== st.video_track) { loadTrack(); return; }
        scope.querySelectorAll("[data-vtread]").forEach((el) => { el.innerHTML = trackRead(); });
      };
      const setTrack = (name) => {
        if (busy()) return;
        st.video_track = name; st.video_start = 0; errorText = "";
        renderRail(); renderRefs(); renderStrip();
      };
      const uploadTrack = async (files) => {
        const f = (files || [])[0];
        if (!f || busy()) return;
        if (!(f.type.startsWith("video/") || VIDEO_RE.test(f.name))) { errorText = `${f.name} is not a video.`; renderStrip(); return; }
        try { const name = await upload(f); if (!removed) setTrack(name); }
        catch (err) { errorText = "Upload failed: " + err.message; renderStrip(); }
      };
      const trackBody = () => {
        const off = busy() ? " disabled" : "";
        if (!st.video_track) return `
          <button class="nx-btn" data-vtadd data-vtdrop${off}>Load a video track</button>
          <span class="nx-note">One video the whole chain follows, in Reference mode. Each clip gets its own part of it as a reference video, held frames included, so there is nothing to cut. Drop a file here or click.</span>`;
        return `
          <div class="nx-row" data-vtdrop style="flex-wrap:nowrap"><b style="flex:1;min-width:0;font-size:.9em;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(st.video_track)}">${esc(leaf(st.video_track))}</b>
            <button class="nx-btn sm" data-vtview>View</button><button class="nx-btn sm" data-vtadd${off}>Replace</button><button class="nx-btn sm" data-vtdel${off}>Remove</button></div>
          <div class="nx-field" title="Where in the video clip 1 starts. The - and + boxes move it one frame. Later clips follow by themselves."><span class="nx-lbl">Start of clip 1 (seconds)</span>
            <input class="nx-in num" type="number" data-c="video_start" value="${esc(Number(st.video_start.toFixed(3)))}" step="${(1 / FPS()).toFixed(4)}" min="0"${off}/></div>
          <div class="nx-field" data-vtread></div>
          <span class="nx-note">Its sound isn't used. For that, load the same file under Audio track too, with the same Start.</span>`;
      };
      // After a clip finishes: Chain carries on, everything else stops here.
      const chainNext = async () => {
        // with an audio or video track, the clip just made decides whether
        // the chain goes on, so the folder is read again first
        if (chain.on && (st.song || st.video_track)) {
          const read = await loadChain();
          if (!chain.waiting || removed) return;
          if (!read) { chain.waiting = false; chain.msg = "Could not read the chain, so Chain stopped."; stopChain(); renderHead(); return; }
        }
        chain.waiting = false;
        if (!chain.on) { renderRail(); renderHead(); return; }
        if (chain.left > 0) {
          chain.left -= 1;
          if (chain.left === 0) { stopChain(); renderHead(); return; }
        }
        const n = Number(st.clip_index);
        if (chainEnds(n)) { chainFinish(n); return; }
        st.clip_index = n + 1;
        const fitted = fitNext();
        // on Every take, clip n was upscaled straight after it was made
        if (st.auto_upscale === "approve") upscaleThenClip(n); else queueClip();
        if (fitted) { chain.msg = fitted; renderRail(); }
      };
      // the track is still being read (a workflow just opened)
      const songWait = async () => {
        if (st.song && !songInfo) await loadSong();
        if (st.video_track && !trackInfo) await loadTrack();
      };
      const chainFailed = () => { chain.waiting = false; jobs = []; job = null; stopChain(); renderHead(); renderRail(); up.repaint(); };
      const chainButton = async (what) => {
        if (what === "chain" && chain.on) { stopChain(); renderHead(); return; }
        if (busy()) return;
        if (what !== "clear") chain.sure = null;
        if (what !== "clearup") chain.sureUp = null;
        if (what === "approve") {
          stopChain();
          const n = Number(st.clip_index);
          chain.waiting = true; renderRail(); renderHead();
          const [read] = await Promise.all([loadChain(), songWait()]);
          if (!chain.waiting || removed) return;
          chain.waiting = false;
          if (!read) { chain.msg = "Could not read the chain. Try Approve again."; renderRail(); return; }
          // Approve keeps the clip it is on and moves on. A clip that was
          // never made has nothing to keep, so it is made instead.
          if (!haveClip(n)) {
            await queueClip();
            chain.msg = `Clip ${n} was not made yet, so Approve made it. Approve again to move on.`;
            renderRail();
            return;
          }
          if (chainEnds(n)) { await chainFinish(n); return; }
          st.clip_index = n + 1;
          const fitted = fitNext();
          const run = moveOn(n);
          if (fitted) { chain.msg = fitted; renderRail(); }
          await run;
        }
        else if (what === "reroll") { stopChain(); await queueClip(); }
        else if (what === "reset") toFirstClip();
        else if (what === "chain") {
          chain.on = true; chain.left = Math.max(0, parseInt(st.segments, 10) || 0);
          // At clip 1 with nothing saved yet, Chain makes clip 1 first;
          // otherwise it moves on from the clip it is sitting on. The
          // buttons stay off while the folder is read, and a Stop pressed
          // meanwhile is kept.
          chain.waiting = true; renderRail(); renderHead();
          const [read] = await Promise.all([loadChain(), songWait()]);
          if (!chain.waiting || removed) return;
          chain.waiting = false;
          if (!chain.on) { renderRail(); renderHead(); return; }
          if (!read) { chain.msg = "Could not read the chain. Try Chain again."; stopChain(); return; }
          const have = haveClip(st.clip_index);
          if (have) {
            const n = Number(st.clip_index);
            if (chainEnds(n)) { await chainFinish(n); return; }
            st.clip_index = n + 1;
            const fitted = fitNext();
            const run = moveOn(n);
            if (fitted) { chain.msg = fitted; renderRail(); }
            await run;
          }
          else await queueClip();
        } else if (what === "clear") {
          const name = chainName();
          if (chain.sure !== name) {
            chain.sure = name;
            chain.msg = `Click again to delete the saved clips in ${name}: latents, low-res videos and takes. The chain movie and upscales are kept.`;
            renderRail(); return;
          }
          chain.sure = null;
          chain.clearing = true;
          chain.msg = `Clearing ${name}…`;
          renderRail();
          try {
            const { slots, removed: tk, videos, locked } = await post("/chain/clear", { chain: name });
            for (const map of [picks, fetching]) {
              for (const k of map.keys()) if (k.startsWith(name + "|")) map.delete(k);
            }
            takes = null;
            low.dropTakes(name);
            low.prune();
            chain.msg = (slots ? `Removed ${slots} saved clip${slots === 1 ? "" : "s"}` : videos ? `Removed ${videos} low-res video${videos === 1 ? "" : "s"}` : "No saved clips to remove") +
              (tk ? ` and the takes of ${tk} clip${tk === 1 ? "" : "s"}` : "") + ". Files you named yourself, saved copies, movies and upscales are kept." + (storyOn() ? " So is the story: Start over in the Story panel wipes it." : "") +
              (locked ? ` ${locked} file${locked === 1 ? " was" : "s were"} in use and will be removed the next time you clear.` : "");
            up.refresh();
            if (storyOn()) story.reload();
          } catch (err) { chain.msg = "Could not clear: " + err.message; }
          finally { chain.clearing = false; }
          await loadChain();
          renderRail();
        } else if (what === "clearup") {
          const name = chainName(), out = upOut(), key = upKey();
          const sure = chain.sureUp === key;
          chain.sureUp = null;
          chain.clearing = true;
          chain.msg = sure ? "Clearing the upscales…" : "Looking at the upscales…";
          renderRail();
          try {
            if (sure) await up.letGoOfClips();
            const d = await post("/upscales/clear", { chain: name, out, sure });
            if (sure) {
              chain.msg = `${d.removed ? `Removed ${d.removed} upscale${d.removed === 1 ? "" : "s"}` : "Removed the leftover files"}. The upscaled movie, saved copies and low-res clips are kept.` +
                (d.locked ? ` ${d.locked} file${d.locked === 1 ? " was" : "s were"} in use and will be removed the next time you clear.` : "");
            } else if (!d.upscales && !d.rest) chain.msg = `No upscales to clear in ${upRel()}.`;
            else {
              if (upKey() === key) chain.sureUp = key;
              const gb = d.bytes / 1e9;
              chain.msg = !d.upscales ? `Click again to delete the leftover previews and records in ${upRel()}.` : `Click again to delete ${d.upscales} upscale${d.upscales === 1 ? "" : "s"} in ${upRel()} and free ${gb >= 1 ? gb.toFixed(1) + " GB" : Math.max(1, Math.round(d.bytes / 1e6)) + " MB"}: latents, frames and videos. The upscaled movie and low-res clips are kept.`;
            }
          } catch (err) { chain.msg = "Could not clear the upscales: " + err.message; }
          finally { chain.clearing = false; }
          if (removed) return;
          if (sure) { up.refresh(); await loadTakes(true); }
          renderRail();
        }
      };

      const mp = () => (Number(st.width) * Number(st.height)) / 1e6;
      const mpText = () => `${mp().toFixed(2)} megapixels`;
      const holding = () => Number(st.clip_index) > 1;
      const keeps = () => {
        const hold = holding() ? Number(st.context_length) : 0;
        const drop = st.geiru_drop ? ((SPEC.hold || {}).geiru_frames || 17) : 0;
        return { hold, drop, kept: Math.max(0, Number(st.frames) - hold - drop) };
      };
      const lengthNote = () => {
        const k = keeps();
        const parts = [`${(Number(st.frames) / FPS()).toFixed(2)}s made`];
        parts.push(`keeps ${k.kept} frames (${(k.kept / FPS()).toFixed(2)}s)`);
        if (k.hold) parts.push(`${k.hold} held`);
        if (k.drop) parts.push(`${k.drop} Geiru`);
        const tf = SPEC.trained_frames || [124, 362];
        let warn = "";
        if (Number(st.frames) < tf[0]) warn = `Under H3's trained range (${tf[0]} to ${tf[1]}).`;
        else if (Number(st.frames) > tf[1]) warn = `Past H3's trained range (${tf[0]} to ${tf[1]}). Quality falls away the longer it gets.`;
        return { text: parts.join(" · "), warn };
      };
      const numField = (label, attr, value, step, min, max, title) => `
        <div class="nx-field"${title ? ` title="${esc(title)}"` : ""}><span class="nx-lbl">${label}</span>
          <input class="nx-in num" type="number" ${attr} value="${esc(value)}" step="${step}"${min != null ? ` min="${min}"` : ""}${max != null ? ` max="${max}"` : ""}/></div>`;
      // Custom sigmas: the main pass's own list of noise levels, in place of
      // the steps and the scheduler. Checked the same way as read_sigmas in
      // nexus_registry.py, which has the last word when a clip is made.
      const readSigmas = (text) => {
        const out = [];
        for (const word of String(text || "").split(/[\s,;[\]()]+/)) {
          if (!word) continue;
          const v = /^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$/i.test(word) ? Number(word) : NaN;
          if (!Number.isFinite(v)) return { error: `"${word.slice(0, 40)}" is not a number.` };
          if (v > 1) return { error: `${word} is above 1. H3's sigmas run from 1 down to 0.` };
          if (v < 0) return { error: `${word} is below 0. H3's sigmas run from 1 down to 0.` };
          if (out.length && v >= out.at(-1)) return { error: `${word} comes after ${out.at(-1)}. Each number has to be lower than the one before it.` };
          out.push(v);
        }
        if (!out.length || out[0] === 0) return { error: "The list is empty. Type the numbers, or press Fill from scheduler." };
        const added = out.at(-1) !== 0;
        if (added) out.push(0);
        if (out.length > 201) return { error: `${out.length - 1} steps is more than the 200 Nexus allows.` };
        return { sigmas: out, steps: out.length - 1, added };
      };
      // the main pass's step count, whoever decides it
      const stepCount = () => (st.custom_sigmas && readSigmas(st.sigmas).steps) || st.steps;
      const sigmaNote = () => {
        const r = readSigmas(st.sigmas);
        if (r.error) return { text: r.error, bad: true };
        const text = `${r.steps} step${r.steps === 1 ? "" : "s"}, ${r.sigmas[0]} down to 0${r.added ? " (the 0 at the end is added for you)" : ""}`;
        return r.sigmas[0] < 0.99
          ? { text: `${text}. It starts below 1: a new clip starts from pure noise, so this usually looks wrong.`, bad: true }
          : { text, bad: false };
      };
      const paintSigmas = () => {
        const n = sigmaNote(), el = scope.querySelector("[data-signote]"), box = scope.querySelector('[data-c="steps"]');
        if (el) { el.textContent = n.text; el.className = n.bad ? "nx-warn" : "nx-note"; }
        if (box) box.value = String(stepCount());
        const sum = scope.querySelector('[data-sec="clip"] .nx-sec-sum');
        if (sum) sum.textContent = clipSum();
      };
      const clipSum = () => `${st.frames} frames · ${mp().toFixed(2)} MP · ${stepCount()} steps`;
      let sigmaBusy = false;
      const fillSigmas = async () => {
        if (sigmaBusy) return;
        sigmaBusy = true;
        const shift = st.patches?.sigma_shift;
        try {
          const r = await api.fetchApi(`${BASE}/sigmas?${new URLSearchParams({ scheduler: st.scheduler, steps: st.steps,
            shift: (shift?.custom && shift.shift_video) || 12 })}`, { timeoutMs: null });
          const d = await r.json();
          if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
          st.sigmas = d.sigmas.join(", ");
          if (!removed) renderRail();
        } catch (e) {
          const el = scope.querySelector("[data-signote]");
          if (el) { el.textContent = `Could not read the scheduler (${e.message || e}).`; el.className = "nx-warn"; }
        } finally { sigmaBusy = false; }
      };
      const clipBody = () => {
        const n = lengthNote();
        const samplers = SPEC.samplers || ["res_multistep"];
        const schedulers = SPEC.schedulers || ["simple"];
        const lost = [[samplers, st.sampler_name, "sampler"], [schedulers, st.custom_sigmas ? schedulers[0] : st.scheduler, "scheduler"]]
          .filter(([list, v]) => SPEC.samplers && !list.includes(v)).map(([, v, what]) => `The ${what} ${v} isn't in this ComfyUI. Install the node pack it comes from, or pick another.`);
        const opts = (list, v) => (list.includes(v) ? "" : `<option value="${esc(v)}" selected>${esc(v)} (missing)</option>`) + list.map((x) => `<option value="${esc(x)}"${x === v ? " selected" : ""}>${esc(x)}</option>`).join("");
        return `
          <div class="nx-row">
            <div class="nx-field"><span class="nx-lbl">Length (frames)</span>
              <input class="nx-in num" type="number" data-c="frames" value="${esc(st.frames)}" step="${GRID().step}" min="${GRID().offset}" max="${GRID().max}" title="Steps by ${GRID().step}, the lengths H3 can make. 73, 124, 175, 226 and so on."/></div>
            <div class="nx-field"><span class="nx-lbl">Seconds</span>
              <input class="nx-in num" type="number" data-c="seconds" value="${(Number(st.frames) / FPS()).toFixed(2)}" step="${(GRID().step / FPS()).toFixed(4)}" min="${(GRID().offset / FPS()).toFixed(2)}" max="${(GRID().max / FPS()).toFixed(2)}" title="The same length in seconds. Any time you type lands on the nearest length H3 can make."/></div>
          </div>
          <span class="nx-note" data-lennote>${esc(n.text)}</span>
          ${n.warn ? `<span class="nx-warn">${esc(n.warn)}</span>` : ""}
          <div class="nx-row">
            ${numField("Width", 'data-c="width"', st.width, 32, 64, 8192)}
            <button class="nx-btn icon sm" data-swap title="Swap width and height" style="align-self:flex-end;margin-bottom:2px">⇄</button>
            ${numField("Height", 'data-c="height"', st.height, 32, 64, 8192)}
          </div>
          <span class="nx-note" data-mp>${mpText()}</span>
          <div class="nx-seg full" role="group" aria-label="Ratio">${RATIOS.map((r) =>
            `<button data-ratio="${r}" class="${st.aspect_lock === r ? "on" : ""}" title="Keep ${r} (click again to unlock)">${r}</button>`).join("")}</div>
          ${numField("Steps", `data-c="steps"${st.custom_sigmas ? " disabled" : ""}`, stepCount(), 1, 1, 200, st.custom_sigmas
            ? "Custom sigmas is on (More settings), and its list decides the steps." : "Distilled models: use the step count they were made for.")}
          ${more("clip", `<div class="nx-row">
            <div class="nx-field"><span class="nx-lbl">Sampler</span><select class="nx-sel" data-c="sampler_name">${opts(samplers, st.sampler_name)}</select></div>
            <div class="nx-field"><span class="nx-lbl">Scheduler</span><select class="nx-sel" data-c="scheduler"${st.custom_sigmas ? ' disabled title="Custom sigmas is on, and its list replaces the scheduler."' : ""}>${opts(schedulers, st.scheduler)}</select></div>
          </div>
          ${lost.map((t) => `<span class="nx-warn">${esc(t)}</span>`).join("")}
          ${sw("data-sigtog", st.custom_sigmas, "Custom sigmas", st.custom_sigmas
            ? "The main pass follows this list. Refine and upscale keep their own steps."
            : "Off: Steps and Scheduler decide the noise levels")}
          ${st.custom_sigmas ? `<textarea class="nx-ta" data-sigmas rows="3" spellcheck="false" style="min-height:0;font-family:var(--mono)" placeholder="1, 0.98, 0.92, 0.75, 0" title="From 1 (pure noise) down to 0 (clean), separated by commas or spaces. One more number than there are steps.">${esc(st.sigmas)}</textarea>
          <span class="${sigmaNote().bad ? "nx-warn" : "nx-note"}" data-signote>${esc(sigmaNote().text)}</span>
          <button class="nx-btn sm" data-sigfill title="Replace the list with these, on your Sigma Shift. To fill from another scheduler or step count, switch Custom sigmas off, change them, switch it back on and press this.">Fill from scheduler (${esc(st.scheduler)}, ${esc(st.steps)} steps)</button>` : ""}`)}`;
      };
      // Low-res refine: the example workflows' Refine Pass
      const LRL = (k) => ((SPEC.lowres_refine || {}).limits || {})[k];
      const lrBody = () => `
        ${sw('data-lrtog', st.lr_refine !== false, "Refine each clip", st.lr_refine !== false
          ? "After the main pass, the clip is noised back and finished again in a few steps. Sharper; the sound is kept as made."
          : "Off: the clip is saved straight from the main pass")}
        ${st.lr_refine !== false ? `<div class="nx-row">
          ${numField("Start noise (%)", 'data-lr="lr_start_noise"', st.lr_start_noise, 1, ...(LRL("lr_start_noise") || [5, 100]),
            "Where the refine starts. The last step of an 8-step schedule starts at about 63%, of a 6-step one at about 71%.")}
          ${numField("Steps", 'data-lr="lr_refine_steps"', st.lr_refine_steps, 1, ...(LRL("lr_refine_steps") || [1, 20]),
            "That last step split into this many. 2 to 4 is the sweet spot; more costs time for little gain.")}
        </div>` : ""}`;
      const takesRow = () => {
        const n = Number(st.clip_index);
        const t = takes && takes.chain === chainName() && takes.clip === n ? takes : null;
        if (!t || !t.takes.length) return `<span class="nx-note">No takes of clip ${n} yet. Every run of a clip is kept as a take.</span>`;
        const when = (x) => { try { return new Date(x.made * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }); } catch { return ""; } };
        return `<div class="nx-field"><span class="nx-lbl">Takes of clip ${n} (click one to play it)</span>
          <div class="nx-takes">${t.takes.map((x) => `<button class="nx-take${x.take === t.picked ? " on" : ""}" data-take="${esc(x.take)}" aria-pressed="${x.take === t.picked}"
            title="Take ${esc(x.take)}${x.take === t.picked ? ", the one the chain uses" : ""}${x.seed != null ? ` · seed ${esc(x.seed)}` : ""}${x.steps ? ` · ${esc(x.steps)} steps` : ""} · ${when(x)}${x.prompt ? `\n${esc(x.prompt)}` : ""}">${esc(x.take)}${x.take === t.picked ? " ✓" : ""}${x.upscaled ? " ▲" : ""}</button>`).join("")}</div>
          <span class="nx-note">✓ is the take the chain uses; ▲ has an upscale. To use another, play it and press Use take in the low-res viewer.</span></div>`;
      };
      const upMain = (status) => {
          if (chain.waiting && job && job.kind !== "clip")
            return { kind: "stop", text: job.kind === "movie" ? "Stop the movie" : "Stop upscaling", enabled: true, title: "Stop after this. Finished clips are kept." };
          if (busy()) return { kind: "none", text: "Upscale", enabled: false, title: "Waiting for the current operation to finish." };
          if (!status || !(status.clips | 0)) return { kind: "none", text: "Upscale", enabled: false, title: `No clips in ${chainName()} yet.` };
          if (status.pin_error) return { kind: "none", text: "Can't upscale", enabled: false, title: status.pin_error };
          const todo = (status.states || []).filter((x) => x.state !== "done").map((x) => x.clip);
          if (todo.length) {
            const row = todo[todo.length - 1] - todo[0] + 1 === todo.length;
            return { kind: "chain", enabled: true,
              text: todo.length === 1 ? `Upscale clip ${todo[0]}` : row ? `Upscale clips ${todo[0]} to ${todo[todo.length - 1]}` : `Upscale ${todo.length} clips`,
              title: "Upscale the clips that are not done yet, one run each, in order. Each clip's join is blended into the one before it." };
          }
          if (status.movie_state === "current") return { kind: "none", text: "Movie up to date", enabled: false, title: "The movie matches every clip and the Video settings." };
          const text = status.movie_state === "stale" ? "Rebuild movie" : "Create movie";
          if (!status.movie_ready) return { kind: "none", text, enabled: false, title: `Not yet: ${(status.movie_reasons || []).join("; ")}.` };
          return { kind: "movie", text, enabled: true, title: "Join every upscaled clip into one movie. Nothing is upscaled." };
      };
      const upPress = async (kind, status) => {
          if (kind === "stop") {
            try { await stopMine(); } catch (err) { console.warn("[Nexus] stop", err); }
            return;
          }
          errorText = "";
          if (kind === "movie") { await queueJob({ kind: "movie" }); return; }
          if (kind === "chain") {
            const todo = (status?.states || []).filter((x) => x.state !== "done").map((x) => x.clip);
            if (!todo.length) return;
            jobs = todo.slice(1).map((c) => ({ kind: "upscale", clip: c }));
            await queueJob({ kind: "upscale", clip: todo[0] });
          }
      };

      // Control panel: what runs things, above the prompt
      const ctlBody = () => {
        const info = chainInfo && chainInfo.chain === chainName() ? chainInfo : null;
        const missing = holding() && info && !info.clips.includes(Number(st.clip_index) - 1);
        const n = Number(st.clip_index);
        const made = haveClip(n);
        return `
          <div class="nx-ctl-h"><b>Low-res</b><span class="nx-note">${esc(whereNote(info))}</span></div>
          <div class="nx-row nx-cliprow">
            <div class="nx-field" style="flex:1 1 calc(var(--fs) * 8.5)"><span class="nx-lbl">Clip being made</span>
              <input class="nx-in num" type="number" data-c="clip_index" value="${esc(st.clip_index)}" min="1" step="1"${busy() ? " disabled" : ""}/></div>
            <div class="nx-field" style="flex:2 1 calc(var(--fs) * 9)"><span class="nx-lbl">Seed</span>
              <input class="nx-in num" type="number" data-c="seed" value="${esc(st.seed)}" step="1" min="0"/></div>
            <div class="nx-field" style="flex:1 1 calc(var(--fs) * 8)"><span class="nx-lbl">After each run</span><select class="nx-sel" data-c="seed_control">
              ${[["randomize", "Random"], ["increment", "+ 1"], ["fixed", "Keep"]].map(([v, l]) =>
                `<option value="${v}"${st.seed_control === v ? " selected" : ""}>${l}</option>`).join("")}</select></div>
          </div>
          ${missing ? `<span class="nx-warn">Clip ${n - 1} is not in this folder yet.</span>` : ""}
          ${takesRow()}
          <div class="nx-ctl-grid">
            <button class="nx-btn" data-cb="approve" title="Keep this clip and make the next one."${busy() ? " disabled" : ""}>Approve</button>
            <button class="nx-btn primary" data-cb="reroll" title="${made ? `Make clip ${n} again. The last one is kept as a take.` : `Make clip ${n}.`}"${busy() ? " disabled" : ""}>Run/Re-roll</button>
            <button class="nx-btn${chain.on ? " primary" : ""}" data-cb="chain" title="Keep making clips one after another, until Chain makes is reached or you click Stop."${!chain.on && busy() ? " disabled" : ""}>${chain.on ? "Stop" : "Chain"}</button>
            <button class="nx-btn" data-cb="reset" title="Go back to the first clip. Nothing is deleted or run."${busy() ? " disabled" : ""}>Reset</button>
            <button class="nx-btn${chain.sure ? " danger" : ""}" data-cb="clear" title="Delete this chain's saved clips: their latents, low-res videos and every take. Files you named yourself, saved copies, movies and upscales are kept."${busy() ? " disabled" : ""}>${chain.sure ? "Sure? Clear" : "Clear latents"}</button>
            <button class="nx-btn${chain.sureUp === upKey() ? " danger" : ""}" data-cb="clearup" title="Delete every clip's upscale in ${esc(upRel())}: latents, frames and videos, clips that have left the chain included. The upscaled movie, saved copies and low-res clips are kept."${busy() ? " disabled" : ""}>${chain.sureUp === upKey() ? "Sure? Clear" : "Clear upscales"}</button>
            <button class="nx-btn stop" data-stopnow title="Stop the run now. Anything waiting behind it is dropped."${busy() && !chain.clearing ? "" : " disabled"}>${ICON.stop}<span>Stop</span></button>
          </div>
          <div class="nx-row" style="align-items:flex-end">
            ${numField("Chain makes (0 = until Stop)", 'data-c="segments"', st.segments, 1, 0, 9999, "How many clips Chain makes before it stops. 0 keeps going until you click Stop.")}
            <div class="nx-field" style="flex:1.4">${sw('data-geiru', !!st.geiru_drop, "Geiru drop", st.geiru_drop ? "Last 17 frames made again by the next clip" : "Off: the next clip carries on from the very end")}</div>
          </div>
          ${chain.msg ? `<span class="nx-note">${esc(chain.msg)}</span>` : ""}`;
      };
      const chainBody = () => {
        const h = SPEC.hold || {};
        const windows = h.windows || [5, 22, 39, 56];
        return `
          <div class="nx-field" title="Every chain lives in its own folder under output/Nexus."><span class="nx-lbl">Chain folder (under output/Nexus)</span>
            <input class="nx-in" type="text" data-c="chain_folder" value="${esc(st.chain_folder)}" spellcheck="false"${busy() ? " disabled" : ""}/></div>
          <div class="nx-field"><span class="nx-lbl">Carry over (frames held from the previous clip)</span>
            <div class="nx-seg full">${windows.map((w) =>
              `<button data-ctx="${w}" class="${Number(st.context_length) === w ? "on" : ""}">${w}</button>`).join("")}</div></div>
          ${st.song ? "" : numField("Sound reaches back", 'data-c="audio_context_length"', st.audio_context_length, 1, 0, h.sound_max || 240, "Frames of the previous clip's sound the model hears. Past the held frames it is heard as a voice reference.")}
          ${more("chain", `<div class="nx-row">
            ${st.song ? "" : numField("Sound release", 'data-c="sound_release"', st.sound_release, 1, 0, h.release_max || 120, "Audio steps over which the held sound hands over to the new clip's own.")}
            ${(st.patches?.sparse?.enabled && !st.patches?.attention?.enabled) ? numField("Dense after the join", 'data-c="dense_after"', st.dense_after, 1, 0, 120, "Sparse Attention is on, so the held frames and this many frames after them run at full attention to keep the join clean.") : ""}
          </div>`)}`;
      };
      const bindClipChain = (area = scope) => {
        const $$ = (sel) => area.querySelectorAll(sel);
        const INTS = new Set(["frames", "width", "height", "steps", "seed", "clip_index", "segments", "audio_context_length", "sound_release", "dense_after"]);
        $$("[data-c]").forEach((el) => {
          stop(el);
          el.addEventListener("keydown", (e) => e.stopPropagation());
          el.onchange = () => {
            const k = el.dataset.c;
            let v = el.value;
            if (INTS.has(k)) { v = parseInt(v, 10); if (!Number.isFinite(v)) v = 0; }
            if (k === "seconds") {
              st.frames = snapNear((parseFloat(el.value) || 0) * FPS());
              fitFrom = null;
              if (stepping) { syncDimensions(k); return; }
              renderRail(); renderStrip();
              return;
            }
            if (k === "song_start" || k === "song_end") {
              // a press of - or + is one frame exactly; typing is as typed
              const was = k === "song_start" ? st.song_start : songStop();
              const one = stepping && stepping.dir ? was + stepping.dir / FPS() : parseFloat(v);
              if (Number.isFinite(one)) setMarker(k, one);
              if (stepping) { el.value = String(Number((k === "song_start" ? st.song_start : songStop()).toFixed(3))); paintSong(); return; }
              renderRail();
              return;
            }
            if (k === "video_start") {
              const one = stepping && stepping.dir ? st.video_start + stepping.dir / FPS() : parseFloat(v);
              if (Number.isFinite(one)) st.video_start = Math.min(1e6, Math.max(0, one));
              if (stepping) { el.value = String(Number(st.video_start.toFixed(3))); paintTrack(); return; }
              renderRail();
              return;
            }
            if (k === "frames") { v = snapUp(v); fitFrom = null; }
            if (k === "width" || k === "height") {
              v = snapDim(v);
              st[k] = v;
              if (st.aspect_lock) {
                const r = ratioOf(st.aspect_lock);
                if (k === "width") st.height = snapDim(v / r); else st.width = snapDim(v * r);
              }
            }
            if (k === "clip_index") unfit();
            if (k === "clip_index") v = Math.min(9999, Math.max(1, v));
            if (k === "chain_folder") {
              v = cleanFolder(v, "h3_context");
              chain.sure = chain.sureUp = null; chain.msg = ""; chainInfo = null; takes = null;
            }
            st[k] = v;
            if (stepping) {
              syncDimensions(k);
              if (k === "clip_index") stepping.takes = true;
              return;
            }
            if (k === "chain_folder") { loadChain(); up.refresh(); paintLink(); }
            if (k === "chain_folder" || k === "clip_index") loadTakes();
            renderRail(); renderStrip();
          };
        });
        $$("[data-sigtog]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          st.custom_sigmas = b.getAttribute("aria-pressed") !== "true";
          renderRail();
          if (st.custom_sigmas && !st.sigmas.trim()) fillSigmas();   // a working list to start from
        });
        $$("[data-sigmas]").forEach((el) => {
          stop(el);
          el.addEventListener("keydown", (e) => e.stopPropagation());
          el.addEventListener("input", () => { st.sigmas = el.value.slice(0, 8000); paintSigmas(); });
        });
        $$("[data-sigfill]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); fillSigmas(); });
        $$("[data-take]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          const t = takes?.takes.find((x) => x.take === Number(b.dataset.take));
          if (t) low.showTake(takes.chain, takes.clip, t);
        });
        area.querySelector("[data-swap]")?.addEventListener("click", (e) => {
          e.stopPropagation(); [st.width, st.height] = [st.height, st.width];
          if (st.aspect_lock) { const [a, b] = st.aspect_lock.split(":"); st.aspect_lock = `${b}:${a}`; }
          renderRail();
        });
        $$("[data-ratio]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          const r = b.dataset.ratio;
          if (st.aspect_lock === r) st.aspect_lock = "";
          else { st.aspect_lock = r; st.height = snapDim(st.width / ratioOf(r)); }
          renderRail();
        });
        $$("[data-cb]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); errorText = ""; chainButton(b.dataset.cb); });
        $$("[data-stopnow]").forEach((b) => b.onclick = async (e) => {
          e.stopPropagation();
          try { await stopMine(); } catch (err) { console.warn("[Nexus] stop", err); }
        });
        $$("[data-upmain]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation(); const st0 = up.status(); upPress(upMain(st0).kind, st0);
        });
        $$("[data-lrtog]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); st.lr_refine = b.getAttribute("aria-pressed") !== "true"; renderRail(); });
        $$("[data-lr]").forEach((el) => {
          stop(el); el.addEventListener("keydown", (e) => e.stopPropagation());
          el.onchange = () => {
            const k = el.dataset.lr, l = LRL(k) || [0, 100];
            let v = parseFloat(el.value);
            if (!Number.isFinite(v)) { renderRail(); return; }
            v = Math.min(l[1], Math.max(l[0], v));
            st[k] = k === "lr_refine_steps" ? Math.round(v) : v;
            if (!stepping) renderRail();
          };
        });
        $$("[data-ctx]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); st.context_length = Number(b.dataset.ctx); renderRail(); });
        $$("[data-songadd]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); pick("audio", "Load an audio track", 1, "audio/*,video/*,.mp3,.wav,.flac,.m4a,.aac,.ogg", ([name]) => useSong(name), setSong); });
        $$("[data-songdel]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation(); st.song = ""; st.song_start = st.song_end = 0; unfit(); renderRail(); renderStrip();
        });
        $$("[data-songdrop]").forEach((b) => {
          b.addEventListener("dragover", (e) => { e.preventDefault(); e.stopPropagation(); });
          b.addEventListener("drop", async (e) => { e.preventDefault(); e.stopPropagation(); setSong(await dropFiles(e.dataTransfer)); });
        });
        $$("[data-vtadd]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); pick("video", "Load a video track", 1, "video/*", ([name]) => setTrack(name), uploadTrack); });
        $$("[data-vtdel]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); setTrack(""); });
        $$("[data-vtview]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); peek(st.video_track, "video"); });
        $$("[data-vtdrop]").forEach((b) => {
          b.addEventListener("dragover", (e) => { e.preventDefault(); e.stopPropagation(); });
          b.addEventListener("drop", async (e) => { e.preventDefault(); e.stopPropagation(); uploadTrack(await dropFiles(e.dataTransfer)); });
        });
        area.querySelector("[data-geiru]")?.addEventListener("click", (e) => { e.stopPropagation(); st.geiru_drop = !st.geiru_drop; renderRail(); });
      };

      // Upscale, Refine and Video: Chain Upscale's settings that have a real
      // choice. Nexus sets the rest itself.
      const UPS = () => SPEC.upscale || { scales: ["1x", "1.5x", "2x", "3x", "4x", "Custom"], custom: [1.1, 4],
        codecs: ["H.264", "H.265", "ProRes"], rates: ["24", "48"], speeds: ["veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"], limits: {} };
      const scaleF = () => st.scale === "Custom" ? Number(st.custom_scale) || 2 : st.scale === "1x" ? 1 : parseFloat(st.scale) || 2;
      const upSize = () => [Math.max(32, Math.round(Number(st.width) * scaleF() / 32) * 32), Math.max(32, Math.round(Number(st.height) * scaleF() / 32) * 32)];
      const gpuFor = (codec) => codec !== "ProRes" && (LISTS.gpu_codecs || []).includes(codec);
      // FILM and RIFE need working memory in step with the frame size
      // (ComfyUI's own estimate, per pixel). Past the card's room after the
      // clean-up, Windows moves the rest into system RAM and 48 fps crawls.
      const smoothFit = (name, w, h) => {
        const per = (SPEC.memory || {}).smooth_bytes || {}, rm = LISTS.vram_room;
        const kind = /film/i.test(name) ? "film" : /rife/i.test(name) ? "rife" : "";
        const room = Number(rm && rm.gb);
        if (!kind || !per[kind] || !room) return "";
        const need = per[kind] * w * h / 1073741824;
        if (need <= room) return "";
        const rife = per.rife ? per.rife * w * h / 1073741824 : 0;
        return `${kind === "film" ? "FILM" : "RIFE"} needs about ${need.toFixed(1)} GB at ${w}x${h}, and this graphics card has about ${room.toFixed(1)} GB free for it${rm.measured ? "" : " (an estimate until the first upscale)"}. It will run very slowly.`
          + (kind === "film" && rife && rife <= room ? ` RIFE needs about ${rife.toFixed(1)} GB.` : "");
      };
      const segU = (key, list, label) => `<div class="nx-seg full" role="group" aria-label="${esc(label)}">${list.map((x) =>
        `<button data-useg="${key}" data-v="${esc(x)}" class="${String(st[key]) === String(x) ? "on" : ""}" aria-pressed="${String(st[key]) === String(x)}">${esc(x)}</button>`).join("")}</div>`;
      const numU = (label, key, step, lim, title) => `
        <div class="nx-field"${title ? ` title="${esc(title)}"` : ""}><span class="nx-lbl">${label}</span>
          <input class="nx-in num" type="number" data-un="${key}" value="${esc(st[key])}" step="${step}"${lim ? ` min="${lim[0]}" max="${lim[1]}"` : ""}/></div>`;
      // A take switch refreshes the counts, not the Finish settings. Keep
      // the row mounted so a slow status response cannot clamp scrollTop.
      const paintUpAction = () => {
        const b = railScroll2.querySelector("[data-upmain]");
        if (!b) return;
        const status = up.status(), action = upMain(status);
        const stop = action.kind === "stop";
        b.classList.toggle("stop", stop);
        b.classList.toggle("primary", !stop);
        b.title = action.title || "";
        b.disabled = !action.enabled;
        b.innerHTML = `${stop ? ICON.stop : ""}<span>${esc(action.text)}</span>`;
        const note = railScroll2.querySelector("[data-upnote]");
        note.title = note.textContent = status
          ? `${status.clips | 0} clip${(status.clips | 0) === 1 ? "" : "s"} · ${(status.done || []).length} upscaled${status.movie ? " · movie" : ""}`
          : "";
      };
      const upscaleBody = () => {
        const u = UPS(), lim = u.limits || {};
        const models = LISTS.upscale_models || [];
        const [w, h] = upSize();
        const smooth = LISTS.smooth_models || [];
        return `
          <button class="nx-btn" data-upmain disabled></button>
          <span class="nx-note" data-upnote></span>
          <div class="nx-field"><span class="nx-lbl">Auto upscale</span>
            <div class="nx-seg full" role="group" aria-label="Auto upscale">${UP_AUTO.map(([v, l]) =>
              `<button data-useg="auto_upscale" data-v="${v}" class="${st.auto_upscale === v ? "on" : ""}" aria-pressed="${st.auto_upscale === v}">${l}</button>`).join("")}</div>
            <span class="nx-note">${st.auto_upscale === "approve" ? "Approve and Chain upscale the clip, then make the next"
              : st.auto_upscale === "all" ? "Every clip and take is upscaled as soon as it is made"
              : "Upscale with the button above"}</span></div>
          <div class="nx-ctl-sep"></div>
          <div class="nx-field"><span class="nx-lbl">Upscale model</span>
            <select class="nx-sel" data-uf="upscale_model">${optList(models, st.upscale_model, "Pick an upscale model")}</select>
            ${models.length ? "" : `<span class="nx-warn">No upscale models in models/latent_upscale_models.</span>`}</div>
          <div class="nx-field"><span class="nx-lbl">Scale</span>${segU("scale", u.scales, "Scale")}</div>
          ${st.scale === "Custom" ? numU("Custom scale", "custom_scale", 0.05, u.custom, "1.1x to 4x. For more, upscale the upscale.") : ""}
          <span class="nx-note">${esc(st.width)}x${esc(st.height)} → ${w}x${h}${st.scale === "1x" ? " · same size: refine and frame rate only" : ""}</span>
          <div class="nx-field" title="48: a frame model draws a frame between each pair, for smoother motion. Same length, same sound."><span class="nx-lbl">Frame rate</span>${segU("frame_rate", u.rates.map(String), "Frame rate")}</div>
          ${st.frame_rate === "48" ? `<div class="nx-field"><span class="nx-lbl">Frame model</span>
            <select class="nx-sel" data-uf="smooth_model">${optList(smooth, st.smooth_model || smooth[0] || "", "Pick a frame model")}</select>
            ${smooth.length ? "" : `<span class="nx-warn">No frame models in models/frame_interpolation.</span>`}
            ${(() => { const t = smoothFit(st.smooth_model || smooth[0] || "", w, h); return t ? `<span class="nx-warn">${esc(t)}</span>` : ""; })()}</div>` : ""}
          ${sw('data-utog="sharpen"', st.sharpen === true, "Sharpen",
            st.sharpen === true ? "The finished frames, after 48 fps. Changing it only remakes the videos" : "Off: the frames as the upscale made them")}
          ${st.sharpen === true ? numU("Sharpen amount", "sharpen_amount", 0.05, lim.sharpen_amount || [0.05, 1],
            "Contrast adaptive sharpening (RCAS): soft edges get crisper, crisp ones are left alone. 0.35 is gentle, 1 the strongest.") : ""}`;
      };
      // The refine's tiles, worked out on the server with Chain Upscale's
      // own planner, for the size and length set here. Asked again only
      // when something it depends on changes.
      const tilePlan = { key: "", data: null, timer: 0 };
      const planFor = () => {
        const q = { w: st.width, h: st.height, frames: st.frames,
                    st: JSON.stringify({ scale: st.scale, custom_scale: st.custom_scale, token_budget: st.token_budget }) };
        const key = JSON.stringify(q);
        if (key !== tilePlan.key) {
          tilePlan.key = key;
          tilePlan.data = null;
          clearTimeout(tilePlan.timer);
          tilePlan.timer = setTimeout(async () => {
            try {
              const r = await api.fetchApi(`${BASE}/tile_plan?${new URLSearchParams(q)}`, { timeoutMs: null });
              const d = await r.json();
              if (tilePlan.key === key) { tilePlan.data = d; renderRail(); }
            } catch { /* the line just stays empty */ }
          }, 250);
        }
        return tilePlan.data;
      };
      const tileNote = () => {
        const d = planFor();
        if (!d) return "";
        if (d.error) return `<span class="nx-warn">${esc(d.error)}</span>`;
        const [rows, cols] = d.grid, [tw, th] = d.tile, n = rows * cols;
        const line = `${n === 1 ? "1 tile" : `${n} tiles (${rows} x ${cols})`} of ${tw}x${th}px, ${Number(d.tokens).toLocaleString()} tokens${n === 1 ? "" : " each"}, about ${Number(d.gb).toFixed(1)} GB on the card`;
        const rm = LISTS.vram_room, room = Number(rm && rm.gb);
        const over = room && d.gb > room
          ? `<span class="nx-warn">A tile needs about ${Number(d.gb).toFixed(1)} GB and this graphics card has about ${room.toFixed(1)} GB free${rm.measured ? "" : " (an estimate until the first upscale)"}. It will run very slowly. Lower the Tile budget.</span>` : "";
        return `<span class="nx-note">${esc(line)}. For a ${esc(st.frames)} frame clip at ${d.to[0]}x${d.to[1]}.</span>${over}`;
      };
      const refineBody = () => {
        const lim = UPS().limits || {};
        return `
          ${sw('data-utog="refine"', st.refine !== false, "Refine", st.refine !== false ? "Redraws fine detail after the upscale, with each clip's own prompt and LoRAs" : "Off: faster, but softer")}
          ${st.refine !== false ? `<div class="nx-row">
            ${numU("Strength (%)", "start_noise", 1, lim.start_noise, "How much the refine changes the clip. Lower only sharpens; higher redraws more, and faces and small things can change. 63 with 4 steps is the tested setting.")}
            ${numU("Steps", "upscale_steps", 1, lim.upscale_steps, "More settles a heavy refine and helps tiles match, but each step is another pass over every tile.")}
          </div>
          ${numU("Tile budget", "token_budget", 1024, lim.token_budget, "How much the refine works on at once. Higher means fewer, bigger tiles and more video memory.")}
          ${tileNote()}` : ""}`;
      };
      const videoBody = () => {
        const u = UPS(), lim = u.limits || {};
        const gpu = gpuFor(st.codec);
        return `
          <div class="nx-field" title="Where upscaled clips and the movie go, under output/Nexus. Empty: inside the chain's own folder."><span class="nx-lbl">Output folder (under output/Nexus)</span>
            <input class="nx-in" type="text" data-uf="up_output" value="${esc(st.up_output || "")}" placeholder="${esc(chainName())}/${esc(SPEC.upscale_sub || "upscale")}" spellcheck="false"${busy() ? " disabled" : ""}/>
            <span class="nx-note">output/${esc(upRel())}</span></div>
          <div class="nx-field" title="H.264 plays almost everywhere. H.265 makes smaller files. ProRes makes a large, near lossless .mov for editing software."><span class="nx-lbl">Codec</span>${segU("codec", u.codecs, "Codec")}</div>
          ${numU("Low-res quality (CRF)", "lr_crf", 1, LRL("lr_crf") || [0, 51], "The low-res clips' own video files, always H.264. Lower is better and bigger. 10 to 14 if they are your finished video or go to an editor, 20 to 23 for small files. New takes only. The chain and the upscale work from the saved latent, so this never changes them.")}
          ${st.codec !== "ProRes" ? numU("Upscale quality (CRF)", "crf", 1, lim.crf, "Lower is better and bigger. 10 to 14 for files you will process further, 16 to 18 for a final movie, 23 for a quick draft.") : ""}
          <span class="nx-note">${st.codec === "ProRes" ? "ProRes 422 HQ, encoded on the CPU." : gpu ? "Encoded on the graphics card." : "Encoded on the CPU."} Sound: the chain's own, 320k.</span>
          ${sw('data-utog="keep_frames"', st.keep_frames !== false, "Keep frames", st.keep_frames !== false ? "Changing a Video setting later re-encodes without decoding again" : "Saves disk space; a Video change later means decoding again")}
          ${more("video", st.codec !== "ProRes" && !gpu ? `<div class="nx-field" title="Slower makes smaller files at the same quality."><span class="nx-lbl">Encoder speed</span>
              <select class="nx-sel" data-uf="encoder_speed">${u.speeds.map((x) => `<option value="${x}"${x === st.encoder_speed ? " selected" : ""}>${x}</option>`).join("")}</select></div>` : "")}`;
      };

      const bindUp = () => {
        const $$ = (sel) => scope.querySelectorAll(sel);
        const lim = (k) => (UPS().limits || {})[k] || (k === "custom_scale" ? UPS().custom : LRL(k) || (k === "lr_crf" ? [0, 51] : null));
        const changed = () => {
          if (stepping) { stepping.up = true; return; }
          up.refresh(); renderRail();
        };
        $$("[data-utog]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation(); st[b.dataset.utog] = b.getAttribute("aria-pressed") !== "true"; changed();
        });
        $$("[data-memseg]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          st.memory = b.dataset.v;
          st.custom_budget = false;
          st.token_budget = memBudget(memClass(st.memory));
          changed();
        });
        $$("[data-useg]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation(); st[b.dataset.useg] = b.dataset.v;
          // the frame model the list shows is the one stored, so a model
          // added later that sorts first cannot quietly take its place
          if (b.dataset.useg === "frame_rate" && b.dataset.v === "48" && !st.smooth_model) st.smooth_model = (LISTS.smooth_models || [])[0] || "";
          changed();
        });
        $$("[data-uf]").forEach((el) => {
          stop(el);
          if (el.tagName === "INPUT") el.addEventListener("keydown", (e) => e.stopPropagation());
          el.onchange = () => {
            const k = el.dataset.uf;
            st[k] = k === "up_output" ? cleanFolder(el.value) : el.value;
            changed();
            if (k === "up_output") loadTakes(true);
          };
        });
        $$("[data-un]").forEach((el) => {
          stop(el);
          el.addEventListener("keydown", (e) => e.stopPropagation());
          el.onchange = () => {
            const k = el.dataset.un;
            let v = parseFloat(el.value);
            if (!Number.isFinite(v)) { renderRail(); return; }
            const l = lim(k);
            if (l) v = Math.min(l[1], Math.max(l[0], v));
            if (k === "token_budget") st.custom_budget = true;
            st[k] = ["upscale_steps", "token_budget", "crf", "lr_crf"].includes(k) ? Math.round(v) : v;
            changed();
          };
        });
      };

      const helpBody = () => helpHTML(query.trim().toLowerCase().split(/\s+/).filter(Boolean),
        (id) => !!open[`help_${id}`], esc, SICON.help);
      // a link in Help: opens the section it names, or another topic
      const helpGo = (to) => {
        const topic = /^help:/.test(to) ? to.slice(5) : "", key = topic ? "help" : to;
        query = ""; searchIn.value = ""; searchShut.clear();
        open[key] = true;
        if (topic) open[`help_${topic}`] = true;
        renderRail();
        const at = topic ? scope.querySelector(`[data-help="${cssEsc(topic)}"]`)
          : scope.querySelector(`[data-sec="${cssEsc(key)}"]`)?.closest(".nx-sec");
        const box = at?.closest(".nx-rail-scroll");
        if (!box) return;
        const r = box.getBoundingClientRect(), by = box.offsetHeight / Math.max(1, r.height);
        box.scrollTop += (at.getBoundingClientRect().top - r.top) * by - 4;
        if (!topic) at.classList.add("found");
      };
      const BASE_SECTIONS = [
        { key: "presets", label: "Presets", keys: "preset save load rename delete order setup",
          sum: () => presets.length ? `${presets.length} saved` : "none saved", body: presetBody },
        { key: "model", label: "Model", keys: "model diffusion gguf text encoder clip vae audio unload free memory",
          sum: () => [shortName(st.model_file) || "no model", st.clip_file ? shortName(st.clip_file) : ""].filter(Boolean).join(" · "),
          body: modelBody },
        { key: "speed", label: "Speed and memory", keys: "speed memory vram sigma shift sage backend pytorch kitchen comfy sparse sol sol-attn spark spark-attn sla chunk feedforward attention",
          sum: () => [st.memory === "auto" ? `Auto ${memClass("auto")} GB` : `${st.memory} GB`, ...(SPEC.model_patches || []).filter((p) => !p.required && patchOn(p)).map((p) => p.short || p.label)].join(" · "), body: speedBody },
        { key: "loras", label: "LoRAs", keys: "lora loras strength trigger words",
          sum: () => { const on = (st.loras || []).filter((l) => l.enabled !== false && l.name).length;
                       return on ? `${on} on` : "none"; }, body: loraBody },
        { key: "clip", label: "Clip", keys: "length frames size width height ratio megapixels mp resolution steps seed sampler scheduler custom sigmas noise schedule",
          sum: clipSum, body: clipBody },
        { key: "lrrefine", label: "Refine", keys: "refine low-res lowres start noise steps sharpen pass",
          sum: () => st.lr_refine !== false ? `${st.lr_start_noise}% · ${st.lr_refine_steps} steps` : "off", body: lrBody },
        { key: "chain", label: "Chain", keys: "chain folder hold carry over motion sound release continue dense join",
          sum: () => `${st.chain_folder || "h3_context"} · carry ${st.context_length}`, body: chainBody },
        { key: "song", label: "Audio track", keys: "audio track song music mp3 wav sound voice lip sync start end soundtrack waveform",
          sum: () => st.song ? leaf(st.song) : "none", body: songBody },
        { key: "vtrack", label: "Video track", keys: "video track reference guide whole chain start character swap follow motion",
          sum: () => st.video_track ? leaf(st.video_track) : "none", body: trackBody },
        { key: "upscale", side: "right", label: "Upscale", keys: "upscale scale size model frame rate 48 fps smooth rife film interpolation",
          sum: () => `${st.scale === "Custom" ? `${st.custom_scale}x` : st.scale} · ${st.frame_rate} fps${st.sharpen === true ? ` · sharpen ${Number(st.sharpen_amount).toFixed(2)}` : ""}`, body: upscaleBody },
        { key: "uprefine", side: "right", label: "Upscale refine", keys: "refine upscale strength start noise steps tile budget detail",
          sum: () => st.refine !== false ? `${st.start_noise}% · ${st.upscale_steps} steps` : "off", body: refineBody },
        { key: "video", side: "right", label: "Video", keys: "video codec h.264 h.265 hevc prores crf low-res quality encode speed keep frames",
          sum: () => `${st.codec}${st.codec !== "ProRes" ? ` · CRF ${st.crf}` : ""}`, body: videoBody },
        { key: "enhancer", label: "Enhancer", keys: "enhancer llm llama llama.cpp server gguf mmproj vision describe caption system prompt context gpu layers",
          sum: () => LC().online ? (LC().service === "other" ? "online service" : SERVICES[LC().service]?.name || "online service") : LC().own_server ? "your server" : LC().model ? leaf(LC().model) : "not set up", body: () => hooks.enhBody() },
        { key: "look", label: "Appearance", keys: "appearance look theme color colour obsidian console mint chocolate cyber text size font",
          sum: () => `${(LOOKS.find((l) => l.id === PREFS.look) || LOOKS[0]).label} · ${fontNow()} px`, body: lookBody },
        { key: "help", label: "Help", keys: "help guide how " + HELP.map(helpText).join(" "),
          sum: () => `${HELP.length} topics`, body: () => helpBody() },
      ];

      // the plugins' sections sit after Speed and memory, in the order they run
      const pluginSections = () => PLUGINS.map((p) => ({
        key: `plug_${p.node}`, label: p.name,
        keys: `${p.name} ${p.node} plugin ${(p.touches || []).join(" ")}`,
        icon: p.icon ? sv(`<path d="${esc(p.icon)}"/>`) : SICON.plugin,
        sum: () => p.problem ? "can't run" : plugOn(p.node) ? "on" : "off",
        body: () => pluginBody(p),
      }));
      const SECTIONS_ALL = () => {
        const i = BASE_SECTIONS.findIndex((x) => x.key === "speed") + 1;
        return [...BASE_SECTIONS.slice(0, i), ...pluginSections(), ...BASE_SECTIONS.slice(i)];
      };
      const matches = (s) => {
        if (s.show && !s.show()) return false;
        const q = query.trim().toLowerCase();
        if (!q) return true;
        return q.split(/\s+/).every((w) => (s.label + " " + s.keys).toLowerCase().includes(w));
      };

      const sectionHTML = (shown, q, all) => shown.map((s) => {
          const isOpen = !s.soon && (open[s.key] || (q && all.length <= 2 && !searchShut.has(s.key)));
          const cls = ["nx-sec", isOpen ? "open" : "", s.soon ? "soon" : "", q ? "hit" : ""].join(" ");
          return `<div class="${cls}">
            <button class="nx-sec-head" data-sec="${esc(s.key)}" aria-expanded="${isOpen}"${s.soon ? ` disabled title="Arrives in ${s.soon}"` : ""}>
              <span class="nx-sec-ic">${s.icon || SICON[s.key] || ""}</span>
              <span class="nx-sec-label">${esc(s.label)}</span>
              <span class="nx-sec-sum">${esc(s.soon ? s.soon : s.sum())}</span>
              ${s.soon ? "" : ICON.chev}
            </button>
            ${isOpen ? `<div class="nx-sec-body">${s.body()}</div>` : ""}
          </div>`;
        }).join("");
      // the last field committed (its change event), so a redraw caused by
      // that commit shows the committed value, not the typed one
      const lastCommit = { el: null, value: null };
      root.addEventListener("change", (e) => { lastCommit.el = e.target; lastCommit.value = e.target.value; }, true);
      // A field being typed in survives the redraw: the same field is found
      // again by its data- attribute, gets back what was typed (unless the
      // redraw came from committing it) and keeps focus and caret.
      const keepFocus = () => {
        const ae = document.activeElement;
        if (!ae || !/^(INPUT|SELECT|TEXTAREA)$/.test(ae.tagName) || !panes().some((p) => p.contains(ae))) return null;
        const sel = fieldSelector(ae);
        if (!sel) return null;
        let start = null, end = null;
        try { start = ae.selectionStart; end = ae.selectionEnd; } catch { /* number fields */ }
        const committed = ae === lastCommit.el && ae.value === lastCommit.value;
        return { sel,
                 value: ae.tagName === "SELECT" || committed ? null : ae.value, start, end };
      };
      const restoreFocus = (k) => {
        if (!k) return;
        const el = scope.querySelector(k.sel);
        if (!el) return;
        if (k.value != null && el.value !== k.value) el.value = k.value;
        el.focus({ preventScroll: true });
        try { if (k.start != null) el.setSelectionRange(k.start, k.end); } catch { /* number fields */ }
      };
      // - and + boxes either side of every number field. A click steps once;
      // holding steps again and again, faster the longer it is held. Each
      // step commits the field like typing it and leaving does, so locked
      // fields (width and height, frames and seconds) follow at once. A
      // hold updates the related fields in place; heavy work is done once
      // on release. Other redraws may still replace the input mid-hold.
      let hold = null, stepping = null;
      const syncDimensions = (k) => {
        const write = (name, value) => {
          const el = scope.querySelector(`[data-c="${name}"]`);
          if (el) el.value = String(value);
        };
        if (k === "frames" || k === "seconds") {
          write("frames", st.frames); write("seconds", (st.frames / FPS()).toFixed(2));
          const note = scope.querySelector("[data-lennote]");
          if (note) note.textContent = lengthNote().text;
          paintSong(); paintTrack();
        } else if (k === "width" || k === "height") {
          write("width", st.width); write("height", st.height);
          const mp = scope.querySelector("[data-mp]");
          if (mp) mp.textContent = mpText();
        }
      };
      const fieldSelector = (el) => {
        const attrs = [...el.attributes].filter((a) => a.name.startsWith("data-"))
          .map((a) => `[${a.name}="${cssEsc(a.value)}"]`).join("");
        return attrs ? el.tagName.toLowerCase() + attrs : null;
      };
      const stepNum = (sel, dir) => {
        const el = root.querySelector(sel);
        if (!el || el.disabled) return false;
        const st0 = parseFloat(el.step), step = Number.isFinite(st0) && st0 > 0 ? st0 : 1;
        const dec = Math.min(6, (String(el.step).split(".")[1] || "").length);
        const mn = parseFloat(el.min), mx = parseFloat(el.max);
        let v = parseFloat(el.value);
        if (!Number.isFinite(v)) v = Number.isFinite(mn) ? mn : 0;
        v += dir * step;
        if (Number.isFinite(mn)) v = Math.max(mn, v);
        if (Number.isFinite(mx)) v = Math.min(mx, v);
        const next = String(Number(v.toFixed(dec)));
        if (next === el.value) return false;
        el.value = next;
        stepping = hold;
        try { el.dispatchEvent(new Event("change", { bubbles: true })); }
        finally { stepping = null; }
        return true;
      };
      const holdStop = () => {
        const done = hold;
        if (!done) return;
        clearTimeout(done.t);
        hold = null;
        if (removed) return;
        if (done.pref) setLLM(done.pref.key, done.pref.value);
        if (done.up) up.refresh();
        if (done.takes) loadTakes();
        if (done.redraw) { renderRail(); renderStrip(); }
      };
      const holdStart = (sel, dir) => {
        holdStop();
        const field = root.querySelector(sel);
        hold = { sel, dir, n: 0, t: 0, redraw: field?.matches("[data-c],[data-un],[data-lr],[data-ln]") };
        if (!stepNum(sel, dir)) { hold = null; return; }
        const tick = () => {
          if (!hold) return;
          hold.n += 1;
          if (!stepNum(hold.sel, hold.dir)) { holdStop(); return; }
          hold.t = setTimeout(tick, Math.max(35, 150 - hold.n * 10));
        };
        hold.t = setTimeout(tick, 420);
      };
      for (const ev of ["pointerup", "pointercancel", "blur"]) window.addEventListener(ev, holdStop);
      const stepperize = (box) => {
        if (!box) return;
        box.querySelectorAll("input.nx-in.num").forEach((el) => {
          if (el.closest(".nx-step")) return;
          if (![...el.attributes].some((a) => a.name.startsWith("data-"))) return;
          const sel = fieldSelector(el);
          const wrap = document.createElement("div");
          wrap.className = "nx-step" + (el.classList.contains("nx-str") || el.closest(".nx-rm") ? " sm" : "");
          const mk = (dir) => {
            const b = document.createElement("button");
            b.type = "button";
            b.className = "nx-btn nx-stepb";
            // drawn, not typed: a font's - and + sit off centre
            b.innerHTML = `<svg viewBox="0 0 10 10" aria-hidden="true"><path d="${dir < 0 ? "M1 5h8" : "M1 5h8M5 1v8"}"/></svg>`;
            b.setAttribute("aria-label", dir < 0 ? "Less" : "More");
            b.title = dir < 0 ? "Less (hold to keep going)" : "More (hold to keep going)";
            b.disabled = el.disabled;
            b.addEventListener("pointerdown", (e) => {
              e.stopPropagation();
              if (e.button !== 0) return;
              e.preventDefault();
              holdStart(sel, dir);
            });
            // keyboard: Enter or Space on the box steps once
            b.addEventListener("click", (e) => { e.stopPropagation(); if (e.detail === 0) stepNum(sel, dir); });
            return b;
          };
          el.replaceWith(wrap);
          wrap.append(mk(-1), el, mk(1));
        });
      };
      // Chain and take reads only affect the low-res controls. Do not
      // replace either settings column (or its active input) on arrival.
      const renderControls = () => {
        if (removed) return;
        const kept = ctlBox.contains(document.activeElement) ? keepFocus() : null;
        const top = work.scrollTop;
        ctlBox.innerHTML = ctlBody();
        bindClipChain(ctlBox);
        stepperize(ctlBox);
        restoreFocus(kept);
        work.scrollTop = top;
        paintSong(); paintTrack();
        storyPoke();
      };
      const renderRail = () => {
        paintLiveSw();
        hooks.voices();
        const kept = keepFocus();
        const top = railScroll.scrollTop, top2 = railScroll2.scrollTop, top3 = work.scrollTop;
        const q = query.trim();
        const all = SECTIONS_ALL().filter(matches);
        const left = all.filter((x) => x.side !== "right"), right = all.filter((x) => x.side === "right");
        railScroll.innerHTML = sectionHTML(left, q, all) || `<div class="nx-empty">${q ? `Nothing here matches "${esc(q)}".` : ""}</div>`;
        railScroll2.innerHTML = sectionHTML(right, q, all) || `<div class="nx-empty">${q ? `Nothing here matches "${esc(q)}".` : ""}</div>`;
        paintUpAction();
        ctlBox.innerHTML = ctlBody();
        bindRail();
        bindClipChain();
        bindUp();
        hooks.bindLLM();
        hooks.renderEnh();
        stepperize(railScroll); stepperize(railScroll2); stepperize(ctlBox);
        restoreFocus(kept);
        railScroll.scrollTop = top; railScroll2.scrollTop = top2; work.scrollTop = top3;
        paintSong();
        paintTrack();
        renderPromptMode();
      };

      // rail events
      // Enter, but not the one that picks a word while typing Japanese,
      // Chinese or Korean (229: Safari's sign of that)
      const enter = (e) => e.key === "Enter" && !e.isComposing && e.keyCode !== 229;
      const stop = (el, ev = "click") => el.addEventListener(ev, (e) => e.stopPropagation());
      const bindRail = () => {
        const $$ = (sel) => scope.querySelectorAll(sel);
        $$("[data-sec]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          const k = b.dataset.sec;
          // opened only because the search found it: closing it is for this
          // search, and your saved open sections stay as they were
          if (!open[k] && query.trim() && SECTIONS_ALL().filter(matches).length <= 2) {
            if (searchShut.has(k)) searchShut.delete(k); else searchShut.add(k);
          } else open[k] = !open[k];
          renderRail();
        });
        $$("[data-help]").forEach((d) => d.addEventListener("toggle", () => { if (!query.trim()) open[`help_${d.dataset.help}`] = d.open; }));
        $$("[data-helpgo]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); helpGo(b.dataset.helpgo); });
        $$("[data-more]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation(); const k = `more_${b.dataset.more}`; open[k] = !open[k]; renderRail();
        });
        // model
        $$("[data-src]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          if (st.source_type !== b.dataset.src) { st.source_type = b.dataset.src; st.model_file = ""; }
          renderRail();
        });
        $$("[data-f]").forEach((el) => {
          stop(el);
          el.onchange = () => { st[el.dataset.f] = el.value; renderRail(); };
        });
        $$("[data-plugon]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          const node = b.dataset.plugon, cur = plugState(node);
          st.plugins = { ...(st.plugins || {}), [node]: { ...cur, on: cur.on !== true } };
          renderRail();
        });
        $$("[data-ptoggle]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          const id = b.dataset.ptoggle;
          const entry = (SPEC.model_patches || []).find((p) => p.id === id);
          const next = !patchOn(entry || { id });
          const patches = { ...(st.patches || {}), [id]: { ...((st.patches || {})[id] || {}), enabled: next } };
          // Patches that cannot run together: switching one on
          // switches the other off. Switching off leaves the rest alone.
          if (next) for (const o of (entry && entry.exclusive_with) || []) {
            patches[o] = { ...(patches[o] || {}), enabled: false };
          }
          st.patches = patches;
          renderRail();
        });
        $$("[data-pcustom]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          const id = b.dataset.pcustom, cur = (st.patches || {})[id] || {};
          st.patches = { ...(st.patches || {}), [id]: { ...cur, custom: cur.custom !== true } };
          renderRail();
        });
        const setPatch = (id, k, v) => {
          if (id.startsWith(PLUG_ID)) {
            const node = id.slice(PLUG_ID.length);
            const p = PLUGINS.find((x) => x.node === node);
            const sch = SCHEMAS[node] || { params: [] };
            const cur = plugState(node);
            const vals = { ...(cur.values || {}) };
            if (p && lockedBy(p, vals, sch, k)) {
              // a late save from a box while it is locked: keep it aside only
              vals[KEPT + k] = v;
            } else {
              vals[k] = v;
            }
            // settings this change locks put their typed value aside; ones
            // it unlocks get it back
            if (p) for (const field of Object.keys(p.lock_when || {})) {
              if (field === k) continue;
              const nowLocked = lockedBy(p, vals, sch, field);
              if (nowLocked && field in vals) { vals[KEPT + field] = vals[field]; delete vals[field]; }
              else if (!nowLocked && (KEPT + field) in vals) { vals[field] = vals[KEPT + field]; delete vals[KEPT + field]; }
            }
            st.plugins = { ...(st.plugins || {}), [node]: { ...cur, values: vals } };
            return;
          }
          st.patches = { ...(st.patches || {}), [id]: { ...((st.patches || {})[id] || {}), [k]: v } };
        };
        $$("[data-pp]").forEach((el) => {
          stop(el);
          el.onchange = () => {
            let v = el.value;
            const t = el.dataset.pt;
            if (t === "int") { v = parseInt(v, 10); if (!Number.isFinite(v)) return; }
            else if (t === "float") { v = parseFloat(v); if (!Number.isFinite(v)) return; }
            setPatch(el.dataset.pp, el.dataset.pk, v);
            // A list choice can show or hide other settings (Sparse method).
            if (t === "combo") renderRail();
          };
        });
        $$("[data-pbool]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          setPatch(b.dataset.pbool, b.dataset.pk, !b.classList.contains("on"));
          renderRail();
        });
        scope.querySelector("[data-unload]")?.addEventListener("click", async (e) => {
          e.stopPropagation();
          try {
            const r = await api.fetchApi(`${BASE}/unload`, { timeoutMs: null, method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
            const d = await r.json().catch(() => ({}));
            if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
            setModelStatus(d.status);
          } catch (err) { errorText = "Memory not freed: " + err.message; renderStrip(); }
          renderRail();
        });
        scope.querySelector("[data-refresh]")?.addEventListener("click", async (e) => {
          e.stopPropagation();
          for (const k of Object.keys(SCHEMAS)) delete SCHEMAS[k];
          await loadLists(true);
        });
        // loras
        // ---- the LoRA list with its search ----
        const openPick = (i) => {
          const at = LISTS.loras.indexOf(st.loras[i].name);
          loraPick = { i, q: "", at: at >= 0 && at < PICK_MAX ? at : 0 };
          renderRail();
          scope.querySelector("[data-lfind]")?.focus({ preventScroll: true });
          seePick();
        };
        const closePick = () => {
          const i = loraPick?.i;
          loraPick = null;
          renderRail();
          scope.querySelector(`[data-lname="${i}"]`)?.focus({ preventScroll: true });
        };
        // scroll the list itself, never the column
        const seePick = () => {
          const box = scope.querySelector("[data-lhits]"), el = box?.querySelector(".at");
          if (!el) return;
          const y = el.offsetTop - box.offsetTop;
          if (y < box.scrollTop) box.scrollTop = y;
          else if (y + el.offsetHeight > box.scrollTop + box.clientHeight) box.scrollTop = y + el.offsetHeight - box.clientHeight;
        };
        const takePick = (name) => {
          const { i } = loraPick;
          if (st.loras[i].name !== name) { st.loras[i].name = name; delete loraNotes[i]; }
          closePick();
        };
        const paintPick = () => {
          const box = scope.querySelector("[data-lhits]");
          if (!box) return;
          box.innerHTML = loraRows();
          seePick();
        };
        $$("[data-lfind]").forEach((el) => {
          stop(el);
          el.oninput = () => { loraPick.q = el.value; loraPick.at = 0; paintPick(); };
          el.addEventListener("keydown", (e) => {
            e.stopPropagation();
            const hits = loraHits().slice(0, PICK_MAX);
            if (enter(e)) { e.preventDefault(); if (hits[loraPick.at]) takePick(hits[loraPick.at]); }
            else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
              e.preventDefault();
              loraPick.at = Math.max(0, Math.min(hits.length - 1, loraPick.at + (e.key === "ArrowDown" ? 1 : -1)));
              paintPick();
            }
          });
        });
        $$("[data-lhits]").forEach((box) => box.onclick = (e) => {
          e.stopPropagation();
          const b = e.target.closest("[data-lhit]");
          if (b) takePick(b.dataset.lhit);
        });
        scope.querySelector("[data-ladd]")?.addEventListener("click", (e) => {
          e.stopPropagation();
          st.loras = [...(st.loras || []), { name: "", strength_model: 1.0, strength_clip: 1.0, enabled: true, trigger_words: "" }];
          openPick(st.loras.length - 1);
        });
        $$("[data-ldel]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation(); st.loras = st.loras.filter((_, i) => i !== +b.dataset.ldel); loraPick = null;
          for (const k of Object.keys(loraNotes)) delete loraNotes[k];
          renderRail();
        });
        $$("[data-lon]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation(); const l = st.loras[+b.dataset.lon]; l.enabled = l.enabled === false; renderRail();
        });
        $$("[data-lname]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          const i = +b.dataset.lname;
          if (loraPick?.i === i) closePick(); else openPick(i);
        });
        $$("[data-lstr]").forEach((el) => {
          stop(el);
          const h = () => { let v = parseFloat(el.value); if (!Number.isFinite(v)) v = 0;
                            const l = st.loras[+el.dataset.lstr]; l.strength_model = v; l.strength_clip = v; };
          el.oninput = h; el.onchange = h;
        });
        $$("[data-ltrig]").forEach((el) => {
          stop(el);
          el.oninput = () => { st.loras[+el.dataset.ltrig].trigger_words = el.value; };
          el.addEventListener("keydown", (e) => e.stopPropagation());
        });
        $$("[data-lcivit]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation(); civitai(+b.dataset.lcivit);
        });
        $$("[data-lgrip]").forEach((g) => {
          const row = g.closest(".nx-lora");
          g.addEventListener("dragstart", (e) => {
            e.stopPropagation();
            e.dataTransfer.effectAllowed = "move";
            e.dataTransfer.setData("text/x-nexus-lora", g.dataset.lgrip);
          });
          g.addEventListener("dragend", () => $$(".drop-above,.drop-below").forEach((el) => el.classList.remove("drop-above", "drop-below")));
          row.addEventListener("dragover", (e) => {
            if (!Array.from(e.dataTransfer?.types || []).includes("text/x-nexus-lora")) return;
            e.preventDefault(); e.stopPropagation();
            const r = row.getBoundingClientRect(), above = e.clientY - r.top < r.height / 2;
            row.classList.toggle("drop-above", above); row.classList.toggle("drop-below", !above);
          });
          row.addEventListener("dragleave", (e) => {
            if (e.relatedTarget && row.contains(e.relatedTarget)) return;
            row.classList.remove("drop-above", "drop-below");
          });
          row.addEventListener("drop", (e) => {
            const from = parseInt(e.dataTransfer.getData("text/x-nexus-lora"), 10);
            if (!Number.isFinite(from)) return;
            e.preventDefault(); e.stopPropagation();
            const r = row.getBoundingClientRect(), above = e.clientY - r.top < r.height / 2;
            const target = +row.dataset.lrow;
            let at = above ? target : target + 1;
            if (from < at) at -= 1;
            if (from === at) { renderRail(); return; }
            const arr = st.loras.slice(); const [m] = arr.splice(from, 1); arr.splice(at, 0, m);
            st.loras = arr; loraPick = null;
            for (const k of Object.keys(loraNotes)) delete loraNotes[k];
            renderRail();
          });
        });
        // presets
        const pn = scope.querySelector("[data-pname]");
        if (pn) {
          stop(pn);
          pn.oninput = () => {
            presetName = pn.value;
            const hit = presets.find((p) => p.name === presetName.trim());
            const btn = scope.querySelector("[data-psave]");
            if (btn) btn.textContent = hit ? "Update" : "Save";
            scope.querySelectorAll("[data-ppick]").forEach((el) =>
              el.parentElement.classList.toggle("on", !!hit && el.dataset.ppick === hit.id));
          };
          pn.addEventListener("keydown", (e) => { e.stopPropagation(); if (enter(e)) savePreset(); });
        }
        scope.querySelector("[data-psave]")?.addEventListener("click", (e) => { e.stopPropagation(); savePreset(); });
        $$("[data-pload]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); loadPreset(b.dataset.pload); });
        $$("[data-ppick]").forEach((el) => el.onclick = (e) => {
          e.stopPropagation();
          const p = presets.find((x) => x.id === el.dataset.ppick);
          if (!p) return;
          presetName = p.name; confirmDel = null; renderRail();
          const inp = scope.querySelector("[data-pname]");
          if (inp) { inp.focus(); inp.setSelectionRange(inp.value.length, inp.value.length); }
        });
        $$("[data-pup]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); movePreset(b.dataset.pup, -1); });
        $$("[data-pdown]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); movePreset(b.dataset.pdown, 1); });
        $$("[data-pren]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); renaming = b.dataset.pren; confirmDel = null; renderRail();
          scope.querySelector("[data-rename-in]")?.focus(); });
        $$("[data-rename-cancel]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); renaming = null; renderRail(); });
        $$("[data-rename-in]").forEach((el) => {
          stop(el);
          el.addEventListener("keydown", (e) => {
            e.stopPropagation();
            if (enter(e)) renamePreset(el.dataset.renameIn, el.value);
            if (e.key === "Escape" && !e.isComposing) { renaming = null; renderRail(); }
          });
        });
        $$("[data-rename-ok]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          const inp = scope.querySelector(`[data-rename-in="${b.dataset.renameOk}"]`);
          renamePreset(b.dataset.renameOk, inp ? inp.value : "");
        });
        $$("[data-pdel]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          const id = b.dataset.pdel;
          if (confirmDel === id) deletePreset(id);
          else {
            confirmDel = id; renderRail();
            setTimeout(() => { if (confirmDel === id) { confirmDel = null; renderRail(); } }, 4000);
          }
        });
        // appearance
        $$("[data-look2]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); themeEd = null; setPrefs({ look: b.dataset.look2 }); });
        bindLooks();
        const fr = scope.querySelector("[data-fontrange]");
        if (fr) { stop(fr); fr.onchange = () => setPrefs({ [fontKey()]: +fr.value }); }
        // Typing in any field must not reach ComfyUI's canvas shortcuts.
        $$("input,select").forEach((el) => el.addEventListener("keydown", (e) => {
          if ((e.ctrlKey || e.metaKey) && (e.key === "k" || e.key === "K")) return;
          e.stopPropagation();
        }));
      };

      // references
      const viewURL = (name, type = "input") => {
        const i = name.lastIndexOf("/");
        const q = new URLSearchParams({ filename: i >= 0 ? name.slice(i + 1) : name,
                                        subfolder: i >= 0 ? name.slice(0, i) : "", type });
        return api.apiURL(`/view?${q.toString()}`);
      };
      // what a tile shows: a small copy, or a video's first frame. The browser
      // unpacks a full-size file whole to draw it, and dragging stutters.
      const thumbBg = (name) => `background-image:url('${esc(api.apiURL(`${BASE}/thumb?${new URLSearchParams({ name })}`))}')`;
      const leaf = (n) => String(n || "").split("/").pop();
      const upload = async (file) => {
        const body = new FormData();
        body.append("image", file, file.name);
        // no overwrite: ComfyUI reuses an identical file and renames a
        // different one with the same name (every pasted picture is
        // image.png), then answers with the name it used
        const r = await api.fetchApi("/upload/image", { timeoutMs: null, method: "POST", body });
        const d = await r.json();
        if (!r.ok || !d.name) throw new Error(d.error || `upload failed (HTTP ${r.status})`);
        return d.subfolder ? `${d.subfolder}/${d.name}` : d.name;
      };
      // What a drop carries, as files. A frame dragged out of a Nexus player
      // arrives as a file in some browsers only: Chromium drops the file
      // once text is added beside it, so the frame also comes as a PNG
      // data address and as a same-origin link to it. Files first, then
      // the frame's PNG, then the link, fetched from this server.
      const dropFiles = async (dt) => {
        const files = Array.from(dt?.files || []);
        if (files.length) return files;
        // read now: a drop's data is gone once the handler first waits
        let data = "", uriText = "";
        try { data = dt?.getData?.("application/x-oasis-frame") || ""; } catch { /* */ }
        try { uriText = dt?.getData?.("text/uri-list") || ""; } catch { /* */ }
        const stamp = () => `frame_${Date.now()}.png`;
        try {
          if (data.startsWith("data:image/")) {
            // decoded here, not fetched: a page may refuse data: fetches
            const [head, b64] = data.split(",", 2);
            const bin = atob(b64 || "");
            const arr = new Uint8Array(bin.length);
            for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
            const type = (head.match(/^data:([^;,]+)/) || [])[1] || "image/png";
            return [new File([arr], stamp(), { type })];
          }
        } catch { /* fall through to the link */ }
        try {
          const uri = String(uriText).split(/\r?\n/).find((l) => l && !l.startsWith("#"));
          if (uri && new URL(uri, window.location.href).origin === window.location.origin) {
            const r = await fetch(uri);
            if (r.ok) {
              const b = await r.blob();
              const name = new URL(uri, window.location.href).searchParams.get("filename") || stamp();
              return [new File([b], name, { type: b.type || "image/png" })];
            }
          }
        } catch { /* nothing usable */ }
        return [];
      };
      const AUDIO_RE = /\.(wav|mp3|flac|ogg|opus|m4a|aac)$/i;
      const VIDEO_RE = /\.(mp4|webm|mkv|mov|m4v|avi)$/i;
      const KIND_OF = (f) => f.type.startsWith("image/") ? "ref_images"
        : f.type.startsWith("video/") || /\.(mp4|webm|mkv|mov|m4v|avi|gif)$/i.test(f.name) ? "ref_videos"
        : f.type.startsWith("audio/") || /\.(wav|mp3|flac|ogg|m4a|aac)$/i.test(f.name) ? "ref_audios" : null;
      const LIMIT = (k) => ((SPEC.refs || {}).limits || { images: 9, videos: 3, audios: 3 })[k.replace("ref_", "")];
      const addRefFiles = async (files, only) => {
        for (const f of files) {
          let k = only || KIND_OF(f);
          // a video dropped on the sound list is used for its sound
          if (only === "ref_audios" && !(f.type.startsWith("audio/") || f.type.startsWith("video/") || VIDEO_RE.test(f.name) || /\.(wav|mp3|flac|ogg|m4a|aac)$/i.test(f.name))) k = null;
          if (only === "ref_videos" && !(f.type.startsWith("video/") || VIDEO_RE.test(f.name))) k = null;
          if (only === "ref_images" && !f.type.startsWith("image/")) k = null;
          if (!k) continue;
          if ((st[k] || []).length >= LIMIT(k)) continue;
          try {
            const name = await upload(f);
            st[k] = [...(st[k] || []), k === "ref_videos" ? { name, use_audio: true } : { name }];
          } catch (err) { errorText = "Upload failed: " + err.message; renderStrip(); }
        }
        renderRefs();
      };
      // The file menu (h3_file_menu.js). names gets files already in the
      // input folder, files gets ones to upload.
      let closeMenu = null;
      const pick = (kind, title, max, accept, names, files) => {
        if (max < 1) return;
        const when = (fn) => (got) => { if (!removed) fn(got); };
        closeMenu = openFileMenu({ kind, title, max, accept, from: root, names: when(names), files: when(files) });
      };
      // Only references that are on are sent, numbered 1, 2, 3 in the order
      // shown, so a tile's label is its number among the ones that are on.
      const refOn = (it) => !!it && it.enabled !== false;
      const refNo = (k, i) => (st[k] || []).slice(0, i + 1).filter(refOn).length + (k === "ref_audios" ? soundtracks() : 0);
      // H3 counts the videos' own sound before the sound files, so whether a
      // video has any decides the numbers. Asked once a file; until the
      // answer is here a video counts as having sound.
      const heard = new Map();
      const hasSound = (name) => {
        if (!heard.has(name)) {
          heard.set(name, true);
          api.fetchApi(`${BASE}/has_sound?name=${encodeURIComponent(name)}`, { timeoutMs: null })
            .then((r) => r.json()).then((d) => {
              if (removed || d?.sound !== false) return;
              heard.set(name, false);
              renderRefs();
            }).catch(() => { heard.delete(name); });
        }
        return heard.get(name);
      };
      const videoHeard = (it) => refOn(it) && it.use_audio !== false && hasSound(typeof it === "string" ? it : it.name);
      const soundtracks = (upTo = Infinity) => (st.ref_videos || []).slice(0, upTo).filter(videoHeard).length;
      // ---- the chain's saved voices (nexus_voices.py) ----
      let voices = [], voicesOf = "", voiceMsg = "", voiceSure = "", voiceHTML = "";
      const voiceSound = new Audio();
      let voicePlaying = "";
      const setVoices = (d) => {
        const list = Array.isArray(d?.voices) ? d.voices : [];
        if (d.chain === voicesOf && JSON.stringify(list) === JSON.stringify(voices)) return;
        if (d.chain !== voicesOf || !list.some((v) => v.id === voicePlaying)) voiceSound.pause();
        voices = list; voicesOf = d.chain;
        paintVoices();
      };
      // each voice's number in H3, or why it has none
      const voiceTags = () => {
        const mine = (st.ref_audios || []).filter(refOn).length, room = Math.max(0, LIMIT("ref_audios") - mine);
        let k = 0;
        return new Map(voices.map((v) => {
          if (!v.on) return [v.id, ["off", "Off: not sent. Switch it on to use it."]];
          if (st.song) return [v.id, ["not used", "The audio track is the whole sound of these clips, so there is no voice to follow."]];
          if (storyOn()) {
            if (!room) return [v.id, ["no room", `H3 takes ${LIMIT("ref_audios")} sounds, and yours above use them all. Switch one off to make room.`]];
            const words = (s) => s.toLowerCase().split(/[^\p{L}\p{N}']+/u).filter(Boolean), mine = words(v.name);
            const known = !cast.length || cast.some((n) => { const w = words(n); return w.every((x) => mine.includes(x)) || mine.every((x) => w.includes(x)); });
            return [v.id, known ? ["ready", `Story uses it in the clips where ${v.name} speaks. Each clip's card says which voices it has.`]
              : ["no match", `Nobody in the story's plan is called ${v.name}. Rename it to one of: ${cast.join(", ")}.`]];
          }
          if (k >= room) return [v.id, ["no room", `H3 takes ${LIMIT("ref_audios")} sounds, and yours above come first. Switch one off to make room.`]];
          k++;
          return [v.id, [`Audio ${soundtracks() + mine + k}`, "Its number in the prompt. Enhance uses it by itself. H3 hears it even when your prompt doesn't name it, so switch it off when they don't speak."]];
        }));
      };
      const voicesBlock = () => {
        const tags = voiceTags(), on = voices.filter((v) => v.on).length;
        const rows = voices.map((v) => {
          const [tag, why] = tags.get(v.id);
          return `<div class="nx-voice${v.on ? "" : " off"}" title="${esc(`${v.from ? `From ${v.from}. ` : ""}${v.seconds} seconds.`)}">
            <button class="nx-mini-sw${v.on ? " on" : ""}" data-von="${esc(v.id)}" aria-pressed="${v.on}" title="${v.on ? "On. Click to switch off." : "Off: not sent. Click to switch on."}"><span class="nx-track"><span class="nx-knob"></span></span></button>
            <button class="nx-btn sm" data-vplay="${esc(v.id)}">${voicePlaying === v.id ? "Stop" : "Play"}</button>
            <input class="nx-in" data-vname="${esc(v.id)}" value="${esc(v.name)}" maxlength="60" spellcheck="false" aria-label="Name" title="Whose voice it is. Use the name from your prompt."/>
            <span class="nx-reftag" title="${esc(why)}">${esc(tag)}</span>
            <button class="nx-x" data-vdel="${esc(v.id)}" aria-label="Delete voice" title="${voiceSure === v.id ? "Click again to delete this voice" : "Delete this voice"}"${voiceSure === v.id ? ` style="color:var(--warn)"` : ""}>${voiceSure === v.id ? "?" : ICON.x}</button>
          </div>`;
        }).join("");
        const note = voices.length ? "" : "None yet. Play a clip where someone speaks and press <b>Voice</b> under the player. Later clips then keep that voice.";
        return `<span class="nx-lbl">Voices of this chain <span style="margin-left:auto;font-family:var(--mono)">${on} on</span></span>
          ${rows}${note ? `<span class="nx-note">${note}</span>` : ""}${voiceMsg ? `<span class="nx-msg err">${esc(voiceMsg)}</span>` : ""}`;
      };
      const paintVoices = () => {
        const box = refsBox.querySelector("[data-voices]");
        if (!box) return;
        const html = st.mode === "ref" ? voicesBlock()
          : voices.length ? `<span class="nx-note">This chain has ${voices.length} saved voice${voices.length > 1 ? "s" : ""}. H3 only takes voices in Reference mode.</span>` : "";
        if (html === voiceHTML && box.childElementCount) return;    // never under your cursor for nothing
        voiceHTML = html;
        box.innerHTML = html;
        box.hidden = !html;
        const ask = async (path, payload) => {
          const chain = voicesOf;
          voiceMsg = "";
          try { const d = await post(path, { chain, ...payload }); if (chain === voicesOf) setVoices(d); }
          catch (e) { voiceMsg = e.message; voiceHTML = ""; }
          paintVoices();
        };
        box.querySelectorAll("[data-von]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation(); ask("/voices/edit", { id: b.dataset.von, on: b.getAttribute("aria-pressed") !== "true" });
        });
        box.querySelectorAll("[data-vname]").forEach((el) => {
          stop(el);
          el.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") el.blur(); });
          el.onchange = () => ask("/voices/edit", { id: el.dataset.vname, name: el.value });
        });
        box.querySelectorAll("[data-vplay]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          const v = voices.find((x) => x.id === b.dataset.vplay);
          if (voicePlaying === v?.id) { voiceSound.pause(); return; }
          if (!v) return;
          voicePlaying = v.id;
          voiceSound.src = api.apiURL(`/view?${new URLSearchParams(v.play)}`);
          voiceSound.play().catch(() => { voicePlaying = ""; paintVoices(); });
          paintVoices();
        });
        box.querySelectorAll("[data-vdel]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          const id = b.dataset.vdel;
          if (voiceSure === id) { voiceSure = ""; ask("/voices/delete", { id }); return; }
          voiceSure = id; paintVoices();
          setTimeout(() => { if (!removed && voiceSure === id) { voiceSure = ""; paintVoices(); } }, 4000);
        });
      };
      hooks.voices = paintVoices;
      for (const ev of ["pause", "ended", "error"]) voiceSound.addEventListener(ev, () => { voicePlaying = ""; if (!removed) paintVoices(); });
      let closeVoice = null;
      const saveVoice = (e, range) => {
        if (closeVoice) return;
        const chain = chainName();
        const from = e.kind === "take" ? `clip ${e.clip}, take ${e.take}` : e.filename;
        low.player.video.pause();
        const shut = openVoiceSaver({
          root, host: overlayHost(), title: `From ${from}, for the chain ${chain}`, range,
          voices: voicesOf === chain ? voices : [],
          names: storyOn() ? cast : [],
          url: (f) => api.apiURL(`/view?${new URLSearchParams(f)}`),
          read: async () => {
            const r = await api.fetchApi(`${BASE}/voices/wave?${new URLSearchParams({ filename: e.filename, subfolder: e.subfolder || "" })}`, { timeoutMs: null });
            const d = await r.json().catch(() => ({}));
            if (!r.ok || d.error) throw new Error(d.error || `HTTP ${r.status}`);
            return d;
          },
          save: async (v) => {
            const d = await post("/voices/save", { ...v, chain, filename: e.filename, subfolder: e.subfolder || "", from });
            if (chain === chainName()) { voiceMsg = ""; setVoices(d); if (st.mode === "ref") { open.midtab = "refs"; renderTabs(); } }
          },
          closed: () => { closeVoice = null; overlays.delete(shut); },
        });
        closeVoice = shut;
        overlays.add(shut);
      };
      const refItems = (k, tag) => (st[k] || []).map((it, i) => {
        const name = typeof it === "string" ? it : it.name;
        const on = refOn(it);
        const isVid = k === "ref_videos" || (k === "ref_audios" && VIDEO_RE.test(name));
        const thumb = k === "ref_images"
          ? `<div class="nx-thumb" data-peek="${esc(name)}" data-kind="image" style="${thumbBg(name)}" title="${esc(name)}\nClick to look closer"></div>`
          : isVid
            ? `<div class="nx-thumb" data-peek="${esc(name)}" data-kind="video" style="${thumbBg(name)}" title="${esc(name)}\nClick to look closer"></div>`
            : `<div class="nx-thumb" data-peek="${esc(name)}" data-kind="audio" title="${esc(name)}\nClick to listen"><span class="nx-aud">${ICON.sound || "♪"}<span>${esc(leaf(name))}</span></span></div>`;
        const snd = k === "ref_videos"
          ? `<button class="nx-sound${videoHeard(it) || !on ? "" : " off"}" data-refsnd="${i}" title="${it.use_audio !== false && !hasSound(name) ? "This video has no sound" : "Use this video's own sound"}">${videoHeard(it) ? `Audio ${soundtracks(i + 1)}` : "sound"}</button>` : "";
        const only = k === "ref_audios" && isVid ? `<span class="nx-note" style="font-size:.7em">sound only</span>` : "";
        // what the picture is for: its subject's looks, the whole scene, or
        // left for Describe to judge. Click to cycle.
        const role = k === "ref_images" ? (REF_ROLES[it.role] || REF_ROLES.auto) : null;
        const roleBtn = role ? `<button class="nx-role${it.role ? " set" : ""}" data-refrole="${i}" title="${esc(role.tip)} Click to change.">${role.label}</button>` : "";
        return `<div class="nx-ref${on ? "" : " off"}" draggable="true" data-refrow="${k}" data-i="${i}" title="Drag to change the order">${thumb}${snd}${roleBtn}${only}
          <button class="nx-mini-sw${on ? " on" : ""}" data-refon="${k}" data-i="${i}" aria-pressed="${on}" title="${on ? "On: sent to H3. Click to switch off." : "Off: not sent. Click to switch on."}"><span class="nx-track"><span class="nx-knob"></span></span></button>
          <button class="nx-x" data-refdel="${k}" data-i="${i}" aria-label="Remove">${ICON.x}</button>
          <span class="nx-reftag">${on ? `${tag} ${refNo(k, i)}` : "off"}</span></div>`;
      }).join("");
      const refGroup = (k, label, tag, accept) => {
        const n = (st[k] || []).length, max = LIMIT(k), on = (st[k] || []).filter(refOn).length;
        return `<div class="nx-field"><span class="nx-lbl">${label} <span style="margin-left:auto;font-family:var(--mono)" title="On, and loaded out of the most there can be">${on} on · ${n} / ${max}</span></span>
          <div class="nx-reflist" data-refdrop="${k}">${refItems(k, tag)}
            ${n >= max ? "" : `<button class="nx-add" data-refadd="${k}" data-accept="${accept}">+ Add</button>`}</div></div>`;
      };
      const refmodRows = () => {
        const ready = LISTS.refmods_ready;
        if (!ready) return `<div class="nx-note">RefMods need the MiniMax H3 RefMod pack (ComfyUI-MiniMaxH3Mod). It is not installed.</div>`;
        const rows = (st.refmods || []).map((r, i) => `
          <div class="nx-rm${r.enabled === false ? " off" : ""}">
            <button class="nx-mini-sw${r.enabled === false ? "" : " on"}" data-rmon="${i}" aria-pressed="${r.enabled !== false}" title="${r.enabled === false ? "Off: not used. Click to switch on." : "On. Click to switch off."}"><span class="nx-track"><span class="nx-knob"></span></span></button>
            <select class="nx-sel" data-rmname="${i}">${optList(LISTS.refmods, r.name || "", "Pick a RefMod")}</select>
            <input class="nx-in num" type="number" data-rmstr="${i}" value="${esc(r.strength ?? 1)}" min="0" max="1" step="0.05" title="Strength, 0 to 1"/>
            <input class="nx-in num" type="number" data-rmcop="${i}" value="${esc(r.copies ?? 1)}" min="1" max="${(SPEC.refs || {}).refmod_copies_max || 10}" step="1" title="Copies. More is stronger, and slower."/>
            <button class="nx-x" data-rmdel="${i}" aria-label="Remove RefMod">${ICON.x}</button>
          </div>${hooks.rmDesc(r, i)}`).join("");
        const max = (SPEC.refs || {}).refmod_slots || 8;
        const head = rows ? `<div class="nx-rm nx-lbl"><span style="width:calc(var(--fs) * 2.1538)"></span><span style="flex:1">RefMod</span><span style="width:60px;text-align:center">Strength</span><span style="width:60px;text-align:center">Copies</span><span style="width:28px"></span></div>` : "";
        return `${head}${rows || `<div class="nx-note">No RefMods. Each one has a strength (0 to 1) and copies.</div>`}
          <button class="nx-btn sm" data-rmadd style="align-self:flex-start"${(st.refmods || []).length >= max ? " disabled" : ""}>+ RefMod</button>`;
      };
      const frameSlot = (k, label) => {
        const name = st[k];
        const dim = k === "start_image" && holding();
        return `<div class="nx-slot${dim ? " dim" : ""}">
          <div class="nx-thumb" data-slot="${k}" tabindex="0" title="Click to pick, or drop or paste a picture"${name ? ` style="${thumbBg(name)}"` : ""}>${name ? "" : label}</div>
          <div class="nx-field" style="flex:1"><b style="font-size:.9em">${label}</b>
            <span class="nx-note">${name ? esc(leaf(name)) : "None"}${dim ? " · not used while continuing a chain" : ""}</span>
            ${name ? `<div class="nx-row"><button class="nx-btn sm" data-peek="${esc(name)}" data-kind="image">View</button><button class="nx-btn sm" data-slotclear="${k}">Remove</button></div>` : ""}</div>
        </div>`;
      };
      // the short side of reference pictures, in H3's steps of 32
      const refPx = (v, was) => { const n = parseFloat(v); return Number.isFinite(n) ? Math.min(2048, Math.max(256, Math.round(n / 32) * 32)) : was; };
      const renderRefs = () => {
        storyPoke();
        const title = work.querySelector("[data-refs-title]"), sub = work.querySelector("[data-refs-sub]");
        if (st.mode === "ref") {
          title.textContent = "References";
          sub.textContent = "Name them in the prompt as Picture 1, Video 1, Audio 1";
          refsBox.innerHTML = `
            ${refGroup("ref_images", "Pictures", "Picture", "image/*")}
            ${refGroup("ref_videos", "Video", "Video", "video/*")}
            ${st.video_track ? `<span class="nx-note">The <b>video track</b> is Video ${trackNo()}: ${esc(leaf(st.video_track))}</span>` : ""}
            ${refGroup("ref_audios", "Sound (a video gives its sound)", "Audio", "audio/*,video/*")}
            <div class="nx-field" data-voices></div>
            <div class="nx-field"><span class="nx-lbl">Reference size</span>
              <div class="nx-seg full">${[["match", "Match", "References are sized to match the clip"], ["size", "Size", "Pick how big reference pictures may be: larger is sharper, but slower"], ["max", "Max", "References at the largest size, up to 2048 on the short side: sharpest, and much slower"]].map(([v, l, t]) =>
                `<button data-refsize="${v}" class="${st.ref_image_size === v ? "on" : ""}" title="${t}">${l}</button>`).join("")}</div></div>
            ${st.ref_image_size === "size" ? `${numField("Short side (px)", "data-refpx", st.ref_image_px, 32, 256, 2048, "Pictures are shrunk to this on their short side, with their shape kept. Smaller ones aren't enlarged. As a rough guide, on a small clip each widescreen picture adds about 5% to the work at 768, 8% at 1024, 18% at 1536 and 32% at 2048.")}
            <span class="nx-note">For reference pictures, not videos. Bigger keeps more detail, but every step takes longer.</span>` : ""}
            ${hooks.notesBlock()}
            <div class="nx-sub-head">RefMods</div>
            ${refmodRows()}`;
        } else if (st.mode === "i2v") {
          title.textContent = "First / last frame";
          sub.textContent = "One or both";
          refsBox.innerHTML = frameSlot("start_image", "First frame") + frameSlot("end_image", "Last frame") + hooks.notesBlock() + `<div class="nx-field" data-voices hidden></div>`;
        } else {
          title.textContent = "References";
          sub.textContent = "";
          refsBox.innerHTML = `<div class="nx-ph">Text mode makes the clip from the prompt alone. Switch to First / Last or Reference to add pictures, video, sound or RefMods.</div><div class="nx-field" data-voices hidden></div>`;
        }
        bindRefs();
        paintTrack();
        voiceHTML = "";
        paintVoices();
        hooks.bindNotes();
        hooks.renderEnh();
        renderTabs();
        stepperize(refsBox);
      };
      // pop-ups this panel opened, closed when the node goes away
      const overlays = new Set();
      // a closer look at a reference: picture, video or sound
      const peek = (name, kind) => {
        const o = document.createElement("div");
        o.className = "nv-lightbox";
        o.setAttribute("role", "dialog");
        const url = viewURL(name);
        o.innerHTML = kind === "image" ? `<img src="${esc(url)}" alt="" style="max-width:94vw;max-height:90vh;object-fit:contain"/>`
          : kind === "video" ? `<video src="${esc(url)}" controls autoplay loop playsinline style="max-width:94vw;max-height:88vh"></video>`
          : `<audio src="${esc(url)}" controls autoplay style="width:min(560px,90vw)"></audio>`;
        o.insertAdjacentHTML("beforeend", `<div class="nv-hint">${esc(leaf(name))} · click outside or Esc to close</div>`);
        const close = () => { o.querySelectorAll("video,audio").forEach((m) => { try { m.pause(); } catch { /* */ } }); o.remove(); window.removeEventListener("keydown", key, true); overlays.delete(close); };
        overlays.add(close);
        const key = (ev) => { if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); close(); } };
        window.addEventListener("keydown", key, true);
        o.addEventListener("click", (ev) => { if (ev.target === o) close(); });
        o.addEventListener("pointerdown", (ev) => ev.stopPropagation());
        overlayHost().appendChild(o);
      };
      const bindRefs = () => {
        const $$ = (sel) => refsBox.querySelectorAll(sel);
        $$("[data-refadd]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          const k = b.dataset.refadd, room = LIMIT(k) - (st[k] || []).length;
          pick({ ref_images: "image", ref_videos: "video", ref_audios: "audio" }[k],
            { ref_images: "Add picture references", ref_videos: "Add video references", ref_audios: "Add sound references" }[k],
            room, b.dataset.accept, (names) => {
              names.slice(0, LIMIT(k) - (st[k] || []).length).forEach((name) => {
                st[k] = [...(st[k] || []), k === "ref_videos" ? { name, use_audio: true } : { name }];
              });
              renderRefs();
            }, (files) => addRefFiles(files, k));
        });
        $$("[data-refdel]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation(); const k = b.dataset.refdel;
          st[k] = (st[k] || []).filter((_, i) => i !== +b.dataset.i); renderRefs();
        });
        $$("[data-refon]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          const k = b.dataset.refon, i = +b.dataset.i;
          st[k] = (st[k] || []).map((it, j) => (j === i ? { ...(typeof it === "string" ? { name: it } : it), enabled: !refOn(it) } : it));
          renderRefs();
        });
        $$("[data-rmon]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          const r = st.refmods[+b.dataset.rmon];
          if (r) r.enabled = r.enabled === false;
          renderRefs();
        });
        // drag a tile to a new place in its own group (pictures, videos or sounds)
        const REF_DRAG = "text/x-nexus-ref";
        $$("[data-refrow]").forEach((tile) => {
          const k = tile.dataset.refrow, i = +tile.dataset.i;
          const side = (e) => { const r = tile.getBoundingClientRect(); return e.clientX - r.left < r.width / 2 ? "before" : "after"; };
          const clear = () => refsBox.querySelectorAll(".drop-before,.drop-after").forEach((x) => x.classList.remove("drop-before", "drop-after"));
          tile.addEventListener("dragstart", (e) => {
            e.stopPropagation();
            e.dataTransfer.effectAllowed = "move";
            e.dataTransfer.setData(REF_DRAG, `${k}|${i}`);
            tile.classList.add("nx-dragging");
          });
          tile.addEventListener("dragend", () => { tile.classList.remove("nx-dragging"); clear(); });
          tile.addEventListener("dragover", (e) => {
            if (!Array.from(e.dataTransfer?.types || []).includes(REF_DRAG)) return;
            e.preventDefault(); e.stopPropagation();
            clear(); tile.classList.add(side(e) === "before" ? "drop-before" : "drop-after");
          });
          tile.addEventListener("drop", (e) => {
            const [fk, fi] = String(e.dataTransfer?.getData(REF_DRAG) || "").split("|");
            if (!fk) return;
            e.preventDefault(); e.stopPropagation(); clear();
            if (fk !== k) return;                  // only within its own group
            const from = +fi;
            let to = side(e) === "before" ? i : i + 1;
            if (from < to) to -= 1;
            if (from === to) return;
            const arr = (st[k] || []).slice();
            const [m] = arr.splice(from, 1); arr.splice(to, 0, m);
            st[k] = arr;
            renderRefs();
          });
        });
        $$("[data-refrole]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          const it = st.ref_images[+b.dataset.refrole];
          if (!it || typeof it !== "object") return;
          const next = { undefined: "appearance", appearance: "scene", scene: undefined }[it.role];
          if (next) it.role = next; else delete it.role;
          renderRefs();
        });
        $$("[data-refsnd]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation(); const v = st.ref_videos[+b.dataset.refsnd];
          if (v && typeof v === "object") v.use_audio = v.use_audio === false; renderRefs();
        });
        $$("[data-refsize]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); st.ref_image_size = b.dataset.refsize; renderRefs(); });
        $$("[data-refpx]").forEach((el) => {
          stop(el);
          el.addEventListener("keydown", (e) => e.stopPropagation());
          el.onchange = () => { st.ref_image_px = refPx(el.value, st.ref_image_px); el.value = st.ref_image_px; };
        });
        $$("[data-refdrop]").forEach((el) => {
          el.addEventListener("dragover", (e) => { e.preventDefault(); e.stopPropagation(); });
          el.addEventListener("drop", async (e) => {
            e.preventDefault(); e.stopPropagation();
            const files = await dropFiles(e.dataTransfer);
            if (!files.length) return;
            // dropped on the sound list: a video there is used for its sound
            const list = el.dataset.refdrop;
            addRefFiles(files, list === "ref_audios" ? "ref_audios" : null);
          });
        });
        $$("[data-peek]").forEach((t) => t.onclick = (e) => { e.stopPropagation(); peek(t.dataset.peek, t.dataset.kind); });
        refsBox.querySelector("[data-rmadd]")?.addEventListener("click", (e) => {
          e.stopPropagation(); st.refmods = [...(st.refmods || []), { name: "", strength: 1, copies: 1 }]; renderRefs();
        });
        $$("[data-rmdel]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation(); st.refmods = st.refmods.filter((_, i) => i !== +b.dataset.rmdel); renderRefs();
        });
        $$("[data-rmname]").forEach((el) => { stop(el); el.onchange = () => { st.refmods[+el.dataset.rmname].name = el.value; renderRefs(); }; });
        $$("[data-rmstr]").forEach((el) => { stop(el); el.addEventListener("keydown", (e) => e.stopPropagation());
          el.onchange = () => { let v = parseFloat(el.value); if (!Number.isFinite(v)) v = 1;
            st.refmods[+el.dataset.rmstr].strength = Math.min(1, Math.max(0, v));
            el.value = String(st.refmods[+el.dataset.rmstr].strength); }; });
        $$("[data-rmcop]").forEach((el) => { stop(el); el.addEventListener("keydown", (e) => e.stopPropagation());
          el.onchange = () => { let v = parseInt(el.value, 10); if (!Number.isFinite(v)) v = 1;
            st.refmods[+el.dataset.rmcop].copies = Math.min((SPEC.refs || {}).refmod_copies_max || 10, Math.max(1, v));
            el.value = String(st.refmods[+el.dataset.rmcop].copies); }; });
        $$("[data-slot]").forEach((t) => {
          const k = t.dataset.slot;
          const set = async (files) => {
            const f = files.find((x) => x.type.startsWith("image/"));
            if (!f) return;
            try { st[k] = await upload(f); st[k === "start_image" ? "start_note" : "end_note"] = ""; }
            catch (err) { errorText = "Upload failed: " + err.message; renderStrip(); }
            renderRefs();
          };
          t.onclick = (e) => {
            e.stopPropagation();
            pick("image", k === "start_image" ? "First frame" : "Last frame", 1, "image/*", ([name]) => {
              st[k] = name; st[k === "start_image" ? "start_note" : "end_note"] = "";
              renderRefs();
            }, set);
          };
          t.addEventListener("dragover", (e) => { e.preventDefault(); e.stopPropagation(); t.classList.add("drop"); });
          t.addEventListener("dragleave", () => t.classList.remove("drop"));
          t.addEventListener("drop", async (e) => { e.preventDefault(); e.stopPropagation(); t.classList.remove("drop"); set(await dropFiles(e.dataTransfer)); });
          t.addEventListener("paste", (e) => { e.preventDefault(); e.stopPropagation(); set(Array.from(e.clipboardData?.files || [])); });
        });
        $$("[data-slotclear]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation(); const k = b.dataset.slotclear;
          st[k] = ""; st[k === "start_image" ? "start_note" : "end_note"] = ""; renderRefs();
        });
      };

      // CivitAI. This server only hashes the file (a local read); the
      // browser asks CivitAI, the same as opening the site in a tab, so the
      // pack itself never reaches out to the internet.
      const CIVITAI = "https://civitai.com";
      const civitai = async (i) => {
        const l = st.loras[i];
        if (!l || !l.name) return;
        // rows can move or go while CivitAI answers: the note is dropped then
        const note = (text, warn) => { if (st.loras[i] !== l) return; loraNotes[i] = { text, warn }; renderRail(); };
        note("Reading the file. A big LoRA can take a few seconds the first time.");
        let sha;
        try {
          const r = await api.fetchApi(`${BASE}/lora_hash?name=${encodeURIComponent(l.name)}`, { timeoutMs: null });
          const d = await r.json().catch(() => ({}));
          if (!r.ok || !d.sha256) throw new Error(d.error || `HTTP ${r.status}`);
          sha = d.sha256;
        } catch (err) { note("Could not read the file: " + err.message, true); return; }
        const byHash = `${CIVITAI}/api/v1/model-versions/by-hash/${sha}`;
        let data;
        try {
          const r = await fetch(byHash, { credentials: "omit" });
          if (r.status === 404) { note("This file is not on CivitAI. It may be private, merged, or saved again under a new name.", true); return; }
          if (!r.ok) throw new Error(`CivitAI said HTTP ${r.status}`);
          data = await r.json();
        } catch (err) {
          // Offline, or the browser blocked the request. Opening the lookup
          // in a tab still works: it shows the model and version ids.
          window.open(byHash, "_blank", "noopener,noreferrer");
          note("Could not ask CivitAI from here, so the lookup opened in a new tab.", true);
          return;
        }
        if (!data || !data.modelId) { note("CivitAI knows the file but sent no model page.", true); return; }
        window.open(`${CIVITAI}/models/${data.modelId}${data.id ? `?modelVersionId=${data.id}` : ""}`, "_blank", "noopener,noreferrer");
        const words = (data.trainedWords || []).filter(Boolean).join(", ");
        const cur = st.loras[i];
        let msg = `Opened ${(data.model && data.model.name) || "its page"}${data.name ? ` (${data.name})` : ""}.`;
        if (cur && cur.name === l.name && words && !(cur.trigger_words || "").trim()) {
          cur.trigger_words = words;
          msg += " Trigger words filled in from CivitAI.";
        }
        note(msg, false);
      };

      // presets
      const post = async (path, payload) => {
        const r = await api.fetchApi(`${BASE}${path}`, { timeoutMs: null,
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload || {}),
        });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
        return d;
      };

      // ---- the enhancer, captions and system prompts ----
      let LLM = null;               // model files, llama-server, what is loaded, the prompt library
      const LYRICS = " lyrics";     // enhAbout while Time lyrics listens
      const TIMING = "Time lyrics is using the graphics card. Wait for it to finish, or press Stop beside it.";
      let enhBusy = "";             // what the LLM is doing right now
      let enhMsg = "", enhErr = false;
      let enhAbout = "";            // the reference being described, or the last one, by its label
      let llmNow = "", llmTimer = null, llmStopping = false;   // what the server says of it
      const nowText = () => llmStopping ? "Stopping..." : llmNow || enhBusy;
      const nowLine = () => `<div class="nx-msg nx-now"><span data-llmnow>${esc(nowText())}</span><button class="nx-btn sm" data-llmcancel${llmStopping ? " disabled" : ""}>Stop</button></div>`;
      const showNow = () => root.querySelectorAll("[data-llmnow]").forEach((el) => { el.textContent = nowText(); });
      const bindNow = (box) => box.querySelectorAll("[data-llmcancel]").forEach((b) => b.onclick = async (e) => {
        e.stopPropagation();
        llmStopping = true;
        showNow();
        root.querySelectorAll("[data-llmcancel]").forEach((x) => { x.disabled = true; });
        try { await post("/llm/cancel", {}); }
        catch { llmStopping = false; root.querySelectorAll("[data-llmcancel]").forEach((x) => { x.disabled = false; }); showNow(); }
      });
      // asks how it is going until it is done, one question at a time
      const followLLM = () => {
        clearInterval(llmTimer);
        llmNow = ""; llmStopping = false;
        let asking = false;
        const timer = llmTimer = setInterval(async () => {
          if (!enhBusy || removed) { clearInterval(timer); return; }
          if (asking) return;
          asking = true;
          try {
            const r = await api.fetchApi(`${BASE}/llm/now`, { timeoutMs: null });
            const d = await r.json();
            if (timer === llmTimer && enhBusy && d.now) {
              llmNow = `${enhBusy.split(".")[0]} (${d.now})`;
              showNow();
            }
          } catch { /* the next one asks again */ }
          asking = false;
        }, 1000);
      };
      let RMLIB = null;             // RefMod library: name -> {concept, description}
      let confirmSysDel = false;
      const VERSIONS_MAX = 50;      // saved prompts kept for each box
      const BUILT_IN = "Built in";
      const KIND_LABEL = { t2v: "Text", i2v: "First frame", l2v: "Last frame", fl2v: "First and last frame", ref: "Reference", caption: "Describe a picture" };
      // The LLM setup belongs to this computer: shared by every Nexus node,
      // saved with the look settings, never in a workflow or a preset.
      const LC = () => ({ ...LLM_DEFAULTS, ...(PREFS.llm || {}) });
      const setLLM = (k, v) => setPrefs({ llm: { [k]: v } });
      const loadLLM = async () => {
        try {
          const r = await api.fetchApi(`${BASE}/llm`, { timeoutMs: null });
          if (r.ok) LLM = await r.json();
        } catch (e) { console.warn("[Nexus] llm", e); }
        renderEnh();
        if (open.enhancer) renderRail();
      };
      const loadRefmodLib = async () => {
        if (!LISTS.refmods_ready) return;
        try {
          const r = await api.fetchApi("/refmods/library", { timeoutMs: null });
          const d = await r.json();
          RMLIB = {};
          for (const e of (Array.isArray(d) ? d : [])) RMLIB[e.name] = e;
        } catch { RMLIB = {}; }
        if (st.mode === "ref") renderRefs();
      };
      const enhKind = () => st.mode === "ref" ? "ref"
        : st.mode === "i2v" ? (st.start_image && st.end_image ? "fl2v" : st.end_image ? "l2v" : "i2v") : "t2v";
      const libFor = (k) => (LLM && LLM.prompts && LLM.prompts[k]) || [BUILT_IN];
      const sysName = (k) => { const n = (st.sys_prompts || {})[k]; return n && libFor(k).includes(n) ? n : BUILT_IN; };
      const svcOf = (C = LC()) => serviceOf(C);
      const llmReady = () => LC().online ? !!LC()["model_" + svcOf()] && (svcOf() === "other" ? !!LC().service_url : !!LC().api_key_set)
        : LC().own_server ? !!String(LC().url || "").trim() : !!LC().model;
      const canVision = () => llmReady() && (LC().online || LC().own_server || !!LC().mmproj);
      const rendering = () => busy() || !!job || jobs.length > 0;
      const rmInfo = (name) => (RMLIB && name ? RMLIB[name] : null);
      const rmText = (d) => {
        if (!d || !(d.description || "").trim()) return "";
        const c = (d.concept || "").trim();
        return c && c !== "generic" ? `${c}: ${d.description.trim()}` : d.description.trim();
      };
      const refmodInfo = () => (st.refmods || []).filter((r) => r && r.name && r.enabled !== false).map((r) => {
        const d = rmInfo(r.name) || {};
        return { name: r.name, concept: d.concept || "", description: d.description || "" };
      });
      // what can be described: pictures, videos and the two frames; sound only takes a note
      const noteTargets = () => {
        const out = [];
        const obj = (k) => { st[k] = (st[k] || []).map((x) => typeof x === "string" ? { name: x } : x); return st[k]; };
        if (st.mode === "i2v") {
          if (st.start_image) out.push({ label: "First", name: st.start_image, describe: true, role: "first", get: () => st.start_note, set: (t) => { st.start_note = t; } });
          if (st.end_image) out.push({ label: "Last", name: st.end_image, describe: true, role: "last", get: () => st.end_note, set: (t) => { st.end_note = t; } });
        } else if (st.mode === "ref") {
          // only the ones that are on, numbered as they are sent; the notes of
          // the ones that are off are kept for when they are on again
          obj("ref_images").filter(refOn).forEach((it, i) => out.push({ label: `Picture ${i + 1}`, name: it.name, describe: true, role: it.role || "reference", get: () => it.note, set: (t) => { it.note = t; } }));
          obj("ref_videos").filter(refOn).forEach((it, i) => out.push({ label: `Video ${i + 1}`, name: it.name, describe: true, role: "video", get: () => it.note, set: (t) => { it.note = t; } }));
          obj("ref_audios").filter(refOn).forEach((it, i) => out.push({ label: `Audio ${soundtracks() + i + 1}`, name: it.name, describe: false, get: () => it.note, set: (t) => { it.note = t; } }));
        }
        return out;
      };
      const describeWhy = () => rendering() ? "Wait for the render to finish."
        : !llmReady() ? "Set up the LLM under Enhancer first."
        : !canVision() ? "Pick a vision file (mmproj) under Enhancer to describe pictures." : "";
      const notesBlock = () => {
        const t = noteTargets();
        if (!t.length) return "";
        const why = describeWhy(), dis = enhBusy || why ? " disabled" : "";
        const can = t.filter((x) => x.describe);
        return `<div class="nx-sub-head">Notes for the enhancer</div>
          <div class="nx-notes">${t.map((x, i) => `<div class="nx-noterow"><b>${esc(x.label)}</b>
            <div class="nx-tawrap nx-notewrap"><textarea data-note="${i}" spellcheck="true" placeholder="${x.describe ? "What it shows. Describe fills this in." : "What it is: a voice, music, sound effects."}"${open[`ta_note_${x.label}`] ? ` style="height:${open[`ta_note_${x.label}`] | 0}px"` : ""}>${esc(x.get() || "")}</textarea>
            <div class="nx-tagrip sm" data-tagrip="${esc(`note_${x.label}`)}" data-noteta="${i}" role="separator" aria-orientation="horizontal" title="Drag to make the box taller or shorter. Double-click to put it back."></div></div>
            ${x.describe ? `<button class="nx-btn sm" data-describe="${i}"${dis} title="${esc(why || "Have the LLM look at it and describe it")}">Describe</button>` : ""}</div>${enhBusy && enhAbout === x.label ? nowLine()
              : !enhBusy && enhErr && enhAbout === x.label ? `<div class="nx-msg err">${esc(enhMsg)}</div>` : ""}`).join("")}</div>
          ${can.length > 1 ? `<button class="nx-btn sm" data-describeall style="align-self:flex-start"${dis} title="${esc(why || "Describe every picture and video that has no note yet")}">Describe all without a note</button>` : ""}`;
      };
      const bindNotes = () => {
        const t = noteTargets();
        bindNow(refsBox);
        refsBox.querySelectorAll("[data-note]").forEach((el) => {
          el.addEventListener("keydown", (e) => e.stopPropagation());
          el.addEventListener("input", () => { const x = t[+el.dataset.note]; if (x) x.set(el.value); });
        });
        refsBox.querySelectorAll("[data-noteta]").forEach((g) => gripTa(g, refsBox.querySelector(`[data-note="${g.dataset.noteta}"]`), `ta_${g.dataset.tagrip}`));
        refsBox.querySelectorAll("[data-describe]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation(); const x = t[+b.dataset.describe]; if (x) runDescribe([x]);
        });
        refsBox.querySelector("[data-describeall]")?.addEventListener("click", (e) => {
          e.stopPropagation(); runDescribe(t.filter((x) => x.describe && !(x.get() || "").trim()));
        });
        refsBox.querySelectorAll("[data-rmuse]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          const r = (st.refmods || [])[+b.dataset.rmuse];
          const text = rmText(rmInfo(r && r.name));
          if (!text) return;
          const cur = (st.user_prompt || "").trim();
          typed("yours", cur ? `${cur}\n${text}` : text);
          promptTa.value = st.user_prompt;
        });
      };
      const loadNote = () => LC().online || LC().own_server ? "" : " The first time loads the LLM, which can take a minute.";
      const runDescribe = async (targets) => {
        if (enhBusy || rendering()) return false;
        for (const t of targets) {
          enhBusy = `Describing ${t.label === "First" || t.label === "Last" ? `the ${t.label.toLowerCase()} frame` : t.label}.${loadNote()}`;
          enhAbout = t.label;
          enhErr = false; followLLM(); renderEnh(); renderRefs();
          try {
            const original = t.get();
            await flushPrefs();
            const d = await post("/caption", { state: st, name: t.name, role: t.role });
            if (removed) return false;
            const current = noteTargets().find((x) => x.label === t.label && x.name === t.name && x.role === t.role);
            if (!current || current.get() !== original)
              throw new Error("The reference or its note changed. Describe it again.");
            current.set(d.text || "");
            if (d.running && LLM) LLM.running = d.running;
          } catch (e) {
            const stopped = e.message === "Stopped.";
            enhBusy = ""; enhMsg = stopped ? e.message : `${t.label} not described: ${e.message}`; enhErr = !stopped;
            renderEnh(); renderRefs(); return false;
          }
        }
        enhBusy = ""; enhMsg = targets.length ? "Described. Check the notes, then Enhance." : ""; enhErr = false;
        renderEnh(); renderRefs(); if (open.enhancer) renderRail();
        return true;
      };
      const enhanceNow = async () => {
        if (enhBusy || rendering()) return;
        if (!(st.user_prompt || "").trim()) { enhMsg = "Write your idea in Your prompt first."; enhErr = true; renderEnh(); return; }
        if (st.llm_auto_describe !== false && canVision()) {
          const miss = noteTargets().filter((t) => t.describe && !(t.get() || "").trim());
          if (miss.length && !(await runDescribe(miss))) return;
        }
        enhBusy = `Writing the prompt.${loadNote()}`; enhErr = false; enhAbout = ""; followLLM(); renderEnh();
        try {
          await flushPrefs();
          const d = await post("/enhance", { state: { ...st, user_versions: [], enhanced_versions: [] }, refmods: refmodInfo() });
          pvReplace("enh", d.text); st.use_enhanced = true;
          if (d.running && LLM) LLM.running = d.running;
          enhMsg = `Written with the ${d.prompt_name === BUILT_IN ? "built-in" : `"${d.prompt_name}"`} ${KIND_LABEL[d.kind] || ""} system prompt. ${st.prompt_sync ? "Press Save to add it to the list." : "It is what gets rendered now."}`;
          enhErr = false;
          if (d.warning) { enhMsg = d.warning; enhErr = true; }
        } catch (e) { enhMsg = e.message; enhErr = e.message !== "Stopped."; }
        enhBusy = ""; renderEnh(); if (open.enhancer) renderRail();
      };
      // Saved prompts. Each box has its own list; queueing a run or pressing
      // Save adds to it. Past the list sits the draft: what was typed or
      // enhanced and not saved yet. A saved prompt never changes: typing over
      // one starts a new draft. Undo holds the last draft something replaced.
      //
      // Synced to the chain, the list is the clips' prompts in order. So an
      // edit then changes the prompt in its place (undoAt says which one Undo
      // belongs to), there is always an empty place at the end for the next
      // one, and nothing can be deleted. The run gets its clip's prompt from
      // the list (syncText), whichever one the box shows: it can be used to
      // edit a later prompt while the chain runs.
      const PV = {
        yours: { text: "user_prompt", list: "user_versions", at: "user_index", draft: "user_draft", undo: "user_undo", undoAt: "user_undo_at" },
        enh: { text: "enhanced", list: "enhanced_versions", at: "enhanced_index", draft: "enhanced_draft", undo: "enhanced_undo", undoAt: "enhanced_undo_at" },
      };
      const pvTa = (k) => k === "enh" ? enhBox.querySelector("[data-enhta]") : promptTa;
      const onDraft = (p) => st[p.at] >= st[p.list].length;
      const toDraft = (p, text) => { st[p.at] = st[p.list].length; st[p.text] = st[p.draft] = text; };
      const synced = (k) => st.prompt_sync === k;
      let editing = "";            // the saved prompt being edited in place
      const addSaved = (k, text) => {
        const p = PV[k], all = [...st[p.list], text], over = Math.max(0, all.length - VERSIONS_MAX);
        st[p.list] = all.slice(over);
        if (over && synced(k)) st.prompt_sync_at -= over;      // the clips keep their prompts
        if (over) { st[p.undoAt] = Math.max(-1, st[p.undoAt] - over); editing = ""; }
      };
      // where clip n's prompt is in the synced list. Past the end: from the
      // first synced one again, or the last one
      const syncIndex = (n) => {
        const len = st[PV[st.prompt_sync].list].length, first = Math.max(0, Math.min(len - 1, st.prompt_sync_at));
        const i = Math.max(0, st.prompt_sync_at + n - st.prompt_sync_clip);
        if (i < len) return i;
        return st.prompt_sync_end === "loop" ? first + (i - len) % (len - first) : len - 1;
      };
      const syncing = () => !!st.prompt_sync && !storyOn() && st[PV[st.prompt_sync].list].length > 0;
      hooks.syncText = () => syncing() ? st[PV[st.prompt_sync].list][syncIndex(Number(st.clip_index))] : null;
      // saved prompts still to come after clip n
      hooks.promptsLeft = (n) => syncing() && st.prompt_sync_end === "stop"
        ? Math.max(0, st[PV[st.prompt_sync].list].length - 1 - (st.prompt_sync_at + n - st.prompt_sync_clip)) : Infinity;
      // the box follows the clip being made, unless someone is typing in it
      let followed = null;
      hooks.syncFollow = () => {
        const n = Number(st.clip_index);
        if (followed === n || !syncing()) return;
        followed = n;
        const k = st.prompt_sync;
        if (document.activeElement === pvTa(k)) paintPV(k); else pvGo(k, syncIndex(n));
      };
      // Reset: clip 1 gets the first synced prompt, wherever the sync began
      hooks.syncReset = () => { if (st.prompt_sync_clip > 1) st.prompt_sync_clip = 1; followed = null; hooks.syncFollow(); };
      const setSync = (k, on) => {
        const p = PV[k];
        if (on) {
          if (onDraft(p) && st[p.text].trim()) savePrompt(k);
          if (!st[p.list].length) return;
          if (onDraft(p)) pvGo(k, st[p.list].length - 1);
          st.prompt_sync = k; st.prompt_sync_at = st[p.at]; st.prompt_sync_clip = Number(st.clip_index);
          followed = st.prompt_sync_clip;
        } else if (synced(k)) {
          st.prompt_sync = "";
          if (onDraft(p) && !st[p.text].trim()) pvGo(k, st[p.list].length - 1);
        }
        editing = "";
        pvShow("yours"); pvShow("enh");
      };
      const syncBox = (k) => {
        const on = synced(k), p = PV[k], n = Number(st.clip_index);
        const sub = !on ? "Each clip uses the next saved prompt"
          : st.prompt_sync_end === "stop" && hooks.promptsLeft(n - 1) <= 0 ? `No prompt of its own for clip ${n}, so it uses the last one`
          : `Clip ${n} uses prompt ${syncIndex(n) + 1}`;
        return sw("data-pvsync", on, "Sync to chain", sub, !on && !st[p.list].length && !st[p.text].trim())
          + (on ? `<div class="nx-field"><span class="nx-lbl">After the last prompt</span><div class="nx-seg full">${
            [["stop", "Stop", "The chain ends"], ["loop", "Loop", "Start again from the first synced prompt"], ["last", "Repeat last", "Keep using the last prompt until you stop the chain"]]
              .map(([v, l, t]) => `<button data-pvend="${v}" class="${st.prompt_sync_end === v ? "on" : ""}" title="${t}">${l}</button>`).join("")}</div></div>` : "");
      };
      const pvBar = (k) => `<div class="nx-ver" data-pvbar="${k}">
        <input class="nx-in num nx-str" type="number" min="1" step="1" data-pv="${k}" aria-label="Saved prompt" title="Your saved prompts. Every prompt you render is saved here, and Save adds one without a render."/>
        <span data-pvnote></span>
        <div class="nx-pvb"><button class="nx-btn icon sm" data-pvdel aria-label="Delete this prompt" title="Delete this prompt">${ICON.x}</button>
        <button class="nx-btn" data-pvundo>Undo</button>
        <button class="nx-btn" data-pvsave title="Add this prompt to the end of the list">Save</button></div></div>`;
      const paintPV = (k) => {
        const bar = work.querySelector(`[data-pvbar="${k}"]`);
        if (!bar) return;
        const p = PV[k], n = st[p.list].length, draft = onDraft(p), sync = synced(k);
        const total = n + (sync || draft || st[p.draft].trim() ? 1 : 0);
        const num = bar.querySelector("[data-pv]");
        num.max = total; num.value = st[p.at] + 1; num.disabled = total < 2;
        bar.querySelectorAll(".nx-stepb").forEach((b) => { b.disabled = num.disabled; });
        bar.querySelector("[data-pvnote]").textContent = draft && st[p.text].trim() ? `of ${total}, draft` : sync ? (draft ? "new" : `of ${n}`) : `of ${total}`;
        const del = bar.querySelector("[data-pvdel]");
        del.disabled = draft ? !st[p.text].trim() : sync;
        del.title = sync && !draft ? "Turn off Sync to chain to delete a prompt" : "Delete this prompt";
        bar.querySelector("[data-pvsave]").disabled = !st[p.text].trim();
        const undo = bar.querySelector("[data-pvundo]");
        undo.disabled = !st[p.undo].trim() || (sync && st[p.undoAt] !== (draft ? -1 : st[p.at]));
        undo.title = undo.disabled ? "Nothing to bring back yet" : "Bring back the prompt that was replaced or deleted. Press again to switch back.";
        const box = work.querySelector(`[data-pvsyncbox="${k}"]`), html = syncBox(k);
        if (box && box.nxHtml !== html) box.innerHTML = box.nxHtml = html;
      };
      // which prompt a run would use, on the switch and next to Your prompt
      const paintUse = () => {
        const has = !!st.enhanced.trim();
        if (st.prompt_sync) st.use_enhanced = synced("enh");
        else if (!has) st.use_enhanced = false;
        const ys = work.querySelector("[data-yours-sub]");
        if (ys) ys.textContent = st.use_enhanced ? "Your idea" : "Gets rendered";
        const es = enhBox.querySelector("[data-enh-sub]");
        if (es) es.textContent = st.use_enhanced ? "Gets rendered" : es.dataset.enhSub;
        work.querySelector("[data-yourscard]").classList.toggle("used", !st.use_enhanced);
        enhBox.classList.toggle("used", st.use_enhanced);
        // a sync has picked the box already: the switch stays where it is, greyed out
        work.querySelector(".nx-usebar").classList.toggle("locked", !!st.prompt_sync);
        work.querySelectorAll("[data-usee]").forEach((b) => {
          const enh = b.dataset.usee === "1";
          b.classList.toggle("on", enh === st.use_enhanced);
          b.disabled = !!st.prompt_sync || (enh && !has);
          b.title = st.prompt_sync ? "Sync to chain picks the prompt. Turn it off to choose here."
            : b.disabled ? "Enhanced prompt is empty" : "";
        });
      };
      const pvShow = (k) => {
        const ta = pvTa(k), text = st[PV[k].text];
        if (ta && ta.value !== text) ta.value = text;
        paintUse(); paintPV(k);
      };
      const pvGo = (k, i) => {
        const p = PV[k], n = st[p.list].length;
        const last = synced(k) || onDraft(p) || st[p.draft].trim() ? n : n - 1;
        editing = "";
        st[p.at] = Math.max(0, Math.min(last, i));
        st[p.text] = onDraft(p) ? st[p.draft] : st[p.list][st[p.at]];
        pvShow(k);
      };
      const typed = (k, text) => {
        const p = PV[k], at = st[p.at];
        if (synced(k) && !onDraft(p)) {
          if (editing !== `${k} ${at}`) { editing = `${k} ${at}`; st[p.undo] = st[p.list][at]; st[p.undoAt] = at; }
          st[p.text] = text;
          // cleared on the way to retyping it: the clip keeps the old one until then
          if (text.trim()) st[p.list] = st[p.list].map((v, i) => i === at ? text : v);
          paintUse(); paintPV(k);
          return;
        }
        if (!onDraft(p) && st[p.draft].trim()) { st[p.undo] = st[p.draft]; st[p.undoAt] = -1; }
        toDraft(p, text);
        paintUse(); paintPV(k);
      };
      const pvReplace = (k, text) => {
        const p = PV[k], old = st[p.draft].trim() ? st[p.draft] : st[p.text];
        if (old.trim()) { st[p.undo] = old; st[p.undoAt] = -1; }
        toDraft(p, text);
      };
      const pvUndo = (k) => {
        const p = PV[k], back = st[p.undo], at = st[p.at];
        if (!back.trim()) return;
        if (synced(k) && !onDraft(p)) {
          if (st[p.undoAt] !== at) return;
          st[p.undo] = st[p.list][at];
          st[p.list] = st[p.list].map((v, i) => i === at ? back : v);
          st[p.text] = back;
          editing = `${k} ${at}`;
        } else pvReplace(k, back);
        pvShow(k);
      };
      const pvDelete = (k) => {
        const p = PV[k], at = st[p.at];
        if (synced(k) && !onDraft(p)) return;
        if (st[p.text].trim()) { st[p.undo] = st[p.text]; st[p.undoAt] = -1; }
        if (onDraft(p)) st[p.draft] = "";
        else st[p.list] = st[p.list].filter((_, i) => i !== at);
        const n = st[p.list].length;
        st[p.at] = n;                       // the draft's place, unless a saved one is left
        pvGo(k, n ? Math.min(at, n - 1) : n);
      };
      // Save: always adds, the same prompt can go with two clips. The next
      // paste makes the next prompt: the text is left selected, or, synced,
      // the box moves on to the empty place at the end
      const pvSave = (k) => {
        const p = PV[k], text = st[p.text];
        if (!text.trim()) return;
        if (onDraft(p)) st[p.draft] = "";
        addSaved(k, text);
        pvGo(k, st[p.list].length - (synced(k) ? 0 : 1));
        const ta = pvTa(k);
        ta?.focus({ preventScroll: true }); ta?.select();
      };
      // a clip was queued: the prompt it renders is saved. Synced ones are.
      const savePrompt = (k = st.use_enhanced && st.enhanced.trim() ? "enh" : "yours") => {
        const p = PV[k], text = st[p.text];
        if (!text.trim() || !onDraft(p)) return;
        const same = st[p.list].findIndex((v) => v.trim() === text.trim());
        if (same < 0) addSaved(k, text);
        st[p.at] = same < 0 ? st[p.list].length - 1 : same;
        st[p.draft] = "";
        st[p.text] = st[p.list][st[p.at]];
        pvShow(k);
      };
      const bindPV = (k) => {
        const bar = work.querySelector(`[data-pvbar="${k}"]`), num = bar.querySelector("[data-pv]");
        stepperize(bar);
        stop(num);
        num.addEventListener("keydown", (e) => e.stopPropagation());
        num.addEventListener("change", (e) => {
          e.stopPropagation();
          const v = Math.round(Number(num.value));
          pvGo(k, num.value !== "" && Number.isFinite(v) ? v - 1 : st[PV[k].at]);
        });
        bar.querySelector("[data-pvdel]").onclick = (e) => { e.stopPropagation(); pvDelete(k); };
        bar.querySelector("[data-pvundo]").onclick = (e) => { e.stopPropagation(); pvUndo(k); };
        bar.querySelector("[data-pvsave]").onclick = (e) => { e.stopPropagation(); pvSave(k); };
        work.querySelector(`[data-pvsyncbox="${k}"]`).onclick = (e) => {
          e.stopPropagation();
          const b = e.target.closest("button");
          if (!b || b.disabled) return;
          if (b.dataset.pvend) { st.prompt_sync_end = b.dataset.pvend; paintPV(k); }
          else setSync(k, !synced(k));
        };
        paintPV(k);
      };
      work.querySelectorAll("[data-usee]").forEach((b) => b.onclick = (e) => {
        e.stopPropagation();
        st.use_enhanced = b.dataset.usee === "1";
        paintUse();
      });
      work.querySelector("[data-yoursbar]").innerHTML = pvBar("yours");
      bindPV("yours");
      promptTa.addEventListener("input", () => typed("yours", promptTa.value));
      let enhRedraw = false;       // the box is being replaced: its blur is not the user's
      let enhStale = false;        // a redraw was put off while someone typed
      const renderEnh = () => {
        enhRedraw = false;
        if (!enhBox) return;
        const k = enhKind();
        const why = rendering() ? "Wait for the render to finish." : !llmReady() ? "Set up the LLM under Enhancer first." : "";
        const lock = !!enhBusy || !!why;
        paintUse(); paintPV("yours");
        // Someone typing in the box keeps their cursor: while the box still
        // shows the stored text, only the button changes. When the text
        // changed from outside (Enhance finished, another version picked),
        // the box is redrawn with it and keeps focus.
        const ae = document.activeElement;
        const typing = !!ae && enhBox.contains(ae) && ae.tagName === "TEXTAREA";
        if (typing && ae.value === (st.enhanced || "")) {
          const g = enhBox.querySelector("[data-enhgo]");
          if (g) { g.disabled = lock; g.textContent = enhBusy ? "Working" : "Enhance"; }
          paintPV("enh");
          enhStale = true;
          return;
        }
        enhRedraw = true; enhStale = false;
        const has = !!(st.enhanced || "").trim();
        enhBox.innerHTML = `
          <div class="nx-panel-h"><b>Enhanced prompt</b><span data-enh-sub="${esc(KIND_LABEL[k])} system prompt"></span></div>
          <div class="nx-enh-bar">
            <select class="nx-sel" data-sysname title="Which ${esc(KIND_LABEL[k])} system prompt the enhancer follows">${libFor(k).map((n) =>
              `<option value="${esc(n)}"${n === sysName(k) ? " selected" : ""}>${esc(n === BUILT_IN ? `${BUILT_IN} (${k}.txt)` : n)}</option>`).join("")}</select>
            <button class="nx-btn" data-sysedit title="Read this system prompt, or save your own copy to edit">Edit</button>
            <button class="nx-btn primary" data-enhgo${lock ? " disabled" : ""} title="${esc(why || "Write the full prompt from Your prompt")}">${enhBusy ? "Working" : "Enhance"}</button>
          </div>
          <div class="nx-tawrap"><textarea class="nx-ta" data-enhta spellcheck="true" placeholder="Press Enhance, or write the full prompt here yourself."${open.ta_enh ? ` style="height:${open.ta_enh | 0}px"` : ""}>${esc(st.enhanced || "")}</textarea>
          <div class="nx-tagrip" data-tagrip="enh" role="separator" aria-orientation="horizontal" title="Drag to make the box taller or shorter. Double-click to put it back."></div></div>
          <div class="nx-enh-bar">
            ${pvBar("enh")}
          </div>
          <div class="nx-pvsync" data-pvsyncbox="enh"></div>
          ${enhBusy ? nowLine() : enhMsg ? `<div class="nx-msg${enhErr ? " err" : ""}">${esc(enhMsg)}</div>` : ""}`;
        enhRedraw = false;
        bindNow(enhBox);
        bindEnh();
        paintUse();
        if (typing) {
          const ta = enhBox.querySelector("[data-enhta]");
          if (ta) { ta.focus({ preventScroll: true }); ta.setSelectionRange(ta.value.length, ta.value.length); }
        }
      };
      const bindEnh = () => {
        const q = (sel) => enhBox.querySelector(sel);
        const ta = q("[data-enhta]");
        gripTa(q("[data-tagrip]"), ta, "ta_enh");
        ta.addEventListener("keydown", (e) => e.stopPropagation());
        ta.addEventListener("input", () => typed("enh", ta.value));
        // moving to a button in this box must not replace the button mid-click
        enhBox.onfocusout = (e) => { if (enhStale && !enhRedraw && !enhBox.contains(e.relatedTarget)) renderEnh(); };
        bindPV("enh");
        const sel = q("[data-sysname]");
        stop(sel);
        sel.onchange = () => { st.sys_prompts = { ...(st.sys_prompts || {}), [enhKind()]: sel.value }; };
        q("[data-sysedit]").onclick = (e) => { e.stopPropagation(); openPromptEditor(enhKind()); };
        q("[data-enhgo]").onclick = (e) => { e.stopPropagation(); enhanceNow(); };
      };
      // read a system prompt; built-in ones are read only, "Save as new" makes your own copy
      let editorOpen = false;       // one system prompt editor at a time
      const openPromptEditor = async (kind) => {
        if (editorOpen) return;
        editorOpen = true;
        const name = sysName(kind);
        let text = "", readError = "";
        try {
          const r = await api.fetchApi(`${BASE}/prompts/text?kind=${encodeURIComponent(kind)}&name=${encodeURIComponent(name)}`, { timeoutMs: null });
          const d = await r.json().catch(() => ({}));
          if (!r.ok || typeof d.text !== "string") throw new Error(d.error || `HTTP ${r.status}`);
          text = d.text;
        } catch (e) { readError = String(e.message || e); }
        const builtIn = name === BUILT_IN;
        // A prompt that could not be read is never offered for Save, so an
        // empty or half-typed box can never be written over it.
        const canSave = !builtIn && !readError;
        confirmSysDel = false;
        const o = document.createElement("div");
        o.className = "h3nx nx-modal";
        o.dataset.look = root.dataset.look || "obsidian";
        o.setAttribute("style", root.getAttribute("style") || "");
        o.innerHTML = `<div class="nx-card nx-modal-box" role="dialog" aria-label="System prompt">
          <div class="nx-panel-h"><b>${esc(KIND_LABEL[kind])} system prompt: ${esc(name === BUILT_IN ? `${BUILT_IN} (${kind}.txt)` : name)}</b>
            <span>${builtIn ? "Built in, read only. Save as new to make a copy you can edit." : "Yours, kept in your ComfyUI user folder."}</span></div>
          <textarea class="nx-ta" spellcheck="false"${builtIn || readError ? " readonly" : ""}>${esc(text)}</textarea>
          <div class="nx-row" style="align-items:center">
            <input class="nx-in" data-newname placeholder="Name for a new copy" style="flex:1" value="${esc(builtIn ? "" : `${name} copy`)}" spellcheck="false"/>
            <button class="nx-btn" data-saveas${readError ? " disabled" : ""}>Save as new</button>
            ${builtIn ? "" : `${canSave ? `<button class="nx-btn" data-save>Save</button>` : ""}<button class="nx-btn" data-del>Delete</button>`}
            <button class="nx-btn" data-close>Close</button>
          </div>
          <div class="nx-msg${readError ? " err" : ""}" data-m>${readError ? `Could not read this system prompt (${esc(readError)}). Nothing can be saved over it from here. Close and try again.` : ""}</div></div>`;
        const ta = o.querySelector("textarea"), msg = o.querySelector("[data-m]");
        // Closing with changes not saved asks once: Esc, Close or a click
        // outside again within 4 seconds throws them away.
        let sureClose = 0;
        const close = () => { o.remove(); window.removeEventListener("keydown", key, true); editorOpen = false; overlays.delete(close); };
        overlays.add(close);
        const tryClose = () => {
          if (ta.value === text || Date.now() - sureClose < 4000) { close(); return; }
          sureClose = Date.now();
          msg.classList.remove("err");
          msg.textContent = "You have changes that are not saved. Close again to throw them away.";
        };
        const key = (ev) => { if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); tryClose(); } };
        window.addEventListener("keydown", key, true);
        o.addEventListener("keydown", (e) => e.stopPropagation());
        o.addEventListener("pointerdown", (e) => { e.stopPropagation(); if (e.target === o) tryClose(); });
        const done = (d, picked) => {
          if (LLM) LLM.prompts = d.prompts;
          st.sys_prompts = { ...(st.sys_prompts || {}), [kind]: picked };
          renderEnh(); close();
        };
        o.querySelector("[data-close]").onclick = tryClose;
        o.querySelector("[data-saveas]").onclick = async () => {
          const nn = o.querySelector("[data-newname]").value.trim();
          if (!nn) { msg.textContent = "Type a name for the copy first."; o.querySelector("[data-newname]").focus(); return; }
          // Windows file names ignore case, so "mystyle" would replace "MyStyle"
          if (libFor(kind).some((x) => x.toLowerCase() === nn.toLowerCase())) { msg.textContent = `"${nn}" already exists. Pick another name.`; return; }
          try { const d = await post("/prompts/save", { kind, name: nn, text: ta.value, as_new: true }); done(d, d.name); }
          catch (e) { msg.textContent = e.message; }
        };
        o.querySelector("[data-save]")?.addEventListener("click", async () => {
          try { const d = await post("/prompts/save", { kind, name, text: ta.value }); done(d, d.name); }
          catch (e) { msg.textContent = e.message; }
        });
        o.querySelector("[data-del]")?.addEventListener("click", async (e) => {
          if (!confirmSysDel) {
            confirmSysDel = true; e.target.textContent = "Click again to delete";
            setTimeout(() => { if (o.isConnected && confirmSysDel) { confirmSysDel = false; e.target.textContent = "Delete"; } }, 4000);
            return;
          }
          try { const d = await post("/prompts/delete", { kind, name }); done(d, BUILT_IN); }
          catch (err) { msg.textContent = err.message; }
        });
        overlayHost().appendChild(o);
        ta.focus();
      };
      const exeField = (L) => `<div class="nx-field"><span class="nx-lbl">llama-server</span>
              <span class="nx-note">${L.exe ? `Found: ${esc(L.exe)}` : LLM ? "Not found. Download llama.cpp for your card from github.com/ggml-org/llama.cpp/releases and unzip it into a folder inside models/LLM, or type where it is." : "Looking..."}</span>
              ${L.exe_problem ? `<span class="nx-warn">${esc(L.exe_problem)}</span>` : ""}
              <input class="nx-in" data-lf="exe" value="${esc(LC().exe || "")}" placeholder="Found automatically" spellcheck="false" title="The llama-server program, or the folder it is in. Leave empty to find it automatically. Kept on this computer, never in a workflow."/></div>`;
      const gplMode = () => {
        const g = LC().gpu_layers;
        return g === "all" ? "all" : Number.isFinite(Number(g)) && g !== "" && g !== "auto" ? "num" : "auto";
      };
      const gplField = () => {
        const m = gplMode();
        return `<div class="nx-field" title="Auto: llama.cpp puts as much on the graphics card as fits. All: the whole model, even if it is tight. Number: that many layers."><span class="nx-lbl">GPU layers</span>
          <div class="nx-seg full">${[["auto", "Auto"], ["all", "All"], ["num", "Number"]].map(([v, l]) =>
            `<button data-lgl="${v}" class="${m === v ? "on" : ""}">${l}</button>`).join("")}</div>
          ${m === "num" ? `<input class="nx-in num" type="number" data-ln="gpu_layers" value="${esc(LC().gpu_layers)}" min="0" max="999" step="1" aria-label="GPU layers"/>` : ""}</div>`;
      };
      // The models of the service picked, once Find models has asked for them.
      let svcModels = { key: "", list: [], msg: "", busy: false };
      const svcKey = () => serviceKey(LC());
      const onlineBody = (C) => {
        const id = svcOf(C), S = SERVICES[id], mk = "model_" + id;
        const found = svcModels.key === svcKey() ? svcModels : { list: [], msg: "" };
        const pick = found.list.find((m) => m.id === C[mk]);
        return `
            <div class="nx-field"><span class="nx-lbl">Service</span>
              <select class="nx-sel" data-lf="service">${Object.entries(SERVICES).map(([v, s]) => `<option value="${v}"${v === id ? " selected" : ""}>${s.name}</option>`).join("")}</select></div>
            <span class="nx-note">${S.note}</span>
            ${id === "other" ? `<div class="nx-field" title="${LLM_TIPS.service_url}"><span class="nx-lbl">Service address</span>
              <input class="nx-in" data-lf="service_url" value="${esc(C.service_url || "")}" placeholder="https://api.example.com/v1" spellcheck="false"/></div>` : ""}
            <div class="nx-field" title="${LLM_TIPS.service_key}"><span class="nx-lbl">API key</span>
              <div class="nx-row"><input class="nx-in" type="password" data-lkey autocomplete="new-password" spellcheck="false" placeholder="${C.api_key_set ? "Saved. Type a new one to replace it" : S.keys ? `From ${S.keys}` : "The service's API key"}"/>
              ${C.api_key_set ? `<button class="nx-btn sm" data-lkeydel>Remove</button>` : ""}</div></div>
            <div class="nx-field" title="${LLM_TIPS.service_model}"><span class="nx-lbl">Model name</span>
              <div class="nx-row"><input class="nx-in" data-lf="${mk}" list="nx-svc-models" value="${esc(C[mk] || "")}" placeholder="Press Find models, then pick or type" spellcheck="false"/>
              <button class="nx-btn sm" data-svcmodels${svcModels.busy ? " disabled" : ""}>${svcModels.busy ? "Looking…" : "Find models"}</button></div>
              <datalist id="nx-svc-models">${found.list.map((m) => `<option value="${esc(m.id)}"${m.note ? ` label="${esc(m.note)}"` : ""}></option>`).join("")}</datalist></div>
            ${pick?.note ? `<span class="nx-note" data-svcpick>${pickNote(pick)}</span>` : ""}
            ${mixNote(C) ? `<span class="nx-note" data-svcmix>${mixNote(C)}</span>` : ""}
            ${found.msg ? `<span class="nx-note" data-svcmsg>${esc(found.msg)}</span>` : ""}
            <div class="nx-field" title="${LLM_TIPS.service_longest}"><span class="nx-lbl">Longest answer (tokens)</span>
              <input class="nx-in num" type="number" data-ln="online_max_tokens" value="${esc(C.online_max_tokens ?? "")}" min="256" max="131072" step="256" placeholder="Auto"/></div>
            <span class="nx-note">${SENT_NOTE}</span>`;
      };
      const enhBody = () => {
        const L = LLM || {};
        const C = LC();
        const away = !!C.online, own = !away && !!C.own_server;
        const run = L.running;
        const models = L.models || [], projs = L.mmproj || [];
        return `
          <div class="nx-seg full">${LLM_SOURCES.map(([v, l]) =>
            `<button data-llmown="${v}" class="${sourceOf(C) === v ? "on" : ""}">${l}</button>`).join("")}</div>
          ${away ? onlineBody(C) : own ? `
            <div class="nx-field" title="${LLM_TIPS.url}"><span class="nx-lbl">Server address</span>
              <input class="nx-in" data-lf="url" value="${esc(C.url || "")}" placeholder="http://127.0.0.1:8080" spellcheck="false"/></div>
            <div class="nx-field" title="${LLM_TIPS.key}"><span class="nx-lbl">API key</span>
              <div class="nx-row"><input class="nx-in" type="password" data-lkey autocomplete="new-password" spellcheck="false" placeholder="${C.api_key_set ? "Saved. Type a new one to replace it" : "Only if your server asks for one"}"/>
              ${C.api_key_set ? `<button class="nx-btn sm" data-lkeydel>Remove</button>` : ""}</div></div>
            <div class="nx-field" title="${LLM_TIPS.own_model}"><span class="nx-lbl">Model name</span>
              <input class="nx-in" data-lf="own_model" value="${esc(C.own_model || "")}" placeholder="Only if your server has several" spellcheck="false"/></div>
            <div class="nx-field" title="${LLM_TIPS.longest}"><span class="nx-lbl">Longest answer (tokens)</span>
              <input class="nx-in num" type="number" data-ln="max_tokens" value="${esc(C.max_tokens ?? "")}" min="256" max="131072" step="256" placeholder="Auto"/></div>
            ${sw('data-lpt="own_unload"', C.own_unload !== false, "Unload the server before renders", C.own_unload !== false
              ? "Basalt, or another server that can, drops its model before a render and loads it again when it's next needed"
              : "Off: it stays loaded, for a server on another card or computer")}
            <span class="nx-note">${OWN_NOTE}</span>`
          : `
            ${L.exe ? "" : exeField(L)}
            <div class="nx-field"><span class="nx-lbl">Enhancer model</span>
              <select class="nx-sel" data-lf="model">${optList(models, C.model || "", models.length ? "Pick a model" : "No GGUF models in models/LLM")}</select></div>
            <div class="nx-field" title="The model that describes pictures and videos. It needs the vision file below."><span class="nx-lbl">Describe pictures with</span>
              <select class="nx-sel" data-lf="caption_model">${optList(models, C.caption_model || "", "Same as the enhancer")}</select></div>
            <div class="nx-field" title="The vision projector for the model that describes pictures. A fine-tune without its own can usually use its base model's."><span class="nx-lbl">Vision file (mmproj)</span>
              <select class="nx-sel" data-lf="mmproj">${optList(projs, C.mmproj || "", "None: Describe is off")}</select></div>
            ${more("enhancer", `${L.exe ? exeField(L) : ""}
            ${numField("Context size", 'data-ln="ctx"', C.ctx, 1024, 2048, 131072, "How much text the LLM holds at once. 8192 fits every built-in system prompt with room for the answer; more uses more memory.")}
            ${gplField()}
            <div class="nx-field" title="More llama-server flags, typed as on a command line, added to the end of its start line. One of yours that sets context size, GPU layers or thinking replaces the setting above. Only flags for speed, memory and sampling are allowed. Changing them restarts the LLM on the next use."><span class="nx-lbl">Extra flags</span>
              <input class="nx-in" data-lflags spellcheck="false" placeholder="e.g. -fa on -t 6" value="${esc(C.flags || "")}"/></div>
            ${sw('data-lpt="free_comfy"', C.free_comfy !== false, "Make room first", C.free_comfy !== false
              ? "ComfyUI's models are unloaded before the LLM loads. The next render loads them again."
              : "Off: the LLM loads beside whatever ComfyUI has loaded")}`)}`}
          ${sw('data-lpt="thinking"', C.thinking === true, "Thinking", away ? (C.thinking === true
            ? "The LLM thinks hard before Enhance and every Story step. Slower, and it costs more."
            : "Off: it's asked to think as little as it can. Some online models always think a bit.") : C.thinking === true
            ? "The LLM thinks before Enhance and every Story step. Slower, and it uses more memory."
            : "Off: it answers straight away, which is faster")}
          ${sw('data-lt="llm_auto_describe"', st.llm_auto_describe !== false, "Describe before enhancing", st.llm_auto_describe !== false
            ? "Pictures and videos without a note are described first"
            : "Off: only the notes already written are used")}
          <div class="nx-row" style="align-items:center">
            <span class="nx-note" style="flex:1">${run ? `Loaded: ${esc(leaf(run.model))}${run.mmproj ? " with vision" : ""}. It stops by itself before each render.` : own || away ? "" : "Not loaded."}</span>
            ${run ? `<button class="nx-btn sm" data-llmstop>Unload</button>` : ""}
            <button class="nx-btn sm" data-llmrefresh title="Look again for models and llama-server">Refresh</button>
          </div>
          <span class="nx-note">This setup is kept on this computer and shared by every Nexus and Story node. Workflows and presets never carry it.</span>`;
      };
      const bindLLM = () => {
        const $$ = (sel) => scope.querySelectorAll(sel);
        $$("[data-llmown]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          const v = b.dataset.llmown;
          setPrefs({ llm: sourcePatch(v) });
          renderRail(); renderEnh(); renderRefs();
        });
        $$("[data-lf]").forEach((el) => {
          stop(el);
          el.addEventListener("keydown", (e) => e.stopPropagation());
          el.onchange = async () => {
            const k = el.dataset.lf;
            setLLM(k, el.value.trim());
            renderRail(); renderEnh(); renderRefs();
            // the server checks the new path once it is saved
            if (k === "exe") {
              try { await flushPrefs(); loadLLM(); }
              catch (err) { errorText = err.message; renderStrip(); }
            }
          };
        });
        scope.querySelector("[data-svcmodels]")?.addEventListener("click", async (e) => {
          e.stopPropagation();
          const key = svcKey();
          svcModels = { key, list: [], msg: "", busy: true };
          renderRail();
          try {
            await flushPrefs();      // it asks the service that is saved
            svcModels = await findModels(key);
          } catch (err) { svcModels = { key, list: [], msg: err.message, busy: false }; }
          if (!removed) renderRail();
        });
        // the key goes straight to the server and is never kept in the page
        const saveKey = async (key) => {
          try {
            await flushPrefs();      // it is saved for the address set now
            const p = await post("/prefs", { llm: { api_key: key } });
            PREFS = mergePrefs(PREFS, { llm: { api_key_set: !!p?.llm?.api_key_set } });
            errorText = "";
            tellPrefs();
          } catch (err) { errorText = err.message; }
          renderRail(); renderStrip();
        };
        $$("[data-lkey]").forEach((el) => {
          stop(el);
          el.addEventListener("keydown", (e) => e.stopPropagation());
          el.onchange = () => { const v = el.value.trim(); if (v) saveKey(v); };
        });
        $$("[data-lkeydel]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); saveKey(""); });
        $$("[data-lflags]").forEach((el) => {
          stop(el);
          el.addEventListener("keydown", (e) => e.stopPropagation());
          el.onchange = () => {
            setLLM("flags", el.value.trim());
            errorText = flagProblem(el.value, LLM?.flags_ok);
            renderStrip();
          };
        });
        $$("[data-ln]").forEach((el) => {
          stop(el);
          el.addEventListener("keydown", (e) => e.stopPropagation());
          el.onchange = () => {
            const k = el.dataset.ln, v = parseInt(el.value, 10);
            const lim = k === "ctx" ? [2048, 131072] : k === "max_tokens" || k === "online_max_tokens" ? [256, 131072] : [0, 999];
            if ((k === "max_tokens" || k === "online_max_tokens") && el.value === "") { setLLM(k, null); renderRail(); return; }
            if (stepping) {
              // Commit this preference once instead of scheduling a POST per tick.
              stepping.pref = { key: k, value: Math.min(lim[1], Math.max(lim[0], v)) };
              return;
            }
            if (Number.isFinite(v)) setLLM(k, Math.min(lim[1], Math.max(lim[0], v)));
            renderRail();
          };
        });
        $$("[data-lt]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation(); st[b.dataset.lt] = b.getAttribute("aria-pressed") !== "true"; renderRail();
        });
        $$("[data-lpt]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation(); setLLM(b.dataset.lpt, b.getAttribute("aria-pressed") !== "true"); renderRail();
        });
        $$("[data-lgl]").forEach((b) => b.onclick = (e) => {
          e.stopPropagation();
          const v = b.dataset.lgl;
          setLLM("gpu_layers", v === "num" ? (gplMode() === "num" ? LC().gpu_layers : 24) : v);
          renderRail();
        });
        scope.querySelector("[data-llmstop]")?.addEventListener("click", async (e) => {
          e.stopPropagation(); try { await post("/llm/stop", {}); } catch { /* */ } loadLLM();
        });
        scope.querySelector("[data-llmrefresh]")?.addEventListener("click", (e) => { e.stopPropagation(); loadLLM(); });
      };
      const rmDesc = (r, i) => {
        if (!r || !r.name || !RMLIB) return "";
        const t = rmText(rmInfo(r.name));
        return t ? `<div class="nx-rmdesc"><span>${esc(t)}</span><button class="nx-btn sm" data-rmuse="${i}" title="Add this description to Your prompt">Add to prompt</button></div>`
          : `<div class="nx-rmdesc"><span>No description was saved with this RefMod.</span></div>`;
      };
      Object.assign(hooks, { renderEnh, bindLLM, notesBlock, bindNotes, rmDesc, enhBody });
      // Restored and preset state, checked before the panel uses it: only
      // keys the panel knows, each of the right type and inside the limits
      // its field uses. Built from fresh defaults, so nothing is shared with
      // a preset or with the saved workflow it came from, and a run that was
      // in flight when the workflow was saved (job) never comes back.
      const mergePatches = (saved) => {
        const out = {};
        for (const [id, v] of Object.entries(isPlain(saved) ? saved : {})) if (isPlain(v)) out[id] = { ...v };
        // every patch the registry knows gets an entry; a missing one takes
        // the registry's default, the same as Python reads it
        for (const [id, base] of Object.entries(seedPatches())) {
          const cur = { ...base, ...(out[id] || {}) };
          if (typeof cur.enabled !== "boolean") cur.enabled = base.enabled;
          if ("custom" in base && typeof cur.custom !== "boolean") cur.custom = base.custom;
          out[id] = cur;
        }
        return out;
      };
      const cleanLastClip = (c) => {
        if (!isPlain(c)) return null;
        const n = (v) => (Number.isFinite(Number(v)) ? Number(v) : 0);
        return { clip: n(c.clip), total: n(c.total), frames: n(c.frames), seconds: n(c.seconds),
                 held: n(c.held), protected: c.protected === true };
      };
      const cleanLastUp = (u) => {
        if (!isPlain(u)) return null;
        const n = (v) => (Number.isFinite(Number(v)) ? Number(v) : 0);
        return { kind: u.kind === "movie" ? "movie" : "upscale", clip: u.clip == null ? null : n(u.clip),
                 total: n(u.total), path: typeof u.path === "string" ? u.path : "" };
      };
      const sanitize = (src) => {
        const d = makeState();
        const x = isPlain(src) ? src : {};
        const own = (k) => Object.prototype.hasOwnProperty.call(x, k);
        const num = (v, def, lo, hi, int) => {
          if (v === null || v === "" || typeof v === "boolean") return def;
          let n = Number(v);
          if (!Number.isFinite(n)) return def;
          if (int) n = Math.round(n);
          if (lo != null) n = Math.max(lo, n);
          if (hi != null) n = Math.min(hi, n);
          return n;
        };
        const str = (v, def) => typeof v === "string" ? v : typeof v === "number" && Number.isFinite(v) ? String(v) : def;
        const oneOf = (v, list, def) => (Array.isArray(list) && list.length && !list.map(String).includes(String(v)) ? def : v);
        const bool = (v, def) => typeof v === "boolean" ? v : def;
        const arr = (v) => Array.isArray(v) ? v : [];
        const out = { ...d };
        for (const k of Object.keys(d)) {
          if (!own(k)) continue;
          const def = d[k];
          if (typeof def === "boolean") out[k] = bool(x[k], def);
          else if (typeof def === "number") out[k] = num(x[k], def);
          else if (typeof def === "string") out[k] = str(x[k], def);
        }
        // choices (lists not loaded yet are not checked; onLists checks again)
        const U = UPS(), lim = U.limits || {}, h = SPEC.hold || {};
        const range = (k) => lim[k] || [null, null];
        out.mode = oneOf(out.mode, SPEC.modes, d.mode);
        out.chain_folder = cleanFolder(out.chain_folder, "h3_context");
        out.up_output = cleanFolder(out.up_output);
        out.source_type = oneOf(out.source_type, SPEC.sources, d.source_type);
        // one this ComfyUI doesn't have stays picked, and the panel says so:
        // changing it quietly would change the picture
        for (const k of ["sampler_name", "scheduler"]) if (typeof out[k] !== "string" || !out[k].trim()) out[k] = d[k];
        out.seed_control = oneOf(out.seed_control, ["randomize", "increment", "fixed"], d.seed_control);
        out.ref_image_size = oneOf(out.ref_image_size, ["match", "size", "max"], d.ref_image_size);
        out.ref_image_px = refPx(out.ref_image_px, d.ref_image_px);
        out.aspect_lock = oneOf(out.aspect_lock, ["", ...RATIOS], "");
        out.auto_upscale = oneOf(out.auto_upscale, ["off", "approve", "all"], d.auto_upscale);
        out.scale = oneOf(out.scale, U.scales, d.scale);
        out.codec = oneOf(out.codec, U.codecs, d.codec);
        out.frame_rate = String(oneOf(out.frame_rate, U.rates, d.frame_rate));
        out.encoder_speed = oneOf(out.encoder_speed, U.speeds, d.encoder_speed);
        // numbers, with the limits their fields use
        out.frames = snapUp(out.frames);
        out.width = snapDim(Math.min(8192, out.width));
        out.height = snapDim(Math.min(8192, out.height));
        out.steps = num(out.steps, d.steps, 1, 200, true);
        out.sigmas = out.sigmas.slice(0, 8000);
        out.seed = num(out.seed, d.seed, 0, SPEC.seed_max || 1125899906842624, true);
        out.clip_index = num(out.clip_index, 1, 1, 9999, true);
        out.prompt_mode = oneOf(out.prompt_mode, ["single", "story"], "single");
        out.story = cleanStory(x.story);
        out.segments = num(out.segments, 0, 0, 9999, true);
        out.song_start = num(out.song_start, 0, 0, 1e6);
        out.song_end = num(out.song_end, 0, 0, 1e6);
        out.video_start = num(out.video_start, 0, 0, 1e6);
        if (!(h.windows || [5, 22, 39, 56]).includes(out.context_length)) out.context_length = d.context_length;
        out.audio_context_length = num(out.audio_context_length, d.audio_context_length, 0, h.sound_max || 240, true);
        out.sound_release = num(out.sound_release, d.sound_release, 0, h.release_max || 120, true);
        out.dense_after = num(out.dense_after, d.dense_after, 0, 120, true);
        out.lr_start_noise = num(out.lr_start_noise, d.lr_start_noise, ...(LRL("lr_start_noise") || [5, 100]));
        out.lr_refine_steps = num(out.lr_refine_steps, d.lr_refine_steps, ...(LRL("lr_refine_steps") || [1, 20]), true);
        out.live_preview = out.live_preview === true;
        out.lr_crf = num(out.lr_crf, d.lr_crf, ...(LRL("lr_crf") || [0, 51]), true);
        out.custom_scale = num(out.custom_scale, d.custom_scale, ...(U.custom || [null, null]));
        out.start_noise = num(out.start_noise, d.start_noise, ...range("start_noise"));
        out.upscale_steps = num(out.upscale_steps, d.upscale_steps, ...range("upscale_steps"), true);
        out.token_budget = num(out.token_budget, d.token_budget, ...range("token_budget"), true);
        // plugins by node name: on/off and settings of plain values only;
        // the server checks each against the node before a run
        const plainVals = (v) => isPlain(v)
          ? Object.fromEntries(Object.entries(v).filter(([k, x]) =>
              typeof k === "string" && k.length < 64 && ["string", "number", "boolean"].includes(typeof x)))
          : {};
        out.plugins = isPlain(x.plugins)
          ? Object.fromEntries(Object.entries(x.plugins).filter(([k, v]) => typeof k === "string" && k.length < 128 && isPlain(v))
              .slice(0, 32).map(([k, v]) => [k, { on: v.on === true, values: plainVals(v.values) }]))
          : {};
        out.memory = oneOf(out.memory, (SPEC.memory || {}).classes || ["auto", "8", "16", "24", "32"], "auto");
        if (!out.custom_budget) out.token_budget = memBudget(memClass(out.memory));
        out.crf = num(out.crf, d.crf, ...range("crf"), true);
        out.sharpen_amount = num(out.sharpen_amount, d.sharpen_amount, ...(lim.sharpen_amount || [0.05, 1]));
        // lists, rebuilt row by row
        out.loras = arr(x.loras).filter(isPlain).map((l) => {
          const sm = num(l.strength_model, 1);
          return { name: str(l.name, ""), strength_model: sm, strength_clip: num(l.strength_clip, sm),
                   enabled: bool(l.enabled, true), trigger_words: str(l.trigger_words, "") };
        });
        const refList = (k, video) => arr(x[k]).map((it) => (typeof it === "string" ? { name: it } : it))
          .filter((it) => isPlain(it) && typeof it.name === "string" && it.name)
          .map((it) => ({ name: it.name, enabled: bool(it.enabled, true), ...(video ? { use_audio: bool(it.use_audio, true) } : {}),
                          ...(!video && (it.role === "appearance" || it.role === "scene") ? { role: it.role } : {}),
                          ...(typeof it.note === "string" && it.note ? { note: it.note } : {}) }))
          .slice(0, LIMIT(k));
        out.ref_images = refList("ref_images");
        out.ref_videos = refList("ref_videos", true);
        out.ref_audios = refList("ref_audios");
        const rf = SPEC.refs || {};
        out.refmods = arr(x.refmods).filter(isPlain).map((r) => ({
          name: str(r.name, ""), enabled: bool(r.enabled, true), strength: num(r.strength, 1, 0, 1),
          copies: num(r.copies, 1, 1, rf.refmod_copies_max || 10, true) })).slice(0, rf.refmod_slots || 8);
        for (const p of Object.values(PV)) {
          const list = out[p.list] = arr(x[p.list]).filter((s) => typeof s === "string" && s.trim()).slice(-VERSIONS_MAX);
          out[p.at] = num(out[p.at], 0, 0, list.length, true);
          // text that isn't the saved prompt it points at is a draft
          if ((list[out[p.at]] ?? out[p.draft]) !== out[p.text]) { out[p.at] = list.length; out[p.draft] = out[p.text]; }
          out[p.undoAt] = num(out[p.undoAt], -1, -1, list.length - 1, true);
        }
        out.prompt_sync = PV[out.prompt_sync] && out[PV[out.prompt_sync].list].length ? out.prompt_sync : "";
        out.prompt_sync_at = num(out.prompt_sync_at, 0, -VERSIONS_MAX * 200, VERSIONS_MAX - 1, true);
        out.prompt_sync_clip = num(out.prompt_sync_clip, 1, 1, 9999, true);
        out.prompt_sync_end = oneOf(out.prompt_sync_end, ["stop", "loop", "last"], "stop");
        out.sys_prompts = Object.fromEntries(Object.entries(isPlain(x.sys_prompts) ? x.sys_prompts : {})
          .filter(([, v]) => typeof v === "string"));
        out.patches = mergePatches(x.patches);
        return out;
      };
      const loadPresets = async () => {
        try { const r = await api.fetchApi(`${BASE}/presets`, { timeoutMs: null }); presets = await r.json(); }
        catch (e) { console.warn("[Nexus] presets", e); presets = []; }
        if (!Array.isArray(presets)) presets = [];
      };
      const savePreset = async () => {
        const name = (presetName || "").trim();
        if (!name) { scope.querySelector("[data-pname]")?.focus(); return; }
        // plugin settings left at the node's defaults are filled in, so
        // the preset holds every value, and a later plugin update cannot
        // change what it loads. A locked setting is left out (its default is
        // what runs).
        const config = { ...st, plugins: { ...(st.plugins || {}) } };
        for (const p of PLUGINS) {
          const gs = (SCHEMAS[p.node] || {}).params || [];
          if (!gs.length) continue;
          const cur = config.plugins[p.node] || {};
          const vals = { ...(cur.values || {}) };
          for (const w of gs) {
            if (w.name in vals || w.default === undefined) continue;
            if (lockedBy(p, vals, SCHEMAS[p.node], w.name)) continue;
            vals[w.name] = w.default;
          }
          config.plugins[p.node] = { on: cur.on === true, values: vals };
        }
        try { await post("/presets/save", { name, config }); await loadPresets(); }
        catch (e) { errorText = "Preset not saved: " + e.message; renderStrip(); }
        renderRail();
      };
      const loadPreset = (id) => {
        const p = presets.find((x) => x.id === id);
        if (!p || !p.config) return;
        // The server already left out session work; prompt, seed and
        // pictures in the panel stay as they are.
        st = sanitize({ ...st, ...p.config, chain_folder: chainName(), up_output: upOut() });
        presetName = p.name;
        up.refresh(); loadTakes(true);
        renderHead(); renderRail(); renderRefs(); renderStrip();
      };
      const renamePreset = async (id, name) => {
        try { await post("/presets/rename", { id, name }); renaming = null; await loadPresets(); }
        catch (e) { errorText = "Not renamed: " + e.message; renderStrip(); }
        renderRail();
      };
      const deletePreset = async (id) => {
        try { await post("/presets/delete", { id }); } catch (e) { console.warn("[Nexus] delete", e); }
        confirmDel = null; await loadPresets(); renderRail();
      };
      const movePreset = async (id, dir) => {
        const i = presets.findIndex((p) => p.id === id), j = i + dir;
        if (i < 0 || j < 0 || j >= presets.length) return;
        const arr = presets.slice(); [arr[i], arr[j]] = [arr[j], arr[i]];
        presets = arr; renderRail();
        try { await post("/presets/reorder", { ids: presets.map((p) => p.id) }); }
        catch (e) {
          errorText = "Preset order not saved: " + e.message; renderStrip();
          await loadPresets(); renderRail();
        }
      };


      // ---- the run timer and the time left ----
      // The timer counts the run in flight, like the Oasis nodes. Time left
      // is learned: each finished run stores how long every stage took,
      // keyed by what decides the speed (kind of run, size, length, steps,
      // speed patches). A sampler's own steps are timed live, so the
      // estimate sharpens as it samples. Kept in this browser only.
      const ETA_KEY = "h3nx-eta-v1", ETA_CAP = 80;
      const timerEl = head.querySelector("[data-timer]"), etaEl = head.querySelector("[data-eta]");
      let tStart = 0, tElapsed = 0, tTick = null, tLastEta = 0;
      let runKey = "", runStages = {}, stepClock = null;
      const etaStore = () => { try { return JSON.parse(localStorage.getItem(ETA_KEY) || "{}") || {}; } catch { return {}; } };
      const etaSave = (key, rec) => {
        try {
          const all = etaStore();
          all[key] = { ...rec, at: Date.now() };
          const keys = Object.keys(all).sort((a, b) => (all[b].at || 0) - (all[a].at || 0));
          for (const k of keys.slice(ETA_CAP)) delete all[k];
          localStorage.setItem(ETA_KEY, JSON.stringify(all));
        } catch { /* private mode or full: no estimates, nothing breaks */ }
      };
      const speedSig = () => (SPEC.model_patches || []).filter((p) => patchOn(p)).map((p) => p.id).sort().join("+");
      const keyFor = (j) => {
        const base = `${st.width}x${st.height}|${st.frames}|${speedSig()}`;
        if (j && j.kind === "movie") return `movie|${st.scale}|${st.frame_rate}|${st.codec}`;
        if (j && j.kind === "upscale") return `upscale|${base}|${st.scale}|${st.refine !== false ? `${st.start_noise}/${st.upscale_steps}/${st.token_budget}` : "off"}|${st.frame_rate}|${st.codec}`;
        return `clip|${storyOn() ? "story|" : ""}${st.mode}|${base}|${stepCount()}|${st.sampler_name}|${st.lr_refine !== false ? st.lr_refine_steps : 0}`;
      };
      const fmtClock = (ms) => {
        ms = Math.max(0, ms | 0);
        const h = Math.floor(ms / 3600000), m = Math.floor(ms / 60000) % 60, sec = Math.floor(ms / 1000) % 60, milli = ms % 1000;
        const p = (n, w = 2) => String(n).padStart(w, "0");
        return `${h ? `${h}:${p(m)}` : p(m)}:${p(sec)}:${p(milli, 3)}`;
      };
      const fmtLeft = (ms) => {
        const t = Math.max(1, Math.round(ms / 1000));
        const h = Math.floor(t / 3600), m = Math.floor(t / 60) % 60, sec = t % 60;
        return h ? `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}` : `${m}:${String(sec).padStart(2, "0")}`;
      };
      // stage times, read off the strip's own state as it changes
      const watchStages = (now) => {
        for (const [k, v] of Object.entries(stageState)) {
          const r = runStages[k] || (runStages[k] = {});
          if ((v.kind === "live" || v.kind === "done") && r.start == null) r.start = now;
          if (v.kind === "done" && r.end == null) r.end = now;
        }
        // a sampler's step clock: time per step from its first step on
        const live = Object.entries(stageState).find(([, v]) => v.kind === "live" && /^step \d+ of \d+/.test(v.note || ""));
        if (live) {
          const [k, v] = live, [, a, b] = v.note.match(/^step (\d+) of (\d+)/).map(Number);
          if (!stepClock || stepClock.stage !== k || a < stepClock.v0) stepClock = { stage: k, t0: now, v0: a, v: a, max: b, t: now };
          // the time a step finished is kept only when the count moves, so
          // the time left counts down between steps instead of growing
          else if (a !== stepClock.v) { stepClock.v = a; stepClock.max = b; stepClock.t = now; }
        }
      };
      const leftForRun = (now) => {
        const hist = etaStore()[runKey];
        let left = 0, known = true;
        for (const [k] of stagesNow()) {
          const v = stageState[k] || {}, r = runStages[k] || {}, h = hist && hist.stages ? hist.stages[k] : null;
          if (v.kind === "done") continue;
          if (v.kind === "live") {
            const spent = now - (r.start || now);
            const sc = stepClock && stepClock.stage === k && stepClock.v > stepClock.v0 ? stepClock : null;
            if (sc) {
              // time per step from finished steps only; the step under way
              // counts down from when the last one finished, and never
              // below the whole steps still to come
              const per = (sc.t - sc.t0) / (sc.v - sc.v0), todo = sc.max - sc.v;
              left += Math.max(per * Math.max(0, todo - 1), per * todo - (now - sc.t), 0);
            }
            else if (h != null) left += Math.max(0, h - spent);
            else known = false;
          } else if (h != null) left += h;
          else if (k === "hold") continue;
          else known = false;
        }
        return known ? left : null;
      };
      const paintClock = (now = performance.now()) => {
        timerEl.textContent = fmtClock(running ? now - tStart : tElapsed);
        timerEl.classList.toggle("running", running);
        if (!running) { etaEl.textContent = tElapsed ? "last run" : ""; return; }
        if (now - tLastEta < 400) return;
        tLastEta = now;
        watchStages(now);
        const left = leftForRun(now);
        let text = left == null ? "timing this run" : `about ${fmtLeft(left)} left`;
        // the rest of a chain: clips still to make, and upscales waiting
        const all = etaStore();
        const clipTotal = (all[keyFor({ kind: "clip" })] || {}).total;
        const upTotal = (all[keyFor({ kind: "upscale" })] || {}).total;
        const toEnd = storyOn() && Number(st.story.clips) > 0 ? Math.max(0, Number(st.story.clips) - Number(st.clip_index)) : hooks.promptsLeft(Number(st.clip_index));
        const moreClips = !chain.on ? 0 : Math.min(toEnd, chain.left ? chain.left - 1 : toEnd < Infinity ? toEnd : 0);
        // on Every take each clip still to make brings its upscale, and so
        // does the clip being made now
        const moreUps = jobs.filter((j) => j.kind === "upscale").length
          + (st.auto_upscale === "all" ? moreClips + (job && job.kind === "clip" ? 1 : 0) : 0);
        if (left != null && (moreClips || moreUps)) {
          const rest = (moreClips ? (clipTotal || NaN) * moreClips : 0) + (moreUps ? (upTotal || NaN) * moreUps : 0);
          if (Number.isFinite(rest)) text += ` · all queued about ${fmtLeft(left + rest)}`;
        } else if (chain.on && !chain.left && toEnd === Infinity) text += " · chaining until Stop";
        etaEl.textContent = text;
      };
      const timerStart = () => {
        tStart = performance.now(); tElapsed = 0; tLastEta = 0;
        runKey = keyFor(job); runStages = {}; stepClock = null;
        clearInterval(tTick);
        tTick = setInterval(() => paintClock(), 33);
        paintClock();
      };
      const timerStop = (finished) => {
        if (!tTick) return;
        const now = performance.now();
        clearInterval(tTick); tTick = null;
        tElapsed = now - tStart;
        if (finished) {
          watchStages(now);
          const stages = {};
          for (const [k, r] of Object.entries(runStages)) if (r.start != null) stages[k] = Math.max(0, (r.end ?? now) - r.start);
          etaSave(runKey, { total: tElapsed, stages });
        }
        paintClock(now);
      };

      hooks.timerDone = () => timerStop(true);
      hooks.timerElapsed = () => tElapsed;
      hooks.timerSet = (ms) => { if (!running) { tElapsed = Math.max(0, ms); paintClock(); } };
      // run state from ComfyUI's own events
      const mine = (d) => d && String(d.node_id ?? d.node ?? "") === String(node.id);
      // Node IDs repeat in other workflows and skipped Nexus nodes still
      // receive executing events. Only the executor's owned start counts.
      let lastStarted = null;
      let myPrompt = null;
      const onStart = ({ detail }) => { lastStarted = detail?.prompt_id ?? null; };
      // this panel's node in a queued prompt, when it carries this request
      const carries = (n, request) => {
        if (n?.class_type !== NODE_ID) return false;
        try {
          const ui = JSON.parse(n.inputs?.[WIDGET]);
          return ui.io_id === ioId && ui.queued_by === ioId && ui.job?.request_id === request.request_id;
        } catch { return false; }
      };
      // Reads the server's answer to this request as it passes through:
      // the prompt id, and whether ComfyUI dropped this node from the run
      // because of an error (it still runs the outputs that are fine).
      const watchQueue = (request) => {
        const reply = { id: null, dropped: false, restore: () => {} };
        const original = api.queuePrompt;
        if (typeof original !== "function") return reply;
        const own = Object.hasOwn(api, "queuePrompt");
        const watch = async function (number, prompt, ...rest) {
          const result = await original.call(this, number, prompt, ...rest);
          const hit = Object.entries(prompt?.output || {}).find(([, n]) => carries(n, request));
          if (hit && result?.prompt_id) {
            reply.id = result.prompt_id;
            reply.dropped = Object.values(result.node_errors || {})
              .some((e) => (e?.dependent_outputs || []).map(String).includes(hit[0]));
          }
          return result;
        };
        reply.restore = () => {
          if (api.queuePrompt !== watch) return;
          if (own) api.queuePrompt = original; else delete api.queuePrompt;
        };
        api.queuePrompt = watch;
        return reply;
      };
      const inQueue = async (request) => {
        if (!request) return null;
        const r = await api.fetchApi("/queue", { cache: "no-store" });
        if (!r.ok) throw new Error(`Queue read failed (HTTP ${r.status})`);
        const q = await r.json();
        for (const [list, now] of [[q.queue_running, true], [q.queue_pending, false]]) {
          for (const item of list || []) {
            const graph = Array.isArray(item) ? item[2] : null;
            const hit = graph && Object.values(graph).some((n) => carries(n, request));
            if (hit) return { id: item[1], running: now };
          }
        }
        return null;
      };
      const isMine = (detail) => !!myPrompt && myPrompt === detail?.prompt_id;
      // Stop this panel's run only: interrupt it when it is running, or
      // take it out of the queue while it waits behind someone else's.
      const stopMine = async () => {
        if (chain.clearing) return;
        const request = job;
        jobs = []; stopChain();
        // Still behind another panel's submission: cancel locally before
        // yielding, so the queued callback cannot post this run meanwhile.
        if (request && !submitted) { chainFailed(); return; }
        if (request) stopRequested = true;
        try {
          if (request && QUEUING?.request === request) await QUEUING.task;
          if (job !== request) return;
          const q = running ? { id: myPrompt, running: true } : await inQueue(request);
          if (job !== request) return;
          if (q?.id) {
            const targeted = async (url, body) => {
              const r = await api.fetchApi(url, { timeoutMs: null, method: "POST", headers: { "Content-Type": "application/json" },
                                                  body: JSON.stringify(body) });
              if (!r.ok) throw new Error(`HTTP ${r.status}`);
            };
            if (!q.running) await targeted("/queue", { delete: [q.id] });
            // A pending item may have started while the delete was in flight.
            if (q.running || (await inQueue(request))?.running) {
              await targeted("/interrupt", { prompt_id: q.id });
              return;
            }
          }
          if (job !== request) return;
          if (running) throw new Error("Cannot identify the running prompt.");
          chain.waiting = false; job = null; myPrompt = null;
          errorText = q ? "Taken out of the queue before it started." : "";
        } catch (err) {
          errorText = `Could not stop this run: ${err.message}`;
        }
        renderHead(); renderStrip(); renderRail(); up.repaint();
      };
      const startRun = (d) => {
        myPrompt = d.prompt_id || myPrompt || lastStarted;
        running = true; errorText = ""; resetStages(); timerStart(); songHooks.progress = 0; live.reset();
        if ((!job || job.kind === "clip") && Number(st.clip_index) <= 1) stageState.hold = { kind: "done", note: "clip 1" };
        renderHead(); renderStrip(); renderRail(); up.repaint();
      };
      const onError = ({ detail }) => {
        if (!isMine(detail)) return;
        myPrompt = null;
        chainFailed(); live.hide();
        running = false; timerStop(false);
        for (const k of Object.keys(stageState)) if (stageState[k].kind === "live") stageState[k] = { kind: "fail", note: "stopped" };
        // an error in another node of this panel's prompt (a plugin
        // node, say) says which node
        const where = mine(detail) ? "" : `${detail?.node_type || "Another node"}: `;
        errorText = where + String(detail?.exception_message || "The run stopped with an error.").trim();
        renderHead(); renderStrip(); renderRail();
      };
      const onInterrupted = ({ detail } = {}) => {
        if (!isMine(detail)) return;
        myPrompt = null;
        chainFailed(); live.hide(); running = false; timerStop(false); errorText = "Stopped."; renderHead(); renderStrip(); renderRail(); };
      const onProgress = ({ detail }) => {
        if (!running || !mine(detail) || (detail.prompt_id && !isMine(detail))) return;
        // the step count belongs to whichever sampler is running: the clip's
        // main pass, its low-res refine, or the upscale's refine
        let box = "sample";
        if (job && job.kind !== "clip") { if (!refining) return; box = "refine"; }
        else if (stageState.refine?.kind === "live") box = "refine";
        if (!stageState[box] || stageState[box].kind !== "live") return;
        if (box === "sample" && detail.max) songHooks.progress = detail.value / detail.max;
        stageState[box] = { kind: "live", note: `step ${detail.value} of ${detail.max}` };
        renderStrip();
      };
      // After each queued run the seed moves on, like ComfyUI's own
      // control after generate: the next run uses the new value.
      const onQueued = () => {
        if (node.mode === 2 || node.mode === 4) return;
        if (QUEUING) {
          if (QUEUING.owner !== ioId || QUEUING.request.kind !== "clip" || QUEUING.seedHandled) return;
          QUEUING.seedHandled = true;
        }
        if (!storyOn() && !syncing()) savePrompt();
        const max = SPEC.seed_max || 1125899906842624;
        const a = st.seed_control;
        let v = Number(st.seed) || 0;
        if (a === "randomize") v = Math.floor(Math.random() * max);
        else if (a === "increment") v = v >= max ? 0 : v + 1;
        else return;
        st.seed = v;
        renderRail();
      };
      // The next Chain clip is queued once ComfyUI says the whole prompt
      // finished, like the Chain node does. A prompt that finished with no
      // clip from this panel (the node was bypassed, say) stops the chain
      // rather than leaving the buttons waiting.
      const onSuccess = ({ detail } = {}) => {
        if (!isMine(detail)) return;
        myPrompt = null;
        loadRoom().then(() => { if (!removed) renderRail(); });
        if (!chain.waiting) return;
        if (!chain.gotClip || stopRequested) { chainFailed(); return; }
        chain.gotClip = false;
        const was = job;
        job = null;
        // Every take: the clip just made is upscaled before anything else.
        // then marks it as the end of this clip's turn, so Chain carries on
        if (was && was.kind === "clip" && st.auto_upscale === "all" && was.clip)
          jobs.unshift({ kind: "upscale", clip: was.clip, then: true });
        if (jobs.length) { queueJob(jobs.shift()); return; }
        if (was && was.kind !== "clip" && !was.then) { chain.waiting = false; renderHead(); renderRail(); up.repaint(); return; }
        chainNext();
      };
      api.addEventListener("execution_success", onSuccess);
      api.addEventListener("progress", onProgress);
      api.addEventListener("execution_start", onStart);
      api.addEventListener("execution_error", onError);
      api.addEventListener("execution_interrupted", onInterrupted);

      // A run handed over by the panel this one replaces (RUNS), or, after
      // a page reload, this node's run found in ComfyUI's queue.
      const inFlight = () => running || chain.waiting || !!job || jobs.length > 0;
      const handOver = () => {
        // a run still waiting for its turn to be sent dies with the old
        // panel (it checks that it was removed), so it is not handed over
        if (!registered || !inFlight() || (job && !submitted)) return;
        RUNS.set(registered, {
          job, jobs: [...jobs], submitted, stopRequested, running, myPrompt, lastStarted,
          stages: JSON.parse(JSON.stringify(stageState)), sampleTotal, refining, errorText,
          chain: { ...chain },
          timer: { tStart, tElapsed, tLastEta, runKey, runStages: JSON.parse(JSON.stringify(runStages)),
                   stepClock, ticking: !!tTick },
        });
      };
      const adoptRun = () => {
        const r = RUNS.get(ioId);
        if (!r || inFlight()) return false;
        RUNS.delete(ioId);
        job = r.job; jobs = r.jobs; submitted = r.submitted; stopRequested = r.stopRequested;
        running = r.running; myPrompt = r.myPrompt; lastStarted = r.lastStarted;
        for (const k of Object.keys(stageState)) delete stageState[k];
        Object.assign(stageState, r.stages);
        sampleTotal = r.sampleTotal; refining = r.refining; errorText = r.errorText;
        Object.assign(chain, r.chain);
        ({ tStart, tElapsed, tLastEta, runKey, runStages, stepClock } = r.timer);
        clearInterval(tTick); tTick = null;
        if (r.timer.ticking) tTick = setInterval(() => paintClock(), 33);
        paintClock();
        return true;
      };
      // The run may have ended while no panel was listening: ask ComfyUI.
      // Its own result message waited in PENDING; the end of the prompt is
      // only in the history.
      const checkRun = async () => {
        const id = myPrompt;
        if (!id) return;
        try {
          const q = await (await api.fetchApi("/queue", { cache: "no-store" })).json();
          const live = [...(q.queue_running || []), ...(q.queue_pending || [])]
            .some((item) => Array.isArray(item) && item[1] === id);
          if (live || removed || myPrompt !== id) return;
          const h = await (await api.fetchApi(`/history/${encodeURIComponent(id)}`, { cache: "no-store" })).json();
          if (removed || myPrompt !== id) return;
          const ok = h?.[id]?.status?.status_str === "success";
          if (ok) onSuccess({ detail: { prompt_id: id } });
          else onInterrupted({ detail: { prompt_id: id } });
        } catch { /* the next message from the server settles it */ }
      };
      // After a page reload nothing was handed over: this node's run, if
      // ComfyUI is running it or has it waiting, is found by the io_id the
      // panel put in it. The clock starts again from here.
      let lookedForRun = false;
      const findRun = async () => {
        if (lookedForRun) return;
        lookedForRun = true;
        try {
          const q = await (await api.fetchApi("/queue", { cache: "no-store" })).json();
          if (removed || inFlight()) return;
          for (const [list, now] of [[q.queue_running, true], [q.queue_pending, false]]) {
            for (const item of list || []) {
              const graph = Array.isArray(item) ? item[2] : null;
              const ui = graph && Object.values(graph).map((n) => {
                if (n?.class_type !== NODE_ID) return null;
                try { return JSON.parse(n.inputs?.[WIDGET]); } catch { return null; }
              }).find((u) => u && u.io_id === ioId && u.queued_by === ioId && u.job);
              if (!ui) continue;
              job = ui.job; submitted = true; chain.waiting = true; myPrompt = item[1];
              errorText = "";
              resetStages();
              if (now) { running = true; lastStarted = item[1]; timerStart(); }
              renderHead(); renderStrip(); renderRail(); up.repaint();
              return;
            }
          }
        } catch { /* nothing to pick up */ }
      };

      // io_id
      let registered = null;
      const registerIo = () => {
        ensureIoId();
        const existing = HANDLERS.get(ioId);
        if (existing && existing !== onStatus) { ioId = ""; ensureIoId(); }
        if (registered && registered !== ioId) HANDLERS.delete(registered);
        HANDLERS.set(ioId, onStatus);
        registered = ioId;
        if (PENDING.has(ioId)) { const q = PENDING.get(ioId); PENDING.delete(ioId); q.forEach(onStatus); }
      };

      // widget
      const auto = this.widgets?.findIndex((w) => w.name === WIDGET);
      if (auto >= 0) this.widgets.splice(auto, 1);
      const panelWidget = this.addDOMWidget(WIDGET, "div", root, {
        hideOnZoom: false,
        getValue: () => JSON.stringify({ version: 1, io_id: ensureIoId(),
          job: QUEUING?.owner === ioId ? QUEUING.request : null, queued_by: QUEUING?.owner ?? null, execState: storyOn() ? { ...st, refmod_info: refmodInfo() } : { ...st, sync_prompt: hooks.syncText() },
          uiState: { open, lastClip, lastUp, link, low: low.getState(), up: up.getState(), timer: Math.round(running ? 0 : hooks.timerElapsed()) } }),
        setValue: (v) => {
          try {
            const o = JSON.parse(v);
            if (!o || typeof o !== "object") return;
            if (typeof o.io_id === "string" && o.io_id) ioId = o.io_id;
            const ex = o.execState;
            if (ex && typeof ex === "object") st = sanitize(ex);
            chain.sure = chain.sureUp = null; chain.msg = "";
            if (o.uiState?.open) open = { ...open, ...o.uiState.open };
            if (o.uiState?.lastClip) lastClip = cleanLastClip(o.uiState.lastClip);
            if (o.uiState?.lastUp) lastUp = cleanLastUp(o.uiState.lastUp);
            if (typeof o.uiState?.link === "boolean") link = o.uiState.link;
            if (typeof o.uiState?.timer === "number") hooks.timerSet(o.uiState.timer);
            if (o.uiState?.low) low.setState(o.uiState.low);
            if (o.uiState?.up) up.setState(o.uiState.up);
            story.bind(); renderPromptMode();
            if (storyOn()) story.load();
            promptTa.value = st.user_prompt || "";
            promptTa.style.height = open.ta_prompt ? `${open.ta_prompt | 0}px` : "";
            const adopted = adoptRun();
            registerIo();
            if (adopted) checkRun(); else findRun();
            renderHead(); renderRail(); renderRefs(); renderStrip();
            loadChain(); loadTakes(); up.refresh(); paintView();
          } catch (err) { console.warn("[Nexus] restore failed:", err); }
        },
      });
      // Per submitted widget (including native batches), not the global
      // promptQueued event which all open panels receive.
      panelWidget.afterQueued = onQueued;
      // Newer frontends can add the plain text widget back after
      // onNodeCreated. If both exist the empty "{}" one would be sent, and
      // the panel's settings would never reach Python.
      const dropAutoUi = () => {
        const ws = node.widgets;
        if (!ws) return;
        for (let i = ws.length - 1; i >= 0; i--) {
          const w = ws[i];
          if (w && w.name === WIDGET && w.type !== "div") {
            w.serialize = false;
            if (w.options) w.options.serialize = false;
            ws.splice(i, 1);
          }
        }
      };
      dropAutoUi();

      // shared listeners
      let seenLists;
      const onLists = () => {
        if (removed || seenLists === LISTS) return;
        seenLists = LISTS;
        // the registry has arrived: check the state against it, and give
        // every patch an entry
        st = sanitize(st);
        up.refresh();
        renderHead(); renderRail(); renderRefs();
      };
      const onModelStatus = () => { if (open.model || query.trim()) renderRail(); };
      STATUS_LISTENERS.add(onModelStatus);
      LIST_LISTENERS.add(onLists);
      PREF_LISTENERS.add(applyPrefs);

      node.onDrawBackground = function () {};
      const _added = node.onAdded;
      node.onAdded = function () {
        removed = false;
        story.revive();
        if (_added) _added.apply(this, arguments);
        dropAutoUi();
        registerIo();
        Promise.all([loadLists(), loadPrefs(), loadPresets()]).then(() => {
          if (removed) return;
          if (seenLists !== LISTS) onLists();
          else if (open.presets || query.trim()) renderRail();
          loadRefmodLib();
        });
        loadLLM();
      };
      const _removed = node.onRemoved;
      node.onRemoved = function () {
        handOver();
        try { saveView(); songAudio.pause(); } catch { /* the strip was never set up */ }
        removed = true; live.hide(); closeMenu?.(); voiceSound.pause();
        if (registered) { HANDLERS.delete(registered); registered = null; }
        clearInterval(tTick); tTick = null;
        clearInterval(vueTick);
        for (const close of [...overlays]) { try { close(); } catch { /* */ } }
        api.removeEventListener("execution_start", onStart);
        api.removeEventListener("progress", onProgress);
        api.removeEventListener("execution_success", onSuccess);
        api.removeEventListener("execution_error", onError);
        api.removeEventListener("execution_interrupted", onInterrupted);
        api.removeEventListener("h3mc.upscale", onUpscale);
        holdStop();
        for (const ev of ["pointerup", "pointercancel", "blur"]) window.removeEventListener(ev, holdStop);
        LIST_LISTENERS.delete(onLists);
        STATUS_LISTENERS.delete(onModelStatus);
        PREF_LISTENERS.delete(applyPrefs);
        document.removeEventListener("fullscreenchange", paintFull);
        if (document.fullscreenElement === root) document.exitFullscreen().catch(() => {});
        if (root.classList.contains("nx-fill")) unfill();
        window.removeEventListener("focus", lookAgain);
        document.removeEventListener("visibilitychange", onVisible);
        songAudio.pause(); songAudio.removeAttribute("src"); songSize.disconnect(); roomSize.disconnect();
        low.destroy(); up.destroy(); lyrics.destroy(); story.destroy(); clearTimeout(storyWait);
        if (_removed) _removed.apply(this, arguments);
      };

      // first paint
      applyPrefs();
      renderRail();
      renderRefs();
      renderStrip();
      renderPromptMode();
      loadChain();
      loadTakes();
      up.refresh();
    };
  },
});
