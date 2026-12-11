"""HTTP routes for reading stored evidence passages."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app_db.runtime import DatabaseRuntime

from ai_engine.api.dependencies import (
    get_current_account_id,
    get_current_organization_id,
    get_database_runtime,
)
from ai_engine.repositories.conversations import ConversationRepository
from ai_engine.repositories.evidence_chunks import EvidenceChunkRepository
from ai_engine.schemas.evidence import EvidenceChunkListResponse, EvidenceChunkResponse
from ai_engine.services.evidence import EvidenceService

router = APIRouter(
    prefix="/conversations/{conversation_id}/evidence-chunks",
    tags=["evidence"],
)

AccountId = Annotated[UUID, Depends(get_current_account_id)]
OrganizationId = Annotated[UUID, Depends(get_current_organization_id)]
Runtime = Annotated[DatabaseRuntime, Depends(get_database_runtime)]


def _service(runtime_session: AsyncSession) -> EvidenceService:
    return EvidenceService(
        ConversationRepository(runtime_session),
        EvidenceChunkRepository(runtime_session),
    )


@router.get("", response_model=EvidenceChunkListResponse)
async def list_evidence_chunks(
    conversation_id: UUID,
    account_id: AccountId,
    organization_id: OrganizationId,
    runtime: Runtime,
    ids: Annotated[list[UUID], Query()] = [],
) -> EvidenceChunkListResponse:
    async with runtime.transaction() as session:
        items = await _service(session).get_many(
            organization_id,
            account_id,
            conversation_id,
            ids,
        )
    return EvidenceChunkListResponse(
        items=[EvidenceChunkResponse.model_validate(item) for item in items]
    )
