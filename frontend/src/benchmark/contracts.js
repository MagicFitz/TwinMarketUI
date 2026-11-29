/**
 * 性能评估模块的 JSDoc 类型定义（仅注释，无运行时代码）。
 *
 * 依据：backend/server/app/main.py、backend/server/services/benchmark_tasks.py、
 * backend/benchmark/summary.py、backend/benchmark/task_store.py、
 * backend/benchmark/single_agent.py 与 backend/server/services/agent_samples.py。
 *
 * 使用方式（不引入 TypeScript）：
 *   @typedef {import("./contracts.js").BenchmarkTaskDetail} BenchmarkTaskDetail
 *
 * 约定：
 * - `user_id` 一律为字符串，禁止转成 Number（部分 ID 超出安全整数范围）。
 * - `null` 表示后端明确没有值，不表示 0；展示层自行决定如何呈现。
 * - 任务状态只有 `running`、`succeeded`、`failed`。
 * - `duration_ms` 是任务生命周期耗时；`timing.total_ms` 是 Agent 决策耗时，两者不可混用。
 * - 模型凭证不在任何响应中；`model.api_key_configured` 仅为布尔值。
 */

/** @typedef {"running" | "succeeded" | "failed"} BenchmarkTaskStatus */

/**
 * 通用请求选项。
 * @typedef {Object} BenchmarkRequestOptions
 * @property {AbortSignal} [signal] 用于组件卸载或请求切换时取消。
 */

// ---------------------------------------------------------------------------
// Agent 样本预览
// ---------------------------------------------------------------------------

/**
 * @typedef {Object} AgentSample
 * @property {string} user_id
 * @property {string} strategy 缺失时后端写 `"未知"`。
 * @property {string | null} gender
 * @property {string | null} location
 * @property {string | null} user_type
 * @property {number | null} total_value
 * @property {number | null} return_rate
 */

/**
 * @typedef {Object} AgentSampleQuery
 * @property {number} [user_count] 默认 10；需在 1 到可用用户数之间。
 */

/**
 * @typedef {Object} AgentSamplePreview
 * @property {string} source 固定为 `data/sys_1000.db`。
 * @property {"user_id_ascending_prefix"} selection_rule
 * @property {string} selection_note 中文选择规则说明。
 * @property {number} requested_count
 * @property {number} selected_count
 * @property {number} available_count
 * @property {Record<string, number>} strategy_summary 策略名 -> 人数。
 * @property {AgentSample[]} agents 按 `user_id` 升序。
 */

// ---------------------------------------------------------------------------
// 创建测速任务
// ---------------------------------------------------------------------------

/**
 * POST /api/benchmark/tasks 的请求体。
 * @typedef {Object} BenchmarkTaskCreateRequest
 * @property {string} user_id 长度 1..64。
 * @property {string} [date] `YYYY-MM-DD`，后端默认 `2023-06-15`。
 * @property {number | null} [user_count] 1..10000；用于校验是否在前 N 个样本内。
 * @property {boolean} [debug] 默认 false。
 */

/**
 * POST /api/benchmark/tasks 的 202 响应。
 * @typedef {Object} BenchmarkTaskCreateResponse
 * @property {string} task_id
 * @property {"running"} status 创建即运行中。
 * @property {string} user_id
 * @property {string} date
 * @property {string} created_at ISO 字符串（毫秒精度）。
 * @property {string} status_url 相对路径 `/api/benchmark/tasks/{task_id}`。
 */

// ---------------------------------------------------------------------------
// 任务列表
// ---------------------------------------------------------------------------

/**
 * @typedef {Object} BenchmarkTaskListQuery
 * @property {number} [page] 默认 1，最小 1。
 * @property {number} [page_size] 默认 50，范围 1..200。
 * @property {BenchmarkTaskStatus} [status]
 * @property {string} [user_id] 精确匹配。
 * @property {string} [strategy] 精确匹配；运行中任务的 strategy 为 null，不会被命中。
 * @property {string} [model_name] 精确匹配。
 */

