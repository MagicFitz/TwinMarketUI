import React from "react";
import { AlertDialog, Badge, Button, Flex } from "@radix-ui/themes";
import { duration } from "../../lib.js";

/**
 * 校准视图共用的状态与格式化口径。
 *
 * 核心约定：`null` 表示后端明确没有值，一律显示“—”，不能写成 0；
 * `duration_ms` 是流程耗时，`agent_duration_ms` 才是 Agent 决策耗时。
 */

export const show = (value) =>
  value === null || value === undefined || value === "" ? "—" : value;

/** 通用数字格式化：null/非数值为“—”，0 仍然显示 0。 */
export const num = (value, digits = 2) =>
  value == null || !Number.isFinite(Number(value))
    ? "—"
    : Number(value).toLocaleString("zh-CN", { maximumFractionDigits: digits });

/** 毫秒耗时：1 秒以内保留毫秒，避免显示成“0 秒”。 */
export const msText = (value) => {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  const number = Number(value);
  return number < 1000 ? `${num(number, 2)} 毫秒` : duration(number);
};

export const secText = (value) =>
  value == null || !Number.isFinite(Number(value)) ? "—" : `${num(value, 2)} 秒`;

export const hourText = (value) =>
  value == null || !Number.isFinite(Number(value)) ? "—" : `${num(value, 3)} 小时`;

/** 0–1 的比例 → 百分比。 */
export const ratioText = (value) =>
  value == null || !Number.isFinite(Number(value))
    ? "—"
    : `${(Number(value) * 100).toFixed(1)}%`;

/** 0–1 的阈值 → 是/否文字，null 保持未知。 */
export const boolText = (value) => (value == null ? "—" : value ? "是" : "否");

export const errorText = (error) => {
  if (!error) return "—";
  if (typeof error === "string") return error;
  return error.message || error.type || "—";
};

export const CALIBRATION_STATUS = {
  configured: ["未开始", "gray"],
  running: ["运行中", "blue"],
  succeeded: ["已成功", "green"],
  failed: ["已失败", "red"],
};

export const RELIABILITY = {
  high: ["高", "green"],
  medium: ["中", "amber"],
  low: ["低", "orange"],
  unreliable: ["不可靠", "red"],
};

export function Pill({ color = "gray", children }) {
  return (
    <Badge color={color} variant="soft" radius="full" size="1">
      {children}
    </Badge>
  );
}

/** 校准任务或其阶段的状态徽章；未知值原样显示，不猜测。 */
export function StatusPill({ status }) {
  const [label, color] = CALIBRATION_STATUS[status] || [status || "—", "gray"];
  return <Pill color={color}>{label}</Pill>;
}

/**
 * 数据完整性徽章。
 * 只反映记录与结果文件是否一致，不代表估算可靠或正式实验路径匹配；
 * 尚未执行任何阶段的任务不应显示“完整性通过”。
 */
export function IntegrityPill({ integrity, status }) {
  if (status === "configured") return <Pill color="gray">尚未执行（无结果可校验）</Pill>;
  if (!integrity) return <Pill color="gray">完整性未知</Pill>;
  return integrity.valid ? (
    <Pill color="green">数据完整性通过</Pill>
  ) : (
    <Pill color="red">结果不完整</Pill>
  );
}

export function ReliabilityPill({ level }) {
  const [label, color] = RELIABILITY[level] || [level || "未知", "gray"];
  return <Pill color={color}>估算可靠性：{label}</Pill>;
}

/** Token 是否完整；false 时必须显式标注，不能把缺失的 Token 当 0。 */
export function TokenNote({ complete }) {
  if (complete !== false) return null;
  return <Pill color="amber">Token 不完整</Pill>;
}

/**
 * 通用二次确认对话框。
 *
 * 用于任何会发起真实 LLM 调用的动作：确认按钮使用红色（危险操作），
 * 关闭对话框不会触发任何请求。
 */
export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  extra,
  confirmLabel = "确认执行",
  onConfirm,
}) {
  return (
    <AlertDialog.Root open={open} onOpenChange={onOpenChange}>
      <AlertDialog.Content maxWidth="560px">
        <AlertDialog.Title>{title}</AlertDialog.Title>
        <AlertDialog.Description size="2">{description}</AlertDialog.Description>
        {extra}
        <Flex justify="end" gap="3" mt="4">
          <AlertDialog.Cancel>
            <Button variant="soft" color="gray">
              取消
            </Button>
          </AlertDialog.Cancel>
          <AlertDialog.Action>
            <Button color="red" onClick={onConfirm}>
              {confirmLabel}
            </Button>
          </AlertDialog.Action>
        </Flex>
      </AlertDialog.Content>
    </AlertDialog.Root>
  );
}
