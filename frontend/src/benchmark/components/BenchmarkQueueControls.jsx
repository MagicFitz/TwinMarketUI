import React from "react";
import { Button, Flex, Text } from "@radix-ui/themes";
import { useBenchmarkQueue } from "../hooks.js";
import { ErrorCallout, Notice } from "../../ui.jsx";

export const STATUS_LABELS = {
  idle: "待启动",
  running: "串行测速中",
  stopping: "停止后续调度…",
  completed: "全部执行完毕",
  stopped: "已停止后续调度",
  monitoring_lost: "监控中断（已暂停）",
  create_unknown: "创建结果未知（已暂停）",
  failed: "队列异常终止",
};

export const ITEM_LABELS = {
  pending: "待执行",
  creating: "创建任务中",
  running: "运行中",
  succeeded: "成功",
  failed: "失败",
  create_failed: "创建失败",
  create_unknown: "创建结果未知",
  monitoring_lost: "监控中断",
};

const FINISHED = new Set(["succeeded", "failed", "create_failed"]);

/**
 * 队列控制：启动、停止后续调度、恢复监控。
 *
 * 传入 `queue` 时复用外部 Hook 实例，不重复创建队列；独立使用时由内部
 * `OwnedQueueControls` 创建一个自己的队列。`compact` 只保留按钮，状态、
 * 计数与提示交给外层组件呈现。
 *
 * @param {{
 *   agents?: Array<{ user_id: string }>,
 *   userCount?: number,
 *   date?: string,
 *   debug?: boolean,
 *   queue?: ReturnType<typeof useBenchmarkQueue>,
 *   compact?: boolean,
 * }} props
 */
export function BenchmarkQueueControls({ queue, compact = false, agents = [], ...props }) {
  if (queue) {
    return (
      <QueueControlsBar queue={queue} compact={compact} agentsCount={agents.length} />
    );
  }
  return <OwnedQueueControls {...props} agents={agents} compact={compact} />;
}

function OwnedQueueControls({ agents = [], userCount, date, debug = false, compact = false }) {
  const queue = useBenchmarkQueue({ agents, userCount, date, debug });
  return <QueueControlsBar queue={queue} compact={compact} agentsCount={agents.length} />;
}

function QueueControlsBar({ queue, compact = false, agentsCount = 0 }) {
  const finished = queue.items.filter((item) => FINISHED.has(item.status)).length;
  const current = queue.currentIndex === null ? null : queue.items[queue.currentIndex];
  const paused = queue.items.find(
    (item) => item.status === "monitoring_lost" || item.status === "create_unknown",
  );
  const pausedRef = paused
    ? [
        paused.task_id ? `task_id：${paused.task_id}` : null,
        paused.user_id ? `user_id：${paused.user_id}` : null,
      ]
        .filter(Boolean)
        .join("，")
    : "";

  return (
    <Flex direction="column" gap="2" className="benchmark-queue-controls">
      <Flex align="center" gap="3" wrap="wrap">
        <Button onClick={queue.start} disabled={queue.isActive || agentsCount === 0}>
          启动测速
        </Button>
        {queue.status === "running" && (
          <Button variant="soft" color="red" onClick={queue.stop}>
            停止后续调度
          </Button>
        )}
        {queue.status === "monitoring_lost" && (
          <Button variant="soft" onClick={queue.resume}>
            恢复监控
          </Button>
        )}
        {!compact && (
          <>
            <Text size="2" color="gray">
              {STATUS_LABELS[queue.status] || queue.status}
            </Text>
            {queue.items.length > 0 && (
              <Text size="2" color="gray">
                已完成 {finished}/{queue.items.length}
              </Text>
            )}
            {current && (
              <Text size="2">
                当前：{current.user_id}（{ITEM_LABELS[current.status] || current.status}）
              </Text>
            )}
          </>
        )}
      </Flex>

      {!compact && (
        <>
          {queue.status === "stopping" && (
            <Notice>已停止后续调度；当前任务仍会继续运行至结束。</Notice>
          )}
          {queue.status === "monitoring_lost" && (
            <Notice color="red">
              前端暂时无法确认后端任务是否结束，任务可能仍在运行。已暂停后续调度
              {pausedRef ? `（${pausedRef}）` : ""}
              ；请在“恢复监控”确认终态前不要创建新任务。
            </Notice>
          )}
          {queue.status === "create_unknown" && (
            <Notice color="red">
              无法确认后端是否已创建测速任务
              {pausedRef ? `（${pausedRef}）` : ""}
              ，已暂停后续调度。请先在测速历史中核实，避免重复创建。
            </Notice>
          )}
          {queue.status === "stopped" && (
            <Notice>
              后续任务未提交；已提交任务仍在后端继续运行，可在历史记录中查看。
            </Notice>
          )}
          <ErrorCallout>{queue.error}</ErrorCallout>
        </>
      )}
    </Flex>
  );
}
