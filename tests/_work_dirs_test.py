"""Working folders: made with ordinary permissions, removed afterwards, and
nothing in the pack makes a private one again (issues #71 and #73).

Run: python tests/_work_dirs_test.py
"""

import importlib.util
import os
import re
import stat
import subprocess
import sys
import tempfile

PKG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("work_dirs", os.path.join(PKG, "work_dirs.py"))
wd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wd)


def access(path):
    """A folder's permissions as the system tells them, without its name."""
    if os.name == "nt":
        out = subprocess.run(["icacls", path], capture_output=True, text=True).stdout
        # icacls lines its columns up by the length of the name
        return " ".join(out.replace(path, "").split())
    return stat.S_IMODE(os.stat(path).st_mode)


with tempfile.TemporaryDirectory() as base:
    root = os.path.join(base, "output")
    os.mkdir(root)
    plain = os.path.join(root, "plain")
    os.mkdir(plain)
    a, b = wd.make(root, ".x-"), wd.make(root, ".x-")
    assert a != b and os.path.basename(a).startswith(".x-")
    assert access(a) == access(plain), (access(a), access(plain))
    with wd.folder(root, ".nexus-") as work:
        assert access(work) == access(plain)
        open(os.path.join(work, "clip.mp4"), "w").close()
    assert not os.path.exists(work)

    # the run's own error comes through, and the folder still goes
    try:
        with wd.folder(root, ".nexus-") as work:
            raise RuntimeError("mine")
    except RuntimeError as e:
        assert str(e) == "mine"
    assert not os.path.exists(work)

    # a folder that can't be removed never costs a finished clip
    real, wd.shutil.rmtree = wd.shutil.rmtree, lambda p: (_ for _ in ()).throw(OSError(59, "network"))
    try:
        with wd.folder(root, ".nexus-") as work:
            pass
    finally:
        wd.shutil.rmtree = real

for name in sorted(os.listdir(PKG)):
    if name.endswith(".py"):
        with open(os.path.join(PKG, name), encoding="utf-8") as f:
            assert not re.search(r"\bmkdtemp\(|\bTemporaryDirectory\(", f.read()), name
print("working folders: ordinary permissions, cleaned up, no private ones left")
sys.exit(0)
