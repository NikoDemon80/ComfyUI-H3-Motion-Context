// H3 Motion Context Story: the node's side of the panel (h3_story_panel.js).
//
// One DOM widget named "story_ui". getValue serializes the panel's story
// settings ({version, story}); story_node.py reads them at queue time.
// The LLM setup is Nexus's (this computer's prefs, never the workflow).
// The panel asks for the story with the workflow as the queue would send
// it, so it always shows the story this workflow renders.

import { app } from "../../scripts/app.js";
import { DEFAULTS, createStoryPanel, post } from "./h3_story_panel.js";

const NODE_ID = "MiniMaxH3MotionContextStory";
const WIDGET = "story_ui";
const BASE = "/h3_motion_context/story";

// the parts of the workflow the panel shows: H3's nodes, everything wired
// into them that leads to a picture, video, sound or number, and Motion
// Context's own settings. When they change, the panel reloads
const watched = (graph) => {
  const seen = {};
  const follow = (id, hops) => {
    const n = graph[id];
    if (!n || seen[id] || hops < 0) return;
    seen[id] = n;
    for (const v of Object.values(n.inputs || {})) if (Array.isArray(v)) follow(v[0], hops - 1);
  };
  for (const [id, n] of Object.entries(graph)) {
    if (/^(MiniMaxH3ReferenceToVideo|MiniMaxH3ImageToVideo|EmptyMiniMaxH3LatentAV)$/.test(n.class_type)) {
      seen[id] = Object.entries(n.inputs || {}).filter(([k]) => /ref_|_frame$|^length$/.test(k));
      for (const [, v] of seen[id]) if (Array.isArray(v)) follow(v[0], 8);
    } else if (/^MiniMaxH3MotionContext(SaveLatent)?$/.test(n.class_type)) {
      seen[id] = ["context_length", "geiru_drop", "filename_prefix", "clip_index"].map((k) => n.inputs?.[k]);
    }
  }
  return JSON.stringify(seen);
};

const workflow = async () => (await app.graphToPrompt()).output || {};

app.registerExtension({
  name: "H3MotionContext.Story",

  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE_ID) return;
    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const r = onNodeCreated?.apply(this, arguments);
      const node = this;
      let st = { ...DEFAULTS, ref_notes: {}, extra_refs: [] };
      const story = createStoryPanel({
        id: () => node.id,
        state: () => st,
        touch: () => node.setDirtyCanvas?.(true, true),
        ask: async (path, more = {}) => post(`${BASE}/${path}`, { graph: await workflow(), ui: st, node: String(node.id), ...more }),
        watch: async () => watched(await workflow()),
      });
      const root = story.root;

      const auto = this.widgets?.findIndex((w) => w.name === WIDGET);
      if (auto >= 0) this.widgets.splice(auto, 1);
      const panel = this.addDOMWidget(WIDGET, "div", root, {
        hideOnZoom: false,
        getValue: () => JSON.stringify({ version: 1, story: st }),
        setValue: (v) => {
          try {
            const o = JSON.parse(v);
            const s = o?.story && typeof o.story === "object" ? o.story : null;
            if (s) st = { ...DEFAULTS, ...s, ref_notes: { ...(s.ref_notes || {}) }, extra_refs: [...(s.extra_refs || [])] };
            story.bind();
            setTimeout(story.load, 50);
          } catch (e) { console.warn("[Story] restore failed:", e); }
        },
      });
      this.setSize([460, 760]);

      // The panel's height comes from the node's size, never from what's in
      // it, so it always scrolls inside the node, however ComfyUI draws
      // the node and whichever sections are open.
      const fit = () => {
        const top = Number.isFinite(panel?.last_y) ? panel.last_y : Number.isFinite(panel?.y) ? panel.y : 40;
        const h = Math.max(160, Math.floor((node.size?.[1] || 760) - top - 10));
        if (root.style.height !== `${h}px`) {
          root.style.height = `${h}px`;
          root.style.maxHeight = `${h}px`;
        }
      };
      const onResize = this.onResize;
      this.onResize = function () {
        const out = onResize?.apply(this, arguments);
        fit();
        return out;
      };
      const onDraw = this.onDrawForeground;
      this.onDrawForeground = function () {
        const out = onDraw?.apply(this, arguments);
        fit();
        return out;
      };
      const fitTimer = setInterval(fit, 500);   // for node styles that don't draw on the canvas
      fit();
      setTimeout(story.load, 300);

      const onRemoved = this.onRemoved;
      this.onRemoved = function () {
        story.destroy();
        clearInterval(fitTimer);
        return onRemoved?.apply(this, arguments);
      };
      return r;
    };
  },
});
