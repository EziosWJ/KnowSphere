import type { RagCapabilityReport, RagCapabilitySet } from "@/types";

const defaultCapabilities: RagCapabilitySet = {
  knowledge_management: {
    status: "available",
    reason: "FOUNDATION_READY",
  },
  indexing: { status: "available", reason: "READY" },
  question_answering: { status: "available", reason: "READY" },
  worker: { status: "available", reason: "HEARTBEAT_FRESH" },
  reranker: { status: "available", reason: "READY" },
};

export function createCapabilityReport(
  overrides: Partial<RagCapabilitySet> = {},
): RagCapabilityReport {
  return {
    capabilities: { ...defaultCapabilities, ...overrides },
  };
}
