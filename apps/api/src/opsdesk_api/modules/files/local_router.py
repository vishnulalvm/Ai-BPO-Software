"""Uploads to and downloads from the local folder (``LocalStorage``), for development and tests.

These two addresses stand in for an object store's presigned URLs: whoever holds a token may do the one
thing it was signed for, until it runs out. No sign-in is looked at, as with a presigned URL. With a
bucket configured they answer 404.
"""

import asyncio
from pathlib import Path

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import FileResponse

from opsdesk_api.core.errors import AppError, NotFoundError

from .storage import BadTokenError, LocalStorage, disposition

router = APIRouter(include_in_schema=False)


class TooLargeError(AppError):
    status, code, title = 413, "too-large", "Too large"


def local(request: Request) -> LocalStorage:
    storage = request.app.state.storage
    if not isinstance(storage, LocalStorage):
        raise NotFoundError()
    return storage


EXPIRED = "This address is no longer valid. Go back to Opsdesk and try again."


@router.put("/storage/{token}", status_code=status.HTTP_204_NO_CONTENT)
async def upload(request: Request, token: str) -> Response:
    storage = local(request)
    try:
        claims = storage.verify(token, "put")
    except BadTokenError:
        raise NotFoundError(EXPIRED) from None
    size: int = claims["size"]
    path: Path = storage.path(claims["key"])
    part = path.with_name(f"{path.name}.part")
    await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
    written = 0
    try:
        with part.open("wb") as file:
            async for chunk in request.stream():
                written += len(chunk)
                if written > size:
                    raise TooLargeError("The upload is larger than the file that was announced.")
                await asyncio.to_thread(file.write, chunk)
        if written != size:
            raise AppError("The upload ended before the whole file had arrived.")
        await asyncio.to_thread(part.replace, path)
    finally:
        part.unlink(missing_ok=True)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/storage/{token}")
async def download(request: Request, token: str) -> FileResponse:
    storage = local(request)
    try:
        claims = storage.verify(token, "get")
    except BadTokenError:
        raise NotFoundError(EXPIRED) from None
    path = storage.path(claims["key"])
    if not path.is_file():
        raise NotFoundError("This file is no longer kept.")
    return FileResponse(
        path,
        media_type=claims["type"],
        headers={
            "Content-Disposition": disposition(claims["name"], inline=claims["inline"]),
            # The type above is the one to believe, and only the person's own browser may keep a copy.
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=300",
        },
    )
