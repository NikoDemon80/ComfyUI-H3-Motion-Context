"""H3 Motion Context Nexus: the all-in-one node.

The whole setup arrives as one JSON string from the panel (the DOM widget
in web/h3_nexus.js), and results go back over a WebSocket event keyed by
the panel's io_id. A submitted job also carries its own request ID; a panel
may be waiting behind another prompt that contains the same graph.

A run makes one low-res clip (nexus_pipeline.py): it continues the chain
from the previous clip when the clip number is 2 or more, saves the clip
to the chain folder with its record, and writes its video.
"""

import json
import logging

from . import nexus_models as models

log = logging.getLogger("h3_motion_context")

NODE_ID = "MiniMaxH3MotionContextNexus"
UI_WIDGET = "nexus_ui"
EVENT = "h3mc-nexus/status"


def parse_ui(raw):
    """(io_id, panel state, job, queued_by) from the panel's JSON, or a
    clear error. queued_by is the panel that queued this run, when one did.
    The job sits beside the state,
    never in it, so a workflow saved while a run was queueing cannot bring
    one back."""
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        raise ValueError("[Nexus] The panel sent settings that could not be "
                         "read. Re-add the node if this keeps happening.")
    if not isinstance(data, dict):
        raise ValueError("[Nexus] The panel sent settings in the wrong shape.")
    st = data.get("execState") or {}
    if not isinstance(st, dict):
        st = {}
    job = data.get("job") if isinstance(data.get("job"), dict) else {}
    return str(data.get("io_id") or ""), st, job, str(data.get("queued_by") or "")


def send(io_id, payload):
    """Status to the panel that owns io_id. Silent without a server (tests,
    or ComfyUI run headless)."""
    if not io_id:
        return
    try:
        from server import PromptServer
        server = PromptServer.instance
        body = dict(payload, io_id=io_id)
        if payload.get("stage") != "preview":
            server.send_sync(EVENT, body)
        elif server.client_id is not None:
            # pictures go to the browser that queued the run and no other,
            # like ComfyUI's own previews
            server.send_sync(EVENT, body, server.client_id)
    except Exception:
        pass


class MiniMaxH3MotionContextNexus:
    @classmethod
    def INPUT_TYPES(cls):
        # One optional text input. The panel replaces its widget with the
        # DOM widget under the same name, so the panel's JSON is what gets
        # sent here and saved in the workflow.
        return {
            "required": {},
            "optional": {UI_WIDGET: ("STRING", {"default": "{}"})},
            "hidden": {"prompt": "PROMPT", "extra_pnginfo": "EXTRA_PNGINFO",
                       "unique_id": "UNIQUE_ID"},
        }

    RETURN_TYPES = ()
    FUNCTION = "run"
    OUTPUT_NODE = True
    CATEGORY = "conditioning/minimax"
    DESCRIPTION = ("All-in-one MiniMax H3 with Motion Context: models, "
                   "LoRAs, prompts, clip chaining, upscale and two viewers "
                   "in one panel.")
    SEARCH_ALIASES = ["nexus", "h3 nexus", "motion context nexus",
                      "minimax h3", "h3 all in one"]

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        # Every press of Run is a run. Model and LoRA reuse is handled by
        # the cache, which is cheaper than ComfyUI's own skip and does not
        # leave the panel waiting for a result that never comes.
        return float("nan")

    def run(self, nexus_ui="{}", prompt=None, extra_pnginfo=None,
            unique_id=None):
        from . import nexus_pipeline as pipeline
        io_id, st, job, queued_by = parse_ui(nexus_ui)
        # Another Nexus panel in this graph queued the run: this node steps
        # aside. A run queued with ComfyUI's own Queue button runs them all.
        if queued_by and queued_by != io_id:
            send(io_id, {"stage": "skipped"})
            return {"ui": {}, "result": ()}
        # Bind the panel to the actual executor prompt *before* doing any
        # work that could fail. An executing node ID alone isn't unique.
        try:
            from comfy_execution.utils import current_prompt_id
            prompt_id = current_prompt_id.get()
        except ImportError:
            prompt_id = None

        def report(**fields):
            send(io_id, dict(fields, request_id=job.get("request_id"),
                             prompt_id=prompt_id))

        report(stage="started")
        # The enhancer's LLM gives its memory back before the video model
        # loads. A server you run yourself is yours to manage, apart from
        # one that can unload, which is told to.
        # One being used by a story written from a panel finishes first.
        from . import nexus_story, story_node
        story_node.let_writing_finish()
        story_node.stop_llm()
        kind = job.get("kind") or "clip"
        if kind == "import":
            # a clip of your own, uploaded to the scene bar (nexus_import)
            from . import nexus_import
            result = nexus_import.import_clip(st, job, send=report)
            if result.get("take"):
                nexus_story.follow_take(result["chain"], result["clip"])
            kind = "clip"
        elif kind in ("upscale", "movie"):
            result = pipeline.run_upscale(
                st, graph=prompt, unique_id=unique_id,
                clip=job.get("clip"), movie=kind == "movie", send=report)
        else:
            kind = "clip"
            told = nexus_story.on(st)
            if told:
                st = nexus_story.write_for_run(st, io_id, report)
            result = pipeline.make_clip(st, graph=prompt, send=report)
            if not told and result.get("take"):
                nexus_story.follow_take(result["chain"], result["clip"])
        report(stage=kind, state="done", result=result, status=models.CACHE.status())
        return {"ui": {}, "result": ()}


NODE_CLASS_MAPPINGS = {NODE_ID: MiniMaxH3MotionContextNexus}
NODE_DISPLAY_NAME_MAPPINGS = {NODE_ID: "H3 Motion Context Nexus"}
