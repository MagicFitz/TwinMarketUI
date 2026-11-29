import React, { useEffect, useState } from "react";
import { Badge, Box, Button, Flex, Grid, Table, Text } from "@radix-ui/themes";
import { getBenchmarkTask, getBenchmarkTaskSummary } from "../api.js";
import { Definition, Empty, ErrorCallout, Notice, Panel, Stat } from "../../ui.jsx";
import { n } from "../../lib.js";
import "../benchmark.css";

/**
 * 单个测速任务的结果展示。
 *
 * 数据来源：
 * - GET /api/benchmark/tasks/{task_id}：基本信息、模型配置、错误、原始 timing。
 * - GET /api/benchmark/tasks/{task_id}/summary：阶段/分组占比、LLM 汇总。
 *
 * 口径（与 backend/benchmark/summary.py 一致，不在前端重算）：
 * - duration_ms 是任务生命周期耗时（含调度与落盘），不等于 timing.total_ms。
 * - timing.total_ms 是探测耗时：输入准备 + Agent 初始化 + 决策。
 * - stages 的 share_of_decision_pct 分母固定为 decision_ms。
 * - groups.agent_init 的分母是 total_ms；context_build 是 decision_ms 减去已测量
 *   阶段的残差，不是直接测量的阶段。
 * - 缺失值为 null，展示为 “—”，不补 0。
 */

const STAGE_ORDER = [
  "perception",
  "context_retrieval",
  "belief_update",
  "stock_selection",
  "data_collection",
  "final_decision",
  "decision_processing",
  "post_interaction",
];

export const STAGE_LABELS = {
  perception: "感知（新闻与推荐股）",
  context_retrieval: "上下文检索",
  belief_update: "信念更新",
  stock_selection: "选股",
  data_collection: "数据收集",
  final_decision: "最终决策",
  decision_processing: "决策处理",
  post_interaction: "帖子互动",
};

const GROUP_ORDER = [
  "agent_init",
  "context_build",
  "analysis_and_decision",
  "decision_processing",
  "post_interaction",
];

const GROUP_LABELS = {
  agent_init: "Agent 初始化",
  context_build: "上下文构建",
  analysis_and_decision: "分析与决策",
  decision_processing: "决策处理",
  post_interaction: "帖子互动",
};

const BASIS_LABELS = {
  decision_ms: "占决策耗时",
  total_ms: "占探测总耗时",
};

const TASK_STATUS = {
  running: ["运行中", "blue"],
  succeeded: ["成功", "green"],
  failed: ["失败", "red"],
};

const ms = (value) => (value === null || value === undefined ? "—" : `${n(value)} ms`);
const pct = (value) => (value === null || value === undefined ? "—" : `${n(value)}%`);

const clip = (text, max = 240) => {
  if (!text) return "";
  return text.length > max ? `${text.slice(0, max)}…` : text;
};

/** 后端未提供 token 汇总字段，按调用明细累加；没有任何数值时返回 null。 */
function tokenTotal(timing) {
  const calls = timing?.llm?.calls_detail;
  if (!Array.isArray(calls) || calls.length === 0) return null;
  let total = 0;
  let seen = false;
  for (const call of calls) {
    if (typeof call?.total_tokens === "number" && Number.isFinite(call.total_tokens)) {
      total += call.total_tokens;
      seen = true;
    }
  }
  return seen ? total : null;
}

/** 同时读取任务详情与摘要；任一失败都视为本次读取失败。 */
export async function fetchTaskResult(taskId, { signal } = {}) {
  const [detail, summary] = await Promise.all([
    getBenchmarkTask(taskId, { signal }),
    getBenchmarkTaskSummary(taskId, { signal }),
  ]);
  return { detail, summary };
}

