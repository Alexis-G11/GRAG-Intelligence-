from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from fastapi import HTTPException

from app.services.upload_validation import (
    OOXML_DOCX,
    OOXML_XLSX,
    validate_upload_content,
)


def make_office_archive(required_member: str) -> bytes:
    stream = BytesIO()
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr(required_member, "<document/>")
    return stream.getvalue()


def test_pdf_signature_is_checked_and_mime_is_canonical():
    filename, content_type = validate_upload_content(
        "../../annual-report.pdf",
        "application/pdf",
        b"%PDF-1.7\n% sample PDF bytes",
        1024,
    )

    assert filename == "annual-report.pdf"
    assert content_type == "application/pdf"


def test_pdf_with_wrong_contents_is_rejected():
    with pytest.raises(HTTPException) as error:
        validate_upload_content(
            "report.pdf",
            "application/pdf",
            b"this is not a PDF",
            1024,
        )

    assert error.value.status_code == 415


def test_declared_mime_mismatch_is_rejected():
    with pytest.raises(HTTPException) as error:
        validate_upload_content(
            "report.pdf",
            "image/png",
            b"%PDF-1.7\ncontent",
            1024,
        )

    assert error.value.status_code == 415


def test_docx_requires_expected_ooxml_members():
    content = make_office_archive("word/document.xml")

    filename, content_type = validate_upload_content(
        "document.docx",
        OOXML_DOCX,
        content,
        1024 * 1024,
    )

    assert filename == "document.docx"
    assert content_type == OOXML_DOCX


def test_xlsx_requires_workbook_member():
    content = make_office_archive("xl/workbook.xml")

    _, content_type = validate_upload_content(
        "book.xlsx",
        OOXML_XLSX,
        content,
        1024 * 1024,
    )

    assert content_type == OOXML_XLSX


def test_docx_extension_does_not_accept_an_arbitrary_zip():
    content = make_office_archive("xl/workbook.xml")

    with pytest.raises(HTTPException) as error:
        validate_upload_content(
            "document.docx",
            OOXML_DOCX,
            content,
            1024 * 1024,
        )

    assert error.value.status_code == 415


def test_text_upload_rejects_binary_nul_bytes():
    with pytest.raises(HTTPException) as error:
        validate_upload_content(
            "notes.txt",
            "text/plain",
            b"plain text\x00binary payload",
            1024,
        )

    assert error.value.status_code == 415


def test_html_requires_html_markup():
    with pytest.raises(HTTPException) as error:
        validate_upload_content(
            "page.html",
            "text/html",
            b"just plain text",
            1024,
        )

    assert error.value.status_code == 415


def test_html_markup_is_accepted():
    _, content_type = validate_upload_content(
        "page.html",
        "text/html; charset=utf-8",
        b"<!doctype html><html><body>Hello</body></html>",
        1024,
    )

    assert content_type == "text/html"


def test_configured_size_limit_is_used():
    with pytest.raises(HTTPException) as error:
        validate_upload_content(
            "notes.txt",
            "text/plain",
            b"123456789",
            8,
        )

    assert error.value.status_code == 413


def test_unsupported_extension_is_rejected():
    with pytest.raises(HTTPException) as error:
        validate_upload_content(
            "payload.exe",
            "application/octet-stream",
            b"not supported",
            1024,
        )

    assert error.value.status_code == 415
