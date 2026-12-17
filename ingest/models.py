from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Document:
    doc_id: str
    title: str
    text: str
    source: str
    url: str = ""
    owner: str = "opsmind"
    updated_at: datetime = field(default_factory=datetime.utcnow)
    doc_type: str = "runbook"


@dataclass
class TextChunk:
    chunk_id: str
    doc_id: str
    text: str
    title: str
    source: str
    url: str
    owner: str
    updated_at: datetime
    doc_type: str
    chunk_index: int