function TaskError({ error }) {
  if (!error) return null;
  const message = clip(error.message, 240) || `${error.type || "Error"}（无错误信息）`;
  const expanded = Boolean(error.message && error.message.length > 240) || Boolean(error.traceback);

  return (
    <Flex direction="column" gap="2">
      <ErrorCallout>{message}</ErrorCallout>
      {expanded && (
        <details className="disclosure">
          <summary>
            <Text size="1" color="gray">
              查看完整错误与堆栈
            </Text>
          </summary>
          {error.message && (
            <Text as="p" size="1" className="pre-wrap" mt="2">
              {error.message}
            </Text>
          )}
          {error.traceback && <pre className="code-block">{error.traceback}</pre>}
        </details>
      )}
    </Flex>
  );
}

function StageTable({ metrics }) {
  const stages = metrics?.stages || {};
  const rows = [
    ...STAGE_ORDER,
    ...Object.keys(stages).filter((name) => !STAGE_ORDER.includes(name)),
  ];

  return (
    <Flex direction="column" gap="2">
      <Text size="2" weight="medium">
        阶段耗时
      </Text>
      {rows.length === 0 ? (
        <Text size="2" color="gray">
          该任务没有阶段计时数据。
        </Text>
      ) : (
        <>
          <Table.Root size="1" variant="ghost" className="benchmark-task-table">
            <Table.Header>
              <Table.Row>
                <Table.ColumnHeaderCell>阶段</Table.ColumnHeaderCell>
                <Table.ColumnHeaderCell>调用次数</Table.ColumnHeaderCell>
                <Table.ColumnHeaderCell>耗时</Table.ColumnHeaderCell>
                <Table.ColumnHeaderCell>占决策耗时</Table.ColumnHeaderCell>
              </Table.Row>
            </Table.Header>
            <Table.Body>
              {rows.map((name) => {
                const item = stages[name] || null;
                return (
                  <Table.Row key={name}>
                    <Table.RowHeaderCell>
                      <Text size="1">{STAGE_LABELS[name] || name}</Text>
                      {STAGE_LABELS[name] && (
                        <Text size="1" color="gray">
                          {" "}
                          {name}
                        </Text>
                      )}
                    </Table.RowHeaderCell>
                    <Table.Cell>
                      <Text size="1" className="tabular">
                        {n(item?.calls)}
                      </Text>
                    </Table.Cell>
                    <Table.Cell>
                      <Text size="1" className="tabular">
                        {ms(item?.total_ms)}
                      </Text>
                    </Table.Cell>
                    <Table.Cell>
                      <Text size="1" className="tabular">
                        {pct(item?.share_of_decision_pct)}
                      </Text>
                    </Table.Cell>
                  </Table.Row>
                );
              })}
            </Table.Body>
          </Table.Root>
          <Text size="1" color="gray">
            占比分母为 decision_ms；缺失阶段显示为 “—”，不视为 0。
          </Text>
        </>
      )}
    </Flex>
  );
}

