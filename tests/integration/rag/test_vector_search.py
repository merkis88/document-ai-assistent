"""Run against a migrated test database. Each test rolls back its data."""

import os
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.db.models import Document, DocumentChildChunk, DocumentChunk
from app.db.models.chunker.document import DocumentStatus
from app.modules.auth.models import User
from app.modules.rag.vector import retriever
from app.modules.rag.vector.vector_search import search_vectors


def vector(x, y):
    return [float(x), float(y)] + [0.0] * 1534


@pytest_asyncio.fixture
async def case():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to a migrated PostgreSQL test database")
    engine = create_async_engine(url)
    try:
        async with AsyncSession(engine) as session:
            owner, other = uuid4(), uuid4()
            for uid in (owner, other):
                session.add(
                    User(
                        id=uid,
                        username=uid.hex,
                        email=f"{uid}@example.org",
                        password_hash="test",
                    )
                )
            await session.flush()

            def add(name, user, groups, status=DocumentStatus.ready):
                doc = Document(
                    filename=name, storage_path=name, user_id=user, status=status
                )
                for n, vectors in enumerate(groups):
                    parent = DocumentChunk(
                        text=f"{name}-{n}",
                        chunk_index=n,
                        token_count=3,
                        pages=[n + 1],
                        section_path=["Terms"],
                    )
                    for i, embedding in enumerate(vectors):
                        parent.children.append(
                            DocumentChildChunk(
                                text="child",
                                token_count=1,
                                chunk_index=i,
                                embedding=embedding,
                            )
                        )
                    doc.chunks.append(parent)
                session.add(doc)

            exact = vector(1, 0)
            add("second", owner, [[vector(4, 3)]])
            add("first", owner, [[vector(9, 1)] * 101, [exact, exact]])
            add("private", other, [[exact]])
            add("legacy", None, [[exact]])
            add("pending", owner, [[exact]], DocumentStatus.processing)
            add("unindexed", owner, [[None]])
            add("weak", owner, [[vector(0, 1)]])
            await session.flush()
            yield session, owner
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_scope_ranking_and_parent_context(case):
    session, owner = case
    hits = await search_vectors(session, vector(1, 0), owner, min_similarity=0.65)
    assert [hit.filename for hit in hits] == ["first", "second"]
    assert hits[0].text == "first-1"
    assert hits[0].pages == [2]
    assert hits[0].section_path == ["Terms"]
    assert hits[1].similarity == pytest.approx(0.8)


@pytest.mark.asyncio
async def test_pagination_after_grouping(case):
    session, owner = case
    hits = await search_vectors(
        session, vector(1, 0), owner, limit=1, offset=1, min_similarity=0.65
    )
    assert len(hits) == 1
    assert hits[0].filename == "second"
    assert hits[0].total_documents == 2


@pytest.mark.asyncio
async def test_threshold_and_no_results(case):
    session, owner = case
    hits = await search_vectors(session, vector(1, 0), owner, min_similarity=1)
    assert [hit.filename for hit in hits] == ["first"]
    assert (
        await search_vectors(session, vector(-1, 0), owner, min_similarity=0.65) == []
    )
    assert await search_vectors(session, vector(1, 0), uuid4()) == []


@pytest.mark.asyncio
async def test_question_to_results(case, monkeypatch):
    session, owner = case
    embed = AsyncMock(return_value=[vector(1, 0)])
    monkeypatch.setattr(retriever, "generate_embeddings", embed)
    client = object()
    hits = await retriever.retrieve(session, "  rent? ", owner, client=client, limit=1)
    embed.assert_awaited_once_with(["rent?"], client=client)
    assert hits[0].filename == "first"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad", [[], [1.0], vector(0, 0), vector(float("nan"), 1), vector(float("inf"), 1)]
)
async def test_bad_vector(bad):
    with pytest.raises(ValueError):
        await search_vectors(None, bad, uuid4())


@pytest.mark.asyncio
async def test_missing_identity_and_invalid_options():
    with pytest.raises(TypeError):
        await search_vectors(None, vector(1, 0), None)
    for options in [{"offset": -1}, {"limit": 0}, {"min_similarity": 1.1}]:
        with pytest.raises(ValueError):
            await search_vectors(None, vector(1, 0), uuid4(), **options)
