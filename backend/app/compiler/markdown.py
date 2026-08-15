from __future__ import annotations

import re
import unicodedata
import uuid
from dataclasses import dataclass

from app.compiler.domain import CHUNKER_VERSION, ChunkRecord, sha256_text, stable_uuid

TOKEN_RE = re.compile(r"\S+")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


def normalize_text(value: str) -> str:
    """Normalize provider/source comparisons without changing stored Markdown."""

    return " ".join(unicodedata.normalize("NFKC", value).split())


@dataclass(frozen=True, slots=True)
class NormalizedSpan:
    text: str
    line_by_character: tuple[int, ...]

    def locate(self, quote: str) -> tuple[int, int] | None:
        normalized_quote = normalize_text(quote)
        if not normalized_quote:
            return None
        offset = self.text.find(normalized_quote)
        if offset < 0:
            return None
        end = offset + len(normalized_quote) - 1
        return self.line_by_character[offset], self.line_by_character[end]


def normalize_with_line_map(value: str, first_line: int) -> NormalizedSpan:
    normalized: list[str] = []
    lines: list[int] = []
    pending_space = False
    pending_line = first_line
    line = first_line
    for character in unicodedata.normalize("NFKC", value):
        if character.isspace():
            pending_space = bool(normalized)
            pending_line = line
            if character == "\n":
                line += 1
            continue
        if pending_space:
            normalized.append(" ")
            lines.append(pending_line)
            pending_space = False
        normalized.append(character)
        lines.append(line)
    return NormalizedSpan("".join(normalized), tuple(lines))


@dataclass(frozen=True, slots=True)
class ParsedSection:
    heading: str | None
    start_line: int
    text: str


def _sections(markdown: str) -> tuple[ParsedSection, ...]:
    lines = markdown.splitlines(keepends=True)
    if not lines and markdown:
        lines = [markdown]
    headings: list[str] = []
    current_heading: str | None = None
    section_start = 1
    section_lines: list[str] = []
    sections: list[ParsedSection] = []
    fenced = False

    def flush() -> None:
        nonlocal section_lines
        if section_lines and any(line.strip() for line in section_lines):
            leading = 0
            while leading < len(section_lines) and not section_lines[leading].strip():
                leading += 1
            trailing = len(section_lines)
            while trailing > leading and not section_lines[trailing - 1].strip():
                trailing -= 1
            sections.append(
                ParsedSection(
                    current_heading,
                    section_start + leading,
                    "".join(section_lines[leading:trailing]),
                )
            )
        section_lines = []

    for index, line in enumerate(lines, start=1):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            fenced = not fenced
        match = None if fenced else HEADING_RE.match(line.rstrip("\r\n"))
        if match:
            flush()
            level = len(match.group(1))
            headings[:] = headings[: level - 1]
            headings.append(normalize_text(match.group(2)))
            current_heading = " > ".join(headings)
            section_start = index + 1
            continue
        if not section_lines:
            section_start = index
        section_lines.append(line)
    flush()
    return tuple(sections)


def _title(markdown: str) -> str | None:
    fenced = False
    for line in markdown.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            fenced = not fenced
        match = None if fenced else HEADING_RE.match(line)
        if match:
            return normalize_text(match.group(2))
    return None


def markdown_title(markdown: str) -> str | None:
    return _title(markdown)


def chunk_markdown(
    *,
    version_id: uuid.UUID,
    document_id: uuid.UUID,
    markdown: str,
    embedding_by_text: dict[str, tuple[float, ...]],
    chunker_version: str = CHUNKER_VERSION,
    maximum_tokens: int = 900,
    overlap_tokens: int = 120,
) -> tuple[ChunkRecord, ...]:
    if maximum_tokens < 600 or maximum_tokens > 900:
        raise ValueError("maximum_tokens must be in the documented 600-900 range")
    if not 0 <= overlap_tokens <= 120 or overlap_tokens >= maximum_tokens:
        raise ValueError("overlap_tokens must be between zero and 120")

    pending: list[tuple[str | None, int, int, int, str, str, int, int]] = []
    for section in _sections(markdown):
        tokens = list(TOKEN_RE.finditer(section.text))
        source_start = 0
        while source_start < len(tokens):
            content_start = 0 if source_start == 0 else max(0, source_start - overlap_tokens)
            source_capacity = maximum_tokens - (source_start - content_start)
            source_end = min(len(tokens), source_start + source_capacity)
            first = tokens[content_start].start()
            last = tokens[source_end - 1].end()
            source_first = tokens[source_start].start()
            source_last = tokens[source_end - 1].end()
            content = section.text[first:last]
            source_text = section.text[source_first:source_last]
            relative_start_line = section.text.count("\n", 0, source_first)
            relative_end_line = section.text.count("\n", 0, source_last)
            line_start = section.start_line + relative_start_line
            line_end = section.start_line + relative_end_line
            topic_label = section.heading.split(" > ")[-1] if section.heading else "General"
            topic_id = sha256_text(normalize_text(topic_label).casefold())[:16]
            pending.append(
                (
                    section.heading,
                    line_start,
                    line_end,
                    source_start - content_start,
                    content,
                    source_text,
                    source_end - content_start,
                    source_end - source_start,
                )
            )
            source_start = source_end

    records: list[ChunkRecord] = []
    for ordinal, (
        heading,
        line_start,
        line_end,
        overlap,
        content,
        source_text,
        total,
        source_total,
    ) in enumerate(pending):
        normalized_span = normalize_text(source_text)
        chunk_id = stable_uuid(
            "chunk",
            version_id,
            document_id,
            ordinal,
            heading or "",
            line_start,
            line_end,
            sha256_text(normalized_span),
            chunker_version,
        )
        topic_label = heading.split(" > ")[-1] if heading else "General"
        topic_id = sha256_text(normalize_text(topic_label).casefold())[:16]
        records.append(
            ChunkRecord(
                id=chunk_id,
                document_id=document_id,
                ordinal=ordinal,
                heading=heading,
                line_start=line_start,
                line_end=line_end,
                token_count=total,
                source_token_count=source_total,
                overlap_token_count=overlap,
                content=content,
                source_text=source_text,
                content_sha256=sha256_text(normalize_text(content)),
                embedding=embedding_by_text[content],
                topic_id=topic_id,
                topic_label=topic_label,
            )
        )
    return tuple(records)


def chunk_texts(
    markdown: str, maximum_tokens: int = 900, overlap_tokens: int = 120
) -> tuple[str, ...]:
    """Return chunk contents before embedding, using the same structural boundaries."""

    texts: list[str] = []
    for section in _sections(markdown):
        tokens = list(TOKEN_RE.finditer(section.text))
        source_start = 0
        while source_start < len(tokens):
            content_start = 0 if source_start == 0 else max(0, source_start - overlap_tokens)
            source_capacity = maximum_tokens - (source_start - content_start)
            source_end = min(len(tokens), source_start + source_capacity)
            texts.append(section.text[tokens[content_start].start() : tokens[source_end - 1].end()])
            source_start = source_end
    return tuple(texts)
