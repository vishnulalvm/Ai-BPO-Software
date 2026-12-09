"""The office computer: pairing it, hearing from it, and asking it to do things.

Opsdesk Connector runs on a computer in the company's office, next to Tally and the shared folders. It
only ever calls out: it asks this API for work, does it, and sends the answer back. Nothing calls in, so
the office opens no port.

- **Pairing.** A person who manages integrations gets a code on the Integrations screen and types it into
  the connector. The code is good once, for ten minutes. The computer gets a token; the digest of it is
  all that is kept here.
- **Work.** ``Office.ask`` writes a command and waits for its answer. The computer collects commands with
  ``poll``, which also carries what it says about itself (is Tally answering, which folders it shares) and
  waits a while when there is nothing to do, so a command reaches it at once.
- **Once.** A command has a key. Asking again with the same key is the same command: an answer that exists
  is given again, and the computer keeps its own record by the key. A command nobody collected in time is
  cancelled, so it cannot be done later behind the back of a step that has already said it was not.
- **What the computer may touch** is decided at the computer: which Tally company, which folders. A
  command names a folder by the name it was shared under, never by a path.

``Office`` is made once per process (the API and the worker) and keeps nothing between calls.
"""

import asyncio
import contextlib
import hashlib
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import sqlalchemy as sa
import structlog
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.core.errors import NotFoundError, UnauthorizedError
from opsdesk_api.core.ids import uuid7
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.activity.service import Journal
from opsdesk_api.modules.companies.models import Company
from opsdesk_api.modules.identity.context import CompanyContext, EngineContext
from opsdesk_api.modules.identity.repository import UserRepository
from opsdesk_api.modules.integrations.enums import IntegrationKind, IntegrationStatus
from opsdesk_api.modules.integrations.models import Integration
from opsdesk_api.modules.system.live import Hub
from opsdesk_api.modules.system.outbox import emit
from opsdesk_api.modules.tasks.enums import EventTone

from .enums import CommandStatus
from .models import Device, DeviceCommand, PairingCode
from .schemas import Health

log = structlog.get_logger("opsdesk.devices")

# The channel the database tells the API processes on that a computer has work.
DEVICES_CHANNEL = "opsdesk_devices"
CODE_MINUTES = 10
# Without the letters and digits people mix up when they read a code aloud: 0 and O, 1 and I.
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8
TOKEN_PREFIX = "opd_"  # noqa: S105 (a label, not a secret)
# Commands handed out in one answer.
BATCH = 10
# A command the computer collected and did not answer is handed to it again for this long: it went down
# with the work in its hands. Its own record keeps it from doing the work twice.
HAND_AGAIN = timedelta(minutes=10)
# Commands are kept this long after they were asked. What had to last is written down elsewhere.
KEEP = timedelta(days=2)
# The integrations a computer brings.
BROUGHT = (IntegrationKind.TALLY, IntegrationKind.FOLDERS)

NO_COMPUTER = (
    "No office computer is connected. Someone who manages integrations connects it in Settings, under Integrations."
)


class OfficeError(Exception):
    """The office computer did not do what it was asked. ``reason`` says why, for the agent's model and
    for people."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class UnreachableError(OfficeError):
    """There is no computer, or it is not online. Nothing was done, and nothing will be."""


class UnansweredError(OfficeError):
    """The computer took the work and has not answered in time. Whether it was done is not known."""


class RefusedError(OfficeError):
    """The computer answered that it could not do it. ``reason`` is in its words, or Tally's: content."""


@dataclass(frozen=True)
class Known:
    """A computer that proved itself with its token."""

    device_id: UUID
    company_id: UUID


@dataclass(frozen=True)
class Paired:
    token: str
    device_id: UUID
    name: str
    company: str


@dataclass(frozen=True)
class Work:
    commands: Sequence[DeviceCommand]
    watch: Sequence[str]


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def clean_code(typed: str) -> str:
    """A code as it was typed: with or without the dash, in either case."""
    return "".join(letter for letter in typed.upper() if letter.isalnum())


