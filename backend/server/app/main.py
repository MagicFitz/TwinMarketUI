"""FastAPI control and query plane for TwinMarket's standalone backend."""
from __future__ import annotations

import asyncio
import json
import shutil
import sqlite3
from datetime import date as DateType
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from server.analysis import (
    analysis_network,
    analysis_polarization,
    analysis_propagation,
    analysis_stylized_facts,
    analysis_trading,
)
from server.process_manager import ProcessManager
from server.registry import ConflictError, NotFoundError, RunRegistry
from server.results import (
    artifact_items,
    csv_export_chunks,
    downloadable_artifact,
    json_export_chunks,
    paged_json_records,
    results_agents,
    results_social,
    results_summary,
)
from server.market_bundle import MarketInputError, mds_client
from server.run_service import create_run, materialize_market, normalize_config, write_manifest
from server.runtime_service import reclassify_completed_runs, runtime_snapshot, store_for
from server.services.agent_samples import AgentSampleService
from server.services.agents import AgentService
from server.services.benchmark_tasks import BenchmarkTaskService
from server.services.calibration_tasks import CalibrationTaskService
from server.services.calibration_concurrent import CalibrationConcurrentService
from server.services.calibration_estimate import CalibrationEstimateService
from server.services.calibration_results import CalibrationResultService
from server.services.calibration_warmup import CalibrationWarmupService
from server.services.catalog import CatalogService
from server.services.documentation import DocumentationService
from server.services.logs import LogService
from server.services.bdi import agent_bdi
from server.services.llm_context import agent_llm_context
from server.services.market import MarketService
from server.services.model_settings import ModelSettingsService
from server.settings import Settings, get_settings


class RunCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    run_id: str | None = Field(default=None, max_length=64)
    config: dict[str, Any] = Field(default_factory=dict)


class RetryRequest(BaseModel):
    # auto: resume after the last committed day when possible, otherwise start over.
    mode: Literal["auto", "resume", "restart"] = "auto"


class BenchmarkTaskCreate(BaseModel):
    """One single-Agent probe; the model config comes from the settings page."""

    user_id: str = Field(min_length=1, max_length=64)
    date: DateType = Field(default=DateType(2023, 6, 15))
    user_count: int | None = Field(default=None, ge=1, le=10000)
    debug: bool = False


class CalibrationCreate(BaseModel):
    """校准配置：只保存配置快照与样本名单，不启动 Agent、不调用模型。"""

    # 目标正式实验：已创建实验用 run_id，尚未创建时从实验配置传入 user_count。
    run_id: str | None = Field(default=None, max_length=64)
    formal_user_count: int | None = Field(default=None, ge=1, le=1000)
    formal_max_workers: int | None = Field(default=None, ge=1)
    # 省略的字段使用校准配置默认值，具体范围在服务层按目标实验校验。
    sample_count: int | None = Field(default=None, ge=1)
    concurrency: int | None = Field(default=None, ge=1)
    sampling_rule: str | None = Field(default=None, max_length=64)
    random_seed: int | None = None
    calibration_date: DateType | None = None


class CalibrationWarmupRequest(BaseModel):
    """串行预热：只执行 1–2 个真实 Agent，不测并发吞吐量。"""

    agent_limit: int | None = Field(default=None, ge=1)
    # 仅在确认上次执行已中断（或需显式重跑）时使用；历史 warmup 仍会归档保留。
    force: bool = False


class CalibrationConcurrentRequest(BaseModel):
    """受控并发校准：同一组 Agent 在低到高并发梯度各执行一次。"""

    agent_count: int | None = Field(default=None, ge=1, le=8)
    # 默认 [2, 4]；第一版不自动提高并发做压力测试。
    levels: list[int] | None = Field(default=None)
    force: bool = False


class CalibrationEstimateRequest(BaseModel):
    """正式实验 Agent 决策耗时估算：读取校准数据，不执行 Agent。"""

    run_id: str | None = None
    formal_user_count: int | None = Field(default=None, ge=1)
    formal_max_workers: int | None = Field(default=None, ge=1)
    activate_prob: float | None = Field(default=None, ge=0.0, le=1.0)
    start_date: str | None = None
    end_date: str | None = None
    prob_of_technical: float | None = Field(default=None, ge=0.0, le=1.0)


