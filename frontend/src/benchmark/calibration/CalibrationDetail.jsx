import React, { useEffect, useState } from "react";
import { Badge, Button, Flex, Text } from "@radix-ui/themes";
import {
  getCalibration,
  getCalibrationIntegrity,
  getCalibrationResults,
  runCalibrationConcurrent,
  runCalibrationWarmup,
} from "../api.js";
import { Definition, Empty, ErrorCallout, Notice, Panel } from "../../ui.jsx";
import { stamp } from "../../lib.js";
import { boolText, IntegrityPill, num, StatusPill } from "./shared.jsx";
import { CalibrationSample } from "./CalibrationSample.jsx";
import { CalibrationWarmupView } from "./CalibrationWarmup.jsx";
import { CalibrationConcurrentView } from "./CalibrationConcurrent.jsx";
import { CalibrationResults } from "./CalibrationResults.jsx";
import { CalibrationEstimate } from "./CalibrationEstimate.jsx";
import "../benchmark.css";

const POLL_INTERVAL = 5000;

const isRunning = (record) =>
  Boolean(
    record &&
      (record.status === "running" ||
        record.warmup?.status === "running" ||
        record.concurrent_calibration?.status === "running"),
  );

/**
 * 单个校准任务的工作台。
 *
 * - 打开即读取 `/calibrations/{id}`、`/results`、`/integrity`，只发 GET；
 * - 记录处于 running 时每 5 秒只读轮询，刷新页面后能继续观察；
 * - 预热与并发校准只能由用户点击并在弹窗中二次确认后执行；
 * - 请求超时或失败不会自动重跑，只提示刷新读取已落盘结果。
 *
 * @param {{ calibrationId: string, onChanged?: () => void }} props
 */