function GroupTable({ metrics }) {
  const groups = metrics?.groups || {};
  const rows = [
    ...GROUP_ORDER,
    ...Object.keys(groups).filter(
      (name) => !GROUP_ORDER.includes(name) && name !== "perception",
    ),
  ];

  return (
    <Flex direction="column" gap="2">
      <Text size="2" weight="medium">
        时间构成分组
      </Text>
      <Table.Root size="1" variant="ghost" className="benchmark-task-table">
        <Table.Header>
          <Table.Row>
            <Table.ColumnHeaderCell>分组</Table.ColumnHeaderCell>
            <Table.ColumnHeaderCell>调用次数</Table.ColumnHeaderCell>
            <Table.ColumnHeaderCell>耗时</Table.ColumnHeaderCell>
            <Table.ColumnHeaderCell>占比</Table.ColumnHeaderCell>
            <Table.ColumnHeaderCell>占比口径</Table.ColumnHeaderCell>
          </Table.Row>
        </Table.Header>
        <Table.Body>
          {rows.map((name) => {
            const item = groups[name] || null;
            const residual = item?.residual || name === "context_build";
            const basis = item?.share_basis || (name === "agent_init" ? "total_ms" : "decision_ms");
            return (
              <Table.Row key={name}>
                <Table.RowHeaderCell>
                  <Flex align="center" gap="2">
                    <Text size="1">{GROUP_LABELS[name] || name}</Text>
                    {residual && (
                      <Badge color="amber" variant="soft" size="1" radius="full">
                        残差
                      </Badge>
                    )}
                  </Flex>
                </Table.RowHeaderCell>
                <Table.Cell>
                  <Text size="1" className="tabular">
                    {n(item?.calls)}
                  </Text>
                </Table.Cell>
                <Table.Cell>
                  <Text size="1" className="tabular">
                    {ms(item?.total_ms)}
                  </Text>
                </Table.Cell>
                <Table.Cell>
                  <Text size="1" className="tabular">
                    {pct(item?.share_pct)}
                  </Text>
                </Table.Cell>
                <Table.Cell>
                  <Text size="1" color="gray">
                    {BASIS_LABELS[basis] || basis}
                  </Text>
                </Table.Cell>
              </Table.Row>
            );
          })}
        </Table.Body>
      </Table.Root>
      <Text size="1" color="gray">
        各分组占比分母不同，按后端 share_basis 原样展示：agent_init 的分母是 total_ms，其余是
        decision_ms。context_build 为残差口径（decision_ms 减去已测量阶段），不是直接测量；
        分组 perception 与同名阶段一致，未重复列出。
      </Text>
    </Flex>
  );
}

function ModelSection({ detail, metrics }) {
  const model = detail?.model || null;
  const llm = metrics?.llm || null;
  const tokens = tokenTotal(detail?.timing);

  const values = [
    ["模型名称", model?.model_name || "—"],
    ["服务地址", model?.base_url || "—"],
    ["超时", model?.timeout === null || model?.timeout === undefined ? "—" : `${n(model.timeout)} 秒`],
    ["凭证", model?.api_key_configured ? "已配置（不展示内容）" : "未配置"],
    [
      "LLM 调用",
      llm
        ? `${n(llm.calls)} 次（成功 ${n(llm.succeeded)} / 失败 ${n(llm.failed)}）`
        : "—",
    ],
    [
      "LLM 耗时",
      llm ? `${ms(llm.total_ms)}（占探测总耗时 ${pct(llm.share_pct)}）` : "—",
    ],
    ["Token 合计", tokens === null ? "—" : n(tokens)],
  ];

  return (
    <Flex direction="column" gap="2">
      <Text size="2" weight="medium">
        Token 与模型信息
      </Text>
      <Definition values={values} />
      {tokens !== null && (
        <Text size="1" color="gray">
          Token 合计由后端返回的调用明细 total_tokens 累加，后端未提供汇总字段。
        </Text>
      )}
    </Flex>
  );
}

/**
 * 结果视图（纯展示），便于用 mock 响应验证各分支。
 *
 * @param {{
 *   detail: import("../contracts.js").BenchmarkTaskDetail | null,
 *   summary: import("../contracts.js").BenchmarkTaskSummary | null,
 *   loading?: boolean,
 *   error?: string,
 *   onRetry?: () => void,
 * }} props
 */
