import React, { useId, useState } from "react";
import {
  Box,
  Button,
  Flex,
  Grid,
  Select,
  Text,
  TextField,
} from "@radix-ui/themes";
import { createCalibration } from "../api.js";
import { ErrorCallout, Notice, Panel } from "../../ui.jsx";
import { show } from "./shared.jsx";

const INITIAL = {
  run_id: "",
  formal_user_count: "",
  formal_max_workers: "",
  sample_count: "30",
  concurrency: "",
  sampling_rule: "stratified",
  random_seed: "20260916",
  calibration_date: "2023-06-15",
};

const integer = (text) => {
  const trimmed = String(text ?? "").trim();
  if (!trimmed) return null;
  const parsed = Number(trimmed);
  return Number.isInteger(parsed) ? parsed : null;
};

function Field({ label, hint, children }) {
  return (
    <Flex asChild direction="column" gap="1">
      <label>
        <Text size="2" weight="medium">
          {label}
        </Text>
        {children}
        {hint && (
          <Text size="1" color="gray">
            {hint}
          </Text>
        )}
      </label>
    </Flex>
  );
}

/**
 * 创建校准任务：只保存配置快照与样本名单。
 *
 * 这一步不会执行 Agent、不会调用模型；样本与分层分布由后端按目标实验的
 * 真实 Agent 总体抽取，前端不再抽样。
 */
