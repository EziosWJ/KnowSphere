import type { ApiPageRequest } from "./api";

export type KnowledgeDocumentListQuery = ApiPageRequest;

export const KNOWLEDGE_DOCUMENT_PRODUCT_STATUSES = [
  "active",
  "deleting",
  "deleted",
] as const;

export type KnowledgeDocumentProductStatus =
  (typeof KNOWLEDGE_DOCUMENT_PRODUCT_STATUSES)[number];

export const KNOWLEDGE_DOCUMENT_INDEX_STATUSES = [
  "pending",
  "queued",
  "running",
  "succeeded",
  "failed",
] as const;

export type KnowledgeDocumentIndexStatus =
  (typeof KNOWLEDGE_DOCUMENT_INDEX_STATUSES)[number];

export type KnowledgeDocument = {
  documentId: string;
  knowledgeBaseId: string;
  fileId: number;
  originalName: string;
  mimeType: string;
  fileSize: number;
  status: KnowledgeDocumentProductStatus;
  indexStatus: KnowledgeDocumentIndexStatus;
  ragIndexVersion?: number | null;
  ragChunkCount?: number | null;
  ragJobId?: string | null;
  ragAttempts?: number;
  ragQueuedAt?: string | null;
  ragStartedAt?: string | null;
  ragFinishedAt?: string | null;
  lastRefreshedAt?: string | null;
  syncErrorStage?: string | null;
  syncErrorCode?: string | null;
  syncErrorMessage?: string | null;
  createdAt: string;
  updatedAt: string;
};

export type KnowledgeDocumentPage = {
  records: KnowledgeDocument[];
  total: number;
  page: number;
  pageSize: number;
};

export type KnowledgeDocumentRequestOptions = {
  requestId?: string;
  idempotencyKey?: string;
};

export type KnowledgeDocumentUploadOptions = KnowledgeDocumentRequestOptions;

export type KnowledgeBaseSummary = {
  knowledgeBaseId: string;
  name: string;
  description?: string | null;
  status: string;
  ragProfileId: string;
  ragProfileVersion: number;
  syncStatus: string;
  syncErrorStage?: string | null;
  syncErrorCode?: string | null;
  syncErrorMessage?: string | null;
  ragActiveIndexVersion?: number | null;
  embeddingModelAlias?: string | null;
  embeddingDimension?: number | null;
  createdAt: string;
  updatedAt: string;
};
