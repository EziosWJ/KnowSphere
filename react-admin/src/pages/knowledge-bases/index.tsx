import { MessageSquareText, Pencil, Plus, RefreshCw, Trash2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  createKnowledgeBase,
  deleteKnowledgeBase,
  getKnowledgeBasePage,
  getRagCapabilities,
  updateKnowledgeBase,
} from "@/api/knowledge";
import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { DataTable } from "@/components/common/data-table";
import { EmptyState } from "@/components/common/empty-state";
import { PageHeader } from "@/components/common/page-header";
import { Pagination } from "@/components/common/pagination";
import { StatusTag } from "@/components/common/status-tag";
import { TableToolbar } from "@/components/common/table-toolbar";
import { toast } from "@/components/common/toast-store";
import { Button } from "@/components/ui/button";
import { useListPage } from "@/hooks/use-list-page";
import { getErrorMessage, isApiError } from "@/lib/api-error";
import { formatDateTime } from "@/lib/datetime";
import type {
  DataTableColumn,
  KnowledgeBaseCreateInput,
  KnowledgeBaseListQuery,
  KnowledgeBaseRecord,
  KnowledgeBaseUpdateInput,
  RagCapabilityReport,
} from "@/types";
import { CapabilityStatusStrip } from "./capability-status-strip";
import {
  KnowledgeBaseFormDialog,
  type KnowledgeBaseFormValues,
} from "./knowledge-base-form-dialog";

const EMPTY_FILTERS = {};
const LIST_ERROR_MESSAGE = "知识库列表暂时无法加载，请稍后重试。";
const CAPABILITY_ERROR_MESSAGE = "能力状态暂时无法加载，请稍后重试。";
const DELETE_CONFLICT_MESSAGE = "需先删除所有文档后再删除知识库。";

const lifecycleStatusMeta: Record<
  string,
  { label: string; tone: "success" | "warning" | "neutral" }
> = {
  active: { label: "有效", tone: "success" },
  deleting: { label: "删除中", tone: "warning" },
  deleted: { label: "已删除", tone: "neutral" },
};

const syncStatusMeta: Record<
  string,
  { label: string; tone: "success" | "warning" | "error" | "neutral" }
> = {
  pending: { label: "待同步", tone: "warning" },
  queued: { label: "排队中", tone: "warning" },
  running: { label: "索引中", tone: "warning" },
  succeeded: { label: "已同步", tone: "success" },
  failed: { label: "同步失败", tone: "error" },
};

function getLifecycleStatus(value: string) {
  return lifecycleStatusMeta[value] ?? { label: "未知", tone: "neutral" as const };
}

function getSyncStatus(value: string) {
  return syncStatusMeta[value] ?? { label: "未报告", tone: "neutral" as const };
}

function isConflictError(error: unknown) {
  return isApiError(error) && (error.status === 409 || error.code === 409);
}

function toCreateInput(values: KnowledgeBaseFormValues): KnowledgeBaseCreateInput {
  return {
    name: values.name.trim(),
    description: values.description?.trim() || undefined,
  };
}

function toUpdateInput(values: KnowledgeBaseFormValues): KnowledgeBaseUpdateInput {
  const description = values.description?.trim();
  return {
    name: values.name.trim(),
    description: description === undefined ? undefined : description || null,
  };
}