export function CalibrationCreate({ onCreated }) {
  const ids = {
    runId: useId(),
    users: useId(),
    workers: useId(),
    samples: useId(),
    concurrency: useId(),
    seed: useId(),
    date: useId(),
  };
  const [form, setForm] = useState(INITIAL);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [created, setCreated] = useState(null);

  const change = (key, value) => setForm((previous) => ({ ...previous, [key]: value }));
  const usingRun = form.run_id.trim() !== "";

  const submit = async (event) => {
    event.preventDefault();
    if (saving) return;
    setError("");
    setCreated(null);

    const payload = {
      sample_count: integer(form.sample_count),
      concurrency: integer(form.concurrency),
      sampling_rule: form.sampling_rule,
      random_seed: integer(form.random_seed),
      calibration_date: form.calibration_date,
    };

    if (form.run_id.trim()) {
      payload.run_id = form.run_id.trim();
    } else {
      const count = integer(form.formal_user_count);
      if (count === null || count < 1) {
        setError("请填写目标正式实验的 Agent 数量（正整数），或填写已创建实验的 run_id。");
        return;
      }
      payload.formal_user_count = count;
      const workers = integer(form.formal_max_workers);
      if (form.formal_max_workers.trim() && (workers === null || workers < 1)) {
        setError("正式实验并发度必须是正整数；留空则沿用目标实验配置。");
        return;
      }
      if (workers !== null) payload.formal_max_workers = workers;
    }

    if (payload.sample_count !== null && payload.sample_count < 1) {
      setError("校准样本数量必须是正整数。");
      return;
    }
    if (form.sample_count.trim() && payload.sample_count === null) {
      setError("校准样本数量必须是整数；留空时后端默认 30。");
      return;
    }
    if (form.concurrency.trim() && (payload.concurrency === null || payload.concurrency < 1)) {
      setError("校准并发度必须是正整数；留空时沿用目标实验的 max_workers。");
      return;
    }
    if (form.random_seed.trim() && payload.random_seed === null) {
      setError("随机种子必须是整数；留空时使用项目默认值。");
      return;
    }
    if (!payload.calibration_date) {
      setError("请填写校准日期（YYYY-MM-DD）。");
      return;
    }
    // 留空的可选数值不传给后端，让后端使用目标实验或项目默认值。
    for (const key of ["sample_count", "concurrency", "random_seed"]) {
      if (payload[key] === null) delete payload[key];
    }

    setSaving(true);
    try {
      const record = await createCalibration(payload);
      setCreated(record);
      onCreated?.(record);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "创建校准任务失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Panel
      title="创建校准任务"
      actions={<Text size="1" color="gray">只保存配置与样本，不调用模型</Text>}
    >
      <form onSubmit={submit} className="benchmark-calibration">
        <Flex direction="column" gap="4">
          <Grid columns={{ initial: "1", sm: "2", md: "3" }} gap="4">
            <Field label="目标实验 run_id" hint="已创建实验时填写，可自动带出用户数与并发度">
              <TextField.Root
                id={ids.runId}
                value={form.run_id}
                placeholder="留空则按下方的显式参数"
                onChange={(event) => change("run_id", event.target.value)}
              />
            </Field>
            <Field label="正式实验 Agent 数" hint="目标实验实际使用的 user_count">
              <TextField.Root
                id={ids.users}
                type="number"
                min="1"
                step="1"
                value={form.formal_user_count}
                placeholder="如 40"
                disabled={usingRun}
                onChange={(event) => change("formal_user_count", event.target.value)}
              />
            </Field>
            <Field label="正式实验并发度" hint="目标实验的 max_workers；留空则沿用实验配置">
              <TextField.Root
                id={ids.workers}
                type="number"
                min="1"
                step="1"
                value={form.formal_max_workers}
                placeholder="如 4"
                disabled={usingRun}
                onChange={(event) => change("formal_max_workers", event.target.value)}
              />
            </Field>
            <Field label="校准样本数量" hint="从目标实验的 Agent 总体中抽取；留空默认 30">
              <TextField.Root
                id={ids.samples}
                type="number"
                min="1"
                step="1"
                value={form.sample_count}
                onChange={(event) => change("sample_count", event.target.value)}
              />
            </Field>
            <Field label="校准并发度" hint="记录在配置快照中；留空沿用目标实验 max_workers">
              <TextField.Root
                id={ids.concurrency}
                type="number"
                min="1"
                step="1"
                value={form.concurrency}
                placeholder="如 4"
                onChange={(event) => change("concurrency", event.target.value)}
              />
            </Field>
            <Field label="抽样规则">
              <Select.Root
                value={form.sampling_rule}
                onValueChange={(value) => change("sampling_rule", value)}
              >
                <Select.Trigger aria-label="抽样规则" />
                <Select.Content>
                  <Select.Item value="stratified">分层随机（strategy × user_type）</Select.Item>
                  <Select.Item value="user_id_prefix">user_id 升序前缀</Select.Item>
                </Select.Content>
              </Select.Root>
            </Field>
            <Field label="随机种子" hint="分层抽样可复现；前缀规则不受影响">
              <TextField.Root
                id={ids.seed}
                type="number"
                step="1"
                value={form.random_seed}
                onChange={(event) => change("random_seed", event.target.value)}
              />
            </Field>
            <Field label="校准日期" hint="预热与并发校准使用的首日日期">
              <TextField.Root
                id={ids.date}
                type="date"
                value={form.calibration_date}
                onChange={(event) => change("calibration_date", event.target.value)}
              />
            </Field>
          </Grid>

          {usingRun && (
            <Notice color="gray">
              已填写 run_id：将直接使用该实验的用户数与并发度，显式参数不参与创建。
            </Notice>
          )}

          <ErrorCallout>{error}</ErrorCallout>

          {created && (
            <Notice color="green">
              已创建校准任务 <Box as="span" className="benchmark-calibration-code">{show(created.calibration_id)}</Box>
              ：{created.sample?.selected_count} 个样本，尚未执行任何 Agent。
            </Notice>
          )}

          <Flex align="center" gap="3" wrap="wrap">
            <Button type="submit" disabled={saving}>
              {saving ? "创建中…" : "创建校准任务"}
            </Button>
            <Text size="1" color="gray">
              目标实验规模、样本数与分层分布会在创建后固定，历史记录不会重新抽样。
            </Text>
          </Flex>
        </Flex>
      </form>
    </Panel>
  );
}
