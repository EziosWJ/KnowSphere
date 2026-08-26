// Boundary types checked against base-go-api/docs/swagger.json by
// scripts/check-capability-contract.mjs. Keep these transport types at the
// Browser boundary; product components should not model RAG internals.

export const RAG_CAPABILITY_KEYS = [
  "knowledge_management",
  "indexing",
  "question_answering",
  "worker",
  "reranker",
] as const;

export type RagCapabilityKey = (typeof RAG_CAPABILITY_KEYS)[number];

export type RagCapabilityState = "available" | "unavailable" | "degraded";

export type RagCapabilityMissingField =
  | "base_url"
  | "model"
  | "api_key"
  | "health_url";

export type RagCapabilityStatus = {
  status: RagCapabilityState;
  reason: string;
  optional?: boolean;
  missing?: RagCapabilityMissingField[];
};
export type RagCapabilitySet = {
  knowledge_management: RagCapabilityStatus;
  indexing: RagCapabilityStatus;
  question_answering: RagCapabilityStatus;
  worker: RagCapabilityStatus;
  reranker: RagCapabilityStatus;
};

export type RagCapabilityReport = {
  capabilities: RagCapabilitySet;
};