/**
 * 列表行：running 时耗时、LLM 计数与错误信息均为 null。
 * @typedef {Object} BenchmarkTaskListItem
 * @property {string} task_id
 * @property {BenchmarkTaskStatus} status
 * @property {string} user_id
 * @property {string} date
 * @property {string | null} strategy
 * @property {string | null} model_name
 * @property {string} created_at
 * @property {string | null} finished_at
 * @property {number | null} duration_ms 任务生命周期耗时。
 * @property {string | null} report_path
 * @property {number | null} total_ms Agent 决策总耗时（timing.total_ms）。
 * @property {number | null} llm_calls
 * @property {number | null} llm_failed
 * @property {string | null} error_message
 */

/**
 * @typedef {Object} BenchmarkTaskList
 * @property {BenchmarkTaskListItem[]} items
 * @property {number} page
 * @property {number} page_size
 * @property {number} total 筛选后的总数。
 */

// ---------------------------------------------------------------------------
// 任务详情
// ---------------------------------------------------------------------------

/**
 * @typedef {Object} BenchmarkTaskRequest
 * @property {string} user_id
 * @property {string} date
 * @property {number | null} user_count
 * @property {boolean} debug
 * @property {string} config_path 模型配置文件路径；不包含 Key。
 */

/**
 * 成功任务才有 user 信息；运行中或早期失败时为 null。
 * @typedef {Object} BenchmarkTaskUser
 * @property {string} user_id
 * @property {string} strategy
 * @property {string} date
 * @property {string | null} profile_created_at
 * @property {number} selection_rank 按 user_id 升序的位次。
 * @property {boolean} in_default_prefix
 * @property {boolean} is_trading_day
 * @property {boolean} day_1st
 * @property {boolean} is_top_user
 * @property {boolean} is_random_trader
 * @property {string[]} initial_positions
 */

/**
 * 模型信息只暴露配置项与调用计数，不包含任何 API Key。
 * @typedef {Object} BenchmarkModelInfo
 * @property {string} path
 * @property {string | null} model_name
 * @property {string | null} base_url
 * @property {boolean} api_key_configured 只表示“是否配置”，不是凭证。
 * @property {number} timeout
 * @property {number} [calls] 仅成功记录带此字段。
 * @property {string[]} [errors] 仅成功记录带此字段。
 */

/**
 * @typedef {Object} BenchmarkStageTiming
 * @property {number} calls
 * @property {number} total_ms
 */

/**
 * 粗粒度分组；`agent_init` 与 `context_build` 不属于可测量的 stages。
 * @typedef {Object} BenchmarkGroupTiming
 * @property {number} calls
 * @property {number} total_ms
 */

/**
 * @typedef {Object} BenchmarkLlmCallDetail
 * @property {number} index 从 1 开始。
 * @property {string} caller 调用方方法名。
 * @property {string | null} model
 * @property {string} started_at
 * @property {string} finished_at
 * @property {number} duration_ms
 * @property {"ok" | "failed"} status
 * @property {string | null} error
 * @property {number | null} total_tokens
 */

/**
 * @typedef {Object} BenchmarkLlmTiming
 * @property {number} calls
 * @property {number} succeeded
 * @property {number} failed
 * @property {number} total_ms
 * @property {BenchmarkLlmCallDetail[]} calls_detail
 */

/**
 * 运行中或失败任务没有 timing。
 * @typedef {Object} BenchmarkTiming
 * @property {string} started_at
 * @property {string} finished_at
 * @property {number} total_ms Agent 决策总耗时，不等于任务 duration_ms。
 * @property {number} input_preparation_ms
 * @property {number} agent_init_ms
 * @property {number} decision_ms
 * @property {Record<string, BenchmarkStageTiming>} stages 8 个可测量阶段。
 * @property {Record<string, BenchmarkGroupTiming>} groups 含 agent_init、context_build（残差）。
 * @property {BenchmarkLlmTiming} llm
 * @property {number} llm_ms
 * @property {number} non_llm_ms
 * @property {number | null} llm_share_pct 相对 total_ms。
 */

/**
 * 探测结果原样保存；字段结构随 Agent 输出变化，前端不必逐项依赖。
 * @typedef {Object} BenchmarkTaskResult
 * @property {string} returned_user_id
 * @property {Object | null} decision
 * @property {Object | null} forum
 * @property {Object | null} post
 * @property {Object[] | null} conversation_history 可能很长，默认不要整段渲染。
 */