def one_line(text: str, limit: int) -> str:
    text = " ".join("".join(letter if letter.isprintable() else " " for letter in text).split())
    return text[:limit]


def names(folders: Sequence[str]) -> str:
    shown = ", ".join(folders[:3])
    return shown if len(folders) <= 3 else f"{shown} and {len(folders) - 3} more"


class Office:
    def __init__(self, db: Database, settings: Settings, hub: Hub | None = None) -> None:
        self.db = db
        self.online_for = timedelta(seconds=settings.device_online_seconds)
        self.answer_seconds = settings.device_answer_seconds
        # The API's waiting polls. The worker has none: it only asks.
        self.hub = hub or Hub()
        self._pause = 0.5

    def online(self, device: Device, now: datetime | None = None) -> bool:
        return device.last_seen_at is not None and (now or utcnow()) - device.last_seen_at <= self.online_for

    # People

    async def computers(self, session: AsyncSession, company_id: UUID) -> Sequence[Device]:
        query = sa.select(Device).where(Device.company_id == company_id).order_by(Device.paired_at)
        return (await session.scalars(query)).all()

    async def new_code(self, session: AsyncSession, context: CompanyContext) -> tuple[str, datetime]:
        """A code to type into the connector. An earlier one that was not used stops working."""
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
        expires_at = utcnow() + timedelta(minutes=CODE_MINUTES)
        await session.execute(sa.delete(PairingCode).where(PairingCode.company_id == context.company_id))
        session.add(
            PairingCode(
                id=uuid7(),
                company_id=context.company_id,
                code_hash=digest(code),
                created_by=context.user.id,
                expires_at=expires_at,
            )
        )
        return f"{code[:4]}-{code[4:]}", expires_at

    async def remove(self, session: AsyncSession, context: CompanyContext, device_id: UUID) -> None:
        """The computer is no longer the company's: its token stops working, and what it was asked to do
        and had not collected is gone with it."""
        device = await session.scalar(
            sa.select(Device).where(Device.company_id == context.company_id, Device.id == device_id).with_for_update()
        )
        if device is None:
            raise NotFoundError("This computer is not connected any more.")
        name = device.name
        await session.delete(device)
        await session.flush()
        journal = Journal(session, context)
        await self._reflect(session, context.company_id, None)
        await journal.record(
            ActivityType.INTEGRATION,
            f"{journal.who} removed the office computer “{name}”",
            topic="device.removed",
            entity_id=device_id,
        )

    # The computer

    async def pair(self, *, code: str, name: str, version: str, platform: str) -> Paired:
        """Use a code up and make the computer the company's. An earlier computer of the company is
        replaced: a company has one."""
        async with self.db.session() as session:
            taken = (
                await session.execute(
                    sa.text("SELECT company_id, created_by FROM take_pairing_code(:digest)"),
                    {"digest": digest(clean_code(code))},
                )
            ).first()
        if taken is None:
            # Guessing is slow as well as hopeless.
            await asyncio.sleep(self._pause)
            raise NotFoundError(
                "This code is not valid, or it has run out. Get a new one in Opsdesk: Settings, Integrations."
            )
        company_id, user_id = UUID(str(taken.company_id)), UUID(str(taken.created_by))
        name = one_line(name, 60) or "Office computer"
        token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        async with self.db.acting_for(company_id) as session:
            company = await session.get(Company, company_id)
            assert company is not None
            users = UserRepository(session)
            user, member = await users.get(user_id), await users.get_membership(user_id, company_id)
            earlier = (await session.scalars(sa.select(Device).where(Device.company_id == company_id))).all()
            for old in earlier:
                await session.delete(old)
            await session.flush()
            device = Device(
                id=uuid7(),
                company_id=company_id,
                name=name,
                token_hash=digest(token),
                paired_by=user_id,
                last_seen_at=utcnow(),
                version=one_line(version, 40) or None,
                platform=one_line(platform, 120) or None,
                health={},
            )
            session.add(device)
            await session.flush()
            await self._reflect(session, company_id, device)
            if user is not None and member is not None:
                journal = Journal(session, CompanyContext(user=user, company_id=company_id, role=member.role))
            else:  # the person left the company in the last ten minutes
                journal = Journal(session, EngineContext(company_id, "Opsdesk"))
            replaced = earlier[0].name if earlier and earlier[0].name != name else None
            await journal.record(
                ActivityType.INTEGRATION,
                f"{journal.who} connected the office computer “{name}”"
                + (f", in place of “{replaced}”" if replaced else ""),
                topic="device.paired",
                entity_id=device.id,
                outcome=EventTone.SUCCESS,
            )
            return Paired(token=token, device_id=device.id, name=name, company=company.name)

    async def known(self, token: str) -> Known:
        """Whose computer sends this token. Raises ``UnauthorizedError``."""
        found = None
        if token.startswith(TOKEN_PREFIX):
            async with self.db.session() as session:
                found = (
                    await session.execute(
                        sa.text("SELECT id, company_id FROM device_of_token(:digest)"), {"digest": digest(token)}
                    )
                ).first()
        if found is None:
            raise UnauthorizedError(
                "This computer is not connected to Opsdesk any more. Pair it again with a new code from "
                "Settings, Integrations."
            )
        return Known(UUID(str(found.id)), UUID(str(found.company_id)))

    async def poll(self, known: Known, health: Health, *, wait: float = 0) -> Work:
        """The computer asks for work, and says how it is. Waits up to ``wait`` seconds for something to
        do."""
        with self.hub.listen(known.device_id) as wake:
            work = await self._heard(known, health)
            if work.commands or wait <= 0 or self.hub.closing:
                return work
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(wake.wait(), wait)
        async with self.db.acting_for(known.company_id) as session:
            return Work(await self._collect(session, known.device_id), work.watch)

    async def _heard(self, known: Known, health: Health) -> Work:
        said = health.model_dump(mode="json", include={"tally", "folders"})
        async with self.db.acting_for(known.company_id) as session:
            device = await session.scalar(sa.select(Device).where(Device.id == known.device_id).with_for_update())
            if device is None:  # removed a moment ago
                raise UnauthorizedError("This computer is not connected to Opsdesk any more.")
            changed = device.health != said or device.silent
            device.last_seen_at = utcnow()
            device.version = health.version or device.version
            device.platform = health.platform or device.platform
            device.health = said
            device.silent = False
            if changed:
                await self._reflect(session, known.company_id, device)
                emit(session, known.company_id, "device.changed", id=str(device.id))
            return Work(await self._collect(session, device.id), await self._watched(session, known.company_id))

    async def _watched(self, session: AsyncSession, company_id: UUID) -> Sequence[str]:
        """The shared folders in which a new file starts an agent's workflow."""
        from .arrivals import watched_folders

        return await watched_folders(session, company_id)

    async def _collect(self, session: AsyncSession, device_id: UUID) -> Sequence[DeviceCommand]:
        now = utcnow()
        commands = (
            await session.scalars(
                sa.select(DeviceCommand)
                .where(
                    DeviceCommand.device_id == device_id,
                    sa.or_(
                        DeviceCommand.status == CommandStatus.WAITING,
                        # The computer only asks when its hands are empty: what it took and never answered,
                        # it lost.
                        sa.and_(DeviceCommand.status == CommandStatus.SENT, DeviceCommand.sent_at > now - HAND_AGAIN),
                    ),
                )
                .order_by(DeviceCommand.created_at)
                .limit(BATCH)
                .with_for_update(skip_locked=True)
            )
        ).all()
        for command in commands:
            command.status = CommandStatus.SENT
            command.sent_at = now
        await session.flush()
        return commands

    async def expects(self, known: Known, command_id: UUID) -> None:
        """Raises ``NotFoundError`` unless this computer was handed this command and has not answered it."""
        async with self.db.acting_for(known.company_id) as session:
            status = await session.scalar(
                sa.select(DeviceCommand.status).where(
                    DeviceCommand.id == command_id, DeviceCommand.device_id == known.device_id
                )
            )
        if status is not CommandStatus.SENT:
            raise NotFoundError("This computer was not asked for that.")

    async def answer(self, known: Known, command_id: UUID, *, ok: bool, result: dict[str, Any], error: str) -> None:
        """The computer's answer to a command. One that was given up meanwhile keeps the answer all the
        same: the work was done, and asking again must find that out."""
        async with self.db.acting_for(known.company_id) as session:
            command = await session.scalar(
                sa.select(DeviceCommand)
                .where(DeviceCommand.id == command_id, DeviceCommand.device_id == known.device_id)
                .with_for_update()
            )
            if command is None:
                raise NotFoundError("This computer was not asked for that.")
            if command.status in (CommandStatus.DONE, CommandStatus.FAILED):
                return  # answered before: the computer did not hear that it arrived
            command.status = CommandStatus.DONE if ok else CommandStatus.FAILED
            command.result = result if ok else None
            command.error = None if ok else (error or "The computer gave no reason.")
            command.finished_at = utcnow()

    # Asking

    async def ask(
        self,
        company_id: UUID,
        adapter: str,
        command: str,
        payload: dict[str, Any],
        *,
        key: str | None = None,
        seconds: float | None = None,
    ) -> dict[str, Any]:
        """Have the office computer do something, and wait for its answer.

        ``key``: give one for work that must happen once (posting a voucher). Asking again with it finds
        the first asking: its answer if there is one, and otherwise it waits for it again.

        Raises ``UnreachableError`` (nothing was done), ``UnansweredError`` (not known) or ``RefusedError``
        (the computer says why not).
        """
        seconds = self.answer_seconds if seconds is None else seconds
        async with self.db.acting_for(company_id) as session:
            device = await session.scalar(sa.select(Device).where(Device.company_id == company_id))
            if device is None:
                raise UnreachableError(NO_COMPUTER)
            name = device.name
            if not self.online(device):
                raise UnreachableError(
                    f"The office computer “{name}” is not reachable right now. It must be switched on and "
                    "online, with Opsdesk Connector running."
                )
            command_id = await self._queue(session, device.id, company_id, adapter, command, payload, key)
            await session.execute(sa.select(sa.func.pg_notify(DEVICES_CHANNEL, str(device.id))))
        deadline = asyncio.get_running_loop().time() + seconds
        pause = 0.05
        while True:
            late = asyncio.get_running_loop().time() >= deadline
            # Read, and give up if it is time, in one transaction that ends before anything is raised:
            # a command that was given up must stay given up.
            async with self.db.acting_for(company_id) as session:
                row = await session.scalar(
                    sa.select(DeviceCommand).where(DeviceCommand.id == command_id).with_for_update()
                )
                status = row.status if row is not None else None
                result, error = (dict(row.result or {}), row.error) if row is not None else ({}, None)
                if row is not None and late and status is CommandStatus.WAITING:
                    row.status = CommandStatus.CANCELLED
                    row.finished_at = utcnow()
            if status is None:
                raise UnreachableError(NO_COMPUTER)  # the computer was removed meanwhile
            if status is CommandStatus.DONE:
                return result
            if status is CommandStatus.FAILED:
                raise RefusedError(error or "The computer gave no reason.")
            if late and status is CommandStatus.WAITING:
                raise UnreachableError(
                    f"The office computer “{name}” did not take this up in {seconds:.0f} seconds. Nothing was done."
                )
            if late:
                raise UnansweredError(
                    f"The office computer “{name}” took this up and has not answered in {seconds:.0f} seconds. "
                    "Whether it was done is not known yet."
                )
            await asyncio.sleep(pause)
            pause = min(pause * 1.5, 1.0)

    async def _queue(
        self,
        session: AsyncSession,
        device_id: UUID,
        company_id: UUID,
        adapter: str,
        command: str,
        payload: dict[str, Any],
        key: str | None,
    ) -> UUID:
        key = key or f"once-{uuid4().hex}"
        made = await session.scalar(
            insert(DeviceCommand)
            .values(
                id=uuid7(),
                company_id=company_id,
                device_id=device_id,
                adapter=adapter,
                command=command,
                payload=payload,
                key=key,
                status=CommandStatus.WAITING,
            )
            .on_conflict_do_nothing(index_elements=["device_id", "key"])
            .returning(DeviceCommand.id)
        )
        if made is not None:
            return UUID(str(made))
        earlier = await session.scalar(
            sa.select(DeviceCommand)
            .where(DeviceCommand.device_id == device_id, DeviceCommand.key == key)
            .with_for_update()
        )
        assert earlier is not None
        if earlier.status in (CommandStatus.CANCELLED, CommandStatus.FAILED):
            # Given up before the computer had it, or refused (a ledger was missing, and now it is there):
            # asked again, it is new work. What was done stays done, and is answered from the record.
            earlier.status = CommandStatus.WAITING
            earlier.payload = payload
            earlier.error = None
            earlier.sent_at = earlier.finished_at = None
            earlier.created_at = utcnow()
        return earlier.id

    # Keeping the integrations true

    async def sweep(self) -> int:
        """Say so where a computer has gone quiet, and clear out what is old. The worker calls this on
        its clock. Returns how many computers were newly found quiet."""
        async with self.db.session() as session:
            companies = (await session.scalars(sa.text("SELECT * FROM device_companies()"))).all()
        quiet = 0
        for company in companies:
            company_id = UUID(str(company))
            async with self.db.acting_for(company_id) as session:
                now = utcnow()
                await session.execute(
                    sa.delete(DeviceCommand).where(
                        DeviceCommand.company_id == company_id, DeviceCommand.created_at < now - KEEP
                    )
                )
                await session.execute(
                    sa.delete(PairingCode).where(PairingCode.company_id == company_id, PairingCode.expires_at < now)
                )
                device = await session.scalar(
                    sa.select(Device).where(Device.company_id == company_id).with_for_update(skip_locked=True)
                )
                if device is None or device.silent or self.online(device, now):
                    continue
                device.silent = True
                await self._reflect(session, company_id, device)
                emit(session, company_id, "device.changed", id=str(device.id))
                log.info("device_quiet", company_id=str(company_id), device=device.name)
                quiet += 1
        return quiet

    async def _reflect(self, session: AsyncSession, company_id: UUID, device: Device | None) -> None:
        """Write the Tally and Local folders integrations as the computer's state makes them, and tell the
        open screens when one changed."""
        integrations = (
            await session.scalars(
                sa.select(Integration)
                .where(Integration.company_id == company_id, Integration.kind.in_(BROUGHT))
                .with_for_update()
            )
        ).all()
        for integration in integrations:
            status, account, note = standing(integration.kind, device)
            if (integration.status, integration.account, integration.note) == (status, account, note):
                continue
            integration.status, integration.account, integration.note = status, account, note
            integration.last_sync_at = device.last_seen_at if device and status is IntegrationStatus.CONNECTED else None
            emit(session, company_id, "integration.changed", id=str(integration.id))


