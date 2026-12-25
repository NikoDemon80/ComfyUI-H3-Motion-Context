"""Nexus plugins: nodes from other packs that Nexus runs on every clip.

A plugin is an ordinary installed node whose class has a NEXUS_PLUGIN
attribute (the Nexus plugin spec, version 1; the README's Plugins section).
Nexus finds it, shows its settings in its own panel section, and runs it on
each clip right before the main sampling pass, with the model and latent
going through every plugin that is on, one after another. Roycho's Geiru
Motion Context Adapter (Geiru Context Suite) is the first.

The node is never placed in the workflow: Nexus runs it the way ComfyUI
would (bridge.call_node). A plugin that also protects the upscale keeps the
h3mc_upscale_guard classmethod; Nexus hands every plugin that is on to
Chain Upscale as a node in its graph, read and never run.
"""

import re

SPEC_VERSION = 1
# what a plugin may say it changes, for the clash warnings
TOUCHES = ("attention", "model", "noise", "latent", "conditioning",
           "upscale_head")
# plugin inputs Nexus fills itself
FILLED = ("model", "latent")
LINK_KINDS = ("MODEL", "LATENT", "CONDITIONING", "CLIP", "VAE", "IMAGE",
              "AUDIO", "MASK", "SIGMAS", "NOISE", "GUIDER", "SAMPLER")
PLAIN_KINDS = ("INT", "FLOAT", "BOOLEAN", "STRING")
_ICON_OK = re.compile(r"^[0-9a-zA-Z.,\- ]{1,600}$")


def _classes():
    import nodes as _n
    return dict(getattr(_n, "NODE_CLASS_MAPPINGS", {}) or {})


def _strs(v):
    return [x for x in v if isinstance(x, str)] if isinstance(v, (list, tuple)) else []


def _kind(decl):
    return decl[0] if isinstance(decl, (list, tuple)) and decl else None


def _opts(decl):
    return decl[1] if isinstance(decl, (list, tuple)) and len(decl) > 1 \
        and isinstance(decl[1], dict) else {}


def describe(node, cls):
    """What Nexus needs of one plugin class, checked against the spec. A
    "problem" says what breaks a rule; such a plugin shows its section with
    the problem in it and stays off."""
    raw = getattr(cls, "NEXUS_PLUGIN", None)
    info = {"node": node, "name": node, "icon": "", "order": [],
            "always_on": [], "lock_when": {}, "touches": [], "guard": False,
            "problem": ""}
    if not isinstance(raw, dict):
        info["problem"] = "Its NEXUS_PLUGIN is not a dictionary."
        return info
    problems = []
    name = raw.get("name")
    if isinstance(name, str) and name.strip():
        info["name"] = name.strip()[:60]
    else:
        problems.append("it has no name")
    try:
        version = int(raw.get("version", SPEC_VERSION))
    except (TypeError, ValueError):
        version = SPEC_VERSION + 1
    if version > SPEC_VERSION:
        problems.append("it was written for plugin spec version %s and this "
                        "Nexus reads version %d. Update Motion Context"
                        % (raw.get("version"), SPEC_VERSION))
    icon = raw.get("icon")
    if isinstance(icon, str) and _ICON_OK.match(icon):
        info["icon"] = icon
    info["order"] = _strs(raw.get("order"))
    info["always_on"] = _strs(raw.get("always_on"))
    lock = raw.get("lock_when")
    if isinstance(lock, dict):
        for field, rule in lock.items():
            if isinstance(field, str) and isinstance(rule, dict):
                rule = {w: _strs(vals) for w, vals in rule.items()
                        if isinstance(w, str) and _strs(vals)}
                if rule:
                    info["lock_when"][field] = rule
    touches = raw.get("touches")
    if not isinstance(touches, (list, tuple)) or not touches:
        problems.append("it does not say what it touches")
    else:
        bad = [t for t in touches if t not in TOUCHES]
        if bad:
            problems.append("it touches %s, which is not one of: %s"
                            % (", ".join(map(str, bad)), ", ".join(TOUCHES)))
        info["touches"] = [t for t in TOUCHES if t in touches]
    info["guard"] = callable(getattr(cls, "h3mc_upscale_guard", None))
    if info["guard"] and "upscale_head" not in info["touches"]:
        problems.append("it guards the upscale (h3mc_upscale_guard) but "
                        "does not list upscale_head in touches")
    if "upscale_head" in info["touches"] and not info["guard"]:
        problems.append("it lists upscale_head but has no "
                        "h3mc_upscale_guard")
    fn = getattr(cls, "FUNCTION", None)
    if not fn or not callable(getattr(cls, fn, None)):
        problems.append("it has no FUNCTION to run")
    try:
        spec = cls.INPUT_TYPES()
    except Exception as e:
        spec = None
        problems.append("its settings could not be read (%s)" % e)
    if isinstance(spec, dict):
        seen = {}
        for section in ("required", "optional"):
            for n, decl in (spec.get(section) or {}).items():
                seen[n] = (section, _kind(decl))
        for need, kind in (("model", "MODEL"), ("latent", "LATENT")):
            if seen.get(need, (None, None))[1] != kind:
                problems.append("it has no %s input (%s)" % (need, kind))
        for n, (section, kind) in seen.items():
            if section == "required" and n not in FILLED \
                    and not isinstance(kind, (list, tuple)) \
                    and kind not in PLAIN_KINDS:
                problems.append("its %s input needs a %s wire, which Nexus "
                                "cannot fill" % (n, kind))
    if problems:
        info["problem"] = ("%s can't run as a Nexus plugin: %s."
                           % (info["name"], "; ".join(problems)))
    return info


