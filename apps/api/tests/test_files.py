"""Files over HTTP: uploading, the check, opening, attaching to tasks, and what is no longer kept."""

import asyncio
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.engine.dispatcher import Dispatcher
from opsdesk_api.engine.messages import TASK_QUEUE
from opsdesk_api.modules.files import service as files_service
from opsdesk_api.modules.files.janitor import FileJanitor
from opsdesk_api.modules.files.models import Attachment, File
from opsdesk_api.modules.files.reader import CheckFailedError
from opsdesk_api.modules.files.scanner import ScannerDownError
from opsdesk_api.modules.files.service import Intake
from opsdesk_api.modules.files.storage import LocalStorage, view_key
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.tasks import service as tasks_service

from .conftest import Member, add_member
from .files import image, invoice_pdf, locked_pdf, start, upload
from .test_task_writes import agent_named

pytestmark = pytest.mark.usefixtures("clean_database")


@pytest.fixture
async def omar(demo: Member, admin_db: Database) -> Member:
    await add_member(admin_db, demo.company_id, "omar@example.com", Role.OPERATOR)
    return demo.as_("omar")


@pytest.fixture
async def vera(demo: Member, admin_db: Database) -> Member:
    await add_member(admin_db, demo.company_id, "vera@example.com", Role.VIEWER)
    return demo.as_("vera")


async def row(db: Database, file_id: str, *columns: Any) -> Any:
    async with db.session() as session:
        return (await session.execute(sa.select(*columns).where(File.id == UUID(file_id)))).one_or_none()


async def new_task(member: Member, **more: Any) -> dict[str, Any]:
    accounts = await agent_named(member, "Accounts Agent")
    task: dict[str, Any] = await member.post(
        "/tasks", {"title": "Post the invoice", "agentId": accounts["id"]} | more, 201
    )
    return task


async def fetched(member: Member, file_id: str, *, view: bool) -> Any:
    link = await member.get(f"/files/{file_id}/link", view=str(view).lower())
    return await member.client.get(link["url"])  # no sign-in: the address is the permission


# Uploading


async def test_a_file_is_uploaded_checked_and_opened(demo: Member, admin_db: Database) -> None:
    data = invoice_pdf()

    started = await demo.post("/files", {"name": "C:\\Invoices\\INV 204.pdf", "size": len(data)}, expect=201)

    file, ticket = started["file"], started["upload"]
    assert file == {
        "id": file["id"],
        "name": "INV 204.pdf",
        "size": len(data),
        "status": "uploading",
        "kind": None,
        "pages": None,
        "problem": None,
        "createdAt": file["createdAt"],
        "made": False,
        "agentId": None,
    }
    assert ticket["url"].startswith("http://test/api/v1/storage/")
    assert ticket["headers"] == {"Content-Type": "application/pdf"}

    assert (await demo.client.put(ticket["url"], content=data, headers=ticket["headers"])).status_code == 204
    ready = await demo.post(f"/files/{file['id']}/complete")

    assert ready == file | {"status": "ready", "kind": "pdf", "pages": 1}
    assert await demo.post(f"/files/{file['id']}/complete") == ready  # asked twice, answered the same
    kept = await row(admin_db, file["id"], File.text, File.sha256, File.scanned, File.media_type, File.has_view)
    assert "Invoice No: SBT/2041" in kept.text
    assert (len(kept.sha256), kept.scanned, kept.media_type, kept.has_view) == (64, False, "application/pdf", False)

    shown = await fetched(demo, file["id"], view=True)
    assert (shown.status_code, shown.content) == (200, data)
    assert shown.headers["content-type"] == "application/pdf"
    assert shown.headers["content-disposition"].startswith('inline; filename="INV 204.pdf"')
    assert shown.headers["x-content-type-options"] == "nosniff"
    assert shown.headers["cache-control"] == "private, max-age=300"
    saved = await fetched(demo, file["id"], view=False)
    assert (saved.content, saved.headers["content-type"]) == (data, "application/octet-stream")
    assert saved.headers["content-disposition"].startswith("attachment;")


