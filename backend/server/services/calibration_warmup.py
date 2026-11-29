"""Serial warmup for a calibration task: real Agents, one at a time.

The warmup exists to prove that the model configuration recorded in a calibration
snapshot can still drive a real decision, and to collect a first, honest timing
sample.  It deliberately does **not** measure throughput:

* Agents run strictly one after another, each in its own worker process
  (:mod:`benchmark.calibration_worker`, spawned by
  :mod:`server.services.calibration_warmup_runner`);
* the decision goes through the real ``PersonalizedStockTrader.input_info`` on a
  temporary copy of the seed database --- no mock model, no ``simulation.engine``,
  no matching, no posts, no ``runs/<run_id>``;
* results live in a ``warmup`` section of the calibration record, apart from the
  ``config`` / ``model`` / ``sample`` snapshots taken by tasks 1 and 2.

Before anything runs the service refuses to continue when the calibration is
missing, already running/succeeded without ``force``, when the current model has
drifted from the snapshot, when the sample list is unusable, or when the seed
database / calibration date cannot be read.  A changed model is never silently
used for an old calibration.

Every finished Agent is persisted immediately, so a later failure (or a crash)
keeps the results that already succeeded.  Source-database hashes are compared
before and after the run to prove the seed data was not modified.
"""
from __future__ import annotations

import hashlib
import sqlite3
import time
from datetime import date as DateType
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

import yaml

from benchmark.calibration_store import (
    STATUS_FAILED,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    CalibrationStore,
)
from server.registry import ConflictError
from server.services.calibration_tasks import (
    MODEL_IDENTITY_FIELDS,
    CalibrationTaskService,
)
from server.services.calibration_warmup_runner import run_warmup_agent
from server.settings import Settings, get_settings

# 第一版预热只验证「真实模型 + 真实决策入口」是否可用，因此只取少量样本。
DEFAULT_WARMUP_COUNT = 2
MAX_WARMUP_COUNT = 2

REQUIRED_TABLES = ("Profiles", "Strategy", "StockData", "StockProfile")

EXECUTION_PROFILE_NOTE = (
    "首日路径：强制激活（is_activate_user=True）、非 top 用户（不读全体新闻）、"
    "非 random trader、无论坛交互、day_1st=True；运行期间不启动撮合、论坛落库与 checkpoint。"
    "正式实验按 activate_prob 激活、top 用户读新闻、非首日参与论坛并每日撮合，"
    "因此预热耗时只代表该路径，不能当作完整正式实验的单日成本，也不能当作并发吞吐量。"
)


