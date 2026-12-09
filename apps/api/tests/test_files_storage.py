"""Where the bytes are kept: the local folder and its signed addresses, a bucket, and the virus scanner."""

import asyncio
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import boto3
import pytest
from moto import mock_aws

from opsdesk_api.core.config import Settings
from opsdesk_api.modules.files.scanner import ClamAV, ScannerDownError, scanner_from
from opsdesk_api.modules.files.storage import (
    BadTokenError,
    LocalStorage,
    S3Storage,
    disposition,
    key_for,
    shown_as,
    storage_from,
    view_key,
)

COMPANY = UUID("01a259d6-03de-7987-ac68-bab7c0065674")
FILE = UUID("01a259d9-d4bd-7486-97ca-08935c4c9c86")
KEY = key_for(COMPANY, FILE, "INV 204.pdf", datetime(2026, 12, 9, tzinfo=UTC))


def test_a_key_says_whose_file_it_is_and_when_it_came() -> None:
    assert f"{COMPANY}/2026/12/{FILE}/INV-204.pdf" == KEY
    assert view_key(KEY) == f"{COMPANY}/2026/12/{FILE}/view.jpg"


def test_a_download_is_named_and_only_harmless_kinds_are_shown() -> None:
    assert disposition("बिल 204.pdf", inline=False) == (
        "attachment; filename=\"___ 204.pdf\"; filename*=UTF-8''%E0%A4%AC%E0%A4%BF%E0%A4%B2%20204.pdf"
    )
    assert disposition('a"b.pdf', inline=True).startswith('inline; filename="a_b.pdf"')
    assert shown_as("application/pdf", inline=True) == ("application/pdf", True)
    assert shown_as("image/jpeg", inline=True) == ("image/jpeg", True)
    # A page or a drawing with a script in it is never shown from Opsdesk's address.
    assert shown_as("text/plain", inline=True) == ("application/octet-stream", False)
    assert shown_as("application/pdf", inline=False) == ("application/octet-stream", False)


# The local folder


async def test_the_folder_keeps_reads_and_forgets(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path / "files")
    assert not (tmp_path / "files").exists()  # nothing is made until it is used

    assert await storage.size(KEY) is None
    await storage.put(KEY, b"%PDF-1.4", "application/pdf")
    await storage.put(view_key(KEY), b"jpeg", "image/jpeg")

    assert (await storage.size(KEY), await storage.read(KEY)) == (8, b"%PDF-1.4")
    async with storage.on_disk(KEY) as path:
        assert path.read_bytes() == b"%PDF-1.4"

    await storage.delete(KEY, view_key(KEY))
    await storage.delete(KEY)  # twice is fine
    assert await storage.size(KEY) is None
    assert list((tmp_path / "files").iterdir()) == []  # and the folders it made are gone


def test_a_key_cannot_leave_the_folder(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path / "files")
    for key in ("../outside.pdf", "/etc/passwd", "a/../../b", ""):
        with pytest.raises(ValueError, match="not a key"):
            storage.path(key)


async def test_an_address_is_good_for_one_thing_and_for_a_while(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage = LocalStorage(tmp_path / "files")
    ticket = await storage.ticket(KEY, size=8, media_type="application/pdf")
    link = await storage.link(KEY, name="INV 204.pdf", media_type="application/pdf", inline=True)
    put, get = ticket.url.rsplit("/", 1)[1], link.url.rsplit("/", 1)[1]

    assert ticket.headers == {"Content-Type": "application/pdf"}
    assert ticket.url.startswith("/api/v1/storage/")
    claims = storage.verify(put, "put")
    assert (claims["key"], claims["size"]) == (KEY, 8)
    shown = storage.verify(get, "get")
    assert (shown["key"], shown["name"], shown["type"], shown["inline"]) == (
        KEY,
        "INV 204.pdf",
        "application/pdf",
        True,
    )

    # An upload address does not download, a changed one is nobody's, and another folder's key signs nothing here.
    for token, op in ((put, "get"), (get, "put"), (put[:-2] + "xx", "put"), ("e30." + put.split(".")[1], "put")):
        with pytest.raises(BadTokenError):
            storage.verify(token, op)
    with pytest.raises(BadTokenError):
        LocalStorage(tmp_path / "other").verify(put, "put")
    # A second process on the same folder reads the same key.
    assert LocalStorage(tmp_path / "files").verify(put, "put")["key"] == KEY

    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 31 * 60)
    for token, op in ((put, "put"), (get, "get")):
        with pytest.raises(BadTokenError, match="expired"):
            storage.verify(token, op)


def test_a_damaged_key_file_is_said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".key").write_bytes(b"short")
    monkeypatch.setattr(time, "sleep", lambda seconds: None)

    with pytest.raises(RuntimeError, match="is damaged"):
        LocalStorage(tmp_path).sign(op="put")


# A bucket


@pytest.fixture
def bucket(monkeypatch: pytest.MonkeyPatch) -> Iterator[S3Storage]:
    """A bucket that exists in this process only."""
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")
    with mock_aws():
        boto3.client("s3", region_name="ap-south-1").create_bucket(
            Bucket="opsdesk-files", CreateBucketConfiguration={"LocationConstraint": "ap-south-1"}
        )
        yield S3Storage("opsdesk-files", region="ap-south-1")


