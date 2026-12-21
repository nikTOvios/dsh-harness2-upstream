"""CLI entry driven by the DSH plugin wrapper (index.js) or run by hand.

Commands
--------
``doctor``   check Python, the original package import, the DSH CLI and the profile.
``run``      run one task through ``harness2.core.schedule.run_task`` (job JSON file).
``status``   print the summaries found under a runs root.

The job JSON accepted by ``run``:
{
  "task": "...",                 # task prompt (required)
  "workspace": "C:/path/to/dir", # task source directory (optional)
  "task_id": "task-1",
  "domain": "general",
  "mode": "parallel",            # parallel | sequential | both
  "k": 1,
  "timeout": 1800,               # per-rollout seconds
  "dsh_profile": "harness2",
  "dsh_cli": "",
  "runs_root": "",
  "work_desc": "",
  "base_agents": ""
}
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import traceback
from pathlib import Path

from . import PLUGIN_ROOT


def default_runs_root() -> Path:
    dsh_home = os.environ.get("DSH_HOME") or str(Path.home() / ".dsh")
    return Path(dsh_home) / "harness2" / "runs"


def slugify(text: str, limit: int = 32) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()
    return (s[:limit].strip("-") or "task")


def _load_job(path: str) -> dict:
    p = Path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("job file must hold a JSON object")
    return data


def cmd_doctor(args) -> dict:
    from .channel import DEFAULT_PROFILE, find_dsh_cli
    from harness2 import config as up_config  # noqa: F401

    out: dict = {"python": sys.version.split()[0], "plugin_root": str(PLUGIN_ROOT)}
    try:
        import harness2.core.schedule as sched  # noqa: F401
        import harness2.core.prompts as prompts
        out["upstream_import"] = True
        out["surfaces"] = sorted(prompts._SURFACE_TEXTS)
    except Exception as exc:  # pragma: no cover
        out["upstream_import"] = False
        out["error"] = f"{type(exc).__name__}: {exc}"
    try:
        out["dsh_cli"] = find_dsh_cli(args.dsh_cli or None)
        out["dsh_cli_exists"] = Path(out["dsh_cli"]).is_file()
    except Exception as exc:
        out["dsh_cli"] = ""
        out["dsh_cli_error"] = str(exc)
    prof = args.dsh_profile or DEFAULT_PROFILE
    prof_dir = Path(os.environ.get("DSH_HOME") or str(Path.home() / ".dsh")) / "profiles" / prof
    out["dsh_profile"] = prof
    out["dsh_profile_exists"] = prof_dir.is_dir()
    out["dsh_profile_patch"] = (prof_dir / "cordis.patch.yml").is_file()
    out["runs_root"] = str(Path(args.root).resolve() if args.root else default_runs_root())
    return out


def cmd_run(args) -> dict:
    from harness2.core import schedule
    from harness2.core import library as library_store
    from harness2.core.spec import ChannelSpec

    from .adapter import DshTaskAdapter
    from .channel import DEFAULT_PROFILE, DshProposer
    from .surface import DSH_SURFACE

    job = _load_job(args.job)
    task = str(job.get("task") or "").strip()
    if not task:
        raise ValueError("job.task is required")
    workspace = job.get("workspace") or None
    if workspace and not Path(workspace).is_dir():
        raise ValueError(f"job.workspace is not a directory: {workspace}")
    runs_root = Path(job.get("runs_root") or args.root or default_runs_root()).expanduser().resolve()
    task_id = str(job.get("task_id") or "task-1")
    domain = str(job.get("domain") or "general")
    mode_in = str(job.get("mode") or "parallel").lower()
    modes = {"parallel": ("agg",), "agg": ("agg",), "sequential": ("seq",), "seq": ("seq",),
             "both": ("agg", "seq")}.get(mode_in)
    if modes is None:
        raise ValueError(f"job.mode must be parallel|sequential|both, got {mode_in!r}")
    k = int(job.get("k") or 1)
    timeout = int(job.get("timeout") or 1800)
    dsh_profile = str(job.get("dsh_profile") or DEFAULT_PROFILE)
    dsh_cli = str(job.get("dsh_cli") or "")

    runs_root.mkdir(parents=True, exist_ok=True)
    adapter = DshTaskAdapter(
        runs_root=runs_root,
        task_text=task,
        source_dir=Path(workspace) if workspace else None,
        task_id=task_id,
        domain=domain,
        work_desc=str(job.get("work_desc") or ""),
        timeout=timeout,
        dsh_profile=dsh_profile,
        dsh_cli=dsh_cli,
        base_agents=job.get("base_agents") or None,
    )
    channel = ChannelSpec("dsh", "dsh", timeout=int(job.get("session_timeout") or 3600))
    audit_dir = runs_root / "audit"
    prop = DshProposer(channel, audit_dir=audit_dir, profile=dsh_profile, dsh_cli=dsh_cli)
    selector = DshProposer(channel, audit_dir=audit_dir, profile=dsh_profile, dsh_cli=dsh_cli)
    libraries = {
        m: library_store.Library(root=runs_root / "library" / m, domain=domain, surface=DSH_SURFACE)
        for m in modes
    }
    t0 = time.time()
    res = schedule.run_task(
        task_id,
        k,
        adapter=adapter,
        prop=prop,
        runs_root=adapter.spec.runs_root,
        modes=modes,
        selector_prop=selector,
        libraries=libraries,
    )
    work_dir = schedule.Namespace(adapter.spec.name, adapter.substrate.name, "agg", k).task_dir(
        adapter.spec.runs_root, task_id
    )
    summary_path = Path(work_dir) / "summary.json"
    summary = {}
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except Exception:
        summary = res.to_dict() if hasattr(res, "to_dict") else {}
    per_mode: dict = {}
    for m in modes:
        sel = (summary.get("selections") or {}).get(m) or {}
        per_mode[m] = {
            "ok": bool((summary.get("modes") or {}).get(m, {}).get("ok")),
            "chosen_label": sel.get("chosen_label"),
            "adopted_label": sel.get("adopted_label"),
        }
    return {
        "ok": summary.get("status") == "ok",
        "status": summary.get("status"),
        "task_id": task_id,
        "k": k,
        "modes": list(modes),
        "wall_s": round(time.time() - t0, 1),
        "summary_path": str(summary_path),
        "runs_root": str(runs_root),
        "summary": summary,
        "per_mode": per_mode,
        "errors": summary.get("errors") or [],
    }


def _summaries_under(runs_root: Path) -> list[dict]:
    out: list[dict] = []
    if not runs_root.is_dir():
        return out
    for p in sorted(runs_root.rglob("summary.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        out.append(
            {
                "path": str(p),
                "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(p.stat().st_mtime)),
                "task_id": data.get("task_id"),
                "domain": data.get("domain"),
                "k": data.get("k"),
                "status": data.get("status"),
                "selections": {
                    m: {
                        "ok": (s or {}).get("ok"),
                        "chosen_label": (s or {}).get("chosen_label"),
                        "error": (s or {}).get("error", ""),
                    }
                    for m, s in (data.get("selections") or {}).items()
                },
                "errors": data.get("errors") or [],
            }
        )
    out.sort(key=lambda x: x["mtime"], reverse=True)
    return out


def cmd_status(args) -> dict:
    runs_root = Path(args.root).expanduser().resolve() if args.root else default_runs_root()
    items = _summaries_under(runs_root)
    return {"runs_root": str(runs_root), "count": len(items), "items": items[:20]}


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="harness2_dsh", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("doctor")
    p.add_argument("--root", default="")
    p.add_argument("--dsh-profile", default="")
    p.add_argument("--dsh-cli", default="")
    p.set_defaults(fn=cmd_doctor)

    p = sub.add_parser("run")
    p.add_argument("--job", required=True)
    p.add_argument("--root", default="")
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("status")
    p.add_argument("--root", default="")
    p.set_defaults(fn=cmd_status)
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    try:
        out = args.fn(args)
    except Exception as exc:
        err = {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc()[-2500:],
        }
        print(json.dumps(err, ensure_ascii=False))
        return 1
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())