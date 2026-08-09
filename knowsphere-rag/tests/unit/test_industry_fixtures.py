from __future__ import annotations

from pathlib import Path


INDUSTRIES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "industries"


def test_industry_fixture_sets_are_readable_and_distinct() -> None:
    veterans_documents = sorted((INDUSTRIES_DIR / "veterans-service").glob("*"))
    real_estate_documents = sorted((INDUSTRIES_DIR / "real-estate-service").glob("*"))

    assert [document.name for document in veterans_documents] == ["progress-query.txt", "service-guide.md"]
    assert [document.name for document in real_estate_documents] == ["registration-guide.md", "status-query.txt"]

    veterans_content = "\n".join(document.read_text(encoding="utf-8") for document in veterans_documents)
    real_estate_content = "\n".join(document.read_text(encoding="utf-8") for document in real_estate_documents)

    assert "退役军人" in veterans_content
    assert "不动产登记" in real_estate_content
    assert veterans_content != real_estate_content
    assert "真实姓名" in veterans_content
    assert "真实地址" in real_estate_content
