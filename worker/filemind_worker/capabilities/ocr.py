"""OCR: read the text of one scanned page with Tesseract.

The server sends one OCR task per page that had no text layer, so the pages of a big scan
are read by several workers at once. Needs the tesseract program installed on this PC.
"""

import io
import os
import shutil
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
import pytesseract
from PIL import Image

from filemind_worker.capabilities import PermanentError, TaskContext, capability

IMAGE_SIGNATURES = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"II*\x00", b"MM\x00*")
# Where the official installers put tesseract when it is not on PATH.
DEFAULT_PATHS = [
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tesseract-OCR" / "tesseract.exe",
    Path("/opt/homebrew/bin/tesseract"),
    Path("/usr/local/bin/tesseract"),
]

_lang = "eng"
_dpi = 300


def configure(tesseract_cmd: str | None, lang: str, dpi: int) -> str:
    """Point pytesseract at the tesseract program and check it runs. Returns its version."""
    global _lang, _dpi
    cmd = tesseract_cmd or shutil.which("tesseract")
    cmd = cmd or next((str(p) for p in DEFAULT_PATHS if p.is_file()), None)
    if cmd is None:
        raise ValueError(
            "OCR needs tesseract. Install it, or set FILEMIND_WORKER_TESSERACT_CMD to its path."
        )
    pytesseract.pytesseract.tesseract_cmd = cmd
    _lang, _dpi = lang, dpi
    try:
        version = str(pytesseract.get_tesseract_version())
        missing = set(lang.split("+")) - set(pytesseract.get_languages(config=""))
    except (pytesseract.TesseractNotFoundError, OSError) as e:
        raise ValueError(f"cannot run tesseract at {cmd}: {e}") from e
    if missing:
        raise ValueError(f"tesseract has no language data for: {', '.join(sorted(missing))}")
    return version


def _page_image(data: bytes, page_no: int) -> Image.Image:
    if b"%PDF-" in data[:1024]:
        try:
            pdf = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as e:
            raise PermanentError(f"unreadable PDF: {e}") from e
        try:
            if not 1 <= page_no <= len(pdf):
                raise PermanentError(f"page {page_no} not in a {len(pdf)}-page PDF")
            page = pdf[page_no - 1]
            image = page.render(scale=_dpi / 72).to_pil()
            page.close()
            return image
        finally:
            pdf.close()
    if data.startswith(IMAGE_SIGNATURES):
        try:
            image = Image.open(io.BytesIO(data))
            image.seek(page_no - 1)  # multi-page TIFF; page 1 for everything else
            image.load()
            return image
        except (EOFError, OSError, Image.DecompressionBombError) as e:
            raise PermanentError(f"cannot read page {page_no} of the image: {e}") from e
    raise PermanentError("OCR supports PDF pages and PNG, JPEG or TIFF images")


@capability("OCR")
def ocr(payload: dict[str, Any], ctx: TaskContext) -> dict[str, Any]:
    page_no = int(payload["page"])
    image = _page_image(ctx.fetch_file(), page_no)
    text = pytesseract.image_to_string(image, lang=_lang)
    return {"page": page_no, "text": text.replace("\x00", "")}
