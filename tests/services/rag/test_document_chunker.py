from types import SimpleNamespace

import pytest

from app.modules.rag.chunker.document_chunker import DocumentChunker
from app.schemas.chunking_config import ChunkingConfig
from app.schemas.normalized_document import (
    NormalizedDocument,
    SectionHeaderBlock,
    TableBlock,
    TextBlock,
)


class CharacterCounter:
    def count(self, text: str) -> int:
        return len(text)


@pytest.fixture
def chunker():
    config = ChunkingConfig(
        parent_target_tokens=10,
        parent_max_tokens=12,
        child_target_tokens=4,
        child_max_tokens=6,
    )
    return DocumentChunker(token_counter=CharacterCounter(), chunking_conf=config)


def make_document(*blocks):
    return NormalizedDocument.model_construct(blocks=list(blocks))


def text_block(text, pages):
    return TextBlock.model_construct(text=text, pages=pages)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Привет.", ["Привет."]),
        ("Alpha. Beta.", ["Alpha. Beta."]),
        ("Alpha. Beta. Gamma.", ["Alpha. Beta.", "Gamma."]),
        ("Alpha Beta Gamma", ["Alpha Beta", "Gamma"]),
        ("abcdefghijklmno", ["abcdefg", "hijklmno"]),
    ],
)
def test_splits_text_and_keeps_last_part(chunker, text, expected):
    chunks = chunker.chunk(make_document(text_block(text, [3])))

    assert [chunk.text for chunk in chunks] == expected
    assert [chunk.index for chunk in chunks] == list(range(len(expected)))
    assert all(chunk.token_count == len(chunk.text) <= 12 for chunk in chunks)
    assert all(chunk.pages == [3] for chunk in chunks)
    assert all(chunk.block_start_index == chunk.block_end_index == 0 for chunk in chunks)


def test_starts_new_chunk_when_next_block_exceeds_limit(chunker):
    document = make_document(text_block("12345678", [1]), text_block("abcdef", [2]))

    chunks = chunker.chunk(document)

    assert [chunk.text for chunk in chunks] == ["12345678", "abcdef"]
    assert [(chunk.block_start_index, chunk.block_end_index) for chunk in chunks] == [
        (0, 0),
        (1, 1),
    ]


def test_preserves_section_path_and_block_metadata(chunker):
    document = make_document(
        SectionHeaderBlock.model_construct(heading_level=1, text="Глава"),
        SectionHeaderBlock.model_construct(heading_level=2, text="Первый"),
        text_block("Alpha", [3]),
        text_block("Beta", [3, 1]),
        SectionHeaderBlock.model_construct(heading_level=2, text="Второй"),
        text_block("Gamma", [4]),
    )

    first, second = chunker.chunk(document)

    assert first.text == "Alpha\nBeta"
    assert first.section_path == ["Глава", "Первый"]
    assert first.pages == [1, 3]
    assert (first.block_start_index, first.block_end_index) == (2, 3)
    assert second.text == "Gamma"
    assert second.section_path == ["Глава", "Второй"]


def test_splits_table_between_rows(chunker):
    table = TableBlock.model_construct(
        pages=[2],
        cells=[
            SimpleNamespace(row_start=1, col_start=1, text="F"),
            SimpleNamespace(row_start=0, col_start=1, text="B. C"),
            SimpleNamespace(row_start=1, col_start=0, text="D. E"),
            SimpleNamespace(row_start=0, col_start=0, text="A"),
        ],
    )

    chunks = chunker.chunk(make_document(table))

    assert [chunk.text for chunk in chunks] == ["A | B. C", "D. E | F"]
    assert [chunk.pages for chunk in chunks] == [[2], [2]]