import { RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { StatusTag } from "@/components/common/status-tag";
import type { RagCapabilityReport } from "@/types";
import { mapCapabilityReport } from "./capability-status";

type CapabilityStatusStripProps = {
  report: RagCapabilityReport | null;
  loading: boolean;
  error: string;
  onRetry: () => void;
};

export function CapabilityStatusStrip({
  report,
  loading,
  error,
  onRetry,
}: CapabilityStatusStripProps) {
  const capabilities = mapCapabilityReport(report);

  return (
    <section
      className="overflow-hidden rounded-admin border border-border bg-surface shadow-admin"
      aria-labelledby="capability-status-title"
    >
      <header className="flex flex-col gap-3 border-b border-border px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2
            id="capability-status-title"
            className="text-base font-semibold text-text-primary"
          >
            能力状态
          </h2>
          <p className="mt-1 text-[13px] text-text-tertiary">
            各执行能力分别报告当前可用程度。
          </p>
        </div>
        <Button
          size="sm"
          variant="secondary"
          onClick={onRetry}
          disabled={loading}
          aria-label="重试能力状态"
        >
          <RefreshCw className="h-4 w-4" aria-hidden />
          重试
        </Button>
      </header>

      {error && (
        <div
          className="flex flex-col gap-2 border-b border-red-100 bg-red-50 px-5 py-3 text-sm text-error sm:flex-row sm:items-center sm:justify-between"
          role="alert"
        >
          <span>{error}</span>
          <button
            type="button"
            className="self-start font-medium underline underline-offset-2 hover:no-underline sm:self-auto"
            onClick={onRetry}
          >
            重新加载
          </button>
        </div>
      )}

      <ul
        className="grid grid-cols-1 divide-y divide-border sm:grid-cols-2 sm:divide-x sm:divide-y-0 lg:grid-cols-5"
        aria-busy={loading}
        aria-live="polite"
      >
        {capabilities.map((capability) => (
          <li
            key={capability.key}
            className="flex min-h-[96px] items-start justify-between gap-3 px-5 py-4"
          >
            <div className="min-w-0">
              <div className="text-sm font-medium text-text-secondary">
                {capability.label}
              </div>
              <div className="mt-1 text-xs leading-5 text-text-tertiary">
                {loading ? "正在读取能力报告" : capability.reasonLabel}
              </div>
              {!loading && capability.missingLabels.length > 0 && (
                <div className="mt-0.5 text-xs leading-5 text-text-tertiary">
                  缺少配置：{capability.missingLabels.join("、")}
                </div>
              )}
            </div>
            <StatusTag tone={loading ? "neutral" : capability.tone}>
              {loading ? "加载中" : capability.statusLabel}
            </StatusTag>
          </li>
        ))}
      </ul>
    </section>
  );
}
