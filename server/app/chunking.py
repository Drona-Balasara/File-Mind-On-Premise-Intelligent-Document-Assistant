"""Split page texts into overlapping chunks for embedding and retrieval.

Chunks are measured in words: 600 words is roughly 800 tokens of English text. Each chunk
records the pages it spans, so answers can cite "p. 3" or "pp. 3-4".
"""

from dataclasses import dataclass

CHUNK_WORDS = 600
OVERLAP_WORDS = 80  # repeated at the start of the next chunk, so no sentence is lost at a cut


@dataclass(frozen=True)
class TextChunk:
    page_start: int
    page_end: int
    text: str


def chunk_pages(
    pages: list[tuple[int, str]], size: int = CHUNK_WORDS, overlap: int = OVERLAP_WORDS
) -> list[TextChunk]:
    """pages: (page number, text) in reading order. Returns [] when there is no text at all."""
    assert 0 <= overlap < size
    words = [(word, page) for page, text in pages for word in text.split()]
    chunks = []
    start = 0
    while start < len(words):
        window = words[start : start + size]
        text = " ".join(word for word, _ in window)
        chunks.append(TextChunk(page_start=window[0][1], page_end=window[-1][1], text=text))
        if start + size >= len(words):
            break
        start += size - overlap
    return chunks
