import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { StrictMode } from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  deleteKnowledgeDocument,
  getKnowledgeBaseDetail,
  getKnowledgeDocumentPage,
  refreshKnowledgeDocument,
  retryKnowledgeDocument,
  uploadKnowledgeDocument,
} from "@/api/knowledge-document";
import { getRagCapabilities } from "@/api/knowledge";
import { KnowledgeBaseDetailPage } from "@/pages/knowledge-bases/detail";
import type {
  KnowledgeBaseSummary,
  KnowledgeDocument,
  KnowledgeDocumentPage,
} from "@/types/knowledge-document";
import { createCapabilityReport } from "./capability-test-fixture";

vi.mock("@/api/knowledge-document", () => ({
  deleteKnowledgeDocument: vi.fn(),
  getKnowledgeBaseDetail: vi.fn(),
  getKnowledgeDocumentPage: vi.fn(),
  refreshKnowledgeDocument: vi.fn(),
  retryKnowledgeDocument: vi.fn(),
  uploadKnowledgeDocument: vi.fn(),
}));

vi.mock("@/api/knowledge", () => ({
  getRagCapabilities: vi.fn(),
}));

const mockedGetKnowledgeBaseDetail = vi.mocked(getKnowledgeBaseDetail);
const mockedGetKnowledgeDocumentPage = vi.mocked(getKnowledgeDocumentPage);
const mockedGetRagCapabilities = vi.mocked(getRagCapabilities);
const mockedUploadKnowledgeDocument = vi.mocked(uploadKnowledgeDocument);
const mockedRefreshKnowledgeDocument = vi.mocked(refreshKnowledgeDocument);
const mockedRetryKnowledgeDocument = vi.mocked(retryKnowledgeDocument);
const mockedDeleteKnowledgeDocument = vi.mocked(deleteKnowledgeDocument);

const knowledgeBase: KnowledgeBaseSummary = {
  knowledgeBaseId: "kb_01",
  name: "窗口服务知识库",
  description: "服务办理资料",
  status: "active",
  ragProfileId: "profile_01",
  ragProfileVersion: 1,
  syncStatus: "succeeded",
  createdAt: "2026-08-20T10:00:00Z",
  updatedAt: "2026-08-20T10:10:00Z",
};

function createDocument(
  overrides: Partial<KnowledgeDocument> = {},
): KnowledgeDocument {
  return {
    documentId: "doc_01",
    knowledgeBaseId: "kb_01",
    fileId: 11,
    originalName: "guide.md",
    mimeType: "text/markdown",
    fileSize: 1024,
    status: "active",
    indexStatus: "succeeded",
    ragChunkCount: 12,
    ragJobId: "job_01",
    ragAttempts: 1,
    createdAt: "2026-08-20T10:00:00Z",
    updatedAt: "2026-08-20T10:10:00Z",
    ...overrides,
  };
}

function createPage(records: KnowledgeDocument[]): KnowledgeDocumentPage {
  return { records, total: records.length, page: 1, pageSize: 10 };
}

function LocationProbe() {
  const location = useLocation();
  return (
    <output data-testid="location">
      {location.pathname}
      {location.search}
    </output>
  );
}

function renderDetail() {
  return render(
    <MemoryRouter initialEntries={["/knowledge-bases/kb_01"]}>
      <Routes>
        <Route path="/knowledge-bases/trial" element={<LocationProbe />} />
        <Route
          path="/knowledge-bases/:knowledgeBaseID"
          element={
            <>
              <KnowledgeBaseDetailPage />
              <LocationProbe />
            </>
          }
        />
      </Routes>
    </MemoryRouter>,
  );
}

