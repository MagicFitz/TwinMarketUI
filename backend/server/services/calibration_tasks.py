"""Create and read calibration configuration snapshots.

Calibration reuses the language-model configuration owned by the settings page
(``config/api.yaml`` through :class:`ModelSettingsService`).  Nothing here
copies, caches or stores a credential: the snapshot keeps descriptive model
metadata, ``api_key_configured`` and a fingerprint, so later edits to the model
configuration are visible as drift instead of silently rewriting history.

The sampling population is the Agent set the target formal experiment actually
uses (``user_id`` ascending prefix of ``user_count``), not the whole seed
database.  The sample list and its stratum distribution are written once at
creation, so reading a historical calibration never resamples.

The service only validates, samples and persists configuration.  It does not
start an Agent, call a model, run concurrent batches or estimate runtime; those
are later tasks.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from typing import Any

from benchmark.calibration_store import CalibrationStore
from server.registry import RunRegistry
from server.run_service import DEFAULTS as FORMAL_DEFAULTS
from server.services.agent_samples import AgentSampleService
from server.services.model_settings import ModelSettingsService
from server.settings import Settings, get_settings

DEFAULT_SAMPLE_COUNT = 30
DEFAULT_CALIBRATION_DATE = "2023-06-15"
DEFAULT_RANDOM_SEED = int(FORMAL_DEFAULTS["random_seed"])
DEFAULT_SAMPLING_RULE = "stratified"

# 校准可用的抽样规则；新增规则时在此登记并由 AgentSampleService 实现。
SAMPLING_RULES: dict[str, str] = {
    "stratified": "按 strategy × user_type 分层随机抽样，按总体比例分配名额并可复现。",
    "user_id_prefix": "按 user_id 升序取前缀，与正式实验的 Agent 选择规则一致。",
}

# Fields that make up the model identity; the API key itself is never one of them.
MODEL_IDENTITY_FIELDS = (
    "api_type",
    "model_name",
    "base_url",
    "timeout",
    "api_key_configured",
)


def model_fingerprint(model: dict[str, Any]) -> str:
    """Stable identity of a model configuration, without any credential value."""
    identity = [model.get(name) for name in MODEL_IDENTITY_FIELDS]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def _int_parameter(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} 必须是整数，当前为 {value!r}")
    return value


def _date_parameter(value: Any) -> str:
    if value is None:
        return DEFAULT_CALIBRATION_DATE
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.isoformat()
    try:
        return date.fromisoformat(str(value)).isoformat()
    except (TypeError, ValueError) as error:
        raise ValueError(f"calibration_date 必须是 YYYY-MM-DD 日期，当前为 {value!r}") from error


def _public_model(model: dict[str, Any]) -> dict[str, Any]:
    """Whitelist persisted model metadata so a credential can never be echoed."""
    return {
        "kind": model.get("kind", "language"),
        "api_type": model.get("api_type"),
        "provider": model.get("provider"),
        "model_name": model.get("model_name"),
        "base_url": model.get("base_url"),
        "timeout": model.get("timeout"),
        "api_key_configured": bool(model.get("api_key_configured")),
        "fingerprint": model.get("fingerprint"),
        "captured_at": model.get("captured_at"),
    }


class CalibrationTaskService:
    """Validate, snapshot and read calibration configuration records."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        store: CalibrationStore | None = None,
        models: ModelSettingsService | None = None,
        samples: AgentSampleService | None = None,
        registry: RunRegistry | None = None,
    ):
        self.settings = settings or get_settings()
        self.store = store or CalibrationStore(self.settings)
        self.models = models or ModelSettingsService(self.settings)
        self.samples = samples or AgentSampleService(self.settings)
        self.registry = registry or RunRegistry(self.settings.registry_path)

    # -- create -----------------------------------------------------------

    def create(
        self,
        *,
        run_id: str | None = None,
        formal_user_count: int | None = None,
        formal_max_workers: int | None = None,
        sample_count: int | None = None,
        concurrency: int | None = None,
        sampling_rule: str | None = None,
        random_seed: int | None = None,
        calibration_date: date | str | None = None,
    ) -> dict[str, Any]:
        model = self._model_snapshot()
        formal = self._formal_target(
            run_id=run_id,
            user_count=formal_user_count,
            max_workers=formal_max_workers,
        )
        config = self._config(
            sample_count=sample_count,
            concurrency=concurrency,
            sampling_rule=sampling_rule,
            random_seed=random_seed,
            calibration_date=calibration_date,
            formal=formal,
        )
        sampling = self.samples.sample_agents(
            user_count=formal["user_count"],
            sample_count=config["sample_count"],
            rule=config["sampling_rule"],
            random_seed=config["random_seed"],
        )
        record = self.store.create(
            config=config,
            model=model,
            population=sampling["population"],
            sample=sampling["sample"],
            formal_baseline=self._baseline(formal),
        )
        return self._public(record, model)

    def _formal_target(
        self,
        *,
        run_id: str | None,
        user_count: int | None,
        max_workers: int | None,
    ) -> dict[str, Any]:
        """确定目标正式实验的真实参数，不使用项目默认值冒充用户配置。"""
        if run_id and (user_count is not None or max_workers is not None):
            raise ValueError(
                "run_id 已包含目标实验参数，不能再同时指定 formal_user_count/formal_max_workers"
            )

        if run_id:
            run = self.registry.get(str(run_id).strip())
            config = run.get("config") or {}
            count = config.get("user_count")
            if isinstance(count, bool) or not isinstance(count, int) or count < 1:
                raise ValueError(
                    f"实验 {run_id} 的配置缺少有效的 user_count，无法确定抽样总体"
                )
            workers = config.get("max_workers")
            if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
                workers = None
            return {
                "source": "run",
                "run_id": str(run_id),
                "user_count": count,
                "max_workers": workers,
                "max_workers_source": "run" if workers is not None else "project_default",
            }

        if user_count is None:
            raise ValueError(
                "必须指定目标正式实验：提供 run_id（已创建实验）或 formal_user_count"
                "（实验配置中的用户数量），不能用项目默认值代替实际配置"
            )
        count = _int_parameter(user_count, "formal_user_count")
        if count < 1:
            raise ValueError("formal_user_count 必须是正整数")
        workers = None
        if max_workers is not None:
            workers = _int_parameter(max_workers, "formal_max_workers")
            if workers < 1:
                raise ValueError("formal_max_workers 必须是正整数")
        return {
            "source": "explicit",
            "run_id": None,
            "user_count": count,
            "max_workers": workers,
            "max_workers_source": "explicit" if workers is not None else "project_default",
        }

    @staticmethod
    def _baseline(formal: dict[str, Any]) -> dict[str, Any]:
        return {
            "source": formal["source"],
            "run_id": formal["run_id"],
            "user_count": formal["user_count"],
            "max_workers": formal["max_workers"],
            "max_workers_source": formal["max_workers_source"],
        }

    def _model_snapshot(self) -> dict[str, Any]:
        """Read the current language model once and keep only safe metadata."""
        try:
            model = self.models.get("language")
        except ValueError as error:
            raise ValueError(f"模型配置无法读取：{error}") from error
        if not model.get("configured") or not model.get("model_name"):
            raise ValueError(
                "语言模型尚未配置：请先在设置页保存模型名称、Base URL 后再创建校准任务"
            )
        if not model.get("base_url"):
            raise ValueError("语言模型 Base URL 尚未配置：请在设置页补全后再创建校准任务")
        snapshot = _public_model(
            {
                "kind": "language",
                "api_type": model.get("api_type") or "openai",
                "provider": model.get("provider") or model.get("api_type") or "openai",
                "model_name": model.get("model_name"),
                "base_url": model.get("base_url"),
                "timeout": model.get("timeout"),
                "api_key_configured": bool(model.get("api_key_configured")),
                "captured_at": datetime.now().isoformat(timespec="milliseconds"),
            }
        )
        snapshot["fingerprint"] = model_fingerprint(snapshot)
        return snapshot

    def _config(
        self,
        *,
        sample_count: int | None,
        concurrency: int | None,
        sampling_rule: str | None,
        random_seed: int | None,
        calibration_date: date | str | None,
        formal: dict[str, Any],
    ) -> dict[str, Any]:
        upper_bound = int(formal["user_count"])
        count = _int_parameter(
            DEFAULT_SAMPLE_COUNT if sample_count is None else sample_count, "sample_count"
        )
        if not 1 <= count <= upper_bound:
            raise ValueError(
                f"sample_count 必须在 1 到 {upper_bound}（目标实验 Agent 数）之间，当前为 {count}"
            )

        # 并发默认沿用目标实验的 max_workers；目标实验未记录时使用项目默认值。
        workers = (
            int(FORMAL_DEFAULTS["max_workers"])
            if formal["max_workers"] is None
            else int(formal["max_workers"])
        )
        if concurrency is not None:
            workers = _int_parameter(concurrency, "concurrency")
        if workers < 1:
            raise ValueError("concurrency 必须是正整数")

        rule = str(sampling_rule).strip() if sampling_rule is not None else ""
        rule = rule or DEFAULT_SAMPLING_RULE
        if rule not in SAMPLING_RULES:
            raise ValueError(
                f"不支持的抽样规则 {rule}；可选：{'、'.join(SAMPLING_RULES)}"
            )

        seed = _int_parameter(
            DEFAULT_RANDOM_SEED if random_seed is None else random_seed, "random_seed"
        )

        return {
            "sample_count": count,
            "concurrency": workers,
            "sampling_rule": rule,
            "random_seed": seed,
            "calibration_date": _date_parameter(calibration_date),
        }

    def current_model(self) -> dict[str, Any]:
        """Public view of the language model configured right now.

        Raises ``ValueError`` when the model is missing or unusable, so callers
        never mistake an empty configuration for a valid one.
        """
        return self._model_snapshot()

    # -- reads ------------------------------------------------------------

    def list_calibrations(self, *, page: int = 1, page_size: int = 20) -> dict[str, Any]:
        records = self.store.records()
        records.sort(key=lambda item: item.get("created_at") or "", reverse=True)
        current = self._current_model_or_none()
        start = (page - 1) * page_size
        return {
            "items": [
                self._public(record, current)
                for record in records[start : start + page_size]
            ],
            "page": page,
            "page_size": page_size,
            "total": len(records),
        }

    def get(self, calibration_id: str) -> dict[str, Any] | None:
        record = self.store.get(calibration_id)
        if record is None:
            return None
        return self._public(record, self._current_model_or_none())

    def _current_model_or_none(self) -> dict[str, Any] | None:
        """Current model metadata for drift detection; ``None`` when unusable."""
        try:
            return self._model_snapshot()
        except ValueError:
            return None

    def _public(
        self, record: dict[str, Any], current: dict[str, Any] | None
    ) -> dict[str, Any]:
        model = _public_model(record.get("model") or {})
        return {**record, "model": model, "model_status": self._compare(model, current)}

    @staticmethod
    def _compare(
        stored: dict[str, Any], current: dict[str, Any] | None
    ) -> dict[str, Any]:
        if current is None:
            return {
                "current_configured": False,
                "current_model_name": None,
                "matches": False,
                "changed_fields": [],
            }
        changed = [
            name
            for name in MODEL_IDENTITY_FIELDS
            if stored.get(name) != current.get(name)
        ]
        return {
            "current_configured": True,
            "current_model_name": current.get("model_name"),
            "matches": not changed,
            "changed_fields": changed,
        }
