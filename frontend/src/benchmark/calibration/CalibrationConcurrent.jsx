import React, { useState } from "react";
import {
  Box,
  Button,
  Checkbox,
  Flex,
  Grid,
  Select,
  Table,
  Tabs,
  Text,
} from "@radix-ui/themes";
import { Definition, ErrorCallout, Notice, Panel, Stat } from "../../ui.jsx";
import { stamp } from "../../lib.js";
import {
  boolText,
  ConfirmDialog,
  errorText,
  msText,
  num,
  StatusPill,
  TokenNote,
} from "./shared.jsx";

const LEVEL_PRESETS = [
  { value: "2,4", label: "2、4" },
  { value: "2", label: "仅 2" },
  { value: "4", label: "仅 4" },
  { value: "2,4,8", label: "2、4、8" },
];

const parseLevels = (value) =>
  value
    .split(",")
    .map((item) => Number(item))
    .filter((item) => Number.isInteger(item) && item > 0);

const shortHash = (value) =>
  typeof value === "string" && value.length > 12 ? `${value.slice(0, 12)}…` : value || "—";

/**
 * 受控并发校准视图。
 *
 * 执行前必须确认 Agent 数量与梯度，弹窗会明确写出真实调用与费用；
 * 完成后不允许在同一任务上重复执行，`force` 仅在上次中断/失败时可用。
 */
