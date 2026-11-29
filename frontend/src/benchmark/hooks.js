import { useEffect, useRef, useState } from "react";
import { BenchmarkApiError, createBenchmarkTask, getBenchmarkTask } from "./api.js";

/** @typedef {import("./contracts.js").BenchmarkTaskDetail} BenchmarkTaskDetail */
/** @typedef {import("./contracts.js").BenchmarkTaskStatus} BenchmarkTaskStatus */

/** 性能评估固定使用后端默认日期，不跟随新建实验表单。 */
export const BENCHMARK_DEFAULT_DATE = "2023-06-15";
/** 轮询间隔：1200ms，处于建议的 1200–1500ms 区间。 */
export const BENCHMARK_POLL_INTERVAL = 1200;
/** 连续查询失败达到该次数后暂停队列，避免把“查不到”误当成“已结束”。 */
const MAX_POLL_FAILURES = 3;

const MONITORING_LOST_MESSAGE =
  "连续查询失败，前端暂时无法确认后端任务是否结束；后端任务可能仍在运行。";

/**
 * 队列整体状态。
 * - `stopping`：已请求停止后续调度，但当前任务仍在运行。
 * - `stopped`：当前任务结束后不再创建新任务。
 * - `monitoring_lost`：任务已提交但连续查询失败，前端无法确认终态，调度暂停。
 * - `create_unknown`：POST 结果不确定（网络中断/5xx 等），无法确认后端是否已创建任务，调度暂停。
 * - `failed`：队列自身异常终止（任务级失败不会进入此状态）。
 * @typedef {"idle" | "running" | "stopping" | "completed" | "stopped" | "monitoring_lost" | "create_unknown" | "failed"} BenchmarkQueueStatus
 */

/**
 * 单个队列项状态。
 * - `create_failed`：后端明确拒绝（4xx），确定未创建。
 * - `create_unknown`：POST 结果不确定，后端可能已创建任务。
 * - `monitoring_lost`：任务已提交但前端暂时无法确认终态。
 * @typedef {"pending" | "creating" | "running" | "succeeded" | "failed" | "create_failed" | "create_unknown" | "monitoring_lost"} BenchmarkQueueItemStatus
 */

/**
 * @typedef {Object} BenchmarkQueueItem
 * @property {string} user_id
 * @property {BenchmarkQueueItemStatus} status
 * @property {string | null} task_id
 * @property {BenchmarkTaskDetail | null} detail 最后一次确认的任务详情（可为 running）。
 * @property {string | null} error
 */

const isAbort = (reason) => reason?.name === "AbortError";
const messageOf = (reason, fallback) =>
  reason instanceof Error && reason.message ? reason.message : fallback;
/**
 * 408（请求超时）与 499（客户端提前断开）虽属 4xx，但无法证明服务端未受理，
 * 因此按“结果不确定”处理。
 */
const AMBIGUOUS_4XX = new Set([408, 499]);
/** 明确的业务拒绝（4xx）可确认任务未被创建；其余结果一律视为不确定。 */
const isDefiniteRejection = (reason) =>
  reason instanceof BenchmarkApiError &&
  reason.status >= 400 &&
  reason.status < 500 &&
  !AMBIGUOUS_4XX.has(reason.status);

/**
 * 可被 AbortSignal 中断的等待。
 * @param {number} ms
 * @param {AbortSignal} [signal]
 */
