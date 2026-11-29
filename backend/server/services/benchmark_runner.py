"""Launch single-Agent probes as detached worker processes.

The probe imports ``simulation`` (and loads pandas/networkx), so it must not
run inside the HTTP process.  A subprocess also keeps the control plane free
of probe environment variables.  The worker reuses
``benchmark.single_agent.execute_task``, so decision, timing and persistence
logic stays in one place.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from benchmark.task_store import BACKEND_DIR, TASKS_DIR, TaskStore

PROBE_MODULE = "benchmark.single_agent"


def build_probe_command(spec: dict[str, Any]) -> list[str]:
    command = [
        sys.executable,
        "-m",
        PROBE_MODULE,
        "--task-id",
        str(spec["task_id"]),
        "--user-id",
        str(spec["user_id"]),
        "--date",
        str(spec["date"]),
    ]
    if spec.get("user_count") is not None:
        command.extend(["--user-count", str(spec["user_count"])])
    if spec.get("debug"):
        command.append("--debug")
    return command


def _elapsed_ms(record: dict[str, Any]) -> float:
    try:
        started = datetime.fromisoformat(str(record.get("created_at")))
    except ValueError:
        return 0.0
    return round((datetime.now() - started).total_seconds() * 1000, 2)


def _watch_exit(task_id: str, process: subprocess.Popen, log_path: Path) -> None:
    """Mark the task failed if the worker dies without recording a status."""
    code = process.wait()
    if code == 0:
        return
    store = TaskStore()
    record = store.get(task_id)
    if record and record.get("status") == "running":
        error = RuntimeError(f"后台测速进程异常退出（exit code {code}），日志: {log_path}")
        store.fail(task_id, error=error, duration_ms=_elapsed_ms(record))


def spawn_probe(spec: dict[str, Any]) -> None:
    """Start one worker and return immediately; status lives in the task record."""
    log_dir = TASKS_DIR / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"{spec['task_id']}.log"
    with log_path.open("ab") as log:
        process = subprocess.Popen(
            build_probe_command(spec),
            cwd=str(BACKEND_DIR),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
        )
    threading.Thread(target=_watch_exit, args=(spec["task_id"], process, log_path), daemon=True).start()


def runner_callable(runner: Callable[[dict[str, Any]], None] | None = None) -> Callable[[dict[str, Any]], None]:
    return runner or spawn_probe
