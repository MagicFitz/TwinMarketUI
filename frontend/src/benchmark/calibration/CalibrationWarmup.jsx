import React, { useState } from "react";
import {
  Box,
  Button,
  Checkbox,
  Flex,
  Grid,
  Select,
  Table,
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

const shortHash = (value) =>
  typeof value === "string" && value.length > 12 ? `${value.slice(0, 12)}…` : value || "—";

const profileRows = (profile) =>
  profile
    ? [
        ["校准日期", profile.calibration_date],
        ["首日路径", boolText(profile.is_first_day)],
        ["交易日", boolText(profile.is_trading_day)],
        ["强制激活", boolText(profile.force_activate)],
        ["top 用户", boolText(profile.is_top_user)],
        ["随机交易分支", boolText(profile.is_random_trader)],
        ["新闻", profile.news_enabled ? "读取" : "不读取"],
        ["论坛", profile.forum_enabled ? "参与" : "不参与"],
      ]
    : [];

/**
 * 串行预热视图。
 *
 * 真实模型执行必须由用户点击按钮并在对话框中二次确认；`force` 只在上次
 * 运行中断或失败时出现，同样需要勾选确认。请求超时不会自动重跑。
 */
export function CalibrationWarmupView({ calibration, onRun, busy, actionError }) {
  const [open, setOpen] = useState(false);
  const [force, setForce] = useState(false);
  const [agentLimit, setAgentLimit] = useState("2");

  const warmup = calibration?.warmup || null;
  const agents = warmup?.agents || [];
  const status = warmup?.status || "configured";
  const profile = warmup?.execution_profile || null;
  const planned = warmup?.planned_count ?? Number(agentLimit);
  const running = busy === "warmup";
  const completed = status === "succeeded";
  const forceAllowed = status === "running" || status === "failed";

  const confirm = () => {
    setOpen(false);
    onRun?.({ agentLimit: Number(agentLimit), force: forceAllowed ? force : false });
  };

  return (
    <Panel
      title="串行预热"
      actions={
        <Flex gap="2" align="center" wrap="wrap">
          <StatusPill status={status} />
          {running && <Text size="1" color="blue">执行中…</Text>}
        </Flex>
      }
      className="benchmark-calibration"
    >
      <Flex direction="column" gap="4">
        {!completed && (
          <Notice>
            预热会使用校准快照中的模型执行 1–2 个真实 Agent，发起真实 LLM 调用并产生费用。
            页面加载不会自动执行，必须由你点击按钮并在弹窗中确认。
          </Notice>
        )}

        <Flex align="end" gap="3" wrap="wrap">
          <Flex direction="column" gap="1">
            <Text size="2" weight="medium">
              Agent 数量
            </Text>
            <Select.Root value={agentLimit} onValueChange={setAgentLimit} disabled={running || completed}>
              <Select.Trigger aria-label="预热 Agent 数量" />
              <Select.Content>
                <Select.Item value="1">1 个</Select.Item>
                <Select.Item value="2">2 个</Select.Item>
              </Select.Content>
            </Select.Root>
          </Flex>
          <Button
            variant={completed ? "soft" : "solid"}
            color={completed ? "gray" : undefined}
            disabled={running || completed}
            onClick={() => {
              setForce(false);
              setOpen(true);
            }}
          >
            {running ? "预热执行中…" : completed ? "预热已完成" : "执行串行预热"}
          </Button>
          {completed && (
            <Text size="1" color="gray">
              已完成。出于费用与历史一致性考虑，不在同一任务上重复预热；需要重跑请新建校准任务。
            </Text>
          )}
          {forceAllowed && (
            <Text size="1" color="amber">
              上次执行未正常结束：可在确认弹窗中勾选“强制重跑”，但会重新产生真实调用与费用。
            </Text>
          )}
        </Flex>

        <ErrorCallout>{actionError}</ErrorCallout>

        {warmup?.error && (
          <Notice color="red">预热错误：{errorText(warmup.error)}</Notice>
        )}

        {!warmup ? (
          <Text size="2" color="gray">
            尚未执行预热：当前只有配置快照与样本，没有任何 Agent 耗时或 Token 数据。
          </Text>
        ) : (
          <>
            <Grid columns={{ initial: "2", sm: "3", md: "5" }} gap="3">
              <Stat label="计划 Agent" value={num(warmup.planned_count, 0)} />
              <Stat label="已执行" value={num(warmup.executed_count, 0)} />
              <Stat label="成功" value={num(warmup.success_count, 0)} />
              <Stat label="失败" value={num(warmup.failure_count, 0)} />
              <Stat label="总墙钟耗时" value={msText(warmup.total_wall_time_ms)} />
            </Grid>

            <Grid columns={{ initial: "1", sm: "2" }} gap="3">
              <Definition
                values={[
                  ["执行记录", `第 ${num(warmup.attempt, 0)} 次`],
                  ["执行方式", warmup.execution?.mode === "serial" ? "串行（一次一个 Agent）" : warmup.execution?.mode || "—"],
                  ["并发度", num(warmup.execution?.concurrency, 0)],
                  ["隔离子进程", boolText(warmup.execution?.isolated_subprocess)],
                  ["开始时间", stamp(warmup.started_at)],
                  ["结束时间", stamp(warmup.finished_at)],
                ]}
              />
              <Definition
                values={[
                  ["模型", warmup.model?.model_name || calibration?.model?.model_name || "—"],
                  ["模型指纹", shortHash(warmup.model?.fingerprint || calibration?.model?.fingerprint)],
                  ["API Key 已配置", boolText(warmup.model?.api_key_configured ?? calibration?.model?.api_key_configured)],
                  ["源库未修改", boolText(warmup.source_database?.unchanged)],
                  ["源库哈希", shortHash(warmup.source_database?.sha256_after || warmup.source_database?.sha256_before)],
                  ["平均 / 中位耗时", `${msText(warmup.duration_summary?.mean_ms)} / ${msText(warmup.duration_summary?.median_ms)}`],
                ]}
              />
            </Grid>

            {profile && (
              <>
                <Definition values={profileRows(profile)} />
                <Notice color="gray">{profile.note}</Notice>
              </>
            )}

            <Box className="scroll-table">
              <Table.Root size="1" variant="ghost" className="benchmark-calibration-table">
                <Table.Header>
                  <Table.Row>
                    <Table.ColumnHeaderCell>user_id</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>状态</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>开始</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>结束</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>生命周期耗时</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>Agent 决策耗时</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>LLM 调用</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>LLM 失败</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>prompt / completion</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>总 Token</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>股票决策</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>错误</Table.ColumnHeaderCell>
                  </Table.Row>
                </Table.Header>
                <Table.Body>
                  {agents.length === 0 ? (
                    <Table.Row>
                      <Table.Cell colSpan={12}>
                        <Text size="1" color="gray">
                          没有已落盘的 Agent 结果。
                        </Text>
                      </Table.Cell>
                    </Table.Row>
                  ) : (
                    agents.map((agent) => (
                      <Table.Row key={agent.user_id}>
                        <Table.RowHeaderCell className="tabular">{agent.user_id}</Table.RowHeaderCell>
                        <Table.Cell>
                          <StatusPill status={agent.status} />
                        </Table.Cell>
                        <Table.Cell>{stamp(agent.started_at)}</Table.Cell>
                        <Table.Cell>{stamp(agent.ended_at)}</Table.Cell>
                        <Table.Cell className="tabular">{msText(agent.duration_ms)}</Table.Cell>
                        <Table.Cell className="tabular">{msText(agent.agent_duration_ms)}</Table.Cell>
                        <Table.Cell className="tabular">{num(agent.llm_calls, 0)}</Table.Cell>
                        <Table.Cell className="tabular">{num(agent.llm_failed_calls, 0)}</Table.Cell>
                        <Table.Cell className="tabular">
                          {num(agent.prompt_tokens, 0)} / {num(agent.completion_tokens, 0)}
                        </Table.Cell>
                        <Table.Cell className="tabular">
                          <Flex align="center" gap="2" wrap="wrap">
                            {num(agent.total_tokens, 0)}
                            <TokenNote complete={agent.tokens_complete} />
                          </Flex>
                        </Table.Cell>
                        <Table.Cell className="tabular">
                          {num(agent.decision?.stock_decisions, 0)}
                        </Table.Cell>
                        <Table.Cell>
                          <Text size="1" color="gray" className="benchmark-calibration-error" title={errorText(agent.error)}>
                            {errorText(agent.error)}
                          </Text>
                        </Table.Cell>
                      </Table.Row>
                    ))
                  )}
                </Table.Body>
              </Table.Root>
            </Box>

            {warmup.duration_summary && (
              <Text size="1" color="gray">
                生命周期耗时包含进程准备与结果写盘；Agent 决策耗时只覆盖决策入口。
                最小 {msText(warmup.duration_summary.min_ms)} · 中位 {msText(warmup.duration_summary.median_ms)} · 最大{" "}
                {msText(warmup.duration_summary.max_ms)}（{num(warmup.duration_summary.count, 0)} 个成功样本）。
              </Text>
            )}
          </>
        )}

        <ConfirmDialog
          open={open}
          onOpenChange={setOpen}
          title="确认执行串行预热？"
          description={`将使用校准快照中的模型对 ${planned} 个 Agent 发起真实 LLM 调用，产生实际费用。预热在隔离数据库中串行执行，只覆盖首日路径，其耗时不等于完整仿真时间。`}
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
