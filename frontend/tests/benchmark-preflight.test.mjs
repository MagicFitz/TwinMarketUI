import assert from "node:assert/strict";
import test, { after } from "node:test";
import { readFile, rm } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

/**
 * 任务八整合检查：
 * 1) BenchmarkPreflight 组合顺序与初始状态；
 * 2) 性能评估位于实验表单之外（源码结构检查）；
 * 3) 实验表单提交、必填校验与 dirty guard 未被改动；
 * 4) 性能评估组件不含 form/submit，队列控制不重复创建 Hook 实例。
 */

const frontendRoot = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const outfile = path.join(frontendRoot, "tests", ".benchmark-preflight.bundle.mjs");

await build({
  stdin: {
    contents:
      'export { BenchmarkPreflight } from "./src/benchmark/components/BenchmarkPreflight.jsx";',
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

const { BenchmarkPreflight } = await import(
  `${pathToFileURL(outfile).href}?t=${Date.now()}`
);

after(() => rm(outfile, { force: true }));

const srcDir = path.join(frontendRoot, "src", "benchmark", "components");
const readSource = (name) => readFile(path.join(srcDir, name), "utf8");

test("单 Agent 测速区域按顺序渲染四个面板，且不含 form", () => {
  const html = renderToStaticMarkup(React.createElement(BenchmarkPreflight));

  assert.match(html, /单 Agent 测速/);
  assert.match(html, /Pre-flight · 固定日期 2023-06-15/);
  assert.match(html, /Agent 样本预览/);
  assert.match(html, /测速进度/);
  assert.match(html, /单任务结果/);
  assert.match(html, /历史测速记录/);
  assert.match(html, /待启动/);
  assert.match(html, /请选择一个测速任务/);

  const order = ["Agent 样本预览", "测速进度", "单任务结果", "历史测速记录"].map((title) =>
    html.indexOf(title),
  );
  assert.ok(order.every((index) => index >= 0));
  assert.deepEqual([...order].sort((a, b) => a - b), order);

  assert.doesNotMatch(html, /<form/i);
});

test("单 Agent 测速只在智能体空间挂载，创建实验页不再包含它", async () => {
  const newExperiment = await readFile(
    path.join(frontendRoot, "src", "experiments", "NewExperiment.jsx"),
    "utf8",
  );
  assert.doesNotMatch(newExperiment, /BenchmarkPreflight/, "创建实验页不应挂载测速区域");
  assert.equal(newExperiment.split("</form>").length, 2, "页面应只有一个实验表单");

  const spaces = await readFile(path.join(frontendRoot, "src", "spaces.jsx"), "utf8");
  assert.match(spaces, /\["probe", "单 Agent 测速"\]/);
  assert.match(spaces, /view === "probe" && <BenchmarkPreflight \/>/);
});

test("原有实验表单的提交、必填校验与 dirty guard 保持不变", async () => {
  const source = await readFile(
    path.join(frontendRoot, "src", "experiments", "NewExperiment.jsx"),
    "utf8",
  );

  assert.match(source, /onSubmit=\{submit\}/);
  assert.match(source, /type="submit"/);
  assert.match(source, /setGuard\(true\)/);
  assert.match(source, /required/);
  assert.match(source, /postJson\("\/api\/runs"/);
  assert.match(source, /className="new-experiment"/);
});

test("性能评估组件不包含表单与 submit 按钮", async () => {
  const names = [
    "BenchmarkPreflight.jsx",
    "AgentSamplePreview.jsx",
    "BenchmarkProgress.jsx",
    "BenchmarkTaskResult.jsx",
    "BenchmarkHistory.jsx",
    "BenchmarkCompare.jsx",
    "BenchmarkQueueControls.jsx",
  ];
  for (const name of names) {
    const source = await readSource(name);
    assert.doesNotMatch(source, /<form[\s>]/i, `${name} 不应包含 form`);
    assert.doesNotMatch(source, /type="submit"/, `${name} 不应包含 submit 按钮`);
  }
});

test("队列控制复用外部实例，不重复创建 Hook", async () => {
  const source = await readSource("BenchmarkQueueControls.jsx");

  assert.match(source, /if \(queue\) \{[\s\S]*?<QueueControlsBar queue=\{queue\}/);
  assert.match(source, /function OwnedQueueControls/);
  // useBenchmarkQueue( 只在 OwnedQueueControls 中出现一次。
  assert.equal(source.match(/useBenchmarkQueue\(/g)?.length, 1);
});

test("样本预览把成功响应交给页面，队列启动时使用该快照", async () => {
  const preview = await readSource("AgentSamplePreview.jsx");
  assert.match(preview, /onSamplesLoaded\?\.\(payload\)/);

  const preflight = await readSource("BenchmarkPreflight.jsx");
  assert.match(preflight, /onSamplesLoaded=\{setSample\}/);
  assert.match(preflight, /agents=\{agents\}/);
  assert.match(preflight, /userCount=\{userCount\}/);
  assert.match(preflight, /onSelectTask=\{setSelectedTaskId\}/);
  assert.match(preflight, /taskId=\{selectedTaskId\}/);
  assert.match(preflight, /selectedTaskId=\{selectedTaskId\}/);
});
