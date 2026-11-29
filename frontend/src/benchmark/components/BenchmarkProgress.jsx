import React from "react";
import { Badge, Box, Flex, Grid, Progress, Table, Text } from "@radix-ui/themes";
import { useBenchmarkQueue } from "../hooks.js";
import {
  BenchmarkQueueControls,
  ITEM_LABELS,
  STATUS_LABELS,
} from "./BenchmarkQueueControls.jsx";
import { Empty, ErrorCallout, Notice, Panel, Stat } from "../../ui.jsx";
import { n } from "../../lib.js";
import "../benchmark.css";

const QUEUE_COLORS = {
  idle: "gray",
  running: "blue",
  stopping: "amber",
  completed: "green",
  stopped: "gray",
  monitoring_lost: "amber",
  create_unknown: "orange",
  failed: "red",
};

const ITEM_COLORS = {
  pending: "gray",
  creating: "blue",
  running: "blue",
  succeeded: "green",
  failed: "red",
  create_failed: "amber",
  monitoring_lost: "amber",
  create_unknown: "orange",
};

const show = (value) => (value === null || value === undefined || value === "" ? "—" : value);

/**
 * 汇总队列进度。
 *
 * 只有前端已确认终态的任务计入“已处理”：成功、失败、创建失败。
 * `monitoring_lost` / `create_unknown` 的结果未知，不当作失败，单独计为未确认。
 *
 * @param {Array<{ status: string }>} items
 */
export function summarizeQueue(items = []) {
  const counts = {
    pending: 0,
    creating: 0,
    running: 0,
    succeeded: 0,
    failed: 0,
    create_failed: 0,
    monitoring_lost: 0,
    create_unknown: 0,
  };
  for (const item of items) {
    if (counts[item.status] !== undefined) counts[item.status] += 1;
  }

  const total = items.length;
  const processed = counts.succeeded + counts.failed + counts.create_failed;
  const inFlight = counts.creating + counts.running;
  const unconfirmed = counts.monitoring_lost + counts.create_unknown;

  return {
    ...counts,
    total,
    processed,
    inFlight,
    unconfirmed,
    remaining: counts.pending,
    percent: total === 0 ? 0 : Math.round((processed / total) * 100),
  };
}

function ItemBadge({ status }) {
  return (
    <Badge color={ITEM_COLORS[status] || "gray"} variant="soft" size="1" radius="full">
      {ITEM_LABELS[status] || status}
    </Badge>
  );
}

function QueueNotices({ status, paused }) {
  if (status === "stopping") {
    return <Notice>已请求停止后续调度；当前任务仍会继续运行至结束。</Notice>;
  }
  if (status === "monitoring_lost") {
    return (
      <Notice color="red">
        前端暂时无法确认后端任务是否结束，后端任务可能仍在运行。已暂停后续调度
        {paused
          ? `（user_id：${paused.user_id}，task_id：${show(paused.task_id)}）`
          : ""}
        ；请使用上方“恢复监控”确认终态后，再继续创建新任务。
      </Notice>
    );
  }
  if (status === "create_unknown") {
    return (
      <Notice color="red">
        创建结果不确定：无法确认后端是否已创建测速任务
        {paused ? `（user_id：${paused.user_id}）` : ""}
        。已暂停后续调度；请先在测速历史中核对，前端不会自动重试，以免重复创建任务。
      </Notice>
    );
  }
  if (status === "stopped") {
    return (
      <Notice>
        后续任务未提交；已提交的后端任务不会被取消，仍可能在后端继续运行，可在测速历史中查看。
      </Notice>
    );
  }
  if (status === "failed") {
    return (
      <Notice color="red">
        队列异常终止；已提交的后端任务可能仍在运行，请在测速历史中核实。
      </Notice>
    );
  }
  return null;
}

/**
 * 测速队列进度视图（纯展示，便于用 mock 状态验证各分支）。
 *
 * @param {{
 *   queue: {
 *     status: string,
 *     items: Array<{ user_id: string, status: string, task_id: string | null, error: string | null }>,
 *     error?: string,
 *     currentIndex: number | null,
 *   },
 *   onSelectTask?: (taskId: string) => void,
 *   agents?: Array<{ user_id: string }>,
 * }} props
 */
