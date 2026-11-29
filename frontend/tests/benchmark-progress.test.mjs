import assert from "node:assert/strict";
import test, { after } from "node:test";
import { rm } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

/**
 * 用真实的组件代码 + mock 队列状态验证各状态的渲染，不启动真实测速任务。
 * JSX 先用 esbuild 转译到 tests 目录下的临时文件（便于解析 react 等依赖），
 * 测试结束后删除。
 */

const frontendRoot = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const outfile = path.join(frontendRoot, "tests", ".benchmark-progress.bundle.mjs");

await build({
  stdin: {
    contents:
      'export { BenchmarkProgressView, summarizeQueue } from "./src/benchmark/components/BenchmarkProgress.jsx";',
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

const { BenchmarkProgressView, summarizeQueue } = await import(
  `${pathToFileURL(outfile).href}?t=${Date.now()}`
);

after(() => rm(outfile, { force: true }));

const item = (user_id, status, task_id = null, error = null) => ({
  user_id,
  status,
  task_id,
  error,
  detail: null,
});

function makeQueue(status, items, extra = {}) {
  return {
    status,
    items,
    error: "",
    currentIndex: null,
    isActive: ["running", "stopping", "monitoring_lost", "create_unknown"].includes(status),
    isPaused: status === "monitoring_lost" || status === "create_unknown",
    start() {},
    stop() {},
    resume() {},
    ...extra,
  };
}

const render = (queue, extra = {}) =>
  renderToStaticMarkup(React.createElement(BenchmarkProgressView, { queue, ...extra }));

test("summarizeQueue 正确区分成功、失败、待执行与未确认", () => {
  const summary = summarizeQueue([
    item("u1", "succeeded"),
    item("u2", "failed"),
    item("u3", "create_failed"),
    item("u4", "pending"),
    item("u5", "pending"),
    item("u6", "running"),
    item("u7", "creating"),
    item("u8", "monitoring_lost"),
    item("u9", "create_unknown"),
  ]);

  assert.equal(summary.total, 9);
  assert.equal(summary.succeeded, 1);
  assert.equal(summary.failed, 1); // 不含 create_failed / 未确认
  assert.equal(summary.create_failed, 1);
  assert.equal(summary.remaining, 2);
  assert.equal(summary.inFlight, 2);
  assert.equal(summary.unconfirmed, 2);
  assert.equal(summary.processed, 3);
  assert.equal(summary.percent, 33);
});

test("空队列且未启动：提示尚未启动", () => {
  const html = render(makeQueue("idle", []));
  assert.match(html, /待启动/);
  assert.match(html, /尚未启动测速任务/);
  assert.match(html, /启动测速/);
  assert.doesNotMatch(html, /恢复监控/);
  assert.doesNotMatch(html, /已处理/);
});

test("运行中：展示进度、统计与当前 Agent", () => {
  const queue = makeQueue(
    "running",
    [item("u1", "succeeded", "t1"), item("u2", "running", "t2"), item("u3", "pending")],
    { currentIndex: 1 },
  );
  const html = render(queue);

  assert.match(html, /串行测速中/);
  assert.match(html, /已处理 1 \/ 3/);
  assert.match(html, /成功/);
  assert.match(html, /失败/);
  assert.match(html, /待执行/);
  assert.match(html, /状态未确认/);
  assert.match(html, /当前 Agent/);
  assert.match(html, /u2/);
  assert.match(html, /t2/);
  assert.match(html, /运行中/);
  assert.match(html, /停止后续调度/);
  assert.match(html, /--progress-value:33/);
});

test("监控中断：提示可能仍在运行，展示 task_id 并可恢复监控", () => {
  const queue = makeQueue("monitoring_lost", [
    item("u1", "monitoring_lost", "t1", "连续查询失败，前端暂时无法确认后端任务是否结束；后端任务可能仍在运行。"),
    item("u2", "pending"),
  ]);
  const html = render(queue);

  assert.match(html, /监控中断/);
  assert.match(html, /可能仍在运行/);
  assert.match(html, /t1/);
  assert.match(html, /恢复监控/);
  assert.match(html, /状态未确认/);
  assert.doesNotMatch(html, /停止后续调度<\/button>/);
});

test("创建结果未知：提示核对历史，不提供自动重试", () => {
  const queue = makeQueue("create_unknown", [
    item("u1", "create_unknown", null, "无法确认任务是否已创建：无法连接后端服务，请确认控制面已启动"),
    item("u2", "pending"),
  ]);
  const html = render(queue);

  assert.match(html, /创建结果未知/);
  assert.match(html, /创建结果不确定/);
  assert.match(html, /测速历史/);
  assert.match(html, /不会自动重试/);
  assert.doesNotMatch(html, /恢复监控/);
});

test("停止后续调度中：说明当前任务会继续运行", () => {
  const html = render(
    makeQueue("stopping", [item("u1", "running", "t1"), item("u2", "pending")], {
      currentIndex: 0,
    }),
  );

  assert.match(html, /停止后续调度/);
  assert.match(html, /当前任务仍会继续运行至结束/);
});

test("已停止：说明已提交任务不会被取消", () => {
  const html = render(
    makeQueue("stopped", [item("u1", "succeeded", "t1"), item("u2", "pending")]),
  );

  assert.match(html, /已停止后续调度/);
  assert.match(html, /不会被取消/);
  assert.match(html, /后端继续运行/);
});

test("全部完成：进度到 100%，没有停止/恢复按钮", () => {
  const html = render(
    makeQueue("completed", [item("u1", "succeeded", "t1"), item("u2", "succeeded", "t2")]),
  );

  assert.match(html, /全部执行完毕/);
  assert.match(html, /已处理 2 \/ 2/);
  assert.match(html, /--progress-value:100/);
  assert.doesNotMatch(html, /停止后续调度/);
  assert.doesNotMatch(html, /恢复监控/);
});

test("队列异常：展示提示与错误信息", () => {
  const html = render(
    makeQueue("failed", [item("u1", "running", "t1")], {
      error: "队列自身异常：boom",
      currentIndex: 0,
    }),
  );

  assert.match(html, /队列异常终止/);
  assert.match(html, /可能仍在运行/);
  assert.match(html, /队列自身异常：boom/);
});

test("提供 onSelectTask 时任务行可点击查看单任务结果", () => {
  const queue = makeQueue("running", [item("u1", "running", "t1")], { currentIndex: 0 });
  const html = render(queue, { onSelectTask: () => {} });

  assert.match(html, /clickable-row/);
  assert.match(html, /点击带 task_id 的任务行可查看单任务结果/);
});

test("有样本且未启动时启动按钮可用", () => {
  const html = render(makeQueue("idle", []), { agents: [{ user_id: "u1" }] });
  const start = html.match(/<button([^>]*)>启动测速<\/button>/);

  assert.ok(start, "未找到启动测速按钮");
  assert.doesNotMatch(start[1], /disabled/);
});

test("长错误信息使用截断样式并保留完整 title", () => {
  const longError = `失败原因：${"模型调用超时；".repeat(30)}`;
  const html = render(makeQueue("running", [item("u1", "failed", "t1", longError)]));

  assert.match(html, /benchmark-progress-error/);
  assert.ok(html.includes(`title="${longError.replace(/"/g, "&quot;")}"`));
});
