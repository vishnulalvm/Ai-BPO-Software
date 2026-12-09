"""Where the bytes of files are kept.

Two backends behind one interface (``Storage``):

- ``LocalStorage``: a folder on this machine. For development and tests, where no object store runs.
- ``S3Storage``: a bucket of any S3-compatible store (AWS S3, Cloudflare R2). For deployments.

Either way the browser sends a file straight to the address on its ``Ticket`` and fetches it from a
``Link`` that works for a few minutes: the bytes of a file never pass through a JSON endpoint of the API,
and nobody without the link can read them. For S3 both are presigned URLs. For the local folder both lead
to the API itself (``local_router``), with a token signed by a key that lies in the folder.

A key names one object: ``<company>/<year>/<month>/<file id>/<name>``. Keys are made here and nowhere else.
"""

import asyncio
import base64
import contextlib
import hashlib
import hmac
import json
import os
import secrets
import shutil
import tempfile
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import cached_property
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote
from uuid import UUID

from opsdesk_api.core.config import Settings

from .kinds import SHOWN_INLINE, safe_name

UPLOAD_MINUTES = 30
LINK_MINUTES = 5
VIEW_NAME = "view.jpg"


def key_for(company_id: UUID, file_id: UUID, name: str, at: datetime) -> str:
    return f"{company_id}/{at:%Y}/{at:%m}/{file_id}/{safe_name(name)}"


def view_key(key: str) -> str:
    """Where an image's JPEG for the models lies, next to the image itself."""
    return f"{key.rsplit('/', 1)[0]}/{VIEW_NAME}"


@dataclass(frozen=True)
class Ticket:
    """Where the browser sends a file's bytes: ``PUT url`` with these headers and the file as the body."""

    url: str
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Link:
    url: str
    expires_at: datetime


def disposition(name: str, *, inline: bool) -> str:
    plain = "".join(ch if ch.isascii() and (ch.isalnum() or ch in "-_. ") else "_" for ch in name) or "file"
    return f"{'inline' if inline else 'attachment'}; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"


def shown_as(media_type: str, *, inline: bool) -> tuple[str, bool]:
    """The type a file is served with, and whether the browser may show it: only kinds that cannot carry
    a page or a script are shown; everything else is a download of plain bytes."""
    if inline and media_type in SHOWN_INLINE:
        return media_type, True
    return "application/octet-stream", False


class Storage(Protocol):
    async def ticket(self, key: str, *, size: int, media_type: str) -> Ticket:
        """Where the browser uploads exactly ``size`` bytes for ``key``."""
        ...

    async def size(self, key: str) -> int | None:
        """How many bytes are stored under the key. None: nothing is."""
        ...

    def on_disk(self, key: str) -> contextlib.AbstractAsyncContextManager[Path]:
        """The object as a file on this machine, for as long as the block runs. Do not change it."""
        ...

    async def read(self, key: str) -> bytes: ...

    async def put(self, key: str, data: bytes, media_type: str) -> None: ...

    async def link(self, key: str, *, name: str, media_type: str, inline: bool) -> Link:
        """An address the file can be fetched from for a few minutes, as a download or shown in the browser."""
        ...

    async def delete(self, *keys: str) -> None:
        """Remove the objects. One that is not there is not an error."""
        ...


# The local folder


class BadTokenError(Exception):
    pass


class LocalStorage:
    """Files in a folder. The addresses it hands out are paths of this API (``/api/v1/storage/<token>``)."""

    PATH = "/api/v1/storage"

    def __init__(self, root: Path) -> None:
        # Nothing is created until the storage is used: a process that never touches a file leaves no folder.
        self.root = root.resolve()

    @cached_property
    def _key(self) -> bytes:
        """The key the tokens are signed with. It lies in the folder, so every process that shares the
        folder shares it, and it outlives a restart."""
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / ".key"
        with contextlib.suppress(FileExistsError):
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as file:
                file.write(secrets.token_bytes(32))
        for _ in range(50):  # another process may be writing it this instant
            key = path.read_bytes()
            if len(key) == 32:
                return key
            time.sleep(0.01)
        raise RuntimeError(f"The key file {path} is damaged. Delete it and start again.")

    def path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root) or path == self.root:
            raise ValueError("not a key of this storage")
        return path

    # Tokens

    def sign(self, **claims: Any) -> str:
        body = base64.urlsafe_b64encode(json.dumps(claims, separators=(",", ":")).encode()).rstrip(b"=")
        mark = base64.urlsafe_b64encode(hmac.new(self._key, body, hashlib.sha256).digest()).rstrip(b"=")
        return f"{body.decode()}.{mark.decode()}"

    def verify(self, token: str, op: str) -> dict[str, Any]:
        """The claims of a token this storage signed for ``op`` and that has not run out."""
        body, _, mark = token.partition(".")
        expected = base64.urlsafe_b64encode(hmac.new(self._key, body.encode(), hashlib.sha256).digest()).rstrip(b"=")
        if not hmac.compare_digest(expected, mark.encode()):
            raise BadTokenError("signature")
        try:
            claims: dict[str, Any] = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        except ValueError as error:  # pragma: no cover (a signed body is one we wrote)
            raise BadTokenError("body") from error
        if claims.get("op") != op or claims.get("exp", 0) < time.time():
            raise BadTokenError("expired")
        return claims

    # Storage

    async def ticket(self, key: str, *, size: int, media_type: str) -> Ticket:
        token = self.sign(op="put", key=key, size=size, exp=int(time.time()) + UPLOAD_MINUTES * 60)
        return Ticket(f"{self.PATH}/{token}", {"Content-Type": media_type})

    async def size(self, key: str) -> int | None:
        try:
            return self.path(key).stat().st_size
        except FileNotFoundError:
            return None

    @asynccontextmanager
    async def on_disk(self, key: str) -> AsyncIterator[Path]:
        yield self.path(key)

    async def read(self, key: str) -> bytes:
        return await asyncio.to_thread(self.path(key).read_bytes)

    async def put(self, key: str, data: bytes, media_type: str) -> None:
        path = self.path(key)

        def write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            part = path.with_name(f"{path.name}.part")
            part.write_bytes(data)
            part.replace(path)

        await asyncio.to_thread(write)

    async def link(self, key: str, *, name: str, media_type: str, inline: bool) -> Link:
        expires = datetime.now(UTC) + timedelta(minutes=LINK_MINUTES)
        served, shown = shown_as(media_type, inline=inline)
        token = self.sign(op="get", key=key, name=name, type=served, inline=shown, exp=int(expires.timestamp()))
        return Link(f"{self.PATH}/{token}", expires)

    async def delete(self, *keys: str) -> None:
        def remove() -> None:
            for key in keys:
                path = self.path(key)
                path.unlink(missing_ok=True)
                path.with_name(f"{path.name}.part").unlink(missing_ok=True)
                # The folders a key made, as far as they are empty now.
                for folder in path.parents:
                    if folder == self.root:
                        break
                    try:
                        folder.rmdir()
                    except OSError:
                        break

        await asyncio.to_thread(remove)


