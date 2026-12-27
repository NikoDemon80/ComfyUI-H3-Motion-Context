"""What each clip carries for H3 Chain Upscale: its conditioning and LoRAs.

Save Latent can store, in the clip's own file:

    conditioning    the encoded prompt and reference images, exactly as
                    the clip was made with them. Every tensor is stored
                    as its own entry (cond.0, cond.1, ...), and the lists,
                    dicts, numbers and text around them as JSON in the
                    file's labels. Anything else stops the save, naming
                    where it sits, so a clip never carries half of it.
    loras           the LoRAs on the model that made the clip, in the
                    order they were applied, with their model strengths
                    and a quick fingerprint of each file. ComfyUI's loaded
                    model keeps no LoRA file names, so they are read from
                    the workflow being run: back from Save Latent to its
                    samplers, then along their model inputs.

H3 Chain Upscale then refines each clip with its own conditioning, and,
with LoRAs "from the clip", with its own LoRAs: it copies the wired model,
removes every LoRA on the copy and applies the clip's from models/loras
with ComfyUI's own LoRA code. The wired model is never changed.

The conditioning and graph code is torch-free, so it is tested on its own
(tests/_clip_record_test.py).
"""

import hashlib
import json
import logging
import os
import re
import uuid

_LOG = logging.getLogger("h3_motion_context")

PREFIX = "h3_motion_context: clip record"
COND_PREFIX = "cond."
COND_LABEL = "conditioning"
LORAS_LABEL = "loras"
LORAS_TEXT = "loras_text"
LORAS_PROBLEM = "loras_problem"
# Another pack's upscale protection for this clip, as its node recorded it
# on the latent's note: {"class": node class name, "settings": {...}}
GUARD_LABEL = "upscale_guard"
LABELS = (COND_LABEL, LORAS_LABEL, LORAS_TEXT, LORAS_PROBLEM, GUARD_LABEL)
FROM_CLIP = "from the clip"
FROM_WIRE = "from the wire"
LORA_SOURCES = (FROM_CLIP, FROM_WIRE)
FINGERPRINT_BYTES = 1024 * 1024


# ===========================================================================
# conditioning to and from tensors plus JSON
# ===========================================================================

def _is_tensor(value):
    return (hasattr(value, "shape") and hasattr(value, "dtype")
            and not isinstance(value, (str, bytes)))


def _where(path):
    return "".join("[%r]" % p for p in path) or "the top"


def pack_conditioning(conditioning):
    """(tensors, structure): every tensor of the conditioning under its own
    name, and the rest as JSON text naming them. Raises ValueError, saying
    where, for anything that is neither a tensor nor plain data."""
    tensors = {}

    def walk(value, path):
        if value is None:
            return {"t": "none"}
        if isinstance(value, bool):
            return {"t": "bool", "v": value}
        if isinstance(value, int):
            return {"t": "int", "v": value}
        if isinstance(value, float):
            return {"t": "float", "v": repr(value)}
        if isinstance(value, str):
            return {"t": "str", "v": value}
        if _is_tensor(value):
            name = "%s%d" % (COND_PREFIX, len(tensors))
            if hasattr(value, "detach"):
                value = value.detach().cpu().contiguous().clone()
            else:
                import numpy as np
                value = np.array(value, copy=True)
            tensors[name] = value
            return {"t": "tensor", "k": name}
        if isinstance(value, (list, tuple)):
            return {"t": "list" if isinstance(value, list) else "tuple",
                    "v": [walk(x, path + [i]) for i, x in enumerate(value)]}
        if isinstance(value, dict):
            items = []
            for key, item in value.items():
                if not isinstance(key, (str, int, float, bool)) \
                        and key is not None:
                    raise ValueError(
                        "%s: the conditioning has a %s key at %s, which "
                        "cannot be saved with the clip."
                        % (PREFIX, type(key).__name__, _where(path)))
                items.append([walk(key, path), walk(item, path + [key])])
            return {"t": "dict", "v": items}
        raise ValueError(
            "%s: the conditioning holds a %s at %s, which cannot be saved "
            "with the clip. Unwire Save Latent's conditioning for this "
            "workflow; Chain Upscale then needs the conditioning wired, as "
            "before." % (PREFIX, type(value).__name__, _where(path)))

    tree = walk(conditioning, [])
    return tensors, json.dumps(tree, separators=(",", ":"))


