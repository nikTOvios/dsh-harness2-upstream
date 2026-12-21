"""DSH adapter layer for the original google-research/harness2 package.

The original Python package is kept unmodified under ``upstream/harness2`` and imported
as-is. This package only *adds* a DSH deployment seam:

* ``win_compat``  -- Windows shim for the POSIX ``fcntl.flock`` used by
  ``harness2.core.schedule._write_summary``.
* ``surface``     -- the DSH editable surface (``AGENTS.md`` + ``.agents/skills`` +
  ``scripts``) and its prompt surface block, registered into the original prompt table.
* ``channel``     -- ``DshProposer``: a ``Proposer`` subclass that runs proposer /
  selector / reflection sessions through ``dsh --profile <name>`` (the DSH headless
  runner) instead of OpenCode or the Claude CLI.
* ``adapter``     -- ``DshTaskAdapter``: a generic single-task ``BenchmarkAdapter``
  plus the ``dsh`` substrate object.
* ``cli``         -- command line entry driven by the DSH plugin wrapper.
"""

from __future__ import annotations

import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
UPSTREAM = PLUGIN_ROOT / "upstream"

if str(UPSTREAM) not in sys.path:
    sys.path.insert(0, str(UPSTREAM))

from . import win_compat  # noqa: E402

win_compat.install()

__all__ = ["PLUGIN_ROOT", "UPSTREAM"]