async def test_an_image_is_shown_as_its_jpeg_and_downloaded_as_it_came(demo: Member, admin_db: Database) -> None:
    data = image("PNG")

    file = await upload(demo, "receipt.png", data)

    assert (file["status"], file["kind"], file["pages"]) == ("ready", "image", 1)
    assert (await row(admin_db, file["id"], File.has_view)).has_view is True
    shown = await fetched(demo, file["id"], view=True)
    assert shown.content[:3] == b"\xff\xd8\xff"
    assert shown.headers["content-type"] == "image/jpeg"
    assert shown.headers["content-disposition"].startswith('inline; filename="receipt.jpg"')
    saved = await fetched(demo, file["id"], view=False)
    assert (saved.content, saved.headers["content-type"]) == (data, "application/octet-stream")
    assert 'filename="receipt.png"' in saved.headers["content-disposition"]


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        ({"name": "setup.exe", "size": 10}, "Opsdesk cannot read .exe files. Attach a PDF, JPG, PNG, HEIC, WebP, "),
        ({"name": "invoice", "size": 10}, "Opsdesk cannot read files without an ending such as .pdf."),
        ({"name": " . ", "size": 10}, "Give the file a name."),
        (
            {"name": "ledger.xlsx", "size": 25 * 1024 * 1024 + 1},
            "“ledger.xlsx” is 26.2 MB. The largest file you can attach is 25 MB.",
        ),
    ],
)
async def test_a_file_opsdesk_does_not_take_is_refused_before_it_is_sent(
    demo: Member, body: dict[str, Any], detail: str
) -> None:
    problem = await demo.post("/files", body, expect=422)

    assert problem["type"] == "/problems/invalid"
    assert problem["detail"].startswith(detail)


async def test_a_file_needs_a_name_and_a_size(demo: Member) -> None:
    for body in (
        {"name": "", "size": 1},
        {"name": "a.pdf", "size": 0},
        {"name": "a.pdf"},
        {"name": "a.pdf", "size": "x"},
    ):
        await demo.post("/files", body, expect=422)


async def test_the_upload_address_takes_exactly_the_file_that_was_announced(demo: Member, app: FastAPI) -> None:
    data = invoice_pdf()
    started = await demo.post("/files", {"name": "invoice.pdf", "size": len(data)}, expect=201)
    url, key = started["upload"]["url"], started["file"]["id"]
    storage: LocalStorage = app.state.storage

    larger = await demo.client.put(url, content=data + b"more")
    assert (larger.status_code, larger.json()["type"]) == (413, "/problems/too-large")
    shorter = await demo.client.put(url, content=data[:100])
    assert (shorter.status_code, shorter.json()["detail"]) == (
        400,
        "The upload ended before the whole file had arrived.",
    )
    changed = await demo.client.put(url[:-3] + "abc", content=data)
    assert changed.status_code == 404
    assert changed.json()["detail"] == "This address is no longer valid. Go back to Opsdesk and try again."
    # Nothing half-written is left behind, and nothing arrived.
    assert not [path for path in storage.root.rglob("*") if path.is_file() and path.name != ".key"]
    arrived = await demo.post(f"/files/{key}/complete", expect=409)
    assert arrived["detail"] == "“invoice.pdf” did not arrive. Attach it again."

    assert (await demo.client.put(url, content=data)).status_code == 204
    assert (await demo.post(f"/files/{key}/complete"))["status"] == "ready"
    # The address was for sending, not for fetching.
    assert (await demo.client.get(url)).status_code == 404


async def test_with_a_bucket_the_api_serves_no_files_itself(demo: Member, app: FastAPI) -> None:
    started = await start(demo, "invoice.pdf", invoice_pdf())
    app.state.storage = object()  # anything that is not the local folder

    assert (await demo.client.put(started["upload"]["url"], content=b"x")).status_code == 404
    assert (await demo.client.get(started["upload"]["url"])).status_code == 404


# The check


async def test_a_file_that_cannot_be_read_is_rejected_and_not_kept(
    demo: Member, app: FastAPI, admin_db: Database
) -> None:
    file = await upload(demo, "statement.pdf", locked_pdf())

    assert (file["status"], file["kind"]) == ("rejected", None)
    assert file["problem"] == (
        "“statement.pdf” is protected with a password. Remove the password, then attach it again."
    )
    kept = await row(admin_db, file["id"], File.storage_key, File.purged_at)
    assert kept.purged_at is not None
    assert await app.state.storage.size(kept.storage_key) is None
    # It cannot be opened or attached.
    opened = await demo.get(f"/files/{file['id']}/link", expect=409)
    assert opened["detail"] == "“statement.pdf” is not ready to be opened."
    task = await new_task(demo)
    refused = await demo.post(f"/tasks/{task['id']}/files", {"fileIds": [file["id"]]}, expect=422)
    assert refused["detail"] == file["problem"]  # the reason again, not a second riddle


