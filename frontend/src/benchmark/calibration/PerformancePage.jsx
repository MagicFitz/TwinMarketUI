import React, { useState } from "react";
import { Badge, Flex, Text } from "@radix-ui/themes";
import { PageHeader, Notice } from "../../ui.jsx";
import { useRouter } from "../../router.jsx";
import { CalibrationCreate } from "./CalibrationCreate.jsx";
import { CalibrationHistory } from "./CalibrationHistory.jsx";
import { CalibrationDetail } from "./CalibrationDetail.jsx";
import "../benchmark.css";

// 该功能属于智能体板块：以 `?view=performance` 打开，校准 ID 用于刷新恢复。
const ROUTE = "/studio/Agent?view=performance";

/**
 * 性能评估视图：校准任务 → 样本 → 预热 → 并发校准 → 结果/完整性 → 耗时估算。
 *
 * 独立页面与智能体板块内的标签共用同一实现；在板块内由 `embedded` 关闭页面标题。
 * 选中的校准任务写入 `?calibration=<id>`，刷新或分享地址后仍能重新读取同一份
 * 历史记录；页面加载只发 GET，不会执行 Agent。
 */
export function PerformancePage({ embedded = false }) {
  const { route, navigate } = useRouter();
  const selectedId = route?.calibration || null;
  const [historyTick, setHistoryTick] = useState(0);

  const select = (calibrationId) => {
    navigate(`${ROUTE}&calibration=${encodeURIComponent(calibrationId)}`, { replace: true });
  };

  return (
    <>
      {!embedded && (
        <PageHeader
          title="性能评估"
          description="为正式实验校准 Agent 决策耗时：抽样 → 串行预热 → 并发校准 → 结果与完整性 → 耗时估算。页面不会自动执行 Agent 或调用模型。"
          actions={<Badge color="amber" variant="soft">真实调用需手动确认</Badge>}
        />
      )}

      <Flex direction="column" gap="4">
        {embedded && (
          <Text size="1" color="gray">
            为正式实验校准 Agent 决策耗时：抽样 → 预热 → 并发校准 → 结果与完整性 → 耗时估算。
            真实模型调用需手动确认，页面加载不会执行 Agent。
          </Text>
        )}

        <CalibrationCreate
          onCreated={(record) => {
            setHistoryTick((value) => value + 1);
            select(record.calibration_id);
          }}
        />

        <CalibrationHistory
          selectedId={selectedId}
          onSelect={select}
          refreshToken={historyTick}
        />

        {selectedId ? (
          <CalibrationDetail
            key={selectedId}
            calibrationId={selectedId}
            onChanged={() => setHistoryTick((value) => value + 1)}
          />
        ) : (
          <Notice color="gray">
            选择上方任一历史校准任务，或先创建一个新的校准任务。打开历史任务只读取已落盘的记录与结果。
          </Notice>
        )}

        <Text size="1" color="gray">
          预热的耗时代码路径与正式实验不同：预热强制激活、非 top 用户、无论坛与撮合，
          因此只能用来验证链路与估算决策阶段，不能当作完整模拟耗时。
        </Text>
      </Flex>
    </>
  );
}
