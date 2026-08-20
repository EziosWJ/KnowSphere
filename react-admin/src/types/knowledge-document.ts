import type { ApiPageRequest } from "./api";

export type KnowledgeDocumentListQuery = ApiPageRequest;

export type KnowledgeDocument = {
  documentId: string;
  knowledgeBaseId: string;
  fileId: number;
  originalName: string;
  mimeType: string;
  fileSize: number;
  status: string;
  indexStatus: string;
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
};

export type KnowledgeDocumentUploadOptions = KnowledgeDocumentRequestOptions & {
  idempotencyKey?: string;
};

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
