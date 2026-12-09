"""What people do with the office computer: see it, get a code to pair it, remove it."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from opsdesk_api.deps import CompanyContextDep, SessionDep, require
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission

from .models import Device
from .schemas import DeviceOut, FolderOut, Health, PairingCodeOut, TallyOut
from .service import Office

router = APIRouter(tags=["devices"])

ManagesIntegrations = Annotated[CompanyContext, Depends(require(Permission.INTEGRATIONS_MANAGE))]


def office(request: Request) -> Office:
    found: Office = request.app.state.office
    return found


TheOffice = Annotated[Office, Depends(office)]


def out(device: Device, the_office: Office) -> DeviceOut:
    health = Health.model_validate(device.health or {})
    return DeviceOut(
        id=device.id,
        name=device.name,
        online=the_office.online(device),
        last_seen_at=device.last_seen_at,
        paired_at=device.paired_at,
        version=device.version,
        platform=device.platform,
        tally=TallyOut.model_validate(health.tally.model_dump()) if health.tally else None,
        folders=[FolderOut.model_validate(folder.model_dump()) for folder in health.folders],
    )


@router.get("/devices")
async def list_devices(context: CompanyContextDep, session: SessionDep, the_office: TheOffice) -> list[DeviceOut]:
    """The company's office computer: the one that runs Opsdesk Connector next to Tally and the shared
    folders. Empty when none is connected. A company has one."""
    return [out(device, the_office) for device in await the_office.computers(session, context.company_id)]


@router.post("/devices/pairing-code")
async def new_pairing_code(context: ManagesIntegrations, session: SessionDep, the_office: TheOffice) -> PairingCodeOut:
    """A code to type into Opsdesk Connector on the office computer. It works once, for ten minutes, and a
    new code ends the one before. A computer paired with it takes the place of the company's earlier one."""
    code, expires_at = await the_office.new_code(session, context)
    return PairingCodeOut(code=code, expires_at=expires_at)


@router.delete("/devices/{device_id}", status_code=204)
async def remove_device(
    device_id: UUID, context: ManagesIntegrations, session: SessionDep, the_office: TheOffice
) -> None:
    """Remove the office computer. Its token stops working at once; Tally and the local folders read "not
    connected". Agents that use them say so in their next step that needs them."""
    await the_office.remove(session, context, device_id)
