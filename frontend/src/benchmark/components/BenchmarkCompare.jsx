import React, { useEffect, useState } from "react";
import { Badge, Box, Button, Flex, Table, Text } from "@radix-ui/themes";
import { compareBenchmarkTasks } from "../api.js";
import { ITEM_LABELS } from "./BenchmarkQueueControls.jsx";
import { STAGE_LABELS } from "./BenchmarkTaskResult.jsx";
import { Empty, ErrorCallout, Notice, Panel } from "../../ui.jsx";
import { n } from "../../lib.js";
import "../benchmark.css";

/**
 * 多任务性能比较。
 *
 * 数据全部来自 GET /api/benchmark/compare（compareBenchmarkTasks）：
 * 阶段已由后端按统一顺序对齐，缺失阶段为 null；占比、聚合值均由后端计算，
 * 前端只负责展示，不重算任何统计量。
 */

const STATUS_COLORS = {
  running: "blue",
  succeeded: "green",
  failed: "red",
  create_failed: "amber",
  monitoring_lost: "amber",
  create_unknown: "orange",
  pending: "gray",
  creating: "blue",
};

const ms = (value) => (value === null || value === undefined ? "—" : `${n(value)} ms`);
const pct = (value) => (value === null || value === undefined ? "—" : `${n(value)}%`);
const show = (value) => (value === null || value === undefined || value === "" ? "—" : value);
const clip = (text, max = 120) => {
  if (!text) return "—";
  return text.length > max ? `${text.slice(0, max)}…` : text;
};

function StatusBadge({ status }) {
  return (
    <Badge color={STATUS_COLORS[status] || "gray"} variant="soft" radius="full">
      {ITEM_LABELS[status] || status || "—"}
    </Badge>
  );
}

export function fetchCompare(taskIds, { signal } = {}) {
  return compareBenchmarkTasks(taskIds, { signal });
}

/**
 * 比较视图（纯展示），便于用 mock 响应验证各分支。
 *
 * @param {{
 *   taskIds?: string[],
 *   result?: import("../contracts.js").BenchmarkCompareResult | null,
 *   loading?: boolean,
 *   error?: string,
 *   onRetry?: () => void,
 * }} props
 */
