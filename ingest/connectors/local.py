from datetime import datetime
from pathlib import Path

from ingest.connectors.base import Connector
from ingest.models import Document
from ingest.parse import parse_file


class LocalConnector(Connector):
    name = "local"

    def __init__(self, paths: list[Path]) -> None:
        self.paths = paths
        self.errors: list[str] = []

    async def list_documents(self) -> list[Document]:
        docs: list[Document] = []
        for path in self.paths:
            try:
                text = parse_file(path)
            except ValueError as exc:
                self.errors.append(f"{path.name}: {exc}")
                continue
            docs.append(
                Document(
                    doc_id=f"local:{path.name}",
                    title=path.stem.replace("_", " ").strip(),
                    text=text,
                    source="upload",
                    url=f"upload://{path.name}",
                    updated_at=datetime.now(),
                )
            )
        return docs