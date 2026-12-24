from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status

from opsdesk_api.core.config import Settings
from opsdesk_api.deps import CompanyContextDep, SessionDep, require
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission

from .schemas import FileLink, FileOut, FilePreview, FileStart, FileStarted, UploadOut
from .service import FileService, Intake

router = APIRouter(tags=["files"])

AddsFiles = Annotated[CompanyContext, Depends(require(Permission.FILES_ADD))]


def file_service(request: Request, session: SessionDep, context: CompanyContextDep) -> FileService:
    settings: Settings = request.app.state.settings
    return FileService(session, context, request.app.state.storage, max_bytes=settings.files_max_bytes)


Files = Annotated[FileService, Depends(file_service)]


def absolute(request: Request, url: str) -> str:
    """Storage in a local folder hands out paths of this API. The browser needs the whole address."""
    return f"{str(request.base_url).rstrip('/')}{url}" if url.startswith("/") else url


@router.post("/files", status_code=status.HTTP_201_CREATED)
async def start_file(request: Request, body: FileStart, context: AddsFiles, files: Files) -> FileStarted:
    """Reserve a place for a file you are about to upload. Send its bytes to ``upload.url`` with PUT and
    ``upload.headers``, then call ``POST /files/{id}/complete``. 422 when Opsdesk does not take this kind of
    file or it is too large."""
    file, ticket = await files.start(body.name, body.size)
    return FileStarted(
        file=FileOut.model_validate(file), upload=UploadOut(url=absolute(request, ticket.url), headers=ticket.headers)
    )


@router.post("/files/{file_id}/complete")
async def complete_file(request: Request, file_id: UUID, context: AddsFiles, session: SessionDep) -> FileOut:
    """Say that the upload is done. The file is checked while you wait (usually a second or two) and comes
    back ``ready``, or ``rejected`` with the reason in ``problem``. 409 when nothing arrived; 503 when the
    check could not run, in which case call again."""
    # The request's own session did its work (who is asking). Give its connection back: the check takes a while.
    await session.commit()
    await session.close()
    intake: Intake = request.app.state.intake
    return FileOut.model_validate(await intake.complete(context.company_id, context.user.id, file_id))


@router.get("/files/{file_id}/link")
async def file_link(
    request: Request,
    file_id: UUID,
    files: Files,
    view: Annotated[
        bool, Query(description="true: to look at in the browser (PDFs and images). false: a download.")
    ] = False,
) -> FileLink:
    """An address the file can be fetched from for the next few minutes, without a sign-in. You may open a
    file you uploaded, a file on a task, and a file in a chat of yours."""
    link = await files.link(file_id, view=view)
    return FileLink(url=absolute(request, link.url), expires_at=link.expires_at)


@router.get("/files/{file_id}/preview")
async def file_preview(request: Request, file_id: UUID, session: SessionDep, files: Files) -> FilePreview:
    """What a workbook, a CSV file, a Word document, a text file or an email holds, to be shown on a screen.
    You may look at the files you may open. 409 when the file is not ready or no longer kept; 422
    ``no-preview`` for a PDF or an image, which a browser shows itself."""
    file = await files.openable(file_id)
    session.expunge(file)
    # Opening the file takes a moment. The connection goes back first.
    await session.commit()
    await session.close()
    intake: Intake = request.app.state.intake
    return FilePreview.model_validate(await intake.preview(file))


@router.delete("/files/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
async def discard_file(file_id: UUID, context: AddsFiles, files: Files) -> Response:
    """Take back a file you uploaded and did not attach. 409 when it is attached: remove it from the task."""
    await files.discard(file_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
