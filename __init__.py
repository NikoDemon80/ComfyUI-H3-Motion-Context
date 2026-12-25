"""H3 Motion Context.

Clip chaining for MiniMax H3: hold the tail of the previous clip, picture
and sound, so the next clip genuinely continues it.

This registers the nodes and nothing else. Nothing in ComfyUI is
modified. Earlier versions wrapped ComfyUI's H3 layout constructor to
lift a restriction on where a keyframe could be anchored; ComfyUI 0.34.0
lifted it upstream, so the nodes now build plain keyframe dicts and hand
them to stock code.

What remains is a dependency on meaning rather than structure: the voice
reference (the previous clip's sound before the held frames) is an audio
keyframe placed with a fractional, negative anchor index, which is
legal arithmetic in the layout but is not reachable through any stock
node and therefore has no upstream test. layout_contract.py checks it
before the first render and refuses if it ever stops holding, so an
upstream change produces a clear error rather than a silently wrong join.

H3 Motion Context Nexus (nexus_*.py, routes_nexus.py, web/h3_nexus.js)
is the all-in-one node: one panel that loads the models and, from v1.0,
makes, chains, upscales and plays clips by calling the code above.

H3 Motion Context Story (story_*.py, web/h3_story.js) has an LLM write a
whole chained film from a general idea, one clip's prompt per run.

sigma_tools.py, disk_upscale.py and the Chain Upscale modules
(upscale_pass.py and the helpers it uses) carry no such dependency: they
mix, re-sample, upscale and decode latent rows, and nothing else.

Those checks run on first use, not at import, so having the pack
installed changes nothing until you actually chain a clip.

Requires ComfyUI 0.34.0 or newer. Pack version 0.3.1 is the last release
that works with 0.33.4 and older.
"""

import logging

from .nodes import (
    NODE_CLASS_MAPPINGS,
    NODE_DISPLAY_NAME_MAPPINGS,
    register_chain_routes,
)
from .probe_node import (
    NODE_CLASS_MAPPINGS as _PROBE_CLASSES,
    NODE_DISPLAY_NAME_MAPPINGS as _PROBE_NAMES,
)
from .sigma_tools import (
    NODE_CLASS_MAPPINGS as _SIGMA_CLASSES,
    NODE_DISPLAY_NAME_MAPPINGS as _SIGMA_NAMES,
)
from .upscale_pass import (
    NODE_CLASS_MAPPINGS as _UPSCALE_CLASSES,
    NODE_DISPLAY_NAME_MAPPINGS as _UPSCALE_NAMES,
    register_upscale_routes,
)
from .disk_upscale import (
    NODE_CLASS_MAPPINGS as _DISK_CLASSES,
    NODE_DISPLAY_NAME_MAPPINGS as _DISK_NAMES,
)
from .sparse_hold import (
    NODE_CLASS_MAPPINGS as _HOLD_CLASSES,
    NODE_DISPLAY_NAME_MAPPINGS as _HOLD_NAMES,
)
from .badge_node import (
    NODE_CLASS_MAPPINGS as _BADGE_CLASSES,
    NODE_DISPLAY_NAME_MAPPINGS as _BADGE_NAMES,
)
from .nexus_node import (
    NODE_CLASS_MAPPINGS as _NEXUS_CLASSES,
    NODE_DISPLAY_NAME_MAPPINGS as _NEXUS_NAMES,
)
from .routes_nexus import register_nexus_routes
from .story_node import (
    NODE_CLASS_MAPPINGS as _STORY_CLASSES,
    NODE_DISPLAY_NAME_MAPPINGS as _STORY_NAMES,
    register_story_routes,
)

NODE_CLASS_MAPPINGS.update(_PROBE_CLASSES)
NODE_DISPLAY_NAME_MAPPINGS.update(_PROBE_NAMES)
NODE_CLASS_MAPPINGS.update(_SIGMA_CLASSES)
NODE_DISPLAY_NAME_MAPPINGS.update(_SIGMA_NAMES)
NODE_CLASS_MAPPINGS.update(_UPSCALE_CLASSES)
NODE_DISPLAY_NAME_MAPPINGS.update(_UPSCALE_NAMES)
NODE_CLASS_MAPPINGS.update(_DISK_CLASSES)
NODE_DISPLAY_NAME_MAPPINGS.update(_DISK_NAMES)
NODE_CLASS_MAPPINGS.update(_HOLD_CLASSES)
NODE_DISPLAY_NAME_MAPPINGS.update(_HOLD_NAMES)
NODE_CLASS_MAPPINGS.update(_BADGE_CLASSES)
NODE_DISPLAY_NAME_MAPPINGS.update(_BADGE_NAMES)
NODE_CLASS_MAPPINGS.update(_NEXUS_CLASSES)
NODE_DISPLAY_NAME_MAPPINGS.update(_NEXUS_NAMES)
NODE_CLASS_MAPPINGS.update(_STORY_CLASSES)
NODE_DISPLAY_NAME_MAPPINGS.update(_STORY_NAMES)
register_chain_routes()
register_upscale_routes()
register_nexus_routes()
register_story_routes()

logging.getLogger("h3_motion_context").info(
    "h3_motion_context: nodes registered. ComfyUI is not modified; the "
    "layout checks run on the first use of a Motion Context node.")

WEB_DIRECTORY = "./web"

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
