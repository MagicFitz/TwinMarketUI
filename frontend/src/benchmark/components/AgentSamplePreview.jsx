import React, { useEffect, useId, useRef, useState } from "react";
import { Badge, Box, Button, Flex, Grid, Table, Text, TextField } from "@radix-ui/themes";
import { getAgentSamples } from "../api.js";
import { Empty, ErrorCallout, Notice, Panel, Stat } from "../../ui.jsx";
import { n } from "../../lib.js";
import "../benchmark.css";

const DEFAULT_COUNT = 10;
// 种子库约 1000 个用户；首个响应返回前用它约束输入上限。
const FALLBACK_MAX = 1000;
// 输入停顿后再发请求，避免逐字符输入时连续打后端。
const DEBOUNCE_MS = 250;

const show = (value) => (value === null || value === undefined || value === "" ? "—" : value);

/**
 * 正式实验启动前的 Agent 样本预览。
 *
 * 直接用 `user_count` 请求 `/api/experiments/agent-samples`，渲染顺序完全沿用后端
 * `user_id_ascending_prefix` 的结果；前端不排序、不抽样、不二次筛选。
 * 数量变化会中止上一请求，并用请求序号防止旧响应覆盖新结果。
 *
 * `onSamplesLoaded` 在每次成功响应后回传整份样本，供测速队列在启动瞬间固定快照。
 */
export function AgentSamplePreview({ defaultUserCount = DEFAULT_COUNT, onSamplesLoaded }) {
  const inputId = useId();
  const [rawCount, setRawCount] = useState(String(defaultUserCount));
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [reload, setReload] = useState(0);
  const requestId = useRef(0);

  const maxCount = data?.available_count ?? FALLBACK_MAX;
  const parsed = Number(rawCount);
  const count = Number.isInteger(parsed) && parsed >= 1 ? parsed : null;
  const valid = count !== null && count <= maxCount;
  // 只展示与当前输入数量一致的响应，避免刷新期间旧表格与新数量并排出现。
  const visible = data && data.requested_count === count ? data : null;

  useEffect(() => {
    if (count === null || count > maxCount) return undefined;

    const controller = new AbortController();
    const id = ++requestId.current;
    setLoading(true);
    setError("");

    const timer = setTimeout(() => {
      getAgentSamples({ user_count: count, signal: controller.signal })
        .then((payload) => {
          if (id !== requestId.current) return;
          setData(payload);
          setLoading(false);
          onSamplesLoaded?.(payload);
        })
        .catch((reason) => {
          if (reason?.name === "AbortError" || id !== requestId.current) return;
          setData(null);
          setError(reason instanceof Error ? reason.message : "读取 Agent 样本失败");
          setLoading(false);
        });
    }, DEBOUNCE_MS);

    return () => {
      clearTimeout(timer);
      controller.abort();
    };
    // maxCount 仅用于输入约束；加入依赖会让首个响应到达后重复请求一次。
  }, [count, reload]);

  const normalizeCount = () => {
    const value = Number(rawCount);
    const next = Number.isFinite(value)
      ? Math.min(Math.max(Math.trunc(value), 1), maxCount)
      : DEFAULT_COUNT;
    setRawCount(String(next));
  };

  const strategies = visible ? Object.entries(visible.strategy_summary || {}) : [];
  const agents = visible?.agents ?? [];

  return (
    <Panel title="Agent 样本预览" className="benchmark-preview">
      <Flex direction="column" gap="4">
        <Flex align="end" justify="between" gap="3" wrap="wrap" className="benchmark-toolbar">
          <Flex direction="column" gap="1">
            <Text as="label" htmlFor={inputId} size="2" weight="medium">
              Agent 数量
            </Text>
            <TextField.Root
              id={inputId}
              type="number"
              min="1"
              max={String(maxCount)}
              step="1"
              value={rawCount}
              className="benchmark-count"
              aria-invalid={valid ? undefined : true}
              onChange={(event) => setRawCount(event.target.value)}
              onBlur={normalizeCount}
            />
          </Flex>
          <Flex direction="column" gap="1" align="end">
            <Text size="1" color="gray">
              按 user_id 升序取前 N 个，与正式实验一致，不做随机抽样。
            </Text>
            {!valid && (
              <Text size="1" color="red">
                请输入 1–{maxCount} 之间的整数。
              </Text>
            )}
            {loading && visible && (
              <Text size="1" color="gray">
                刷新中…
              </Text>
            )}
          </Flex>
        </Flex>

        {error && (
          <Flex align="start" gap="2">
            <Box flexGrow="1">
              <ErrorCallout>{error}</ErrorCallout>
            </Box>
            <Button
              size="1"
              variant="soft"
              color="gray"
              onClick={() => setReload((value) => value + 1)}
            >
              重试
            </Button>
          </Flex>
        )}

        {visible && (
          <>
            <Grid columns={{ initial: "1", sm: "3" }} gap="3">
              <Stat label="请求数量" value={n(visible.requested_count)} />
              <Stat label="选中数量" value={n(visible.selected_count)} />
              <Stat label="可用数量" value={n(visible.available_count)} />
            </Grid>

            <Notice color="gray">{visible.selection_note}</Notice>

            <Flex direction="column" gap="2">
              <Text size="2" weight="medium">
                策略分布
              </Text>
              <Flex gap="2" wrap="wrap">
                {strategies.length > 0 ? (
                  strategies.map(([strategy, total]) => (
                    <Badge key={strategy} color="teal" variant="soft" radius="full">
                      {strategy} · {total}
                    </Badge>
                  ))
                ) : (
                  <Text size="2" color="gray">
                    —
                  </Text>
                )}
              </Flex>
            </Flex>

            {agents.length > 0 ? (
              <Box className="scroll-table">
                <Table.Root size="1" variant="ghost" className="benchmark-table">
                  <Table.Header>
                    <Table.Row>
                      <Table.ColumnHeaderCell>user_id</Table.ColumnHeaderCell>
                      <Table.ColumnHeaderCell>strategy</Table.ColumnHeaderCell>
                      <Table.ColumnHeaderCell>gender</Table.ColumnHeaderCell>
                      <Table.ColumnHeaderCell>location</Table.ColumnHeaderCell>
                      <Table.ColumnHeaderCell>user_type</Table.ColumnHeaderCell>
                      <Table.ColumnHeaderCell>total_value</Table.ColumnHeaderCell>
                      <Table.ColumnHeaderCell>return_rate</Table.ColumnHeaderCell>
                    </Table.Row>
                  </Table.Header>
                  <Table.Body>
                    {agents.map((agent) => (
                      <Table.Row key={agent.user_id}>
                        <Table.RowHeaderCell>
                          <Text className="tabular">{agent.user_id}</Text>
                        </Table.RowHeaderCell>
                        <Table.Cell>{show(agent.strategy)}</Table.Cell>
                        <Table.Cell>{show(agent.gender)}</Table.Cell>
                        <Table.Cell>{show(agent.location)}</Table.Cell>
                        <Table.Cell>{show(agent.user_type)}</Table.Cell>
                        <Table.Cell className="tabular">{n(agent.total_value)}</Table.Cell>
                        <Table.Cell className="tabular">{n(agent.return_rate)}</Table.Cell>
                      </Table.Row>
                    ))}
                  </Table.Body>
                </Table.Root>
              </Box>
            ) : (
              <Empty>当前数量下没有可用的 Agent 样本。</Empty>
            )}
          </>
        )}

        {!visible && valid && !error && <Empty state={{ loading: true }} />}
      </Flex>
    </Panel>
  );
}
