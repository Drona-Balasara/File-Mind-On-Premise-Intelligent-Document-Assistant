"""Decide what an upload is from its bytes. The name only breaks ties for zip and text files."""

import codecs
import io
import zipfile
from pathlib import PurePath

TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".csv", ".log"}
IMAGE_SIGNATURES = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"II*\x00", b"MM\x00*")  # PNG JPEG TIFF


def sniff(data: bytes, filename: str) -> str | None:
    """Return pdf, docx, text or image, or None for anything File Mind cannot read."""
    suffix = PurePath(filename).suffix.lower()
    if b"%PDF-" in data[:1024]:
        return "pdf"
    if data.startswith(IMAGE_SIGNATURES):
        return "image"
    if suffix == ".docx" and data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                return "docx" if "word/document.xml" in z.namelist() else None
        except zipfile.BadZipFile:
            return None
    if suffix in TEXT_SUFFIXES:
        utf16 = data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
        return "text" if utf16 or b"\x00" not in data[:8192] else None  # NULs: binary
    return None