/**
 * @typedef {Object} BenchmarkTaskError
 * @property {string} type 异常类名。
 * @property {string} message
 * @property {string} traceback 可能包含路径，默认不要整段渲染。
 */

/**
 * GET /api/benchmark/tasks/{task_id} 的完整记录。
 * @typedef {Object} BenchmarkTaskDetail
 * @property {string} task_id
 * @property {string} kind 固定为 `single_agent_single_day`。
 * @property {BenchmarkTaskStatus} status
 * @property {string} created_at
 * @property {string} updated_at
 * @property {string | null} finished_at
 * @property {number | null} duration_ms 任务生命周期耗时。
 * @property {BenchmarkTaskRequest} request
 * @property {BenchmarkTaskUser | null} user
 * @property {string | null} strategy
 * @property {BenchmarkModelInfo | null} model
 * @property {BenchmarkTiming | null} timing
 * @property {BenchmarkTaskResult | null} result
 * @property {BenchmarkTaskError | null} error
 * @property {string | null} report_path
 */

// ---------------------------------------------------------------------------
// 单任务摘要
// ---------------------------------------------------------------------------

/**
 * @typedef {Object} BenchmarkSummaryLlm
 * @property {number | null} calls
 * @property {number | null} succeeded
 * @property {number | null} failed
 * @property {number | null} total_ms
 * @property {number | null} share_pct
 */

/**
 * @typedef {Object} BenchmarkStageShare
 * @property {number | null} calls
 * @property {number | null} total_ms
 * @property {number | null} share_of_decision_pct 分母固定为 decision_ms。
 * @property {"decision_ms"} share_basis
 * @property {false} residual
 */

/**
 * @typedef {Object} BenchmarkGroupShare
 * @property {number | null} calls
 * @property {number | null} total_ms
 * @property {number | null} share_pct
 * @property {"decision_ms" | "total_ms"} share_basis agent_init 使用 total_ms，其余使用 decision_ms。
 * @property {boolean} residual context_build 为 true（残差口径）。
 */

/**
 * GET /api/benchmark/tasks/{task_id}/summary。
 * 无 timing 时 metrics_available=false，所有指标为 null，stages/groups 为 `{}`。
 * @typedef {Object} BenchmarkTaskSummary
 * @property {string} task_id
 * @property {BenchmarkTaskStatus} status
 * @property {string} user_id
 * @property {string} date
 * @property {string | null} strategy
 * @property {string | null} model_name
 * @property {string} created_at
 * @property {string | null} finished_at
 * @property {number | null} duration_ms 任务生命周期耗时。
 * @property {string | null} report_path
 * @property {BenchmarkTaskError | null} error
 * @property {boolean} metrics_available
 * @property {number | null} total_ms
 * @property {number | null} decision_ms
 * @property {number | null} input_preparation_ms
 * @property {BenchmarkSummaryLlm | null} llm
 * @property {number | null} non_llm_ms
 * @property {Record<string, BenchmarkStageShare>} stages
 * @property {Record<string, BenchmarkGroupShare>} groups
 */

// ---------------------------------------------------------------------------
// 历史汇总
// ---------------------------------------------------------------------------

/**
 * @typedef {Object} BenchmarkSummaryQuery
 * @property {BenchmarkTaskStatus} [status]
 * @property {string} [user_id]
 * @property {string} [strategy]
 * @property {string} [model_name]
 */

/**
 * @typedef {Object} BenchmarkStatusCounts
 * @property {number} total
 * @property {number} running
 * @property {number} succeeded
 * @property {number} failed
 * @property {number} other 后端保留的兜底桶，正常为 0。
 */

/**
 * @typedef {Object} BenchmarkStats
 * @property {number | null} avg
 * @property {number | null} min
 * @property {number | null} max
 * @property {number | null} sum
 */

/**
 * 百分比统计没有 sum。
 * @typedef {Object} BenchmarkRangeStats
 * @property {number | null} avg
 * @property {number | null} min
 * @property {number | null} max
 */

/**
 * @typedef {Object} BenchmarkAggregateStage
 * @property {number} samples
 * @property {number | null} avg_ms
 * @property {number | null} min_ms
 * @property {number | null} max_ms
 */

