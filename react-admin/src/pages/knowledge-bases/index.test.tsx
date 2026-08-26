import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { KnowledgeBasesPage } from "@/pages/knowledge-bases";
import {
  createKnowledgeBase,
  deleteKnowledgeBase,
  getKnowledgeBasePage,
  getRagCapabilities,
  updateKnowledgeBase,
} from "@/api/knowledge";
import { ToastProvider } from "@/components/common/toast";
import { dismissToast, getToastSnapshot } from "@/components/common/toast-store";
import { ApiError } from "@/lib/api-error";
import type { RagCapabilityStatus } from "@/types";
import { mapCapabilityStatus } from "./capability-status";

vi.mock("@/api/knowledge", () => ({
  createKnowledgeBase: vi.fn(),
  deleteKnowledgeBase: vi.fn(),
  getKnowledgeBasePage: vi.fn(),
  getRagCapabilities: vi.fn(),
  updateKnowledgeBase: vi.fn(),
}));

const mockedCreateKnowledgeBase = vi.mocked(createKnowledgeBase);
const mockedDeleteKnowledgeBase = vi.mocked(deleteKnowledgeBase);
const mockedGetKnowledgeBasePage = vi.mocked(getKnowledgeBasePage);
const mockedGetRagCapabilities = vi.mocked(getRagCapabilities);
const mockedUpdateKnowledgeBase = vi.mocked(updateKnowledgeBase);

function LocationProbe() {
  const location = useLocation();
  return <output data-testid="location">{location.pathname}</output>;
}

