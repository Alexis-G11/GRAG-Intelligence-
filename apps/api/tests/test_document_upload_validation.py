from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from fastapi import HTTPException
from starlette.datastructures import UploadFile

from app.api.documents import _validate_upload
from app.core.config import settings


def upload(filename: str, content_type: str, content: bytes) -> UploadFile:
    return UploadFile(
        filename=filename,
        file=BytesIO(content),
        headers={"content-type": content_type},
    )


def office_archive(member: str) -> bytes:
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr(member, "<document/>")
    return buffer.getvalue()


def test_accepts_valid_pdf_signature():
    assert _validate_upload(
        upload("report.pdf", "application/pdf", b"%PDF-1.7\ncontent"),
        b"%PDF-1.7\ncontent",
    ) == ("report.pdf", "application/pdf")


def test_rejects_pdf_with_wrong_signature():
    with pytest.raises(HTTPException) as error:
        _validate_upload(upload("report.pdf", "application/pdf", b"not a pdf"), b"not a pdf")
    assert error.value.status_code == 415


def test_accepts_valid_docx_container():
    content = office_archive("word/document.xml")
    assert _validate_upload(
        upload("report.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", content),
        content,
    )


def test_rejects_zip_that_is_not_a_docx():
    content = office_archive("xl/workbook.xml")
    with pytest.raises(HTTPException) as error:
        _validate_upload(upload("report.docx", "application/octet-stream", content), content)
    assert error.value.status_code == 415


def test_rejects_binary_content_disguised_as_text():
    content = b"hello\x00world"
    with pytest.raises(HTTPException) as error:
        _validate_upload(upload("notes.txt", "text/plain", content), content)
    assert error.value.status_code == 415


def test_rejects_mismatched_browser_mime_type():
    content = b"plain text"
    with pytest.raises(HTTPException) as error:
        _validate_upload(upload("notes.txt", "image/png", content), content)
    assert error.value.status_code == 415


def test_rejects_oversized_upload():
    content = b"x" * (settings.max_upload_bytes + 1)
    with pytest.raises(HTTPException) as error:
        _validate_upload(upload("notes.txt", "text/plain", content), content)
    assert error.value.status_code == 413


def test_rejects_unsupported_extension():
    with pytest.raises(HTTPException) as error:
        _validate_upload(upload("payload.exe", "application/octet-stream", b"data"), b"data")
    assert error.value.status_code == 415
