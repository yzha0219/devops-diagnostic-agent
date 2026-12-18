"""Lightweight local retrieval over version-controlled Markdown runbooks.

The index uses sparse TF-IDF vectors built at query time. It has no external
service or model dependency, and returns source metadata with each retrieved
chunk so the diagnosis can cite its reference material.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import math
from pathlib import Path
import re
from typing import Iterable


PROJECT_ROOT = Path(__file__).resolve().parent.parent
KNOWLEDGE_DIR = PROJECT_ROOT / "knowledge" / "runbooks"
MAX_CHUNK_CHARS = 900
CHUNK_OVERLAP_CHARS = 120
DEFAULT_TOP_K = 3
MAX_QUERY_CHARS = 2_000

_TOKEN_PATTERN = re.compile(r"[a-zA-Z0-9_]+|[\u3400-\u4dbf\u4e00-\u9fff]+")


@dataclass(frozen=True)
class DocumentChunk:
    title: str
    section: str
    content: str
    source: str
    chunk_id: str


def _tokens(text: str) -> list[str]:
    """Tokenize English terms and Chinese character n-grams without a model."""
    tokens: list[str] = []
    for match in _TOKEN_PATTERN.finditer(text.lower()):
        value = match.group(0)
        if "\u3400" <= value[0] <= "\u9fff":
            # Bigrams carry most useful Chinese phrase meaning; trigrams help
            # keep common incident terms such as 认证失败 together.
            if len(value) == 1:
                tokens.append(value)
                continue
            tokens.extend(value[index:index + 2] for index in range(len(value) - 1))
            tokens.extend(value[index:index + 3] for index in range(len(value) - 2))
        else:
            tokens.append(value)
    return tokens


def _split_long_text(text: str, limit: int = MAX_CHUNK_CHARS) -> list[str]:
    """Split paragraphs into bounded chunks with a small character overlap."""
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        remaining = paragraph
        while remaining:
            available = limit - len(current) - (2 if current else 0)
            if available <= 0:
                chunks.append(current)
                current = current[-CHUNK_OVERLAP_CHARS:]
                available = limit - len(current) - 2
            if len(remaining) <= available:
                current = f"{current}\n\n{remaining}" if current else remaining
                remaining = ""
                continue

            cut = remaining.rfind(" ", 0, available + 1)
            if cut < available // 2:
                cut = available
            piece, remaining = remaining[:cut].strip(), remaining[cut:].strip()
            current = f"{current}\n\n{piece}" if current else piece
            chunks.append(current)
            current = current[-CHUNK_OVERLAP_CHARS:]

    if current.strip():
        chunks.append(current.strip())
    return chunks


def _parse_markdown(path: Path) -> list[DocumentChunk]:
    """Parse a Markdown runbook into heading-aware chunks while tracking title and section metadata."""
    title = path.stem.replace("-", " ").title()
    section = "概述"
    sections: list[tuple[str, list[str]]] = []
    body: list[str] = []

    def flush() -> None:
        nonlocal body
        if any(line.strip() for line in body):
            sections.append((section, body))
        body = []

    for line in path.read_text(encoding="utf-8").splitlines():
        heading = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if heading:
            flush()
            heading_level, heading_text = len(heading.group(1)), heading.group(2).strip()
            if heading_level == 1:
                title = heading_text
            else:
                section = heading_text
            continue
        body.append(line)
    flush()

    relative_source = path.relative_to(PROJECT_ROOT).as_posix()
    chunks: list[DocumentChunk] = []
    for section_name, lines in sections:
        for content in _split_long_text("\n".join(lines)):
            chunks.append(DocumentChunk(
                title=title,
                section=section_name,
                content=content,
                source=relative_source,
                chunk_id=f"{relative_source}#{len(chunks) + 1:03d}",
            ))
    return chunks


def _load_chunks() -> list[DocumentChunk]:
    """Load and chunk all Markdown runbooks under knowledge/runbooks in deterministic order."""
    if not KNOWLEDGE_DIR.is_dir():
        return []
    chunks: list[DocumentChunk] = []
    for path in sorted(KNOWLEDGE_DIR.glob("*.md")):
        if path.is_file():
            chunks.extend(_parse_markdown(path))
    return chunks


def _weighted_vector(tokens: Iterable[str], document_frequency: dict[str, int], count: int) -> dict[str, float]:
    """Build a sublinear TF * BM25-style smoothed IDF sparse vector for cosine similarity scoring."""
    term_counts = Counter(tokens)
    vector: dict[str, float] = {}
    for term, frequency in term_counts.items():
        idf = math.log(1 + (count - document_frequency.get(term, 0) + 0.5) /
                       (document_frequency.get(term, 0) + 0.5))
        vector[term] = (1 + math.log(frequency)) * idf
    return vector


def _cosine_similarity(left: dict[str, float], right: dict[str, float]) -> float:
    """Compute cosine similarity between two sparse term-weight dictionaries."""
    if not left or not right:
        return 0.0
    dot = sum(value * right.get(term, 0.0) for term, value in left.items())
    left_norm = math.sqrt(sum(value * value for value in left.values()))
    right_norm = math.sqrt(sum(value * value for value in right.values()))
    if not left_norm or not right_norm:
        return 0.0
    return dot / (left_norm * right_norm)


def search_knowledge_base(query: str, top_k: int = DEFAULT_TOP_K) -> dict:
    """Retrieve the most similar runbook chunks and preserve their citations."""
    if not isinstance(query, str):
        raise TypeError("query must be a string")
    safe_query = query[:MAX_QUERY_CHARS].strip()
    chunks = _load_chunks()
    if not safe_query or not chunks:
        return {"query": safe_query, "method": "local_tfidf", "results": []}

    tokenized = [_tokens(chunk.title + " " + chunk.section + " " + chunk.content) for chunk in chunks]
    document_frequency: Counter[str] = Counter()
    for tokens in tokenized:
        document_frequency.update(set(tokens))
    vectors = [
        _weighted_vector(tokens, document_frequency, len(chunks))
        for tokens in tokenized
    ]
    query_vector = _weighted_vector(_tokens(safe_query), document_frequency, len(chunks))
    ranked = sorted(
        (
            (_cosine_similarity(query_vector, vector), index)
            for index, vector in enumerate(vectors)
        ),
        key=lambda item: (-item[0], chunks[item[1]].source, chunks[item[1]].chunk_id),
    )

    limit = max(1, min(int(top_k), 10))
    results = []
    for score, index in ranked:
        if score <= 0:
            continue
        chunk = chunks[index]
        results.append({
            "title": chunk.title,
            "section": chunk.section,
            "content": chunk.content,
            "source": chunk.source,
            "chunk_id": chunk.chunk_id,
            "score": round(score, 4),
        })
        if len(results) >= limit:
            break
    return {"query": safe_query, "method": "local_tfidf", "results": results}
