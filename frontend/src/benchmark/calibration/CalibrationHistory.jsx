import React, { useEffect, useState } from "react";
import { Box, Button, Flex, Table, Text } from "@radix-ui/themes";
import { listCalibrations } from "../api.js";
import { Empty, ErrorCallout, Panel } from "../../ui.jsx";
import { stamp } from "../../lib.js";
import { num, StatusPill } from "./shared.jsx";

const PAGE_SIZE = 10;

const targetText = (item) => {
  const baseline = item.formal_baseline || {};
  const size = `${num(baseline.user_count, 0)} 个 Agent`;
  const workers =
    baseline.max_workers == null ? "并发未记录" : `并发 ${num(baseline.max_workers, 0)}`;
  return baseline.run_id
    ? `${baseline.run_id} · ${size} · ${workers}`
    : `${size} · ${workers}`;
};

const sampleText = (item) => {
  const sample = item.sample || {};
  if (sample.selected_count == null) return "—";
  const requested = sample.requested_count;
  return requested == null || requested === sample.selected_count
    ? `${num(sample.selected_count, 0)} 个`
    : `${num(sample.selected_count, 0)} / ${num(requested, 0)} 个`;
};

/**
 * 历史校准任务视图（纯展示）。
 *
 * 列表只读取已落盘的记录；打开一行不会执行 Agent，也不会调用模型。
 * 刷新页面后可通过 `?calibration=<id>` 重新打开同一个任务。
 */
export function CalibrationHistoryView({
  data,
  loading,
  error,
  page,
  pageSize,
  selectedId,
  onSelect,
  onPageChange,
  onRetry,
}) {
  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  return (
    <Panel
      title="历史校准任务"
      actions={
        <Flex gap="2" align="center">
          <Text size="1" color="gray">
            共 {num(total, 0)} 个
          </Text>
          <Button size="1" variant="soft" color="gray" onClick={onRetry} disabled={loading}>
            {loading ? "读取中…" : "刷新"}
          </Button>
        </Flex>
      }
      className="benchmark-calibration"
    >
      <Flex direction="column" gap="3">
        <ErrorCallout>{error}</ErrorCallout>

        {items.length === 0 ? (
          <Empty>
            {error ? "历史记录读取失败。" : loading ? "读取中…" : "还没有校准任务，请先创建。"}
          </Empty>
        ) : (
          <>
            <Box className="scroll-table">
              <Table.Root size="1" variant="ghost" className="benchmark-calibration-table">
                <Table.Header>
                  <Table.Row>
                    <Table.ColumnHeaderCell>校准任务</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>状态</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>目标实验</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>样本</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>预热</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>并发校准</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>创建时间</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell />
                  </Table.Row>
                </Table.Header>
                <Table.Body>
                  {items.map((item) => (
                    <Table.Row
                      key={item.calibration_id}
                      className={`clickable-row${item.calibration_id === selectedId ? " is-selected" : ""}`}
                      onClick={() => onSelect?.(item.calibration_id)}
                    >
                      <Table.RowHeaderCell>
                        <Text size="1" className="tabular">
                          {item.calibration_id}
                        </Text>
                      </Table.RowHeaderCell>
                      <Table.Cell>
                        <StatusPill status={item.status} />
                      </Table.Cell>
                      <Table.Cell>{targetText(item)}</Table.Cell>
                      <Table.Cell className="tabular">{sampleText(item)}</Table.Cell>
                      <Table.Cell>
                        {item.warmup ? <StatusPill status={item.warmup.status} /> : "—"}
                      </Table.Cell>
                      <Table.Cell>
                        {item.concurrent_calibration ? (
                          <StatusPill status={item.concurrent_calibration.status} />
                        ) : (
                          "—"
                        )}
                      </Table.Cell>
                      <Table.Cell>{stamp(item.created_at)}</Table.Cell>
                      <Table.Cell>
                        <Button
                          size="1"
                          variant="ghost"
                          onClick={(event) => {
                            event.stopPropagation();
                            onSelect?.(item.calibration_id);
                          }}
                        >
                          {item.calibration_id === selectedId ? "已打开" : "打开"}
                        </Button>
                      </Table.Cell>
                    </Table.Row>
                  ))}
                </Table.Body>
              </Table.Root>
            </Box>

            <Flex align="center" justify="between" gap="3" wrap="wrap">
              <Text size="1" color="gray">
                第 {page} / {totalPages} 页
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

        <Text size="1" color="gray">
          打开任一任务只读取后端已落盘的记录与结果文件，不会执行 Agent 或调用模型。
        </Text>
      </Flex>
    </Panel>
  );
}

/**
 * 历史校准任务容器：分页读取 `/api/benchmark/calibrations`。
 *
 * @param {{ selectedId?: string | null, onSelect?: (id: string) => void, refreshToken?: number }} props
 */
export function CalibrationHistory({ selectedId = null, onSelect, refreshToken = 0 }) {
  const [page, setPage] = useState(1);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    let alive = true;
    setLoading(true);
    setError("");
    listCalibrations({ page, page_size: PAGE_SIZE, signal: controller.signal })
      .then((payload) => {
        if (!alive) return;
        setData(payload);
        setLoading(false);
      })
      .catch((reason) => {
        if (!alive || reason?.name === "AbortError") return;
        setError(reason instanceof Error ? reason.message : "读取校准任务失败");
        setLoading(false);
      });
    return () => {
      alive = false;
      controller.abort();
    };
  }, [page, reload, refreshToken]);

  return (
    <CalibrationHistoryView
      data={data}
      loading={loading}
      error={error}
      page={page}
      pageSize={PAGE_SIZE}
      selectedId={selectedId}
      onSelect={onSelect}
      onPageChange={setPage}
      onRetry={() => setReload((value) => value + 1)}
    />
  );
}