def standing(kind: IntegrationKind, device: Device | None) -> tuple[IntegrationStatus, str | None, str | None]:
    """How an integration that the office computer brings stands: its status, what it is connected to, and
    what is wrong."""
    if device is None:
        return IntegrationStatus.NOT_CONNECTED, None, None
    health = Health.model_validate(device.health or {})
    if kind is IntegrationKind.TALLY:
        tally = health.tally
        if tally is None:
            return IntegrationStatus.NOT_CONNECTED, None, None
        account = f"{tally.company} on {device.name}" if tally.company else device.name
        problem = tally.problem or (None if tally.reachable else f"Tally does not answer on “{device.name}”.")
    else:
        if not health.folders:
            return IntegrationStatus.NOT_CONNECTED, None, None
        account = f"{names([folder.name for folder in health.folders])} on {device.name}"
        broken = [folder for folder in health.folders if folder.problem]
        problem = broken[0].problem if broken else None
    if device.silent:
        return (
            IntegrationStatus.ATTENTION,
            account,
            f"The office computer “{device.name}” is not reachable. Check that it is switched on and online, "
            "and that Opsdesk Connector is running on it.",
        )
    if problem:
        return IntegrationStatus.ATTENTION, account, problem
    return IntegrationStatus.CONNECTED, account, None
