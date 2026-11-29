"""File-based storage for Agent performance calibration configuration snapshots.

Each calibration is one JSON document under
``<runs_dir>/_benchmark/calibrations``.  The folder is derived from the configured
``runs_dir`` (the git-ignored scratch area) so a calibration record lives beside,
but never inside, an experiment's output directory.

Task 1 persisted the configuration snapshot; task 2 adds the sampling population
summary and the sampled Agent list.  The sample is written once at creation, so a
historical record never resamples.  Task 3 adds the lifecycle states
(``configured`` → ``running`` → ``succeeded`` / ``failed``) and an ``update``
that rewrites the same document atomically, so a warmup can persist every
completed Agent before the next one starts.

A record deliberately contains no credential: the model section keeps descriptive
metadata and ``api_key_configured`` only.  Writes are atomic (temporary file +
``os.replace``) so a reader never sees a half-written record.
"""
from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from server.settings import Settings

CONFIG_VERSION = "calibration-config-v1"
STATUS_CONFIGURED = "configured"
STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
STATUSES = (STATUS_CONFIGURED, STATUS_RUNNING, STATUS_SUCCEEDED, STATUS_FAILED)

_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")


def _now() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


def default_root(settings: Settings) -> Path:
    return Path(settings.runs_dir) / "_benchmark" / "calibrations"


class CalibrationStore:
    """Create and query calibration configuration snapshots."""

    def __init__(self, settings: Settings, root: Path | None = None):
        self.settings = settings
        self.root = Path(root) if root is not None else default_root(settings)

    def _path(self, calibration_id: str) -> Path:
        if not _ID_PATTERN.match(str(calibration_id)):
            raise ValueError(f"非法 calibration_id: {calibration_id}")
        return self.root / f"calibration_{calibration_id}.json"

    def _write(self, record: dict[str, Any]) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        path = self._path(record["calibration_id"])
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
        config: dict[str, Any],
        model: dict[str, Any],
        population: dict[str, Any],
        sample: dict[str, Any],
        formal_baseline: dict[str, Any],
        config_version: str = CONFIG_VERSION,
    ) -> dict[str, Any]:
        calibrated_at = _now()
        record = {
            "calibration_id": f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}",
            "kind": "agent_performance_calibration",
            "status": STATUS_CONFIGURED,
            "config_version": config_version,
            "created_at": calibrated_at,
            "updated_at": calibrated_at,
            "config": dict(config),
            "model": dict(model),
            "population": dict(population),
            "sample": dict(sample),
            "formal_baseline": dict(formal_baseline),
            "result": None,
            "error": None,
        }
        self._write(record)
        return record

    def get(self, calibration_id: str) -> dict[str, Any] | None:
        if not _ID_PATTERN.match(str(calibration_id)):
            return None
        try:
            return json.loads(
                self._path(calibration_id).read_text(encoding="utf-8")
            )
        except (FileNotFoundError, ValueError):
            return None

    def update(self, calibration_id: str, **changes: Any) -> dict[str, Any]:
        """Atomically rewrite one record's fields; unknown ids raise ``KeyError``."""
        record = self.get(calibration_id)
        if record is None:
            raise KeyError(f"找不到校准任务 {calibration_id}")
        record.update(changes)
        record["updated_at"] = _now()
        self._write(record)
        return record

    def records(self) -> list[dict[str, Any]]:
        """Load every readable snapshot; ordering and formatting live in the service."""
        result: list[dict[str, Any]] = []
        if self.root.is_dir():
            for path in self.root.glob("calibration_*.json"):
                try:
                    result.append(json.loads(path.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    continue
        return result
