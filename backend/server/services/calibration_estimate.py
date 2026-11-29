"""Estimate formal-run Agent decision time from measured calibration throughput.

This service answers one question only: *how long do the Agents' decision steps
take* for a given formal configuration, using the throughput actually measured in
task 4.  It is not a full simulation runtime estimate.

What the numbers mean
---------------------
* Decision count comes from the formal code, not from
  ``user_count × days × activate_prob``: the engine loops over **calendar** days,
  builds ``all_user`` per day, draws ``random.random() < activate_prob`` per user,
  and only produces a decision on a trading day.  Non-trading days still cost an
  activated Agent some work (perception/belief), which is reported separately and
  **not** covered by the calibration.
* Duration divides the expected decision count by the measured *successful*
  throughput of the concurrency level that equals the formal ``max_workers``.  A
  different level is never substituted: the estimate is then marked unreliable
  and only shown as a non-comparable reference.
* Only a calibration with ``integrity.valid == true``, a successful concurrent
  stage and a model fingerprint that still matches the current configuration is
  used.  Missing values stay missing: no zero-filling.

Reading and computing never start an Agent, call a model, resample, or modify the
calibration records.  Optional persistence writes a separate estimate document
under ``runs/_benchmark/calibration_estimates`` and is idempotent for identical
inputs.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from benchmark.calibration_store import CalibrationStore
from server.registry import NotFoundError, RunRegistry
from server.run_service import DEFAULTS as FORMAL_DEFAULTS
from server.services.calibration_results import CalibrationResultService
from server.services.calibration_tasks import CalibrationTaskService
from server.settings import Settings, get_settings

ESTIMATE_VERSION = "calibration-estimate-v1"
DEFAULT_PROB_OF_TECHNICAL = float(FORMAL_DEFAULTS["prob_of_technical"])
RELIABILITY_LEVELS = ("high", "medium", "low", "unreliable")

EXCLUDED_COSTS = (
    "每日撮合与订单成交",
    "论坛读写、发帖与推荐图",
    "新闻抓取与 top 用户的全量新闻广播",
    "行情/股票数据加载、数据库准备与临时库复制",
    "checkpoint、事件日志、对话记录与结果写盘",
    "非交易日已激活 Agent 的感知/belief 更新",
    "Agent 超时后的重试与被放弃线程",
)


def estimate_dir(settings: Settings) -> Path:
    return Path(settings.runs_dir) / "_benchmark" / "calibration_estimates"


def _now() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _as_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} 必须是整数，当前为 {value!r}")
    return value


def _as_probability(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} 必须是 0–1 之间的数值，当前为 {value!r}")
    number = float(value)
    if not 0.0 <= number <= 1.0:
        raise ValueError(f"{name} 必须在 0 到 1 之间，当前为 {number}")
    return number


class CalibrationEstimateService:
    """Compute (and optionally persist) a decision-time estimate."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        store: CalibrationStore | None = None,
        tasks: CalibrationTaskService | None = None,
        results: CalibrationResultService | None = None,
        registry: RunRegistry | None = None,
    ):
        self.settings = settings or get_settings()
        self.store = store or CalibrationStore(self.settings)
        self.tasks = tasks or CalibrationTaskService(self.settings, store=self.store)
        self.results = results or CalibrationResultService(
            self.settings, store=self.store, tasks=self.tasks
        )
        self.registry = registry or self.tasks.registry

    # -- public API --------------------------------------------------------

    def estimate(
        self,
        calibration_id: str,
        *,
        run_id: str | None = None,
        formal_user_count: int | None = None,
        formal_max_workers: int | None = None,
        activate_prob: float | None = None,
        start_date: date | str | None = None,
        end_date: date | str | None = None,
        prob_of_technical: float | None = None,
        persist: bool = False,
    ) -> dict[str, Any]:
        calibration = self.results.read(calibration_id)
        if calibration is None:
            raise LookupError(f"找不到校准任务 {calibration_id}")
        concurrent = self._usable_concurrent(calibration)
        formal = self._formal_config(
            run_id=run_id,
            user_count=formal_user_count,
            max_workers=formal_max_workers,
            activate_prob=activate_prob,
            start_date=start_date,
            end_date=end_date,
            prob_of_technical=prob_of_technical,
        )
        decisions = self._decision_estimate(formal)
        duration = self._duration_estimate(formal, concurrent, decisions)
        path_coverage = self._path_coverage(
            calibration, formal, decisions
        )
        payload = {
            "version": ESTIMATE_VERSION,
            "created_at": _now(),
            "updated_at": None,
            "calibration": {
                "calibration_id": calibration_id,
                "config_version": calibration.get("config_version"),
                "model": calibration.get("model"),
                "model_fingerprint": (calibration.get("model") or {}).get("fingerprint"),
                "integrity": {
                    "valid": calibration["integrity"]["valid"],
                    "errors": calibration["integrity"]["errors"],
                    "warnings": calibration["integrity"]["warnings"],
                },
                "warmup": {
                    "status": (calibration.get("warmup") or {}).get("status"),
                    "agents": len((calibration.get("warmup") or {}).get("agents") or []),
                },
                "concurrent": {
                    "status": concurrent.get("status"),
                    "attempt": concurrent.get("attempt"),
                    "levels_completed": [
                        level.get("concurrency_level")
                        for level in concurrent.get("concurrency_levels") or []
                    ],
                    "batch_user_ids": concurrent.get("batch_user_ids"),
                    "excluded_warmup_user_ids": concurrent.get(
                        "excluded_warmup_user_ids"
                    ),
                    "execution_profile": concurrent.get("execution_profile"),
                },
            },
            "formal_config": formal,
            "decision_estimate": decisions,
            "duration_estimate": duration,
            "comparison_by_level": self._comparison(concurrent, formal, decisions),
            "reliability": self._reliability(concurrent, formal, duration),
            "path_coverage": path_coverage,
            "excluded_costs": list(EXCLUDED_COSTS),
            "notes": [
                "只估算 Agent 决策阶段，不是完整仿真运行时间。",
                "决策数量按正式代码的日历日循环、交易日判断与激活概率计算；"
                "激活为逐用户逐日独立概率抽样，因此非整数结果属于期望值。",
                "耗时 = 预期决策数 / 对应并发度下的实测成功吞吐量，"
                "不使用平均单 Agent 耗时除以并发数的推算。",
            ],
        }
        payload["estimate_id"] = self._estimate_id(payload)
        if persist:
            existing = self.get(payload["estimate_id"])
            payload["created_at"] = (existing or {}).get("created_at") or payload["created_at"]
            payload["updated_at"] = _now()
            path = self._path(payload["estimate_id"])
            _atomic_write(path, payload)
            payload["persisted"] = True
            payload["persisted_path"] = str(path)
        else:
            payload["persisted"] = False
        return payload

    def list_estimates(self, calibration_id: str) -> list[dict[str, Any]]:
        folder = estimate_dir(self.settings)
        if not folder.is_dir():
            return []
        prefix = f"estimate_{calibration_id}-"
        results = []
        for path in folder.glob("*.json"):
            if not path.name.startswith(prefix):
                continue
            try:
                results.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        results.sort(key=lambda item: str(item.get("updated_at") or item.get("created_at")))
        return results

    def get(self, estimate_id: str) -> dict[str, Any] | None:
        path = self._path(estimate_id)
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    # -- calibration preconditions ----------------------------------------

    def _usable_concurrent(self, calibration: dict[str, Any]) -> dict[str, Any]:
        integrity = calibration.get("integrity") or {}
        if not integrity.get("valid"):
            codes = [item.get("code") for item in integrity.get("errors") or []]
            raise ValueError(
                "校准数据完整性校验未通过，不能用于估算：" + "、".join(map(str, codes))
            )
        concurrent = calibration.get("concurrent_calibration") or {}
        if concurrent.get("status") != "succeeded":
            raise ValueError("并发校准未成功，不能用于估算 Agent 决策耗时")
        model_status = calibration.get("model_status") or {}
        if not model_status.get("current_configured"):
            raise ValueError("当前模型配置不可用，无法确认校准模型仍然有效")
        if not model_status.get("matches"):
            raise ValueError(
                "校准任务的模型配置与当前配置不一致（"
                + "、".join(map(str, model_status.get("changed_fields") or ["fingerprint"]))
                + "）；请先重新校准，不能沿用旧吞吐量"
            )
        stored = (calibration.get("model") or {}).get("fingerprint")
        if concurrent.get("model_fingerprint") != stored:
            raise ValueError("并发校准记录的模型指纹与校准快照不一致，不能用于估算")
        if not concurrent.get("concurrency_levels"):
            raise ValueError("并发校准没有可用的梯度结果")
        return concurrent

    # -- formal configuration ---------------------------------------------

    def _formal_config(
        self,
        *,
        run_id: str | None,
        user_count: int | None,
        max_workers: int | None,
        activate_prob: float | None,
        start_date: date | str | None,
        end_date: date | str | None,
        prob_of_technical: float | None,
    ) -> dict[str, Any]:
        explicit = {
            "formal_user_count": user_count,
            "formal_max_workers": max_workers,
            "activate_prob": activate_prob,
            "start_date": start_date,
            "end_date": end_date,
        }
        if run_id and any(value is not None for value in explicit.values()):
            raise ValueError(
                "run_id 已包含正式实验参数，不能再同时指定 formal_user_count 等显式参数"
            )
        if run_id:
            try:
                run = self.registry.get(str(run_id).strip())
            except NotFoundError as error:
                raise LookupError(f"找不到正式实验 {run_id}") from error
            config = run.get("config") or {}
            count = config.get("user_count", FORMAL_DEFAULTS["user_count"])
            workers = config.get("max_workers", FORMAL_DEFAULTS["max_workers"])
            probability = config.get("activate_prob", FORMAL_DEFAULTS["activate_prob"])
            start = config.get("start_date", FORMAL_DEFAULTS["start_date"])
            end = config.get("end_date", FORMAL_DEFAULTS["end_date"])
            technical = config.get("prob_of_technical", DEFAULT_PROB_OF_TECHNICAL)
            source = {"type": "run", "run_id": str(run_id), "name": run.get("name")}
        else:
            missing = [
                name
                for name, value in (
                    ("formal_user_count", user_count),
                    ("formal_max_workers", max_workers),
                    ("activate_prob", activate_prob),
                    ("start_date", start_date),
                    ("end_date", end_date),
                )
                if value is None
            ]
            if missing:
                raise ValueError(
                    "实验尚未创建时必须显式提供正式实验参数，缺少：" + "、".join(missing)
                )
            count, workers, probability = user_count, max_workers, activate_prob
            start, end = start_date, end_date
            technical = (
                DEFAULT_PROB_OF_TECHNICAL if prob_of_technical is None else prob_of_technical
            )
            source = {"type": "explicit", "run_id": None}

        count = _as_int(count, "user_count")
        if count < 1:
            raise ValueError("user_count 必须是正整数")
        workers = _as_int(workers, "max_workers")
        if workers < 1:
            raise ValueError("max_workers 必须是正整数")
        probability = _as_probability(probability, "activate_prob")
        technical = _as_probability(technical, "prob_of_technical")
        start_day = self._date(start, "start_date")
        end_day = self._date(end, "end_date")
        if start_day > end_day:
            raise ValueError("start_date 不能晚于 end_date")
        return {
            "source": source,
            "user_count": count,
            "max_workers": workers,
            "activate_prob": probability,
            "prob_of_technical": technical,
            "start_date": start_day.isoformat(),
            "end_date": end_day.isoformat(),
            "calendar_days": (end_day - start_day).days + 1,
        }

    @staticmethod
    def _date(value: Any, name: str) -> date:
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        try:
            return date.fromisoformat(str(value))
        except (TypeError, ValueError) as error:
            raise ValueError(f"{name} 必须是 YYYY-MM-DD 日期，当前为 {value!r}") from error

    # -- decision count ----------------------------------------------------

    def _decision_estimate(self, formal: dict[str, Any]) -> dict[str, Any]:
        start = date.fromisoformat(formal["start_date"])
        end = date.fromisoformat(formal["end_date"])
        days = [start + timedelta(days=index) for index in range((end - start).days + 1)]
        trading = self._trading_days()
        users = self._users_by_day(days, formal["user_count"])

        trading_days = [day for day in days if day.isoformat() in trading]
        non_trading_days = [day for day in days if day.isoformat() not in trading]
        agent_days = sum(users[day] for day in trading_days)
        idle_agent_days = sum(users[day] for day in non_trading_days)
        probability = formal["activate_prob"]

        expected = agent_days * probability
        exact = probability in (0.0, 1.0)
        variance = agent_days * probability * (1.0 - probability)
        spread = 1.96 * math.sqrt(variance)
        per_day = (
            round(agent_days / len(trading_days) * probability, 4)
            if trading_days
            else 0.0
        )
        return {
            "calendar_days": len(days),
            "trading_days": len(trading_days),
            "non_trading_days": len(non_trading_days),
            "user_count": formal["user_count"],
            "activate_prob": probability,
            "trading_agent_days": agent_days,
            "non_trading_agent_days": idle_agent_days,
            "daily_expected_decisions": per_day,
            "expected_total_decisions": round(expected, 2),
            "expected_range_95": None
            if exact
            else [round(max(0.0, expected - spread), 2), round(expected + spread, 2)],
            "exact": exact,
            "activated_non_trading_runs": round(idle_agent_days * probability, 2),
            "counting_basis": {
                "loop": "engine 按日历日循环（start_date..end_date 每天）",
                "users": "每日 all_user = Profiles.created_at <= 当日 的用户数，上限为 user_count",
                "activation": "每个用户每日独立 random.random() < activate_prob",
                "decision": "仅交易日且已激活的 Agent 进入决策；非交易日不产出决策",
                "skipped_branches": (
                    "激活但候选股票为空时不会调用最终决策 LLM（取决于当日数据），"
                    "因此 expected_total_decisions 是进入决策入口的期望次数，"
                    "实际最终 LLM 决策次数可能更少。"
                ),
            },
        }

    def _trading_days(self) -> set[str]:
        path = Path(self.settings.data_dir) / "trading_days.csv"
        if not path.is_file():
            raise ValueError("交易日历 data/trading_days.csv 不可用")
        try:
            with path.open("r", encoding="utf-8", newline="") as handle:
                reader = csv.DictReader(handle)
                columns = set(reader.fieldnames or [])
                if not {"cal_date", "is_open"} <= columns:
                    raise ValueError(
                        "交易日历缺少 cal_date/is_open 列，无法判断交易日"
                    )
                days = {
                    str(row.get("cal_date", "")).strip()[:10]
                    for row in reader
                    if str(row.get("is_open", "")).strip().lower() in ("1", "open")
                }
        except (OSError, csv.Error) as error:
            raise ValueError(f"读取交易日历失败：{error}") from error
        days.discard("")
        if not days:
            raise ValueError("交易日历为空，无法估算交易日数量")
        return days

    def _users_by_day(self, days: list[date], user_count: int) -> dict[str, int]:
        try:
            database = self.tasks.samples.seed_database()
        except ValueError as error:
            raise ValueError(f"种子数据库不可用：{error}") from error
        if not database.is_file():
            raise ValueError("种子数据库 data/sys_1000.db 不可用，无法确定正式实验的 Agent 数量")
        users: dict[str, int] = {}
        for day in days:
            timestamp = f"{day.isoformat()} 00:00:00"
            available = int(
                self.tasks.samples.store.scalar(
                    database,
                    "SELECT count(DISTINCT user_id) FROM Profiles WHERE created_at <= ?",
                    (timestamp,),
                )
                or 0
            )
            users[day] = min(user_count, available)
        if not any(users.values()):
            raise ValueError("正式实验日期范围内没有任何可用 Agent，无法估算")
        return users

    # -- throughput / duration --------------------------------------------

    @staticmethod
    def _level_seconds(level: dict[str, Any], expected: float) -> float | None:
        throughput = level.get("successful_throughput")
        if not isinstance(throughput, (int, float)) or throughput <= 0:
            return None
        return round(expected / throughput, 2)

    def _duration_estimate(
        self,
        formal: dict[str, Any],
        concurrent: dict[str, Any],
        decisions: dict[str, Any],
    ) -> dict[str, Any]:
        expected = float(decisions["expected_total_decisions"])
        levels = concurrent.get("concurrency_levels") or []
        matched = next(
            (
                level
                for level in levels
                if level.get("concurrency_level") == formal["max_workers"]
            ),
            None,
        )
        measured = [level.get("concurrency_level") for level in levels]
        if matched is None:
            return {
                "estimated_seconds": None,
                "estimated_hours": None,
                "throughput_used": None,
                "concurrency_level_used": None,
                "concurrency_matched": False,
                "measured_levels": measured,
                "requested_concurrency": formal["max_workers"],
                "note": (
                    f"正式实验 max_workers={formal['max_workers']}，但只有并发 {measured} 的实测数据；"
                    "不选择最接近的梯度代替，因此无法给出可靠耗时。"
                ),
            }
        seconds = self._level_seconds(matched, expected)
        if seconds is None:
            return {
                "estimated_seconds": None,
                "estimated_hours": None,
                "throughput_used": None,
                "concurrency_level_used": matched.get("concurrency_level"),
                "concurrency_matched": True,
                "measured_levels": measured,
                "requested_concurrency": formal["max_workers"],
                "note": "对应并发梯度的成功吞吐量缺失或非正数，不能补零估算。",
            }
        return {
            "estimated_seconds": seconds,
            "estimated_hours": round(seconds / 3600, 3),
            "throughput_used": matched.get("successful_throughput"),
            "concurrency_level_used": matched.get("concurrency_level"),
            "concurrency_matched": True,
            "measured_levels": measured,
            "requested_concurrency": formal["max_workers"],
            "wall_time_source_ms": matched.get("total_wall_time_ms"),
            "success_agents_in_level": matched.get("success_agents"),
            "note": (
                "按时长 = 预期决策数 / 该并发度实测成功吞吐量；"
                "实测墙钟包含 worker 进程启动与调度开销。"
            ),
        }

    def _comparison(
        self,
        concurrent: dict[str, Any],
        formal: dict[str, Any],
        decisions: dict[str, Any],
    ) -> list[dict[str, Any]]:
        expected = float(decisions["expected_total_decisions"])
        comparison = []
        for level in concurrent.get("concurrency_levels") or []:
            seconds = self._level_seconds(level, expected)
            comparable = level.get("concurrency_level") == formal["max_workers"]
            comparison.append(
                {
                    "concurrency_level": level.get("concurrency_level"),
                    "successful_throughput": level.get("successful_throughput"),
                    "total_wall_time_ms": level.get("total_wall_time_ms"),
                    "success_agents": level.get("success_agents"),
                    "estimated_seconds": seconds,
                    "estimated_hours": round(seconds / 3600, 3)
                    if seconds is not None
                    else None,
                    "comparable_with_formal": comparable,
                    "note": None
                    if comparable
                    else (
                        f"与正式实验 max_workers={formal['max_workers']} 不一致，"
                        "仅作参考，不能直接套用"
                    ),
                }
            )
        return comparison

    def _reliability(
        self,
        concurrent: dict[str, Any],
        formal: dict[str, Any],
        duration: dict[str, Any],
    ) -> dict[str, Any]:
        levels = concurrent.get("concurrency_levels") or []
        matched = next(
            (
                level
                for level in levels
                if level.get("concurrency_level") == formal["max_workers"]
            ),
            None,
        )
        reasons = [
            "校准每个梯度只有少量 Agent 的成功样本，吞吐量存在抽样误差",
            "校准使用首日路径（强制激活、非 top、无新闻、无论坛、无撮合）",
            "正式实验非首日会附加论坛/belief 等步骤，单次决策通常更慢",
            "实测墙钟包含 worker 进程启动与调度开销",
        ]
        if matched is None:
            return {
                "level": "unreliable",
                "comparable": False,
                "reasons": reasons
                + [
                    f"正式实验并发度 {formal['max_workers']} 没有对应的实测梯度；"
                    "不采用邻近梯度外推"
                ],
                "measured_levels": [
                    level.get("concurrency_level") for level in levels
                ],
            }
        if duration.get("estimated_seconds") is None:
            return {
                "level": "unreliable",
                "comparable": False,
                "reasons": reasons + ["对应梯度的成功吞吐量缺失"],
                "measured_levels": [
                    level.get("concurrency_level") for level in levels
                ],
            }
        sample = int(matched.get("success_agents") or 0)
        level = "medium" if sample >= 4 else "low"
        return {
            "level": level,
            "comparable": True,
            "reasons": reasons
            + [f"对应梯度成功样本 {sample} 个 Agent"]
            + ([] if sample >= 4 else ["样本少于 4 个 Agent，波动更大"]),
            "measured_levels": [item.get("concurrency_level") for item in levels],
            "calibration_sample_agents": sample,
        }

    def _path_coverage(
        self,
        calibration: dict[str, Any],
        formal: dict[str, Any],
        decisions: dict[str, Any],
    ) -> dict[str, Any]:
        concurrent = calibration.get("concurrent_calibration") or {}
        profile = concurrent.get("execution_profile") or {}
        population = self.tasks.samples.population(formal["user_count"])
        agents = population["agents"]
        technical = sum(1 for agent in agents if agent.get("strategy") == "技术面")
        share = round(technical / len(agents), 4) if agents else None
        technical_days = (
            decisions["trading_agent_days"] * share if share is not None else None
        )
        upper = (
            round(technical_days * formal["prob_of_technical"], 2)
            if technical_days is not None
            else None
        )
        return {
            "calibration_profile": {
                "is_first_day": profile.get("is_first_day"),
                "force_activate": profile.get("force_activate"),
                "is_top_user": profile.get("is_top_user"),
                "is_random_trader": profile.get("is_random_trader"),
                "news_enabled": profile.get("news_enabled"),
                "forum_enabled": profile.get("forum_enabled"),
            },
            "formal_differences": [
                "正式实验按 activate_prob 随机激活；校准强制激活",
                "正式实验首日之后会读取论坛历史并更新 belief；校准只有首日、无论坛",
                "正式实验 top 用户（关系图度数 top 10%）多一次全量新闻广播；校准为非 top",
                "正式实验技术面非 top 用户按 prob_of_technical 走随机交易分支；校准为确定性路径",
                "正式实验每日执行撮合、帖子落库、checkpoint 与写盘；校准全部跳过",
            ],
            "technical_strategy_share": share,
            "expected_random_trader_runs_upper_bound": upper,
            "top_user_note": (
                "top 用户由运行时关系图度数决定（top_n=10%），只读估算无法精确枚举；"
                "使用随机交易分支的期望次数按全体技术面用户给出上界。"
            ),
            "probability_of_technical": formal["prob_of_technical"],
        }

    # -- persistence helpers ----------------------------------------------

    def _estimate_id(self, payload: dict[str, Any]) -> str:
        identity = {
            "calibration_id": payload["calibration"]["calibration_id"],
            "formal": payload["formal_config"],
            "throughput": [
                [item["concurrency_level"], item["successful_throughput"]]
                for item in payload["comparison_by_level"]
            ],
            "expected": payload["decision_estimate"]["expected_total_decisions"],
            "fingerprint": payload["calibration"]["model_fingerprint"],
        }
        digest = hashlib.sha256(
            json.dumps(identity, sort_keys=True, default=str).encode()
        ).hexdigest()
        return f"{payload['calibration']['calibration_id']}-{digest[:10]}"

    def _path(self, estimate_id: str) -> Path:
        if not all(char.isalnum() or char in "-_." for char in str(estimate_id)):
            raise ValueError(f"非法 estimate_id: {estimate_id}")
        return estimate_dir(self.settings) / f"estimate_{estimate_id}.json"
