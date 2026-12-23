import os
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import delete, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    async_sessionmaker,
    create_async_engine,
)

from app.modules.rag import orchestrator as rag


@pytest.fixture(scope="module")
def migrated_url():
    if not os.getenv("TEST_DATABASE_URL"):
        pytest.skip("Set TEST_DATABASE_URL to run migration tests")

    url = make_url(os.environ["TEST_DATABASE_URL"])

    if url.database != "rag_orchestrator_test" or url.host != "127.0.0.1":
        pytest.fail("Expected a local disposable rag_orchestrator_test database")

    cfg = Config()
    cfg.set_main_option("script_location", "migrations")

    sync_url = url.set(drivername="postgresql+psycopg")
    dsn = sync_url.render_as_string(hide_password=False)

    cfg.set_main_option("sqlalchemy.url", dsn.replace("%", "%%"))

    command.upgrade(cfg, "head")

    return url


@pytest_asyncio.fixture
async def case(migrated_url, monkeypatch):
    engine = create_async_engine(migrated_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    monkeypatch.setattr(rag, "async_session", sessions)
    monkeypatch.setattr(
        rag.settings,
        "OPENAI_API_KEY",
        SecretStr("test"),
    )
    monkeypatch.setattr(rag, "AsyncOpenAI", MagicMock())

    embed = AsyncMock()
    monkeypatch.setattr(rag, "generate_embeddings", embed)

    path = Path(
        "tests/fixtures/documents/docling_sample.docx"
    ).resolve()

    try:
        async with sessions.begin() as session:
            doc = rag.Document(
                filename=path.name,
                storage_path=str(path),
            )
            session.add(doc)

        try:
            yield doc.id, sessions, embed
        finally:
            async with sessions.begin() as session:
                await session.execute(
                    delete(rag.Document).where(
                        rag.Document.id == doc.id
                    )
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_embedding_failure_marks_failed(case):
    doc_id, sessions, embed = case

    embed.side_effect = ConnectionError("offline")

    with pytest.raises(ConnectionError, match="offline"):
        await rag.DocumentOrchestrator().process(doc_id)

    async with sessions() as session:
        doc = await session.get(rag.Document, doc_id)

        assert doc.status == rag.DocumentStatus.failed


@pytest.mark.asyncio
async def test_docx_indexing_on_migrated_database(case):
    doc_id, sessions, embed = case
    expected = []

    async def fake_vectors(texts, *, client):
        vectors = []

        for text in texts:
            vector = [float(len(expected) + 1)] * 1536

            expected.append((text, vector))
            vectors.append(vector)

        return vectors

    embed.side_effect = fake_vectors

    service = rag.DocumentOrchestrator()

    await service.process(doc_id)

    assert len(expected) > 1

    calls = embed.await_count

    # Повторный вызов для готового документа
    await service.process(doc_id)

    assert embed.await_count == calls

    parent = rag.DocumentChunk
    child = rag.DocumentChildChunk

    async with sessions() as session:
        doc = await session.get(rag.Document, doc_id)

        assert doc.status == rag.DocumentStatus.ready

        result = await session.execute(
            select(child.text, child.embedding)
            .select_from(parent)
            .join(parent.children)
            .where(parent.document_id == doc_id)
            .order_by(parent.chunk_index, child.chunk_index)
        )

        assert [
            (text, vector.tolist())
            for text, vector in result
        ] == expected