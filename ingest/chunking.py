from ingest.models import Document, TextChunk


def chunk_document(doc: Document, chunk_size: int, overlap: int) -> list[TextChunk]:
    text = doc.text.strip()
    if not text:
        return []

    chunks: list[TextChunk] = []
    start = 0
    index = 0
    while start < len(text):
        end = min(len(text), start + chunk_size)
        piece = text[start:end].strip()
        if piece:
            chunks.append(
                TextChunk(
                    chunk_id=f"{doc.doc_id}::{index}",
                    doc_id=doc.doc_id,
                    text=piece,
                    title=doc.title,
                    source=doc.source,
                    url=doc.url,
                    owner=doc.owner,
                    updated_at=doc.updated_at,
                    doc_type=doc.doc_type,
                    chunk_index=index,
                )
            )
            index += 1
        if end >= len(text):
            break
        start = max(0, end - overlap)

    return chunks