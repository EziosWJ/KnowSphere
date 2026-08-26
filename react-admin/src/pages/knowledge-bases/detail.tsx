import {
  ArrowLeft,
  MessageSquareText,
  RefreshCw,
  RotateCcw,
  Trash2,
  Upload,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
} from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
  getKnowledgeBaseDetail,
  getKnowledgeDocumentPage,
  deleteKnowledgeDocument,
  refreshKnowledgeDocument,
  retryKnowledgeDocument,
  uploadKnowledgeDocument,
} from "@/api/knowledge-document";
import { getRagCapabilities } from "@/api/knowledge";
import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { DataTable } from "@/components/common/data-table";
import { EmptyState } from "@/components/common/empty-state";
import { PageHeader } from "@/components/common/page-header";
import { Pagination } from "@/components/common/pagination";
import { StatusTag } from "@/components/common/status-tag";
import { TableToolbar } from "@/components/common/table-toolbar";
import { toast } from "@/components/common/toast-store";
import { Button } from "@/components/ui/button";
import { getErrorMessage, isApiError } from "@/lib/api-error";
import { formatDateTime } from "@/lib/datetime";
import type { RagCapabilityReport } from "@/types/knowledge";
import type {
  KnowledgeBaseSummary,
  KnowledgeDocument,
  KnowledgeDocumentIndexStatus,
  KnowledgeDocumentProductStatus,
} from "@/types/knowledge-document";
import {
  KNOWLEDGE_DOCUMENT_INDEX_STATUSES,
  KNOWLEDGE_DOCUMENT_PRODUCT_STATUSES,
} from "@/types/knowledge-document";
import type { DataTableColumn } from "@/types/table";
import { mapCapabilityStatus } from "./capability-status";

const DEFAULT_PAGE_SIZE = 10;
const DOCUMENT_POLL_INTERVAL = 5000;
const DOCUMENT_LIST_ERROR = "知识文档列表暂时无法加载，请稍后重试。";
const KNOWLEDGE_BASE_ERROR = "知识库详情暂时无法加载，请稍后重试。";
const CAPABILITY_ERROR = "索引能力状态暂时无法加载，请刷新后重试。";
const UPLOAD_ERROR = "知识文档上传失败，请稍后重试。";

const nonTerminalStatuses = new Set<KnowledgeDocumentIndexStatus>([
  "pending",
  "queued",
  "running",
]);

const lifecycleStatusMeta: Record<
  string,
  { label: string; tone: "success" | "warning" | "neutral" }
> = {
  active: { label: "有效", tone: "success" },
  deleting: { label: "删除中", tone: "warning" },
  deleted: { label: "已删除", tone: "neutral" },
};

const indexStatusMeta: Record<
  string,
  { label: string; tone: "success" | "warning" | "error" | "neutral" }
> = {
  pending: { label: "待提交", tone: "warning" },
  queued: { label: "排队中", tone: "warning" },
  running: { label: "索引中", tone: "warning" },
  succeeded: { label: "可用于试问", tone: "success" },
  failed: { label: "索引失败", tone: "error" },
};

function getLifecycleStatus(value: string) {
  return lifecycleStatusMeta[value] ?? {
    label: "未知",
    tone: "neutral" as const,
  };
}

function getIndexStatus(value: string) {
  return indexStatusMeta[value] ?? {
    label: "未报告",
    tone: "neutral" as const,
  };
}

function isKnownProductStatus(value: string): value is KnowledgeDocumentProductStatus {
  return (KNOWLEDGE_DOCUMENT_PRODUCT_STATUSES as readonly string[]).includes(value);
}

function isKnownIndexStatus(value: string): value is KnowledgeDocumentIndexStatus {
  return (KNOWLEDGE_DOCUMENT_INDEX_STATUSES as readonly string[]).includes(value);
}

function isNonTerminal(document: KnowledgeDocument) {
  return (
    isKnownProductStatus(document.status) &&
    (document.status === "active" || document.status === "deleting") &&
    isKnownIndexStatus(document.indexStatus) &&
    nonTerminalStatuses.has(document.indexStatus)
  );
}

function documentCommands(document: KnowledgeDocument) {
  if (!isKnownProductStatus(document.status) || !isKnownIndexStatus(document.indexStatus)) {
    return { canRefresh: false, canRetry: false, canDelete: false };
  }
  if (document.status !== "active") {
    return { canRefresh: false, canRetry: false, canDelete: false };
  }
  return {
    canRefresh:
      document.indexStatus === "pending" ||
      document.indexStatus === "queued" ||
      document.indexStatus === "running" ||
      document.indexStatus === "failed",
    canRetry: document.indexStatus === "pending" || document.indexStatus === "failed",
    canDelete: true,
  };
}

