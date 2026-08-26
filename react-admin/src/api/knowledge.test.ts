import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  askKnowledgeBaseTrial,
  createKnowledgeBase,
  deleteKnowledgeBase,
  getKnowledgeBasePage,
  getKnowledgeBaseTrialErrorDetail,
  getRagCapabilities,
  updateKnowledgeBase,
} from "@/api/knowledge";
import { ApiError } from "@/lib/api-error";
import { http } from "@/lib/http";

vi.mock("@/lib/http", () => ({
  http: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
  },
}));

const mockedGet = vi.mocked(http.get);
const mockedPost = vi.mocked(http.post);
const mockedPut = vi.mocked(http.put);
const mockedDelete = vi.mocked(http.delete);

describe("知识管理 API adapter", () => {
  beforeEach(() => {
    mockedGet.mockReset();
    mockedPost.mockReset();
    mockedPut.mockReset();
    mockedDelete.mockReset();
  });

  it("只通过 Go 平台路径读取知识库和能力状态", async () => {
    const page = { records: [], total: 0, page: 1, pageSize: 10 };
    const report = { capabilities: {} };
    mockedGet.mockResolvedValueOnce(page).mockResolvedValueOnce(report);

    await expect(getKnowledgeBasePage({ page: 1, pageSize: 10 })).resolves.toBe(
      page,
    );
    await expect(getRagCapabilities()).resolves.toBe(report);

    expect(mockedGet).toHaveBeenNthCalledWith(1, "/api/v1/knowledge-bases", {
      query: { page: 1, pageSize: 10 },
    });
    expect(mockedGet).toHaveBeenNthCalledWith(
      2,
      "/api/v1/rag/capabilities",
    );
  });

  it("创建、编辑和删除只使用名称与说明字段", async () => {
    const record = {
      knowledgeBaseId: "kb_01",
      name: "窗口服务知识库",
    };
    const input = { name: "窗口服务知识库", description: "服务办理资料" };
    mockedPost.mockResolvedValueOnce(record);
    mockedPut.mockResolvedValueOnce(record);
    mockedDelete.mockResolvedValueOnce(undefined);

    await expect(createKnowledgeBase(input)).resolves.toBe(record);
    await expect(updateKnowledgeBase("kb/01", input)).resolves.toBe(record);
    await expect(deleteKnowledgeBase("kb/01")).resolves.toBeUndefined();

    expect(mockedPost).toHaveBeenCalledWith("/api/v1/knowledge-bases", input);
    expect(mockedPut).toHaveBeenCalledWith(
      "/api/v1/knowledge-bases/kb%2F01",
      input,
    );
    expect(mockedDelete).toHaveBeenCalledWith(
      "/api/v1/knowledge-bases/kb%2F01",
    );
    expect(mockedPost.mock.calls[0][1]).not.toHaveProperty("ragProfileId");
    expect(mockedPut.mock.calls[0][1]).not.toHaveProperty("ragProfileVersion");
  });

  it("编辑可用 null 显式清空说明", async () => {
    const record = { knowledgeBaseId: "kb_01", name: "窗口服务知识库" };
    const input = { name: "窗口服务知识库", description: null };
    mockedPut.mockResolvedValueOnce(record);

    await expect(updateKnowledgeBase("kb_01", input)).resolves.toBe(record);

    expect(mockedPut).toHaveBeenCalledWith(
      "/api/v1/knowledge-bases/kb_01",
      input,
    );
  });

  it("试问通过 Go 非流式 endpoint 发送查询和知识库 ID", async () => {
    const input = {
      query: "窗口办理需要哪些材料？",
      knowledgeBaseIds: ["kb_01", "kb_02"],
    };
    const result = {
      requestId: "req_trial",
      answer: "请准备相关材料。",
      citations: [],
      degraded: false,
      timingMs: { total: 12.5 },
      finishReason: "stop",
      status: "answered",
    };
    mockedPost.mockResolvedValueOnce(result);

    await expect(askKnowledgeBaseTrial(input)).resolves.toBe(result);

    expect(mockedPost).toHaveBeenCalledWith(
      "/api/v1/knowledge-bases/chat",
      input,
    );
    expect(mockedPost.mock.calls[0][1]).not.toHaveProperty("debug");
    expect(mockedPost.mock.calls[0][1]).not.toHaveProperty("metadataFilter");
  });

  it("仅投影试问错误中的安全详情字段", () => {
    const detail = getKnowledgeBaseTrialErrorDetail(
      new ApiError({
        code: 422,
        status: 422,
        message: "请求被拒绝",
        data: {
          code: "KNOWLEDGE_BASE_NOT_READY",
      stage: "preflight",
      requestId: "req_trial",
      problemIds: ["kb_02", 42, ""],
          baseUrl: "https://internal.example",
          apiKey: "secret",
        },
      }),
    );

    expect(detail).toEqual({
      code: "KNOWLEDGE_BASE_NOT_READY",
      stage: "preflight",
      requestId: "req_trial",
      problemIds: ["kb_02"],
    });
    expect(detail).not.toHaveProperty("baseUrl");
    expect(detail).not.toHaveProperty("apiKey");
  });
});
