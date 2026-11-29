import React from "react";
import { Box, Button, Flex, Grid, Table, Text } from "@radix-ui/themes";
import { Empty, ErrorCallout, Notice, Panel, Stat } from "../../ui.jsx";
import { stamp } from "../../lib.js";
import {
  IntegrityPill,
  num,
  Pill,
  show,
  StatusPill,
} from "./shared.jsx";

const shortHash = (value) =>
  typeof value === "string" && value.length > 12 ? `${value.slice(0, 12)}…` : value || "—";

const attemptRows = (attempts) => {
  if (!attempts) return [];
  const rows = [];
  const push = (stage, item) => {
    if (item) rows.push({ stage, ...item });
  };
  push("串行预热（当前）", attempts.warmup_current);
  (attempts.warmup_history || []).forEach((item, index) =>
    push(`串行预热（历史 ${index + 1}）`, item),
  );
  push("并发校准（当前）", attempts.concurrent_current);
  (attempts.concurrent_history || []).forEach((item, index) =>
    push(`并发校准（历史 ${index + 1}）`, item),
  );
  return rows;
};

/**
 * 结果与完整性：直接渲染 `/results` 与 `/integrity` 的返回。
 *
 * 这里只说明数据是否完整；估算可靠性、正式实验路径适用性分别在估算面板
 * 单独展示，三种判断不能互相代替。
 */