def find():
    """Every installed plugin, sorted the way they run: by name."""
    out = []
    for node, cls in _classes().items():
        if isinstance(getattr(cls, "NEXUS_PLUGIN", None), dict):
            try:
                out.append(describe(node, cls))
            except Exception as e:
                out.append({"node": node, "name": node, "icon": "",
                            "order": [], "always_on": [], "lock_when": {},
                            "touches": [], "guard": False,
                            "problem": "%s can't run as a Nexus plugin: %s."
                                       % (node, e)})
    return sorted(out, key=lambda p: (p["name"].lower(), p["node"]))


def get(node):
    """One installed plugin's description, or None."""
    return next((p for p in find() if p["node"] == node), None)


def values(cls, info, given):
    """A plugin's settings from the panel, checked against the node's own
    inputs. A list setting must be one of its choices, a number within its
    limits; anything else, or a setting the panel never set, takes the
    node's default. always_on switches are always on, and a setting its
    lock_when locks takes its default, as the panel shows it."""
    given = given if isinstance(given, dict) else {}
    spec = cls.INPUT_TYPES()
    out, defaults = {}, {}
    for section in ("required", "optional"):
        for name, decl in (spec.get(section) or {}).items():
            kind, opts = _kind(decl), _opts(decl)
            if name in FILLED or kind in LINK_KINDS:
                continue
            v = given.get(name)
            defaults[name] = opts.get(
                "default", list(kind)[0] if isinstance(kind, (list, tuple))
                and kind else None)
            if kind == "BOOLEAN" and name in info["always_on"]:
                v = True
            if isinstance(kind, (list, tuple)):
                choices = list(kind)
                if v not in choices:
                    v = opts.get("default", choices[0] if choices else None)
            elif kind in ("INT", "FLOAT"):
                try:
                    v = int(v) if kind == "INT" else float(v)
                except (TypeError, ValueError):
                    v = opts.get("default")
                if v is not None:
                    if opts.get("min") is not None:
                        v = max(v, opts["min"])
                    if opts.get("max") is not None:
                        v = min(v, opts["max"])
            elif kind == "BOOLEAN":
                v = v if isinstance(v, bool) else opts.get("default")
            elif kind == "STRING":
                v = v if isinstance(v, str) else opts.get("default", "")
            else:
                continue
            if v is not None:
                out[name] = v
    for field, rule in (info.get("lock_when") or {}).items():
        if field in out and defaults.get(field) is not None and any(
                str(out.get(watch)) in vals for watch, vals in rule.items()):
            out[field] = defaults[field]
    return out


