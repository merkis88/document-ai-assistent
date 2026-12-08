import pytest
import tiktoken

from app.modules.rag.chunker.tiktoker_counter import TiktokCounter


ENCODING_NAME = "cl100k_base"


@pytest.fixture(scope="module")
def counter():
    return TiktokCounter(encoding_name=ENCODING_NAME)


@pytest.mark.parametrize(("text", "expected"), [("", 0), ("hello world", 2)])
def test_counts_tokens(counter, text, expected):
    assert counter.count(text) == expected


@pytest.mark.parametrize("text", ["Привет, мир!", "<|endoftext|>"])
def test_counts_text_with_ordinary_encoding(counter, text):
    encoding = tiktoken.get_encoding(ENCODING_NAME)

    assert counter.count(text) == len(encoding.encode_ordinary(text))


def test_rejects_non_string(counter):
    with pytest.raises(TypeError):
        counter.count(None)


@pytest.mark.parametrize(
    ("limit", "expected"),
    [(1, " world"), (10, "hello world")],
)
def test_returns_last_tokens(counter, limit, expected):
    assert counter.last_token_count("hello world", limit) == expected


@pytest.mark.parametrize("limit", [0, -1, True, 1.5])
def test_rejects_invalid_last_token_limit(counter, limit):
    with pytest.raises(ValueError):
        counter.last_token_count("hello world", limit)