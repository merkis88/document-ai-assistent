import unittest
from unittest.mock import patch

from pydantic import SecretStr

from app.modules.rag import orchestrator as rag
from app.schemas.chunk import ChildChunk, ParentChunk


def parent(index):
    return ParentChunk(
        index=index,
        text=f"parent {index}",
        token_count=2,
        pages=[index],
        block_start_index=index,
        block_end_index=index,
    )


def child(index, parent_index):
    return ChildChunk(
        index=index, parent_index=parent_index, text=f"{parent_index}-{index}", token_count=3
    )


class DocumentOrchestratorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.service = rag.DocumentOrchestrator()
        self.enterContext(patch.object(rag.settings, "OPENAI_API_KEY", SecretStr("fake-key")))
        self.client = self.enterContext(patch.object(rag, "AsyncOpenAI"))
        self.embed = self.enterContext(patch.object(rag, "generate_embeddings"))

    async def test_batch_boundary_and_parent_mapping(self):
        size = self.service.BATCH_SIZE
        children = [child(i, 7) for i in range(size)] + [child(0, 2)]
        vectors = [[float(i + 1)] * 1536 for i in range(size + 1)]
        self.embed.side_effect = [vectors[:size], vectors[size:]]

        rows = await self.service._build_rows(42, [parent(2), parent(7)], children)

        self.assertEqual(self.client.call_args.kwargs["api_key"], "fake-key")
        self.assertEqual(
            [call.args[0] for call in self.embed.await_args_list],
            [[item.text for item in children[:size]], ["2-0"]],
        )
        by_index = {row.chunk_index: row for row in rows}
        self.assertEqual(by_index[7].document_id, 42)
        self.assertEqual(by_index[7].pages, [7])
        self.assertEqual([c.embedding for c in by_index[7].children], vectors[:size])
        (last,) = by_index[2].children
        self.assertEqual((last.chunk_index, last.text, last.embedding), (0, "2-0", vectors[-1]))

    async def test_invalid_vectors_and_response_count(self):
        valid = [0.5] * 1536
        for response in (
            [],
            [valid, valid],
            [[1.0]],
            [[float("nan")] * 1536],
            [[float("inf")] * 1536],
        ):
            with self.subTest(count=len(response)), self.assertRaises(ValueError):
                self.embed.return_value = response
                await self.service._build_rows(42, [parent(7)], [child(0, 7)])

    async def test_missing_key(self):
        with (
            patch.object(rag.settings, "OPENAI_API_KEY", None),
            self.assertRaisesRegex(RuntimeError, "OPENAI_API_KEY"),
        ):
            await self.service._build_rows(42, [parent(7)], [child(0, 7)])
        self.client.assert_not_called()

    async def test_skips_unclaimed_document(self):
        with (
            patch.object(self.service, "_claim", return_value=None),
            patch.object(self.service, "_chunk") as chunk,
        ):
            await self.service.process(42)
        chunk.assert_not_called()
        self.embed.assert_not_awaited()

    def test_missing_file_preserves_domain_error(self):
        from tempfile import TemporaryDirectory

        from app.core.errors.codes import ErrorCode
        from app.core.errors.exceptions import AppError

        with TemporaryDirectory() as folder, self.assertRaises(AppError) as caught:
            self.service._chunk(f"{folder}/missing.txt")
        self.assertEqual(caught.exception.code, ErrorCode.DOCUMENT_NOT_FOUND)
