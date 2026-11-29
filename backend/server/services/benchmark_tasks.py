"""Read-only access to persisted benchmark tasks, plus task creation."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import yaml

from benchmark.summary import (
    aggregate,
    compare_tasks,
    list_item,
    matches,
    summarise_task,
)
from benchmark.task_store import TaskStore
from server.services.agent_samples import AgentSampleService
from server.services.benchmark_runner import spawn_probe
from server.settings import Settings, get_settings


class BenchmarkTaskService:
    """Expose task list/summary/comparison reads and start new probes."""

    def __init__(
        self,
        settings: Settings | None = None,
        root: Path | None = None,
        runner: Callable[[dict[str, Any]], None] | None = None,
    ):
        self.settings = settings or get_settings()
        self.store = TaskStore(root)
        self.samples = AgentSampleService(self.settings)
        # Injectable so lifecycle tests can replace the subprocess launcher.
        self.runner = runner or spawn_probe

    # -- create -----------------------------------------------------------

    def _model_info(self, config_path: Path) -> dict[str, Any] | None:
        try:
            config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            return None
        keys = config.get("api_key") or []
        if isinstance(keys, str):
            keys = [keys]
        return {
            "path": str(config_path),
            "model_name": config.get("model_name"),
            "base_url": config.get("base_url"),
            "api_key_configured": any(str(key).strip() for key in keys if key is not None),
            "timeout": config.get("timeout", 120),
        }

    def _resolve_agent(self, user_id: str) -> dict[str, Any] | None:
        """Return the user's position in the formal prefix, or ``None``."""
        database = self.samples.seed_database()
        rows = self.samples.store.rows(
            database,
            "SELECT count(DISTINCT user_id) AS n FROM Profiles WHERE CAST(user_id AS TEXT) = ?",
            (str(user_id),),
        )
        if not rows or int(rows[0]["n"]) == 0:
            return None
        rank = int(
            self.samples.store.scalar(
                database,
                "SELECT count(DISTINCT user_id) FROM Profiles WHERE CAST(user_id AS TEXT) < ?",
                (str(user_id),),
            )
            or 0
        ) + 1
        return {"rank": rank}

    def create_task(
        self,
        *,
        user_id: str,
        date: str,
        user_count: int | None = None,
        debug: bool = False,
    ) -> dict[str, Any]:
        target = self._resolve_agent(user_id)
        if target is None:
            raise LookupError(f"user_id={user_id} 不在种子库 Profiles 中")
        if user_count is not None and target["rank"] > user_count:
            raise ValueError(
                f"user_id={user_id} 按 user_id 升序排第 {target['rank']} 位，"
                f"不在前 {user_count} 个正式实验样本内"
            )

        config_path = self.settings.project_root / "config" / "api.yaml"
        if not config_path.is_file():
            raise FileNotFoundError(f"模型配置文件不存在: {config_path}")

        record = self.store.create(
            user_id=str(user_id),
            date=date,
            config_path=config_path,
            user_count=user_count,
            debug=debug,
            model=self._model_info(config_path),
        )
        spec = {
            "task_id": record["task_id"],
            "user_id": str(user_id),
            "date": date,
            "user_count": user_count,
            "debug": debug,
        }
        try:
            self.runner(spec)
        except Exception as error:
            self.store.fail(record["task_id"], error=error, duration_ms=0.0)
            raise RuntimeError(f"启动后台测速失败: {error}") from error
        return {
            "task_id": record["task_id"],
            "status": "running",
            "user_id": str(user_id),
            "date": date,
            "created_at": record["created_at"],
            "status_url": f"/api/benchmark/tasks/{record['task_id']}",
        }

    # -- reads ------------------------------------------------------------

    def _filtered(
        self,
        *,
        status: str | None = None,
        user_id: str | None = None,
        strategy: str | None = None,
        model_name: str | None = None,
    ) -> list[dict[str, Any]]:
        records = [
            record
            for record in self.store.records()
            if matches(
                record,
                status=status,
                user_id=user_id,
                strategy=strategy,
                model_name=model_name,
            )
        ]
        records.sort(key=lambda item: item.get("created_at") or "", reverse=True)
        return records

    def list_tasks(
        self,
        *,
        page: int = 1,
        page_size: int = 50,
        status: str | None = None,
        user_id: str | None = None,
        strategy: str | None = None,
        model_name: str | None = None,
    ) -> dict[str, Any]:
        records = self._filtered(
            status=status, user_id=user_id, strategy=strategy, model_name=model_name
        )
        start = (page - 1) * page_size
        return {
            "items": [list_item(record) for record in records[start : start + page_size]],
            "page": page,
            "page_size": page_size,
            "total": len(records),
        }

    def summary(
        self,
        *,
        status: str | None = None,
        user_id: str | None = None,
        strategy: str | None = None,
        model_name: str | None = None,
    ) -> dict[str, Any]:
        records = self._filtered(
            status=status, user_id=user_id, strategy=strategy, model_name=model_name
        )
        return aggregate(records)

    def get(self, task_id: str) -> dict[str, Any] | None:
        return self.store.get(task_id)

    def task_summary(self, task_id: str) -> dict[str, Any] | None:
        record = self.store.get(task_id)
        return summarise_task(record) if record is not None else None

    def compare(self, task_ids: list[str]) -> dict[str, Any]:
        unique: list[str] = []
        for task_id in task_ids:
            if task_id and task_id not in unique:
                unique.append(task_id)
        return compare_tasks([self.store.get(task_id) for task_id in unique], unique)
