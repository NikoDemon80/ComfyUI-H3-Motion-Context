"""H3 Motion Context Badge: shows the pack's badge on the canvas.

Display only. No inputs, no outputs, no settings, and it never runs, so
it adds nothing to a render. The picture is built into
web/h3_badge.js, which also shows it and keeps the node square.
"""


class MiniMaxH3MotionContextBadge:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {}}

    RETURN_TYPES = ()
    FUNCTION = "noop"
    CATEGORY = "conditioning/minimax"
    DESCRIPTION = "The H3 Motion Context badge. Display only, never runs."

    def noop(self):
        return ()


NODE_CLASS_MAPPINGS = {
    "MiniMaxH3MotionContextBadge": MiniMaxH3MotionContextBadge,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "MiniMaxH3MotionContextBadge": "H3 Motion Context Badge",
}