export function CalibrationConcurrentView({ calibration, onRun, busy, actionError }) {
  const [open, setOpen] = useState(false);
  const [force, setForce] = useState(false);
  const [agentCount, setAgentCount] = useState("4");
  const [levelValue, setLevelValue] = useState("2,4");

  const concurrent = calibration?.concurrent_calibration || null;
  const levels = concurrent?.concurrency_levels || [];
  const summary = concurrent?.summary || null;
  const status = concurrent?.status || "configured";
  const running = busy === "concurrent";
  const completed = status === "succeeded";
  const forceAllowed = status === "running" || status === "failed";
  const warmupReady = calibration?.warmup?.status === "succeeded";

  const plannedLevels = parseLevels(levelValue);
  const plannedAgents = Number(agentCount) * plannedLevels.length;
  const warmupCalls = (calibration?.warmup?.agents || [])
    .map((agent) => agent.llm_calls)
    .filter((value) => typeof value === "number");
  const averageCalls =
    warmupCalls.length > 0
      ? warmupCalls.reduce((total, value) => total + value, 0) / warmupCalls.length
      : null;
  const callText =
    averageCalls === null
      ? "每次决策的调用次数以实际模型为准"
      : `约 ${Math.round(plannedAgents * averageCalls)} 次 LLM 调用`;

  const confirm = () => {
    setOpen(false);
    onRun?.({
      agentCount: Number(agentCount),
      levels: plannedLevels,
      force: forceAllowed ? force : false,
    });
  };

  return (
    <Panel
      title="并发校准"
      actions={
        <Flex gap="2" align="center" wrap="wrap">
          <StatusPill status={status} />
          {running && <Text size="1" color="blue">执行中…</Text>}
        </Flex>
      }
      className="benchmark-calibration"
    >
      <Flex direction="column" gap="4">
        <Notice>
          并发校准会让同一组 Agent 在每个并发梯度各执行一次真实决策，发起真实 LLM 调用并产生费用。
          页面加载、切换历史与查看结果都不会触发执行。
        </Notice>

        {!warmupReady && (
          <Notice color="amber">
            需要先完成串行预热（成功）才能执行并发校准；预热用于确认模型与样本可用。
          </Notice>
        )}

        <Grid columns={{ initial: "1", sm: "2", md: "3" }} gap="4">
          <Flex direction="column" gap="1">
            <Text size="2" weight="medium">
              Agent 数量（每个梯度）
            </Text>
            <Select.Root value={agentCount} onValueChange={setAgentCount} disabled={running || completed}>
              <Select.Trigger aria-label="并发校准 Agent 数量" />
              <Select.Content>
                {[2, 3, 4, 5, 6, 7, 8].map((value) => (
                  <Select.Item key={value} value={String(value)}>
                    {value} 个
                  </Select.Item>
                ))}
              </Select.Content>
            </Select.Root>
          </Flex>
          <Flex direction="column" gap="1">
            <Text size="2" weight="medium">
              并发梯度
            </Text>
            <Select.Root value={levelValue} onValueChange={setLevelValue} disabled={running || completed}>
              <Select.Trigger aria-label="并发梯度" />
              <Select.Content>
                {LEVEL_PRESETS.map((preset) => (
                  <Select.Item key={preset.value} value={preset.value}>
                    {preset.label}
                  </Select.Item>
                ))}
              </Select.Content>
            </Select.Root>
          </Flex>
          <Flex direction="column" gap="1" justify="end">
            <Button
              variant={completed ? "soft" : "solid"}
              color={completed ? "gray" : undefined}
              disabled={running || completed || !warmupReady}
              onClick={() => {
                setForce(false);
                setOpen(true);
              }}
            >
              {running ? "校准执行中…" : completed ? "并发校准已完成" : "执行并发校准"}
            </Button>
            <Text size="1" color="gray">
              预计 {plannedAgents} 次 Agent 运行，{callText}。
            </Text>
          </Flex>
        </Grid>

        {completed && (
          <Text size="1" color="gray">
            已完成。需要新的梯度或更多 Agent 时请新建校准任务，避免覆盖同一份历史结果。
          </Text>
        )}
        {forceAllowed && (
          <Text size="1" color="amber">
            上次执行未正常结束：可在确认弹窗中勾选“强制重跑”，会重新产生真实调用与费用。
          </Text>
        )}

        <ErrorCallout>{actionError}</ErrorCallout>
        {concurrent?.error && (
          <Notice color="red">并发校准错误：{errorText(concurrent.error)}</Notice>
        )}
        {concurrent?.stopped_early && (
          <Notice color="amber">
            因某个梯度失败率过高，已提前停止更高梯度的执行；已完成梯度的数据仍可用于对比。
          </Notice>
        )}

        {!concurrent ? (
          <Text size="2" color="gray">
            尚未执行并发校准：没有实测吞吐量，无法估算正式实验耗时。
          </Text>
        ) : (
          <>
            <Grid columns={{ initial: "2", sm: "3", md: "5" }} gap="3">
              <Stat label="成功 Agent" value={num(summary?.total_success_agents, 0)} />
              <Stat label="失败 Agent" value={num(summary?.total_failed_agents, 0)} />
              <Stat label="超时 / 限流" value={`${num(summary?.total_timeout_agents, 0)} / ${num(summary?.total_rate_limited_agents, 0)}`} />
              <Stat label="实际最大并发" value={num(summary?.max_actual_concurrency, 0)} />
              <Stat label="吞吐提升" value={summary?.throughput_gain_pct == null ? "—" : `${num(summary.throughput_gain_pct, 2)}%`} />
            </Grid>

            <Grid columns={{ initial: "1", sm: "2" }} gap="3">
              <Definition
                values={[
                  ["执行记录", `第 ${num(concurrent.attempt, 0)} 次`],
                  ["计划梯度", (concurrent.levels_planned || []).join("、") || "—"],
                  ["完成梯度", (summary?.levels_completed || []).map((item) => num(item, 0)).join("、") || "—"],
                  ["每梯度 Agent 数", num(concurrent.agent_count, 0)],
                  ["开始时间", stamp(concurrent.created_at)],
                  ["结束时间", stamp(concurrent.finished_at)],
                ]}
              />
              <Definition
                values={[
                  ["模型指纹", shortHash(concurrent.model_fingerprint)],
                  ["源库未修改", boolText(concurrent.source_db_unchanged)],
                  ["参与 Agent", num((concurrent.batch_user_ids || []).length, 0)],
                  ["排除预热 Agent", num((concurrent.excluded_warmup_user_ids || []).length, 0)],
                  ["全部 Agent 源库未变", boolText(summary?.all_agents_seed_unchanged)],
                  ["执行过程", concurrent.stopped_early ? "提前停止" : "按计划完成"],
                ]}
              />
            </Grid>

            <Box className="scroll-table">
              <Table.Root size="1" variant="ghost" className="benchmark-calibration-table">
                <Table.Header>
                  <Table.Row>
                    <Table.ColumnHeaderCell>梯度</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>状态</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>计划 / 执行</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>成功 / 失败</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>超时 / 限流</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>实际最大并发</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>并发匹配</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>墙钟耗时</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>成功吞吐量（决策/秒）</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>均值 / P90 决策耗时</Table.ColumnHeaderCell>
                  </Table.Row>
                </Table.Header>
                <Table.Body>
                  {levels.length === 0 ? (
                    <Table.Row>
                      <Table.Cell colSpan={10}>
                        <Text size="1" color="gray">
                          没有已落盘的梯度结果。
                        </Text>
                      </Table.Cell>
                    </Table.Row>
                  ) : (
                    levels.map((level) => (
                      <Table.Row key={level.concurrency_level}>
                        <Table.RowHeaderCell className="tabular">
                          {num(level.concurrency_level, 0)}
                        </Table.RowHeaderCell>
                        <Table.Cell>
                          <StatusPill status={level.status} />
                        </Table.Cell>
                        <Table.Cell className="tabular">
                          {num(level.planned_agents, 0)} / {num(level.executed_agents, 0)}
                        </Table.Cell>
                        <Table.Cell className="tabular">
                          {num(level.success_agents, 0)} / {num(level.failed_agents, 0)}
                        </Table.Cell>
                        <Table.Cell className="tabular">
                          {num(level.timeout_agents, 0)} / {num(level.rate_limited_agents, 0)}
                        </Table.Cell>
                        <Table.Cell className="tabular">{num(level.max_actual_concurrency, 0)}</Table.Cell>
                        <Table.Cell>{level.concurrency_match == null ? "—" : level.concurrency_match ? "匹配" : "未达预期"}</Table.Cell>
                        <Table.Cell className="tabular">{msText(level.total_wall_time_ms)}</Table.Cell>
                        <Table.Cell className="tabular">{num(level.successful_throughput, 4)}</Table.Cell>
                        <Table.Cell className="tabular">
                          {msText(level.mean_agent_duration_ms)} /{" "}
                          {level.p90_available === false ? "样本不足" : msText(level.p90_agent_duration_ms)}
                        </Table.Cell>
                      </Table.Row>
                    ))
                  )}
                </Table.Body>
              </Table.Root>
            </Box>

            {levels.length > 0 && (
              <Tabs.Root defaultValue={String(levels[0].concurrency_level)}>
                <Tabs.List>
                  {levels.map((level) => (
                    <Tabs.Trigger key={level.concurrency_level} value={String(level.concurrency_level)}>
                      梯度 {level.concurrency_level}
                    </Tabs.Trigger>
                  ))}
                </Tabs.List>
                {levels.map((level) => (
                  <Tabs.Content key={level.concurrency_level} value={String(level.concurrency_level)}>
                    <Flex direction="column" gap="3" pt="3">
                      <Definition
                        values={[
                          ["排队 Agent", num(level.queued_agents, 0)],
                          ["最大排队等待", msText(level.max_queue_wait_ms)],
                          ["平均排队等待", msText(level.mean_queue_wait_ms)],
                          ["波次", num(level.waves, 0)],
                          ["调度开销合计", msText(level.total_overhead_ms)],
                          ["LLM 调用合计", num(level.total_llm_calls, 0)],
                          ["Token 合计", num(level.total_tokens, 0)],
                        ]}
                      />
                      <Box className="scroll-table">
                        <Table.Root size="1" variant="ghost" className="benchmark-calibration-table">
                          <Table.Header>
                            <Table.Row>
                              <Table.ColumnHeaderCell>user_id</Table.ColumnHeaderCell>
                              <Table.ColumnHeaderCell>状态</Table.ColumnHeaderCell>
                              <Table.ColumnHeaderCell>排队等待</Table.ColumnHeaderCell>
                              <Table.ColumnHeaderCell>开始</Table.ColumnHeaderCell>
                              <Table.ColumnHeaderCell>结束</Table.ColumnHeaderCell>
                              <Table.ColumnHeaderCell>Agent 决策耗时</Table.ColumnHeaderCell>
                              <Table.ColumnHeaderCell>墙钟耗时</Table.ColumnHeaderCell>
                              <Table.ColumnHeaderCell>开销</Table.ColumnHeaderCell>
                              <Table.ColumnHeaderCell>LLM 调用</Table.ColumnHeaderCell>
                              <Table.ColumnHeaderCell>总 Token</Table.ColumnHeaderCell>
                              <Table.ColumnHeaderCell>错误</Table.ColumnHeaderCell>
                            </Table.Row>
                          </Table.Header>
                          <Table.Body>
                            {(level.agents || []).map((agent) => (
                              <Table.Row key={`${level.concurrency_level}-${agent.user_id}`}>
                                <Table.RowHeaderCell className="tabular">{agent.user_id}</Table.RowHeaderCell>
                                <Table.Cell>
                                  <StatusPill status={agent.success ? "succeeded" : "failed"} />
                                </Table.Cell>
                                <Table.Cell className="tabular">{msText(agent.queue_wait_ms)}</Table.Cell>
                                <Table.Cell>{stamp(agent.started_at)}</Table.Cell>
                                <Table.Cell>{stamp(agent.finished_at)}</Table.Cell>
                                <Table.Cell className="tabular">{msText(agent.duration_ms)}</Table.Cell>
                                <Table.Cell className="tabular">{msText(agent.wall_duration_ms)}</Table.Cell>
                                <Table.Cell className="tabular">{msText(agent.overhead_ms)}</Table.Cell>
                                <Table.Cell className="tabular">{num(agent.llm_call_count, 0)}</Table.Cell>
                                <Table.Cell className="tabular">
                                  <Flex align="center" gap="2" wrap="wrap">
                                    {num(agent.total_tokens, 0)}
                                    <TokenNote complete={agent.tokens_complete} />
                                  </Flex>
                                </Table.Cell>
                                <Table.Cell>
                                  <Text
                                    size="1"
                                    color="gray"
                                    className="benchmark-calibration-error"
                                    title={agent.error_message || undefined}
                                  >
                                    {summaryError(agent)}
                                  </Text>
                                </Table.Cell>
                              </Table.Row>
                            ))}
                          </Table.Body>
                        </Table.Root>
                      </Box>
                    </Flex>
                  </Tabs.Content>
                ))}
              </Tabs.Root>
            )}

            {summary && (
              <Flex direction="column" gap="2">
                {summary.note && <Notice color="gray">{summary.note}</Notice>}
                <Text size="1" color="gray">
                  吞吐量按成功 Agent 决策数 / 该梯度墙钟耗时计算；墙钟包含 worker 进程启动与调度开销，
                  不含撮合、论坛、新闻与写盘。
                </Text>
              </Flex>
            )}

            {Array.isArray(concurrent.batch_user_ids) && concurrent.batch_user_ids.length > 0 && (
              <details className="disclosure">
                <summary>
                  <Text size="2">查看参与本轮校准的 Agent（{concurrent.batch_user_ids.length} 个）</Text>
                </summary>
                <Text as="p" size="1" className="benchmark-calibration-ids" mt="2">
                  {concurrent.batch_user_ids.join("、")}
                </Text>
              </details>
            )}
          </>
        )}

        <ConfirmDialog
          open={open}
          onOpenChange={setOpen}
          title="确认执行并发校准？"
          description={`将执行 ${plannedAgents} 次真实 Agent 运行（${agentCount} 个 Agent × ${plannedLevels.length} 个梯度 ${plannedLevels.join("、")}），${callText}，产生实际费用。请求会同步执行，可能需要数分钟；如果网络中断，请刷新页面读取已落盘的结果，不要直接重试。`}
          extra={
            forceAllowed ? (
              <Box mt="3">
                <Text as="label" size="2">
                  <Flex align="center" gap="2">
                    <Checkbox checked={force} onCheckedChange={(value) => setForce(Boolean(value))} />
                    强制重跑（上次执行可能已中断；会重新发起真实调用并产生费用）
                  </Flex>
                </Text>
              </Box>
            ) : null
          }
          confirmLabel="确认执行"
          onConfirm={confirm}
        />
      </Flex>
    </Panel>
  );
}

/** 并发 Agent 的错误展示：错误信息优先，其次错误类型与超时/限流原因。 */
function summaryError(agent) {
  if (agent.error_message) return agent.error_message;
  if (agent.error_type) return agent.error_type;
  if (agent.timeout) return "超时";
  if (agent.rate_limited) return "限流";
  return "—";
}
