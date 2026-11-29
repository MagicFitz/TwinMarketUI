import assert from "node:assert/strict";
import test, { after } from "node:test";
import { rm } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

/**
 * 历史记录与多任务比较：mock 响应驱动真实组件渲染。
 * JSX 先由 esbuild 转译到 tests 目录下的临时文件，测试结束后删除。
 */

const frontendRoot = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const outfile = path.join(frontendRoot, "tests", ".benchmark-history-compare.bundle.mjs");

await build({
  stdin: {
    contents: [
      'export { BenchmarkHistoryView, fetchHistory } from "./src/benchmark/components/BenchmarkHistory.jsx";',
      'export { BenchmarkCompareView, fetchCompare } from "./src/benchmark/components/BenchmarkCompare.jsx";',
    ].join("\n"),
    resolveDir: frontendRoot,
    loader: "js",
  },
  bundle: true,
  format: "esm",
  platform: "node",
  jsx: "automatic",
  outfile,
  loader: { ".css": "empty" },
  external: [
    "react",
    "react-dom",
    "react/jsx-runtime",
    "react-dom/server",
    "@radix-ui/themes",
    "@radix-ui/react-icons",
  ],
  logLevel: "silent",
});

const { BenchmarkHistoryView, fetchHistory, BenchmarkCompareView, fetchCompare } = await import(
  `${pathToFileURL(outfile).href}?t=${Date.now()}`
);

after(() => rm(outfile, { force: true }));

