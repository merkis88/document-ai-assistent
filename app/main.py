from contextlib import asynccontextmanager

from arq import create_pool
from fastapi import FastAPI

from app.core.config import settings
from app.modules.workers import Worker


@asynccontextmanager
async def lifespan(app: FastAPI):
    redis = await create_pool(settings.REDIS_SETTINGS)
    try:
        app.state.document_queue = Worker(redis, settings.QUEUE_NAME)
        yield
    finally:
        await redis.aclose()


app = FastAPI(title="Document AI Assistant", lifespan=lifespan)


@app.get("/")
async def root():
    return {"message": "Docs AI started"}