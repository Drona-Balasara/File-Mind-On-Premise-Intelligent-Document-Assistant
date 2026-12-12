import pytest
from conftest import make_docx, make_pdf

from filemind_worker.capabilities import HANDLERS, PermanentError, TaskContext


def run_extract(data: bytes, filename: str) -> list[dict]:
    ctx = TaskContext(task_id=1, fetch_file=lambda: data)
    return HANDLERS["EXTRACT"]({"filename": filename}, ctx)["pages"]


def test_pdf_pages_and_ocr_flag():
    text = "File Mind keeps every document inside the LAN"
    pages = run_extract(make_pdf([text, ""]), "report.pdf")
    assert [p["page"] for p in pages] == [1, 2]
    assert text in pages[0]["text"]
    assert pages[0]["needs_ocr"] is False
    assert pages[1]["needs_ocr"] is True  # blank page: treat as a scan


def test_pdf_detected_by_content_not_name():
    pages = run_extract(make_pdf(["Detected by signature, not extension"]), "upload.bin")
    assert "signature" in pages[0]["text"]


def test_docx_paragraphs_and_tables():
    data = make_docx(["Quarterly results", "Revenue grew."], table=[["Region", "Sales"]])
    [page] = run_extract(data, "q3.docx")
    assert page["text"] == "Quarterly results\nRevenue grew.\nRegion | Sales"
    assert page["needs_ocr"] is False


def test_text_files_with_windows_encoding():
    [page] = run_extract("café notes".encode("cp1252"), "notes.txt")
    assert page["text"] == "café notes"
    [page] = run_extract("﻿# Title".encode(), "README.md")
    assert page["text"] == "# Title"


@pytest.mark.parametrize(
    ("data", "filename", "message"),
    [
        (b"%PDF-1.4 truncated", "broken.pdf", "unreadable"),
        (b"PK\x03\x04 not really a zip", "broken.docx", "unreadable DOCX"),
        (b"\x89PNG\r\n", "photo.png", "unsupported file type: .png"),
        (b"MZ\x90\x00", "setup.exe", "unsupported file type: .exe"),
    ],
)
def test_bad_input_is_a_permanent_error(data, filename, message):
    with pytest.raises(PermanentError, match=message):
        run_extract(data, filename)


def test_utf16_text_and_nul_characters():
    [page] = run_extract("Ünïcode notes".encode("utf-16"), "notes.txt")
    assert page["text"] == "Ünïcode notes"
    [page] = run_extract(b"before\x00after", "log.txt")
    assert page["text"] == "beforeafter"  # NUL cannot be stored in Postgres JSONB


def test_pdf_with_bytes_before_the_header():
    pages = run_extract(b"\xef\xbb\xbf\r\n" + make_pdf(["Leading junk is tolerated here"]), "a.pdf")
    assert "Leading junk" in pages[0]["text"]
