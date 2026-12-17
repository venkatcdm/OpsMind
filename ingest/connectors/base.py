from abc import ABC, abstractmethod

from ingest.models import Document


class Connector(ABC):
    name: str

    @abstractmethod
    async def list_documents(self) -> list[Document]:
        ...

    def configured(self) -> bool:
        return True