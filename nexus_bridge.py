"""Call other ComfyUI nodes by name, the way a graph would.

Ported from H3 Oasis's comfy_bridge.py with only the log prefix changed.
Nexus runs core H3 nodes and optional third-party patches (KJNodes, the
SLA pack, ComfyUI-GGUF) through NODE_CLASS_MAPPINGS instead of copying
their code, so it always matches what is installed. Works for both node
styles:

  - classic classes:  INPUT_TYPES / FUNCTION / method returning a tuple
  - v3 io.ComfyNode:  define_schema() / classmethod execute()

call_node() fills required inputs it was not given from the node's own
defaults, then drops any the target does not accept: a v3 node forwards
everything to execute(), so an extra default would crash a narrow
execute(model) and read like the patch being skipped.
"""

import inspect


def node_class(class_name):
    import nodes as _n
    cls = _n.NODE_CLASS_MAPPINGS.get(class_name)
    if cls is None:
        raise RuntimeError(
            "[Nexus] Node '%s' is not installed in this ComfyUI." % class_name)
    return cls


def has_node(class_name):
    """True when a node class is installed."""
    try:
        node_class(class_name)
        return True
    except RuntimeError:
        return False


def _fill_defaults(cls, kwargs):
    try:
        req = cls.INPUT_TYPES().get("required", {})
    except Exception:
        return kwargs
    for k, v in req.items():
        if k in kwargs:
            continue
        try:
            spec = v[1] if len(v) > 1 and isinstance(v[1], dict) else {}
            d = spec.get("default",
                         v[0][0] if isinstance(v[0], (list, tuple)) and v[0]
                         else None)
        except Exception:
            d = None
        if d is not None:
            kwargs[k] = d
    return kwargs


def _trim_kwargs(cls, fn_name, kwargs):
    target = "execute" if fn_name in (
        None, "EXECUTE_NORMALIZED", "EXECUTE_NORMALIZED_ASYNC") else fn_name
    raw = inspect.getattr_static(cls, target, None)
    if raw is None:
        return kwargs
    if isinstance(raw, (classmethod, staticmethod)):
        raw = raw.__func__
    try:
        sig = inspect.signature(raw)
    except (TypeError, ValueError):
        return kwargs
    if any(p.kind == inspect.Parameter.VAR_KEYWORD
           for p in sig.parameters.values()):
        return kwargs
    names = {n for n in sig.parameters if n not in ("self", "cls")}
    return {k: v for k, v in kwargs.items() if k in names}


def call_node(class_name, **kwargs):
    """Run an installed node and return its outputs as a tuple."""
    cls = node_class(class_name)
    kwargs = _fill_defaults(cls, kwargs)
    fn_name = getattr(cls, "FUNCTION", None)
    kwargs = _trim_kwargs(cls, fn_name, kwargs)
    if not fn_name:
        out = cls.execute(**kwargs)
    else:
        raw = inspect.getattr_static(cls, fn_name, None)
        if isinstance(raw, (classmethod, staticmethod)):
            out = getattr(cls, fn_name)(**kwargs)
        else:
            out = getattr(cls(), fn_name)(**kwargs)
    if hasattr(out, "args"):
        return tuple(out.args)
    if isinstance(out, dict) and "result" in out:
        return tuple(out["result"])
    if isinstance(out, tuple):
        return out
    return (out,)


def first(class_name, **kwargs):
    """call_node, first output only."""
    return call_node(class_name, **kwargs)[0]
