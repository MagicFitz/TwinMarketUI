"""Controlled concurrent calibration: measure real Agent decision throughput.

Task 3 proved that the recorded model configuration can drive one real decision
at a time.  This stage runs the same first-day decision path with a small,
bounded number of Agents in parallel, for a low-to-high list of concurrency
levels, and reports *measured* wall-clock throughput per level.

What is measured and what is not
--------------------------------
* Every Agent still runs in its own worker process
  (:mod:`benchmark.calibration_worker`) on its own temporary database copy, so a
  slow Agent cannot block or corrupt another one.
* ``total_wall_time_ms`` is the real batch schedule-to-finish time; throughput is
  ``success_agents / seconds``.  It is never derived from an average Agent
  duration divided by a configured worker count.
* Only success counts towards throughput; failed or timed-out Agents are
  reported separately.
* This is *not* a full formal-run estimate: it covers the first-day decision
  path only (no news, no forum, no matching, no checkpoint).

Preflight refuses to run when the calibration is missing, task 3's warmup did
not fully succeed, the model fingerprint drifted, the sample list is unusable,
the seed database / calibration date cannot be read, or the remaining (not yet
warmed-up) Agents are insufficient.  Warmup Agents are never re-used in the
concurrent batch.  A per-``calibration_id`` lock plus a persisted ``running``
state keeps duplicate requests out; only an explicit ``force`` re-run is allowed
and it archives the previous result in ``concurrent_calibration_history``.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from benchmark.calibration_store import (
    STATUS_FAILED,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    CalibrationStore,
)
from server.registry import ConflictError
from server.services.calibration_tasks import CalibrationTaskService
from server.services.calibration_warmup import CalibrationWarmupService
from server.services.calibration_warmup_runner import run_warmup_agent
from server.settings import Settings, get_settings

DEFAULT_AGENT_COUNT = 4
MAX_AGENT_COUNT = 8
DEFAULT_LEVELS: tuple[int, ...] = (2, 4)
MAX_CONCURRENCY = 8
# 单个 Agent 从提交到真正启动超过该阈值，视为发生了排队。
QUEUE_THRESHOLD_MS = 50.0
# 一个梯度的失败率达到该比例时停止更高并发，避免继续放大模型服务压力。
STOP_FAILURE_RATE = 0.5
HISTORY_LIMIT = 5
CONCURRENT_VERSION = "calibration-concurrent-v1"


def agent_result_dir(settings: Settings, calibration_id: str) -> Path:
    """每个 Agent 独立结果文件的目录（原子写入，供中断后读取）。"""
    return (
        Path(settings.runs_dir)
        / "_benchmark"
        / "calibrations"
        / "concurrent"
        / str(calibration_id)
        / "results"
    )


def _now() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch).isoformat(timespec="milliseconds")


def _sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sum_or_none(values: list[Any]) -> int | None:
    """Sum reported values; ``None`` (not 0) when nothing was reported."""
    known = [int(value) for value in values if isinstance(value, int)]
    return sum(known) if known else None


class _CalibrationLocks:
    """One non-blocking lock per calibration id (in-process TOCTOU guard)."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}

    def get(self, calibration_id: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(calibration_id, threading.Lock())


_LOCKS = _CalibrationLocks()


class CalibrationConcurrentService:
    """Run low-to-high concurrency levels for one calibration task."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        store: CalibrationStore | None = None,
        tasks: CalibrationTaskService | None = None,
        warmup: CalibrationWarmupService | None = None,
        runner: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ):
        self.settings = settings or get_settings()
        self.store = store or CalibrationStore(self.settings)
        self.tasks = tasks or CalibrationTaskService(self.settings, store=self.store)
        self.warmup = warmup or CalibrationWarmupService(
            self.settings, store=self.store, tasks=self.tasks
        )
        # Injectable so scheduling/statistics tests never call a real model.
        self.runner: Callable[[dict[str, Any]], dict[str, Any]] = (
            runner or run_warmup_agent
        )
        self.samples = self.tasks.samples

    # -- entry point -------------------------------------------------------

    def run(
        self,
        calibration_id: str,
        *,
        agent_count: int | None = None,
        levels: list[int] | tuple[int, ...] | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        lock = _LOCKS.get(calibration_id)
        if not lock.acquire(blocking=False):
            raise ConflictError("该校准任务正在执行并发校准，请等待本轮结束后再试")
        try:
            return self._run_locked(
                calibration_id,
                agent_count=agent_count,
                levels=levels,
                force=force,
            )
        finally:
            lock.release()

    def _run_locked(
        self,
        calibration_id: str,
        *,
        agent_count: int | None,
        levels: list[int] | tuple[int, ...] | None,
        force: bool,
    ) -> dict[str, Any]:
        record = self._record(calibration_id)
        self._guard(record, force=force)
        model = self.warmup.verify_model(record)
        warmup_ids = self._warmup_agents(record)
        config = record.get("config") or {}
        calibration_date = str(config.get("calibration_date") or "")
        sample_ids = self._sample_ids(record)
        count, level_list = self._plan(record, agent_count, levels)
        batch = self._batch(sample_ids, warmup_ids, count, level_list)
        database = self.warmup.verify_database(calibration_date, batch)
        secrets = self.warmup.secrets()

        before_hash = _sha256(database)
        history = list(record.get("concurrent_calibration_history") or [])
        previous = record.get("concurrent_calibration")
        if isinstance(previous, dict) and previous:
            history.append(previous)

        concurrent: dict[str, Any] = {
            "version": CONCURRENT_VERSION,
            "status": STATUS_RUNNING,
            "attempt": len(history) + 1,
            "created_at": _now(),
            "finished_at": None,
            "execution_profile": self.warmup.execution_profile(calibration_date),
            "model": {
                "model_name": model.get("model_name"),
                "base_url": model.get("base_url"),
                "api_key_configured": bool(model.get("api_key_configured")),
                "fingerprint": model.get("fingerprint"),
            },
            "model_fingerprint": model.get("fingerprint"),
            "agent_count": count,
            "levels_planned": list(level_list),
            "sample_user_ids": list(sample_ids),
            "batch_user_ids": list(batch),
            "excluded_warmup_user_ids": list(warmup_ids),
            "concurrency_levels": [],
            "source_db_hash_before": before_hash,
            "source_db_hash_after": None,
            "source_db_unchanged": None,
            "stopped_early": False,
            "error": None,
        }
        # 先落盘 running：进程被中断时能识别残留状态，而不是看起来从未执行。
        self.store.update(
            calibration_id,
            status=STATUS_RUNNING,
            concurrent_calibration=concurrent,
            concurrent_calibration_history=history[-HISTORY_LIMIT:],
            error=None,
        )

        output_dir = (
            Path(self.settings.runs_dir)
            / "_benchmark"
            / "calibrations"
            / "concurrent"
            / str(calibration_id)
        )
        error: dict[str, str] | None = None
        agent_dir = agent_result_dir(self.settings, calibration_id)
        for level in level_list:
            # 先落盘梯度骨架（running），每个 Agent 完成后再增量更新。
            level_state = self._level_skeleton(level, batch)
            concurrent["concurrency_levels"].append(level_state)
            self.store.update(calibration_id, concurrent_calibration=concurrent)
            try:
                self._run_level(
                    calibration_id,
                    concurrent,
                    level_state,
                    record,
                    level,
                    batch,
                    calibration_date,
                    model,
                    secrets,
                    output_dir,
                    agent_dir,
                )
            except Exception as failure:  # 保留已完成梯度结果，并停止更高并发
                error = {
                    "type": type(failure).__name__,
                    "message": self.warmup.redact(str(failure), secrets),
                }
                break
            # 每个梯度结束即落盘，后续失败不会丢失已完成梯度。
            self.store.update(calibration_id, concurrent_calibration=concurrent)
            summary = level_state
            rate = (
                summary["failed_agents"] / summary["executed_agents"]
                if summary["executed_agents"]
                else 0.0
            )
            if rate >= STOP_FAILURE_RATE and level != level_list[-1]:
                concurrent["stopped_early"] = True
                error = {
                    "type": "HighFailureRate",
                    "message": (
                        f"并发度 {level} 的失败率为 {rate:.0%}（阈值 "
                        f"{STOP_FAILURE_RATE:.0%}），已停止更高并发梯度"
                    ),
                }
                break

        after_hash = _sha256(database)
        unchanged = before_hash == after_hash
        concurrent["source_db_hash_after"] = after_hash
        concurrent["source_db_unchanged"] = unchanged
        concurrent["finished_at"] = _now()
        if not unchanged and error is None:
            error = {
                "type": "SourceDatabaseChanged",
                "message": "源数据库在并发校准期间发生变化，本次结果不可信",
            }
        levels_done = concurrent["concurrency_levels"]
        all_green = (
            error is None
            and not concurrent["stopped_early"]
            and unchanged
            and len(levels_done) == len(level_list)
            and all(item["failed_agents"] == 0 for item in levels_done)
        )
        concurrent["status"] = STATUS_SUCCEEDED if all_green else STATUS_FAILED
        concurrent["error"] = error
        concurrent["summary"] = self._overall_summary(concurrent, level_list)
        return self.store.update(
            calibration_id,
            status=concurrent["status"],
            concurrent_calibration=concurrent,
            error=error,
        )

    # -- preflight ---------------------------------------------------------

    def _record(self, calibration_id: str) -> dict[str, Any]:
        record = self.store.get(calibration_id)
        if record is None:
            raise LookupError(f"找不到校准任务 {calibration_id}")
        return record

    def _guard(self, record: dict[str, Any], *, force: bool) -> None:
        section = record.get("concurrent_calibration") or {}
        status = section.get("status")
        if force:
            return
        if status == STATUS_RUNNING or record.get("status") == STATUS_RUNNING:
            raise ConflictError(
                "该校准任务正在执行校准；如确认上次执行已中断，请使用 force 重新执行"
            )
        if status == STATUS_SUCCEEDED:
            raise ConflictError(
                "该校准任务已完成并发校准，成功结果不会被静默覆盖；"
                "如需重新执行请显式使用 force，或新建校准任务"
            )

    def _warmup_agents(self, record: dict[str, Any]) -> list[str]:
        warmup = record.get("warmup") or {}
        agents = warmup.get("agents") or []
        if warmup.get("status") != STATUS_SUCCEEDED or not agents:
            raise ConflictError(
                "任务 3 的串行预热尚未成功完成，拒绝执行并发校准"
            )
        failed = [
            agent.get("user_id")
            for agent in agents
            if agent.get("status") != STATUS_SUCCEEDED
        ]
        if failed:
            raise ConflictError(
                "串行预热存在未成功的 Agent（"
                + "、".join(str(item) for item in failed)
                + "），拒绝执行并发校准"
            )
        if warmup.get("success_count") != len(agents):
            raise ConflictError("串行预热记录不完整（success_count 与 Agent 数不一致）")
        return [str(agent["user_id"]) for agent in agents]

    def _sample_ids(self, record: dict[str, Any]) -> list[str]:
        sample = record.get("sample") or {}
        raw = sample.get("user_ids")
        if not isinstance(raw, list) or not raw:
            raise ValueError("校准任务缺少样本名单，无法执行并发校准")
        user_ids = [str(item) for item in raw]
        if len(set(user_ids)) != len(user_ids):
            raise ValueError("校准任务样本名单存在重复 Agent，拒绝执行")
        if sample.get("selected_count") != len(user_ids):
            raise ValueError(
                "样本名单数量与记录不一致："
                f"selected_count={sample.get('selected_count')}，实际 {len(user_ids)}"
            )
        return user_ids

    def _plan(
        self,
        record: dict[str, Any],
        agent_count: int | None,
        levels: list[int] | tuple[int, ...] | None,
    ) -> tuple[int, list[int]]:
        count = DEFAULT_AGENT_COUNT if agent_count is None else agent_count
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            raise ValueError(f"agent_count 必须是正整数，当前为 {agent_count!r}")
        if count > MAX_AGENT_COUNT:
            raise ValueError(
                f"第一版并发校准的 agent_count 最多 {MAX_AGENT_COUNT}，当前为 {count}"
            )

        raw_levels = list(DEFAULT_LEVELS if levels is None else levels)
        if not raw_levels:
            raise ValueError("并发梯度不能为空")
        level_list: list[int] = []
        for level in raw_levels:
            if isinstance(level, bool) or not isinstance(level, int) or level < 1:
                raise ValueError(f"并发度必须是正整数，当前为 {level!r}")
            if level > MAX_CONCURRENCY:
                raise ValueError(
                    f"并发度最多 {MAX_CONCURRENCY}，当前为 {level}；"
                    "第一版不自动提高并发做压力测试"
                )
            if level > count:
                raise ValueError(
                    f"并发度 {level} 超过 agent_count={count}；每个梯度使用同一组 Agent"
                )
            if level in level_list:
                raise ValueError(f"并发度 {level} 重复")
            level_list.append(level)
        # 低并发到高并发，保证能观察效率随并发的变化。
        level_list.sort()
        return count, level_list

    def _batch(
        self,
        sample_ids: list[str],
        warmup_ids: list[str],
        count: int,
        levels: list[int],
    ) -> list[str]:
        warmup_set = set(warmup_ids)
        remaining = [user_id for user_id in sample_ids if user_id not in warmup_set]
        if len(remaining) < count:
            raise ValueError(
                f"预热后剩余样本 {len(remaining)} 个，不足以执行 {count} 个 Agent 的"
                f"并发梯度（最高并发度 {max(levels)}）；请重新创建 sample_count 更大的校准任务"
            )
        return remaining[:count]

    # -- level execution ---------------------------------------------------

    @staticmethod
    def _level_skeleton(level: int, batch: list[str]) -> dict[str, Any]:
        """梯度骨架：先落盘 running，中断后仍能看到计划与已完成 Agent。"""
        return {
            "concurrency_level": level,
            "status": STATUS_RUNNING,
            "complete": False,
            "planned_agents": len(batch),
            "executed_agents": 0,
            "success_agents": 0,
            "failed_agents": 0,
            "timeout_agents": 0,
            "rate_limited_agents": 0,
            "started_at": None,
            "finished_at": None,
            "total_wall_time_ms": None,
            "dispatch_ms": None,
            "mean_agent_duration_ms": None,
            "median_agent_duration_ms": None,
            "p90_agent_duration_ms": None,
            "p90_available": False,
            "total_llm_calls": None,
            "total_prompt_tokens": None,
            "total_completion_tokens": None,
            "total_tokens": None,
            "successful_throughput": None,
            "max_actual_concurrency": 0,
            "concurrency_match": False,
            "waves": math.ceil(len(batch) / level) if batch else 0,
            "queued_agents": 0,
            "max_queue_wait_ms": None,
            "mean_queue_wait_ms": None,
            "total_overhead_ms": 0.0,
            "agents": [],
        }

    @staticmethod
    def _refresh_counts(level_state: dict[str, Any]) -> None:
        agents = level_state["agents"]
        success = sum(1 for item in agents if item["success"])
        level_state["executed_agents"] = len(agents)
        level_state["success_agents"] = success
        level_state["failed_agents"] = len(agents) - success
        level_state["timeout_agents"] = sum(1 for item in agents if item["timeout"])
        level_state["rate_limited_agents"] = sum(
            1 for item in agents if item["rate_limited"]
        )

    def _write_agent_result(self, agent_dir: Path, entry: dict[str, Any]) -> None:
        """单个 Agent 完成即独立原子落盘，进程被强杀也不会丢。"""
        agent_dir.mkdir(parents=True, exist_ok=True)
        path = agent_dir / f"level{entry['concurrency_level']}_{entry['user_id']}.json"
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(
            json.dumps(entry, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        os.replace(temporary, path)

    def _run_level(
        self,
        calibration_id: str,
        concurrent: dict[str, Any],
        level_state: dict[str, Any],
        record: dict[str, Any],
        level: int,
        batch: list[str],
        calibration_date: str,
        model: dict[str, Any],
        secrets: list[str],
        output_dir: Path,
        agent_dir: Path,
    ) -> None:
        batch_start_epoch = time.time()
        level_state["started_at"] = _iso(batch_start_epoch)
        order = {user_id: index for index, user_id in enumerate(batch)}
        timings: list[tuple[float, float]] = []
        pool = ThreadPoolExecutor(
            max_workers=level, thread_name_prefix=f"calibration-c{level}"
        )
        try:
            futures = []
            for user_id in batch:
                queued_epoch = time.time()
                futures.append(
                    pool.submit(
                        self._run_agent,
                        record,
                        user_id,
                        level,
                        calibration_date,
                        model,
                        secrets,
                        output_dir,
                        queued_epoch,
                    )
                )
            for future in as_completed(futures):
                entry, started_epoch, finished_epoch = future.result()
                timings.append((started_epoch, finished_epoch))
                # 顺序：先独立落盘，再增量更新记录。中断时两者都保留已完成结果。
                self._write_agent_result(agent_dir, entry)
                level_state["agents"].append(entry)
                level_state["agents"].sort(
                    key=lambda item: order.get(item["user_id"], len(order))
                )
                self._refresh_counts(level_state)
                self.store.update(calibration_id, concurrent_calibration=concurrent)
        finally:
            # 中断时也要等已启动的 worker 退出，避免与下次执行重叠。
            pool.shutdown(wait=True)
        level_state.update(
            self._level_summary(
                level, batch, level_state["agents"], timings, batch_start_epoch
            )
        )

    def _run_agent(
        self,
        record: dict[str, Any],
        user_id: str,
        level: int,
        calibration_date: str,
        model: dict[str, Any],
        secrets: list[str],
        output_dir: Path,
        queued_epoch: float,
    ) -> tuple[dict[str, Any], float, float]:
        spec = {
            "calibration_id": str(record.get("calibration_id")),
            "user_id": user_id,
            "concurrency_level": level,
            "date": calibration_date,
            "user_count": (record.get("formal_baseline") or {}).get("user_count"),
            "seed_db": str(self.samples.seed_database()),
            "config_path": str(self.settings.project_root / "config" / "api.yaml"),
            "output": str(output_dir / f"level{level}_{user_id}.json"),
            "env": self.settings.as_environ(),
            "model_name": model.get("model_name"),
            "model_fingerprint": model.get("fingerprint"),
        }
        started_epoch = time.time()
        try:
            result = self.runner(spec)
        except Exception as error:
            finished_epoch = time.time()
            return (
                self._agent_entry(
                    user_id,
                    level,
                    queued_epoch,
                    started_epoch,
                    finished_epoch,
                    None,
                    error,
                    secrets,
                ),
                started_epoch,
                finished_epoch,
            )
        finished_epoch = time.time()
        return (
            self._agent_entry(
                user_id,
                level,
                queued_epoch,
                started_epoch,
                finished_epoch,
                result,
                None,
                secrets,
            ),
            started_epoch,
            finished_epoch,
        )

    def _agent_entry(
        self,
        user_id: str,
        level: int,
        queued_epoch: float,
        started_epoch: float,
        finished_epoch: float,
        result: Any,
        error: Exception | None,
        secrets: list[str],
    ) -> dict[str, Any]:
        wall_ms = round((finished_epoch - started_epoch) * 1000, 2)
        data = result if isinstance(result, dict) else {}
        worker_duration = data.get("duration_ms")
        if not isinstance(worker_duration, (int, float)):
            worker_duration = wall_ms
        raw_error = data.get("error")
        success = (
            error is None
            and isinstance(result, dict)
            and data.get("status") == STATUS_SUCCEEDED
            and not raw_error
        )
        error_type: str | None = None
        error_message: str | None = None
        if error is not None:
            error_type = type(error).__name__
            error_message = str(error)
        elif isinstance(raw_error, dict):
            error_type = str(raw_error.get("type") or "Error")
            error_message = str(raw_error.get("message") or "")
        elif not success:
            error_type = "UnknownError"
            error_message = "预热执行器未返回明确的失败原因"

        timeout = self._match(error_type, error_message, ("timeout", "timed out"))
        rate_limited = self._match(
            error_type, error_message, ("429", "rate limit", "too many requests")
        )
        return {
            "user_id": user_id,
            "concurrency_level": level,
            "queued_at": _iso(queued_epoch),
            "started_at": _iso(started_epoch),
            "finished_at": _iso(finished_epoch),
            # 精确时间戳（毫秒浮点）：完整性校验据此重算实际并发，避免 ISO 毫秒
            # 四舍五入造成误判。
            "started_epoch_ms": round(started_epoch * 1000, 3),
            "finished_epoch_ms": round(finished_epoch * 1000, 3),
            # worker 内部耗时（隔离准备 + Agent 构造 + 决策），不含进程启动。
            "duration_ms": round(float(worker_duration), 2),
            # 端到端耗时（进程启动 + 决策），两者必须区分。
            "wall_duration_ms": wall_ms,
            "overhead_ms": round(max(0.0, wall_ms - float(worker_duration)), 2),
            "queue_wait_ms": round((started_epoch - queued_epoch) * 1000, 2),
            "success": success,
            "status": STATUS_SUCCEEDED if success else STATUS_FAILED,
            "llm_call_count": data.get("llm_calls"),
            "llm_failed_calls": data.get("llm_failed_calls"),
            "prompt_tokens": data.get("prompt_tokens"),
            "completion_tokens": data.get("completion_tokens"),
            "total_tokens": data.get("total_tokens"),
            "tokens_complete": bool(data.get("tokens_complete")),
            # BaseAgent 内部重试次数没有对外暴露，无法可靠获取，保持 null。
            "retry_count": None,
            "timeout": timeout,
            "rate_limited": rate_limited,
            "error_type": error_type,
            "error_message": self.warmup.redact(error_message, secrets)
            if error_message
            else None,
            "seed_db_unchanged": (data.get("isolation") or {}).get(
                "seed_db_unchanged"
            ),
        }

    def _level_summary(
        self,
        level: int,
        batch: list[str],
        entries: list[dict[str, Any]],
        timings: list[tuple[float, float]],
        batch_start_epoch: float,
    ) -> dict[str, Any]:
        succeeded = [item for item in entries if item["success"]]
        failed = [item for item in entries if not item["success"]]
        durations = [
            item["duration_ms"]
            for item in succeeded
            if isinstance(item["duration_ms"], (int, float))
        ]
        ends = [finished for _, finished in timings]
        starts = [started for started, _ in timings]
        wall_ms = round((max(ends) - batch_start_epoch) * 1000, 2) if ends else 0.0
        dispatch_ms = round((min(starts) - batch_start_epoch) * 1000, 2) if starts else 0.0
        max_actual = self._max_overlap(timings)
        p90, p90_available = self._p90(durations)
        throughput = (
            round(len(succeeded) / (wall_ms / 1000), 4) if wall_ms > 0 else None
        )
        queue_waits = [
            item["queue_wait_ms"]
            for item in entries
            if isinstance(item["queue_wait_ms"], (int, float))
        ]

        total_llm_calls = _sum_or_none(
            [item["llm_call_count"] for item in entries]
        )
        summary = {
            "concurrency_level": level,
            "status": STATUS_SUCCEEDED if not failed else STATUS_FAILED,
            "complete": True,
            "planned_agents": len(batch),
            "executed_agents": len(entries),
            "success_agents": len(succeeded),
            "failed_agents": len(failed),
            "timeout_agents": sum(1 for item in entries if item["timeout"]),
            "rate_limited_agents": sum(1 for item in entries if item["rate_limited"]),
            "started_at": _iso(batch_start_epoch),
            "finished_at": _iso(max(ends)) if ends else None,
            "total_wall_time_ms": wall_ms,
            "dispatch_ms": dispatch_ms,
            "mean_agent_duration_ms": round(sum(durations) / len(durations), 2)
            if durations
            else None,
            "median_agent_duration_ms": self._median(durations),
            "p90_agent_duration_ms": p90,
            "p90_available": p90_available,
            "total_llm_calls": total_llm_calls,
            "total_prompt_tokens": _sum_or_none(
                [item["prompt_tokens"] for item in entries]
            ),
            "total_completion_tokens": _sum_or_none(
                [item["completion_tokens"] for item in entries]
            ),
            "total_tokens": _sum_or_none(
                [item["total_tokens"] for item in entries]
            ),
            "successful_throughput": throughput,
            "max_actual_concurrency": max_actual,
            "concurrency_match": max_actual == level,
            "waves": math.ceil(len(entries) / level) if entries else 0,
            "queued_agents": sum(
                1 for wait in queue_waits if wait >= QUEUE_THRESHOLD_MS
            ),
            "max_queue_wait_ms": round(max(queue_waits), 2) if queue_waits else None,
            "mean_queue_wait_ms": round(sum(queue_waits) / len(queue_waits), 2)
            if queue_waits
            else None,
            "total_overhead_ms": round(
                sum(
                    item["overhead_ms"]
                    for item in entries
                    if isinstance(item["overhead_ms"], (int, float))
                ),
                2,
            ),
            "agents": list(entries),
        }
        return summary

    def _overall_summary(
        self, concurrent: dict[str, Any], level_list: list[int]
    ) -> dict[str, Any]:
        levels = concurrent["concurrency_levels"]
        points = [
            {
                "concurrency_level": item["concurrency_level"],
                "successful_throughput": item["successful_throughput"],
                "total_wall_time_ms": item["total_wall_time_ms"],
                "success_agents": item["success_agents"],
                "failed_agents": item["failed_agents"],
            }
            for item in levels
        ]
        first = levels[0]["successful_throughput"] if levels else None
        last = levels[-1]["successful_throughput"] if levels else None
        gain: float | None = None
        if isinstance(first, (int, float)) and first and isinstance(last, (int, float)):
            gain = round((last - first) / first * 100, 2)
        return {
            "levels_requested": list(level_list),
            "levels_completed": [item["concurrency_level"] for item in levels],
            "throughput_by_level": points,
            "throughput_gain_pct": gain,
            "max_actual_concurrency": max(
                (item["max_actual_concurrency"] for item in levels), default=0
            ),
            "total_success_agents": sum(item["success_agents"] for item in levels),
            "total_failed_agents": sum(item["failed_agents"] for item in levels),
            "total_timeout_agents": sum(item["timeout_agents"] for item in levels),
            "total_rate_limited_agents": sum(
                item["rate_limited_agents"] for item in levels
            ),
            "all_agents_seed_unchanged": all(
                agent.get("seed_db_unchanged") is not False
                for item in levels
                for agent in item["agents"]
            ),
            "note": (
                "吞吐量仅指该首日决策路径、该模型与并发条件下的成功 Agent 决策数/秒；"
                "不含撮合、论坛、新闻、写盘等正式实验开销，也不构成完整运行时间估算。"
            ),
        }

    # -- statistics --------------------------------------------------------

    @staticmethod
    def _match(
        error_type: str | None, message: str | None, needles: tuple[str, ...]
    ) -> bool:
        text = f"{error_type or ''} {message or ''}".lower()
        return any(needle in text for needle in needles)

    @staticmethod
    def _median(values: list[float]) -> float | None:
        if not values:
            return None
        ordered = sorted(values)
        middle = len(ordered) // 2
        median = (
            ordered[middle]
            if len(ordered) % 2
            else (ordered[middle - 1] + ordered[middle]) / 2
        )
        return round(median, 2)

    @staticmethod
    def _p90(values: list[float]) -> tuple[float | None, bool]:
        """Nearest-rank p90; a single sample cannot describe a distribution."""
        if len(values) < 2:
            return None, False
        ordered = sorted(values)
        index = max(0, math.ceil(0.9 * len(ordered)) - 1)
        return round(ordered[index], 2), True

    @staticmethod
    def _max_overlap(timings: list[tuple[float, float]]) -> int:
        """真实最大同时运行数：由各 Agent 的起止时刻扫描得到。

        同一时刻先处理结束事件，避免把「紧接着启动」误算成重叠。
        """
        events: list[tuple[float, int]] = []
        for started, finished in timings:
            events.append((started, 1))
            events.append((finished, -1))
        events.sort(key=lambda event: (event[0], event[1]))
        active = 0
        peak = 0
        for _, delta in events:
            active += delta
            peak = max(peak, active)
        return peak