export function CalibrationDetail({ calibrationId, onChanged }) {
  const [detail, setDetail] = useState(null);
  const [results, setResults] = useState(null);
  const [integrity, setIntegrity] = useState(null);
  const [detailError, setDetailError] = useState("");
  const [resultsError, setResultsError] = useState("");
  const [integrityError, setIntegrityError] = useState("");
  const [loading, setLoading] = useState(true);
  const [reload, setReload] = useState(0);
  const [busy, setBusy] = useState(null);
  // 错误按阶段区分，避免预热与并发面板同时显示同一条失败信息。
  const [actionError, setActionError] = useState({ role: null, message: "" });
  const [actionNotice, setActionNotice] = useState("");

  useEffect(() => {
    setDetail(null);
    setResults(null);
    setIntegrity(null);
    setActionError({ role: null, message: "" });
    setActionNotice("");
  }, [calibrationId]);

  useEffect(() => {
    if (!calibrationId) return undefined;
    const controller = new AbortController();
    let alive = true;
    setLoading(true);

    Promise.allSettled([
      getCalibration(calibrationId, { signal: controller.signal }),
      getCalibrationResults(calibrationId, { signal: controller.signal }),
      getCalibrationIntegrity(calibrationId, { signal: controller.signal }),
    ]).then(([detailResult, resultsResult, integrityResult]) => {
      if (!alive) return;
      if (detailResult.status === "fulfilled") {
        setDetail(detailResult.value);
        setDetailError("");
      } else if (detailResult.reason?.name !== "AbortError") {
        setDetailError(detailResult.reason?.message || "读取校准任务失败");
      }
      if (resultsResult.status === "fulfilled") {
        setResults(resultsResult.value);
        setResultsError("");
      } else if (resultsResult.reason?.name !== "AbortError") {
        setResultsError(resultsResult.reason?.message || "读取校准结果失败");
      }
      if (integrityResult.status === "fulfilled") {
        setIntegrity(integrityResult.value);
        setIntegrityError("");
      } else if (integrityResult.reason?.name !== "AbortError") {
        setIntegrityError(integrityResult.reason?.message || "读取完整性报告失败");
      }
      setLoading(false);
    });

    return () => {
      alive = false;
      controller.abort();
    };
  }, [calibrationId, reload]);

  // 运行中只读轮询：让刷新后的页面也能继续看到进度，不触发任何执行。
  const running = isRunning(detail) || isRunning(results);
  useEffect(() => {
    if (!calibrationId || !running) return undefined;
    const timer = setInterval(() => setReload((value) => value + 1), POLL_INTERVAL);
    return () => clearInterval(timer);
  }, [calibrationId, running]);

  const runWarmup = async ({ agentLimit, force }) => {
    setBusy("warmup");
    setActionError({ role: null, message: "" });
    setActionNotice("");
    try {
      const record = await runCalibrationWarmup(calibrationId, {
        agent_limit: agentLimit,
        force,
      });
      setDetail(record);
      setActionNotice(
        `串行预热完成：成功 ${num(record.warmup?.success_count, 0)} / ${num(record.warmup?.planned_count, 0)} 个 Agent。`,
      );
      setReload((value) => value + 1);
      onChanged?.();
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : "串行预热执行失败";
      setActionError({
        role: "warmup",
        message: `${message}。请求未返回并不代表后端未执行；前端不会自动重试，请刷新读取已落盘的结果。`,
      });
      setReload((value) => value + 1);
    } finally {
      setBusy(null);
    }
  };

  const runConcurrent = async ({ agentCount, levels, force }) => {
    setBusy("concurrent");
    setActionError({ role: null, message: "" });
    setActionNotice("");
    try {
      const record = await runCalibrationConcurrent(calibrationId, {
        agent_count: agentCount,
        levels,
        force,
      });
      setDetail(record);
      setActionNotice(
        `并发校准完成：成功 ${num(record.concurrent_calibration?.summary?.total_success_agents, 0)} 个 Agent。`,
      );
      setReload((value) => value + 1);
      onChanged?.();
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : "并发校准执行失败";
      setActionError({
        role: "concurrent",
        message: `${message}。请求未返回并不代表后端未执行；前端不会自动重试，请刷新读取已落盘的结果。`,
      });
      setReload((value) => value + 1);
    } finally {
      setBusy(null);
    }
  };

  if (!calibrationId) return null;

  if (!detail && loading) {
    return (
      <Panel title="校准任务">
        <Empty state={{ loading: true }} />
      </Panel>
    );
  }

  if (!detail) {
    return (
      <Panel
        title="校准任务"
        actions={
          <Button size="1" variant="soft" color="gray" onClick={() => setReload((v) => v + 1)}>
            重新读取
          </Button>
        }
      >
        <ErrorCallout>{detailError || "找不到校准任务"}</ErrorCallout>
      </Panel>
    );
  }

  const modelStatus = detail.model_status || {};

  return (
    <Flex direction="column" gap="4" className="benchmark-calibration">
      <Panel
        title={`校准任务 ${detail.calibration_id}`}
        actions={
          <Flex gap="2" align="center" wrap="wrap">
            {detail.read_only && <Badge color="gray" variant="soft">只读</Badge>}
            <Button size="1" variant="soft" color="gray" onClick={() => setReload((v) => v + 1)}>
              {loading ? "读取中…" : "重新读取"}
            </Button>
          </Flex>
        }
      >
        <Flex direction="column" gap="3">
          <Flex align="center" gap="2" wrap="wrap">
            <StatusPill status={detail.status} />
            <IntegrityPill integrity={integrity || detail.integrity} status={detail.status} />
            <Text size="1" color="gray">
              预热：{detail.warmup ? <StatusPill status={detail.warmup.status} /> : "未执行"}
            </Text>
            <Text size="1" color="gray">
              并发校准：
              {detail.concurrent_calibration ? (
                <StatusPill status={detail.concurrent_calibration.status} />
              ) : (
                "未执行"
              )}
            </Text>
            {running && <Text size="1" color="blue">运行中，每 5 秒只读刷新…</Text>}
          </Flex>

          <Definition
            values={[
              ["创建时间", stamp(detail.created_at)],
              ["更新时间", stamp(detail.updated_at)],
              ["模型", detail.model?.model_name || "—"],
              [
                "模型一致性",
                modelStatus.current_configured
                  ? modelStatus.matches
                    ? "与当前配置一致"
                    : `与当前配置不一致（${(modelStatus.changed_fields || []).join("、")}）`
                  : "当前模型配置不可用",
              ],
              ["API Key 已配置", boolText(detail.model?.api_key_configured)],
              [
                "目标实验",
                detail.formal_baseline?.run_id
                  ? `run_id ${detail.formal_baseline.run_id}`
                  : `${num(detail.formal_baseline?.user_count, 0)} 个 Agent`,
              ],
              ["目标并发度", num(detail.formal_baseline?.max_workers, 0)],
              ["校准日期", detail.config?.calibration_date || "—"],
            ]}
          />

          {modelStatus.current_configured && !modelStatus.matches && (
            <Notice color="amber">
              当前模型配置与任务快照不一致：历史记录保持不变，但该任务不能再用于估算或再次执行，
              需要时请新建校准任务。
            </Notice>
          )}
          {!modelStatus.current_configured && (
            <Notice color="amber">
              当前模型配置不可用：无法确认校准快照仍然有效，估算会被拒绝。
            </Notice>
          )}

          {actionNotice && <Notice color="green">{actionNotice}</Notice>}
          <ErrorCallout>{actionError.message}</ErrorCallout>
        </Flex>
      </Panel>

      <CalibrationSample calibration={detail} />

      <CalibrationWarmupView
        calibration={detail}
        onRun={runWarmup}
        busy={busy}
        actionError={actionError.role === "warmup" ? actionError.message : ""}
      />

      <CalibrationConcurrentView
        calibration={detail}
        onRun={runConcurrent}
        busy={busy}
        actionError={actionError.role === "concurrent" ? actionError.message : ""}
      />

      <CalibrationResults
        results={results}
        integrity={integrity}
        resultsError={resultsError}
        integrityError={integrityError}
        onRetry={() => setReload((value) => value + 1)}
      />

      <CalibrationEstimate
        calibration={detail}
        results={results}
        integrity={integrity}
        onSaved={() => onChanged?.()}
      />
    </Flex>
  );
}