/**
 * 只统计 succeeded 且带 timing 的任务。
 * @typedef {Object} BenchmarkPerformance
 * @property {number} sample_size
 * @property {number} excluded_succeeded_without_timing
 * @property {BenchmarkStats} total_ms
 * @property {BenchmarkStats} duration_ms 任务生命周期耗时。
 * @property {BenchmarkStats} decision_ms
 * @property {BenchmarkStats} llm_ms
 * @property {BenchmarkStats} non_llm_ms
 * @property {BenchmarkRangeStats} llm_share_pct
 * @property {{ sum: number, avg: number | null }} llm_calls
 * @property {number} llm_failed_calls
 * @property {Record<string, BenchmarkAggregateStage>} stages
 */

/**
 * GET /api/benchmark/summary。
 * @typedef {Object} BenchmarkHistorySummary
 * @property {BenchmarkStatusCounts} status_counts
 * @property {BenchmarkPerformance} performance
 */

// ---------------------------------------------------------------------------
// 多任务比较
// ---------------------------------------------------------------------------

/**
 * @typedef {Object} BenchmarkCompareStage
 * @property {number | null} calls
 * @property {number | null} total_ms
 * @property {number | null} share_of_decision_pct
 */

/**
 * @typedef {Object} BenchmarkCompareTask
 * @property {string} task_id
 * @property {BenchmarkTaskStatus} status
 * @property {string | null} user_id
 * @property {string | null} strategy
 * @property {string | null} model_name
 * @property {string | null} created_at
 * @property {boolean} metrics_available
 * @property {number | null} total_ms
 * @property {number | null} duration_ms 任务生命周期耗时。
 * @property {number | null} decision_ms
 * @property {BenchmarkSummaryLlm | null} llm
 * @property {number | null} non_llm_ms
 * @property {number | null} llm_calls
 * @property {number | null} llm_succeeded
 * @property {number | null} llm_failed
 * @property {Record<string, BenchmarkCompareStage | null>} stages 缺失阶段为 null，不能当作 0。
 * @property {string[]} missing_stages 该任务缺失的阶段名。
 * @property {string | null} error_message
 */

/**
 * GET /api/benchmark/compare。
 * @typedef {Object} BenchmarkCompareResult
 * @property {string[]} requested 去重后的请求顺序。
 * @property {string[]} missing 缺失的 task_id；成功响应中为空数组。
 * @property {string[]} stage_names 统一阶段顺序。
 * @property {null} missing_stage_value 固定为 null，提示“缺失不是 0”。
 * @property {BenchmarkCompareTask[]} tasks
 */

// ---------------------------------------------------------------------------
// 校准任务（任务 1–6 的后端接口）
//
// 约定：
// - `status`：configured（未开始）/ running / succeeded / failed。
// - `null` 一律表示后端没有值，展示层不能写成 0。
// - `duration_ms` 与 `agent_duration_ms` 是两种口径，不可混用。
// - warmup 与 concurrent 只有在用户点击并二次确认后才会执行真实 Agent。
// ---------------------------------------------------------------------------

/** @typedef {"configured" | "running" | "succeeded" | "failed"} CalibrationStatus */

/**
 * @typedef {Object} CalibrationModel
 * @property {string} kind
 * @property {string | null} api_type
 * @property {string | null} provider
 * @property {string | null} model_name
 * @property {string | null} base_url
 * @property {number | null} timeout
 * @property {boolean} api_key_configured 仅表示是否配置，不是凭证。
 * @property {string | null} fingerprint
 * @property {string | null} captured_at
 */

/**
 * 当前模型配置与历史快照的比对结果。
 * @typedef {Object} CalibrationModelStatus
 * @property {boolean} current_configured
 * @property {string | null} current_model_name
 * @property {boolean} matches
 * @property {string[]} changed_fields
 */

/**
 * @typedef {Object} CalibrationStrata
 * @property {string} key `strategy × user_type`
 * @property {string} strategy
 * @property {string} user_type
 * @property {boolean} recognized
 * @property {number} population_count
 * @property {number} population_ratio
 * @property {number} sample_count
 * @property {number} sample_ratio
 * @property {string[]} user_ids
 */

/**
 * @typedef {Object} CalibrationSampleSnapshot
 * @property {string} rule
 * @property {number} random_seed
 * @property {number} requested_count
 * @property {number} selected_count
 * @property {string[]} user_ids
 * @property {CalibrationStrata[]} strata
 * @property {{ strata: string[], agent_count: number, user_ids: string[], blank_fields: Record<string, number>, note: string }} unrecognized
 * @property {string} note
 */

