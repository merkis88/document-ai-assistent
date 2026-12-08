import pytest

from app.modules.rag.chunker.child_chunker import ChildChunker
from app.schemas.chunk import ParentChunk
from app.schemas.chunking_config import ChunkingConfig


class CharacterCounter:
    def count(self, text: str) -> int:
        return len(text)


@pytest.fixture
def chunker():
    config = ChunkingConfig(
        parent_target_tokens=20,
        parent_max_tokens=24,
        child_target_tokens=10,
        child_max_tokens=12,
    )
    return ChildChunker(config=config, token_count=CharacterCounter())


def make_parent(index: int, text: str) -> ParentChunk:
    return ParentChunk(
        index=index,
        text=text,
        token_count=len(text),
        block_start_index=0,
        block_end_index=0,
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Short.", ["Short."]),
        ("Alpha. Beta.", ["Alpha. Beta."]),
        ("Alpha. Beta. Gamma.", ["Alpha. Beta.", "Gamma."]),
        ("Alpha Beta Gamma", ["Alpha Beta", "Gamma"]),
    ],
)
def test_chunks_text_and_keeps_the_tail(chunker, text, expected):
    children = chunker.chunk([make_parent(3, text)])

    assert [child.text for child in children] == expected
    assert [child.index for child in children] == list(range(len(expected)))
    assert all(child.parent_index == 3 for child in children)
    assert all(child.token_count == len(child.text) <= 12 for child in children)


def test_splits_long_word_without_losing_characters(chunker):
    word = "abcdefghijklmnopqrst"
    children = chunker.chunk([make_parent(3, word)])

    assert len(children) > 1
    assert "".join(child.text for child in children) == word
    assert all(0 < child.token_count == len(child.text) <= 12 for child in children)


def test_keeps_parent_boundaries_and_restarts_child_index(chunker):
    parents = [make_parent(3, "Alpha. Beta. Gamma."), make_parent(7, "Delta.")]

    children = chunker.chunk(parents)

    assert [(child.parent_index, child.index, child.text) for child in children] == [
        (3, 0, "Alpha. Beta."),
        (3, 1, "Gamma."),
        (7, 0, "Delta."),
    ]


def test_empty_parent_list_returns_no_children(chunker):
    assert chunker.chunk([]) == []