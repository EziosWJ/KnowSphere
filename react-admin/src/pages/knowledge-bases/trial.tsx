import { RefreshCw, Send, Sparkles } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import ReactMarkdown from "react-markdown";
import { useSearchParams } from "react-router-dom";
import remarkGfm from "remark-gfm";
import {
  askKnowledgeBaseTrial,
  getKnowledgeBasePage,
  getKnowledgeBaseTrialErrorDetail,
  getRagCapabilities,
} from "@/api/knowledge";
import { DataTable } from "@/components/common/data-table";
import { EmptyState } from "@/components/common/empty-state";
import { Field } from "@/components/common/field";
import { PageHeader } from "@/components/common/page-header";
import { StatusTag } from "@/components/common/status-tag";
import { TableToolbar } from "@/components/common/table-toolbar";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { isApiError } from "@/lib/api-error";
import type {
  DataTableColumn,
  KnowledgeBaseRecord,
  KnowledgeBaseTrialCitation,
  KnowledgeBaseTrialResult,
  RagCapabilityReport,
} from "@/types";
import { CapabilityStatusStrip } from "./capability-status-strip";
import { mapCapabilityStatus } from "./capability-status";

const TRIAL_LIST_QUERY = { page: 1, pageSize: 100 };
const MAX_SELECTION = 10;
const MAX_QUERY_LENGTH = 4_000;
const KNOWLEDGE_BASE_LIST_ERROR = "可试问知识库暂时无法加载，请稍后重试。";
const CAPABILITY_ERROR = "能力状态暂时无法加载，请稍后重试。";
const TRIAL_ERROR = "试问暂时无法完成，请稍后重试。";

const timingLabels: Record<string, string> = {
  total: "总耗时",
  retrieval: "检索",
  reranker: "重排",
  generation: "生成",
};

const finishReasonLabels: Record<string, string> = {
  stop: "正常完成",
  length: "达到长度限制",
  content_filter: "内容安全策略结束",
};

const trialStageLabels: Record<string, string> = {
  request: "参数校验",
  preflight: "知识库状态检查",
  retrieval: "知识检索",
  generation: "回答生成",
  dependency: "问答服务",
};

type TrialErrorView = {
  title: string;
  description: string;
  stageLabel?: string;
  requestId?: string;
  problemNames: string[];
};

type CitationReference = {
  number: number;
  documentId: string;
  title: string;
  pages: number[];
};

type MarkdownNode = {
  type?: string;
  value?: string;
  children?: MarkdownNode[];
  [key: string]: unknown;
};

function isTrialReady(record: KnowledgeBaseRecord) {
  return (
    record.status === "active" &&
    record.syncStatus === "succeeded" &&
    typeof record.ragActiveIndexVersion === "number" &&
    record.ragActiveIndexVersion > 0
  );
}

function getTrialErrorCopy(code: string | undefined, status?: number) {
  switch (code) {
    case "VALIDATION_ERROR":
      return {
        title: "试问参数需要调整",
        description: "请检查问题内容，并至少选择一个可试问知识库。",
      };
    case "KNOWLEDGE_BASE_NOT_READY":
      return {
        title: "所选知识库暂不可试问",
        description: "请重新选择已完成索引的知识库后重试。",
      };
    case "INCOMPATIBLE_KNOWLEDGE_BASE_INDEXES":
      return {
        title: "所选知识库暂不兼容",
        description: "请拆分知识库选择后重试，或先确认索引状态已完成。",
      };
    case "RAG_TIMEOUT":
    case "RAG_DEPENDENCY_TIMEOUT":
      return {
        title: "试问响应超时",
        description: "问答服务响应超时，请稍后重试。",
      };
    case "RAG_DEPENDENCY_ERROR":
      return {
        title: "问答服务暂不可用",
        description: "问答服务暂时无法完成请求，请稍后重试。",
      };
    default:
      if (status === 403) {
        return {
          title: "无法进行试问",
          description: "当前账号没有执行试问的权限。",
        };
      }
      return { title: "试问失败", description: TRIAL_ERROR };
  }
}

function formatFinishReason(value: string) {
  return finishReasonLabels[value] ?? (value || "未说明");
}

function formatTimingLabel(value: string) {
  return timingLabels[value] ?? value;
}

