import { http } from "@/lib/http";
import type {
  KnowledgeBaseSummary,
  KnowledgeDocument,
  KnowledgeDocumentListQuery,
  KnowledgeDocumentPage,
  KnowledgeDocumentRequestOptions,
  KnowledgeDocumentUploadOptions,
} from "@/types/knowledge-document";

const KNOWLEDGE_BASES_PATH = "/api/v1/knowledge-bases";

function knowledgeBasePath(knowledgeBaseId: string) {
  return `${KNOWLEDGE_BASES_PATH}/${encodeURIComponent(knowledgeBaseId)}`;
}

function documentsPath(knowledgeBaseId: string) {
  return `${knowledgeBasePath(knowledgeBaseId)}/documents`;
}

function documentPath(knowledgeBaseId: string, documentId: string) {
  return `${documentsPath(knowledgeBaseId)}/${encodeURIComponent(documentId)}`;
}

function createRequestId(prefix: string) {
  if (globalThis.crypto?.randomUUID) {
    return `${prefix}-${globalThis.crypto.randomUUID()}`;
  }

  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

function requestHeaders(options?: KnowledgeDocumentRequestOptions) {
  const headers: Record<string, string> = {
    "X-Request-ID": options?.requestId ?? createRequestId("knowledge-document"),
  };
  if (options?.idempotencyKey) {
    headers["Idempotency-Key"] = options.idempotencyKey;
  }
  return headers;
}

export function getKnowledgeBaseDetail(
  knowledgeBaseId: string,
): Promise<KnowledgeBaseSummary> {
  return http.get<KnowledgeBaseSummary>(knowledgeBasePath(knowledgeBaseId));
}

export function getKnowledgeDocumentPage(
  knowledgeBaseId: string,
  query: KnowledgeDocumentListQuery,
): Promise<KnowledgeDocumentPage> {
  return http.get<KnowledgeDocumentPage>(documentsPath(knowledgeBaseId), {
    query,
  });
}

export function uploadKnowledgeDocument(
  knowledgeBaseId: string,
  file: File,
  options: KnowledgeDocumentUploadOptions = {},
): Promise<KnowledgeDocument> {
  const formData = new FormData();
  formData.append("file", file);

  return http.post<KnowledgeDocument>(documentsPath(knowledgeBaseId), formData, {
    headers: {
      ...requestHeaders(options),
      "Idempotency-Key":
        options.idempotencyKey ?? createRequestId("knowledge-upload"),
    },
  });
}

export function refreshKnowledgeDocument(
  knowledgeBaseId: string,
  documentId: string,
  options?: KnowledgeDocumentRequestOptions,
): Promise<KnowledgeDocument> {
  return http.post<KnowledgeDocument>(
    `${documentPath(knowledgeBaseId, documentId)}/sync/refresh`,
    undefined,
    { headers: requestHeaders(options) },
  );
}

export function retryKnowledgeDocument(
  knowledgeBaseId: string,
  documentId: string,
  options?: KnowledgeDocumentRequestOptions,
): Promise<KnowledgeDocument> {
  return http.post<KnowledgeDocument>(
    `${documentPath(knowledgeBaseId, documentId)}/sync/retry`,
    undefined,
    { headers: requestHeaders(options) },
  );
}

export function deleteKnowledgeDocument(
  knowledgeBaseId: string,
  documentId: string,
  options?: KnowledgeDocumentRequestOptions,
): Promise<void> {
  return http.delete<void>(documentPath(knowledgeBaseId, documentId), undefined, {
    headers: requestHeaders(options),
  });
}