const json = (body, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

function mockFetch(t, handler) {
  const original = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (input, init = {}) => {
    const url = String(input);
    calls.push({ method: (init.method || "GET").toUpperCase(), url });
    return handler({ url });
  };
  t.after(() => {
    globalThis.fetch = original;
  });
  return calls;
}

const render = (Component, props) =>
  renderToStaticMarkup(React.createElement(Component, props));

const buttonAttrs = (html, label) => {
  const match = html.match(new RegExp(`<button([^>]*)>${label}</button>`));
  assert.ok(match, `未找到按钮：${label}`);
  return match[1];
};

const row = (overrides = {}) => ({
  task_id: "t1",
  status: "succeeded",
  user_id: "u1",
  date: "2023-06-15",
  strategy: "fundamental",
  model_name: "gpt-test",
  created_at: "2026-11-25T10:00:00.000",
  finished_at: "2026-11-25T10:00:09.000",
  duration_ms: 8900.5,
  report_path: null,
  total_ms: 7000,
  llm_calls: 5,
  llm_failed: 0,
  error_message: null,
  ...overrides,
});

const LIST = {
  items: [
    row(),
    row({
      task_id: "t2",
      user_id: "u2",
      status: "failed",
      duration_ms: 500,
      total_ms: null,
      llm_calls: null,
      llm_failed: null,
      error_message: "ValueError: 上游模型返回异常",
    }),
    row({
      task_id: "t3",
      user_id: "u3",
      status: "running",
      duration_ms: null,
      total_ms: null,
      llm_calls: null,
      llm_failed: null,
    }),
  ],
  page: 1,
  page_size: 20,
  total: 45,
};

const SUMMARY = {
  status_counts: { total: 45, running: 1, succeeded: 40, failed: 4, other: 0 },
  performance: {
    sample_size: 40,
    excluded_succeeded_without_timing: 2,
    total_ms: { avg: 7000, min: 5000, max: 9000, sum: 280000 },
    duration_ms: { avg: 8900.5, min: 6000, max: 12000, sum: 356020 },
    decision_ms: { avg: 6700, min: 4800, max: 8500, sum: 268000 },
    llm_ms: { avg: 4000, min: 2000, max: 6000, sum: 160000 },
    non_llm_ms: { avg: 3000, min: 2000, max: 4000, sum: 120000 },
    llm_share_pct: { avg: 57.14, min: 40, max: 70 },
    llm_calls: { sum: 200, avg: 5 },
    llm_failed_calls: 3,
    stages: {
      perception: { samples: 40, avg_ms: 1000, min_ms: 800, max_ms: 1200 },
      belief_update: { samples: 38, avg_ms: 700, min_ms: 500, max_ms: 900 },
    },
  },
};

const COMPARE_TASK_1 = {
  task_id: "t1",
  status: "succeeded",
  user_id: "u1",
  strategy: "fundamental",
  model_name: "gpt-test",
  created_at: "2026-11-25T10:00:00.000",
  metrics_available: true,
  total_ms: 7000,
  duration_ms: 8900.5,
  decision_ms: 6700,
  llm: { calls: 5, succeeded: 4, failed: 1, total_ms: 4000, share_pct: 57.14 },
  non_llm_ms: 3000,
  llm_calls: 5,
  llm_succeeded: 4,
  llm_failed: 1,
  stages: {
    perception: { calls: 1, total_ms: 1000, share_of_decision_pct: 14.93 },
    belief_update: { calls: 1, total_ms: 700, share_of_decision_pct: 10.45 },
  },
  missing_stages: [],
  error_message: null,
};

const COMPARE_TASK_2 = {
  task_id: "t2",
  status: "failed",
  user_id: "u2",
  strategy: null,
  model_name: "gpt-test",
  created_at: "2026-11-25T10:05:00.000",
  metrics_available: false,
  total_ms: null,
  duration_ms: 500,
  decision_ms: null,
  llm: null,
  non_llm_ms: null,
  llm_calls: null,
  llm_succeeded: null,
  llm_failed: null,
  stages: { perception: null, belief_update: null },
  missing_stages: ["perception", "belief_update"],
  error_message: "ValueError: 上游模型返回异常",
};

const COMPARE = {
  requested: ["t1", "t2"],
  missing: [],
  stage_names: ["perception", "belief_update"],
  missing_stage_value: null,
  tasks: [COMPARE_TASK_1, COMPARE_TASK_2],
};

test("fetchHistory 使用分页与状态筛选参数，并读取历史汇总", async (t) => {
  const calls = mockFetch(t, ({ url }) => (url.includes("/summary") ? json(SUMMARY) : json(LIST)));

  const result = await fetchHistory({ page: 2, pageSize: 10, status: "failed" });

  assert.equal(result.list.total, 45);
  assert.equal(result.summary.performance.sample_size, 40);
  assert.equal(calls.length, 2);
  assert.match(calls[0].url, /\/api\/benchmark\/tasks\?page=2&page_size=10&status=failed/);
  assert.match(calls[1].url, /\/api\/benchmark\/summary$/);
});

test("fetchCompare 传递 task_ids，并保留后端返回的 missing", async (t) => {
  const calls = mockFetch(t, () => json(COMPARE));

  const result = await fetchCompare(["t1", "t2"]);
  assert.equal(result.tasks.length, 2);
  assert.match(calls[0].url, /task_ids=t1%2Ct2/);

  mockFetch(t, () =>
    json({ detail: { error: "任务不存在", missing: ["t9"] } }, 404),
  );
  await assert.rejects(fetchCompare(["t1", "t9"]), (reason) => {
    assert.equal(reason.status, 404);
    assert.deepEqual(reason.missing, ["t9"]);
    return true;
  });
});

test("历史列表正常加载：状态、耗时、分页信息正确", () => {
  const html = render(BenchmarkHistoryView, { list: LIST, summary: SUMMARY });

  assert.match(html, /历史测速记录/);
  assert.match(html, /t1/);
  assert.match(html, /u1/);
  assert.match(html, /2023-06-15/);
  assert.match(html, /成功/);
  assert.match(html, /失败/);
  assert.match(html, /运行中/);
  assert.match(html, /8,900.5 ms/);
  assert.match(html, /7,000 ms/);
  assert.match(html, /第 1 \/ 3 页 · 共 45 条/);
});

test("历史列表分页：首页/末页按钮禁用状态正确", () => {
  const first = render(BenchmarkHistoryView, { list: { ...LIST, page: 1 }, summary: SUMMARY });
  assert.match(buttonAttrs(first, "上一页"), /disabled/);
  assert.doesNotMatch(buttonAttrs(first, "下一页"), /disabled/);

  const last = render(BenchmarkHistoryView, {
    list: { ...LIST, page: 3 },
    summary: SUMMARY,
    page: 3,
  });
  assert.doesNotMatch(buttonAttrs(last, "上一页"), /disabled/);
  assert.match(buttonAttrs(last, "下一页"), /disabled/);
});

test("状态筛选：提供全部/运行中/成功/失败选项", () => {
  const html = render(BenchmarkHistoryView, { list: LIST, summary: SUMMARY, status: "failed" });

  assert.match(html, /全部/);
  assert.match(html, /运行中/);
  assert.match(html, /成功/);
  assert.match(html, /失败/);
});

test("历史汇总展示后端指标与阶段统计", () => {
  const html = render(BenchmarkHistoryView, { list: LIST, summary: SUMMARY });

  assert.match(html, /性能统计样本/);
  assert.match(html, /平均任务耗时/);
  assert.match(html, /平均探测耗时/);
  assert.match(html, /平均决策耗时/);
  assert.match(html, /LLM 平均占比/);
  assert.match(html, /57.14%/);
  assert.match(html, /感知/);
  assert.match(html, /1,000 ms/);
  assert.match(html, /另有 2 个成功任务没有 timing/);
});

test("历史为空、加载中、加载失败状态", () => {
  assert.match(
    render(BenchmarkHistoryView, { list: { ...LIST, items: [], total: 0 }, summary: SUMMARY }),
    /暂无历史测速记录/,
  );
  assert.match(render(BenchmarkHistoryView, { list: null, summary: null, loading: true }), /读取中/);
  const failed = render(BenchmarkHistoryView, {
    list: null,
    summary: null,
    error: "无法连接后端服务",
    onRetry: () => {},
  });
  assert.match(failed, /无法连接后端服务/);
  assert.match(buttonAttrs(failed, "重试"), /./);
});

test("只选一个任务时不能发起比较", () => {
  const html = render(BenchmarkHistoryView, {
    list: LIST,
    summary: SUMMARY,
    compareIds: ["t1"],
    onCompare: () => {},
  });

  assert.match(html, /至少选择两个任务才能比较/);
  assert.match(buttonAttrs(html, "比较所选（1）"), /disabled/);
});

test("选择两个及以上任务时可以发起比较", () => {
  const html = render(BenchmarkHistoryView, {
    list: LIST,
    summary: SUMMARY,
    compareIds: ["t1", "t2"],
    onCompare: () => {},
  });

  assert.doesNotMatch(buttonAttrs(html, "比较所选（2）"), /disabled/);
  assert.doesNotMatch(html, /至少选择两个任务才能比较/);
});

test("跨页选择展示已选数量与 task_id 摘要", () => {
  const html = render(BenchmarkHistoryView, {
    list: LIST,
    summary: SUMMARY,
    compareIds: ["t1", "t2"],
  });

  assert.match(html, /已选 2 个任务（跨页保留）/);
  assert.match(html, /t1、t2/);
});

test("比较结果正常展示：概览与阶段对齐", () => {
  const html = render(BenchmarkCompareView, {
    taskIds: ["t1", "t2"],
    result: COMPARE,
  });

  assert.match(html, /多任务比较/);
  assert.match(html, /任务耗时/);
  assert.match(html, /探测总耗时/);
  assert.match(html, /决策耗时/);
  assert.match(html, /8,900.5 ms/);
  assert.match(html, /7,000 ms/);
  assert.match(html, /1,000 ms \/ 14.93%/);
  assert.match(html, /阶段耗时对比/);
  assert.match(html, /感知/);
});

test("比较结果缺失值显示 —，不补 0", () => {
  const html = render(BenchmarkCompareView, { taskIds: ["t1", "t2"], result: COMPARE });

  assert.match(html, /部分任务没有 timing 数据/);
  assert.match(html, /perception、belief_update/);
  assert.match(html, /不视为 0/);
  assert.doesNotMatch(html, />0 ms</);
  assert.doesNotMatch(html, />0%</);
});

test("比较失败：展示错误与重试入口", () => {
  const html = render(BenchmarkCompareView, {
    taskIds: ["t1", "t2"],
    result: null,
    error: "任务不存在",
    onRetry: () => {},
  });

  assert.match(html, /任务不存在/);
  assert.match(buttonAttrs(html, "重试"), /./);
});

test("少于两个任务时比较组件提示且不展示结果", () => {
  const html = render(BenchmarkCompareView, { taskIds: ["t1"], result: COMPARE });

  assert.match(html, /至少选择两个任务才能比较/);
  assert.doesNotMatch(html, /阶段耗时对比/);
});

test("任务状态与前端异常状态映射清晰区分", () => {
  const list = {
    ...LIST,
    items: [
      row({ task_id: "t9", status: "monitoring_lost", total_ms: 7000 }),
      row({ task_id: "t8", status: "create_unknown", total_ms: null }),
    ],
    total: 2,
  };
  const html = render(BenchmarkHistoryView, { list, summary: null });

  assert.match(html, /监控中断/);
  assert.match(html, /创建结果未知/);
});

test("不展示敏感凭证", () => {
  const list = {
    ...LIST,
    items: [row({ api_key: "sk-secret-history", secret: "secret-history" })],
    total: 1,
  };
  const history = render(BenchmarkHistoryView, { list, summary: null });
  assert.doesNotMatch(history, /sk-secret-history/);
  assert.doesNotMatch(history, /secret-history/);

  const compare = render(BenchmarkCompareView, {
    taskIds: ["t1", "t2"],
    result: {
      ...COMPARE,
      tasks: [{ ...COMPARE_TASK_1, api_key: "sk-secret-compare" }, COMPARE_TASK_2],
    },
  });
  assert.doesNotMatch(compare, /sk-secret-compare/);
});
