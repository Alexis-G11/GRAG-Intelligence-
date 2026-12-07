import hashlib
from pathlib import Path
from uuid import UUID, uuid4

from supabase import Client, create_client

from app.core.config import settings


def _client() -> Client:
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be configured")
    return create_client(settings.supabase_url, settings.supabase_service_role_key)


def ensure_bucket() -> None:
    client = _client()
    buckets = client.storage.list_buckets()
    bucket = next(
        (
            item for item in buckets
            if (item.get("name") if isinstance(item, dict) else getattr(item, "name", None))
            == settings.supabase_storage_bucket
        ),
        None,
    )
    if bucket is None:
        client.storage.create_bucket(
            settings.supabase_storage_bucket,
            options={"public": False, "file_size_limit": "30MB"},
        )
        return
    is_public = bucket.get("public") if isinstance(bucket, dict) else getattr(bucket, "public", None)
    if is_public is True:
        raise RuntimeError(
            f"Storage bucket '{settings.supabase_storage_bucket}' must be private"
        )


def store_upload(organisation_id: UUID, filename: str, content: bytes) -> tuple[str, str]:
    suffix = Path(filename).suffix.lower()[:12]
    key = f"organisations/{organisation_id}/originals/{uuid4().hex}{suffix}"
    checksum = hashlib.sha256(content).hexdigest()
    _client().storage.from_(settings.supabase_storage_bucket).upload(
        path=key,
        file=content,
        file_options={"content-type": "application/octet-stream", "upsert": "false"},
    )
    return key, checksum


def get_object_bytes(key: str) -> bytes:
    return _client().storage.from_(settings.supabase_storage_bucket).download(key)


def put_text_object(key: str, content: str) -> None:
    _client().storage.from_(settings.supabase_storage_bucket).upload(
        path=key,
        file=content.encode("utf-8"),
        file_options={"content-type": "text/plain; charset=utf-8", "upsert": "true"},
    )


def delete_object(key: str) -> None:
    _client().storage.from_(settings.supabase_storage_bucket).remove([key])
