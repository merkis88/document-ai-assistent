"""Requires TEST_DATABASE_URL pointing to a test PostgreSQL database with pgvector."""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from app.db.base import Base
from app.modules.auth.models import User
from app.db.models import Document, DocumentChildChunk, DocumentChunk
from app.db.models.chunker.document import DocumentStatus
from app.modules.rag import orchestrator as rag


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Requires PostgreSQL test database")
class IndexingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        schema = "test_rag_" + uuid4().hex
        engine = create_async_engine(
            os.environ["TEST_DATABASE_URL"],
            execution_options={"schema_translate_map": {None: schema}},
        )
        self.addAsyncCleanup(engine.dispose)

        async def cleanup():
            async with engine.begin() as conn:
                await conn.execute(DropSchema(schema, cascade=True))

        async with engine.begin() as conn:
            await conn.execute(CreateSchema(schema))
            await conn.run_sync(
                Base.metadata.create_all,
                tables=[
                    User.__table__,
                    Document.__table__,
                    DocumentChunk.__table__,
                    DocumentChildChunk.__table__,
                ],
            )
        self.addAsyncCleanup(cleanup)
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)
        self.enterContext(patch.object(rag, "async_session", self.sessions))
        self.enterContext(patch.object(rag.settings, "OPENAI_API_KEY", SecretStr("fake-key")))
        self.enterContext(patch.object(rag, "AsyncOpenAI"))
        self.embed = self.enterContext(patch.object(rag, "generate_embeddings"))
        self.service = rag.DocumentOrchestrator()
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "sample.txt"
        self.path.write_text("Rent is due on Friday.", encoding="utf-8")
        async with self.sessions.begin() as session:
            session.add(Document(id=42, filename=self.path.name, storage_path=str(self.path)))

    async def status(self):
        async with self.sessions() as session:
            return (await session.get(Document, 42)).status

    async def test_claim_is_exclusive(self):
        claims = await asyncio.gather(self.service._claim(42), self.service._claim(42))
        self.assertCountEqual(claims, [str(self.path), None])
        self.assertEqual(await self.status(), DocumentStatus.processing)

    async def test_missing_document(self):
        with self.assertRaises(LookupError):
            await self.service._claim(99)

    async def test_process_and_skip_ready(self):
        self.embed.return_value = [[0.25] * 1536]
        await self.service.process(42)
        await self.service.process(42)
        self.embed.assert_awaited_once()
        self.assertEqual(await self.status(), DocumentStatus.ready)
        async with self.sessions() as session:
            result = await session.execute(
                select(DocumentChunk, DocumentChildChunk).join(DocumentChunk.children)
            )
            parent, child = result.one()
            self.assertEqual(parent.document_id, 42)
            self.assertEqual(child.text, "Rent is due on Friday.")
            self.assertEqual(child.embedding.tolist(), [0.25] * 1536)

    async def test_failures_allow_another_claim(self):
        for error in (ConnectionError("offline"), asyncio.CancelledError()):
            with patch.object(self.service, "_chunk", side_effect=error):
                with self.assertRaises(type(error)) as caught:
                    await self.service.process(42)
                self.assertIs(caught.exception, error)
            self.assertEqual(await self.status(), DocumentStatus.failed)

    async def test_empty_document_fails_before_embeddings(self):
        with (
            patch.object(self.service, "_chunk", return_value=([], [])),
            self.assertRaises(ValueError),
        ):
            await self.service.process(42)
        self.assertEqual(await self.status(), DocumentStatus.failed)
        self.embed.assert_not_awaited()

    async def test_save_rejects_changed_status(self):
        with self.assertRaises(RuntimeError):
            await self.service._save(42, [])
        self.assertEqual(await self.status(), DocumentStatus.uploaded)

    async def test_failed_replacement_rolls_back_deletion(self):
        await self.service._claim(42)
        async with self.sessions.begin() as session:
            session.add(DocumentChunk(document_id=42, chunk_index=0, text="old", token_count=1))
        duplicates = [
            DocumentChunk(document_id=42, chunk_index=0, text=text, token_count=1)
            for text in ("first", "second")
        ]
        with self.assertRaises(IntegrityError):
            await self.service._save(42, duplicates)
        async with self.sessions() as session:
            self.assertEqual((await session.scalars(select(DocumentChunk.text))).all(), ["old"])
        self.assertEqual(await self.status(), DocumentStatus.processing)