export function BenchmarkCompareView({
  taskIds = [],
  result = null,
  loading = false,
  error = "",
  onRetry,
}) {
  const tasks = result?.tasks ?? [];
  const stageNames = result?.stage_names ?? [];

  return (
    <Panel title="多任务比较" className="benchmark-compare">
      <Flex direction="column" gap="4">
        {taskIds.length < 2 && <Empty>至少选择两个任务才能比较。</Empty>}

        {taskIds.length >= 2 && error && (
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

        {taskIds.length >= 2 && !result && loading && <Empty state={{ loading: true }} />}

        {taskIds.length >= 2 && result && (
          <>
            {result.missing?.length > 0 && (
              <Notice color="red">以下任务不在后端记录中：{result.missing.join("、")}</Notice>
            )}
            {tasks.some((task) => !task.metrics_available) && (
              <Notice color="amber">
                部分任务没有 timing 数据（
                {tasks
                  .filter((task) => !task.metrics_available)
                  .map((task) => task.task_id)
                  .join("、")}
                ），其指标显示为 “—”。
              </Notice>
            )}

            <Box className="scroll-table">
              <Table.Root size="1" variant="ghost" className="benchmark-compare-table">
                <Table.Header>
                  <Table.Row>
                    <Table.ColumnHeaderCell>任务</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>user_id</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>状态</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>策略</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>模型</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>任务耗时</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>探测总耗时</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>决策耗时</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>LLM 耗时</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>非 LLM 耗时</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>LLM 调用</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>缺失阶段</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>错误信息</Table.ColumnHeaderCell>
                  </Table.Row>
                </Table.Header>
                <Table.Body>
                  {tasks.map((task) => (
                    <Table.Row key={task.task_id}>
                      <Table.RowHeaderCell>
                        <Text size="1" className="tabular">
                          {task.task_id}
                        </Text>
                      </Table.RowHeaderCell>
                      <Table.Cell>
                        <Text size="1" className="tabular">
                          {show(task.user_id)}
                        </Text>
                      </Table.Cell>
                      <Table.Cell>
                        <StatusBadge status={task.status} />
                      </Table.Cell>
                      <Table.Cell>
                        <Text size="1">{show(task.strategy)}</Text>
                      </Table.Cell>
                      <Table.Cell>
                        <Text size="1">{show(task.model_name)}</Text>
                      </Table.Cell>
                      <Table.Cell>
                        <Text size="1" className="tabular">
                          {ms(task.duration_ms)}
                        </Text>
                      </Table.Cell>
                      <Table.Cell>
                        <Text size="1" className="tabular">
                          {ms(task.total_ms)}
                        </Text>
                      </Table.Cell>
                      <Table.Cell>
                        <Text size="1" className="tabular">
                          {ms(task.decision_ms)}
                        </Text>
                      </Table.Cell>
                      <Table.Cell>
                        <Text size="1" className="tabular">
                          {ms(task.llm?.total_ms)}
                        </Text>
                      </Table.Cell>
                      <Table.Cell>
                        <Text size="1" className="tabular">
                          {ms(task.non_llm_ms)}
                        </Text>
                      </Table.Cell>
                      <Table.Cell>
                        <Text size="1" className="tabular">
                          {n(task.llm_calls)}
                          {task.llm_failed > 0 ? `（失败 ${n(task.llm_failed)}）` : ""}
                        </Text>
                      </Table.Cell>
                      <Table.Cell>
                        <Text size="1" color="gray">
                          {task.missing_stages?.length ? task.missing_stages.join("、") : "—"}
                        </Text>
                      </Table.Cell>
                      <Table.Cell>
                        <Text
                          size="1"
                          color="gray"
                          className="benchmark-compare-error"
                          title={task.error_message || undefined}
                        >
                          {clip(task.error_message)}
                        </Text>
                      </Table.Cell>
                    </Table.Row>
                  ))}
                </Table.Body>
              </Table.Root>
            </Box>
            <Text size="1" color="gray">
              所有数值来自后端比较结果，前端不重新聚合；任务耗时（duration_ms）与探测总耗时
              （timing.total_ms）口径不同，分开展示。
            </Text>

            <Flex direction="column" gap="2">
              <Text size="2" weight="medium">
                阶段耗时对比
              </Text>
              {stageNames.length === 0 ? (
                <Text size="2" color="gray">
                  后端没有返回可比较的阶段。
                </Text>
              ) : (
                <Box className="scroll-table">
                  <Table.Root size="1" variant="ghost" className="benchmark-compare-table">
                    <Table.Header>
                      <Table.Row>
                        <Table.ColumnHeaderCell>阶段</Table.ColumnHeaderCell>
                        {tasks.map((task) => (
                          <Table.ColumnHeaderCell key={task.task_id}>
                            {task.task_id}
                          </Table.ColumnHeaderCell>
                        ))}
                      </Table.Row>
                    </Table.Header>
                    <Table.Body>
                      {stageNames.map((name) => (
                        <Table.Row key={name}>
                          <Table.RowHeaderCell>
                            <Text size="1">{STAGE_LABELS[name] || name}</Text>
                          </Table.RowHeaderCell>
                          {tasks.map((task) => {
                            const stage = task.stages?.[name] || null;
                            return (
                              <Table.Cell key={`${task.task_id}-${name}`}>
                                <Text size="1" className="tabular">
                                  {stage
                                    ? `${ms(stage.total_ms)} / ${pct(stage.share_of_decision_pct)}`
                                    : "—"}
                                </Text>
                              </Table.Cell>
                            );
                          })}
                        </Table.Row>
                      ))}
                    </Table.Body>
                  </Table.Root>
                </Box>
              )}
              <Text size="1" color="gray">
                阶段按后端统一顺序对齐；缺失阶段为 null，显示为 “—”，不视为 0；占比分母为
                decision_ms。
              </Text>
            </Flex>
          </>
        )}
      </Flex>
    </Panel>
  );
}

/**
 * 比较容器：至少两个任务才发起请求；失败可重试。
 *
 * @param {{ taskIds?: string[] }} props
 */
export function BenchmarkCompare({ taskIds = [] }) {
  const idsKey = taskIds.join(",");
  const [result, setResult] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const ids = idsKey ? idsKey.split(",") : [];
    if (ids.length < 2) {
      setResult(null);
      setLoading(false);
      setError("");
      return undefined;
    }

    const controller = new AbortController();
    let alive = true;
    setLoading(true);
    setError("");
    setResult((current) => current || null);

    fetchCompare(ids, { signal: controller.signal })
      .then((next) => {
        if (!alive) return;
        setResult(next);
        setLoading(false);
      })
      .catch((reason) => {
        if (!alive || reason?.name === "AbortError") return;
        setError(reason instanceof Error ? reason.message : "比较多任务失败");
        setLoading(false);
      });

    return () => {
      alive = false;
      controller.abort();
    };
  }, [idsKey, reload]);

  return (
    <BenchmarkCompareView
      taskIds={taskIds}
      result={result}
      loading={loading}
      error={error}
      onRetry={() => setReload((value) => value + 1)}
    />
  );
}
