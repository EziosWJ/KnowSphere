import { beforeEach, describe, expect, it, vi } from "vitest";
import { http } from "@/lib/http";
import {
  deleteKnowledgeDocument,
  getKnowledgeBaseDetail,
  getKnowledgeDocumentPage,
  refreshKnowledgeDocument,
  retryKnowledgeDocument,
  uploadKnowledgeDocument,
} from "@/api/knowledge-document";

vi.mock("@/lib/http", () => ({
  http: {
    get: vi.fn(),
    post: vi.fn(),
    delete: vi.fn(),
  },
}));

const mockedHttp = vi.mocked(http);

describe("知识文档 API adapter", () => {
  beforeEach(() => {
    mockedHttp.get.mockReset();
    mockedHttp.post.mockReset();
    mockedHttp.delete.mockReset();
  });

  it("通过 Go 路径读取知识库详情和文档分页", async () => {
    const knowledgeBase = { knowledgeBaseId: "kb_01", name: "窗口知识库" };
    const page = { records: [], total: 0, page: 1, pageSize: 10 };
    mockedHttp.get.mockResolvedValueOnce(knowledgeBase).mockResolvedValueOnce(page);

    await expect(getKnowledgeBaseDetail("kb_01")).resolves.toBe(knowledgeBase);
    await expect(
      getKnowledgeDocumentPage("kb_01", { page: 1, pageSize: 10 }),
    ).resolves.toBe(page);

    expect(mockedHttp.get).toHaveBeenNthCalledWith(
      1,
      "/api/v1/knowledge-bases/kb_01",
    );
    expect(mockedHttp.get).toHaveBeenNthCalledWith(
      2,
      "/api/v1/knowledge-bases/kb_01/documents",
      { query: { page: 1, pageSize: 10 } },
    );
  });

  it("上传使用知识文档 multipart endpoint 和幂等/请求头", async () => {
    const file = new File(["# hello"], "guide.md", { type: "text/markdown" });
    const document = { documentId: "doc_01" };
    mockedHttp.post.mockResolvedValueOnce(document);

    await expect(
      uploadKnowledgeDocument("kb_01", file, {
        idempotencyKey: "upload-1",
        requestId: "request-1",
      }),
    ).resolves.toBe(document);

    const [path, body, options] = mockedHttp.post.mock.calls[0] as [
      string,
      FormData,
      { headers: Record<string, string> },
    ];
    expect(path).toBe("/api/v1/knowledge-bases/kb_01/documents");
    expect(body).toBeInstanceOf(FormData);
    expect(body.get("file")).toBe(file);
    expect(options).toEqual({
      headers: {
        "Idempotency-Key": "upload-1",
        "X-Request-ID": "request-1",
      },
    });
  });

  it("同步、重试和删除均走 Go 文档生命周期路径并携带请求 ID", async () => {
    mockedHttp.post.mockResolvedValue({ documentId: "doc_01" });
    mockedHttp.delete.mockResolvedValue(undefined);

    await refreshKnowledgeDocument("kb_01", "doc_01", { requestId: "r-refresh" });
    await retryKnowledgeDocument("kb_01", "doc_01", { requestId: "r-retry" });
    await deleteKnowledgeDocument("kb_01", "doc_01", {
      requestId: "r-delete",
      idempotencyKey: "delete-command-1",
    });

    expect(mockedHttp.post).toHaveBeenNthCalledWith(
      1,
      "/api/v1/knowledge-bases/kb_01/documents/doc_01/sync/refresh",
      undefined,
      { headers: { "X-Request-ID": "r-refresh" } },
    );
    expect(mockedHttp.post).toHaveBeenNthCalledWith(
      2,
      "/api/v1/knowledge-bases/kb_01/documents/doc_01/sync/retry",
      undefined,
      { headers: { "X-Request-ID": "r-retry" } },
    );
    expect(mockedHttp.delete).toHaveBeenCalledWith(
      "/api/v1/knowledge-bases/kb_01/documents/doc_01",
      undefined,
      {
        headers: {
          "X-Request-ID": "r-delete",
          "Idempotency-Key": "delete-command-1",
        },
      },
    );
  });

  it("重试允许调用方沿边界传递稳定幂等键", async () => {
    mockedHttp.post.mockResolvedValueOnce({ documentId: "doc_01" });

    await retryKnowledgeDocument("kb_01", "doc_01", {
      requestId: "r-retry",
      idempotencyKey: "retry-command-1",
    });

    expect(mockedHttp.post).toHaveBeenCalledWith(
      "/api/v1/knowledge-bases/kb_01/documents/doc_01/sync/retry",
      undefined,
      {
        headers: {
          "X-Request-ID": "r-retry",
          "Idempotency-Key": "retry-command-1",
        },
      },
    );
  });
});
