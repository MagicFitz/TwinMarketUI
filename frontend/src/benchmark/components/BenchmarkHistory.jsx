import React, { useEffect, useState } from "react";
import {
  Badge,
  Box,
  Button,
  Checkbox,
  Flex,
  Grid,
  SegmentedControl,
  Table,
  Text,
} from "@radix-ui/themes";
import { getBenchmarkSummary, listBenchmarkTasks } from "../api.js";
import { BenchmarkCompare } from "./BenchmarkCompare.jsx";
import { ITEM_LABELS } from "./BenchmarkQueueControls.jsx";
import { STAGE_LABELS } from "./BenchmarkTaskResult.jsx";
import { Empty, ErrorCallout, Panel, Stat } from "../../ui.jsx";
import { n } from "../../lib.js";
import "../benchmark.css";

/**
 * 历史测速记录与历史汇总。
 *
 * 数据全部来自：
 * - GET /api/benchmark/tasks（分页 + 状态筛选）
 * - GET /api/benchmark/summary（后端已完成统计聚合）
 *
 * 前端不重新计算平均值、占比或阶段统计；缺失值显示为 “—”。
 * 后端任务状态只有 running / succeeded / failed；monitoring_lost、
 * create_unknown 是前端队列状态，仅做兜底映射，不会出现在后端历史中。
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

const PAGE_SIZE = 20;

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

/** 同时读取当前页列表与历史汇总。 */
export async function fetchHistory({ page, pageSize = PAGE_SIZE, status, signal } = {}) {
  const [list, summary] = await Promise.all([
    listBenchmarkTasks({ page, page_size: pageSize, status: status || undefined, signal }),
    getBenchmarkSummary({ signal }),
  ]);
  return { list, summary };
}

function SummarySection({ summary }) {
  const counts = summary?.status_counts || {};
  const perf = summary?.performance || {};
  const stages = perf.stages || {};
  const stageRows = [
    ...STAGE_ORDER.filter((name) => name in stages),
    ...Object.keys(stages).filter((name) => !STAGE_ORDER.includes(name)),
  ];

  const stats = [
    ["历史任务", n(counts.total)],
    ["成功", n(counts.succeeded)],
    ["失败", n(counts.failed)],
    ["运行中", n(counts.running)],
    ["性能统计样本", n(perf.sample_size)],
    ["平均任务耗时", ms(perf.duration_ms?.avg)],
    ["平均探测耗时", ms(perf.total_ms?.avg)],
    ["平均决策耗时", ms(perf.decision_ms?.avg)],
    ["平均 LLM 耗时", ms(perf.llm_ms?.avg)],
    ["LLM 平均占比", pct(perf.llm_share_pct?.avg)],
    ["LLM 调用合计", n(perf.llm_calls?.sum)],
    ["LLM 失败调用", n(perf.llm_failed_calls)],
  ];

  return (
    <Flex direction="column" gap="3">
      <Grid columns={{ initial: "2", sm: "3", md: "4" }} gap="3">
        {stats.map(([label, value]) => (
          <Stat key={label} label={label} value={value} />
        ))}
      </Grid>
      {counts.other > 0 && (
        <Text size="1" color="gray">
          另有 {n(counts.other)} 个任务处于后端未归类的状态。
        </Text>
      )}
      <Text size="1" color="gray">
        性能统计只包含 succeeded 且带 timing 的任务
        {perf.excluded_succeeded_without_timing > 0
          ? `（另有 ${n(perf.excluded_succeeded_without_timing)} 个成功任务没有 timing，未纳入）`
          : ""}
        ；任务耗时（duration_ms）与探测耗时（timing.total_ms）口径不同，分开展示。
      </Text>

      {stageRows.length > 0 ? (
        <Box className="scroll-table">
          <Table.Root size="1" variant="ghost" className="benchmark-history-table">
            <Table.Header>
              <Table.Row>
                <Table.ColumnHeaderCell>阶段</Table.ColumnHeaderCell>
                <Table.ColumnHeaderCell>样本数</Table.ColumnHeaderCell>
                <Table.ColumnHeaderCell>平均</Table.ColumnHeaderCell>
                <Table.ColumnHeaderCell>最小</Table.ColumnHeaderCell>
                <Table.ColumnHeaderCell>最大</Table.ColumnHeaderCell>
              </Table.Row>
            </Table.Header>
            <Table.Body>
              {stageRows.map((name) => {
                const item = stages[name] || {};
                return (
                  <Table.Row key={name}>
                    <Table.RowHeaderCell>
                      <Text size="1">{STAGE_LABELS[name] || name}</Text>
                    </Table.RowHeaderCell>
                    <Table.Cell>
                      <Text size="1" className="tabular">
                        {n(item.samples)}
                      </Text>
                    </Table.Cell>
                    <Table.Cell>
                      <Text size="1" className="tabular">
                        {ms(item.avg_ms)}
                      </Text>
                    </Table.Cell>
                    <Table.Cell>
                      <Text size="1" className="tabular">
                        {ms(item.min_ms)}
                      </Text>
                    </Table.Cell>
                    <Table.Cell>
                      <Text size="1" className="tabular">
                        {ms(item.max_ms)}
                      </Text>
                    </Table.Cell>
                  </Table.Row>
                );
              })}
            </Table.Body>
          </Table.Root>
        </Box>
      ) : (
        <Text size="2" color="gray">
          暂无阶段汇总数据。
        </Text>
      )}
      <Text size="1" color="gray">
        阶段统计由后端按成功任务的已有值计算（每阶段样本数可能不同），前端不重新聚合。
      </Text>
    </Flex>
  );
}