/**
 * @typedef {Object} CalibrationPopulation
 * @property {string} database
 * @property {string} selection_rule
 * @property {number} requested_user_count
 * @property {number} selected_count
 * @property {number} available_count
 */

/**
 * 正式实验目标：run_id 与显式 user_count 二选一。
 * @typedef {Object} CalibrationFormalBaseline
 * @property {"run" | "explicit"} source
 * @property {string | null} run_id
 * @property {number} user_count
 * @property {number | null} max_workers
 * @property {"run" | "explicit" | "project_default"} max_workers_source
 */

/**
 * @typedef {Object} CalibrationWarmupAgent
 * @property {string} user_id
 * @property {"succeeded" | "failed"} status
 * @property {string | null} started_at
 * @property {string | null} ended_at
 * @property {number | null} duration_ms 生命周期耗时。
 * @property {number | null} agent_duration_ms Agent 决策耗时。
 * @property {number | null} llm_calls
 * @property {number | null} llm_failed_calls
 * @property {number | null} prompt_tokens
 * @property {number | null} completion_tokens
 * @property {number | null} total_tokens
 * @property {boolean | null} tokens_complete false 表示 Token 不完整，不能补 0。
 * @property {Object | null} decision
 * @property {{ type?: string, message?: string } | string | null} error
 */

/**
 * @typedef {Object} CalibrationExecutionProfile
 * @property {string} calibration_date
 * @property {boolean} is_first_day
 * @property {boolean} is_trading_day
 * @property {boolean} force_activate
 * @property {boolean} is_top_user
 * @property {boolean} is_random_trader
 * @property {boolean} news_enabled
 * @property {boolean} forum_enabled
 * @property {string} note
 */

/**
 * @typedef {Object} CalibrationWarmup
 * @property {CalibrationStatus} status
 * @property {number} attempt
 * @property {string | null} started_at
 * @property {string | null} finished_at
 * @property {number | null} planned_count
 * @property {number | null} executed_count
 * @property {number | null} success_count
 * @property {number | null} failure_count
 * @property {number | null} total_wall_time_ms
 * @property {number | null} preflight_ms
 * @property {{ mode: string, concurrency: number, isolated_subprocess: boolean, note: string }} execution
 * @property {CalibrationExecutionProfile} execution_profile
 * @property {{ model_name?: string | null, fingerprint?: string | null, api_key_configured?: boolean }} model
 * @property {{ path?: string, sha256_before?: string | null, sha256_after?: string | null, unchanged?: boolean | null }} source_database
 * @property {CalibrationWarmupAgent[]} agents
 * @property {{ count: number, min_ms: number, median_ms: number, mean_ms: number, max_ms: number } | null} duration_summary
 * @property {{ message?: string } | string | null} error
 */

/**
 * @typedef {Object} CalibrationConcurrentAgent
 * @property {string} user_id
 * @property {number} concurrency_level
 * @property {string | null} queued_at
 * @property {string | null} started_at
 * @property {string | null} finished_at
 * @property {number | null} duration_ms Agent 决策耗时。
 * @property {number | null} wall_duration_ms
 * @property {number | null} overhead_ms
 * @property {number | null} queue_wait_ms
 * @property {boolean} success
 * @property {string} status
 * @property {number | null} llm_call_count
 * @property {number | null} llm_failed_calls
 * @property {number | null} prompt_tokens
 * @property {number | null} completion_tokens
 * @property {number | null} total_tokens
 * @property {boolean | null} tokens_complete
 * @property {number | null} retry_count
 * @property {boolean | null} timeout
 * @property {boolean | null} rate_limited
 * @property {string | null} error_type
 * @property {string | null} error_message
 */

