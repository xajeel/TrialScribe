"""Turn document lifecycle letters into index jobs or dropped passages."""

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app_events.contracts.document import DocumentDeleted, DocumentUploaded
from app_events.envelope import EventEnvelope
from worker_service.retrieval.chroma_index import EvidenceIndex
from worker_service.schemas.job import JobCreateRequest
from worker_service.services.jobs import JobService
from worker_service.utils.constant import INDEX_DOCUMENT_PARAMETER
from worker_service.utils.enum import JobKind
from worker_service.utils.exceptions import WorkerServiceError


async def handle_document_uploaded(
    envelope: EventEnvelope,
    payload: BaseModel,
    session: AsyncSession,
    *,
    jobs: JobService,
) -> None:
    """Queue an index_document job for a file that was just stored."""

    del session
    uploaded = DocumentUploaded.model_validate(payload.model_dump())
    await jobs.request_job(
        uploaded.organization_id,
        uploaded.uploaded_by_account_id,
        JobCreateRequest(
            kind=JobKind.INDEX_DOCUMENT.value,
            conversation_id=uploaded.conversation_id,
            parameters={INDEX_DOCUMENT_PARAMETER: str(uploaded.document_id)},
        ),
        envelope.occurred_at,
    )


async def handle_document_deleted(
    envelope: EventEnvelope,
    payload: BaseModel,
    session: AsyncSession,
    *,
    evidence: EvidenceIndex | None,
) -> None:
    """Remove every passage that belonged to a deleted file."""

    del envelope, session
    if evidence is None:
        raise WorkerServiceError
    deleted = DocumentDeleted.model_validate(payload.model_dump())
    await evidence.drop_source(
        organization_id=deleted.organization_id,
        conversation_id=deleted.conversation_id,
        source_kind=deleted.kind,
        source_identity=str(deleted.document_id),
    )