/**
 * 历史视图（纯展示），便于用 mock 响应验证各分支。
 *
 * @param {{
 *   list: import("../contracts.js").BenchmarkTaskList | null,
 *   summary: import("../contracts.js").BenchmarkHistorySummary | null,
 *   loading?: boolean,
 *   error?: string,
 *   page?: number,
 *   pageSize?: number,
 *   status?: string,
 *   onStatusChange?: (status: string) => void,
 *   onPageChange?: (page: number) => void,
 *   onRetry?: () => void,
 *   selectedTaskId?: string | null,
 *   onSelectTask?: (taskId: string) => void,
 *   compareIds?: string[],
 *   onToggleCompare?: (taskId: string) => void,
 *   onCompare?: () => void,
 * }} props
 */
export function BenchmarkHistoryView({
  list,
  summary,
  loading = false,
  error = "",
  page = 1,
  pageSize = PAGE_SIZE,
  status = "",
  onStatusChange,
  onPageChange,
  onRetry,
  selectedTaskId = null,
  onSelectTask,
  compareIds = [],
  onToggleCompare,
  onCompare,
}) {
  const total = list?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const items = list?.items ?? [];
  const canCompare = compareIds.length >= 2;

  return (
    <Panel title="历史测速记录" className="benchmark-history">
      <Flex direction="column" gap="4">
        <Flex align="center" justify="between" gap="3" wrap="wrap">
          <SegmentedControl.Root
            size="1"
            value={status || "all"}
            onValueChange={(value) => onStatusChange?.(value === "all" ? "" : value)}
          >
            <SegmentedControl.Item value="all">全部</SegmentedControl.Item>
            <SegmentedControl.Item value="running">运行中</SegmentedControl.Item>
            <SegmentedControl.Item value="succeeded">成功</SegmentedControl.Item>
            <SegmentedControl.Item value="failed">失败</SegmentedControl.Item>
          </SegmentedControl.Root>
          <Flex align="center" gap="2">
            {!canCompare && (
              <Text size="1" color="gray">
                至少选择两个任务才能比较
              </Text>
            )}
            <Button
              size="1"
              variant="soft"
              color="gray"
              disabled={!canCompare}
              onClick={onCompare}
            >
              比较所选（{compareIds.length}）
            </Button>
          </Flex>
        </Flex>

        {compareIds.length > 0 && (
          <Text
            size="1"
            color="gray"
            className="benchmark-selection-summary"
            title={compareIds.join("、")}
          >
            已选 {compareIds.length} 个任务（跨页保留）：{clip(compareIds.join("、"), 120)}
          </Text>
        )}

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

        {summary && <SummarySection summary={summary} />}

        {!list && loading && <Empty state={{ loading: true }} />}
        {list && items.length === 0 && !loading && <Empty>暂无历史测速记录。</Empty>}

        {items.length > 0 && (
          <>
            <Box className="scroll-table">
              <Table.Root size="1" variant="ghost" className="benchmark-history-table">
                <Table.Header>
                  <Table.Row>
                    <Table.ColumnHeaderCell aria-label="选择" />
                    <Table.ColumnHeaderCell>task_id</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>user_id</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>执行日期</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>状态</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>任务耗时</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>探测耗时</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>LLM 调用</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>模型</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>错误信息</Table.ColumnHeaderCell>
                  </Table.Row>
                </Table.Header>
                <Table.Body>
                  {items.map((item) => (
                    <Table.Row
                      key={item.task_id}
                      className={
                        selectedTaskId === item.task_id ? "clickable-row is-selected" : "clickable-row"
                      }
                      onClick={() => onSelectTask?.(item.task_id)}
                    >
                      <Table.Cell onClick={(event) => event.stopPropagation()}>
                        <Checkbox
                          checked={compareIds.includes(item.task_id)}
                          onCheckedChange={() => onToggleCompare?.(item.task_id)}
                          aria-label={`选择 ${item.task_id} 进行比较`}
                        />
                      </Table.Cell>
                      <Table.RowHeaderCell>
                        <Text size="1" className="tabular">
                          {item.task_id}
                        </Text>
                      </Table.RowHeaderCell>
                      <Table.Cell>
                        <Text size="1" className="tabular">
                          {item.user_id}
                        </Text>
                      </Table.Cell>
                      <Table.Cell>
                        <Text size="1">{show(item.date)}</Text>
                      </Table.Cell>
                      <Table.Cell>
                        <StatusBadge status={item.status} />
                      </Table.Cell>
                      <Table.Cell>
                        <Text size="1" className="tabular">
                          {ms(item.duration_ms)}
                        </Text>
                      </Table.Cell>
                      <Table.Cell>
                        <Text size="1" className="tabular">
                          {ms(item.total_ms)}
                        </Text>
                      </Table.Cell>
                      <Table.Cell>
                        <Text size="1" className="tabular">
                          {n(item.llm_calls)}
                          {item.llm_failed > 0 ? `（失败 ${n(item.llm_failed)}）` : ""}
                        </Text>
                      </Table.Cell>
                      <Table.Cell>
                        <Text size="1">{show(item.model_name)}</Text>
                      </Table.Cell>
                      <Table.Cell>
                        <Text
                          size="1"
                          color="gray"
                          className="benchmark-history-error"
                          title={item.error_message || undefined}
                        >
                          {clip(item.error_message)}
                        </Text>
                      </Table.Cell>
                    </Table.Row>
                  ))}
                </Table.Body>
              </Table.Root>
            </Box>

            <Flex align="center" justify="between" gap="2" wrap="wrap">
              <Text size="1" color="gray">
                第 {page} / {totalPages} 页 · 共 {n(total)} 条
                {loading ? " · 更新中…" : ""}
              </Text>
              <Flex gap="2">
                <Button
                  size="1"
                  variant="soft"
                  color="gray"
                  disabled={page <= 1}
                  onClick={() => onPageChange?.(page - 1)}
                >
                  上一页
                </Button>
                <Button
                  size="1"
                  variant="soft"
                  color="gray"
                  disabled={page >= totalPages}
                  onClick={() => onPageChange?.(page + 1)}
                >
                  下一页
                </Button>
              </Flex>
            </Flex>
          </>
        )}
      </Flex>
    </Panel>
  );
}