/**
 * @typedef {Object} CalibrationConcurrencyLevel
 * @property {number} concurrency_level
 * @property {CalibrationStatus} status
 * @property {number} planned_agents
 * @property {number} executed_agents
 * @property {number} success_agents
 * @property {number} failed_agents
 * @property {number} timeout_agents
 * @property {number} rate_limited_agents
 * @property {string | null} started_at
 * @property {string | null} finished_at
 * @property {number | null} total_wall_time_ms
 * @property {number | null} dispatch_ms
 * @property {number | null} mean_agent_duration_ms
 * @property {number | null} median_agent_duration_ms
 * @property {number | null} p90_agent_duration_ms
 * @property {boolean | null} p90_available
 * @property {number | null} total_llm_calls
 * @property {number | null} total_prompt_tokens
 * @property {number | null} total_completion_tokens
 * @property {number | null} total_tokens
 * @property {number | null} successful_throughput 成功 Agent 决策数/秒。
 * @property {number | null} max_actual_concurrency
 * @property {boolean | null} concurrency_match
 * @property {number | null} waves
 * @property {number | null} queued_agents
 * @property {number | null} max_queue_wait_ms
 * @property {number | null} mean_queue_wait_ms
 * @property {number | null} total_overhead_ms
 * @property {CalibrationConcurrentAgent[]} agents
 */

/**
 * @typedef {Object} CalibrationConcurrent
 * @property {string} version
 * @property {CalibrationStatus} status
 * @property {number} attempt
 * @property {string | null} created_at
 * @property {string | null} finished_at
 * @property {CalibrationExecutionProfile} execution_profile
 * @property {CalibrationModel} model
 * @property {string | null} model_fingerprint
 * @property {number | null} agent_count
 * @property {number[]} levels_planned
 * @property {string[]} sample_user_ids
 * @property {string[]} batch_user_ids
 * @property {string[]} excluded_warmup_user_ids
 * @property {CalibrationConcurrencyLevel[]} concurrency_levels
 * @property {string | null} source_db_hash_before
 * @property {string | null} source_db_hash_after
 * @property {boolean | null} source_db_unchanged
 * @property {boolean} stopped_early
 * @property {{ message?: string } | string | null} error
 * @property {{
 *   levels_requested: number[],
 *   levels_completed: number[],
 *   throughput_by_level: Array<{ concurrency_level: number, successful_throughput: number | null, total_wall_time_ms: number | null, success_agents: number, failed_agents: number }>,
 *   throughput_gain_pct: number | null,
 *   max_actual_concurrency: number | null,
 *   total_success_agents: number,
 *   total_failed_agents: number,
 *   total_timeout_agents: number,
 *   total_rate_limited_agents: number,
 *   all_agents_seed_unchanged: boolean | null,
 *   note: string,
 * } | null} summary
 */

/**
 * 校准任务记录（GET /api/benchmark/calibrations/{id}）。
 * @typedef {Object} CalibrationRecord
 * @property {string} calibration_id
 * @property {string} kind
 * @property {CalibrationStatus} status
 * @property {string} config_version
 * @property {string} created_at
 * @property {string} updated_at
 * @property {{ sample_count: number, concurrency: number, sampling_rule: string, random_seed: number, calibration_date: string }} config
 * @property {CalibrationModel} model
 * @property {CalibrationModelStatus} model_status
 * @property {CalibrationPopulation} population
 * @property {CalibrationSampleSnapshot} sample
 * @property {CalibrationFormalBaseline} formal_baseline
 * @property {CalibrationWarmup | null} warmup
 * @property {CalibrationWarmup[]} warmup_history
 * @property {CalibrationConcurrent | null} concurrent_calibration
 * @property {CalibrationConcurrent[]} concurrent_calibration_history
 * @property {string | null} error
 */

/**
 * @typedef {Object} CalibrationIntegrityIssue
 * @property {string} code
 * @property {string} scope
 * @property {string} message
 * @property {string} [user_id]
 * @property {number} [concurrency_level]
 * @property {string[]} [changed_fields]
 */

/**
 * @typedef {Object} CalibrationIntegrity
 * @property {boolean} valid 只代表数据完整性，不代表估算可靠性或路径适用性。
 * @property {string} checked_at
 * @property {CalibrationIntegrityIssue[]} errors
 * @property {CalibrationIntegrityIssue[]} warnings
 * @property {{ warmup: CalibrationStatus | null, concurrent: CalibrationStatus | null }} sections
 * @property {{ warmup_agents: number, concurrent_levels: number, concurrent_agents: number, agent_result_files: number }} counts
 * @property {string | null} model_fingerprint
 */

