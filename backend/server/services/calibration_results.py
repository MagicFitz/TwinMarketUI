"""Unified, read-only view of stored calibration results with integrity checks.

Reading a calibration must never resample Agents, start a worker or call a
model.  This service therefore only:

* loads the calibration document written by tasks 1–4;
* loads each Agent's independently persisted result file;
* recomputes counts, throughput and the real concurrency from the stored
  details, and reports any inconsistency instead of silently filling gaps.

Token fields stay ``null`` when the model reported nothing; a missing value is
never rewritten as ``0``.  ``integrity.valid`` is only true when every executed
or claimed result is present, parseable and internally consistent.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from benchmark.calibration_store import (
    STATUS_FAILED,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    CalibrationStore,
)
from server.services.calibration_concurrent import (
    QUEUE_THRESHOLD_MS,
    agent_result_dir,
)
from server.services.calibration_tasks import CalibrationTaskService
from server.settings import Settings, get_settings

# 吞吐量按 4 位小数落盘，允许极小舍入误差；超出即视为不一致。
THROUGHPUT_TOLERANCE = 0.0005
TOKEN_TOLERANCE = 0
DURATION_TOLERANCE_MS = 0.05


def _now() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


def _sum_known(values: list[Any]) -> int | None:
    known = [int(value) for value in values if isinstance(value, int)]
    return sum(known) if known else None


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


class CalibrationResultService:
    """Read stored calibration results and validate their completeness."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        store: CalibrationStore | None = None,
        tasks: CalibrationTaskService | None = None,
    ):
        self.settings = settings or get_settings()
        self.store = store or CalibrationStore(self.settings)
        self.tasks = tasks or CalibrationTaskService(self.settings, store=self.store)

    # -- public reads ------------------------------------------------------

    def read(self, calibration_id: str) -> dict[str, Any] | None:
        """Full read model: snapshots, warmup, concurrency levels, integrity."""
        public = self.tasks.get(calibration_id)
        raw = self.store.get(calibration_id)
        if public is None or raw is None:
            return None
        integrity = self._integrity(raw, public, calibration_id)
        return {
            **public,
            "attempts": self._attempts(raw),
            "artifacts": {
                "agent_result_dir": str(
                    agent_result_dir(self.settings, calibration_id)
                ),
                "agent_result_files": integrity["counts"]["agent_result_files"],
            },
            "integrity": integrity,
            "read_only": True,
            "note": (
                "只读视图：直接读取已落盘的校准记录与 Agent 结果文件，"
                "不会重新抽样、启动 Agent 或调用模型。"
            ),
        }

    def check(self, calibration_id: str) -> dict[str, Any] | None:
        """Integrity report only (same checks as ``read``)."""
        public = self.tasks.get(calibration_id)
        raw = self.store.get(calibration_id)
        if public is None or raw is None:
            return None
        return self._integrity(raw, public, calibration_id)

    # -- attempts ----------------------------------------------------------

    @staticmethod
    def _attempts(raw: dict[str, Any]) -> dict[str, Any]:
        def summarise(section: dict[str, Any]) -> dict[str, Any]:
            # 并发段的成功/失败合计在 summary 中，预热段则在段本身。
            summary = section.get("summary") or {}
            return {
                "attempt": section.get("attempt"),
                "status": section.get("status"),
                "success_count": section["success_count"]
                if "success_count" in section
                else summary.get("total_success_agents"),
                "failure_count": section["failure_count"]
                if "failure_count" in section
                else summary.get("total_failed_agents"),
                "started_at": section.get("started_at") or section.get("created_at"),
                "finished_at": section.get("finished_at"),
            }

        warmup = raw.get("warmup") or {}
        concurrent = raw.get("concurrent_calibration") or {}
        return {
            "warmup_current": summarise(warmup) if warmup else None,
            "warmup_history": [
                summarise(item)
                for item in raw.get("warmup_history") or []
                if isinstance(item, dict)
            ],
            "concurrent_current": summarise(concurrent) if concurrent else None,
            "concurrent_history": [
                summarise(item)
                for item in raw.get("concurrent_calibration_history") or []
                if isinstance(item, dict)
            ],
        }

    # -- integrity ---------------------------------------------------------

    def _integrity(
        self,
        raw: dict[str, Any],
        public: dict[str, Any],
        calibration_id: str,
    ) -> dict[str, Any]:
        errors: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []

        def add(target: list[dict[str, Any]], code: str, scope: str, message: str, **extra: Any) -> None:
            target.append({"code": code, "scope": scope, "message": message, **extra})

        stored_fingerprint = (raw.get("model") or {}).get("fingerprint")
        warmup = raw.get("warmup")
        concurrent = raw.get("concurrent_calibration")

        if warmup is None:
            add(warnings, "warmup_missing", "warmup", "尚无串行预热结果")
        else:
            self._check_warmup(warmup, stored_fingerprint, add, errors, warnings)

        levels_agents = 0
        if concurrent is None:
            add(warnings, "concurrent_missing", "concurrent", "尚无并发校准结果")
            levels = []
        else:
            levels = self._check_concurrent(
                concurrent,
                raw,
                calibration_id,
                stored_fingerprint,
                add,
                errors,
                warnings,
            )
            levels_agents = sum(len(item.get("agents") or []) for item in levels)

        model_status = public.get("model_status") or {}
        if model_status.get("current_configured") and not model_status.get("matches"):
            add(
                warnings,
                "model_config_drift",
                "model",
                "当前模型配置与历史快照不一致（历史记录保持不变，重新校准需新任务）",
                changed_fields=model_status.get("changed_fields") or [],
            )
        elif not model_status.get("current_configured"):
            add(
                warnings,
                "model_current_unavailable",
                "model",
                "当前模型配置不可用，无法与历史快照比对",
            )

        return {
            "valid": not errors,
            "checked_at": _now(),
            "errors": errors,
            "warnings": warnings,
            "sections": {
                "warmup": (warmup or {}).get("status"),
                "concurrent": (concurrent or {}).get("status"),
            },
            "counts": {
                "warmup_agents": len((warmup or {}).get("agents") or []),
                "concurrent_levels": len(levels),
                "concurrent_agents": levels_agents,
                "agent_result_files": self._count_agent_files(calibration_id),
            },
            "model_fingerprint": stored_fingerprint,
        }

    def _check_warmup(self, warmup, stored_fingerprint, add, errors, warnings) -> None:
        agents = warmup.get("agents") or []
        ids = [str(agent.get("user_id")) for agent in agents]
        if len(set(ids)) != len(ids):
            add(errors, "warmup_agent_duplicate", "warmup", "预热 Agent 结果存在重复")
        if warmup.get("model", {}).get("fingerprint") not in (None, stored_fingerprint):
            add(
                errors,
                "warmup_model_fingerprint_mismatch",
                "warmup",
                "预热记录的模型指纹与校准任务快照不一致",
            )
        status = warmup.get("status")
        if status == STATUS_RUNNING:
            add(
                errors,
                "warmup_running",
                "warmup",
                f"预热停留在 running 状态（已完成 {len(agents)}/{warmup.get('planned_count')} 个 Agent）",
            )
        elif status not in (STATUS_SUCCEEDED, STATUS_FAILED):
            add(errors, "warmup_status_invalid", "warmup", f"未知的预热状态：{status!r}")

        planned = warmup.get("planned_count")
        if planned != len(agents):
            add(
                errors,
                "warmup_planned_mismatch",
                "warmup",
                f"计划 {planned} 个 Agent，实际记录 {len(agents)} 个",
            )
        if warmup.get("executed_count") != len(agents):
            add(
                errors,
                "warmup_executed_mismatch",
                "warmup",
                f"executed_count={warmup.get('executed_count')}，实际记录 {len(agents)} 个",
            )
        success = sum(1 for agent in agents if agent.get("status") == STATUS_SUCCEEDED)
        failed = len(agents) - success
        if warmup.get("success_count") != success:
            add(
                errors,
                "warmup_success_mismatch",
                "warmup",
                f"success_count={warmup.get('success_count')}，明细为 {success}",
            )
        if warmup.get("failure_count") != failed:
            add(
                errors,
                "warmup_failure_mismatch",
                "warmup",
                f"failure_count={warmup.get('failure_count')}，明细为 {failed}",
            )
        for agent in agents:
            if agent.get("status") == STATUS_SUCCEEDED and agent.get("error"):
                add(
                    errors,
                    "warmup_agent_inconsistent",
                    "agent",
                    "预热 Agent 标记成功但带有错误信息",
                    user_id=agent.get("user_id"),
                )
        summary = warmup.get("duration_summary") or {}
        if summary.get("count") not in (None, success):
            add(
                errors,
                "warmup_duration_mismatch",
                "warmup",
                f"耗时分布样本数 {summary.get('count')} 与成功数 {success} 不一致",
            )
        if status == STATUS_SUCCEEDED and (failed or len(agents) != planned):
            add(
                errors,
                "warmup_incomplete",
                "warmup",
                "预热标记成功但存在失败或缺失的 Agent",
            )
        source = warmup.get("source_database") or {}
        if source.get("unchanged") is False:
            add(
                errors,
                "warmup_source_db_changed",
                "warmup",
                "预热记录的源数据库前后哈希不一致",
            )

    def _check_concurrent(
        self,
        concurrent,
        raw,
        calibration_id,
        stored_fingerprint,
        add,
        errors,
        warnings,
    ):
        levels = list(concurrent.get("concurrency_levels") or [])
        batch = [str(item) for item in concurrent.get("batch_user_ids") or []]
        sample_ids = [str(item) for item in concurrent.get("sample_user_ids") or []]
        warmup_ids = [
            str(item) for item in concurrent.get("excluded_warmup_user_ids") or []
        ]
        if concurrent.get("model_fingerprint") not in (None, stored_fingerprint):
            add(
                errors,
                "concurrent_model_fingerprint_mismatch",
                "concurrent",
                "并发校准记录的模型指纹与校准任务快照不一致",
            )
        if len(batch) != concurrent.get("agent_count"):
            add(
                errors,
                "batch_size_mismatch",
                "concurrent",
                f"agent_count={concurrent.get('agent_count')}，批次实际 {len(batch)} 个",
            )
        if len(set(batch)) != len(batch):
            add(errors, "batch_duplicate", "concurrent", "并发批次存在重复 Agent")
        outside = sorted(set(batch) - set(sample_ids))
        if outside:
            add(
                errors,
                "batch_outside_sample",
                "concurrent",
                f"并发批次包含样本外 Agent：{outside[:5]}",
            )
        reused = sorted(set(batch) & set(warmup_ids))
        if reused:
            add(
                errors,
                "warmup_agent_reused",
                "concurrent",
                f"并发批次重复使用了预热 Agent：{reused[:5]}",
            )
        planned_levels = list(concurrent.get("levels_planned") or [])
        completed_levels = [item.get("concurrency_level") for item in levels]
        if completed_levels != planned_levels[: len(completed_levels)]:
            add(
                errors,
                "levels_sequence_mismatch",
                "concurrent",
                f"梯度顺序 {completed_levels} 与计划 {planned_levels} 不一致",
            )

        status = concurrent.get("status")
        if status == STATUS_RUNNING:
            add(
                errors,
                "concurrent_running",
                "concurrent",
                "并发校准停留在 running 状态（可能被中断），不得视为有效结果",
            )
        elif status not in (STATUS_SUCCEEDED, STATUS_FAILED):
            add(
                errors,
                "concurrent_status_invalid",
                "concurrent",
                f"未知的并发校准状态：{status!r}",
            )
        if concurrent.get("source_db_unchanged") is False:
            add(
                errors,
                "source_db_changed",
                "concurrent",
                "源数据库在并发校准期间发生变化",
            )
        if status == STATUS_SUCCEEDED:
            if concurrent.get("error"):
                add(errors, "concurrent_error_on_success", "concurrent", "标记成功但仍有错误信息")
            if len(levels) != len(planned_levels) or concurrent.get("stopped_early"):
                add(
                    errors,
                    "concurrent_incomplete",
                    "concurrent",
                    "标记成功但梯度未全部完成",
                )
            if concurrent.get("source_db_unchanged") is not True:
                add(
                    errors,
                    "source_db_unverified",
                    "concurrent",
                    "标记成功但源数据库未通过哈希校验",
                )

        result_dir = agent_result_dir(self.settings, calibration_id)
        referenced: set[str] = set()
        for level in levels:
            self._check_level(
                level,
                batch,
                result_dir,
                referenced,
                add,
                errors,
                warnings,
            )
        self._check_result_files(result_dir, referenced, add, warnings)
        self._check_overall_summary(concurrent, levels, add, errors)
        return levels

    def _check_level(
        self,
        level,
        batch,
        result_dir: Path,
        referenced: set[str],
        add,
        errors,
        warnings,
    ) -> None:
        number = level.get("concurrency_level")
        agents = list(level.get("agents") or [])
        ids = [str(agent.get("user_id")) for agent in agents]
        scope = "level"
        if len(set(ids)) != len(ids):
            add(
                errors,
                "level_agent_duplicate",
                scope,
                f"并发度 {number} 的 Agent 结果存在重复",
                concurrency_level=number,
            )
        outside = sorted(set(ids) - set(batch))
        if outside:
            add(
                errors,
                "level_agent_outside_batch",
                scope,
                f"并发度 {number} 含批次外 Agent：{outside[:5]}",
                concurrency_level=number,
            )
        if level.get("complete") is False or level.get("status") == STATUS_RUNNING:
            add(
                errors,
                "level_incomplete",
                scope,
                f"并发度 {number} 未完成（已完成 {len(agents)}/{level.get('planned_agents')}）",
                concurrency_level=number,
            )
        if level.get("planned_agents") != len(batch):
            add(
                errors,
                "level_planned_mismatch",
                scope,
                f"并发度 {number} 计划 {level.get('planned_agents')} 个，批次为 {len(batch)} 个",
                concurrency_level=number,
            )
        if level.get("executed_agents") != len(agents):
            add(
                errors,
                "level_executed_mismatch",
                scope,
                f"并发度 {number} executed_agents={level.get('executed_agents')}，明细 {len(agents)} 个",
                concurrency_level=number,
            )
        success = sum(1 for agent in agents if agent.get("success") is True)
        failed = len(agents) - success
        timeout = sum(1 for agent in agents if agent.get("timeout") is True)
        rate_limited = sum(1 for agent in agents if agent.get("rate_limited") is True)
        for key, value, label in (
            ("success_agents", success, "成功"),
            ("failed_agents", failed, "失败"),
            ("timeout_agents", timeout, "超时"),
            ("rate_limited_agents", rate_limited, "限流"),
        ):
            if level.get(key) != value:
                add(
                    errors,
                    f"level_{key}_mismatch",
                    scope,
                    f"并发度 {number} {label}数={level.get(key)}，明细为 {value}",
                    concurrency_level=number,
                )
        if level.get("complete") and set(ids) != set(batch):
            add(
                errors,
                "level_agents_incomplete",
                scope,
                f"并发度 {number} 已完成但 Agent 集合与批次不一致",
                concurrency_level=number,
            )

        wall = level.get("total_wall_time_ms")
        stored_throughput = level.get("successful_throughput")
        if isinstance(wall, (int, float)) and wall > 0:
            expected = round(success / (wall / 1000), 4)
            if not isinstance(stored_throughput, (int, float)):
                add(
                    errors,
                    "throughput_missing",
                    scope,
                    f"并发度 {number} 缺少成功吞吐量",
                    concurrency_level=number,
                )
            elif abs(stored_throughput - expected) > THROUGHPUT_TOLERANCE:
                add(
                    errors,
                    "throughput_mismatch",
                    scope,
                    f"并发度 {number} 吞吐量 {stored_throughput} 与 {success}/{wall}ms 推算值 {expected} 不一致",
                    concurrency_level=number,
                )
        if level.get("complete") and isinstance(wall, (int, float)) and wall <= 0:
            add(
                errors,
                "wall_time_invalid",
                scope,
                f"并发度 {number} 的墙钟时间无效：{wall}",
                concurrency_level=number,
            )

        for total_key, agent_key in (
            ("total_prompt_tokens", "prompt_tokens"),
            ("total_completion_tokens", "completion_tokens"),
            ("total_tokens", "total_tokens"),
        ):
            expected = _sum_known([agent.get(agent_key) for agent in agents])
            stored = level.get(total_key)
            if expected is None:
                if stored is not None:
                    add(
                        errors,
                        f"{total_key}_fabricated",
                        scope,
                        f"并发度 {number} 的 {total_key}={stored}，但明细全部缺失（应为 null）",
                        concurrency_level=number,
                    )
            elif stored is None or abs(int(stored) - expected) > TOKEN_TOLERANCE:
                add(
                    errors,
                    f"{total_key}_mismatch",
                    scope,
                    f"并发度 {number} 的 {total_key}={stored}，明细合计为 {expected}",
                    concurrency_level=number,
                )
        expected_calls = _sum_known([agent.get("llm_call_count") for agent in agents])
        if level.get("total_llm_calls") != expected_calls:
            add(
                errors,
                "total_llm_calls_mismatch",
                scope,
                f"并发度 {number} 的 LLM 调用合计 {level.get('total_llm_calls')}，明细为 {expected_calls}",
                concurrency_level=number,
            )

        durations = [
            agent["duration_ms"]
            for agent in agents
            if agent.get("success") is True
            and isinstance(agent.get("duration_ms"), (int, float))
        ]
        if durations:
            mean = round(sum(durations) / len(durations), 2)
            if level.get("mean_agent_duration_ms") is not None and abs(
                level["mean_agent_duration_ms"] - mean
            ) > DURATION_TOLERANCE_MS:
                add(
                    errors,
                    "mean_duration_mismatch",
                    scope,
                    f"并发度 {number} 平均耗时与明细不一致",
                    concurrency_level=number,
                )
            median = _median(durations)
            if level.get("median_agent_duration_ms") is not None and median is not None:
                if abs(level["median_agent_duration_ms"] - median) > DURATION_TOLERANCE_MS:
                    add(
                        errors,
                        "median_duration_mismatch",
                        scope,
                        f"并发度 {number} 中位耗时与明细不一致",
                        concurrency_level=number,
                    )

        observed, exact = self._overlap_from_agents(agents, add, errors, number)
        stored_max = level.get("max_actual_concurrency")
        if observed is not None and stored_max is not None:
            # 精确时间戳可严格比对；旧记录只有 ISO 毫秒时允许 1 的舍入误差。
            if abs(int(stored_max) - observed) > (0 if exact else 1):
                add(
                    errors,
                    "actual_concurrency_mismatch",
                    scope,
                    f"并发度 {number} 记录的最大实际并发 {stored_max}，按时间戳推算为 {observed}",
                    concurrency_level=number,
                )
        queued = sum(
            1
            for agent in agents
            if isinstance(agent.get("queue_wait_ms"), (int, float))
            and agent["queue_wait_ms"] >= QUEUE_THRESHOLD_MS
        )
        if level.get("queued_agents") != queued:
            add(
                errors,
                "queued_agents_mismatch",
                scope,
                f"并发度 {number} 排队 Agent 数={level.get('queued_agents')}，明细为 {queued}",
                concurrency_level=number,
            )

        for agent in agents:
            user_id = str(agent.get("user_id"))
            if agent.get("success") is True and agent.get("error_type"):
                add(
                    errors,
                    "agent_inconsistent",
                    "agent",
                    "Agent 标记成功但带有错误信息",
                    user_id=user_id,
                    concurrency_level=number,
                )
            if agent.get("seed_db_unchanged") is False:
                add(
                    errors,
                    "agent_source_db_changed",
                    "agent",
                    "Agent 执行期间源数据库发生变化",
                    user_id=user_id,
                    concurrency_level=number,
                )
            if agent.get("status") not in (STATUS_SUCCEEDED, STATUS_FAILED):
                add(
                    errors,
                    "agent_status_invalid",
                    "agent",
                    f"Agent 状态异常：{agent.get('status')!r}",
                    user_id=user_id,
                    concurrency_level=number,
                )
            filename = f"level{number}_{user_id}.json"
            referenced.add(filename)
            canonical = result_dir / filename
            legacy = result_dir.parent / filename
            if canonical.is_file():
                path = canonical
            elif legacy.is_file():
                # 任务 4 早期的记录把单 Agent 文件写在 concurrent/<id>/ 下；
                # 文件确实存在，只是位置不同，因此不判为缺失。
                path = legacy
                add(
                    warnings,
                    "agent_result_legacy_location",
                    "agent",
                    f"Agent 结果文件位于旧路径（concurrent/<id>/）：{filename}",
                    user_id=user_id,
                    concurrency_level=number,
                )
            else:
                add(
                    errors,
                    "agent_result_missing",
                    "agent",
                    f"缺少 Agent 结果文件：{filename}",
                    user_id=user_id,
                    concurrency_level=number,
                )
                continue
            try:
                stored = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                add(
                    errors,
                    "agent_result_unreadable",
                    "agent",
                    f"Agent 结果文件无法解析：{filename}（{error}）",
                    user_id=user_id,
                    concurrency_level=number,
                )
                continue
            if not isinstance(stored, dict):
                add(
                    errors,
                    "agent_result_unreadable",
                    "agent",
                    f"Agent 结果文件格式不正确：{filename}",
                    user_id=user_id,
                    concurrency_level=number,
                )
                continue
            stored_success = (
                stored.get("success")
                if "success" in stored
                else stored.get("status") == STATUS_SUCCEEDED
            )
            if str(stored.get("user_id")) != user_id or bool(stored_success) != bool(
                agent.get("success")
            ):
                add(
                    errors,
                    "agent_result_mismatch",
                    "agent",
                    f"Agent 结果文件与记录不一致：{filename}",
                    user_id=user_id,
                    concurrency_level=number,
                )
            elif "concurrency_level" in stored and stored["concurrency_level"] != number:
                add(
                    errors,
                    "agent_result_mismatch",
                    "agent",
                    f"Agent 结果文件的并发度与记录不一致：{filename}",
                    user_id=user_id,
                    concurrency_level=number,
                )

    def _check_result_files(self, result_dir: Path, referenced: set[str], add, warnings) -> None:
        if not result_dir.is_dir():
            return
        for path in sorted(result_dir.glob("*.json")):
            if path.name not in referenced:
                add(
                    warnings,
                    "agent_result_orphan",
                    "agent",
                    f"存在未被记录引用的 Agent 结果文件：{path.name}",
                )

    def _check_overall_summary(self, concurrent, levels, add, errors) -> None:
        summary = concurrent.get("summary") or {}
        completed = [item.get("concurrency_level") for item in levels]
        if summary.get("levels_completed") != completed:
            add(
                errors,
                "summary_levels_mismatch",
                "summary",
                f"summary.levels_completed={summary.get('levels_completed')}，实际梯度 {completed}",
            )
        total_success = sum(int(item.get("success_agents") or 0) for item in levels)
        total_failed = sum(int(item.get("failed_agents") or 0) for item in levels)
        if summary.get("total_success_agents") != total_success:
            add(
                errors,
                "summary_success_mismatch",
                "summary",
                f"summary 成功合计 {summary.get('total_success_agents')}，梯度合计 {total_success}",
            )
        if summary.get("total_failed_agents") != total_failed:
            add(
                errors,
                "summary_failure_mismatch",
                "summary",
                f"summary 失败合计 {summary.get('total_failed_agents')}，梯度合计 {total_failed}",
            )
        points = {
            item.get("concurrency_level"): item
            for item in summary.get("throughput_by_level") or []
        }
        for level in levels:
            number = level.get("concurrency_level")
            point = points.get(number)
            if point is None:
                add(
                    errors,
                    "summary_level_missing",
                    "summary",
                    f"summary 缺少并发度 {number} 的吞吐量记录",
                )
                continue
            if point.get("successful_throughput") != level.get("successful_throughput"):
                add(
                    errors,
                    "summary_throughput_mismatch",
                    "summary",
                    f"并发度 {number} 的 summary 吞吐量与梯度记录不一致",
                )
        observed_max = max(
            (int(item.get("max_actual_concurrency") or 0) for item in levels), default=0
        )
        if summary.get("max_actual_concurrency") != observed_max:
            add(
                errors,
                "summary_concurrency_mismatch",
                "summary",
                f"summary 最大实际并发 {summary.get('max_actual_concurrency')}，梯度最大为 {observed_max}",
            )

    @staticmethod
    def _overlap_from_agents(agents, add, errors, number) -> tuple[int | None, bool]:
        """Recompute the real concurrency from the persisted Agent timestamps.

        Returns ``(peak, exact)``.  ``exact`` is true when precise epoch
        timestamps were available; otherwise only ISO millisecond strings were
        used and a 1-off rounding difference must be tolerated.
        """
        events: list[tuple[float, int]] = []
        exact = True
        for agent in agents:
            started = agent.get("started_epoch_ms")
            finished = agent.get("finished_epoch_ms")
            if isinstance(started, (int, float)) and isinstance(finished, (int, float)):
                events.append((float(started), 1))
                events.append((float(finished), -1))
                continue
            exact = False
            try:
                started_at = datetime.fromisoformat(str(agent["started_at"])).timestamp()
                finished_at = datetime.fromisoformat(str(agent["finished_at"])).timestamp()
            except (KeyError, TypeError, ValueError):
                add(
                    errors,
                    "agent_timestamp_invalid",
                    "agent",
                    f"并发度 {number} 的 Agent 起止时间无法解析",
                    user_id=agent.get("user_id"),
                    concurrency_level=number,
                )
                return None, exact
            events.append((started_at, 1))
            events.append((finished_at, -1))
        if not events:
            return None, exact
        events.sort(key=lambda event: (event[0], event[1]))
        active = 0
        peak = 0
        for _, delta in events:
            active += delta
            peak = max(peak, active)
        return peak, exact

    def _count_agent_files(self, calibration_id: str) -> int:
        folder = agent_result_dir(self.settings, calibration_id)
        names: set[str] = set()
        for root in (folder, folder.parent):
            if root.is_dir():
                names.update(path.name for path in root.glob("level*_*.json"))
        return len(names)