async def test_the_bucket_keeps_reads_and_forgets(bucket: S3Storage) -> None:
    assert await bucket.size(KEY) is None

    await bucket.put(KEY, b"%PDF-1.4", "application/pdf")
    await bucket.put(view_key(KEY), b"jpeg", "image/jpeg")

    assert (await bucket.size(KEY), await bucket.read(KEY)) == (8, b"%PDF-1.4")
    async with bucket.on_disk(KEY) as path:
        assert path.read_bytes() == b"%PDF-1.4"
        folder = path.parent
    assert not folder.exists()  # the copy on this machine is gone with the block

    await bucket.delete(KEY, view_key(KEY))
    await bucket.delete(KEY)
    await bucket.delete()
    assert await bucket.size(KEY) is None


async def test_the_buckets_addresses_are_signed_for_one_file_of_one_size(bucket: S3Storage) -> None:
    ticket = await bucket.ticket(KEY, size=8, media_type="application/pdf")
    link = await bucket.link(KEY, name="INV 204.pdf", media_type="application/pdf", inline=False)

    assert ticket.headers == {"Content-Type": "application/pdf"}
    assert ticket.url.startswith("https://opsdesk-files.s3.ap-south-1.amazonaws.com/")
    assert "INV-204.pdf?" in ticket.url
    # The size and the type are signed: the store refuses any other body.
    assert "X-Amz-SignedHeaders=content-length%3Bcontent-type%3Bhost" in ticket.url
    assert "X-Amz-Expires=1800" in ticket.url
    assert "X-Amz-Expires=300" in link.url
    assert "response-content-type=application%2Foctet-stream" in link.url
    assert "response-content-disposition=attachment" in link.url
    assert 290 < (link.expires_at - datetime.now(UTC)).total_seconds() <= 300


def test_the_settings_say_where_files_are_kept(tmp_path: Path, bucket: S3Storage) -> None:
    local = storage_from(Settings(env="test", files_dir=tmp_path / "kept", _env_file=None))
    assert isinstance(local, LocalStorage)
    assert local.root == (tmp_path / "kept").resolve()

    remote = storage_from(
        Settings(
            env="test",
            files_bucket="opsdesk-files",
            files_region="ap-south-1",
            files_endpoint_url="https://objects.example.com",
            files_access_key="AKIA-test",
            files_secret_key="secret-test",
            _env_file=None,
        )
    )
    assert isinstance(remote, S3Storage)
    assert (remote.bucket, remote.client.meta.endpoint_url) == ("opsdesk-files", "https://objects.example.com")


# The scanner


@asynccontextmanager
async def clamd(answer: bytes | None) -> AsyncIterator[tuple[int, list[bytes]]]:
    """Stands in for ClamAV's daemon. It collects what it is sent and answers the same every time; with no
    answer it hangs up."""
    received: list[bytes] = []

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            assert await reader.readexactly(10) == b"zINSTREAM\0"
            body = b""
            while size := int.from_bytes(await reader.readexactly(4), "big"):
                body += await reader.readexactly(size)
            received.append(body)
            if answer is not None:
                writer.write(answer + b"\0")
                await writer.drain()
        finally:
            writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    try:
        yield server.sockets[0].getsockname()[1], received
    finally:
        server.close()
        await server.wait_closed()


async def test_the_scanner_is_sent_the_file_and_says_what_it_found(tmp_path: Path) -> None:
    path = tmp_path / "upload"
    path.write_bytes(b"x" * 150_000)  # more than one piece

    async with clamd(b"stream: OK") as (port, received):
        assert await ClamAV("127.0.0.1", port).scan(path) is None
        assert received == [b"x" * 150_000]
    async with clamd(b"stream: Win.Test.EICAR_HDB-1 FOUND") as (port, _):
        assert await ClamAV("127.0.0.1", port).scan(path) == "Win.Test.EICAR_HDB-1"


async def test_a_scanner_that_gives_no_verdict_lets_nothing_through(tmp_path: Path) -> None:
    path = tmp_path / "upload"
    path.write_bytes(b"x")

    async with clamd(b"INSTREAM size limit exceeded. ERROR") as (port, _):
        with pytest.raises(ScannerDownError, match="size limit exceeded"):
            await ClamAV("127.0.0.1", port).scan(path)
    async with clamd(None) as (port, _):
        with pytest.raises(ScannerDownError):
            await ClamAV("127.0.0.1", port).scan(path)
    with pytest.raises(ScannerDownError):  # nobody listens there any more
        await ClamAV("127.0.0.1", port, seconds=2).scan(path)


def test_the_scanner_is_a_setting() -> None:
    assert scanner_from(Settings(env="test", _env_file=None)) is None
    scanner = scanner_from(Settings(env="test", clamav_address="clamav.internal:3310", _env_file=None))
    assert isinstance(scanner, ClamAV)
    assert (scanner.host, scanner.port) == ("clamav.internal", 3310)