export function KnowledgeBasesPage() {
  const navigate = useNavigate();
  const {
    data: knowledgeBases,
    total,
    loading,
    error: listError,
    page,
    pageSize,
    setPage,
    setPageSize,
    reload: loadKnowledgeBases,
  } = useListPage<
    typeof EMPTY_FILTERS,
    KnowledgeBaseRecord,
    KnowledgeBaseListQuery
  >({
    fetch: getKnowledgeBasePage,
    defaultFilters: EMPTY_FILTERS,
    toQuery: (_, currentPage, currentPageSize) => ({
      page: currentPage,
      pageSize: currentPageSize,
    }),
    onError: (error) =>
      toast.error({
        title: "知识库列表加载失败",
        description: isApiError(error)
          ? getErrorMessage(error, LIST_ERROR_MESSAGE)
          : LIST_ERROR_MESSAGE,
      }),
  });

  const [capabilityReport, setCapabilityReport] =
    useState<RagCapabilityReport | null>(null);
  const [capabilityLoading, setCapabilityLoading] = useState(true);
  const [capabilityError, setCapabilityError] = useState("");
  const [formState, setFormState] = useState<{
    mode: "create" | "edit";
    record: KnowledgeBaseRecord | null;
  } | null>(null);
  const [formLoading, setFormLoading] = useState(false);
  const [deleteTarget, setDeleteTarget] =
    useState<KnowledgeBaseRecord | null>(null);
  const [deleteLoading, setDeleteLoading] = useState(false);

  const loadCapabilities = useCallback(async () => {
    setCapabilityLoading(true);
    setCapabilityError("");

    try {
      const report = await getRagCapabilities();
      setCapabilityReport(report);
    } catch (error) {
      setCapabilityError(
        isApiError(error)
          ? getErrorMessage(error, CAPABILITY_ERROR_MESSAGE)
          : CAPABILITY_ERROR_MESSAGE,
      );
      toast.error({
        title: "能力状态加载失败",
        description: isApiError(error)
          ? getErrorMessage(error, CAPABILITY_ERROR_MESSAGE)
          : CAPABILITY_ERROR_MESSAGE,
      });
    } finally {
      setCapabilityLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadCapabilities();
  }, [loadCapabilities]);

  const handleRefresh = useCallback(() => {
    loadKnowledgeBases();
    void loadCapabilities();
  }, [loadCapabilities, loadKnowledgeBases]);

  const openCreateForm = useCallback(() => {
    setFormState({ mode: "create", record: null });
  }, []);

  const openEditForm = useCallback((record: KnowledgeBaseRecord) => {
    if (record.status === "deleted") return;
    setFormState({ mode: "edit", record });
  }, []);

  const openDeleteConfirm = useCallback((record: KnowledgeBaseRecord) => {
    if (record.status === "deleted") return;
    setDeleteTarget(record);
  }, []);

  const submitForm = useCallback(
    async (values: KnowledgeBaseFormValues) => {
      if (formLoading) return;

      setFormLoading(true);

      try {
        if (formState?.mode === "edit" && formState.record) {
          await updateKnowledgeBase(
            formState.record.knowledgeBaseId,
            toUpdateInput(values),
          );
          toast.success("知识库已更新");
        } else {
          await createKnowledgeBase(toCreateInput(values));
          toast.success("知识库已创建");
        }

        setFormState(null);
        await loadKnowledgeBases();
      } catch (error) {
        const fallback =
          formState?.mode === "edit"
            ? "知识库更新失败，请稍后重试。"
            : "知识库创建失败，请稍后重试。";
        toast.error({
          title: formState?.mode === "edit" ? "更新失败" : "创建失败",
          description: isApiError(error)
            ? getErrorMessage(error, fallback)
            : fallback,
        });
      } finally {
        setFormLoading(false);
      }
    },
    [formLoading, formState, loadKnowledgeBases],
  );

  const confirmDelete = useCallback(async () => {
    if (!deleteTarget || deleteLoading) return;

    setDeleteLoading(true);

    try {
      await deleteKnowledgeBase(deleteTarget.knowledgeBaseId);
      toast.success("知识库已删除");
      setDeleteTarget(null);
      await loadKnowledgeBases();
    } catch (error) {
      if (isConflictError(error)) {
        toast.warning({
          title: "无法删除知识库",
          description: DELETE_CONFLICT_MESSAGE,
        });
      } else {
        toast.error({
          title: "删除失败",
          description: isApiError(error)
            ? getErrorMessage(error, "知识库删除失败，请稍后重试。")
            : "知识库删除失败，请稍后重试。",
        });
      }
    } finally {
      setDeleteLoading(false);
    }
  }, [deleteLoading, deleteTarget, loadKnowledgeBases]);

  const columns = useMemo<DataTableColumn<KnowledgeBaseRecord>[]>(
    () => [
      {
        title: "知识库",
        key: "name",
        width: 260,
        render: (_, record) => (
          <div className="min-w-0">
            <div className="truncate font-medium text-text-primary" title={record.name}>
              {record.name}
            </div>
            <div className="mt-1 truncate text-xs text-text-tertiary" title={record.knowledgeBaseId}>
              {record.knowledgeBaseId}
            </div>
          </div>
        ),
      },
      {
        title: "说明",
        dataIndex: "description",
        width: 280,
        render: (value) => (
          <span className="line-clamp-2 text-text-secondary">
            {typeof value === "string" && value.trim() ? value : "-"}
          </span>
        ),
      },
      {
        title: "产品状态",
        dataIndex: "status",
        width: 120,
        render: (value) => {
          const status = getLifecycleStatus(String(value ?? ""));
          return <StatusTag tone={status.tone}>{status.label}</StatusTag>;
        },
      },
      {
        title: "索引状态",
        dataIndex: "syncStatus",
        width: 140,
        render: (value) => {
          const status = getSyncStatus(String(value ?? ""));
          return <StatusTag tone={status.tone}>{status.label}</StatusTag>;
        },
      },
      {
        title: "活动索引版本",
        dataIndex: "ragActiveIndexVersion",
        width: 140,
        align: "center",
        render: (value) => (
          <span className="tabular-nums text-text-secondary">{value ?? "-"}</span>
        ),
      },
      {
        title: "更新时间",
        dataIndex: "updatedAt",
        width: 180,
        render: (value) => (
          <span className="tabular-nums text-text-secondary">
            {formatDateTime(typeof value === "string" ? value : undefined)}
          </span>
        ),
      },
      {
        title: "操作",
        key: "actions",
        width: 220,
        align: "center",
        render: (_, record) => {
          const disabled =
            record.status === "deleted" || formLoading || deleteLoading;

          return (
            <div className="inline-flex items-center justify-center gap-1">
              <Button
                size="sm"
                variant="ghost"
                disabled={record.status === "deleted"}
                onClick={() =>
                  navigate(
                    `/knowledge-bases/${encodeURIComponent(record.knowledgeBaseId)}`,
                  )
                }
                aria-label={`查看知识库 ${record.name} 详情`}
              >
                详情
              </Button>
              <Button
                size="sm"
                variant="ghost"
                disabled={disabled}
                onClick={() => openEditForm(record)}
                aria-label={`编辑知识库 ${record.name}`}
              >
                <Pencil className="h-4 w-4" aria-hidden />
                编辑
              </Button>
              <Button
                size="sm"
                variant="ghost"
                className="text-error hover:text-error"
                disabled={disabled}
                onClick={() => openDeleteConfirm(record)}
                aria-label={`删除知识库 ${record.name}`}
              >
                <Trash2 className="h-4 w-4" aria-hidden />
                删除
              </Button>
            </div>
          );
        },
      },
    ],
    [deleteLoading, formLoading, navigate, openDeleteConfirm, openEditForm],
  );

  return (
    <>
      <PageHeader
        title="知识库"
        description="查看产品知识资产及其索引状态，了解当前可执行能力。"
        actions={
          <>
            <Button
              variant="secondary"
              onClick={() => navigate("/knowledge-bases/trial")}
            >
              <MessageSquareText className="h-4 w-4" aria-hidden />
              联合试问
            </Button>
            <Button variant="primary" onClick={openCreateForm}>
              <Plus className="h-4 w-4" aria-hidden />
              新建知识库
            </Button>
            <Button
              variant="secondary"
              onClick={handleRefresh}
              disabled={loading || capabilityLoading}
            >
              <RefreshCw className="h-4 w-4" aria-hidden />
              刷新
            </Button>
          </>
        }
      />

      <div className="space-y-6">
        <CapabilityStatusStrip
          report={capabilityReport}
          loading={capabilityLoading}
          error={capabilityError}
          onRetry={loadCapabilities}
        />

        <section className="overflow-hidden rounded-admin border border-border bg-surface shadow-admin">
          <TableToolbar
            title="知识库列表"
            description={`共 ${total} 条数据，当前显示 ${knowledgeBases.length} 条。`}
            actions={
              <StatusTag tone={loading ? "warning" : listError ? "error" : "info"}>
                {loading ? "加载中" : listError ? "加载失败" : "已同步"}
              </StatusTag>
            }
          />
          <DataTable<KnowledgeBaseRecord>
            columns={columns}
            dataSource={knowledgeBases}
            rowKey="knowledgeBaseId"
            loading={loading}
            error={
              listError ? (
                <EmptyState
                  title="知识库加载失败"
                  description={LIST_ERROR_MESSAGE}
                  actionText="重新加载"
                  onAction={loadKnowledgeBases}
                />
              ) : undefined
            }
            minWidth={1080}
            empty={
              <EmptyState
                title="暂无知识库"
                description="当前还没有可管理的知识资产。"
              />
            }
          />
          <Pagination
            page={page}
            pageSize={pageSize}
            total={total}
            disabled={loading}
            onPageChange={setPage}
            onPageSizeChange={setPageSize}
          />
        </section>
      </div>

      <KnowledgeBaseFormDialog
        open={!!formState}
        mode={formState?.mode ?? "create"}
        record={formState?.record ?? null}
        loading={formLoading}
        onCancel={() => setFormState(null)}
        onSubmit={submitForm}
      />

      {deleteTarget && (
        <ConfirmDialog
          open={!!deleteTarget}
          title="删除知识库"
          description={`确认删除知识库「${deleteTarget.name}」吗？仅允许删除没有未删除文档的知识库，不会级联删除文档。`}
          confirmText="确认删除"
          danger
          loading={deleteLoading}
          onConfirm={confirmDelete}
          onCancel={() => setDeleteTarget(null)}
        />
      )}
    </>
  );
}
