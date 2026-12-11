from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status

from opsdesk_api.deps import CompanyContextDep, SessionDep, require
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission

from .schemas import NoteCreate, NoteDecision, NoteList, NoteOut, NoteUpdate
from .service import MAX_NOTES, KnowledgeService

router = APIRouter(prefix="/knowledge", tags=["knowledge"])

# What agents know shapes what they do, like their settings: the same people may change it.
EditsKnowledge = Annotated[CompanyContext, Depends(require(Permission.AGENTS_EDIT))]


@router.get("")
async def list_notes(context: CompanyContextDep, session: SessionDep) -> NoteList:
    """The company's notes for its agents: the approved ones and the suggestions that wait for a decision."""
    return NoteList(items=await KnowledgeService(session, context).list(), limit=MAX_NOTES)


@router.post("", status_code=status.HTTP_201_CREATED)
async def add_note(body: NoteCreate, context: EditsKnowledge, session: SessionDep) -> NoteOut:
    """Write a note. Agents are given it from their next step on."""
    return await KnowledgeService(session, context).create(body)


@router.patch("/{note_id}")
async def change_note(note_id: UUID, body: NoteUpdate, context: EditsKnowledge, session: SessionDep) -> NoteOut:
    return await KnowledgeService(session, context).update(note_id, body)


@router.post("/{note_id}/decision")
async def decide_note(
    note_id: UUID, body: NoteDecision, context: EditsKnowledge, session: SessionDep
) -> NoteOut | None:
    """Approve or reject a note an agent suggested. 409 when it is approved already. A rejected note is
    answered with null: it is gone from the list."""
    return await KnowledgeService(session, context).decide(note_id, approve=body.approve)


@router.delete("/{note_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_note(note_id: UUID, context: EditsKnowledge, session: SessionDep) -> Response:
    await KnowledgeService(session, context).delete(note_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