/**
 * GET /api/benchmark/calibrations/{id}/results（只读全量视图）。
 * @typedef {CalibrationRecord & {
 *   attempts: {
 *     warmup_current: { attempt: number | null, status: string | null, success_count: number | null, failure_count: number | null, started_at: string | null, finished_at: string | null } | null,
 *     warmup_history: Array<Object>,
 *     concurrent_current: Object | null,
 *     concurrent_history: Array<Object>,
 *   },
 *   artifacts: { agent_result_dir: string, agent_result_files: number },
 *   integrity: CalibrationIntegrity,
 *   read_only: true,
 *   note: string,
 * }} CalibrationResults */

/**
 * @typedef {Object} CalibrationEstimateDecision
 * @property {number} calendar_days
 * @property {number} trading_days
 * @property {number} non_trading_days
 * @property {number} user_count
 * @property {number} activate_prob
 * @property {number} trading_agent_days
 * @property {number} non_trading_agent_days
 * @property {number} daily_expected_decisions
 * @property {number} expected_total_decisions
 * @property {[number, number] | null} expected_range_95 null 表示激活概率为 0/1 的确定值。
 * @property {boolean} exact
 * @property {number} activated_non_trading_runs
 * @property {Record<string, string>} counting_basis
 */

/**
 * @typedef {Object} CalibrationEstimateDuration
 * @property {number | null} estimated_seconds Agent 决策阶段耗时；null 表示无法给出可靠耗时。
 * @property {number | null} estimated_hours
 * @property {number | null} throughput_used
 * @property {number | null} concurrency_level_used
 * @property {boolean} concurrency_matched
 * @property {number[]} measured_levels
 * @property {number} requested_concurrency
 * @property {number | null} [wall_time_source_ms]
 * @property {number | null} [success_agents_in_level]
 * @property {string} note
 */

/**
 * @typedef {Object} CalibrationEstimate
 * @property {string} version
 * @property {string} created_at
 * @property {string | null} updated_at
 * @property {string} estimate_id
 * @property {boolean} persisted
 * @property {{ calibration_id: string, model: CalibrationModel, model_fingerprint: string | null, integrity: { valid: boolean, errors: CalibrationIntegrityIssue[], warnings: CalibrationIntegrityIssue[] }, warmup: Object, concurrent: Object }} calibration
 * @property {{ source: { type: string, run_id: string | null, name?: string }, user_count: number, max_workers: number, activate_prob: number, prob_of_technical: number, start_date: string, end_date: string, calendar_days: number }} formal_config
 * @property {CalibrationEstimateDecision} decision_estimate
 * @property {CalibrationEstimateDuration} duration_estimate
 * @property {Array<{ concurrency_level: number, successful_throughput: number | null, total_wall_time_ms: number | null, success_agents: number, estimated_seconds: number | null, estimated_hours: number | null, comparable_with_formal: boolean, note: string | null }>} comparison_by_level
 * @property {{ level: "high" | "medium" | "low" | "unreliable", comparable: boolean, reasons: string[], measured_levels: number[], calibration_sample_agents?: number }} reliability
 * @property {{ calibration_profile: Record<string, boolean | null>, formal_differences: string[], technical_strategy_share: number | null, expected_random_trader_runs_upper_bound: number | null, top_user_note: string, probability_of_technical: number }} path_coverage
 * @property {string[]} excluded_costs
 * @property {string[]} notes
 */

// ---------------------------------------------------------------------------
// 错误结构
// ---------------------------------------------------------------------------

/**
 * FastAPI / Pydantic 的字段校验问题。
 * @typedef {Object} BenchmarkValidationIssue
 * @property {(string | number)[]} loc
 * @property {string} msg
 * @property {string} type
 */

/**
 * compare 404 时的嵌套 detail。
 * @typedef {Object} BenchmarkMissingDetail
 * @property {string} error
 * @property {string[]} missing
 */

/**
 * 后端错误响应体的可能形态。
 * @typedef {Object} BenchmarkApiErrorBody
 * @property {string} [error] 业务错误（422/503）。
 * @property {string | BenchmarkValidationIssue[] | BenchmarkMissingDetail} [detail]
 * @property {string} [code] 业务码，存在时原样保留。
 * @property {string[]} [missing] 少数实现的顶层缺失列表。
 */

export {};
