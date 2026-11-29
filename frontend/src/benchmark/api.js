/**
 * 性能评估模块的 API 封装。
 *
 * 约定：
 * - 全部使用相对路径 `/api/...`，由 Vite 代理转发到控制面（默认 127.0.0.1:8766）。
 * - 参数名与后端保持一致（snake_case），避免在调用层再做一次字段映射。
 * - 错误统一抛出 `BenchmarkApiError`，兼容后端的四种响应形态：
 *   `{"error": "..."}`、`{"detail": "..."}`、`{"detail": [{...}]}`、
 *   `{"detail": {"error": "...", "missing": [...]}}`。
 * - compare 的 404 会把 `missing` 数组保留在错误对象上，调用方可据此提示缺失任务。
 * - 不读取、不记录、不缓存任何模型凭证；任务详情只暴露 `api_key_configured` 布尔值。
 */

/** @typedef {import("./contracts.js").AgentSamplePreview} AgentSamplePreview */
/** @typedef {import("./contracts.js").BenchmarkTaskCreateRequest} BenchmarkTaskCreateRequest */
/** @typedef {import("./contracts.js").BenchmarkTaskCreateResponse} BenchmarkTaskCreateResponse */
/** @typedef {import("./contracts.js").BenchmarkTaskListQuery} BenchmarkTaskListQuery */
/** @typedef {import("./contracts.js").BenchmarkTaskList} BenchmarkTaskList */
/** @typedef {import("./contracts.js").BenchmarkTaskDetail} BenchmarkTaskDetail */
/** @typedef {import("./contracts.js").BenchmarkTaskSummary} BenchmarkTaskSummary */
/** @typedef {import("./contracts.js").BenchmarkSummaryQuery} BenchmarkSummaryQuery */
/** @typedef {import("./contracts.js").BenchmarkHistorySummary} BenchmarkHistorySummary */
/** @typedef {import("./contracts.js").BenchmarkCompareResult} BenchmarkCompareResult */
/** @typedef {import("./contracts.js").BenchmarkRequestOptions} BenchmarkRequestOptions */

const API_ROOT = "/api";

/**
 * 性能评估 API 的统一错误。
 *
 * - `status`：HTTP 状态码；网络不可达时为 0。
 * - `code`：后端可选的业务码（如 `code` 字段）。
 * - `missing`：compare 404 时的缺失 task_id 列表，其余情况为 null。
 * - `payload`：原始响应体，保留给调试或二次解析。
 */
export class BenchmarkApiError extends Error {
  /**
   * @param {string} message
   * @param {{ status?: number, code?: string | null, missing?: string[] | null, payload?: * }} [options]
   */
  constructor(message, { status = 0, code = null, missing = null, payload = null } = {}) {
    super(message);
    this.name = "BenchmarkApiError";
    this.status = status;
    this.code = code;
    this.missing = missing;
    this.payload = payload;
  }
}

/**
 * 把 URLSearchParams 的编码差异收拢到一处；空值不参与查询。
 * @param {Record<string, *>} params
 */
function buildQuery(params) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    search.set(key, String(value));
  }
  const query = search.toString();
  return query ? `?${query}` : "";
}

/** @param {Response} response */
async function readPayload(response) {
  if (response.status === 204) return null;
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    // 代理层或网关可能返回 HTML/纯文本，保留原文供错误提示使用。
    return text;
  }
}

/** @param {*} issue */
function describeIssue(issue) {
  if (typeof issue === "string") return issue;
  if (!issue || typeof issue !== "object") return "";
  const location = Array.isArray(issue.loc)
    ? issue.loc.filter((part) => !["body", "query", "path"].includes(part)).join(".")
    : "";
  const message = issue.msg || issue.message || "";
  if (!message) return "";
  return location ? `${location}：${message}` : String(message);
}

/** @param {*} detail */
function describeDetail(detail) {
  if (Array.isArray(detail)) {
    return detail.map(describeIssue).filter(Boolean).join("；");
  }
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object") {
    if (typeof detail.error === "string") return detail.error;
    if (typeof detail.message === "string") return detail.message;
  }
  return "";
}

/**
 * 将任意错误响应归一化。
 * @param {number} status
 * @param {*} payload
 */
function normalizeError(status, payload) {
  const body = payload && typeof payload === "object" ? payload : {};
  const message =
    (typeof body.error === "string" && body.error) ||
    describeDetail(body.detail) ||
    (typeof body.message === "string" && body.message) ||
    `请求失败（HTTP ${status}）`;

  /** @type {string[] | null} */
  let missing = null;
  if (Array.isArray(body.missing)) {
    missing = body.missing;
  } else if (body.detail && Array.isArray(body.detail.missing)) {
    missing = body.detail.missing;
  }

  return new BenchmarkApiError(message, {
    status,
    code: typeof body.code === "string" ? body.code : null,
    missing,
    payload: payload ?? null,
  });
}

