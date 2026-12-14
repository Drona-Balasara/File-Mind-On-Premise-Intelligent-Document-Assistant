"""Decide what an upload is from its bytes. The name only breaks ties for zip and text files."""

import codecs
import zipfile
from pathlib import PurePath
from typing import BinaryIO

TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".csv", ".log"}
IMAGE_SIGNATURES = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"II*\x00", b"MM\x00*")  # PNG JPEG TIFF


def sniff(src: BinaryIO, filename: str) -> str | None:
    """Return pdf, docx, text or image, or None for anything File Mind cannot read."""
    suffix = PurePath(filename).suffix.lower()
    src.seek(0)
    head = src.read(8192)
    if b"%PDF-" in head[:1024]:
        return "pdf"
    if head.startswith(IMAGE_SIGNATURES):
        return "image"
    if suffix == ".docx" and head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(src) as z:  # reads only the zip's directory
                return "docx" if "word/document.xml" in z.namelist() else None
        except zipfile.BadZipFile:
            return None
    if suffix in TEXT_SUFFIXES:
        utf16 = head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
        return "text" if utf16 or b"\x00" not in head else None  # NULs: binary
    return None
