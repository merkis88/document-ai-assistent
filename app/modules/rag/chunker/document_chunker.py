import re

from app.core.errors.codes import ErrorCode
from app.core.errors.exceptions import AppError
from app.modules.rag.chunker.fragment_schema import TextFragment
from app.modules.rag.chunker.token_counting import TokenCounter
from app.schemas.chunk import ParentChunk
from app.schemas.chunking_config import ChunkingConfig
from app.schemas.normalized_document import (
    ListItemBlock,
    NormalizedDocument,
    SectionHeaderBlock,
    TableBlock,
    TextBlock,
)


class DocumentChunker:
    def __init__(self, token_counter: TokenCounter, chunking_conf: ChunkingConfig) -> None:
        self._token_counter = token_counter
        self._config = chunking_conf

    def chunk(self, document: NormalizedDocument) -> list[ParentChunk]:
        if document is None:
            raise ValueError("Document cannot be None")

        headings: list[tuple[int, str]] = []
        chunks: list[ParentChunk] = []
        fragments: list[TextFragment] = []
        parent_text = ""

        for index, block in enumerate(document.blocks):
            if isinstance(block, SectionHeaderBlock):
                if fragments:
                    chunks.append(self._build_chunk(
                        index=len(chunks),
                        headings=headings,
                        fragments=fragments,
                    ))
                    fragments = []
                    parent_text = ""

                while headings and headings[-1][0] >= block.heading_level:
                    headings.pop()

                headings.append((block.heading_level, block.text))
                continue

            text = ""

            if isinstance(block, (TextBlock, ListItemBlock)):
                text = block.text.strip()

            elif isinstance(block, TableBlock):
                if not block.cells:
                    continue

                rows: dict[int, list[tuple[int, str]]] = {}

                for cell in block.cells:
                    rows.setdefault(cell.row_start, []).append((cell.col_start, cell.text.strip()))

                table_rows: list[str] = []

                for row_index in sorted(rows):
                    cells = sorted(rows[row_index], key=lambda item: item[0])
                    row_text = " | ".join(cell_text for _, cell_text in cells)

                    if row_text.strip(" |"):
                        table_rows.append(row_text)

                if table_rows:
                    text = "\n".join(table_rows)

            if not text:
                continue

            parts = self._split_text(text, by_rows=isinstance(block, TableBlock))

            for part_index, part in enumerate(parts):
                fragment = TextFragment(
                    text_parts=part,
                    block_start_index=index,
                    block_end_index=index,
                    pages=set(block.pages),
                )

                candidate = f"{parent_text}\n{part}".strip()

                if fragments and (
                    part_index > 0
                    or self._token_counter.count(candidate) > self._config.parent_max_tokens
                ):
                    chunks.append(self._build_chunk(
                        index=len(chunks),
                        headings=headings,
                        fragments=fragments,
                    ))
                    parent_text = part
                    fragments = [fragment]
                else:
                    parent_text = candidate
                    fragments.append(fragment)

        if fragments:
            chunks.append(self._build_chunk(
                index=len(chunks),
                headings=headings,
                fragments=fragments,
            ))

        return chunks

    def _split_text(self, text: str, *, by_rows: bool = False) -> list[str]:
        text = text.strip()
        if not text:
            return []

        limit = self._config.parent_max_tokens
        if self._token_counter.count(text) <= limit:
            return [text]

        boundary = r"(?=\n)" if by_rows else r"(?<=[.!?])(?=\s)"
        parts: list[str] = []
        current_text = ""

        for segment in re.split(boundary, text):
            candidate = current_text + segment

            if self._token_counter.count(candidate.strip()) > limit:
                if current_text.strip():
                    parts.append(current_text.strip())

                split_parts = self._split_long_part(segment)
                parts.extend(split_parts[:-1])
                current_text = split_parts[-1]
            else:
                current_text = candidate

        if current_text.strip():
            parts.append(current_text.strip())

        return parts

    def _split_long_part(self, text: str) -> list[str]:
        text = text.strip()
        if self._token_counter.count(text) <= self._config.parent_max_tokens:
            return [text]

        if len(text) == 1:
            raise AppError(code=ErrorCode.TOO_MANY_TOKENS)

        middle = len(text) // 2
        gap = min(
            re.finditer(r"\s+", text),
            key=lambda match: abs(match.start() - middle),
            default=None,
        )
        cut = gap.start() if gap else middle

        return self._split_long_part(text[:cut]) + self._split_long_part(text[cut:])

    def _build_chunk(
        self,
        *,
        index: int,
        headings: list[tuple[int, str]],
        fragments: list[TextFragment],
    ) -> ParentChunk:
        if not fragments:
            raise ValueError("Cannot build chunk from empty fragments")

        text = "\n".join(fragment.text_parts for fragment in fragments)
        token_count = self._token_counter.count(text)

        if token_count > self._config.parent_max_tokens:
            raise AppError(code=ErrorCode.TOO_MANY_TOKENS)

        pages = {page for fragment in fragments for page in fragment.pages}

        return ParentChunk(
            index=index,
            text=text,
            token_count=token_count,
            pages=sorted(pages),
            section_path=[title for _, title in headings],
            block_start_index=fragments[0].block_start_index,
            block_end_index=fragments[-1].block_end_index,
        )