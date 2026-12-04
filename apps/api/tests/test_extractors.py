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