async def test_a_file_that_arrived_in_part_is_rejected(demo: Member, app: FastAPI) -> None:
    data = invoice_pdf()
    started = await demo.post("/files", {"name": "invoice.pdf", "size": len(data)}, expect=201)
    storage: LocalStorage = app.state.storage
    token = started["upload"]["url"].rsplit("/", 1)[1]
    await storage.put(storage.verify(token, "put")["key"], data[:50], "application/pdf")  # as a store might keep it

    file = await demo.post(f"/files/{started['file']['id']}/complete")

    assert (file["status"], file["problem"]) == ("rejected", "“invoice.pdf” did not arrive whole. Attach it again.")


class Scanner:
    """Stands in for the virus scanner: it finds what it is told to find, or is away."""

    def __init__(self, finds: str | None = None, *, down: bool = False) -> None:
        self.finds, self.down = finds, down
        self.seen: list[bytes] = []

    async def scan(self, path: Path) -> str | None:
        if self.down:
            raise ScannerDownError("connection refused")
        self.seen.append(await asyncio.to_thread(path.read_bytes))
        return self.finds


def scan_with(app: FastAPI, scanner: Scanner) -> Scanner:
    app.state.intake = Intake(app.state.db, app.state.storage, scanner, check_seconds=30)
    return scanner


async def test_what_the_virus_scanner_stops_is_not_kept(demo: Member, app: FastAPI, admin_db: Database) -> None:
    scanner = scan_with(app, Scanner("Win.Test.EICAR_HDB-1"))

    file = await upload(demo, "offer.pdf")

    assert (file["status"], file["problem"]) == (
        "rejected",
        "“offer.pdf” was stopped by the virus scanner (Win.Test.EICAR_HDB-1). It was not kept.",
    )
    assert scanner.seen == [invoice_pdf()]
    kept = await row(admin_db, file["id"], File.scanned, File.storage_key)
    assert kept.scanned is True
    assert await app.state.storage.size(kept.storage_key) is None


async def test_a_file_waits_while_the_scanner_is_away(demo: Member, app: FastAPI, admin_db: Database) -> None:
    scanner = scan_with(app, Scanner(down=True))
    started = await start(demo, "offer.pdf", invoice_pdf())
    file_id = started["file"]["id"]

    problem = await demo.post(f"/files/{file_id}/complete", expect=503)

    assert problem["type"] == "/problems/unavailable"
    assert problem["detail"] == "“offer.pdf” could not be checked right now. Try again in a minute."
    # Nothing unscanned got through, and the upload stands.
    assert (await row(admin_db, file_id, File.status)).status == "uploading"
    scanner.down = False
    assert (await demo.post(f"/files/{file_id}/complete"))["status"] == "ready"
    assert (await row(admin_db, file_id, File.scanned)).scanned is True


