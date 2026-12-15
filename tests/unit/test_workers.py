import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.modules.workers import Worker


class WorkerEnqueueTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.redis = SimpleNamespace(enqueue_job=AsyncMock())
        self.worker = Worker(self.redis, "test:documents")

    async def test_enqueues_document_in_configured_queue(self) -> None:
        self.redis.enqueue_job.return_value = SimpleNamespace(job_id="job-42")

        await self.worker.enqueue(42)

        self.redis.enqueue_job.assert_awaited_once_with(
            "process_document",
            42,
            _queue_name="test:documents",
        )

    async def test_raises_when_arq_returns_no_job(self) -> None:
        self.redis.enqueue_job.return_value = None

        with self.assertLogs("app.modules.workers", level="ERROR"):
            with self.assertRaisesRegex(RuntimeError, "document 42"):
                await self.worker.enqueue(42)

    async def test_propagates_connection_error(self) -> None:
        error = ConnectionError("Redis unavailable")
        self.redis.enqueue_job.side_effect = error

        with self.assertLogs("app.modules.workers", level="ERROR"):
            with self.assertRaises(ConnectionError) as raised:
                await self.worker.enqueue(42)

        self.assertIs(raised.exception, error)