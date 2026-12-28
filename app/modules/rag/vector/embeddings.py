import asyncio
import random

from openai import (
    APIConnectionError,
    APIStatusError,
    AsyncOpenAI
)
from app.core.config import settings


async def generate_embeddings(
    texts: list[str],
    *,
    client: AsyncOpenAI,
    max_attempts: int = 5,
    retry_delay: float = 1.0
) -> list[list[float]]:
    if not texts or any(not text.strip() for text in texts):
        raise ValueError("Provide non-empty texts")

    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")

    client = client.with_options(max_retries=0)

    for attempt in range(max_attempts):
        try:
            response = await client.embeddings.create(
                model=settings.OPENAI_EMBEDDING_MODEL,
                input=texts,
                encoding_format="float"
            )

            ordered = sorted(response.data, key=lambda item: item.index)
            return [item.embedding for item in ordered]

        except (APIConnectionError, APIStatusError) as e:
            if isinstance(e, APIStatusError) and e.code in {
                "insufficient_quota",
                "credit_balance_exhausted",
                "organization_spend_limit_exceeded",
                "project_spend_limit_exceeded",
                "api_key_spend_limit_exceeded",
                "organization_usage_limit_exceeded",
            }:
                raise

            if isinstance(e, APIStatusError) and e.status_code not in (429, 500, 502, 503, 504):
                raise

            if attempt == max_attempts - 1:
                raise

            retry_after = (
                e.response.headers.get("Retry-After") if hasattr(e, "response") else None
            )

            if retry_after and retry_after.isdigit():
                delay = float(retry_after) + random.uniform(0.1, 0.5)
            else:
                delay = retry_delay * (2**attempt) + random.uniform(0.1, 1)

            await asyncio.sleep(delay)