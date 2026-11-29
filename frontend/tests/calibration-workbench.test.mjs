import assert from "node:assert/strict";
import test, { after } from "node:test";
import { readFile, rm } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { Theme } from "@radix-ui/themes";

/**
 * 任务七的性能评估前端检查：
 * 1) 样本面板展示样本/总体/分层，空值不当作 0；
 * 2) 预热与并发执行前必须经过 ConfirmDialog 二次确认；
 * 3) 估算面板分别呈现决策数量、实测吞吐量、Agent 决策阶段耗时与完整模拟耗时；
 * 4) 数据完整性、估算可靠性与路径适用性分别展示；
 * 5) 无效校准数据不能生成估算，页面加载不自动执行真实调用。
 */

const frontendRoot = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const outfile = path.join(frontendRoot, "tests", ".calibration-workbench.bundle.mjs");

await build({
  stdin: {
    contents: `
      export {
        show, num, msText, secText, ratioText, boolText, errorText,
      } from "./src/benchmark/calibration/shared.jsx";
      export { CalibrationSample } from "./src/benchmark/calibration/CalibrationSample.jsx";
      export { CalibrationWarmupView } from "./src/benchmark/calibration/CalibrationWarmup.jsx";
      export { CalibrationConcurrentView } from "./src/benchmark/calibration/CalibrationConcurrent.jsx";
      export { CalibrationResults } from "./src/benchmark/calibration/CalibrationResults.jsx";
      export {
        CalibrationEstimate,
        CalibrationEstimateView,
      } from "./src/benchmark/calibration/CalibrationEstimate.jsx";
      export { CalibrationHistoryView } from "./src/benchmark/calibration/CalibrationHistory.jsx";
    `,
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

const {
  show,
  num,
  msText,
  secText,
  ratioText,
  boolText,
  CalibrationSample,
  CalibrationWarmupView,
  CalibrationConcurrentView,
  CalibrationResults,
  CalibrationEstimate,
  CalibrationEstimateView,
  CalibrationHistoryView,
} = await import(`${pathToFileURL(outfile).href}?t=${Date.now()}`);

after(() => rm(outfile, { force: true }));

const calibrationDir = path.join(frontendRoot, "src", "benchmark", "calibration");
const readCalibration = (name) => readFile(path.join(calibrationDir, name), "utf8");

/** Radix 的 Select.Content 需要 Theme 上下文，测试里补一层与真实页面一致的 Theme。 */
const renderInTheme = (element) =>
  renderToStaticMarkup(React.createElement(Theme, null, element));

const calibration = {
  calibration_id: "20261128-192924-d6919a1a",
  kind: "agent_performance_calibration",
  status: "succeeded",
  created_at: "2026-11-28T19:29:24.894",
  updated_at: "2026-11-28T19:35:13.114",
  config: {
    sample_count: 6,
    concurrency: 1,
    sampling_rule: "user_id_prefix",
    random_seed: 20260916,
    calibration_date: "2023-06-15",
  },
  model: {
    model_name: "deepseek-v4-flash",
    api_key_configured: true,
    fingerprint: "0d27c0093bbf0807d1ac84a12b3c2bd64a0a44231e79c19e86148289bbdcc434",
  },
  model_status: {
    current_configured: true,
    current_model_name: "deepseek-v4-flash",
    matches: true,
    changed_fields: [],
  },
  population: {
    database: "data/sys_1000.db",
    selection_rule: "user_id_ascending_prefix",
    requested_user_count: 40,
    selected_count: 40,
    available_count: 1000,
  },
  sample: {
    rule: "user_id_prefix",
    random_seed: 20260916,
    requested_count: 6,
    selected_count: 6,
    user_ids: ["10039126898", "10096603837"],
    strata: [
      {
        key: "基本面 × 普通股民",
        strategy: "基本面",
        user_type: "普通股民",
        recognized: true,
        population_count: 14,
        population_ratio: 0.35,
        sample_count: 2,
        sample_ratio: 0.3333,
        user_ids: ["10164529319", "10484770445"],
      },
    ],
    unrecognized: {
      strata: [],
      agent_count: 0,
      user_ids: [],
      blank_fields: { strategy: 0, user_type: 0 },
      note: "空值归入未识别。",
    },
    note: "分层字段：strategy × user_type。",
  },
  formal_baseline: {
    source: "explicit",
    run_id: null,
    user_count: 40,
    max_workers: null,
    max_workers_source: "project_default",
  },
  warmup: {
    status: "succeeded",
    attempt: 1,
    started_at: "2026-11-28T19:29:24.974",
    finished_at: "2026-11-28T19:31:44.151",
    planned_count: 2,
    executed_count: 2,
    success_count: 2,
    failure_count: 0,
    total_wall_time_ms: 141777.22,
    preflight_ms: 48.08,
    execution: { mode: "serial", concurrency: 1, isolated_subprocess: true, note: "" },
    execution_profile: {
      calibration_date: "2023-06-15",
      is_first_day: true,
      is_trading_day: true,
      force_activate: true,
      is_top_user: false,
      is_random_trader: false,
      news_enabled: false,
      forum_enabled: false,
      note: "首日路径：强制激活。",
    },
    model: {
      model_name: "deepseek-v4-flash",
      fingerprint: "0d27c0093bbf0807d1ac84a12b3c2bd64a0a44231e79c19e86148289bbdcc434",
      api_key_configured: true,
    },
    source_database: {
      path: "data/sys_1000.db",
      sha256_before: "90b19c5cb9dac6708dff06fe4def5205cecef1a90da0f74eec449dab5a6769c3",
      sha256_after: "90b19c5cb9dac6708dff06fe4def5205cecef1a90da0f74eec449dab5a6769c3",
      unchanged: true,
    },
    agents: [
      {
        user_id: "10039126898",
        status: "succeeded",
        started_at: "2026-11-28T19:29:31.928",
        ended_at: "2026-11-28T19:30:29.460",
        duration_ms: 66011.97,
        agent_duration_ms: 58782.41,
        llm_calls: 9,
        llm_failed_calls: 0,
        prompt_tokens: null,
        completion_tokens: null,
        total_tokens: null,
        tokens_complete: false,
        decision: { stock_decisions: 3 },
        error: null,
      },
    ],
    duration_summary: {
      count: 2,
      min_ms: 66011.97,
      median_ms: 70877.74,
      mean_ms: 70877.74,
      max_ms: 75743.52,
    },
    error: null,
  },
  concurrent_calibration: null,
};

const integrityValid = {
  valid: true,
  checked_at: "2026-11-28T19:35:13.200",
  errors: [],
  warnings: [
    {
      code: "agent_result_legacy_location",
      scope: "agent",
      message: "Agent 结果文件位于旧路径",
      user_id: "10164529319",
      concurrency_level: 2,
    },
  ],
  sections: { warmup: "succeeded", concurrent: "succeeded" },
  counts: {
    warmup_agents: 2,
    concurrent_levels: 2,
    concurrent_agents: 8,
    agent_result_files: 8,
  },
  model_fingerprint: "0d27c0093bbf0807d1ac84a12b3c2bd64a0a44231e79c19e86148289bbdcc434",
};

const estimate = {
  version: "calibration-estimate-v1",
  created_at: "2026-11-28T20:14:45.048",
  updated_at: "2026-11-28T20:14:45.049",
  estimate_id: "20261128-192924-d6919a1a-2f53d711d2",
  persisted: true,
  calibration: {
    calibration_id: "20261128-192924-d6919a1a",
    model: calibration.model,
    model_fingerprint: calibration.model.fingerprint,
    integrity: { valid: true, errors: [], warnings: [] },
  },
  formal_config: {
    source: { type: "explicit", run_id: null },
    user_count: 40,
    max_workers: 4,
    activate_prob: 0.2,
    prob_of_technical: 0.3,
    start_date: "2023-06-15",
    end_date: "2023-06-30",
    calendar_days: 16,
  },
  decision_estimate: {
    calendar_days: 16,
    trading_days: 10,
    non_trading_days: 6,
    user_count: 40,
    activate_prob: 0.2,
    trading_agent_days: 400,
    non_trading_agent_days: 240,
    daily_expected_decisions: 8.0,
    expected_total_decisions: 80.0,
    expected_range_95: [64.32, 95.68],
    exact: false,
    activated_non_trading_runs: 48.0,
    counting_basis: {
      loop: "engine 按日历日循环",
      users: "每日 all_user 上限为 user_count",
      activation: "每用户每日独立激活",
      decision: "仅交易日且已激活的 Agent 进入决策",
      skipped_branches: "候选股票为空时不调用最终决策",
    },
  },
  duration_estimate: {
    estimated_seconds: 1423.49,
    estimated_hours: 0.395,
    throughput_used: 0.0562,
    concurrency_level_used: 4,
    concurrency_matched: true,
    measured_levels: [2, 4],
    requested_concurrency: 4,
    wall_time_source_ms: 71159.39,
    success_agents_in_level: 4,
    note: "按时长 = 预期决策数 / 该并发度实测成功吞吐量。",
  },
  comparison_by_level: [
    {
      concurrency_level: 2,
      successful_throughput: 0.0314,
      total_wall_time_ms: 127272.13,
      success_agents: 4,
      estimated_seconds: 2547.77,
      estimated_hours: 0.708,
      comparable_with_formal: false,
      note: "与正式实验 max_workers=4 不一致，仅作参考，不能直接套用",
    },
  ],
  reliability: {
    level: "medium",
    comparable: true,
    reasons: ["校准每个梯度只有少量 Agent 的成功样本", "校准使用首日路径"],
    measured_levels: [2, 4],
    calibration_sample_agents: 4,
  },
  path_coverage: {
    calibration_profile: {
      is_first_day: true,
      force_activate: true,
      is_top_user: false,
      is_random_trader: false,
      news_enabled: false,
      forum_enabled: false,
    },
    formal_differences: ["正式实验按 activate_prob 随机激活；校准强制激活"],
    technical_strategy_share: 0.625,
    expected_random_trader_runs_upper_bound: 75.0,
    top_user_note: "top 用户由运行时关系图度数决定。",
    probability_of_technical: 0.3,
  },
  excluded_costs: ["每日撮合与订单成交", "论坛读写、发帖与推荐图"],
  notes: ["只估算 Agent 决策阶段，不是完整仿真运行时间。"],
};

test("空值格式化不写成 0", () => {
  assert.equal(show(null), "—");
  assert.equal(num(null), "—");
  assert.equal(num(0), "0");
  assert.equal(msText(null), "—");
  assert.equal(msText(48.08), "48.08 毫秒");
  assert.equal(secText(null), "—");
  assert.equal(ratioText(null), "—");
  assert.equal(boolText(null), "—");
});

test("样本面板展示样本、总体与分层分布", () => {
  const html = renderToStaticMarkup(React.createElement(CalibrationSample, { calibration }));
  assert.match(html, /样本选择/);
  assert.match(html, /样本数量/);
  assert.match(html, /目标实验总体/);
  assert.match(html, /基本面 × 普通股民/);
  assert.match(html, /35\.0%/);
  assert.match(html, /没有未识别分层/);
});

test("预热明细保留缺失 Token 与决策耗时口径", () => {
  const html = renderInTheme(
    React.createElement(CalibrationWarmupView, {
      calibration: {
        ...calibration,
        warmup: { ...calibration.warmup, status: "running" },
      },
      onRun: () => {},
      busy: null,
      actionError: "",
    }),
  );
  assert.match(html, /串行预热/);
  assert.match(html, /生命周期耗时/);
  assert.match(html, /Agent 决策耗时/);
  assert.match(html, /Token 不完整/);
  assert.match(html, /首日路径/);
  assert.match(html, /页面加载不会自动执行/);
  assert.match(html, /强制重跑/);
});

test("并发校准需要先完成预热，并在弹窗中确认费用", () => {
  const offline = renderInTheme(
    React.createElement(CalibrationConcurrentView, {
      calibration: { ...calibration, warmup: null },
      onRun: () => {},
      busy: null,
      actionError: "",
    }),
  );
  assert.match(offline, /并发校准/);
  assert.match(offline, /需要先完成串行预热/);
  assert.match(offline, /真实 LLM 调用并产生费用/);

  const ready = renderInTheme(
    React.createElement(CalibrationConcurrentView, {
      calibration,
      onRun: () => {},
      busy: null,
      actionError: "",
    }),
  );
  assert.match(ready, /预计 8 次 Agent 运行/);
  assert.match(ready, /真实 LLM 调用并产生费用/);
});

test("结果面板分别标注数据完整性与异常", () => {
  const valid = renderToStaticMarkup(
    React.createElement(CalibrationResults, {
      results: { ...calibration, attempts: null, artifacts: {}, read_only: true },
      integrity: integrityValid,
      resultsError: "",
      integrityError: "",
    }),
  );
  assert.match(valid, /数据完整性通过/);
  assert.match(valid, /不代表估算可靠/);
  assert.match(valid, /agent_result_legacy_location/);

  const invalid = renderToStaticMarkup(
    React.createElement(CalibrationResults, {
      results: { ...calibration, attempts: null, artifacts: {}, read_only: true },
      integrity: {
        ...integrityValid,
        valid: false,
        errors: [{ code: "level_incomplete", scope: "concurrent", message: "梯度结果不完整" }],
      },
      resultsError: "",
      integrityError: "",
    }),
  );
  assert.match(invalid, /结果不完整/);
  assert.match(invalid, /level_incomplete/);

  const notStarted = renderToStaticMarkup(
    React.createElement(CalibrationResults, {
      results: {
        ...calibration,
        status: "configured",
        warmup: null,
        concurrent_calibration: null,
        attempts: null,
        artifacts: {},
        read_only: true,
      },
      integrity: { ...integrityValid, valid: true, warnings: [] },
      resultsError: "",
      integrityError: "",
    }),
  );
  assert.match(notStarted, /尚未执行（无结果可校验）/);
  assert.match(notStarted, /没有结果需要校验/);
});

test("估算面板区分四类口径，且不把决策耗时当作完整模拟耗时", () => {
  const html = renderToStaticMarkup(
    React.createElement(CalibrationEstimateView, { estimate }),
  );
  assert.match(html, /预期决策数量/);
  assert.match(html, /实测吞吐量/);
  assert.match(html, /Agent 决策阶段预计耗时/);
  assert.match(html, /完整模拟耗时/);
  assert.match(html, /不提供/);
  assert.match(html, /不是完整模拟运行时间/);
  assert.match(html, /估算可靠性/);
  assert.match(html, /正式实验路径适用性/);
  assert.match(html, /首日路径/);
  assert.match(html, /当前版本最高为「中」/);
  assert.match(html, /1,423\.49 秒/);

  // 并发度不匹配时耗时必须是“—”，不能补 0 或外推。
  const unmatched = renderToStaticMarkup(
    React.createElement(CalibrationEstimateView, {
      estimate: {
        ...estimate,
        duration_estimate: {
          ...estimate.duration_estimate,
          estimated_seconds: null,
          estimated_hours: null,
          throughput_used: null,
          concurrency_level_used: null,
          concurrency_matched: false,
          note: "正式实验 max_workers=8，但只有并发 2、4 的实测数据",
        },
        reliability: { ...estimate.reliability, level: "unreliable", comparable: false },
      },
    }),
  );
  assert.match(unmatched, /不采用邻近梯度外推/);
  assert.match(unmatched, /不可靠/);
});

test("无效或不完整的校准数据不能生成估算", () => {
  const html = renderToStaticMarkup(
    React.createElement(CalibrationEstimate, {
      calibration: { ...calibration, concurrent_calibration: null },
      results: null,
      integrity: { ...integrityValid, valid: false },
      onSaved: () => {},
    }),
  );
  assert.match(html, /当前数据不能用于估算/);
  assert.match(html, /数据完整性未通过/);
  assert.match(html, /并发校准尚未成功/);
  assert.match(html, /预测规则：最少需要哪些测速/);
  assert.match(html, /必须有一档并发度等于正式实验 max_workers/);
  assert.match(html, /disabled/);
});

test("历史面板打开任务只读取记录", () => {
  const html = renderToStaticMarkup(
    React.createElement(CalibrationHistoryView, {
      data: { items: [calibration], page: 1, page_size: 10, total: 1 },
      loading: false,
      error: "",
      page: 1,
      pageSize: 10,
      selectedId: null,
      onSelect: () => {},
      onPageChange: () => {},
      onRetry: () => {},
    }),
  );
  assert.match(html, /历史校准任务/);
  assert.match(html, /20261128-192924-d6919a1a/);
  assert.match(html, /不会执行 Agent 或调用模型/);
});

test("真实调用只在用户确认后发生，运行中只读轮询", async () => {
  const warmup = await readCalibration("CalibrationWarmup.jsx");
  const concurrent = await readCalibration("CalibrationConcurrent.jsx");
  const detail = await readCalibration("CalibrationDetail.jsx");
  const estimateSource = await readCalibration("CalibrationEstimate.jsx");
  const page = await readCalibration("PerformancePage.jsx");

  assert.match(warmup, /ConfirmDialog/);
  assert.match(warmup, /强制重跑/);
  assert.match(concurrent, /ConfirmDialog/);
  assert.match(concurrent, /强制重跑/);
  assert.match(concurrent, /网络中断/);

  // Detail 中只有点击处理器会发起真实执行；轮询只调用只读接口。
  assert.equal(detail.match(/runCalibrationWarmup\(/g)?.length, 1);
  assert.equal(detail.match(/runCalibrationConcurrent\(/g)?.length, 1);
  assert.match(detail, /setInterval/);
  assert.match(detail, /getCalibrationIntegrity\(/);

  // 估算只在按钮回调中请求，不会随渲染自动生成。
  assert.equal(estimateSource.match(/getCalibrationEstimate\(/g)?.length, 1);
  assert.equal(estimateSource.match(/persistCalibrationEstimate\(/g)?.length, 1);
  assert.match(page, /\?calibration=/);
  assert.match(page, /route\?\.calibration/);
});
