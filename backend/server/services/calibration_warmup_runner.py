"""Run one calibration warmup Agent in a detached worker process.

Warmup must stay serial: one Agent at a time, in its own process, so a slow or
crashed decision cannot overlap the next one.  This module only builds the
command and waits for the worker's JSON result; the decision itself lives in
``benchmark.calibration_worker`` (which imports pandas and ``simulation``).

The HTTP process must not import that worker module, for the same reason the V1
probe is spawned instead of called in-process.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from benchmark.task_store import BACKEND_DIR

WORKER_MODULE = "benchmark.calibration_worker"


def build_warmup_command(spec: dict[str, Any]) -> list[str]:
    command = [
        sys.executable,
        "-m",
        WORKER_MODULE,
        "--user-id",
        str(spec["user_id"]),
        "--date",
        str(spec["date"]),
        "--seed-db",
        str(spec["seed_db"]),
        "--config-path",
        str(spec["config_path"]),
        "--output",
        str(spec["output"]),
    ]
    if spec.get("user_count") is not None:
        command.extend(["--user-count", str(spec["user_count"])])
    if spec.get("model_name"):
        command.extend(["--model-name", str(spec["model_name"])])
    if spec.get("model_fingerprint"):
        command.extend(["--model-fingerprint", str(spec["model_fingerprint"])])
    return command


def run_warmup_agent(spec: dict[str, Any]) -> dict[str, Any]:
    """Execute one Agent synchronously and return its result document."""
    output = Path(spec["output"])
    output.parent.mkdir(parents=True, exist_ok=True)
    # Never let a previous attempt's file masquerade as this Agent's result.
    if output.exists():
        output.unlink()

    environment = {**os.environ, "PYTHONUNBUFFERED": "1"}
    environment.update({key: str(value) for key, value in (spec.get("env") or {}).items()})
    completed = subprocess.run(
        build_warmup_command(spec),
        cwd=str(BACKEND_DIR),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        env=environment,
    )
    if completed.returncode != 0 and not output.is_file():
        detail = (completed.stderr or completed.stdout or "").strip().splitlines()
        tail = detail[-1] if detail else "无输出"
        raise RuntimeError(
            f"预热子进程异常退出（exit code {completed.returncode}）：{tail}"
        )
    if not output.is_file():
        raise RuntimeError("预热子进程未产出结果文件")
    try:
        result = json.loads(output.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise RuntimeError(f"预热结果无法读取：{error}") from error
    if not isinstance(result, dict):
        raise RuntimeError("预热结果格式不正确")
    return result