/**
 * @param {string} path
 * @param {{ method?: string, body?: *, signal?: AbortSignal }} [options]
 */
async function request(path, { method = "GET", body, signal } = {}) {
  let response;
  try {
    response = await fetch(path, {
      method,
      signal,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (error) {
    // 调用方主动取消时保持原始 AbortError，避免被当成接口故障。
    if (error?.name === "AbortError") throw error;
    throw new BenchmarkApiError("无法连接后端服务，请确认控制面已启动", { status: 0 });
  }

  const payload = await readPayload(response);
  if (!response.ok) throw normalizeError(response.status, payload);
  return payload;
}

/**
 * Agent 样本预览：按 `user_id` 升序取前 N 个用户，不做随机抽样。
 *
 * @param {{ user_count?: number, signal?: AbortSignal }} [options]
 * @returns {Promise<AgentSamplePreview>}
 */
export function getAgentSamples({ user_count, signal } = {}) {
  return request(`${API_ROOT}/experiments/agent-samples${buildQuery({ user_count })}`, {
    signal,
  });
}

/**
 * 创建一个单 Agent 的单日测速任务。一次调用只创建一个任务。
 *
 * @param {BenchmarkTaskCreateRequest & BenchmarkRequestOptions} [payload]
 * @returns {Promise<BenchmarkTaskCreateResponse>}
 */
export function createBenchmarkTask({ user_id, date, user_count, debug, signal } = {}) {
  /** @type {Record<string, *>} */
  const body = { user_id };
  if (date !== undefined) body.date = date;
  if (user_count !== undefined) body.user_count = user_count;
  if (debug !== undefined) body.debug = debug;

  return request(`${API_ROOT}/benchmark/tasks`, { method: "POST", body, signal });
}

/**
 * 分页读取测速任务列表，按 `created_at` 倒序。
 *
 * @param {BenchmarkTaskListQuery & BenchmarkRequestOptions} [query]
 * @returns {Promise<BenchmarkTaskList>}
 */
export function listBenchmarkTasks({
  page,
  page_size,
  status,
  user_id,
  strategy,
  model_name,
  signal,
} = {}) {
  return request(
    `${API_ROOT}/benchmark/tasks${buildQuery({
      page,
      page_size,
      status,
      user_id,
      strategy,
      model_name,
    })}`,
    { signal },
  );
}

/**
 * 读取单个任务的完整记录。
 *
 * @param {string} task_id
 * @param {BenchmarkRequestOptions} [options]
 * @returns {Promise<BenchmarkTaskDetail>}
 */
export function getBenchmarkTask(task_id, { signal } = {}) {
  return request(`${API_ROOT}/benchmark/tasks/${encodeURIComponent(task_id)}`, { signal });
}

/**
 * 读取单个任务的性能摘要。
 *
 * @param {string} task_id
 * @param {BenchmarkRequestOptions} [options]
 * @returns {Promise<BenchmarkTaskSummary>}
 */
export function getBenchmarkTaskSummary(task_id, { signal } = {}) {
  return request(`${API_ROOT}/benchmark/tasks/${encodeURIComponent(task_id)}/summary`, {
    signal,
  });
}

/**
 * 历史测速汇总：状态计数覆盖全部记录，性能统计只纳入成功且带 timing 的任务。
 *
 * @param {BenchmarkSummaryQuery & BenchmarkRequestOptions} [query]
 * @returns {Promise<BenchmarkHistorySummary>}
 */
export function getBenchmarkSummary({ status, user_id, strategy, model_name, signal } = {}) {
  return request(
    `${API_ROOT}/benchmark/summary${buildQuery({ status, user_id, strategy, model_name })}`,
    { signal },
  );
}

/**
 * 多任务比较：`task_ids` 会去重，后端最多接受 20 个。
 *
 * 只要有一个 ID 不存在，后端返回 404，此时 `BenchmarkApiError.missing`
 * 会保留缺失的 ID 列表；缺失阶段在结果中为 `null`，调用方不要转成 0。
 *
 * @param {string[]} task_ids
 * @param {BenchmarkRequestOptions} [options]
 * @returns {Promise<BenchmarkCompareResult>}
 */
export function compareBenchmarkTasks(task_ids, { signal } = {}) {
  const value = (Array.isArray(task_ids) ? task_ids : []).filter(Boolean).join(",");
  return request(`${API_ROOT}/benchmark/compare${buildQuery({ task_ids: value })}`, { signal });
}

// ---------------------------------------------------------------------------
// 校准任务（配置快照 → 串行预热 → 并发校准 → 结果/完整性 → 耗时估算）
//
// 这些调用只读写后端已有的校准接口：创建、执行与估算的参数名与后端保持一致。
// 只有 warmup/concurrent 会执行真实 Agent，调用方必须先取得用户确认。
// ---------------------------------------------------------------------------

const CALIBRATION_ROOT = `${API_ROOT}/benchmark/calibrations`;

/** 过滤空值，避免把表单里的 "" 当成有效参数。 */
function compact(values) {
  /** @type {Record<string, *>} */
  const body = {};
  for (const [key, value] of Object.entries(values)) {
    if (value === undefined || value === null || value === "") continue;
    body[key] = value;
  }
  return body;
}

/**
 * 创建校准任务：只保存配置快照与样本名单，不执行 Agent、不调用模型。
 *
 * @param {{
 *   run_id?: string,
 *   formal_user_count?: number,
 *   formal_max_workers?: number,
 *   sample_count?: number,
 *   concurrency?: number,
 *   sampling_rule?: string,
 *   random_seed?: number,
 *   calibration_date?: string,
 *   signal?: AbortSignal,
 * }} [payload]
 */
export function createCalibration(payload = {}) {
  const { signal, ...values } = payload;
  return request(CALIBRATION_ROOT, {
    method: "POST",
    body: compact(values),
    signal,
  });
}

/**
 * 分页读取校准任务，按创建时间倒序。
 *
 * @param {{ page?: number, page_size?: number, signal?: AbortSignal }} [query]
 */
export function listCalibrations({ page, page_size, signal } = {}) {
  return request(`${CALIBRATION_ROOT}${buildQuery({ page, page_size })}`, { signal });
}

/** @param {string} calibration_id */
export function getCalibration(calibration_id, { signal } = {}) {
  return request(`${CALIBRATION_ROOT}/${encodeURIComponent(calibration_id)}`, {
    signal,
  });
}

/**
 * 串行预热：会执行 1–2 个真实 Agent，调用方必须先二次确认。
 *
 * @param {string} calibration_id
 * @param {{ agent_limit?: number, force?: boolean, signal?: AbortSignal }} [options]
 */
export function runCalibrationWarmup(calibration_id, { agent_limit, force, signal } = {}) {
  return request(`${CALIBRATION_ROOT}/${encodeURIComponent(calibration_id)}/warmup`, {
    method: "POST",
    body: compact({ agent_limit, force }),
    signal,
  });
}

/**
 * 受控并发校准：会按梯度执行真实 Agent，调用方必须先二次确认。
 *
 * @param {string} calibration_id
 * @param {{ agent_count?: number, levels?: number[], force?: boolean, signal?: AbortSignal }} [options]
 */
export function runCalibrationConcurrent(
  calibration_id,
  { agent_count, levels, force, signal } = {},
) {
  return request(
    `${CALIBRATION_ROOT}/${encodeURIComponent(calibration_id)}/concurrent`,
    { method: "POST", body: compact({ agent_count, levels, force }), signal },
  );
}

/** 只读结果视图：记录 + attempts + artifacts + integrity。 */
export function getCalibrationResults(calibration_id, { signal } = {}) {
  return request(`${CALIBRATION_ROOT}/${encodeURIComponent(calibration_id)}/results`, {
    signal,
  });
}

/** 只读完整性报告。 */
export function getCalibrationIntegrity(calibration_id, { signal } = {}) {
  return request(
    `${CALIBRATION_ROOT}/${encodeURIComponent(calibration_id)}/integrity`,
    { signal },
  );
}

/**
 * 生成耗时估算（GET，不落盘）。
 *
 * @param {string} calibration_id
 * @param {{
 *   run_id?: string,
 *   formal_user_count?: number,
 *   formal_max_workers?: number,
 *   activate_prob?: number,
 *   start_date?: string,
 *   end_date?: string,
 *   prob_of_technical?: number,
 *   signal?: AbortSignal,
 * }} [params]
 */
export function getCalibrationEstimate(calibration_id, params = {}) {
  const { signal, ...query } = params;
  return request(
    `${CALIBRATION_ROOT}/${encodeURIComponent(calibration_id)}/estimate${buildQuery(query)}`,
    { signal },
  );
}

/** 生成并保存一份估算文档（POST）。 */
export function persistCalibrationEstimate(calibration_id, params = {}) {
  const { signal, ...values } = params;
  return request(
    `${CALIBRATION_ROOT}/${encodeURIComponent(calibration_id)}/estimate`,
    { method: "POST", body: compact(values), signal },
  );
}

/** 读取该校准任务已保存的估算（按更新时间升序）。 */
export function listCalibrationEstimates(calibration_id, { signal } = {}) {
  return request(
    `${CALIBRATION_ROOT}/${encodeURIComponent(calibration_id)}/estimates`,
    { signal },
  );
}
