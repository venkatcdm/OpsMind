from datetime import datetime
from pathlib import Path

from ingest.connectors.base import Connector
from ingest.models import Document
from ingest.parse import SUPPORTED_SUFFIXES, parse_file


class SeedConnector(Connector):
    name = "seed"

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    async def list_documents(self) -> list[Document]:
        if not self.directory.is_dir():
            return []

        docs: list[Document] = []
        for path in sorted(self.directory.glob("**/*")):
            if not path.is_file():
                continue
            if path.suffix.lower() not in SUPPORTED_SUFFIXES:
                continue
            text = parse_file(path)
            rel = path.relative_to(self.directory).as_posix()
            docs.append(
                Document(
                    doc_id=f"seed:{rel}",
                    title=path.stem.replace("_", " ").replace("-", " ").title(),
                    text=text,
                    source="seed",
                    url=f"seed://{rel}",
                    updated_at=datetime.fromtimestamp(path.stat().st_mtime),
                )
            )
        return docs