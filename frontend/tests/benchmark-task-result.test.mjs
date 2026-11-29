import assert from "node:assert/strict";
import test, { after } from "node:test";
import { rm } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

/**
 * 单任务结果组件测试：mock 响应驱动真实组件渲染，不发起真实请求。
 * JSX 先由 esbuild 转译到 tests 目录下的临时文件，测试结束后删除。
 */

const frontendRoot = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const outfile = path.join(frontendRoot, "tests", ".benchmark-task-result.bundle.mjs");

await build({
  stdin: {
    contents:
      'export { BenchmarkTaskResultView, fetchTaskResult } from "./src/benchmark/components/BenchmarkTaskResult.jsx";',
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

const { BenchmarkTaskResultView, fetchTaskResult } = await import(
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
    const method = (init.method || "GET").toUpperCase();
    calls.push({ method, url });
    return handler({ method, url });
  };
  t.after(() => {
    globalThis.fetch = original;
  });
  return calls;
}

const render = (props) => renderToStaticMarkup(React.createElement(BenchmarkTaskResultView, props));

const STAGES = {
  perception: { calls: 1, total_ms: 1000, share_of_decision_pct: 14.93, share_basis: "decision_ms", residual: false },
  context_retrieval: { calls: 1, total_ms: 800, share_of_decision_pct: 11.94, share_basis: "decision_ms", residual: false },
  belief_update: { calls: 1, total_ms: 700, share_of_decision_pct: 10.45, share_basis: "decision_ms", residual: false },
  stock_selection: { calls: 1, total_ms: 900, share_of_decision_pct: 13.43, share_basis: "decision_ms", residual: false },
  data_collection: { calls: 1, total_ms: 600, share_of_decision_pct: 8.96, share_basis: "decision_ms", residual: false },
  final_decision: { calls: 1, total_ms: 1100, share_of_decision_pct: 16.42, share_basis: "decision_ms", residual: false },
  decision_processing: { calls: 1, total_ms: 300, share_of_decision_pct: 4.48, share_basis: "decision_ms", residual: false },
  post_interaction: { calls: 1, total_ms: 200, share_of_decision_pct: 2.99, share_basis: "decision_ms", residual: false },
};

const GROUPS = {
  agent_init: { calls: 1, total_ms: 200, share_pct: 2.86, share_basis: "total_ms", residual: false },
  context_build: { calls: 1, total_ms: 1200, share_pct: 17.91, share_basis: "decision_ms", residual: true },
  analysis_and_decision: { calls: 5, total_ms: 4100, share_pct: 61.19, share_basis: "decision_ms", residual: false },
  decision_processing: { calls: 1, total_ms: 300, share_pct: 4.48, share_basis: "decision_ms", residual: false },
  post_interaction: { calls: 1, total_ms: 200, share_pct: 2.99, share_basis: "decision_ms", residual: false },
  perception: { calls: 1, total_ms: 1000, share_pct: 14.93, share_basis: "decision_ms", residual: false },
};

const DETAIL = {
  task_id: "t1",
  kind: "single_agent_single_day",
  status: "succeeded",
  created_at: "2026-11-25T10:00:00.000",
  updated_at: "2026-11-25T10:00:09.000",
  finished_at: "2026-11-25T10:00:09.000",
  duration_ms: 8900.5,
  request: { user_id: "u1", date: "2023-06-15", user_count: 10, debug: false, config_path: "/srv/api.yaml" },
  user: null,
  strategy: "fundamental",
  model: {
    path: "/srv/api.yaml",
    model_name: "gpt-test",
    base_url: "https://api.example.com/v1",
    api_key_configured: true,
    timeout: 120,
    calls: 5,
    errors: [],
  },
  timing: {
    started_at: "2026-11-25T10:00:01.000",
    finished_at: "2026-11-25T10:00:08.000",
    total_ms: 7000,
    input_preparation_ms: 100,
    agent_init_ms: 200,
    decision_ms: 6700,
    stages: STAGES,
    groups: GROUPS,
    llm: {
      calls: 5,
      succeeded: 4,
      failed: 1,
      total_ms: 4000,
      calls_detail: [
        { index: 1, total_tokens: 100 },
        { index: 2, total_tokens: null },
        { index: 3, total_tokens: 250 },
      ],
    },
    llm_ms: 4000,
    non_llm_ms: 3000,
    llm_share_pct: 57.14,
  },
  result: { returned_user_id: "u1", decision: null, forum: null, post: null, conversation_history: null },
  error: null,
  report_path: "/runs/t1.json",
};

const SUMMARY = {
  task_id: "t1",
  status: "succeeded",
  user_id: "u1",
  date: "2023-06-15",
  strategy: "fundamental",
  model_name: "gpt-test",
  created_at: "2026-11-25T10:00:00.000",
  finished_at: "2026-11-25T10:00:09.000",
  duration_ms: 8900.5,
  report_path: "/runs/t1.json",
  error: null,
  metrics_available: true,
  total_ms: 7000,
  decision_ms: 6700,
  input_preparation_ms: 100,
  llm: { calls: 5, succeeded: 4, failed: 1, total_ms: 4000, share_pct: 57.14 },
  non_llm_ms: 3000,
  stages: STAGES,
  groups: GROUPS,
};

test("fetchTaskResult 同时读取详情与摘要", async (t) => {
  const calls = mockFetch(t, ({ url }) =>
    url.endsWith("/summary") ? json(SUMMARY) : json(DETAIL),
  );

  const result = await fetchTaskResult("t1");

  assert.equal(result.detail.task_id, "t1");
  assert.equal(result.summary.metrics_available, true);
  assert.deepEqual(
    calls.map((call) => call.url),
    ["/api/benchmark/tasks/t1", "/api/benchmark/tasks/t1/summary"],
  );
});

test("fetchTaskResult 在接口失败时向上抛错", async (t) => {
  mockFetch(t, ({ url }) => (url.endsWith("/summary") ? json(SUMMARY) : json({ error: "任务不存在" }, 404)));

  await assert.rejects(fetchTaskResult("t1"), (reason) => {
    assert.equal(reason.status, 404);
    assert.match(reason.message, /任务不存在/);
    return true;
  });
});

test("成功任务且 timing 完整：展示核心指标、阶段、分组与模型", () => {
  const html = render({ detail: DETAIL, summary: SUMMARY });

  assert.match(html, /单任务结果/);
  assert.match(html, /u1/);
  assert.match(html, /t1/);
  assert.match(html, /成功/);
  assert.match(html, /gpt-test/);
  assert.match(html, /8,900.5 ms/);
  assert.match(html, /7,000 ms/);
  assert.match(html, /6,700 ms/);
  assert.match(html, /阶段耗时/);
  assert.match(html, /信念更新/);
  assert.match(html, /14.93%/);
  assert.match(html, /时间构成分组/);
  assert.match(html, /2.86%/);
  // Token 合计 = 100 + 250
  assert.match(html, />350</);
});

test("成功任务但部分字段缺失：缺失显示 —，不补 0", () => {
  const partialStages = { ...STAGES };
  delete partialStages.belief_update;
  const partialGroups = { ...GROUPS };
  delete partialGroups.context_build;

  const summary = {
    ...SUMMARY,
    decision_ms: null,
    stages: partialStages,
    groups: partialGroups,
    total_ms: 7000,
  };

  const html = render({ detail: DETAIL, summary });

  assert.match(html, /信念更新/);
  assert.match(html, /上下文构建/); // 固定行仍展示，值为 —
  assert.match(html, /残差/);
  assert.match(html, /7,000 ms/);

  // 缺失的阶段与分组行以 “—” 呈现，而不是 0。
  const beliefRow = html.split("信念更新")[1]?.split("</tr>")[0] || "";
  const contextRow = html.split("上下文构建")[1]?.split("</tr>")[0] || "";
  assert.match(beliefRow, /—/);
  assert.match(contextRow, /—/);
});

test("任务失败：展示错误并折叠堆栈，不展示性能指标", () => {
  const longMessage = `ValueError: ${"上游模型返回异常；".repeat(40)}`;
  const detail = {
    ...DETAIL,
    status: "failed",
    duration_ms: 500,
    timing: null,
    error: { type: "ValueError", message: longMessage, traceback: "Traceback (most recent call last):\n  ..." },
  };
  const summary = {
    ...SUMMARY,
    status: "failed",
    metrics_available: false,
    total_ms: null,
    decision_ms: null,
    input_preparation_ms: null,
    llm: null,
    non_llm_ms: null,
    stages: {},
    groups: {},
    error: detail.error,
  };

  const html = render({ detail, summary });

  assert.match(html, /失败/);
  assert.match(html, /上游模型返回异常/);
  assert.match(html, /查看完整错误与堆栈/);
  assert.match(html, /Traceback/);
  assert.doesNotMatch(html, /阶段耗时/);
  assert.doesNotMatch(html, /Agent 决策耗时/);
});

test("任务仍在运行：提示尚未完成，不展示伪造结果", () => {
  const detail = { ...DETAIL, status: "running", duration_ms: null, timing: null, model: null, error: null };
  const summary = {
    ...SUMMARY,
    status: "running",
    metrics_available: false,
    total_ms: null,
    decision_ms: null,
    input_preparation_ms: null,
    llm: null,
    non_llm_ms: null,
    stages: {},
    groups: {},
  };

  const html = render({ detail, summary, onRetry: () => {} });

  assert.match(html, /仍在运行/);
  assert.match(html, /刷新/);
  assert.doesNotMatch(html, /阶段耗时/);
  assert.doesNotMatch(html, /Agent 决策耗时/);
});

test("成功但没有 timing：明确提示不可用，不显示 0 值", () => {
  const detail = { ...DETAIL, timing: null };
  const summary = {
    ...SUMMARY,
    metrics_available: false,
    total_ms: null,
    decision_ms: null,
    input_preparation_ms: null,
    llm: null,
    non_llm_ms: null,
    stages: {},
    groups: {},
  };

  const html = render({ detail, summary });

  assert.match(html, /没有 timing 数据/);
  assert.doesNotMatch(html, /阶段耗时/);
  assert.match(html, /gpt-test/); // 模型信息仍可展示
});

test("duration_ms 与 timing.total_ms 分开标注", () => {
  const html = render({ detail: DETAIL, summary: SUMMARY });

  assert.match(html, /任务生命周期耗时/);
  assert.match(html, /探测总耗时/);
  assert.match(html, /8,900.5 ms/);
  assert.match(html, /7,000 ms/);
  assert.match(html, /两者不是同一指标/);
});

test("context_build 标注残差，agent_init 使用独立分母", () => {
  const html = render({ detail: DETAIL, summary: SUMMARY });

  assert.match(html, /残差/);
  assert.match(html, /占探测总耗时/);
  assert.match(html, /占决策耗时/);
  assert.match(html, /分母不同/);
  assert.match(html, /不是直接测量/);
});

test("API 查询失败：展示错误与重试入口", () => {
  const html = render({
    detail: null,
    summary: null,
    error: "无法连接后端服务，请确认控制面已启动",
    onRetry: () => {},
  });

  assert.match(html, /无法连接后端服务/);
  assert.match(html, /重试/);
});

test("加载中与未选择任务：空态合理", () => {
  assert.match(render({ detail: null, summary: null, loading: true }), /读取中/);
  assert.match(render({ detail: null, summary: null }), /请选择一个测速任务/);
});

test("不展示敏感凭证", () => {
  const detail = {
    ...DETAIL,
    model: {
      ...DETAIL.model,
      api_key: "sk-secret-should-not-render",
      secret: "secret-should-not-render",
    },
  };
  const html = render({ detail, summary: SUMMARY });

  assert.doesNotMatch(html, /sk-secret/);
  assert.doesNotMatch(html, /secret-should-not-render/);
  assert.match(html, /已配置（不展示内容）/);
});