def clashes(on):
    """[(first name, second name, [shared touches])] for plugins that are
    on together and change the same thing."""
    out = []
    for i, a in enumerate(on):
        for b in on[i + 1:]:
            shared = [t for t in a["touches"] if t in b["touches"]]
            if shared:
                out.append((a["name"], b["name"], shared))
    return out


def active(st, warn=False):
    """[(description, settings)] for each plugin switched on in the panel,
    in the order they run. A plugin that is on but broken, or two that
    both guard the upscale, stop the run: running without it would make the
    clip quietly unprotected. A plugin that is on but no longer installed
    is skipped with a warning, the way a missing patch node is."""
    import logging
    log = logging.getLogger("h3_motion_context")
    chosen = (st or {}).get("plugins") or {}
    if not isinstance(chosen, dict):
        return []
    classes = _classes()
    on = []
    for info in find():
        entry = chosen.get(info["node"])
        if not (isinstance(entry, dict) and entry.get("on") is True):
            continue
        if info["problem"]:
            raise RuntimeError("[Nexus] " + info["problem"] + " Switch it "
                               "off, or update it.")
        on.append((info, values(classes[info["node"]], info,
                                entry.get("values"))))
    for node, entry in chosen.items():
        if warn and isinstance(entry, dict) and entry.get("on") is True \
                and node not in classes:
            log.warning("[Nexus] The plugin %s is switched on but is not "
                        "installed, so it is skipped.", node)
    for a, b, shared in clashes([i for i, _ in on]):
        if "upscale_head" in shared:
            raise RuntimeError(
                "[Nexus] %s and %s both guard the upscale, and Chain "
                "Upscale holds a clip's head with one guard. Switch one of "
                "them off." % (a, b))
        if warn:
            log.warning("[Nexus] %s and %s both change %s. Check the "
                        "result." % (a, b, " and ".join(shared)))
    return on


def apply(st, model, latent, call_node):
    """Runs every plugin that is on, in order: the model and latent go
    through each. Returns (model, latent, names of the plugins that ran)."""
    names = []
    for info, settings in active(st, warn=True):
        out = call_node(info["node"], model=model, latent=latent, **settings)
        model, latent = out[0], out[1]
        names.append(info["name"])
    return model, latent, names


def keys(st):
    """[(node, settings)] of the plugins that are on, for the stage cache:
    a change here re-samples."""
    return [(info["node"], dict(settings)) for info, settings in active(st)]


def in_graph(graph):
    """Nexus runs plugins itself, so their nodes must not be in the
    workflow too: ComfyUI would run them unwired, and the upscale would see
    two protecting nodes."""
    plugins = {p["node"]: p["name"] for p in find()}
    for node in (graph or {}).values():
        if isinstance(node, dict) and node.get("class_type") in plugins:
            raise ValueError(
                "[Nexus] Remove the %s node from the workflow. Nexus runs it "
                "itself, with the settings in its own section."
                % plugins[node["class_type"]])


def upscale_graph(st, graph):
    """The graph handed to Chain Upscale: the run's own without any plugin
    node, plus every plugin that is on, as a node Chain Upscale can find
    (read, never run)."""
    plugins = {p["node"] for p in find()}
    g = {k: v for k, v in (graph or {}).items()
         if not (isinstance(v, dict) and v.get("class_type") in plugins)}
    for i, (info, settings) in enumerate(active(st)):
        g["nexus_plugin_%d" % i] = {"class_type": info["node"],
                                    "inputs": dict(settings)}
    return g