export function BenchmarkProgressView({ queue, onSelectTask, agents = [] }) {
  const { status, items, error, currentIndex } = queue;
  const summary = summarizeQueue(items);
  const current =
    currentIndex === null || currentIndex === undefined ? null : items[currentIndex];
  const paused = items.find(
    (item) => item.status === "monitoring_lost" || item.status === "create_unknown",
  );

  const progressColor =
    status === "monitoring_lost" || status === "create_unknown"
      ? "amber"
      : status === "failed"
        ? "red"
        : status === "completed"
          ? "green"
          : undefined;

  return (
    <Panel title="测速进度" className="benchmark-progress">
      <Flex direction="column" gap="4">
        <BenchmarkQueueControls queue={queue} compact agents={agents} />

        <Flex align="center" gap="3" wrap="wrap">
          <Badge color={QUEUE_COLORS[status] || "gray"} variant="soft" radius="full">
            {STATUS_LABELS[status] || status}
          </Badge>
          {summary.total > 0 && (
            <Text size="2" color="gray" className="tabular">
              已处理 {summary.processed} / {summary.total}
            </Text>
          )}
        </Flex>

        {summary.total > 0 && (
          <Progress
            value={summary.percent}
            size="2"
            color={progressColor}
            aria-label="测速任务进度"
          />
        )}

        <QueueNotices status={status} paused={paused} />

        {summary.total === 0 ? (
          <Empty>
            {status === "idle" ? "尚未启动测速任务。" : "当前队列没有 Agent。"}
          </Empty>
        ) : (
          <>
            <Grid columns={{ initial: "2", sm: "3", md: "5" }} gap="3">
              <Stat label="成功" value={n(summary.succeeded)} />
              <Stat label="失败" value={n(summary.failed)} />
              <Stat label="创建失败" value={n(summary.create_failed)} />
              <Stat label="待执行" value={n(summary.remaining)} />
              <Stat label="状态未确认" value={n(summary.unconfirmed)} />
            </Grid>

            <Flex direction="column" gap="2">
              <Text size="2" weight="medium">
                当前 Agent
              </Text>
              {current ? (
                <Flex gap="5" wrap="wrap">
                  <Flex direction="column" gap="1">
                    <Text size="1" color="gray">
                      user_id
                    </Text>
                    <Text size="2" className="tabular">
                      {current.user_id}
                    </Text>
                  </Flex>
                  <Flex direction="column" gap="1">
                    <Text size="1" color="gray">
                      task_id
                    </Text>
                    <Text size="2" className="tabular">
                      {show(current.task_id)}
                    </Text>
                  </Flex>
                  <Flex direction="column" gap="1">
                    <Text size="1" color="gray">
                      状态
                    </Text>
                    <ItemBadge status={current.status} />
                  </Flex>
                </Flex>
              ) : (
                <Text size="2" color="gray">
                  当前没有执行中的 Agent。
                </Text>
              )}
            </Flex>

            <Box className="scroll-table">
              <Table.Root size="1" variant="ghost" className="benchmark-progress-table">
                <Table.Header>
                  <Table.Row>
                    <Table.ColumnHeaderCell>user_id</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>task_id</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>状态</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>错误信息</Table.ColumnHeaderCell>
                  </Table.Row>
                </Table.Header>
                <Table.Body>
                  {items.map((item, index) => {
                    const selectable = Boolean(onSelectTask && item.task_id);
                    return (
                      <Table.Row
                        key={`${item.user_id}-${index}`}
                        className={selectable ? "clickable-row" : undefined}
                        onClick={selectable ? () => onSelectTask(item.task_id) : undefined}
                      >
                        <Table.RowHeaderCell>
                          <Text size="1" className="tabular">
                            {item.user_id}
                          </Text>
                        </Table.RowHeaderCell>
                        <Table.Cell>
                          <Text size="1" className="tabular">
                            {show(item.task_id)}
                          </Text>
                        </Table.Cell>
                        <Table.Cell>
                          <ItemBadge status={item.status} />
                        </Table.Cell>
                        <Table.Cell>
                          <Text
                            size="1"
                            color="gray"
                            className="benchmark-progress-error"
                            title={item.error || undefined}
                          >
                            {item.error || "—"}
                          </Text>
                        </Table.Cell>
                      </Table.Row>
                    );
                  })}
                </Table.Body>
              </Table.Root>
            </Box>
            {onSelectTask && (
              <Text size="1" color="gray">
                点击带 task_id 的任务行可查看单任务结果。
              </Text>
            )}
          </>
        )}

        <ErrorCallout>{error}</ErrorCallout>
      </Flex>
    </Panel>
  );
}

/**
 * 性能评估的进度与状态展示。队列状态与操作都来自任务四的 `useBenchmarkQueue()`，
 * 不在此处重复实现调度。
 *
 * @param {{
 *   agents?: Array<{ user_id: string }>,
 *   userCount?: number,
 *   date?: string,
 *   debug?: boolean,
 * }} props
 */
export function BenchmarkProgress({ agents = [], userCount, date, debug = false, onSelectTask }) {
  const queue = useBenchmarkQueue({ agents, userCount, date, debug });
  return <BenchmarkProgressView queue={queue} onSelectTask={onSelectTask} agents={agents} />;
}
