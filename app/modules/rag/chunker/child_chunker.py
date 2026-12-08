import re

from app.modules.rag.chunker.token_counting import TokenCounter
from app.schemas.chunk import ChildChunk, ParentChunk
from app.schemas.chunking_config import ChunkingConfig


class ChildChunker:
    def __init__(self, config: ChunkingConfig, token_count: TokenCounter) -> None:
        self._config = config
        self._token_count = token_count

    def chunk(self, parents: list[ParentChunk]) -> list[ChildChunk]:
        if parents is None:
            raise ValueError("Parents cannot be None")

        chunks: list[ChildChunk] = []

        for parent in parents:
            child_text = ""
            child_index = 0
            sentences = re.split(r"(?<=[.!?])\s+", parent.text.strip())

            for sentence in sentences:
                if not sentence.strip():
                    continue

                for part in self._split_long_sentence(sentence):
                    candidate = f"{child_text} {part}".strip()

                    if self._token_count.count(candidate) > self._config.child_max_tokens:
                        chunks.append(self._build_child_chunk(
                            index=child_index,
                            parent_index=parent.index,
                            text=child_text,
                        ))
                        child_index += 1
                        child_text = part
                    else:
                        child_text = candidate

            if child_text:
                chunks.append(self._build_child_chunk(
                    index=child_index,
                    parent_index=parent.index,
                    text=child_text,
                ))

        return chunks

    def _split_long_sentence(self, sentence: str) -> list[str]:
        limit = self._config.child_max_tokens

        if self._token_count.count(sentence) <= limit:
            return [sentence]

        parts: list[str] = []
        current = ""

        for word in sentence.split():
            if self._token_count.count(word) > limit:
                if current:
                    parts.append(current)
                    current = ""

                parts.extend(self._split_long_word(word))
                continue

            candidate = f"{current} {word}".strip()

            if self._token_count.count(candidate) > limit:
                parts.append(current)
                current = word
            else:
                current = candidate

        if current:
            parts.append(current)

        return parts

    def _split_long_word(self, word: str) -> list[str]:
        limit = self._config.child_max_tokens
        parts: list[str] = []
        start = 0

        while start < len(word):
            left, right = start + 1, len(word)
            end = start

            while left <= right:
                middle = (left + right) // 2
                count = self._token_count.count(word[start:middle])

                if count == limit:
                    end = middle
                    break

                if count < limit:
                    end = middle
                    left = middle + 1
                else:
                    right = middle - 1

            if end == start:
                raise ValueError("Cannot split word within token limit")

            parts.append(word[start:end])
            start = end

        return parts

    def _build_child_chunk(self, *, index: int, parent_index: int, text: str) -> ChildChunk:
        return ChildChunk(
            index=index,
            parent_index=parent_index,
            text=text,
            token_count=self._token_count.count(text),
        )