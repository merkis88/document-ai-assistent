import asyncio
import logging
import math

from openai import AsyncOpenAI
from sqlalchemy import delete, update

from app.core.config import settings
from app.db.engine import async_session
from app.db.models import Document, DocumentChildChunk, DocumentChunk
from app.db.models.chunker.document import DocumentStatus
from app.modules.rag.chunker.child_chunker import ChildChunker
from app.modules.rag.chunker.document_chunker import DocumentChunker
from app.modules.rag.chunker.tiktoker_counter import TiktokCounter
from app.modules.rag.vector.embeddings import generate_embeddings
from app.modules.rag.parsers.docling_parser import DoclingParser
from app.modules.rag.parsers.document_normalizer import DocumentNormalizer
from app.schemas.chunk import ChildChunk, ParentChunk
from app.schemas.chunking_config import ChunkingConfig


logger = logging.getLogger(__name__)


class DocumentOrchestrator:
    BATCH_SIZE = 65
    EMBEDDING_DIMENSIONS = 1536

    async def process(self, document_id: int) -> None:
        path = await self._claim(document_id)

        if path is None:
            return

        try:
            parents, children = await asyncio.to_thread(self._chunk, path)

            if not parents:
                raise ValueError("Parents not found")

            if not children:
                raise ValueError("Children not found")

            rows = await self._build_rows(document_id, parents, children)

            await self._save(document_id, rows)

        except (Exception, asyncio.CancelledError):
            try:
                async with async_session() as session, session.begin():
                    await session.execute(
                        update(Document)
                        .where(
                            Document.id == document_id,
                            Document.status == DocumentStatus.processing
                        )
                        .values(status=DocumentStatus.failed)
                    )

            except Exception:
                logger.exception("Could not mark document %s as failed", document_id)

            raise

        logger.info(
            "Indexed document_id=%s parents=%s children=%s",
            document_id, len(parents), len(children)
        )

    @staticmethod
    def _chunk(path: str) -> tuple[list[ParentChunk], list[ChildChunk]]:
        parsed = DoclingParser().parse(path)
        normalized = DocumentNormalizer().normalize(parsed)

        config = ChunkingConfig()
        counter = TiktokCounter(encoding_name=settings.TOKENIZER_ENCODING)

        parents = DocumentChunker(token_counter=counter, chunking_conf=config).chunk(normalized)
        children = ChildChunker(token_count=counter, config=config).chunk(parents)

        return parents, children

    async def _claim(self, document_id: int) -> str | None:
        async with async_session() as session, session.begin():
            result = await session.execute(
                update(Document)
                .where(
                    Document.id == document_id,
                    Document.status.in_([
                        DocumentStatus.uploaded,
                        DocumentStatus.failed
                    ]),
                )
                .values(status=DocumentStatus.processing)
                .returning(Document.storage_path)
            )

            path = result.scalar_one_or_none()

            if path is not None:
                return path

            document = await session.get(Document, document_id)

            if document is None:
                raise LookupError(f"Document {document_id} not found")

            logger.info("Skipping document_id=%s status=%s", document_id, document.status.value)

            return None

    async def _build_rows(
        self,
        document_id: int,
        parents: list[ParentChunk],
        children: list[ChildChunk]
    ) -> list[DocumentChunk]:
        if not settings.OPENAI_API_KEY:
            raise RuntimeError("OPENAI_API_KEY is required for document indexing")

        rows = {
            parent.index: DocumentChunk(
                document_id=document_id,
                chunk_index=parent.index,
                text=parent.text,
                token_count=parent.token_count,
                pages=parent.pages,
                section_path=parent.section_path
            )
            for parent in parents
        }

        async with AsyncOpenAI(
            api_key=settings.OPENAI_API_KEY.get_secret_value(),
            timeout=30
        ) as ai:
            for start in range(0, len(children), self.BATCH_SIZE):
                batch = children[start:start + self.BATCH_SIZE]

                vectors = await generate_embeddings(
                    [child.text for child in batch],
                    client=ai
                )

                for child, vector in zip(batch, vectors, strict=True):
                    if len(vector) != self.EMBEDDING_DIMENSIONS or not all(map(math.isfinite, vector)):
                        raise ValueError(f"Invalid embedding for document {document_id}")

                    rows[child.parent_index].children.append(
                        DocumentChildChunk(
                            chunk_index=child.index,
                            text=child.text,
                            token_count=child.token_count,
                            embedding=vector,
                        )
                    )

        return list(rows.values())

    @staticmethod
    async def _save(document_id: int, rows: list[DocumentChunk]) -> None:
        async with async_session() as session, session.begin():
            document = await session.get(Document, document_id, with_for_update=True)

            if document is None or document.status != DocumentStatus.processing:
                raise RuntimeError(f"Document {document_id} is no longer being processed")

            await session.execute(
                delete(DocumentChunk)
                .where(DocumentChunk.document_id == document_id)
            )

            session.add_all(rows)

            document.status = DocumentStatus.ready