function formatFileSize(value: number) {
  if (!Number.isFinite(value) || value < 0) return "-";
  if (value < 1024) return `${value} B`;

  const units = ["KB", "MB", "GB"];
  let size = value;
  let unit = -1;
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024;
    unit += 1;
  }
  return `${size.toFixed(size >= 10 ? 0 : 1)} ${units[unit]}`;
}

function safeErrorParts(document: KnowledgeDocument) {
  return [
    document.syncErrorStage?.trim()
      ? `阶段：${document.syncErrorStage.trim()}`
      : "",
    document.syncErrorCode?.trim()
      ? `代码：${document.syncErrorCode.trim()}`
      : "",
    document.syncErrorMessage?.trim()
      ? `说明：${document.syncErrorMessage.trim()}`
      : "",
  ].filter(Boolean);
}

function createUploadIdempotencyKey(file: File) {
  if (globalThis.crypto?.randomUUID) {
    return `knowledge-upload-${globalThis.crypto.randomUUID()}`;
  }
  return `knowledge-upload-${file.name}-${file.size}-${file.lastModified}-${Date.now()}`;
}

function capabilityFallbackMessage(
  loading: boolean,
  error: string,
  status: string,
  knowledgeBaseStatus?: string,
) {
  if (loading) return "正在读取索引能力状态";
  if (error) return error;
  if (status === "unknown") return "索引能力状态未知，暂不可上传";
  if (status === "unavailable") return "上传已禁用：当前索引能力不可用";
  if (knowledgeBaseStatus !== "active") return "当前知识库不可上传文档";
  if (status === "degraded") return "索引能力处于降级状态，仍可上传文档";
  return "索引能力可用，可以选择文件上传";
}

