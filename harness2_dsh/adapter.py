"""DshTaskAdapter: a generic single-task BenchmarkAdapter executed by DSH headless runs.

This is the "generic adapter" the original package does not ship (it only ships three
benchmark adapters). It plugs into the unmodified ``harness2.core.schedule.run_task``:

* one task = a task prompt plus an optional source directory;
* every rollout runs ``dsh --profile <profile> --json`` inside a fresh copy of the source
  directory with the candidate harness materialised into the workspace root
  (``AGENTS.md``, ``.agents/skills/...``, ``scripts/...`` -- what DSH reads natively);
* the DSH ``--json`` event stream is stored as ``stream.jsonl`` and rendered into the
  shared ``[ACTION]`` / ``[OBSERVATION]`` / ``[THINKING]`` / ``[ASSISTANT]`` grammar;
* deliverables are the answer (``final`` event text) plus every file the rollout created
  or changed outside the harness tree.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from harness2 import config
from harness2.core import tree as HT
from harness2.core.spec import BenchPrompts, BenchSpec, ChannelSpec

from .channel import DEFAULT_PROFILE, _run_bounded, find_dsh_cli, parse_dsh_stream
from .surface import DSH_SURFACE, DshSubstrate

DEFAULT_BASE_AGENTS = (
    "Work carefully in the workspace. Read TASK.md first, carry out the task, "
    "produce the requested deliverables, and finish with the final answer.\n"
)

ROLLOUT_PROMPT = (
    "Read TASK.md in the workspace and carry out the task it describes. "
    "Produce the requested deliverables in the workspace, then reply with your final answer."
)

DEFAULT_WORK_DESC = (
    "complete tasks given as a TASK.md plus source files in the workspace, producing the "
    "requested deliverables in the workspace and a final answer"
)

# Heavy / VCS / cache directories never copied into a rollout workspace.
_IGNORE = shutil.ignore_patterns(
    ".git", "node_modules", ".venv", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", ".dsh",
)

_TRUNC_FMT = "…(+{n} chars — render truncation)"


def _clip(s, n: int) -> str:
    s = "" if s is None else str(s)
    s = s.replace("\x00", "")
    if n <= 0 or len(s) <= n:
        return s
    return s[:n] + _TRUNC_FMT.format(n=len(s) - n)


def render_dsh_stream(
    path: Path, *, obs_trunc: int, max_chars: int = 200_000, args_trunc: int = 400
) -> str:
    """Render DSH ``--json`` NDJSON events into the shared trajectory grammar."""
    try:
        raw = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return f"(failed to read trajectory: {e})"
    lines: list[str] = []
    for ln in raw.splitlines():
        ln = ln.strip()
        if not ln.startswith("{"):
            continue
        try:
            ev = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        kind = ev.get("type")
        if kind == "thinking":
            txt = ev.get("text")
            if isinstance(txt, str) and txt.strip():
                lines.append(f"[THINKING] {_clip(txt, obs_trunc)}")
        elif kind == "text":
            txt = ev.get("text")
            if isinstance(txt, str) and txt.strip():
                lines.append(f"[ASSISTANT] {_clip(txt, obs_trunc)}")
        elif kind == "tool_call":
            name = ev.get("tool") or "tool"
            tin = ev.get("input")
            args = json.dumps(tin, default=str, ensure_ascii=False) if tin is not None else ""
            lines.append(f"[ACTION] {name}({_clip(args, args_trunc)})")
        elif kind == "tool_result":
            body = ev.get("result")
            if ev.get("status") == "error":
                lines.append(
                    f"[OBSERVATION ERROR] {_clip(ev.get('error') or body, obs_trunc)}"
                )
            else:
                lines.append(f"[OBSERVATION] {_clip(body, obs_trunc)}")
        elif kind == "error":
            lines.append(f"[ERROR] {_clip(ev.get('message'), 300)}")
        # session / status / final are bookkeeping, not trajectory content
    rendered = "\n".join(lines).strip()
    if not rendered:
        return "(no parseable events in trajectory)"
    if len(rendered) > max_chars:
        dropped = len(rendered) - max_chars
        rendered = rendered[:max_chars] + "\n" + _TRUNC_FMT.format(n=dropped)
    return rendered


def _snapshot(root: Path) -> dict[str, str]:
    """rel path -> sha1 for every file under root."""
    out: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = str(p.relative_to(root)).replace("\\", "/")
        try:
            out[rel] = hashlib.sha1(p.read_bytes()).hexdigest()
        except OSError:
            continue
    return out


def _read_text(p: Path, limit: int = 60_000) -> str:
    try:
        data = p.read_bytes()
    except OSError as e:
        return f"(unreadable: {e})"
    if b"\x00" in data[:2048]:
        return f"(binary file, {len(data)} bytes)"
    txt = data.decode("utf-8", errors="replace")
    if len(txt) > limit:
        txt = txt[:limit] + _TRUNC_FMT.format(n=len(txt) - limit)
    return txt


class DshTaskAdapter:
    """Generic single-task BenchmarkAdapter executed through the DSH headless runner."""

    def __init__(
        self,
        *,
        runs_root: Path,
        task_text: str,
        source_dir: Path | None = None,
        task_id: str = "task-1",
        domain: str = "general",
        work_desc: str = "",
        timeout: int = 1800,
        dsh_profile: str = DEFAULT_PROFILE,
        dsh_cli: str = "",
        model: str = "dsh",
        base_agents: str | None = None,
    ):
        self.root = Path(runs_root)
        self.task_id = task_id
        self.domain = domain or "general"
        self._task_text = task_text
        self._source = Path(source_dir) if source_dir else None
        self.timeout = int(timeout)
        self.dsh_profile = dsh_profile or DEFAULT_PROFILE
        self.dsh_cli = dsh_cli or ""
        self.substrate = DshSubstrate()
        channel = ChannelSpec("dsh", model or "dsh", timeout=max(3600, int(timeout) * 2))
        self.spec = BenchSpec(
            name="task",
            runs_root=self.root / "runs",
            install_mode="codex_root",
            prompts=BenchPrompts(work=(work_desc.strip() or DEFAULT_WORK_DESC)),
            channels={"proposer": channel, "selector": channel},
            allow_subagents=False,
        )
        base_text = base_agents if (base_agents and base_agents.strip()) else DEFAULT_BASE_AGENTS
        HT.write_tree(DSH_SURFACE, {"AGENTS.md": base_text}, self.base_harness(), stubs=False)

    # ---- BenchmarkAdapter protocol -------------------------------------------------

    def tasks(self, split: str = "all") -> list[str]:
        return [self.task_id]

    def domain_of(self, task_id: str) -> str:
        return self.domain

    def task_prompt(self, task_id: str) -> str:
        return self._task_text

    def task_files(self, task_id: str) -> Path | None:
        return self._source

    def base_harness(self) -> Path:
        return self.root / "base"

    def validate_tree(self, harness: HT.Tree) -> None:
        # Surface validation (always-on cap, non-empty AGENTS.md, skill frontmatter,
        # trigger lines, script refs) is already done by harness2.core.tree.validate.
        return None

    def execute(
        self, task_id: str, harness_dir: Path | None, run_id: str, *, timeout: int | None = None
    ) -> Path:
        run_dir = self.root / "executions" / run_id
        if (run_dir / "done.json").is_file():
            return run_dir
        if run_dir.exists():
            shutil.rmtree(run_dir, ignore_errors=True)
        run_dir.mkdir(parents=True, exist_ok=True)
        ws = run_dir / "workspace"
        if self._source and self._source.is_dir():
            shutil.copytree(self._source, ws, ignore=_IGNORE, dirs_exist_ok=True)
        else:
            ws.mkdir(parents=True, exist_ok=True)

        harness_files: list[str] = []
        if harness_dir is not None and Path(harness_dir).is_dir():
            t = HT.read_tree(DSH_SURFACE, harness_dir)
            HT.write_tree(DSH_SURFACE, t, ws, stubs=False)
            harness_files = sorted(t)
        (ws / "TASK.md").write_text(self._task_text, encoding="utf-8")
        before = _snapshot(ws)

        cmd = [find_dsh_cli(self.dsh_cli or None), "--profile", self.dsh_profile, "--json", ROLLOUT_PROMPT]
        wall = int(timeout or self.timeout)
        try:
            stdout, stderr, rc = _run_bounded(cmd, ws, config.scrub_env(), wall)
        except Exception as exc:  # timeout or spawn failure: keep a readable run dir
            (run_dir / "error.txt").write_text(f"{type(exc).__name__}: {exc}", encoding="utf-8")
            (run_dir / "answer.md").write_text("", encoding="utf-8")
            (run_dir / "deliverables.json").write_text("{}", encoding="utf-8")
            (run_dir / "done.json").write_text(
                json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}), encoding="utf-8"
            )
            return run_dir

        (run_dir / "stream.jsonl").write_text(stdout or "", encoding="utf-8")
        (run_dir / "stderr.log").write_text(stderr or "", encoding="utf-8")
        parsed = parse_dsh_stream(stdout or "")
        (run_dir / "answer.md").write_text(parsed["final_text"] or "", encoding="utf-8")

        after = _snapshot(ws)
        excluded = set(harness_files) | {"TASK.md"}
        files: dict[str, str] = {}
        changed: list[str] = []
        for rel, digest in sorted(after.items()):
            if rel in excluded or before.get(rel) == digest:
                continue
            changed.append(rel)
            files[rel] = _read_text(ws / rel)
        deleted = sorted(r for r in before if r not in after and r not in excluded)
        (run_dir / "deliverables.json").write_text(
            json.dumps({"files": files, "changed": changed, "deleted": deleted}, ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
        (run_dir / "done.json").write_text(
            json.dumps(
                {
                    "ok": not parsed["error"],
                    "rc": rc,
                    "error": parsed["error"],
                    "events": parsed["events"],
                    "tool_calls": parsed["tool_calls"],
                }
            ),
            encoding="utf-8",
        )
        return run_dir

    def delivered(self, run_dir: Path) -> bool:
        run_dir = Path(run_dir)
        ans = run_dir / "answer.md"
        if ans.is_file() and ans.read_text(encoding="utf-8", errors="replace").strip():
            return True
        d = self._deliverables(run_dir)
        return bool(d.get("files") or d.get("changed"))

    def trajectory(self, run_dir: Path, *, obs_trunc: int) -> str:
        run_dir = Path(run_dir)
        err = run_dir / "error.txt"
        if err.is_file() and not (run_dir / "stream.jsonl").is_file():
            return f"[ERROR] {err.read_text(encoding='utf-8', errors='replace')[:1000]}"
        return render_dsh_stream(run_dir / "stream.jsonl", obs_trunc=obs_trunc)

    def _deliverables(self, run_dir: Path) -> dict:
        p = Path(run_dir) / "deliverables.json"
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def deliverable_files(self, run_dir: Path) -> dict[str, str]:
        run_dir = Path(run_dir)
        out: dict[str, str] = {}
        ans = run_dir / "answer.md"
        if ans.is_file():
            out["answer.md"] = ans.read_text(encoding="utf-8", errors="replace")
        data = self._deliverables(run_dir)
        files = data.get("files") if isinstance(data.get("files"), dict) else {}
        for rel, txt in files.items():
            key = rel if rel != "answer.md" else "workspace/answer.md"
            out[key] = str(txt)
        if data.get("deleted"):
            out["_deleted.txt"] = "\n".join(str(x) for x in data["deleted"])
        return out

    def deliverable_text(self, run_dir: Path) -> str:
        parts: list[str] = []
        for name, txt in self.deliverable_files(run_dir).items():
            if name.startswith("_") or name == "answer.md":
                continue
            parts.append(f"--- file: {name} ---\n{txt}")
        ans = self.deliverable_files(run_dir).get("answer.md", "")
        head = f"--- answer ---\n{ans}" if ans.strip() else ""
        return "\n\n".join([p for p in (head, *parts) if p.strip()])

    def score(self, run_dir: Path, task_id: str) -> dict | None:
        # Single ad-hoc tasks carry no automated judge; judging is the user's call.
        return None