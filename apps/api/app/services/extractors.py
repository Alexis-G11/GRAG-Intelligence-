import csv
import io
from pathlib import Path

from bs4 import BeautifulSoup
from docx import Document as WordDocument
from openpyxl import load_workbook
from pypdf import PdfReader


def _clean(text: str) -> str:
    return "\n".join(
        line.strip() for line in text.replace("\x00", " ").splitlines() if line.strip()
    )


def extract_document(filename: str, content_type: str, data: bytes) -> list[dict]:
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf" or content_type == "application/pdf":
        reader = PdfReader(io.BytesIO(data))
        return [
            {
                "page_number": index + 1,
                "section": None,
                "content": _clean(page.extract_text() or ""),
            }
            for index, page in enumerate(reader.pages)
        ]
    if suffix == ".docx":
        document = WordDocument(io.BytesIO(data))
        paragraphs = [p.text for p in document.paragraphs if p.text.strip()]
        tables = [
            " | ".join(cell.text.strip() for cell in row.cells)
            for table in document.tables
            for row in table.rows
        ]
        return [
            {
                "page_number": None,
                "section": None,
                "content": _clean("\n".join(paragraphs + tables)),
            }
        ]
    if suffix in {".txt", ".md"}:
        return [
            {
                "page_number": None,
                "section": None,
                "content": _clean(data.decode("utf-8", errors="replace")),
            }
        ]
    if suffix in {".html", ".htm"}:
        soup = BeautifulSoup(data, "html.parser")
        for node in soup(["script", "style", "noscript"]):
            node.decompose()
        return [{"page_number": None, "section": None, "content": _clean(soup.get_text("\n"))}]
    if suffix == ".csv":
        rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig", errors="replace"))))
        return [
            {
                "page_number": None,
                "section": None,
                "content": _clean("\n".join(" | ".join(row) for row in rows)),
            }
        ]
    if suffix == ".xlsx":
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        sections = []
        for sheet in workbook.worksheets:
            rows = [
                " | ".join(str(value) if value is not None else "" for value in row)
                for row in sheet.iter_rows(values_only=True)
            ]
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
                chunks.append(
                    {
                        "ordinal": ordinal,
                        "page_number": page.get("page_number"),
                        "section": page.get("section"),
                        "content": value,
                        "token_count": max(1, len(value.split())),
                    }
                )
            if end >= len(text):
                break
            start = max(end - overlap, start + 1)
    return chunks
