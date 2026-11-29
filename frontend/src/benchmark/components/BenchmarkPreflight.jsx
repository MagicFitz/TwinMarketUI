import React, { useState } from "react";
import { Box, Flex, Heading, Separator, Text } from "@radix-ui/themes";
import { AgentSamplePreview } from "./AgentSamplePreview.jsx";
import { BenchmarkProgress } from "./BenchmarkProgress.jsx";
import { BenchmarkTaskResult } from "./BenchmarkTaskResult.jsx";
import { BenchmarkHistory } from "./BenchmarkHistory.jsx";
import { BENCHMARK_DEFAULT_DATE } from "../hooks.js";
import "../benchmark.css";

/**
 * 智能体空间的单 Agent 测速区域（V1 Pre-flight）。
 *
 * 组合已有组件，不重复实现调度或数据请求：
 * - AgentSamplePreview 提供样本与数量；成功响应通过 onSamplesLoaded 交给测速队列，
 *   队列在 start() 时固定 user_ids 快照，之后再改样本数量不会影响已启动的队列。
 * - BenchmarkProgress 持有唯一的 useBenchmarkQueue 实例；其内部通过 queue 属性
 *   复用同一实例，不再创建第二个队列。
 * - 队列行与历史行都回传 task_id，交给 BenchmarkTaskResult 展示单任务结果。
 * - BenchmarkHistory 内部渲染对比面板（≥2 个任务时）。
 *
 * 默认日期固定为 2023-06-15，不绑定创建实验页的表单日期。
 */
export function BenchmarkPreflight() {
  const [sample, setSample] = useState(null);
  const [selectedTaskId, setSelectedTaskId] = useState(null);
  const agents = sample?.agents ?? [];
  const userCount = sample?.requested_count;

  return (
    <Box className="benchmark-preflight" pt="2">
      <Flex align="baseline" gap="3" wrap="wrap">
        <Heading as="h2" size="4">
          单 Agent 测速
        </Heading>
        <Text size="1" color="gray">
          Pre-flight · 固定日期 {BENCHMARK_DEFAULT_DATE}
        </Text>
      </Flex>
      <Text as="p" size="2" color="gray" mt="1" mb="4">
        对单个 Agent 做真实首日决策测速：预览样本、串行执行并查看结果，用于快速确认模型与数据可用。
      </Text>
      <Separator size="4" mb="4" />
      <Flex direction="column" gap="4">
        <AgentSamplePreview defaultUserCount={10} onSamplesLoaded={setSample} />
        <BenchmarkProgress
          agents={agents}
          userCount={userCount}
          onSelectTask={setSelectedTaskId}
        />
        <BenchmarkTaskResult taskId={selectedTaskId} />
        <BenchmarkHistory selectedTaskId={selectedTaskId} onSelectTask={setSelectedTaskId} />
      </Flex>
    </Box>
  );
}
