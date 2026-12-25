"""H3 Sparse Hold: run the join dense under sparse attention.

WHY

ComfyUI's Model Sparse Attention lets each block of tokens attend only the
key blocks it scores as relevant; the rest of the picture reaches it only
as a summary. On MiniMax H3 its sink_conditioning setting keeps everything
packed in front of the picture exact: the text, references, keyframes
and the sound. The picture itself is left to the sparse selection.

A chained clip's head is in the picture: the frames Motion Context holds
there with a noise mask of 0. The frames right after the join are built
from that head, and under sparse attention they see it only in part, so
the join is what suffers.

WHAT IT DOES

It runs the join dense: the held head and the frames right after it (the
dense_after frames) attend every token exactly, the way they would with
no sparse attention at all. The rest of the clip stays exactly as stock
sparse attention runs it.

The first version did it the other way round: it let every frame of the
clip see the held head exactly. The joins came out clean, but in the
middle of a clip the picture could swap to the reference image, background
and all, while the motion carried on. With the reference and the head the
only things a frame saw sharply, and its own neighboring frames only as a
summary, the reference won once the scene had moved on. Making only the
join dense keeps every other frame as stock sparse has it, which never
did that.

The sparse node already runs some rows dense: with sink_conditioning
exact_kv_and_rows, the sound's rows, which sit right in front of the
picture. That dense stretch is one range from the sound to the start of
the picture, so this widens it on to the end of the join.

WHICH ATTENTION

ComfyUI's own Model Sparse Attention node, method sol-attn, spark-attn or
sla. Its vsa method reorders the picture into 3D cubes before attention,
so the join is not one stretch any more, and is refused. Its
sink_conditioning text_and_audio works out its ranges on its own when the
clip has references, without the question this node answers (see below), so
it is refused as well. Other sparse packs have their own code and are not
touched. Dense attention (flash, sage and the like) already sees every
frame and needs nothing.

USING IT

    Load Diffusion Model -> Model Sparse Attention -> this node -> sampler

hold_frames is the held head in frames: wire Motion Context's trim_frames
into it, so the first clip (trim 0) runs plain sparse. dense_after is how
far past the join the frames stay dense: 24 frames is a second.

H3 Chain Upscale can take this node's model too. It ignores hold_frames
and sets the join itself for each clip it refines, from that clip's own
held frames (the pin plus any Geiru drop; none for clip 1), keeping
dense_after.

SPARK

spark-attn regroups each head's picture rows by likeness before it picks
blocks, and counts its dense rows after that. Left alone, the rows asked
for here would be whatever landed in that place, not the join. Rows before
a given point stay where they are, so this moves that point from the start
of the picture to the end of the join: the join stays put and runs dense,
and the frames after it are regrouped as stock Spark does. The exact
range every frame sees is not changed, for the reason above.

HOW IT HOOKS IN

The sparse node keeps its settings on one object that every H3 block
asks for its exact ranges. This node finds that object behind the
model's block patches and wraps that one question. The wrap reads the
join from the model this node outputs, so the model that goes into this
node is unaffected: bypass this node and the sparse node behaves as
stock. It depends on ComfyUI's internals rather than a public interface,
so it checks what it finds and refuses with a clear message if they
change.
"""

import logging
import sys

from .nodes import FRAME_PER_TOKEN, _steps_for_frames

_LOG = logging.getLogger("h3_motion_context")
PREFIX = "h3_motion_context: sparse hold"
OPTION_KEY = "h3_motion_context_dense_join_steps"
# dense_after, kept on the model so H3 Chain Upscale can set the join for
# each clip it refines from that clip's own held frames
AFTER_KEY = "h3_motion_context_dense_after"
WRAPPED = "_h3_motion_context_original_sinks"
WAITING = "_h3_motion_context_join_waiting"
DEFAULT_BLOCK = 64


def _closure_objects(fn):
    for cell in getattr(fn, "__closure__", None) or ():
        try:
            yield cell.cell_contents
        except ValueError:  # an empty cell
            continue


