"""File-based storage for single-Agent benchmark tasks.

Each task is one JSON document under ``backend/runs/_benchmark/tasks``.  This
is deliberately not a database: the probe writes a handful of records per day,
the control plane only needs list/detail reads, and ``runs/`` is already the
git-ignored scratch area for benchmark output.

Lifecycle: ``running`` on creation, then ``succeeded`` or ``failed``.  Writes
are atomic (temporary file + ``os.replace``) so a query never sees half a
record.
"""
from __future__ import annotations

import json
import os
import re
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
TASKS_DIR = BACKEND_DIR / "runs" / "_benchmark" / "tasks"
_TASK_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")

STATUSES = ("running", "succeeded", "failed")


def _now() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


class TaskStore:
    """Create, update and query benchmark task records."""

    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root is not None else TASKS_DIR

    def _path(self, task_id: str) -> Path:
        if not _TASK_ID_PATTERN.match(task_id):
            raise ValueError(f"非法 task_id: {task_id}")
        return self.root / f"task_{task_id}.json"

    def _write(self, record: dict[str, Any]) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        path = self._path(record["task_id"])
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(
            json.dumps(record, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        os.replace(temporary, path)
        return path

    def create(
        self,
        *,
        user_id: str,
        date: str,
        config_path: Path | str,
        user_count: int | None = None,
        debug: bool = False,
        model: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        task_id = f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}"
        record = {
            "task_id": task_id,
            "kind": "single_agent_single_day",
            "status": "running",
            "created_at": _now(),
            "updated_at": _now(),
            "finished_at": None,
            "duration_ms": None,
            "request": {
                "user_id": str(user_id),
                "date": str(date),
                "user_count": user_count,
                "debug": bool(debug),
                "config_path": str(config_path),
            },
            "user": None,
            "strategy": None,
            "model": model,
            "timing": None,
            "result": None,
            "error": None,
            "report_path": None,
        }
        self._write(record)
        return record

    def succeed(
        self,
        task_id: str,
        *,
        report: dict[str, Any],
        duration_ms: float,
    ) -> dict[str, Any]:
        record = self.get(task_id) or {"task_id": task_id}
        record.update(
            {
                "status": "succeeded",
                "updated_at": _now(),
                "finished_at": _now(),
                "duration_ms": round(duration_ms, 2),
                "user": report.get("user"),
                "strategy": (report.get("user") or {}).get("strategy"),
                "model": report.get("model"),
                "timing": report.get("timing"),
                "result": report.get("result"),
                "report_path": report.get("output_path"),
                "error": None,
            }
        )
        self._write(record)
        return record

    def fail(
        self,
        task_id: str,
        *,
        error: BaseException,
        duration_ms: float,
    ) -> dict[str, Any]:
        record = self.get(task_id) or {"task_id": task_id}
        record.update(
            {
                "status": "failed",
                "updated_at": _now(),
                "finished_at": _now(),
                "duration_ms": round(duration_ms, 2),
                "error": {
                    "type": type(error).__name__,
                    "message": str(error),
                    "traceback": "".join(
                        traceback.format_exception(type(error), error, error.__traceback__)
                    ),
                },
            }
        )
        self._write(record)
        return record

    def get(self, task_id: str) -> dict[str, Any] | None:
        if not _TASK_ID_PATTERN.match(str(task_id)):
            return None
        path = self.root / f"task_{task_id}.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return None

    def records(self) -> list[dict[str, Any]]:
        """Load every readable task record; formatting lives in ``summary``."""
        result: list[dict[str, Any]] = []
        if self.root.is_dir():
            for path in self.root.glob("task_*.json"):
                try:
                    result.append(json.loads(path.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    continue
        return result
