import hashlib
from pathlib import Path
from uuid import uuid4

import boto3
from botocore.client import Config
from botocore.exceptions import ClientError

from app.core.config import settings


def _client():
    return boto3.client(
        "s3", endpoint_url=settings.s3_endpoint_url,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key,
        region_name=settings.s3_region,
        config=Config(signature_version="s3v4"),
    )


def ensure_bucket() -> None:
    client = _client()
    try:
        client.head_bucket(Bucket=settings.s3_bucket)
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code not in {"404", "NoSuchBucket", "NotFound"}:
            raise
        client.create_bucket(Bucket=settings.s3_bucket)


def store_upload(filename: str, content: bytes) -> tuple[str, str]:
    suffix = Path(filename).suffix.lower()[:12]
    key = f"originals/{uuid4().hex}{suffix}"
    checksum = hashlib.sha256(content).hexdigest()
    _client().put_object(Bucket=settings.s3_bucket, Key=key, Body=content)
    return key, checksum


def get_object_bytes(key: str) -> bytes:
    response = _client().get_object(Bucket=settings.s3_bucket, Key=key)
    return response["Body"].read()


def put_text_object(key: str, content: str) -> None:
    _client().put_object(Bucket=settings.s3_bucket, Key=key, Body=content.encode("utf-8"), ContentType="text/plain; charset=utf-8")


def delete_object(key: str) -> None:
    _client().delete_object(Bucket=settings.s3_bucket, Key=key)
