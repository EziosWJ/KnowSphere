"""固定评测集的指标聚合，不包含任何行业分支。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EvaluationSample:
    expected_document_id: str | None
    retrieved_document_ids: list[str]
    reranked_document_ids: list[str]
    citation_document_ids: list[str]
    expected_insufficient: bool
    actual_insufficient: bool
    timings_ms: dict[str, float]


@dataclass(frozen=True)
class EvaluationReport:
    recall_at_k: float
    rerank_recall_at_k: float
    citation_precision: float
    insufficient_accuracy: float
    average_timings_ms: dict[str, float]


def report(samples: list[EvaluationSample]) -> EvaluationReport:
    if not samples:
        raise ValueError("评测样本不能为空")
    answerable = [sample for sample in samples if sample.expected_document_id]
    recall = _rate(answerable, lambda sample: sample.expected_document_id in sample.retrieved_document_ids)
    rerank_recall = _rate(answerable, lambda sample: sample.expected_document_id in sample.reranked_document_ids)
    cited = [document for sample in samples for document in sample.citation_document_ids]
    expected = {sample.expected_document_id for sample in answerable}
    citation_precision = len([document for document in cited if document in expected]) / len(cited) if cited else 1.0
    insufficient_accuracy = _rate(
        samples, lambda sample: sample.expected_insufficient == sample.actual_insufficient
    )
    timing_keys = {key for sample in samples for key in sample.timings_ms}
    return EvaluationReport(
        recall_at_k=recall,
        rerank_recall_at_k=rerank_recall,
        citation_precision=citation_precision,
        insufficient_accuracy=insufficient_accuracy,
        average_timings_ms={
            key: round(sum(sample.timings_ms.get(key, 0) for sample in samples) / len(samples), 2)
            for key in sorted(timing_keys)
        },
    )


def _rate(samples: list[EvaluationSample], predicate) -> float:
    return sum(predicate(sample) for sample in samples) / len(samples) if samples else 1.0
