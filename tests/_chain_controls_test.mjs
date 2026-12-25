// node tests/_chain_controls_test.mjs — no server, files or render queue.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

const src = readFileSync(new URL("../web/h3_motion_context.js", import.meta.url), "utf8");
const element = () => ({
  classList: { toggle() {} }, addEventListener() {},
  append(...children) { this.children = children; },
});
const document = { head: { appendChild() {} }, createElement: element };
const api = new EventTarget();
const emit = (id, type = "execution_success") =>
  api.dispatchEvent(new CustomEvent(type, { detail: { prompt_id: id } }));
const tick = () => new Promise((resolve) => setImmediate(resolve));
const graph = { _nodes: [] };
const widget = (name, value) => ({ name, value });
const a = widget("clip_index", 0), b = widget("clip_index", 1);
const path = widget("latent_path", "test"), folder = widget("folder", "output");
const load = { id: 1, comfyClass: "MiniMaxH3MotionContextLoadLatent", widgets: [a, path, folder] };
const save = { id: 2, comfyClass: "MiniMaxH3MotionContextSaveLatent", widgets: [b] };
graph._nodes.push(load, save);
const calls = [], renders = [];
let lookup = () => ({ exists: false }), clear = () => ({ removed: 2 });
api.fetchApi = async (route, { body }) => {
  const data = JSON.parse(body);
  calls.push({ route, data });
  const result = await (route.endsWith("slot_exists") ? lookup()
    : route.endsWith("clear_target") ? { target: data.latent_path } : clear());
  return { ok: !result.error, json: async () => result };
};
let early = false, seed = 0;
const send = api.queuePrompt = async (number, prompt, options) => {
  if (prompt.external) return { prompt_id: "other" };
  assert.equal(options.partialExecutionTargets, undefined);
  assert.equal(options.previewMethod, "auto");
  const id = `job-${renders.push([a.value, b.value, seed])}`;
  if (early) emit(id);
  return { prompt_id: id };
};
const app = {
  graph, registerExtension(ext) { this.ext = ext; },
  async queuePrompt(number, count, { queueNodeIds }) {
    // Installed QueueSubmission passes the exact queueNodeIds object to
    // api.queuePrompt and returns a boolean after all afterQueued hooks.
    assert.equal(number, 0);
    assert.equal(count, 1);
    assert.equal(!!queueNodeIds?.length, false);
    await api.queuePrompt(0, { external: true }, { partialExecutionTargets: [] });
    emit("other");
    await api.queuePrompt(number, {}, { partialExecutionTargets: queueNodeIds, previewMethod: "auto" });
    seed++;
    await api.queuePrompt(0, { external: true });
    return true;
  },
};
runInNewContext(src.replace(/^import .*$/gm, ""), { api, app, document, setTimeout, clearTimeout });
class Controller {
  constructor(id) {
    this.id = id;
    this.graph = graph;
    this.widgets = [widget("segments", 2)];
    graph._nodes.push(this);
    this.onNodeCreated();
  }
  addDOMWidget(_, __, root) {
    const [one, two, three, meta] = root.children;
    this.meta = meta;
    [this.approve, this.reroll, this.chain, this.reset, this.clear] =
      [...one.children, ...two.children, ...three.children].map((el) =>
        () => el.onclick({ stopPropagation() {} }));
  }
}
await app.ext.beforeRegisterNodeDef(Controller, { name: "MiniMaxH3MotionContextChain" });
const one = new Controller(3), two = new Controller(4);
let resolve;
lookup = () => new Promise((r) => { resolve = r; });
const pending = one.chain();
await two.approve();
await one.chain(); // Stop while waiting for slot 1
resolve({ exists: true });
await pending;
for (const failed of [() => ({ error: "bad" }), () => ({}), () => { throw Error("offline"); }]) {
  lookup = failed;
  await one.chain();
}
assert.equal(renders.length, 0);
lookup = () => ({ exists: false });
await one.chain();
assert.equal(api.queuePrompt, send);
for (const type of ["execution_success", "execution_error", "execution_interrupted"]) {
  emit("other", type);
  emit(undefined, type);
}
await two.chain();
await two.clear();
assert.deepEqual(renders, [[0, 1, 0]]);
emit("job-1");
emit("job-1");
await tick();
assert.deepEqual(renders, [[0, 1, 0], [1, 2, 1]]);
emit("job-2");
await tick();
assert.equal(renders.length, 2);
await one.reset();
lookup = () => ({ exists: true });
early = true;
await one.chain();
await tick();
assert.deepEqual(renders.slice(2), [[1, 2, 2], [2, 3, 3]]);
early = false;
const queue = app.queuePrompt;
for (const failed of [async () => false, async () => { throw Error("offline"); }, async () => true]) {
  app.queuePrompt = failed;
  await one.chain();
  assert.equal(api.queuePrompt, send);
  assert.deepEqual([a.value, b.value], [2, 3]);
}
// ComfyUI took the prompt but another output has an error: the app says
// false, and the chain still goes on
const partly = async (number, count, { queueNodeIds }) => {
  await api.queuePrompt(number, { output: { 2: { class_type: save.comfyClass }, 9: { class_type: "SaveImage" } } },
    { partialExecutionTargets: queueNodeIds, previewMethod: "auto" });
  return false;
};
const plain = api.queuePrompt;
let errors = { 9: { dependent_outputs: ["9"] } };
const wasRenders = renders.length;
const ids = [];
api.queuePrompt = async (...args) => {
  const r = { ...await plain(...args), node_errors: errors };
  ids.push(r.prompt_id);
  return r;
};
app.queuePrompt = partly;
await one.reset();
lookup = () => ({ exists: false });
await one.chain();
assert.match(one.meta.textContent, /2 left.*another node has an error/);
emit(ids[0]);
await tick();
assert.deepEqual(renders.slice(wasRenders).map((r) => r.slice(0, 2)), [[0, 1], [1, 2]]);
emit(ids[1]);
await tick();
await one.approve();
assert.deepEqual([a.value, b.value], [2, 3], "Approve keeps its new slots");
emit(ids[2]);
// the error is on the way to Save: no latent, so stop and step back
errors = { 7: { dependent_outputs: ["9", "2"] } };
await one.approve();
assert.deepEqual([a.value, b.value], [2, 3]);
assert.match(one.meta.textContent, /Save Latent can't run/);
api.queuePrompt = plain;
renders.length = wasRenders;
app.queuePrompt = queue;
a.value = 9997;
b.value = 9998;
await one.chain();
emit("job-5");
await tick();
await one.approve();
assert.equal(renders.length, 5);
assert.deepEqual([a.value, b.value], [9998, 9999]);
await one.reset();
await one.chain();
await one.chain();
await two.clear();
emit("job-6");
await tick();
assert.equal(renders.length, 6);
await one.chain();
one.onRemoved();
emit("job-7");
await tick();
assert.equal(renders.length, 7);
await two.reroll();
emit("job-8", "execution_interrupted");
await two.approve();
emit("job-9", "execution_error");
assert.equal(renders.length, 9);

calls.length = 0;
folder.value = "input";
await two.clear();
folder.value = "output";
for (const value of ["", ".", "clip.safetensors"]) {
  path.value = value;
  await two.clear();
}
path.value = "one";
load.inputs = [{ name: "latent_path", link: 5 }];
await two.clear();
load.inputs = [];
graph._groups = [{ _nodes: [two, load, save, { ...load, id: 5 }] }];
graph._nodes.push(graph._groups[0]._nodes[3]);
await two.clear();
graph._nodes.pop();
graph._groups = [];
assert.equal(calls.length, 0);
await two.clear();
path.value = "two";
await two.clear();
assert.ok(calls.every(({ route }) => route.endsWith("clear_target")));
assert.match(two.meta.textContent, /output\/two/);
await two.clear();
assert.ok(calls.at(-1).route.endsWith("clear_latents"));
assert.deepEqual(calls.at(-1).data, { folder: "output", latent_path: "two", confirm: "two" });
assert.match(two.meta.textContent, /Removed 2/);
clear = () => ({ error: "queue busy" });
await two.clear();
await two.clear();
assert.match(two.meta.textContent, /queue busy/);
one.onAdded();
await one.clear();
one.onRemoved();
one.onAdded();
await one.clear();
assert.ok(calls.slice(-2).every(({ route }) => route.endsWith("clear_target")));
await one.reset();
assert.deepEqual([a.value, b.value], [0, 1]);

// segments plugged in: Chain counts the number on the node it comes from,
// not the box underneath the link (GitHub: a linked 2 over a box of 0 ran
// without end)
const seg = two.widgets[0];
seg.value = 0;
const easyInt = { id: 50, type: "easy int", widgets: [widget("value", 2)] };
const reroute = { id: 51, type: "Reroute", inputs: [{ name: "", link: 78 }], widgets: [] };
graph._nodes.push(easyInt, reroute);
graph.links = new Map([[77, { origin_id: 51, origin_slot: 0 }], [78, { origin_id: 50, origin_slot: 0 }]]);
two.inputs = [{ name: "segments", link: 77 }];
let done = renders.length;
await two.chain();
assert.equal(renders.length, done + 1);
assert.match(two.meta.textContent, /2 left/);
emit(`job-${done + 1}`);
await tick();
assert.equal(renders.length, done + 2);
emit(`job-${done + 2}`);
await tick();
assert.equal(renders.length, done + 2, "a linked 2 makes 2 clips, then stops");
assert.equal(seg.value, 0, "the box underneath is left alone");
// a node that only knows its number during a run: refused, nothing queued
const math = { id: 52, type: "SimpleMath+", widgets: [widget("value", "a*2")] };
graph._nodes.push(math);
graph.links.set(77, { origin_id: 52, origin_slot: 0 });
done = renders.length;
await two.chain();
assert.equal(renders.length, done);
assert.match(two.meta.textContent, /isn't known until it runs/);
// a link that leads nowhere: refused too
graph.links.delete(77);
await two.chain();
assert.equal(renders.length, done);
// unplugged again: the box counts
two.inputs = [];
seg.value = 1;
await two.reset();
lookup = () => ({ exists: false });
await two.chain();
assert.equal(renders.length, done + 1);
emit(`job-${done + 1}`);
await tick();
assert.equal(renders.length, done + 1);
console.log("Chain controls passed");