def unpack_conditioning(tensors, structure):
    """The conditioning back from pack_conditioning's two halves."""
    def build(node):
        kind = node["t"]
        if kind == "none":
            return None
        if kind in ("bool", "int", "str"):
            return node["v"]
        if kind == "float":
            return float(node["v"])
        if kind == "tensor":
            if node["k"] not in tensors:
                raise ValueError("%s: the clip's file is missing %s of its "
                                 "conditioning." % (PREFIX, node["k"]))
            return tensors[node["k"]]
        if kind == "list":
            return [build(x) for x in node["v"]]
        if kind == "tuple":
            return tuple(build(x) for x in node["v"])
        if kind == "dict":
            return {build(k): build(v) for k, v in node["v"]}
        raise ValueError("%s: unknown conditioning part %r." % (PREFIX, kind))
    return build(json.loads(structure))


# ===========================================================================
# LoRAs, read from the workflow being run
# ===========================================================================

SKIP_INPUTS = frozenset(("clip", "vae", "audio_vae", "model"))
CONDITION_INPUTS = ("positive", "conditioning", "cond")


def _links(node):
    """(input name, source node id) for every wired input."""
    out = []
    for name, value in (node.get("inputs") or {}).items():
        if (isinstance(value, (list, tuple)) and len(value) == 2
                and isinstance(value[0], (str, int))
                and isinstance(value[1], int)):
            out.append((name, str(value[0])))
    return out


def _samples(node):
    """True for a sampler or guider: it takes a model and a prompt."""
    inputs = node.get("inputs") or {}
    kind = str(node.get("class_type") or "")
    return ("model" in inputs and (
        any(c in inputs for c in CONDITION_INPUTS)
        or re.search(r"guider|sampler", kind, re.I) is not None))


def _natural(key):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", key)]


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _loras_in(node_id, node):
    """(LoRAs this node applies to the model, problem). LoRAs is None when
    the node is not a LoRA loader."""
    inputs = node.get("inputs") or {}
    kind = str(node.get("class_type") or "?")
    found, seen = [], False
    if "lora_name" in inputs:
        seen = True
        name = inputs.get("lora_name")
        strength = _number(inputs.get("strength_model",
                                      inputs.get("strength")))
        if not isinstance(name, str) or strength is None:
            return None, ("%s (node %s) gets its LoRA or strength from "
                          "another node, so it could not be read"
                          % (kind, node_id))
        found.append((name, strength))
    for key in sorted(inputs, key=_natural):
        entry = inputs[key]
        if not isinstance(entry, dict) or "lora" not in entry:
            continue
        seen = True
        if entry.get("on", True) is False:
            continue
        name = entry.get("lora")
        strength = _number(entry.get("strength",
                                     entry.get("strength_model", 1.0)))
        if not isinstance(name, str) or strength is None:
            return None, ("%s (node %s) has a LoRA entry %r that could not "
                          "be read" % (kind, node_id, key))
        found.append((name, strength))
    if not seen:
        if "lora" in kind.lower():
            return None, ("%s (node %s) looks like a LoRA loader, but its "
                          "LoRAs could not be read" % (kind, node_id))
        return None, None
    return [(n, s) for n, s in found
            if n and n.lower() != "none" and s != 0.0], None


def live_graph(graph):
    """Every node of the run by id, the ones a loop made while running
    included. ComfyUI's PROMPT is the workflow as it was queued: a loop's
    later rounds run on copies with ids of their own, which only its
    DYNPROMPT knows. A plain dict is used as it is."""
    if graph is None or isinstance(graph, dict):
        return graph or {}
    return {node_id: graph.get_node(node_id)
            for node_id in graph.all_node_ids()}


def output_linked(graph, unique_id, slot):
    """True when any node in the run takes output `slot` of node
    `unique_id` as an input."""
    for spec in graph.values():
        for value in ((spec or {}).get("inputs") or {}).values():
            if (isinstance(value, (list, tuple)) and len(value) == 2
                    and str(value[0]) == str(unique_id)
                    and isinstance(value[1], int) and value[1] == int(slot)):
                return True
    return False


def _switched(graph, value, hops=8):
    """True or False for a switch's setting: the setting itself, or the
    on/off node wired into it. None when it can't be told."""
    while isinstance(value, (list, tuple)) and hops > 0:
        inputs = (graph.get(str(value[0])) or {}).get("inputs") or {}
        value = inputs.get("value", inputs.get("boolean"))
        hops -= 1
    return value if isinstance(value, bool) else None


def _loras_above(graph, node_id):
    """Whether any LoRA is applied upstream of this node."""
    queue, seen = [node_id], set()
    while queue:
        node_id = queue.pop()
        node = graph.get(node_id)
        if node_id in seen or node is None:
            continue
        seen.add(node_id)
        loras, problem = _loras_in(node_id, node)
        if loras or problem:
            return True
        queue += [src for name, src in _links(node)
                  if name not in ("clip", "vae", "audio_vae")]
    return False


