import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import {
  askKnowledgeBaseTrial,
  getKnowledgeBasePage,
  getKnowledgeBaseTrialErrorDetail,
  getRagCapabilities,
} from "@/api/knowledge";
import { KnowledgeBaseTrialPage } from "@/pages/knowledge-bases/trial";
import type {
  KnowledgeBaseRecord,
  KnowledgeBaseTrialResult,
} from "@/types";

vi.mock("@/api/knowledge", () => ({
  askKnowledgeBaseTrial: vi.fn(),
  getKnowledgeBasePage: vi.fn(),
  getKnowledgeBaseTrialErrorDetail: vi.fn(),
  getRagCapabilities: vi.fn(),
}));

const mockedAskKnowledgeBaseTrial = vi.mocked(askKnowledgeBaseTrial);
const mockedGetKnowledgeBasePage = vi.mocked(getKnowledgeBasePage);
const mockedGetKnowledgeBaseTrialErrorDetail = vi.mocked(
  getKnowledgeBaseTrialErrorDetail,
);
const mockedGetRagCapabilities = vi.mocked(getRagCapabilities);

const readyKnowledgeBase: KnowledgeBaseRecord = {
  knowledgeBaseId: "kb_ready",
  name: "窗口服务知识库",
  description: "服务办理资料",
  status: "active",
  ragProfileId: "profile_hidden",
  ragProfileVersion: 1,
  syncStatus: "succeeded",
  ragActiveIndexVersion: 3,
  createdAt: "2026-08-20T10:00:00Z",
  updatedAt: "2026-08-20T10:10:00Z",
};

const notReadyKnowledgeBase: KnowledgeBaseRecord = {
  ...readyKnowledgeBase,
  knowledgeBaseId: "kb_pending",
  name: "正在索引知识库",
  syncStatus: "pending",
  ragActiveIndexVersion: undefined,
};

const trialResult: KnowledgeBaseTrialResult = {
  requestId: "req_trial",
  status: "answered",
  answer: "请准备身份证明和申请材料。",
  citations: [
    {
      citationId: "citation_1",
      documentId: "doc_1",
      chunkId: "chunk_1",
      page: 2,
      title: "办理材料说明",
    },
  ],
  degraded: true,
  timingMs: { retrieval: 12.5, total: 123.4 },
  finishReason: "stop",
};

function renderTrial(initialEntry = "/knowledge-bases/trial") {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <KnowledgeBaseTrialPage />
    </MemoryRouter>,
  );
}