def _is_sparse_patch(obj):
    """ComfyUI's SparseAttnPatch, matched by shape rather than by class:
    ComfyUI loads its extra nodes under its own module name, so importing
    the class here could give a second, different copy of it."""
    return (type(obj).__name__ == "SparseAttnPatch"
            and callable(getattr(obj, "sinks", None))
            and hasattr(obj, "vsa"))


def find_sparse_patches(model_options):
    """The sparse settings objects behind a model's H3 block patches."""
    to = model_options.get("transformer_options") or {}
    replaced = (to.get("patches_replace") or {}).get("dit") or {}
    found = {}
    for key, fn in replaced.items():
        if not (isinstance(key, tuple) and key and key[0] == "double_block"):
            continue
        for obj in _closure_objects(fn):
            if _is_sparse_patch(obj):
                found[id(obj)] = obj
    return list(found.values())


def join_steps(hold_frames, dense_after):
    """Latent steps from the start of the clip to the end of the dense
    join: the held head, then enough steps to cover dense_after frames."""
    hold = _steps_for_frames(int(hold_frames)) if int(hold_frames) else 0
    if hold is None:
        raise ValueError("%s: %d frames is not a whole number of latent "
                         "steps. Use 5, 22, 39 or 56, or wire Motion "
                         "Context's trim_frames." % (PREFIX, int(hold_frames)))
    if not hold:
        return 0
    steps, covered = hold, 0
    while covered < int(dense_after):
        covered += FRAME_PER_TOKEN[steps % 5]
        steps += 1
    return steps


def join_range(transformer_options, tokens, steps):
    """(row where the dense join ends, picture start) for this call, or
    None."""
    layout = transformer_options.get("minimax_h3_layout")
    if layout is None or getattr(layout, "seq_len", None) != tokens:
        return None
    video = next(((a, b) for a, b, kind in layout.segments if kind == "video"),
                 None)
    if video is None:
        return None
    latent_t = int(layout.signature[1])
    rows = int(video[1]) - int(video[0])
    if latent_t <= 0 or rows % latent_t:
        return None
    per_step = rows // latent_t
    return int(video[0]) + min(int(steps), latent_t) * per_step, int(video[0])


def keep_join_in_place(patch, block):
    """Wrap a Spark patch's kernel call once, so regrouping starts after the
    rows that run dense. Stock calls already start there, so this changes
    nothing for a model that did not come out of this node."""
    call, reset = patch.sol_attn_chunked, patch.reset

    def sol_attn_chunked(key, chunks, n, *args, **kwargs):
        setattr(patch, WAITING, False)
        start = kwargs.get("key_order_from")
        rows = kwargs.get("sink_q")
        if start is not None and rows and rows[1] > rows[0]:
            # the kernel wants a start inside the clip. With less than a
            # block left after it, it regroups nothing.
            last = (int(n) - 1) // block * block
            kwargs["key_order_from"] = max(
                int(start), min(int(rows[1]) * block, last))
        return call(key, chunks, n, *args, **kwargs)

    def clean():
        setattr(patch, WAITING, False)
        return reset()

    setattr(patch, WAITING, False)
    patch.sol_attn_chunked = sol_attn_chunked
    patch.reset = clean


def wrap_sinks(patch):
    """Wrap patch.sinks once. The wrap does nothing unless the model being
    sampled carries this node's join, so it is inert for any model that
    did not come out of this node."""
    if getattr(patch, WRAPPED, None) is not None:
        return
    original = patch.sinks
    block = int(getattr(sys.modules.get(type(patch).__module__), "BLOCK_SIZE",
                        DEFAULT_BLOCK))
    logged = set()
    spark = bool(getattr(patch, "spark_attn", False))
    if spark:
        keep_join_in_place(patch, block)

    def sinks(transformer_options, tokens):
        exact, rows = original(transformer_options, tokens)
        steps = int(transformer_options.get(OPTION_KEY) or 0)
        if steps <= 0:
            return exact, rows
        found = join_range(transformer_options, tokens, steps)
        if found is None:
            return exact, rows
        if spark:
            # the kernel call comes right after this question. Asked again
            # without one, ComfyUI took its general route (RTX 20 cards),
            # which cannot be told to leave the join in place.
            if getattr(patch, WAITING):
                setattr(patch, WAITING, False)
                raise RuntimeError(
                    "%s: spark-attn cannot keep the join at full attention "
                    "on this graphics card. Use sol-attn in Model Sparse "
                    "Attention instead." % PREFIX)
            setattr(patch, WAITING, True)
        join_end, video_start = found
        end = (join_end + block - 1) // block
        # one dense stretch: from the sound's dense rows when the sparse
        # node runs them, otherwise from the start of the picture
        start = int(rows[0]) if rows[1] > rows[0] else video_start // block
        widened = (start, max(int(rows[1]), end))
        if tokens not in logged:
            logged.add(tokens)
            _LOG.info("%s: %d tokens, dense rows %s -> %s (picture starts at "
                      "row %d, the dense join runs to row %d, %d latent "
                      "steps); every other row stays sparse", PREFIX, tokens,
                      tuple(rows), widened, video_start, join_end, steps)
        return exact, widened

    setattr(patch, WRAPPED, original)
    patch.sinks = sinks