describe("知识库列表", () => {
  beforeEach(() => {
    getToastSnapshot().forEach((item) => dismissToast(item.id));
    mockedCreateKnowledgeBase.mockReset();
    mockedDeleteKnowledgeBase.mockReset();
    mockedGetKnowledgeBasePage.mockClear();
    mockedGetRagCapabilities.mockClear();
    mockedUpdateKnowledgeBase.mockReset();
    mockedGetKnowledgeBasePage.mockResolvedValue({
      records: [
        {
          knowledgeBaseId: "kb_01",
          name: "窗口服务知识库",
          description: "服务办理资料",
          status: "active",
          ragProfileId: "profile_01",
          ragProfileVersion: 1,
          syncStatus: "succeeded",
          ragActiveIndexVersion: 3,
          createdAt: "2026-08-20T10:00:00Z",
          updatedAt: "2026-08-20T10:10:00Z",
        },
      ],
      total: 1,
      page: 1,
      pageSize: 10,
    });
    mockedGetRagCapabilities.mockResolvedValue({
      capabilities: {
        knowledge_management: {
          status: "available",
          reason: "FOUNDATION_READY",
        },
        indexing: { status: "degraded", reason: "WORKER_HEARTBEAT_EXPIRED" },
        question_answering: {
          status: "unavailable",
          reason: "CHAT_NOT_CONFIGURED",
          missing: ["base_url", "api_key"],
        },
        worker: { status: "available", reason: "HEARTBEAT_FRESH" },
        reranker: {
          status: "degraded",
          reason: "RERANKER_DEGRADED",
        },
      },
    });
  });

  it("提供进入联合知识库试问的入口", async () => {
    render(
      <MemoryRouter>
        <KnowledgeBasesPage />
        <LocationProbe />
      </MemoryRouter>,
    );

    await screen.findByText("窗口服务知识库");
    fireEvent.click(screen.getByRole("button", { name: "联合试问" }));

    expect(screen.getByTestId("location")).toHaveTextContent(
      "/knowledge-bases/trial",
    );
  });

  it("可从列表直接进入知识库详情", async () => {
    render(
      <MemoryRouter>
        <KnowledgeBasesPage />
        <LocationProbe />
      </MemoryRouter>,
    );

    await screen.findByText("窗口服务知识库");
    fireEvent.click(
      screen.getByRole("button", { name: "查看知识库 窗口服务知识库 详情" }),
    );

    expect(screen.getByTestId("location")).toHaveTextContent(
      "/knowledge-bases/kb_01",
    );
  });

  it("可新建和编辑知识库且只提交名称与说明", async () => {
    render(
      <MemoryRouter>
        <KnowledgeBasesPage />
      </MemoryRouter>,
    );

    await screen.findByText("窗口服务知识库");
    fireEvent.click(screen.getByRole("button", { name: "新建知识库" }));

    expect(screen.getByRole("dialog")).toHaveTextContent("仅维护知识库的名称和说明");
    expect(screen.getByLabelText(/知识库名称/)).toBeInTheDocument();
    expect(screen.getByLabelText("说明")).toBeInTheDocument();
    expect(screen.queryByLabelText(/RAG|Profile|版本/i)).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/知识库名称/), {
      target: { value: "新建知识库" },
    });
    fireEvent.change(screen.getByLabelText("说明"), {
      target: { value: "用于窗口办理" },
    });
    mockedCreateKnowledgeBase.mockResolvedValueOnce({
      knowledgeBaseId: "kb_02",
      name: "新建知识库",
      status: "active",
      ragProfileId: "server-only",
      ragProfileVersion: 1,
      syncStatus: "pending",
      createdAt: "2026-08-20T10:00:00Z",
      updatedAt: "2026-08-20T10:00:00Z",
    });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));

    await waitFor(() => {
      expect(mockedCreateKnowledgeBase).toHaveBeenCalledWith({
        name: "新建知识库",
        description: "用于窗口办理",
      });
    });
    expect(mockedCreateKnowledgeBase.mock.calls[0][0]).not.toHaveProperty(
      "ragProfileId",
    );
    expect(mockedCreateKnowledgeBase.mock.calls[0][0]).not.toHaveProperty(
      "ragProfileVersion",
    );

    fireEvent.click(
      screen.getByRole("button", { name: "编辑知识库 窗口服务知识库" }),
    );
    expect(screen.getByLabelText(/知识库名称/)).toHaveValue("窗口服务知识库");
    fireEvent.change(screen.getByLabelText(/知识库名称/), {
      target: { value: "窗口服务知识库（更新）" },
    });
    mockedUpdateKnowledgeBase.mockResolvedValueOnce({
      knowledgeBaseId: "kb_01",
      name: "窗口服务知识库（更新）",
      status: "active",
      ragProfileId: "server-only",
      ragProfileVersion: 1,
      syncStatus: "succeeded",
      createdAt: "2026-08-20T10:00:00Z",
      updatedAt: "2026-08-20T10:00:00Z",
    });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));

    await waitFor(() => {
      expect(mockedUpdateKnowledgeBase).toHaveBeenCalledWith("kb_01", {
        name: "窗口服务知识库（更新）",
        description: "服务办理资料",
      });
    });
  });

  it("编辑时清空说明会显式提交 null", async () => {
    render(
      <MemoryRouter>
        <KnowledgeBasesPage />
      </MemoryRouter>,
    );

    await screen.findByText("窗口服务知识库");
    fireEvent.click(
      screen.getByRole("button", { name: "编辑知识库 窗口服务知识库" }),
    );
    fireEvent.change(screen.getByLabelText("说明"), { target: { value: "" } });
    mockedUpdateKnowledgeBase.mockResolvedValueOnce({
      knowledgeBaseId: "kb_01",
      name: "窗口服务知识库",
      status: "active",
      ragProfileId: "profile_01",
      ragProfileVersion: 1,
      syncStatus: "succeeded",
      createdAt: "2026-08-20T10:00:00Z",
      updatedAt: "2026-08-20T10:00:00Z",
    });

    fireEvent.click(screen.getByRole("button", { name: "保存" }));

    await waitFor(() => {
      expect(mockedUpdateKnowledgeBase).toHaveBeenCalledWith("kb_01", {
        name: "窗口服务知识库",
        description: null,
      });
    });
  });

  it("删除前要求确认，取消不会调用删除接口", async () => {
    render(
      <MemoryRouter>
        <KnowledgeBasesPage />
      </MemoryRouter>,
    );

    await screen.findByText("窗口服务知识库");
    fireEvent.click(
      screen.getByRole("button", { name: "删除知识库 窗口服务知识库" }),
    );
    expect(screen.getByRole("dialog")).toHaveTextContent("不会级联删除文档");
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    expect(mockedDeleteKnowledgeBase).not.toHaveBeenCalled();

    fireEvent.click(
      screen.getByRole("button", { name: "删除知识库 窗口服务知识库" }),
    );
    mockedDeleteKnowledgeBase.mockResolvedValueOnce(undefined);
    fireEvent.click(screen.getByRole("button", { name: "确认删除" }));

    await waitFor(() => {
      expect(mockedDeleteKnowledgeBase).toHaveBeenCalledWith("kb_01");
    });
  });

  it("删除非空知识库时提示先删除所有文档且不关闭确认框", async () => {
    mockedDeleteKnowledgeBase.mockRejectedValueOnce(
      new ApiError({ code: 409, status: 409, message: "knowledge base is not empty" }),
    );

    render(
      <ToastProvider>
        <MemoryRouter>
          <KnowledgeBasesPage />
        </MemoryRouter>
      </ToastProvider>,
    );

    await screen.findByText("窗口服务知识库");
    fireEvent.click(
      screen.getByRole("button", { name: "删除知识库 窗口服务知识库" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "确认删除" }));

    expect(
      await screen.findByText("需先删除所有文档后再删除知识库。"),
    ).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(mockedDeleteKnowledgeBase).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("知识库已删除")).not.toBeInTheDocument();
  });

  it("通过 Go adapter 展示资产和五项独立能力状态", async () => {
    render(
      <MemoryRouter>
        <KnowledgeBasesPage />
      </MemoryRouter>,
    );

    expect(await screen.findByText("窗口服务知识库")).toBeInTheDocument();
    expect(screen.getByText("知识管理")).toBeInTheDocument();
    expect(screen.getByText("索引")).toBeInTheDocument();
    expect(screen.getByText("问答")).toBeInTheDocument();
    expect(screen.getByText("Worker")).toBeInTheDocument();
    expect(screen.getByText("Reranker")).toBeInTheDocument();
    expect(screen.getByText("管理依赖正常")).toBeInTheDocument();
    expect(screen.getByText("Worker 心跳已过期")).toBeInTheDocument();
    expect(screen.getByText("问答模型配置不完整")).toBeInTheDocument();
    expect(screen.getByText("缺少配置：服务地址、访问凭据")).toBeInTheDocument();
    expect(screen.getByText("Reranker 降级，问答仍可继续")).toBeInTheDocument();
    expect(screen.getAllByText("可用")).toHaveLength(2);
    expect(screen.getAllByText("降级")).toHaveLength(2);
    expect(screen.getByText("不可用")).toHaveClass("shrink-0", "whitespace-nowrap");
    expect(mockedGetKnowledgeBasePage).toHaveBeenCalledWith({
      page: 1,
      pageSize: 10,
    });
    expect(mockedGetRagCapabilities).toHaveBeenCalledTimes(1);
  });

  it("刷新按钮重新请求列表和能力状态", async () => {
    render(
      <MemoryRouter>
        <KnowledgeBasesPage />
      </MemoryRouter>,
    );

    await screen.findByText("窗口服务知识库");
    const refreshButton = screen.getByRole("button", { name: "刷新" });
    refreshButton.click();

    await waitFor(() => {
      expect(mockedGetKnowledgeBasePage).toHaveBeenCalledTimes(2);
      expect(mockedGetRagCapabilities).toHaveBeenCalledTimes(2);
    });
  });

  it("没有知识库时展示明确空状态", async () => {
    mockedGetKnowledgeBasePage.mockResolvedValueOnce({
      records: [],
      total: 0,
      page: 1,
      pageSize: 10,
    });

    render(
      <MemoryRouter>
        <KnowledgeBasesPage />
      </MemoryRouter>,
    );

    expect(await screen.findByText("暂无知识库")).toBeInTheDocument();
    expect(screen.getByText("当前还没有可管理的知识资产。")).toBeInTheDocument();
  });

  it("列表异常不把底层错误细节直接展示给用户", async () => {
    mockedGetKnowledgeBasePage.mockRejectedValueOnce(
      new Error("database password leaked"),
    );

    render(
      <MemoryRouter>
        <KnowledgeBasesPage />
      </MemoryRouter>,
    );

    expect(await screen.findByText("知识库加载失败")).toBeInTheDocument();
    expect(
      screen.getByText("知识库列表暂时无法加载，请稍后重试。"),
    ).toBeInTheDocument();
    expect(screen.queryByText("database password leaked")).not.toBeInTheDocument();
  });

  it("将未知原因和不在白名单的配置项安全降级", () => {
    const capability = mapCapabilityStatus(
      "worker",
      {
        status: "unavailable",
        reason: "UPSTREAM_INTERNAL_URL",
        missing: ["api_key", "secret_field", "health_url"],
      } as unknown as RagCapabilityStatus,
    );

    expect(capability.reasonLabel).toBe("当前能力不可用");
    expect(capability.missingLabels).toEqual(["访问凭据", "健康检查地址"]);
    expect(capability.reasonLabel).not.toContain("UPSTREAM_INTERNAL_URL");
  });
});