/**
 * 历史记录容器：分页、状态筛选、单选（供单任务结果）与多选比较。
 *
 * @param {{
 *   selectedTaskId?: string | null,
 *   onSelectTask?: (taskId: string) => void,
 *   pageSize?: number,
 * }} props
 */
export function BenchmarkHistory({
  selectedTaskId = null,
  onSelectTask,
  pageSize = PAGE_SIZE,
}) {
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState("");
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const [selectedIds, setSelectedIds] = useState([]);
  const [compareIds, setCompareIds] = useState([]);

  useEffect(() => {
    const controller = new AbortController();
    let alive = true;
    setLoading(true);
    setError("");

    fetchHistory({ page, pageSize, status, signal: controller.signal })
      .then((next) => {
        if (!alive) return;
        setData(next);
        setLoading(false);
      })
      .catch((reason) => {
        if (!alive || reason?.name === "AbortError") return;
        setError(reason instanceof Error ? reason.message : "读取历史测速记录失败");
        setLoading(false);
      });

    return () => {
      alive = false;
      controller.abort();
    };
  }, [page, pageSize, status, reload]);

  const toggleCompare = (taskId) => {
    setSelectedIds((current) =>
      current.includes(taskId) ? current.filter((id) => id !== taskId) : [...current, taskId],
    );
  };

  return (
    <Flex direction="column" gap="4">
      <BenchmarkHistoryView
        list={data?.list ?? null}
        summary={data?.summary ?? null}
        loading={loading}
        error={error}
        page={page}
        pageSize={pageSize}
        status={status}
        onStatusChange={(next) => {
          setPage(1);
          setStatus(next);
        }}
        onPageChange={setPage}
        onRetry={() => setReload((value) => value + 1)}
        selectedTaskId={selectedTaskId}
        onSelectTask={onSelectTask}
        compareIds={selectedIds}
        onToggleCompare={toggleCompare}
        onCompare={() => setCompareIds([...selectedIds])}
      />
      {compareIds.length >= 2 && <BenchmarkCompare taskIds={compareIds} />}
    </Flex>
  );
}
