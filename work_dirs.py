"""Working folders made with ordinary folder permissions.

Python's own tempfile folders are private to the user running ComfyUI. On
Windows (Python 3.12.4 and newer) that is written into the folder's access
list, everything made inside inherits it, and a finished clip moved or
linked out of the folder keeps it: other users of the computer can't open
the clip. On a network drive the folder can even lock out the program that
made it. A plain os.mkdir takes the permissions of the folder it is in.

Standard library only.
"""

import contextlib
import logging
import os
import shutil
import uuid

log = logging.getLogger("h3_motion_context")


def make(parent, prefix):
    """A new, empty folder in `parent` with a name nothing else has."""
    for _ in range(100):
        path = os.path.join(parent, prefix + uuid.uuid4().hex[:8])
        try:
            os.mkdir(path)
            return path
        except FileExistsError:
            continue
    raise FileExistsError("Could not make a working folder in %s" % parent)


@contextlib.contextmanager
def folder(parent, prefix):
    """make(), removed again afterwards. A folder that can't be removed is
    logged, never raised: by then the work in it is done, or has failed
    with an error of its own worth seeing."""
    path = make(parent, prefix)
    try:
        yield path
    finally:
        try:
            shutil.rmtree(path)
        except OSError as e:
            log.warning("Could not remove the working folder %s (%s). It can "
                        "be deleted by hand.", path, e)