class LanguageModelUpdate(BaseModel):
    api_type: str = Field(default="openai", max_length=32)
    provider: str = Field(default="", max_length=80)
    model_name: str = Field(min_length=1, max_length=200)
    base_url: str = Field(default="", max_length=1000)
    timeout: int | float | None = Field(default=None, ge=0)
    # Omit this field to keep the current secret. Send an empty string to clear it.
    api_key: str | None = Field(default=None, max_length=2000)


class ModelTestRequest(BaseModel):
    """Unsaved form values to test; omitted fields fall back to the saved config."""
    provider: str | None = Field(default=None, max_length=80)
    model_name: str | None = Field(default=None, max_length=200)
    base_url: str | None = Field(default=None, max_length=1000)
    endpoint: str | None = Field(default=None, max_length=1000)
    timeout: int | float | None = Field(default=None, ge=0)
    api_key: str | None = Field(default=None, max_length=2000)


class EmbeddingModelUpdate(BaseModel):
    provider: str = Field(default="", max_length=80)
    model_name: str = Field(min_length=1, max_length=200)
    base_url: str = Field(default="", max_length=1000)
    endpoint: str = Field(default="", max_length=1000)
    timeout: int | float | None = Field(default=None, ge=0)
    max_retries: int | None = Field(default=None, ge=0)
    # Omit this field to keep the current secret. Send an empty string to clear it.
    api_key: str | None = Field(default=None, max_length=2000)


def _safe_output_dir(run: dict[str, Any], settings: Settings) -> Path:
    """Return a registered run directory only when it stays below RUNS_DIR."""
    folder = Path(run["output_dir"]).resolve()
    runs_dir = settings.runs_dir.resolve()
    if folder.parent != runs_dir:
        raise ValueError("非法运行目录")
    return folder


def _safe_run(run: dict[str, Any], settings: Settings) -> dict[str, Any]:
    """Validate a Registry row before passing it to an artifact reader."""
    _safe_output_dir(run, settings)
    return run