export function KnowledgeBaseDetailPage() {
  const { knowledgeBaseID } = useParams<{ knowledgeBaseID: string }>();
  const navigate = useNavigate();
  const mountedRef = useRef(true);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [knowledgeBase, setKnowledgeBase] =
    useState<KnowledgeBaseSummary | null>(null);
  const [knowledgeBaseLoading, setKnowledgeBaseLoading] = useState(true);
  const [knowledgeBaseError, setKnowledgeBaseError] = useState("");
  const [documents, setDocuments] = useState<KnowledgeDocument[]>([]);
  const [documentsLoading, setDocumentsLoading] = useState(true);
  const [documentsError, setDocumentsError] = useState("");
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [capabilityReport, setCapabilityReport] =
    useState<RagCapabilityReport | null>(null);
  const [capabilityLoading, setCapabilityLoading] = useState(true);
  const [capabilityError, setCapabilityError] = useState("");
  const [uploading, setUploading] = useState(false);
  const [busyDocumentID, setBusyDocumentID] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<KnowledgeDocument | null>(
    null,
  );
  const [deleting, setDeleting] = useState(false);

  useEffect(() => {
    mountedRef.current = true;

    return () => {
      mountedRef.current = false;
    };
  }, []);

  const loadKnowledgeBase = useCallback(async () => {
    if (!knowledgeBaseID) {
      setKnowledgeBaseError(KNOWLEDGE_BASE_ERROR);
      setKnowledgeBaseLoading(false);
      return;
    }

    setKnowledgeBaseLoading(true);
    setKnowledgeBaseError("");
    try {
      const value = await getKnowledgeBaseDetail(knowledgeBaseID);
      if (!mountedRef.current) return;
      setKnowledgeBase(value);
    } catch (error) {
      if (!mountedRef.current) return;
      setKnowledgeBaseError(
        isApiError(error)
          ? getErrorMessage(error, KNOWLEDGE_BASE_ERROR)
          : KNOWLEDGE_BASE_ERROR,
      );
    } finally {
      if (mountedRef.current) setKnowledgeBaseLoading(false);
    }
  }, [knowledgeBaseID]);

  const loadDocuments = useCallback(
    async (silent = false) => {
      if (!knowledgeBaseID) {
        setDocumentsError(DOCUMENT_LIST_ERROR);
        setDocumentsLoading(false);
        return;
      }

      if (!silent) {
        setDocumentsLoading(true);
        setDocumentsError("");
      }
      try {
        const value = await getKnowledgeDocumentPage(knowledgeBaseID, {
          page,
          pageSize: DEFAULT_PAGE_SIZE,
        });
        if (!mountedRef.current) return;
        setDocuments(value.records);
        setTotal(value.total);
      } catch (error) {
        if (!mountedRef.current || silent) return;
        setDocumentsError(
          isApiError(error)
            ? getErrorMessage(error, DOCUMENT_LIST_ERROR)
            : DOCUMENT_LIST_ERROR,
        );
      } finally {
        if (mountedRef.current && !silent) setDocumentsLoading(false);
      }
    },
    [knowledgeBaseID, page],
  );

  const loadCapabilities = useCallback(async () => {
    setCapabilityLoading(true);
    setCapabilityError("");
    try {
      const value = await getRagCapabilities();
      if (!mountedRef.current) return;
      setCapabilityReport(value);
    } catch (error) {
      if (!mountedRef.current) return;
      setCapabilityError(
        isApiError(error)
          ? getErrorMessage(error, CAPABILITY_ERROR)
          : CAPABILITY_ERROR,
      );
    } finally {
      if (mountedRef.current) setCapabilityLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadKnowledgeBase();
  }, [loadKnowledgeBase]);

  useEffect(() => {
    void loadDocuments();
  }, [loadDocuments]);

  useEffect(() => {
    void loadCapabilities();
  }, [loadCapabilities]);

  useEffect(() => {
    if (!documents.some(isNonTerminal)) return;

    const timer = window.setInterval(() => {
      void loadDocuments(true);
    }, DOCUMENT_POLL_INTERVAL);

    return () => window.clearInterval(timer);
  }, [documents, loadDocuments]);

  const indexingCapability = mapCapabilityStatus(
    "indexing",
    capabilityReport?.capabilities.indexing,
  );
  const uploadDisabled =
    uploading ||
    capabilityLoading ||
    capabilityError !== "" ||
    indexingCapability.status === "unknown" ||
    indexingCapability.status === "unavailable" ||
    knowledgeBase?.status !== "active";
  const uploadDisabledMessage = capabilityFallbackMessage(
    capabilityLoading,
    capabilityError,
    indexingCapability.status,
    knowledgeBase?.status,
  );

  const handleRefresh = useCallback(() => {
    void Promise.all([
      loadKnowledgeBase(),
      loadDocuments(),
      loadCapabilities(),
    ]);
  }, [loadCapabilities, loadDocuments, loadKnowledgeBase]);

  const handleUpload = useCallback(
    async (event: ChangeEvent<HTMLInputElement>) => {
      const file = event.target.files?.[0];
      event.target.value = "";
      if (!file || !knowledgeBaseID || uploadDisabled) return;

      setUploading(true);
      try {
        await uploadKnowledgeDocument(knowledgeBaseID, file, {
          idempotencyKey: createUploadIdempotencyKey(file),
        });
        toast.success({
          title: "文档已提交",
          description: "索引任务已创建，完成后文档即可用于试问。",
        });
        await loadDocuments();
      } catch (error) {
        toast.error({
          title: "文档上传失败",
          description: isApiError(error)
            ? getErrorMessage(error, UPLOAD_ERROR)
            : UPLOAD_ERROR,
        });
      } finally {
        if (mountedRef.current) setUploading(false);
      }
    },
    [knowledgeBaseID, loadDocuments, uploadDisabled],
  );

  const handleRefreshDocument = useCallback(
    async (document: KnowledgeDocument) => {
      if (!knowledgeBaseID) return;
      setBusyDocumentID(document.documentId);
      try {
        await refreshKnowledgeDocument(knowledgeBaseID, document.documentId);
        await loadDocuments(true);
      } catch (error) {
        toast.error({
          title: "索引状态刷新失败",
          description: isApiError(error)
            ? getErrorMessage(error, "索引状态暂时无法刷新，请稍后重试。")
            : "索引状态暂时无法刷新，请稍后重试。",
        });
      } finally {
        if (mountedRef.current) setBusyDocumentID(null);
      }
    },
    [knowledgeBaseID, loadDocuments],
  );

  const handleRetryDocument = useCallback(
    async (document: KnowledgeDocument) => {
      if (!knowledgeBaseID) return;
      setBusyDocumentID(document.documentId);
      try {
        await retryKnowledgeDocument(knowledgeBaseID, document.documentId);
        toast.success({
          title: "已重新提交索引",
          description: "请等待索引完成后再进行试问。",
        });
        await loadDocuments(true);
      } catch (error) {
        toast.error({
          title: "索引重试失败",
          description: isApiError(error)
            ? getErrorMessage(error, "索引暂时无法重试，请稍后重试。")
            : "索引暂时无法重试，请稍后重试。",
        });
      } finally {
        if (mountedRef.current) setBusyDocumentID(null);
      }
    },
    [knowledgeBaseID, loadDocuments],
  );

  const handleDeleteDocument = useCallback(async () => {
    if (!knowledgeBaseID || !deleteTarget) return;
    setDeleting(true);
    try {
      await deleteKnowledgeDocument(knowledgeBaseID, deleteTarget.documentId);
      toast.success({ title: "文档已删除" });
      setDeleteTarget(null);
      if (documents.length === 1 && page > 1) {
        setPage((currentPage) => currentPage - 1);
      } else {
        await loadDocuments();
      }
    } catch (error) {
      toast.error({
        title: "文档删除失败",
        description: isApiError(error)
          ? getErrorMessage(error, "文档暂时无法删除，请稍后重试。")
          : "文档暂时无法删除，请稍后重试。",
      });
    } finally {
      if (mountedRef.current) setDeleting(false);
    }
  }, [deleteTarget, documents.length, knowledgeBaseID, loadDocuments, page]);

  const columns = useMemo<DataTableColumn<KnowledgeDocument>[]>(
    () => [
      {
        title: "知识文档",
        key: "document",
        width: 240,
        render: (_, record) => (
          <div className="min-w-0">
            <div
              className="truncate font-medium text-text-primary"
              title={record.originalName}
            >
              {record.originalName}
            </div>
            <div
              className="mt-1 truncate text-xs text-text-tertiary"
              title={record.documentId}
            >
              {record.documentId}
            </div>
          </div>
        ),
      },
      {
        title: "文件",
        key: "file",
        width: 150,
        render: (_, record) => (
          <div className="text-sm text-text-secondary">
            <div>{formatFileSize(record.fileSize)}</div>
            <div className="mt-1 truncate text-xs text-text-tertiary" title={record.mimeType}>
              {record.mimeType || "未知格式"}
            </div>
          </div>
        ),
      },
      {
        title: "产品状态",
        dataIndex: "status",
        width: 110,
        render: (value) => {
          const status = getLifecycleStatus(String(value ?? ""));
          return <StatusTag tone={status.tone}>{status.label}</StatusTag>;
        },
      },
      {
        title: "索引状态",
        dataIndex: "indexStatus",
        width: 140,
        render: (value) => {
          const status = getIndexStatus(String(value ?? ""));
          return <StatusTag tone={status.tone}>{status.label}</StatusTag>;
        },
      },
      {
        title: "Chunk 数",
        dataIndex: "ragChunkCount",
        width: 100,
        align: "center",
        render: (value) => (
          <span className="tabular-nums text-text-secondary">{value ?? "-"}</span>
        ),
      },
      {
        title: "索引任务",
        key: "job",
        width: 180,
        render: (_, record) => (
          <div className="min-w-0 text-sm text-text-secondary">
            <div className="truncate" title={record.ragJobId ?? undefined}>
              {record.ragJobId || "-"}
            </div>
            {record.ragAttempts ? (
              <div className="mt-1 text-xs text-text-tertiary">
                尝试 {record.ragAttempts} 次
              </div>
            ) : null}
          </div>
        ),
      },
      {
        title: "同步信息",
        key: "syncError",
        width: 230,
        render: (_, record) => {
          const parts = safeErrorParts(record);
          if (parts.length === 0) {
            return <span className="text-text-tertiary">-</span>;
          }
          return (
            <div className="space-y-0.5 text-xs leading-5 text-error">
              {parts.map((part) => (
                <div key={part}>{part}</div>
              ))}
            </div>
          );
        },
      },
      {
        title: "更新时间",
        dataIndex: "updatedAt",
        width: 170,
        render: (value) => (
          <span className="tabular-nums text-text-secondary">
            {formatDateTime(typeof value === "string" ? value : undefined)}
          </span>
        ),
      },
      {
        title: "操作",
        key: "actions",
        width: 250,
        render: (_, record) => {
          const busy = busyDocumentID === record.documentId;
          const { canRefresh, canRetry, canDelete } = documentCommands(record);
          return (
            <div className="flex flex-wrap gap-2">
              {canRefresh && (
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={busy || deleting}
                  onClick={() => void handleRefreshDocument(record)}
                  aria-label={`刷新 ${record.originalName} 状态`}
                >
                  <RefreshCw className="h-3.5 w-3.5" aria-hidden />
                  刷新
                </Button>
              )}
              {canRetry && (
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={busy || deleting}
                  onClick={() => void handleRetryDocument(record)}
                  aria-label={`重试 ${record.originalName} 索引`}
                >
                  <RotateCcw className="h-3.5 w-3.5" aria-hidden />
                  重试
                </Button>
              )}
              <Button
                size="sm"
                variant="danger"
                disabled={busy || deleting || !canDelete}
                onClick={() => setDeleteTarget(record)}
                aria-label={`删除 ${record.originalName}`}
              >
                <Trash2 className="h-3.5 w-3.5" aria-hidden />
                删除
              </Button>
            </div>
          );
        },
      },
    ],
    [busyDocumentID, deleting, handleRefreshDocument, handleRetryDocument],
  );

  const pageLoading = knowledgeBaseLoading || documentsLoading || capabilityLoading;
  const pageError = !knowledgeBase && knowledgeBaseError;

  return (
    <>
      <PageHeader
        title={knowledgeBase?.name || "知识库详情"}
        description={
          knowledgeBase?.description ||
          "管理知识文档索引状态，确认文档何时可用于知识库试问。"
        }
        actions={
          <>
            <Button variant="secondary" onClick={() => navigate("/knowledge-bases")}>
              <ArrowLeft className="h-4 w-4" aria-hidden />
              返回知识库
            </Button>
            {knowledgeBaseID && (
              <Button
                variant="primary"
                onClick={() =>
                  navigate(
                    `/knowledge-bases/trial?knowledgeBaseId=${encodeURIComponent(knowledgeBaseID)}`,
                  )
                }
              >
                <MessageSquareText className="h-4 w-4" aria-hidden />
                联合试问
              </Button>
            )}
            <Button
              variant="secondary"
              onClick={handleRefresh}
              disabled={pageLoading}
              aria-label="刷新知识库详情"
            >
              <RefreshCw className="h-4 w-4" aria-hidden />
              刷新
            </Button>
          </>
        }
      />

      {pageError && (
        <div className="mb-6" role="alert">
          <EmptyState
            title="知识库详情加载失败"
            description={knowledgeBaseError}
            actionText="重新加载"
            onAction={loadKnowledgeBase}
          />
        </div>
      )}

      {knowledgeBase && (
        <section
          className="mb-6 rounded-admin border border-border bg-surface p-5 shadow-admin"
          aria-labelledby="knowledge-base-summary-title"
        >
          <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2
                id="knowledge-base-summary-title"
                className="text-base font-semibold text-text-primary"
              >
                知识库信息
              </h2>
              <p className="mt-1 text-[13px] text-text-tertiary">
                知识库状态和文档索引状态分开管理。
              </p>
            </div>
            <StatusTag tone={getLifecycleStatus(knowledgeBase.status).tone}>
              {getLifecycleStatus(knowledgeBase.status).label}
            </StatusTag>
          </div>
          <dl className="grid grid-cols-1 gap-4 text-sm sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <dt className="text-xs text-text-tertiary">知识库 ID</dt>
              <dd className="mt-1 break-all font-mono text-text-secondary">
                {knowledgeBase.knowledgeBaseId}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-text-tertiary">同步状态</dt>
              <dd className="mt-1 text-text-secondary">{knowledgeBase.syncStatus || "-"}</dd>
            </div>
            <div>
              <dt className="text-xs text-text-tertiary">更新时间</dt>
              <dd className="mt-1 tabular-nums text-text-secondary">
                {formatDateTime(knowledgeBase.updatedAt)}
              </dd>
            </div>
          </dl>
          {(knowledgeBase.syncErrorStage ||
            knowledgeBase.syncErrorCode ||
            knowledgeBase.syncErrorMessage) && (
            <div className="mt-4 rounded-lg border border-amber-100 bg-amber-50 px-3 py-2 text-sm text-warning">
              {[knowledgeBase.syncErrorStage, knowledgeBase.syncErrorCode, knowledgeBase.syncErrorMessage]
                .filter((value): value is string => Boolean(value?.trim()))
                .join(" / ")}
            </div>
          )}
        </section>
      )}

      <div className="space-y-6">
        <section
          className="rounded-admin border border-border bg-surface shadow-admin"
          aria-labelledby="indexing-capability-title"
        >
          <header className="flex flex-col gap-2 border-b border-border px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <h2
                id="indexing-capability-title"
                className="text-base font-semibold text-text-primary"
              >
                索引能力
              </h2>
              <p className="mt-1 text-[13px] text-text-tertiary">
                只有索引能力可用时，新的知识文档才会提交索引。
              </p>
            </div>
            <StatusTag tone={capabilityLoading ? "neutral" : indexingCapability.tone}>
              {capabilityLoading ? "加载中" : indexingCapability.statusLabel}
            </StatusTag>
          </header>
          <div className="flex flex-col gap-2 px-5 py-4 text-sm sm:flex-row sm:items-center sm:justify-between">
            <div className="min-w-0">
              <p className="text-text-secondary" role="status">
                {capabilityLoading
                  ? "正在读取索引能力状态"
                  : capabilityError || indexingCapability.reasonLabel}
              </p>
              {!capabilityLoading && indexingCapability.missingLabels.length > 0 && (
                <p className="mt-1 text-xs text-text-tertiary">
                  缺少配置：{indexingCapability.missingLabels.join("、")}
                </p>
              )}
            </div>
            {indexingCapability.status === "unavailable" && (
              <span className="text-sm font-medium text-error">上传已禁用</span>
            )}
          </div>
        </section>

        <section
          className="rounded-admin border border-border bg-surface shadow-admin"
          aria-label="上传知识文档"
        >
          <TableToolbar
            title="上传知识文档"
            description="单次选择一个 PDF、DOCX、TXT 或 Markdown 文件。完成索引后，文档才可用于试问。"
          />
          <div className="flex flex-col gap-3 px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <input
                ref={fileInputRef}
                id="knowledge-document-file"
                className="sr-only"
                type="file"
                accept=".pdf,.docx,.txt,.md,.markdown,application/pdf,text/plain,text/markdown,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                disabled={uploadDisabled}
                onChange={handleUpload}
                aria-describedby="knowledge-document-upload-help"
                aria-label="选择知识文档"
              />
              <p id="knowledge-document-upload-help" className="text-sm text-text-secondary">
                {uploadDisabledMessage}
              </p>
            </div>
            <Button
              variant="primary"
              disabled={uploadDisabled}
              className={uploading ? "cursor-wait" : undefined}
              onClick={() => fileInputRef.current?.click()}
            >
              <Upload className="h-4 w-4" aria-hidden />
              {uploading ? "上传中..." : "选择文件"}
            </Button>
          </div>
        </section>

        <section
          className="overflow-hidden rounded-admin border border-border bg-surface shadow-admin"
          aria-label="知识文档列表"
        >
          <TableToolbar
            title="知识文档"
            description={`共 ${total} 条文档，索引完成后才可用于试问。`}
            actions={
              <StatusTag
                tone={documentsLoading ? "warning" : documentsError ? "error" : "info"}
              >
                {documentsLoading ? "加载中" : documentsError ? "加载失败" : "已同步"}
              </StatusTag>
            }
          />
          <DataTable<KnowledgeDocument>
            columns={columns}
            dataSource={documents}
            rowKey="documentId"
            loading={documentsLoading}
            error={
              documentsError ? (
                <EmptyState
                  title="知识文档加载失败"
                  description={DOCUMENT_LIST_ERROR}
                  actionText="重新加载"
                  onAction={() => void loadDocuments()}
                />
              ) : undefined
            }
            minWidth={1520}
            empty={
              <EmptyState
                title="暂无知识文档"
                description="上传文档后，索引状态和可用性会显示在这里。"
              />
            }
          />
          <Pagination
            page={page}
            pageSize={DEFAULT_PAGE_SIZE}
            total={total}
            disabled={documentsLoading}
            onPageChange={setPage}
          />
        </section>
      </div>

      <ConfirmDialog
        open={deleteTarget !== null}
        title="确认删除知识文档？"
        description={
          deleteTarget
            ? `删除“${deleteTarget.originalName}”后，将清理其索引并移除产品记录。`
            : undefined
        }
        confirmText="确认删除"
        cancelText="取消"
        danger
        loading={deleting}
        onConfirm={() => void handleDeleteDocument()}
        onCancel={() => {
          if (!deleting) setDeleteTarget(null);
        }}
      />
    </>
  );
}
