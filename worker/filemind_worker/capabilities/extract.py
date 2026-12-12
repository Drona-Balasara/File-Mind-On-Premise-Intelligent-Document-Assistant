"""EXTRACT: pull text out of a document, page by page.

Pages with almost no text (scans, photos) are flagged needs_ocr; the server fans those out
as OCR tasks. Supported: PDF (pypdfium2), DOCX (python-docx), plain text and Markdown,
and PNG, JPEG or TIFF images (every frame needs OCR).
"""

import codecs
import io
import zipfile
from pathlib import PurePath
from typing import Any

import docx
import pypdfium2 as pdfium
from PIL import Image

from filemind_worker.capabilities import PermanentError, TaskContext, capability

# Fewer visible characters than this and a page is treated as an image that needs OCR.
MIN_TEXT_CHARS = 20
TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".csv", ".log"}
IMAGE_SIGNATURES = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"II*\x00", b"MM\x00*")


def _page(number: int, text: str, *, may_need_ocr: bool = True) -> dict[str, Any]:
    text = text.replace("\x00", "")  # Postgres JSONB cannot store NUL
    visible = sum(not c.isspace() for c in text)
    return {"page": number, "text": text, "needs_ocr": may_need_ocr and visible < MIN_TEXT_CHARS}


def _pdf(data: bytes) -> list[dict[str, Any]]:
    try:
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as e:
        raise PermanentError(f"unreadable or password-protected PDF: {e}") from e
    try:
        pages = []
        for i, page in enumerate(pdf, start=1):
            textpage = page.get_textpage()
            pages.append(_page(i, textpage.get_text_range()))
            textpage.close()
            page.close()
        return pages
    finally:
        pdf.close()


def _docx(data: bytes) -> list[dict[str, Any]]:
    try:
        document = docx.Document(io.BytesIO(data))
    except (zipfile.BadZipFile, KeyError, ValueError) as e:
        raise PermanentError(f"unreadable DOCX: {e}") from e
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        parts.extend(" | ".join(cell.text for cell in row.cells) for row in table.rows)
    # DOCX has no fixed pages; the whole document is page 1. It never needs OCR.
    return [_page(1, "\n".join(parts), may_need_ocr=False)]


def _image(data: bytes) -> list[dict[str, Any]]:
    """An image has no text layer: each page (a multi-page TIFF has several) needs OCR."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            # Only TIFF frames are pages. A phone JPEG can hold extra pictures (MPO): one page.
            frames = image.n_frames if image.format == "TIFF" else 1
    except (OSError, Image.DecompressionBombError) as e:
        raise PermanentError(f"unreadable image: {e}") from e
    return [_page(n, "") for n in range(1, frames + 1)]


def _text(data: bytes) -> list[dict[str, Any]]:
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return [
            _page(1, data.decode("utf-16", errors="replace"), may_need_ocr=False)
        ]  # Notepad's "Unicode"
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")  # common for files saved on Windows
    return [_page(1, text, may_need_ocr=False)]


@capability("EXTRACT")
def extract(payload: dict[str, Any], ctx: TaskContext) -> dict[str, Any]:
    suffix = PurePath(payload.get("filename", "")).suffix.lower()
    data = ctx.fetch_file()
    # Decide by content, not by name, where the format has a signature.
    if b"%PDF-" in data[:1024]:  # readers accept junk before the header, so do we
        pages = _pdf(data)
    elif data.startswith(IMAGE_SIGNATURES):
        pages = _image(data)
    elif data.startswith(b"PK") and suffix == ".docx":
        pages = _docx(data)
    elif suffix in TEXT_SUFFIXES:
        pages = _text(data)
    else:
        raise PermanentError(f"unsupported file type: {suffix or 'unknown'}")
    return {"pages": pages}
