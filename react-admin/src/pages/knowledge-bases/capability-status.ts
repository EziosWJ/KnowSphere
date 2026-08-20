import {
  RAG_CAPABILITY_KEYS,
  type RagCapabilityKey,
  type RagCapabilityReport,
  type RagCapabilityStatus,
} from "@/types";

export type CapabilityTone = "success" | "warning" | "error" | "neutral";

export type CapabilityView = {
  key: RagCapabilityKey;
  label: string;
  status: string;
  statusLabel: string;
  tone: CapabilityTone;
  reasonLabel: string;
  missingLabels: string[];
};

const capabilityLabels: Record<RagCapabilityKey, string> = {
  knowledge_management: "知识管理",
  indexing: "索引",
  question_answering: "问答",
  worker: "Worker",
  reranker: "Reranker",
};

const statusMeta: Record<
  string,
  { label: string; tone: CapabilityTone }
> = {
  available: { label: "可用", tone: "success" },
  degraded: { label: "降级", tone: "warning" },
  unavailable: { label: "不可用", tone: "error" },
  unknown: { label: "未报告", tone: "neutral" },
};

const reasonLabels: Record<string, string> = {
  FOUNDATION_READY: "管理依赖正常",
  FOUNDATION_NOT_READY: "管理依赖尚未满足",
  READY: "执行链路可用",
  EMBEDDING_NOT_AVAILABLE: "Embedding 模型不可用",
  WORKER_NOT_AVAILABLE: "索引 Worker 不可用",
  CHAT_NOT_AVAILABLE: "问答模型不可用",
  RERANKER_DEGRADED: "Reranker 降级，问答仍可继续",
  WORKER_HEARTBEAT_UNAVAILABLE: "Worker 心跳不可用",
  WORKER_HEARTBEAT_EXPIRED: "Worker 心跳已过期",
  HEARTBEAT_FRESH: "Worker 心跳正常",
  HEARTBEAT_MISSING: "Worker 尚未报告心跳",
  HEARTBEAT_EXPIRED: "Worker 心跳已过期",
  EMBEDDING_NOT_CONFIGURED: "Embedding 模型配置不完整",
  CHAT_NOT_CONFIGURED: "问答模型配置不完整",
  RERANKER_NOT_CONFIGURED: "Reranker 未配置（可选能力）",
  RERANKER_OPTIONAL: "Reranker 为可选能力，当前使用降级路径",
  MODEL_HEALTHY: "模型健康检查通过",
  MODEL_HEALTHCHECK_FAILED: "模型健康检查失败",
};

const missingLabels: Record<string, string> = {
  base_url: "服务地址",
  model: "模型名称",
  api_key: "访问凭据",
  health_url: "健康检查地址",
};

function normalizeStatus(value?: string) {
  const normalized = value?.trim().toLowerCase();
  return normalized && statusMeta[normalized] ? normalized : "unknown";
}

function getFallbackReason(status: string) {
  if (status === "available") return "当前报告可用";
  if (status === "degraded") return "当前能力处于降级状态";
  if (status === "unavailable") return "当前能力不可用";
  return "尚未收到能力原因说明";
}

function mapMissingLabels(values?: string[]) {
  return Array.from(
    new Set(
      (values ?? [])
        .map((value) => missingLabels[value])
        .filter((value): value is string => Boolean(value)),
    ),
  );
}

export function mapCapabilityStatus(
  key: RagCapabilityKey,
  value?: RagCapabilityStatus,
): CapabilityView {
  const status = normalizeStatus(value?.status);
  const meta = statusMeta[status];
  const reason = value?.reason?.trim().toUpperCase();
  const reasonLabel =
    (reason && reasonLabels[reason]) || getFallbackReason(status);

  return {
    key,
    label: capabilityLabels[key],
    status,
    statusLabel: meta.label,
    tone: meta.tone,
    reasonLabel,
    missingLabels: mapMissingLabels(value?.missing),
  };
}

export function mapCapabilityReport(
  report?: RagCapabilityReport | null,
): CapabilityView[] {
  return RAG_CAPABILITY_KEYS.map((key) =>
    mapCapabilityStatus(key, report?.capabilities[key]),
  );
}
