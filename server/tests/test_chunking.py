from app.chunking import chunk_pages


def words(n: int, tag: str) -> str:
    return " ".join(f"{tag}{i}" for i in range(n))


def test_empty_input_gives_no_chunks():
    assert chunk_pages([]) == []
    assert chunk_pages([(1, "   \n ")]) == []


def test_short_document_is_one_chunk():
    [chunk] = chunk_pages([(1, "Hello  world\nagain")])
    assert (chunk.page_start, chunk.page_end, chunk.text) == (1, 1, "Hello world again")


def test_chunks_overlap_and_track_pages():
    pages = [(1, words(8, "a")), (2, words(8, "b"))]  # 16 words
    chunks = chunk_pages(pages, size=10, overlap=3)
    assert [(c.page_start, c.page_end) for c in chunks] == [(1, 2), (1, 2)]
    first, second = (c.text.split() for c in chunks)
    assert len(first) == 10
    assert first[-3:] == second[:3]  # overlap repeated
    assert second[-1] == "b7"  # nothing lost at the end


def test_every_word_is_covered_exactly_in_order():
    text = words(1234, "w")
    chunks = chunk_pages([(1, text)], size=100, overlap=10)
    rebuilt = chunks[0].text.split()
    for c in chunks[1:]:
        rebuilt += c.text.split()[10:]
    assert rebuilt == text.split()