def _model_source(graph, node_id, node):
    """(the node this one's model comes from or None, problem). An If/Else
    Switch gives the side that is on. A node with no model input is a
    loader, unless LoRAs come in through it some other way."""
    links = dict(_links(node))
    if "model" in links:
        return links["model"], None
    kind = str(node.get("class_type") or "?")
    if "on_true" in links or "on_false" in links:
        on = _switched(graph, (node.get("inputs") or {}).get("switch"))
        if on is not None:
            return links.get("on_true" if on else "on_false"), None
    elif len(links) == 1:
        return next(iter(links.values())), None
    if any(_loras_above(graph, src) for src in links.values()):
        return None, ("the model goes through %s (node %s), and which of its "
                      "LoRAs are in use could not be read" % (kind, node_id))
    return None, None


def lora_chain(graph, start_id, depth=256):
    """(LoRAs, problem) on the model of every sampler upstream of node
    start_id, in the order they were applied: [(file name, strength)].
    problem is None when they were read; otherwise LoRAs is None."""
    graph = graph or {}
    start = graph.get(str(start_id))
    if start is None:
        return None, "Save Latent is not in the workflow being run"
    heads, queue, seen = [], [str(start_id)], set()
    while queue:
        node_id = queue.pop()
        if node_id in seen or node_id not in graph:
            continue
        seen.add(node_id)
        node = graph[node_id]
        if node_id != str(start_id) and _samples(node):
            heads += [src for name, src in _links(node) if name == "model"]
        for name, src in _links(node):
            if name not in SKIP_INPUTS:
                queue.append(src)
    if not heads:
        return [], None
    chains = []
    for head in dict.fromkeys(heads):
        nodes, node_id = [], head
        for _ in range(depth):
            node = graph.get(node_id)
            if node is None:
                break
            loras, problem = _loras_in(node_id, node)
            if problem:
                return None, problem
            if loras is not None:
                nodes.append(loras)
            node_id, problem = _model_source(graph, node_id, node)
            if problem:
                return None, problem
            if node_id is None:
                break
        # walked from the sampler back to the model loader: applied the
        # other way round, each loader's own list in its own order
        chains.append([lora for loras in reversed(nodes) for lora in loras])
    if any(c != chains[0] for c in chains[1:]):
        return None, ("the samplers feeding Save Latent use different "
                      "LoRAs (%s), so one list cannot describe the clip"
                      % "; ".join(lora_text(c) or "none" for c in chains))
    return chains[0], None


def lora_text(loras):
    return ", ".join("%s %.2f" % (os.path.splitext(os.path.basename(n))[0],
                                  s) for n, s in loras)


def file_fingerprint(path):
    """Size plus a hash of the start and end: quick, and changes when the
    file is replaced by another under the same name."""
    size = os.path.getsize(path)
    digest = hashlib.sha1(str(size).encode())
    with open(path, "rb") as handle:
        digest.update(handle.read(FINGERPRINT_BYTES))
        if size > FINGERPRINT_BYTES:
            handle.seek(max(FINGERPRINT_BYTES, size - FINGERPRINT_BYTES))
            digest.update(handle.read(FINGERPRINT_BYTES))
    return digest.hexdigest()[:16]


def weight_stamp(path, stat=None):
    """A quick fingerprint of a weights file, made without reading it: its
    real location, size, dates and file ID. A file swapped for another of
    the same size and date still gets a new one. Only the fingerprint is
    stored with an upscale."""
    st = stat if stat is not None else os.stat(path)
    identity = (os.path.normcase(os.path.realpath(path)), st.st_size,
                st.st_mtime_ns, st.st_ctime_ns, st.st_dev, st.st_ino)
    return hashlib.sha256(repr(identity).encode()).hexdigest()


def lora_labels(loras, find):
    """The labels a clip records for its LoRAs. find(name) gives a LoRA's
    full path, or None."""
    entries = []
    for name, strength in loras:
        path = find(name)
        entries.append({"name": name, "strength": strength,
                        "fingerprint": file_fingerprint(path)
                        if path and os.path.isfile(path) else None})
    return {LORAS_LABEL: json.dumps(entries), LORAS_TEXT: lora_text(loras)}


def read_record(labels):
    """What a clip's labels say: (has conditioning, LoRA entries or None
    when not recorded, problem)."""
    labels = labels or {}
    loras = None
    if LORAS_LABEL in labels:
        try:
            loras = json.loads(labels[LORAS_LABEL])
        except ValueError:
            return COND_LABEL in labels, None, "its LoRA record is damaged"
    return COND_LABEL in labels, loras, labels.get(LORAS_PROBLEM)


# ===========================================================================
# another pack's upscale protection, recorded per clip
# ===========================================================================