describe("联合知识库试问", () => {
  beforeEach(() => {
    mockedAskKnowledgeBaseTrial.mockReset().mockResolvedValue(trialResult);
    mockedGetKnowledgeBasePage.mockReset().mockResolvedValue({
      records: [readyKnowledgeBase, notReadyKnowledgeBase],
      total: 2,
      page: 1,
      pageSize: 100,
    });
    mockedGetKnowledgeBaseTrialErrorDetail.mockReset().mockReturnValue(null);
    mockedGetRagCapabilities.mockReset().mockResolvedValue({
      capabilities: {
        question_answering: { status: "available", reason: "READY" },
        reranker: { status: "available", reason: "READY" },
      },
    });
  });

  it("只展示可试问知识库，并支持最多选择十个", async () => {
    renderTrial("/knowledge-bases/trial?knowledgeBaseId=kb_ready");

    expect(
      await screen.findByText("窗口服务知识库"),
    ).toBeInTheDocument();
    expect(screen.queryByText("正在索引知识库")).not.toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", { name: "选择知识库 窗口服务知识库" }),
    ).toBeChecked();
    expect(mockedGetKnowledgeBasePage).toHaveBeenCalledWith({
      page: 1,
      pageSize: 100,
    });
  });

  it("问答能力不可用时禁用提交并展示安全原因", async () => {
    mockedGetRagCapabilities.mockResolvedValueOnce({
      capabilities: {
        question_answering: {
          status: "unavailable",
          reason: "CHAT_NOT_CONFIGURED",
          missing: ["base_url", "api_key"],
        },
        reranker: { status: "available", reason: "READY" },
      },
    });

    renderTrial();

    expect(await screen.findByText("问答模型配置不完整")).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("checkbox", { name: "选择知识库 窗口服务知识库" }),
    );
    fireEvent.change(screen.getByRole("textbox", { name: /^问题/ }), {
      target: { value: "需要哪些材料？" },
    });

    expect(screen.getByRole("button", { name: "开始试问" })).toBeDisabled();
    expect(mockedAskKnowledgeBaseTrial).not.toHaveBeenCalled();
  });

  it("能力请求失败时保持试问禁用", async () => {
    mockedGetRagCapabilities.mockRejectedValueOnce(new Error("internal URL"));

    renderTrial();

    expect(
      (await screen.findAllByText("能力状态暂时无法加载，请稍后重试。")).length,
    ).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "开始试问" })).toBeDisabled();
    expect(screen.queryByText("internal URL")).not.toBeInTheDocument();
  });

  it("Reranker 降级仍允许试问，并展示答案和引用元数据", async () => {
    mockedGetRagCapabilities.mockResolvedValueOnce({
      capabilities: {
        question_answering: { status: "available", reason: "READY" },
        reranker: {
          status: "unavailable",
          reason: "RERANKER_NOT_CONFIGURED",
        },
      },
    });

    renderTrial();

    expect(await screen.findByText("Reranker 未配置（可选能力）")).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("checkbox", { name: "选择知识库 窗口服务知识库" }),
    );
    fireEvent.change(screen.getByRole("textbox", { name: /^问题/ }), {
      target: { value: "需要哪些材料？" },
    });
    expect(screen.getByRole("button", { name: "开始试问" })).toBeEnabled();

    fireEvent.click(screen.getByRole("button", { name: "开始试问" }));

    await waitFor(() => {
      expect(mockedAskKnowledgeBaseTrial).toHaveBeenCalledWith({
        query: "需要哪些材料？",
        knowledgeBaseIds: ["kb_ready"],
      });
    });
    expect(await screen.findByText("请准备身份证明和申请材料。" )).toBeInTheDocument();
    expect(screen.getByText("办理材料说明")).toBeInTheDocument();
    expect(screen.getByText("请求编号")).toBeInTheDocument();
    expect(screen.getByText("req_trial")).toBeInTheDocument();
    expect(screen.getByText("总耗时 123.4 ms")).toBeInTheDocument();
    expect(screen.getByText("正常完成")).toBeInTheDocument();
    expect(screen.getByText("是，使用降级路径")).toBeInTheDocument();
    expect(screen.queryByText(/score|candidate|debug/i)).not.toBeInTheDocument();
  });

  it("安全渲染 Markdown，并按知识文档合并和定位引用", async () => {
    mockedAskKnowledgeBaseTrial.mockResolvedValueOnce({
      ...trialResult,
      answer: `**部署结论**

- 双卡测试[c1]
- 稳定性优先[c2]
- 无法验证[c404]

示例：\`[c1]\`

| 项目 | 状态 |
| --- | --- |
| CUDA Graph | 关闭 |

![外部图片](https://example.com/image.png)

<img src="x" alt="不安全图片" />`,
      citations: [
        {
          citationId: "c1",
          documentId: "doc_overview",
          chunkId: "chunk_5",
          page: 5,
          title: "算力卡部署总览",
        },
        {
          citationId: "c2",
          documentId: "doc_overview",
          chunkId: "chunk_2",
          page: 2,
          title: "算力卡部署总览",
        },
      ],
    });

    renderTrial();
    await screen.findByText("窗口服务知识库");
    fireEvent.click(
      screen.getByRole("checkbox", { name: "选择知识库 窗口服务知识库" }),
    );
    fireEvent.change(screen.getByRole("textbox", { name: /^问题/ }), {
      target: { value: "当前部署建议是什么？" },
    });
    fireEvent.click(screen.getByRole("button", { name: "开始试问" }));

    expect(await screen.findByText("部署结论")).toHaveClass("font-semibold");
    expect(screen.getByRole("columnheader", { name: "项目" })).toBeInTheDocument();
    expect(screen.queryByRole("img", { name: "不安全图片" })).not.toBeInTheDocument();
    expect(screen.queryByRole("img", { name: "外部图片" })).not.toBeInTheDocument();
    expect(screen.getByText("[c1]", { selector: "code" })).toBeInTheDocument();
    expect(screen.queryByText("[c404]")).not.toBeInTheDocument();

    const citationLinks = screen.getAllByRole("link", { name: "[1]" });
    expect(citationLinks).toHaveLength(2);
    citationLinks.forEach((link) => {
      expect(link).toHaveAttribute("href", "#trial-citation-1");
    });
    expect(screen.getAllByText("算力卡部署总览")).toHaveLength(1);
    expect(screen.getByText("第 2、5 页 · 文档引用")).toBeInTheDocument();
    expect(document.getElementById("trial-citation-1")).toBeInTheDocument();
  });

  it("错误详情只显示可操作的安全提示和请求编号", async () => {
    mockedAskKnowledgeBaseTrial.mockRejectedValueOnce(new Error("secret URL"));
    mockedGetKnowledgeBaseTrialErrorDetail.mockReturnValueOnce({
      code: "KNOWLEDGE_BASE_NOT_READY",
      stage: "preflight",
      requestId: "req_rejected",
      problemIds: ["kb_ready"],
    });

    renderTrial();
    await screen.findByText("窗口服务知识库");
    fireEvent.click(
      screen.getByRole("checkbox", { name: "选择知识库 窗口服务知识库" }),
    );
    fireEvent.change(screen.getByRole("textbox", { name: /^问题/ }), {
      target: { value: "需要哪些材料？" },
    });
    fireEvent.click(screen.getByRole("button", { name: "开始试问" }));

    expect(await screen.findByText("所选知识库暂不可试问")).toBeInTheDocument();
    expect(screen.getByText("请重新选择已完成索引的知识库后重试。" )).toBeInTheDocument();
    expect(screen.getByText("请检查：窗口服务知识库。" )).toBeInTheDocument();
    expect(screen.getByText("请求编号：req_rejected")).toBeInTheDocument();
    expect(screen.queryByText("secret URL")).not.toBeInTheDocument();
    expect(screen.queryByText("KNOWLEDGE_BASE_NOT_READY")).not.toBeInTheDocument();
  });
});
