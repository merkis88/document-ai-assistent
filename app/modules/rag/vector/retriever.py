from uuid import UUID

from openai import AsyncOpenAI
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.rag.vector.embeddings import generate_embeddings
from app.modules.rag.vector.vector_search import SearchResult, search_vectors


async def retrieve(
    session: AsyncSession,
    question: str,
    user_id: UUID,
    *,
    client: AsyncOpenAI,
    limit: int = 10,
    offset: int = 0,
) -> list[SearchResult]:
    if not isinstance(user_id, UUID):
        raise TypeError("A verified user UUID is required")
    if not question.strip():
        raise ValueError("Empty question")

    (vector,) = await generate_embeddings([question.strip()], client=client)
    return await search_vectors(session, vector, user_id, limit=limit, offset=offset)
