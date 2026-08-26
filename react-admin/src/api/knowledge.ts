import { http } from "@/lib/http";
import { isApiError } from "@/lib/api-error";
import type {
  KnowledgeBaseListQuery,
  KnowledgeBaseCreateInput,
  KnowledgeBaseUpdateInput,
  KnowledgeBasePage,
  KnowledgeBaseTrialErrorDetail,
  KnowledgeBaseTrialRequest,
  KnowledgeBaseTrialResult,
  RagCapabilityReport,
} from "@/types";

export function getKnowledgeBasePage(
  query: KnowledgeBaseListQuery,
): Promise<KnowledgeBasePage> {
  return http.get<KnowledgeBasePage>("/api/v1/knowledge-bases", { query });
}

export function getRagCapabilities(): Promise<RagCapabilityReport> {
  return http.get<RagCapabilityReport>("/api/v1/rag/capabilities");
}

export function askKnowledgeBaseTrial(
  input: KnowledgeBaseTrialRequest,
): Promise<KnowledgeBaseTrialResult> {
  return http.post<KnowledgeBaseTrialResult>(
    "/api/v1/knowledge-bases/chat",
    input,
  );
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function getKnowledgeBaseTrialErrorDetail(
  error: unknown,
): KnowledgeBaseTrialErrorDetail | null {
  if (!isApiError(error) || !isRecord(error.data)) return null;

  const code = error.data.code;
  const stage = error.data.stage;
  if (typeof code !== "string" || typeof stage !== "string") return null;

  const requestId = error.data.requestId;
  const problemIds = error.data.problemIds;

  return {
    code,
    stage,
    requestId: typeof requestId === "string" ? requestId : undefined,
    problemIds: Array.isArray(problemIds)
      ? problemIds.filter(
          (value): value is string =>
            typeof value === "string" && value.trim().length > 0,
        )
      : [],
  };
}

export function createKnowledgeBase(
  input: KnowledgeBaseCreateInput,
): Promise<KnowledgeBasePage["records"][number]> {
  return http.post<KnowledgeBasePage["records"][number]>(
    "/api/v1/knowledge-bases",
    input,
  );
}

export function updateKnowledgeBase(
  knowledgeBaseId: string,
  input: KnowledgeBaseUpdateInput,
): Promise<KnowledgeBasePage["records"][number]> {
  return http.put<KnowledgeBasePage["records"][number]>(
    `/api/v1/knowledge-bases/${encodeURIComponent(knowledgeBaseId)}`,
    input,
  );
}

export function deleteKnowledgeBase(knowledgeBaseId: string): Promise<void> {
  return http.delete<void>(
    `/api/v1/knowledge-bases/${encodeURIComponent(knowledgeBaseId)}`,
  );
}
