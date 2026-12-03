"""Private object storage for generated and uploaded files (report-card PDFs, logos).

Keys always start with the tenant (`t/{tenant_id}/...`). Nothing is public: readers get
a signed URL that expires (`storage_url_ttl_s`, 15 minutes by default).

    store = get_storage()
    await store.put(key, pdf_bytes, "application/pdf")
    url = await store.url(key, filename="report.pdf")

`local` (development) writes under `storage_local_path` and signs `/files/{token}` links
with an HMAC, served by `local_file_response`. `s3` uses any S3-compatible bucket and
returns presigned URLs.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import mimetypes
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

from app.core.config import Settings, get_settings


class Storage(Protocol):
    async def put(self, key: str, data: bytes, content_type: str) -> None: ...

    async def get(self, key: str) -> bytes | None: ...

    async def url(self, key: str, *, filename: str | None = None, ttl_s: int | None = None) -> str: ...


def _check_key(key: str) -> str:
    if not key.startswith("t/") or ".." in key.split("/") or key.startswith("/"):
        raise ValueError(f"Invalid storage key {key!r}")
    return key


class LocalStorage:
    def __init__(self, settings: Settings) -> None:
        self.root = Path(settings.storage_local_path).resolve()
        self.secret = settings.jwt_secret.encode()
        self.ttl_s = settings.storage_url_ttl_s

    def _path(self, key: str) -> Path:
        path = (self.root / _check_key(key)).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError(f"Invalid storage key {key!r}")
        return path

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        path = self._path(key)

        def write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_bytes(data)
            tmp.replace(path)

        await asyncio.to_thread(write)

    async def get(self, key: str) -> bytes | None:
        path = self._path(key)
        return await asyncio.to_thread(lambda: path.read_bytes() if path.exists() else None)

    def _sign(self, payload: bytes) -> str:
        return base64.urlsafe_b64encode(hmac.new(self.secret, payload, hashlib.sha256).digest()[:18]).decode()

    async def url(self, key: str, *, filename: str | None = None, ttl_s: int | None = None) -> str:
        claims = {"k": _check_key(key), "e": int(time.time()) + (ttl_s or self.ttl_s), "f": filename}
        payload = base64.urlsafe_b64encode(json.dumps(claims, separators=(",", ":")).encode()).rstrip(b"=")
        return f"/files/{payload.decode()}.{self._sign(payload)}"

    def verify(self, token: str) -> dict[str, Any] | None:
        payload, _, signature = token.rpartition(".")
        if not payload or not hmac.compare_digest(self._sign(payload.encode()), signature):
            return None
        try:
            claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
            return claims if claims["e"] > time.time() else None
        except (ValueError, KeyError, TypeError):
            return None


class S3Storage:
    def __init__(self, settings: Settings) -> None:
        import boto3  # only needed when this backend is configured

        if not settings.storage_s3_bucket:
            raise RuntimeError("STORAGE_S3_BUCKET is required for the s3 storage backend")
        self.bucket = settings.storage_s3_bucket
        self.ttl_s = settings.storage_url_ttl_s
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.storage_s3_endpoint_url,
            region_name=settings.storage_s3_region,
            aws_access_key_id=settings.storage_s3_access_key,
            aws_secret_access_key=settings.storage_s3_secret_key,
        )

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        await asyncio.to_thread(
            self.client.put_object, Bucket=self.bucket, Key=_check_key(key), Body=data, ContentType=content_type
        )

    async def get(self, key: str) -> bytes | None:
        def read() -> bytes | None:
            try:
                return self.client.get_object(Bucket=self.bucket, Key=_check_key(key))["Body"].read()
            except self.client.exceptions.NoSuchKey:
                return None

        return await asyncio.to_thread(read)

    async def url(self, key: str, *, filename: str | None = None, ttl_s: int | None = None) -> str:
        params: dict[str, Any] = {"Bucket": self.bucket, "Key": _check_key(key)}
        if filename:
            params["ResponseContentDisposition"] = f'inline; filename="{filename}"'
        return await asyncio.to_thread(
            self.client.generate_presigned_url, "get_object", Params=params, ExpiresIn=ttl_s or self.ttl_s
        )


@lru_cache
def get_storage() -> Storage:
    settings = get_settings()
    if settings.storage_backend == "s3":
        return S3Storage(settings)
    if settings.storage_backend == "local":
        return LocalStorage(settings)
    raise RuntimeError(f"Unknown storage backend {settings.storage_backend!r}")


def content_type_for(key: str) -> str:
    return mimetypes.guess_type(key)[0] or "application/octet-stream"