# A bucket


class S3Storage:
    """A bucket of an S3-compatible store. The SDK is not asynchronous: its calls run in threads."""

    def __init__(
        self,
        bucket: str,
        *,
        region: str | None = None,
        endpoint_url: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
    ) -> None:
        import boto3  # here, so a process that keeps files in a folder never loads it
        from botocore.config import Config

        self.bucket = bucket
        # At Amazon, the bucket's own address in its region: the address without a region answers a new
        # bucket with a redirect, which a browser's upload does not follow. Another store (an endpoint is
        # given) keeps the SDK's choice, the bucket as the first part of the path.
        self.client = boto3.client(
            "s3",
            region_name=region,
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            config=Config(
                signature_version="s3v4",
                retries={"max_attempts": 3, "mode": "standard"},
                s3=None if endpoint_url else {"addressing_style": "virtual"},
            ),
        )

    async def ticket(self, key: str, *, size: int, media_type: str) -> Ticket:
        # The length and the type are part of what is signed: the store refuses a body of another size.
        url = await asyncio.to_thread(
            self.client.generate_presigned_url,
            "put_object",
            Params={"Bucket": self.bucket, "Key": key, "ContentType": media_type, "ContentLength": size},
            ExpiresIn=UPLOAD_MINUTES * 60,
        )
        return Ticket(url, {"Content-Type": media_type})

    async def size(self, key: str) -> int | None:
        from botocore.exceptions import ClientError

        try:
            head = await asyncio.to_thread(self.client.head_object, Bucket=self.bucket, Key=key)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return None
            raise
        return int(head["ContentLength"])

    @asynccontextmanager
    async def on_disk(self, key: str) -> AsyncIterator[Path]:
        folder = Path(await asyncio.to_thread(tempfile.mkdtemp, prefix="opsdesk-file-"))
        try:
            path = folder / "file"
            await asyncio.to_thread(self.client.download_file, self.bucket, key, str(path))
            yield path
        finally:
            await asyncio.to_thread(shutil.rmtree, folder, True)

    async def read(self, key: str) -> bytes:
        def get() -> bytes:
            body: bytes = self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
            return body

        return await asyncio.to_thread(get)

    async def put(self, key: str, data: bytes, media_type: str) -> None:
        await asyncio.to_thread(self.client.put_object, Bucket=self.bucket, Key=key, Body=data, ContentType=media_type)

    async def link(self, key: str, *, name: str, media_type: str, inline: bool) -> Link:
        expires = datetime.now(UTC) + timedelta(minutes=LINK_MINUTES)
        served, shown = shown_as(media_type, inline=inline)
        url = await asyncio.to_thread(
            self.client.generate_presigned_url,
            "get_object",
            Params={
                "Bucket": self.bucket,
                "Key": key,
                "ResponseContentType": served,
                "ResponseContentDisposition": disposition(name, inline=shown),
            },
            ExpiresIn=LINK_MINUTES * 60,
        )
        return Link(url, expires)

    async def delete(self, *keys: str) -> None:
        if keys:
            await asyncio.to_thread(
                self.client.delete_objects,
                Bucket=self.bucket,
                Delete={"Objects": [{"Key": key} for key in keys], "Quiet": True},
            )


def storage_from(settings: Settings) -> Storage:
    if settings.files_bucket:
        return S3Storage(
            settings.files_bucket,
            region=settings.files_region,
            endpoint_url=settings.files_endpoint_url,
            access_key=settings.files_access_key.get_secret_value() if settings.files_access_key else None,
            secret_key=settings.files_secret_key.get_secret_value() if settings.files_secret_key else None,
        )
    return LocalStorage(settings.files_dir)
