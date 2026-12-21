"""DshProposer: the proposer/selector channel backed by the DSH headless runner.

The original ``harness2.core.proposer.Proposer.call`` handles caching, retries, audit and
harvesting, then dispatches to ``self._opencode`` for every non-``claude_cli`` channel.
This subclass reuses all of that and only overrides ``_opencode`` so the session runs as
``dsh --profile <profile> --json <prompt>`` in the same temporary working directory the
original used (``context/`` copied in, ``output/answer.md`` written out).

Channel kind ``"dsh"`` is added to the original ``CHANNELS`` tuple at import time so the
original ``ChannelSpec`` / ``resolve_channel_model`` validation accepts it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from harness2 import config
from harness2.core import spec as spec_mod
from harness2.core.proposer import Proposer

from . import PLUGIN_ROOT

CHANNEL_KIND = "dsh"

# Make the original validation accept the new channel kind.
if CHANNEL_KIND not in spec_mod.CHANNELS:
    spec_mod.CHANNELS = (*spec_mod.CHANNELS, CHANNEL_KIND)
if CHANNEL_KIND not in config.PROPOSER_MODEL_BY_CHANNEL:
    config.PROPOSER_MODEL_BY_CHANNEL[CHANNEL_KIND] = CHANNEL_KIND

DEFAULT_PROFILE = "harness2"

SESSION_PROMPT = (
    "Read MISSION.md first. Do what it asks. Reply with the requested output as "
    "your final message AND save it verbatim to output/answer.md."
)

# Where a DSH CLI may live, first hit wins. DSH_CLI overrides everything.
_DSH_CLI_CANDIDATES = (
    Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    / "DeepSeek Harness"
    / "resources"
    / "runtime"
    / "cli"
    / "bin"
    / "dsh.cmd",
)


def find_dsh_cli(explicit: str | None = None) -> str:
    """Resolve the DSH CLI executable (``.cmd`` shim on Windows)."""
    if explicit:
        return explicit
    env = os.environ.get("DSH_CLI", "").strip()
    if env:
        return env
    for cand in _DSH_CLI_CANDIDATES:
        if cand.is_file():
            return str(cand)
    found = shutil.which("dsh")
    if found:
        return found
    raise FileNotFoundError(
        "DSH CLI not found: set DSH_CLI or pass --dsh-cli (tried %s)"
        % ", ".join(str(c) for c in _DSH_CLI_CANDIDATES)
    )


def _kill_tree(pid: int) -> None:
    """Kill a process and its children (the dsh.cmd shim spawns the Electron runtime)."""
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        try:
            os.killpg(os.getpgid(pid), 9)
        except OSError:
            pass


def _run_bounded(cmd: list[str], cwd: Path, env: dict[str, str], wall: int):
    """Run a command; on timeout kill the whole process tree and raise TimeoutExpired."""
    popen_kwargs: dict = {}
    if sys.platform != "win32":
        popen_kwargs["start_new_session"] = True
    p = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        **popen_kwargs,
    )
    try:
        out, err = p.communicate(timeout=wall)
    except subprocess.TimeoutExpired:
        _kill_tree(p.pid)
        try:
            p.communicate(timeout=10)
        except Exception:
            pass
        raise
    return out, err, p.returncode


def parse_dsh_stream(stdout: str) -> dict:
    """Fold a ``dsh --json`` NDJSON stream into final text, errors and event counts."""
    final_text = ""
    error = ""
    events = 0
    tool_calls = 0
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        events += 1
        kind = ev.get("type")
        if kind == "final":
            final_text = str(ev.get("text") or "")
            reason = ev.get("reason")
            if isinstance(reason, dict) and reason.get("kind") == "error" and not error:
                err_obj = reason.get("error")
                if isinstance(err_obj, dict):
                    error = str(err_obj.get("message") or err_obj.get("code") or "dsh error")
                else:
                    error = str(err_obj or "dsh error")
        elif kind == "error":
            error = str(ev.get("message") or "dsh error")
        elif kind == "tool_call":
            tool_calls += 1
    return {
        "final_text": final_text,
        "error": error,
        "events": events,
        "tool_calls": tool_calls,
    }


@dataclass
class DshProposer(Proposer):
    """Proposer whose sessions run on the DSH headless runner."""

    profile: str = DEFAULT_PROFILE
    dsh_cli: str = ""

    def env(self) -> dict[str, str]:
        # DSH resolves its own credentials (managed store / account login); keep the
        # inherited environment minus the original's scrubbed provider secrets.
        return config.scrub_env()

    def _opencode(self, cwd: Path, mission: str, system: str, wall: int) -> tuple[str, float, str]:
        cwd = Path(cwd)
        (cwd / "MISSION.md").write_text(
            (f"{system}\n\n---\n\n" if system else "") + mission, encoding="utf-8"
        )
        out = cwd / "output"
        out.mkdir(exist_ok=True)

        cmd = [find_dsh_cli(self.dsh_cli or None)]
        if self.profile:
            cmd += ["--profile", self.profile]
        cmd += ["--json", SESSION_PROMPT]

        stdout, stderr, rc = _run_bounded(cmd, cwd, self.env(), wall)
        (cwd / "dsh-stream.jsonl").write_text(stdout, encoding="utf-8")
        (cwd / "dsh-stderr.log").write_text(stderr or "", encoding="utf-8")
        if self.audit_dir:
            try:
                audit = Path(self.audit_dir)
                audit.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(
                    cwd / "dsh-stream.jsonl", audit / f"{cwd.name}.dsh-stream.jsonl"
                )
            except OSError:
                pass

        parsed = parse_dsh_stream(stdout)
        if parsed["error"]:
            return "", 0.0, f"dsh error: {parsed['error'][:300]}"

        ans = out / "answer.md"
        if ans.is_file() and ans.read_text(encoding="utf-8", errors="replace").strip():
            return ans.read_text(encoding="utf-8", errors="replace"), 0.0, ""
        if parsed["final_text"].strip():
            return parsed["final_text"], 0.0, ""

        tail = (stderr or "").strip()[-300:]
        return "", 0.0, f"rc={rc}: {tail or 'empty reply'}"