describe("知识库详情与知识文档生命周期", () => {
  beforeEach(() => {
    vi.useRealTimers();
    mockedGetKnowledgeBaseDetail.mockReset().mockResolvedValue(knowledgeBase);
    mockedGetKnowledgeDocumentPage
      .mockReset()
      .mockResolvedValue(createPage([createDocument()]));
    mockedGetRagCapabilities
      .mockReset()
      .mockResolvedValue(createCapabilityReport());
    mockedUploadKnowledgeDocument.mockReset().mockResolvedValue(createDocument());
    mockedRefreshKnowledgeDocument.mockReset().mockResolvedValue(createDocument());
    mockedRetryKnowledgeDocument.mockReset().mockResolvedValue(createDocument());
    mockedDeleteKnowledgeDocument.mockReset().mockResolvedValue(undefined);
  });

  it("提供携当前知识库预选的联合试问入口", async () => {
    renderDetail();

    await screen.findByText("窗口服务知识库");
    fireEvent.click(screen.getByRole("button", { name: "联合试问" }));

    expect(screen.getByTestId("location")).toHaveTextContent(
      "/knowledge-bases/trial?knowledgeBaseId=kb_01",
    );
  });

  it("展示文档的索引状态、Chunk、任务和安全同步错误", async () => {
    mockedGetKnowledgeDocumentPage.mockResolvedValueOnce(
      createPage([
        createDocument(),
        createDocument({
          documentId: "doc_failed",
          originalName: "broken.md",
          indexStatus: "failed",
          ragChunkCount: null,
          ragJobId: "job_failed",
          syncErrorStage: "worker",
          syncErrorCode: "DOCUMENT_PARSE_FAILED",
          syncErrorMessage: "文档解析失败",
        }),
      ]),
    );

    renderDetail();

    expect(await screen.findByText("guide.md")).toBeInTheDocument();
    expect(screen.getByText("可用于试问")).toBeInTheDocument();
    expect(screen.getByText("12")).toBeInTheDocument();
    expect(screen.getByText("索引能力可用，可以选择文件上传")).toBeInTheDocument();
    expect(screen.queryByText("profile_01")).not.toBeInTheDocument();
    expect(screen.getByText("阶段：worker")).toBeInTheDocument();
    expect(screen.getByText("代码：DOCUMENT_PARSE_FAILED")).toBeInTheDocument();
    expect(screen.getByText("说明：文档解析失败")).toBeInTheDocument();
  });

  it("索引能力不可用时禁用上传并呈现 #39 的安全原因", async () => {
    mockedGetRagCapabilities.mockResolvedValueOnce(
      createCapabilityReport({
        indexing: {
          status: "unavailable",
          reason: "WORKER_HEARTBEAT_EXPIRED",
        },
      }),
    );

    renderDetail();

    expect(await screen.findByText("Worker 心跳已过期")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "选择文件" })).toBeDisabled();
    expect(screen.getByText("上传已禁用")).toBeInTheDocument();
  });

  it("选择单个文件后提交知识文档上传并刷新列表", async () => {
    renderDetail();
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "选择文件" })).not.toBeDisabled();
    });
    const input = screen.getByLabelText("选择知识文档");
    const file = new File(["# hello"], "new-guide.md", { type: "text/markdown" });

    Object.defineProperty(input, "files", { value: [file], configurable: true });
    fireEvent.change(input);

    await waitFor(() => {
      expect(mockedUploadKnowledgeDocument).toHaveBeenCalledWith(
        "kb_01",
        file,
        expect.objectContaining({ idempotencyKey: expect.any(String) }),
      );
    });
    expect(mockedGetKnowledgeDocumentPage).toHaveBeenCalledTimes(2);
  });

  it("只在 pending/queued/running 时轮询，并在终态后停止", async () => {
    vi.useFakeTimers();
    const pending = createDocument({ indexStatus: "running" });
    const finished = createDocument({ indexStatus: "succeeded" });
    mockedGetKnowledgeDocumentPage
      .mockReset()
      .mockResolvedValueOnce(createPage([pending]))
      .mockResolvedValueOnce(createPage([finished]));

    renderDetail();
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(mockedGetKnowledgeDocumentPage).toHaveBeenCalledTimes(1);

    await act(async () => {
      vi.advanceTimersByTime(5000);
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(mockedGetKnowledgeDocumentPage).toHaveBeenCalledTimes(2);

    await act(async () => {
      vi.advanceTimersByTime(5000);
      await Promise.resolve();
    });
    expect(mockedGetKnowledgeDocumentPage).toHaveBeenCalledTimes(2);
  });

  it("支持失败文档重试，并在删除前要求确认", async () => {
    const failed = createDocument({
      indexStatus: "failed",
      syncErrorCode: "DOCUMENT_PARSE_FAILED",
    });
    mockedGetKnowledgeDocumentPage.mockResolvedValue(createPage([failed]));

    renderDetail();
    await screen.findByText("guide.md");

    fireEvent.click(screen.getByRole("button", { name: "重试 guide.md 索引" }));
    await waitFor(() => {
      expect(mockedRetryKnowledgeDocument).toHaveBeenCalledWith("kb_01", "doc_01");
    });

    fireEvent.click(screen.getByRole("button", { name: "删除 guide.md" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByText(/删除“guide\.md”后/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
    await waitFor(() => {
      expect(mockedDeleteKnowledgeDocument).toHaveBeenCalledWith("kb_01", "doc_01");
    });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("未知产品或索引状态安全禁用所有文档命令并停止轮询", async () => {
    const unknown = createDocument({
      status: "archived" as KnowledgeDocument["status"],
      indexStatus: "paused" as KnowledgeDocument["indexStatus"],
    });
    mockedGetKnowledgeDocumentPage.mockResolvedValue(createPage([unknown]));

    renderDetail();

    expect(await screen.findByText("未知")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "删除 guide.md" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "重试 guide.md 索引" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "刷新 guide.md 状态" })).not.toBeInTheDocument();
  });

  it("StrictMode 下请求完成后结束加载并允许上传", async () => {
    render(
      <StrictMode>
        <MemoryRouter initialEntries={["/knowledge-bases/kb_01"]}>
          <Routes>
            <Route
              path="/knowledge-bases/:knowledgeBaseID"
              element={<KnowledgeBaseDetailPage />}
            />
          </Routes>
        </MemoryRouter>
      </StrictMode>,
    );

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "选择文件" })).not.toBeDisabled();
    });
  });

});
