from __future__ import annotations

import json
from pathlib import Path

import pytest

from knowsphere_rag.application.evaluation import EvaluationSample, report


FIXTURES = Path(__file__).parents[1] / "fixtures"


def test_two_industry_evaluation_manifest_is_complete_and_public() -> None:
    manifest = json.loads((FIXTURES / "evaluation_cases.json").read_text(encoding="utf-8"))
    assert {case["industry"] for case in manifest["cases"]} == {
        "veterans-service", "real-estate-service"
    }
    for case in manifest["cases"]:
        assert case["documents"]
        assert any(not question["expect_insufficient"] for question in case["questions"])
        assert any(question["expect_insufficient"] for question in case["questions"])
        for document in case["documents"]:
            content = (FIXTURES / document["path"]).read_text(encoding="utf-8")
            assert content.strip()
            assert document["metadata"]


def test_evaluation_report_covers_recall_rerank_citation_insufficient_and_timings() -> None:
    result = report([
        EvaluationSample("doc_veterans", ["doc_veterans"], ["doc_veterans"], ["doc_veterans"], False, False,
                         {"retrieval": 12, "first_token": 30}),
        EvaluationSample(None, [], [], [], True, True, {"retrieval": 8, "first_token": 0}),
    ])

    assert result.recall_at_k == 1.0
    assert result.rerank_recall_at_k == 1.0
    assert result.citation_precision == 1.0
    assert result.insufficient_accuracy == 1.0
    assert result.average_timings_ms == {"first_token": 15.0, "retrieval": 10.0}


@pytest.mark.parametrize("industry", ["veterans-service", "real-estate-service"])
def test_same_evaluation_contract_has_no_industry_pipeline_branch(industry: str) -> None:
    # 行业只来自夹具清单；评测器只接收文档 ID 和结果指标。
    sample = EvaluationSample(f"doc_{industry}", [f"doc_{industry}"], [f"doc_{industry}"],
                              [f"doc_{industry}"], False, False, {"retrieval": 1})
    assert report([sample]).recall_at_k == 1.0
