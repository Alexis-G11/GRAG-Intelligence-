import csv
import io
from pathlib import Path

import fitz
import pytesseract
from bs4 import BeautifulSoup
from docx import Document as WordDocument
from openpyxl import load_workbook
from PIL import Image
from pypdf import PdfReader

from app.core.config import settings


_OCR_DPI = 180
_OCR_TIMEOUT_SECONDS = 20
_OCR_MIN_NATIVE_TEXT_CHARS = 40
_MAX_OCR_PAGES_PER_DOCUMENT = 50


def _clean(text: str) -> str:
    return "\n".join(line.strip() for line in text.replace("\x00", " ").splitlines() if line.strip())


def _ocr_pdf_page(page: fitz.Page) -> str:
    """OCR one PDF page while keeping raster memory bounded to that page."""
    pixmap = page.get_pixmap(dpi=_OCR_DPI, alpha=False)
    with Image.open(io.BytesIO(pixmap.tobytes("png"))) as image:
        try:
            extracted = pytesseract.image_to_string(image, timeout=_OCR_TIMEOUT_SECONDS)
        except pytesseract.TesseractNotFoundError as exc:
            raise ValueError(
                "OCR is enabled but the Tesseract executable is unavailable. "
                "Install tesseract-ocr in the API runtime or disable OCR."
            ) from exc
        except pytesseract.TesseractTimeoutError as exc:
            raise ValueError(
                f"OCR exceeded the {_OCR_TIMEOUT_SECONDS}-second page timeout. "
                "Try a clearer or smaller PDF."
            ) from exc
    return _clean(extracted)


def _extract_pdf_pages(data: bytes) -> list[dict]:
    reader = PdfReader(io.BytesIO(data))
    pages = [
        {
            "page_number": index + 1,
            "section": None,
            "content": _clean(page.extract_text() or ""),
        }
        for index, page in enumerate(reader.pages)
    ]

    if not settings.ocr_enabled:
        return pages

    # Only rasterize pages with absent or very sparse embedded text. Native
    # PDF text remains preferred because it is faster and usually more accurate.
    ocr_indexes = [
        index
        for index, page in enumerate(pages)
        if len(page["content"]) < _OCR_MIN_NATIVE_TEXT_CHARS
    ]
    if not ocr_indexes:
        return pages
    if len(ocr_indexes) > _MAX_OCR_PAGES_PER_DOCUMENT:
        raise ValueError(
            f"This PDF has {len(ocr_indexes)} pages requiring OCR. "
            f"The per-document OCR limit is {_MAX_OCR_PAGES_PER_DOCUMENT} pages."
        )

    try:
        with fitz.open(stream=data, filetype="pdf") as pdf_document:
            if len(pdf_document) != len(pages):
                raise ValueError("PDF page count differs between text and OCR readers.")
            for index in ocr_indexes:
                ocr_text = _ocr_pdf_page(pdf_document.load_page(index))
                # Prefer OCR when it recovers more content, but don't discard
                # a short native text layer if OCR produces a weaker result.
                if len(ocr_text) > len(pages[index]["content"]):
                    pages[index]["content"] = ocr_text
    except fitz.FileDataError as exc:
        raise ValueError("The PDF could not be opened for OCR. Check that it is a valid PDF.") from exc

    return pages


def extract_document(filename: str, content_type: str, data: bytes) -> list[dict]:
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf" or content_type == "application/pdf":
        return _extract_pdf_pages(data)
    if suffix == ".docx":
        document = WordDocument(io.BytesIO(data))
        paragraphs = [p.text for p in document.paragraphs if p.text.strip()]
        tables = [" | ".join(cell.text.strip() for cell in row.cells) for table in document.tables for row in table.rows]
        return [{"page_number": None, "section": None, "content": _clean("\n".join(paragraphs + tables))}]
    if suffix in {".txt", ".md"}:
        return [{"page_number": None, "section": None, "content": _clean(data.decode("utf-8", errors="replace"))}]
    if suffix in {".html", ".htm"}:
        soup = BeautifulSoup(data, "html.parser")
        for node in soup(["script", "style", "noscript"]):
            node.decompose()
        return [{"page_number": None, "section": None, "content": _clean(soup.get_text("\n"))}]
    if suffix == ".csv":
        rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig", errors="replace"))))
        return [{"page_number": None, "section": None, "content": _clean("\n".join(" | ".join(row) for row in rows))}]
    if suffix == ".xlsx":
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        sections = []
        for sheet in workbook.worksheets:
            rows = [" | ".join(str(value) if value is not None else "" for value in row) for row in sheet.iter_rows(values_only=True)]
            sections.append(f"Sheet: {sheet.title}\n" + "\n".join(rows))
        return [{"page_number": None, "section": None, "content": _clean("\n\n".join(sections))}]
    if suffix == ".doc":
        raise ValueError("Legacy .doc files are not supported yet. Save as .docx and upload again.")
    raise ValueError(f"Unsupported document extension: {suffix or 'unknown'}")


def chunk_pages(pages: list[dict], max_chars: int = 2200, overlap: int = 250) -> list[dict]:
    chunks = []
    ordinal = 0
    for page in pages:
        text = page["content"]
        if not text.strip():
            continue
        start = 0
        while start < len(text):
            end = min(start + max_chars, len(text))
            if end < len(text):
                boundary = text.rfind(" ", start, end)
                if boundary > start + max_chars // 2:
                    end = boundary
            value = text[start:end].strip()
            if value:
                ordinal += 1
                chunks.append({"ordinal": ordinal, "page_number": page.get("page_number"), "section": page.get("section"), "content": value, "token_count": max(1, len(value.split()))})
            if end >= len(text):
                break
            start = max(end - overlap, start + 1)
    return chunks