def guard_text(note):
    """The upscale_guard record on a latent's note, as the text Save Latent
    stores, or None when the note has none. A record that is not
    {"class": text, "settings": {...}} with plain values stops the save,
    so a clip never carries one Chain Upscale cannot read back."""
    if not isinstance(note, dict) or note.get(GUARD_LABEL) is None:
        return None
    record = note[GUARD_LABEL]
    if not isinstance(record, dict) \
            or not isinstance(record.get("class"), str) \
            or not record["class"] \
            or not isinstance(record.get("settings"), dict):
        raise ValueError(
            "%s: the latent's upscale_guard record is %r. It has to be "
            "{\"class\": node class name, \"settings\": {settings by "
            "name}}. Update the pack whose node wrote it." % (PREFIX, record))
    try:
        return json.dumps({"class": record["class"],
                           "settings": record["settings"]}, sort_keys=True)
    except (TypeError, ValueError) as error:
        raise ValueError(
            "%s: %s's upscale_guard settings cannot be saved as text (%s). "
            "Update that pack." % (PREFIX, record["class"], error))


def read_guard(labels):
    """(record, problem) from a clip's labels: the {"class", "settings"}
    record, or None when the clip recorded none."""
    text = (labels or {}).get(GUARD_LABEL)
    if text is None:
        return None, None
    try:
        record = json.loads(text)
    except ValueError:
        return None, "its upscale protection record is damaged"
    if not isinstance(record, dict) or not isinstance(
            record.get("class"), str) or not isinstance(
            record.get("settings"), dict):
        return None, "its upscale protection record is damaged"
    return record, None


# ===========================================================================
# the clip's LoRAs on a copy of the wired model
# ===========================================================================

_LORA_FILES = {}
_LORA_STAMPS = {}
LORA_CACHE = 4


def lora_file(path):
    """(state dict, metadata) of a LoRA file, read once and kept (the last
    LORA_CACHE files, keyed by path and change time). Shared by Chain
    Upscale and Nexus, so the same LoRA is never held twice."""
    import comfy.utils
    # Nexus looks files up in this cache by path and change time, so the
    # key stays that. A hit is also checked against the full fingerprint.
    stat = os.stat(path)
    key = (path, stat.st_mtime)
    stamp = weight_stamp(path, stat)
    if key not in _LORA_FILES or _LORA_STAMPS.get(key) != stamp:
        for old in list(_LORA_STAMPS):
            if old[0] == path or old not in _LORA_FILES:
                _LORA_FILES.pop(old, None)
                del _LORA_STAMPS[old]
        if len(_LORA_FILES) >= LORA_CACHE:
            _LORA_FILES.clear()
            _LORA_STAMPS.clear()
        try:
            loaded = comfy.utils.load_torch_file(path, safe_load=True,
                                                 return_metadata=True)
        except TypeError:
            # a ComfyUI from before LoRA metadata was passed along
            loaded = comfy.utils.load_torch_file(path, safe_load=True)
        if isinstance(loaded, tuple):
            loaded = (loaded[0], loaded[1] if len(loaded) > 1 else None)
        else:
            loaded = (loaded, None)
        _LORA_FILES[key] = loaded
        _LORA_STAMPS[key] = stamp
    return _LORA_FILES[key]


def strip_loras(model):
    """A copy of the model with every LoRA removed. The model handed in is
    not changed. Attention and speed patches are not LoRAs and stay."""
    copy = model.clone()
    if not isinstance(getattr(copy, "patches", None), dict):
        raise RuntimeError(
            "%s: this ComfyUI no longer keeps LoRAs where this pack expects "
            "them, so they cannot be swapped. Set LoRAs to 'from the wire' "
            "and wire the clip's LoRAs yourself, and update this pack."
            % PREFIX)
    removed = len(copy.patches)
    copy.patches = {}
    if hasattr(copy, "patches_uuid"):
        copy.patches_uuid = uuid.uuid4()
    return copy, removed


def apply_loras(model, entries, find, label):
    """model with the recorded LoRAs applied, in order, with ComfyUI's own
    LoRA code. find(name) gives a LoRA's full path, or None. Refuses when
    a file is missing; warns when a file changed since the clip."""
    import comfy.sd
    import comfy.utils

    for entry in entries:
        name, strength = entry["name"], float(entry["strength"])
        path = find(name)
        if not path or not os.path.isfile(path):
            raise ValueError(
                "%s: %s was made with the LoRA %s, which is not in "
                "models/loras any more. Put it back under the same name, or "
                "set LoRAs to 'from the wire'." % (PREFIX, label, name))
        want = entry.get("fingerprint")
        if want and file_fingerprint(path) != want:
            _LOG.warning("%s: %s: the LoRA file %s has changed since the "
                         "clip was made; using it as it is now", PREFIX,
                         label, name)
        model, _ = comfy.sd.load_lora_for_models(model, None,
                                                 lora_file(path)[0], strength,
                                                 0)
    return model
