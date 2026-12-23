import logging

from app.core.config import settings
from arq.connections import ArqRedis
from app.modules.rag.orchestrator import DocumentOrchestrator

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger(__name__)


async def process_document(ctx: dict, document_id: int) -> None:
    logger.info("Started processing document_id=%s", document_id)
    await DocumentOrchestrator().process(document_id)
    logger.info("Finished processing document_id=%s", document_id)


class WorkerSettings:
    functions = [process_document]
    redis_settings = settings.REDIS_SETTINGS
    queue_name = settings.QUEUE_NAME
    max_jobs = 1


class Worker:
    def __init__(self, redis: ArqRedis, queue_name: str) -> None:
        self._redis = redis
        self._queue_name = queue_name

    async def enqueue(self, document_id: int) -> None:
        try:
            job = await self._redis.enqueue_job(
                "process_document",
                document_id,
                _queue_name=self._queue_name
            )

            if job is None:
                raise RuntimeError(f"Could not enqueue job for document {document_id}")

            logger.info(
                "Enqueued job_id=%s for document_id=%s into queue=%s",
                job.job_id,
                document_id,
                self._queue_name,
            )
        except Exception:
            logger.exception("Unexpected error while enqueuing document_id=%s", document_id)
            raise