class MiniMaxH3SparseHold:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": ("MODEL", {
                    "tooltip": "From ComfyUI's Model Sparse Attention node, "
                               "set to sol-attn, spark-attn or sla."}),
                "hold_frames": ("INT", {
                    "default": 22, "min": 0, "max": 56, "step": 1,
                    "tooltip": "Wire from Motion Context's trim_frames, so "
                               "the first clip runs normally."}),
                "dense_after": ("INT", {
                    "default": 24, "min": 0, "max": 120, "step": 1,
                    "tooltip": "How many frames after the join also get full "
                               "attention. 24 is one second. More is safer "
                               "but slower."}),
            },
        }

    RETURN_TYPES = ("MODEL",)
    RETURN_NAMES = ("model",)
    FUNCTION = "apply"
    CATEGORY = "conditioning/minimax"
    DESCRIPTION = ("For chained clips under ComfyUI's Model Sparse "
                   "Attention. Runs the join at full attention so it stays "
                   "clean; the rest of the clip stays sparse and fast.")

    def apply(self, model, hold_frames=22, dense_after=24):
        steps = join_steps(max(0, int(hold_frames)), max(0, int(dense_after)))
        patches = find_sparse_patches(model.model_options)
        if not patches:
            raise ValueError(
                "%s: no Model Sparse Attention found on this model. Put this "
                "node right after ComfyUI's Model Sparse Attention node. Other "
                "sparse attention packs are not supported. If it is there, "
                "ComfyUI's sparse code has changed and this node needs an "
                "update." % PREFIX)
        if any(getattr(p, "vsa", False) for p in patches):
            raise ValueError(
                "%s: Model Sparse Attention is set to vsa, which reorders the "
                "picture into cubes, so the join cannot be kept as one "
                "range. Use sol-attn, spark-attn or sla, or bypass this "
                "node." % PREFIX)
        if any(getattr(p, "sink_conditioning", "") == "text_and_audio"
               for p in patches):
            raise ValueError(
                "%s: Model Sparse Attention's sink_conditioning is set to "
                "text_and_audio, which leaves the join unprotected when the "
                "clip has references. Set it to exact_kv_and_rows, or bypass "
                "this node." % PREFIX)
        if any(getattr(p, "spark_attn", False)
               and not (callable(getattr(p, "sol_attn_chunked", None))
                        and callable(getattr(p, "reset", None)))
               for p in patches):
            raise ValueError(
                "%s: ComfyUI's Spark code has changed and this node needs an "
                "update. Use sol-attn until then." % PREFIX)
        for p in patches:
            wrap_sinks(p)
        m = model.clone()
        options = m.model_options.setdefault("transformer_options", {})
        options[OPTION_KEY] = steps
        options[AFTER_KEY] = max(0, int(dense_after))
        if steps:
            _LOG.info("%s: the first %d latent steps (the %d held frames and "
                      "%d after them) run dense; the rest stays sparse",
                      PREFIX, steps, int(hold_frames), int(dense_after))
        else:
            _LOG.info("%s: no held frames, plain sparse", PREFIX)
        return (m,)


NODE_CLASS_MAPPINGS = {
    "MiniMaxH3SparseHold": MiniMaxH3SparseHold,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "MiniMaxH3SparseHold": "H3 Sparse Hold",
}
