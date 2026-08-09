from __future__ import annotations

import mimetypes
import zipfile
from pathlib import Path


FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "documents"


def test_public_document_fixtures_are_readable_and_have_expected_formats() -> None:
    expected = {
        "sample.txt": "text/plain",
        "sample.md": "text/markdown",
        "sample.docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "sample.pdf": "application/pdf",
    }

    for filename, media_type in expected.items():
        fixture = FIXTURES_DIR / filename
        assert fixture.is_file()
        assert fixture.read_bytes()
        assert mimetypes.guess_type(fixture.name)[0] == media_type


def test_document_fixtures_have_format_specific_signatures() -> None:
    assert (FIXTURES_DIR / "sample.txt").read_text(encoding="utf-8").startswith("Knowledge test")
    assert (FIXTURES_DIR / "sample.md").read_text(encoding="utf-8").startswith("# Knowledge test")
    assert (FIXTURES_DIR / "sample.pdf").read_bytes().startswith(b"%PDF-")

    docx = FIXTURES_DIR / "sample.docx"
    assert zipfile.is_zipfile(docx)
    with zipfile.ZipFile(docx) as archive:
        assert "word/document.xml" in archive.namelist()
        assert b"Knowledge test document" in archive.read("word/document.xml")