async def test_a_check_that_could_not_run_is_asked_for_again(
    demo: Member, admin_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = await start(demo, "offer.pdf", invoice_pdf())
    file_id = started["file"]["id"]

    async def broken(*args: Any, **more: Any) -> Any:
        raise CheckFailedError("the reader did not start")

    with monkeypatch.context() as patch:
        patch.setattr(files_service, "read_apart", broken)
        await demo.post(f"/files/{file_id}/complete", expect=503)
    assert (await row(admin_db, file_id, File.status)).status == "uploading"

    assert (await demo.post(f"/files/{file_id}/complete"))["status"] == "ready"


async def test_one_check_at_a_time_and_a_lost_one_is_done_again(demo: Member, admin_db: Database) -> None:
    started = await start(demo, "offer.pdf", invoice_pdf())
    file_id = started["file"]["id"]

    async def checking_since(seconds: float) -> None:
        async with admin_db.session() as session:
            await session.execute(
                sa.update(File)
                .where(File.id == UUID(file_id))
                .values(status="checking", checking_since=utcnow() - timedelta(seconds=seconds))
            )

    await checking_since(5)
    busy = await demo.post(f"/files/{file_id}/complete", expect=409)
    assert busy["detail"] == "“offer.pdf” is being checked right now."

    await checking_since(600)  # the process that checked it is gone
    assert (await demo.post(f"/files/{file_id}/complete"))["status"] == "ready"


# Who may


async def test_adding_files_needs_a_role_that_works_with_tasks(demo: Member, vera: Member) -> None:
    file = await upload(demo, "invoice.pdf")
    task = await new_task(demo, files=[file["id"]])

    for method, path, body in (
        ("POST", "/files", {"name": "a.pdf", "size": 1}),
        ("POST", f"/files/{file['id']}/complete", None),
        ("DELETE", f"/files/{file['id']}", None),
        ("POST", f"/tasks/{task['id']}/files", {"fileIds": [file["id"]]}),
        ("DELETE", f"/tasks/{task['id']}/files/{file['id']}", None),
    ):
        assert (await vera.send(method, path, 403, json=body))["type"] == "/problems/forbidden"
    # Reading is another matter: a viewer opens what is on a task.
    assert (await fetched(vera, file["id"], view=True)).status_code == 200


async def test_a_file_is_its_uploaders_until_it_is_on_a_task(demo: Member, omar: Member) -> None:
    file = await upload(demo, "invoice.pdf")
    started = await start(demo, "second.pdf", invoice_pdf())
    task = await new_task(omar)

    await omar.get(f"/files/{file['id']}/link", expect=404)
    await omar.post(f"/files/{started['file']['id']}/complete", expect=404)
    refused = await omar.post(f"/tasks/{task['id']}/files", {"fileIds": [file["id"]]}, expect=422)
    assert refused["detail"] == "A file you attached no longer exists. Attach it again."
    await omar.delete(f"/files/{file['id']}")  # not theirs: nothing happens
    assert (await fetched(demo, file["id"], view=True)).status_code == 200

    mine = await new_task(demo, files=[file["id"]])
    assert [one["name"] for one in (await omar.get(f"/tasks/{mine['id']}"))["files"]] == ["invoice.pdf"]
    assert (await fetched(omar, file["id"], view=False)).status_code == 200


async def test_a_file_in_a_chat_is_for_the_person_whose_chat_it_is(demo: Member, omar: Member) -> None:
    file = await upload(demo, "payslip.pdf")
    accounts = await agent_named(demo, "Accounts Agent")
    await demo.post("/chats", {"text": "Is this right?", "agentIds": [accounts["id"]], "files": [file["id"]]}, 201)

    await omar.get(f"/files/{file['id']}/link", expect=404)
    assert (await fetched(demo, file["id"], view=True)).status_code == 200


async def test_another_companys_file_is_not_there(demo: Member, acme: Member) -> None:
    file = await upload(demo, "invoice.pdf")

    await acme.get(f"/files/{file['id']}/link", expect=404)
    await acme.post(f"/files/{file['id']}/complete", expect=404)


async def test_a_file_can_be_taken_back_until_it_is_attached(demo: Member, admin_db: Database) -> None:
    spare, used = await upload(demo, "spare.pdf"), await upload(demo, "used.pdf")
    task = await new_task(demo, files=[used["id"]])

    await demo.delete(f"/files/{spare['id']}")
    await demo.delete(f"/files/{spare['id']}")  # twice is fine

    assert (await row(admin_db, spare["id"], File.status)).status == "removed"
    gone = await demo.get(f"/files/{spare['id']}/link", expect=409)
    assert gone["detail"] == "“spare.pdf” is no longer kept."
    refused = await demo.post(f"/tasks/{task['id']}/files", {"fileIds": [spare["id"]]}, expect=422)
    assert refused["detail"] == "“spare.pdf” is no longer kept. Attach it again."
    attached = await demo.send("DELETE", f"/files/{used['id']}", 409)
    assert attached["detail"] == "“used.pdf” is attached to a task, a message or an agent. Remove it there."


# On a task


async def test_files_are_put_on_a_task_and_taken_off(demo: Member, admin_db: Database) -> None:
    first, second, third = [await upload(demo, name) for name in ("invoice.pdf", "po.pdf", "note.pdf")]
    task = await new_task(demo, files=[first["id"]])
    assert (task["files"], task["source"]["document"]) == ([first], "invoice.pdf")

    more = await demo.post(f"/tasks/{task['id']}/files", {"fileIds": [second["id"], first["id"], third["id"]]})

    assert more["files"] == [first, second, third]  # one that is on the task already stays where it is
    assert more["events"][-1]["message"] == "Asha attached “po.pdf”, “note.pdf”"
    activity = (await demo.get("/activity"))["items"][0]
    assert activity["message"] == "Files attached to “Post the invoice”: “po.pdf”, “note.pdf”"

    less = await demo.send("DELETE", f"/tasks/{task['id']}/files/{second['id']}", 200)

    assert less["files"] == [first, third]
    assert less["events"][-1]["message"] == "Asha removed “po.pdf”"
    assert (await row(admin_db, second["id"], File.status)).status == "removed"  # it was on nothing else
    await demo.send("DELETE", f"/tasks/{task['id']}/files/{second['id']}", 404)


async def test_a_task_that_is_over_takes_no_more_files_but_lets_one_go(demo: Member) -> None:
    file = await upload(demo, "invoice.pdf")
    task = await new_task(demo, files=[file["id"]])
    await demo.post(f"/tasks/{task['id']}/actions", {"action": "cancel"})
    late = await upload(demo, "late.pdf")

    refused = await demo.post(f"/tasks/{task['id']}/files", {"fileIds": [late["id"]]}, expect=409)

    assert refused["detail"] == f"“{task['title']}” is cancelled. A task that is over takes no more files."
    # One that was attached by mistake can still be taken off.
    left = await demo.send("DELETE", f"/tasks/{task['id']}/files/{file['id']}", 200)
    assert left["files"] == []


async def test_a_file_that_is_also_elsewhere_stays_when_it_leaves_a_task(demo: Member, admin_db: Database) -> None:
    file = await upload(demo, "invoice.pdf")
    one, two = await new_task(demo, files=[file["id"]]), await new_task(demo, files=[file["id"]])

    await demo.send("DELETE", f"/tasks/{one['id']}/files/{file['id']}", 200)

    assert (await row(admin_db, file["id"], File.status)).status == "ready"
    assert (await demo.get(f"/tasks/{two['id']}"))["files"] == [file]


async def test_a_task_holds_only_so_many_files(demo: Member, monkeypatch: pytest.MonkeyPatch) -> None:
    files = [await upload(demo, f"page-{number}.pdf") for number in range(3)]
    task = await new_task(demo, files=[files[0]["id"]])
    monkeypatch.setattr(tasks_service, "TASK_FILES_MAX", 2)

    problem = await demo.post(f"/tasks/{task['id']}/files", {"fileIds": [files[1]["id"], files[2]["id"]]}, expect=422)

    assert problem["detail"] == "A task holds at most 2 files."
    await demo.post(f"/tasks/{task['id']}/files", {"fileIds": []}, expect=422)
    await demo.post(f"/tasks/{task['id']}/files", {"fileIds": [files[0]["id"]] * 11}, expect=422)
    many = await demo.post(
        "/tasks", {"title": "x", "agentId": task["agentId"], "files": [str(UUID(int=n)) for n in range(11)]}, 422
    )
    assert many["type"] == "/problems/validation-error"


# No longer kept


async def age(db: Database, file_id: str, days: float) -> None:
    async with db.session() as session:
        await session.execute(
            sa.update(File).where(File.id == UUID(file_id)).values(created_at=utcnow() - timedelta(days=days))
        )


async def test_what_was_taken_back_or_left_lying_is_tidied_away(
    demo: Member, app: FastAPI, admin_db: Database, app_db: Database
) -> None:
    storage: LocalStorage = app.state.storage
    janitor = FileJanitor(app_db, storage)
    taken_back = await upload(demo, "spare.pdf")
    left = await upload(demo, "forgotten.png", image("PNG"))
    never_sent = (await demo.post("/files", {"name": "never.pdf", "size": 10}, expect=201))["file"]
    fresh = await upload(demo, "fresh.pdf")
    used = await upload(demo, "used.pdf")
    await new_task(demo, files=[used["id"]])
    keys = {file["id"]: (await row(admin_db, file["id"], File.storage_key)).storage_key for file in (taken_back, left)}
    await demo.delete(f"/files/{taken_back['id']}")
    for file in (left, never_sent, used):
        await age(admin_db, file["id"], 2)
    assert await storage.size(view_key(keys[left["id"]])) is not None

    assert await janitor.tidy() == 3
    assert await janitor.tidy() == 0

    for file in (taken_back, left, never_sent):
        assert await row(admin_db, file["id"], File.id) is None
    for key in keys.values():
        assert await storage.size(key) is None
        assert await storage.size(view_key(key)) is None
    # A day-old file that is in use stays, and so does a new one nobody attached yet.
    assert [(await row(admin_db, file["id"], File.status)).status for file in (fresh, used)] == ["ready", "ready"]


async def test_a_company_can_say_how_long_files_are_kept(
    demo: Member, app: FastAPI, admin_db: Database, app_db: Database
) -> None:
    settings = await demo.get("/settings")
    assert settings["fileRetentionDays"] is None
    for days in (29, 3651, 0):
        await demo.patch("/settings", {"version": settings["version"], "fileRetentionDays": days}, expect=422)
    settings = await demo.patch("/settings", {"version": settings["version"], "fileRetentionDays": 90})
    assert settings["fileRetentionDays"] == 90
    # Another edit leaves it alone; null means "until somebody removes them".
    settings = await demo.patch("/settings", {"version": settings["version"], "notifications": {"dailyDigest": False}})
    assert settings["fileRetentionDays"] == 90

    old, new = await upload(demo, "last-year.pdf"), await upload(demo, "this-week.pdf")
    task = await new_task(demo, files=[old["id"], new["id"]])
    await age(admin_db, old["id"], 91)
    await age(admin_db, new["id"], 89)
    key = (await row(admin_db, old["id"], File.storage_key)).storage_key

    assert await FileJanitor(app_db, app.state.storage).tidy() == 1

    # The bytes and the text are gone. The name stays where the file was shown.
    assert await app.state.storage.size(key) is None
    kept = await row(admin_db, old["id"], File.status, File.text, File.purged_at)
    assert (kept.status, kept.text) == ("removed", None)
    assert kept.purged_at is not None
    shown = (await demo.get(f"/tasks/{task['id']}"))["files"]
    assert [(file["name"], file["status"]) for file in shown] == [
        ("last-year.pdf", "removed"),
        ("this-week.pdf", "ready"),
    ]
    assert (await demo.get(f"/files/{old['id']}/link", expect=409))["detail"] == "“last-year.pdf” is no longer kept."

    # Taken off the task, nothing shows it any more: the row goes with the next round.
    await demo.send("DELETE", f"/tasks/{task['id']}/files/{old['id']}", 200)
    assert await FileJanitor(app_db, app.state.storage).tidy() == 1
    assert await row(admin_db, old["id"], File.id) is None

    settings = await demo.patch("/settings", {"version": settings["version"], "fileRetentionDays": None})
    assert settings["fileRetentionDays"] is None
    await age(admin_db, new["id"], 4000)
    assert await FileJanitor(app_db, app.state.storage).tidy() == 0


async def test_a_deleted_task_takes_its_attachments_with_it(
    demo: Member, app: FastAPI, admin_db: Database, app_db: Database
) -> None:
    file = await upload(demo, "invoice.pdf")
    task = await new_task(demo, files=[file["id"]])
    async with admin_db.session() as session:
        await session.execute(sa.text("DELETE FROM tasks WHERE id = :id"), {"id": task["id"]})
        assert await session.scalar(sa.select(sa.func.count()).select_from(Attachment)) == 0
    await age(admin_db, file["id"], 2)

    assert await FileJanitor(app_db, app.state.storage).tidy() == 1
    assert await row(admin_db, file["id"], File.id) is None


async def test_the_worker_tidies_and_goes_on_when_storage_does_not_answer(app_db: Database, dsn: str) -> None:
    class Janitor:
        def __init__(self) -> None:
            self.fails = True

        async def tidy(self) -> int:
            if self.fails:
                raise OSError("the bucket did not answer")
            return 4

    janitor = Janitor()
    dispatcher = Dispatcher(app_db, dsn, None, task_queue=TASK_QUEUE, janitor=janitor)  # type: ignore[arg-type]

    assert await dispatcher.tidy() == 0
    janitor.fails = False
    assert await dispatcher.tidy() == 4
