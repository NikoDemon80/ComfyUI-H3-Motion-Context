"""Checks for sparse_hold.py: which rows really run dense, with a stand-in
for ComfyUI's sparse patch that regroups rows the way spark-attn does. No
ComfyUI or torch.

Run: python tests/_sparse_hold_test.py
"""

import importlib.util
import os
import random
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
B = 64

pkg = types.ModuleType("h3sh_pkg")
pkg.__path__ = []
sys.modules["h3sh_pkg"] = pkg
mc = types.ModuleType("h3sh_pkg.nodes")
mc.FRAME_PER_TOKEN = (1, 4, 4, 4, 4)
mc._steps_for_frames = lambda n: {5: 2, 22: 7, 39: 12, 56: 17}.get(n)
sys.modules["h3sh_pkg.nodes"] = mc
spec = importlib.util.spec_from_file_location(
    "h3sh_pkg.sparse_hold", os.path.join(HERE, "..", "sparse_hold.py"))
SH = importlib.util.module_from_spec(spec)
sys.modules["h3sh_pkg.sparse_hold"] = SH
spec.loader.exec_module(SH)


def check(name, ok, detail=""):
    if not ok:
        raise AssertionError("%s %s" % (name, detail))


class SparseAttnPatch:
    """ComfyUI's settings object: the same question (sinks), the same kernel
    call, and Spark's rule that dense rows are counted after regrouping."""

    def __init__(self, spark=True, sink="exact_kv_and_rows", vsa=False):
        self.spark_attn, self.vsa, self.sink_conditioning = spark, vsa, sink
        self.resets = 0

    def reset(self):
        self.resets += 1

    def sinks(self, options, tokens):
        layout = options["minimax_h3_layout"]
        if self.sink_conditioning == "off":
            return (0, 0), (0, 0)
        first = next(a for a, b, k in layout.segments if k == "video")
        blocks = (0, (first + B - 1) // B)
        if self.sink_conditioning == "exact_kv":
            return blocks, (0, 0)
        if self.spark_attn:
            return blocks, blocks
        audio = next(a for a, b, k in layout.segments if k == "audio")
        return blocks, (audio // B, blocks[1])

    def sol_attn_chunked(self, key, chunks, n, heads, freqs, qk, **kw):
        order = list(range(n))
        start = kw.get("key_order_from")
        if start is not None:
            assert start % B == 0 and 0 <= start < n, (start, n)
            whole = n // B * B
            if whole - start > B:
                mixed = order[start:whole]
                random.Random(1).shuffle(mixed)
                order[start:whole] = mixed
        a, b = kw["sink_q"]
        x, y = kw["sink_blocks"]
        return set(order[a * B:b * B]), set(order[x * B:y * B]), start


class Model:
    def __init__(self, patch, options=None):
        def block_patch(args, extra):
            return patch
        self.model_options = {"transformer_options": dict(options or {
            "patches_replace": {"dit": {("double_block", 0): block_patch}}})}

    def clone(self):
        m = Model.__new__(Model)
        m.model_options = {"transformer_options": dict(
            self.model_options["transformer_options"])}
        return m


def layout(prefix=700, audio=500, steps=30, per_step=200):
    end = prefix + steps * per_step
    return types.SimpleNamespace(
        seq_len=end, signature=(10, steps, 0, 0, 0),
        segments=[(0, audio, "text"), (audio, prefix, "audio"),
                  (prefix, end, "video")])


def attend(patch, model, lay):
    """One block's attention, the way ComfyUI's H3 path asks for it."""
    options = dict(model.model_options["transformer_options"],
                   minimax_h3_layout=lay)
    exact, rows = patch.sinks(options, lay.seq_len)
    kw = {"key_order_from": exact[1] * B} if patch.spark_attn else {}
    return patch.sol_attn_chunked("k", None, lay.seq_len, 1, None, None,
                                  sink_blocks=list(exact), sink_q=list(rows),
                                  **kw)


def main():
    lay = layout()
    join = set(range(700, 700 + SH.join_steps(22, 24) * 200))

    # what went wrong: the same rows asked for, with the regrouping left
    # where ComfyUI puts it, are not the join
    stock = SparseAttnPatch()
    blocks = (0, 11)
    wrong, _, _ = stock.sol_attn_chunked(
        "k", None, lay.seq_len, 1, None, None, sink_blocks=blocks,
        sink_q=(0, (max(join) + B) // B), key_order_from=11 * B)
    check("the stand-in shows the problem", not join <= wrong)

    for sink in ("exact_kv_and_rows", "exact_kv", "off"):
        for spark in (True, False):
            patch = SparseAttnPatch(spark, sink)
            before = attend(SparseAttnPatch(spark, sink), Model(patch), lay)
            base = Model(patch)
            held = SH.MiniMaxH3SparseHold().apply(base, 22, 24)[0]
            for _ in range(3):
                dense, exact, start = attend(patch, held, lay)
                check("the whole join runs dense", join <= dense,
                      (sink, spark, len(join - dense)))
            check("what every frame sees exactly is not changed",
                  exact == before[1], (sink, spark))
            check("only the join and the rows before it are added",
                  max(dense) < max(join) + B, (sink, spark))
            check("the model that went in stays stock",
                  attend(patch, base, lay) == before, (sink, spark))
            # Chain Upscale sets the join per clip on a copy of the model
            first = held.clone()
            first.model_options["transformer_options"][SH.OPTION_KEY] = 0
            check("a clip with no head runs plain sparse",
                  attend(patch, first, lay) == before, (sink, spark))

    # applied twice, and a clip shorter than the dense stretch
    patch = SparseAttnPatch()
    node = SH.MiniMaxH3SparseHold()
    held = node.apply(node.apply(Model(patch), 22, 24)[0], 56, 120)[0]
    for per_step in (200, 64, 37):
        short = layout(steps=12, per_step=per_step)
        dense, _, start = attend(patch, held, short)
        check("a join as long as the clip runs it all dense",
              set(range(700, short.seq_len)) <= dense, per_step)

    # the general route: asked for the rows, no kernel call through here
    patch = SparseAttnPatch()
    held = node.apply(Model(patch), 22, 24)[0]
    options = dict(held.model_options["transformer_options"],
                   minimax_h3_layout=lay)
    patch.sinks(options, lay.seq_len)
    try:
        patch.sinks(options, lay.seq_len)
        said = ""
    except RuntimeError as e:
        said = str(e)
    check("Spark without a protected join stops", "Use sol-attn" in said, said)
    attend(patch, held, lay)
    patch.sinks(options, lay.seq_len)    # a run that died in between
    patch.reset()
    check("ComfyUI's own reset still runs", patch.resets == 1)
    attend(patch, held, lay)
    sol = SparseAttnPatch(spark=False)
    held = node.apply(Model(sol), 22, 24)[0]
    options = dict(held.model_options["transformer_options"],
                   minimax_h3_layout=lay)
    for _ in range(3):
        sol.sinks(options, lay.seq_len)  # fine for Sol-Attn on any route

    for patch, word in ((SparseAttnPatch(sink="text_and_audio"), "text_and_audio"),
                        (SparseAttnPatch(False, "text_and_audio"), "text_and_audio"),
                        (SparseAttnPatch(False, vsa=True), "vsa")):
        try:
            node.apply(Model(patch), 22, 24)
            said = ""
        except ValueError as e:
            said = str(e)
        check("refused by name", word in said, said)
    print("All Sparse Hold checks pass.")


if __name__ == "__main__":
    main()