function formatTimingValue(value: number) {
  return Number.isInteger(value) ? `${value} ms` : `${value.toFixed(1)} ms`;
}

function citationIdentity(citation: KnowledgeBaseTrialCitation, index: number) {
  const documentId = citation.documentId.trim();
  return documentId || `citation-${citation.citationId || index}`;
}

function buildCitationReferences(citations: KnowledgeBaseTrialCitation[]) {
  const referenceByDocument = new Map<string, CitationReference>();
  const citationNumbers = new Map<string, number>();

  citations.forEach((citation, index) => {
    const identity = citationIdentity(citation, index);
    let reference = referenceByDocument.get(identity);
    if (!reference) {
      reference = {
        number: referenceByDocument.size + 1,
        documentId: citation.documentId,
        title: citation.title?.trim() || `引用 ${referenceByDocument.size + 1}`,
        pages: [],
      };
      referenceByDocument.set(identity, reference);
    } else if (reference.title.startsWith("引用 ") && citation.title?.trim()) {
      reference.title = citation.title.trim();
    }

    if (typeof citation.page === "number" && citation.page > 0) {
      reference.pages.push(citation.page);
    }
    if (citation.citationId) {
      citationNumbers.set(citation.citationId, reference.number);
    }
  });

  return {
    references: [...referenceByDocument.values()].map((reference) => ({
      ...reference,
      pages: [...new Set(reference.pages)].sort((left, right) => left - right),
    })),
    citationNumbers,
  };
}

function citationNodes(value: string, citationNumbers: ReadonlyMap<string, number>) {
  const nodes: MarkdownNode[] = [];
  const markerPattern = /\[(c\d+)\]/g;
  let lastIndex = 0;
  let match = markerPattern.exec(value);

  while (match) {
    if (match.index > lastIndex) {
      nodes.push({ type: "text", value: value.slice(lastIndex, match.index) });
    }
    const referenceNumber = citationNumbers.get(match[1]);
    if (referenceNumber) {
      nodes.push({
        type: "link",
        url: `#trial-citation-${referenceNumber}`,
        children: [{ type: "text", value: `[${referenceNumber}]` }],
      });
    }
    lastIndex = match.index + match[0].length;
    match = markerPattern.exec(value);
  }

  if (lastIndex === 0) return [{ type: "text", value }];
  if (lastIndex < value.length) {
    nodes.push({ type: "text", value: value.slice(lastIndex) });
  }
  return nodes;
}

function createCitationRemarkPlugin(citationNumbers: ReadonlyMap<string, number>) {
  function transform(node: MarkdownNode): void {
    if (
      !node.children ||
      node.type === "code" ||
      node.type === "inlineCode" ||
      node.type === "link"
    ) {
      return;
    }

    node.children = node.children.flatMap((child) => {
      if (child.type === "text" && typeof child.value === "string") {
        return citationNodes(child.value, citationNumbers);
      }
      transform(child);
      return [child];
    });
  }

  return () => (tree: MarkdownNode) => transform(tree);
}

function formatCitationPages(pages: number[]) {
  return pages.length > 0 ? `第 ${pages.join("、")} 页 · 文档引用` : "文档引用";
}

