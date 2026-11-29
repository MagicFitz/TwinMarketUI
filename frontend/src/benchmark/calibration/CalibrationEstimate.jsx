import React, { useEffect, useState } from "react";
import {
  Box,
  Button,
  Card,
  Flex,
  Grid,
  Table,
  Text,
  TextField,
} from "@radix-ui/themes";
import {
  getCalibrationEstimate,
  listCalibrationEstimates,
  persistCalibrationEstimate,
} from "../api.js";
import { Definition, Empty, ErrorCallout, Notice, Panel, Stat } from "../../ui.jsx";
import { stamp } from "../../lib.js";
import {
  boolText,
  hourText,
  IntegrityPill,
  num,
  ratioText,
  RELIABILITY,
  ReliabilityPill,
  secText,
} from "./shared.jsx";

const integerOrNull = (text) => {
  const trimmed = String(text ?? "").trim();
  if (!trimmed) return null;
  const parsed = Number(trimmed);
  return Number.isInteger(parsed) ? parsed : null;
};

const numberOrNull = (text) => {
  const trimmed = String(text ?? "").trim();
  if (!trimmed) return null;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : null;
};

const pad = (value) => String(value).padStart(2, "0");
const formatDate = (date) =>
  `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
const addDays = (iso, days) => {
  const date = new Date(`${iso}T00:00:00`);
  if (Number.isNaN(date.getTime())) return "";
  date.setDate(date.getDate() + days);
  return formatDate(date);
};

const PROFILE_LABELS = {
  is_first_day: "首日路径",
  force_activate: "强制激活",
  is_top_user: "top 用户",
  is_random_trader: "随机交易分支",
  news_enabled: "读取新闻",
  forum_enabled: "参与论坛",
};

const BASIS_LABELS = {
  loop: "日期循环",
  users: "每日用户集合",
  activation: "激活概率",
  decision: "决策条件",
  skipped_branches: "未计入的分支",
};

/**
 * 耗时刻画（纯展示）：明确区分预期决策数量、实测吞吐量、
 * Agent 决策阶段预计耗时与完整模拟耗时，四者不能互相替代。
 */
export function CalibrationEstimateView({ estimate, sourceLabel = "" }) {
  if (!estimate) return null;
  const decision = estimate.decision_estimate || {};
  const duration = estimate.duration_estimate || {};
  const reliability = estimate.reliability || {};
  const coverage = estimate.path_coverage || {};
  const formal = estimate.formal_config || {};
  const comparison = estimate.comparison_by_level || [];
  const profile = coverage.calibration_profile || {};
  const basis = decision.counting_basis || {};
  const range = decision.expected_range_95;

  return (
    <Flex direction="column" gap="4" className="benchmark-calibration">
      <Flex align="center" gap="2" wrap="wrap">
        <Text size="2" weight="medium">
          估算 {estimate.estimate_id}
        </Text>
        <Notice color={estimate.persisted ? "green" : "gray"}>
          {estimate.persisted ? "已保存" : "未保存（仅本次生成）"}
          {sourceLabel ? ` · ${sourceLabel}` : ""}
        </Notice>
        <IntegrityPill integrity={estimate.calibration?.integrity} />
        <ReliabilityPill level={reliability.level} />
      </Flex>

      <Grid columns={{ initial: "1", sm: "2" }} gap="3">
        <Stat
          label="预期决策数量（Agent 决策入口次数）"
          value={num(decision.expected_total_decisions, 2)}
        />
        <Stat
          label="实测吞吐量（成功 Agent 决策/秒）"
          value={num(duration.throughput_used, 4)}
        />
        <Stat
          label="Agent 决策阶段预计耗时"
          value={secText(duration.estimated_seconds)}
        />
        <Card size="2" className="stat">
          <Text size="1" color="gray">
            完整模拟耗时
          </Text>
          <Text as="div" size="5" weight="bold" mt="1">
            不提供
          </Text>
          <Text as="p" size="1" color="gray" mt="1">
            当前估算只覆盖 Agent 决策阶段，不含撮合、论坛、新闻、写盘等完整仿真开销。
          </Text>
        </Card>
      </Grid>

      <Notice color="amber">
        本次结果只是 Agent 决策阶段的预计耗时，不是完整模拟运行时间；请勿把上面的秒数当作一次完整实验的总耗时。
      </Notice>

      <Grid columns={{ initial: "1", sm: "2" }} gap="3">
        <Definition
          values={[
            ["预计决策总数", num(decision.expected_total_decisions, 2)],
            ["每日期望决策", num(decision.daily_expected_decisions, 2)],
            ["95% 期望区间", range ? `${num(range[0], 2)} – ${num(range[1], 2)}` : "确定值（激活概率为 0 或 1）"],
            ["日历日 / 交易日", `${num(decision.calendar_days, 0)} / ${num(decision.trading_days, 0)}`],
            ["非交易日", num(decision.non_trading_days, 0)],
            ["交易日 Agent·日", num(decision.trading_agent_days, 0)],
            ["非交易日 Agent·日", num(decision.non_trading_agent_days, 0)],
          ]}
        />
        <Definition
          values={[
            ["预计耗时（秒）", secText(duration.estimated_seconds)],
            ["预计耗时（小时）", hourText(duration.estimated_hours)],
            ["使用的并发度", num(duration.concurrency_level_used, 0)],
            ["正式实验并发度", num(duration.requested_concurrency, 0)],
            ["并发度匹配", boolText(duration.concurrency_matched)],
            ["实测梯度", (duration.measured_levels || []).join("、") || "—"],
            ["激活概率", ratioText(decision.activate_prob)],
          ]}
        />
      </Grid>

      {!duration.concurrency_matched && (
        <Notice color="red">
          正式实验的并发度没有对应的实测梯度：不采用邻近梯度外推，因此不给出可靠耗时。
          {duration.note ? ` ${duration.note}` : ""}
        </Notice>
      )}
      {duration.concurrency_matched && duration.note && (
        <Notice color="gray">{duration.note}</Notice>
      )}

      <Flex direction="column" gap="2">
        <Text size="2" weight="medium">
          决策数量口径（按正式代码的分支）
        </Text>
        <Definition
          values={Object.entries(basis).map(([key, value]) => [
            BASIS_LABELS[key] || key,
            value,
          ])}
        />
        {decision.activated_non_trading_runs != null && (
          <Text size="1" color="gray">
            非交易日仍被激活的 Agent·日期望 {num(decision.activated_non_trading_runs, 2)} 个：
            这些运行会产生感知/belief 开销，但不计入决策数量，也没有被本次估算覆盖。
          </Text>
        )}
      </Flex>

      <Flex direction="column" gap="2">
        <Text size="2" weight="medium">
          各并发梯度对比
        </Text>
        <Box className="scroll-table">
          <Table.Root size="1" variant="ghost" className="benchmark-calibration-table">
            <Table.Header>
              <Table.Row>
                <Table.ColumnHeaderCell>梯度</Table.ColumnHeaderCell>
                <Table.ColumnHeaderCell>可与正式实验对比</Table.ColumnHeaderCell>
                <Table.ColumnHeaderCell>成功吞吐量（决策/秒）</Table.ColumnHeaderCell>
                <Table.ColumnHeaderCell>实测墙钟</Table.ColumnHeaderCell>
                <Table.ColumnHeaderCell>成功 Agent</Table.ColumnHeaderCell>
                <Table.ColumnHeaderCell>Agent 决策阶段预计耗时</Table.ColumnHeaderCell>
                <Table.ColumnHeaderCell>说明</Table.ColumnHeaderCell>
              </Table.Row>
            </Table.Header>
            <Table.Body>
              {comparison.length === 0 ? (
                <Table.Row>
                  <Table.Cell colSpan={7}>
                    <Text size="1" color="gray">
                      没有梯度数据。
                    </Text>
                  </Table.Cell>
                </Table.Row>
              ) : (
                comparison.map((item) => (
                  <Table.Row key={item.concurrency_level}>
                    <Table.RowHeaderCell className="tabular">
                      {num(item.concurrency_level, 0)}
                    </Table.RowHeaderCell>
                    <Table.Cell>{item.comparable_with_formal ? "是" : "否（仅参考）"}</Table.Cell>
                    <Table.Cell className="tabular">{num(item.successful_throughput, 4)}</Table.Cell>
                    <Table.Cell className="tabular">{num(item.total_wall_time_ms, 0)} 毫秒</Table.Cell>
                    <Table.Cell className="tabular">{num(item.success_agents, 0)}</Table.Cell>
                    <Table.Cell className="tabular">{secText(item.estimated_seconds)}</Table.Cell>
                    <Table.Cell>{item.note || "—"}</Table.Cell>
                  </Table.Row>
                ))
              )}
            </Table.Body>
          </Table.Root>
        </Box>
      </Flex>

      <Panel title="估算可靠性" className="benchmark-calibration">
        <Flex direction="column" gap="3">
          <Flex align="center" gap="2" wrap="wrap">
            <ReliabilityPill level={reliability.level} />
            <Text size="1" color="gray">
              对应梯度成功样本 {num(reliability.calibration_sample_agents, 0)} 个 Agent ·
              实测梯度 {(reliability.measured_levels || []).join("、") || "—"}
            </Text>
          </Flex>
          <Text size="1" color="gray">
            等级口径：中＝有同并发度实测且成功样本 ≥4；低＝成功样本少于 4；不可靠＝没有同并发度实测或无法换算（不给耗时）。
            当前版本最高为「中」；完整性通过只说明记录与结果文件一致，不代表估算可靠。
          </Text>
          <Box asChild>
            <ul className="plain-list">
              {(reliability.reasons || []).map((reason, index) => (
                <li key={index}>
                  <Text size="2">{reason}</Text>
                </li>
              ))}
            </ul>
          </Box>
        </Flex>
      </Panel>

      <Panel title="正式实验路径适用性" className="benchmark-calibration">
        <Flex direction="column" gap="3">
          <Grid columns={{ initial: "1", sm: "2" }} gap="3">
            <Definition
              values={Object.entries(PROFILE_LABELS).map(([key, label]) => [
                `校准：${label}`,
                boolText(profile[key]),
              ])}
            />
            <Definition
              values={[
                ["技术面用户占比", ratioText(coverage.technical_strategy_share)],
                ["技术面概率", ratioText(coverage.probability_of_technical)],
                [
                  "随机交易分支期望次数（上界）",
                  num(coverage.expected_random_trader_runs_upper_bound, 2),
                ],
                ["正式实验并发度", num(formal.max_workers, 0)],
              ]}
            />
          </Grid>
          <Box asChild>
            <ul className="plain-list">
              {(coverage.formal_differences || []).map((item, index) => (
                <li key={index}>
                  <Text size="2">{item}</Text>
                </li>
              ))}
            </ul>
          </Box>
          {coverage.top_user_note && <Notice color="gray">{coverage.top_user_note}</Notice>}
        </Flex>
      </Panel>

      <Grid columns={{ initial: "1", sm: "2" }} gap="3">
        <Definition
          values={[
            ["正式实验来源", formal.source?.type === "run" ? `实验 ${formal.source.run_id}` : "显式参数"],
            ["用户数", num(formal.user_count, 0)],
            ["并发度", num(formal.max_workers, 0)],
            ["激活概率", ratioText(formal.activate_prob)],
            ["日期范围", `${formal.start_date || "—"} 至 ${formal.end_date || "—"}`],
            ["日历日", num(formal.calendar_days, 0)],
          ]}
        />
        <Flex direction="column" gap="2">
          <Text size="2" weight="medium">
            未包含的成本
          </Text>
          <Box asChild>
            <ul className="plain-list">
              {(estimate.excluded_costs || []).map((item, index) => (
                <li key={index}>
                  <Text size="2">{item}</Text>
                </li>
              ))}
            </ul>
          </Box>
        </Flex>
      </Grid>

      <Flex direction="column" gap="2">
        <Text size="2" weight="medium">
          说明
        </Text>
        <Box asChild>
          <ul className="plain-list">
            {(estimate.notes || []).map((note, index) => (
              <li key={index}>
                <Text size="2">{note}</Text>
              </li>
            ))}
          </ul>
        </Box>
        <Text size="1" color="gray">
          生成时间：{stamp(estimate.created_at)}
          {estimate.updated_at ? ` · 保存时间：${stamp(estimate.updated_at)}` : ""}
        </Text>
      </Flex>
    </Flex>
  );
}

/**
 * 耗时估算面板：读取或生成估算，并在页面内展示完整数值与适用边界。
 *
 * 打开页面、切换任务或读取历史估算都不会自动生成估算；只有点击按钮才会
 * 请求 `/estimate`（只读校准数据，不执行 Agent）。
 */
export function CalibrationEstimate({ calibration, results, integrity, onSaved }) {
  const [form, setForm] = useState({
    run_id: "",
    formal_user_count: "",
    formal_max_workers: "",
    activate_prob: "0.2",
    start_date: "",
    end_date: "",
    prob_of_technical: "0.3",
  });
  const [estimate, setEstimate] = useState(null);
  const [sourceLabel, setSourceLabel] = useState("");
  const [saved, setSaved] = useState([]);
  const [savedTick, setSavedTick] = useState(0);
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const calibrationId = calibration?.calibration_id || null;
  const usingRun = form.run_id.trim() !== "";

  useEffect(() => {
    if (!calibration) return;
    const baseline = calibration.formal_baseline || {};
    const start = calibration.config?.calibration_date || "";
    setForm({
      run_id: "",
      formal_user_count: baseline.user_count == null ? "" : String(baseline.user_count),
      formal_max_workers: baseline.max_workers == null ? "" : String(baseline.max_workers),
      activate_prob: "0.2",
      start_date: start,
      end_date: start ? addDays(start, 14) : "",
      prob_of_technical: "0.3",
    });
    setEstimate(null);
    setSourceLabel("");
    setError("");
    setNotice("");
    // 只在切换任务时重置表单，避免输入过程中被上一次记录覆盖。
  }, [calibrationId]);

  useEffect(() => {
    if (!calibrationId) return undefined;
    const controller = new AbortController();
    let alive = true;
    listCalibrationEstimates(calibrationId, { signal: controller.signal })
      .then((payload) => {
        if (alive) setSaved(payload?.estimates || []);
      })
      .catch(() => {
        if (alive) setSaved([]);
      });
    return () => {
      alive = false;
      controller.abort();
    };
  }, [calibrationId, savedTick]);

  const currentIntegrity = integrity || results?.integrity || calibration?.integrity || null;
  const modelStatus = calibration?.model_status || null;
  const blocking = [];
  if (currentIntegrity?.valid !== true) {
    blocking.push("数据完整性未通过（或尚未读取）：不完整的数据不能用于估算。");
  }
  if (calibration?.concurrent_calibration?.status !== "succeeded") {
    blocking.push("并发校准尚未成功：没有可用的实测吞吐量。");
  }
  if (!modelStatus?.current_configured) {
    blocking.push("当前模型配置不可用：无法确认校准快照仍然有效。");
  } else if (!modelStatus?.matches) {
    blocking.push(
      `校准模型与当前配置不一致（${(modelStatus.changed_fields || []).join("、") || "指纹"}）：不能沿用旧吞吐量。`,
    );
  }
  const blocked = blocking.length > 0;

  const change = (key, value) => setForm((previous) => ({ ...previous, [key]: value }));

  const collect = () => {
    if (usingRun) return { run_id: form.run_id.trim() };
    const count = integerOrNull(form.formal_user_count);
    const workers = integerOrNull(form.formal_max_workers);
    const activate = numberOrNull(form.activate_prob);
    const technical = numberOrNull(form.prob_of_technical);
    if (count === null || count < 1) throw new Error("请填写正式实验用户规模（正整数）。");
    if (workers === null || workers < 1) throw new Error("请填写正式实验并发度（正整数）。");
    if (activate === null || activate < 0 || activate > 1) {
      throw new Error("激活概率必须是 0 到 1 之间的数值。");
    }
    if (technical === null || technical < 0 || technical > 1) {
      throw new Error("技术面概率必须是 0 到 1 之间的数值。");
    }
    if (!form.start_date || !form.end_date) throw new Error("请填写正式实验的开始与结束日期。");
    if (form.start_date > form.end_date) throw new Error("开始日期不能晚于结束日期。");
    return {
      formal_user_count: count,
      formal_max_workers: workers,
      activate_prob: activate,
      start_date: form.start_date,
      end_date: form.end_date,
      prob_of_technical: technical,
    };
  };

  const generate = async () => {
    if (!calibrationId || blocked) return;
    setError("");
    setNotice("");
    let params;
    try {
      params = collect();
    } catch (reason) {
      setError(reason.message);
      return;
    }
    setBusy("generate");
    try {
      const payload = await getCalibrationEstimate(calibrationId, params);
      setEstimate(payload);
      setSourceLabel("本次生成 · 未保存");
      setNotice("已生成估算（未保存）。保存后会写入独立的估算文档。");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "生成估算失败");
    } finally {
      setBusy(null);
    }
  };

  const save = async () => {
    if (!calibrationId || blocked) return;
    setError("");
    setNotice("");
    let params;
    try {
      params = collect();
    } catch (reason) {
      setError(reason.message);
      return;
    }
    setBusy("save");
    try {
      const payload = await persistCalibrationEstimate(calibrationId, params);
      setEstimate(payload);
      setSourceLabel("本次生成 · 已保存");
      setNotice(`已保存估算 ${payload.estimate_id}。`);
      setSavedTick((value) => value + 1);
      onSaved?.();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "保存估算失败");
    } finally {
      setBusy(null);
    }
  };

  const openSaved = (item) => {
    setEstimate({ ...item, persisted: true });
    setSourceLabel("已保存估算");
    setNotice(`已读取保存的估算 ${item.estimate_id}。`);
    setError("");
  };

  return (
    <Panel
      title="耗时估算"
      actions={
        <IntegrityPill integrity={currentIntegrity} status={calibration?.status} />
      }
      className="benchmark-calibration"
    >
      <Flex direction="column" gap="4">
        <Notice color="gray">
          估算只读取当前校准任务已落盘的结果，不执行 Agent、不调用模型。它只计算 Agent
          决策阶段，不是完整模拟耗时。
        </Notice>

        {/* 规则说明折叠起来，避免占用页面高度；展开后是完整判据。 */}
        <details className="disclosure benchmark-calibration-rules">
          <summary>
            <Text size="2">预测规则：最少需要哪些测速（点击展开）</Text>
          </summary>
          <Box asChild mt="2">
            <ul className="plain-list">
              <li>
                <Text size="1">
                  必须有一档并发度等于正式实验 max_workers，且该档至少 1 个 Agent 成功；
                  否则不给耗时数字（不做邻近梯度外推）。
                </Text>
              </li>
              <li>
                <Text size="1">必须先完成一次成功的串行预热，用于验证模型、样本与数据库可用。</Text>
              </li>
              <li>
                <Text size="1">结果完整性必须通过，且模型指纹与当前配置一致。</Text>
              </li>
              <li>
                <Text size="1">
                  可靠性：同档成功 Agent ≥4 为「中」，少于 4 为「低」，没有同档实测为「不可靠」；
                  当前版本最高为「中」。
                </Text>
              </li>
              <li>
                <Text size="1">
                  换用户数、激活概率或日期不需要重测；换并发度或换模型必须重新校准。
                </Text>
              </li>
            </ul>
          </Box>
        </details>

        {blocked && (
          <Notice color="red">
            <Flex direction="column" gap="1">
              <Text size="2" weight="medium">
                当前数据不能用于估算：
              </Text>
              {blocking.map((reason) => (
                <Text key={reason} size="2">
                  · {reason}
                </Text>
              ))}
            </Flex>
          </Notice>
        )}

        <Grid columns={{ initial: "1", sm: "2", md: "4" }} gap="4">
          <Flex direction="column" gap="1">
            <Text size="2" weight="medium">
              正式实验 run_id
            </Text>
            <TextField.Root
              value={form.run_id}
              aria-label="正式实验 run_id"
              placeholder="可选；填写后忽略下方显式参数"
              onChange={(event) => change("run_id", event.target.value)}
            />
          </Flex>
          <Flex direction="column" gap="1">
            <Text size="2" weight="medium">
              用户规模
            </Text>
            <TextField.Root
              type="number"
              min="1"
              step="1"
              value={form.formal_user_count}
              aria-label="用户规模"
              disabled={usingRun}
              onChange={(event) => change("formal_user_count", event.target.value)}
            />
          </Flex>
          <Flex direction="column" gap="1">
            <Text size="2" weight="medium">
              并发度（max_workers）
            </Text>
            <TextField.Root
              type="number"
              min="1"
              step="1"
              value={form.formal_max_workers}
              aria-label="并发度（max_workers）"
              disabled={usingRun}
              onChange={(event) => change("formal_max_workers", event.target.value)}
            />
          </Flex>
          <Flex direction="column" gap="1">
            <Text size="2" weight="medium">
              激活概率
            </Text>
            <TextField.Root
              type="number"
              min="0"
              max="1"
              step="0.01"
              value={form.activate_prob}
              aria-label="激活概率"
              disabled={usingRun}
              onChange={(event) => change("activate_prob", event.target.value)}
            />
          </Flex>
          <Flex direction="column" gap="1">
            <Text size="2" weight="medium">
              开始日期
            </Text>
            <TextField.Root
              type="date"
              value={form.start_date}
              aria-label="开始日期"
              disabled={usingRun}
              onChange={(event) => change("start_date", event.target.value)}
            />
          </Flex>
          <Flex direction="column" gap="1">
            <Text size="2" weight="medium">
              结束日期
            </Text>
            <TextField.Root
              type="date"
              value={form.end_date}
              aria-label="结束日期"
              disabled={usingRun}
              onChange={(event) => change("end_date", event.target.value)}
            />
          </Flex>
          <Flex direction="column" gap="1">
            <Text size="2" weight="medium">
              技术面概率
            </Text>
            <TextField.Root
              type="number"
              min="0"
              max="1"
              step="0.01"
              value={form.prob_of_technical}
              aria-label="技术面概率"
              disabled={usingRun}
              onChange={(event) => change("prob_of_technical", event.target.value)}
            />
          </Flex>
          <Flex direction="column" gap="1" justify="end">
            <Flex gap="2" wrap="wrap">
              <Button variant="soft" onClick={generate} disabled={blocked || busy !== null}>
                {busy === "generate" ? "生成中…" : "生成估算"}
              </Button>
              <Button variant="soft" color="gray" onClick={save} disabled={blocked || busy !== null}>
                {busy === "save" ? "保存中…" : "保存估算"}
              </Button>
            </Flex>
          </Flex>
        </Grid>

        {usingRun && (
          <Text size="1" color="gray">
            已填写 run_id：将按该实验的用户数、并发度、激活概率与日期范围估算。
          </Text>
        )}

        <ErrorCallout>{error}</ErrorCallout>
        {notice && <Notice color="green">{notice}</Notice>}

        <Flex direction="column" gap="2">
          <Flex align="center" justify="between" gap="3" wrap="wrap">
            <Text size="2" weight="medium">
              已保存的估算（{saved.length}）
            </Text>
            <Button
              size="1"
              variant="soft"
              color="gray"
              onClick={() => setSavedTick((value) => value + 1)}
            >
              刷新
            </Button>
          </Flex>
          {saved.length === 0 ? (
            <Text size="1" color="gray">
              还没有保存的估算；生成后可选择保存。
            </Text>
          ) : (
            <Box className="scroll-table">
              <Table.Root size="1" variant="ghost" className="benchmark-calibration-table">
                <Table.Header>
                  <Table.Row>
                    <Table.ColumnHeaderCell>估算 ID</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>用户数 / 并发度</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>预期决策数</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>Agent 决策耗时</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>可靠性</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell>生成时间</Table.ColumnHeaderCell>
                    <Table.ColumnHeaderCell />
                  </Table.Row>
                </Table.Header>
                <Table.Body>
                  {saved.map((item) => (
                    <Table.Row key={item.estimate_id}>
                      <Table.RowHeaderCell className="tabular">{item.estimate_id}</Table.RowHeaderCell>
                      <Table.Cell className="tabular">
                        {num(item.formal_config?.user_count, 0)} / {num(item.formal_config?.max_workers, 0)}
                      </Table.Cell>
                      <Table.Cell className="tabular">
                        {num(item.decision_estimate?.expected_total_decisions, 2)}
                      </Table.Cell>
                      <Table.Cell className="tabular">
                        {secText(item.duration_estimate?.estimated_seconds)}
                      </Table.Cell>
                      <Table.Cell>
                        {RELIABILITY[item.reliability?.level]?.[0] ||
                          item.reliability?.level ||
                          "—"}
                      </Table.Cell>
                      <Table.Cell>{stamp(item.updated_at || item.created_at)}</Table.Cell>
                      <Table.Cell>
                        <Button size="1" variant="ghost" onClick={() => openSaved(item)}>
                          读取
                        </Button>
                      </Table.Cell>
                    </Table.Row>
                  ))}
                </Table.Body>
              </Table.Root>
            </Box>
          )}
        </Flex>

        {estimate ? (
          <CalibrationEstimateView estimate={estimate} sourceLabel={sourceLabel} />
        ) : (
          <Empty>尚未生成或读取估算。</Empty>
        )}
      </Flex>
    </Panel>
  );
}