def _now() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class CalibrationWarmupService:
    """Validate a calibration task, run a few real Agents serially, persist it."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        store: CalibrationStore | None = None,
        tasks: CalibrationTaskService | None = None,
        runner: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ):
        self.settings = settings or get_settings()
        self.store = store or CalibrationStore(self.settings)
        self.tasks = tasks or CalibrationTaskService(self.settings, store=self.store)
        self.samples = self.tasks.samples
        # Injectable so lifecycle tests can replace the worker subprocess.
        self.runner: Callable[[dict[str, Any]], dict[str, Any]] = (
            runner or run_warmup_agent
        )

    # -- entry point -------------------------------------------------------

    def run(
        self,
        calibration_id: str,
        *,
        agent_limit: int | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Execute the serial warmup and return the updated raw record.

        ``force`` is the only way to re-run a ``running`` or already successful
        calibration; the previous ``warmup`` is then archived in
        ``warmup_history`` instead of being overwritten silently.
        """
        preflight_started = time.perf_counter()
        record = self._record(calibration_id)
        self._guard_status(record, force=force)
        model = self._model(record)
        calibration_date = str((record.get("config") or {}).get("calibration_date") or "")
        user_ids = self._planned_agents(record, agent_limit)
        database = self._prepare_database(calibration_date, user_ids)
        secrets = self._secrets()
        preflight_ms = round((time.perf_counter() - preflight_started) * 1000, 2)

        before_hash = _sha256(database)
        history = list(record.get("warmup_history") or [])
        previous = record.get("warmup")
        if isinstance(previous, dict) and previous:
            history.append(previous)

        warmup: dict[str, Any] = {
            "status": STATUS_RUNNING,
            "attempt": len(history) + 1,
            "started_at": _now(),
            "finished_at": None,
            "planned_count": len(user_ids),
            "executed_count": 0,
            "success_count": 0,
            "failure_count": 0,
            "total_wall_time_ms": None,
            "preflight_ms": preflight_ms,
            "execution": {
                "mode": "serial",
                "concurrency": 1,
                "isolated_subprocess": True,
                "note": "一次只执行一个 Agent：上一个结束或被记录为失败后才启动下一个。",
            },
            "execution_profile": self._profile(calibration_date),
            "model": {
                "model_name": model.get("model_name"),
                "base_url": model.get("base_url"),
                "api_key_configured": bool(model.get("api_key_configured")),
                "fingerprint": model.get("fingerprint"),
                "captured_at": model.get("captured_at"),
            },
            "source_database": {
                "path": "data/sys_1000.db",
                "sha256_before": before_hash,
                "sha256_after": None,
                "unchanged": None,
            },
            "agents": [],
            "duration_summary": None,
            "error": None,
        }
        # 先落盘 running，进程意外退出时仍能看出本次执行尝试。
        self.store.update(
            calibration_id,
            status=STATUS_RUNNING,
            warmup=warmup,
            warmup_history=history[-5:],
            error=None,
        )

        output_dir = (
            Path(self.settings.runs_dir)
            / "_benchmark"
            / "calibrations"
            / "warmup"
            / str(calibration_id)
        )
        wall_started = time.perf_counter()
        loop_error: Exception | None = None
        try:
            for user_id in user_ids:
                entry = self._run_one(
                    record, user_id, output_dir, calibration_date, model, secrets
                )
                warmup["agents"].append(entry)
                warmup["executed_count"] = len(warmup["agents"])
                warmup["success_count"] = sum(
                    1
                    for item in warmup["agents"]
                    if item["status"] == STATUS_SUCCEEDED
                )
                warmup["failure_count"] = (
                    warmup["executed_count"] - warmup["success_count"]
                )
                warmup["duration_summary"] = self._distribution(
                    [
                        item["duration_ms"]
                        for item in warmup["agents"]
                        if item["status"] == STATUS_SUCCEEDED
                        and item["duration_ms"] is not None
                    ]
                )
                # 每个 Agent 结束就落盘，失败不会丢失此前已完成的结果。
                self.store.update(calibration_id, warmup=warmup)
        except Exception as error:  # 执行器之外的异常，同样要保留已完成结果
            loop_error = error
            warmup["error"] = {
                "type": type(error).__name__,
                "message": self._redact(str(error), secrets),
            }

        total_wall_time_ms = round((time.perf_counter() - wall_started) * 1000, 2)
        after_hash = _sha256(database)
        unchanged = before_hash == after_hash
        warmup["total_wall_time_ms"] = total_wall_time_ms
        warmup["source_database"].update(
            {"sha256_after": after_hash, "unchanged": unchanged}
        )
        warmup["finished_at"] = _now()

        if not unchanged and warmup["error"] is None:
            warmup["error"] = {
                "type": "SourceDatabaseChanged",
                "message": "源数据库在预热期间发生变化，本次结果不可信，请检查后重新执行",
            }
        warmup["status"] = (
            STATUS_SUCCEEDED
            if warmup["failure_count"] == 0 and loop_error is None and unchanged
            else STATUS_FAILED
        )
        return self.store.update(
            calibration_id,
            status=warmup["status"],
            warmup=warmup,
            error=warmup["error"],
        )

    # -- shared with the concurrent stage ---------------------------------

    def verify_model(self, record: dict[str, Any]) -> dict[str, Any]:
        """Public reuse: the model must still match the calibration snapshot."""
        return self._model(record)

    def verify_database(self, calibration_date: str, user_ids: list[str]) -> Path:
        """Public reuse: seed database, tables and calibration-date readability."""
        return self._prepare_database(calibration_date, user_ids)

    def execution_profile(self, calibration_date: str) -> dict[str, Any]:
        """Public reuse: the first-day decision path this worker really uses."""
        return self._profile(calibration_date)

    def secrets(self) -> list[str]:
        """Public reuse: configured key values, only used for redaction."""
        return self._secrets()

    def redact(self, text: str, secrets: list[str]) -> str:
        return self._redact(text, secrets)

    # -- preflight ---------------------------------------------------------

    def _record(self, calibration_id: str) -> dict[str, Any]:
        record = self.store.get(calibration_id)
        if record is None:
            raise LookupError(f"找不到校准任务 {calibration_id}")
        return record

    def _guard_status(self, record: dict[str, Any], *, force: bool) -> None:
        status = record.get("status")
        if force:
            return
        if status == STATUS_RUNNING:
            raise ConflictError(
                "校准任务正在执行预热；如确认上次执行已中断，请使用 force 重新执行"
            )
        if status == STATUS_SUCCEEDED:
            raise ConflictError(
                "该校准任务已完成预热，成功结果不会被静默覆盖；"
                "如需重新执行请显式使用 force，或新建校准任务"
            )

    def _model(self, record: dict[str, Any]) -> dict[str, Any]:
        """Refuse to run with a model other than the one the snapshot recorded."""
        stored = record.get("model") or {}
        try:
            current = self.tasks.current_model()
        except ValueError as error:
            raise ValueError(f"当前模型配置不可用，无法执行预热：{error}") from error
        changed = [
            name
            for name in MODEL_IDENTITY_FIELDS
            if stored.get(name) != current.get(name)
        ]
        if changed or stored.get("fingerprint") != current.get("fingerprint"):
            detail = "、".join(changed) if changed else "fingerprint"
            raise ValueError(
                f"模型配置与校准任务快照不一致（{detail}）；"
                "历史校准任务不能改用新模型执行，请重新创建校准任务"
            )
        return current

    def _planned_agents(
        self, record: dict[str, Any], agent_limit: int | None
    ) -> list[str]:
        sample = record.get("sample") or {}
        raw = sample.get("user_ids")
        if not isinstance(raw, list) or not raw:
            raise ValueError("校准任务缺少样本名单，无法执行预热")
        user_ids = [str(item) for item in raw]
        if len(set(user_ids)) != len(user_ids):
            raise ValueError("校准任务样本名单存在重复 Agent，拒绝执行预热")
        if sample.get("selected_count") != len(user_ids):
            raise ValueError(
                "样本名单数量与记录不一致："
                f"selected_count={sample.get('selected_count')}，实际 {len(user_ids)}"
            )
        limit = DEFAULT_WARMUP_COUNT if agent_limit is None else agent_limit
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError(f"agent_limit 必须是正整数，当前为 {agent_limit!r}")
        if limit > MAX_WARMUP_COUNT:
            raise ValueError(
                f"第一版预热最多执行 {MAX_WARMUP_COUNT} 个 Agent，当前为 {limit}"
            )
        # 预热数量不超过样本数量，也不把预热 Agent 重复计入后续并发批次。
        return user_ids[: min(limit, len(user_ids))]

    def _prepare_database(
        self, calibration_date: str, user_ids: list[str]
    ) -> Path:
        """Verify the seed database, its tables and the calibration date."""
        database = self.samples.seed_database()
        if not database.is_file():
            raise ValueError("种子数据库 data/sys_1000.db 不可用，无法执行预热")
        try:
            day = DateType.fromisoformat(str(calibration_date))
        except (TypeError, ValueError) as error:
            raise ValueError(
                f"校准日期不合法：{calibration_date!r}"
            ) from error
        previous_day = (day - timedelta(days=1)).strftime("%Y-%m-%d 00:00:00")
        try:
            tables = {
                str(row["name"])
                for row in self.samples.store.rows(
                    database, "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
        except sqlite3.Error as error:
            raise ValueError(f"读取种子数据库失败：{error}") from error
        missing = [name for name in REQUIRED_TABLES if name not in tables]
        if missing:
            raise ValueError("种子数据库缺少必要数据表：" + "、".join(missing))

        stock_rows = self.samples.store.scalar(
            database, "SELECT count(*) FROM StockData WHERE date <= ?", (day.isoformat(),)
        )
        if not stock_rows:
            raise ValueError(
                f"校准日期 {day.isoformat()} 之前的行情数据不可读，无法执行预热"
            )

        for user_id in user_ids:
            profile_rows = self.samples.store.scalar(
                database,
                "SELECT count(*) FROM Profiles WHERE CAST(user_id AS TEXT) = ? AND created_at = ?",
                (user_id, previous_day),
            )
            if not profile_rows:
                raise ValueError(
                    f"Agent {user_id} 在校准日前一天（{previous_day}）没有账户快照，"
                    "无法读取校准日期数据"
                )
            strategy_rows = self.samples.store.scalar(
                database,
                "SELECT count(*) FROM Strategy WHERE CAST(user_id AS TEXT) = ?",
                (user_id,),
            )
            if not strategy_rows:
                raise ValueError(f"Agent {user_id} 缺少策略记录，无法执行预热")
        return database

    # -- execution ---------------------------------------------------------

    def _run_one(
        self,
        record: dict[str, Any],
        user_id: str,
        output_dir: Path,
        calibration_date: str,
        model: dict[str, Any],
        secrets: list[str],
    ) -> dict[str, Any]:
        spec = {
            "calibration_id": str(record.get("calibration_id")),
            "user_id": user_id,
            "date": calibration_date,
            "user_count": (record.get("formal_baseline") or {}).get("user_count"),
            "seed_db": str(self.samples.seed_database()),
            "config_path": str(self.settings.project_root / "config" / "api.yaml"),
            "output": str(output_dir / f"{user_id}.json"),
            "env": self.settings.as_environ(),
            "model_name": model.get("model_name"),
            "model_fingerprint": model.get("fingerprint"),
        }
        started_at = datetime.now()
        started = time.perf_counter()
        try:
            result = self.runner(spec)
        except Exception as error:
            return self._failed_entry(user_id, started_at, started, error, secrets)
        return self._entry(user_id, started_at, started, result, secrets)

    def _entry(
        self,
        user_id: str,
        started_at: datetime,
        started: float,
        result: Any,
        secrets: list[str],
    ) -> dict[str, Any]:
        if not isinstance(result, dict):
            return self._failed_entry(
                user_id,
                started_at,
                started,
                RuntimeError("预热执行器返回了非对象结果"),
                secrets,
            )
        status = (
            STATUS_SUCCEEDED if result.get("status") == STATUS_SUCCEEDED else STATUS_FAILED
        )
        error = result.get("error")
        if status == STATUS_FAILED and not error:
            error = {"type": "UnknownError", "message": "预热未返回明确的失败原因"}
        return {
            "user_id": user_id,
            "status": status,
            "started_at": result.get("started_at")
            or started_at.isoformat(timespec="milliseconds"),
            "ended_at": result.get("ended_at")
            or datetime.now().isoformat(timespec="milliseconds"),
            # 端到端耗时：包含子进程启动与隔离准备，用于串行墙钟核对。
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            # worker 内部耗时：隔离准备 + Agent 构造 + 决策。
            "agent_duration_ms": result.get("agent_duration_ms"),
            "llm_calls": result.get("llm_calls"),
            "llm_failed_calls": result.get("llm_failed_calls"),
            # 缺失的 token 数据保持 null，绝不伪造为 0。
            "prompt_tokens": result.get("prompt_tokens"),
            "completion_tokens": result.get("completion_tokens"),
            "total_tokens": result.get("total_tokens"),
            "tokens_complete": bool(result.get("tokens_complete")),
            "llm_errors": [
                self._redact(str(item), secrets)
                for item in (result.get("llm_errors") or [])
            ],
            "decision": result.get("decision"),
            "timing": result.get("timing"),
            "seed_db_unchanged": (result.get("isolation") or {}).get(
                "seed_db_unchanged"
            ),
            "error": self._sanitised_error(error, secrets),
        }

    def _failed_entry(
        self,
        user_id: str,
        started_at: datetime,
        started: float,
        error: Exception,
        secrets: list[str],
    ) -> dict[str, Any]:
        return {
            "user_id": user_id,
            "status": STATUS_FAILED,
            "started_at": started_at.isoformat(timespec="milliseconds"),
            "ended_at": datetime.now().isoformat(timespec="milliseconds"),
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            "agent_duration_ms": None,
            "llm_calls": None,
            "llm_failed_calls": None,
            "prompt_tokens": None,
            "completion_tokens": None,
            "total_tokens": None,
            "tokens_complete": False,
            "llm_errors": [],
            "decision": None,
            "timing": None,
            "seed_db_unchanged": None,
            "error": {
                "type": type(error).__name__,
                "message": self._redact(str(error), secrets),
            },
        }

    # -- helpers -----------------------------------------------------------

    def _secrets(self) -> list[str]:
        """Key values read only to redact them from persisted messages."""
        path = Path(self.settings.project_root) / "config" / "api.yaml"
        try:
            config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            return []
        values = config.get("api_key") or []
        if isinstance(values, str):
            values = [values]
        return [
            str(value)
            for value in values
            if value and len(str(value)) >= 4
        ]

    @staticmethod
    def _redact(text: str, secrets: list[str]) -> str:
        for secret in secrets:
            text = text.replace(secret, "***")
        return text

    def _sanitised_error(
        self, error: Any, secrets: list[str]
    ) -> dict[str, str] | None:
        if not error:
            return None
        if not isinstance(error, dict):
            return {"type": "Error", "message": self._redact(str(error), secrets)}
        return {
            "type": str(error.get("type") or "Error"),
            "message": self._redact(str(error.get("message") or ""), secrets),
        }

    @staticmethod
    def _profile(calibration_date: str) -> dict[str, Any]:
        return {
            "calibration_date": calibration_date,
            "is_first_day": True,
            "is_trading_day": True,
            "force_activate": True,
            "is_top_user": False,
            "is_random_trader": False,
            "news_enabled": False,
            "forum_enabled": False,
            "note": EXECUTION_PROFILE_NOTE,
        }

    @staticmethod
    def _distribution(durations: list[float]) -> dict[str, Any]:
        """Successful-Agent duration distribution; failed Agents never dilute it."""
        ordered = sorted(durations)
        if not ordered:
            return {
                "count": 0,
                "min_ms": None,
                "median_ms": None,
                "mean_ms": None,
                "max_ms": None,
            }
        middle = len(ordered) // 2
        median = (
            ordered[middle]
            if len(ordered) % 2
            else (ordered[middle - 1] + ordered[middle]) / 2
        )
        return {
            "count": len(ordered),
            "min_ms": round(ordered[0], 2),
            "median_ms": round(median, 2),
            "mean_ms": round(sum(ordered) / len(ordered), 2),
            "max_ms": round(ordered[-1], 2),
        }