function sleep(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }
    const onAbort = () => {
      clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

/**
 * 轮询直到任务进入终态。
 * 连续失败达到上限时返回 `lost`，并带上最后一次成功读取的详情（可能是 running）。
 *
 * @param {string} task_id
 * @param {{ pollInterval: number, signal?: AbortSignal }} options
 * @returns {Promise<
 *   { outcome: "terminal", detail: BenchmarkTaskDetail } |
 *   { outcome: "lost", error: *, detail: BenchmarkTaskDetail | null }
 * >}
 */
async function waitForTask(task_id, { pollInterval, signal }) {
  let failures = 0;
  let lastDetail = null;
  for (;;) {
    try {
      const detail = await getBenchmarkTask(task_id, { signal });
      failures = 0;
      lastDetail = detail;
      if (detail.status !== "running") return { outcome: "terminal", detail };
    } catch (reason) {
      if (isAbort(reason)) throw reason;
      failures += 1;
      if (failures >= MAX_POLL_FAILURES) {
        return { outcome: "lost", error: reason, detail: lastDetail };
      }
      await sleep(pollInterval, signal);
      continue;
    }
    await sleep(pollInterval, signal);
  }
}

/**
 * 串行执行一组 Agent 的测速任务（框架无关，便于用 mock API 验证状态流转）。
 *
 * 规则：
 * - 一次只创建一个任务；上一任务进入 succeeded/failed 后才创建下一个。
 * - 任务失败或明确的 4xx 创建失败只记录，不阻断后续任务。
 * - 查询连续失败或 POST 结果不确定时立即暂停，返回 `monitoring_lost` / `create_unknown`，
 *   不会创建下一个任务。
 * - `shouldStop()` 只在创建下一个任务前检查；已提交任务继续轮询到终态。
 * - `signal` 中断只停止前端循环与轮询，不代表后端任务被取消。
 *
 * 恢复：传入上次的 `items`、暂停项所在 `startIndex` 且 `resume=true`，
 * 会直接复用该项的 `task_id` 重新查询，确认终态后才继续后续任务。
 *
 * @param {{
 *   user_ids?: string[],
 *   items?: BenchmarkQueueItem[],
 *   startIndex?: number,
 *   resume?: boolean,
 *   user_count?: number,
 *   date?: string,
 *   debug?: boolean,
 *   pollInterval?: number,
 *   signal?: AbortSignal,
 *   shouldStop?: () => boolean,
 *   onItem?: (index: number, item: BenchmarkQueueItem) => void,
 *   onStatus?: (status: BenchmarkQueueStatus) => void,
 * }} options
 * @returns {Promise<"completed" | "stopped" | "aborted" | "monitoring_lost" | "create_unknown">}
 */
export async function runBenchmarkQueue({
  user_ids,
  items: providedItems,
  startIndex = 0,
  resume = false,
  user_count,
  date = BENCHMARK_DEFAULT_DATE,
  debug = false,
  pollInterval = BENCHMARK_POLL_INTERVAL,
  signal,
  shouldStop = () => false,
  onItem = () => {},
  onStatus = () => {},
} = {}) {
  /** @type {BenchmarkQueueItem[]} */
  const items = providedItems
    ? providedItems.map((item) => ({ ...item }))
    : (user_ids || []).map((user_id) => ({
        user_id,
        status: "pending",
        task_id: null,
        detail: null,
        error: null,
      }));

  const update = (index, patch) => {
    items[index] = { ...items[index], ...patch };
    onItem(index, items[index]);
  };

  for (let index = startIndex; index < items.length; index += 1) {
    if (signal?.aborted) return "aborted";

    const resuming = resume && index === startIndex;
    // 已提交的暂停项不参与停止检查，先恢复监控到终态。
    if (!resuming && shouldStop()) {
      onStatus("stopped");
      return "stopped";
    }

    if (resuming) {
      if (!items[index].task_id) {
        update(index, {
          status: "create_unknown",
          error: "缺少 task_id，无法恢复监控",
        });
        onStatus("create_unknown");
        return "create_unknown";
      }
      update(index, { status: "running", error: null });
    } else {
      update(index, { status: "creating", error: null });

      let created;
      try {
        created = await createBenchmarkTask({
          user_id: items[index].user_id,
          date,
          user_count,
          debug,
          signal,
        });
      } catch (reason) {
        if (isAbort(reason)) return "aborted";

        if (isDefiniteRejection(reason)) {
          update(index, {
            status: "create_failed",
            error: messageOf(reason, "创建测速任务失败"),
          });
          continue;
        }

        update(index, {
          status: "create_unknown",
          error: `无法确认任务是否已创建：${messageOf(reason, "创建请求失败")}`,
        });
        onStatus("create_unknown");
        return "create_unknown";
      }

      update(index, { status: "running", task_id: created.task_id, error: null });
    }

    let result;
    try {
      result = await waitForTask(items[index].task_id, { pollInterval, signal });
    } catch (reason) {
      if (isAbort(reason)) return "aborted";
      throw reason;
    }

    if (result.outcome === "lost") {
      update(index, {
        status: "monitoring_lost",
        detail: result.detail,
        error: `${MONITORING_LOST_MESSAGE}（${messageOf(result.error, "查询失败")}）`,
      });
      onStatus("monitoring_lost");
      return "monitoring_lost";
    }

    update(index, {
      status: result.detail.status,
      detail: result.detail,
      error: result.detail.status === "failed" ? result.detail.error?.message || "任务失败" : null,
    });

    resume = false;
  }

  onStatus("completed");
  return "completed";
}

/**
 * 测速队列 Hook。
 *
 * 启动时固定 Agent 快照（user_id 字符串数组）与 user_count；运行期间父组件传入的
 * 样本变化不会影响本次队列。停止只阻止创建后续任务，已提交任务继续运行到终态。
 * 监控中断或创建结果未知时队列暂停，`start` 不会再创建任务；监控中断可通过
 * `resume()` 使用已有 task_id 重新确认状态后继续。
 *
 * @param {{
 *   agents?: Array<{ user_id: string }>,
 *   userCount?: number,
 *   date?: string,
 *   debug?: boolean,
 *   pollInterval?: number,
 * }} [options]
 */
export function useBenchmarkQueue({
  agents = [],
  userCount,
  date = BENCHMARK_DEFAULT_DATE,
  debug = false,
  pollInterval = BENCHMARK_POLL_INTERVAL,
} = {}) {
  const [status, setStatus] = useState("idle");
  const [items, setItems] = useState(/** @type {BenchmarkQueueItem[]} */ ([]));
  const [error, setError] = useState("");
  const statusRef = useRef("idle");
  const stopRef = useRef(false);
  const aliveRef = useRef(true);
  const controllerRef = useRef(null);
  const configRef = useRef(null);
  const itemsRef = useRef(/** @type {BenchmarkQueueItem[]} */ ([]));

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
      // 只清理前端轮询；后端任务不会被取消。
      controllerRef.current?.abort();
    };
  }, []);

  const changeStatus = (next) => {
    statusRef.current = next;
    if (aliveRef.current) setStatus(next);
  };

  const applyItem = (index, item) => {
    const next = itemsRef.current.map((value, i) => (i === index ? item : value));
    itemsRef.current = next;
    setItems(next);
  };

  const launch = ({ startIndex = 0, resume = false, queueItems }) => {
    const config = configRef.current;
    if (!config) return;

    const controller = new AbortController();
    controllerRef.current?.abort();
    controllerRef.current = controller;

    runBenchmarkQueue({
      items: queueItems,
      startIndex,
      resume,
      user_count: config.user_count,
      date: config.date,
      debug: config.debug,
      pollInterval: config.pollInterval,
      signal: controller.signal,
      shouldStop: () => stopRef.current,
      onItem: (index, item) => {
        if (!aliveRef.current) return;
        applyItem(index, item);
      },
      onStatus: (next) => {
        if (!aliveRef.current) return;
        changeStatus(next);
      },
    }).catch((reason) => {
      if (!aliveRef.current || isAbort(reason)) return;
      setError(messageOf(reason, "测速队列异常终止"));
      changeStatus("failed");
    });
  };

  const start = () => {
    const current = statusRef.current;
    // 运行中、停止中、暂停态都不允许重新启动，避免绕过串行约束。
    if (current !== "idle" && current !== "completed" && current !== "stopped" && current !== "failed") {
      return;
    }

    const user_ids = (agents || [])
      .map((agent) => String(agent?.user_id ?? ""))
      .filter(Boolean);
    if (user_ids.length === 0) {
      setError("没有可测速的 Agent 样本");
      return;
    }

    const requested = Number(userCount);
    const user_count =
      Number.isInteger(requested) && requested > 0 ? requested : user_ids.length;

    controllerRef.current?.abort();
    stopRef.current = false;
    setError("");

    const initial = user_ids.map((user_id) => ({
      user_id,
      status: "pending",
      task_id: null,
      detail: null,
      error: null,
    }));

    configRef.current = { user_count, date, debug, pollInterval };
    itemsRef.current = initial;
    setItems(initial);
    changeStatus("running");
    launch({ queueItems: initial, startIndex: 0, resume: false });
  };

  const stop = () => {
    if (statusRef.current !== "running") return;
    stopRef.current = true;
    changeStatus("stopping");
  };

  const resume = () => {
    if (statusRef.current !== "monitoring_lost") return;

    const index = itemsRef.current.findIndex(
      (item) => item.status === "monitoring_lost" && item.task_id,
    );
    if (index === -1) {
      setError("找不到可恢复的测速任务");
      return;
    }

    setError("");
    changeStatus("running");
    launch({ queueItems: itemsRef.current, startIndex: index, resume: true });
  };

  const currentIndex = items.findIndex(
    (item) => item.status === "creating" || item.status === "running",
  );
  const isPaused = status === "monitoring_lost" || status === "create_unknown";

  return {
    status,
    items,
    error,
    currentIndex: currentIndex === -1 ? null : currentIndex,
    isActive: status === "running" || status === "stopping" || isPaused,
    isPaused,
    start,
    stop,
    resume,
  };
}
