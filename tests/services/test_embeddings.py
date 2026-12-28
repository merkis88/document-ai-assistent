from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

import httpx
from openai import APIConnectionError, APIStatusError

from app.modules.rag.vector import embeddings


def make_status_error(
    status: int,
    code: str,
    *,
    retry_after: str | None = None,
) -> APIStatusError:
    headers = {} if retry_after is None else {"Retry-After": retry_after}
    response = httpx.Response(
        status,
        request=httpx.Request("POST", "https://example.test/v1/embeddings"),
        headers=headers,
    )
    return APIStatusError(code, response=response, body={"code": code})


class TestGenerateEmbeddings(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.client = Mock()
        self.client.with_options.return_value = self.client
        self.create = AsyncMock()
        self.client.embeddings.create = self.create

        self.sleep = AsyncMock()
        self.enterContext(
            patch.object(embeddings, "asyncio", SimpleNamespace(sleep=self.sleep))
        )

    async def test_returns_vectors_in_input_order(self) -> None:
        texts = ["кот", "собака"]
        self.create.return_value = SimpleNamespace(
            data=[
                SimpleNamespace(index=1, embedding=[0.2]),
                SimpleNamespace(index=0, embedding=[0.1]),
            ]
        )

        vectors = await embeddings.generate_embeddings(texts, client=self.client)

        self.assertEqual(vectors, [[0.1], [0.2]])
        self.client.with_options.assert_called_once_with(max_retries=0)
        self.create.assert_awaited_once_with(
            model=embeddings.settings.OPENAI_EMBEDDING_MODEL,
            input=texts,
            encoding_format="float",
        )
        self.sleep.assert_not_awaited()

    async def test_retries_rate_limit_and_respects_retry_after(self) -> None:
        self.create.side_effect = [
            make_status_error(429, "rate_limit_exceeded", retry_after="3"),
            SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[0.1])]),
        ]

        vectors = await embeddings.generate_embeddings(
            ["кот"], client=self.client, max_attempts=2
        )

        self.assertEqual(vectors, [[0.1]])
        self.assertEqual(self.create.await_count, 2)
        self.sleep.assert_awaited_once()
        self.assertGreaterEqual(self.sleep.await_args.args[0], 3.0)

    async def test_propagates_auth_and_billing_errors_without_retry(self) -> None:
        for status, code in [(401, "invalid_api_key"), (429, "credit_balance_exhausted")]:
            with self.subTest(code=code):
                self.create.reset_mock()
                self.sleep.reset_mock()
                error = make_status_error(status, code)
                self.create.side_effect = error

                with self.assertRaises(APIStatusError) as caught:
                    await embeddings.generate_embeddings(
                        ["кот"], client=self.client, max_attempts=2
                    )

                self.assertIs(caught.exception, error)
                self.create.assert_awaited_once()
                self.sleep.assert_not_awaited()

    async def test_propagates_last_error_after_max_attempts(self) -> None:
        first_error = APIConnectionError(
            request=httpx.Request("POST", "https://example.test/v1/embeddings")
        )
        last_error = make_status_error(503, "server_is_overloaded")
        self.create.side_effect = [first_error, last_error]

        with self.assertRaises(APIStatusError) as caught:
            await embeddings.generate_embeddings(
                ["кот"], client=self.client, max_attempts=2
            )

        self.assertIs(caught.exception, last_error)
        self.assertEqual(self.create.await_count, 2)
        self.sleep.assert_awaited_once()