export function CalibrationResults({
  results,
  integrity,
  resultsError,
  integrityError,
  onRetry,
}) {
  const counts = integrity?.counts || results?.integrity?.counts || null;
  const rows = attemptRows(results?.attempts);
  const errors = integrity?.errors || [];
  const warnings = integrity?.warnings || [];
  const notStarted =
    results?.status === "configured" ||
    (!results?.warmup && !results?.concurrent_calibration);

  return (
    <Panel
      title="结果与完整性"
      actions={
        <Flex gap="2" align="center" wrap="wrap">
          <IntegrityPill integrity={integrity || results?.integrity} status={results?.status} />
          <Pill color="gray">/results · /integrity</Pill>
        </Flex>
      }
      className="benchmark-calibration"
    >
      <Flex direction="column" gap="4">
        <Notice color="gray">
          只读视图：直接读取已落盘的记录与 Agent 结果文件，不会重新抽样、执行 Agent 或调用模型。
        </Notice>

        {(resultsError || integrityError) && (
          <Flex align="start" gap="3" wrap="wrap">
            <Box flexGrow="1">
              <ErrorCallout>{resultsError || integrityError}</ErrorCallout>
            </Box>
            {onRetry && (
              <Button size="1" variant="soft" color="gray" onClick={onRetry}>
                重新读取
              </Button>
            )}
          </Flex>
        )}

        {!integrity && !results && !resultsError && !integrityError ? (
          <Empty>读取中…</Empty>
        ) : (
          <>
            <Text size="1" color="gray">
              数据完整性只说明记录数量、Agent 结果文件与汇总数值彼此一致，不代表估算可靠，
              也不代表校准路径与正式实验一致；后两项请在耗时估算中分别查看。
            </Text>

            <Grid columns={{ initial: "2", sm: "4" }} gap="3">
              <Stat label="预热 Agent" value={num(counts?.warmup_agents, 0)} />
              <Stat label="并发梯度" value={num(counts?.concurrent_levels, 0)} />
              <Stat label="并发 Agent" value={num(counts?.concurrent_agents, 0)} />
              <Stat label="Agent 结果文件" value={num(counts?.agent_result_files, 0)} />
            </Grid>

            <Grid columns={{ initial: "1", sm: "2" }} gap="3">
              <Text size="2">
                预热阶段：{" "}
                {integrity?.sections?.warmup ? (
                  <StatusPill status={integrity.sections.warmup} />
                ) : (
                  "—"
                )}
              </Text>
              <Text size="2">
                并发阶段：{" "}
                {integrity?.sections?.concurrent ? (
                  <StatusPill status={integrity.sections.concurrent} />
                ) : (
                  "—"
                )}
              </Text>
              <Text size="2">检查时间：{stamp(integrity?.checked_at)}</Text>
              <Text size="2">
                模型指纹：{shortHash(integrity?.model_fingerprint || results?.model_fingerprint)}
              </Text>
            </Grid>

            <Flex direction="column" gap="2">
              <Text size="2" weight="medium">
                异常（{errors.length}）
              </Text>
              {errors.length === 0 ? (
                <Text size="1" color="gray">
                  {notStarted
                    ? "该任务尚未执行预热或并发校准，没有结果需要校验。"
                    : "没有错误：计数、Agent 明细、吞吐量与模型指纹一致。"}
                </Text>
              ) : (
                <Flex direction="column" gap="2" className="benchmark-calibration-issues">
                  {errors.map((item, index) => (
                    <Notice key={`${item.code}-${index}`} color="red">
                      [{item.code}] {item.message}
                      {item.user_id ? `（user_id ${item.user_id}）` : ""}
                      {item.concurrency_level != null ? `（梯度 ${item.concurrency_level}）` : ""}
                    </Notice>
                  ))}
                </Flex>
              )}
            </Flex>

            <Flex direction="column" gap="2">
              <Text size="2" weight="medium">
                警告（{warnings.length}）
              </Text>
              {warnings.length === 0 ? (
                <Text size="1" color="gray">
                  没有警告。
                </Text>
              ) : (
                <Flex direction="column" gap="2" className="benchmark-calibration-issues">
                  {warnings.map((item, index) => (
                    <Notice key={`${item.code}-${index}`} color="amber">
                      [{item.code}] {item.message}
                    </Notice>
                  ))}
                </Flex>
              )}
            </Flex>

            <Flex direction="column" gap="2">
              <Text size="2" weight="medium">
                执行记录（attempt）
              </Text>
              {rows.length === 0 ? (
                <Text size="1" color="gray">
                  还没有执行记录。
                </Text>
              ) : (
                <Box className="scroll-table">
                  <Table.Root size="1" variant="ghost" className="benchmark-calibration-table">
                    <Table.Header>
                      <Table.Row>
                        <Table.ColumnHeaderCell>阶段</Table.ColumnHeaderCell>
                        <Table.ColumnHeaderCell>attempt</Table.ColumnHeaderCell>
                        <Table.ColumnHeaderCell>状态</Table.ColumnHeaderCell>
                        <Table.ColumnHeaderCell>成功</Table.ColumnHeaderCell>
                        <Table.ColumnHeaderCell>失败</Table.ColumnHeaderCell>
                        <Table.ColumnHeaderCell>开始</Table.ColumnHeaderCell>
                        <Table.ColumnHeaderCell>结束</Table.ColumnHeaderCell>
                      </Table.Row>
                    </Table.Header>
                    <Table.Body>
                      {rows.map((row, index) => (
                        <Table.Row key={`${row.stage}-${index}`}>
                          <Table.RowHeaderCell>{row.stage}</Table.RowHeaderCell>
                          <Table.Cell className="tabular">{num(row.attempt, 0)}</Table.Cell>
                          <Table.Cell>
                            <StatusPill status={row.status} />
                          </Table.Cell>
                          <Table.Cell className="tabular">{num(row.success_count, 0)}</Table.Cell>
                          <Table.Cell className="tabular">{num(row.failure_count, 0)}</Table.Cell>
                          <Table.Cell>{stamp(row.started_at)}</Table.Cell>
                          <Table.Cell>{stamp(row.finished_at)}</Table.Cell>
                        </Table.Row>
                      ))}
                    </Table.Body>
                  </Table.Root>
                </Box>
              )}
            </Flex>

            <Grid columns={{ initial: "1", sm: "2" }} gap="3">
              <Text size="2">
                Agent 结果目录：
                <Text as="span" size="1" className="benchmark-calibration-code">
                  {" "}
                  {show(results?.artifacts?.agent_result_dir)}
                </Text>
              </Text>
              <Text size="2">
                结果文件数：{num(results?.artifacts?.agent_result_files, 0)} · 只读：
                {results?.read_only ? "是" : "—"}
              </Text>
            </Grid>
          </>
        )}
      </Flex>
    </Panel>
  );
}
