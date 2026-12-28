import math
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.models import Document, DocumentChildChunk, DocumentChunk
from app.db.models.chunker.document import DocumentStatus


class SearchResult(BaseModel):
    document_id: int
    filename: str
    parent_chunk_id: int
    text: str
    pages: list[int]
    section_path: list[str]
    similarity: float
    total_documents: int


async def search_vectors(
    session: AsyncSession,
    query_vector: list[float],
    user_id: UUID,
    *,
    limit: int = 10,
    offset: int = 0,
    min_similarity: float | None = None,
) -> list[SearchResult]:
    """Return the best parent per matching document, ordered by its best child."""
    if not isinstance(user_id, UUID):
        raise TypeError("A verified user UUID is required")
    if not 1 <= limit <= 100 or offset < 0:
        raise ValueError("Expected limit 1..100 and non-negative offset")

    threshold = settings.MIN_SIMILARITY if min_similarity is None else min_similarity
    if not -1 <= threshold <= 1:
        raise ValueError("Invalid cosine similarity threshold")

    embedding = DocumentChildChunk.embedding
    if len(query_vector) != embedding.type.dim or not all(
        map(math.isfinite, query_vector)
    ):
        raise ValueError("Invalid query embedding")
    if not any(query_vector):
        raise ValueError("Zero vector has no direction")

    distance = embedding.cosine_distance(query_vector)

    best = (
        select(
            DocumentChunk.document_id,
            DocumentChildChunk.parent_chunk_id,
            distance.label("distance"),
        )
        .select_from(DocumentChildChunk)
        .join(DocumentChildChunk.parent)
        .join(DocumentChunk.document)
        .where(
            Document.user_id == user_id,
            Document.status == DocumentStatus.ready,
            embedding.is_not(None),
            distance <= 1 - threshold,
        )
        .distinct(DocumentChunk.document_id)
        .order_by(DocumentChunk.document_id, distance, DocumentChildChunk.id)
        .subquery()
    )

    page = (
        select(best, func.count().over().label("total_documents"))
        .order_by(best.c.distance, best.c.document_id)
        .limit(limit)
        .offset(offset)
        .subquery()
    )
    query = (
        select(
            page.c.document_id,
            page.c.total_documents,
            Document.filename,
            page.c.parent_chunk_id,
            DocumentChunk.text,
            DocumentChunk.pages,
            DocumentChunk.section_path,
            (1.0 - page.c.distance).label("similarity"),
        )
        .select_from(page)
        .join(DocumentChunk, DocumentChunk.id == page.c.parent_chunk_id)
        .join(Document, Document.id == page.c.document_id)
        .order_by(page.c.distance, page.c.document_id)
    )
    result = await session.execute(query)
    return [SearchResult(**row) for row in result.mappings()]