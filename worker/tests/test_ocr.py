import io

import pytest
from conftest import make_pdf
from PIL import Image, ImageDraw, ImageFont

from filemind_worker.capabilities import HANDLERS, PermanentError, TaskContext, ocr

try:
    ocr.configure(None, "eng", 300)
    HAVE_TESSERACT = True
except ValueError:
    HAVE_TESSERACT = False
needs_tesseract = pytest.mark.skipif(not HAVE_TESSERACT, reason="tesseract is not installed")


def image_bytes(text: str, fmt: str = "PNG", frames: int = 1) -> bytes:
    pages = []
    for _ in range(frames):
        img = Image.new("RGB", (1400, 200), "white")
        ImageDraw.Draw(img).text((40, 60), text, fill="black", font=ImageFont.load_default(64))
        pages.append(img)
    buf = io.BytesIO()
    pages[0].save(buf, fmt, save_all=frames > 1, append_images=pages[1:])
    return buf.getvalue()


def run(handler: str, data: bytes, **payload) -> dict:
    return HANDLERS[handler](payload, TaskContext(task_id=1, fetch_file=lambda: data))


@needs_tesseract
def test_ocr_reads_an_image():
    result = run("OCR", image_bytes("Invoice 4521 approved"), page=1)
    assert "Invoice 4521 approved" in result["text"]
    assert result["page"] == 1


@needs_tesseract
def test_ocr_renders_a_pdf_page():
    pdf = make_pdf(["Cover page", "Quarterly budget review"])
    assert "Quarterly budget review" in run("OCR", pdf, page=2)["text"]


@needs_tesseract
def test_ocr_reads_the_right_tiff_frame():
    tiff = image_bytes("Second frame text", "TIFF", frames=2)
    assert "Second frame text" in run("OCR", tiff, page=2)["text"]


@pytest.mark.parametrize(
    ("data", "page", "message"),
    [
        (make_pdf(["only one page"]), 2, "page 2 not in a 1-page PDF"),
        (b"\x89PNG\r\n\x1a\n broken", 1, "cannot read page 1"),
        (b"plain text", 1, "OCR supports PDF pages"),
    ],
)
def test_ocr_bad_input_is_permanent(data, page, message):
    with pytest.raises(PermanentError, match=message):
        run("OCR", data, page=page)


def test_extract_sends_every_image_frame_to_ocr():
    pages = run("EXTRACT", image_bytes("x", "TIFF", frames=3), filename="scan.tiff")["pages"]
    assert [(p["page"], p["needs_ocr"]) for p in pages] == [(1, True), (2, True), (3, True)]


def test_missing_tesseract_is_reported_clearly(monkeypatch):
    monkeypatch.setattr(ocr.shutil, "which", lambda name: None)
    monkeypatch.setattr(ocr, "DEFAULT_PATHS", [])
    with pytest.raises(ValueError, match="OCR needs tesseract"):
        ocr.configure(None, "eng", 300)


@needs_tesseract
def test_missing_language_data_is_reported_clearly():
    with pytest.raises(ValueError, match="no language data for: zzz"):
        ocr.configure(None, "eng+zzz", 300)
    ocr.configure(None, "eng", 300)  # restore for other tests


def jpeg_bytes(img: Image.Image, **kw) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=95, **kw)
    return buf.getvalue()


def text_image(text: str) -> Image.Image:
    return Image.open(io.BytesIO(image_bytes(text))).convert("RGB")


@needs_tesseract
def test_ocr_reads_multi_picture_phone_jpeg():
    first, extra = text_image("Delivery note 7781"), text_image("gain map")
    buf = io.BytesIO()
    first.save(buf, "MPO", save_all=True, append_images=[extra])
    mpo = buf.getvalue()
    assert Image.open(io.BytesIO(mpo)).format == "MPO"
    assert len(run("EXTRACT", mpo, filename="IMG_1234.jpg")["pages"]) == 1
    assert "Delivery note 7781" in run("OCR", mpo, page=1)["text"]


@needs_tesseract
def test_ocr_applies_exif_rotation():
    upright = text_image("Rotated receipt total 640")
    stored = upright.rotate(90, expand=True)  # how a portrait phone photo stores its pixels
    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: rotate 90 degrees clockwise to display
    data = jpeg_bytes(stored, exif=exif.tobytes())
    assert "Rotated receipt total 640" in run("OCR", data, page=1)["text"]


def test_render_scale_caps_huge_pdf_pages():
    a4 = ocr.render_scale(595, 842, 300)
    assert a4 == pytest.approx(300 / 72)  # normal pages render at full DPI
    poster = ocr.render_scale(150 * 72, 150 * 72, 300)
    assert (150 * 72 * poster) ** 2 <= ocr.MAX_PIXELS * 1.0001


def test_oversized_tiff_frame_is_refused(monkeypatch):
    monkeypatch.setattr(ocr, "MAX_PIXELS", 1000)
    with pytest.raises(PermanentError, match="page 2 is too large"):
        run("OCR", image_bytes("x", "TIFF", frames=2), page=2)
