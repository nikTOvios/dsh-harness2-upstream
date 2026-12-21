"""Windows shims for the two POSIX assumptions the original package makes.

1. ``fcntl.flock`` (``harness2.core.schedule._write_summary``): ``fcntl`` does not exist on
   Windows, which makes every summary write fail with ``ModuleNotFoundError``. This module
   registers a minimal ``fcntl`` module backed by ``msvcrt.locking`` before the original
   package is imported.

2. ``harness2.core.tree.read_tree`` / ``write_tree``: the original builds relative keys with
   ``str(p.relative_to(root))``, which yields ``\\`` on Windows, while every pattern in
   ``SurfaceSpec`` is written with ``/``. On Windows that makes ``is_allowed`` reject every
   nested path (skills, skill scripts, ...) and makes the README stub skip miss. Both
   functions are replaced here by POSIX-identical copies that compute the relative path with
   ``Path.as_posix()``; on POSIX the originals are left untouched.

The original files stay untouched.
"""

from __future__ import annotations

import os
import sys
import time
import types
from pathlib import Path

LOCK_SH = 1
LOCK_EX = 2
LOCK_UN = 8


def _flock(fd, op: int) -> None:
    """POSIX ``flock(file_or_fd, op)`` shim: accepts a file object or an fd."""
    import msvcrt

    if hasattr(fd, "fileno"):
        fd = fd.fileno()
    if op & LOCK_UN:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        return
    while True:
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return
        except OSError:
            time.sleep(0.05)


def install() -> None:
    """Register the shim as ``fcntl`` on Windows only; a no-op elsewhere."""
    if sys.platform != "win32":
        return
    if "fcntl" not in sys.modules:
        mod = types.ModuleType("fcntl")
        mod.LOCK_SH = LOCK_SH  # type: ignore[attr-defined]
        mod.LOCK_EX = LOCK_EX  # type: ignore[attr-defined]
        mod.LOCK_UN = LOCK_UN  # type: ignore[attr-defined]
        mod.flock = _flock  # type: ignore[attr-defined]
        sys.modules["fcntl"] = mod
    patch_tree_read()


def patch_tree_read() -> None:
    """Replace ``harness2.core.tree.read_tree`` / ``write_tree`` with POSIX-key copies."""
    from harness2.core import tree as HT

    if getattr(HT.read_tree, "_h2_win_patched", False):
        return

    def read_tree(surface, d, *, rejected=None):
        """``HT.read_tree`` with ``as_posix()`` relative keys (same logic otherwise)."""
        d = Path(d)
        out: dict[str, str] = {}
        if not d.is_dir():
            return out
        stubs = {HT.normalize_rel(rel) for rel, _ in surface.stubs}
        for p in sorted(d.rglob("*")):
            if not p.is_file() or "__pycache__" in p.parts:
                continue
            rel = p.relative_to(d).as_posix()
            if rel in stubs:
                continue
            if not HT.is_allowed(surface, rel):
                if rejected is not None:
                    rejected.append(rel)
                continue
            out[rel] = p.read_text(encoding="utf-8", errors="replace")
        return out

    def write_tree(surface, tree, dest, *, stubs: bool = True):
        """``HT.write_tree`` with ``as_posix()`` relative keys (same logic otherwise)."""
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        stub_set = {HT.normalize_rel(rel) for rel, _ in surface.stubs}
        for p in sorted(dest.rglob("*"), reverse=True):
            if not p.is_file():
                continue
            rel = p.relative_to(dest).as_posix()
            if HT.is_allowed(surface, rel) or rel in stub_set:
                p.unlink()
        for a in surface.always_on:
            p = dest / a
            p.parent.mkdir(parents=True, exist_ok=True)
            if a not in tree and not p.exists():
                p.write_text("", encoding="utf-8")
        for rel, content in tree.items():
            p = dest / HT.normalize_rel(rel)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        if stubs:
            for rel, body in surface.stubs:
                p = dest / HT.normalize_rel(rel)
                p.parent.mkdir(parents=True, exist_ok=True)
                if not p.exists():
                    p.write_text(body, encoding="utf-8")
        return dest

    read_tree._h2_win_patched = True  # type: ignore[attr-defined]
    write_tree._h2_win_patched = True  # type: ignore[attr-defined]
    HT.read_tree = read_tree  # type: ignore[assignment]
    HT.write_tree = write_tree  # type: ignore[assignment]