function TrialResultPanel({ result }: { result: KnowledgeBaseTrialResult }) {
  const timings = Object.entries(result.timingMs).filter(
    ([, value]) => typeof value === "number" && Number.isFinite(value),
  );
  const { references, citationNumbers } = buildCitationReferences(result.citations);

  return (
    <section
      className="overflow-hidden rounded-admin border border-border bg-surface shadow-admin"
      aria-labelledby="trial-result-title"
    >
      <header className="flex flex-col gap-3 border-b border-border px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2
            id="trial-result-title"
            className="text-base font-semibold text-text-primary"
          >
            试问结果
          </h2>
          <p className="mt-1 text-[13px] text-text-tertiary">
            本次结果来自所选知识库的当前活动索引。
          </p>
        </div>
        <StatusTag tone={result.degraded ? "warning" : "success"}>
          {result.degraded ? "已完成·降级" : "已完成"}
        </StatusTag>
      </header>

      <div className="space-y-5 px-5 py-5">
        <div>
          <h3 className="text-sm font-semibold text-text-primary">答案</h3>
          <ReactMarkdown
            remarkPlugins={[
              remarkGfm,
              createCitationRemarkPlugin(citationNumbers),
            ]}
            components={{
              h1: ({ children }) => (
                <h4 className="mt-4 text-base font-semibold text-text-primary">{children}</h4>
              ),
              h2: ({ children }) => (
                <h4 className="mt-4 text-sm font-semibold text-text-primary">{children}</h4>
              ),
              h3: ({ children }) => (
                <h4 className="mt-3 text-sm font-semibold text-text-primary">{children}</h4>
              ),
              p: ({ children }) => (
                <p className="mt-2 whitespace-pre-wrap text-sm leading-6 text-text-secondary">
                  {children}
                </p>
              ),
              ul: ({ children }) => (
                <ul className="mt-2 list-disc space-y-1 pl-5 text-sm leading-6 text-text-secondary">
                  {children}
                </ul>
              ),
              ol: ({ children }) => (
                <ol className="mt-2 list-decimal space-y-1 pl-5 text-sm leading-6 text-text-secondary">
                  {children}
                </ol>
              ),
              strong: ({ children }) => (
                <strong className="font-semibold text-text-primary">{children}</strong>
              ),
              code: ({ children }) => (
                <code className="rounded bg-slate-100 px-1 py-0.5 font-mono text-[13px] text-text-primary">
                  {children}
                </code>
              ),
              pre: ({ children }) => (
                <pre className="mt-3 overflow-x-auto rounded-lg bg-slate-950 p-3 text-xs leading-5 text-slate-100">
                  {children}
                </pre>
              ),
              table: ({ children }) => (
                <div className="mt-3 overflow-x-auto rounded-lg border border-border">
                  <table className="min-w-full text-left text-sm text-text-secondary">{children}</table>
                </div>
              ),
              th: ({ children }) => (
                <th className="border-b border-border bg-slate-50 px-3 py-2 text-xs font-semibold text-text-primary">
                  {children}
                </th>
              ),
              td: ({ children }) => <td className="border-b border-border px-3 py-2">{children}</td>,
              img: () => null,
              a: ({ children, href }) => (
                <a
                  className="font-semibold text-primary underline decoration-primary/40 underline-offset-2 outline-none transition-colors hover:text-primary-hover focus-visible:rounded focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2"
                  href={href}
                >
                  {children}
                </a>
              ),
            }}
          >
            {result.answer || "未返回答案。"}
          </ReactMarkdown>
        </div>

        <dl className="grid grid-cols-1 gap-4 border-t border-border pt-4 text-sm sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <dt className="text-xs text-text-tertiary">请求编号</dt>
            <dd className="mt-1 break-all font-mono text-xs text-text-secondary">
              {result.requestId || "-"}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-text-tertiary">完成原因</dt>
            <dd className="mt-1 text-text-secondary">
              {formatFinishReason(result.finishReason)}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-text-tertiary">降级</dt>
            <dd className="mt-1 text-text-secondary">
              {result.degraded ? "是，使用降级路径" : "否"}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-text-tertiary">耗时</dt>
            <dd className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-text-secondary">
              {timings.length > 0
                ? timings.map(([key, value]) => (
                    <span key={key}>
                      {formatTimingLabel(key)} {formatTimingValue(value)}
                    </span>
                  ))
                : "-"}
            </dd>
          </div>
        </dl>

        <div className="border-t border-border pt-4">
          <h3 className="text-sm font-semibold text-text-primary">引用</h3>
          {references.length > 0 ? (
            <ol className="mt-3 space-y-2">
              {references.map((reference) => (
                <li
                  key={reference.documentId || reference.number}
                  id={`trial-citation-${reference.number}`}
                  tabIndex={-1}
                  className="scroll-mt-4 rounded-lg border border-border bg-slate-50 px-3 py-2 text-sm text-text-secondary outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2"
                >
                  <div className="font-medium text-text-primary">
                    {reference.title}
                  </div>
                  <div className="mt-1 text-xs text-text-tertiary">
                    {formatCitationPages(reference.pages)}
                  </div>
                </li>
              ))}
            </ol>
          ) : (
            <p className="mt-2 text-sm text-text-tertiary">本次回答未返回引用。</p>
          )}
        </div>
      </div>
    </section>
  );
}

