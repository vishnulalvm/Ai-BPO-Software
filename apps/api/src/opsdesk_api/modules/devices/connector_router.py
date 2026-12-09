"""What Opsdesk Connector itself calls. No person is signed in here: a request carries the computer's
token, or a pairing code. These endpoints are not part of the web app's contract."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from opsdesk_api.core.errors import InvalidError, UnauthorizedError
from opsdesk_api.modules.files.keeper import NotKeptError

from .arrivals import Arrivals
from .schemas import CommandOut, PairIn, PairOut, PollIn, PollOut, ResultIn
from .service import Known, Office

router = APIRouter(prefix="/connector", tags=["connector"], include_in_schema=False)

_bearer = HTTPBearer(auto_error=False, description="The token the computer was given when it was paired.")


def office(request: Request) -> Office:
    found: Office = request.app.state.office
    return found


TheOffice = Annotated[Office, Depends(office)]


async def known(
    the_office: TheOffice, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
) -> Known:
    if credentials is None:
        raise UnauthorizedError("This computer is not paired with Opsdesk.")
    return await the_office.known(credentials.credentials)


Computer = Annotated[Known, Depends(known)]


@router.post("/pair")
async def pair(body: PairIn, the_office: TheOffice) -> PairOut:
    paired = await the_office.pair(code=body.code, name=body.name, version=body.version, platform=body.platform)
    return PairOut(token=paired.token, device_id=paired.device_id, name=paired.name, company=paired.company)


@router.post("/poll")
async def poll(body: PollIn, computer: Computer, the_office: TheOffice, request: Request) -> PollOut:
    """Ask for work and say how the computer is. The answer waits up to ``wait`` seconds for something to
    do, so the computer can ask again at once."""
    most = float(request.app.state.settings.device_poll_seconds)
    work = await the_office.poll(computer, body.health, wait=min(body.wait, most))
    return PollOut(commands=[CommandOut.model_validate(command) for command in work.commands], watch=list(work.watch))


@router.post("/commands/{command_id}/result", status_code=204)
async def result(command_id: UUID, body: ResultIn, computer: Computer, the_office: TheOffice) -> None:
    await the_office.answer(computer, command_id, ok=body.ok, result=body.result, error=body.error)


async def body_of(request: Request, name: str) -> bytes:
    """The bytes of a file the computer sends, and no more of them than a file may have."""
    most = int(request.app.state.settings.files_max_bytes)
    too_large = InvalidError(f"“{name}” is larger than {most // (1024 * 1024)} MB, the largest file Opsdesk keeps.")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > most:
        raise too_large
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > most:
            raise too_large
    return bytes(data)


@router.post("/commands/{command_id}/file")
async def fetched_file(
    command_id: UUID, request: Request, computer: Computer, the_office: TheOffice, name: str
) -> dict[str, object]:
    """The file a command asked the computer to fetch from a shared folder. The body is the file. It is
    checked like every upload; the command's answer is the file that was kept, or why it was not."""
    arrivals: Arrivals = request.app.state.arrivals
    data = await body_of(request, name)
    await the_office.expects(computer, command_id)
    try:
        file = await arrivals.keeper.bring(computer.company_id, name, data)
    except NotKeptError as error:
        await the_office.answer(computer, command_id, ok=False, result={}, error=str(error))
        return {"kept": False}
    kept = {"file": str(file.id), "name": file.name, "size": file.size}
    await the_office.answer(computer, command_id, ok=True, result=kept, error="")
    return {"kept": True}


@router.post("/files")
async def file_arrived(request: Request, computer: Computer, folder: str, name: str, mark: str) -> dict[str, object]:
    """A new file in a shared folder that an agent waits on. The body is the file. The answer says how many
    tasks it started and, when it was not taken, why: either way the computer need not send it again."""
    arrivals: Arrivals = request.app.state.arrivals
    data = await body_of(request, name)
    arrived = await arrivals.file(computer, folder=folder, name=name, mark=mark, data=data)
    return {"tasks": arrived.tasks, "refusal": arrived.refusal}
