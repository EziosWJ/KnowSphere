import type { ApiPageRequest } from "./api";
export type {
  RagCapabilityKey,
  RagCapabilityMissingField,
  RagCapabilityReport,
  RagCapabilitySet,
  RagCapabilityState,
  RagCapabilityStatus,
} from "./generated/rag-capabilities";
export { RAG_CAPABILITY_KEYS } from "./generated/rag-capabilities";

export type KnowledgeBaseListQuery = ApiPageRequest;

export type KnowledgeBaseCreateInput = {
  name: string;
  description?: string;
};

export type KnowledgeBaseUpdateInput = {
  name?: string;
  description?: string | null;
};

export type KnowledgeBaseRecord = {
  knowledgeBaseId: string;
  name: string;
  description?: string | null;
  status: string;
  ragProfileId: string;
  ragProfileVersion: number;
  syncStatus: string;
  syncErrorStage?: string;
  syncErrorCode?: string;
  syncErrorMessage?: string;
  ragActiveIndexVersion?: number;
  embeddingModelAlias?: string;
  embeddingDimension?: number | null;
  createdAt: string;
  updatedAt: string;
};

export type KnowledgeBasePage = {
  records: KnowledgeBaseRecord[];
  total: number;
  page: number;
  pageSize: number;
};

export type KnowledgeBaseTrialRequest = {
  query: string;
  knowledgeBaseIds: string[];
};

export type KnowledgeBaseTrialCitation = {
  citationId: string;
  documentId: string;
  chunkId: string;
  page?: number | null;
  title?: string | null;
};

export type KnowledgeBaseTrialResult = {
  requestId: string;
  status: string;
  answer: string;
  citations: KnowledgeBaseTrialCitation[];
  degraded: boolean;
  timingMs: Record<string, number>;
  finishReason: string;
};

export type KnowledgeBaseTrialErrorDetail = {
  code: string;
  stage: string;
  requestId?: string;
  problemIds: string[];
};