export function KnowledgeBaseTrialPage() {
  const [searchParams] = useSearchParams();
  const preselectedID = searchParams.get("knowledgeBaseId")?.trim() ?? "";
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBaseRecord[]>(
    [],
  );
  const [listLoading, setListLoading] = useState(true);
  const [listError, setListError] = useState("");
  const [selectedIDs, setSelectedIDs] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const [validationError, setValidationError] = useState("");
  const [capabilityReport, setCapabilityReport] =
    useState<RagCapabilityReport | null>(null);
  const [capabilityLoading, setCapabilityLoading] = useState(true);
  const [capabilityError, setCapabilityError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [result, setResult] = useState<KnowledgeBaseTrialResult | null>(null);
  const [trialError, setTrialError] = useState<TrialErrorView | null>(null);

  const loadKnowledgeBases = useCallback(async () => {
    setListLoading(true);
    setListError("");

    try {
      const response = await getKnowledgeBasePage(TRIAL_LIST_QUERY);
      const ready = response.records.filter(isTrialReady);
      setKnowledgeBases(ready);
      setSelectedIDs((current) => {
        const readyIDs = new Set(ready.map((record) => record.knowledgeBaseId));
        const retained = current
          .filter((id) => readyIDs.has(id))
          .slice(0, MAX_SELECTION);
        if (retained.length > 0) return retained;
        if (preselectedID && readyIDs.has(preselectedID)) return [preselectedID];
        return [];
      });
    } catch {
      setKnowledgeBases([]);
      setSelectedIDs([]);
      setListError(KNOWLEDGE_BASE_LIST_ERROR);
    } finally {
      setListLoading(false);
    }
  }, [preselectedID]);

  const loadCapabilities = useCallback(async () => {
    setCapabilityLoading(true);
    setCapabilityError("");

    try {
      setCapabilityReport(await getRagCapabilities());
    } catch {
      setCapabilityReport(null);
      setCapabilityError(CAPABILITY_ERROR);
    } finally {
      setCapabilityLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadKnowledgeBases();
    void loadCapabilities();
  }, [loadCapabilities, loadKnowledgeBases]);

  const questionAnswering = useMemo(
    () =>
      mapCapabilityStatus(
        "question_answering",
        capabilityReport?.capabilities.question_answering,
      ),
    [capabilityReport],
  );
  const reranker = useMemo(
    () =>
      mapCapabilityStatus("reranker", capabilityReport?.capabilities.reranker),
    [capabilityReport],
  );

  const capabilityBlocked =
    capabilityLoading ||
    Boolean(capabilityError) ||
    questionAnswering.status === "unknown" ||
    questionAnswering.status === "unavailable";
  const queryTrimmed = query.trim();
  const submitDisabled =
    submitting ||
    capabilityBlocked ||
    selectedIDs.length === 0 ||
    queryTrimmed.length === 0 ||
    queryTrimmed.length > MAX_QUERY_LENGTH;

  const toggleKnowledgeBase = useCallback((knowledgeBaseId: string) => {
    setSelectedIDs((current) => {
      if (current.includes(knowledgeBaseId)) {
        return current.filter((id) => id !== knowledgeBaseId);
      }
      if (current.length >= MAX_SELECTION) return current;
      return [...current, knowledgeBaseId];
    });
    setValidationError("");
    setTrialError(null);
    setResult(null);
  }, []);

  const getErrorView = useCallback(
    (error: unknown): TrialErrorView => {
      const detail = getKnowledgeBaseTrialErrorDetail(error);
      const copy = getTrialErrorCopy(
        detail?.code,
        isApiError(error) ? error.status : undefined,
      );
      const nameMap = new Map(
        knowledgeBases.map((record) => [record.knowledgeBaseId, record.name]),
      );
      const problemNames = (detail?.problemIds ?? [])
        .map((id) => nameMap.get(id))
        .filter((name): name is string => Boolean(name));

      return {
        ...copy,
        stageLabel: detail?.stage
          ? trialStageLabels[detail.stage] ?? "试问处理"
          : undefined,
        requestId: detail?.requestId,
        problemNames:
          problemNames.length > 0
            ? problemNames
            : detail?.problemIds.length
              ? ["部分所选知识库"]
              : [],
      };
    },
    [knowledgeBases],
  );

  const handleSubmit = useCallback(async () => {
    setValidationError("");
    setTrialError(null);
    setResult(null);

    if (!queryTrimmed) {
      setValidationError("请输入问题。");
      return;
    }
    if (queryTrimmed.length > MAX_QUERY_LENGTH) {
      setValidationError("问题不能超过 4000 个字符。");
      return;
    }
    if (selectedIDs.length === 0) {
      setValidationError("请至少选择一个可试问知识库。");
      return;
    }
    if (capabilityBlocked) return;

    setSubmitting(true);
    try {
      setResult(
        await askKnowledgeBaseTrial({
          query: queryTrimmed,
          knowledgeBaseIds: selectedIDs,
        }),
      );
    } catch (error) {
      setTrialError(getErrorView(error));
    } finally {
      setSubmitting(false);
    }
  }, [capabilityBlocked, getErrorView, queryTrimmed, selectedIDs]);

  const columns = useMemo<DataTableColumn<KnowledgeBaseRecord>[]>(
    () => [
      {
        title: "选择",
        key: "selection",
        width: 72,
        align: "center",
        render: (_, record) => {
          const checked = selectedIDs.includes(record.knowledgeBaseId);
          const disabled =
            submitting || (!checked && selectedIDs.length >= MAX_SELECTION);
          return (
            <input
              type="checkbox"
              checked={checked}
              disabled={disabled}
              onChange={() => toggleKnowledgeBase(record.knowledgeBaseId)}
              aria-label={`选择知识库 ${record.name}`}
              className="h-4 w-4 rounded border-border text-primary focus:ring-primary"
            />
          );
        },
      },
      {
        title: "知识库",
        key: "name",
        width: 260,
        render: (_, record) => (
          <div className="min-w-0">
            <div className="truncate font-medium text-text-primary" title={record.name}>
              {record.name}
            </div>
            <div className="mt-1 truncate text-xs text-text-tertiary">
              当前索引可用于试问
            </div>
          </div>
        ),
      },
      {
        title: "说明",
        dataIndex: "description",
        render: (value) => (
          <span className="line-clamp-2 text-text-secondary">
            {typeof value === "string" && value.trim() ? value : "-"}
          </span>
        ),
      },
    ],
    [selectedIDs, submitting, toggleKnowledgeBase],
  );

  const handleRefresh = useCallback(() => {
    void loadKnowledgeBases();
    void loadCapabilities();
  }, [loadCapabilities, loadKnowledgeBases]);

  return (
    <>
      <PageHeader
        title="联合知识库试问"
        description="选择已完成索引的知识库，直接验证当前知识资产能否回答一个问题。"
        actions={
          <Button
            variant="secondary"
            onClick={handleRefresh}
            disabled={listLoading || capabilityLoading || submitting}
          >
            <RefreshCw className="h-4 w-4" aria-hidden />
            刷新
          </Button>
        }
      />

      <div className="space-y-6">
        <CapabilityStatusStrip
          report={capabilityReport}
          loading={capabilityLoading}
          error={capabilityError}
          onRetry={loadCapabilities}
        />

        {questionAnswering.status === "degraded" && !capabilityError && (
          <div
            className="rounded-lg border border-amber-100 bg-amber-50 px-4 py-3 text-sm text-warning"
            role="status"
          >
            问答能力处于降级状态：{questionAnswering.reasonLabel}。当前仍可提交试问。
          </div>
        )}
        {capabilityBlocked && (
          <div
            className="rounded-lg border border-red-100 bg-red-50 px-4 py-3 text-sm text-error"
            role="alert"
          >
            {capabilityLoading
              ? "正在读取问答能力状态，试问暂不可提交。"
              : capabilityError
                ? capabilityError
                : `问答能力不可用：${questionAnswering.reasonLabel}，试问暂不可提交。`}
          </div>
        )}
        {(reranker.status === "degraded" || reranker.status === "unavailable") &&
          !capabilityError && (
            <div
              className="rounded-lg border border-amber-100 bg-amber-50 px-4 py-3 text-sm text-warning"
              role="status"
            >
              Reranker {reranker.statusLabel}：{reranker.reasonLabel}。试问仍可继续，回答可能不使用重排。
            </div>
          )}

        <section
          className="overflow-hidden rounded-admin border border-border bg-surface shadow-admin"
          aria-label="可试问知识库选择"
        >
          <TableToolbar
            title="选择知识库"
            description={`已选择 ${selectedIDs.length} / ${MAX_SELECTION} 个，仅显示当前可用于试问的知识库。`}
            actions={
              <StatusTag tone={listLoading ? "warning" : listError ? "error" : "info"}>
                {listLoading ? "加载中" : listError ? "加载失败" : `${knowledgeBases.length} 个可用`}
              </StatusTag>
            }
          />
          <DataTable<KnowledgeBaseRecord>
            columns={columns}
            dataSource={knowledgeBases}
            rowKey="knowledgeBaseId"
            loading={listLoading}
            error={
              listError ? (
                <EmptyState
                  title="可试问知识库加载失败"
                  description={KNOWLEDGE_BASE_LIST_ERROR}
                  actionText="重新加载"
                  onAction={() => void loadKnowledgeBases()}
                />
              ) : undefined
            }
            minWidth={760}
            empty={
              <EmptyState
                title="暂无可试问知识库"
                description="仅 active 且索引完成的知识库可用于试问，请先完成知识库索引。"
              />
            }
          />
        </section>

        <section
          className="overflow-hidden rounded-admin border border-border bg-surface shadow-admin"
          aria-labelledby="trial-question-title"
        >
          <div className="border-b border-border px-5 py-4">
            <h2
              id="trial-question-title"
              className="text-base font-semibold text-text-primary"
            >
              输入问题
            </h2>
            <p className="mt-1 text-[13px] text-text-tertiary">
              这是一次无会话试问，不会保存问题或生成对话记录。
            </p>
          </div>
          <form
            className="space-y-4 px-5 py-5"
            onSubmit={(event) => {
              event.preventDefault();
              void handleSubmit();
            }}
          >
            <Field
              label="问题"
              htmlFor="knowledge-base-trial-query"
              required
              error={validationError}
              help={`${query.length} / ${MAX_QUERY_LENGTH} 个字符`}
            >
              <Textarea
                id="knowledge-base-trial-query"
                value={query}
                rows={5}
                maxLength={MAX_QUERY_LENGTH}
                placeholder="例如：办理这项业务需要准备哪些材料？"
                disabled={submitting}
                onChange={(event) => {
                  setQuery(event.target.value);
                  setValidationError("");
                  setTrialError(null);
                }}
              />
            </Field>

            {trialError && (
              <div
                className="rounded-lg border border-red-100 bg-red-50 px-4 py-3 text-sm text-error"
                role="alert"
              >
                <div className="font-medium">{trialError.title}</div>
                <div className="mt-1">{trialError.description}</div>
                {trialError.stageLabel && (
                  <div className="mt-1 text-xs">
                    处理阶段：{trialError.stageLabel}
                  </div>
                )}
                {trialError.problemNames.length > 0 && (
                  <div className="mt-1">
                    请检查：{trialError.problemNames.join("、")}。
                  </div>
                )}
                {trialError.requestId && (
                  <div className="mt-1 text-xs">请求编号：{trialError.requestId}</div>
                )}
              </div>
            )}

            <div className="flex flex-col gap-3 border-t border-border pt-4 sm:flex-row sm:items-center sm:justify-between">
              <p className="text-xs text-text-tertiary">
                最多选择 {MAX_SELECTION} 个知识库，答案将只基于当前选择。
              </p>
              <Button
                type="submit"
                variant="primary"
                disabled={submitDisabled}
                className={submitting ? "cursor-wait" : undefined}
              >
                {submitting ? (
                  "试问中..."
                ) : (
                  <>
                    <Send className="h-4 w-4" aria-hidden />
                    开始试问
                  </>
                )}
              </Button>
            </div>
          </form>
        </section>

        {!result && !trialError && !listLoading && knowledgeBases.length > 0 && (
          <div className="flex items-start gap-3 rounded-lg border border-dashed border-border bg-slate-50 px-4 py-3 text-sm text-text-secondary">
            <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden />
            <span>选好知识库并输入问题后，结果会显示在这里。</span>
          </div>
        )}

        {result && <TrialResultPanel result={result} />}
      </div>
    </>
  );
}