export function BenchmarkTaskResultView({ detail, summary, loading = false, error = "", onRetry }) {
  const status = detail?.status || summary?.status || null;
  const metrics = summary?.metrics_available ? summary : null;
  const durationMs = summary?.duration_ms ?? detail?.duration_ms ?? null;
  const [statusLabel, statusColor] = TASK_STATUS[status] || [status || "—", "gray"];

  const identity = detail
    ? [
        ["user_id", summary?.user_id || detail.request?.user_id || "—"],
        ["task_id", detail.task_id],
        [
          "状态",
          <Badge color={statusColor} variant="soft" radius="full">
            {statusLabel}
          </Badge>,
        ],
        ["日期", summary?.date || detail.request?.date || "—"],
        ["策略", summary?.strategy || detail.strategy || "—"],
        ["任务生命周期耗时", ms(durationMs)],
      ]
    : [];

  return (
    <Panel title="单任务结果" className="benchmark-task-result">
      <Flex direction="column" gap="4">
        {error && (
          <Flex align="start" gap="2">
            <Box flexGrow="1">
              <ErrorCallout>{error}</ErrorCallout>
            </Box>
            {onRetry && (
              <Button size="1" variant="soft" color="gray" onClick={onRetry}>
                重试
              </Button>
            )}
          </Flex>
        )}

        {!detail && loading && <Empty state={{ loading: true }} />}
        {!detail && !loading && !error && <Empty>请选择一个测速任务。</Empty>}

        {detail && (
          <>
            <Definition values={identity} />

            {status === "running" && (
              <Flex align="start" gap="2" wrap="wrap">
                <Box flexGrow="1">
                  <Notice>
                    任务仍在运行，性能结果尚未生成，这里不会展示未完成的指标。
                  </Notice>
                </Box>
                {onRetry && (
                  <Button size="1" variant="soft" color="gray" onClick={onRetry}>
                    刷新
                  </Button>
                )}
              </Flex>
            )}

            {status === "failed" && <TaskError error={detail.error || summary?.error} />}

            {status === "succeeded" && !metrics && (
              <Notice>
                该任务没有 timing 数据，无法展示性能指标；仅展示任务基本信息与模型配置。
              </Notice>
            )}

            {status === "succeeded" && metrics && (
              <>
                <Grid columns={{ initial: "2", sm: "3" }} gap="3">
                  <Stat label="任务生命周期耗时" value={ms(durationMs)} />
                  <Stat label="探测总耗时" value={ms(metrics.total_ms)} />
                  <Stat label="Agent 决策耗时" value={ms(metrics.decision_ms)} />
                  <Stat label="输入准备" value={ms(metrics.input_preparation_ms)} />
                  <Stat
                    label="Agent 初始化"
                    value={ms(metrics.groups?.agent_init?.total_ms)}
                  />
                  <Stat label="LLM 耗时" value={ms(metrics.llm?.total_ms)} />
                  <Stat label="非 LLM 耗时" value={ms(metrics.non_llm_ms)} />
                </Grid>
                <Text size="1" color="gray">
                  任务生命周期耗时（duration_ms）包含调度与落盘，探测总耗时（timing.total_ms）
                  为输入准备 + 初始化 + 决策，两者不是同一指标。
                </Text>

                <StageTable metrics={metrics} />
                <GroupTable metrics={metrics} />
              </>
            )}

            {status !== "running" && detail.model && (
              <ModelSection detail={detail} metrics={metrics} />
            )}
          </>
        )}
      </Flex>
    </Panel>
  );
}

/**
 * 单任务结果容器：读取详情与摘要，提供重试与运行中刷新。
 *
 * @param {{ taskId?: string }} props
 */
export function BenchmarkTaskResult({ taskId }) {
  const [detail, setDetail] = useState(null);
  const [summary, setSummary] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);

  useEffect(() => {
    if (!taskId) {
      setDetail(null);
      setSummary(null);
      setError("");
      return undefined;
    }

    const controller = new AbortController();
    let alive = true;
    setLoading(true);
    setError("");
    setDetail((current) => (current && current.task_id === taskId ? current : null));
    setSummary((current) => (current && current.task_id === taskId ? current : null));

    fetchTaskResult(taskId, { signal: controller.signal })
      .then((next) => {
        if (!alive) return;
        setDetail(next.detail);
        setSummary(next.summary);
        setLoading(false);
      })
      .catch((reason) => {
        if (!alive || reason?.name === "AbortError") return;
        setError(reason instanceof Error ? reason.message : "读取测速任务失败");
        setLoading(false);
      });

    return () => {
      alive = false;
      controller.abort();
    };
  }, [taskId, reload]);

  return (
    <BenchmarkTaskResultView
      detail={detail}
      summary={summary}
      loading={loading}
      error={error}
      onRetry={() => setReload((value) => value + 1)}
    />
  );
}
