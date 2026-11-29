import React from "react";
import { Box, Flex, Grid, Table, Text } from "@radix-ui/themes";
import { Empty, Notice, Panel, Stat } from "../../ui.jsx";
import { num, ratioText, show } from "./shared.jsx";

const RULE_LABELS = {
  stratified: "分层随机（strategy × user_type）",
  user_id_prefix: "user_id 升序前缀",
};

/**
 * 样本选择：展示样本数量、总体数量与分层分布。
 *
 * 数据全部来自创建时写入的记录（`population` / `sample`），前端不再抽样，
 * 打开历史任务时也不会重新计算。
 */
export function CalibrationSample({ calibration }) {
  if (!calibration) return null;
  const population = calibration.population || {};
  const sample = calibration.sample || {};
  const config = calibration.config || {};
  const strata = sample.strata || [];
  const unrecognized = sample.unrecognized || {};

  return (
    <Panel title="样本选择" className="benchmark-calibration">
      <Flex direction="column" gap="4">
        <Grid columns={{ initial: "1", sm: "3" }} gap="3">
          <Stat label="样本数量" value={num(sample.selected_count, 0)} />
          <Stat label="目标实验总体" value={num(population.selected_count, 0)} />
          <Stat label="种子库可用用户" value={num(population.available_count, 0)} />
        </Grid>

        <Grid columns={{ initial: "1", sm: "2" }} gap="3">
          <Text size="2">
            抽样规则：{RULE_LABELS[sample.rule] || sample.rule || "—"}
          </Text>
          <Text size="2">
            随机种子：{show(config.random_seed)} · 校准日期：{config.calibration_date || "—"}
          </Text>
        </Grid>

        {sample.note && <Notice color="gray">{sample.note}</Notice>}

        <Box className="scroll-table">
          <Table.Root size="1" variant="ghost" className="benchmark-calibration-table">
            <Table.Header>
              <Table.Row>
                <Table.ColumnHeaderCell>分层</Table.ColumnHeaderCell>
                <Table.ColumnHeaderCell>总体数</Table.ColumnHeaderCell>
                <Table.ColumnHeaderCell>总体占比</Table.ColumnHeaderCell>
                <Table.ColumnHeaderCell>样本数</Table.ColumnHeaderCell>
                <Table.ColumnHeaderCell>样本占比</Table.ColumnHeaderCell>
                <Table.ColumnHeaderCell>样本 user_id</Table.ColumnHeaderCell>
              </Table.Row>
            </Table.Header>
            <Table.Body>
              {strata.length === 0 ? (
                <Table.Row>
                  <Table.Cell colSpan={6}>
                    <Text size="1" color="gray">
                      记录中没有分层分布。
                    </Text>
                  </Table.Cell>
                </Table.Row>
              ) : (
                strata.map((item) => (
                  <Table.Row key={item.key}>
                    <Table.RowHeaderCell>
                      {item.key}
                      {item.recognized === false && (
                        <Text size="1" color="amber">
                          {" "}
                          · 未识别类别
                        </Text>
                      )}
                    </Table.RowHeaderCell>
                    <Table.Cell className="tabular">{num(item.population_count, 0)}</Table.Cell>
                    <Table.Cell className="tabular">{ratioText(item.population_ratio)}</Table.Cell>
                    <Table.Cell className="tabular">{num(item.sample_count, 0)}</Table.Cell>
                    <Table.Cell className="tabular">{ratioText(item.sample_ratio)}</Table.Cell>
                    <Table.Cell className="benchmark-calibration-ids">
                      {item.user_ids && item.user_ids.length > 0 ? item.user_ids.join("、") : "—"}
                    </Table.Cell>
                  </Table.Row>
                ))
              )}
            </Table.Body>
          </Table.Root>
        </Box>

        {unrecognized.agent_count > 0 ? (
          <Notice>
            未识别分层 {num(unrecognized.agent_count, 0)} 个 Agent（空值或非预期类别）仍然参与抽样，
            并按原值保留为独立分层。空白字段：
            strategy {num(unrecognized.blank_fields?.strategy, 0)} 个、user_type{" "}
            {num(unrecognized.blank_fields?.user_type, 0)} 个。
          </Notice>
        ) : (
          <Text size="1" color="gray">
            没有未识别分层：所有样本都落在已知的 strategy × user_type 组合中。
          </Text>
        )}

        {Array.isArray(sample.user_ids) && sample.user_ids.length > 0 && (
          <details className="disclosure">
            <summary>
              <Text size="2">查看全部样本 user_id（{sample.user_ids.length} 个）</Text>
            </summary>
            <Text as="p" size="1" className="benchmark-calibration-ids" mt="2">
              {sample.user_ids.join("、")}
            </Text>
          </details>
        )}

        {population.requested_user_count != null &&
          population.selected_count != null &&
          population.requested_user_count !== population.selected_count && (
            <Notice color="red">
              目标实验总体不完整：期望 {num(population.requested_user_count, 0)} 个，实际{" "}
              {num(population.selected_count, 0)} 个。
            </Notice>
          )}

        {sample.selected_count == null && <Empty>记录中没有样本信息。</Empty>}
      </Flex>
    </Panel>
  );
}