def create_app(
    settings: Settings | None = None,
    *,
    registry: RunRegistry | None = None,
    manager: ProcessManager | None = None,
) -> FastAPI:
    """Build an injectable app while preserving the established HTTP contract."""
    settings = settings or get_settings()
    registry = registry or RunRegistry(settings.registry_path)
    # Runs recorded as completed before whole-day Agent failures stopped the simulation.
    reclassify_completed_runs(registry)
    manager = manager or ProcessManager(registry, settings)
    catalog_service = CatalogService(settings)
    model_settings_service = ModelSettingsService(settings)
    documentation_service = DocumentationService(settings)
    agent_service = AgentService(settings)
    agent_sample_service = AgentSampleService(settings)
    benchmark_task_service = BenchmarkTaskService(settings)
    calibration_task_service = CalibrationTaskService(settings, registry=registry)
    calibration_warmup_service = CalibrationWarmupService(
        settings, tasks=calibration_task_service
    )
    calibration_concurrent_service = CalibrationConcurrentService(
        settings,
        tasks=calibration_task_service,
        warmup=calibration_warmup_service,
    )
    calibration_result_service = CalibrationResultService(
        settings, store=calibration_concurrent_service.store, tasks=calibration_task_service
    )
    calibration_estimate_service = CalibrationEstimateService(
        settings,
        store=calibration_concurrent_service.store,
        tasks=calibration_task_service,
        results=calibration_result_service,
    )
    market_service = MarketService(settings)
    log_service = LogService(settings)

    app = FastAPI(title="TwinMarket Control API", version="1.0")
    app.state.settings = settings
    # Lets tests swap the probe launcher without touching route closures.
    app.state.benchmark_task_service = benchmark_task_service
    app.state.calibration_task_service = calibration_task_service
    app.state.calibration_warmup_service = calibration_warmup_service
    app.state.calibration_concurrent_service = calibration_concurrent_service
    app.state.calibration_result_service = calibration_result_service
    app.state.calibration_estimate_service = calibration_estimate_service
    app.state.registry = registry
    app.state.manager = manager

    # The Vite proxy needs no CORS exchange, but standalone deployments do.
    # Origins are deliberately explicit and environment-configured rather than
    # accepting arbitrary browsers on this unauthenticated local control plane.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.allowed_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    @app.exception_handler(NotFoundError)
    async def not_found(_, __):
        return JSONResponse(status_code=404, content={"error": "找不到运行实例"})

    @app.exception_handler(ConflictError)
    async def conflict(_, error):
        return JSONResponse(status_code=409, content={"error": str(error)})

    @app.exception_handler(MarketInputError)
    async def market_error(_, error):
        return JSONResponse(status_code=error.status, content={"code": error.code, "error": str(error)})

    @app.exception_handler(ValueError)
    async def invalid(_, error):
        return JSONResponse(status_code=422, content={"error": str(error)})

    @app.exception_handler(KeyError)
    async def legacy_not_found(_, __):
        return JSONResponse(status_code=404, content={"error": "找不到该资源"})

    @app.exception_handler(OSError)
    async def unavailable_os(_, __):
        return JSONResponse(status_code=503, content={"error": "数据暂不可用，请稍后刷新；现有数据已保留"})

    @app.exception_handler(sqlite3.Error)
    async def unavailable_sqlite(_, __):
        return JSONResponse(status_code=503, content={"error": "数据暂不可用，请稍后刷新；现有数据已保留"})

    def registered_output_dir(run_id: str) -> Path | None:
        """Use Registry outputs when available, then preserve legacy logs access."""
        try:
            return _safe_output_dir(registry.get(run_id), settings)
        except NotFoundError:
            return None

    @app.get("/health/live")
    def live():
        return {"status": "ok"}

    @app.get("/health/ready")
    def ready():
        # Deliberately avoids a model invocation.
        return {
            "status": "ready",
            "registry": registry.path.is_file(),
            "market_data": settings.data_path("trading_days.csv").is_file(),
        }

    @app.get("/api/catalog")
    def catalog():
        return catalog_service.catalog()

    # 新建实验前的 Pre-flight：只读预览正式实验会选中的 Agent 样本，
    # 不启动 Agent、不调用模型，也不写任何数据库。
    @app.get("/api/experiments/agent-samples")
    def experiment_agent_samples(user_count: int = Query(10, ge=1)):
        return agent_sample_service.sample(user_count)

    # 单 Agent 测速任务：只读已落盘的任务记录，不访问正式 runs。
    @app.post("/api/benchmark/tasks", status_code=202)
    def benchmark_create_task(payload: BenchmarkTaskCreate):
        try:
            return benchmark_task_service.create_task(
                user_id=payload.user_id,
                date=payload.date.isoformat(),
                user_count=payload.user_count,
                debug=payload.debug,
            )
        except LookupError as error:
            raise HTTPException(404, str(error))
        except ValueError as error:
            raise HTTPException(422, str(error))
        except (FileNotFoundError, RuntimeError) as error:
            raise HTTPException(503, str(error))

    @app.get("/api/benchmark/tasks")
    def benchmark_tasks(
        page: int = Query(1, ge=1),
        page_size: int = Query(50, ge=1, le=200),
        status: Literal["running", "succeeded", "failed"] | None = None,
        user_id: str | None = None,
        strategy: str | None = None,
        model_name: str | None = None,
    ):
        return benchmark_task_service.list_tasks(
            page=page,
            page_size=page_size,
            status=status,
            user_id=user_id,
            strategy=strategy,
            model_name=model_name,
        )

    @app.get("/api/benchmark/tasks/{task_id}/summary")
    def benchmark_task_summary(task_id: str):
        summary = benchmark_task_service.task_summary(task_id)
        if summary is None:
            raise HTTPException(404, "找不到测速任务")
        return summary

    @app.get("/api/benchmark/tasks/{task_id}")
    def benchmark_task_detail(task_id: str):
        task = benchmark_task_service.get(task_id)
        if task is None:
            raise HTTPException(404, "找不到测速任务")
        return task

    # 历史测速汇总：状态计数覆盖全部记录，性能统计只纳入成功任务。
    @app.get("/api/benchmark/summary")
    def benchmark_summary(
        status: Literal["running", "succeeded", "failed"] | None = None,
        user_id: str | None = None,
        strategy: str | None = None,
        model_name: str | None = None,
    ):
        return benchmark_task_service.summary(
            status=status,
            user_id=user_id,
            strategy=strategy,
            model_name=model_name,
        )

    # 多任务比较：task_ids 为逗号分隔；阶段按统一顺序对齐，缺失阶段为 null。
    @app.get("/api/benchmark/compare")
    def benchmark_compare(task_ids: str = Query(..., min_length=1)):
        ids = [item.strip() for item in task_ids.split(",") if item.strip()]
        if not ids:
            raise HTTPException(422, "task_ids 不能为空")
        if len(ids) > 20:
            raise HTTPException(422, "最多同时比较 20 个任务")
        result = benchmark_task_service.compare(ids)
        if result["missing"]:
            raise HTTPException(
                404, {"error": "部分 task_id 不存在", "missing": result["missing"]}
            )
        return result

    # 校准配置快照：只读取当前模型配置并落盘，不启动 Agent、不调用模型。
    @app.post("/api/benchmark/calibrations", status_code=201)
    def benchmark_calibration_create(payload: CalibrationCreate):
        return calibration_task_service.create(**payload.model_dump())

    @app.get("/api/benchmark/calibrations")
    def benchmark_calibrations(
        page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)
    ):
        return calibration_task_service.list_calibrations(
            page=page, page_size=page_size
        )

    @app.get("/api/benchmark/calibrations/{calibration_id}")
    def benchmark_calibration_detail(calibration_id: str):
        record = calibration_task_service.get(calibration_id)
        if record is None:
            raise HTTPException(404, "找不到校准任务")
        return record

    # 串行预热：隔离环境中逐个执行 1–2 个真实 Agent，只验证决策链路与计时，
    # 不做并发、不计算吞吐量，也不改写 config/model/sample 快照。
    @app.post("/api/benchmark/calibrations/{calibration_id}/warmup")
    def benchmark_calibration_warmup(
        calibration_id: str, payload: CalibrationWarmupRequest | None = None
    ):
        try:
            calibration_warmup_service.run(
                calibration_id,
                agent_limit=None if payload is None else payload.agent_limit,
                force=False if payload is None else payload.force,
            )
        except LookupError as error:
            raise HTTPException(404, str(error))
        record = calibration_task_service.get(calibration_id)
        if record is None:
            raise HTTPException(404, "找不到校准任务")
        return record

    # 受控并发校准：同一组 Agent 在低到高并发梯度各执行一次，测真实成功吞吐量。
    # 不做完整实验估算，也不改写 config/model/sample/warmup。
    @app.post("/api/benchmark/calibrations/{calibration_id}/concurrent")
    def benchmark_calibration_concurrent(
        calibration_id: str, payload: CalibrationConcurrentRequest | None = None
    ):
        try:
            calibration_concurrent_service.run(
                calibration_id,
                agent_count=None if payload is None else payload.agent_count,
                levels=None if payload is None else payload.levels,
                force=False if payload is None else payload.force,
            )
        except LookupError as error:
            raise HTTPException(404, str(error))
        record = calibration_task_service.get(calibration_id)
        if record is None:
            raise HTTPException(404, "找不到校准任务")
        return record

    # 统一结果读取：只读已落盘的记录与 Agent 结果文件，不重新抽样、不执行 Agent、
    # 不调用模型；integrity 明确标记缺失、重复、损坏或数值不一致。
    @app.get("/api/benchmark/calibrations/{calibration_id}/results")
    def benchmark_calibration_results(calibration_id: str):
        result = calibration_result_service.read(calibration_id)
        if result is None:
            raise HTTPException(404, "找不到校准任务")
        return result

    @app.get("/api/benchmark/calibrations/{calibration_id}/integrity")
    def benchmark_calibration_integrity(calibration_id: str):
        report = calibration_result_service.check(calibration_id)
        if report is None:
            raise HTTPException(404, "找不到校准任务")
        return report

    # 正式实验 Agent 决策耗时估算：只读校准数据，不执行 Agent、不调用模型，
    # 也不改写任务 3–5 的历史记录。
    @app.get("/api/benchmark/calibrations/{calibration_id}/estimate")
    def benchmark_calibration_estimate(
        calibration_id: str,
        run_id: str | None = Query(default=None),
        formal_user_count: int | None = Query(default=None),
        formal_max_workers: int | None = Query(default=None),
        activate_prob: float | None = Query(default=None),
        start_date: str | None = Query(default=None),
        end_date: str | None = Query(default=None),
        prob_of_technical: float | None = Query(default=None),
    ):
        try:
            return calibration_estimate_service.estimate(
                calibration_id,
                run_id=run_id,
                formal_user_count=formal_user_count,
                formal_max_workers=formal_max_workers,
                activate_prob=activate_prob,
                start_date=start_date,
                end_date=end_date,
                prob_of_technical=prob_of_technical,
            )
        except LookupError as error:
            raise HTTPException(404, str(error))

    @app.post("/api/benchmark/calibrations/{calibration_id}/estimate")
    def benchmark_calibration_estimate_persist(
        calibration_id: str, payload: CalibrationEstimateRequest | None = None
    ):
        data = payload or CalibrationEstimateRequest()
        try:
            return calibration_estimate_service.estimate(
                calibration_id,
                run_id=data.run_id,
                formal_user_count=data.formal_user_count,
                formal_max_workers=data.formal_max_workers,
                activate_prob=data.activate_prob,
                start_date=data.start_date,
                end_date=data.end_date,
                prob_of_technical=data.prob_of_technical,
                persist=True,
            )
        except LookupError as error:
            raise HTTPException(404, str(error))

    @app.get("/api/benchmark/calibrations/{calibration_id}/estimates")
    def benchmark_calibration_estimates(calibration_id: str):
        if calibration_task_service.get(calibration_id) is None:
            raise HTTPException(404, "找不到校准任务")
        return {
            "calibration_id": calibration_id,
            "estimates": calibration_estimate_service.list_estimates(calibration_id),
        }

    @app.get("/api/settings/models")
    def model_settings():
        return model_settings_service.get_all()

    @app.put("/api/settings/models/language")
    def update_language_model(body: LanguageModelUpdate):
        return model_settings_service.update(
            "language", body.model_dump(exclude_unset=True), api_key_provided="api_key" in body.model_fields_set
        )

    @app.put("/api/settings/models/embedding")
    def update_embedding_model(body: EmbeddingModelUpdate):
        return model_settings_service.update(
            "embedding", body.model_dump(exclude_unset=True), api_key_provided="api_key" in body.model_fields_set
        )

    @app.post("/api/settings/models/{kind}/test")
    def test_model(kind: Literal["language", "embedding"], body: ModelTestRequest | None = None):
        return model_settings_service.test(kind, (body or ModelTestRequest()).model_dump(exclude_none=True))

    @app.get("/api/documentation")
    def documentation(path: str | None = None):
        return documentation_service.documentation(path)

    @app.get("/api/runs/{run_id}/agents")
    def legacy_agents(run_id: str, q: str = "", page: int = Query(1, ge=1)):
        return agent_service.members(run_id, q, page, registered_output_dir(run_id))

    # 必须注册在 /agents/{agent_id} 之前，否则 distribution 会被当作 Agent ID。
    @app.get("/api/runs/{run_id}/agents/distribution")
    def agent_distribution(run_id: str):
        return agent_service.distribution(run_id, registered_output_dir(run_id))

    @app.get("/api/runs/{run_id}/agents/{agent_id}")
    def legacy_agent_detail(run_id: str, agent_id: str):
        return agent_service.member_detail(run_id, agent_id, registered_output_dir(run_id))

    @app.get("/api/runs/{run_id}/market")
    def legacy_market(run_id: str, asset: str | None = None):
        return market_service.market(run_id, asset, registered_output_dir(run_id))

    @app.post("/api/runs", status_code=201)
    def post_run(body: RunCreate):
        return create_run(registry, body.model_dump(), settings)

    @app.get("/api/runs")
    def get_runs(
        status: str | None = None,
        archived: bool = False,
        page: int = Query(1, ge=1),
        page_size: int = Query(30, ge=1, le=100),
    ):
        items, total = registry.list(
            status=status,
            archived=archived,
            offset=(page - 1) * page_size,
            limit=page_size,
        )
        return {"items": items, "page": page, "page_size": page_size, "total": total}

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str):
        return manager.reconcile(run_id)

    @app.patch("/api/runs/{run_id}")
    def edit_draft(run_id: str, body: RunCreate):
        # Serialize with start/transition writers, including across API processes.
        with registry.lock, registry.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                raise NotFoundError(run_id)
            run = registry.row(row)
            if run["status"] != "draft":
                raise ConflictError("已启动运行的配置不可原地修改；请复制为新实例")
            config = normalize_config(body.config, settings)
            materialize_market(_safe_output_dir(run, settings), config, settings)
            write_manifest(_safe_output_dir(run, settings), config, settings)
            state_path = _safe_output_dir(run, settings) / "state.json"
            state = json.loads(state_path.read_text(encoding="utf-8"))
            state["checkpoint"]["next_date"] = config["start_date"]
            temporary = state_path.with_name(".state.tmp")
            temporary.write_text(json.dumps(state), encoding="utf-8")
            temporary.replace(state_path)
            db.execute("UPDATE runs SET name=?,description=?,config_json=?,checkpoint_json=? WHERE run_id=?",
                       (body.name, body.description, json.dumps(config), json.dumps(state["checkpoint"]), run_id))
        return registry.get(run_id)

    @app.post("/api/runs/{run_id}/copy", status_code=201)
    def copy_run(run_id: str):
        source = registry.get(run_id)
        return create_run(
            registry,
            {
                "name": f"{source['name']} 副本",
                "description": source["description"],
                "config": source["config"],
            },
            settings,
        )

    @app.post("/api/runs/{run_id}/start")
    def start(run_id: str):
        return manager.start(run_id)

    @app.post("/api/runs/{run_id}/stop")
    def stop(run_id: str):
        return manager.stop(run_id)

    @app.post("/api/runs/{run_id}/resume")
    def resume(run_id: str):
        return manager.start(run_id, resume=True)

    @app.post("/api/runs/{run_id}/retry")
    def retry(run_id: str, body: RetryRequest | None = None):
        return manager.retry(run_id, (body or RetryRequest()).mode)

    @app.post("/api/runs/{run_id}/archive")
    def archive(run_id: str):
        run = registry.get(run_id)
        if run["status"] in {"running", "queued", "stopping"}:
            raise ConflictError("活动运行不能归档")
        return registry.update(run_id, archived=True)

    @app.delete("/api/runs/{run_id}", status_code=204)
    def delete(run_id: str):
        run = registry.get(run_id)
        if run["status"] != "draft":
            raise ConflictError("仅未运行草稿允许安全删除")
        folder = _safe_output_dir(run, settings)
        try:
            bundle_id = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))["market_environment"].get("bundle_id")
        except (OSError, ValueError, KeyError):
            bundle_id = None
        shutil.rmtree(folder)
        with registry.connection() as connection:
            connection.execute("DELETE FROM runs WHERE run_id=?", (run_id,))
        if bundle_id:
            try:
                # Lets the service collect bundles nobody references; never blocks the delete.
                mds_client(settings).remove_ref(bundle_id, run_id)
            except MarketInputError:
                pass

    @app.get("/api/runs/{run_id}/runtime")
    def runtime(run_id: str):
        run = manager.reconcile(run_id)
        snapshot = runtime_snapshot(run)
        registry.update(run_id, last_event_id=snapshot["last_event_id"])
        return snapshot

    @app.get("/api/runs/{run_id}/agents/{agent_id}/runtime")
    def agent_runtime(run_id: str, agent_id: str):
        snapshot = runtime_snapshot(manager.reconcile(run_id))
        for agent in snapshot["agents"]:
            if agent["agent_id"] == agent_id:
                return agent
        raise HTTPException(404, "当前事件中没有此 Agent")

    @app.get("/api/runs/{run_id}/agents/{agent_id}/bdi")
    def agent_bdi_view(run_id: str, agent_id: str):
        output_dir = registered_output_dir(run_id)
        if output_dir is None:
            raise HTTPException(404, "运行不存在")
        return agent_bdi(settings, output_dir, agent_id)

    @app.get("/api/runs/{run_id}/agents/{agent_id}/llm-context")
    def agent_llm_context_view(run_id: str, agent_id: str, date: str | None = None):
        output_dir = registered_output_dir(run_id)
        if output_dir is None:
            raise HTTPException(404, "运行不存在")
        try:
            return agent_llm_context(output_dir, agent_id, date)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/api/runs/{run_id}/diagnostics")
    def diagnostics(run_id: str):
        run = manager.reconcile(run_id)
        snapshot = runtime_snapshot(run)
        return {
            "run_id": run_id,
            "health": run["health"],
            "pid": run["pid"],
            "exit_code": run["exit_code"],
            "failure_reason": run["failure_reason"],
            "events": snapshot["diagnostics"],
        }

    @app.get("/api/runs/{run_id}/events")
    async def events(
        run_id: str,
        last_event_id: int = Query(0, ge=0),
        last_event_header: str | None = Header(default=None, alias="Last-Event-ID"),
    ):
        run = manager.reconcile(run_id)
        store = store_for(run)
        try:
            cursor = max(last_event_id, int(last_event_header or 0))
        except ValueError:
            cursor = last_event_id

        async def generate():
            nonlocal cursor
            while True:
                batch = store.after(cursor, 200)
                if batch:
                    for item in batch:
                        cursor = item.event_id
                        yield f"id: {cursor}\nevent: runtime\ndata: {json.dumps(item.as_dict(), ensure_ascii=False)}\n\n"
                else:
                    yield ": keepalive\n\n"
                    await asyncio.sleep(1)

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/runs/{run_id}/results/summary")
    def summary(run_id: str):
        return results_summary(_safe_run(registry.get(run_id), settings))

    @app.get("/api/runs/{run_id}/results/trades")
    def trades(
        run_id: str,
        page: int = Query(1, ge=1),
        page_size: int = Query(50, ge=1, le=200),
        date: str | None = None,
        asset: str | None = None,
    ):
        run = registry.get(run_id)
        return paged_json_records(_safe_output_dir(run, settings), "trades", page, page_size, date, asset)

    @app.get("/api/runs/{run_id}/results/orders")
    def orders(
        run_id: str,
        page: int = Query(1, ge=1),
        page_size: int = Query(50, ge=1, le=200),
        date: str | None = None,
        asset: str | None = None,
    ):
        run = registry.get(run_id)
        return paged_json_records(_safe_output_dir(run, settings), "orders", page, page_size, date, asset)

    @app.get("/api/runs/{run_id}/results/agents")
    def agents(
        run_id: str,
        page: int = Query(1, ge=1),
        page_size: int = Query(50, ge=1, le=200),
    ):
        return results_agents(_safe_run(registry.get(run_id), settings), page, page_size)

    @app.get("/api/runs/{run_id}/results/social")
    def social(run_id: str):
        return results_social(_safe_run(registry.get(run_id), settings))

    @app.get("/api/runs/{run_id}/analysis/propagation")
    def propagation(run_id: str, date: str | None = None):
        return analysis_propagation(_safe_run(registry.get(run_id), settings), date)

    @app.get("/api/runs/{run_id}/analysis/network")
    def network(run_id: str, date: str):
        return analysis_network(_safe_run(registry.get(run_id), settings), date)

    @app.get("/api/runs/{run_id}/analysis/trading")
    def trading(run_id: str):
        return analysis_trading(_safe_run(registry.get(run_id), settings))

    @app.get("/api/runs/{run_id}/analysis/polarization")
    def polarization(run_id: str):
        return analysis_polarization(_safe_run(registry.get(run_id), settings))

    @app.get("/api/runs/{run_id}/analysis/stylized-facts")
    def stylized_facts(run_id: str):
        return analysis_stylized_facts(_safe_run(registry.get(run_id), settings))

    @app.get("/api/runs/{run_id}/results/{kind}/export")
    def export_results(
        run_id: str,
        kind: str,
        format: str = Query("json", pattern="^(json|csv)$"),
    ):
        if kind not in {"trades", "orders"}:
            raise HTTPException(404, "不支持导出的结果类型")
        folder = _safe_output_dir(registry.get(run_id), settings)
        if format == "json":
            return StreamingResponse(
                json_export_chunks(folder, kind),
                media_type="application/json",
                headers={"Content-Disposition": f'attachment; filename="{run_id}-{kind}.json"'},
            )
        return StreamingResponse(
            csv_export_chunks(folder, kind),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{run_id}-{kind}.csv"'},
        )

    @app.get("/api/runs/{run_id}/artifacts")
    def artifacts(run_id: str):
        return artifact_items(_safe_run(registry.get(run_id), settings))

    @app.get("/api/runs/{run_id}/artifacts/{artifact_path:path}")
    def artifact_download(run_id: str, artifact_path: str):
        target = downloadable_artifact(_safe_run(registry.get(run_id), settings), artifact_path)
        if target is None:
            raise HTTPException(404, "产物不可下载")
        return FileResponse(target, filename=target.name)

    @app.get("/api/runs/{run_id}/logs")
    def logs(
        run_id: str,
        page: int = Query(1, ge=1),
        page_size: int = Query(100, ge=1, le=500),
    ):
        run = registry.get(run_id)
        return log_service.read_logs(_safe_output_dir(run, settings), page, page_size)

    return app


app = create_app()
# Convenient module attributes for integrations that used the former module's
# singleton names.  Route closures deliberately keep the matching injected
# instances on ``app.state``.
REGISTRY: RunRegistry = app.state.registry
MANAGER: ProcessManager = app.state.manager
SETTINGS: Settings = app.state.settings
