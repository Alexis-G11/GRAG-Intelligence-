from app.services.extractors import chunk_pages, extract_document


def test_plain_text_extraction_and_chunk_provenance():
    pages = extract_document("notes.txt", "text/plain", b"Alpha project\nBudget approved")
    chunks = chunk_pages(pages, max_chars=12, overlap=2)
    assert pages[0]["content"] == "Alpha project\nBudget approved"
    assert chunks
    assert chunks[0]["ordinal"] == 1
    assert chunks[0]["page_number"] is None


def test_unsupported_legacy_word_document_is_clear():
    try:
        extract_document("legacy.doc", "application/msword", b"not-a-doc")
    except ValueError as exc:
        assert ".docx" in str(exc)
    else:
        raise AssertionError("Expected .doc format to be rejected")



class FakePdfPage:
    def __init__(self, text):
        self.text = text

    def extract_text(self):
        return self.text


class FakePdfDocument:
    def __init__(self, pages):
        self.pages = pages

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def __len__(self):
        return len(self.pages)

    def load_page(self, index):
        return self.pages[index]


def test_scanned_pdf_pages_use_ocr_fallback(monkeypatch):
    from app.services import extractors

    monkeypatch.setattr(
        extractors,
        "PdfReader",
        lambda _stream: type("Reader", (), {"pages": [FakePdfPage("")]})(),
    )
    monkeypatch.setattr(extractors.settings, "ocr_enabled", True)
    monkeypatch.setattr(extractors.fitz, "open", lambda **_kwargs: FakePdfDocument([object()]))
    monkeypatch.setattr(extractors, "_ocr_pdf_page", lambda _page: "Recognized invoice number 12345")

    pages = extractors.extract_document("scanned.pdf", "application/pdf", b"fake-pdf")

    assert pages[0]["page_number"] == 1
    assert pages[0]["content"] == "Recognized invoice number 12345"


def test_pdf_with_native_text_does_not_invoke_ocr(monkeypatch):
    from app.services import extractors

    native_text = "This is native PDF text with more than forty characters."
    monkeypatch.setattr(
        extractors,
        "PdfReader",
        lambda _stream: type("Reader", (), {"pages": [FakePdfPage(native_text)]})(),
    )
    monkeypatch.setattr(extractors.settings, "ocr_enabled", True)
    monkeypatch.setattr(
        extractors.fitz,
        "open",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("OCR should not run")),
    )

    pages = extractors.extract_document("native.pdf", "application/pdf", b"fake-pdf")

    assert pages[0]["content"] == native_text


def test_pdf_ocr_can_be_disabled(monkeypatch):
    from app.services import extractors

    monkeypatch.setattr(
        extractors,
        "PdfReader",
        lambda _stream: type("Reader", (), {"pages": [FakePdfPage("")]})(),
    )
    monkeypatch.setattr(extractors.settings, "ocr_enabled", False)
    monkeypatch.setattr(
        extractors.fitz,
        "open",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("OCR is disabled")),
    )

    pages = extractors.extract_document("scanned.pdf", "application/pdf", b"fake-pdf")

    assert pages[0]["content"] == ""


def test_pdf_ocr_page_limit_fails_clearly(monkeypatch):
    from app.services import extractors

    empty_pages = [FakePdfPage("") for _ in range(extractors._MAX_OCR_PAGES_PER_DOCUMENT + 1)]
    monkeypatch.setattr(
        extractors,
        "PdfReader",
        lambda _stream: type("Reader", (), {"pages": empty_pages})(),
    )
    monkeypatch.setattr(extractors.settings, "ocr_enabled", True)

    import pytest

    with pytest.raises(ValueError, match="per-document OCR limit"):
        extractors.extract_document("large-scan.pdf", "application/pdf", b"fake-pdf")
