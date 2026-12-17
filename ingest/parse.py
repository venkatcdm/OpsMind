import logging
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

# Below this many characters per page we treat a PDF as scanned and OCR it.
_MIN_CHARS_PER_PAGE = 50


@lru_cache(maxsize=1)
def _ocr_engine():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR()


def _ocr_pdf(raw: bytes) -> str:
    import numpy as np
    import pypdfium2 as pdfium

    engine = _ocr_engine()
    pdf = pdfium.PdfDocument(raw)
    pages = []
    for page in pdf:
        image = page.render(scale=2).to_pil()
        result, _ = engine(np.array(image))
        pages.append("\n".join(line[1] for line in (result or [])))
    return "\n\n".join(pages).strip()


def _parse_pdf(raw: bytes, name: str) -> str:
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(raw))
    text = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
    if len(text) >= _MIN_CHARS_PER_PAGE * max(len(reader.pages), 1):
        return text

    logger.info("%s has no text layer; running OCR on %d page(s)", name, len(reader.pages))
    try:
        return _ocr_pdf(raw) or text
    except ImportError:
        logger.warning("OCR not installed; scanned PDF %s has no readable text", name)
        return text


_TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".log", ".yaml", ".yml", ".ini", ".cfg", ".conf"}
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}
SUPPORTED_SUFFIXES = (
    _TEXT_SUFFIXES | _IMAGE_SUFFIXES | {".html", ".htm", ".pdf", ".docx", ".csv", ".tsv", ".json"}
)


def _parse_docx(raw: bytes) -> str:
    from docx import Document

    doc = Document(BytesIO(raw))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text.strip() for cell in row.cells))
    return "\n".join(parts).strip()


def _parse_table(raw: bytes, delimiter: str) -> str:
    import csv

    rows = list(csv.reader(raw.decode("utf-8-sig", errors="replace").splitlines(), delimiter=delimiter))
    if not rows:
        return ""
    header, body = rows[0], rows[1:]
    # One line per row as "column: value" so each row is searchable on its own.
    lines = [
        "; ".join(f"{h}: {v}" for h, v in zip(header, row, strict=False) if v.strip())
        for row in body
    ]
    return "\n".join([", ".join(header), *lines]).strip()


def _parse_json(raw: bytes) -> str:
    import json

    try:
        return json.dumps(json.loads(raw), indent=2, ensure_ascii=False)
    except ValueError:
        return raw.decode("utf-8-sig", errors="replace")


def _ocr_image(raw: bytes) -> str:
    import numpy as np
    from PIL import Image

    image = Image.open(BytesIO(raw)).convert("RGB")
    result, _ = _ocr_engine()(np.array(image))
    return "\n".join(line[1] for line in (result or [])).strip()


def parse_file(path: Path) -> str:
    suffix = path.suffix.lower()
    raw = path.read_bytes()

    if suffix in _TEXT_SUFFIXES:
        return raw.decode("utf-8-sig", errors="replace").strip()
    if suffix in {".html", ".htm"}:
        soup = BeautifulSoup(raw, "html.parser")
        for tag in soup(["script", "style"]):
            tag.decompose()
        return soup.get_text("\n", strip=True)
    if suffix == ".pdf":
        return _parse_pdf(raw, path.name)
    if suffix == ".docx":
        return _parse_docx(raw)
    if suffix in {".csv", ".tsv"}:
        return _parse_table(raw, "\t" if suffix == ".tsv" else ",")
    if suffix == ".json":
        return _parse_json(raw)
    if suffix in _IMAGE_SUFFIXES:
        return _ocr_image(raw)

    raise ValueError(
        f"Unsupported file type {suffix}. Supported: {', '.join(sorted(SUPPORTED_SUFFIXES))}"
    )