import io
import re
import zipfile
from pathlib import PurePosixPath

from fastapi import HTTPException

OOXML_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
OOXML_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

_EXPECTED_TYPES = {
    ".pdf": "application/pdf",
    ".docx": OOXML_DOCX,
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".html": "text/html",
    ".htm": "text/html",
    ".csv": "text/csv",
    ".xlsx": OOXML_XLSX,
}

_DECLARED_TYPE_ALIASES = {
    ".pdf": {"application/pdf"},
    ".docx": {OOXML_DOCX, "application/zip", "application/x-zip-compressed"},
    ".xlsx": {OOXML_XLSX, "application/zip", "application/x-zip-compressed"},
    ".txt": {"text/plain"},
    ".md": {"text/markdown", "text/plain"},
    ".html": {"text/html"},
    ".htm": {"text/html"},
    ".csv": {"text/csv", "text/plain", "application/vnd.ms-excel"},
}

_MAX_OFFICE_ZIP_ENTRIES = 5000
_MAX_OFFICE_UNPACKED_BYTES = 150 * 1024 * 1024
_MAX_OFFICE_COMPRESSION_RATIO = 1000


def sanitize_upload_filename(filename: str | None) -> str:
    """Keep a safe display name; never preserve client-supplied path components."""
    raw = (filename or "").replace("\\", "/")
    name = PurePosixPath(raw).name
    name = "".join(char for char in name if ord(char) >= 32 and ord(char) != 127)
    name = name.strip().strip(".")
    if not name:
        raise HTTPException(status_code=400, detail="A valid filename is required.")

    suffix = PurePosixPath(name).suffix
    if len(name) > 255:
        stem = name[:-len(suffix)] if suffix else name
        name = stem[: max(1, 255 - len(suffix))] + suffix
    return name


def _validate_office_archive(content: bytes, *, required_member: str, filename: str) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > _MAX_OFFICE_ZIP_ENTRIES:
                raise HTTPException(
                    status_code=413,
                    detail=f"Office document contains too many archive entries: {filename}",
                )

            total_unpacked = 0
            for entry in entries:
                if entry.flag_bits & 0x1:
                    raise HTTPException(
                        status_code=415,
                        detail=f"Encrypted Office documents are not supported: {filename}",
                    )
                total_unpacked += entry.file_size
                if entry.file_size > 0 and entry.file_size / max(entry.compress_size, 1) > _MAX_OFFICE_COMPRESSION_RATIO:
                    raise HTTPException(
                        status_code=413,
                        detail=f"Office document has an unsafe compression ratio: {filename}",
                    )
                if total_unpacked > _MAX_OFFICE_UNPACKED_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"Office document expands beyond the processing limit: {filename}",
                    )

            names = set(archive.namelist())
            if "[Content_Types].xml" not in names or required_member not in names:
                raise HTTPException(
                    status_code=415,
                    detail=f"File contents do not match the expected Office format: {filename}",
                )
    except zipfile.BadZipFile as exc:
        raise HTTPException(
            status_code=415,
            detail=f"File is not a valid Office document: {filename}",
        ) from exc


def validate_upload_content(
    filename: str | None,
    declared_content_type: str | None,
    content: bytes,
    max_upload_bytes: int,
) -> tuple[str, str]:
    """Validate the file signature/structure and return a safe name + canonical MIME type."""
    safe_name = sanitize_upload_filename(filename)
    suffix = PurePosixPath(safe_name).suffix.lower()
    expected_type = _EXPECTED_TYPES.get(suffix)
    if expected_type is None:
        raise HTTPException(status_code=415, detail=f"Unsupported file extension: {safe_name}")

    if not content:
        raise HTTPException(status_code=400, detail=f"Empty file: {safe_name}")
    if len(content) > max_upload_bytes:
        limit_mb = max(1, max_upload_bytes // (1024 * 1024))
        raise HTTPException(
            status_code=413,
            detail=f"File exceeds the configured {limit_mb} MB upload limit: {safe_name}",
        )

    declared = (declared_content_type or "application/octet-stream").split(";", 1)[0].strip().lower()
    if declared != "application/octet-stream" and declared not in _DECLARED_TYPE_ALIASES[suffix]:
        raise HTTPException(
            status_code=415,
            detail=f"Declared content type does not match the filename: {safe_name}",
        )

    if suffix == ".pdf":
        # PDF readers tolerate some leading bytes; the standard header should
        # still appear near the beginning of the file.
        if b"%PDF-" not in content[:1024]:
            raise HTTPException(status_code=415, detail=f"File contents are not a PDF: {safe_name}")
    elif suffix == ".docx":
        _validate_office_archive(
            content,
            required_member="word/document.xml",
            filename=safe_name,
        )
    elif suffix == ".xlsx":
        _validate_office_archive(
            content,
            required_member="xl/workbook.xml",
            filename=safe_name,
        )
    else:
        # Text-based formats must not contain binary NUL bytes. Decode with
        # replacement to retain compatibility with text exported by common
        # office applications that is not strictly UTF-8.
        decoded = content.decode("utf-8-sig", errors="replace")
        if "\x00" in decoded:
            raise HTTPException(
                status_code=415,
                detail=f"File contents are not valid text: {safe_name}",
            )
        if suffix in {".html", ".htm"} and not re.search(
            r"<(?:!doctype\s+html|html|head|body|div|p|table|span|section|article|a|h[1-6])\b",
            decoded[:8192],
            flags=re.IGNORECASE,
        ):
            raise HTTPException(
                status_code=415,
                detail=f"File contents do not look like HTML: {safe_name}",
            )

    return safe_name, expected_type
